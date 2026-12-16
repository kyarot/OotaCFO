"""Source lineage, validation error, and derived reference snapshot models."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base
from app.models.mixins import JSONBType, JSONDict, TenantOwnedMixin, UUIDPrimaryKeyMixin, utc_now

if TYPE_CHECKING:
    from app.models.core import ImportBatch, ImportFile


class RawImportRow(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Immutable row-level lineage record preserving exact Excel/CSV source context."""

    __tablename__ = "raw_import_rows"
    __table_args__ = (
        CheckConstraint("source_row_number >= 1", name="source_row_number_positive"),
        UniqueConstraint("tenant_id", "id", name="uq_raw_import_rows_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "source_file_sha256",
            "source_sheet",
            "source_row_number",
            name="uq_raw_import_rows_source_identity",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_batch_id"],
            ["import_batches.tenant_id", "import_batches.id"],
            ondelete="CASCADE",
            name="fk_raw_import_rows_tenant_batch",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_file_id"],
            ["import_files.tenant_id", "import_files.id"],
            ondelete="CASCADE",
            name="fk_raw_import_rows_tenant_file",
        ),
        Index("ix_raw_import_rows_batch_sheet", "import_batch_id", "source_sheet"),
        Index("ix_raw_import_rows_tenant_status", "tenant_id", "validation_status"),
    )

    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    import_file_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    source_file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_sheet: Mapped[str] = mapped_column(String(100), nullable=False)
    source_row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_payload: Mapped[JSONDict] = mapped_column(JSONBType, nullable=False)
    normalized_payload: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    transformation_metadata: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", server_default="pending")
    row_fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    import_batch: Mapped[ImportBatch] = relationship(
        back_populates="raw_rows",
        overlaps="import_file,raw_rows",
    )
    import_file: Mapped[ImportFile] = relationship(
        back_populates="raw_rows",
        overlaps="import_batch,raw_rows",
    )
    errors: Mapped[list[ImportErrorRecord]] = relationship(
        back_populates="raw_import_row",
        overlaps="import_batch,errors",
    )


class ImportErrorRecord(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Row- or file-level validation error or quarantine notice linked to source lineage."""

    __tablename__ = "import_errors"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "import_batch_id"],
            ["import_batches.tenant_id", "import_batches.id"],
            ondelete="CASCADE",
            name="fk_import_errors_tenant_batch",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_file_id"],
            ["import_files.tenant_id", "import_files.id"],
            ondelete="CASCADE",
            name="fk_import_errors_tenant_file",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="CASCADE",
            name="fk_import_errors_tenant_raw_row",
        ),
        Index("ix_import_errors_batch_severity", "import_batch_id", "severity"),
        Index("ix_import_errors_raw_row", "raw_import_row_id"),
    )

    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    import_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    source_sheet: Mapped[str] = mapped_column(String(100), nullable=False)
    source_row_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    field_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="error", server_default="error")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    raw_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    import_batch: Mapped[ImportBatch] = relationship(
        back_populates="errors",
        overlaps="raw_import_row,errors",
    )
    raw_import_row: Mapped[RawImportRow | None] = relationship(
        back_populates="errors",
        overlaps="import_batch,errors",
    )


class SourceSnapshot(UUIDPrimaryKeyMixin, TenantOwnedMixin, Base):
    """Preserves derived workbook sheets (Summary, Vendor payables, Readme) for validation only."""

    __tablename__ = "source_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "import_batch_id"],
            ["import_batches.tenant_id", "import_batches.id"],
            ondelete="CASCADE",
            name="fk_source_snapshots_tenant_batch",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_file_id"],
            ["import_files.tenant_id", "import_files.id"],
            ondelete="CASCADE",
            name="fk_source_snapshots_tenant_file",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "raw_import_row_id"],
            ["raw_import_rows.tenant_id", "raw_import_rows.id"],
            ondelete="CASCADE",
            name="fk_source_snapshots_tenant_raw_row",
        ),
        Index("ix_source_snapshots_batch_type", "import_batch_id", "snapshot_type"),
        Index("ix_source_snapshots_tenant_as_of", "tenant_id", "snapshot_type", "as_of_date"),
    )

    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    import_file_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    raw_import_row_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    snapshot_type: Mapped[str] = mapped_column(String(64), nullable=False)
    as_of_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    entity_key: Mapped[str] = mapped_column(String(150), nullable=False)
    metrics_payload: Mapped[JSONDict] = mapped_column(JSONBType, nullable=False)
    formula_payload: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
