"""Celery 5 application configured with Spec 07 Ch6.1 isolated queues and Asia/Shanghai TZ."""

from __future__ import annotations

from celery import Celery
from kombu import Queue

from app.core.config import get_settings
from app.core.logging import now_shanghai_iso

settings = get_settings()

ISOLATED_QUEUES: tuple[str, ...] = (
    "queue_patrol",
    "queue_ai_patrol",
    "queue_inventory",
    "queue_integration",
)

celery_app = Celery(
    "apparel_ai_cockpit",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
)

celery_app.conf.update(
    timezone=settings.TZ,
    enable_utc=False,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_default_queue="queue_patrol",
    task_queues=tuple(Queue(name) for name in ISOLATED_QUEUES),
    task_routes={
        "app.tasks.health.*": {"queue": "queue_patrol"},
        "app.tasks.patrol.*": {"queue": "queue_patrol"},
        "app.tasks.ai_patrol.*": {"queue": "queue_ai_patrol"},
        "app.tasks.inventory.*": {"queue": "queue_inventory"},
        "app.tasks.integration.*": {"queue": "queue_integration"},
    },
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # JOB-001 ~ JOB-011 beat schedules will be registered incrementally in Sprint 1-5
    beat_schedule={},
)


@celery_app.task(name="app.tasks.health.ping")
def health_ping() -> dict[str, str]:
    """Minimal worker readiness task verifying Celery serialization and timezone."""
    return {
        "status": "pong",
        "timezone": settings.TZ,
        "timestamp": now_shanghai_iso(),
    }
