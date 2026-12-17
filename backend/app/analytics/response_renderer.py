"""Deterministic response formatter & end-to-end Q&A orchestrator (Telegram & API)."""

from __future__ import annotations

import inspect
import re
import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.analytics.gemini_client import FinancialAIClient, GeminiFinancialClient, PriorQueryContext
from app.analytics.metrics_registry import METRICS_REGISTRY, UNSUPPORTED_TOPICS
from app.analytics.query_executor import (
    MetricExecutionResult,
    execute_metric_plan,
    format_inr,
    resolve_vendor_portfolio_baseline,
)
from app.analytics.query_plan import FinancialQueryPlan, PlanValidationError, validate_query_plan
from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.database.tenant_context import tenant_session


@dataclass
class FinancialAnswerResult:
    """Structured outcome returned by answer_financial_question."""

    reply_text: str
    intent: str
    metric_id: str | None = None
    status: str = "ok"
    result_payload: dict[str, Any] | None = None
    executed_plan: FinancialQueryPlan | None = None
    executed_result: MetricExecutionResult | None = None


_UNSUPPORTED_KEYWORD_MAP: tuple[tuple[tuple[str, ...], str], ...] = (
    (("ebitda",), "ebitda"),
    (("net profit margin", "profit margin", "net margin"), "net_profit_margin"),
    (("net profit", "profit"), "net_profit"),
    (("most profitable", "profitable outlet", "outlet profit", "outlet profitability"), "outlet_profitability_ebitda"),
    (("food cost", "food ingredients", "ingredient"), "food_cost_percentage"),
    (("gross margin", "cogs"), "gross_margin_cogs"),
    (("wastage", "wasted", "spoilage", "waste"), "inventory_wastage"),
    (("free cash flow", "fcf"), "free_cash_flow"),
)


def _resolve_unsupported_topics(question: str, plan: FinancialQueryPlan) -> list[str]:
    """Combine planner unsupported_topics with deterministic keyword detection so compound questions miss nothing."""
    topics: list[str] = []
    for raw_t in [*plan.unsupported_topics, plan.unsupported_topic]:
        if raw_t and raw_t in UNSUPPORTED_TOPICS and raw_t not in topics:
            topics.append(raw_t)

    q_lower = question.lower()
    for keywords, topic_key in _UNSUPPORTED_KEYWORD_MAP:
        if any(kw in q_lower for kw in keywords) and topic_key not in topics:
            # Avoid adding generic net_profit if net_profit_margin already matched? No: if user asks "EBITDA, net profit and profit margin", include both!
            if topic_key == "net_profit" and "net profit margin" in q_lower and "net profit" not in q_lower.replace("net profit margin", ""):
                continue
            topics.append(topic_key)

    return topics


def render_unsupported_reply(question: str, plan: FinancialQueryPlan) -> str:
    """Render an explicit, item-by-item refusal covering every requested unsupported metric."""
    topics = _resolve_unsupported_topics(question, plan)
    if not topics:
        return (
            "*Cannot calculate reliably from available data*\n"
            "The uploaded financial data does not contain all inputs required to calculate that metric "
            "without making unverified assumptions."
        )

    lines = ["*Cannot calculate reliably from available data*"]
    needed_list: list[str] = []
    for t_key in topics:
        spec = UNSUPPORTED_TOPICS[t_key]
        lines.append(f"• *{spec['label']}:* {spec['reason']}")
        if spec.get("needed"):
            needed_list.append(spec["needed"])

    if needed_list:
        lines.append("\n*Additional data required:*")
        for n in dict.fromkeys(needed_list):
            lines.append(f"• {n}")

    alt_id = plan.supported_alternative_metric_id
    if not alt_id and any(k in topics for k in ("ebitda", "net_profit", "net_profit_margin", "outlet_profitability_ebitda")):
        alt_id = "sales_by_outlet"
    if alt_id and alt_id in METRICS_REGISTRY:
        alt_spec = METRICS_REGISTRY[alt_id]
        lines.append(f"\n_Supported alternative: I can show *{alt_spec.display_name}* ({alt_spec.description})._")

    return "\n".join(lines)


def render_deterministic_reply(
    plan: FinancialQueryPlan,
    result: MetricExecutionResult,
) -> str:
    """Canonical deterministic text rendering with zero LLM number mutation."""
    if result.status in ("no_data_uploaded", "no_matching_records"):
        lines = [f"*{result.display_name}*", result.empty_reason or "No records found."]
        if result.coverage:
            cov = result.coverage[0]
            if cov.min_date and cov.max_date:
                lines.append(f"Database coverage (`{cov.table_name}`): {cov.min_date} to {cov.max_date}.")
        return "\n".join(lines)

    lines = [f"*{result.display_name}*"]
    summary = result.summary

    # Render AOV & Sales summaries cleanly with explicit denominator & exclusion context
    scalar_fields = (
        ("scenario_type", "Scenario"),
        ("reporting_scope", "Reporting Scope"),
        ("applied_hypothetical_actions_summary", "Applied Hypothetical Actions"),
        ("scenario_target_vendor", "Vendor"),
        ("original_vendor_outstanding_inr", "Original Vendor Outstanding"),
        ("original_vendor_overdue_inr", "Original Vendor Overdue"),
        ("original_vendor_not_yet_due_inr", "Original Vendor Not Yet Due"),
        ("cumulative_hypothetical_paid_vendor_inr", "Cumulative Hypothetical Paid (Vendor)"),
        ("remaining_vendor_outstanding_inr", "Remaining Vendor Outstanding"),
        ("remaining_vendor_overdue_inr", "Remaining Vendor Overdue"),
        ("remaining_vendor_not_yet_due_inr", "Remaining Vendor Not Yet Due"),
        ("overdue_vs_not_yet_due_status", "Remaining Status"),
        ("hypothetically_resolved_summary", "Hypothetically Resolved"),
        ("hypothetically_paid_vendor", "Hypothetically Paid Vendor"),
        ("hypothetically_paid_amount_inr", "Hypothetical Payment Amount"),
        ("baseline_total_outstanding_inr", "Baseline Total Outstanding"),
        ("baseline_total_overdue_inr", "Baseline Total Overdue"),
        ("remaining_total_outstanding_inr", "Remaining Total Outstanding Payables"),
        ("remaining_total_overdue_inr", "Remaining Total Overdue Payables"),
        ("remaining_total_not_yet_due_inr", "Remaining Total Not Yet Due Payables"),
        ("highest_remaining_overdue_vendor", "Highest Remaining Overdue Vendor"),
        ("highest_remaining_overdue_amount_inr", "Highest Remaining Overdue Amount"),
        ("payment_budget_inr", "Available Treasury Payment Budget"),
        ("budget_strategy", "Prioritization Strategy"),
        ("budget_allocated_inr", "Planned Hypothetical Payout Total"),
        ("budget_unspent_inr", "Unspent Budget Remaining"),
        ("vendors_cleared_fully_count", "Vendors Fully Cleared (Overdue)"),
        ("closing_bank_balance_before_inr", "Latest Closing Bank Balance"),
        ("projected_bank_balance_after_inr", "Projected Post-Payment Bank Balance"),
        ("remaining_total_gap_inr", "Remaining Total Settlement Gap"),
        ("remaining_short_payment_inr", "Remaining Short Payment"),
        ("remaining_overdue_payout_inr", "Remaining Overdue Payout"),
        ("average_order_value_inr", "Average Order Value (excl. Catering)"),
        ("average_order_value_including_catering_inr", "Average Order Value (All Channels incl. Catering)"),
        ("numerator_non_catering_net_sales_inr", "Non-catering Net Sales (numerator)"),
        ("denominator_non_catering_orders", "Non-catering Orders (denominator)"),
        ("numerator_all_channel_net_sales_inr", "All-channel Net Sales (numerator)"),
        ("denominator_all_channel_orders", "All-channel Orders (denominator)"),
        ("gross_sales_inr", "Gross Sales"),
        ("discounts_inr", "Discounts"),
        ("loyalty_redeemed_inr", "Loyalty Redeemed"),
        ("net_sales_inr", "Net Sales (excl. GST)"),
        ("gst_amount_inr", "GST Amount"),
        ("total_billed_inr", "Total Billed"),
        ("orders_count", "Orders"),
        ("average_order_value_excluding_catering_inr", "AOV (excl. Catering)"),
        ("as_of_date", "As-of Date"),
        ("invoice_date_range", "Invoice Date Range"),
        ("due_date_range", "Due Date Range"),
        ("bill_count", "Purchase Invoices"),
        ("total_vendor_count", "Total Vendors"),
        ("outstanding_vendor_count", "Outstanding Vendors"),
        ("overdue_vendor_count", "Overdue Vendors"),
        ("total_invoiced_inr", "Total Invoiced"),
        ("total_paid_inr", "Total Paid"),
        ("total_outstanding_inr", "Total Outstanding"),
        ("total_overdue_inr", "Total Overdue"),
        ("not_yet_due_inr", "Not Yet Due"),
        ("overdue_1_30_inr", "Overdue 1–30 days"),
        ("overdue_31_60_inr", "Overdue 31–60 days"),
        ("overdue_61_90_inr", "Overdue 61–90 days"),
        ("overdue_90_plus_inr", "Overdue 90+ days"),
        ("ranked_by", "Ranked By"),
    )
    rendered_keys = {k for k, _ in scalar_fields}
    for key, label in scalar_fields:
        val = summary.get(key)
        if val is not None:
            if key == "ranked_by":
                readable_rank = {
                    "overdue_amount_desc": "Overdue amount (descending)",
                    "oldest_actual_overdue_days_desc": "Oldest overdue invoice duration (descending)",
                    "outstanding_amount_desc": "Outstanding balance (descending)",
                }.get(str(val), str(val))
                lines.append(f"• {label}: {readable_rank}")
            else:
                lines.append(f"• {label}: {val}")

    if "excluded_channels" in summary:
        excl = summary["excluded_channels"]
        lines.append(f"• Excluded Channels: {', '.join(excl) if excl else 'None (all channels included)'}")

    for k, v in summary.items():
        if v is None or k in rendered_keys or k in (
            "gross_sales",
            "discounts",
            "loyalty_redeemed",
            "net_sales",
            "gst_amount",
            "total_billed",
            "average_order_value",
            "average_order_value_including_catering",
            "excluded_channels",
            "includes_catering",
            "non_catering_net_sales_inr",
            "non_catering_orders_count",
            "not_yet_due_only_vendor_count",
            "returned_vendor_count",
            "total_taxable_inr",
        ):
            continue
        if k.endswith("_inr") or k in (
            "settlement_count",
            "transaction_count",
            "invoice_count",
            "variance_records",
            "settlement_window",
        ):
            label = k.replace("_inr", "").replace("_", " ").capitalize()
            lines.append(f"• {label}: {v}")

    if result.rows:
        lines.append("\nBreakdown:")
        for row in result.rows[:15]:
            if "vendor_id" in row and "planned_payment_inr" in row:
                lines.append(
                    f"• {row['vendor_name']} ({row['vendor_id']}): Pay {row['planned_payment_inr']} "
                    f"({row['clearance_status']} | Overdue before {row['overdue_before_inr']} -> after {row['overdue_after_inr']} | "
                    f"Oldest overdue: {row['oldest_overdue_days']} day(s))"
                )
            elif "vendor_id" in row and "remaining_overdue_inr" in row:
                lines.append(
                    f"• {row['vendor_name']} ({row['vendor_id']}): "
                    f"Overdue {row['remaining_overdue_inr']} | Outstanding {row['remaining_outstanding_inr']} | "
                    f"Oldest overdue: {row['oldest_overdue_days']} day(s)"
                )
            elif "vendor_id" in row and "oldest_overdue_days" in row:
                lines.append(
                    f"• {row['vendor_name']} ({row['vendor_id']}): "
                    f"Outstanding {row['outstanding_inr']} | Overdue {row['overdue_inr']} | "
                    f"{row['aging_label']} | Credit terms: {row['credit_terms_days']} days"
                )
            elif "month" in row and "mom_change_direction" in row:
                base = f"• {row['month']}: Net Sales {row['net_sales_inr']} ({row['orders_count']} orders)"
                if row.get("mom_change_direction") == "declined":
                    base += f" — Sales declined by {row['mom_change_abs_percent']} ({row['mom_change_amount_inr']}) vs prior month"
                elif row.get("mom_change_direction") == "grew":
                    base += f" — Sales grew by {row['mom_change_abs_percent']} ({row['mom_change_amount_inr']}) vs prior month"
                lines.append(base)
            elif "classification_label" in row and "residual_gap_inr" in row:
                lines.append(
                    f"• {row['outlet_name']} ({row['outlet_code']}): {row['residual_gap_inr']} {row['classification_label']} "
                    f"(Outlet Expected {row['outlet_payout_expected_inr']} | Outlet Received {row['outlet_amount_received_inr']} | "
                    f"Settlement {row['settlement_id']})"
                )
            else:
                parts = [f"{rk.replace('_inr', '').replace('_', ' ')}: {rv}" for rk, rv in row.items() if rv is not None]
                lines.append("• " + " | ".join(parts[:6]))

    if result.coverage:
        cov = result.coverage[0]
        if cov.min_date and cov.max_date and cov.table_name != "purchase_invoices":
            lines.append(f"\n_Coverage ({cov.table_name}, {cov.matched_rows} matched): {cov.min_date} to {cov.max_date}_")
    for note in result.assumptions:
        lines.append(f"_Note: {note}_")
    return "\n".join(lines)


