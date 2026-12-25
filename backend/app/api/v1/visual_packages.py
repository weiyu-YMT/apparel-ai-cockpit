"""Five-slot visual media package routes (API-017 / PAGE-008 / DEV-014)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.visual_listing import (
    VisualPackageCollectRequest,
    VisualPackageCollectResponse,
    VisualPackageDetail,
    VisualPackageSummary,
)
from app.services.visual_package_service import (
    collect_visual_packages,
    get_visual_package_detail,
    list_visual_packages,
)

router = APIRouter(prefix="/visual/packages", tags=["visual-packages"])


@router.get("", response_model=ApiResponse[PaginatedData[VisualPackageSummary]])
async def api_list_visual_packages(
    keyword: str | None = Query(default=None, description="按货号或款名模糊检索"),
    package_complete_status: str | None = Query(
        default=None, description="COMPLETE / INCOMPLETE"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("visual:package:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[VisualPackageSummary]]:
    """Paginated five-slot visual asset packages for PAGE-008."""
    data = await list_visual_packages(
        session,
        keyword=keyword,
        package_complete_status=package_complete_status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[VisualPackageSummary]](data=data)


@router.get("/{spu_code}", response_model=ApiResponse[VisualPackageDetail])
async def api_get_visual_package_detail(
    spu_code: str,
    _user_ctx: UserContext = Depends(require_perms("visual:package:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualPackageDetail]:
    """Read current five-slot visual package detail for one SPU."""
    detail = await get_visual_package_detail(session, spu_code)
    return ApiResponse[VisualPackageDetail](data=detail)


@router.post("/collect", response_model=ApiResponse[VisualPackageCollectResponse])
@idempotent(api_code="API-017", required=True)
async def api_017_collect_visual_packages(
    body: VisualPackageCollectRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("visual:package:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[VisualPackageCollectResponse]:
    """API-017: Collect & evaluate five-slot media completeness (REQ-020 / RULE-018)."""
    client_ip = request.client.host if request.client else ""
    data = await collect_visual_packages(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[VisualPackageCollectResponse](data=data)
