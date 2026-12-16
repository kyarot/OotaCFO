"""Tests for deterministic financial metric registry, Decimal calculations, RLS scoping, and Gemini planner."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from google.genai.errors import ServerError
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.analytics.gemini_client import GeminiFinancialClient
from app.analytics.query_executor import format_inr
from app.analytics.query_plan import FinancialQueryPlan, PlanValidationError, QueryFilters, validate_query_plan
from app.analytics.response_renderer import answer_financial_question
from app.config import Settings
from app.core.exceptions import ConfigurationError, ExternalServiceError
from app.database.base import Base
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CostCenter,
    DailySale,
    FinancialAccount,
    FinancialAccountBalanceSnapshot,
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


def _seed_tenant_data(factory: sessionmaker[Session]) -> tuple[uuid.UUID, uuid.UUID]:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()
    with factory() as sess:
        sess.add_all([Tenant(id=tenant_a, code="namma", name="Namma Oota"), Tenant(id=tenant_b, code="other", name="Other")])
        sess.flush()

        batch = ImportBatch(tenant_id=tenant_a, status="completed", current_stage="completed")
        sess.add(batch)
        sess.flush()
        imp_file = ImportFile(
            tenant_id=tenant_a,
            import_batch_id=batch.id,
            original_filename="seed.xlsx",
            file_extension=".xlsx",
            file_size_bytes=100,
            file_sha256="a" * 64,
            status="committed",
        )
        sess.add(imp_file)
        sess.flush()

        def _raw(sheet: str, rnum: int) -> uuid.UUID:
            rr = RawImportRow(
                tenant_id=tenant_a,
                import_batch_id=batch.id,
                import_file_id=imp_file.id,
                source_file_sha256="a" * 64,
                source_sheet=sheet,
                source_row_number=rnum,
                raw_payload={"r": rnum},
                validation_status="accepted",
                row_fingerprint=f"{sheet}-{rnum}",
            )
            sess.add(rr)
            sess.flush()
            return rr.id

        o1 = Outlet(tenant_id=tenant_a, raw_import_row_id=_raw("Outlets", 2), outlet_code="BLR01", outlet_name="Koramangala", outlet_format="Casual dining", is_central_kitchen=False)
        o2 = Outlet(tenant_id=tenant_a, raw_import_row_id=_raw("Outlets", 3), outlet_code="BLR02", outlet_name="Indiranagar", outlet_format="Casual dining", is_central_kitchen=False)
        sess.add_all([o1, o2])
        sess.flush()

        cc1 = CostCenter(tenant_id=tenant_a, parent_outlet_id=o1.id, cost_center_code="BLR01", cost_center_name="Koramangala", cost_center_type="commercial_outlet")
        sess.add(cc1)
        sess.flush()

        v1 = Vendor(tenant_id=tenant_a, raw_import_row_id=_raw("Vendors", 2), vendor_id="V001", vendor_name="Manjunatha Fruits & Vegetables", category="Vegetables & Fruits", status="Active", credit_days=7)
        sess.add(v1)
        sess.flush()

        acct = FinancialAccount(tenant_id=tenant_a, raw_import_row_id=_raw("Bank accounts", 2), account_code="MAIN_HDFC_4521", account_name="Main HDFC", account_type="bank_current", institution_name="HDFC Bank")
        sess.add(acct)
        sess.flush()

        sess.add(
            FinancialAccountBalanceSnapshot(
                tenant_id=tenant_a,
                financial_account_id=acct.id,
                snapshot_kind="opening_balance",
                balance_date=date(2026, 9, 1),
                balance_amount=Decimal("4500000.00"),
            )
        )
        sess.add(
            BankTransaction(
                tenant_id=tenant_a,
                financial_account_id=acct.id,
                outlet_id=o1.id,
                raw_import_row_id=_raw("Bank statement", 3),
                txn_date=date(2026, 10, 12),
                value_date=date(2026, 10, 12),
                narration="NEFT CR-ZOMATO PAYOUT UTIB1234",
                ref_no="UTIB1234",
                deposit_cr=Decimal("185000.50"),
                balance=Decimal("4685000.50"),
                txn_category="zomato_settlement",
                extracted_utr="UTIB1234",
            )
        )

        # Sales in Oct 2026 (BLR02 > BLR01)
        sess.add_all(
            [
                DailySale(
                    tenant_id=tenant_a,
                    outlet_id=o1.id,
                    raw_import_row_id=_raw("Daily sales", 2),
                    sale_date=date(2026, 10, 5),
                    outlet_code="BLR01",
                    channel="Zomato",
                    orders_count=100,
                    gross_sales=Decimal("100000.00"),
                    net_sales=Decimal("100000.00"),
                    gst_amount=Decimal("5000.00"),
                    total_billed=Decimal("105000.00"),
                    credit_or_aggregator_amount=Decimal("105000.00"),
                ),
                DailySale(
                    tenant_id=tenant_a,
                    outlet_id=o2.id,
                    raw_import_row_id=_raw("Daily sales", 3),
                    sale_date=date(2026, 10, 5),
                    outlet_code="BLR02",
                    channel="Dine-in",
                    orders_count=200,
                    gross_sales=Decimal("250000.00"),
                    net_sales=Decimal("250000.00"),
                    gst_amount=Decimal("12500.00"),
                    total_billed=Decimal("262500.00"),
                    upi_amount=Decimal("262500.00"),
                ),
            ]
        )

        # Zomato Oct payout received & Swiggy short received
        sess.add_all(
            [
                AggregatorSettlement(
                    tenant_id=tenant_a,
                    outlet_id=o1.id,
                    raw_import_row_id=_raw("Aggregator payouts", 2),
                    settlement_id="ZOM-OCT-1",
                    aggregator="Zomato",
                    restaurant_id="18904103",
                    period_from=date(2026, 10, 1),
                    period_to=date(2026, 10, 7),
                    orders_count=100,
                    net_order_value=Decimal("100000.00"),
                    commission=Decimal("20000.00"),
                    gst_on_commission=Decimal("3600.00"),
                    payout_expected=Decimal("76400.00"),
                    payout_date=date(2026, 10, 12),
                    amount_received=Decimal("185000.50"),
                    utr="UTIB1234",
                    status="Reconciled",
                ),
                AggregatorSettlement(
                    tenant_id=tenant_a,
                    outlet_id=o1.id,
                    raw_import_row_id=_raw("Aggregator payouts", 3),
                    settlement_id="SWG-OCT-1",
                    aggregator="Swiggy",
                    restaurant_id="412305",
                    period_from=date(2026, 10, 1),
                    period_to=date(2026, 10, 7),
                    orders_count=50,
                    net_order_value=Decimal("50000.00"),
                    commission=Decimal("11000.00"),
                    gst_on_commission=Decimal("1980.00"),
                    payout_expected=Decimal("37020.00"),
                    payout_date=date(2026, 10, 14),
                    amount_received=Decimal("35000.00"),
                    utr="HDFC9999",
                    difference=Decimal("-2020.00"),
                    status="Short received",
                ),
            ]
        )

        # One overdue unpaid vendor invoice
        sess.add(
            PurchaseInvoice(
                tenant_id=tenant_a,
                vendor_id=v1.id,
                cost_center_id=cc1.id,
                raw_import_row_id=_raw("Purchase invoices", 2),
                vendor_invoice_no="INV-901",
                normalized_vendor_invoice_no="INV-901",
                raw_invoice_date="2026-10-01",
                invoice_date=date(2026, 10, 1),
                date_parsing_rule="iso",
                date_validation_status="valid",
                vendor_name_as_on_bill="Manjunatha Fruits & Veg",
                gstin_resolution_status="missing",
                bill_to_raw="Koramangala",
                category="Vegetables & Fruits",
                taxable_value=Decimal("85000.00"),
                gst_rate=Decimal("0.0000"),
                invoice_total=Decimal("85000.00"),
                due_date=date(2026, 10, 8),
                amount_paid=Decimal("0.00"),
                balance_due=Decimal("85000.00"),
                payment_status="Overdue",
            )
        )
        sess.commit()
    return tenant_a, tenant_b


class _StubPlannerClient:
    def __init__(self, plan: FinancialQueryPlan) -> None:
        self._plan = plan

    def plan_financial_question(self, question: str, **_: Any) -> FinancialQueryPlan:
        return self._plan

    def explain_financial_result(self, question: str, *, plan: FinancialQueryPlan, result: Any) -> str:
        return ""  # Exercise deterministic verified fallback text!


def test_format_inr_and_plan_allowlist_guardrails() -> None:
    assert format_inr(Decimal("1234567.89")) == "₹12,34,567.89"
    assert format_inr(Decimal("-12370.00")) == "-₹12,370.00"
    assert format_inr(Decimal("99.5")) == "₹99.50"

    with pytest.raises(PlanValidationError, match="approved financial metric registry"):
        validate_query_plan(FinancialQueryPlan(intent="metric_query", metric_id="drop_table_hack"))

    with pytest.raises(PlanValidationError, match="date_from cannot be after date_to"):
        validate_query_plan(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="net_sales",
                filters=QueryFilters(date_from=date(2026, 11, 1), date_to=date(2026, 10, 1)),
            )
        )


def test_gemini_client_requires_explicit_key_and_model() -> None:
    c_no_key = GeminiFinancialClient(Settings(_env_file=None, gemini_model="gemini-2.5-flash"))
    with pytest.raises(ConfigurationError, match="GEMINI_API_KEY"):
        c_no_key.plan_financial_question("How much did Zomato pay us?")

    c_no_model = GeminiFinancialClient(Settings(_env_file=None, gemini_api_key="test-key"))
    with pytest.raises(ConfigurationError, match="GEMINI_MODEL"):
        c_no_model.plan_financial_question("How much did Zomato pay us?")


def test_gemini_client_retries_server_error_and_logs_http_code(caplog) -> None:
    class _FakeModels:
        def __init__(self, failures: int) -> None:
            self.calls = 0
            self.failures = failures

        def generate_content(self, **_: Any) -> Any:
            self.calls += 1
            if self.calls <= self.failures:
                raise ServerError(503, {"error": {"message": "overloaded", "status": "UNAVAILABLE"}})

            class _Resp:
                parsed = FinancialQueryPlan(intent="metric_query", metric_id="net_sales")

            return _Resp()

    class _FakeSDK:
        def __init__(self, failures: int) -> None:
            self.models = _FakeModels(failures)

    # Succeeds cleanly after 2 transient 503 ServerErrors
    sdk_ok = _FakeSDK(failures=2)
    client_ok = GeminiFinancialClient(
        Settings(_env_file=None, gemini_api_key="test-key", gemini_model="gemini-3.5-flash-lite"),
        sdk_client=sdk_ok,
        retry_base_delay=0.0,
    )
    plan = client_ok.plan_financial_question("What were my total sales in November?")
    assert plan.metric_id == "net_sales"
    assert sdk_ok.models.calls == 3
    assert "code=503" in caplog.text

    # Fails after 3 attempts (initial + 2 retries) and includes HTTP code in ExternalServiceError
    sdk_fail = _FakeSDK(failures=5)
    client_fail = GeminiFinancialClient(
        Settings(_env_file=None, gemini_api_key="test-key", gemini_model="gemini-3.5-flash-lite"),
        sdk_client=sdk_fail,
        retry_base_delay=0.0,
    )
    with pytest.raises(ExternalServiceError, match="HTTP 503"):
        client_fail.plan_financial_question("What were my total sales in November?")
    assert sdk_fail.models.calls == 3


def test_deterministic_financial_qa_scenarios_and_tenant_isolation() -> None:
    factory = _sqlite_session_factory()
    tenant_a, tenant_b = _seed_tenant_data(factory)
    settings = Settings(_env_file=None)

    # 1. Zomato payouts in October
    res_zom = answer_financial_question(
        "How much did Zomato pay us in October?",
        session_factory=factory,
        tenant_id=tenant_a,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="aggregator_payout_received",
                filters=QueryFilters(aggregator="Zomato", date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)),
            )
        ),
    )
    assert res_zom.status == "ok"
    assert "₹1,85,000.50" in res_zom.reply_text

    # 2. Best outlet last month
    res_outlet = answer_financial_question(
        "Which outlet performed best in October?",
        session_factory=factory,
        tenant_id=tenant_a,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="sales_by_outlet",
                group_by="outlet",
                filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)),
            )
        ),
    )
    assert res_outlet.result_payload["rows"][0]["outlet_code"] == "BLR02"
    assert "₹2,50,000.00" in res_outlet.reply_text

    # 3. Overdue vendor balances
    res_ven = answer_financial_question(
        "Which vendors are overdue?",
        session_factory=factory,
        tenant_id=tenant_a,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )
        ),
    )
    assert "₹85,000.00" in res_ven.reply_text
    assert "Manjunatha Fruits & Vegetables" in res_ven.reply_text

    # 4. Bank liquidity scenario if we pay overdue vendors
    res_liq = answer_financial_question(
        "What happens to cash flow if we pay all overdue vendors?",
        session_factory=factory,
        tenant_id=tenant_a,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(
                intent="metric_query",
                metric_id="overdue_payables_cash_impact",
                filters=QueryFilters(as_of_date=date(2026, 11, 30)),
            )
        ),
    )
    # 4,685,000.50 - 85,000.00 = 4,600,000.50
    assert "₹46,00,000.50" in res_liq.reply_text

    # 5. Unsupported profitability refuses honestly
    res_unsup = answer_financial_question(
        "What is our Indiranagar EBITDA?",
        session_factory=factory,
        tenant_id=tenant_a,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(intent="unsupported", unsupported_topic="outlet_profitability_ebitda")
        ),
    )
    assert res_unsup.intent == "unsupported"
    assert "salaries" in res_unsup.reply_text.lower()

    # 6. Empty Tenant B distinguishes missing data cleanly (never pretends ₹0.00 sales)
    res_b = answer_financial_question(
        "How much did Zomato pay us?",
        session_factory=factory,
        tenant_id=tenant_b,
        settings=settings,
        ai_client=_StubPlannerClient(
            FinancialQueryPlan(intent="metric_query", metric_id="aggregator_payout_received")
        ),
    )
    assert res_b.status == "no_data_uploaded"
    assert "No aggregator_settlements records" in res_b.reply_text
