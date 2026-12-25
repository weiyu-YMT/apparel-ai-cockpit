"""GM Cockpit overview routes: API-002 GET /api/v1/cockpit/dept-overview (+ /overview alias)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.security import UserContext, require_perms
from app.schemas.cockpit import CockpitOverviewResponse
from app.schemas.common import ApiResponse
from app.services.cockpit_service import get_cockpit_dept_overview

router = APIRouter(prefix="/cockpit", tags=["cockpit"])


@router.get("/dept-overview", response_model=ApiResponse[CockpitOverviewResponse])
@router.get("/overview", response_model=ApiResponse[CockpitOverviewResponse])
async def api_002_get_cockpit_dept_overview(
    include_inactive: bool = Query(
        default=False,
        description="是否包含已停用规则(默认 false，期初精确对齐 111.xlsx 的 27+30+3=60 项 / 高风险 7 项)",
    ),
    top_limit: int = Query(
        default=10,
        ge=1,
        le=50,
        description="顶部优先红黄蓝活跃工单返回条数",
    ),
    user_ctx: UserContext = Depends(require_perms("cockpit:overview:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CockpitOverviewResponse]:
    """API-002: Real-time 5-department baseline matrix, active alert counters & V1.0 operational strip."""
    data = await get_cockpit_dept_overview(
        session,
        user_ctx,
        include_inactive=include_inactive,
        top_limit=top_limit,
    )
    return ApiResponse[CockpitOverviewResponse](data=data)
