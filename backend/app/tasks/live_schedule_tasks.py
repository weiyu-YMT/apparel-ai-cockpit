"""Celery scheduled patrol task for live schedule cutoff deadline enforcement (REQ-012 / CHK-054)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import datetime
from typing import Any, cast

import redis.asyncio as aioredis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.schemas.live_schedule import LiveScheduleSubmitAuditRequest
from app.services.live_schedule_service import submit_and_audit_live_schedule
from app.tasks.celery_app import celery_app

LIVE_SCHEDULE_DEADLINE_LOCK_NAME = "live_schedule_deadline"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_live_schedule_deadline_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute live schedule cutoff patrol under Redis lock `lock:job:live_schedule_deadline`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(LIVE_SCHEDULE_DEADLINE_LOCK_NAME)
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
            "returned_count": 0,
            "tickets": [],
        }

    try:
        res = await submit_and_audit_live_schedule(
            session,
            None,
            LiveScheduleSubmitAuditRequest(action="DEADLINE_PATROL"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "returned_count": res.returned_count,
            "rejected_spus": [r.spu_code for r in res.rejected_spus],
            "tickets": [r.ticket_no for r in res.rejected_spus if r.ticket_no],
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_live_schedule_deadlines")
def scan_live_schedule_deadlines() -> dict[str, Any]:
    """Every 30 min Asia/Shanghai sweep of overdue unapproved live schedule items -> CHK-054."""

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
                return await run_live_schedule_deadline_patrol_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
