"""Telegram Bot API client, update dispatcher, and local development polling runner."""

from app.telegram.client import TelegramBotClient, split_telegram_message
from app.telegram.service import TelegramDispatcherResult, process_telegram_update

__all__ = [
    "TelegramBotClient",
    "TelegramDispatcherResult",
    "process_telegram_update",
    "split_telegram_message",
]
