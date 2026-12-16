"""Banking models: bank_transactions and financial_account_balance_snapshots."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import MoneyType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.aggregator import AggregatorSettlement
    from app.models.masters import FinancialAccount, Outlet
    from app.models.vendor_finance import VendorPaymentAllocation


class BankTransaction(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Bank statement debit/credit movements (opening balances live in balance snapshots)."""

    __tablename__ = "bank_transactions"
    __table_args__ = (
        CheckConstraint(
            "(withdrawal_dr IS NULL OR withdrawal_dr >= 0) AND (deposit_cr IS NULL OR deposit_cr >= 0)",
            name="bank_amounts_non_negative",
        ),
        CheckConstraint(
            "NOT (withdrawal_dr IS NOT NULL AND deposit_cr IS NOT NULL)",
            name="bank_single_sided_entry",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_bank_transactions_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "financial_account_id"],
            ["financial_accounts.tenant_id", "financial_accounts.id"],
            ondelete="RESTRICT",
            name="fk_bank_txns_tenant_fin_account",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_bank_txns_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_bank_txns_tenant_raw_row",
        ),
        Index(
            "uq_bank_transactions_account_ref_no",
            "tenant_id",
            "financial_account_id",
            "ref_no",
            unique=True,
            postgresql_where=text("ref_no IS NOT NULL"),
            sqlite_where=text("ref_no IS NOT NULL"),
        ),
        Index("ix_bank_transactions_tenant_account_date", "tenant_id", "financial_account_id", "txn_date"),
        Index("ix_bank_transactions_tenant_category", "tenant_id", "txn_category", "txn_date"),
        Index("ix_bank_transactions_tenant_utr", "tenant_id", "extracted_utr"),
    )

    financial_account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    outlet_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date] = mapped_column(Date, nullable=False)
    narration: Mapped[str] = mapped_column(Text, nullable=False)
    ref_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    withdrawal_dr: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    deposit_cr: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    balance: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    txn_category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extracted_utr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    extracted_mid: Mapped[str | None] = mapped_column(String(32), nullable=True)

    financial_account: Mapped[FinancialAccount] = relationship(
        back_populates="bank_transactions",
        overlaps="outlet,balance_snapshots",
    )
    outlet: Mapped[Outlet | None] = relationship(
        back_populates="bank_transactions",
        overlaps="financial_account,cost_centers,daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances",
    )
    aggregator_settlements: Mapped[list[AggregatorSettlement]] = relationship(
        back_populates="bank_transaction",
        overlaps="outlet,financial_account",
    )
    vendor_payment_allocations: Mapped[list[VendorPaymentAllocation]] = relationship(
        back_populates="bank_transaction",
        overlaps="purchase_invoice",
    )


class FinancialAccountBalanceSnapshot(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Stores opening and closing balance snapshots without creating fake deposit rows."""

    __tablename__ = "financial_account_balance_snapshots"
    __table_args__ = (
        CheckConstraint(
            "snapshot_kind IN ('opening_balance', 'closing_balance', 'daily_eod')",
            name="valid_kind",
        ),
        UniqueConstraint(
            "tenant_id",
            "financial_account_id",
            "snapshot_kind",
            "balance_date",
            name="uq_account_balance_snapshot_key",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "financial_account_id"],
            ["financial_accounts.tenant_id", "financial_accounts.id"],
            ondelete="RESTRICT",
            name="fk_acct_bal_snapshots_tenant_account",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_acct_bal_snapshots_tenant_raw_row",
        ),
        Index("ix_account_balance_snapshots_account_date", "tenant_id", "financial_account_id", "balance_date"),
    )

    financial_account_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    snapshot_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    balance_date: Mapped[date] = mapped_column(Date, nullable=False)
    balance_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    source_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    financial_account: Mapped[FinancialAccount] = relationship(
        back_populates="balance_snapshots",
        overlaps="bank_transactions",
    )
