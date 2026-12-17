"""Tests for Phase 2B SQLAlchemy 2.x models, invariants, Hypothesis properties, and Alembic SQL."""

from __future__ import annotations

import io
import uuid
from datetime import date
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from hypothesis import HealthCheck, given, settings as h_settings, strategies as st
from sqlalchemy import Float, Numeric, String, create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, configure_mappers
from sqlalchemy.schema import CreateTable

import app.models  # noqa: F401
from app.database.base import Base
from app.models import (
    AggregatorSettlement,
    BankTransaction,
    CashUpiVariance,
    CateringInvoice,
    CostCenter,
    DailySale,
    FinancialAccount,
    FinancialAccountBalanceSnapshot,
    ImportBatch,
    ImportErrorRecord,
    ImportFile,
    Outlet,
    PettyCashTransaction,
    PurchaseInvoice,
    RawImportRow,
    ReconciliationMatch,
    ReconciliationRun,
    SourceSnapshot,
    Tenant,
    Vendor,
    VendorPaymentAllocation,
)

EXPECTED_TABLES = {
    "tenants",
    "import_batches",
    "import_files",
    "raw_import_rows",
    "import_errors",
    "source_snapshots",
    "outlets",
    "cost_centers",
    "vendors",
    "financial_accounts",
    "daily_sales",
    "catering_invoices",
    "aggregator_settlements",
    "purchase_invoices",
    "vendor_payment_allocations",
    "petty_cash_transactions",
    "cash_upi_variances",
    "bank_transactions",
    "financial_account_balance_snapshots",
    "reconciliation_runs",
    "reconciliation_matches",
    "conversation_sessions",
}


def _sqlite_session() -> Session:
    """Create an isolated in-memory SQLite DB with FK checks enabled for ORM invariant tests.

    Note: SQLite tests verify ORM relationships, Decimal persistence, check constraints,
    and basic uniqueness; PostgreSQL-specific JSONB/UUID/partial-WHERE/RLS semantics are
    verified via compiled PostgreSQL DDL and Alembic offline SQL generation.
    """
    engine = create_engine("sqlite:///:memory:")

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_conn, _record) -> None:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    return Session(engine)


def test_all_expected_tables_and_mappers_initialized() -> None:
    configure_mappers()
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES


def test_every_tenant_owned_table_has_non_nullable_tenant_fk() -> None:
    for table_name, table in Base.metadata.tables.items():
        if table_name == "tenants":
            continue
        assert "tenant_id" in table.c, f"{table_name} missing tenant_id"
        col = table.c.tenant_id
        assert not col.nullable, f"{table_name}.tenant_id must be NOT NULL"
        fk_targets = {f"{fk.column.table.name}.{fk.column.name}" for fk in col.foreign_keys}
        assert "tenants.id" in fk_targets, f"{table_name}.tenant_id must FK tenants.id"


def test_no_float_columns_and_identifiers_are_strings() -> None:
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            assert not isinstance(col.type, Float), f"Float column forbidden: {table_name}.{col.name}"

    string_id_columns = [
        (Outlet, "outlet_code"),
        (Outlet, "swiggy_restaurant_id"),
        (Outlet, "zomato_restaurant_id"),
        (Outlet, "upi_mid"),
        (Outlet, "card_mid"),
        (Vendor, "vendor_id"),
        (Vendor, "gstin"),
        (PurchaseInvoice, "vendor_invoice_no"),
        (PurchaseInvoice, "raw_vendor_gstin"),
        (CateringInvoice, "invoice_no"),
        (AggregatorSettlement, "settlement_id"),
        (AggregatorSettlement, "restaurant_id"),
        (AggregatorSettlement, "utr"),
        (BankTransaction, "ref_no"),
    ]
    for model, attr in string_id_columns:
        col = getattr(model.__table__.c, attr)
        assert isinstance(col.type, String), f"{model.__tablename__}.{attr} must be String"

    # Verify Decimal Numeric precision
    assert isinstance(DailySale.__table__.c.net_sales.type, Numeric)
    assert DailySale.__table__.c.net_sales.type.precision == 14
    assert DailySale.__table__.c.net_sales.type.scale == 2
    assert DailySale.__table__.c.net_sales.type.asdecimal is True
    assert DailySale.__table__.c.gst_rate.type.precision == 5
    assert DailySale.__table__.c.gst_rate.type.scale == 4


