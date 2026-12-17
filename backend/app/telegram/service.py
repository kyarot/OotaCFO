"""Shared Telegram command & conversational financial Q&A dispatcher."""

from __future__ import annotations

import json
import logging
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.analytics.digest_service import build_cfo_digest
from app.analytics.gemini_client import (
    FinancialAIClient,
    GeminiFinancialClient,
    PriorQueryContext,
)
from app.analytics.metrics_registry import METRICS_REGISTRY
from app.analytics.pdf_report import build_executive_pdf_report
from app.analytics.query_executor import DataCoverage, MetricExecutionResult
from app.analytics.query_plan import FinancialQueryPlan
from app.analytics.response_renderer import (
    answer_financial_question,
    build_audit_proof_text,
    help_message_text,
)
from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.database.tenant_context import tenant_session
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    CateringInvoice,
    ConversationSession,
    DailySale,
    ImportBatch,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    Tenant,
    Vendor,
)
from app.telegram.client import TelegramBotClient

logger = logging.getLogger(__name__)

_MAX_SEEN_UPDATES = 1000
_MAX_HISTORY_TURNS = 6
_CONTEXT_SCHEMA_VERSION = 1
_seen_updates: OrderedDict[int, None] = OrderedDict()


@dataclass
class ConversationContextState:
    """Isolated per-(tenant, chat, user) conversational and structured financial context."""

    history: list[dict[str, str]] = field(default_factory=list)
    prior_context: PriorQueryContext | None = None
    active_domain: str | None = None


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


