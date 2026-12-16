"""Core multi-tenant and import batch infrastructure models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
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
from app.models.mixins import JSONBType, JSONDict, TenantOwnedMixin, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.models.lineage import ImportErrorRecord, RawImportRow


class Tenant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Restaurant business tenant boundary."""

    __tablename__ = "tenants"

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    reporting_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="INR", server_default="INR")
    timezone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="Asia/Kolkata", server_default="Asia/Kolkata"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")

    import_batches: Mapped[list[ImportBatch]] = relationship(back_populates="tenant")


class ImportBatch(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Tracks an asynchronous financial import submission across one or more files."""

    __tablename__ = "import_batches"
    __table_args__ = (
        CheckConstraint("progress_percent >= 0 AND progress_percent <= 100", name="progress_range"),
        CheckConstraint("total_files >= 0", name="total_files_non_negative"),
        CheckConstraint("total_rows >= 0 AND accepted_rows >= 0 AND rejected_rows >= 0", name="row_counts_non_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_import_batches_tenant_id_id"),
        Index("ix_import_batches_tenant_created", "tenant_id", "created_at"),
        Index("ix_import_batches_tenant_status", "tenant_id", "status"),
    )

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", server_default="queued")
    current_stage: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", server_default="queued")
    progress_percent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    dataset_type: Mapped[str] = mapped_column(String(64), nullable=False, default="Auto-detect")
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="workbook")
    total_files: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    accepted_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    rejected_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    summary_payload: Mapped[JSONDict | None] = mapped_column(JSONBType, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(100), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tenant: Mapped[Tenant] = relationship(back_populates="import_batches")
    files: Mapped[list[ImportFile]] = relationship(
        back_populates="import_batch",
        cascade="all, delete-orphan",
        overlaps="tenant",
    )
    raw_rows: Mapped[list[RawImportRow]] = relationship(
        back_populates="import_batch",
        overlaps="files,import_batch,import_file",
    )
    errors: Mapped[list[ImportErrorRecord]] = relationship(
        back_populates="import_batch",
        cascade="all, delete-orphan",
        overlaps="raw_rows,import_batch",
    )


class ImportFile(UUIDPrimaryKeyMixin, TenantOwnedMixin, TimestampMixin, Base):
    """Metadata and Supabase Storage pointer for each uploaded source workbook or CSV."""

    __tablename__ = "import_files"
    __table_args__ = (
        CheckConstraint("file_size_bytes >= 0", name="file_size_non_negative"),
        UniqueConstraint("tenant_id", "id", name="uq_import_files_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "import_batch_id",
            "file_sha256",
            "original_filename",
            name="uq_import_files_batch_file",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "import_batch_id"],
            ["import_batches.tenant_id", "import_batches.id"],
            ondelete="CASCADE",
            name="fk_import_files_tenant_batch",
        ),
        Index("ix_import_files_tenant_sha256", "tenant_id", "file_sha256"),
        Index("ix_import_files_batch_id", "import_batch_id"),
    )

    import_batch_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_extension: Mapped[str] = mapped_column(String(16), nullable=False)
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_bucket: Mapped[str | None] = mapped_column(String(100), nullable=True)
    storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="uploaded", server_default="uploaded")

    import_batch: Mapped[ImportBatch] = relationship(
        back_populates="files",
        overlaps="raw_rows",
    )
    raw_rows: Mapped[list[RawImportRow]] = relationship(
        back_populates="import_file",
        overlaps="import_batch,files,raw_rows",
    )