def test_unverified_unique_constraints_are_not_imposed_on_purchases_or_petty_cash() -> None:
    pur_uqs = {c.name for c in PurchaseInvoice.__table__.constraints if c.__class__.__name__ == "UniqueConstraint"}
    assert "uq_purchase_invoices_candidate_identity" not in pur_uqs
    assert any(idx.name == "ix_purchase_invoices_candidate_identity" and not idx.unique for idx in PurchaseInvoice.__table__.indexes)

    petty_uqs = {c.name for c in PettyCashTransaction.__table__.constraints if c.__class__.__name__ == "UniqueConstraint"}
    # Only raw_import_row_id uniqueness exists; repeat purchases with same fingerprint are allowed
    assert any(idx.name == "ix_petty_cash_duplicate_fingerprint" and not idx.unique for idx in PettyCashTransaction.__table__.indexes)
    assert len(petty_uqs) == 1  # raw_import_row_id


def test_cost_center_parent_child_and_staff_canteen_linkage() -> None:
    with _sqlite_session() as db:
        tenant = Tenant(code="namma-oota", name="Namma Oota Kitchens Pvt Ltd")
        db.add(tenant)
        db.flush()

        ck = Outlet(
            tenant_id=tenant.id,
            outlet_code="CK",
            outlet_name="Central Kitchen",
            outlet_format="Central kitchen + staff canteen",
            is_central_kitchen=True,
            seats=None,
        )
        db.add(ck)
        db.flush()

        staff_canteen = CostCenter(
            tenant_id=tenant.id,
            parent_outlet_id=ck.id,
            cost_center_code="CK-STAFF-CANTEEN",
            cost_center_name="Staff Canteen (CK)",
            cost_center_type="staff_canteen",
            source_aliases=["Staff Canteen (CK)"],
        )
        db.add(staff_canteen)
        db.commit()

        db.refresh(ck)
        assert len(ck.cost_centers) == 1
        assert ck.cost_centers[0].cost_center_type == "staff_canteen"
        assert ck.cost_centers[0].parent_outlet.outlet_code == "CK"

        bad_cc = CostCenter(
            tenant_id=tenant.id,
            parent_outlet_id=ck.id,
            cost_center_code="BAD",
            cost_center_name="Invalid",
            cost_center_type="tenth_outlet",
        )
        db.add(bad_cc)
        with pytest.raises(IntegrityError):
            db.commit()


def test_financial_accounts_and_opening_balance_snapshot_separation() -> None:
    with _sqlite_session() as db:
        tenant = Tenant(code="t1", name="Tenant One")
        db.add(tenant)
        db.flush()

        main_bank = FinancialAccount(
            tenant_id=tenant.id,
            account_code="HDFC-4521",
            account_name="Main operating account",
            account_type="bank_current",
            institution_name="HDFC Bank",
            account_number_masked="XXXXXXXX4521",
            ifsc_masked="HDFC0XXXXXX",
        )
        upi_rail = FinancialAccount(
            tenant_id=tenant.id,
            account_code="PAYTM-UPI",
            account_name="UPI / QR collections",
            account_type="payment_gateway",
            institution_name="via Paytm for Business",
        )
        db.add_all([main_bank, upi_rail])
        db.flush()

        opening = FinancialAccountBalanceSnapshot(
            tenant_id=tenant.id,
            financial_account_id=main_bank.id,
            snapshot_kind="opening_balance",
            balance_date=date(2026, 9, 1),
            balance_amount=Decimal("4500000.00"),
            source_label="Bank accounts!H2",
        )
        db.add(opening)
        db.commit()

        assert opening.balance_amount == Decimal("4500000.00")
        assert db.query(BankTransaction).count() == 0  # Opening balance is NOT a deposit txn

        bad_acct = FinancialAccount(
            tenant_id=tenant.id,
            account_code="BAD",
            account_name="Bad",
            account_type="crypto_wallet",
            institution_name="Unknown",
        )
        db.add(bad_acct)
        with pytest.raises(IntegrityError):
            db.commit()