def _json_safe(value: Any) -> Any:
    """Recursively convert Decimal, date/datetime, and UUID into JSON-serializable primitives."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _serialize_prior_context(ctx: PriorQueryContext | None) -> dict[str, Any] | None:
    if ctx is None:
        return None
    return {
        "schema_version": _CONTEXT_SCHEMA_VERSION,
        "question": ctx.question,
        "plan": _json_safe(ctx.plan.model_dump(mode="json")),
        "result": _json_safe(ctx.result.to_dict()),
        "summary_notes": _json_safe(ctx.summary_notes),
    }


def _deserialize_prior_context(raw: dict[str, Any] | None) -> PriorQueryContext | None:
    if not isinstance(raw, dict) or raw.get("schema_version") != _CONTEXT_SCHEMA_VERSION:
        return None
    try:
        plan = FinancialQueryPlan.model_validate(raw["plan"])
        raw_res = raw["result"]
        coverage_items = [
            DataCoverage(
                table_name=str(c["table_name"]),
                total_rows_in_tenant=int(c.get("total_rows_in_tenant", 0)),
                matched_rows=int(c.get("matched_rows", 0)),
                min_date=c.get("min_date"),
                max_date=c.get("max_date"),
            )
            for c in raw_res.get("coverage", [])
            if isinstance(c, dict) and c.get("table_name")
        ]
        result = MetricExecutionResult(
            metric_id=str(raw_res["metric_id"]),
            display_name=str(raw_res.get("display_name", raw_res["metric_id"])),
            status=str(raw_res.get("status", "ok")),
            summary=dict(raw_res.get("summary") or {}),
            rows=list(raw_res.get("rows") or []),
            coverage=coverage_items,
            assumptions=list(raw_res.get("assumptions") or []),
            empty_reason=raw_res.get("empty_reason"),
            metadata=dict(raw_res.get("metadata") or {}),
        )
        notes = dict(raw.get("summary_notes") or {})
        return PriorQueryContext(
            question=str(raw.get("question", "")),
            plan=plan,
            result=result,
            summary_notes=notes,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Ignoring malformed persisted conversation prior_context: %s", exc)
        return None


def _infer_domain(plan: FinancialQueryPlan, fallback: str | None = None) -> str | None:
    if plan.intent in {"hypothetical_followup", "hypothetical_scenario_query"}:
        return plan.hypothetical_domain or fallback
    if plan.intent == "payment_budget_plan":
        return "vendor"
    if plan.metric_id:
        m = METRICS_REGISTRY.get(plan.metric_id)
        if m:
            if m.metric_id.startswith(("vendor_", "purchase_")) or "vendor" in m.metric_id:
                return "vendor"
            if "aggregator" in m.metric_id:
                return "aggregator"
            if "bank" in m.metric_id:
                return "banking"
            if "petty_cash" in m.metric_id or "variance" in m.metric_id:
                return "controls"
            return "sales"
    return fallback


def _load_conversation_state(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    chat_id: int,
    sender_id: int,
) -> ConversationContextState:
    """Load isolated conversation memory from PostgreSQL (falling back to cache if needed)."""
    ctx_key = (tenant_id, chat_id, sender_id)
    with tenant_session(session_factory, tenant_id) as sess:
        row = sess.scalars(
            select(ConversationSession).where(
                ConversationSession.tenant_id == tenant_id,
                ConversationSession.chat_id == chat_id,
                ConversationSession.sender_id == sender_id,
            )
        ).first()
        if row is not None:
            raw_hist = row.history_json if isinstance(row.history_json, list) else []
            history = [
                {"role": str(item.get("role", "")), "text": str(item.get("text", ""))}
                for item in raw_hist[-_MAX_HISTORY_TURNS:]
                if isinstance(item, dict) and item.get("role") and item.get("text")
            ]
            prior_ctx = _deserialize_prior_context(row.prior_context_json)
            state = ConversationContextState(
                history=history,
                prior_context=prior_ctx,
                active_domain=row.active_domain,
            )
            _chat_contexts[ctx_key] = state
            return state
    return _chat_contexts.get(ctx_key) or ConversationContextState()


def _save_conversation_state(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    chat_id: int,
    sender_id: int,
    state: ConversationContextState,
) -> None:
    """Persist bounded conversation history and validated structured context to PostgreSQL."""
    ctx_key = (tenant_id, chat_id, sender_id)
    _chat_contexts[ctx_key] = state
    bounded_history = _json_safe(state.history[-_MAX_HISTORY_TURNS:])
    serialized_prior = _serialize_prior_context(state.prior_context)
    # Ensure round-trip JSON compatibility even for SQLite JSON columns
    if serialized_prior is not None:
        serialized_prior = json.loads(json.dumps(serialized_prior))

    with tenant_session(session_factory, tenant_id) as sess:
        row = sess.scalars(
            select(ConversationSession).where(
                ConversationSession.tenant_id == tenant_id,
                ConversationSession.chat_id == chat_id,
                ConversationSession.sender_id == sender_id,
            )
        ).first()
        if row is None:
            row = ConversationSession(
                tenant_id=tenant_id,
                chat_id=chat_id,
                sender_id=sender_id,
                schema_version=_CONTEXT_SCHEMA_VERSION,
                active_domain=state.active_domain,
                history_json=bounded_history,
                prior_context_json=serialized_prior,
                reset_count=0,
            )
            sess.add(row)
        else:
            row.schema_version = _CONTEXT_SCHEMA_VERSION
            row.active_domain = state.active_domain
            row.history_json = bounded_history
            row.prior_context_json = serialized_prior


def _reset_conversation_state(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    chat_id: int,
    sender_id: int,
) -> None:
    """Clear structured context and chat history in DB without issuing DELETE (respects oota_app_role)."""
    ctx_key = (tenant_id, chat_id, sender_id)
    _chat_contexts.pop(ctx_key, None)
    with tenant_session(session_factory, tenant_id) as sess:
        row = sess.scalars(
            select(ConversationSession).where(
                ConversationSession.tenant_id == tenant_id,
                ConversationSession.chat_id == chat_id,
                ConversationSession.sender_id == sender_id,
            )
        ).first()
        if row is not None:
            row.history_json = []
            row.prior_context_json = None
            row.active_domain = None
            row.reset_count = (row.reset_count or 0) + 1


def _resolve_demo_tenant(
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> uuid.UUID | None:
    """Resolve authenticated fixed tenant for prototype Telegram interaction."""
    if settings.telegram_demo_tenant_id is not None:
        return settings.telegram_demo_tenant_id

    with session_factory() as sess:
        tenants = sess.scalars(select(Tenant.id).where(Tenant.is_active.is_(True))).all()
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

    # Strict numeric user-ID allowlist check (can be opened via TELEGRAM_ALLOW_ALL_USERS=true for private chats)
    if not settings.telegram_allow_all_users:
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
    voice_prefix = ""
    if not raw_text:
        voice_obj = message.get("voice") or message.get("audio")
        if isinstance(voice_obj, dict) and voice_obj.get("file_id"):
            try:
                audio_bytes, fetched_mime = client.get_file_bytes(str(voice_obj["file_id"]))
                declared_mime = str(voice_obj.get("mime_type") or "").strip().lower()
                raw_mime = declared_mime if declared_mime.startswith("audio/") else fetched_mime
                mime_type = GeminiFinancialClient.normalize_audio_mime_type(raw_mime, audio_bytes)
                transcriber: Any = (
                    ai_client
                    if (ai_client is not None and hasattr(ai_client, "transcribe_voice_question"))
                    else GeminiFinancialClient(settings)
                )
                transcript = transcriber.transcribe_voice_question(audio_bytes, mime_type=mime_type).strip()
                if not transcript:
                    raise ValueError("Empty transcription returned.")
                raw_text = transcript
                voice_prefix = f'_Heard: "{transcript}"_\n\n'
            except (ExternalServiceError, ConfigurationError, ValueError) as exc:
                err_reply = f"Sorry, I couldn't transcribe that voice note cleanly ({exc}). Please try speaking clearly or type your question."
                _emit(err_reply)
                return TelegramDispatcherResult(
                    status="processed",
                    reply_text=err_reply,
                    chat_id=chat_id,
                    intent="voice_error",
                )
        else:
            reply = "Please send a text or voice financial question, or type /help."
            _emit(reply)
            return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="ignored")

    parts = raw_text.split()
    cmd = parts[0].lower()
    if cmd.startswith("/start") or cmd.startswith("/help"):
        reply = help_message_text()
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="help")

    if cmd.startswith("/status"):
        reply = _build_status_text(session_factory, tenant_id, settings)
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="status")

    if cmd.startswith("/reset") or cmd.startswith("/clear"):
        _reset_conversation_state(session_factory, tenant_id, chat_id, sender_id)
        reply = "Fresh slate! I've cleared our earlier context — what would you like to check next?"
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="reset")

    if cmd.startswith("/digest"):
        reply = build_cfo_digest(session_factory, tenant_id)
        _emit(reply)
        return TelegramDispatcherResult(status="processed", reply_text=reply, chat_id=chat_id, intent="digest")

    if cmd.startswith("/proof"):
        ctx_state = _load_conversation_state(session_factory, tenant_id, chat_id, sender_id)
        reply = build_audit_proof_text(ctx_state.prior_context)
        _emit(reply)
        return TelegramDispatcherResult(
            status="processed",
            reply_text=reply,
            chat_id=chat_id,
            intent="audit_proof_query",
        )

    if cmd.startswith("/report"):
        month_arg = parts[1].strip() if len(parts) > 1 else None
        try:
            pdf_bytes, filename, caption = build_executive_pdf_report(
                session_factory,
                tenant_id,
                month_arg=month_arg,
            )
        except ValueError:
            err_reply = "Invalid month format for /report. Use `/report` or `/report YYYY-MM` (for example, `/report 2026-10`)."
            _emit(err_reply)
            return TelegramDispatcherResult(
                status="processed",
                reply_text=err_reply,
                chat_id=chat_id,
                intent="pdf_report_error",
            )
        if send_reply:
            client.send_document(chat_id, filename, pdf_bytes, caption=caption)
        return TelegramDispatcherResult(
            status="processed",
            reply_text=caption,
            chat_id=chat_id,
            intent="pdf_report",
        )

    ctx_state = _load_conversation_state(session_factory, tenant_id, chat_id, sender_id)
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
    next_domain = ctx_state.active_domain

    if (
        ans.status == "ok"
        and ans.intent != "audit_proof_query"
        and ans.executed_plan is not None
        and ans.executed_result is not None
    ):
        inferred_domain = _infer_domain(ans.executed_plan, fallback=next_domain)
        if next_domain and inferred_domain and inferred_domain != next_domain:
            # Prune stale cross-domain turns so Gemini only sees current domain dialogue
            updated_hist = [{"role": "user", "text": raw_text}, {"role": "assistant", "text": ans.reply_text}]
        next_domain = inferred_domain
        next_prior = PriorQueryContext(
            question=raw_text,
            plan=ans.executed_plan,
            result=ans.executed_result,
        )

    new_state = ConversationContextState(
        history=updated_hist[-_MAX_HISTORY_TURNS:],
        prior_context=next_prior,
        active_domain=next_domain,
    )
    _save_conversation_state(session_factory, tenant_id, chat_id, sender_id, new_state)

    final_reply = f"{voice_prefix}{ans.reply_text}" if voice_prefix else ans.reply_text
    _emit(final_reply)
    return TelegramDispatcherResult(
        status="processed",
        reply_text=final_reply,
        chat_id=chat_id,
        intent=ans.intent,
    )
