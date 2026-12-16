"""Shared Telegram command & conversational financial Q&A dispatcher."""

from __future__ import annotations

import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.gemini_client import FinancialAIClient, PriorQueryContext
from app.analytics.response_renderer import answer_financial_question, help_message_text
from app.config import Settings
from app.database.tenant_context import tenant_session
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    CateringInvoice,
    DailySale,
    ImportBatch,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    Tenant,
    Vendor,
)
from app.telegram.client import TelegramBotClient

_MAX_SEEN_UPDATES = 1000
_MAX_HISTORY_TURNS = 6
_seen_updates: OrderedDict[int, None] = OrderedDict()


@dataclass
class ConversationContextState:
    """Isolated per-(tenant, chat, user) conversational and structured financial context."""

    history: list[dict[str, str]] = field(default_factory=list)
    prior_context: PriorQueryContext | None = None


_chat_contexts: dict[tuple[uuid.UUID, int, int], ConversationContextState] = {}


def reset_telegram_runtime_state() -> None:
    """Clear in-memory update deduplication and chat contexts (used in unit tests)."""
    _seen_updates.clear()
    _chat_contexts.clear()


@dataclass
class TelegramDispatcherResult:
    """Outcome of handling a single Telegram Update payload."""

    status: str  # "processed" | "duplicate_ignored" | "ignored" | "unauthorized" | "denied_non_private"
    reply_text: str | None = None
    chat_id: int | None = None
    intent: str | None = None


