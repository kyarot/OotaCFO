"""Tests for Pydantic Settings validation and configuration error handling."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import Settings


def test_settings_boot_without_external_credentials() -> None:
    settings = Settings(_env_file=None)
    assert settings.app_name == "Oota CFO API"
    assert settings.app_env == "development"
    assert settings.database_url is None
    assert settings.admin_api_key is None


def test_cors_origins_parses_comma_separated_and_json() -> None:
    s1 = Settings(_env_file=None, cors_origins="https://a.example.com, https://b.example.com")
    assert s1.cors_origins == ["https://a.example.com", "https://b.example.com"]

    s2 = Settings(_env_file=None, cors_origins='["https://app.ootacfo.com"]')
    assert s2.cors_origins == ["https://app.ootacfo.com"]


def test_empty_secret_strings_normalize_to_none() -> None:
    settings = Settings(
        _env_file=None,
        database_url="   ",
        admin_api_key=" ",
        sentry_dsn="",
    )
    assert settings.database_url is None
    assert settings.admin_api_key is None
    assert settings.sentry_dsn is None


def test_invalid_database_scheme_raises_validation_error() -> None:
    with pytest.raises(ValidationError, match="PostgreSQL scheme"):
        Settings(_env_file=None, database_url="mysql://user:pass@localhost/db")


def test_invalid_api_prefix_raises_validation_error() -> None:
    with pytest.raises(ValidationError, match="must start with '/'"):
        Settings(_env_file=None, api_v1_prefix="api/v1")


def test_production_requires_explicit_cors_and_admin_key() -> None:
    with pytest.raises(ValidationError, match="without '\\*'"):
        Settings(
            _env_file=None,
            app_env="production",
            cors_origins=["*"],
            admin_api_key="super-secret-admin-key-123",
        )

    with pytest.raises(ValidationError, match="at least 16 characters"):
        Settings(
            _env_file=None,
            app_env="production",
            cors_origins=["https://app.ootacfo.com"],
            admin_api_key="short",
        )

    valid_prod = Settings(
        _env_file=None,
        app_env="production",
        cors_origins=["https://app.ootacfo.com"],
        admin_api_key="valid-production-admin-key",
    )
    assert valid_prod.app_env == "production"


def test_gemini_and_telegram_settings_parsing() -> None:
    s = Settings(
        _env_file=None,
        gemini_model="  gemini-2.5-flash  ",
        telegram_allowed_user_ids="111, 222,333",
        telegram_demo_tenant_id="0501664a-dca2-4e2f-87fc-79260ebcf4c0",
    )
    assert s.gemini_model == "gemini-2.5-flash"
    assert s.telegram_allowed_user_ids == [111, 222, 333]
    assert str(s.telegram_demo_tenant_id) == "0501664a-dca2-4e2f-87fc-79260ebcf4c0"
