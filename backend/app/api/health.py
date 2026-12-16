"""Liveness and readiness health check endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.database.connection import check_database_health

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live", status_code=status.HTTP_200_OK)
def liveness(request: Request) -> dict[str, str]:
    """Confirm that the FastAPI process is running and serving requests."""
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    return {
        "status": "ok",
        "service": settings.app_name,
        "environment": settings.app_env,
    }


@router.get("/ready")
def readiness(request: Request) -> JSONResponse:
    """Report real dependency configuration and live connectivity status.

    Never marks an external service healthy solely because an env var exists:
    - database is actively probed with SELECT 1 when configured.
    - supabase, gemini, telegram, and admin_auth report configuration presence only.
    Returns HTTP 200 when the PostgreSQL database is configured and healthy;
    otherwise returns HTTP 503 with detailed dependency status.
    """
    settings: Settings = getattr(request.app.state, "settings", None) or get_settings()
    engine = getattr(request.app.state, "db_engine", None)

    db_status = check_database_health(settings, engine=engine)

    dependencies: dict[str, Any] = {
        "database": db_status,
        "supabase_storage": {
            "configured": bool(settings.supabase_url and settings.supabase_secret_key),
        },
        "gemini": {
            "configured": bool(settings.gemini_api_key is not None and settings.gemini_model),
        },
        "telegram": {
            "configured": settings.telegram_bot_token is not None,
        },
        "admin_auth": {
            "configured": settings.admin_api_key is not None,
        },
    }

    core_healthy = db_status["status"] == "healthy"
    any_unhealthy = db_status["status"] == "unhealthy"

    overall_status = "ready" if core_healthy else ("unhealthy" if any_unhealthy else "not_ready")
    http_status = (
        status.HTTP_200_OK if core_healthy else status.HTTP_503_SERVICE_UNAVAILABLE
    )

    return JSONResponse(
        status_code=http_status,
        content={
            "status": overall_status,
            "service": settings.app_name,
            "environment": settings.app_env,
            "dependencies": dependencies,
        },
    )
