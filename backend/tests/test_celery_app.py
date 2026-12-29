"""Unit tests for Celery 5 app configuration and Spec 07 Ch6.1 isolated queues."""

from __future__ import annotations

import pytest

from app.tasks.celery_app import ISOLATED_QUEUES, celery_app, health_ping


@pytest.mark.unit
def test_celery_configuration_matches_spec_07() -> None:
    """Verify broker/result Redis DB separation, Asia/Shanghai TZ, and 4 isolated queues."""
    assert celery_app.conf.timezone == "Asia/Shanghai"
    assert celery_app.conf.enable_utc is False
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert str(celery_app.conf.broker_url).endswith("/1")
    assert str(celery_app.conf.result_backend).endswith("/2")

    configured_queues = {q.name for q in celery_app.conf.task_queues}
    assert configured_queues == {
        "queue_patrol",
        "queue_ai_patrol",
        "queue_inventory",
        "queue_integration",
    }
    assert set(ISOLATED_QUEUES) == configured_queues
    for queue in celery_app.conf.task_queues:
        assert queue.routing_key == queue.name

    assert "job-001-po-delivery-scan-daily" in celery_app.conf.beat_schedule
    job_001 = celery_app.conf.beat_schedule["job-001-po-delivery-scan-daily"]
    assert job_001["task"] == "app.tasks.patrol.scan_po_delivery_deadlines"
    assert job_001["options"]["queue"] == "queue_patrol"

    assert "job-002-sample-overdue-escalation-daily" in celery_app.conf.beat_schedule
    job_002 = celery_app.conf.beat_schedule["job-002-sample-overdue-escalation-daily"]
    assert job_002["task"] == "app.tasks.patrol.scan_sample_overdue_and_escalate"
    assert job_002["options"]["queue"] == "queue_patrol"

    assert "job-003-banner-deadlink-patrol-daily" in celery_app.conf.beat_schedule
    job_003 = celery_app.conf.beat_schedule["job-003-banner-deadlink-patrol-daily"]
    assert job_003["task"] == "app.tasks.ai_patrol.run_banner_deadlink_patrol"
    assert job_003["options"]["queue"] == "queue_ai_patrol"

    assert "job-004-erp-sync-patrol-daily" in celery_app.conf.beat_schedule
    job_004 = celery_app.conf.beat_schedule["job-004-erp-sync-patrol-daily"]
    assert job_004["task"] == "app.tasks.integration.run_daily_erp_sync_patrol"
    assert job_004["options"]["queue"] == "queue_integration"

    assert "job-005-inventory-recalc-6x" in celery_app.conf.beat_schedule
    job_005 = celery_app.conf.beat_schedule["job-005-inventory-recalc-6x"]
    assert job_005["task"] == "app.tasks.inventory.run_sellable_inventory_recalc"
    assert job_005["options"]["queue"] == "queue_inventory"

    assert "job-006-order-aging-2h" in celery_app.conf.beat_schedule
    job_006 = celery_app.conf.beat_schedule["job-006-order-aging-2h"]
    assert job_006["task"] == "app.tasks.integration.run_pending_order_aging_patrol"
    assert job_006["options"]["queue"] == "queue_integration"

    assert "job-007-promo-price-guard-15m" in celery_app.conf.beat_schedule
    job_007 = celery_app.conf.beat_schedule["job-007-promo-price-guard-15m"]
    assert job_007["task"] == "app.tasks.ai_patrol.run_promo_and_price_guard"
    assert job_007["options"]["queue"] == "queue_ai_patrol"

    assert "job-008-daily-compliance-patrol" in celery_app.conf.beat_schedule
    job_008 = celery_app.conf.beat_schedule["job-008-daily-compliance-patrol"]
    assert job_008["task"] == "app.tasks.ai_patrol.run_daily_compliance_patrol"
    assert job_008["options"]["queue"] == "queue_ai_patrol"

    assert "job-009-wms-po-reconcile-daily" in celery_app.conf.beat_schedule
    job_009 = celery_app.conf.beat_schedule["job-009-wms-po-reconcile-daily"]
    assert job_009["task"] == "app.tasks.integration.run_wms_po_inbound_reconcile"
    assert job_009["options"]["queue"] == "queue_integration"

    assert "job-010-sla-overdue-escalation-15m" in celery_app.conf.beat_schedule
    job_010 = celery_app.conf.beat_schedule["job-010-sla-overdue-escalation-15m"]
    assert job_010["task"] == "app.tasks.patrol.scan_overdue_alerts_and_escalate"
    assert job_010["options"]["queue"] == "queue_patrol"

    assert "job-011-weekly-supplier-completeness-mon" in celery_app.conf.beat_schedule
    job_sup = celery_app.conf.beat_schedule["job-011-weekly-supplier-completeness-mon"]
    assert job_sup["task"] == "app.tasks.patrol.scan_supplier_profile_completeness"
    assert job_sup["options"]["queue"] == "queue_patrol"

    assert "job-011-monday-governance-chk014" in celery_app.conf.beat_schedule
    job_mon_gov = celery_app.conf.beat_schedule["job-011-monday-governance-chk014"]
    assert job_mon_gov["task"] == "app.tasks.patrol.scan_monday_governance_chk014"
    assert job_mon_gov["options"]["queue"] == "queue_patrol"

    assert "job-011-monday-competitor-benchmark-chk005" in celery_app.conf.beat_schedule
    job_mon_chk005 = celery_app.conf.beat_schedule["job-011-monday-competitor-benchmark-chk005"]
    assert job_mon_chk005["task"] == "app.tasks.patrol.scan_monday_competitor_benchmark_chk005"
    assert job_mon_chk005["options"]["queue"] == "queue_patrol"

    assert "job-011-friday-work-progress-chk013" in celery_app.conf.beat_schedule
    job_fri = celery_app.conf.beat_schedule["job-011-friday-work-progress-chk013"]
    assert job_fri["task"] == "app.tasks.patrol.scan_weekly_work_progress_chk013"
    assert job_fri["options"]["queue"] == "queue_patrol"

    assert "job-012-live-schedule-deadline-patrol-30m" in celery_app.conf.beat_schedule
    job_live = celery_app.conf.beat_schedule["job-012-live-schedule-deadline-patrol-30m"]
    assert job_live["task"] == "app.tasks.patrol.scan_live_schedule_deadlines"
    assert job_live["options"]["queue"] == "queue_patrol"

    assert "job-013-supplier-incident-48h-patrol" in celery_app.conf.beat_schedule
    job_inc = celery_app.conf.beat_schedule["job-013-supplier-incident-48h-patrol"]
    assert job_inc["task"] == "app.tasks.patrol.scan_supplier_incident_overdue"
    assert job_inc["options"]["queue"] == "queue_patrol"

    assert "job-014-abnormal-stock-1800-patrol" in celery_app.conf.beat_schedule
    job_1800 = celery_app.conf.beat_schedule["job-014-abnormal-stock-1800-patrol"]
    assert job_1800["task"] == "app.tasks.inventory.run_abnormal_stock_1800_patrol"
    assert job_1800["options"]["queue"] == "queue_inventory"

    # Verify DEV-030 async white-bg & DEV-031 pgvector indexing tasks routed to queue_ai_patrol
    import app.tasks.visual_tasks  # noqa: F401

    wb_task_name = "app.tasks.ai_patrol.run_white_bg_pipeline_task"
    assert wb_task_name in celery_app.tasks
    assert celery_app.tasks[wb_task_name].queue == "queue_ai_patrol"

    vec_task_name = "app.tasks.ai_patrol.index_visual_package_vectors_task"
    assert vec_task_name in celery_app.tasks
    assert celery_app.tasks[vec_task_name].queue == "queue_ai_patrol"


@pytest.mark.unit
def test_celery_health_ping_task() -> None:
    """Verify baseline Celery task executes synchronously with +08:00 timestamp."""
    result = health_ping()
    assert result["status"] == "pong"
    assert result["timezone"] == "Asia/Shanghai"
    assert result["timestamp"].endswith("+08:00")
