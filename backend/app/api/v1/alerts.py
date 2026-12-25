"""Alert board & supervision workflow routes: API-003, detail, API-004, API-008."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, require_perms
from app.schemas.alert import (
    AlertRectifyOrReviewRequest,
    AlertSuperviseRequest,
    AlertSuperviseResponse,
    AlertTicketItem,
    AlertWorkflowResponse,
)
from app.schemas.common import ApiResponse, PaginatedData
from app.services.alert_service import (
    get_alert_detail,
    list_alerts,
    rectify_or_review_alert,
    supervise_alert,
)

router = APIRouter(prefix="/alerts", tags=["alerts"])


@router.get("", response_model=ApiResponse[PaginatedData[AlertTicketItem]])
async def api_003_list_alerts(
    severity: str | None = Query(default=None, description="异常等级筛选: HIGH/MEDIUM/LOW"),
    dept_code: str | None = Query(default=None, description="部门编码或名称: PROD/VISUAL/OPS/PROC/CS"),
    rule_code: str | None = Query(default=None, description="30项管理检查项编码，如 CHK-021"),
    status: str | None = Query(default=None, description="工单状态筛选"),
    overdue_only: bool = Query(default=False, description="仅看超期工单"),
    active_only: bool = Query(default=False, description="仅看未闭环活跃工单"),
    target_entity_key: str | None = Query(default=None, description="按款号/SKU/单号模糊检索"),
    spu_code: str | None = Query(default=None, description="target_entity_key 兼容别名"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    sort_by: str | None = Query(default=None),
    sort_order: str = Query(default="desc"),
    user_ctx: UserContext = Depends(require_perms("cockpit:alerts:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[AlertTicketItem]]:
    """API-003: Paginated error-alert board with strict row-level DataScope & RULE-036 stripping."""
    effective_target_key = target_entity_key or spu_code
    data = await list_alerts(
        session,
        user_ctx,
        severity=severity,
        dept_code=dept_code,
        rule_code=rule_code,
        ticket_status=status,
        overdue_only=overdue_only,
        active_only=active_only,
        target_entity_key=effective_target_key,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
    )
    return ApiResponse[PaginatedData[AlertTicketItem]](data=data)


@router.get("/{ticket_no}", response_model=ApiResponse[AlertTicketItem])
async def get_alert_ticket_detail(
    ticket_no: str,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("cockpit:alerts:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AlertTicketItem]:
    """Fetch single alert ticket detail (supports PAGE-003 drawer & DEV-005 409 latest fetch)."""
    client_ip = request.client.host if request.client else ""
    item = await get_alert_detail(session, user_ctx, ticket_no, client_ip=client_ip)
    return ApiResponse[AlertTicketItem](data=item)


@router.post("/{ticket_no}/supervise", response_model=ApiResponse[AlertSuperviseResponse])
@idempotent(api_code="API-004", required=True)
async def api_004_supervise_alert(
    ticket_no: str,
    body: AlertSuperviseRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("cockpit:alerts:supervise")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AlertSuperviseResponse]:
    """API-004: GM/DeptHead issues supervision directive, reassigns owner & dispatches WeCom."""
    client_ip = request.client.host if request.client else ""
    data = await supervise_alert(
        session,
        user_ctx,
        ticket_no=ticket_no,
        req=body,
        client_ip=client_ip,
    )
    return ApiResponse[AlertSuperviseResponse](data=data)


@router.post("/{ticket_no}/rectify-or-review", response_model=ApiResponse[AlertWorkflowResponse])
@idempotent(api_code="API-008", required=True)
async def api_008_rectify_or_review_alert(
    ticket_no: str,
    body: AlertRectifyOrReviewRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[AlertWorkflowResponse]:
    """API-008: Assignee rectification submission & DeptHead/Compliance/GM review closure."""
    client_ip = request.client.host if request.client else ""
    data = await rectify_or_review_alert(
        session,
        user_ctx,
        ticket_no=ticket_no,
        req=body,
        client_ip=client_ip,
    )
    return ApiResponse[AlertWorkflowResponse](data=data)
