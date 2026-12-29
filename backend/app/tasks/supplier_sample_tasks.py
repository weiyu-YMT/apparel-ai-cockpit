"""Celery scheduled patrol tasks for JOB-002 (sample overdue/24h CHK-NEW2) & Monday supplier CHK-NEW1."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import date, datetime
from typing import Any, cast

import redis.asyncio as aioredis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.schemas.sample import SampleLoanAndPatrolRequest
from app.schemas.supplier import SupplierIncidentWorkflowRequest, SupplierSaveAndPatrolRequest
from app.services.sample_service import execute_sample_loan_or_patrol
from app.services.supplier_incident_service import execute_supplier_incident_workflow
from app.services.supplier_service import save_or_patrol_suppliers
from app.tasks.celery_app import celery_app

SAMPLE_OVERDUE_LOCK_NAME = "sample_overdue"
WEEKLY_SUPPLIER_LOCK_NAME = "weekly_supplier_patrol"
SUPPLIER_INCIDENT_OVERDUE_LOCK_NAME = "supplier_incident_48h_patrol"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_sample_overdue_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute JOB-002 under Redis distributed lock `lock:job:sample_overdue`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(SAMPLE_OVERDUE_LOCK_NAME)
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
            "reminded_sample_codes": [],
            "escalated_tickets": [],
        }

    try:
        res = await execute_sample_loan_or_patrol(
            session,
            None,
            SampleLoanAndPatrolRequest(action="DAILY_PATROL"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "reminded_sample_codes": res.reminded_sample_codes,
            "escalated_sample_codes": res.escalated_sample_codes,
            "escalated_tickets": res.escalated_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


async def run_weekly_supplier_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Execute Monday 08:00 supplier completeness patrol under `lock:job:weekly_supplier_patrol`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(WEEKLY_SUPPLIER_LOCK_NAME)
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
            "checked_count": 0,
            "warning_count": 0,
        }

    try:
        res = await save_or_patrol_suppliers(
            session,
            None,
            SupplierSaveAndPatrolRequest(mode="WEEKLY_PATROL"),
            today=today,
        )
        return {
            "status": "COMPLETED",
            "checked_count": res.checked_count,
            "active_count": res.active_count,
            "warning_count": len(res.warning_items),
            "warning_supplier_codes": [w.supplier_code for w in res.warning_items],
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_sample_overdue_and_escalate")
def scan_sample_overdue_and_escalate() -> dict[str, Any]:
    """JOB-002: Daily 09:00 Asia/Shanghai sample overdue & >24h abnormal CHK-NEW2 escalation."""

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
                return await run_sample_overdue_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


@celery_app.task(name="app.tasks.patrol.scan_supplier_profile_completeness")
def scan_supplier_profile_completeness() -> dict[str, Any]:
    """Monday 08:00 Asia/Shanghai supplier 7-item completeness & license expiry CHK-NEW1 patrol."""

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
                return await run_weekly_supplier_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


async def run_supplier_incident_overdue_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Execute 48h supplier fulfillment incident overdue CHK-NEW1 patrol under Redis lock."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(SUPPLIER_INCIDENT_OVERDUE_LOCK_NAME)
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
            "overdue_incident_nos": [],
            "ticket_nos": [],
        }

    try:
        res = await execute_supplier_incident_workflow(
            session,
            None,
            SupplierIncidentWorkflowRequest(action="OVERDUE_PATROL"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "checked_count": res.checked_count,
            "overdue_incident_nos": res.overdue_incident_nos,
            "ticket_nos": res.ticket_nos,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_supplier_incident_overdue")
def scan_supplier_incident_overdue() -> dict[str, Any]:
    """Every-2h Asia/Shanghai 48h unclosed supplier fulfillment incident CHK-NEW1 escalation patrol."""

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
                return await run_supplier_incident_overdue_patrol_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
