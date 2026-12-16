"""FastAPI application factory and entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

import sentry_sdk
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.v1_router import api_v1_router
from app.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging
from app.database.connection import create_db_engine, create_session_factory

logger = logging.getLogger(__name__)


def _init_sentry(settings: Settings) -> None:
    """Initialize Sentry SDK only when SENTRY_DSN is configured."""
    if settings.sentry_dsn is None:
        return

    sentry_sdk.init(
        dsn=settings.sentry_dsn.get_secret_value(),
        environment=settings.app_env,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        send_default_pii=False,
    )
    logger.info("Sentry monitoring initialized", extra={"environment": settings.app_env})


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)
    _init_sentry(cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "Starting Oota CFO backend",
            extra={
                "environment": cfg.app_env,
                "database_configured": cfg.database_url is not None,
                "redis_configured": cfg.effective_broker_url is not None,
            },
        )
        yield
        engine = getattr(app.state, "db_engine", None)
        if engine is not None:
            engine.dispose()
            logger.info("Disposed SQLAlchemy engine")

    app = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        debug=cfg.debug,
        lifespan=lifespan,
    )

    db_engine = create_db_engine(cfg)
    app.state.settings = cfg
    app.state.db_engine = db_engine
    app.state.db_session_factory = create_session_factory(db_engine)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    register_exception_handlers(app)

    # Root health probes for platform checks (e.g., Render) and versioned /api/v1 routes
    app.include_router(health_router)
    app.include_router(api_v1_router, prefix=cfg.api_v1_prefix)

    return app


app = create_app()
