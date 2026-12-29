"""Async Redis 7 client lifecycle, Spec 07 keyspace constants, and live probe."""

from __future__ import annotations

import asyncio
import contextlib
import time
from urllib.parse import urlparse

import redis.asyncio as aioredis

from app.core.config import Settings, get_settings
from app.schemas.health import RedisProbeStatus


class RedisKeys:
    """Spec 07 Ch6.2 canonical Redis keyspace templates and TTLs (seconds)."""

    IDEMPOTENCY = "idem:{api_code}:{idempotency_key}"
    IDEMPOTENCY_TTL_SEC = 86_400  # 24h

    RULES_ALL_ACTIVE = "cfg:rules:all_active"
    RULES_CACHE_TTL_SEC = 300  # 5m

    JOB_LOCK = "lock:job:{job_name}"
    JOB_LOCK_DEFAULT_TTL_SEC = 900  # 15m (10~30m range)

    CS_SPU_CARD = "cs:spu_card:{spu_code}"
    CS_SPU_CARD_TTL_SEC = 600  # 10m

    ALERT_ESCALATE_CD = "alert:escalate_cd:{ticket_no}"
    ALERT_ESCALATE_CD_TTL_SEC = 7_200  # 2h

    @classmethod
    def idempotency_key(cls, api_code: str, key: str, scope: str | None = None) -> str:
        if scope:
            return f"idem:{api_code}:{scope}:{key}"
        return cls.IDEMPOTENCY.format(api_code=api_code, idempotency_key=key)

    @classmethod
    def job_lock_key(cls, job_name: str) -> str:
        return cls.JOB_LOCK.format(job_name=job_name)

    @classmethod
    def cs_spu_card_key(cls, spu_code: str) -> str:
        return cls.CS_SPU_CARD.format(spu_code=spu_code)

    @classmethod
    def alert_escalate_cd_key(cls, ticket_no: str) -> str:
        return cls.ALERT_ESCALATE_CD.format(ticket_no=ticket_no)


_redis_client: aioredis.Redis | None = None
_redis_loop: asyncio.AbstractEventLoop | None = None


def _get_running_loop_or_none() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _parse_db_index(redis_url: str) -> int:
    parsed = urlparse(redis_url)
    path = parsed.path.lstrip("/")
    if path.isdigit():
        return int(path)
    return 0


def init_redis(settings: Settings | None = None) -> aioredis.Redis:
    """Initialize (or safely rebuild across asyncio.run event loops) async Redis client."""
    global _redis_client, _redis_loop
    running_loop = _get_running_loop_or_none()

    needs_rebuild = _redis_client is None or (
        (_redis_loop is not None and _redis_loop.is_closed())
        or (running_loop is not None and _redis_loop is not running_loop)
    )

    if needs_rebuild:
        cfg = settings or get_settings()
        _redis_client = aioredis.from_url(
            cfg.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
            socket_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
        )
        _redis_loop = running_loop

    assert _redis_client is not None
    return _redis_client


def get_redis() -> aioredis.Redis:
    """Return initialized async Redis client bound to the current active event loop."""
    return init_redis()


async def close_redis() -> None:
    """Close global async Redis client cleanly and reset loop tracking."""
    global _redis_client, _redis_loop
    client = _redis_client
    loop_bound = _redis_loop
    _redis_client = None
    _redis_loop = None
    if client is not None:
        if loop_bound is not None and loop_bound.is_closed():
            return
        with contextlib.suppress(RuntimeError):
            await client.aclose()


async def probe_redis(settings: Settings | None = None) -> RedisProbeStatus:
    """Actively probe Redis 7 with PING."""
    cfg = settings or get_settings()
    db_index = _parse_db_index(cfg.REDIS_URL)
    start = time.perf_counter()

    try:
        client = get_redis()
        pong = await asyncio.wait_for(client.ping(), timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC)
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        if not pong:
            return RedisProbeStatus(
                ok=False,
                latency_ms=latency_ms,
                db_index=db_index,
                error="Redis PING returned falsy response",
            )
        return RedisProbeStatus(
            ok=True,
            latency_ms=latency_ms,
            db_index=db_index,
            error=None,
        )
    except Exception as exc:
        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return RedisProbeStatus(
            ok=False,
            latency_ms=latency_ms,
            db_index=db_index,
            error=cfg.sanitize_text(f"{type(exc).__name__}: {exc}"),
        )
