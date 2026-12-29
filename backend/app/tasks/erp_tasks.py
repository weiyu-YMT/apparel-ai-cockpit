"""Celery JOB-004 daily ERP sync consistency patrol with Redis distributed lock."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from typing import Any, cast

import redis.asyncio as aioredis
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.erp_adapter import ErpDualChannelAdapter
from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.schemas.erp import ErpSnapshotInput, ErpSyncAndCheckRequest
from app.services.erp_sync_service import execute_erp_sync_and_check
from app.tasks.celery_app import celery_app

ERP_PATROL_LOCK_NAME = "erp_sync_patrol"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


async def run_erp_sync_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    adapter: ErpDualChannelAdapter | None = None,
    erp_snapshots: list[ErpSnapshotInput] | None = None,
) -> dict[str, Any]:
    """Execute JOB-004 under single-instance Redis lock `lock:job:erp_sync_patrol`."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(ERP_PATROL_LOCK_NAME)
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
            "synced_count": 0,
            "abnormal_count": 0,
        }

    try:
        res = await execute_erp_sync_and_check(
            session,
            None,
            ErpSyncAndCheckRequest(mode="BATCH_PATROL", erp_snapshots=erp_snapshots),
            adapter=adapter,
        )
        return {
            "status": "COMPLETED",
            "synced_count": res.synced_count,
            "abnormal_count": len(res.diff_abnormal_spus),
            "abnormal_spu_codes": [a.spu_code for a in res.diff_abnormal_spus],
            "unpaused_spu_codes": res.unpaused_spu_codes,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.integration.run_daily_erp_sync_patrol")
def run_daily_erp_sync_patrol() -> dict[str, Any]:
    """JOB-004: Daily 09:30 Asia/Shanghai patrol comparing published SPUs against ERP."""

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
                return await run_erp_sync_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
