"""Supplier profile & fulfillment incident dual-sign routes (API-013 & API-014)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.supplier import (
    SupplierIncidentApproveRequest,
    SupplierIncidentItem,
    SupplierIncidentWorkflowRequest,
    SupplierIncidentWorkflowResponse,
    SupplierProfileItem,
    SupplierSaveAndPatrolRequest,
    SupplierSaveAndPatrolResponse,
)
from app.services.supplier_incident_service import (
    execute_supplier_incident_workflow,
    get_supplier_incident_detail,
    list_supplier_incidents,
)
from app.services.supplier_service import (
    get_supplier_detail,
    list_suppliers,
    save_or_patrol_suppliers,
)

router = APIRouter(prefix="/suppliers", tags=["suppliers"])

_INCIDENT_ACCESS_PERMS: frozenset[str] = frozenset(
    {
        "supplier:profile:read",
        "supplier:incident:create",
        "supplier:incident:dept_approve",
        "supplier:incident:gm_approve",
    }
)


async def _require_incident_access(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> UserContext:
    """Gate `/suppliers/incidents*` to authorized supplier/incident/approver roles; else 403/40301."""
    if not (set(user_ctx.perm_codes) & _INCIDENT_ACCESS_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "required_any_perm": sorted(_INCIDENT_ACCESS_PERMS),
                "actual_roles": list(user_ctx.roles),
                "dept_code": user_ctx.dept_code,
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权访问供应商履约异常与双签工作台")
    return user_ctx


@router.get("", response_model=ApiResponse[PaginatedData[SupplierProfileItem]])
async def list_supplier_profiles(
    keyword: str | None = Query(default=None, description="按编码/名称/信用代码搜索"),
    profile_status: str | None = Query(
        default=None, description="DRAFT/INCOMPLETE_WARNING/ACTIVE/PAUSED/ELIMINATED"
    ),
    supplier_type: str | None = Query(default=None, description="NEW/EXISTING"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("supplier:profile:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[SupplierProfileItem]]:
    """Paginated supplier profile ledger for PAGE-006 (RULE-036 strips settlement_terms_json)."""
    data = await list_suppliers(
        session,
        keyword=keyword,
        profile_status=profile_status,
        supplier_type=supplier_type,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[SupplierProfileItem]](data=data)


# =====================================================================
# API-014: Supplier 7 Fulfillment Incidents & 5 Major Matters Dual-Sign
# (Declared BEFORE `GET /{supplier_code}` so `/incidents` never collides!)
# =====================================================================


@router.get("/incidents", response_model=ApiResponse[PaginatedData[SupplierIncidentItem]])
async def api_list_supplier_incidents(
    supplier_id: int | None = Query(default=None, ge=1),
    supplier_code: str | None = Query(default=None, description="按供应商编码筛选"),
    incident_type: str | None = Query(default=None, description="7类履约异常枚举"),
    major_change_type: str | None = Query(default=None, description="NONE或5类重大变更枚举"),
    incident_status: str | None = Query(default=None, description="异常/双签状态枚举"),
    overdue_only: bool = Query(default=False, description="仅看超48h未闭环异常"),
    keyword: str | None = Query(default=None, description="按异常单号/供应商/款号/采购单检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(_require_incident_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[SupplierIncidentItem]]:
    """Paginated 7-category supplier fulfillment incidents & dual-sign ledger (RULE-036 guarded)."""
    data = await list_supplier_incidents(
        session,
        supplier_id=supplier_id,
        supplier_code=supplier_code,
        incident_type=incident_type,
        major_change_type=major_change_type,
        incident_status=incident_status,
        overdue_only=overdue_only,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[SupplierIncidentItem]](data=data)


@router.get("/incidents/{incident_id}", response_model=ApiResponse[SupplierIncidentItem])
async def api_get_supplier_incident_detail(
    incident_id: int,
    _user_ctx: UserContext = Depends(_require_incident_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierIncidentItem]:
    """Read single supplier fulfillment incident & dual-sign timeline (RULE-036 guarded)."""
    item = await get_supplier_incident_detail(session, incident_id)
    return ApiResponse[SupplierIncidentItem](data=item)


@router.post("/incidents/workflow", response_model=ApiResponse[SupplierIncidentWorkflowResponse])
@idempotent(api_code="API-014", required=False)
async def api_014_supplier_incidents_workflow(
    body: SupplierIncidentWorkflowRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_incident_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierIncidentWorkflowResponse]:
    """API-014: Create/rectify/close 7 fulfillment incidents, 5 major dual-sign & 48h CHK-NEW1 patrol."""
    client_ip = request.client.host if request.client else ""
    data = await execute_supplier_incident_workflow(
        session,
        user_ctx,
        body,
        client_ip=client_ip,
    )
    return ApiResponse[SupplierIncidentWorkflowResponse](data=data)


@router.post(
    "/incidents/{incident_id}/approve",
    response_model=ApiResponse[SupplierIncidentWorkflowResponse],
)
@idempotent(api_code="API-014-APPROVE", required=False)
async def api_014_approve_supplier_incident(
    incident_id: int,
    body: SupplierIncidentApproveRequest,
    request: Request,
    user_ctx: UserContext = Depends(_require_incident_access),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierIncidentWorkflowResponse]:
    """REST alias for PAGE-006 serial dual-sign approval / rejection (`DEPT_HEAD_APPROVE`/`GM_APPROVE`/`REJECT`)."""
    client_ip = request.client.host if request.client else ""
    data = await execute_supplier_incident_workflow(
        session,
        user_ctx,
        SupplierIncidentWorkflowRequest(
            action=body.action,
            incident_id=incident_id,
            approval_comment=body.approval_comment,
            version=body.version,
        ),
        client_ip=client_ip,
    )
    return ApiResponse[SupplierIncidentWorkflowResponse](data=data)


@router.get("/{supplier_code}", response_model=ApiResponse[SupplierProfileItem])
async def get_supplier_profile_detail(
    supplier_code: str,
    _user_ctx: UserContext = Depends(require_perms("supplier:profile:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierProfileItem]:
    """Read single supplier profile detail (RULE-036 strips settlement_terms_json)."""
    item = await get_supplier_detail(session, supplier_code)
    return ApiResponse[SupplierProfileItem](data=item)


@router.post("/save-and-patrol", response_model=ApiResponse[SupplierSaveAndPatrolResponse])
@idempotent(api_code="API-013", required=True)
async def api_013_save_and_patrol_suppliers(
    body: SupplierSaveAndPatrolRequest,
    request: Request,
    user_ctx: UserContext = Depends(require_perms("supplier:profile:write")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierSaveAndPatrolResponse]:
    """API-013: Save/validate 7-item supplier profile or execute Monday CHK-NEW1 patrol."""
    client_ip = request.client.host if request.client else ""
    data = await save_or_patrol_suppliers(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[SupplierSaveAndPatrolResponse](data=data)
