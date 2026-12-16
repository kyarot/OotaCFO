"""Production-ready Telegram webhook receiver with constant-time secret token verification."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Body, Header, Request, status

from app.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, ConfigurationError
from app.database.connection import create_db_engine, create_session_factory
from app.telegram.service import process_telegram_update

router = APIRouter(prefix="/telegram", tags=["telegram"])


@router.post("/webhook", status_code=status.HTTP_200_OK)
def telegram_webhook(
    request: Request,
    payload: dict[str, Any] = Body(...),
    x_telegram_bot_api_secret_token: str | None = Header(
        default=None,
        alias="X-Telegram-Bot-Api-Secret-Token",
    ),
) -> dict[str, Any]:
    """Receive Telegram Bot API updates after validating X-Telegram-Bot-Api-Secret-Token."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    if settings.telegram_webhook_secret is None:
        raise ConfigurationError("TELEGRAM_WEBHOOK_SECRET is not configured on the server.")

    expected = settings.telegram_webhook_secret.get_secret_value()
    if not x_telegram_bot_api_secret_token or not hmac.compare_digest(
        x_telegram_bot_api_secret_token, expected
    ):
        raise AuthenticationError("Invalid or missing Telegram webhook secret token.")

    session_factory = getattr(request.app.state, "db_session_factory", None)
    if session_factory is None:
        session_factory = create_session_factory(create_db_engine(settings))
    if session_factory is None:
        raise ConfigurationError("Database is not configured on the server.")
    tg_client = getattr(request.app.state, "telegram_client", None)
    ai_client = getattr(request.app.state, "ai_client", None)

    result = process_telegram_update(
        payload,
        settings=settings,
        session_factory=session_factory,
        telegram_client=tg_client,
        ai_client=ai_client,
        send_reply=True,
    )
    return {
        "ok": True,
        "status": result.status,
        "intent": result.intent,
    }
