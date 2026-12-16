"""Database engine, SSL normalization, pool-safe session management, and readiness probe."""

from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from fastapi import Request
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.core.exceptions import ConfigurationError

logger = logging.getLogger(__name__)

_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def normalize_database_url(url: str, *, sslmode: str | None = None) -> str:
    """Normalize PostgreSQL URLs to psycopg 3 and apply SSL on remote connections."""
    cleaned = url.strip()
    if cleaned.startswith("postgres://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgres://") :]
    elif cleaned.startswith("postgresql://"):
        cleaned = "postgresql+psycopg://" + cleaned[len("postgresql://") :]

    if not sslmode:
        return cleaned

    parsed = urlparse(cleaned)
    host = (parsed.hostname or "").lower()
    if host in _LOCAL_HOSTS:
        return cleaned

    query_params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    if "sslmode" not in query_params:
        query_params["sslmode"] = sslmode
        return urlunparse(parsed._replace(query=urlencode(query_params)))

    return cleaned


def _attach_tenant_pool_reset_guard(engine: Engine) -> None:
    """Ensure pooled PostgreSQL connections clear app.current_tenant_id on return."""

    @event.listens_for(engine, "reset")
    def _reset_tenant_guc(dbapi_connection: Any, connection_record: Any, reset_state: Any = None) -> None:
        if engine.dialect.name != "postgresql":
            return
        if getattr(reset_state, "terminate_only", False):
            return
        if getattr(dbapi_connection, "closed", False) or getattr(dbapi_connection, "broken", False):
            return
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT set_config('app.current_tenant_id', '', false)")
        finally:
            cursor.close()
        # End the implicit transaction started when autocommit is False so the
        # pooled psycopg3 connection returns to IDLE before the next checkout.
        if not getattr(dbapi_connection, "autocommit", True):
            dbapi_connection.commit()


def create_db_engine(settings: Settings) -> Engine | None:
    """Create a pooled SQLAlchemy engine with SSL and pool-reset tenant hygiene."""
    if settings.database_url is None:
        return None

    url = normalize_database_url(
        settings.database_url.get_secret_value(),
        sslmode=settings.db_ssl_mode,
    )
    engine = create_engine(
        url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout,
        pool_recycle=settings.db_pool_recycle,
        pool_pre_ping=True,
        echo=settings.db_echo,
    )
    _attach_tenant_pool_reset_guard(engine)
    return engine


def create_session_factory(engine: Engine | None) -> sessionmaker[Session] | None:
    """Create a sessionmaker bound to an Engine, or None when unconfigured."""
    if engine is None:
        return None
    return sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session per request."""
    session_factory: sessionmaker[Session] | None = getattr(
        request.app.state, "db_session_factory", None
    )
    if session_factory is None:
        raise ConfigurationError("Database is not configured.")

    session = session_factory()
    try:
        yield session
    finally:
        session.info.pop("current_tenant_id", None)
        session.close()


def check_database_health(settings: Settings, engine: Engine | None = None) -> dict[str, Any]:
    """Verify PostgreSQL connectivity without falsely reporting unconfigured DBs healthy."""
    if settings.database_url is None:
        return {"configured": False, "status": "unconfigured"}

    probe_engine = engine
    owns_engine = False
    try:
        if probe_engine is None:
            url = normalize_database_url(
                settings.database_url.get_secret_value(),
                sslmode=settings.db_ssl_mode,
            )
            probe_engine = create_engine(
                url,
                pool_pre_ping=True,
                connect_args={"connect_timeout": 2},
            )
            owns_engine = True

        with probe_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"configured": True, "status": "healthy"}
    except Exception as exc:
        logger.warning("Database readiness check failed", extra={"error": type(exc).__name__})
        return {"configured": True, "status": "unhealthy", "detail": type(exc).__name__}
    finally:
        if owns_engine and probe_engine is not None:
            probe_engine.dispose()
