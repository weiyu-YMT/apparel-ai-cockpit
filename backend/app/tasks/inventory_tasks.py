"""Celery scheduled patrol tasks for DEV-018 & DEV-027 (JOB-005, JOB-006 & JOB-014 18:00 CHK-048)."""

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
from app.schemas.inventory_orders import InventoryRecalcAndReportRequest, ShopHealthMonitorRequest
from app.services.inventory_service import recalculate_and_report_inventory
from app.services.order_aging_service import run_order_overdue_monitor
from app.tasks.celery_app import celery_app

INVENTORY_RECALC_LOCK_NAME = "inv_recalc"
ORDER_AGING_LOCK_NAME = "order_aging"
ABNORMAL_STOCK_1800_LOCK_NAME = "abnormal_stock_1800"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_inventory_recalc_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-005: 6x daily sellable inventory recalc & CHK-006 guard (+ post-18:00 CHK-048 safety check)."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(INVENTORY_RECALC_LOCK_NAME)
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
            "updated_sku_cnt": 0,
            "low_stock_alert_cnt": 0,
        }

    try:
        res = await recalculate_and_report_inventory(
            session,
            None,
            InventoryRecalcAndReportRequest(action="RECALC_ALL", force=True),
            redis_client=client,
            now=now,
        )
        patrol_res = await recalculate_and_report_inventory(
            session,
            None,
            InventoryRecalcAndReportRequest(
                action="PATROL_UNREPORTED_1800",
                patrol_at=now,
            ),
            redis_client=client,
            now=now,
        )
        return {
            "status": "COMPLETED",
            "calc_batch_no": res.calc_batch_no,
            "updated_sku_cnt": res.updated_sku_cnt,
            "low_stock_alert_cnt": res.low_stock_alert_cnt,
            "negative_pool_cnt": res.negative_pool_cnt,
            "chk006_tickets": res.chk006_tickets,
            "unreported_alert_cnt": patrol_res.unreported_alert_cnt,
            "chk048_tickets": patrol_res.chk048_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


async def run_abnormal_stock_1800_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-014: Daily 18:05 Asia/Shanghai patrol escalating un-reported abnormal stock -> CHK-048 GM."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(ABNORMAL_STOCK_1800_LOCK_NAME)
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
            "unreported_alert_cnt": 0,
            "chk048_tickets": [],
        }

    try:
        res = await recalculate_and_report_inventory(
            session,
            None,
            InventoryRecalcAndReportRequest(
                action="PATROL_UNREPORTED_1800",
                patrol_at=now,
            ),
            redis_client=client,
            now=now,
        )
        return {
            "status": "COMPLETED",
            "calc_batch_no": res.calc_batch_no,
            "cutoff_hhmm": res.cutoff_hhmm,
            "cutoff_reached": res.cutoff_reached,
            "unreported_alert_cnt": res.unreported_alert_cnt,
            "chk048_tickets": res.chk048_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


async def run_order_aging_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-006: Every 2h pending order 4-tier aging patrol (CHK-007) under `lock:job:order_aging`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(ORDER_AGING_LOCK_NAME)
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
            "processed_cnt": 0,
            "alert_triggered_cnt": 0,
        }

    try:
        res = await run_order_overdue_monitor(
            session,
            None,
            ShopHealthMonitorRequest(monitor_type="ORDER_OVERDUE"),
            now=now,
        )
        return {
            "status": "COMPLETED",
            "processed_cnt": res.processed_cnt,
            "alert_triggered_cnt": res.alert_triggered_cnt,
            "chk007_tickets": res.chk007_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.inventory.run_sellable_inventory_recalc")
def run_sellable_inventory_recalc() -> dict[str, Any]:
    """JOB-005 Celery task on `queue_inventory` (08/11/14/17/20/23 Asia/Shanghai)."""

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
                return await run_inventory_recalc_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


@celery_app.task(name="app.tasks.inventory.run_abnormal_stock_1800_patrol")
def run_abnormal_stock_1800_patrol() -> dict[str, Any]:
    """JOB-014 Celery task on `queue_inventory` (daily 18:05 Asia/Shanghai CHK-048 patrol)."""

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
                return await run_abnormal_stock_1800_patrol_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


@celery_app.task(name="app.tasks.integration.run_pending_order_aging_patrol")
def run_pending_order_aging_patrol() -> dict[str, Any]:
    """JOB-006 Celery task on `queue_integration` (every 2h 08:15-22:15 Asia/Shanghai)."""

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
                return await run_order_aging_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
