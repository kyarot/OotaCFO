"""Tests for Phase 2B.1 composite tenant FKs, RLS tenant context, SSL config, and role SQL."""

from __future__ import annotations

import io
import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401
from app.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.database import (
    Base,
    clear_tenant_context,
    create_db_engine,
    normalize_database_url,
    set_tenant_context,
    tenant_session,
    validate_tenant_id,
)
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CateringInvoice,
    CostCenter,
    DailySale,
    FinancialAccount,
    ImportBatch,
    ImportFile,
    Outlet,
    PurchaseInvoice,
    RawImportRow,
    Tenant,
    Vendor,
    VendorPaymentAllocation,
)


def _sqlite_session() -> tuple[Session, sessionmaker[Session]]:
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)
    return factory(), factory


def _seed_tenant_graph(db: Session, code: str) -> dict[str, object]:
    tenant = Tenant(code=code, name=f"Tenant {code}")
    db.add(tenant)
    db.flush()

    batch = ImportBatch(tenant_id=tenant.id, dataset_type="Auto-detect", mode="workbook")
    db.add(batch)
    db.flush()

    file_rec = ImportFile(
        tenant_id=tenant.id,
        import_batch_id=batch.id,
        original_filename=f"{code}.xlsx",
        file_extension="xlsx",
        file_size_bytes=100,
        file_sha256=(code[0] * 64)[:64],
    )
    db.add(file_rec)
    db.flush()

    raw_rows = [
        RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Sheet1",
            source_row_number=i,
            raw_payload={"row": i},
            validation_status="accepted",
        )
        for i in range(1, 7)
    ]
    db.add_all(raw_rows)
    db.flush()

    outlet = Outlet(
        tenant_id=tenant.id,
        outlet_code="BLR01",
        outlet_name="Koramangala",
        outlet_format="Casual dining",
    )
    vendor = Vendor(
        tenant_id=tenant.id,
        vendor_id="V001",
        vendor_name="Vendor One",
        category="Dairy",
        status="Active",
        credit_days=7,
    )
    fin_acct = FinancialAccount(
        tenant_id=tenant.id,
        account_code="HDFC-MAIN",
        account_name="Main operating account",
        account_type="bank_current",
        institution_name="HDFC Bank",
    )
    db.add_all([outlet, vendor, fin_acct])
    db.flush()

    cost_center = CostCenter(
        tenant_id=tenant.id,
        parent_outlet_id=outlet.id,
        cost_center_code="BLR01",
        cost_center_name="Koramangala",
        cost_center_type="commercial_outlet",
    )
    db.add(cost_center)
    db.flush()

    bank_txn = BankTransaction(
        tenant_id=tenant.id,
        financial_account_id=fin_acct.id,
        outlet_id=outlet.id,
        raw_import_row_id=raw_rows[0].id,
        txn_date=date(2026, 9, 10),
        value_date=date(2026, 9, 10),
        narration="NEFT DR-VENDOR ONE",
        ref_no=f"REF-{code}-1",
        withdrawal_dr=Decimal("1000.00"),
        balance=Decimal("9000.00"),
    )
    purchase = PurchaseInvoice(
        tenant_id=tenant.id,
        vendor_id=vendor.id,
        cost_center_id=cost_center.id,
        raw_import_row_id=raw_rows[1].id,
        vendor_invoice_no=f"INV-{code}-1",
        normalized_vendor_invoice_no=f"INV-{code}-1",
        raw_invoice_date="2026-09-01",
        invoice_date=date(2026, 9, 1),
        date_parsing_rule="excel_datetime",
        date_validation_status="valid",
        vendor_name_as_on_bill="Vendor One",
        gstin_resolution_status="missing",
        bill_to_raw="Koramangala",
        category="Dairy",
        taxable_value=Decimal("1000.00"),
        gst_rate=Decimal("0.0000"),
        invoice_total=Decimal("1000.00"),
        due_date=date(2026, 9, 8),
        amount_paid=Decimal("1000.00"),
        balance_due=Decimal("0.00"),
        payment_status="Paid",
    )
    db.add_all([bank_txn, purchase])
    db.flush()

    return {
        "tenant": tenant,
        "batch": batch,
        "file": file_rec,
        "raw_rows": raw_rows,
        "outlet": outlet,
        "cost_center": cost_center,
        "vendor": vendor,
        "fin_acct": fin_acct,
        "bank_txn": bank_txn,
        "purchase": purchase,
    }


