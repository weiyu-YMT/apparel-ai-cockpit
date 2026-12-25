"""Health check endpoints: canonical GET /api/v1/healthz and root GET /healthz alias."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.core.database import probe_postgres
from app.core.exceptions import ErrorCode
from app.core.logging import get_trace_id, now_shanghai_iso
from app.core.redis_client import probe_redis
from app.core.storage import probe_minio
from app.schemas.common import ApiResponse
from app.schemas.health import HealthData, HealthDependencies

router = APIRouter(tags=["System"])


async def _run_healthz() -> JSONResponse:
    """Probe PostgreSQL 16, Redis 7, and MinIO dual buckets concurrently."""
    settings = get_settings()
    trace_id = get_trace_id()

    pg_status, redis_status, minio_status = await asyncio.gather(
        probe_postgres(settings),
        probe_redis(settings),
        probe_minio(settings),
    )

    failed_deps: list[str] = []
    if not pg_status.ok:
        failed_deps.append("postgres")
    if not redis_status.ok:
        failed_deps.append("redis")
    if not minio_status.ok:
        failed_deps.append("minio")

    is_healthy = len(failed_deps) == 0
    health_data = HealthData(
        status="healthy" if is_healthy else "degraded",
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        env=settings.APP_ENV,
        timezone=settings.TZ,
        checked_at=now_shanghai_iso(),
        dependencies=HealthDependencies(
            postgres=pg_status,
            redis=redis_status,
            minio=minio_status,
        ),
    )

    if is_healthy:
        envelope = ApiResponse[HealthData](
            code=0,
            message="OK",
            trace_id=trace_id,
            data=health_data,
        )
        http_status = status.HTTP_200_OK
    else:
        envelope = ApiResponse[HealthData](
            code=int(ErrorCode.DEPENDENCY_OR_AI_UNAVAILABLE),
            message=f"服务依赖健康检查未通过: {', '.join(failed_deps)}",
            trace_id=trace_id,
            data=health_data,
        )
        http_status = status.HTTP_503_SERVICE_UNAVAILABLE

    return JSONResponse(
        status_code=http_status,
        content=envelope.model_dump(mode="json"),
        headers={
            "Cache-Control": "no-store",
            "X-Request-Id": trace_id,
        },
    )


@router.get(
    "/healthz",
    response_model=ApiResponse[HealthData],
    summary="系统基础设施健康探针 (PG16 / Redis 7 / MinIO 双桶)",
    responses={
        200: {"description": "全部基础设施探针通过"},
        503: {"description": "任一基础设施探针失败 (code=50301)"},
    },
)
async def healthz_endpoint() -> JSONResponse:
    """Canonical /api/v1/healthz and root /healthz probe handler."""
    return await _run_healthz()
