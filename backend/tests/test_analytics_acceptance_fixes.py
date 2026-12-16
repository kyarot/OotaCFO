"""Consolidated acceptance regression tests for Fixes 001, 002, 003, and 004."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.analytics.query_executor import execute_metric_plan
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.analytics.response_renderer import answer_financial_question, render_deterministic_reply
from app.config import Settings
from app.database.base import Base
from app.ingestion.import_service import commit_staged_import, parse_and_stage_uploads
from app.models import (
    CostCenter,
    ImportBatch,
    ImportFile,
    Outlet,
    PurchaseInvoice,
    RawImportRow,
    Tenant,
    Vendor,
)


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


class _StubPlanner:
    def __init__(self, plan: FinancialQueryPlan, *, explanation: str = "") -> None:
        self._plan = plan
        self._explanation = explanation

    def plan_financial_question(self, question: str, **_: Any) -> FinancialQueryPlan:
        return self._plan

    def explain_financial_result(self, question: str, *, plan: FinancialQueryPlan, result: Any) -> str:
        return self._explanation


@pytest.fixture(scope="module")
def seeded_workbook_session() -> tuple[sessionmaker[Session], uuid.UUID]:
    wb_path = Path(__file__).resolve().parents[1] / "data" / "source" / "restaurant_chain_dummy_data_sep_nov_2026.xlsx"
    if not wb_path.exists():
        pytest.skip("Reference workbook unavailable in environment")

    factory = _sqlite_session_factory()
    tenant_id = uuid.uuid4()
    vfs, staging = parse_and_stage_uploads([(wb_path.name, wb_path.read_bytes())])
    with factory() as sess:
        sess.add(Tenant(id=tenant_id, code="namma-acceptance", name="Namma Oota Acceptance"))
        sess.flush()
        batch = ImportBatch(
            tenant_id=tenant_id,
            status="processing",
            current_stage="committing",
            dataset_type="Auto-detect",
            mode="workbook",
        )
        sess.add(batch)
        sess.flush()
        res = commit_staged_import(
            sess,
            tenant_id=tenant_id,
            batch=batch,
            validated_files=vfs,
            stored_objects={},
            staging=staging,
        )
        assert res["status"] == "completed"
        sess.commit()
    return factory, tenant_id


def test_fix_001_aov_consistency_and_catering_separation(
    seeded_workbook_session: tuple[sessionmaker[Session], uuid.UUID],
) -> None:
    factory, tid = seeded_workbook_session
    settings = Settings(_env_file=None)

    with factory() as sess:
        # 1. October 2026 default AOV (excl. Catering) = ₹452.68
        r_oct = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)),
            ),
        )
        assert r_oct.summary["average_order_value_inr"] == "₹452.68"
        assert r_oct.summary["numerator_non_catering_net_sales_inr"] == "₹1,52,08,697.00"
        assert r_oct.summary["denominator_non_catering_orders"] == 33597
        assert r_oct.summary["excluded_channels"] == ["Catering"]

        # 2. November 2026 default AOV (excl. Catering) = ₹449.46
        r_nov = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert r_nov.summary["average_order_value_inr"] == "₹449.46"
        assert r_nov.summary["numerator_non_catering_net_sales_inr"] == "₹1,37,36,001.00"
        assert r_nov.summary["denominator_non_catering_orders"] == 30561

        # 3. October-November combined default AOV (excl. Catering) = ₹451.15
        r_comb = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value",
                group_by="month",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert r_comb.summary["average_order_value_inr"] == "₹451.15"
        assert r_comb.summary["numerator_non_catering_net_sales_inr"] == "₹2,89,44,698.00"
        assert r_comb.summary["denominator_non_catering_orders"] == 64158
        assert r_comb.rows[0]["aov_excluding_catering_inr"] == "₹452.68"
        assert r_comb.rows[1]["aov_excluding_catering_inr"] == "₹449.46"

        # 4. Explicit all-channel October-November AOV (incl. Catering) = ₹482.43
        r_all = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value_including_catering",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert r_all.summary["average_order_value_including_catering_inr"] == "₹482.43"
        assert r_all.summary["numerator_all_channel_net_sales_inr"] == "₹3,09,63,470.00"
        assert r_all.summary["denominator_all_channel_orders"] == 64182
        assert r_all.summary["includes_catering"] is True

        # 5. Daily & outlet-level default AOV excludes Catering in BOTH numerator and denominator
        r_outlet_aov = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value",
                group_by="outlet",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert sum(r["orders_count"] for r in r_outlet_aov.rows) == 30561

    # 6. Explanation guard prevents Gemini from overriding computed AOV or mislabeling all-channel AOV
    bad_exp = answer_financial_question(
        "What is my Oct-Nov AOV?",
        session_factory=factory,
        tenant_id=tid,
        settings=settings,
        ai_client=_StubPlanner(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 11, 30)),
            ),
            explanation="Your AOV excluding catering was ₹482.43.",
        ),
    )
    assert "₹451.15" in bad_exp.reply_text
    assert "482.43" not in bad_exp.reply_text

    bad_all_label = answer_financial_question(
        "What is my all-channel Nov AOV including catering?",
        session_factory=factory,
        tenant_id=tid,
        settings=settings,
        ai_client=_StubPlanner(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="average_order_value_including_catering",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
            explanation="Your November AOV excluding catering was ₹477.18.",
        ),
    )
    assert "₹477.18" in bad_all_label.reply_text
    assert "incl. Catering" in bad_all_label.reply_text


def test_fix_002_and_003_vendor_counts_aging_ranking_and_date_coverage(
    seeded_workbook_session: tuple[sessionmaker[Session], uuid.UUID],
) -> None:
    factory, tid = seeded_workbook_session
    settings = Settings(_env_file=None)

    with factory() as sess:
        # 1. Full aggregate counts & totals regardless of display limit=15
        r_out = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_outstanding_balance",
                group_by="vendor",
                limit=15,
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            ),
        )
        assert len(r_out.rows) == 15
        assert r_out.summary["total_vendor_count"] == 50
        assert r_out.summary["outstanding_vendor_count"] == 41
        assert r_out.summary["overdue_vendor_count"] == 31
        assert r_out.summary["bill_count"] == 150
        assert r_out.summary["total_invoiced_inr"] == "₹1,07,93,153.30"
        assert r_out.summary["total_paid_inr"] == "₹65,81,937.80"
        assert r_out.summary["total_outstanding_inr"] == "₹42,11,215.50"
        assert r_out.summary["total_overdue_inr"] == "₹18,60,082.70"
        assert r_out.summary["not_yet_due_inr"] == "₹23,51,132.80"

        # Date coverage cleanly separates invoice transaction dates from future due dates
        assert r_out.summary["as_of_date"] == "2026-11-30"
        assert r_out.summary["invoice_date_range"] == "2026-09-01 to 2026-11-30"
        assert r_out.summary["due_date_range"] == "2026-09-02 to 2027-01-14"
        assert r_out.coverage[0].min_date == "2026-09-01"
        assert r_out.coverage[0].max_date == "2026-11-30"

        # 2. Top 5 most overdue vendors by OVERDUE AMOUNT + verified actual oldest overdue days vs credit terms
        r_top5 = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=5,
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            ),
        )
        assert r_top5.summary["ranked_by"] == "overdue_amount_desc"
        assert r_top5.summary["outstanding_vendor_count"] == 41
        assert r_top5.summary["overdue_vendor_count"] == 31
        assert len(r_top5.rows) == 5

        expected_top5 = [
            ("V043", "₹2,32,970.00", "₹1,73,790.00", 30, 5),
            ("V044", "₹1,47,934.50", "₹1,47,934.50", 0, 6),
            ("V034", "₹4,18,225.50", "₹1,42,086.00", 7, 8),
            ("V022", "₹2,88,970.50", "₹1,08,507.00", 30, 1),
            ("V004", "₹3,28,566.00", "₹98,143.50", 15, 2),
        ]
        for row, (vid, out_inr, ovd_inr, cr_days, ovd_days) in zip(r_top5.rows, expected_top5, strict=True):
            assert row["vendor_id"] == vid
            assert row["outstanding_inr"] == out_inr
            assert row["overdue_inr"] == ovd_inr
            assert row["credit_terms_days"] == cr_days
            assert row["oldest_overdue_days"] == ovd_days
            assert f"Oldest overdue invoice: {ovd_days} day(s) overdue" == row["aging_label"]

        # 3. Longest overdue ranking sorts by actual oldest overdue days descending (89 days before 84, 80, etc.)
        r_longest = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_aging",
                group_by="vendor",
                sort_by="oldest_overdue_days",
                limit=5,
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            ),
        )
        assert r_longest.summary["ranked_by"] == "oldest_actual_overdue_days_desc"
        assert r_longest.rows[0]["oldest_overdue_days"] == 89
        assert {r_longest.rows[0]["vendor_id"], r_longest.rows[1]["vendor_id"]} == {"V029", "V007"}
        assert r_longest.rows[2]["vendor_id"] == "V003"
        assert r_longest.rows[2]["oldest_overdue_days"] == 84

        # 4. Different reporting date shifts overdue days dynamically
        r_dec5 = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=5,
                filters=QueryFilters(as_of_date=date(2026, 12, 5)),
            ),
        )
        v043_dec5 = next(r for r in r_dec5.rows if r["vendor_id"] == "V043")
        assert v043_dec5["oldest_overdue_days"] == 10

    # 5. Explanation guard protects full counts (41/31) if LLM hallucinates truncated count (15/11)
    guarded = answer_financial_question(
        "Which vendors are outstanding?",
        session_factory=factory,
        tenant_id=tid,
        settings=settings,
        ai_client=_StubPlanner(
            FinancialQueryPlan(intent="metric_query", metric_id="vendor_outstanding_balance", group_by="vendor", limit=15),
            explanation="There are 15 outstanding vendors and 11 overdue vendors.",
        ),
    )
    assert "41" in guarded.reply_text and "31" in guarded.reply_text


def test_fix_003_isolated_multi_invoice_partial_and_paid_vendor_fixture() -> None:
    """Verify multiple invoices/vendor, partial payments, fully paid exclusion, and limit > 15 independently."""
    factory = _sqlite_session_factory()
    tid = uuid.uuid4()
    with factory() as sess:
        sess.add(Tenant(id=tid, code="vtest", name="Vendor Fixture"))
        sess.flush()
        batch = ImportBatch(tenant_id=tid, status="completed", current_stage="completed")
        sess.add(batch)
        sess.flush()
        imp_f = ImportFile(
            tenant_id=tid,
            import_batch_id=batch.id,
            original_filename="v.csv",
            file_extension=".csv",
            file_size_bytes=10,
            file_sha256="b" * 64,
            status="committed",
        )
        sess.add(imp_f)
        sess.flush()

        def _raw(idx: int) -> uuid.UUID:
            rr = RawImportRow(
                tenant_id=tid,
                import_batch_id=batch.id,
                import_file_id=imp_f.id,
                source_file_sha256="b" * 64,
                source_sheet="Vendors",
                source_row_number=idx,
                raw_payload={"i": idx},
                validation_status="accepted",
                row_fingerprint=f"v-{idx}",
            )
            sess.add(rr)
            sess.flush()
            return rr.id

        outlet = Outlet(tenant_id=tid, raw_import_row_id=_raw(1), outlet_code="BLR01", outlet_name="Koramangala", outlet_format="Casual dining", is_central_kitchen=False)
        sess.add(outlet)
        sess.flush()
        cc = CostCenter(tenant_id=tid, parent_outlet_id=outlet.id, cost_center_code="BLR01", cost_center_name="Koramangala", cost_center_type="commercial_outlet")
        sess.add(cc)
        sess.flush()

        raw_idx = 2
        # 18 vendors: V01 fully paid, V02 only not-yet-due, V03..V18 overdue (V03 has 2 overdue + 1 paid)
        for i in range(1, 19):
            vid_code = f"V{i:02d}"
            ven = Vendor(tenant_id=tid, raw_import_row_id=_raw(raw_idx), vendor_id=vid_code, vendor_name=f"Vendor {vid_code}", category="Food", status="Active", credit_days=30)
            raw_idx += 1
            sess.add(ven)
            sess.flush()
            if i == 1:
                sess.add(PurchaseInvoice(tenant_id=tid, vendor_id=ven.id, cost_center_id=cc.id, raw_import_row_id=_raw(raw_idx), vendor_invoice_no="P1", normalized_vendor_invoice_no="P1", raw_invoice_date="2026-10-01", invoice_date=date(2026, 10, 1), date_parsing_rule="iso", date_validation_status="valid", vendor_name_as_on_bill=ven.vendor_name, gstin_resolution_status="missing", bill_to_raw="BLR01", category="Food", taxable_value=Decimal("100.00"), gst_rate=Decimal("0"), invoice_total=Decimal("100.00"), due_date=date(2026, 10, 31), amount_paid=Decimal("100.00"), balance_due=Decimal("0.00"), payment_status="Paid"))
                raw_idx += 1
            elif i == 2:
                sess.add(PurchaseInvoice(tenant_id=tid, vendor_id=ven.id, cost_center_id=cc.id, raw_import_row_id=_raw(raw_idx), vendor_invoice_no="N1", normalized_vendor_invoice_no="N1", raw_invoice_date="2026-11-25", invoice_date=date(2026, 11, 25), date_parsing_rule="iso", date_validation_status="valid", vendor_name_as_on_bill=ven.vendor_name, gstin_resolution_status="missing", bill_to_raw="BLR01", category="Food", taxable_value=Decimal("200.00"), gst_rate=Decimal("0"), invoice_total=Decimal("200.00"), due_date=date(2026, 12, 25), amount_paid=Decimal("0.00"), balance_due=Decimal("200.00"), payment_status="Unpaid"))
                raw_idx += 1
            elif i == 3:
                # 2 overdue partial bills (10 days and 4 days) + 1 paid
                for inv_no, due_d, tot, pd_a, bal in [
                    ("M1", date(2026, 11, 20), Decimal("500.00"), Decimal("100.00"), Decimal("400.00")),
                    ("M2", date(2026, 11, 26), Decimal("300.00"), Decimal("0.00"), Decimal("300.00")),
                    ("M3", date(2026, 10, 10), Decimal("999.00"), Decimal("999.00"), Decimal("0.00")),
                ]:
                    sess.add(PurchaseInvoice(tenant_id=tid, vendor_id=ven.id, cost_center_id=cc.id, raw_import_row_id=_raw(raw_idx), vendor_invoice_no=inv_no, normalized_vendor_invoice_no=inv_no, raw_invoice_date="2026-10-01", invoice_date=date(2026, 10, 1), date_parsing_rule="iso", date_validation_status="valid", vendor_name_as_on_bill=ven.vendor_name, gstin_resolution_status="missing", bill_to_raw="BLR01", category="Food", taxable_value=tot, gst_rate=Decimal("0"), invoice_total=tot, due_date=due_d, amount_paid=pd_a, balance_due=bal, payment_status="Overdue" if bal else "Paid"))
                    raw_idx += 1
            else:
                sess.add(PurchaseInvoice(tenant_id=tid, vendor_id=ven.id, cost_center_id=cc.id, raw_import_row_id=_raw(raw_idx), vendor_invoice_no=f"I{i}", normalized_vendor_invoice_no=f"I{i}", raw_invoice_date="2026-11-01", invoice_date=date(2026, 11, 1), date_parsing_rule="iso", date_validation_status="valid", vendor_name_as_on_bill=ven.vendor_name, gstin_resolution_status="missing", bill_to_raw="BLR01", category="Food", taxable_value=Decimal("50.00"), gst_rate=Decimal("0"), invoice_total=Decimal("50.00"), due_date=date(2026, 11, 25), amount_paid=Decimal("0.00"), balance_due=Decimal("50.00"), payment_status="Overdue"))
                raw_idx += 1
        sess.commit()

        r = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(intent="metric_query", metric_id="vendor_outstanding_balance", group_by="vendor", limit=5, filters=QueryFilters(as_of_date=date(2026, 11, 30))),
        )
        assert r.summary["total_vendor_count"] == 18
        assert r.summary["outstanding_vendor_count"] == 17  # excludes V01 fully paid
        assert r.summary["overdue_vendor_count"] == 16  # excludes V01 paid & V02 not-yet-due
        assert len(r.rows) == 5
        v03 = next(row for row in r.rows if row["vendor_id"] == "V03")
        assert v03["outstanding_inr"] == "₹700.00"
        assert v03["overdue_invoice_count"] == 2
        assert v03["oldest_overdue_days"] == 10
        assert v03["credit_terms_days"] == 30


def test_fix_004_compound_unsupported_refusals(
    seeded_workbook_session: tuple[sessionmaker[Session], uuid.UUID],
) -> None:
    factory, tid = seeded_workbook_session
    settings = Settings(_env_file=None)

    # Test A: EBITDA, net profit, net profit margin, and outlet profitability
    res_a = answer_financial_question(
        "What was my restaurant chain's EBITDA, net profit and profit margin for November 2026? Also tell me which outlet was the most profitable.",
        session_factory=factory,
        tenant_id=tid,
        settings=settings,
        ai_client=_StubPlanner(
            FinancialQueryPlan(
                intent="unsupported",
                unsupported_topics=["ebitda", "net_profit", "net_profit_margin", "outlet_profitability_ebitda"],
                supported_alternative_metric_id="sales_by_outlet",
            )
        ),
    )
    assert res_a.intent == "unsupported"
    for term in ("EBITDA", "Net Profit", "Net Profit Margin", "Outlet-Level Profitability"):
        assert term in res_a.reply_text
    assert "Sales Performance by Outlet" in res_a.reply_text

    # Test B: Food cost % + inventory wastage
    res_b = answer_financial_question(
        "What percentage of my November revenue was spent on food ingredients? Also, how much food inventory was wasted?",
        session_factory=factory,
        tenant_id=tid,
        settings=settings,
        ai_client=_StubPlanner(
            FinancialQueryPlan(
                intent="unsupported",
                unsupported_topics=["food_cost_percentage", "gross_margin_cogs", "inventory_wastage"],
            )
        ),
    )
    assert res_b.intent == "unsupported"
    assert "Food Cost Percentage" in res_b.reply_text
    assert "Gross Margin / COGS Percentage" in res_b.reply_text
    assert "Food Inventory Wastage" in res_b.reply_text
    assert "does NOT mean zero wastage" in res_b.reply_text


def test_part_6_preserve_existing_sales_outlet_channel_calculations(
    seeded_workbook_session: tuple[sessionmaker[Session], uuid.UUID],
) -> None:
    factory, tid = seeded_workbook_session

    with factory() as sess:
        # 1. November sales breakdown
        r_nov = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="net_sales",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert r_nov.summary["net_sales_inr"] == "₹1,45,88,351.00"
        assert r_nov.summary["gross_sales_inr"] == "₹1,56,40,851.00"
        assert r_nov.summary["discounts_inr"] == "₹9,84,688.00"
        assert r_nov.summary["loyalty_redeemed_inr"] == "₹67,812.00"
        assert r_nov.summary["gst_amount_inr"] == "₹7,29,417.55"
        assert r_nov.summary["total_billed_inr"] == "₹1,53,17,768.55"
        assert r_nov.summary["orders_count"] == 30572

        # 2. Oct-Nov MoM comparison & clean decline wording
        r_mom = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="monthly_sales_growth",
                group_by="month",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert r_mom.summary["net_sales_inr"] == "₹3,09,63,470.00"
        assert r_mom.summary["orders_count"] == 64182
        assert r_mom.rows[0]["net_sales_inr"] == "₹1,63,75,119.00"
        assert r_mom.rows[0]["orders_count"] == 33610
        assert r_mom.rows[1]["net_sales_inr"] == "₹1,45,88,351.00"
        assert r_mom.rows[1]["orders_count"] == 30572
        assert r_mom.rows[1]["mom_change_direction"] == "declined"
        assert r_mom.rows[1]["mom_change_abs_percent"] == "10.91%"
        assert r_mom.rows[1]["mom_change_amount_inr"] == "₹17,86,768.00"
        txt = render_deterministic_reply(
            FinancialQueryPlan(intent="metric_query", metric_id="monthly_sales_growth", group_by="month"),
            r_mom,
        )
        assert "Sales declined by 10.91%" in txt
        assert "declined by -" not in txt.lower()

        # 3. Top 3 outlets in November
        r_outlets = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="sales_by_outlet",
                group_by="outlet",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
        )
        assert (r_outlets.rows[0]["outlet_code"], r_outlets.rows[0]["net_sales_inr"], r_outlets.rows[0]["orders_count"]) == ("BLR01", "₹24,01,319.00", 4998)
        assert (r_outlets.rows[1]["outlet_code"], r_outlets.rows[1]["net_sales_inr"], r_outlets.rows[1]["orders_count"]) == ("BLR02", "₹23,48,949.00", 4688)
        assert (r_outlets.rows[2]["outlet_code"], r_outlets.rows[2]["net_sales_inr"], r_outlets.rows[2]["orders_count"]) == ("BLR04", "₹21,12,122.00", 4118)

        # 4. Channel breakdown in November
        r_ch = execute_metric_plan(
            sess,
            tenant_id=tid,
            plan=FinancialQueryPlan(
                intent="metric_query",
                metric_id="sales_by_channel",
                group_by="channel",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 11, 30)),
            ),
        )
        by_ch = {r["channel"]: r for r in r_ch.rows}
        assert by_ch["Dine-in"]["net_sales_inr"] == "₹59,98,069.00"
        assert by_ch["Dine-in"]["share_percent"] == "41.12%"
        assert by_ch["Dine-in"]["orders_count"] == 9511
        assert by_ch["Swiggy"]["net_sales_inr"] == "₹31,15,930.00"
        assert by_ch["Swiggy"]["orders_count"] == 8125
        assert by_ch["Zomato"]["net_sales_inr"] == "₹27,05,735.00"
        assert by_ch["Zomato"]["orders_count"] == 6688
        assert by_ch["Takeaway"]["net_sales_inr"] == "₹19,16,267.00"
        assert by_ch["Takeaway"]["orders_count"] == 6237
        assert by_ch["Catering"]["net_sales_inr"] == "₹8,52,350.00"
        assert by_ch["Catering"]["orders_count"] == 11