def _passes_explanation_integrity_guard(
    plan: FinancialQueryPlan,
    result: MetricExecutionResult,
    explanation: str,
) -> bool:
    """Prevent Gemini wording from misstating AOV scope, vendor counts, or hypothetical constraints."""
    low = explanation.lower()
    if plan.metric_id == "average_order_value_including_catering" and "excluding catering" in low and "including catering" not in low:
        return False
    if plan.metric_id == "average_order_value":
        expected_aov = str(result.summary.get("average_order_value_inr") or "").lstrip("₹")
        if expected_aov and expected_aov not in explanation:
            return False
    if plan.metric_id in ("vendor_outstanding_balance", "vendor_overdue_balance", "vendor_aging"):
        out_cnt = result.summary.get("outstanding_vendor_count")
        ovd_cnt = result.summary.get("overdue_vendor_count")
        ret_cnt = result.summary.get("returned_vendor_count")
        # Reject if Gemini omits the true aggregate count when rows were truncated by display limit
        if isinstance(out_cnt, int) and isinstance(ret_cnt, int) and out_cnt > ret_cnt:
            if str(out_cnt) not in explanation and (ovd_cnt is None or str(ovd_cnt) not in explanation):
                return False
    if plan.intent in ("hypothetical_followup", "hypothetical_scenario_query"):
        if "hypothetical" not in low:
            return False
        if result.metric_id == "hypothetical_vendor_scenario_query":
            target_rem_out = str(result.summary.get("remaining_vendor_outstanding_inr") or "").lstrip("₹")
            target_rem_ovd = str(result.summary.get("remaining_vendor_overdue_inr") or "").lstrip("₹")
            target_rem_nyd = str(result.summary.get("remaining_vendor_not_yet_due_inr") or "").lstrip("₹")
            if target_rem_out:
                if target_rem_out not in explanation:
                    return False
                if target_rem_nyd and target_rem_nyd not in explanation:
                    return False
                if target_rem_ovd == "0.00" and (
                    "₹0" not in explanation
                    and "0.00" not in explanation
                    and "not overdue" not in low
                    and "no overdue" not in low
                    and "zero overdue" not in low
                ):
                    return False
                return True
            rem_out = str(result.summary.get("remaining_total_outstanding_inr") or "").lstrip("₹")
            rem_ovd = str(result.summary.get("remaining_total_overdue_inr") or "").lstrip("₹")
            if rem_out and rem_out not in explanation:
                return False
            if rem_ovd and rem_ovd not in explanation:
                return False
            return True
        if result.metric_id == "hypothetical_vendor_payment_scenario":
            rem_out = str(result.summary.get("remaining_total_outstanding_inr") or "").lstrip("₹")
            rem_ovd = str(result.summary.get("remaining_total_overdue_inr") or "").lstrip("₹")
            top_v = str((result.rows[0].get("vendor_name") if result.rows else result.summary.get("highest_remaining_overdue_vendor")) or "").lower()
            top_amt = str(result.summary.get("highest_remaining_overdue_amount_inr") or "").lstrip("₹")
            if rem_out and rem_out not in explanation:
                return False
            if rem_ovd and rem_ovd not in explanation:
                return False
            if top_v and top_v != "none" and top_v not in low:
                return False
            if top_amt and top_amt != "0.00" and top_amt not in explanation:
                return False
            return True
        rem_total = str(result.summary.get("remaining_total_gap_inr") or "").lstrip("₹")
        if rem_total and rem_total not in explanation:
            return False
        allowed_sids = {
            str(item.get("settlement_id", "")).upper()
            for item in [
                *(result.rows or []),
                *(result.metadata.get("resolved_settlements") or []),
            ]
            if item.get("settlement_id")
        }
        mentioned_sids = set(re.findall(r"\b(?:ZMT|SWG)\d+\b", explanation.upper()))
        if mentioned_sids - allowed_sids:
            return False
        for row in result.rows:
            oname = str(row.get("outlet_name") or "").lower()
            if oname and oname not in low:
                return False
    return True


_AGGREGATOR_METRICS = ("aggregator_payout_expected", "aggregator_short_and_unreceived")
_VENDOR_METRICS = (
    "vendor_purchases_total",
    "vendor_outstanding_balance",
    "vendor_overdue_balance",
    "vendor_aging",
)


def _parse_iso_date(raw: str | None) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        return None


def _resolve_followup_scope(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
) -> FinancialQueryPlan:
    """Keep reporting scope consistent within the same domain without cross-domain filter leakage."""
    if prior_context is None or plan.intent != "metric_query":
        return plan

    prior_meta = prior_context.result.metadata or {}
    prior_filters = prior_context.plan.filters
    q_low = question.lower()
    updates: dict[str, Any] = {}

    if plan.metric_id in _VENDOR_METRICS:
        prior_is_vendor = prior_meta.get("domain") == "vendor" or prior_context.plan.metric_id in _VENDOR_METRICS
        if not prior_is_vendor:
            # Never inherit aggregator filters onto a vendor query
            return plan
        if plan.filters.as_of_date is None:
            inherited_as_of = _parse_iso_date(prior_meta.get("as_of_date")) or prior_filters.as_of_date
            if inherited_as_of is not None:
                updates["as_of_date"] = inherited_as_of
        wants_all_time = any(kw in q_low for kw in ("all time", "all months", "overall", "entire period"))
        if plan.filters.date_from is None and plan.filters.date_to is None and not wants_all_time:
            if prior_filters.date_from is not None:
                updates["date_from"] = prior_filters.date_from
            if prior_filters.date_to is not None:
                updates["date_to"] = prior_filters.date_to
        if not updates:
            return plan
        return plan.model_copy(update={"filters": plan.filters.model_copy(update=updates)})

    if plan.metric_id not in _AGGREGATOR_METRICS:
        return plan

    prior_is_agg = prior_meta.get("domain") == "aggregator" or prior_context.plan.metric_id in _AGGREGATOR_METRICS
    if not prior_is_agg:
        return plan

    prior_basis = prior_meta.get("date_basis")
    if (
        plan.filters.date_basis == "default"
        and prior_basis in ("period_to", "payout_date")
        and "payout date" not in q_low
        and "payout-date" not in q_low
    ):
        same_dates = (
            plan.filters.date_from == prior_filters.date_from
            and plan.filters.date_to == prior_filters.date_to
        )
        no_new_dates = plan.filters.date_from is None and plan.filters.date_to is None
        if same_dates or no_new_dates:
            updates["date_basis"] = prior_basis

    wants_all_time = any(kw in q_low for kw in ("all time", "all months", "overall", "entire period"))
    if (
        plan.filters.date_from is None
        and plan.filters.date_to is None
        and not wants_all_time
        and prior_context.plan.metric_id in _AGGREGATOR_METRICS
    ):
        if prior_filters.date_from is not None:
            updates["date_from"] = prior_filters.date_from
        if prior_filters.date_to is not None:
            updates["date_to"] = prior_filters.date_to
        if plan.filters.aggregator is None and prior_filters.aggregator is not None and "swiggy" not in q_low and "zomato" not in q_low:
            updates["aggregator"] = prior_filters.aggregator

    if not updates:
        return plan
    return plan.model_copy(update={"filters": plan.filters.model_copy(update=updates)})


