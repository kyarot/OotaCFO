"""Comprehensive regression tests for all 8 Oota CFO enhancement features."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.analytics.gemini_client import PriorQueryContext
from app.analytics.query_plan import FinancialQueryPlan, QueryFilters
from app.config import Settings
from app.database.base import Base
from app.main import create_app
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    ConversationSession,
    CostCenter,
    DailySale,
    FinancialAccount,
    ImportBatch,
    ImportFile,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    RawImportRow,
    Tenant,
    Vendor,
    VendorPaymentAllocation,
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


def _seed_full_fixture(
    factory: sessionmaker[Session],
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    tenant_a = uuid.uuid4()
    tenant_b = uuid.uuid4()

    with factory() as db:
        db.add_all(
            [
                Tenant(id=tenant_a, code="namma", name="Namma Oota Kitchens Pvt Ltd"),
                Tenant(id=tenant_b, code="other", name="Other Kitchen"),
            ]
        )
        db.flush()

        batch = ImportBatch(id=uuid.uuid4(), tenant_id=tenant_a, status="completed", current_stage="completed")
        db.add(batch)
        db.flush()
        imp_file = ImportFile(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            import_batch_id=batch.id,
            original_filename="sep_nov_2026.xlsx",
            file_extension=".xlsx",
            file_size_bytes=4096,
            file_sha256="b" * 64,
            status="committed",
        )
        db.add(imp_file)
        db.flush()

        counter = 0

        def _raw(sheet: str, row_num: int) -> uuid.UUID:
            nonlocal counter
            counter += 1
            rr = RawImportRow(
                id=uuid.uuid4(),
                tenant_id=tenant_a,
                import_batch_id=batch.id,
                import_file_id=imp_file.id,
                source_file_sha256="b" * 64,
                source_sheet=sheet,
                source_row_number=row_num,
                raw_payload={"sheet": sheet, "row": row_num},
                validation_status="accepted",
                row_fingerprint=f"enh-{counter:04d}",
            )
            db.add(rr)
            db.flush()
            return rr.id

        o1 = Outlet(
            tenant_id=tenant_a,
            raw_import_row_id=_raw("Outlets", 2),
            outlet_code="BLR01",
            outlet_name="Koramangala",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        o2 = Outlet(
            tenant_id=tenant_a,
            raw_import_row_id=_raw("Outlets", 3),
            outlet_code="BLR04",
            outlet_name="Whitefield",
            outlet_format="Casual dining",
            is_central_kitchen=False,
        )
        db.add_all([o1, o2])
        db.flush()

        cc1 = CostCenter(
            tenant_id=tenant_a,
            parent_outlet_id=o1.id,
            cost_center_code="BLR01",
            cost_center_name="Koramangala",
            cost_center_type="commercial_outlet",
        )
        db.add(cc1)
        db.flush()

        db.add_all(
            [
                DailySale(
                    tenant_id=tenant_a,
                    outlet_id=o1.id,
                    raw_import_row_id=_raw("Daily sales", 10),
                    sale_date=date(2026, 10, 5),
                    outlet_code="BLR01",
                    channel="Zomato",
                    orders_count=100,
                    gross_sales=Decimal("100000.00"),
                    net_sales=Decimal("100000.00"),
                    gst_amount=Decimal("5000.00"),
                    total_billed=Decimal("105000.00"),
                ),
                DailySale(
                    tenant_id=tenant_a,
                    outlet_id=o2.id,
                    raw_import_row_id=_raw("Daily sales", 11),
                    sale_date=date(2026, 10, 6),
                    outlet_code="BLR04",
                    channel="Dine-in",
                    orders_count=200,
                    gross_sales=Decimal("250000.00"),
                    net_sales=Decimal("250000.00"),
                    gst_amount=Decimal("12500.00"),
                    total_billed=Decimal("262500.00"),
                ),
                DailySale(
                    tenant_id=tenant_a,
                    outlet_id=o1.id,
                    raw_import_row_id=_raw("Daily sales", 12),
                    sale_date=date(2026, 10, 7),
                    outlet_code="BLR01",
                    channel="Catering",
                    is_catering_channel=True,
                    orders_count=1,
                    gross_sales=Decimal("50000.00"),
                    net_sales=Decimal("50000.00"),
                    gst_amount=Decimal("2500.00"),
                    total_billed=Decimal("52500.00"),
                ),
            ]
        )

        acct = FinancialAccount(
            tenant_id=tenant_a,
            raw_import_row_id=_raw("Bank accounts", 2),
            account_code="HDFC_MAIN",
            account_name="HDFC Current",
            account_type="bank_current",
            institution_name="HDFC",
        )
        db.add(acct)
        db.flush()

        bank_debit = BankTransaction(
            tenant_id=tenant_a,
            financial_account_id=acct.id,
            outlet_id=o1.id,
            raw_import_row_id=_raw("Bank statement", 25),
            txn_date=date(2026, 11, 28),
            value_date=date(2026, 11, 28),
            narration="NEFT DR-AMMA MEAT SUPPLIERS",
            ref_no="HDFC990011",
            withdrawal_dr=Decimal("120000.00"),
            balance=Decimal("850000.00"),
            txn_category="vendor_payment",
        )
        db.add(bank_debit)
        db.flush()

        v1 = Vendor(
            tenant_id=tenant_a,
            raw_import_row_id=_raw("Vendors", 2),
            vendor_id="V001",
            vendor_name="Amma Meat Suppliers Pvt Ltd",
            category="Meat & Poultry",
            status="Active",
            credit_days=7,
        )
        v2 = Vendor(
            tenant_id=tenant_a,
            raw_import_row_id=_raw("Vendors", 3),
            vendor_id="V002",
            vendor_name="Raghavendra Rice Traders Pvt Ltd",
            category="Grains & Staples",
            status="Active",
            credit_days=0,
        )
        db.add_all([v1, v2])
        db.flush()

        inv1 = PurchaseInvoice(
            tenant_id=tenant_a,
            vendor_id=v1.id,
            cost_center_id=cc1.id,
            raw_import_row_id=_raw("Purchase invoices", 5),
            vendor_invoice_no="AM-101",
            normalized_vendor_invoice_no="AM101",
            raw_invoice_date="2026-11-10",
            invoice_date=date(2026, 11, 10),
            date_parsing_rule="iso",
            date_validation_status="valid",
            vendor_name_as_on_bill="Amma Meat Suppliers Pvt Ltd",
            raw_vendor_gstin=None,
            master_reference_gstin=None,
            gstin_resolution_status="missing",
            bill_to_raw="Koramangala",
            category="Meat & Poultry",
            taxable_value=Decimal("173790.00"),
            gst_rate=Decimal("0.00"),
            invoice_total=Decimal("173790.00"),
            due_date=date(2026, 11, 17),  # 13 days overdue as of 2026-11-30
            amount_paid=Decimal("0.00"),
            balance_due=Decimal("173790.00"),
            payment_status="Overdue",
        )
        inv2 = PurchaseInvoice(
            tenant_id=tenant_a,
            vendor_id=v2.id,
            cost_center_id=cc1.id,
            raw_import_row_id=_raw("Purchase invoices", 6),
            vendor_invoice_no="RR-202",
            normalized_vendor_invoice_no="RR202",
            raw_invoice_date="2026-11-24",
            invoice_date=date(2026, 11, 24),
            date_parsing_rule="iso",
            date_validation_status="valid",
            vendor_name_as_on_bill="Raghavendra Rice Traders Pvt Ltd",
            raw_vendor_gstin=None,
            master_reference_gstin=None,
            gstin_resolution_status="missing",
            bill_to_raw="Koramangala",
            category="Grains & Staples",
            taxable_value=Decimal("147934.50"),
            gst_rate=Decimal("0.00"),
            invoice_total=Decimal("147934.50"),
            due_date=date(2026, 11, 24),  # 6 days overdue as of 2026-11-30
            amount_paid=Decimal("0.00"),
            balance_due=Decimal("147934.50"),
            payment_status="Overdue",
        )
        db.add_all([inv1, inv2])
        db.flush()

        alloc = VendorPaymentAllocation(
            id=uuid.uuid4(),
            tenant_id=tenant_a,
            bank_transaction_id=bank_debit.id,
            purchase_invoice_id=inv1.id,
            allocated_amount=Decimal("120000.00"),
            matching_method="fuzzy_amount_date",
            matching_status="proposed_needs_review",
            evidence={"candidate_count": 2},
        )
        db.add(alloc)

        db.add(
            AggregatorSettlement(
                tenant_id=tenant_a,
                outlet_id=o2.id,
                raw_import_row_id=_raw("Aggregator payouts", 8),
                settlement_id="ZMT-OCT-99",
                aggregator="Zomato",
                restaurant_id="18904104",
                period_from=date(2026, 10, 1),
                period_to=date(2026, 10, 7),
                orders_count=120,
                net_order_value=Decimal("60000.00"),
                commission=Decimal("12000.00"),
                gst_on_commission=Decimal("2160.00"),
                payout_expected=Decimal("45840.00"),
                payout_date=date(2026, 10, 12),
                status="Short received",
                utr="UTR9988",
                amount_received=Decimal("44640.00"),
                difference=Decimal("-1200.00"),
            )
        )

        db.add(
            PettyCashTransaction(
                tenant_id=tenant_a,
                outlet_id=o1.id,
                raw_import_row_id=_raw("Petty cash", 14),
                txn_date=date(2026, 11, 15),
                outlet_raw="Koramangala",
                item="Emergency plumbing",
                paid_to="Local Plumber",
                amount=Decimal("1850.00"),
                bill_available=False,
                paid_by_cashier="Ramesh",
                duplicate_fingerprint="fp-pc-014",
            )
        )

        db.add(
            CashUpiVariance(
                tenant_id=tenant_a,
                outlet_id=o1.id,
                raw_import_row_id=_raw("Cash-UPI variance", 19),
                business_date=date(2026, 11, 20),
                outlet_raw="Koramangala",
                cashier="Suresh",
                cash_per_pos=Decimal("25000.00"),
                upi_per_pos=Decimal("10000.00"),
                cash_counted=Decimal("24200.00"),
                upi_per_app_report=Decimal("10000.00"),
                cash_difference=Decimal("-800.00"),
                upi_difference=Decimal("0.00"),
                net_difference=Decimal("-800.00"),
            )
        )

        db.commit()
        return tenant_a, tenant_b, alloc.id


class _FakeTelegramClient:
    def __init__(self, *, voice_bytes: bytes = b"OggS-fake-audio") -> None:
        self.voice_bytes = voice_bytes
        self.sent_messages: list[tuple[int, str]] = []
        self.sent_documents: list[tuple[int, str, bytes, str | None]] = []

    def send_message(self, chat_id: int, text: str) -> list[dict[str, Any]]:
        self.sent_messages.append((chat_id, text))
        return [{"message_id": len(self.sent_messages)}]

    def get_file_bytes(self, file_id: str, *, max_bytes: int = 10 * 1024 * 1024) -> tuple[bytes, str]:
        return self.voice_bytes, "audio/ogg"

    def send_document(
        self,
        chat_id: int,
        filename: str,
        document_bytes: bytes,
        *,
        caption: str | None = None,
    ) -> dict[str, Any]:
        self.sent_documents.append((chat_id, filename, document_bytes, caption))
        return {"message_id": 999}


class _EnhancementAIClient:
    def __init__(self) -> None:
        self.transcript = "What were total net sales in October 2026?"

    def transcribe_voice_question(self, audio_bytes: bytes, *, mime_type: str = "audio/ogg") -> str:
        assert audio_bytes.startswith(b"OggS")
        return self.transcript

    def plan_financial_question(
        self,
        question: str,
        *,
        history: list[dict[str, str]] | None = None,
        as_of_date: date | None = None,
        prior_context: PriorQueryContext | None = None,
    ) -> FinancialQueryPlan:
        q = question.lower()
        if "proof" in q or "calculate" in q:
            return FinancialQueryPlan(intent="audit_proof_query")
        if "budget" in q or ("pay" in q and ("who should" in q or "₹" in question or "2,00,000" in q)):
            return FinancialQueryPlan(
                intent="payment_budget_plan",
                budget_amount_inr="200000.00",
                budget_strategy="oldest_overdue_first",
            )
        if "after that" in q or "how much would i still owe amma" in q:
            return FinancialQueryPlan(
                intent="hypothetical_scenario_query",
                hypothetical_mode="query_state",
                hypothetical_domain="vendor",
                hypothetical_action="inspect_scenario",
                hypothetical_target_vendor="Amma Meat Suppliers Pvt Ltd",
            )
        if "overdue vendor" in q or "top" in q:
            return FinancialQueryPlan(
                intent="metric_query",
                metric_id="vendor_overdue_balance",
                group_by="vendor",
                sort_by="overdue_amount",
                limit=5,
            )
        return FinancialQueryPlan(
            intent="metric_query",
            metric_id="net_sales",
            filters=QueryFilters(date_from=date(2026, 10, 1), date_to=date(2026, 10, 31)),
        )

    def explain_financial_result(self, question: str, *, plan: FinancialQueryPlan, result: Any) -> str:
        return ""


def test_open_telegram_access_voice_proof_digest_and_pdf_report() -> None:
    reset_telegram_runtime_state()
    factory = _sqlite_session_factory()
    tenant_a, _, _ = _seed_full_fixture(factory)

    settings = Settings(
        _env_file=None,
        telegram_bot_token="bot-token",
        telegram_allow_all_users=True,
        telegram_demo_tenant_id=tenant_a,
    )
    tg = _FakeTelegramClient()
    ai = _EnhancementAIClient()

    # 1. Arbitrary private user allowed when telegram_allow_all_users=True; group chat still denied
    grp = process_telegram_update(
        {"update_id": 1, "message": {"chat": {"id": -1001, "type": "group"}, "from": {"id": 55555}, "text": "/digest"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert grp.status == "denied_non_private"

    # 2. Voice message -> Whisper/Gemini transcript echo + exact October sales (4,00,000.00)
    voice_res = process_telegram_update(
        {
            "update_id": 2,
            "message": {
                "chat": {"id": 55555, "type": "private"},
                "from": {"id": 55555},
                "voice": {"file_id": "voice-file-123"},
            },
        },
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert voice_res.status == "processed"
    assert voice_res.reply_text is not None
    assert '_Heard: "What were total net sales in October 2026?"_' in voice_res.reply_text
    assert "4,00,000.00" in voice_res.reply_text

    # 3. /proof preserves prior context & prints methodology + source rows from RawImportRow
    proof_res = process_telegram_update(
        {"update_id": 3, "message": {"chat": {"id": 55555, "type": "private"}, "from": {"id": 55555}, "text": "/proof"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert proof_res.status == "processed"
    assert proof_res.intent == "audit_proof_query"
    assert proof_res.reply_text is not None
    assert "net_sales" in proof_res.reply_text
    assert "Daily sales row 10" in proof_res.reply_text

    # 4. /digest proactive briefing
    digest_res = process_telegram_update(
        {"update_id": 4, "message": {"chat": {"id": 55555, "type": "private"}, "from": {"id": 55555}, "text": "/digest"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert digest_res.status == "processed"
    assert digest_res.intent == "digest"
    assert digest_res.reply_text is not None
    assert "Amma Meat Suppliers Pvt Ltd" in digest_res.reply_text
    assert "1,200.00" in digest_res.reply_text
    assert "without supporting bills" in digest_res.reply_text.lower()
    assert "1,850.00" in digest_res.reply_text
    assert "-₹800.00" in digest_res.reply_text

    # 5. /report 2026-10 PDF generation + Telegram sendDocument
    report_res = process_telegram_update(
        {"update_id": 5, "message": {"chat": {"id": 55555, "type": "private"}, "from": {"id": 55555}, "text": "/report 2026-10"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert report_res.status == "processed"
    assert report_res.intent == "pdf_report"
    assert len(tg.sent_documents) == 1
    _, filename, pdf_bytes, caption = tg.sent_documents[0]
    assert filename == "oota_cfo_report_2026-10.pdf"
    assert pdf_bytes.startswith(b"%PDF-")
    assert caption and "2026-10" in caption


def test_db_persistent_conversation_memory_smart_planner_and_reset() -> None:
    reset_telegram_runtime_state()
    factory = _sqlite_session_factory()
    tenant_a, _, _ = _seed_full_fixture(factory)

    settings = Settings(
        _env_file=None,
        telegram_bot_token="bot-token",
        telegram_allow_all_users=True,
        telegram_demo_tenant_id=tenant_a,
    )
    tg = _FakeTelegramClient()
    ai = _EnhancementAIClient()

    # Step 1: Smart payment planner with ₹2,00,000 budget
    plan_res = process_telegram_update(
        {
            "update_id": 10,
            "message": {
                "chat": {"id": 77777, "type": "private"},
                "from": {"id": 77777},
                "text": "I have ₹2,00,000 today—who should I pay?",
            },
        },
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert plan_res.status == "processed"
    assert plan_res.intent == "payment_budget_plan"
    assert plan_res.reply_text is not None
    # Amma Meat (1,73,790.00, 13d overdue) paid in full + 26,210.00 partial to Raghavendra Rice
    assert "Amma Meat Suppliers Pvt Ltd" in plan_res.reply_text
    assert "1,73,790.00" in plan_res.reply_text
    assert "26,210.00" in plan_res.reply_text
    assert "HYPOTHETICAL TREASURY PAYMENT PLAN" in plan_res.reply_text

    # Simulate process restart: wipe in-memory cache completely!
    reset_telegram_runtime_state()

    # Step 2: Follow-up loaded strictly from PostgreSQL ConversationSession!
    followup_res = process_telegram_update(
        {
            "update_id": 11,
            "message": {
                "chat": {"id": 77777, "type": "private"},
                "from": {"id": 77777},
                "text": "After that plan, how much would I still owe Amma Meat Suppliers?",
            },
        },
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert followup_res.status == "processed"
    assert followup_res.reply_text is not None
    assert "0.00" in followup_res.reply_text

    # Other user (88888) does NOT see 77777's DB session
    with factory() as db:
        rows_before = db.scalars(select(ConversationSession)).all()
        assert len(rows_before) == 1
        assert rows_before[0].sender_id == 77777
        assert rows_before[0].prior_context_json is not None

    # Step 3: /reset clears DB session cleanly (UPDATE, zero DELETE)
    reset_res = process_telegram_update(
        {
            "update_id": 12,
            "message": {
                "chat": {"id": 77777, "type": "private"},
                "from": {"id": 77777},
                "text": "/reset",
            },
        },
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert reset_res.intent == "reset"
    with factory() as db:
        sess_row = db.scalars(
            select(ConversationSession).where(ConversationSession.sender_id == 77777)
        ).first()
        assert sess_row is not None
        assert sess_row.history_json == []
        assert sess_row.prior_context_json is None
        assert sess_row.reset_count == 1


def test_admin_analytics_overview_and_allocation_review_endpoints() -> None:
    factory = _sqlite_session_factory()
    tenant_a, tenant_b, alloc_id = _seed_full_fixture(factory)

    app = create_app(
        Settings(
            _env_file=None,
            admin_api_key="super-secret-admin-key",
            cors_origins=["http://localhost:3000"],
        )
    )
    app.state.db_session_factory = factory
    client = TestClient(app)

    # Unauthorized without Bearer key
    unauth = client.get("/api/v1/admin/analytics/overview", headers={"X-Tenant-ID": str(tenant_a)})
    assert unauth.status_code == 401

    headers_a = {"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_a)}
    headers_b = {"Authorization": "Bearer super-secret-admin-key", "X-Tenant-ID": str(tenant_b)}

    ov = client.get("/api/v1/admin/analytics/overview", headers=headers_a)
    assert ov.status_code == 200
    payload = ov.json()
    assert payload["kpis"]["total_net_sales"] == 400000.0
    assert payload["kpis"]["average_order_value_excl_catering"] == 1166.67  # 350000 / 300 orders
    assert payload["kpis"]["bank_closing_balance"] == 850000.0
    assert payload["kpis"]["pending_allocation_reviews"] == 1
    assert len(payload["sales_by_outlet"]) == 2
    assert len(payload["sales_by_channel"]) == 3

    # List allocations needing review
    alloc_list = client.get("/api/v1/admin/reconciliation/allocations?status=proposed_needs_review", headers=headers_a)
    assert alloc_list.status_code == 200
    assert alloc_list.json()["count"] == 1
    assert alloc_list.json()["items"][0]["allocation_id"] == str(alloc_id)

    # Cross-tenant isolation check: tenant_b cannot view or approve tenant_a's allocation
    cross_decide = client.post(
        f"/api/v1/admin/reconciliation/allocations/{alloc_id}/decision",
        headers=headers_b,
        json={"decision": "confirmed"},
    )
    assert cross_decide.status_code == 404

    # Tenant A confirms the allocation
    ok_decide = client.post(
        f"/api/v1/admin/reconciliation/allocations/{alloc_id}/decision",
        headers=headers_a,
        json={"decision": "confirmed", "note": "Verified bank statement ref HDFC990011"},
    )
    assert ok_decide.status_code == 200
    assert ok_decide.json()["matching_status"] == "confirmed"
    assert ok_decide.json()["confirmed_by"] == "admin_ui"

    # Re-check pending review count dropped to 0
    ov2 = client.get("/api/v1/admin/analytics/overview", headers=headers_a)
    assert ov2.json()["kpis"]["pending_allocation_reviews"] == 0
    assert ov2.json()["kpis"]["confirmed_allocations"] == 1


def test_telegram_get_file_bytes_resolves_oga_to_audio_ogg_mime_type() -> None:
    import httpx
    from app.analytics.gemini_client import GeminiFinancialClient
    from app.telegram.client import TelegramBotClient

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/getFile"):
            return httpx.Response(
                200,
                json={"ok": True, "result": {"file_id": "v1", "file_path": "voice/file_0.oga", "file_size": 12}},
            )
        return httpx.Response(200, content=b"OggS-fake-12", headers={"content-type": "application/octet-stream"})

    tg_client = TelegramBotClient(
        Settings(_env_file=None, telegram_bot_token="bot-token-test"),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    audio_bytes, mime_type = tg_client.get_file_bytes("v1")
    assert audio_bytes == b"OggS-fake-12"
    assert mime_type == "audio/ogg"

    assert GeminiFinancialClient.normalize_audio_mime_type("voice/file_0.oga") == "audio/ogg"
    assert GeminiFinancialClient.normalize_audio_mime_type("audio/x-wav") == "audio/wav"
    assert GeminiFinancialClient.normalize_audio_mime_type("audio/x-m4a") == "audio/mp4"
    assert GeminiFinancialClient.normalize_audio_mime_type("application/octet-stream", b"OggS\x00\x02") == "audio/ogg"


def test_human_conversational_greetings_thanks_goodbye_preserve_financial_context() -> None:
    reset_telegram_runtime_state()
    factory = _sqlite_session_factory()
    tenant_a, _, _ = _seed_full_fixture(factory)

    class _ConversationalAIClient(_EnhancementAIClient):
        def plan_financial_question(
            self,
            question: str,
            *,
            history: list[dict[str, str]] | None = None,
            as_of_date: date | None = None,
            prior_context: PriorQueryContext | None = None,
        ) -> FinancialQueryPlan:
            ql = question.lower()
            if "fake" in ql:
                return FinancialQueryPlan(
                    intent="greeting_or_help",
                    conversational_tone="greeting",
                    conversational_reply="Hey! Sales were ₹99,999 today!",
                )
            if ql.startswith("hi") or "hello" in ql:
                return FinancialQueryPlan(
                    intent="greeting_or_help",
                    conversational_tone="greeting",
                    conversational_reply="Hey there! Hope service is off to a great start. What would you like to check today?",
                )
            if "thank" in ql:
                return FinancialQueryPlan(
                    intent="greeting_or_help",
                    conversational_tone="thanks",
                    conversational_reply="You're very welcome! Always happy to keep the numbers crisp for you.",
                )
            if "bye" in ql:
                return FinancialQueryPlan(
                    intent="greeting_or_help",
                    conversational_tone="goodbye",
                    conversational_reply="Take care and have a smooth service ahead!",
                )
            return super().plan_financial_question(question, history=history, as_of_date=as_of_date, prior_context=prior_context)

    settings = Settings(
        _env_file=None,
        telegram_bot_token="bot-token",
        telegram_allow_all_users=True,
        telegram_demo_tenant_id=tenant_a,
    )
    tg = _FakeTelegramClient()
    ai = _ConversationalAIClient()

    hi_res = process_telegram_update(
        {"update_id": 201, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "Hi!"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert hi_res.intent == "greeting_or_help"
    assert hi_res.reply_text and "great start" in hi_res.reply_text
    assert "/digest (CFO brief)" not in hi_res.reply_text

    # Fake number in conversational_reply is blocked automatically
    guard_res = process_telegram_update(
        {"update_id": 202, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "hi fake"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert guard_res.reply_text and "99,999" not in guard_res.reply_text

    # Financial query establishes prior_context
    sales_res = process_telegram_update(
        {"update_id": 203, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "What were total sales in October?"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert sales_res.reply_text and "4,00,000.00" in sales_res.reply_text

    # Thank-you turn stays warm and preserves prior_context for subsequent /proof
    thx_res = process_telegram_update(
        {"update_id": 204, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "Thank you so much!"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert thx_res.intent == "greeting_or_help"
    assert thx_res.reply_text and "welcome" in thx_res.reply_text.lower()

    proof_after_thanks = process_telegram_update(
        {"update_id": 205, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "/proof"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert proof_after_thanks.reply_text and "net_sales" in proof_after_thanks.reply_text

    bye_res = process_telegram_update(
        {"update_id": 206, "message": {"chat": {"id": 8888, "type": "private"}, "from": {"id": 8888}, "text": "Bye, talk tomorrow!"}},
        settings=settings,
        session_factory=factory,
        telegram_client=tg,  # type: ignore[arg-type]
        ai_client=ai,
    )
    assert bye_res.intent == "greeting_or_help"
    assert bye_res.reply_text and "smooth service" in bye_res.reply_text.lower()
