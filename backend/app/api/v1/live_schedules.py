"""Live schedule admission audit & supplier capacity sync routes (API-012 / PAGE-005 / DEV-013)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.live_schedule import (
    LiveScheduleSessionDetail,
    LiveScheduleSessionSummary,
    LiveScheduleSubmitAuditRequest,
    LiveScheduleSubmitAuditResponse,
)
from app.services.live_schedule_service import (
    get_live_schedule_detail,
    list_live_schedules,
    submit_and_audit_live_schedule,
)

router = APIRouter(prefix="/live-schedules", tags=["live-schedules"])


@router.get("", response_model=ApiResponse[PaginatedData[LiveScheduleSessionSummary]])
async def api_list_live_schedules(
    keyword: str | None = Query(default=None, description="按场次编码模糊检索"),
    channel_code: str | None = Query(
        default=None, description="DOUYIN/TMALL/WECHAT_VIDEO/XIAOHONGSHU"
    ),
    audit_status: str | None = Query(
        default=None, description="FILLING/RETURNED_FIX/APPROVED_FOR_LIVE"
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("product:live:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[LiveScheduleSessionSummary]]:
    """Paginated live schedule session summary list for PAGE-005."""
    data = await list_live_schedules(
        session,
        keyword=keyword,
        channel_code=channel_code,
        audit_status=audit_status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[LiveScheduleSessionSummary]](data=data)


@router.get("/{schedule_code}", response_model=ApiResponse[LiveScheduleSessionDetail])
async def api_get_live_schedule_detail(
    schedule_code: str,
    _user_ctx: UserContext = Depends(require_perms("product:live:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[LiveScheduleSessionDetail]:
    """Read full live schedule item matrix, price bounds, clamped stock & diffs for PAGE-005."""
    detail = await get_live_schedule_detail(session, schedule_code)
    return ApiResponse[LiveScheduleSessionDetail](data=detail)


@router.post("/submit-and-audit", response_model=ApiResponse[LiveScheduleSubmitAuditResponse])
@idempotent(api_code="API-012", required=True)
async def api_012_submit_and_audit_live_schedule(
    body: LiveScheduleSubmitAuditRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[LiveScheduleSubmitAuditResponse]:
    """API-012: Submit live schedule items, run head audit, or trigger deadline patrol (CHK-054)."""
    client_ip = request.client.host if request.client else ""
    data = await submit_and_audit_live_schedule(
        session,
        user_ctx,
        body,
        client_ip=client_ip,
    )
    return ApiResponse[LiveScheduleSubmitAuditResponse](data=data)
