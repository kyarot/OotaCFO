"""Regression tests for Accuracy Fix 005 — Telegram follow-up context & hypothetical settlement reasoning."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.analytics.gemini_client import PriorQueryContext
from app.analytics.query_executor import MetricExecutionResult
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.config import Settings
from app.database.base import Base
from app.models import (
    AggregatorSettlement,
    FinancialAccount,
    ImportBatch,
    ImportFile,
    Outlet,
    RawImportRow,
    Tenant,
    BankTransaction,
)
from app.telegram.service import process_telegram_update, reset_telegram_runtime_state


def _sqlite_session_factory() -> sessionmaker[Session]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn: Any, _: Any) -> None:
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def _seed_zomato_oct_sep_fixture(session_factory: sessionmaker[Session]) -> tuple[uuid.UUID, int]:
    """Seed Malleshwaram & Whitefield October Zomato settlements plus September payout_date boundary row."""
    tenant_id = uuid.uuid4()
    with session_factory() as db:
        db.add(Tenant(id=tenant_id, code="namma", name="Namma Oota Kitchens Pvt Ltd"))
        db.flush()
        batch = ImportBatch(id=uuid.uuid4(), tenant_id=tenant_id, status="completed", current_stage="completed")
        db.add(batch)
        db.flush()
        f_obj = ImportFile(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            import_batch_id=batch.id,
            original_filename="test_fix005.xlsx",
            file_extension=".xlsx",
            file_size_bytes=1234,
            file_sha256="b" * 64,
            status="committed",
        )
        db.add(f_obj)
        db.flush()

        def _raw(idx: int) -> uuid.UUID:
            row = RawImportRow(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                import_batch_id=batch.id,
                import_file_id=f_obj.id,
                source_file_sha256="b" * 64,
                source_sheet="Aggregator payouts",
                source_row_number=idx,
                raw_payload={"row": idx},
                validation_status="accepted",
                row_fingerprint=f"fix005-{idx:04d}",
            )
            db.add(row)
            db.flush()
            return row.id

        o_blr07 = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            raw_import_row_id=_raw(1),
            outlet_code="BLR07",
            outlet_name="Malleshwaram",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        o_blr04 = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            raw_import_row_id=_raw(2),
            outlet_code="BLR04",
            outlet_name="Whitefield",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        acct = FinancialAccount(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            raw_import_row_id=_raw(3),
            account_code="MAIN_HDFC_4521",
            account_name="HDFC Current Account",
            account_type="bank_current",
            institution_name="HDFC Bank",
        )
        db.add_all([o_blr07, o_blr04, acct])
        db.flush()

        db.add(
            BankTransaction(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                financial_account_id=acct.id,
                outlet_id=o_blr04.id,
                raw_import_row_id=_raw(4),
                txn_date=date(2026, 10, 29),
                value_date=date(2026, 10, 29),
                narration="ZOMATO SETTLEMENT BLR04",
                deposit_cr=Decimal("249870.73"),
                balance=Decimal("4749870.73"),
                txn_category="zomato_settlement",
            )
        )

        # September settlement whose payout_date lands on 2026-10-01 (origin of ₹63,764.27 leak)
        db.add(
            AggregatorSettlement(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                outlet_id=o_blr04.id,
                raw_import_row_id=_raw(10),
                settlement_id="ZMT189047360927",
                aggregator="Zomato",
                restaurant_id="18904736",
                period_from=date(2026, 9, 21),
                period_to=date(2026, 9, 27),
                orders_count=200,
                net_order_value=Decimal("82000.00"),
                commission=Decimal("15000.00"),
                gst_on_commission=Decimal("2700.00"),
                payout_expected=Decimal("63764.27"),
                payout_date=date(2026, 10, 1),
                amount_received=Decimal("0.00"),
                difference=Decimal("-63764.27"),
                status="Not received",
                remarks="Overdue September cycle settlement",
            )
        )

        # October settlement cycles (period_to within 2026-10-01..2026-10-31):
        # 1) Malleshwaram settled + overdue = 165,253.19 + 55,161.85 = 220,415.04 expected
        db.add_all(
            [
                AggregatorSettlement(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    outlet_id=o_blr07.id,
                    raw_import_row_id=_raw(11),
                    settlement_id="ZMT189053691004",
                    aggregator="Zomato",
                    restaurant_id="18905369",
                    period_from=date(2026, 9, 28),
                    period_to=date(2026, 10, 4),
                    orders_count=410,
                    net_order_value=Decimal("71000.00"),
                    commission=Decimal("13000.00"),
                    gst_on_commission=Decimal("2340.00"),
                    payout_expected=Decimal("55161.85"),
                    payout_date=date(2026, 10, 8),
                    amount_received=Decimal("0.00"),
                    difference=Decimal("-55161.85"),
                    status="Not received",
                    remarks="Overdue not received",
                ),
                AggregatorSettlement(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    outlet_id=o_blr07.id,
                    raw_import_row_id=_raw(12),
                    settlement_id="ZMT189053691018",
                    aggregator="Zomato",
                    restaurant_id="18905369",
                    period_from=date(2026, 10, 5),
                    period_to=date(2026, 10, 25),
                    orders_count=1200,
                    net_order_value=Decimal("212000.00"),
                    commission=Decimal("39000.00"),
                    gst_on_commission=Decimal("7020.00"),
                    payout_expected=Decimal("165253.19"),
                    payout_date=date(2026, 10, 29),
                    amount_received=Decimal("165253.19"),
                    difference=Decimal("0.00"),
                    status="Reconciled",
                ),
                # 2) Whitefield Oct Zomato: Expected 251,070.73, Received 249,870.73 -> Short received 1,200.00
                AggregatorSettlement(
                    id=uuid.uuid4(),
                    tenant_id=tenant_id,
                    outlet_id=o_blr04.id,
                    raw_import_row_id=_raw(13),
                    settlement_id="ZMT189047361025",
                    aggregator="Zomato",
                    restaurant_id="18904736",
                    period_from=date(2026, 10, 19),
                    period_to=date(2026, 10, 25),
                    orders_count=1850,
                    net_order_value=Decimal("322000.00"),
                    commission=Decimal("59000.00"),
                    gst_on_commission=Decimal("10620.00"),
                    payout_expected=Decimal("251070.73"),
                    payout_date=date(2026, 10, 29),
                    amount_received=Decimal("249870.73"),
                    difference=Decimal("-1200.00"),
                    status="Short received",
                    remarks="Short deduction dispute",
                ),
            ]
        )
        db.commit()

    return tenant_id, 4


class _Fix005MockAIClient:
    """Test AI client recording prior_context and emulating hypothetical / metric / scope plans."""

    def __init__(self, *, mode: str = "hypothetical", poison_explanation: bool = False) -> None:
        self.mode = mode
        self.poison_explanation = poison_explanation
        self.seen_prior_contexts: list[PriorQueryContext | None] = []
        self.seen_histories: list[list[dict[str, str]]] = []

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
        prior_context: PriorQueryContext | None = None,
    ) -> FinancialQueryPlan:
        self.seen_histories.append(list(history or []))
        self.seen_prior_contexts.append(prior_context)
        ql = question.lower()

        if "september" in ql:
            return FinancialQueryPlan(
                intent="metric_query",
                metric_id="aggregator_short_and_unreceived",
                group_by="status",
                filters=QueryFilters(
                    date_from=date(2026, 9, 1),
                    date_to=date(2026, 9, 30),
                    aggregator="Zomato",
                    date_basis="period_to",
                ),
            )

        if "assuming" in ql or "assume" in ql or "what if" in ql:
            if self.mode == "metric_scope_fallback":
                # Simulate planner choosing short_and_unreceived without passing period_to;
                # _resolve_followup_scope must keep prior period_to scope instead of switching to payout_date.
                return FinancialQueryPlan(
                    intent="metric_query",
                    metric_id="aggregator_short_and_unreceived",
                    group_by="status",
                    filters=QueryFilters(
                        date_from=date(2026, 10, 1),
                        date_to=date(2026, 10, 31),
                        aggregator="Zomato",
                        date_basis="default",
                    ),
                )
            if "ambiguous" in ql or "one outlet" in ql:
                return FinancialQueryPlan(
                    intent="hypothetical_followup",
                    hypothetical_target_outlet=None,
                )
            if "whitefield" in ql and "1,200" in ql:
                return FinancialQueryPlan(
                    intent="hypothetical_followup",
                    hypothetical_target_outlet="Whitefield",
                    hypothetical_resolved_amount="1200.00",
                    hypothetical_action="mark_shortfall_paid",
                )
            return FinancialQueryPlan(
                intent="hypothetical_followup",
                hypothetical_target_outlet="Malleshwaram",
                hypothetical_resolved_amount="55161.85",
                hypothetical_action="resolve_pending_payout",
            )

        return FinancialQueryPlan(
            intent="metric_query",
            metric_id="aggregator_payout_expected",
            group_by="outlet",
            filters=QueryFilters(
                date_from=date(2026, 10, 1),
                date_to=date(2026, 10, 31),
                aggregator="Zomato",
            ),
        )

    def explain_financial_result(
        self,
        question: str,
        *,
        plan: FinancialQueryPlan,
        result: MetricExecutionResult,
    ) -> str:
        if self.poison_explanation and plan.intent == "hypothetical_followup":
            # Hallucinated ZMT189047360927 / ₹63,764.27 MUST be rejected by _passes_explanation_integrity_guard
            return (
                "Hypothetical scenario: Whitefield still owes ₹63,764.27 "
                "(Settlement ZMT189047360927, payout date 2026-10-01)."
            )
        return ""


def _tg_update(uid: int, user_id: int, chat_id: int, text: str) -> dict[str, Any]:
    return {
        "update_id": uid,
        "message": {
            "message_id": uid,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": user_id, "first_name": f"User{user_id}"},
            "text": text,
        },
    }


def test_fix_005_hypothetical_followup_preserves_scope_and_rejects_hallucinated_sep_leak() -> None:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_id, expected_settlement_cnt = _seed_zomato_oct_sep_fixture(SessionFactory)
    settings = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001, 1002],
        telegram_demo_tenant_id=tenant_id,
    )

    ai = _Fix005MockAIClient(poison_explanation=True)

    # Turn 1: October Zomato comparison
    r1 = process_telegram_update(
        _tg_update(501, 1001, 1001, "Compare Zomato payout amounts against POS sales for each outlet in October 2026."),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r1.status == "processed"
    assert r1.reply_text is not None
    assert "Malleshwaram" in r1.reply_text
    assert "55,161.85" in r1.reply_text
    assert "Whitefield" in r1.reply_text
    assert "1,200.00" in r1.reply_text
    assert "63,764.27" not in r1.reply_text
    assert "ZMT189047360927" not in r1.reply_text

    # Turn 2: Hypothetical follow-up resolving Malleshwaram ₹55,161.85
    r2 = process_telegram_update(
        _tg_update(
            502,
            1001,
            1001,
            "Assuming Malleshwaram receives its entire pending payout of ₹55,161.85, what settlement issue would still remain for October Zomato?",
        ),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r2.status == "processed"
    assert r2.intent == "hypothetical_followup"
    assert r2.reply_text is not None
    assert "HYPOTHETICAL SCENARIO" in r2.reply_text
    assert "Whitefield (BLR04)" in r2.reply_text
    assert "1,200.00" in r2.reply_text
    assert "short payment" in r2.reply_text.lower()
    assert "2,51,070.73" in r2.reply_text
    assert "2,49,870.73" in r2.reply_text
    # Crucial: poisoned Gemini explanation with ₹63,764.27 / ZMT189047360927 must NEVER leak
    assert "63,764.27" not in r2.reply_text
    assert "ZMT189047360927" not in r2.reply_text
    assert ai.seen_prior_contexts[1] is not None
    assert ai.seen_prior_contexts[1].result.metadata["date_basis"] == "period_to"

    # Turn 3: Multi-turn chained hypothetical follow-up resolving remaining Whitefield ₹1,200.00
    r3 = process_telegram_update(
        _tg_update(
            503,
            1001,
            1001,
            "Now assume Whitefield also receives its ₹1,200.00 shortfall.",
        ),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r3.status == "processed"
    assert r3.reply_text is not None
    assert "Remaining Total Settlement Gap: ₹0.00" in r3.reply_text

    # Confirm database records were NEVER modified by hypothetical payments
    with SessionFactory() as db:
        cnt = db.scalar(select(func.count(AggregatorSettlement.id)))
        bank_cnt = db.scalar(select(func.count(BankTransaction.id)))
        m_rec = db.scalar(
            select(AggregatorSettlement.amount_received).where(AggregatorSettlement.settlement_id == "ZMT189053691004")
        )
        w_rec = db.scalar(
            select(AggregatorSettlement.amount_received).where(AggregatorSettlement.settlement_id == "ZMT189047361025")
        )
        assert cnt == expected_settlement_cnt
        assert bank_cnt == 1
        assert Decimal(m_rec) == Decimal("0.00")
        assert Decimal(w_rec) == Decimal("249870.73")


def test_fix_005_scope_inheritance_prevents_payout_date_drift_unless_explicit_new_period() -> None:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_id, _ = _seed_zomato_oct_sep_fixture(SessionFactory)
    settings = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001],
        telegram_demo_tenant_id=tenant_id,
    )

    ai = _Fix005MockAIClient(mode="metric_scope_fallback")

    # Turn 1: October Zomato (`period_to`)
    r1 = process_telegram_update(
        _tg_update(601, 1001, 1001, "Compare Zomato payout amounts in October 2026."),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r1.status == "processed"

    # Turn 2: Even when planner picks `aggregator_short_and_unreceived` with date_basis='default',
    # `_resolve_followup_scope` preserves `period_to`, preventing September's ZMT189047360927 from appearing.
    r2 = process_telegram_update(
        _tg_update(602, 1001, 1001, "Assuming Malleshwaram gets paid, what short/unreceived issues are in October Zomato?"),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r2.status == "processed"
    assert r2.reply_text is not None
    assert "ZMT189047361025" in r2.reply_text
    assert "ZMT189047360927" not in r2.reply_text
    assert "63,764.27" not in r2.reply_text

    # Turn 3: Explicit new date filter ("September") DOES replace October filters
    r3 = process_telegram_update(
        _tg_update(603, 1001, 1001, "Now check September 2026 Zomato exceptions."),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r3.status == "processed"
    assert r3.reply_text is not None
    assert "ZMT189047360927" in r3.reply_text
    assert "63,764.27" in r3.reply_text


def test_fix_005_user_isolation_and_ambiguous_clarification() -> None:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_id, _ = _seed_zomato_oct_sep_fixture(SessionFactory)
    settings = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001, 1002],
        telegram_demo_tenant_id=tenant_id,
    )
    ai = _Fix005MockAIClient()

    # User 1001 establishes October Zomato prior context
    r1 = process_telegram_update(
        _tg_update(701, 1001, 1001, "Compare Zomato payouts in October 2026."),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r1.status == "processed"

    # User 1002 asks follow-up in their own chat: MUST NOT leak User 1001's context
    r_other = process_telegram_update(
        _tg_update(702, 1002, 1002, "Assuming Malleshwaram receives ₹55,161.85, what remains?"),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r_other.status == "processed"
    assert r_other.intent == "clarification_needed"
    assert ai.seen_prior_contexts[1] is None
    assert "Whitefield" not in (r_other.reply_text or "")

    # User 1001 asks an ambiguous hypothetical question -> asks for clarification cleanly
    r_ambig = process_telegram_update(
        _tg_update(703, 1001, 1001, "Assuming one outlet gets paid, what remains?"),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r_ambig.status == "processed"
    assert r_ambig.intent == "clarification_needed"
    assert "clarify" in (r_ambig.reply_text or "").lower()
