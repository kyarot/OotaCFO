"""Application configuration powered by Pydantic Settings."""

from __future__ import annotations

import json
import uuid
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven settings for the Oota CFO backend.

    External services (database, Gemini, Supabase, Telegram, Sentry)
    are optional at import/startup time so local development and unit tests
    can boot before external credentials are provisioned.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        populate_by_name=True,
        extra="ignore",
    )

    # Application
    app_name: str = "Oota CFO API"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    api_v1_prefix: str = "/api/v1"

    # Explicit CORS origins (never wildcard in production)
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"],
        validation_alias=AliasChoices("CORS_ORIGINS", "CORS_ALLOWED_ORIGINS"),
    )

    # Admin access secret for protected upload/admin endpoints
    admin_api_key: SecretStr | None = None

    # Database (PostgreSQL / SQLAlchemy 2.x + psycopg 3)
    # Runtime app queries use DATABASE_URL (oota_app_role with NOBYPASSRLS);
    # Alembic schema migrations use DATABASE_MIGRATION_URL (migration owner role).
    database_url: SecretStr | None = None
    database_migration_url: SecretStr | None = None
    db_ssl_mode: Literal["disable", "allow", "prefer", "require", "verify-ca", "verify-full"] = "require"
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=10, ge=0, le=100)
    db_pool_timeout: int = Field(default=30, ge=1, le=300)
    db_pool_recycle: int = Field(default=1800, ge=60, le=86400)
    db_echo: bool = False

    # External integrations (validated when used in subsequent phases)
    supabase_url: str | None = None
    supabase_secret_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("SUPABASE_SECRET_KEY", "SUPABASE_SERVICE_ROLE_KEY"),
    )
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_bot_username: str | None = None
    telegram_allow_all_users: bool = False
    telegram_allowed_user_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)
    telegram_demo_tenant_id: uuid.UUID | None = None
    telegram_webhook_secret: SecretStr | None = None

    # Optional monitoring
    sentry_dsn: SecretStr | None = None
    sentry_traces_sample_rate: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator(
        "admin_api_key",
        "database_url",
        "database_migration_url",
        "supabase_secret_key",
        "gemini_api_key",
        "telegram_bot_token",
        "telegram_webhook_secret",
        "sentry_dsn",
        mode="before",
    )
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and value.strip() == "":
            return None
        return value

    @field_validator("supabase_url", "gemini_model", "telegram_bot_username", "telegram_demo_tenant_id", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        return value

    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _parse_telegram_allowed_user_ids(cls, value: object) -> list[int]:
        if value is None:
            return []
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("TELEGRAM_ALLOWED_USER_IDS JSON must be a list of integers.")
                return [int(item) for item in parsed]
            return [int(item.strip()) for item in stripped.split(",") if item.strip()]
        if isinstance(value, list):
            return [int(item) for item in value]
        raise ValueError("telegram_allowed_user_ids must be a list or comma-separated integers.")

    @field_validator("api_v1_prefix")
    @classmethod
    def _validate_api_prefix(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned.startswith("/"):
            raise ValueError("api_v1_prefix must start with '/'.")
        return cleaned.rstrip("/") or "/api/v1"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError("CORS_ORIGINS JSON must be a list of strings.")
                return [str(item).strip() for item in parsed if str(item).strip()]
            return [origin.strip() for origin in stripped.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("cors_origins must be a list or comma-separated string.")

    @model_validator(mode="after")
    def _validate_configuration(self) -> Settings:
        allowed_prefixes = ("postgresql://", "postgres://", "postgresql+psycopg://")
        for db_field in ("database_url", "database_migration_url"):
            secret = getattr(self, db_field)
            if secret is not None:
                db_val = secret.get_secret_value().strip()
                if not db_val.startswith(allowed_prefixes):
                    raise ValueError(
                        f"{db_field} must use a PostgreSQL scheme "
                        "(postgresql://, postgres://, or postgresql+psycopg://)."
                    )

        if self.app_env == "production":
            if not self.cors_origins or "*" in self.cors_origins:
                raise ValueError(
                    "Production environment requires explicit cors_origins without '*'."
                )
            if self.admin_api_key is None or len(self.admin_api_key.get_secret_value().strip()) < 16:
                raise ValueError(
                    "Production environment requires admin_api_key of at least 16 characters."
                )

        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
