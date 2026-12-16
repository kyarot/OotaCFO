"""Tests for Celery initialization, queues, serialization, and Redis health checks."""

from __future__ import annotations

from app.config import Settings
from app.tasks.celery_app import (
    QUEUE_CHAT,
    QUEUE_INGESTION,
    QUEUE_REPORTING,
    check_redis_health,
    create_celery_app,
)


def test_celery_initializes_without_live_redis() -> None:
    settings = Settings(_env_file=None)
    celery = create_celery_app(settings)

    assert celery.main == "oota_cfo"
    assert celery.conf.task_serializer == "json"
    assert celery.conf.result_serializer == "json"
    assert celery.conf.accept_content == ["json"]
    assert celery.conf.task_track_started is True
    assert celery.conf.task_acks_late is True
    assert celery.conf.task_default_queue == QUEUE_INGESTION

    queue_names = {q.name for q in celery.conf.task_queues}
    assert queue_names == {QUEUE_INGESTION, QUEUE_CHAT, QUEUE_REPORTING}


def test_celery_uses_explicit_broker_and_result_backend() -> None:
    settings = Settings(
        _env_file=None,
        redis_url="redis://redis.internal:6379/0",
        celery_broker_url="redis://broker.internal:6379/1",
    )
    celery = create_celery_app(settings)
    assert celery.conf.broker_url == "redis://broker.internal:6379/1"
    assert celery.conf.result_backend == "redis://redis.internal:6379/0"


def test_check_redis_health_unconfigured_and_mocked(monkeypatch) -> None:
    unconfigured = Settings(_env_file=None)
    assert check_redis_health(unconfigured) == {"configured": False, "status": "unconfigured"}

    class HealthyRedis:
        def ping(self) -> bool:
            return True

        def close(self) -> None:
            return None

    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **kw: HealthyRedis())
    configured = Settings(_env_file=None, redis_url="redis://localhost:6379/0")
    assert check_redis_health(configured) == {"configured": True, "status": "healthy"}

    class BrokenRedis:
        def ping(self) -> bool:
            raise TimeoutError("redis timeout")

        def close(self) -> None:
            return None

    monkeypatch.setattr("redis.Redis.from_url", lambda *a, **kw: BrokenRedis())
    assert check_redis_health(configured) == {
        "configured": True,
        "status": "unhealthy",
        "detail": "TimeoutError",
    }
