"""Protected administrative synchronous financial import endpoints (API_CONTRACT.md)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import queue
import threading
import uuid
from datetime import datetime, timezone
from typing import Annotated, Any, Callable, Iterator

from fastapi import APIRouter, Body, Depends, File, Form, Header, Query, Request, UploadFile, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.core.exceptions import AppException, AuthenticationError, ConfigurationError
from app.database.tenant_context import tenant_session, validate_tenant_id
from app.ingestion.dataset_detector import resolve_explicit_dataset_type
from app.ingestion.exceptions import FileValidationError
from app.ingestion.file_storage import StoredFileObject, SupabaseFileStorage, content_type_for_filename
from app.ingestion.file_validator import ValidatedUploadFile, validate_uploaded_file
from app.ingestion.import_report import build_import_report
from app.ingestion.import_service import (
    check_duplicate_and_conflicts,
    commit_staged_import,
    parse_and_stage_uploads,
)
from app.models import ImportBatch, ImportErrorRecord, ImportFile, Tenant

router = APIRouter(prefix="/admin", tags=["admin-imports"])
logger = logging.getLogger(__name__)

ALLOWED_MODES = frozenset({"workbook", "csv", "mixed"})


def _get_app_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or get_settings()


def _get_session_factory(request: Request) -> sessionmaker[Session]:
    factory: sessionmaker[Session] | None = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise ConfigurationError("Database is not configured.")
    return factory


def verify_admin_token(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> str:
    """Validate Bearer ADMIN_API_KEY in constant time; fail closed when unset."""
    settings = _get_app_settings(request)
    if settings.admin_api_key is None or not settings.admin_api_key.get_secret_value().strip():
        raise ConfigurationError("ADMIN_API_KEY is not configured on the server.")

    if not authorization or not authorization.startswith("Bearer "):
        raise AuthenticationError("Missing or malformed Bearer authorization header.")

    supplied = authorization[len("Bearer ") :].strip()
    expected = settings.admin_api_key.get_secret_value().strip()
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise AppException(
            "Invalid administrator credentials.",
            code="forbidden",
            status_code=status.HTTP_403_FORBIDDEN,
        )
    return "admin"


def resolve_tenant_id(
    request: Request,
    x_tenant_id: Annotated[str | None, Header(alias="X-Tenant-ID")] = None,
) -> uuid.UUID:
    """Resolve authenticated tenant UUID (rejecting ambiguous multi-tenant lookups)."""
    if x_tenant_id is not None:
        return validate_tenant_id(x_tenant_id)

    factory = _get_session_factory(request)
    with factory() as sess:
        tenants = sess.scalars(select(Tenant.id).where(Tenant.is_active.is_(True)).limit(2)).all()
    if len(tenants) == 1:
        return tenants[0]
    if len(tenants) == 0:
        raise ConfigurationError("No active tenant is provisioned in the database.")
    raise AuthenticationError("X-Tenant-ID header is required when multiple tenants exist.")


class CommitImportRequest(BaseModel):
    """Explicit administrator confirmation payload for Step B database commit."""

    acknowledge_warnings: bool = False
    allow_partial: bool = False


def _format_sync_response(
    *,
    batch_id: str,
    batch_status: str,
    dry_run: bool,
    message: str,
    status_url: str,
    report: dict[str, Any],
) -> dict[str, Any]:
    datasets = [
        {
            "dataset": d.get("dataset"),
            "dataset_kind": d.get("dataset_kind"),
            "category": d.get("category"),
            "destination_table": d.get("destination_table"),
            "total_rows": d.get("total_rows", 0),
            "accepted": d.get("accepted", 0),
            "rejected": d.get("rejected", 0),
            "errors": d.get("errors", 0),
            "warnings": d.get("warnings", 0),
            "status": d.get("status", "passed"),
            "preview_columns": d.get("preview_columns", []),
            "preview_rows": d.get("preview_rows", []),
        }
        for d in report.get("datasets", [])
    ]
    errors = [
        {
            "description": e.get("description"),
            "worksheet": e.get("source_sheet"),
            "row": e.get("source_row_number") or 0,
            "severity": e.get("severity"),
            "error_code": e.get("error_code"),
            "field_name": e.get("field_name"),
        }
        for e in report.get("errors", [])
    ]
    totals = report.get("totals", {})
    conflicts = report.get("conflicts", {"has_conflicts": False, "details": []})
    fatal_count = totals.get("fatal_count", 0)
    error_count = totals.get("error_count", 0)
    warning_count = totals.get("warning_count", 0)
    can_commit = (
        dry_run
        and batch_status == "dry_run_completed"
        and fatal_count == 0
        and error_count == 0
        and not bool(conflicts.get("has_conflicts"))
    )
    return {
        "batch_id": batch_id,
        "status": batch_status,
        "dry_run": dry_run,
        "can_commit": can_commit,
        "requires_warning_acknowledgement": warning_count > 0,
        "warning_count": warning_count,
        "error_count": error_count,
        "fatal_count": fatal_count,
        "message": message,
        "status_url": status_url,
        "commit_url": f"/api/v1/admin/imports/{batch_id}/commit" if dry_run else None,
        "total_rows": totals.get("total_canonical_rows", 0),
        "accepted_rows": totals.get("accepted_canonical_rows", 0),
        "rejected_rows": totals.get("rejected_canonical_rows", 0),
        "datasets": datasets,
        "errors": errors,
        "warnings_sample": report.get("warnings_sample", []),
        "finding_breakdown": report.get("finding_breakdown", []),
        "reconciliation_summary": report.get("reconciliation_summary", {}),
        "conflicts": conflicts,
    }


@router.post(
    "/import",
    status_code=status.HTTP_200_OK,
)
async def import_financial_data(
    request: Request,
    files: Annotated[list[UploadFile], File(...)],
    dataset_type: Annotated[str, Form()] = "Auto-detect",
    mode: Annotated[str, Form()] = "workbook",
    dry_run: Annotated[bool, Form()] = True,
    allow_partial: Annotated[bool, Form()] = False,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any]:
    """Synchronously validate, store raw files, normalize, validate, and report/commit imports."""
    settings = _get_app_settings(request)
    if not files:
        raise FileValidationError("At least one file must be uploaded.")
    if mode not in ALLOWED_MODES:
        raise FileValidationError(
            f"Unsupported import mode '{mode}'. Allowed values: workbook, csv, mixed.",
            code="invalid_mode",
        )
    resolve_explicit_dataset_type(dataset_type)

    # 1. Validate files, magic bytes, archive structure, and SHA-256
    validated_files: list[ValidatedUploadFile] = []
    file_tuples: list[tuple[str, bytes]] = []
    for upload in files:
        raw_bytes = await upload.read()
        vf = validate_uploaded_file(upload.filename or "upload", raw_bytes)
        validated_files.append(vf)
        file_tuples.append((vf.original_filename, vf.content))

    factory = _get_session_factory(request)
    storage: SupabaseFileStorage = getattr(request.app.state, "file_storage", None) or SupabaseFileStorage(settings)

    # 2. Check SHA-256 exact duplicate against prior committed batches before storing duplicate files
    with tenant_session(factory, tenant_id) as sess:
        if len(validated_files) == 1:
            existing_committed = sess.scalars(
                select(ImportFile)
                .join(ImportBatch, ImportFile.import_batch_id == ImportBatch.id)
                .where(
                    ImportFile.tenant_id == tenant_id,
                    ImportFile.file_sha256 == validated_files[0].sha256,
                    ImportBatch.status.in_(("completed", "completed_with_errors")),
                )
                .limit(1)
            ).first()
            if existing_committed is not None and not dry_run:
                prior_batch = sess.get(ImportBatch, existing_committed.import_batch_id)
                prior_report = (prior_batch.summary_payload if prior_batch else None) or {}
                return _format_sync_response(
                    batch_id=str(existing_committed.import_batch_id),
                    batch_status="duplicate",
                    dry_run=False,
                    message="Identical file checksum already imported previously; skipping duplicate ingestion.",
                    status_url=f"{settings.api_v1_prefix}/admin/imports/{existing_committed.import_batch_id}",
                    report=prior_report,
                )

    # 3. Store original files in private Supabase Storage under {tenant_id}/{batch_id}/{safe_filename}
    batch_id = uuid.uuid4()
    stored_by_safe: dict[str, StoredFileObject] = {}
    for vf in validated_files:
        logger.info(
            "Uploading raw file to private Supabase Storage",
            extra={"batch_id": str(batch_id), "safe_filename": vf.safe_filename, "size_bytes": vf.size_bytes},
        )
        stored_obj = storage.upload_raw_file(
            tenant_id=tenant_id,
            import_batch_id=batch_id,
            safe_filename=vf.safe_filename,
            content=vf.content,
            sha256=vf.sha256,
            content_type=content_type_for_filename(vf.safe_filename),
        )
        stored_by_safe[vf.safe_filename] = stored_obj

    logger.info(
        "Running Step A parsing and Pandera/financial validation",
        extra={"batch_id": str(batch_id), "mode": mode, "dataset_type": dataset_type},
    )

    # 4. Parse, normalize, validate, and persist report/commit inside transaction-scoped tenant_session
    with tenant_session(factory, tenant_id) as sess:
        batch = ImportBatch(
            id=batch_id,
            tenant_id=tenant_id,
            status="processing",
            current_stage="validating",
            progress_percent=50,
            dataset_type=dataset_type,
            mode=mode,
            total_files=len(validated_files),
            created_by="admin_api",
        )
        sess.add(batch)
        sess.flush()

        for vf in validated_files:
            stored = stored_by_safe[vf.safe_filename]
            sess.add(
                ImportFile(
                    tenant_id=tenant_id,
                    import_batch_id=batch.id,
                    original_filename=vf.original_filename,
                    file_extension=vf.extension,
                    file_size_bytes=vf.size_bytes,
                    file_sha256=vf.sha256,
                    storage_bucket=stored.bucket,
                    storage_path=stored.path,
                    status="uploaded",
                )
            )
        sess.flush()

        _, staging = parse_and_stage_uploads(
            file_tuples,
            dataset_type=dataset_type,
            mode=mode,
            session=sess,
            tenant_id=tenant_id,
        )

        if dry_run:
            # Strictly never insert raw_import_rows or canonical financial rows in dry_run mode
            conflict_info = check_duplicate_and_conflicts(
                sess,
                tenant_id=tenant_id,
                validated_files=validated_files,
                staging=staging,
            )
            report = build_import_report(
                files=validated_files,
                staging=staging,
                dry_run=True,
                conflict_summary=conflict_info,
            )
            has_errors = staging.has_fatal or staging.error_count > 0
            batch.status = "dry_run_failed" if has_errors else "dry_run_completed"
            batch.current_stage = "failed" if has_errors else "completed"
            batch.progress_percent = 100
            batch.total_rows = staging.total_canonical_rows
            batch.accepted_rows = staging.accepted_canonical_rows
            batch.rejected_rows = staging.rejected_canonical_rows
            batch.summary_payload = report
            batch.completed_at = datetime.now(timezone.utc)
            if has_errors:
                batch.error_message = (
                    f"Dry-run validation found {staging.error_count} error(s) and "
                    f"{report['totals']['fatal_count']} fatal error(s)."
                )
            sess.flush()
            logger.info(
                "Step A dry-run completed (0 financial rows written to PostgreSQL)",
                extra={
                    "batch_id": str(batch.id),
                    "status": batch.status,
                    "accepted_rows": batch.accepted_rows,
                    "rejected_rows": batch.rejected_rows,
                    "warnings": report.get("totals", {}).get("warning_count", 0),
                },
            )
            return _format_sync_response(
                batch_id=str(batch.id),
                batch_status=batch.status,
                dry_run=True,
                message="Dry-run validation completed without committing financial rows.",
                status_url=f"{settings.api_v1_prefix}/admin/imports/{batch.id}",
                report=report,
            )

        commit_result = commit_staged_import(
            sess,
            tenant_id=tenant_id,
            batch=batch,
            validated_files=validated_files,
            stored_objects=stored_by_safe,
            staging=staging,
            allow_partial=allow_partial,
        )
        report = commit_result.get("report") or batch.summary_payload or {}
        return _format_sync_response(
            batch_id=str(batch.id),
            batch_status=commit_result["status"],
            dry_run=False,
            message=f"Import finished with status '{commit_result['status']}'.",
            status_url=f"{settings.api_v1_prefix}/admin/imports/{batch.id}",
            report=report,
        )


def _execute_commit_core(
    *,
    batch_id: uuid.UUID,
    tenant_id: uuid.UUID,
    opts: CommitImportRequest,
    factory: sessionmaker[Session],
    storage: SupabaseFileStorage,
    settings: Settings,
    emit: Callable[[dict[str, Any]], None],
) -> dict[str, Any]:
    """Download from Storage, verify checksum, validate, and commit into Supabase PostgreSQL."""
    def _log_and_emit(
        *,
        stage: str,
        percent: int,
        message: str,
        table: str | None = None,
    ) -> None:
        logger.info(
            message,
            extra={"batch_id": str(batch_id), "stage": stage, "percent": percent, "table": table},
        )
        emit(
            {
                "type": "progress",
                "stage": stage,
                "percent": percent,
                "table": table,
                "rows_processed": 0,
                "rows_total": 0,
                "message": message,
            }
        )

    with tenant_session(factory, tenant_id) as sess:
        batch = sess.scalars(
            select(ImportBatch).where(
                ImportBatch.tenant_id == tenant_id,
                ImportBatch.id == batch_id,
            )
        ).first()
        if batch is None:
            raise AppException(
                f"Import batch '{batch_id}' not found.",
                code="not_found",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        if batch.status in ("completed", "completed_with_errors"):
            prior_report = batch.summary_payload or {}
            return _format_sync_response(
                batch_id=str(batch.id),
                batch_status="duplicate",
                dry_run=False,
                message="Import batch has already been committed; skipping duplicate commit.",
                status_url=f"{settings.api_v1_prefix}/admin/imports/{batch.id}",
                report=prior_report,
            )

        if batch.status not in ("dry_run_completed", "dry_run_failed", "requires_review"):
            raise AppException(
                f"Import batch '{batch.id}' is in state '{batch.status}' and cannot be committed.",
                code="invalid_batch_state",
                status_code=status.HTTP_409_CONFLICT,
            )

        imp_files = sess.scalars(
            select(ImportFile)
            .where(
                ImportFile.tenant_id == tenant_id,
                ImportFile.import_batch_id == batch.id,
            )
            .order_by(ImportFile.created_at.asc())
        ).all()
        if not imp_files:
            raise AppException(
                f"Import batch '{batch.id}' has no stored files.",
                code="missing_import_files",
                status_code=status.HTTP_400_BAD_REQUEST,
            )

        _log_and_emit(
            stage="downloading",
            percent=5,
            message=f"Downloading {len(imp_files)} original file(s) from private Supabase Storage...",
        )
        file_tuples: list[tuple[str, bytes]] = []
        stored_by_safe: dict[str, StoredFileObject] = {}
        for imp_file in imp_files:
            if not imp_file.storage_path:
                raise AppException(
                    f"Stored object path missing for '{imp_file.original_filename}'.",
                    code="missing_storage_path",
                    status_code=status.HTTP_409_CONFLICT,
                )
            raw_bytes = storage.download_raw_file(object_path=imp_file.storage_path)
            actual_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            if actual_sha256 != imp_file.file_sha256:
                raise AppException(
                    f"Checksum mismatch for stored file '{imp_file.original_filename}'.",
                    code="storage_checksum_mismatch",
                    status_code=status.HTTP_409_CONFLICT,
                )
            file_tuples.append((imp_file.original_filename, raw_bytes))
            safe_name = imp_file.storage_path.rsplit("/", 1)[-1]
            stored_by_safe[safe_name] = StoredFileObject(
                bucket=imp_file.storage_bucket or storage.bucket,
                path=imp_file.storage_path,
                sha256=imp_file.file_sha256,
                size_bytes=imp_file.file_size_bytes,
                uploaded_at=imp_file.created_at,
            )

        _log_and_emit(
            stage="validating",
            percent=15,
            message="SHA-256 verified. Re-parsing & validating datasets before PostgreSQL commit...",
        )
        validated_files, staging = parse_and_stage_uploads(
            file_tuples,
            dataset_type=batch.dataset_type,
            mode=batch.mode,
            session=sess,
            tenant_id=tenant_id,
        )
        if staging.has_fatal or (staging.error_count > 0 and not opts.allow_partial):
            raise AppException(
                f"Validation failed with {staging.error_count} error(s) and cannot be committed.",
                code="validation_failed",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        if staging.warning_count > 0 and not opts.acknowledge_warnings:
            raise AppException(
                f"{staging.warning_count} warning(s) require explicit acknowledgement before commit.",
                code="warnings_not_acknowledged",
                status_code=status.HTTP_409_CONFLICT,
            )

        commit_result = commit_staged_import(
            sess,
            tenant_id=tenant_id,
            batch=batch,
            validated_files=validated_files,
            stored_objects=stored_by_safe,
            staging=staging,
            allow_partial=opts.allow_partial,
            progress_callback=emit,
        )
        if commit_result["status"] in ("completed", "completed_with_errors"):
            for imp_file in imp_files:
                imp_file.status = "committed"
            sess.flush()
        report = commit_result.get("report") or batch.summary_payload or {}
        formatted = _format_sync_response(
            batch_id=str(batch.id),
            batch_status=commit_result["status"],
            dry_run=False,
            message=f"Import committed with status '{commit_result['status']}'.",
            status_url=f"{settings.api_v1_prefix}/admin/imports/{batch.id}",
            report=report,
        )

    _log_and_emit(
        stage="committed",
        percent=100,
        message=f"PostgreSQL transaction committed to Supabase ({formatted['accepted_rows']} accepted rows).",
    )
    return formatted


@router.post(
    "/imports/{batch_id}/commit",
    status_code=status.HTTP_200_OK,
    response_model=None,
)
def commit_import_batch(
    batch_id: uuid.UUID,
    request: Request,
    stream: Annotated[bool, Query()] = False,
    payload: Annotated[CommitImportRequest | None, Body()] = None,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any] | StreamingResponse:
    """Step B: Explicitly commit a validated dry-run batch from private Storage to PostgreSQL."""
    settings = _get_app_settings(request)
    opts = payload or CommitImportRequest()
    factory = _get_session_factory(request)
    storage: SupabaseFileStorage = getattr(request.app.state, "file_storage", None) or SupabaseFileStorage(settings)

    if not stream:
        return _execute_commit_core(
            batch_id=batch_id,
            tenant_id=tenant_id,
            opts=opts,
            factory=factory,
            storage=storage,
            settings=settings,
            emit=lambda _event: None,
        )

    # Pre-check existence/state cleanly before opening NDJSON stream
    with tenant_session(factory, tenant_id) as sess:
        pre_batch = sess.scalars(
            select(ImportBatch).where(
                ImportBatch.tenant_id == tenant_id,
                ImportBatch.id == batch_id,
            )
        ).first()
        if pre_batch is None:
            raise AppException(
                f"Import batch '{batch_id}' not found.",
                code="not_found",
                status_code=status.HTTP_404_NOT_FOUND,
            )

    def _event_stream() -> Iterator[str]:
        q: queue.Queue[str | None] = queue.Queue()

        def _push(ev: dict[str, Any]) -> None:
            q.put(json.dumps(ev, default=str) + "\n")

        def _worker() -> None:
            try:
                final_data = _execute_commit_core(
                    batch_id=batch_id,
                    tenant_id=tenant_id,
                    opts=opts,
                    factory=factory,
                    storage=storage,
                    settings=settings,
                    emit=_push,
                )
                q.put(json.dumps({"type": "result", "data": final_data}, default=str) + "\n")
            except AppException as exc:
                logger.warning("Commit aborted: %s", exc.message, extra={"code": exc.code, "batch_id": str(batch_id)})
                q.put(json.dumps({"type": "error", "code": exc.code, "message": exc.message}) + "\n")
            except Exception as exc:
                logger.exception("Unexpected error during streaming Supabase commit", extra={"batch_id": str(batch_id)})
                q.put(json.dumps({"type": "error", "code": "commit_failed", "message": f"Database commit failed ({type(exc).__name__})."}) + "\n")
            finally:
                q.put(None)

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()
        while True:
            item = q.get()
            if item is None:
                break
            yield item
        thread.join(timeout=1.0)

    return StreamingResponse(
        _event_stream(),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )


@router.get("/imports/{batch_id}")
def get_import_status(
    batch_id: uuid.UUID,
    request: Request,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any]:
    """Return persisted import batch result, datasets summary, and errors."""
    factory = _get_session_factory(request)
    with tenant_session(factory, tenant_id) as sess:
        batch = sess.scalars(
            select(ImportBatch).where(
                ImportBatch.tenant_id == tenant_id,
                ImportBatch.id == batch_id,
            )
        ).first()
        if batch is None:
            raise AppException(
                f"Import batch '{batch_id}' not found.",
                code="not_found",
                status_code=status.HTTP_404_NOT_FOUND,
            )

        err_rows = sess.scalars(
            select(ImportErrorRecord)
            .where(
                ImportErrorRecord.tenant_id == tenant_id,
                ImportErrorRecord.import_batch_id == batch.id,
            )
            .order_by(ImportErrorRecord.created_at.asc())
        ).all()

        summary = batch.summary_payload or {}
        datasets = [
            {
                "dataset": d.get("dataset"),
                "total_rows": d.get("total_rows", 0),
                "accepted": d.get("accepted", 0),
                "rejected": d.get("rejected", 0),
                "status": d.get("status", "pending"),
            }
            for d in summary.get("datasets", [])
        ]
        errors = [
            {
                "description": e.description,
                "worksheet": e.source_sheet,
                "row": e.source_row_number,
                "severity": e.severity,
                "error_code": e.error_code,
                "field_name": e.field_name,
            }
            for e in err_rows
        ] or [
            {
                "description": e.get("description"),
                "worksheet": e.get("source_sheet"),
                "row": e.get("source_row_number") or 0,
                "severity": e.get("severity"),
                "error_code": e.get("error_code"),
                "field_name": e.get("field_name"),
            }
            for e in summary.get("errors", [])
        ]
        return {
            "batch_id": str(batch.id),
            "status": batch.status,
            "dry_run": bool(summary.get("dry_run", True)),
            "progress_percent": batch.progress_percent,
            "current_stage": batch.current_stage,
            "dataset_type": batch.dataset_type,
            "mode": batch.mode,
            "total_files": batch.total_files,
            "total_rows": batch.total_rows,
            "accepted_rows": batch.accepted_rows,
            "rejected_rows": batch.rejected_rows,
            "datasets": datasets,
            "errors": errors,
            "error_message": batch.error_message,
            "created_at": batch.created_at.isoformat(),
            "updated_at": batch.updated_at.isoformat(),
            "completed_at": batch.completed_at.isoformat() if batch.completed_at else None,
        }


@router.get("/imports")
def list_import_history(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any]:
    """List real tenant-scoped import batch records with pagination."""
    factory = _get_session_factory(request)
    with tenant_session(factory, tenant_id) as sess:
        total = (
            sess.scalar(
                select(func.count(ImportBatch.id)).where(ImportBatch.tenant_id == tenant_id)
            )
            or 0
        )
        batches = sess.scalars(
            select(ImportBatch)
            .where(ImportBatch.tenant_id == tenant_id)
            .order_by(ImportBatch.created_at.desc())
            .offset(offset)
            .limit(limit)
        ).all()

        items = [
            {
                "batch_id": str(b.id),
                "status": b.status,
                "current_stage": b.current_stage,
                "progress_percent": b.progress_percent,
                "dataset_type": b.dataset_type,
                "mode": b.mode,
                "dry_run": bool((b.summary_payload or {}).get("dry_run", b.status.startswith("dry_run"))),
                "file_names": [
                    f.get("filename")
                    for f in (b.summary_payload or {}).get("files", [])
                    if isinstance(f, dict) and f.get("filename")
                ],
                "total_files": b.total_files,
                "total_rows": b.total_rows,
                "accepted_rows": b.accepted_rows,
                "rejected_rows": b.rejected_rows,
                "created_at": b.created_at.isoformat(),
                "updated_at": b.updated_at.isoformat(),
                "completed_at": b.completed_at.isoformat() if b.completed_at else None,
            }
            for b in batches
        ]
        return {
            "items": items,
            "total": total,
            "limit": limit,
            "offset": offset,
        }
