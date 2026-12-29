"""Celery async tasks for DEV-030 AI white-bg pipeline & DEV-031 pgvector visual indexing."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import get_settings
from app.core.database import create_app_engine
from app.core.exceptions import BizError
from app.core.redis_client import close_redis
from app.core.security import RoleCode, UserContext, WorkbenchTier, build_user_context
from app.models.governance import SysUser
from app.schemas.cs import CsVisualVectorIndexRequest
from app.schemas.visual_listing import CraftComplexityTag, WhiteBgPipelineRequest
from app.tasks.celery_app import celery_app

logger = logging.getLogger(__name__)

VectorIndexDispatcher = Callable[[str, int, int], str | None]


def _build_worker_user_context(user: SysUser | None, actor_user_id: int) -> UserContext:
    if user is not None:
        return build_user_context(user)
    return UserContext(
        user_id=actor_user_id,
        username="system_ai_worker",
        real_name="AI视觉处理工作节点",
        dept_code="VISUAL",
        dept_name="视觉组",
        tier_level=WorkbenchTier.EMP,
        available_tiers=(WorkbenchTier.EMP,),
        roles=(RoleCode.ROLE_DESIGNER.value,),
        managed_channels=(),
        perm_codes=("visual:package:read", "visual:package:write", "visual:white_bg:run"),
        can_view_cost=False,
        mask_cost_price=True,
    )


async def run_white_bg_pipeline_async(
    *,
    spu_code: str,
    actor_user_id: int = 0,
    craft_tags: list[CraftComplexityTag] | None = None,
    exposure_ev: str | None = None,
    crop_keys: list[str] | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """Execute one locked-texture white-bg pipeline job inside an isolated async DB session."""
    from app.services.visual_fidelity_service import execute_white_bg_pipeline

    settings = get_settings()
    engine = create_app_engine(settings)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as session:
            actor: SysUser | None = None
            if actor_user_id > 0:
                actor = (
                    await session.execute(
                        select(SysUser).where(
                            SysUser.id == actor_user_id,
                            SysUser.is_deleted.is_(False),
                        )
                    )
                ).scalar_one_or_none()
            user_ctx = _build_worker_user_context(actor, actor_user_id)
            req = WhiteBgPipelineRequest(
                action="RUN_WHITE_BG",
                spu_code=spu_code,
                craft_tags=list(craft_tags or []),
                exposure_ev=Decimal(exposure_ev) if exposure_ev is not None else None,
                crop_keys=list(crop_keys) if crop_keys else None,
                async_mode=False,
                version=version,
            )
            resp = await execute_white_bg_pipeline(
                session,
                user_ctx,
                req,
                client_ip="celery-worker",
            )
            return {
                "status": "COMPLETED",
                "spu_code": resp.spu_code,
                "package_id": resp.package_id,
                "pipeline_status": resp.pipeline_status,
                "route_mode": resp.route_mode,
                "white_bg_route_mode": resp.white_bg_route_mode,
                "color_delta_e": resp.color_delta_e,
                "texture_ssim": resp.texture_ssim,
                "ssim_circuit_broken": resp.ssim_circuit_broken,
                "degraded_to_manual": resp.degraded_to_manual,
                "generated_crop_count": len(resp.generated_crops),
                "version": resp.version,
            }
    finally:
        await close_redis()
        await engine.dispose()


async def index_visual_package_vectors_async(
    *,
    spu_code: str,
    package_id: int | None = None,
    actor_user_id: int = 0,
    session: AsyncSession | None = None,
) -> dict[str, Any]:
    """Extract multi-scale 512-dim visual vectors & upsert into PG16 pgvector HNSW (REQ-054)."""
    from app.services.cs_image_search_service import index_visual_package_vectors

    async def _run_with_session(db: AsyncSession) -> dict[str, Any]:
        actor: SysUser | None = None
        if actor_user_id > 0:
            actor = (
                await db.execute(
                    select(SysUser).where(
                        SysUser.id == actor_user_id,
                        SysUser.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
        user_ctx = _build_worker_user_context(actor, actor_user_id)
        req = CsVisualVectorIndexRequest(
            spu_code=spu_code,
            package_id=package_id,
            images=[],
            include_storage_assets=True,
        )
        try:
            resp = await index_visual_package_vectors(
                db,
                user_ctx,
                req,
                client_ip="celery-worker",
            )
        except BizError as exc:
            logger.info(
                "Skipped async pgvector indexing for %s (pkg=%s): %s",
                spu_code,
                package_id,
                exc.message,
            )
            return {
                "status": "SKIPPED",
                "spu_code": spu_code,
                "package_id": package_id,
                "reason": exc.message,
            }
        return {
            "status": "COMPLETED",
            "spu_code": resp.spu_code,
            "package_id": resp.package_id,
            "indexed_slice_count": resp.indexed_slice_count,
            "embedding_dim": resp.embedding_dim,
        }

    if session is not None:
        return await _run_with_session(session)

    settings = get_settings()
    engine = create_app_engine(settings)
    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with factory() as db_session:
            return await _run_with_session(db_session)
    finally:
        await close_redis()
        await engine.dispose()


@celery_app.task(
    name="app.tasks.ai_patrol.run_white_bg_pipeline_task",
    queue="queue_ai_patrol",
    routing_key="queue_ai_patrol",
)
def run_white_bg_pipeline_task(
    *,
    spu_code: str,
    actor_user_id: int = 0,
    craft_tags: list[CraftComplexityTag] | None = None,
    exposure_ev: str | None = None,
    crop_keys: list[str] | None = None,
    version: int | None = None,
) -> dict[str, Any]:
    """Celery task (`queue_ai_patrol`) executing deterministic locked-texture white-bg pipeline."""
    return asyncio.run(
        run_white_bg_pipeline_async(
            spu_code=spu_code,
            actor_user_id=actor_user_id,
            craft_tags=craft_tags,
            exposure_ev=exposure_ev,
            crop_keys=crop_keys,
            version=version,
        )
    )


@celery_app.task(
    name="app.tasks.ai_patrol.index_visual_package_vectors_task",
    queue="queue_ai_patrol",
    routing_key="queue_ai_patrol",
)
def index_visual_package_vectors_task(
    *,
    spu_code: str,
    package_id: int | None = None,
    actor_user_id: int = 0,
) -> dict[str, Any]:
    """Celery task (`queue_ai_patrol`) indexing multi-scale garment embeddings on COMPLETE packages."""
    return asyncio.run(
        index_visual_package_vectors_async(
            spu_code=spu_code,
            package_id=package_id,
            actor_user_id=actor_user_id,
        )
    )


def dispatch_visual_vector_indexing(
    spu_code: str,
    package_id: int,
    actor_user_id: int,
    *,
    dispatcher: VectorIndexDispatcher | None = None,
) -> str | None:
    """Trigger async pgvector HNSW indexing after a visual package reaches COMPLETE status."""
    if dispatcher is not None:
        return dispatcher(spu_code, package_id, actor_user_id)
    if os.environ.get("PYTEST_CURRENT_TEST"):
        # Avoid pushing rolled-back pytest transactions onto live Docker Celery worker queue
        return None
    try:
        async_res = index_visual_package_vectors_task.apply_async(
            kwargs={
                "spu_code": spu_code,
                "package_id": package_id,
                "actor_user_id": actor_user_id,
            },
            queue="queue_ai_patrol",
            routing_key="queue_ai_patrol",
        )
        return str(async_res.id)
    except Exception as exc:
        logger.warning(
            "Async pgvector indexing dispatch skipped for %s (pkg=%s): %s",
            spu_code,
            package_id,
            exc,
        )
        return None
