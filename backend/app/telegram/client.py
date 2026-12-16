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
