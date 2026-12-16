"""Reconciliation run and match models."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import JSONBType, JSONDict, MoneyType, RateType, TenantOwnedMixin, UUIDPrimaryKeyMixin, utc_now


class ReconciliationRun(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Records an automated deterministic reconciliation pass across datasets."""

    __tablename__ = "reconciliation_runs"
    __table_args__ = (
        CheckConstraint(
            "matched_count >= 0 AND unmatched_count >= 0",
            name="reconciliation_counts_non_negative",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_reconciliation_runs_tenant_id_id"),
        ForeignKeyConstraint(
            ["tenant_id", "import_batch_id"],
            ["import_batches.tenant_id", "import_batches.id"],
            ondelete="RESTRICT",
            name="fk_recon_runs_tenant_batch",
        ),
        Index("ix_reconciliation_runs_tenant_type", "tenant_id", "run_type", "started_at"),
    )

    import_batch_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    run_type: Mapped[str] = mapped_column(String(64), nullable=False)
    period_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="running", server_default="running")
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    unmatched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    variance_amount: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    summary_payload: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    matches: Mapped[list[ReconciliationMatch]] = relationship(
        back_populates="reconciliation_run",
        cascade="all, delete-orphan",
    )


class ReconciliationMatch(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Line-level reconciliation evidence linking source and target records."""

    __tablename__ = "reconciliation_matches"
    __table_args__ = (
        CheckConstraint(
            "match_status IN ('matched', 'partial', 'short', 'unmatched', 'ambiguous')",
            name="valid_reconciliation_match_status",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "reconciliation_run_id"],
            ["reconciliation_runs.tenant_id", "reconciliation_runs.id"],
            ondelete="CASCADE",
            name="fk_recon_matches_tenant_run",
        ),
        Index("ix_reconciliation_matches_run_status", "reconciliation_run_id", "match_status"),
        Index("ix_reconciliation_matches_source", "tenant_id", "source_entity_type", "source_entity_id"),
    )

    reconciliation_run_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    source_entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_entity_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    target_entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_entity_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    match_status: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(RateType, nullable=True)
    expected_amount: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    actual_amount: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    variance_amount: Mapped[Decimal | None] = mapped_column(MoneyType, nullable=True)
    evidence: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    reconciliation_run: Mapped[ReconciliationRun] = relationship(back_populates="matches")
