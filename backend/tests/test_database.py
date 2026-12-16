"""Tests for database configuration, session guard, and health checks."""

from __future__ import annotations

from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.database import Base, check_database_health, create_db_engine, get_db, normalize_database_url
from app.main import create_app


def test_normalize_database_url_uses_psycopg3() -> None:
    assert (
        normalize_database_url("postgres://user:pass@db.example.com:5432/oota")
        == "postgresql+psycopg://user:pass@db.example.com:5432/oota"
    )
    assert (
        normalize_database_url("postgresql://user:pass@db.example.com:5432/oota")
        == "postgresql+psycopg://user:pass@db.example.com:5432/oota"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@db.example.com:5432/oota")
        == "postgresql+psycopg://user:pass@db.example.com:5432/oota"
    )


def test_create_db_engine_returns_none_when_unconfigured() -> None:
    settings = Settings(_env_file=None)
    assert create_db_engine(settings) is None


def test_base_metadata_has_naming_convention() -> None:
    for key in ("ix", "uq", "ck", "fk", "pk"):
        assert key in Base.metadata.naming_convention


def test_get_db_returns_503_when_database_unconfigured() -> None:
    app = create_app(Settings(_env_file=None, app_env="test"))

    @app.get("/_test/db")
    def needs_db(db: Session = Depends(get_db)) -> dict[str, str]:
        return {"ok": "true"}

    with TestClient(app) as client:
        res = client.get("/_test/db")
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "configuration_error"


def test_check_database_health_handles_unconfigured_and_mocked_engine() -> None:
    unconfigured = Settings(_env_file=None)
    assert check_database_health(unconfigured) == {"configured": False, "status": "unconfigured"}

    class FakeConn:
        def __enter__(self) -> FakeConn:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, stmt: object) -> int:
            return 1

    class FakeEngine:
        def connect(self) -> FakeConn:
            return FakeConn()

    configured = Settings(_env_file=None, database_url="postgresql://user:pass@localhost:5432/oota")
    assert check_database_health(configured, engine=FakeEngine()) == {  # type: ignore[arg-type]
        "configured": True,
        "status": "healthy",
    }

    class BrokenEngine:
        def connect(self) -> FakeConn:
            raise ConnectionError("connection refused")

    broken = check_database_health(configured, engine=BrokenEngine())  # type: ignore[arg-type]
    assert broken == {"configured": True, "status": "unhealthy", "detail": "ConnectionError"}
