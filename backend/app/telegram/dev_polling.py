"""Local development Telegram Bot polling runner (`python -m app.telegram.dev_polling`)."""

from __future__ import annotations

import logging
import signal
import sys
import time

from app.config import get_settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.core.logging import configure_logging
from app.database.connection import create_db_engine, create_session_factory
from app.telegram.client import TelegramBotClient
from app.telegram.service import process_telegram_update

logger = logging.getLogger(__name__)


def run_polling_loop() -> int:
    """Run synchronous getUpdates long polling for local testing without exposing localhost."""
    settings = get_settings()
    configure_logging(settings.log_level)

    if settings.telegram_bot_token is None:
        logger.error("TELEGRAM_BOT_TOKEN is not configured in backend/.env. Aborting polling.")
        return 1
    if settings.database_url is None:
        logger.error("DATABASE_URL is not configured in backend/.env. Aborting polling.")
        return 1

    client = TelegramBotClient(settings)
    try:
        webhook_info = client.get_webhook_info()
    except (ConfigurationError, ExternalServiceError) as exc:
        logger.error("Failed to inspect Telegram webhook status: %s", exc.message)
        return 1

    active_url = str(webhook_info.get("url") or "").strip()
    if active_url:
        logger.error(
            "An active Telegram webhook is already configured (%s). "
            "Remove it manually if you intend to use getUpdates polling.",
            active_url,
        )
        return 1

    session_factory = create_session_factory(create_db_engine(settings))
    if session_factory is None:
        logger.error("Failed to create database session factory. Check DATABASE_URL.")
        return 1
    stop_requested = False

    def _handle_stop(signum: int, _frame: object) -> None:
        nonlocal stop_requested
        logger.info("Received signal %s; shutting down Telegram polling loop cleanly.", signum)
        stop_requested = True

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    logger.info("Starting Oota CFO Telegram local polling loop (tenant=%s)...", settings.telegram_demo_tenant_id)
    offset: int | None = None
    backoff = 1.0

    while not stop_requested:
        try:
            updates = client.get_updates(offset=offset, timeout=25)
            backoff = 1.0
            for update in updates:
                uid = update.get("update_id")
                if isinstance(uid, int):
                    offset = uid + 1
                process_telegram_update(
                    update,
                    settings=settings,
                    session_factory=session_factory,
                    telegram_client=client,
                    send_reply=True,
                )
        except Exception as exc:
            if stop_requested:
                break
            logger.warning("Telegram polling transient error (%s); backing off %.1fs", type(exc).__name__, backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 30.0)

    logger.info("Telegram polling stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(run_polling_loop())
