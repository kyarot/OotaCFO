"""Celery background tasks for staged financial workbook and CSV ingestion."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.config import Settings, get_settings
from app.core.exceptions import ConfigurationError
from app.database.connection import create_db_engine, create_session_factory
from app.database.tenant_context import tenant_session
from app.ingestion.file_storage import StoredFileObject, SupabaseFileStorage
from app.ingestion.import_service import commit_staged_import, parse_and_stage_uploads
from app.models import ImportBatch, ImportFile, ReconciliationRun
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)


def ensure_redis_configured(settings: Settings | None = None) -> None:
    """Fail closed when REDIS_URL / CELERY_BROKER_URL is unconfigured."""
    cfg = settings or get_settings()
    if not cfg.effective_broker_url:
        raise ConfigurationError(
            "Celery broker (REDIS_URL or CELERY_BROKER_URL) is not configured. "
            "Set REDIS_URL before submitting asynchronous import jobs.",
            details={"required_setting": "REDIS_URL"},
        )


def _get_session_factory(settings: Settings) -> sessionmaker[Any]:
    engine = create_db_engine(settings)
    factory = create_session_factory(engine)
    if factory is None:
        raise ConfigurationError("DATABASE_URL is not configured for worker execution.")
    return factory


def _update_batch_stage(
    session_factory: sessionmaker[Any],
    *,
    tenant_id: uuid.UUID,
    batch_id: uuid.UUID,
    status: str,
    stage: str,
    progress_percent: int,
    error_message: str | None = None,
) -> None:
    with tenant_session(session_factory, tenant_id) as sess:
        batch = sess.get(ImportBatch, batch_id)
        if batch is None:
            return
        batch.status = status
        batch.current_stage = stage
        batch.progress_percent = progress_percent
        if error_message is not None:
            batch.error_message = error_message


def _run_ingestion_pipeline(
    *,
    tenant_id_str: str,
    batch_id_str: str,
    mode: str,
    dataset_type: str,
    allow_partial: bool = False,
    dry_run: bool = False,
    settings: Settings | None = None,
    session_factory: sessionmaker[Any] | None = None,
    storage: SupabaseFileStorage | None = None,
) -> dict[str, Any]:
    """Execute staged ingestion with persisted stage tracking inside tenant_session."""
    cfg = settings or get_settings()
    factory = session_factory or _get_session_factory(cfg)
    storage_client = storage or SupabaseFileStorage(cfg)
    tenant_id = uuid.UUID(tenant_id_str)
    batch_id = uuid.UUID(batch_id_str)

    try:
        # Check idempotency BEFORE mutating batch status on Celery retry, then mark reading
        file_tuples: list[tuple[str, bytes]] = []
        stored_map: dict[str, StoredFileObject] = {}
        with tenant_session(factory, tenant_id) as sess:
            batch = sess.get(ImportBatch, batch_id)
            if batch is None:
                raise RuntimeError(f"ImportBatch {batch_id} not found for tenant {tenant_id}.")
            if batch.status in ("completed", "completed_with_errors"):
                return {"status": batch.status, "batch_id": str(batch.id), "idempotent_skip": True}

            batch.status = "processing"
            batch.current_stage = "reading"
            batch.progress_percent = 15

            imp_files = sess.scalars(
                select(ImportFile).where(
                    ImportFile.tenant_id == tenant_id,
                    ImportFile.import_batch_id == batch_id,
                )
            ).all()
            if not imp_files:
                raise RuntimeError(f"ImportBatch {batch_id} has no ImportFile records.")

            for imp_file in imp_files:
                if not imp_file.storage_path:
                    raise RuntimeError(f"ImportFile '{imp_file.original_filename}' has no storage_path.")
                raw_bytes = storage_client.download_raw_file(object_path=imp_file.storage_path)
                file_tuples.append((imp_file.original_filename, raw_bytes))
                stored_map[imp_file.original_filename] = StoredFileObject(
                    bucket=imp_file.storage_bucket or storage_client.bucket,
                    path=imp_file.storage_path,
                    sha256=imp_file.file_sha256,
                    size_bytes=imp_file.file_size_bytes,
                    uploaded_at=imp_file.created_at,
                )

        _update_batch_stage(
            factory,
            tenant_id=tenant_id,
            batch_id=batch_id,
            status="processing",
            stage="identifying",
            progress_percent=35,
        )

        with tenant_session(factory, tenant_id) as sess:
            validated_files, staging = parse_and_stage_uploads(
                file_tuples,
                dataset_type=dataset_type,
                mode=mode,
                session=sess,
                tenant_id=tenant_id,
            )

        _update_batch_stage(
            factory,
            tenant_id=tenant_id,
            batch_id=batch_id,
            status="processing",
            stage="validating",
            progress_percent=70,
        )

        if dry_run:
            from app.ingestion.import_report import build_import_report

            report = build_import_report(files=validated_files, staging=staging, dry_run=True)
            with tenant_session(factory, tenant_id) as sess:
                batch = sess.get(ImportBatch, batch_id)
                if batch is not None:
                    batch.status = "completed" if staging.error_count == 0 and not staging.has_fatal else "failed"
                    batch.current_stage = "completed" if batch.status == "completed" else "failed"
                    batch.progress_percent = 100
                    batch.total_files = len(validated_files)
                    batch.total_rows = staging.total_canonical_rows
                    batch.accepted_rows = staging.accepted_canonical_rows
                    batch.rejected_rows = staging.rejected_canonical_rows
                    batch.summary_payload = report
                    batch.completed_at = datetime.now(timezone.utc)
            return {"status": "dry_run_completed", "batch_id": str(batch_id), "report": report}

        _update_batch_stage(
            factory,
            tenant_id=tenant_id,
            batch_id=batch_id,
            status="processing",
            stage="committing",
            progress_percent=85,
        )

        # Map safe filenames cleanly for commit_staged_import
        stored_by_safe = {
            vf.safe_filename: stored_map.get(vf.original_filename)
            for vf in validated_files
            if stored_map.get(vf.original_filename) is not None
        }
        with tenant_session(factory, tenant_id) as sess:
            batch = sess.get(ImportBatch, batch_id)
            assert batch is not None
            return commit_staged_import(
                sess,
                tenant_id=tenant_id,
                batch=batch,
                validated_files=validated_files,
                stored_objects=stored_by_safe,  # type: ignore[arg-type]
                staging=staging,
                allow_partial=allow_partial,
            )
    except Exception as exc:
        logger.exception("Ingestion task failed", extra={"batch_id": batch_id_str})
        try:
            _update_batch_stage(
                factory,
                tenant_id=tenant_id,
                batch_id=batch_id,
                status="failed",
                stage="failed",
                progress_percent=100,
                error_message=f"{type(exc).__name__}: {exc}",
            )
        except Exception:
            logger.exception("Failed to record batch failure stage")
        raise


@celery_app.task(name="app.tasks.ingestion.worker_readiness_probe", bind=True, max_retries=2)
def worker_readiness_probe(
    self: Any,
    *,
    fail_once: bool = False,
) -> dict[str, Any]:
    """Harmless non-financial Celery task to verify queue consumption and retry behavior."""
    if fail_once and int(getattr(self.request, "retries", 0)) == 0:
        raise self.retry(exc=RuntimeError("Intentional transient readiness retry check"), countdown=1)
    return {
        "ok": True,
        "task_id": str(getattr(self.request, "id", "")),
        "retries": int(getattr(self.request, "retries", 0)),
        "queue": "ingestion",
    }


@celery_app.task(name="app.tasks.ingestion.ingest_workbook", bind=True)
def ingest_workbook(
    self: Any,
    tenant_id: str,
    batch_id: str,
    dataset_type: str = "Auto-detect",
    allow_partial: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Process an uploaded Excel workbook asynchronously."""
    return _run_ingestion_pipeline(
        tenant_id_str=tenant_id,
        batch_id_str=batch_id,
        mode="workbook",
        dataset_type=dataset_type,
        allow_partial=allow_partial,
        dry_run=dry_run,
    )


