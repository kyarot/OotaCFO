"""Oota CFO financial Excel/CSV ingestion package."""

from app.ingestion.dataset_detector import DatasetKind, resolve_explicit_dataset_type
from app.ingestion.exceptions import (
    DatasetDetectionError,
    DuplicateImportError,
    FileValidationError,
    IngestionError,
)
from app.ingestion.file_storage import DEFAULT_IMPORT_BUCKET, SupabaseFileStorage
from app.ingestion.file_validator import ValidatedUploadFile, validate_uploaded_file
from app.ingestion.import_report import build_import_report, render_markdown_dry_run_report
from app.ingestion.import_service import (
    check_duplicate_and_conflicts,
    commit_staged_import,
    parse_and_stage_uploads,
    run_dry_run,
)

__all__ = [
    "DEFAULT_IMPORT_BUCKET",
    "DatasetDetectionError",
    "DatasetKind",
    "DuplicateImportError",
    "FileValidationError",
    "IngestionError",
    "SupabaseFileStorage",
    "ValidatedUploadFile",
    "build_import_report",
    "check_duplicate_and_conflicts",
    "commit_staged_import",
    "parse_and_stage_uploads",
    "render_markdown_dry_run_report",
    "resolve_explicit_dataset_type",
    "run_dry_run",
    "validate_uploaded_file",
]
