"""Master entity models: outlets, cost_centers, vendors, financial_accounts."""

from __future__ import annotations

import uuid
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import JSONBType, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.aggregator import AggregatorSettlement
    from app.models.banking import BankTransaction, FinancialAccountBalanceSnapshot
    from app.models.cash import CashUpiVariance, PettyCashTransaction
    from app.models.sales import CateringInvoice, DailySale
    from app.models.vendor_finance import PurchaseInvoice


class Outlet(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Commercial restaurant outlets (BLR01-BLR08) and the Central Kitchen (CK)."""

    __tablename__ = "outlets"
    __table_args__ = (
        CheckConstraint("seats IS NULL OR seats >= 0", name="seats_non_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_outlets_tenant_id_id"),
        UniqueConstraint("tenant_id", "outlet_code", name="uq_outlets_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_outlets_tenant_raw_row",
        ),
        Index(
            "uq_outlets_tenant_swiggy_id",
            "tenant_id",
            "swiggy_restaurant_id",
            unique=True,
            postgresql_where=text("swiggy_restaurant_id IS NOT NULL"),
            sqlite_where=text("swiggy_restaurant_id IS NOT NULL"),
        ),
        Index(
            "uq_outlets_tenant_zomato_id",
            "tenant_id",
            "zomato_restaurant_id",
            unique=True,
            postgresql_where=text("zomato_restaurant_id IS NOT NULL"),
            sqlite_where=text("zomato_restaurant_id IS NOT NULL"),
        ),
        Index(
            "uq_outlets_tenant_upi_mid",
            "tenant_id",
            "upi_mid",
            unique=True,
            postgresql_where=text("upi_mid IS NOT NULL"),
            sqlite_where=text("upi_mid IS NOT NULL"),
        ),
        Index(
            "uq_outlets_tenant_card_mid",
            "tenant_id",
            "card_mid",
            unique=True,
            postgresql_where=text("card_mid IS NOT NULL"),
            sqlite_where=text("card_mid IS NOT NULL"),
        ),
        Index("ix_outlets_tenant_name", "tenant_id", "outlet_name"),
    )

    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    outlet_code: Mapped[str] = mapped_column(String(16), nullable=False)
    outlet_name: Mapped[str] = mapped_column(String(100), nullable=False)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    outlet_format: Mapped[str] = mapped_column(String(64), nullable=False)
    is_central_kitchen: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    swiggy_restaurant_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    zomato_restaurant_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    upi_mid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    card_mid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outlet_manager: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cashiers_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    cashier_names: Mapped[list[str] | None] = mapped_column(JSONBType, nullable=True)
    pos_system: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    cost_centers: Mapped[list[CostCenter]] = relationship(
        back_populates="parent_outlet",
        overlaps="daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    daily_sales: Mapped[list[DailySale]] = relationship(
        back_populates="outlet",
        overlaps="cost_centers,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    catering_invoices: Mapped[list[CateringInvoice]] = relationship(
        back_populates="outlet",
        overlaps="cost_centers,daily_sales,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    aggregator_settlements: Mapped[list[AggregatorSettlement]] = relationship(
        back_populates="outlet",
        overlaps="aggregator_settlements,bank_transaction,cost_centers,daily_sales,catering_invoices,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    petty_cash_transactions: Mapped[list[PettyCashTransaction]] = relationship(
        back_populates="outlet",
        overlaps="cost_centers,daily_sales,catering_invoices,aggregator_settlements,cash_upi_variances,bank_transactions",
    )
    cash_upi_variances: Mapped[list[CashUpiVariance]] = relationship(
        back_populates="outlet",
        overlaps="cost_centers,daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,bank_transactions",
    )
    bank_transactions: Mapped[list[BankTransaction]] = relationship(
        back_populates="outlet",
        overlaps="bank_transactions,financial_account,cost_centers,daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances",
    )


class CostCenter(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Operational cost centers, linking Staff Canteen (CK) and CK units under parent outlets."""

    __tablename__ = "cost_centers"
    __table_args__ = (
        CheckConstraint(
            "cost_center_type IN ('commercial_outlet', 'central_kitchen', 'staff_canteen')",
            name="valid_cost_center_type",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_cost_centers_tenant_id_id"),
        UniqueConstraint("tenant_id", "cost_center_code", name="uq_cost_centers_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "parent_outlet_id"],
            ["outlets.tenant_id", "outlets.id"],
            ondelete="RESTRICT",
            name="fk_cost_centers_tenant_parent_outlet",
        ),
        Index("ix_cost_centers_parent_outlet", "tenant_id", "parent_outlet_id"),
    )

    parent_outlet_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    cost_center_code: Mapped[str] = mapped_column(String(32), nullable=False)
    cost_center_name: Mapped[str] = mapped_column(String(150), nullable=False)
    cost_center_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_aliases: Mapped[list[str] | None] = mapped_column(JSONBType, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    parent_outlet: Mapped[Outlet] = relationship(
        back_populates="cost_centers",
        overlaps="daily_sales,catering_invoices,aggregator_settlements,petty_cash_transactions,cash_upi_variances,bank_transactions",
    )
    purchase_invoices: Mapped[list[PurchaseInvoice]] = relationship(
        back_populates="cost_center",
        overlaps="purchase_invoices,vendor",
    )


class Vendor(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Canonical vendor master keyed by vendor_id (never vendor name)."""

    __tablename__ = "vendors"
    __table_args__ = (
        CheckConstraint("credit_days >= 0", name="credit_days_non_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_vendors_tenant_id_id"),
        UniqueConstraint("tenant_id", "vendor_id", name="uq_vendors_tenant_vendor_id"),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_vendors_tenant_raw_row",
        ),
        Index("ix_vendors_tenant_status", "tenant_id", "status"),
        Index("ix_vendors_tenant_category", "tenant_id", "category"),
    )

    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    vendor_id: Mapped[str] = mapped_column(String(32), nullable=False)
    vendor_name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    area: Mapped[str | None] = mapped_column(String(100), nullable=True)
    credit_days: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    contact_person: Mapped[str | None] = mapped_column(String(100), nullable=True)
    phone_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    account_no_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    onboarded_on: Mapped[date | None] = mapped_column(Date, nullable=True)

    purchase_invoices: Mapped[list[PurchaseInvoice]] = relationship(
        back_populates="vendor",
        overlaps="cost_center,purchase_invoices",
    )


class FinancialAccount(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Bank current accounts, payment gateways, card acquirers, and outlet cash-in-hand rails."""

    __tablename__ = "financial_accounts"
    __table_args__ = (
        CheckConstraint(
            "account_type IN ('bank_current', 'payment_gateway', 'card_acquirer', 'cash_in_hand')",
            name="valid_financial_account_type",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_financial_accounts_tenant_id_id"),
        UniqueConstraint("tenant_id", "account_code", name="uq_financial_accounts_tenant_code"),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_financial_accounts_tenant_raw_row",
        ),
        Index("ix_financial_accounts_tenant_type", "tenant_id", "account_type"),
    )

    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    account_code: Mapped[str] = mapped_column(String(64), nullable=False)
    account_name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(String(32), nullable=False)
    institution_name: Mapped[str] = mapped_column(String(150), nullable=False)
    branch_or_scope: Mapped[str | None] = mapped_column(String(150), nullable=True)
    account_number_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ifsc_masked: Mapped[str | None] = mapped_column(String(16), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR", server_default="INR")
    used_for: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    bank_transactions: Mapped[list[BankTransaction]] = relationship(
        back_populates="financial_account",
        overlaps="balance_snapshots,bank_transactions,outlet",
    )
    balance_snapshots: Mapped[list[FinancialAccountBalanceSnapshot]] = relationship(
        back_populates="financial_account",
        overlaps="bank_transactions",
    )