def test_source_lineage_and_vendor_payment_bridge_relationships() -> None:
    with _sqlite_session() as db:
        tenant = Tenant(code="t1", name="Tenant One")
        db.add(tenant)
        db.flush()

        batch = ImportBatch(tenant_id=tenant.id, dataset_type="Auto-detect", mode="workbook")
        db.add(batch)
        db.flush()

        file_rec = ImportFile(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            original_filename="pack.xlsx",
            file_extension="xlsx",
            file_size_bytes=606495,
            file_sha256="a" * 64,
        )
        db.add(file_rec)
        db.flush()

        raw_inv1 = RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Purchase invoices",
            source_row_number=73,
            raw_payload={"Vendor invoice no": "INV-2964"},
            validation_status="accepted",
        )
        raw_inv2 = RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Purchase invoices",
            source_row_number=92,
            raw_payload={"Vendor invoice no": "VP/26-27/743"},
            validation_status="accepted",
        )
        raw_bank = RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Bank statement",
            source_row_number=1362,
            raw_payload={"Ref no": "R26103002467"},
            validation_status="accepted",
        )
        db.add_all([raw_inv1, raw_inv2, raw_bank])
        db.flush()

        outlet = Outlet(
            tenant_id=tenant.id,
            outlet_code="BLR01",
            outlet_name="Koramangala",
            outlet_format="Casual dining",
        )
        vendor = Vendor(
            tenant_id=tenant.id,
            vendor_id="V024",
            vendor_name="Vinayaka Provision Stores Agencies",
            category="Groceries & Staples",
            status="Active",
            credit_days=7,
        )
        acct = FinancialAccount(
            tenant_id=tenant.id,
            account_code="HDFC-4521",
            account_name="Main operating account",
            account_type="bank_current",
            institution_name="HDFC Bank",
        )
        db.add_all([outlet, vendor, acct])
        db.flush()

        cc = CostCenter(
            tenant_id=tenant.id,
            parent_outlet_id=outlet.id,
            cost_center_code="BLR01",
            cost_center_name="Koramangala",
            cost_center_type="commercial_outlet",
        )
        db.add(cc)
        db.flush()

        inv1 = PurchaseInvoice(
            tenant_id=tenant.id,
            vendor_id=vendor.id,
            cost_center_id=cc.id,
            raw_import_row_id=raw_inv1.id,
            vendor_invoice_no="INV-2964",
            normalized_vendor_invoice_no="INV-2964",
            raw_invoice_date="2026-10-15",
            invoice_date=date(2026, 10, 15),
            date_parsing_rule="excel_datetime",
            date_validation_status="valid_with_credit_days_match",
            vendor_name_as_on_bill="VINAYAKA PROVISION STORES AGENCIES",
            raw_vendor_gstin=None,
            master_reference_gstin="29JSUDB7442H1Z8",
            gstin_resolution_status="master_reference_only",
            bill_to_raw="Koramangala",
            category="Groceries & Staples",
            taxable_value=Decimal("240020.00"),
            gst_rate=Decimal("0.0500"),
            cgst=Decimal("6000.50"),
            sgst=Decimal("6000.50"),
            igst=Decimal("0.00"),
            invoice_total=Decimal("252021.00"),
            due_date=date(2026, 10, 22),
            amount_paid=Decimal("252021.00"),
            balance_due=Decimal("0.00"),
            payment_status="Paid",
            source_payment_ref="R26103002467",
        )
        inv2 = PurchaseInvoice(
            tenant_id=tenant.id,
            vendor_id=vendor.id,
            cost_center_id=cc.id,
            raw_import_row_id=raw_inv2.id,
            vendor_invoice_no="VP/26-27/743",
            normalized_vendor_invoice_no="VP/26-27/743",
            raw_invoice_date="2026-10-20",
            invoice_date=date(2026, 10, 20),
            date_parsing_rule="excel_datetime",
            date_validation_status="valid_with_credit_days_match",
            vendor_name_as_on_bill="Vinayaka Provision Stores Agencies",
            raw_vendor_gstin="29JSUDB7442H1Z8",
            master_reference_gstin="29JSUDB7442H1Z8",
            gstin_resolution_status="source_provided",
            bill_to_raw="Koramangala",
            category="Groceries & Staples",
            taxable_value=Decimal("236060.00"),
            gst_rate=Decimal("0.0500"),
            cgst=Decimal("5901.50"),
            sgst=Decimal("5901.50"),
            igst=Decimal("0.00"),
            invoice_total=Decimal("247863.00"),
            due_date=date(2026, 10, 27),
            amount_paid=Decimal("247863.00"),
            balance_due=Decimal("0.00"),
            payment_status="Paid",
            source_payment_ref="R26103002467",
        )
        bank_txn = BankTransaction(
            tenant_id=tenant.id,
            financial_account_id=acct.id,
            raw_import_row_id=raw_bank.id,
            txn_date=date(2026, 10, 30),
            value_date=date(2026, 10, 30),
            narration="RTGS DR-VINAYAKA PROVISION-R26103002467",
            ref_no="R26103002467",
            withdrawal_dr=Decimal("499884.00"),
            deposit_cr=None,
            balance=Decimal("1000000.00"),
        )
        db.add_all([inv1, inv2, bank_txn])
        db.flush()

        # Single bank debit allocated across two purchase invoices
        alloc1 = VendorPaymentAllocation(
            tenant_id=tenant.id,
            bank_transaction_id=bank_txn.id,
            purchase_invoice_id=inv1.id,
            allocated_amount=Decimal("252021.00"),
            matching_method="exact_payment_ref",
            matching_status="confirmed",
            evidence={"ref_no": "R26103002467"},
        )
        alloc2 = VendorPaymentAllocation(
            tenant_id=tenant.id,
            bank_transaction_id=bank_txn.id,
            purchase_invoice_id=inv2.id,
            allocated_amount=Decimal("247863.00"),
            matching_method="exact_payment_ref",
            matching_status="confirmed",
            evidence={"ref_no": "R26103002467"},
        )
        db.add_all([alloc1, alloc2])
        db.commit()

        db.refresh(bank_txn)
        assert len(bank_txn.vendor_payment_allocations) == 2
        assert sum(a.allocated_amount for a in bank_txn.vendor_payment_allocations) == Decimal("499884.00")


