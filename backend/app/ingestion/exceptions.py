"""Domain exceptions for the financial ingestion pipeline."""

from __future__ import annotations

from fastapi import status

from app.core.exceptions import AppException


class IngestionError(AppException):
    """Base exception for controlled ingestion pipeline failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "ingestion_error",
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: object = None,
    ) -> None:
        super().__init__(message, code=code, status_code=status_code, details=details)


class FileValidationError(IngestionError):
    """Raised when an uploaded file fails security, format, size, or magic-byte checks."""

    def __init__(self, message: str, *, code: str = "invalid_file", details: object = None) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status.HTTP_400_BAD_REQUEST,
            details=details,
        )


class DatasetDetectionError(IngestionError):
    """Raised when CSV/worksheet mapping is ambiguous or unrecognized."""

    def __init__(self, message: str, *, code: str = "dataset_detection_error", details: object = None) -> None:
        super().__init__(
            message,
            code=code,
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            details=details,
        )


class DuplicateImportError(IngestionError):
    """Raised or caught cleanly when an identical file checksum was already imported."""

    def __init__(self, message: str, *, details: object = None) -> None:
        super().__init__(
            message,
            code="duplicate_import",
            status_code=status.HTTP_409_CONFLICT,
            details=details,
        )