@celery_app.task(name="app.tasks.ingestion.ingest_csv", bind=True)
def ingest_csv(
    self: Any,
    tenant_id: str,
    batch_id: str,
    dataset_type: str = "Auto-detect",
    allow_partial: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Process one or more uploaded CSV files asynchronously."""
    return _run_ingestion_pipeline(
        tenant_id_str=tenant_id,
        batch_id_str=batch_id,
        mode="csv",
        dataset_type=dataset_type,
        allow_partial=allow_partial,
        dry_run=dry_run,
    )


@celery_app.task(name="app.tasks.ingestion.validate_import", bind=True)
def validate_import(
    self: Any,
    tenant_id: str,
    batch_id: str,
    dataset_type: str = "Auto-detect",
    mode: str = "workbook",
) -> dict[str, Any]:
    """Run staged validation without committing canonical financial rows."""
    return _run_ingestion_pipeline(
        tenant_id_str=tenant_id,
        batch_id_str=batch_id,
        mode=mode,
        dataset_type=dataset_type,
        dry_run=True,
    )


@celery_app.task(name="app.tasks.ingestion.commit_import", bind=True)
def commit_import(
    self: Any,
    tenant_id: str,
    batch_id: str,
    dataset_type: str = "Auto-detect",
    mode: str = "workbook",
    allow_partial: bool = False,
) -> dict[str, Any]:
    """Validate and commit an import batch inside tenant_session."""
    return _run_ingestion_pipeline(
        tenant_id_str=tenant_id,
        batch_id_str=batch_id,
        mode=mode,
        dataset_type=dataset_type,
        allow_partial=allow_partial,
        dry_run=False,
    )


@celery_app.task(name="app.tasks.ingestion.run_import_reconciliation", bind=True)
def run_import_reconciliation(
    self: Any,
    tenant_id: str,
    batch_id: str,
) -> dict[str, Any]:
    """Record or inspect batch-level reconciliation status for a committed import."""
    cfg = get_settings()
    factory = _get_session_factory(cfg)
    t_uuid = uuid.UUID(tenant_id)
    b_uuid = uuid.UUID(batch_id)
    with tenant_session(factory, t_uuid) as sess:
        existing_run = sess.scalars(
            select(ReconciliationRun).where(
                ReconciliationRun.tenant_id == t_uuid,
                ReconciliationRun.import_batch_id == b_uuid,
            )
        ).first()
        if existing_run is not None:
            return {
                "run_id": str(existing_run.id),
                "status": existing_run.status,
                "matched_count": existing_run.matched_count,
                "unmatched_count": existing_run.unmatched_count,
            }
        run = ReconciliationRun(
            tenant_id=t_uuid,
            import_batch_id=b_uuid,
            run_type="post_import_reconciliation",
            status="completed",
            completed_at=datetime.now(timezone.utc),
        )
        sess.add(run)
        sess.flush()
        return {"run_id": str(run.id), "status": run.status}
