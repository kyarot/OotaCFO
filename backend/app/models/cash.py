"""Cash operations models: petty_cash_transactions and cash_upi_variances."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKeyConstraint, Index, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import MoneyType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.masters import Outlet


class PettyCashTransaction(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Outlet counter petty-cash purchases; idempotent via raw_import_row_id."""

    __tablename__ = "petty_cash_transactions"
    __table_args__ = (
        CheckConstraint("amount > 0", name="petty_cash_amount_positive"),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_petty_cash_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_petty_cash_tenant_raw_row",
        ),
        Index("ix_petty_cash_tenant_outlet_date", "tenant_id", "outlet_id", "txn_date"),
        # Non-unique fingerprint for duplicate review without blocking legitimate repeat purchases
        Index("ix_petty_cash_duplicate_fingerprint", "tenant_id", "duplicate_fingerprint"),
    )

    outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    txn_date: Mapped[date] = mapped_column(Date, nullable=False)
    outlet_raw: Mapped[str] = mapped_column(String(100), nullable=False)
    item: Mapped[str] = mapped_column(String(150), nullable=False)
    paid_to: Mapped[str | None] = mapped_column(String(150), nullable=True)
    amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    bill_available: Mapped[bool] = mapped_column(Boolean, nullable=False)
    paid_by_cashier: Mapped[str] = mapped_column(String(100), nullable=False)
    duplicate_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)

    outlet: Mapped[Outlet] = relationship(
        back_populates="petty_cash_transactions",
        overlaps="cost_centers,daily_sales,catering_invoices,aggregator_settlements,cash_upi_variances,bank_transactions",
    )


class CashUpiVariance(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Daily POS vs physical cash and UPI payment app closing variances."""

    __tablename__ = "cash_upi_variances"
    __table_args__ = (
        CheckConstraint(
            "cash_per_pos >= 0 AND upi_per_pos >= 0 AND cash_counted >= 0 AND upi_per_app_report >= 0",
            name="variance_base_amounts_non_negative",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_cash_upi_variances_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_cash_upi_variances_tenant_raw_row",
        ),
        Index("ix_cash_upi_variances_tenant_outlet_date", "tenant_id", "outlet_id", "business_date"),
        Index("ix_cash_upi_variances_candidate_key", "tenant_id", "business_date", "outlet_id", "cashier"),
    )

    outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    outlet_raw: Mapped[str] = mapped_column(String(100), nullable=False)
    cashier: Mapped[str] = mapped_column(String(100), nullable=False)
    cash_per_pos: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    upi_per_pos: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    cash_counted: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    upi_per_app_report: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    cash_difference: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    upi_difference: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    net_difference: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    cashier_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    outlet: Mapped[Outlet] = relationship(
        back_populates="cash_upi_variances",
        overlaps="cost_centers,daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,bank_transactions",
    )
