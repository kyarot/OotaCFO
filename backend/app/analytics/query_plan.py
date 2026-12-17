"""Typed Pydantic query plan schema and strict semantic-registry validator."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from app.analytics.metrics_registry import METRICS_REGISTRY, UNSUPPORTED_TOPICS
from app.core.exceptions import AppException


class PlanValidationError(AppException):
    """Raised when a planned financial query violates metric or filter allowlists."""

    def __init__(self, message: str, *, code: str = "plan_validation_error") -> None:
        super().__init__(message, code=code, status_code=422)


class QueryFilters(BaseModel):
    """Typed filter constraints extracted from the user's question."""

    date_from: date | None = None
    date_to: date | None = None
    as_of_date: date | None = None
    outlet_code: str | None = None
    outlet_name: str | None = None
    channel: str | None = None
    aggregator: Literal["Swiggy", "Zomato"] | None = None
    vendor_query: str | None = None
    category: str | None = None
    payment_status: str | None = None
    date_basis: Literal["default", "period_to", "payout_date"] = "default"


class FinancialQueryPlan(BaseModel):
    """Structured query plan emitted by Gemini and validated before DB execution."""

    intent: Literal[
        "metric_query",
        "hypothetical_followup",
        "hypothetical_scenario_query",
        "audit_proof_query",
        "payment_budget_plan",
        "unsupported",
        "clarification_needed",
        "greeting_or_help",
    ]
    metric_id: str | None = None
    group_by: Literal[
        "none",
        "outlet",
        "channel",
        "month",
        "vendor",
        "category",
        "aggregator",
        "status",
        "txn_category",
    ] = "none"
    sort_by: Literal[
        "default",
        "amount",
        "orders_count",
        "outstanding_amount",
        "overdue_amount",
        "oldest_overdue_days",
    ] = "default"
    filters: QueryFilters = Field(default_factory=QueryFilters)
    limit: int = Field(default=20, ge=1, le=50)
    hypothetical_domain: Literal["auto", "aggregator", "vendor"] = "auto"
    hypothetical_mode: Literal["auto", "apply_action", "query_state"] = "auto"
    hypothetical_target_outlet: str | None = None
    hypothetical_settlement_id: str | None = None
    hypothetical_target_vendor: str | None = None
    hypothetical_payment_scope: Literal["outstanding", "overdue", "custom"] | None = None
    hypothetical_resolved_amount: str | None = None
    budget_amount_inr: str | None = None
    budget_strategy: Literal["oldest_overdue_first", "highest_overdue_first", "clear_most_vendors"] = (
        "oldest_overdue_first"
    )
    hypothetical_action: Literal[
        "resolve_pending_payout",
        "mark_shortfall_paid",
        "pay_vendor_outstanding",
        "pay_vendor_overdue",
        "inspect_scenario",
        "custom",
    ] | None = None
    unsupported_topic: str | None = None
    unsupported_topics: list[str] = Field(default_factory=list)
    supported_alternative_metric_id: str | None = None
    clarification_question: str | None = None
    conversational_tone: Literal["greeting", "thanks", "goodbye", "help"] | None = None
    conversational_reply: str | None = None
    reasoning_note: str | None = None


def validate_query_plan(plan: FinancialQueryPlan) -> FinancialQueryPlan:
    """Validate that a planned query uses only approved metrics, sort orders, and dimensions."""
    if plan.filters.date_from and plan.filters.date_to and plan.filters.date_from > plan.filters.date_to:
        raise PlanValidationError(
            "Invalid date range: date_from cannot be after date_to.",
            code="invalid_date_range",
        )

    if plan.intent == "metric_query":
        if not plan.metric_id or plan.metric_id not in METRICS_REGISTRY:
            raise PlanValidationError(
                f"Metric '{plan.metric_id}' is not in the approved financial metric registry.",
                code="unapproved_metric",
            )
        spec = METRICS_REGISTRY[plan.metric_id]
        updates: dict[str, object] = {}
        if plan.group_by not in spec.supported_group_bys:
            updates["group_by"] = spec.supported_group_bys[0]
        if plan.sort_by not in spec.supported_sort_bys:
            updates["sort_by"] = "default"
        # Clean any extra unsupported_topics passed alongside a hybrid supported question
        valid_unsup = [t for t in plan.unsupported_topics if t in UNSUPPORTED_TOPICS]
        if valid_unsup != plan.unsupported_topics:
            updates["unsupported_topics"] = valid_unsup
        if updates:
            plan = plan.model_copy(update=updates)

    elif plan.intent in ("hypothetical_followup", "hypothetical_scenario_query", "audit_proof_query", "payment_budget_plan"):
        if plan.metric_id and plan.metric_id not in METRICS_REGISTRY:
            plan = plan.model_copy(update={"metric_id": None})

    elif plan.intent == "unsupported":
        combined_topics: list[str] = []
        for raw_t in [plan.unsupported_topic, *plan.unsupported_topics]:
            if raw_t and raw_t in UNSUPPORTED_TOPICS and raw_t not in combined_topics:
                combined_topics.append(raw_t)
        alt_id = (
            plan.supported_alternative_metric_id
            if plan.supported_alternative_metric_id in METRICS_REGISTRY
            else None
        )
        plan = plan.model_copy(
            update={
                "unsupported_topic": combined_topics[0] if combined_topics else None,
                "unsupported_topics": combined_topics,
                "supported_alternative_metric_id": alt_id,
            }
        )

    return plan
