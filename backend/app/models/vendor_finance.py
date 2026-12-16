"""Vendor finance models: purchase_invoices and vendor_payment_allocations."""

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
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import (
    JSONBType,
    JSONDict,
    MoneyType,
    RateType,
    TenantOwnedMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
    ZERO_MONEY,
)

if TYPE_CHECKING:
    from app.models.banking import BankTransaction
    from app.models.masters import CostCenter, Vendor


class PurchaseInvoice(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Vendor purchase bills linked exclusively to canonical Vendor ID and Cost Center."""

    __tablename__ = "purchase_invoices"
    __table_args__ = (
        CheckConstraint(
            "gstin_resolution_status IN ('source_provided', 'master_reference_only', 'missing', 'conflict')",
            name="valid_gstin_resolution_status",
        ),
        CheckConstraint(
            "date_validation_status IN ('valid', 'valid_with_credit_days_match', 'quarantined_mismatch', 'invalid')",
            name="valid_date_validation_status",
        ),
        CheckConstraint(
            "taxable_value >= 0 AND cgst >= 0 AND sgst >= 0 AND igst >= 0 AND invoice_total >= 0",
            name="purchase_amounts_non_negative",
        ),
        CheckConstraint("amount_paid >= 0 AND balance_due >= 0", name="purchase_balances_non_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_purchase_invoices_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "vendor_id"],
            ["vendors.tenant_id", "vendors.id"],
            ondelete="RESTRICT",
            name="fk_purchase_invoices_tenant_vendor",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "cost_center_id"],
            ["cost_centers.tenant_id", "cost_centers.id"],
            ondelete="RESTRICT",
            name="fk_purchase_invoices_tenant_cost_center",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="RESTRICT",
            name="fk_purchase_invoices_tenant_raw_row",
        ),
        # Candidate business identity (non-unique index per CTO Decision E)
        Index(
            "ix_purchase_invoices_candidate_identity",
            "tenant_id",
            "vendor_id",
            "normalized_vendor_invoice_no",
            "invoice_date",
        ),
        Index("ix_purchase_invoices_tenant_due_status", "tenant_id", "payment_status", "due_date"),
        Index("ix_purchase_invoices_tenant_cost_center", "tenant_id", "cost_center_id"),
    )

    vendor_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    cost_center_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, unique=True)
    vendor_invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_vendor_invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)

    # CTO Decision D: Preserve raw date, normalized date, parsing rule, and validation status
    raw_invoice_date: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    date_parsing_rule: Mapped[str] = mapped_column(String(64), nullable=False)
    date_validation_status: Mapped[str] = mapped_column(String(32), nullable=False)

    # Raw bill vendor name preserved for auditability (never used for joins)
    vendor_name_as_on_bill: Mapped[str] = mapped_column(String(200), nullable=False)

    # CTO Decision C: Never silently backfill raw_vendor_gstin
    raw_vendor_gstin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    master_reference_gstin: Mapped[str | None] = mapped_column(String(15), nullable=True)
    gstin_resolution_status: Mapped[str] = mapped_column(String(32), nullable=False)

    bill_to_raw: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    taxable_value: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    gst_rate: Mapped[Decimal] = mapped_column(RateType, nullable=False)
    cgst: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    sgst: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    igst: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    invoice_total: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount_paid: Mapped[Decimal] = mapped_column(MoneyType, nullable=False, default=ZERO_MONEY)
    balance_due: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    payment_status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_payment_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)

    vendor: Mapped[Vendor] = relationship(
        back_populates="purchase_invoices",
        overlaps="cost_center",
    )
    cost_center: Mapped[CostCenter] = relationship(
        back_populates="purchase_invoices",
        overlaps="vendor",
    )
    payment_allocations: Mapped[list[VendorPaymentAllocation]] = relationship(
        back_populates="purchase_invoice",
        overlaps="bank_transaction,vendor_payment_allocations",
    )


class VendorPaymentAllocation(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Many-to-many bridge allocating bank debits across one or more purchase invoices."""

    __tablename__ = "vendor_payment_allocations"
    __table_args__ = (
        CheckConstraint("allocated_amount > 0", name="allocated_amount_positive"),
        CheckConstraint(
            "matching_status IN ('confirmed', 'proposed_needs_review', 'rejected')",
            name="valid_allocation_matching_status",
        ),
        UniqueConstraint(
            "tenant_id",
            "bank_transaction_id",
            "purchase_invoice_id",
            name="uq_vendor_payment_allocations_pair",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "bank_transaction_id"],
            ["bank_transactions.tenant_id", "bank_transactions.id"],
            ondelete="RESTRICT",
            name="fk_vendor_pmt_alloc_tenant_bank_txn",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "purchase_invoice_id"],
            ["purchase_invoices.tenant_id", "purchase_invoices.id"],
            ondelete="RESTRICT",
            name="fk_vendor_pmt_alloc_tenant_invoice",
        ),
        Index("ix_vendor_payment_allocations_invoice", "tenant_id", "purchase_invoice_id"),
        Index("ix_vendor_payment_allocations_bank_txn", "tenant_id", "bank_transaction_id"),
        Index("ix_vendor_payment_allocations_status", "tenant_id", "matching_status"),
    )

    bank_transaction_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    purchase_invoice_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(MoneyType, nullable=False)
    matching_method: Mapped[str] = mapped_column(String(64), nullable=False)
    matching_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="proposed_needs_review", server_default="proposed_needs_review"
    )
    evidence: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    confirmed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    bank_transaction: Mapped[BankTransaction] = relationship(
        back_populates="vendor_payment_allocations",
        overlaps="purchase_invoice,payment_allocations",
    )
    purchase_invoice: Mapped[PurchaseInvoice] = relationship(
        back_populates="payment_allocations",
        overlaps="bank_transaction,vendor_payment_allocations",
    )
