"""Transaction-scoped PostgreSQL RLS tenant context management."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import AuthenticationError


def validate_tenant_id(tenant_id: uuid.UUID | str | None) -> uuid.UUID:
    """Validate an authenticated tenant UUID; reject missing or malformed values."""
    if tenant_id is None:
        raise AuthenticationError("Authenticated tenant_id is required.")
    if isinstance(tenant_id, uuid.UUID):
        return tenant_id
    if isinstance(tenant_id, str):
        try:
            return uuid.UUID(tenant_id.strip())
        except ValueError as exc:
            raise AuthenticationError("Invalid tenant_id format.") from exc
    raise AuthenticationError("Invalid tenant_id type.")


def set_tenant_context(session: Session, tenant_id: uuid.UUID | str) -> uuid.UUID:
    """Bind app.current_tenant_id to the current transaction using parameterized set_config.

    Uses PostgreSQL `set_config('app.current_tenant_id', :tenant_id, true)` so the setting
    is strictly transaction-local (`is_local = true`) and automatically resets on COMMIT
    or ROLLBACK. Never interpolates tenant_id into raw SQL strings.
    """
    validated = validate_tenant_id(tenant_id)
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        session.execute(
            text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"),
            {"tenant_id": str(validated)},
        )

    session.info["current_tenant_id"] = validated
    return validated


def clear_tenant_context(session: Session) -> None:
    """Clear app.current_tenant_id within the current transaction and session metadata."""
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        session.execute(text("SELECT set_config('app.current_tenant_id', '', true)"))

    session.info.pop("current_tenant_id", None)


@contextmanager
def tenant_session(
    session_factory: sessionmaker[Session],
    tenant_id: uuid.UUID | str,
) -> Generator[Session, None, None]:
    """Open a transaction-scoped SQLAlchemy session bound to an authenticated tenant.

    Guarantees commit on success, rollback on error, and context cleanup before the
    pooled connection is returned.
    """
    validated = validate_tenant_id(tenant_id)
    session = session_factory()
    try:
        set_tenant_context(session, validated)
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.info.pop("current_tenant_id", None)
        session.close()
