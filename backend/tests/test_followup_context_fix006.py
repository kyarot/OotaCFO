"""Regression tests for Accuracy Fix 006 — Vendor hypothetical follow-up and cross-domain/user/tenant isolation."""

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
    CostCenter,
    ImportBatch,
    ImportFile,
    Outlet,
    PurchaseInvoice,
    RawImportRow,
    Tenant,
    Vendor,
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


def _seed_fix006_fixture(session_factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    """Seed Tenant A with exact Fix 006 vendor portfolio baseline + Oct Zomato rows, plus isolated Tenant B."""
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    with session_factory() as db:
        db.add_all(
            [
                Tenant(id=tenant_a, code="namma_a", name="Namma Oota Kitchens Pvt Ltd"),
                Tenant(id=tenant_b, code="other_b", name="Other Tenant Kitchen"),
            ]
        )
        db.flush()

        def _seed_raw_factory(tid: uuid.UUID, prefix: str) -> Any:
            batch = ImportBatch(id=uuid.uuid4(), tenant_id=tid, status="completed", current_stage="completed")
            db.add(batch)
            db.flush()
            f_obj = ImportFile(
                id=uuid.uuid4(),
                tenant_id=tid,
                import_batch_id=batch.id,
                original_filename=f"{prefix}.xlsx",
                file_extension=".xlsx",
                file_size_bytes=512,
                file_sha256=(prefix[0] * 64)[:64],
                status="committed",
            )
            db.add(f_obj)
            db.flush()

            def _raw(idx: int) -> uuid.UUID:
                rr = RawImportRow(
                    id=uuid.uuid4(),
                    tenant_id=tid,
                    import_batch_id=batch.id,
                    import_file_id=f_obj.id,
                    source_file_sha256=(prefix[0] * 64)[:64],
                    source_sheet="Purchase invoices",
                    source_row_number=idx,
                    raw_payload={"idx": idx},
                    validation_status="accepted",
                    row_fingerprint=f"{prefix}-{idx:04d}",
                )
                db.add(rr)
                db.flush()
                return rr.id

            return _raw

        raw_a = _seed_raw_factory(tenant_a, "aaaa")
        o_ck = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            raw_import_row_id=raw_a(1),
            outlet_code="CK",
            outlet_name="Central Kitchen",
            outlet_format="Central Kitchen",
            is_central_kitchen=True,
        )
        o_m = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            raw_import_row_id=raw_a(2),
            outlet_code="BLR07",
            outlet_name="Malleshwaram",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        o_w = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            raw_import_row_id=raw_a(3),
            outlet_code="BLR04",
            outlet_name="Whitefield",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        db.add_all([o_ck, o_m, o_w])
        db.flush()

        cc_a = CostCenter(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            parent_outlet_id=o_ck.id,
            cost_center_code="CK",
            cost_center_name="Central Kitchen",
            cost_center_type="central_kitchen",
        )
        db.add(cc_a)
        db.flush()

        # Vendors matching exact Fix 006 figures:
        # Top 5 overdue: 173790.00 + 147934.50 + 142086.00 + 108507.00 + 98143.50 = 670461.00
        # Remaining overdue pool (below 98143.50 each): 1189621.70 -> Total overdue = 1860082.70
        # Total outstanding = 4211215.50
        v_specs = [
            ("V043", "Amma Meat Suppliers Pvt Ltd", "Meat & Poultry", 30, Decimal("232970.00"), Decimal("173790.00"), date(2026, 11, 25)),
            ("V044", "Raghavendra Rice Traders Pvt Ltd", "Dry Groceries", 0, Decimal("147934.50"), Decimal("147934.50"), date(2026, 11, 24)),
            ("V034", "Om Sai Wholesale", "Dry Groceries", 7, Decimal("418225.50"), Decimal("142086.00"), date(2026, 11, 22)),
            ("V022", "Sri Renuka Dairy", "Dairy", 30, Decimal("288970.50"), Decimal("108507.00"), date(2026, 11, 29)),
            ("V004", "Malnad Oil Mills", "Edible Oils", 15, Decimal("328566.00"), Decimal("98143.50"), date(2026, 11, 28)),
            *[
                (f"V{70 + i:02d}", f"Smaller Vendor {i}", "General", 15, Decimal("60000.00"), Decimal("60000.00"), date(2026, 11, 20))
                for i in range(1, 20)
            ],
            ("V099", "Smaller Vendor 20", "General", 15, Decimal("49621.70"), Decimal("49621.70"), date(2026, 11, 20)),
            ("V100", "Current Not-Due Pool", "General", 30, Decimal("1604927.30"), Decimal("0.00"), date(2026, 12, 15)),
        ]
        idx_c = 10
        for vid, vname, vcat, cdays, out_amt, ovd_amt, due_dt in v_specs:
            v_obj = Vendor(
                id=uuid.uuid4(),
                tenant_id=tenant_a,
                raw_import_row_id=raw_a(idx_c),
                vendor_id=vid,
                vendor_name=vname,
                category=vcat,
                status="Active",
                credit_days=cdays,
            )
            idx_c += 1
            db.add(v_obj)
            db.flush()

            if ovd_amt > Decimal("0.00"):
                db.add(
                    PurchaseInvoice(
                        id=uuid.uuid4(),
                        tenant_id=tenant_a,
                        vendor_id=v_obj.id,
                        cost_center_id=cc_a.id,
                        raw_import_row_id=raw_a(idx_c),
                        vendor_invoice_no=f"INV-{vid}-OVD",
                        normalized_vendor_invoice_no=f"INV-{vid}-OVD",
                        raw_invoice_date="2026-11-01",
                        invoice_date=date(2026, 11, 1),
                        date_parsing_rule="iso",
                        date_validation_status="valid",
                        vendor_name_as_on_bill=vname,
                        gstin_resolution_status="missing",
                        bill_to_raw="Central Kitchen",
                        category=vcat,
                        taxable_value=ovd_amt,
                        gst_rate=Decimal("0.0000"),
                        invoice_total=ovd_amt,
                        due_date=due_dt,
                        amount_paid=Decimal("0.00"),
                        balance_due=ovd_amt,
                        payment_status="Unpaid",
                    )
                )
                idx_c += 1

            not_due_amt = out_amt - ovd_amt
            if not_due_amt > Decimal("0.00"):
                db.add(
                    PurchaseInvoice(
                        id=uuid.uuid4(),
                        tenant_id=tenant_a,
                        vendor_id=v_obj.id,
                        cost_center_id=cc_a.id,
                        raw_import_row_id=raw_a(idx_c),
                        vendor_invoice_no=f"INV-{vid}-FUT",
                        normalized_vendor_invoice_no=f"INV-{vid}-FUT",
                        raw_invoice_date="2026-11-28",
                        invoice_date=date(2026, 11, 28),
                        date_parsing_rule="iso",
                        date_validation_status="valid",
                        vendor_name_as_on_bill=vname,
                        gstin_resolution_status="missing",
                        bill_to_raw="Central Kitchen",
                        category=vcat,
                        taxable_value=not_due_amt,
                        gst_rate=Decimal("0.0000"),
                        invoice_total=not_due_amt,
                        due_date=date(2026, 12, 15),
                        amount_paid=Decimal("0.00"),
                        balance_due=not_due_amt,
                        payment_status="Unpaid",
                    )
                )
                idx_c += 1

        # Aggregator rows in Tenant A for Fix 005 preservation + cross-domain isolation checks
        db.add_all(
            [
                AggregatorSettlement(
                    id=uuid.uuid4(),
                    tenant_id=tenant_a,
                    outlet_id=o_m.id,
                    raw_import_row_id=raw_a(idx_c),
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
                ),
                AggregatorSettlement(
                    id=uuid.uuid4(),
                    tenant_id=tenant_a,
                    outlet_id=o_w.id,
                    raw_import_row_id=raw_a(idx_c + 1),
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
                ),
            ]
        )

        # Tenant B (completely distinct vendor & balance so cross-tenant isolation can be proven)
        raw_b = _seed_raw_factory(tenant_b, "bbbb")
        o_b = Outlet(
            id=uuid.uuid4(),
            tenant_id=tenant_b,
            raw_import_row_id=raw_b(1),
            outlet_code="TB01",
            outlet_name="Other Branch",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        db.add(o_b)
        db.flush()
        cc_b = CostCenter(
            id=uuid.uuid4(),
            tenant_id=tenant_b,
            parent_outlet_id=o_b.id,
            cost_center_code="TB01",
            cost_center_name="Other Branch",
            cost_center_type="commercial_outlet",
        )
        db.add(cc_b)
        db.flush()
        v_b = Vendor(
            id=uuid.uuid4(),
            tenant_id=tenant_b,
            raw_import_row_id=raw_b(2),
            vendor_id="VB01",
            vendor_name="Tenant B Dairy Co",
            category="Dairy",
            status="Active",
            credit_days=10,
        )
        db.add(v_b)
        db.flush()
        db.add(
            PurchaseInvoice(
                id=uuid.uuid4(),
                tenant_id=tenant_b,
                vendor_id=v_b.id,
                cost_center_id=cc_b.id,
                raw_import_row_id=raw_b(3),
                vendor_invoice_no="INV-B-1",
                normalized_vendor_invoice_no="INV-B-1",
                raw_invoice_date="2026-11-01",
                invoice_date=date(2026, 11, 1),
                date_parsing_rule="iso",
                date_validation_status="valid",
                vendor_name_as_on_bill="Tenant B Dairy Co",
                gstin_resolution_status="missing",
                bill_to_raw="TB01",
                category="Dairy",
                taxable_value=Decimal("50000.00"),
                gst_rate=Decimal("0.0000"),
                invoice_total=Decimal("50000.00"),
                due_date=date(2026, 11, 20),
                amount_paid=Decimal("0.00"),
                balance_due=Decimal("50000.00"),
                payment_status="Unpaid",
            )
        )
        db.commit()

    return tenant_a, tenant_b


class _Fix006MockAIClient:
    """Mock Gemini client mirroring real planner behavior across vendor, aggregator, and hypothetical turns."""

    def __init__(self) -> None:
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

        if "malleshwaram" in ql or "zomato" in ql:
            if "assuming" in ql or "assume" in ql:
                return FinancialQueryPlan(
                    intent="hypothetical_followup",
                    hypothetical_domain="aggregator",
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

        if "assuming" in ql or "assume" in ql or "hypothetical" in ql:
            target_v = None
            if "raghavendra" in ql:
                target_v = "Raghavendra Rice Traders"
            elif "amma meat" in ql:
                target_v = "Amma Meat Suppliers"
            elif "tenant b dairy" in ql:
                target_v = "Tenant B Dairy Co"
            return FinancialQueryPlan(
                intent="hypothetical_followup",
                hypothetical_domain="vendor",
                hypothetical_target_vendor=target_v,
                hypothetical_payment_scope="outstanding",
                hypothetical_action="pay_vendor_outstanding",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )

        if "second vendor" in ql or "raghavendra" in ql:
            # Resolve second vendor from prior_context rows when asked ordinally
            vq = "Raghavendra Rice Traders"
            if prior_context and len(prior_context.result.rows) >= 2:
                vq = str(prior_context.result.rows[1].get("vendor_name") or vq)
            return FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_aging",
                group_by="vendor",
                filters=QueryFilters(
                    as_of_date=date(2026, 11, 30),
                    vendor_query=vq,
                ),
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


def _tg_update(uid: int, user_id: int, chat_id: int, text: str) -> dict[str, Any]:
    return {
        "update_id": uid,
        "message": {
            "message_id": uid,
            "chat": {"id": chat_id, "type": "private"},
            "from": {"id": user_id, "first_name": f"U{user_id}"},
            "text": text,
        },
    }


def test_fix_006_live_vendor_sequence_and_db_immutability() -> None:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_a, _ = _seed_fix006_fixture(SessionFactory)
    settings = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001, 1002],
        telegram_demo_tenant_id=tenant_a,
    )
    ai = _Fix006MockAIClient()

    # A. Top 5 vendors ranked by overdue amount as of 2026-11-30
    r1 = process_telegram_update(
        _tg_update(
            101,
            1001,
            1001,
            "Show me my top five vendors ranked by overdue amount as of November 30, 2026, including each vendor's outstanding balance and overdue amount.",
        ),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r1.status == "processed"
    assert r1.reply_text is not None
    assert "Amma Meat Suppliers Pvt Ltd (V043)" in r1.reply_text
    assert "Raghavendra Rice Traders Pvt Ltd (V044)" in r1.reply_text
    assert "42,11,215.50" in r1.reply_text
    assert "18,60,082.70" in r1.reply_text

    # B. Detail follow-up for the second vendor (Raghavendra Rice Traders Pvt Ltd)
    r2 = process_telegram_update(
        _tg_update(
            102,
            1001,
            1001,
            "For the second vendor you just listed, explain why its entire outstanding balance is overdue. Also remind me of its credit terms and oldest overdue invoice age.",
        ),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r2.status == "processed"
    assert r2.reply_text is not None
    assert "Raghavendra Rice Traders Pvt Ltd (V044)" in r2.reply_text
    assert "1,47,934.50" in r2.reply_text
    assert "Credit terms: 0 days" in r2.reply_text
    assert "6 day(s) overdue" in r2.reply_text

    # C. Hypothetical vendor payment follow-up (even right after single-vendor Turn 2!)
    r3 = process_telegram_update(
        _tg_update(
            103,
            1001,
            1001,
            "Assuming I pay Raghavendra Rice Traders' entire outstanding balance today, what would my total outstanding payables and total overdue payables become? Which vendor would then have the highest overdue amount? Treat this as a hypothetical scenario.",
        ),
        session_factory=SessionFactory,
        settings=settings,
        ai_client=ai,
        send_reply=False,
    )
    assert r3.status == "processed"
    assert r3.intent == "hypothetical_followup"
    assert r3.reply_text is not None
    assert "My previous answer wasn't an aggregator settlement breakdown" not in r3.reply_text
    assert "HYPOTHETICAL SCENARIO" in r3.reply_text
    assert "40,63,281.00" in r3.reply_text
    assert "17,12,148.20" in r3.reply_text
    assert "Amma Meat Suppliers Pvt Ltd" in r3.reply_text
    assert "1,73,790.00" in r3.reply_text

    # D. Verify PurchaseInvoice records in DB remained 100% untouched
    with SessionFactory() as db:
        ragh_bal = db.scalar(
            select(func.sum(PurchaseInvoice.balance_due))
            .join(Vendor, PurchaseInvoice.vendor_id == Vendor.id)
            .where(Vendor.tenant_id == tenant_a, Vendor.vendor_id == "V044")
        )
        tot_bal = db.scalar(
            select(func.sum(PurchaseInvoice.balance_due)).where(PurchaseInvoice.tenant_id == tenant_a)
        )
        assert Decimal(ragh_bal) == Decimal("147934.50")
        assert Decimal(tot_bal) == Decimal("4211215.50")


def test_fix_006_cross_domain_cross_user_cross_tenant_and_reset_isolation() -> None:
    reset_telegram_runtime_state()
    SessionFactory = _sqlite_session_factory()
    tenant_a, tenant_b = _seed_fix006_fixture(SessionFactory)
    settings_a = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001, 1002],
        telegram_demo_tenant_id=tenant_a,
    )
    settings_b = Settings(
        _env_file=None,
        telegram_allowed_user_ids=[1001],
        telegram_demo_tenant_id=tenant_b,
    )
    ai = _Fix006MockAIClient()

    # 1. User 1001 establishes vendor context in Tenant A
    v_a = process_telegram_update(
        _tg_update(201, 1001, 1001, "Top five vendors by overdue amount"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert v_a.status == "processed"

    # 2. User 1002 (different user, same tenant) asks a follow-up without vendor name -> must NOT inherit User 1001's vendor context
    u_other = process_telegram_update(
        _tg_update(202, 1002, 1002, "Assuming I pay that vendor's entire outstanding balance today, what remains?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert u_other.intent == "clarification_needed"
    assert ai.seen_priors[-1] is None
    assert "clarify which vendor" in (u_other.reply_text or "").lower()

    # 3. User 1001 in Tenant B does NOT share Tenant A's context even with identical chat_id=1001 & sender_id=1001
    t_b_res = process_telegram_update(
        _tg_update(203, 1001, 1001, "Assuming I pay Raghavendra Rice Traders' balance today"),
        session_factory=SessionFactory,
        settings=settings_b,
        ai_client=ai,
        send_reply=False,
    )
    assert ai.seen_priors[-1] is None
    # Tenant B does not have Raghavendra, so Tenant A data is strictly invisible
    assert t_b_res.intent == "clarification_needed"
    assert "40,63,281.00" not in (t_b_res.reply_text or "")

    # 4. User 1001 in Tenant A tries an aggregator hypothetical WITHOUT aggregator prior context -> aggregator safety check remains intact
    agg_mismatch = process_telegram_update(
        _tg_update(204, 1001, 1001, "Assuming Malleshwaram receives its pending Zomato payout of ₹55,161.85, what remains?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert agg_mismatch.intent == "clarification_needed"
    assert "aggregator settlement breakdown" in (agg_mismatch.reply_text or "").lower()

    # 5. User 1001 runs October Zomato -> Malleshwaram Fix 005 hypothetical -> works!
    r_agg1 = process_telegram_update(
        _tg_update(205, 1001, 1001, "Compare Zomato payouts in October 2026."),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_agg1.status == "processed"
    r_agg2 = process_telegram_update(
        _tg_update(206, 1001, 1001, "Assuming Malleshwaram receives ₹55,161.85, what remains?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_agg2.intent == "hypothetical_followup"
    assert "Whitefield (BLR04)" in (r_agg2.reply_text or "")
    assert "1,200.00" in (r_agg2.reply_text or "")

    # 6. Vendor follow-up with explicit vendor name AFTER aggregator query NEVER inherits aggregator filters
    r_v_explicit = process_telegram_update(
        _tg_update(207, 1001, 1001, "Assuming I pay Raghavendra Rice Traders' entire outstanding balance today, what remains?"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert r_v_explicit.intent == "hypothetical_followup"
    assert "40,63,281.00" in (r_v_explicit.reply_text or "")
    assert "17,12,148.20" in (r_v_explicit.reply_text or "")

    # 7. User 1002 establishes their own context, then User 1001 runs /reset -> only User 1001's context is cleared
    process_telegram_update(
        _tg_update(208, 1002, 1002, "Show top five overdue vendors"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    res_reset = process_telegram_update(
        _tg_update(209, 1001, 1001, "/reset"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert res_reset.intent == "reset"

    # After /reset, User 1001 has no prior context
    r_after_reset = process_telegram_update(
        _tg_update(210, 1001, 1001, "Assuming I pay that vendor's balance today"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert ai.seen_priors[-1] is None
    assert r_after_reset.intent == "clarification_needed"

    # User 1002 STILL retains their prior context!
    r_u2_followup = process_telegram_update(
        _tg_update(211, 1002, 1002, "Tell me about the second vendor"),
        session_factory=SessionFactory,
        settings=settings_a,
        ai_client=ai,
        send_reply=False,
    )
    assert ai.seen_priors[-1] is not None
    assert "Raghavendra Rice Traders" in (r_u2_followup.reply_text or "")
