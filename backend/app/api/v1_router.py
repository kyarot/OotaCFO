"""Versioned API v1 router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.admin_analytics import router as admin_analytics_router
from app.api.admin_imports import router as admin_imports_router
from app.api.health import router as health_router
from app.api.telegram_webhook import router as telegram_router

api_v1_router = APIRouter()
api_v1_router.include_router(health_router)
api_v1_router.include_router(admin_imports_router)
api_v1_router.include_router(admin_analytics_router)
api_v1_router.include_router(telegram_router)
