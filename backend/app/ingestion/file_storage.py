"""Private Supabase Storage client for raw financial import retention."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError

DEFAULT_IMPORT_BUCKET = "financial-imports"
DEFAULT_BUCKET_SIZE_LIMIT_BYTES = 25 * 1024 * 1024  # 25 MiB
CONTENT_TYPE_BY_EXTENSION: dict[str, str] = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
}
ALLOWED_STORAGE_MIME_TYPES: tuple[str, ...] = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
    "text/csv",
    "application/csv",
)


def content_type_for_filename(filename: str) -> str:
    """Resolve canonical spreadsheet MIME type from sanitized file extension."""
    _, ext = os.path.splitext((filename or "").lower())
    return CONTENT_TYPE_BY_EXTENSION.get(ext, "application/octet-stream")


@dataclass(frozen=True)
class StoredFileObject:
    """Pointer to a privately stored raw import file in Supabase Storage."""

    bucket: str
    path: str
    sha256: str
    size_bytes: int
    uploaded_at: datetime


class SupabaseFileStorage:
    """Server-side-only Supabase Storage wrapper enforcing private bucket layout."""

    def __init__(
        self,
        settings: Settings,
        *,
        bucket: str = DEFAULT_IMPORT_BUCKET,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self.bucket = bucket
        self._injected_client = http_client

    def _credentials(self) -> tuple[str, str]:
        if not self._settings.supabase_url or self._settings.supabase_secret_key is None:
            raise ConfigurationError(
                "Supabase Storage requires SUPABASE_URL and SUPABASE_SECRET_KEY.",
                details={"bucket": self.bucket},
            )
        return (
            self._settings.supabase_url.rstrip("/"),
            self._settings.supabase_secret_key.get_secret_value(),
        )

    @staticmethod
    def build_object_path(
        tenant_id: uuid.UUID,
        import_batch_id: uuid.UUID,
        safe_filename: str,
    ) -> str:
        """Build deterministic tenant-scoped object path inside private bucket."""
        clean_name = os.path.basename((safe_filename or "").replace("\\", "/")).strip()
        if not clean_name or clean_name in (".", "..") or ".." in clean_name:
            raise ExternalServiceError("Unsafe filename rejected for object storage path.")
        return f"{tenant_id}/{import_batch_id}/{clean_name}"

    def _headers(self, secret_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {secret_key}",
            "apikey": secret_key,
        }

    def check_bucket_private(self) -> dict[str, Any]:
        """Inspect Supabase Storage and confirm whether the private bucket exists."""
        base_url, secret_key = self._credentials()
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=10.0)
        try:
            resp = client.get(
                f"{base_url}/storage/v1/bucket/{self.bucket}",
                headers=self._headers(secret_key),
            )
            if resp.status_code == 404 or (
                resp.status_code == 400 and ("Bucket not found" in resp.text or "NoSuchBucket" in resp.text)
            ):
                return {
                    "exists": False,
                    "private": False,
                    "bucket": self.bucket,
                    "detail": f"Bucket '{self.bucket}' does not exist in Supabase Storage.",
                }
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Failed to verify Supabase Storage bucket '{self.bucket}' (HTTP {resp.status_code})."
                )
            payload = resp.json()
            is_public = bool(payload.get("public", True))
            return {
                "exists": True,
                "private": not is_public,
                "bucket": self.bucket,
                "public": is_public,
                "file_size_limit": payload.get("file_size_limit"),
                "allowed_mime_types": payload.get("allowed_mime_types"),
            }
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Supabase Storage connection error: {type(exc).__name__}") from exc
        finally:
            if own_client:
                client.close()

    def ensure_private_bucket(
        self,
        *,
        file_size_limit: int = DEFAULT_BUCKET_SIZE_LIMIT_BYTES,
        allowed_mime_types: tuple[str, ...] = ALLOWED_STORAGE_MIME_TYPES,
    ) -> dict[str, Any]:
        """Create the private import bucket with size and MIME restrictions if missing."""
        status = self.check_bucket_private()
        if status["exists"]:
            if not status["private"]:
                raise ConfigurationError(
                    f"Existing bucket '{self.bucket}' is public; private bucket required.",
                    details=status,
                )
            return status

        base_url, secret_key = self._credentials()
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=15.0)
        try:
            resp = client.post(
                f"{base_url}/storage/v1/bucket",
                headers={**self._headers(secret_key), "Content-Type": "application/json"},
                json={
                    "id": self.bucket,
                    "name": self.bucket,
                    "public": False,
                    "file_size_limit": file_size_limit,
                    "allowed_mime_types": list(allowed_mime_types),
                },
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Failed to create private Supabase Storage bucket '{self.bucket}' (HTTP {resp.status_code})."
                )
            return self.check_bucket_private()
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Supabase Storage bucket creation error: {type(exc).__name__}") from exc
        finally:
            if own_client:
                client.close()

    def upload_raw_file(
        self,
        *,
        tenant_id: uuid.UUID,
        import_batch_id: uuid.UUID,
        safe_filename: str,
        content: bytes,
        sha256: str,
        content_type: str = "application/octet-stream",
    ) -> StoredFileObject:
        """Upload raw bytes to private tenant-scoped Supabase Storage without public URLs."""
        bucket_status = self.check_bucket_private()
        if not bucket_status["exists"]:
            raise ConfigurationError(
                f"Private Supabase Storage bucket '{self.bucket}' is missing. "
                "Approve and provision the private bucket before committing live imports.",
                details=bucket_status,
            )
        if not bucket_status["private"]:
            raise ConfigurationError(
                f"Supabase Storage bucket '{self.bucket}' must be private (public=False).",
                details=bucket_status,
            )

        base_url, secret_key = self._credentials()
        object_path = self.build_object_path(tenant_id, import_batch_id, safe_filename)
        resolved_content_type = (
            content_type_for_filename(safe_filename)
            if not content_type or content_type == "application/octet-stream"
            else content_type
        )
        headers = {
            **self._headers(secret_key),
            "Content-Type": resolved_content_type,
            "x-upsert": "false",
            "x-amz-meta-sha256": sha256,
            "x-amz-meta-import-batch-id": str(import_batch_id),
        }

        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=30.0)
        try:
            resp = client.post(
                f"{base_url}/storage/v1/object/{self.bucket}/{object_path}",
                headers=headers,
                content=content,
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Failed to upload '{safe_filename}' to Supabase Storage (HTTP {resp.status_code})."
                )
            return StoredFileObject(
                bucket=self.bucket,
                path=object_path,
                sha256=sha256,
                size_bytes=len(content),
                uploaded_at=datetime.now(timezone.utc),
            )
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Supabase Storage upload error: {type(exc).__name__}") from exc
        finally:
            if own_client:
                client.close()

    def download_raw_file(self, *, object_path: str) -> bytes:
        """Download raw file bytes from private Supabase Storage using server credentials."""
        base_url, secret_key = self._credentials()
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=30.0)
        try:
            resp = client.get(
                f"{base_url}/storage/v1/object/{self.bucket}/{object_path.lstrip('/')}",
                headers=self._headers(secret_key),
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Failed to download stored object '{object_path}' (HTTP {resp.status_code})."
                )
            return resp.content
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Supabase Storage download error: {type(exc).__name__}") from exc
        finally:
            if own_client:
                client.close()

    def delete_object(self, *, object_path: str) -> None:
        """Delete a stored object (used for cleaning up non-production readiness probes)."""
        base_url, secret_key = self._credentials()
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=15.0)
        try:
            resp = client.delete(
                f"{base_url}/storage/v1/object/{self.bucket}/{object_path.lstrip('/')}",
                headers=self._headers(secret_key),
            )
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Failed to delete stored object '{object_path}' (HTTP {resp.status_code})."
                )
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"Supabase Storage delete error: {type(exc).__name__}") from exc
        finally:
            if own_client:
                client.close()
