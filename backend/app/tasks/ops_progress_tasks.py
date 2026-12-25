"""Celery scheduled Friday 20:00 work-progress CHK-013 patrol task (DEV-028 / JOB-011 Friday leg)."""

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
from app.core.redis_client import RedisKeys, get_redis
from app.schemas.ops_insight_progress import TeamProgressAndKnowledgeRequest
from app.services.ops_insight_progress_service import run_team_progress_and_knowledge
from app.tasks.celery_app import celery_app

WEEKLY_PROGRESS_CHK013_LOCK_NAME = "weekly_progress_chk013"
MONDAY_GOVERNANCE_CHK014_LOCK_NAME = "weekly_governance_monday"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_weekly_work_progress_chk013_job(
    session: AsyncSession,
    *,
    period_code: str | None = None,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-011 Friday 20:00 leg: scan unfinished work plans (<10 chars reason) -> CHK-013."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(WEEKLY_PROGRESS_CHK013_LOCK_NAME)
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
            "checked_reports_cnt": 0,
            "unexplained_unfinished_cnt": 0,
            "generated_tickets": [],
        }

    try:
        res = await run_team_progress_and_knowledge(
            session,
            None,
            TeamProgressAndKnowledgeRequest(
                domain="WORK_PROGRESS",
                action="PATROL_CHECK",
                period_code=period_code,
                channel_code="ALL_CHANNELS",
            ),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "period_code": res.period_code,
            "checked_reports_cnt": len(res.patrolled_records),
            "unexplained_unfinished_cnt": res.unexplained_unfinished_cnt,
            "generated_tickets": res.generated_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_weekly_work_progress_chk013")
def scan_weekly_work_progress_chk013() -> dict[str, Any]:
    """JOB-011 Friday 20:00 Asia/Shanghai Celery task on `queue_patrol`."""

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
                return await run_weekly_work_progress_chk013_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await engine.dispose()

    return asyncio.run(_run())


async def run_monday_governance_chk014_job(
    session: AsyncSession,
    *,
    window_days: int | None = None,
    min_repeat_cnt: int | None = None,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-011 Monday 08:00 leg: scan 30d recurring alerts (>=3) lacking SOP -> CHK-014."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(MONDAY_GOVERNANCE_CHK014_LOCK_NAME)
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
            "uncovered_gap_cnt": 0,
            "generated_tickets": [],
        }

    try:
        res = await run_team_progress_and_knowledge(
            session,
            None,
            TeamProgressAndKnowledgeRequest(
                domain="KNOWLEDGE_BASE",
                action="PATROL_SOP_GAP",
                window_days=window_days,
                min_repeat_cnt=min_repeat_cnt,
            ),
            now=now,
        )
        uncovered = [g.rule_code for g in res.sop_gaps if not g.covered_by_sop]
        return {
            "status": "COMPLETED",
            "uncovered_gap_cnt": len(uncovered),
            "uncovered_rules": uncovered,
            "generated_tickets": res.generated_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_monday_governance_chk014")
def scan_monday_governance_chk014() -> dict[str, Any]:
    """JOB-011 Monday 08:00 Asia/Shanghai Celery task on `queue_patrol`."""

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
                return await run_monday_governance_chk014_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await engine.dispose()

    return asyncio.run(_run())