def test_all_tenant_owned_parent_fks_are_composite() -> None:
    """Every FK between two tenant-owned tables must include tenant_id."""
    tenant_tables = {name for name, t in Base.metadata.tables.items() if "tenant_id" in t.c}
    for table_name in tenant_tables:
        table = Base.metadata.tables[table_name]
        for fk_constraint in table.foreign_key_constraints:
            ref_table = fk_constraint.referred_table.name
            if ref_table == "tenants":
                continue
            assert ref_table in tenant_tables
            local_cols = [el.parent.name for el in fk_constraint.elements]
            remote_cols = [el.column.name for el in fk_constraint.elements]
            assert "tenant_id" in local_cols, f"{table_name}.{fk_constraint.name} missing tenant_id"
            assert "tenant_id" in remote_cols, f"{table_name}.{fk_constraint.name} target missing tenant_id"


def test_cross_tenant_references_are_rejected_by_composite_fks() -> None:
    db, _ = _sqlite_session()
    with db:
        a = _seed_tenant_graph(db, "alpha")
        b = _seed_tenant_graph(db, "bravo")
        db.commit()

        tenant_b: Tenant = b["tenant"]  # type: ignore[assignment]
        raw_b: list[RawImportRow] = b["raw_rows"]  # type: ignore[assignment]

        # 1. PurchaseInvoice (B) -> Vendor (A) rejected
        with db.begin_nested():
            db.add(
                PurchaseInvoice(
                    tenant_id=tenant_b.id,
                    vendor_id=a["vendor"].id,  # type: ignore[attr-defined]
                    cost_center_id=b["cost_center"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    vendor_invoice_no="CROSS-1",
                    normalized_vendor_invoice_no="CROSS-1",
                    raw_invoice_date="2026-09-01",
                    invoice_date=date(2026, 9, 1),
                    date_parsing_rule="excel_datetime",
                    date_validation_status="valid",
                    vendor_name_as_on_bill="Cross Vendor",
                    gstin_resolution_status="missing",
                    bill_to_raw="Koramangala",
                    category="Dairy",
                    taxable_value=Decimal("100.00"),
                    gst_rate=Decimal("0.0000"),
                    invoice_total=Decimal("100.00"),
                    due_date=date(2026, 9, 8),
                    amount_paid=Decimal("0.00"),
                    balance_due=Decimal("100.00"),
                    payment_status="Unpaid",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 2. PurchaseInvoice (B) -> CostCenter (A) rejected
        with db.begin_nested():
            db.add(
                PurchaseInvoice(
                    tenant_id=tenant_b.id,
                    vendor_id=b["vendor"].id,  # type: ignore[attr-defined]
                    cost_center_id=a["cost_center"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    vendor_invoice_no="CROSS-2",
                    normalized_vendor_invoice_no="CROSS-2",
                    raw_invoice_date="2026-09-01",
                    invoice_date=date(2026, 9, 1),
                    date_parsing_rule="excel_datetime",
                    date_validation_status="valid",
                    vendor_name_as_on_bill="Cross CC",
                    gstin_resolution_status="missing",
                    bill_to_raw="Koramangala",
                    category="Dairy",
                    taxable_value=Decimal("100.00"),
                    gst_rate=Decimal("0.0000"),
                    invoice_total=Decimal("100.00"),
                    due_date=date(2026, 9, 8),
                    amount_paid=Decimal("0.00"),
                    balance_due=Decimal("100.00"),
                    payment_status="Unpaid",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 3. VendorPaymentAllocation (B) -> BankTransaction (A) rejected
        with db.begin_nested():
            db.add(
                VendorPaymentAllocation(
                    tenant_id=tenant_b.id,
                    bank_transaction_id=a["bank_txn"].id,  # type: ignore[attr-defined]
                    purchase_invoice_id=b["purchase"].id,  # type: ignore[attr-defined]
                    allocated_amount=Decimal("100.00"),
                    matching_method="manual_allocation",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 4. VendorPaymentAllocation (B) -> PurchaseInvoice (A) rejected
        with db.begin_nested():
            db.add(
                VendorPaymentAllocation(
                    tenant_id=tenant_b.id,
                    bank_transaction_id=b["bank_txn"].id,  # type: ignore[attr-defined]
                    purchase_invoice_id=a["purchase"].id,  # type: ignore[attr-defined]
                    allocated_amount=Decimal("100.00"),
                    matching_method="manual_allocation",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 5. DailySale (B) -> Outlet (A) rejected
        with db.begin_nested():
            db.add(
                DailySale(
                    tenant_id=tenant_b.id,
                    outlet_id=a["outlet"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    sale_date=date(2026, 9, 1),
                    outlet_code="BLR01",
                    channel="Dine-in",
                    orders_count=1,
                    gross_sales=Decimal("100.00"),
                    net_sales=Decimal("100.00"),
                    gst_amount=Decimal("5.00"),
                    total_billed=Decimal("105.00"),
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 6. CateringInvoice (B) -> Outlet (A) rejected
        with db.begin_nested():
            db.add(
                CateringInvoice(
                    tenant_id=tenant_b.id,
                    outlet_id=a["outlet"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    invoice_no="CAT-CROSS-1",
                    invoice_date=date(2026, 9, 1),
                    event_date=date(2026, 9, 1),
                    client_name="Client",
                    pax=10,
                    rate_per_plate=Decimal("100.00"),
                    gross_amount=Decimal("1000.00"),
                    net_amount=Decimal("1000.00"),
                    gst_amount=Decimal("50.00"),
                    invoice_total=Decimal("1050.00"),
                    credit_days=15,
                    due_date=date(2026, 9, 16),
                    balance_due=Decimal("1050.00"),
                    status="Not due",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 7. AggregatorSettlement (B) -> Outlet (A) & BankTransaction (A) rejected
        with db.begin_nested():
            db.add(
                AggregatorSettlement(
                    tenant_id=tenant_b.id,
                    outlet_id=a["outlet"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    bank_transaction_id=b["bank_txn"].id,  # type: ignore[attr-defined]
                    settlement_id="SWG-CROSS-1",
                    aggregator="Swiggy",
                    restaurant_id="412305",
                    period_from=date(2026, 9, 1),
                    period_to=date(2026, 9, 6),
                    orders_count=10,
                    net_order_value=Decimal("1000.00"),
                    commission=Decimal("220.00"),
                    gst_on_commission=Decimal("39.60"),
                    payout_expected=Decimal("740.40"),
                    payout_date=date(2026, 9, 9),
                    status="Reconciled",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        with db.begin_nested():
            db.add(
                AggregatorSettlement(
                    tenant_id=tenant_b.id,
                    outlet_id=b["outlet"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    bank_transaction_id=a["bank_txn"].id,  # type: ignore[attr-defined]
                    settlement_id="SWG-CROSS-2",
                    aggregator="Swiggy",
                    restaurant_id="412305",
                    period_from=date(2026, 9, 1),
                    period_to=date(2026, 9, 6),
                    orders_count=10,
                    net_order_value=Decimal("1000.00"),
                    commission=Decimal("220.00"),
                    gst_on_commission=Decimal("39.60"),
                    payout_expected=Decimal("740.40"),
                    payout_date=date(2026, 9, 9),
                    status="Reconciled",
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()

        # 8. BankTransaction (B) -> FinancialAccount (A) rejected
        with db.begin_nested():
            db.add(
                BankTransaction(
                    tenant_id=tenant_b.id,
                    financial_account_id=a["fin_acct"].id,  # type: ignore[attr-defined]
                    raw_import_row_id=raw_b[2].id,
                    txn_date=date(2026, 9, 11),
                    value_date=date(2026, 9, 11),
                    narration="CROSS BANK",
                    ref_no="CROSS-REF",
                    deposit_cr=Decimal("100.00"),
                    balance=Decimal("100.00"),
                )
            )
            with pytest.raises(IntegrityError):
                db.flush()


def test_tenant_context_validation_and_parameterized_set_config(monkeypatch) -> None:
    with pytest.raises(AuthenticationError):
        validate_tenant_id(None)
    with pytest.raises(AuthenticationError):
        validate_tenant_id("'; DROP TABLE tenants; --")

    tid = uuid.uuid4()
    assert validate_tenant_id(str(tid)) == tid

    # Spy on session.execute to verify parameterized PostgreSQL set_config behavior
    _, factory = _sqlite_session()
    executed: list[tuple[str, dict[str, object]]] = []

    with tenant_session(factory, tid) as sess:
        assert sess.info["current_tenant_id"] == tid
        orig_exec = sess.execute

        class _PgDialect:
            name = "postgresql"

        class _FakeBind:
            dialect = _PgDialect()

        monkeypatch.setattr(sess, "get_bind", lambda: _FakeBind())
        monkeypatch.setattr(
            sess,
            "execute",
            lambda stmt, params=None, **kw: executed.append((str(stmt), dict(params or {}))),
        )
        set_tenant_context(sess, tid)
        clear_tenant_context(sess)
        assert "current_tenant_id" not in sess.info
        monkeypatch.setattr(sess, "execute", orig_exec)

    assert executed[0] == (
        "SELECT set_config('app.current_tenant_id', :tenant_id, true)",
        {"tenant_id": str(tid)},
    )
    assert executed[1] == (
        "SELECT set_config('app.current_tenant_id', '', true)",
        {},
    )


def test_supabase_ssl_url_normalization_and_migration_url_separation() -> None:
    pooler_url = (
        "postgresql://oota_app_role.nysuajsyjuevwmchcvbg:pw@"
        "aws-0-eu-west-1.pooler.supabase.com:5432/postgres"
    )
    normalized = normalize_database_url(pooler_url, sslmode="require")
    assert normalized.startswith("postgresql+psycopg://")
    assert "sslmode=require" in normalized

    # Localhost should not force sslmode=require
    local_norm = normalize_database_url("postgresql://postgres:pw@localhost:5432/oota", sslmode="require")
    assert local_norm == "postgresql+psycopg://postgres:pw@localhost:5432/oota"

    settings = Settings(
        _env_file=None,
        database_url=pooler_url,
        database_migration_url=(
            "postgresql://postgres.nysuajsyjuevwmchcvbg:migpw@"
            "aws-0-eu-west-1.pooler.supabase.com:5432/postgres"
        ),
        supabase_url="https://nysuajsyjuevwmchcvbg.supabase.co",
        supabase_secret_key="sb_secret_dummy",
    )
    engine = create_db_engine(settings)
    assert engine is not None
    assert engine.url.drivername == "postgresql+psycopg"
    assert engine.url.query.get("sslmode") == "require"
    engine.dispose()


def test_runtime_role_sql_and_alembic_composite_fks(monkeypatch) -> None:
    sql_path = Path(__file__).resolve().parents[1] / "scripts" / "provision_runtime_role.sql"
    role_sql = sql_path.read_text(encoding="utf-8")

    assert "CREATE ROLE oota_app_role" in role_sql
    assert "NOBYPASSRLS" in role_sql
    assert "NOSUPERUSER" in role_sql
    assert "NOCREATEDB" in role_sql
    assert "NOCREATEROLE" in role_sql
    assert "REVOKE CREATE ON SCHEMA public FROM oota_app_role" in role_sql
    assert "REVOKE ALL ON TABLE alembic_version FROM oota_app_role" in role_sql
    assert ":'app_password'" in role_sql

    monkeypatch.setenv(
        "DATABASE_MIGRATION_URL",
        "postgresql://postgres.nysuajsyjuevwmchcvbg:migpw@aws-0-eu-west-1.pooler.supabase.com:5432/postgres",
    )
    get_settings.cache_clear()
    buf = io.StringIO()
    cfg = Config("alembic.ini")
    cfg.output_buffer = buf
    command.upgrade(cfg, "head", sql=True)
    upgrade_sql = buf.getvalue()
    get_settings.cache_clear()

    assert upgrade_sql.count("FOREIGN KEY(tenant_id,") == 36
    assert upgrade_sql.count("ENABLE ROW LEVEL SECURITY") == 20
    assert "REFERENCES vendors (tenant_id, id)" in upgrade_sql
    assert "REFERENCES cost_centers (tenant_id, id)" in upgrade_sql
    assert "REFERENCES purchase_invoices (tenant_id, id)" in upgrade_sql
    assert "REFERENCES bank_transactions (tenant_id, id)" in upgrade_sql
