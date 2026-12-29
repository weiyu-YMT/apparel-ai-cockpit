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
    include=[
        "app.tasks.alert_tasks",
        "app.tasks.erp_tasks",
        "app.tasks.inventory_tasks",
        "app.tasks.live_schedule_tasks",
        "app.tasks.ops_progress_tasks",
        "app.tasks.procurement_tasks",
        "app.tasks.risk_patrol_tasks",
        "app.tasks.supplier_sample_tasks",
        "app.tasks.visual_tasks",
    ],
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
    # JOB-002 (DEV-010), JOB-004 (DEV-008), JOB-010 (DEV-006) & Monday supplier patrol registered
    beat_schedule={
        "job-001-po-delivery-scan-daily": {
            "task": "app.tasks.patrol.scan_po_delivery_deadlines",
            "schedule": crontab(hour=8, minute=30),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-002-sample-overdue-escalation-daily": {
            "task": "app.tasks.patrol.scan_sample_overdue_and_escalate",
            "schedule": crontab(hour=9, minute=0),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-003-banner-deadlink-patrol-daily": {
            "task": "app.tasks.ai_patrol.run_banner_deadlink_patrol",
            "schedule": crontab(hour=9, minute=5),
            "options": {"queue": "queue_ai_patrol", "routing_key": "queue_ai_patrol"},
        },
        "job-004-erp-sync-patrol-daily": {
            "task": "app.tasks.integration.run_daily_erp_sync_patrol",
            "schedule": crontab(hour=9, minute=30),
            "options": {"queue": "queue_integration", "routing_key": "queue_integration"},
        },
        "job-005-inventory-recalc-6x": {
            "task": "app.tasks.inventory.run_sellable_inventory_recalc",
            "schedule": crontab(hour="8,11,14,17,20,23", minute=0),
            "options": {"queue": "queue_inventory", "routing_key": "queue_inventory"},
        },
        "job-006-order-aging-2h": {
            "task": "app.tasks.integration.run_pending_order_aging_patrol",
            "schedule": crontab(hour="8-22/2", minute=15),
            "options": {"queue": "queue_integration", "routing_key": "queue_integration"},
        },
        "job-007-promo-price-guard-15m": {
            "task": "app.tasks.ai_patrol.run_promo_and_price_guard",
            "schedule": crontab(minute="*/15"),
            "options": {"queue": "queue_ai_patrol", "routing_key": "queue_ai_patrol"},
        },
        "job-008-daily-compliance-patrol": {
            "task": "app.tasks.ai_patrol.run_daily_compliance_patrol",
            "schedule": crontab(hour="10,18", minute=0),
            "options": {"queue": "queue_ai_patrol", "routing_key": "queue_ai_patrol"},
        },
        "job-009-wms-po-reconcile-daily": {
            "task": "app.tasks.integration.run_wms_po_inbound_reconcile",
            "schedule": crontab(hour=21, minute=0),
            "options": {"queue": "queue_integration", "routing_key": "queue_integration"},
        },
        "job-010-sla-overdue-escalation-15m": {
            "task": "app.tasks.patrol.scan_overdue_alerts_and_escalate",
            "schedule": crontab(minute="*/15"),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-011-weekly-supplier-completeness-mon": {
            "task": "app.tasks.patrol.scan_supplier_profile_completeness",
            "schedule": crontab(hour=8, minute=0, day_of_week=1),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-011-monday-governance-chk014": {
            "task": "app.tasks.patrol.scan_monday_governance_chk014",
            "schedule": crontab(hour=8, minute=0, day_of_week=1),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-011-monday-competitor-benchmark-chk005": {
            "task": "app.tasks.patrol.scan_monday_competitor_benchmark_chk005",
            "schedule": crontab(hour=8, minute=0, day_of_week=1),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-011-friday-work-progress-chk013": {
            "task": "app.tasks.patrol.scan_weekly_work_progress_chk013",
            "schedule": crontab(hour=20, minute=0, day_of_week=5),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-012-live-schedule-deadline-patrol-30m": {
            "task": "app.tasks.patrol.scan_live_schedule_deadlines",
            "schedule": crontab(minute="*/30"),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-013-supplier-incident-48h-patrol": {
            "task": "app.tasks.patrol.scan_supplier_incident_overdue",
            "schedule": crontab(hour="*/2", minute=20),
            "options": {"queue": "queue_patrol", "routing_key": "queue_patrol"},
        },
        "job-014-abnormal-stock-1800-patrol": {
            "task": "app.tasks.inventory.run_abnormal_stock_1800_patrol",
            "schedule": crontab(hour=18, minute=5),
            "options": {"queue": "queue_inventory", "routing_key": "queue_inventory"},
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
