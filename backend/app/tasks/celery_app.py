"""Celery 5 application configured with Spec 07 Ch6.1 isolated queues and Asia/Shanghai TZ."""

from __future__ import annotations

from celery import Celery
from celery.schedules import crontab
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
    include=["app.tasks.alert_tasks"],
)

celery_app.conf.update(
    timezone=settings.TZ,
    enable_utc=False,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_default_queue="queue_patrol",
    task_queues=tuple(Queue(name, routing_key=name) for name in ISOLATED_QUEUES),
    task_routes={
        "app.tasks.health.*": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        "app.tasks.patrol.*": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        "app.tasks.ai_patrol.*": {"queue": "queue_ai_patrol", "routing_key": "queue_ai_patrol"},
        "app.tasks.inventory.*": {"queue": "queue_inventory", "routing_key": "queue_inventory"},
        "app.tasks.integration.*": {
            "queue": "queue_integration",
            "routing_key": "queue_integration",
        },
    },
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    # JOB-010 registered in DEV-006; remaining JOB-001~011 schedules added incrementally
    beat_schedule={
        "job-010-sla-overdue-escalation-15m": {
            "task": "app.tasks.patrol.scan_overdue_alerts_and_escalate",
            "schedule": crontab(minute="*/15"),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
    },
)


@celery_app.task(name="app.tasks.health.ping")
def health_ping() -> dict[str, str]:
    """Minimal worker readiness task verifying Celery serialization and timezone."""
    return {
        "status": "pong",
        "timezone": settings.TZ,
        "timestamp": now_shanghai_iso(),
    }
