"""Regression tests for Accuracy Fix 007 — Hypothetical scenario state queries and balance enquiries."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from app.analytics.gemini_client import PriorQueryContext
from app.analytics.query_executor import MetricExecutionResult
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.config import Settings
from app.models import PurchaseInvoice
from app.telegram.service import process_telegram_update, reset_telegram_runtime_state
from tests.test_followup_context_fix006 import _seed_fix006_fixture, _sqlite_session_factory


class _Fix007MockAIClient:
    """Mock AI client exercising chained vendor payments, scenario enquiries, and accidental replay guards."""

    def __init__(self, *, simulate_planner_replay_bug: bool = False) -> None:
        self.simulate_planner_replay_bug = simulate_planner_replay_bug
        self.seen_priors: list[PriorQueryContext | None] = []

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
        prior_context: PriorQueryContext | None = None,
    ) -> FinancialQueryPlan:
        self.seen_priors.append(prior_context)
        ql = question.lower()

        # Simulate the exact live failure mode where Gemini re-emits pay_vendor_overdue + 173790 on a balance enquiry
        if self.simulate_planner_replay_bug and "after those two hypothetical payments" in ql:
            return FinancialQueryPlan(
                intent="hypothetical_followup",
                hypothetical_domain="vendor",
                hypothetical_mode="apply_action",
                hypothetical_target_vendor="Amma Meat Suppliers",
                hypothetical_payment_scope="overdue",
                hypothetical_resolved_amount="173790.00",
                hypothetical_action="pay_vendor_overdue",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )

        if any(p in ql for p in ("still owe", "after those", "highest remaining", "updated hypothetical", "what remains")):
            target_v = "Amma Meat Suppliers" if "amma" in ql else None
            return FinancialQueryPlan(
                intent="hypothetical_scenario_query",
                hypothetical_domain="vendor",
                hypothetical_mode="query_state",
                hypothetical_target_vendor=target_v,
                hypothetical_action="inspect_scenario",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )

        if "suppose i also pay ₹20,000" in ql or "suppose i also pay 20000" in ql:
            return FinancialQueryPlan(
                intent="hypothetical_followup",
                hypothetical_domain="vendor",
                hypothetical_mode="apply_action",
                hypothetical_target_vendor="Amma Meat Suppliers",
                hypothetical_payment_scope="custom",
                hypothetical_resolved_amount="20000.00",
                hypothetical_action="custom",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )

        if "assume i pay ₹60,000" in ql or "assume i pay 60000" in ql:
            return FinancialQueryPlan(
                intent="hypothetical_followup",
                hypothetical_domain="vendor",
                hypothetical_mode="apply_action",
                hypothetical_target_vendor="Amma Meat Suppliers",
                hypothetical_payment_scope="custom",
                hypothetical_resolved_amount="60000.00",
                hypothetical_action="custom",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )

        if "assume" in ql or "assuming" in ql or "hypothetically pay" in ql:
            if "raghavendra" in ql:
                return FinancialQueryPlan(
                    intent="hypothetical_followup",
                    hypothetical_domain="vendor",
                    hypothetical_mode="apply_action",
                    hypothetical_target_vendor="Raghavendra Rice Traders",
                    hypothetical_payment_scope="outstanding",
                    hypothetical_action="pay_vendor_outstanding",
                    filters=QueryFilters(as_of_date=date(2026, 11, 30)),
                )
            if "amma" in ql:
                return FinancialQueryPlan(
                    intent="hypothetical_followup",
                    hypothetical_domain="vendor",
                    hypothetical_mode="apply_action",
                    hypothetical_target_vendor="Amma Meat Suppliers",
                    hypothetical_payment_scope="overdue",
                    hypothetical_action="pay_vendor_overdue",
                    filters=QueryFilters(as_of_date=date(2026, 11, 30)),
                )

        if "second vendor" in ql:
            vq = "Raghavendra Rice Traders"
            if prior_context and len(prior_context.result.rows) >= 2:
                vq = str(prior_context.result.rows[1].get("vendor_name") or vq)
            return FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_aging",
                group_by="vendor",
                filters=QueryFilters(as_of_date=date(2026, 11, 30), vendor_query=vq),
            )

        return FinancialQueryPlan(
            intent="metric_query",
            metric_id="vendor_overdue_balance",
            group_by="vendor",
            sort_by="overdue_amount",
            limit=5,
            filters=QueryFilters(as_of_date=date(2026, 11, 30)),
        )

    def explain_financial_result(
        self,
        question: str,
        *,
        plan: FinancialQueryPlan,
        result: MetricExecutionResult,
    ) -> str:
        return ""


def _u(uid: int, user_id: int, chat_id: int, text: str) -> dict[str, Any]:
    return {
        "update_id": uid,
        "message": {
            "message_id": uid,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": user_id, "first_name": f"U{user_id}"},
            "text": text,
        },
    }


def _run_sequence_through_f(ai: _Fix007MockAIClient) -> tuple[Any, Any, Any]:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_a, tenant_b = _seed_fix006_fixture(SessionFactory)
    settings_a = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001, 1002],
        telegram_demo_tenant_id=tenant_a,
    )

    # A. /reset
    r_reset = process_telegram_update(
        _u(1, 1001, 1001, "/reset"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_reset.intent == "reset"

    # B. Retrieve top 5 overdue vendors
    r_top5 = process_telegram_update(
        _u(2, 1001, 1001, "Show top five overdue vendors as of November 30, 2026."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_top5.status == "processed"

    # C. Ask about second vendor (Raghavendra)
    r_ragh = process_telegram_update(
        _u(3, 1001, 1001, "Explain the second vendor you just listed."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert "Raghavendra Rice Traders Pvt Ltd (V044)" in (r_ragh.reply_text or "")

    # D. Hypothetically pay Raghavendra's entire outstanding amount (₹1,47,934.50)
    r_pay_ragh = process_telegram_update(
        _u(4, 1001, 1001, "Assuming I pay Raghavendra Rice Traders' entire outstanding balance today."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_pay_ragh.intent == "hypothetical_followup"
    assert "40,63,281.00" in (r_pay_ragh.reply_text or "")
    assert "17,12,148.20" in (r_pay_ragh.reply_text or "")

    # E. Hypothetically pay Amma's entire overdue amount (₹1,73,790.00)
    r_pay_amma = process_telegram_update(
        _u(5, 1001, 1001, "Assuming I also pay Amma Meat Suppliers' entire overdue amount today."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_pay_amma.intent == "hypothetical_followup"
    # 40,63,281.00 - 1,73,790.00 = 38,89,491.00 ; 17,12,148.20 - 1,73,790.00 = 15,38,358.20
    assert "38,89,491.00" in (r_pay_amma.reply_text or "")
    assert "15,38,358.20" in (r_pay_amma.reply_text or "")
    assert "Om Sai Wholesale" in (r_pay_amma.reply_text or "")

    # F. Balance enquiry for Amma Meat Suppliers
    r_enquiry = process_telegram_update(
        _u(
            6,
            1001,
            1001,
            "After those two hypothetical payments, how much would I still owe Amma Meat Suppliers? "
            "Is any of that amount overdue, or is it entirely not yet due?",
        ),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_enquiry.status == "processed"
    reply = r_enquiry.reply_text or ""
    assert "exceeds" not in reply.lower()
    assert "Remaining Vendor Outstanding: ₹59,180.00" in reply
    assert "Remaining Vendor Overdue: ₹0.00" in reply
    assert "Remaining Vendor Not Yet Due: ₹59,180.00" in reply
    assert "Original Vendor Outstanding: ₹2,32,970.00" in reply
    assert "Original Vendor Overdue: ₹1,73,790.00" in reply
    assert "Cumulative Hypothetical Paid (Vendor): ₹1,73,790.00" in reply
    assert "Entirely not yet due" in reply

    return SessionFactory, (tenant_a, tenant_b), settings_a


def test_fix_007_exact_sequence_and_repeated_enquiries_do_not_double_subtract() -> None:
    ai = _Fix007MockAIClient(simulate_planner_replay_bug=False)
    SessionFactory, (tenant_a, tenant_b), settings_a = _run_sequence_through_f(ai)

    # Repeated balance enquiries (both vendor-specific and portfolio-wide) must NEVER subtract another payment
    r_repeat = process_telegram_update(
        _u(7, 1001, 1001, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert "Remaining Vendor Outstanding: ₹59,180.00" in (r_repeat.reply_text or "")
    assert "Remaining Vendor Overdue: ₹0.00" in (r_repeat.reply_text or "")

    r_port = process_telegram_update(
        _u(8, 1001, 1001, "Which vendor has the highest remaining overdue balance after those payments?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert "38,89,491.00" in (r_port.reply_text or "")
    assert "15,38,358.20" in (r_port.reply_text or "")
    assert "Om Sai Wholesale" in (r_port.reply_text or "")

    # Genuine NEW partial payment of ₹20,000 applies cleanly against Amma's remaining ₹59,180.00
    r_partial = process_telegram_update(
        _u(9, 1001, 1001, "Suppose I also pay ₹20,000 to Amma Meat Suppliers today."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_partial.intent == "hypothetical_followup"
    assert "38,69,491.00" in (r_partial.reply_text or "")

    r_after_partial = process_telegram_update(
        _u(10, 1001, 1001, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert "Remaining Vendor Outstanding: ₹39,180.00" in (r_after_partial.reply_text or "")
    assert "Remaining Vendor Overdue: ₹0.00" in (r_after_partial.reply_text or "")
    assert "Remaining Vendor Not Yet Due: ₹39,180.00" in (r_after_partial.reply_text or "")
    assert "Cumulative Hypothetical Paid (Vendor): ₹1,93,790.00" in (r_after_partial.reply_text or "")

    # Exceeding genuinely remaining ₹39,180.00 balance triggers clear clarification without corrupting scenario state
    r_exceed = process_telegram_update(
        _u(11, 1001, 1001, "Assume I pay ₹60,000 to Amma Meat Suppliers."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_exceed.intent == "clarification_needed"
    assert "39,180.00" in (r_exceed.reply_text or "")

    # Scenario state still intact at ₹39,180.00 after failed/clarification prompt
    r_still_intact = process_telegram_update(
        _u(12, 1001, 1001, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert "Remaining Vendor Outstanding: ₹39,180.00" in (r_still_intact.reply_text or "")

    # User 1002 & Tenant B remain 100% isolated from User 1001's active hypothetical scenario
    r_u2 = process_telegram_update(
        _u(13, 1002, 1002, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_u2.intent == "clarification_needed"
    assert ai.seen_priors[-1] is None

    settings_b = Settings(_env_file=None, telegram_allowed_user_ids=[1001], telegram_demo_tenant_id=tenant_b)
    r_tb = process_telegram_update(
        _u(14, 1001, 1001, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_b,
        ai_client=ai,
        send_reply=False,
    )
    assert r_tb.intent == "clarification_needed"
    assert ai.seen_priors[-1] is None

    # /reset clears User 1001's scenario state
    process_telegram_update(
        _u(15, 1001, 1001, "/reset"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    r_after_reset = process_telegram_update(
        _u(16, 1001, 1001, "How much would I still owe Amma Meat Suppliers?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_after_reset.intent == "clarification_needed"
    assert ai.seen_priors[-1] is None

    # Database balances remained 100% untouched
    with SessionFactory() as db:
        tot_bal = db.scalar(select(func.sum(PurchaseInvoice.balance_due)).where(PurchaseInvoice.tenant_id == tenant_a))
        assert Decimal(tot_bal or 0) == Decimal("4211215.50")


def test_fix_007_deterministic_guard_blocks_accidental_replay_even_if_planner_misclassifies() -> None:
    """Even if Gemini mistakenly returns apply_action + 173790 on a balance enquiry, backend serves read-only enquiry."""
    ai = _Fix007MockAIClient(simulate_planner_replay_bug=True)
    _run_sequence_through_f(ai)
