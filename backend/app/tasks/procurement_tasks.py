"""Celery scheduled patrol tasks for DEV-019 (JOB-001 delivery scan & JOB-009 WMS reconcile)."""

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
from app.schemas.procurement import FulfillmentAndInboundRequest
from app.services.procurement_reconcile_service import run_fulfillment_and_inbound_reconcile
from app.tasks.celery_app import celery_app

PO_DELIVERY_SCAN_LOCK_NAME = "po_delivery_scan"
WMS_PO_RECONCILE_LOCK_NAME = "wms_po_reconcile"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_po_delivery_scan_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-001: Daily 08:30 PO delivery deadline & overdue patrol (`CHK-056`) under Redis lock."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(PO_DELIVERY_SCAN_LOCK_NAME)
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
            "due_soon_po_nos": [],
            "overdue_po_nos": [],
            "tickets": [],
        }

    try:
        res = await run_fulfillment_and_inbound_reconcile(
            session,
            None,
            FulfillmentAndInboundRequest(mode="DAILY_DELIVERY_PATROL"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "due_soon_po_nos": res.due_soon_po_nos,
            "overdue_po_nos": res.overdue_po_nos,
            "tickets": res.ticket_nos,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


async def run_wms_po_reconcile_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-009: Daily 21:00 WMS 24h inbound timeout & ±3% net-inbound tolerance patrol (`CHK-047`)."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(WMS_PO_RECONCILE_LOCK_NAME)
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
            "over_tolerance_cnt": 0,
            "timeout_24h_cnt": 0,
            "tickets": [],
        }

    try:
        res = await run_fulfillment_and_inbound_reconcile(
            session,
            None,
            FulfillmentAndInboundRequest(mode="RECONCILE_INBOUND"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "reconciled_cnt": len(res.all_reconciled_rows),
            "over_tolerance_cnt": len(res.over_po_detail_rows),
            "timeout_24h_cnt": len(res.timeout_24h_rows),
            "tickets": res.ticket_nos,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_po_delivery_deadlines")
def scan_po_delivery_deadlines() -> dict[str, Any]:
    """JOB-001 Celery task on `queue_patrol` (daily 08:30 Asia/Shanghai)."""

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
                return await run_po_delivery_scan_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


@celery_app.task(name="app.tasks.integration.run_wms_po_inbound_reconcile")
def run_wms_po_inbound_reconcile() -> dict[str, Any]:
    """JOB-009 Celery task on `queue_integration` (daily 21:00 Asia/Shanghai)."""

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
                return await run_wms_po_reconcile_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