def _resolve_demo_tenant(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> uuid.UUID | None:
    """Resolve authenticated fixed tenant for prototype Telegram interaction."""
    if settings.telegram_demo_tenant_id is not None:
        return settings.telegram_demo_tenant_id

    with session_factory() as sess:
        tenants = sess.scalars(select(Tenant.id).where(Tenant.status == "active")).all()
        if len(tenants) == 1:
            return tenants[0]
    return None


def _build_status_text(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    settings: Settings,
) -> str:
    """Return read-only tenant financial coverage & configuration status for /status."""
    with tenant_session(session_factory, tenant_id) as sess:
        counts = {
            "Outlets": sess.scalar(select(func.count(Outlet.id)).where(Outlet.tenant_id == tenant_id)) or 0,
            "Daily sales": sess.scalar(select(func.count(DailySale.id)).where(DailySale.tenant_id == tenant_id)) or 0,
            "Catering invoices": sess.scalar(select(func.count(CateringInvoice.id)).where(CateringInvoice.tenant_id == tenant_id)) or 0,
            "Aggregator payouts": sess.scalar(select(func.count(AggregatorSettlement.id)).where(AggregatorSettlement.tenant_id == tenant_id)) or 0,
            "Vendors": sess.scalar(select(func.count(Vendor.id)).where(Vendor.tenant_id == tenant_id)) or 0,
            "Purchase invoices": sess.scalar(select(func.count(PurchaseInvoice.id)).where(PurchaseInvoice.tenant_id == tenant_id)) or 0,
            "Petty cash": sess.scalar(select(func.count(PettyCashTransaction.id)).where(PettyCashTransaction.tenant_id == tenant_id)) or 0,
            "Cash-UPI variances": sess.scalar(select(func.count(CashUpiVariance.id)).where(CashUpiVariance.tenant_id == tenant_id)) or 0,
            "Bank transactions": sess.scalar(select(func.count(BankTransaction.id)).where(BankTransaction.tenant_id == tenant_id)) or 0,
        }
        latest_batch = sess.scalars(
            select(ImportBatch)
            .where(
                ImportBatch.tenant_id == tenant_id,
                ImportBatch.status.in_(("completed", "completed_with_errors")),
            )
            .order_by(ImportBatch.completed_at.desc())
            .limit(1)
        ).first()

    lines = ["*Oota CFO — Data & System Status*"]
    for label, cnt in counts.items():
        lines.append(f"• {label}: {cnt} row(s)")
    if latest_batch and latest_batch.completed_at:
        lines.append(f"• Latest committed import: {latest_batch.completed_at.date().isoformat()}")
    else:
        lines.append("• Latest committed import: None yet (upload & commit CSVs on web UI first)")
    gemini_ok = bool(settings.gemini_api_key and settings.gemini_model)
    lines.append(f"• Gemini planner: {'Ready' if gemini_ok else 'Missing GEMINI_API_KEY or GEMINI_MODEL'}")
    return "\n".join(lines)


def _record_seen_update(update_id: int) -> bool:
    """Return True if update_id is already processed; otherwise record and prune FIFO."""
    if update_id in _seen_updates:
        return True
    _seen_updates[update_id] = None
    while len(_seen_updates) > _MAX_SEEN_UPDATES:
        _seen_updates.popitem(last=False)
    return False


def process_telegram_update(
    update: dict[str, Any],
    *,
    settings: Settings,
    session_factory: sessionmaker[Session],
    telegram_client: TelegramBotClient | None = None,
    ai_client: FinancialAIClient | None = None,
    send_reply: bool = True,
) -> TelegramDispatcherResult:
    """Validate authorization, route command/question, and optionally send reply."""
    update_id = update.get("update_id")
    if isinstance(update_id, int) and _record_seen_update(update_id):
        return TelegramDispatcherResult(status="duplicate_ignored")

    message = update.get("message")
    if not isinstance(message, dict):
        return TelegramDispatcherResult(status="ignored")

    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    chat_type = chat.get("type")
    sender = message.get("from") or {}
    sender_id = sender.get("id")

    if not isinstance(chat_id, int) or not isinstance(sender_id, int):
        return TelegramDispatcherResult(status="ignored")

    # Enforce private 1-on-1 chats only so business financials cannot leak into groups
    if chat_type != "private":
        return TelegramDispatcherResult(status="denied_non_private", chat_id=chat_id)

    client = telegram_client or TelegramBotClient(settings)

    def _emit(text: str) -> None:
        if send_reply:
            client.send_message(chat_id, text)

    # Strict numeric user-ID allowlist check
    allowed_ids = settings.telegram_allowed_user_ids
    if not allowed_ids or sender_id not in allowed_ids:
        denial_msg = (
            "Access restricted to authorized Oota CFO users.\n"
            f"Your numeric Telegram user ID is `{sender_id}`.\n"
            "Ask the administrator to add this ID to `TELEGRAM_ALLOWED_USER_IDS` in backend/.env."
        )
        _emit(denial_msg)
        return TelegramDispatcherResult(
            status="unauthorized",
            reply_text=denial_msg,
            chat_id=chat_id,
        )

    tenant_id = _resolve_demo_tenant(session_factory, settings)
    if tenant_id is None:
        err_msg = "Tenant context is not configured (`TELEGRAM_DEMO_TENANT_ID` missing or ambiguous)."
        _emit(err_msg)
        return TelegramDispatcherResult(status="processed", reply_text=err_msg, chat_id=chat_id, intent="error")

    raw_text = (message.get("text") or "").strip()
    if not raw_text:
        if "voice" in message or "audio" in message:
            reply = "Please send your financial question as a text message (voice transcription is not enabled in this local prototype)."
        else:
            reply = "Please send a text financial question or type /help."
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="ignored")

    cmd = raw_text.split()[0].lower()
    if cmd.startswith("/start") or cmd.startswith("/help"):
        reply = help_message_text()
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="help")

    if cmd.startswith("/status"):
        reply = _build_status_text(session_factory, tenant_id, settings)
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="status")

    ctx_key = (tenant_id, chat_id, sender_id)
    if cmd.startswith("/reset") or cmd.startswith("/clear"):
        _chat_contexts.pop(ctx_key, None)
        reply = "Conversation context cleared. Ask a new financial question anytime."
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="reset")

    ctx_state = _chat_contexts.get(ctx_key) or ConversationContextState()
    history = list(ctx_state.history)
    ans = answer_financial_question(
        raw_text,
        session_factory=session_factory,
        tenant_id=tenant_id,
        settings=settings,
        history=history,
        prior_context=ctx_state.prior_context,
        ai_client=ai_client,
    )

    updated_hist = [*history, {"role": "user", "text": raw_text}, {"role": "assistant", "text": ans.reply_text}]
    next_prior = ctx_state.prior_context
    if ans.status == "ok" and ans.executed_plan is not None and ans.executed_result is not None:
        next_prior = PriorQueryContext(
            question=raw_text,
            plan=ans.executed_plan,
            result=ans.executed_result,
        )
    _chat_contexts[ctx_key] = ConversationContextState(
        history=updated_hist[-_MAX_HISTORY_TURNS:],
        prior_context=next_prior,
    )

    _emit(ans.reply_text)
    return TelegramDispatcherResult(
        status="processed",
        reply_text=ans.reply_text,
        chat_id=chat_id,
        intent=ans.intent,
    )
