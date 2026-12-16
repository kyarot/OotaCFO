"""Official google-genai client wrapper for typed query planning and verified explanations."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from google import genai
from google.genai import types
from google.genai.errors import APIError, ServerError

from app.analytics.metrics_registry import METRICS_REGISTRY, UNSUPPORTED_TOPICS
from app.analytics.query_executor import MetricExecutionResult
from app.analytics.query_plan import FinancialQueryPlan
from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError

logger = logging.getLogger(__name__)


@dataclass
class PriorQueryContext:
    """Structured prior-turn financial context stored per user/chat for grounded follow-ups."""

    question: str
    plan: FinancialQueryPlan
    result: MetricExecutionResult
    summary_notes: dict[str, Any] = field(default_factory=dict)


class FinancialAIClient(Protocol):
    """Protocol allowing real Gemini calls or deterministic unit-test stubs."""

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
        prior_context: PriorQueryContext | None = None,
    ) -> FinancialQueryPlan: ...

    def explain_financial_result(
        self,
        question: str,
        *,
        plan: FinancialQueryPlan,
        result: MetricExecutionResult,
    ) -> str: ...


def _build_planner_system_instruction(reference_date: date | None) -> str:
    metrics_lines = "\n".join(
        f"- {m.metric_id}: {m.description} (group_bys={list(m.supported_group_bys)}, sort_bys={list(m.supported_sort_bys)})"
        for m in METRICS_REGISTRY.values()
    )
    unsupported_lines = "\n".join(f"- {k}: {v['label']} — {v['reason']}" for k, v in UNSUPPORTED_TOPICS.items())
    ref_txt = reference_date.isoformat() if reference_date else "2026-11-30"
    return (
        "You are Oota CFO's structured financial query planner for a multi-outlet Bengaluru restaurant group.\n"
        "You NEVER write SQL and NEVER compute numbers yourself. Output a strictly typed FinancialQueryPlan JSON object.\n"
        f"Reference reporting date (when the user says 'last month' or 'currently' without a year): {ref_txt} "
        "(uploaded restaurant dataset covers 2026-09-01 to 2026-11-30 unless queried otherwise; "
        "if today's calendar is not specified in data, preserve exact month bounds in 2026 if referring to Sep/Oct/Nov, "
        "or leave date_from/date_to null when asking overall).\n\n"
        "Outlets: BLR01 Koramangala, BLR02 Indiranagar, BLR03 HSR Layout, BLR04 Whitefield, "
        "BLR05 Jayanagar, BLR06 JP Nagar, BLR07 Malleshwaram, BLR08 Electronic City, CK Central Kitchen.\n"
        "Channels: Dine-in, Takeaway, Swiggy, Zomato, Catering.\n"
        "Aggregators: Swiggy, Zomato.\n\n"
        "Approved metric_id values:\n"
        f"{metrics_lines}\n\n"
        "Unsupported topics (must set intent='unsupported' and include ALL matching topic keys in unsupported_topics):\n"
        f"{unsupported_lines}\n\n"
        "Planning Rules:\n"
        "1. If the user greets you or asks what you can do, set intent='greeting_or_help'.\n"
        "2. Average Order Value (AOV): default questions ('AOV', 'average order value') MUST use metric_id='average_order_value' "
        "(which strictly excludes Catering). ONLY use metric_id='average_order_value_including_catering' if the user "
        "explicitly asks to include Catering or asks for all-channel AOV.\n"
        "3. Vendor payables ranking: 'top N most overdue vendors' -> metric_id='vendor_overdue_balance', group_by='vendor', "
        "sort_by='overdue_amount', limit=N. 'longest overdue' / 'oldest overdue' -> metric_id='vendor_aging', "
        "group_by='vendor', sort_by='oldest_overdue_days'.\n"
        "4. Unsupported / Compound questions: if asking about EBITDA, net profit, profit margin, outlet profitability, "
        "food cost %, COGS %, gross margin, inventory wastage, or free cash flow, set intent='unsupported' and populate "
        "unsupported_topics with EVERY requested unsupported item (e.g. ['ebitda', 'net_profit', 'net_profit_margin', "
        "'outlet_profitability_ebitda'] or ['food_cost_percentage', 'gross_margin_cogs', 'inventory_wastage']). "
        "Optionally set supported_alternative_metric_id (e.g. 'sales_by_outlet' for profitability queries).\n"
        "5. Follow-up context & hypothetical scenarios:\n"
        "   - Scenario-state enquiry (READ-ONLY — NO NEW PAYMENT): When prior_structured_context has is_hypothetical=true AND the user asks about "
        "remaining balances, overdue vs not-yet-due split, or scenario rankings WITHOUT requesting a new payment (e.g., 'After those two hypothetical "
        "payments, how much would I still owe Amma Meat Suppliers? Is any of that overdue, or entirely not yet due?', 'How much do I still owe?', "
        "'What remains after those payments?', 'Which vendor has the highest remaining overdue?', 'Show my updated hypothetical payables'), "
        "MUST set intent='hypothetical_scenario_query', hypothetical_mode='query_state', hypothetical_action='inspect_scenario', "
        "hypothetical_domain='vendor' (or 'aggregator'), and hypothetical_target_vendor (if asking about a specific vendor, else null). "
        "Leave hypothetical_resolved_amount=null and DO NOT emit a pay_* action.\n"
        "   - Aggregator hypothetical action (NEW SETTLEMENT): When asking 'what if / assuming / suppose ...' about receiving/resolving an aggregator payout "
        "(e.g., 'Assuming Malleshwaram receives its pending payout of ₹55,161.85, what remains?'), set intent='hypothetical_followup', "
        "hypothetical_mode='apply_action', hypothetical_domain='aggregator', hypothetical_target_outlet (or hypothetical_settlement_id), "
        "hypothetical_resolved_amount (if specified), and hypothetical_action ('resolve_pending_payout' or 'mark_shortfall_paid').\n"
        "   - Vendor payment hypothetical action (NEW PAYMENT): ONLY when the user explicitly instructs a new payment ('Assume I pay...', "
        "'What if I pay...', 'Suppose I also pay ₹20,000...'), set intent='hypothetical_followup', hypothetical_mode='apply_action', "
        "hypothetical_domain='vendor', hypothetical_target_vendor (name or vendor_id), "
        "hypothetical_payment_scope ('outstanding', 'overdue', or 'custom'), hypothetical_resolved_amount (only if a specific rupee amount is stated), "
        "and hypothetical_action ('pay_vendor_outstanding', 'pay_vendor_overdue', or 'custom'). Inherit filters.as_of_date from prior vendor context if present; "
        "NEVER populate aggregator filters for vendor questions.\n"
        "   - Non-hypothetical follow-ups: When asking follow-up details on the SAME topic/domain (e.g., 'What about Swiggy?', "
        "'For the second vendor you just listed...', 'which settlement is overdue?'), resolve ordinal references ('second vendor') from "
        "prior_structured_context and preserve that domain's scope (e.g., filters.date_basis for aggregator, filters.as_of_date for vendor) "
        "UNLESS the user explicitly switches domain, date range, or date basis.\n"
        "   - ONLY replace date_from/date_to with new dates when the user explicitly requests a new period or date range.\n"
        "6. Aggregator settlements default: for period comparisons against POS sales use metric_id='aggregator_payout_expected' "
        "(filters by settlement period_to unless user asks for payout_date basis).\n"
        "7. If ambiguous or unclear which dataset/metric is asked, set intent='clarification_needed' with a concise clarification_question.\n"
    )


class GeminiFinancialClient:
    """Thin wrapper over google.genai requiring explicit GEMINI_API_KEY and GEMINI_MODEL."""

    def __init__(
        self,
        settings: Settings,
        *,
        sdk_client: Any | None = None,
        retry_base_delay: float = 0.75,
        max_server_retries: int = 2,
    ) -> None:
        self._settings = settings
        self._sdk_client = sdk_client
        self._retry_base_delay = retry_base_delay
        self._max_server_retries = max_server_retries

    def _require_config(self) -> tuple[str, str]:
        if self._settings.gemini_api_key is None or not self._settings.gemini_api_key.get_secret_value().strip():
            raise ConfigurationError(
                "Gemini is not configured: GEMINI_API_KEY is missing.",
                details={"missing": "GEMINI_API_KEY"},
            )
        if not self._settings.gemini_model or not self._settings.gemini_model.strip():
            raise ConfigurationError(
                "Gemini is not configured: GEMINI_MODEL must be explicitly set.",
                details={"missing": "GEMINI_MODEL"},
            )
        return self._settings.gemini_api_key.get_secret_value().strip(), self._settings.gemini_model.strip()

    def _get_client(self) -> tuple[Any, str]:
        api_key, model_name = self._require_config()
        if self._sdk_client is not None:
            return self._sdk_client, model_name
        return genai.Client(api_key=api_key), model_name

    def _generate_with_retry(
        self,
        client: Any,
        *,
        stage: str,
        model_name: str,
        contents: str,
        config: types.GenerateContentConfig,
    ) -> Any:
        """Call generate_content with short exponential backoff on transient 5xx ServerError."""
        for attempt in range(self._max_server_retries + 1):
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
            except ServerError as exc:
                code = getattr(exc, "code", None)
                status_txt = getattr(exc, "status", None)
                logger.warning(
                    "Gemini %s transient ServerError (attempt %d/%d, code=%s, status=%s): %s",
                    stage,
                    attempt + 1,
                    self._max_server_retries + 1,
                    code,
                    status_txt,
                    getattr(exc, "message", str(exc)),
                )
                if attempt < self._max_server_retries:
                    time.sleep(self._retry_base_delay * (attempt + 1))
                    continue
                raise
            except APIError as exc:
                logger.warning(
                    "Gemini %s APIError (code=%s, status=%s): %s",
                    stage,
                    getattr(exc, "code", None),
                    getattr(exc, "status", None),
                    getattr(exc, "message", str(exc)),
                )
                raise

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
        prior_context: PriorQueryContext | None = None,
    ) -> FinancialQueryPlan:
        client, model_name = self._get_client()
        history_block = ""
        if history:
            recent = history[-4:]
            history_block = "Recent conversation:\n" + "\n".join(
                f"- {turn.get('role', 'user')}: {turn.get('text', '')}" for turn in recent
            ) + "\n\n"
        prior_block = ""
        if prior_context is not None:
            prior_meta = prior_context.result.metadata or {}
            prior_payload = {
                "prior_question": prior_context.question,
                "prior_plan": {
                    "intent": prior_context.plan.intent,
                    "metric_id": prior_context.plan.metric_id,
                    "group_by": prior_context.plan.group_by,
                    "filters": prior_context.plan.filters.model_dump(mode="json"),
                },
                "prior_result_scope": {
                    "domain": prior_meta.get("domain"),
                    "is_hypothetical": bool(prior_meta.get("is_hypothetical", False)),
                    "hypothetical_actions": prior_meta.get("hypothetical_actions", []),
                    "metric_id": prior_context.result.metric_id,
                    "status": prior_context.result.status,
                    "summary": prior_context.result.summary,
                    "as_of_date": prior_meta.get("as_of_date"),
                    "vendor_query": prior_meta.get("vendor_query"),
                    "ranked_by": prior_meta.get("ranked_by"),
                    "portfolio_totals": prior_meta.get("portfolio_totals"),
                    "vendor_breakdown": prior_meta.get("vendor_breakdown", [])[:15],
                    "rows": prior_context.result.rows[:15],
                    "date_basis": prior_meta.get("date_basis"),
                    "settlement_window": prior_meta.get("settlement_window"),
                    "payout_date_range": prior_meta.get("payout_date_range"),
                    "exception_settlements": prior_meta.get("exception_settlements", []),
                    "outlet_breakdown": prior_meta.get("outlet_breakdown", [])[:15],
                },
            }
            prior_block = (
                "prior_structured_context (authoritative prior scope & verified numbers):\n"
                + json.dumps(prior_payload, ensure_ascii=False, indent=2)
                + "\n\n"
            )
        prompt = f"{history_block}{prior_block}Current user question: {question.strip()}"

        try:
            response = self._generate_with_retry(
                client,
                stage="planning",
                model_name=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=_build_planner_system_instruction(as_of_date),
                    response_mime_type="application/json",
                    response_schema=FinancialQueryPlan,
                    temperature=0.0,
                ),
            )
        except APIError as exc:
            code = getattr(exc, "code", None)
            raise ExternalServiceError(
                f"Gemini query planning failed ({type(exc).__name__}, HTTP {code})."
                if code is not None
                else f"Gemini query planning failed ({type(exc).__name__}).",
                details={"stage": "gemini_plan", "http_code": code},
            ) from exc
        except Exception as exc:
            logger.warning("Gemini planning request failed: %s", type(exc).__name__)
            raise ExternalServiceError(
                f"Gemini query planning failed ({type(exc).__name__}).",
                details={"stage": "gemini_plan"},
            ) from exc

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, FinancialQueryPlan):
            return parsed

        raw_text = (getattr(response, "text", None) or "").strip()
        if not raw_text:
            raise ExternalServiceError("Gemini returned an empty query plan.")
        try:
            return FinancialQueryPlan.model_validate(json.loads(raw_text))
        except Exception as exc:
            raise ExternalServiceError("Gemini returned an invalid structured query plan.") from exc

    def explain_financial_result(
        self,
        question: str,
        *,
        plan: FinancialQueryPlan,
        result: MetricExecutionResult,
    ) -> str:
        client, model_name = self._get_client()
        verified_payload = {
            "question": question,
            "metric_id": result.metric_id,
            "display_name": result.display_name,
            "status": result.status,
            "filters": plan.filters.model_dump(mode="json"),
            "metadata": result.metadata,
            "summary": result.summary,
            "rows": result.rows[:15],
            "coverage": [c.to_dict() for c in result.coverage],
            "assumptions": result.assumptions,
            "empty_reason": result.empty_reason,
        }
        system_inst = (
            "You are Oota CFO, a concise restaurant financial assistant messaging via Telegram.\n"
            "STRICT INTEGRITY RULES:\n"
            "1. ONLY quote exact numbers, dates, counts, and names present in verified_data.\n"
            "2. NEVER invent, estimate, recompute, or extrapolate missing metrics.\n"
            "3. AOV labeling: NEVER label an all-channel AOV as excluding catering. Always state whether Catering is excluded or included and cite the exact numerator and order denominator from summary/metadata.\n"
            "4. Vendor counts: ALWAYS quote outstanding_vendor_count and overdue_vendor_count from summary (computed over all eligible vendors) — NEVER count the truncated `rows` display list.\n"
            "5. Vendor aging: Keep `credit_terms_days` (contractual vendor terms) strictly separate from `oldest_overdue_days` (`aging_label`), and state `ranked_by` and `as_of_date`.\n"
            "6. Date coverage: State `invoice_date_range` (transaction dates) separately from `due_date_range` (future payment deadlines).\n"
            "7. Wording: For negative MoM growth, phrase naturally as 'Sales declined by X%' (use mom_change_abs_percent), never 'declined by -X%'.\n"
            "8. Hypothetical scenarios: if metadata.is_hypothetical is true, clearly label the answer as a *hypothetical scenario* "
            "(actual bank records, payments, and settlements unchanged), preserve the stated reporting scope, quote exact figures from summary "
            "(for vendor actions: remaining_total_outstanding_inr, remaining_total_overdue_inr, highest_remaining_overdue_vendor, "
            "highest_remaining_overdue_amount_inr; for vendor balance enquiries: original_vendor_outstanding_inr, original_vendor_overdue_inr, "
            "original_vendor_not_yet_due_inr, cumulative_hypothetical_paid_vendor_inr, remaining_vendor_outstanding_inr, "
            "remaining_vendor_overdue_inr, remaining_vendor_not_yet_due_inr), and NEVER introduce settlement IDs or amounts absent from verified_data.\n"
            "9. Keep responses concise (3-10 bullet points or short paragraphs) suitable for mobile Telegram reading.\n"
        )
        prompt = (
            "Summarize this verified financial database output accurately for the user:\n"
            + json.dumps(verified_payload, ensure_ascii=False, indent=2)
        )
        try:
            response = self._generate_with_retry(
                client,
                stage="explanation",
                model_name=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_inst,
                    temperature=0.1,
                ),
            )
            text = (getattr(response, "text", None) or "").strip()
            if text:
                return text
        except Exception as exc:
            logger.warning(
                "Gemini explanation fallback triggered: %s (code=%s)",
                type(exc).__name__,
                getattr(exc, "code", None),
            )
        return ""
