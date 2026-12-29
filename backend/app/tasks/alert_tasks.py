"""Celery async tasks for WeCom alert dispatch and JOB-010 SLA overdue escalation."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import datetime
from typing import Any, cast

import redis.asyncio as aioredis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.wecom_notifier import WeComNotifier
from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.rules.alert_engine import AlertEngine, OverdueEscalationReport
from app.schemas.common import to_shanghai_iso
from app.tasks.celery_app import celery_app

SLA_ESCALATION_LOCK_NAME = "sla_escalation"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_sla_escalation_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    notifier: WeComNotifier | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute JOB-010 under single-instance Redis lock `lock:job:sla_escalation`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(SLA_ESCALATION_LOCK_NAME)
    lock_token = uuid.uuid4().hex

    acquired = await client.set(
        lock_key,
        lock_token,
        nx=True,
        ex=RedisKeys.JOB_LOCK_DEFAULT_TTL_SEC,
    )
    if not acquired:
        return {
            "status": "SKIPPED_LOCKED",
            "lock_key": lock_key,
            "newly_marked_overdue": 0,
            "escalated_tickets": [],
            "cooldown_skipped_tickets": [],
        }

    try:
        report: OverdueEscalationReport = await AlertEngine.scan_and_escalate_overdue_alerts(
            session,
            redis_client=client,
            notifier=notifier,
            now=now,
        )
        await session.commit()
        return {
            "status": "COMPLETED",
            "scanned_at": to_shanghai_iso(report.scanned_at),
            "newly_marked_overdue": report.newly_marked_overdue,
            "total_overdue_high": report.total_overdue_high,
            "escalated_tickets": list(report.escalated_tickets),
            "cooldown_skipped_tickets": list(report.cooldown_skipped_tickets),
            "failed_tickets": list(report.failed_tickets),
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(
    name="app.tasks.patrol.dispatch_alert_wecom_card",
    bind=True,
    max_retries=3,
    default_retry_delay=30,
)
def dispatch_alert_wecom_card(
    self: Any,
    *,
    ticket_no: str,
    rule_code: str,
    severity_level: str,
    dept_name: str,
    target_entity_key: str,
    error_summary: str,
    sla_deadline_iso: str,
    notify_roles: str = "",
    hit_count: int = 1,
    mentioned_userid_list: list[str] | None = None,
) -> dict[str, Any]:
    """Asynchronous WeCom alert card dispatcher routed to `queue_patrol`."""

    async def _send() -> dict[str, Any]:
        notifier = WeComNotifier()
        res = await notifier.send_alert_card(
            ticket_no=ticket_no,
            rule_code=rule_code,
            severity_level=severity_level,
            dept_name=dept_name,
            target_entity_key=target_entity_key,
            error_summary=error_summary,
            sla_deadline=sla_deadline_iso,
            notify_roles=notify_roles,
            hit_count=hit_count,
            mentioned_userid_list=mentioned_userid_list,
        )
        return {
            "ticket_no": ticket_no,
            "status": res.status,
            "delivered": res.delivered,
            "errcode": res.errcode,
            "errmsg": res.errmsg,
        }

    result = asyncio.run(_send())
    if result["status"] == "FAILED" and getattr(self.request, "retries", 0) < self.max_retries:
        raise self.retry(countdown=min(30 * (2 ** self.request.retries), 300))
    return result


@celery_app.task(name="app.tasks.patrol.scan_overdue_alerts_and_escalate")
def scan_overdue_alerts_and_escalate() -> dict[str, Any]:
    """JOB-010: Every 15m mark overdue alerts and re-push HIGH alerts with 2h cooldown."""

    async def _run() -> dict[str, Any]:
        cfg = get_settings()
        engine = create_app_engine(cfg)
        redis_client = aioredis.from_url(
            cfg.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
            socket_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
        )
        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
            autoflush=False,
        )
        try:
            async with session_factory() as session:
                return await run_sla_escalation_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
