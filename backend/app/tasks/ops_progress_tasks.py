"""Celery scheduled Friday 20:00 work-progress CHK-013 patrol task (DEV-028 / JOB-011 Friday leg)."""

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

from app.core.audit import write_audit_log
from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.logging import SHANGHAI_TZ
from app.core.redis_client import RedisKeys, close_redis, get_redis
from app.models.channel import OpsReviewCompetitorInsight
from app.rules.alert_engine import AlertEngine
from app.rules.competitor_and_knowledge_engine import parse_chk005_thresholds
from app.rules.rule_loader import RuleLoader
from app.schemas.ops_insight_progress import TeamProgressAndKnowledgeRequest
from app.services.ops_insight_progress_service import run_team_progress_and_knowledge
from app.tasks.celery_app import celery_app

WEEKLY_PROGRESS_CHK013_LOCK_NAME = "weekly_progress_chk013"
MONDAY_GOVERNANCE_CHK014_LOCK_NAME = "weekly_governance_monday"
MONDAY_BENCHMARK_CHK005_LOCK_NAME = "weekly_competitor_benchmark_chk005"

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
            await close_redis()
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
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())


async def run_monday_competitor_benchmark_chk005_job(
    session: AsyncSession,
    *,
    period_code: str | None = None,
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-011 Monday 08:00 leg: patrol overdue competitor review benchmarks & unticketed pain points (CHK-005)."""
    client = redis_client if redis_client is not None else get_redis()
    lock_key = RedisKeys.job_lock_key(MONDAY_BENCHMARK_CHK005_LOCK_NAME)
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
            "checked_spu_cnt": 0,
            "overdue_spus": [],
            "generated_tickets": [],
        }

    try:
        current = (
            datetime.now(SHANGHAI_TZ)
            if now is None
            else (now.replace(tzinfo=SHANGHAI_TZ) if now.tzinfo is None else now.astimezone(SHANGHAI_TZ))
        )
        iso = current.isocalendar()
        eff_period = (period_code or f"{iso.year}-W{iso.week:02d}").strip()
        chk005_rule = await RuleLoader.get_rule(session, "CHK-005")
        min_sample_size, _min_self_neg_rate, _min_ratio = parse_chk005_thresholds(
            chk005_rule.threshold_params if chk005_rule else None
        )

        cutoff_14d = current - timedelta(days=14)
        cutoff_7d = current - timedelta(days=7)

        recent_self_rows = (
            await session.execute(
                select(OpsReviewCompetitorInsight)
                .where(
                    OpsReviewCompetitorInsight.is_deleted.is_(False),
                    OpsReviewCompetitorInsight.insight_type == "SELF_REVIEW_LOOK",
                    OpsReviewCompetitorInsight.updated_at >= cutoff_14d,
                )
                .order_by(OpsReviewCompetitorInsight.updated_at.desc())
            )
        ).scalars().all()

        recent_bench_rows = (
            await session.execute(
                select(OpsReviewCompetitorInsight)
                .where(
                    OpsReviewCompetitorInsight.is_deleted.is_(False),
                    OpsReviewCompetitorInsight.insight_type == "COMPETITOR_EVAL_BENCH",
                    OpsReviewCompetitorInsight.updated_at >= cutoff_14d,
                )
                .order_by(OpsReviewCompetitorInsight.updated_at.desc())
            )
        ).scalars().all()

        recent_bench_spus_7d: set[str] = set()
        generated_tickets: list[str] = []

        # 1. Catch any recent benchmark insight with self-only pain points lacking a ticket
        for brow in recent_bench_rows:
            bjson = brow.benchmark_diff_json if isinstance(brow.benchmark_diff_json, dict) else {}
            b_spu = str(bjson.get("spu_code") or brow.target_key.split(":", 1)[0]).strip().upper()
            if brow.updated_at >= cutoff_7d and b_spu:
                recent_bench_spus_7d.add(b_spu)

            pains = [
                d
                for d in (bjson.get("benchmark_diffs") or [])
                if isinstance(d, dict) and bool(d.get("is_self_only_pain_point"))
            ]
            if pains and not bjson.get("chk005_ticket_no"):
                labels = [str(p.get("theme_label") or p.get("theme_code") or "") for p in pains[:3]]
                tkt = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-005",
                    target_entity_type="SPU_REVIEW_BENCHMARK",
                    target_entity_key=f"{b_spu}:{brow.period_code}",
                    error_summary=(
                        f"JOB-011周一巡检：{b_spu} 竞品评价对标存在仅己方突出痛点"
                        f"（{'、'.join(labels)}），须产品与运营联合复盘改善"
                    ),
                    assignee_user_id=int(brow.updated_by or brow.created_by or 0),
                    ai_evidence_snapshot={
                        "spu_code": b_spu,
                        "period_code": brow.period_code,
                        "pain_themes": labels,
                    },
                    actor_user_id=0,
                    now=current,
                )
                generated_tickets.append(tkt.ticket_no)

        # 2. Detect eligible active hot SPUs (>= min_sample_size reviews) overdue for weekly benchmark
        seen_spus: set[str] = set()
        overdue_spus: list[str] = []
        for srow in recent_self_rows:
            spu_code = srow.target_key.strip().upper()
            if not spu_code or spu_code in seen_spus:
                continue
            seen_spus.add(spu_code)
            payload = (
                srow.selling_points_and_looks_json
                if isinstance(srow.selling_points_and_looks_json, dict)
                else {}
            )
            review_cnt = int(payload.get("total_reviews_cnt") or 0)
            if review_cnt < min_sample_size:
                continue
            if spu_code not in recent_bench_spus_7d:
                overdue_spus.append(spu_code)
                tkt_ov = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-005",
                    target_entity_type="SPU_BENCHMARK_OVERDUE",
                    target_entity_key=f"{spu_code}:{eff_period}",
                    error_summary=(
                        f"JOB-011周一巡检：热销款 {spu_code} 近14天已累计 {review_cnt} 条脱敏评价"
                        f"（>= 最小样本 {min_sample_size}），近7天尚未完成同价位竞品评价对标"
                    ),
                    assignee_user_id=int(srow.updated_by or srow.created_by or 0),
                    ai_evidence_snapshot={
                        "spu_code": spu_code,
                        "period_code": eff_period,
                        "self_review_cnt": review_cnt,
                        "min_sample_size": min_sample_size,
                    },
                    actor_user_id=0,
                    now=current,
                )
                generated_tickets.append(tkt_ov.ticket_no)

        if generated_tickets:
            await write_audit_log(
                session,
                module_code="M04_OPS_INSIGHT",
                action_code="JOB_011_MONDAY_CHK005_PATROL",
                entity_type="ops_review_competitor_insight",
                entity_id=eff_period,
                before_snapshot={},
                after_snapshot={
                    "checked_spu_cnt": len(seen_spus),
                    "overdue_spus": overdue_spus,
                    "generated_tickets": generated_tickets,
                },
                operator_id=0,
                operator_name_role="JOB-011(SYSTEM)",
                flush=True,
            )
            await session.commit()

        return {
            "status": "COMPLETED",
            "period_code": eff_period,
            "checked_spu_cnt": len(seen_spus),
            "overdue_spus": overdue_spus,
            "generated_tickets": generated_tickets,
        }
    finally:
        await cast(
            Awaitable[Any],
            client.eval(_LUA_RELEASE_JOB_LOCK, 1, lock_key, lock_token),
        )


@celery_app.task(name="app.tasks.patrol.scan_monday_competitor_benchmark_chk005")
def scan_monday_competitor_benchmark_chk005() -> dict[str, Any]:
    """JOB-011 Monday 08:00 Asia/Shanghai competitor review benchmark CHK-005 patrol on `queue_patrol`."""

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
                return await run_monday_competitor_benchmark_chk005_job(
                    session, redis_client=redis_client
                )
        finally:
            await redis_client.aclose()
            await close_redis()
            await engine.dispose()

    return asyncio.run(_run())
