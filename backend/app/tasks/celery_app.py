"""Celery application configuration with Redis broker and logical queues.

Safe to import when Redis is offline or unconfigured; no network connection is
opened during module import or Celery app construction.
"""

from __future__ import annotations

import logging
import ssl
from typing import Any

from celery import Celery
from kombu import Queue
import redis

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

QUEUE_INGESTION = "ingestion"
QUEUE_CHAT = "chat"
QUEUE_REPORTING = "reporting"

TASK_QUEUES: tuple[Queue, ...] = (
    Queue(QUEUE_INGESTION),
    Queue(QUEUE_CHAT),
    Queue(QUEUE_REPORTING),
)


def create_celery_app(settings: Settings | None = None) -> Celery:
    """Create and configure a Celery application instance."""
    cfg = settings or get_settings()
    broker_url = cfg.effective_broker_url
    result_backend = cfg.effective_result_backend

    extra_ssl_conf: dict[str, Any] = {}
    if broker_url and broker_url.startswith("rediss://"):
        extra_ssl_conf["broker_use_ssl"] = {"ssl_cert_reqs": ssl.CERT_REQUIRED}
    if result_backend and result_backend.startswith("rediss://"):
        extra_ssl_conf["redis_backend_use_ssl"] = {"ssl_cert_reqs": ssl.CERT_REQUIRED}

    app = Celery("oota_cfo", include=["app.tasks.ingestion"])
    app.conf.update(
        broker_url=broker_url or "redis://localhost:6379/0",
        result_backend=result_backend,
        broker_connection_retry_on_startup=True,
        **extra_ssl_conf,
        # Strict JSON serialization for safety and predictability
        task_serializer="json",
        result_serializer="json",
        accept_content=["json"],
        # Execution reliability and status visibility
        task_track_started=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_default_queue=QUEUE_INGESTION,
        task_queues=TASK_QUEUES,
        task_routes={
            "app.tasks.ingestion.*": {"queue": QUEUE_INGESTION},
            "app.tasks.chat.*": {"queue": QUEUE_CHAT},
            "app.tasks.reporting.*": {"queue": QUEUE_REPORTING},
        },
        task_annotations={
            "*": {
                "autoretry_for": (ConnectionError, TimeoutError),
                "retry_backoff": True,
                "retry_backoff_max": 300,
                "retry_jitter": True,
                "max_retries": 3,
            }
        },
        timezone="UTC",
        enable_utc=True,
    )
    return app


def check_redis_health(settings: Settings) -> dict[str, Any]:
    """Verify Redis broker reachability without faking health when unconfigured."""
    broker_url = settings.effective_broker_url
    if not broker_url:
        return {"configured": False, "status": "unconfigured"}

    client: redis.Redis[Any] | None = None
    try:
        client = redis.Redis.from_url(
            broker_url,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        pong = client.ping()
        return {
            "configured": True,
            "status": "healthy" if pong else "unhealthy",
        }
    except Exception as exc:
        logger.warning("Redis readiness check failed", extra={"error": type(exc).__name__})
        return {"configured": True, "status": "unhealthy", "detail": type(exc).__name__}
    finally:
        if client is not None:
            client.close()


celery_app = create_celery_app()