@h_settings(max_examples=25, suppress_health_check=[HealthCheck.too_slow])
@given(
    gross=st.decimals(min_value=Decimal("0.00"), max_value=Decimal("9999999.99"), places=2),
    discount=st.decimals(min_value=Decimal("0.00"), max_value=Decimal("10000.00"), places=2),
    row_number=st.integers(min_value=1, max_value=50000),
)
def test_hypothesis_decimal_precision_and_idempotent_source_identity(
    gross: Decimal,
    discount: Decimal,
    row_number: int,
) -> None:
    eff_discount = min(discount, gross)
    net = gross - eff_discount
    gst = (net * Decimal("0.05")).quantize(Decimal("0.01"))
    total = net + gst

    with _sqlite_session() as db:
        tenant = Tenant(code=f"t-{uuid.uuid4().hex[:8]}", name="Prop Tenant")
        db.add(tenant)
        db.flush()

        batch = ImportBatch(tenant_id=tenant.id, dataset_type="Daily Sales", mode="csv")
        db.add(batch)
        db.flush()

        file_rec = ImportFile(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            original_filename="sales.csv",
            file_extension="csv",
            file_size_bytes=128,
            file_sha256="b" * 64,
        )
        db.add(file_rec)
        db.flush()

        raw_row = RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Daily sales",
            source_row_number=row_number,
            raw_payload={"gross": str(gross)},
            validation_status="accepted",
        )
        outlet = Outlet(
            tenant_id=tenant.id,
            outlet_code="BLR01",
            outlet_name="Koramangala",
            outlet_format="Casual dining",
        )
        db.add_all([raw_row, outlet])
        db.flush()

        sale = DailySale(
            tenant_id=tenant.id,
            outlet_id=outlet.id,
            raw_import_row_id=raw_row.id,
            sale_date=date(2026, 9, 15),
            outlet_code="BLR01",
            channel="Dine-in",
            orders_count=10,
            gross_sales=gross,
            discounts=eff_discount,
            loyalty_redeemed=Decimal("0.00"),
            net_sales=net,
            gst_rate=Decimal("0.0500"),
            gst_amount=gst,
            total_billed=total,
            cash_amount=total,
        )
        db.add(sale)
        db.commit()

        loaded = db.get(DailySale, sale.id)
        assert loaded is not None
        assert isinstance(loaded.net_sales, Decimal)
        assert loaded.net_sales == net
        assert loaded.total_billed == total

        # Re-inserting same (tenant_id, source_file_sha256, source_sheet, source_row_number) fails
        dup_raw = RawImportRow(
            tenant_id=tenant.id,
            import_batch_id=batch.id,
            import_file_id=file_rec.id,
            source_file_sha256=file_rec.file_sha256,
            source_sheet="Daily sales",
            source_row_number=row_number,
            raw_payload={"gross": str(gross)},
            validation_status="accepted",
        )
        db.add(dup_raw)
        with pytest.raises(IntegrityError):
            db.commit()


def test_postgresql_migration_sql_generation_and_identifier_limits(monkeypatch) -> None:
    from app.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/oota_cfo")
    get_settings.cache_clear()

    pg = postgresql.dialect()
    for table in Base.metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=pg))
        assert "DOUBLE PRECISION" not in ddl
        assert "FLOAT" not in ddl
        for c in table.constraints:
            if c.name:
                assert len(str(c.name)) <= 63
        for idx in table.indexes:
            assert len(idx.name) <= 63

    buf = io.StringIO()
    alembic_cfg = Config("alembic.ini")
    alembic_cfg.output_buffer = buf
    command.upgrade(alembic_cfg, "head", sql=True)
    upgrade_sql = buf.getvalue()

    for table_name in EXPECTED_TABLES:
        assert f"CREATE TABLE {table_name}" in upgrade_sql
    assert "JSONB" in upgrade_sql
    assert "NUMERIC(14, 2)" in upgrade_sql
    assert "ENABLE ROW LEVEL SECURITY" in upgrade_sql
    assert "CREATE POLICY tenant_isolation_purchase_invoices" in upgrade_sql

    down_buf = io.StringIO()
    alembic_cfg_down = Config("alembic.ini")
    alembic_cfg_down.output_buffer = down_buf
    command.downgrade(alembic_cfg_down, "0001_initial_schema:base", sql=True)
    downgrade_sql = down_buf.getvalue()
    assert "DROP TABLE tenants" in downgrade_sql
    get_settings.cache_clear()
