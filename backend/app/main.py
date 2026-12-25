"""FastAPI application entry point, lifecycle hooks, middlewares, and route mounts."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import RequestResponseEndpoint

from app.api.v1.health import healthz_endpoint
from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.database import dispose_db_engine, init_db_engine
from app.core.desensitize import CostDesensitizationMiddleware
from app.core.exceptions import register_exception_handlers
from app.core.logging import (
    configure_logging,
    generate_trace_id,
    reset_trace_id,
    set_trace_id,
)
from app.core.redis_client import close_redis, init_redis
from app.core.storage import close_storage, init_storage
from app.schemas.common import ApiResponse
from app.schemas.health import HealthData

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize and gracefully tear down PG16, Redis 7, and MinIO clients."""
    settings = get_settings()
    configure_logging()
    init_db_engine(settings)
    init_redis(settings)
    init_storage(settings)
    logger.info("Backend service initialized (env=%s, tz=%s)", settings.APP_ENV, settings.TZ)
    try:
        yield
    finally:
        close_storage()
        await close_redis()
        await dispose_db_engine()
        logger.info("Backend service resources closed")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = get_settings()

    application = FastAPI(
        title="服装多渠道电商 AI 协同执行、管理检查与总经理驾驶舱 API",
        version=settings.APP_VERSION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    # Innermost: Layer-2 pure ASGI RULE-036 physical cost-field stripping middleware
    application.add_middleware(CostDesensitizationMiddleware)

    @application.middleware("http")
    async def request_trace_middleware(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        incoming_id = request.headers.get("X-Request-Id", "").strip()
        trace_id = incoming_id[:64] if incoming_id else generate_trace_id()
        token = set_trace_id(trace_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-Id"] = trace_id
            return response
        finally:
            reset_trace_id(token)

    # Outermost: CORS headers applied even on 401/403/500 responses
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ALLOW_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-Id"],
    )

    register_exception_handlers(application)

    # Canonical /api/v1/* endpoints
    application.include_router(api_v1_router)

    # Root /healthz alias satisfying Spec 07 DEV-001 DoD verbatim
    application.add_api_route(
        "/healthz",
        healthz_endpoint,
        methods=["GET"],
        response_model=ApiResponse[HealthData],
        tags=["System"],
        summary="健康检查根路径别名 (等价于 GET /api/v1/healthz)",
    )

    return application


app = create_app()