def _parse_decimal_str(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    cleaned = re.sub(r"[₹,\s]", "", raw)
    if not cleaned:
        return None
    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None


def _execute_aggregator_hypothetical_followup(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
) -> tuple[MetricExecutionResult | None, str | None]:
    """Deterministically apply a hypothetical settlement resolution onto the prior validated scope."""
    if prior_context is None or prior_context.result.status != "ok":
        return (
            None,
            "I don't have a prior aggregator settlement result in this chat to adjust. "
            "Please ask your baseline settlement question first (for example, October Zomato payouts by outlet), "
            "or clarify the exact outlet, aggregator, and reporting period.",
        )

    prior_meta = prior_context.result.metadata or {}
    if "exception_settlements" not in prior_meta and "outlet_breakdown" not in prior_meta:
        return (
            None,
            "My previous answer wasn't an aggregator settlement breakdown, so I cannot safely apply a settlement assumption. "
            "Please ask for the aggregator settlement breakdown first, or specify the aggregator and period explicitly.",
        )

    exceptions: list[dict[str, Any]] = [dict(item) for item in (prior_meta.get("exception_settlements") or [])]
    outlet_breakdown: list[dict[str, Any]] = [dict(item) for item in (prior_meta.get("outlet_breakdown") or [])]
    q_low = question.lower()

    target_sid = (plan.hypothetical_settlement_id or "").strip().lower()
    target_outlet_raw = (plan.hypothetical_target_outlet or "").strip().lower()

    if not target_sid and not target_outlet_raw:
        matched_outlets = [
            ob["outlet_code"].lower()
            for ob in outlet_breakdown
            if ob.get("outlet_name", "").lower() in q_low or ob.get("outlet_code", "").lower() in q_low
        ]
        if len(matched_outlets) == 1:
            target_outlet_raw = matched_outlets[0]
        elif len(matched_outlets) > 1:
            return (
                None,
                "Your hypothetical question mentions multiple outlets without clarifying which settlement amount to resolve. "
                "Please specify a single outlet or settlement ID.",
            )
        else:
            return (
                None,
                "Could you clarify which outlet or settlement ID you want to assume is paid from the prior settlement scope?",
            )

    if target_sid:
        candidates = [ex for ex in exceptions if str(ex.get("settlement_id", "")).lower() == target_sid]
    else:
        candidates = [
            ex
            for ex in exceptions
            if target_outlet_raw in str(ex.get("outlet_name", "")).lower()
            or target_outlet_raw == str(ex.get("outlet_code", "")).lower()
        ]

    if len(candidates) > 1:
        if plan.hypothetical_action == "resolve_pending_payout" or any(
            kw in q_low for kw in ("pending", "overdue", "not received")
        ):
            narrowed = [ex for ex in candidates if ex.get("status") in ("Not received", "Pending - not yet due")]
            if narrowed:
                candidates = narrowed
        elif plan.hypothetical_action == "mark_shortfall_paid" or "short" in q_low:
            narrowed = [ex for ex in candidates if ex.get("status") == "Short received"]
            if narrowed:
                candidates = narrowed

    if not candidates:
        matched_zero_outlet = next(
            (
                ob
                for ob in outlet_breakdown
                if target_outlet_raw
                and (
                    target_outlet_raw in str(ob.get("outlet_name", "")).lower()
                    or target_outlet_raw == str(ob.get("outlet_code", "")).lower()
                )
            ),
            None,
        )
        if matched_zero_outlet is not None:
            return (
                None,
                f"In the prior reporting scope, {matched_zero_outlet['outlet_name']} ({matched_zero_outlet['outlet_code']}) "
                "already has zero unpaid/shortfall exceptions. Please clarify which open exception you want to adjust.",
            )
        return (
            None,
            "I couldn't match that outlet or settlement ID to any open exception in the prior reporting scope. "
            "Please clarify which outlet or settlement ID should be hypothetically resolved.",
        )

    total_candidate_gap = sum((Decimal(ex["gap_amount_raw"]) for ex in candidates), Decimal("0.00"))
    requested_amt = _parse_decimal_str(plan.hypothetical_resolved_amount)
    if plan.hypothetical_resolved_amount is not None and (requested_amt is None or requested_amt <= Decimal("0.00")):
        return (
            None,
            "The assumed payout amount could not be interpreted as a valid positive INR value. Please clarify the amount.",
        )

    if requested_amt is not None and requested_amt > total_candidate_gap + Decimal("0.01"):
        return (
            None,
            f"The assumed amount ({format_inr(requested_amt)}) exceeds the open settlement gap of "
            f"{format_inr(total_candidate_gap)} for the selected outlet/settlement in the prior scope. "
            "Please clarify whether you want to resolve up to the open gap.",
        )

    amount_to_resolve = total_candidate_gap if requested_amt is None else min(requested_amt, total_candidate_gap)

    remaining_to_apply = amount_to_resolve
    target_keys = {str(ex["settlement_id"]) for ex in candidates}
    resolved_settlements: list[dict[str, Any]] = []
    remaining_exceptions: list[dict[str, Any]] = []
    outlet_credit_applied: dict[str, Decimal] = {}

    for ex in exceptions:
        ex_gap = Decimal(ex["gap_amount_raw"])
        ex_rec = Decimal(ex["amount_received_raw"])
        if str(ex["settlement_id"]) in target_keys and remaining_to_apply > Decimal("0.00"):
            applied = min(ex_gap, remaining_to_apply)
            remaining_to_apply -= applied
            new_gap = (ex_gap - applied).quantize(Decimal("0.01"))
            new_rec = (ex_rec + applied).quantize(Decimal("0.01"))
            ocode = str(ex["outlet_code"])
            outlet_credit_applied[ocode] = outlet_credit_applied.get(ocode, Decimal("0.00")) + applied
            resolved_settlements.append(
                {
                    "settlement_id": ex["settlement_id"],
                    "outlet_code": ex["outlet_code"],
                    "outlet_name": ex["outlet_name"],
                    "prior_status": ex["status"],
                    "prior_classification": ex["classification"],
                    "resolved_amount_inr": format_inr(applied),
                    "residual_gap_inr": format_inr(new_gap),
                }
            )
            if new_gap > Decimal("0.00"):
                updated_ex = dict(ex)
                updated_ex["amount_received_raw"] = f"{new_rec:.2f}"
                updated_ex["amount_received_inr"] = format_inr(new_rec)
                updated_ex["gap_amount_raw"] = f"{new_gap:.2f}"
                updated_ex["gap_amount_inr"] = format_inr(new_gap)
                remaining_exceptions.append(updated_ex)
        else:
            remaining_exceptions.append(ex)

    updated_outlet_breakdown: list[dict[str, Any]] = []
    outlet_totals_by_code: dict[str, dict[str, Any]] = {}
    for ob in outlet_breakdown:
        ocode = str(ob["outlet_code"])
        ob_copy = dict(ob)
        exp_val = Decimal(ob["payout_expected_raw"])
        rec_val = Decimal(ob["amount_received_raw"]) + outlet_credit_applied.get(ocode, Decimal("0.00"))
        short_val = Decimal("0.00")
        overdue_val = Decimal("0.00")
        for rem in remaining_exceptions:
            if rem["outlet_code"] == ocode:
                rgap = Decimal(rem["gap_amount_raw"])
                if rem["status"] == "Short received":
                    short_val += rgap
                elif rem["status"] == "Not received":
                    overdue_val += rgap
        ob_copy["amount_received_raw"] = f"{rec_val:.2f}"
        ob_copy["amount_received_inr"] = format_inr(rec_val)
        ob_copy["payout_expected_inr"] = format_inr(exp_val)
        ob_copy["short_received_raw"] = f"{short_val:.2f}"
        ob_copy["overdue_not_received_raw"] = f"{overdue_val:.2f}"
        ob_copy["total_gap_raw"] = f"{(short_val + overdue_val):.2f}"
        updated_outlet_breakdown.append(ob_copy)
        outlet_totals_by_code[ocode] = ob_copy

    remaining_short = Decimal("0.00")
    remaining_overdue = Decimal("0.00")
    remaining_pending = Decimal("0.00")
    rows_out: list[dict[str, Any]] = []

    for rem in remaining_exceptions:
        rgap = Decimal(rem["gap_amount_raw"])
        if rem["status"] == "Short received":
            remaining_short += rgap
            cls_label = "short payment"
        elif rem["status"] == "Not received":
            remaining_overdue += rgap
            cls_label = "overdue payout"
        else:
            remaining_pending += rgap
            cls_label = "pending (not yet due)"
        otot = outlet_totals_by_code.get(rem["outlet_code"], {})
        rows_out.append(
            {
                "outlet_name": rem["outlet_name"],
                "outlet_code": rem["outlet_code"],
                "settlement_id": rem["settlement_id"],
                "classification": rem["classification"],
                "classification_label": cls_label,
                "status": rem["status"],
                "period_from": rem["period_from"],
                "period_to": rem["period_to"],
                "payout_date": rem["payout_date"],
                "residual_gap_inr": rem["gap_amount_inr"],
                "settlement_expected_inr": rem["payout_expected_inr"],
                "settlement_received_inr": rem["amount_received_inr"],
                "outlet_payout_expected_inr": otot.get("payout_expected_inr", rem["payout_expected_inr"]),
                "outlet_amount_received_inr": otot.get("amount_received_inr", rem["amount_received_inr"]),
                "remarks": rem.get("remarks"),
            }
        )

    remaining_total_gap = (remaining_short + remaining_overdue).quantize(Decimal("0.01"))
    resolved_labels = [
        f"{r['outlet_name']} ({r['outlet_code']}): {r['resolved_amount_inr']} ({r['prior_status']}, settlement {r['settlement_id']})"
        for r in resolved_settlements
    ]
    scope_parts = [
        f"aggregator={prior_meta.get('aggregator') or 'All'}",
        f"date_basis={prior_meta.get('date_basis')}",
        f"period_filter={prior_meta.get('date_from')} to {prior_meta.get('date_to')}",
    ]
    if prior_meta.get("settlement_window"):
        scope_parts.append(f"settlement_window={prior_meta['settlement_window']}")

    summary = {
        "scenario_type": "HYPOTHETICAL SCENARIO (actual bank transactions and settlement records unchanged)",
        "reporting_scope": ", ".join(scope_parts),
        "hypothetically_resolved_summary": "; ".join(resolved_labels),
        "hypothetically_resolved_amount_inr": format_inr(amount_to_resolve),
        "remaining_total_gap_inr": format_inr(remaining_total_gap),
        "remaining_short_payment_inr": format_inr(remaining_short),
        "remaining_overdue_payout_inr": format_inr(remaining_overdue),
        "remaining_pending_not_yet_due_inr": format_inr(remaining_pending),
        "remaining_exception_count": len([r for r in rows_out if r["status"] in ("Short received", "Not received")]),
    }

    hyp_result = MetricExecutionResult(
        metric_id="hypothetical_settlement_scenario",
        display_name="Hypothetical Aggregator Settlement Scenario",
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=list(prior_context.result.coverage),
        assumptions=[
            "Hypothetical calculation only: actual stored bank transactions and settlement records remain unchanged.",
            f"Reporting scope strictly preserved from prior query ({summary['reporting_scope']}).",
        ],
        metadata={
            "domain": "aggregator",
            "is_hypothetical": True,
            "date_basis": prior_meta.get("date_basis"),
            "date_from": prior_meta.get("date_from"),
            "date_to": prior_meta.get("date_to"),
            "aggregator": prior_meta.get("aggregator"),
            "settlement_window": prior_meta.get("settlement_window"),
            "payout_date_range": prior_meta.get("payout_date_range"),
            "resolved_settlements": resolved_settlements,
            "outlet_breakdown": updated_outlet_breakdown,
            "exception_settlements": remaining_exceptions,
        },
    )
    return hyp_result, None


def _normalize_vendor_label(text: str) -> str:
    """Normalize vendor names for matching across possessive forms and company suffixes."""
    cleaned = text.lower().replace("’", "'")
    cleaned = re.sub(r"'s\b", "", cleaned).replace("'", " ")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    cleaned = re.sub(r"\b(pvt|private|ltd|limited|llp|inc)\b", " ", cleaned)
    return " ".join(cleaned.split())


def _match_vendor_candidates(target_str: str, vendors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw_q = target_str.strip().lower()
    norm_q = _normalize_vendor_label(target_str)
    if not raw_q and not norm_q:
        return []

    exact_id = [v for v in vendors if str(v.get("vendor_id", "")).lower() == raw_q]
    if exact_id:
        return exact_id

    exact_norm = [v for v in vendors if _normalize_vendor_label(str(v.get("vendor_name", ""))) == norm_q]
    if exact_norm:
        return exact_norm

    return [
        v
        for v in vendors
        if (raw_q and raw_q in str(v.get("vendor_name", "")).lower())
        or (norm_q and norm_q in _normalize_vendor_label(str(v.get("vendor_name", ""))))
    ]


def _detect_hypothetical_domain(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
) -> str:
    """Select 'vendor' or 'aggregator' domain deterministically without cross-domain contamination."""
    if plan.hypothetical_domain in ("vendor", "aggregator"):
        return plan.hypothetical_domain

    q_low = question.lower()
    has_vendor_kw = bool(plan.hypothetical_target_vendor) or any(
        kw in q_low
        for kw in (
            "vendor",
            "payables",
            "supplier",
            "outstanding balance",
            "overdue payables",
            "highest overdue",
            "most overdue",
        )
    )
    has_agg_kw = bool(plan.hypothetical_target_outlet or plan.hypothetical_settlement_id) or any(
        kw in q_low
        for kw in (
            "zomato",
            "swiggy",
            "aggregator",
            "settlement",
            "short received",
            "shortfall",
            "pending payout",
        )
    )

    if has_vendor_kw and not has_agg_kw:
        return "vendor"
    if has_agg_kw and not has_vendor_kw:
        return "aggregator"

    prior_meta = (prior_context.result.metadata or {}) if prior_context else {}
    if prior_meta.get("domain") == "vendor" or (
        prior_context is not None and prior_context.plan.metric_id in _VENDOR_METRICS
    ):
        return "vendor"
    if prior_meta.get("domain") == "aggregator" or "exception_settlements" in prior_meta:
        return "aggregator"
    return "aggregator"


def _execute_vendor_hypothetical_followup(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
    *,
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
) -> tuple[MetricExecutionResult | None, str | None]:
    """Deterministically apply a hypothetical vendor payment onto the full vendor payable baseline."""
    prior_meta_raw = (prior_context.result.metadata or {}) if prior_context else {}
    prior_is_vendor = bool(
        prior_context is not None
        and prior_context.result.status == "ok"
        and (prior_meta_raw.get("domain") == "vendor" or prior_context.plan.metric_id in _VENDOR_METRICS)
    )
    prior_meta = prior_meta_raw if prior_is_vendor else {}

    # Preserve baseline date filters ONLY from a vendor prior context (never leak aggregator context)
    as_of_dt = (
        plan.filters.as_of_date
        or _parse_iso_date(prior_meta.get("as_of_date"))
        or (prior_context.plan.filters.as_of_date if prior_is_vendor and prior_context else None)
    )
    d_from = (
        plan.filters.date_from
        if plan.filters.date_from is not None
        else (
            _parse_iso_date(prior_meta.get("date_from"))
            or (prior_context.plan.filters.date_from if prior_is_vendor and prior_context else None)
        )
    )
    d_to = (
        plan.filters.date_to
        if plan.filters.date_to is not None
        else (
            _parse_iso_date(prior_meta.get("date_to"))
            or (prior_context.plan.filters.date_to if prior_is_vendor and prior_context else None)
        )
    )

    reuse_chained_hyp = bool(
        prior_is_vendor
        and prior_meta.get("is_hypothetical") is True
        and prior_meta.get("portfolio_totals")
        and prior_meta.get("vendor_breakdown")
        and (plan.filters.as_of_date is None or plan.filters.as_of_date.isoformat() == prior_meta.get("as_of_date"))
    )
    reuse_unfiltered_prior = bool(
        prior_is_vendor
        and not prior_meta.get("vendor_query")
        and prior_meta.get("portfolio_totals")
        and prior_meta.get("vendor_breakdown")
        and (plan.filters.as_of_date is None or plan.filters.as_of_date.isoformat() == prior_meta.get("as_of_date"))
        and plan.filters.date_from is None
        and plan.filters.date_to is None
    )

    if reuse_chained_hyp or reuse_unfiltered_prior:
        portfolio_totals = dict(prior_meta["portfolio_totals"])
        all_vendors = [dict(v) for v in prior_meta["vendor_breakdown"]]
        effective_as_of = str(prior_meta.get("as_of_date") or (as_of_dt.isoformat() if as_of_dt else "2026-11-30"))
        cov = list(prior_context.result.coverage) if prior_context else []
    else:
        with tenant_session(session_factory, tenant_id) as sess:
            baseline = resolve_vendor_portfolio_baseline(
                sess,
                tenant_id=tenant_id,
                as_of_date=as_of_dt,
                date_from=d_from,
                date_to=d_to,
            )
        if baseline.status != "ok" or not baseline.metadata.get("vendor_breakdown"):
            return (
                None,
                "I couldn't find committed vendor purchase invoice data for that reporting scope. "
                "Please ask for your vendor payables first or clarify the vendor name and as-of date.",
            )
        portfolio_totals = dict(baseline.metadata["portfolio_totals"])
        all_vendors = [dict(v) for v in baseline.metadata["vendor_breakdown"]]
        effective_as_of = str(baseline.metadata.get("as_of_date") or "")
        cov = list(baseline.coverage)

    target_query = (plan.hypothetical_target_vendor or "").strip()
    matches: list[dict[str, Any]] = []
    if target_query:
        matches = _match_vendor_candidates(target_query, all_vendors)
    else:
        q_norm = _normalize_vendor_label(question)
        q_low = question.lower()
        name_hits = [
            v
            for v in all_vendors
            if (len(_normalize_vendor_label(str(v.get("vendor_name", "")))) >= 4 and _normalize_vendor_label(str(v.get("vendor_name", ""))) in q_norm)
            or (str(v.get("vendor_id", "")).lower() and str(v.get("vendor_id", "")).lower() in q_low.split())
        ]
        if len(name_hits) == 1:
            matches = name_hits
        elif len(name_hits) > 1:
            matches = name_hits
        elif prior_is_vendor:
            prior_v_rows = prior_meta.get("vendor_breakdown") or []
            if len(prior_v_rows) == 1 or prior_meta.get("vendor_query"):
                pv_id = str((prior_v_rows[0] if prior_v_rows else {}).get("vendor_id") or "")
                if pv_id:
                    matches = _match_vendor_candidates(pv_id, all_vendors)

    if not matches:
        return (
            None,
            "Could you clarify which vendor you want to hypothetically pay? "
            "Please provide the vendor name or vendor ID (for example, Raghavendra Rice Traders or V044).",
        )
    if len(matches) > 1:
        names = ", ".join(f"{m['vendor_name']} ({m['vendor_id']})" for m in matches[:5])
        return (
            None,
            f"Multiple vendors matched ({names}). Please clarify which exact vendor payment you want to model.",
        )

    target = matches[0]
    v_out = Decimal(target["outstanding_raw"])
    v_ovd = Decimal(target["overdue_raw"])
    v_nyd = Decimal(target.get("not_yet_due_raw") or max(Decimal("0.00"), v_out - v_ovd))
    port_out = Decimal(portfolio_totals["total_outstanding_raw"])
    port_ovd = Decimal(portfolio_totals["total_overdue_raw"])
    port_nyd = Decimal(portfolio_totals.get("total_not_yet_due_raw") or max(Decimal("0.00"), port_out - port_ovd))

    if v_out <= Decimal("0.00"):
        return (
            None,
            f"{target['vendor_name']} ({target['vendor_id']}) already has ₹0.00 outstanding balance as of {effective_as_of}. "
            "Please clarify which vendor with an open balance you want to pay.",
        )

    q_low = question.lower()
    requested_amt = _parse_decimal_str(plan.hypothetical_resolved_amount)
    if plan.hypothetical_resolved_amount is not None:
        if requested_amt is None or requested_amt <= Decimal("0.00"):
            return (
                None,
                "The assumed vendor payment amount could not be read as a positive INR value. Please clarify the amount.",
            )
        if requested_amt > v_out + Decimal("0.01"):
            return (
                None,
                f"The assumed payment ({format_inr(requested_amt)}) exceeds {target['vendor_name']}'s outstanding balance of "
                f"{format_inr(v_out)}. Please clarify whether you want to pay up to {format_inr(v_out)}.",
            )
        pay_amt = min(requested_amt, v_out)
        overdue_reduction = min(pay_amt, v_ovd)
        nyd_reduction = min(pay_amt - overdue_reduction, v_nyd)
        scope_used = "custom"
    elif (
        plan.hypothetical_payment_scope == "overdue"
        or plan.hypothetical_action == "pay_vendor_overdue"
        or ("overdue" in q_low and "outstanding" not in q_low)
    ):
        pay_amt = v_ovd
        overdue_reduction = v_ovd
        nyd_reduction = Decimal("0.00")
        scope_used = "overdue"
    else:
        pay_amt = v_out
        overdue_reduction = min(pay_amt, v_ovd)
        nyd_reduction = min(pay_amt - overdue_reduction, v_nyd)
        scope_used = "outstanding"

    new_v_out = max(Decimal("0.00"), (v_out - pay_amt).quantize(Decimal("0.01")))
    new_v_ovd = max(Decimal("0.00"), (v_ovd - overdue_reduction).quantize(Decimal("0.01")))
    new_v_nyd = max(Decimal("0.00"), (v_nyd - nyd_reduction).quantize(Decimal("0.01")))
    new_v_hyp_paid = (Decimal(target.get("hypothetical_paid_raw") or "0.00") + pay_amt).quantize(Decimal("0.01"))

    new_port_out = max(Decimal("0.00"), (port_out - pay_amt).quantize(Decimal("0.01")))
    new_port_ovd = max(Decimal("0.00"), (port_ovd - overdue_reduction).quantize(Decimal("0.01")))
    new_port_nyd = max(Decimal("0.00"), (port_nyd - nyd_reduction).quantize(Decimal("0.01")))

    updated_vendors: list[dict[str, Any]] = []
    for v in all_vendors:
        v_copy = dict(v)
        v_copy.setdefault("original_outstanding_raw", v_copy["outstanding_raw"])
        v_copy.setdefault("original_overdue_raw", v_copy["overdue_raw"])
        v_copy.setdefault(
            "original_not_yet_due_raw",
            v_copy.get("not_yet_due_raw")
            or f"{max(Decimal('0.00'), Decimal(v_copy['outstanding_raw']) - Decimal(v_copy['overdue_raw'])):.2f}",
        )
        v_copy.setdefault("original_outstanding_inr", format_inr(v_copy["original_outstanding_raw"]))
        v_copy.setdefault("original_overdue_inr", format_inr(v_copy["original_overdue_raw"]))
        v_copy.setdefault("original_not_yet_due_inr", format_inr(v_copy["original_not_yet_due_raw"]))
        v_copy.setdefault("hypothetical_paid_raw", "0.00")
        v_copy.setdefault("hypothetical_paid_inr", "₹0.00")

        if v_copy["vendor_id"] == target["vendor_id"]:
            v_copy["paid_raw"] = f"{(Decimal(v_copy['paid_raw']) + pay_amt).quantize(Decimal('0.01')):.2f}"
            v_copy["outstanding_raw"] = f"{new_v_out:.2f}"
            v_copy["overdue_raw"] = f"{new_v_ovd:.2f}"
            v_copy["not_yet_due_raw"] = f"{new_v_nyd:.2f}"
            v_copy["outstanding_inr"] = format_inr(new_v_out)
            v_copy["overdue_inr"] = format_inr(new_v_ovd)
            v_copy["not_yet_due_inr"] = format_inr(new_v_nyd)
            v_copy["hypothetical_paid_raw"] = f"{new_v_hyp_paid:.2f}"
            v_copy["hypothetical_paid_inr"] = format_inr(new_v_hyp_paid)
        else:
            v_copy.setdefault("not_yet_due_raw", v_copy["original_not_yet_due_raw"])
            v_copy.setdefault("not_yet_due_inr", v_copy["original_not_yet_due_inr"])
        updated_vendors.append(v_copy)

    prior_actions = list(prior_meta.get("hypothetical_actions") or [])
    new_actions = [
        *prior_actions,
        {
            "step": len(prior_actions) + 1,
            "vendor_id": target["vendor_id"],
            "vendor_name": target["vendor_name"],
            "payment_scope": scope_used,
            "amount_raw": f"{pay_amt:.2f}",
            "amount_inr": format_inr(pay_amt),
            "overdue_reduced_raw": f"{overdue_reduction:.2f}",
            "not_yet_due_reduced_raw": f"{nyd_reduction:.2f}",
        },
    ]

    remaining_overdue_vendors = sorted(
        [v for v in updated_vendors if Decimal(v["overdue_raw"]) > Decimal("0.00")],
        key=lambda x: (Decimal(x["overdue_raw"]), int(x.get("oldest_overdue_days") or 0), Decimal(x["outstanding_raw"])),
        reverse=True,
    )
    highest = remaining_overdue_vendors[0] if remaining_overdue_vendors else None

    rows_out = [
        {
            "vendor_id": v["vendor_id"],
            "vendor_name": v["vendor_name"],
            "remaining_overdue_inr": v["overdue_inr"],
            "remaining_outstanding_inr": v["outstanding_inr"],
            "remaining_not_yet_due_inr": v["not_yet_due_inr"],
            "oldest_overdue_days": int(v.get("oldest_overdue_days") or 0),
        }
        for v in remaining_overdue_vendors[:5]
    ]

    summary = {
        "scenario_type": "HYPOTHETICAL SCENARIO (actual purchase invoices and bank balances unchanged)",
        "reporting_scope": f"as_of_date={effective_as_of}"
        + (f", invoice_date_filter={d_from} to {d_to}" if d_from or d_to else ""),
        "applied_hypothetical_actions_summary": "; ".join(
            f"{a['vendor_name']} ({a['vendor_id']}): {a['amount_inr']} ({a['payment_scope']})"
            for a in new_actions
        ),
        "hypothetically_paid_vendor": f"{target['vendor_name']} ({target['vendor_id']})",
        "hypothetically_paid_amount_inr": format_inr(pay_amt),
        "baseline_total_outstanding_inr": format_inr(port_out),
        "baseline_total_overdue_inr": format_inr(port_ovd),
        "remaining_total_outstanding_inr": format_inr(new_port_out),
        "remaining_total_overdue_inr": format_inr(new_port_ovd),
        "remaining_total_not_yet_due_inr": format_inr(new_port_nyd),
        "highest_remaining_overdue_vendor": f"{highest['vendor_name']} ({highest['vendor_id']})" if highest else "None",
        "highest_remaining_overdue_amount_inr": highest["overdue_inr"] if highest else "₹0.00",
        "remaining_overdue_vendor_count": len(remaining_overdue_vendors),
    }

    hyp_result = MetricExecutionResult(
        metric_id="hypothetical_vendor_payment_scenario",
        display_name="Hypothetical Vendor Payment Scenario",
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=cov,
        assumptions=[
            "Hypothetical calculation only: no payment transaction was created, no invoice status was modified, and bank balances remain unchanged.",
            f"Calculations computed strictly in Decimal against the tenant vendor payable baseline as of {effective_as_of}.",
        ],
        metadata={
            "domain": "vendor",
            "is_hypothetical": True,
            "as_of_date": effective_as_of,
            "date_from": d_from.isoformat() if d_from else None,
            "date_to": d_to.isoformat() if d_to else None,
            "portfolio_totals": {
                "total_invoiced_raw": portfolio_totals.get("total_invoiced_raw", "0.00"),
                "total_paid_raw": f"{(Decimal(portfolio_totals.get('total_paid_raw', '0.00')) + pay_amt).quantize(Decimal('0.01')):.2f}",
                "total_outstanding_raw": f"{new_port_out:.2f}",
                "total_overdue_raw": f"{new_port_ovd:.2f}",
                "total_not_yet_due_raw": f"{new_port_nyd:.2f}",
                "total_outstanding_inr": format_inr(new_port_out),
                "total_overdue_inr": format_inr(new_port_ovd),
                "total_not_yet_due_inr": format_inr(new_port_nyd),
            },
            "vendor_breakdown": updated_vendors,
            "hypothetical_actions": new_actions,
            "paid_vendor_id": target["vendor_id"],
        },
    )
    return hyp_result, None


def _is_read_only_scenario_enquiry(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
) -> bool:
    """Distinguish read-only scenario balance enquiries from new hypothetical payment/resolution actions."""
    if (
        plan.intent == "hypothetical_scenario_query"
        or plan.hypothetical_mode == "query_state"
        or plan.hypothetical_action == "inspect_scenario"
    ):
        return True

    prior_meta = (prior_context.result.metadata or {}) if prior_context else {}
    if not prior_meta.get("is_hypothetical"):
        return False

    q_low = question.lower()
    has_new_payment_verb = bool(
        re.search(r"\b(assume|assuming|suppose|what if|if)\s+(?:we|i)\s+(?:also\s+)?pay\b", q_low)
        or re.search(r"\b(?:also\s+)?pay\s+(?:this|its|their|another|rs\.?|₹|\d)", q_low)
        or re.search(r"\b(receives?|mark\s+.*\s+paid|resolve\b)", q_low)
    )
    if has_new_payment_verb:
        return False

    enquiry_markers = (
        "how much would i still owe",
        "how much do i still owe",
        "still owe",
        "after those",
        "is any of that amount overdue",
        "is any of it overdue",
        "entirely not yet due",
        "what remains after those",
        "which vendor has the highest remaining",
        "show my updated hypothetical",
        "updated hypothetical payables",
    )
    return any(marker in q_low for marker in enquiry_markers)


def _execute_vendor_scenario_query(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
) -> tuple[MetricExecutionResult | None, str | None]:
    """Read-only inspection of current in-memory vendor hypothetical scenario state without modifying balances."""
    prior_meta = (prior_context.result.metadata or {}) if prior_context else {}
    if not (
        prior_context is not None
        and prior_context.result.status == "ok"
        and prior_meta.get("domain") == "vendor"
        and prior_meta.get("is_hypothetical") is True
        and prior_meta.get("vendor_breakdown")
        and prior_meta.get("portfolio_totals")
    ):
        return (
            None,
            "There is no active hypothetical vendor payment scenario in this chat yet. "
            "Please apply a hypothetical vendor payment first (for example, 'Assume I pay Raghavendra Rice Traders' entire outstanding balance today').",
        )

    all_vendors = [dict(v) for v in prior_meta["vendor_breakdown"]]
    portfolio_totals = dict(prior_meta["portfolio_totals"])
    prior_actions = list(prior_meta.get("hypothetical_actions") or [])
    effective_as_of = str(prior_meta.get("as_of_date") or "")

    port_out = Decimal(portfolio_totals["total_outstanding_raw"])
    port_ovd = Decimal(portfolio_totals["total_overdue_raw"])
    port_nyd = Decimal(portfolio_totals.get("total_not_yet_due_raw") or max(Decimal("0.00"), port_out - port_ovd))

    remaining_overdue_vendors = sorted(
        [v for v in all_vendors if Decimal(v["overdue_raw"]) > Decimal("0.00")],
        key=lambda x: (Decimal(x["overdue_raw"]), int(x.get("oldest_overdue_days") or 0), Decimal(x["outstanding_raw"])),
        reverse=True,
    )
    highest = remaining_overdue_vendors[0] if remaining_overdue_vendors else None

    target_query = (plan.hypothetical_target_vendor or plan.filters.vendor_query or "").strip()
    target_matches: list[dict[str, Any]] = []
    if target_query:
        target_matches = _match_vendor_candidates(target_query, all_vendors)
    else:
        q_norm = _normalize_vendor_label(question)
        q_low = question.lower()
        target_matches = [
            v
            for v in all_vendors
            if (len(_normalize_vendor_label(str(v.get("vendor_name", "")))) >= 4 and _normalize_vendor_label(str(v.get("vendor_name", ""))) in q_norm)
            or (str(v.get("vendor_id", "")).lower() and str(v.get("vendor_id", "")).lower() in q_low.split())
        ]

    if target_query and not target_matches:
        return (
            None,
            f"I couldn't find '{target_query}' in the current hypothetical vendor scenario. "
            "Please clarify which vendor's remaining scenario balance you want to check.",
        )
    if len(target_matches) > 1:
        names = ", ".join(f"{m['vendor_name']} ({m['vendor_id']})" for m in target_matches[:5])
        return (
            None,
            f"Multiple vendors matched ({names}). Please clarify which vendor's hypothetical balance you want to check.",
        )

    actions_summary = "; ".join(
        f"{a['vendor_name']} ({a['vendor_id']}): {a['amount_inr']} ({a['payment_scope']})"
        for a in prior_actions
    )
    scope_txt = f"as_of_date={effective_as_of}"
    if prior_meta.get("date_from") or prior_meta.get("date_to"):
        scope_txt += f", invoice_date_filter={prior_meta.get('date_from')} to {prior_meta.get('date_to')}"

    summary: dict[str, Any] = {
        "scenario_type": "HYPOTHETICAL SCENARIO — BALANCE ENQUIRY (read-only; no new payment applied; actual database unchanged)",
        "reporting_scope": scope_txt,
        "applied_hypothetical_actions_summary": actions_summary or "None",
        "remaining_total_outstanding_inr": format_inr(port_out),
        "remaining_total_overdue_inr": format_inr(port_ovd),
        "remaining_total_not_yet_due_inr": format_inr(port_nyd),
        "highest_remaining_overdue_vendor": f"{highest['vendor_name']} ({highest['vendor_id']})" if highest else "None",
        "highest_remaining_overdue_amount_inr": highest["overdue_inr"] if highest else "₹0.00",
    }

    rows_out: list[dict[str, Any]]
    if len(target_matches) == 1:
        v = target_matches[0]
        orig_out = Decimal(v.get("original_outstanding_raw") or v["outstanding_raw"])
        orig_ovd = Decimal(v.get("original_overdue_raw") or v["overdue_raw"])
        orig_nyd = Decimal(v.get("original_not_yet_due_raw") or max(Decimal("0.00"), orig_out - orig_ovd))
        hyp_paid = Decimal(v.get("hypothetical_paid_raw") or "0.00")
        rem_out = Decimal(v["outstanding_raw"])
        rem_ovd = Decimal(v["overdue_raw"])
        rem_nyd = Decimal(v.get("not_yet_due_raw") or max(Decimal("0.00"), rem_out - rem_ovd))

        if rem_out == Decimal("0.00"):
            status_lbl = "Zero balance remaining (₹0.00 overdue, ₹0.00 not yet due)"
        elif rem_ovd == Decimal("0.00"):
            status_lbl = f"Entirely not yet due ({format_inr(rem_nyd)} not yet due; ₹0.00 overdue)"
        elif rem_nyd == Decimal("0.00"):
            status_lbl = f"Entirely overdue ({format_inr(rem_ovd)} overdue; ₹0.00 not yet due)"
        else:
            status_lbl = f"Mixed: {format_inr(rem_ovd)} overdue and {format_inr(rem_nyd)} not yet due"

        summary.update(
            {
                "scenario_target_vendor": f"{v['vendor_name']} ({v['vendor_id']})",
                "original_vendor_outstanding_inr": format_inr(orig_out),
                "original_vendor_overdue_inr": format_inr(orig_ovd),
                "original_vendor_not_yet_due_inr": format_inr(orig_nyd),
                "cumulative_hypothetical_paid_vendor_inr": format_inr(hyp_paid),
                "remaining_vendor_outstanding_inr": format_inr(rem_out),
                "remaining_vendor_overdue_inr": format_inr(rem_ovd),
                "remaining_vendor_not_yet_due_inr": format_inr(rem_nyd),
                "overdue_vs_not_yet_due_status": status_lbl,
            }
        )
        rows_out = [
            {
                "vendor_id": v["vendor_id"],
                "vendor_name": v["vendor_name"],
                "original_outstanding_inr": format_inr(orig_out),
                "original_overdue_inr": format_inr(orig_ovd),
                "original_not_yet_due_inr": format_inr(orig_nyd),
                "hypothetical_paid_inr": format_inr(hyp_paid),
                "remaining_outstanding_inr": format_inr(rem_out),
                "remaining_overdue_inr": format_inr(rem_ovd),
                "remaining_not_yet_due_inr": format_inr(rem_nyd),
                "oldest_overdue_days": int(v.get("oldest_overdue_days") or 0),
            }
        ]
    else:
        rows_out = [
            {
                "vendor_id": v["vendor_id"],
                "vendor_name": v["vendor_name"],
                "remaining_overdue_inr": v["overdue_inr"],
                "remaining_outstanding_inr": v["outstanding_inr"],
                "remaining_not_yet_due_inr": v.get("not_yet_due_inr") or format_inr(
                    max(Decimal("0.00"), Decimal(v["outstanding_raw"]) - Decimal(v["overdue_raw"]))
                ),
                "oldest_overdue_days": int(v.get("oldest_overdue_days") or 0),
            }
            for v in remaining_overdue_vendors[:5]
        ]

    # Preserve scenario state metadata completely unchanged (read-only enquiry)
    query_result = MetricExecutionResult(
        metric_id="hypothetical_vendor_scenario_query",
        display_name="Hypothetical Vendor Scenario Balance Enquiry",
        status="ok",
        summary=summary,
        rows=rows_out,
        coverage=list(prior_context.result.coverage),
        assumptions=[
            "Read-only enquiry against the active hypothetical scenario: no additional payment was subtracted and database records remain unchanged.",
        ],
        metadata=dict(prior_meta),
    )
    return query_result, None


def _execute_hypothetical_followup(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
    *,
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
) -> tuple[MetricExecutionResult | None, str | None]:
    """Dispatch hypothetical enquiries and actions deterministically without cross-domain or duplicate-payment bugs."""
    if _is_read_only_scenario_enquiry(question, plan, prior_context):
        domain = _detect_hypothetical_domain(question, plan, prior_context)
        if domain == "aggregator":
            prior_meta = (prior_context.result.metadata or {}) if prior_context else {}
            if prior_context is not None and prior_meta.get("domain") == "aggregator" and prior_meta.get("is_hypothetical"):
                res_copy = MetricExecutionResult(
                    metric_id="hypothetical_settlement_scenario",
                    display_name=prior_context.result.display_name,
                    status="ok",
                    summary=dict(prior_context.result.summary),
                    rows=list(prior_context.result.rows),
                    coverage=list(prior_context.result.coverage),
                    assumptions=[
                        "Read-only enquiry against the active hypothetical settlement scenario: database records remain unchanged."
                    ],
                    metadata=dict(prior_meta),
                )
                return res_copy, None
            return (
                None,
                "There is no active hypothetical aggregator settlement scenario in this chat yet. "
                "Please ask your aggregator comparison question and apply a hypothetical assumption first.",
            )
        return _execute_vendor_scenario_query(question, plan, prior_context)

    domain = _detect_hypothetical_domain(question, plan, prior_context)
    if domain == "vendor":
        return _execute_vendor_hypothetical_followup(
            question,
            plan,
            prior_context,
            session_factory=session_factory,
            tenant_id=tenant_id,
        )
    return _execute_aggregator_hypothetical_followup(question, plan, prior_context)


def _extract_budget_inr(plan: FinancialQueryPlan, question: str) -> Decimal | None:
    """Parse explicit budget INR value from budget_amount_inr or natural-language lakhs/crores text."""
    direct = _parse_decimal_str(plan.budget_amount_inr)
    if direct is not None and direct > Decimal("0.00"):
        return direct
    q_low = question.lower().replace(",", "")
    m_lakh = re.search(r"(\d+(?:\.\d+)?)\s*(?:lakh|lakhs|lac|lacs)\b", q_low)
    if m_lakh:
        return (Decimal(m_lakh.group(1)) * Decimal("100000")).quantize(Decimal("0.01"))
    m_cr = re.search(r"(\d+(?:\.\d+)?)\s*(?:crore|crores|cr)\b", q_low)
    if m_cr:
        return (Decimal(m_cr.group(1)) * Decimal("10000000")).quantize(Decimal("0.01"))
    m_num = re.search(r"(?:₹|rs\.?|inr)?\s*(\d{4,12}(?:\.\d{1,2})?)", q_low)
    if m_num:
        return Decimal(m_num.group(1)).quantize(Decimal("0.01"))
    return None


def _execute_payment_budget_plan(
    question: str,
    plan: FinancialQueryPlan,
    prior_context: PriorQueryContext | None,
    *,
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
) -> tuple[MetricExecutionResult | None, str | None]:
    """Deterministically prioritize overdue vendor payouts within an explicit INR treasury budget."""
    budget = _extract_budget_inr(plan, question)
    if budget is None or budget <= Decimal("0.00"):
        return (
            None,
            "Please specify a valid positive payment budget in INR (for example, 'I have ₹5,00,000 today—who should I pay?').",
        )

    prior_meta = (prior_context.result.metadata or {}) if prior_context else {}
    as_of_dt = (
        plan.filters.as_of_date
        or (_parse_iso_date(prior_meta.get("as_of_date")) if prior_meta.get("domain") == "vendor" else None)
    )

    with tenant_session(session_factory, tenant_id) as sess:
        baseline = resolve_vendor_portfolio_baseline(
            sess,
            tenant_id=tenant_id,
            as_of_date=as_of_dt,
            date_from=plan.filters.date_from,
            date_to=plan.filters.date_to,
        )
        bank_plan = FinancialQueryPlan(intent="metric_query", metric_id="bank_closing_balance")
        bank_res = execute_metric_plan(sess, tenant_id=tenant_id, plan=bank_plan)

    if baseline.status != "ok" or not baseline.metadata.get("vendor_breakdown"):
        return (
            None,
            "No committed vendor payables exist in the database to build a payment plan yet.",
        )

    portfolio_totals = dict(baseline.metadata["portfolio_totals"])
    all_vendors = [dict(v) for v in baseline.metadata["vendor_breakdown"]]
    effective_as_of = str(baseline.metadata.get("as_of_date") or "2026-11-30")
    port_out = Decimal(portfolio_totals["total_outstanding_raw"])
    port_ovd = Decimal(portfolio_totals["total_overdue_raw"])
    port_nyd = Decimal(portfolio_totals.get("total_not_yet_due_raw") or max(Decimal("0.00"), port_out - port_ovd))

    closing_bank_raw = _parse_decimal_str(str(bank_res.summary.get("closing_bank_balance_inr") or "")) if bank_res.status == "ok" else None

    overdue_candidates = [v for v in all_vendors if Decimal(v["overdue_raw"]) > Decimal("0.00")]
    if not overdue_candidates:
        return (
            None,
            f"All vendors have ₹0.00 overdue as of {effective_as_of}. No overdue payments are required.",
        )

    strategy = plan.budget_strategy
    if strategy == "highest_overdue_first":
        overdue_candidates.sort(
            key=lambda x: (Decimal(x["overdue_raw"]), int(x.get("oldest_overdue_days") or 0), Decimal(x["outstanding_raw"])),
            reverse=True,
        )
    elif strategy == "clear_most_vendors":
        overdue_candidates.sort(
            key=lambda x: (Decimal(x["overdue_raw"]), -int(x.get("oldest_overdue_days") or 0)),
        )
    else:
        overdue_candidates.sort(
            key=lambda x: (int(x.get("oldest_overdue_days") or 0), Decimal(x["overdue_raw"]), Decimal(x["outstanding_raw"])),
            reverse=True,
        )

    remaining_budget = budget
    allocated_by_id: dict[str, Decimal] = {}
    planned_rows: list[dict[str, Any]] = []
    actions_log: list[dict[str, Any]] = []
    vendors_cleared = 0

    for idx, v in enumerate(overdue_candidates, start=1):
        if remaining_budget <= Decimal("0.00"):
            break
        v_ovd = Decimal(v["overdue_raw"])
        pay_amt = min(remaining_budget, v_ovd).quantize(Decimal("0.01"))
        if pay_amt <= Decimal("0.00"):
            continue
        remaining_budget = (remaining_budget - pay_amt).quantize(Decimal("0.01"))
        allocated_by_id[v["vendor_id"]] = pay_amt
        ovd_after = (v_ovd - pay_amt).quantize(Decimal("0.01"))
        if ovd_after == Decimal("0.00"):
            vendors_cleared += 1
        planned_rows.append(
            {
                "vendor_id": v["vendor_id"],
                "vendor_name": v["vendor_name"],
                "planned_payment_inr": format_inr(pay_amt),
                "overdue_before_inr": v["overdue_inr"],
                "overdue_after_inr": format_inr(ovd_after),
                "clearance_status": "Cleared overdue" if ovd_after == Decimal("0.00") else "Partial overdue payment",
                "oldest_overdue_days": int(v.get("oldest_overdue_days") or 0),
                "credit_terms_days": int(v.get("credit_days") or 0),
            }
        )
        actions_log.append(
            {
                "step": idx,
                "vendor_id": v["vendor_id"],
                "vendor_name": v["vendor_name"],
                "payment_scope": "overdue" if ovd_after == Decimal("0.00") else "custom",
                "amount_raw": f"{pay_amt:.2f}",
                "amount_inr": format_inr(pay_amt),
                "overdue_reduced_raw": f"{pay_amt:.2f}",
                "not_yet_due_reduced_raw": "0.00",
            }
        )

    total_allocated = (budget - remaining_budget).quantize(Decimal("0.01"))
    updated_vendors: list[dict[str, Any]] = []
    for v in all_vendors:
        v_copy = dict(v)
        v_copy.setdefault("original_outstanding_raw", v_copy["outstanding_raw"])
        v_copy.setdefault("original_overdue_raw", v_copy["overdue_raw"])
        v_copy.setdefault("original_not_yet_due_raw", v_copy.get("not_yet_due_raw") or "0.00")
        v_copy.setdefault("original_outstanding_inr", format_inr(v_copy["original_outstanding_raw"]))
        v_copy.setdefault("original_overdue_inr", format_inr(v_copy["original_overdue_raw"]))
        v_copy.setdefault("original_not_yet_due_inr", format_inr(v_copy["original_not_yet_due_raw"]))
        paid_this = allocated_by_id.get(v_copy["vendor_id"], Decimal("0.00"))
        if paid_this > Decimal("0.00"):
            new_out = max(Decimal("0.00"), Decimal(v_copy["outstanding_raw"]) - paid_this).quantize(Decimal("0.01"))
            new_ovd = max(Decimal("0.00"), Decimal(v_copy["overdue_raw"]) - paid_this).quantize(Decimal("0.01"))
            v_copy["paid_raw"] = f"{(Decimal(v_copy['paid_raw']) + paid_this).quantize(Decimal('0.01')):.2f}"
            v_copy["outstanding_raw"] = f"{new_out:.2f}"
            v_copy["overdue_raw"] = f"{new_ovd:.2f}"
            v_copy["outstanding_inr"] = format_inr(new_out)
            v_copy["overdue_inr"] = format_inr(new_ovd)
            v_copy["hypothetical_paid_raw"] = f"{paid_this:.2f}"
            v_copy["hypothetical_paid_inr"] = format_inr(paid_this)
        updated_vendors.append(v_copy)

    new_port_out = max(Decimal("0.00"), (port_out - total_allocated).quantize(Decimal("0.01")))
    new_port_ovd = max(Decimal("0.00"), (port_ovd - total_allocated).quantize(Decimal("0.01")))
    remaining_overdue_vendors = sorted(
        [v for v in updated_vendors if Decimal(v["overdue_raw"]) > Decimal("0.00")],
        key=lambda x: (Decimal(x["overdue_raw"]), int(x.get("oldest_overdue_days") or 0)),
        reverse=True,
    )
    highest = remaining_overdue_vendors[0] if remaining_overdue_vendors else None

    summary: dict[str, Any] = {
        "scenario_type": "HYPOTHETICAL TREASURY PAYMENT PLAN (read-only recommendation; no invoices paid or bank debits created)",
        "reporting_scope": f"as_of_date={effective_as_of}",
        "payment_budget_inr": format_inr(budget),
        "budget_strategy": strategy.replace("_", " "),
        "budget_allocated_inr": format_inr(total_allocated),
        "budget_unspent_inr": format_inr(remaining_budget),
        "vendors_cleared_fully_count": vendors_cleared,
        "baseline_total_overdue_inr": format_inr(port_ovd),
        "remaining_total_outstanding_inr": format_inr(new_port_out),
        "remaining_total_overdue_inr": format_inr(new_port_ovd),
        "highest_remaining_overdue_vendor": f"{highest['vendor_name']} ({highest['vendor_id']})" if highest else "None",
        "highest_remaining_overdue_amount_inr": highest["overdue_inr"] if highest else "₹0.00",
    }
    if closing_bank_raw is not None:
        summary["closing_bank_balance_before_inr"] = format_inr(closing_bank_raw)
        summary["projected_bank_balance_after_inr"] = format_inr(closing_bank_raw - total_allocated)

    assumptions = [
        "Hypothetical treasury recommendation only: no payments have been executed and database balances remain unchanged.",
        f"Prioritized overdue invoices strictly by {strategy.replace('_', ' ')} as of {effective_as_of}.",
    ]
    if closing_bank_raw is not None and total_allocated > closing_bank_raw:
        assumptions.append(
            f"Warning: Planned payout ({format_inr(total_allocated)}) exceeds latest closing bank balance ({format_inr(closing_bank_raw)})."
        )

    plan_result = MetricExecutionResult(
        metric_id="hypothetical_treasury_payment_plan",
        display_name="Hypothetical Vendor Payment Priority Plan",
        status="ok",
        summary=summary,
        rows=planned_rows[:20],
        coverage=list(baseline.coverage),
        assumptions=assumptions,
        metadata={
            "domain": "vendor",
            "is_hypothetical": True,
            "as_of_date": effective_as_of,
            "date_from": plan.filters.date_from.isoformat() if plan.filters.date_from else None,
            "date_to": plan.filters.date_to.isoformat() if plan.filters.date_to else None,
            "portfolio_totals": {
                "total_invoiced_raw": portfolio_totals.get("total_invoiced_raw", "0.00"),
                "total_paid_raw": f"{(Decimal(portfolio_totals.get('total_paid_raw', '0.00')) + total_allocated).quantize(Decimal('0.01')):.2f}",
                "total_outstanding_raw": f"{new_port_out:.2f}",
                "total_overdue_raw": f"{new_port_ovd:.2f}",
                "total_not_yet_due_raw": f"{port_nyd:.2f}",
                "total_outstanding_inr": format_inr(new_port_out),
                "total_overdue_inr": format_inr(new_port_ovd),
                "total_not_yet_due_inr": format_inr(port_nyd),
            },
            "vendor_breakdown": updated_vendors,
            "hypothetical_actions": actions_log,
            "audit_trail": baseline.metadata.get("audit_trail"),
        },
    )
    return plan_result, None


def build_audit_proof_text(prior_context: PriorQueryContext | None) -> str:
    """Render deterministic formula, date basis, row count, and Excel lineage for the previous answer."""
    if prior_context is None or prior_context.result.status != "ok":
        return (
            "*Audit Trail / Calculation Proof*\n"
            "No completed financial calculation exists in this chat yet. "
            "Ask a financial question first, then type /proof or 'Show proof'."
        )

    res = prior_context.result
    meta = res.metadata or {}
    audit = meta.get("audit_trail") or {}
    lines = ["*Audit Trail & Calculation Proof*"]
    lines.append(f"• *Metric:* `{audit.get('metric_id') or res.metric_id}` ({res.display_name})")
    if audit.get("methodology"):
        lines.append(f"• *Formula / Methodology:* `{audit['methodology']}`")
    elif meta.get("is_hypothetical"):
        lines.append("• *Methodology:* Deterministic Python Decimal arithmetic on prior validated baseline (read-only scenario)")
    if audit.get("date_column"):
        lines.append(f"• *Date Column Filtered:* `{audit['date_column']}`")
    elif meta.get("date_basis"):
        lines.append(f"• *Date Basis:* `{meta['date_basis']}`")
    applied_filters = audit.get("applied_filters") or prior_context.plan.filters.model_dump(mode="json", exclude_none=True)
    lines.append(f"• *Applied Filters:* `{applied_filters or 'None (full tenant scope)'}`")
    if audit.get("source_tables"):
        lines.append(f"• *PostgreSQL Tables:* {', '.join(f'`{t}`' for t in audit['source_tables'])}")
    if audit.get("matched_rows") is not None:
        lines.append(f"• *Matched Database Rows:* {audit['matched_rows']}")
    if res.coverage:
        cov = res.coverage[0]
        if cov.min_date and cov.max_date:
            lines.append(f"• *Table Date Coverage:* `{cov.table_name}` ({cov.min_date} to {cov.max_date}, {cov.total_rows_in_tenant} total tenant rows)")

    lineage = audit.get("sample_lineage") or []
    if lineage:
        refs = ", ".join(f"{item['source_sheet']} row {item['source_row_number']}" for item in lineage[:5])
        lines.append(f"• *Sample Source Sheet Lineage:* {refs}")

    actions = meta.get("hypothetical_actions") or []
    if actions:
        act_txt = "; ".join(f"Step {a['step']}: {a['vendor_name']} ({a['amount_inr']})" for a in actions)
        lines.append(f"• *Hypothetical Adjustments Applied:* {act_txt}")

    return "\n".join(lines)


def _plan_question_with_client(
    planner: FinancialAIClient,
    question: str,
    *,
    history: list[dict[str, str]] | None,
    prior_context: PriorQueryContext | None,
) -> FinancialQueryPlan:
    """Invoke planner passing structured prior_context only when supported by its signature."""
    sig = inspect.signature(planner.plan_financial_question)
    params = sig.parameters
    accepts_prior = "prior_context" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )
    if accepts_prior:
        return planner.plan_financial_question(question, history=history, prior_context=prior_context)
    return planner.plan_financial_question(question, history=history)


def help_message_text() -> str:
    return (
        "*Hey there! I'm Oota CFO — your restaurant finance partner.*\n"
        "You can chat with me by text or voice note anytime, and every number comes straight from your verified books:\n"
        "• How much did Zomato or Swiggy pay us in October?\n"
        "• Which vendors have outstanding or overdue payments?\n"
        "• Which outlet performed best last month?\n"
        "• What was our average order value (AOV) in October and November?\n"
        "• I have ₹5,00,000 today — which vendors should I pay first?\n"
        "• Compare aggregator payouts against POS sales.\n\n"
        "Handy shortcuts: /digest (daily brief), /report [YYYY-MM] (PDF board pack), /proof (row-level audit trail), /status, /reset\n\n"
        "What would you like to look into first?"
    )


_GREETING_REPLIES: tuple[str, ...] = (
    "Hey! Hope service is going smoothly today 😊 Whenever you're ready, ask me anything about sales, Swiggy/Zomato payouts, vendor bills, or type /digest for a quick pulse check.",
    "Hello! Great to see you here 👋 Want to check how an outlet performed, review overdue vendors, or pull a quick /digest?",
    "Hi there! Ready whenever you are — feel free to type a question or drop a quick voice note about your restaurant numbers.",
)

_THANKS_REPLIES: tuple[str, ...] = (
    "You're very welcome! Glad that helped 😊 Just ping me anytime if another question comes up.",
    "Happy to help! Let me know if you'd like to dig into any other outlet, vendor, or payout numbers.",
    "Anytime at all! Always here whenever you want to double-check the books or run a quick what-if check.",
)

_GOODBYE_REPLIES: tuple[str, ...] = (
    "Goodbye! Wishing you a great, smooth service ahead 👋 Reach out anytime you need a hand with the numbers.",
    "Take care and talk soon! Have a wonderful rest of your day 😊",
    "See you later! Whenever you want to check sales, payables, or grab a PDF pack, I'll be right here.",
)


def _pick_variant(options: tuple[str, ...], seed_text: str) -> str:
    idx = sum(ord(ch) for ch in seed_text.strip()) % len(options)
    return options[idx]


def _detect_small_talk_tone(question: str, explicit_tone: str | None) -> str:
    q = question.strip().lower()
    if any(kw in q for kw in ("bye", "goodbye", "good night", "see you", "talk later", "take care", "catch you", "that's all", "thats all")):
        return "goodbye"
    if any(kw in q for kw in ("thank you", "thanks", "thank u", "thx", "ty ", "appreciate it", "much appreciated")):
        return "thanks"
    if explicit_tone in ("greeting", "thanks", "goodbye", "help"):
        return explicit_tone
    if any(kw in q for kw in ("help", "what can you do", "commands", "how to use")):
        return "help"
    if any(kw in q for kw in ("hi", "hello", "hey", "good morning", "good afternoon", "good evening", "namaste", "how are you")):
        return "greeting"
    return "help"


def render_conversational_reply(question: str, plan: FinancialQueryPlan) -> str:
    """Return a warm, natural response for greetings, thank-yous, goodbyes, or help requests."""
    tone = _detect_small_talk_tone(question, plan.conversational_tone)
    if tone == "help":
        return help_message_text()

    # Use Gemini's warm phrasing only if it contains zero numbers or currency symbols (anti-hallucination safety)
    custom = (plan.conversational_reply or "").strip()
    if custom and not re.search(r"₹|\d", custom):
        return custom

    if tone == "thanks":
        return _pick_variant(_THANKS_REPLIES, question)
    if tone == "goodbye":
        return _pick_variant(_GOODBYE_REPLIES, question)
    return _pick_variant(_GREETING_REPLIES, question)


def _natural_closing_nudge(plan: FinancialQueryPlan, exec_res: MetricExecutionResult) -> str | None:
    """Provide a subtle, varied, domain-specific conversational closing on deterministic replies."""
    if exec_res.status != "ok":
        return None
    if plan.intent == "payment_budget_plan":
        return "Would you like to test a different budget amount, or check any vendor's remaining balance?"
    if plan.intent in ("hypothetical_followup", "hypothetical_scenario_query"):
        return "Let me know if you'd like to layer in another hypothetical payment or reset the scenario."
    meta = exec_res.metadata or {}
    domain = str(meta.get("domain") or "")
    seed = f"{plan.metric_id}:{len(exec_res.rows)}"
    if domain == "sales":
        return _pick_variant(
            (
                "Want to zoom into a specific outlet, compare channels, or check `/proof` for the row trail?",
                "Let me know if you'd like to break this down by outlet or compare it with another month!",
                "Feel free to ask if you'd like to see AOV or check how Swiggy and Zomato compared here.",
            ),
            seed,
        )
    if domain == "aggregator":
        return _pick_variant(
            (
                "Would you like to drill down into a specific outlet's payout gap or model resolving one?",
                "Let me know if you'd like to see which settlements made up that difference or run `/proof`.",
            ),
            seed,
        )
    if domain == "vendor":
        return _pick_variant(
            (
                "Want to run a what-if payment simulation or build a priority payout plan for a cash budget today?",
                "Just say the word if you'd like to inspect a specific vendor's aging or test paying them today.",
            ),
            seed,
        )
    return "Happy to dig deeper or pull `/proof` whenever you'd like!"


def answer_financial_question(
    question: str,
    *,
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID,
    settings: Settings,
    history: list[dict[str, str]] | None = None,
    prior_context: PriorQueryContext | None = None,
    ai_client: FinancialAIClient | None = None,
    use_gemini_explanation: bool = True,
) -> FinancialAnswerResult:
    """Plan via Gemini -> validate against allowlist -> query PostgreSQL via RLS -> render answer."""
    planner = ai_client or GeminiFinancialClient(settings)

    try:
        raw_plan = _plan_question_with_client(
            planner,
            question,
            history=history,
            prior_context=prior_context,
        )
        plan = validate_query_plan(raw_plan)
    except ConfigurationError as exc:
        return FinancialAnswerResult(
            reply_text=f"AI assistant is not fully configured yet ({exc.message}).",
            intent="error",
            status="configuration_error",
        )
    except (ExternalServiceError, PlanValidationError) as exc:
        return FinancialAnswerResult(
            reply_text=f"Sorry, I couldn't quite map that to one of our approved calculations ({exc.message}). Could you rephrase it slightly or try asking about sales, payouts, or vendors?",
            intent="error",
            status="planning_error",
        )

    if plan.intent == "greeting_or_help":
        return FinancialAnswerResult(
            reply_text=render_conversational_reply(question, plan),
            intent="greeting_or_help",
            status="greeting",
        )

    if plan.intent == "clarification_needed":
        return FinancialAnswerResult(
            reply_text=plan.clarification_question
            or "Could you clarify which outlet, aggregator, or date period you'd like me to check?",
            intent="clarification_needed",
            status="clarification_needed",
        )

    if plan.intent == "unsupported":
        return FinancialAnswerResult(
            reply_text=render_unsupported_reply(question, plan),
            intent="unsupported",
            status="unsupported",
        )

    if plan.intent == "audit_proof_query":
        return FinancialAnswerResult(
            reply_text=build_audit_proof_text(prior_context),
            intent="audit_proof_query",
            metric_id=prior_context.result.metric_id if prior_context else None,
            status="ok",
        )

    if plan.intent == "payment_budget_plan":
        exec_res, clarif = _execute_payment_budget_plan(
            question,
            plan,
            prior_context,
            session_factory=session_factory,
            tenant_id=tenant_id,
        )
        if clarif is not None or exec_res is None:
            return FinancialAnswerResult(
                reply_text=clarif or "Please specify a valid INR payment budget.",
                intent="clarification_needed",
                status="clarification_needed",
            )
    elif plan.intent in ("hypothetical_followup", "hypothetical_scenario_query"):
        exec_res, clarif = _execute_hypothetical_followup(
            question,
            plan,
            prior_context,
            session_factory=session_factory,
            tenant_id=tenant_id,
        )
        if clarif is not None or exec_res is None:
            return FinancialAnswerResult(
                reply_text=clarif or "Could you clarify which outlet, settlement, or vendor should be adjusted?",
                intent="clarification_needed",
                status="clarification_needed",
            )
    else:
        plan = _resolve_followup_scope(question, plan, prior_context)
        with tenant_session(session_factory, tenant_id) as sess:
            exec_res = execute_metric_plan(sess, tenant_id=tenant_id, plan=plan)

    deterministic_text = render_deterministic_reply(plan, exec_res)
    used_gemini = False
    final_text = deterministic_text
    if use_gemini_explanation and exec_res.status == "ok":
        try:
            explained = planner.explain_financial_result(question, plan=plan, result=exec_res)
            if explained and _passes_explanation_integrity_guard(plan, exec_res, explained):
                final_text = explained
                used_gemini = True
        except Exception:
            final_text = deterministic_text

    if not used_gemini:
        closing = _natural_closing_nudge(plan, exec_res)
        if closing:
            final_text += f"\n\n{closing}"

    if plan.unsupported_topics:
        final_text += "\n\n" + render_unsupported_reply(question, plan)

    return FinancialAnswerResult(
        reply_text=final_text,
        intent=plan.intent,
        metric_id=exec_res.metric_id,
        status=exec_res.status,
        result_payload=exec_res.to_dict(),
        executed_plan=plan if exec_res.status == "ok" else None,
        executed_result=exec_res if exec_res.status == "ok" else None,
    )
