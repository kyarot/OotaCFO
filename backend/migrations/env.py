"""Alembic migration environment connected to SQLAlchemy Base metadata."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.config import get_settings
from app.database.base import Base
from app.database.connection import normalize_database_url
import app.models  # noqa: F401  Ensure all ORM models are registered on Base.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_url() -> str:
    settings = get_settings()
    if settings.database_migration_url is not None:
        return normalize_database_url(
            settings.database_migration_url.get_secret_value(),
            sslmode=settings.db_ssl_mode,
        )
    if settings.database_url is not None:
        return normalize_database_url(
            settings.database_url.get_secret_value(),
            sslmode=settings.db_ssl_mode,
        )
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return normalize_database_url(configured, sslmode=settings.db_ssl_mode)
    raise RuntimeError(
        "DATABASE_MIGRATION_URL or DATABASE_URL must be configured before running Alembic migrations."
    )


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode."""
    url = _resolve_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode."""
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = _resolve_url()

    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
