"""Tests for FastAPI app initialization, health endpoints, CORS, and error handling."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.config import Settings
from app.core.exceptions import AppException
from app.main import create_app


def _make_settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, app_env="test", **overrides)


def test_app_initializes_without_external_services() -> None:
    app = create_app(_make_settings())
    with TestClient(app) as client:
        res = client.get("/health/live")
        assert res.status_code == 200
        assert res.json() == {
            "status": "ok",
            "service": "Oota CFO API",
            "environment": "test",
        }

        v1_res = client.get("/api/v1/health/live")
        assert v1_res.status_code == 200
        assert v1_res.json()["status"] == "ok"


def test_readiness_does_not_fake_healthy_when_unconfigured() -> None:
    app = create_app(_make_settings())
    with TestClient(app) as client:
        res = client.get("/health/ready")
        assert res.status_code == 503
        body = res.json()
        assert body["status"] == "not_ready"
        assert body["dependencies"]["database"] == {"configured": False, "status": "unconfigured"}
        assert body["dependencies"]["redis"] == {"configured": False, "status": "unconfigured"}
        assert body["dependencies"]["supabase_storage"] == {"configured": False}
        assert body["dependencies"]["gemini"] == {"configured": False}
        assert body["dependencies"]["telegram"] == {"configured": False}
        assert body["dependencies"]["admin_auth"] == {"configured": False}


def test_readiness_returns_200_when_mocked_dependencies_healthy(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.api.health.check_database_health",
        lambda settings, engine=None: {"configured": True, "status": "healthy"},
    )
    monkeypatch.setattr(
        "app.api.health.check_redis_health",
        lambda settings: {"configured": True, "status": "healthy"},
    )

    app = create_app(_make_settings(admin_api_key="test-admin-secret-key"))
    with TestClient(app) as client:
        res = client.get("/health/ready")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ready"
        assert body["dependencies"]["database"]["status"] == "healthy"
        assert body["dependencies"]["redis"]["status"] == "healthy"
        assert body["dependencies"]["admin_auth"] == {"configured": True}


def test_readiness_returns_503_unhealthy_when_dependency_check_fails(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.api.health.check_database_health",
        lambda settings, engine=None: {
            "configured": True,
            "status": "unhealthy",
            "detail": "OperationalError",
        },
    )
    monkeypatch.setattr(
        "app.api.health.check_redis_health",
        lambda settings: {"configured": True, "status": "healthy"},
    )

    app = create_app(_make_settings())
    with TestClient(app) as client:
        res = client.get("/health/ready")
        assert res.status_code == 503
        body = res.json()
        assert body["status"] == "unhealthy"
        assert body["dependencies"]["database"]["status"] == "unhealthy"


def test_cors_allows_configured_origin_only() -> None:
    app = create_app(_make_settings(cors_origins=["https://admin.ootacfo.com"]))
    with TestClient(app) as client:
        allowed = client.get("/health/live", headers={"Origin": "https://admin.ootacfo.com"})
        assert allowed.headers.get("access-control-allow-origin") == "https://admin.ootacfo.com"

        disallowed = client.get("/health/live", headers={"Origin": "https://evil.example.com"})
        assert disallowed.headers.get("access-control-allow-origin") is None


def test_centralized_exception_handlers_hide_internal_tracebacks() -> None:
    app = create_app(_make_settings())

    @app.get("/_test/app-error")
    def raise_app_error() -> None:
        raise AppException("Invalid import batch", code="bad_batch", status_code=400)

    @app.get("/_test/boom")
    def raise_boom() -> None:
        raise RuntimeError("sensitive internal connection detail")

    with TestClient(app, raise_server_exceptions=False) as client:
        r1 = client.get("/_test/app-error")
        assert r1.status_code == 400
        assert r1.json() == {"error": {"code": "bad_batch", "message": "Invalid import batch"}}

        r2 = client.get("/_test/boom")
        assert r2.status_code == 500
        assert r2.json() == {
            "error": {
                "code": "internal_server_error",
                "message": "An unexpected internal error occurred.",
            }
        }
        assert "sensitive internal connection detail" not in r2.text
