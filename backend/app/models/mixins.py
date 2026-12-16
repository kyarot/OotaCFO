"""Shared SQLAlchemy 2.x mixins and PostgreSQL-first column type helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Numeric, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

# Native PostgreSQL JSONB with SQLite JSON fallback for local unit tests
JSONBType = JSONB().with_variant(JSON(), "sqlite")

# Standard financial precision: 14 digits total, 2 decimal places (INR up to 999B)
MoneyType = Numeric(14, 2, asdecimal=True)

# Tax, commission, MDR, and confidence rate precision (e.g., 0.1800, 0.2200)
RateType = Numeric(5, 4, asdecimal=True)

ZERO_MONEY = Decimal("0.00")


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class UUIDPrimaryKeyMixin:
    """UUIDv4 primary key mixin."""

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )


class TimestampMixin:
    """Timezone-aware created_at / updated_at audit timestamps."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )


class TenantOwnedMixin:
    """Mandatory tenant isolation foreign key on all tenant-owned tables."""

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


JSONDict = dict[str, Any]
