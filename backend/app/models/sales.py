"""Sales models: daily_sales and catering_invoices."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import MoneyType, RateType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin, ZERO_MONEY

if TYPE_CHECKING:
    from app.models.masters import Outlet


class DailySale(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Canonical POS sales per outlet, channel, and business day."""

    __tablename__ = "daily_sales"
    __table_args__ = (
        CheckConstraint("orders_count >= 0", name="orders_count_non_negative"),
        CheckConstraint(
            "gross_sales >= 0 AND discounts >= 0 AND loyalty_redeemed >= 0",
            name="sales_components_non_negative",
        ),
        CheckConstraint(
            "net_sales >= 0 AND gst_amount >= 0 AND total_billed >= 0",
            name="sales_totals_non_negative",
        ),
        CheckConstraint(
            "cash_amount >= 0 AND upi_amount >= 0 AND card_amount >= 0 AND credit_or_aggregator_amount >= 0",
            name="tenders_non_negative",
        ),
        UniqueConstraint(
            "tenant_id",
            "sale_date",
            "outlet_code",
            "channel",
            name="uq_daily_sales_business_key",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_daily_sales_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_daily_sales_tenant_raw_row",
        ),
        Index("ix_daily_sales_tenant_outlet_date", "tenant_id", "outlet_id", "sale_date"),
        Index("ix_daily_sales_tenant_channel_date", "tenant_id", "channel", "sale_date"),
    )

    outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    sale_date: Mapped[date] = mapped_column(Date, nullable=False)
    outlet_code: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    orders_count: Mapped[int] = mapped_column(Integer, nullable=False)
    gross_sales: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    discounts: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    loyalty_redeemed: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    net_sales: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(RateType, nullable=False, default=Decimal("0.0500"))
    gst_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    total_billed: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    cash_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    upi_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    card_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    credit_or_aggregator_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    aggregator_commission: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    gst_on_commission: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    penalties: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    is_catering_channel: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    outlet: Mapped[Outlet] = relationship(
        back_populates="daily_sales",
        overlaps="cost_centers,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )


class CateringInvoice(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Invoice-level corporate/event catering billing, receivables, and receipts."""

    __tablename__ = "catering_invoices"
    __table_args__ = (
        CheckConstraint("pax >= 1", name="pax_positive"),
        CheckConstraint("credit_days >= 0", name="catering_credit_days_non_negative"),
        CheckConstraint(
            "rate_per_plate >= 0 AND gross_amount >= 0 AND discount_amount >= 0 AND net_amount >= 0 AND invoice_total >= 0",
            name="catering_amounts_non_negative",
        ),
        CheckConstraint("amount_received >= 0 AND balance_due >= 0", name="catering_receivables_non_negative"),
        UniqueConstraint("tenant_id", "invoice_no", name="uq_catering_invoices_invoice_no"),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_catering_invoices_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_catering_invoices_tenant_raw_row",
        ),
        Index("ix_catering_invoices_tenant_event_date", "tenant_id", "event_date"),
        Index("ix_catering_invoices_tenant_status_due", "tenant_id", "status", "due_date"),
    )

    outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_date: Mapped[date] = mapped_column(Date, nullable=False)
    event_date: Mapped[date] = mapped_column(Date, nullable=False)
    client_name: Mapped[str] = mapped_column(String(200), nullable=False)
    pax: Mapped[int] = mapped_column(Integer, nullable=False)
    rate_per_plate: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gross_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    net_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(RateType, nullable=False, default=Decimal("0.0500"))
    gst_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    invoice_total: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    credit_days: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_received: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    received_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    balance_due: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)

    outlet: Mapped[Outlet] = relationship(
        back_populates="catering_invoices",
        overlaps="cost_centers,daily_sales,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
