"""Lightweight HTTPS Telegram Bot API client using httpx with safe splitting & retries."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
TELEGRAM_MAX_MESSAGE_LENGTH = 4096


def split_telegram_message(text: str, max_len: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> list[str]:
    """Split long replies at line or word boundaries without exceeding Telegram's 4096-char limit."""
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    if len(cleaned) <= max_len:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > max_len:
        split_at = remaining.rfind("\n", 0, max_len)
        if split_at <= 0:
            split_at = remaining.rfind(" ", 0, max_len)
        if split_at <= 0:
            split_at = max_len
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


class TelegramBotClient:
    """Server-side Telegram Bot API transport (never logs or leaks TELEGRAM_BOT_TOKEN)."""

    def __init__(
        self,
        settings: Settings,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._injected_client = http_client

    def _require_token(self) -> str:
        if (
            self._settings.telegram_bot_token is None
            or not self._settings.telegram_bot_token.get_secret_value().strip()
        ):
            raise ConfigurationError(
                "Telegram bot is not configured: TELEGRAM_BOT_TOKEN is missing.",
                details={"missing": "TELEGRAM_BOT_TOKEN"},
            )
        return self._settings.telegram_bot_token.get_secret_value().strip()

    def _call_method(
        self,
        method: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float = 15.0,
        retries: int = 2,
    ) -> dict[str, Any]:
        token = self._require_token()
        url = f"{TELEGRAM_API_BASE}/bot{token}/{method}"
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=timeout)
        last_exc: Exception | None = None
        try:
            for attempt in range(retries + 1):
                try:
                    resp = client.post(url, json=payload or {}, timeout=timeout)
                    if resp.status_code >= 500 and attempt < retries:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    data = resp.json() if resp.content else {}
                    if resp.status_code >= 400 or not data.get("ok"):
                        desc = str(data.get("description") or f"HTTP {resp.status_code}")
                        raise ExternalServiceError(
                            f"Telegram API {method} failed: {desc}",
                            details={"method": method, "status_code": resp.status_code},
                        )
                    return data
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < retries:
                        time.sleep(0.5 * (attempt + 1))
                        continue
                    raise ExternalServiceError(
                        f"Telegram API {method} network error ({type(exc).__name__}).",
                        details={"method": method},
                    ) from exc
            raise ExternalServiceError(
                f"Telegram API {method} failed ({type(last_exc).__name__ if last_exc else 'unknown'})."
            )
        finally:
            if own_client:
                client.close()

    def send_message(self, chat_id: int, text: str) -> list[dict[str, Any]]:
        """Send one or more messages cleanly, falling back to plain text on Markdown entity errors."""
        results: list[dict[str, Any]] = []
        for chunk in split_telegram_message(text):
            try:
                res = self._call_method(
                    "sendMessage",
                    payload={"chat_id": chat_id, "text": chunk, "parse_mode": "Markdown"},
                )
            except ExternalServiceError as exc:
                if "parse entities" in exc.message.lower() or "400" in str(exc.details.get("status_code", "")):
                    res = self._call_method("sendMessage", payload={"chat_id": chat_id, "text": chunk})
                else:
                    raise
            results.append(res)
        return results

    def get_updates(self, *, offset: int | None = None, timeout: int = 25) -> list[dict[str, Any]]:
        payload: dict[str, Any] = {"timeout": timeout, "allowed_updates": ["message"]}
        if offset is not None:
            payload["offset"] = offset
        data = self._call_method("getUpdates", payload=payload, timeout=float(timeout + 10), retries=1)
        result = data.get("result")
        return result if isinstance(result, list) else []

    def get_webhook_info(self) -> dict[str, Any]:
        data = self._call_method("getWebhookInfo", payload={}, timeout=10.0, retries=1)
        result = data.get("result")
        return result if isinstance(result, dict) else {}

    def set_webhook(self, url: str, *, secret_token: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"url": url, "allowed_updates": ["message"]}
        if secret_token:
            payload["secret_token"] = secret_token
        return self._call_method("setWebhook", payload=payload, timeout=15.0, retries=1)

    def delete_webhook(self, *, drop_pending_updates: bool = False) -> dict[str, Any]:
        return self._call_method(
            "deleteWebhook",
            payload={"drop_pending_updates": drop_pending_updates},
            timeout=15.0,
            retries=1,
        )

    @staticmethod
    def _resolve_audio_mime_type(file_path: str, content_type: str | None = None) -> str:
        """Map a Telegram file path or HTTP Content-Type header to a valid audio/* MIME type."""
        ext_map = {
            ".oga": "audio/ogg",
            ".ogg": "audio/ogg",
            ".opus": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".mpeg": "audio/mpeg",
            ".wav": "audio/wav",
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".aac": "audio/aac",
            ".flac": "audio/flac",
            ".webm": "audio/webm",
        }
        lower_path = file_path.strip().lower()
        for ext, mime in ext_map.items():
            if lower_path.endswith(ext):
                return mime
        if content_type:
            ct_base = content_type.split(";", 1)[0].strip().lower()
            if ct_base.startswith("audio/"):
                return ct_base
        return "audio/ogg"

    def get_file_bytes(
        self,
        file_id: str,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> tuple[bytes, str]:
        """Download a Telegram voice/audio file and return (bytes, resolved_audio_mime_type)."""
        token = self._require_token()
        info_resp = self._call_method("getFile", payload={"file_id": file_id}, timeout=15.0, retries=1)
        file_obj = info_resp.get("result") or {}
        file_path = str(file_obj.get("file_path") or "").strip()
        file_size = int(file_obj.get("file_size") or 0)
        if not file_path:
            raise ExternalServiceError("Telegram getFile returned no file_path.")
        if file_size > max_bytes:
            raise ExternalServiceError(
                f"Voice/audio file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
            )

        download_url = f"{TELEGRAM_API_BASE}/file/bot{token}/{file_path.lstrip('/')}"
        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=30.0)
        try:
            resp = client.get(download_url, timeout=30.0)
            if resp.status_code >= 400:
                raise ExternalServiceError(
                    f"Telegram file download failed (HTTP {resp.status_code}).",
                    details={"status_code": resp.status_code},
                )
            content = resp.content
            if len(content) > max_bytes:
                raise ExternalServiceError(
                    f"Voice/audio file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB)."
                )
            if not content:
                raise ExternalServiceError("Telegram voice/audio file was empty.")
            resolved_mime = self._resolve_audio_mime_type(file_path, resp.headers.get("content-type"))
            return content, resolved_mime
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ExternalServiceError(
                f"Telegram file download network error ({type(exc).__name__})."
            ) from exc
        finally:
            if own_client:
                client.close()

    def send_document(
        self,
        chat_id: int,
        filename: str,
        document_bytes: bytes,
        *,
        caption: str | None = None,
    ) -> dict[str, Any]:
        """Upload and send a PDF or document attachment to a Telegram chat."""
        token = self._require_token()
        url = f"{TELEGRAM_API_BASE}/bot{token}/sendDocument"
        data_fields: dict[str, str] = {"chat_id": str(chat_id)}
        if caption:
            data_fields["caption"] = caption[:1024]

        own_client = self._injected_client is None
        client = self._injected_client or httpx.Client(timeout=30.0)
        try:
            for attempt in range(2):
                try:
                    resp = client.post(
                        url,
                        data=data_fields,
                        files={"document": (filename, document_bytes, "application/pdf")},
                        timeout=30.0,
                    )
                    if resp.status_code >= 500 and attempt == 0:
                        time.sleep(0.5)
                        continue
                    parsed = resp.json() if resp.content else {}
                    if resp.status_code >= 400 or not parsed.get("ok"):
                        desc = str(parsed.get("description") or f"HTTP {resp.status_code}")
                        raise ExternalServiceError(
                            f"Telegram sendDocument failed: {desc}",
                            details={"method": "sendDocument", "status_code": resp.status_code},
                        )
                    return parsed
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    if attempt == 0:
                        time.sleep(0.5)
                        continue
                    raise ExternalServiceError(
                        f"Telegram sendDocument network error ({type(exc).__name__})."
                    ) from exc
            raise ExternalServiceError("Telegram sendDocument failed.")
        finally:
            if own_client:
                client.close()
