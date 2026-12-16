"""Protected administrative financial import endpoints (API_CONTRACT.md)."""

from __future__ import annotations

import hmac
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Query, Request, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.core.exceptions import AppException, AuthenticationError, ConfigurationError
from app.database.tenant_context import tenant_session, validate_tenant_id
from app.ingestion.dataset_detector import resolve_explicit_dataset_type
from app.ingestion.exceptions import FileValidationError
from app.ingestion.file_storage import SupabaseFileStorage
from app.ingestion.file_validator import ValidatedUploadFile, validate_uploaded_file
from app.models import ImportBatch, ImportErrorRecord, ImportFile, Tenant
from app.tasks.ingestion import ensure_redis_configured, ingest_csv, ingest_workbook, validate_import

router = APIRouter(prefix="/admin", tags=["admin-imports"])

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


@router.post(
    "/import",
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_admin_import(
    request: Request,
    files: Annotated[list[UploadFile], File(...)],
    dataset_type: Annotated[str, Form()] = "Auto-detect",
    mode: Annotated[str, Form()] = "workbook",
    dry_run: Annotated[bool, Form()] = False,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any]:
    """Validate uploaded files, persist to private Supabase Storage, and enqueue Celery ingestion."""
    settings = _get_app_settings(request)
    if not files:
        raise FileValidationError("At least one file must be uploaded.")
    if mode not in ALLOWED_MODES:
        raise FileValidationError(
            f"Unsupported import mode '{mode}'. Allowed values: workbook, csv, mixed.",
            code="invalid_mode",
        )
    resolve_explicit_dataset_type(dataset_type)

    validated_files: list[ValidatedUploadFile] = []
    for upload in files:
        raw_bytes = await upload.read()
        vf = validate_uploaded_file(upload.filename or "upload", raw_bytes)
        validated_files.append(vf)

    # Require live Redis/Celery broker before accepting async job (no fake submission)
    ensure_redis_configured(settings)

    factory = _get_session_factory(request)
    storage: SupabaseFileStorage = getattr(request.app.state, "file_storage", None) or SupabaseFileStorage(settings)

    # Check SHA-256 exact duplicate before storing duplicate objects
    with tenant_session(factory, tenant_id) as sess:
        for vf in validated_files:
            existing = sess.scalars(
                select(ImportFile)
                .join(ImportBatch, ImportFile.import_batch_id == ImportBatch.id)
                .where(
                    ImportFile.tenant_id == tenant_id,
                    ImportFile.file_sha256 == vf.sha256,
                    ImportBatch.status.in_(("completed", "completed_with_errors")),
                )
                .limit(1)
            ).first()
            if existing is not None and len(validated_files) == 1:
                return {
                    "batch_id": str(existing.import_batch_id),
                    "status": "duplicate",
                    "message": "Identical file checksum already imported previously; skipping duplicate ingestion.",
                    "status_url": f"{settings.api_v1_prefix}/admin/imports/{existing.import_batch_id}",
                }

        batch = ImportBatch(
            tenant_id=tenant_id,
            status="queued",
            current_stage="queued",
            progress_percent=0,
            dataset_type=dataset_type,
            mode=mode,
            total_files=len(validated_files),
            created_by="admin_api",
        )
        sess.add(batch)
        sess.flush()

        for vf in validated_files:
            stored = storage.upload_raw_file(
                tenant_id=tenant_id,
                import_batch_id=batch.id,
                safe_filename=vf.safe_filename,
                content=vf.content,
                sha256=vf.sha256,
            )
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
        batch_id_str = str(batch.id)

    is_csv_only = all(vf.extension == ".csv" for vf in validated_files) or mode == "csv"
    if dry_run:
        validate_import.delay(
            tenant_id=str(tenant_id),
            batch_id=batch_id_str,
            dataset_type=dataset_type,
            mode="csv" if is_csv_only else mode,
        )
    elif is_csv_only:
        ingest_csv.delay(tenant_id=str(tenant_id), batch_id=batch_id_str, dataset_type=dataset_type)
    else:
        ingest_workbook.delay(tenant_id=str(tenant_id), batch_id=batch_id_str, dataset_type=dataset_type)

    return {
        "batch_id": batch_id_str,
        "status": "queued",
        "message": "Import request accepted",
        "status_url": f"{settings.api_v1_prefix}/admin/imports/{batch_id_str}",
    }


@router.get("/imports/{batch_id}")
def get_import_status(
    batch_id: uuid.UUID,
    request: Request,
    _admin: str = Depends(verify_admin_token),
    tenant_id: uuid.UUID = Depends(resolve_tenant_id),
) -> dict[str, Any]:
    """Return real persisted import stage, datasets summary, and errors for a batch."""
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
        ]
        return {
            "batch_id": str(batch.id),
            "status": batch.status,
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
