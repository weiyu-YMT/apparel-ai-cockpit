"""Async Redis 7 client lifecycle, Spec 07 keyspace constants, and live probe."""

from __future__ import annotations

import asyncio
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


def _parse_db_index(redis_url: str) -> int:
    parsed = urlparse(redis_url)
    path = parsed.path.lstrip("/")
    if path.isdigit():
        return int(path)
    return 0


def init_redis(settings: Settings | None = None) -> aioredis.Redis:
    """Initialize global async Redis client."""
    global _redis_client
    if _redis_client is None:
        cfg = settings or get_settings()
        _redis_client = aioredis.from_url(
            cfg.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
            socket_timeout=cfg.HEALTH_PROBE_TIMEOUT_SEC,
        )
    return _redis_client


def get_redis() -> aioredis.Redis:
    """Return initialized async Redis client."""
    return init_redis()


async def close_redis() -> None:
    """Close global async Redis client and release connections."""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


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
