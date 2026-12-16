"""Aggregator settlement statements model."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import MoneyType, RateType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin, ZERO_MONEY

if TYPE_CHECKING:
    from app.models.banking import BankTransaction
    from app.models.masters import Outlet


class AggregatorSettlement(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Weekly Swiggy and Zomato settlement statements linked to outlets and bank receipts."""

    __tablename__ = "aggregator_settlements"
    __table_args__ = (
        CheckConstraint("period_to >= period_from", name="valid_settlement_period"),
        CheckConstraint("orders_count >= 0", name="settlement_orders_non_negative"),
        CheckConstraint(
            "net_order_value >= 0 AND commission >= 0 AND gst_on_commission >= 0 AND penalties >= 0 AND ads_promotions >= 0 AND tds_194o >= 0",
            name="settlement_components_non_negative",
        ),
        UniqueConstraint("tenant_id", "settlement_id", name="uq_aggregator_settlements_settlement_id"),
        ForeignKeyConstraint(
            ["tenant_id", "outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_agg_settlements_tenant_outlet",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_agg_settlements_tenant_raw_row",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "bank_transaction_id"],
            ["bank_transactions.tenant_id", "bank_transactions.id"],
            ondelete="RESTRICT",
            name="fk_agg_settlements_tenant_bank_txn",
        ),
        Index("ix_aggregator_settlements_tenant_outlet_period", "tenant_id", "outlet_id", "period_from", "period_to"),
        Index("ix_aggregator_settlements_tenant_payout_date", "tenant_id", "aggregator", "payout_date"),
        Index("ix_aggregator_settlements_tenant_utr", "tenant_id", "utr"),
    )

    outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    bank_transaction_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    settlement_id: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregator: Mapped[str] = mapped_column(String(32), nullable=False)
    restaurant_id: Mapped[str] = mapped_column(String(32), nullable=False)
    period_from: Mapped[date] = mapped_column(Date, nullable=False)
    period_to: Mapped[date] = mapped_column(Date, nullable=False)
    orders_count: Mapped[int] = mapped_column(Integer, nullable=False)
    net_order_value: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    commission_rate: Mapped[Decimal | None] = mapped_column(RateType, nullable=True)
    commission: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gst_on_commission: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    penalties: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    ads_promotions: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    tds_194o: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    payout_expected: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    payout_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_received: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    utr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    difference: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    outlet: Mapped[Outlet] = relationship(
        back_populates="aggregator_settlements",
        overlaps="bank_transaction,cost_centers,daily_sales,catering_invoices,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    bank_transaction: Mapped[BankTransaction | None] = relationship(
        back_populates="aggregator_settlements",
        overlaps="outlet,aggregator_settlements",
    )
