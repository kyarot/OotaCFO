"""Deterministic financial analytics engine, semantic metric registry, and Gemini planner."""

from app.analytics.metrics_registry import METRICS_REGISTRY, UNSUPPORTED_TOPICS, MetricDefinition
from app.analytics.query_executor import MetricExecutionResult, execute_metric_plan, format_inr
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters, validate_query_plan
from app.analytics.response_renderer import FinancialAnswerResult, answer_financial_question

__all__ = [
    "FinancialAnswerResult",
    "FinancialQueryPlan",
    "METRICS_REGISTRY",
    "MetricDefinition",
    "MetricExecutionResult",
    "QueryFilters",
    "UNSUPPORTED_TOPICS",
    "answer_financial_question",
    "execute_metric_plan",
    "format_inr",
    "validate_query_plan",
]
