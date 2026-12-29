"""Celery scheduled patrol tasks for DEV-016 (JOB-007 promo/price guard & JOB-008 compliance)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable
from datetime import datetime, timedelta
from typing import Any, cast

import redis.asyncio as aioredis
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.models.channel import OpsChannelInventorySnap
from app.models.product import ProdSkuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.rule_loader import RuleLoader
from app.schemas.risk_compliance import PatrolScanRequest, PriceLedgerRequest
from app.services.banner_patrol_service import BannerProbeCallable
from app.services.risk_compliance_service import (
    execute_price_ledger_action,
    run_compliance_patrol_scan,
)
from app.services.shop_health_service import patrol_traffic_and_returns_from_snapshots
from app.tasks.celery_app import celery_app

PROMO_PRICE_GUARD_LOCK_NAME = "promo_price_guard"
DAILY_COMPLIANCE_PATROL_LOCK_NAME = "daily_compliance_health"
BANNER_PATROL_LOCK_NAME = "banner_patrol"

_LUA_RELEASE_JOB_LOCK = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def _parse_iso_dt(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=SHANGHAI_TZ)
    return parsed.astimezone(SHANGHAI_TZ)


async def run_promo_and_price_guard_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-007: Every 15m sweep of expired welfare SKUs (CHK-008) & expired promo banners (CHK-022)."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(PROMO_PRICE_GUARD_LOCK_NAME)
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
            "frozen_sku_codes": [],
            "expired_promo_tickets": [],
        }

    try:
        if now is None:
            current = datetime.now(SHANGHAI_TZ)
        elif now.tzinfo is None:
            current = now.replace(tzinfo=SHANGHAI_TZ)
        else:
            current = now.astimezone(SHANGHAI_TZ)

        # 1. Sweep expired registered welfare SKUs -> freeze + CHK-008
        welfare_res = await execute_price_ledger_action(
            session,
            None,
            PriceLedgerRequest(action="PATROL_PRICE_LEDGER"),
            now=current,
        )

        # 2. Sweep expired promo snapshots still marked banner_still_online -> CHK-022
        rule_cfg = await RuleLoader.get_rule(session, "CHK-022")
        grace_minutes = rule_cfg.get_int("offline_grace_minutes", 15) if rule_cfg else 15

        snaps = (
            await session.execute(
                select(OpsChannelInventorySnap, ProdSkuMaster.sku_code)
                .join(ProdSkuMaster, OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                .where(
                    OpsChannelInventorySnap.is_deleted.is_(False),
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).all()

        expired_promo_tickets: list[str] = []
        for snap, sku_code in snaps:
            pj = snap.promo_recalc_snapshot_json
            if not isinstance(pj, dict) or not pj.get("banner_still_online"):
                continue
            end_dt = _parse_iso_dt(pj.get("activity_end_at"))
            if end_dt is None:
                continue
            if current > end_dt + timedelta(minutes=grace_minutes):
                activity_id = str(pj.get("activity_id") or f"SNAP-{snap.id}")
                ch_code = str(pj.get("channel_code") or "TMALL")
                tkt = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-022",
                    target_entity_type="PROMO_ACTIVITY_SKU",
                    target_entity_key=f"{activity_id}:{sku_code}",
                    error_summary=(
                        f"JOB-007巡检：活动 {activity_id}({ch_code}) SKU {sku_code} "
                        f"已结束超 {grace_minutes} 分钟但促销横幅仍在线未下线"
                    ),
                    assignee_user_id=int(snap.updated_by or snap.created_by),
                    ai_evidence_snapshot={
                        "activity_id": activity_id,
                        "channel_code": ch_code,
                        "sku_code": str(sku_code),
                        "activity_end_at": str(pj.get("activity_end_at")),
                        "banner_still_online": True,
                    },
                    actor_user_id=0,
                    now=current,
                )
                expired_promo_tickets.append(tkt.ticket_no)

        if expired_promo_tickets:
            await session.commit()

        return {
            "status": "COMPLETED",
            "frozen_sku_codes": welfare_res.frozen_sku_codes,
            "welfare_tickets": welfare_res.alert_tickets,
            "expired_promo_tickets": expired_promo_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


async def run_daily_compliance_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-008: Scheduled omnichannel compliance sweep (10:00 & 18:00 Asia/Shanghai)."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(DAILY_COMPLIANCE_PATROL_LOCK_NAME)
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
            "scanned_cnt": 0,
            "high_hits": 0,
            "low_hits": 0,
        }

    try:
        res = await run_compliance_patrol_scan(
            session,
            None,
            PatrolScanRequest(
                scan_scopes=[
                    "BANNER_LINK",
                    "MAIN_IMG",
                    "SIZE_TABLE",
                    "FABRIC_HANGTAG",
                    "LIVE_SCRIPT",
                ],
                is_full_shop_scan=True,
            ),
            redis_client=client,
            now=now,
        )
        health_res = await patrol_traffic_and_returns_from_snapshots(session, now=now)
        all_tickets = [h.ticket_no for h in res.hit_details if h.ticket_no]
        all_tickets.extend(health_res["chk009_tickets"])
        all_tickets.extend(health_res["chk010_tickets"])
        return {
            "status": "COMPLETED",
            "job_id": res.job_id,
            "scanned_cnt": res.scanned_cnt,
            "health_scanned_spu_cnt": health_res["scanned_spu_cnt"],
            "high_hits": res.hit_summary.HIGH,
            "medium_hits": res.hit_summary.MEDIUM + len(health_res["chk010_tickets"]),
            "low_hits": res.hit_summary.LOW + len(health_res["chk009_tickets"]),
            "chk009_tickets": health_res["chk009_tickets"],
            "chk010_tickets": health_res["chk010_tickets"],
            "tickets": all_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.ai_patrol.run_promo_and_price_guard")
def run_promo_and_price_guard() -> dict[str, Any]:
    """JOB-007 Celery task on `queue_ai_patrol` (every 15 min Asia/Shanghai)."""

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
                return await run_promo_and_price_guard_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


@celery_app.task(name="app.tasks.ai_patrol.run_daily_compliance_patrol")
def run_daily_compliance_patrol() -> dict[str, Any]:
    """JOB-008 Celery task on `queue_ai_patrol` (10:00 & 18:00 Asia/Shanghai)."""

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
                return await run_daily_compliance_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


async def run_banner_deadlink_patrol_job(
    session: AsyncSession,
    *,
    redis_client: Redis | None = None,
    probe_callable: BannerProbeCallable | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-003: Daily 09:05 Asia/Shanghai 4-channel homepage banner dead-link & SPU-match patrol."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(BANNER_PATROL_LOCK_NAME)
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
            "scanned_cnt": 0,
            "tickets": [],
            "degraded_to_manual": False,
        }

    try:
        res = await run_compliance_patrol_scan(
            session,
            None,
            PatrolScanRequest(
                scan_scopes=["BANNER_LINK"],
                probe_live_urls=True,
                is_full_shop_scan=False,
            ),
            redis_client=client,
            banner_probe_callable=probe_callable,
            now=now,
        )
        return {
            "status": "COMPLETED",
            "job_id": res.job_id,
            "scanned_cnt": res.scanned_cnt,
            "medium_hits": res.hit_summary.MEDIUM,
            "tickets": [h.ticket_no for h in res.hit_details if h.ticket_no],
            "degraded_to_manual": res.banner_degraded_to_manual,
            "manual_checklist_cnt": len(res.manual_banner_checklist),
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.ai_patrol.run_banner_deadlink_patrol")
def run_banner_deadlink_patrol() -> dict[str, Any]:
    """JOB-003 Celery task on `queue_ai_patrol` (09:05 daily Asia/Shanghai)."""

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
                return await run_banner_deadlink_patrol_job(session, redis_client=redis_client)
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
