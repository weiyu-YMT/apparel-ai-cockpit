"""Procurement 3-factor calc, CHK-045 inflation guard & WMS net-inbound routes (DEV-019: API-030/031)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.procurement import (
    CalcAndSubmitPoRequest,
    CalcAndSubmitPoResponse,
    FulfillmentAndInboundRequest,
    FulfillmentAndInboundResponse,
    InboundDiffItem,
    PurchaseOrderDetailResponse,
    PurchaseOrderItem,
    WmsExcelImportResponse,
)
from app.services.procurement_reconcile_service import (
    import_wms_inbound_excel,
    list_inbound_diffs,
    run_fulfillment_and_inbound_reconcile,
)
from app.services.procurement_service import (
    calc_or_submit_purchase_order,
    get_purchase_order_detail,
    list_purchase_orders,
)

router = APIRouter(prefix="/procurement", tags=["procurement"])

_PO_SUBMIT_PERMS: frozenset[str] = frozenset(
    {"proc:po:write", "proc:po:dept_approve", "proc:po:gm_approve"}
)
_RECONCILE_PERMS: frozenset[str] = frozenset(
    {"proc:po:write", "proc:inbound:reconcile", "proc:po:dept_approve", "proc:po:gm_approve"}
)


@router.get("/orders", response_model=ApiResponse[PaginatedData[PurchaseOrderItem]])
async def api_list_purchase_orders(
    keyword: str | None = Query(default=None, description="按采购单号/SPU货号/商品名/供应商检索"),
    po_status: str | None = Query(default=None, description="采购单状态筛选"),
    supplier_id: int | None = Query(default=None, ge=1),
    intercepted_only: bool = Query(default=False, description="仅看虚高/比例硬拦截单(RISK_INTERCEPTED)"),
    overdue_only: bool = Query(default=False, description="仅看超原约定交期在途单"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("proc:po:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[PurchaseOrderItem]]:
    """Paginated purchase order list (`RULE-036` physically strips cost fields for non-cost roles)."""
    data = await list_purchase_orders(
        session,
        keyword=keyword,
        po_status=po_status,
        supplier_id=supplier_id,
        intercepted_only=intercepted_only,
        overdue_only=overdue_only,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[PurchaseOrderItem]](data=data)


@router.get("/orders/{po_no}", response_model=ApiResponse[PurchaseOrderDetailResponse])
async def api_get_purchase_order_detail(
    po_no: str,
    _user_ctx: UserContext = Depends(require_perms("proc:po:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PurchaseOrderDetailResponse]:
    """Fetch PO detail + supplier capacity load summary + inbound diff rows (`RULE-036` guarded)."""
    detail = await get_purchase_order_detail(session, po_no)
    return ApiResponse[PurchaseOrderDetailResponse](data=detail)


@router.post("/orders/calc-and-submit", response_model=ApiResponse[CalcAndSubmitPoResponse])
@idempotent(api_code="API-030", required=False)
async def api_030_calc_and_submit_po(
    body: CalcAndSubmitPoRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[CalcAndSubmitPoResponse]:
    """API-030: 3-factor PO calc, CHK-045 hard intercept, GM special approval & PO lifecycle."""
    client_ip = request.client.host if request.client else ""
    if not (set(user_ctx.perm_codes) & _PO_SUBMIT_PERMS):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "step": body.step,
                "required_any_perm": sorted(_PO_SUBMIT_PERMS),
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "当前岗位无权执行采购测算或采购单审批操作")

    res = await calc_or_submit_purchase_order(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[CalcAndSubmitPoResponse](data=res)


@router.get("/inbound-diffs", response_model=ApiResponse[PaginatedData[InboundDiffItem]])
async def api_list_inbound_diffs(
    po_no: str | None = Query(default=None, description="按采购单号精确筛选"),
    keyword: str | None = Query(default=None, description="按采购单号/SKU/SPU检索"),
    reconcile_status: str | None = Query(
        default=None,
        description="PENDING / MATCHED / SHIP_RECV_DIFF / OVER_TOLERANCE / RESOLVED",
    ),
    timeout_only: bool = Query(default=False, description="仅看签收超24h未入库超时清单"),
    over_tolerance_only: bool = Query(default=False, description="仅看超±3%净入库容差清单"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    request: Request = None,  # type: ignore[assignment]
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[InboundDiffItem]]:
    """Paginated warehouse net-inbound tolerance & 24h timeout discrepancy list."""
    if not (set(user_ctx.perm_codes) & {"proc:po:read", "proc:inbound:reconcile"}):
        client_ip = request.client.host if (request and request.client) else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id="GET /api/v1/procurement/inbound-diffs",
            user_ctx=user_ctx,
            detail={"required_any_perm": ["proc:po:read", "proc:inbound:reconcile"]},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权查看出入库容差对账清单")

    data = await list_inbound_diffs(
        session,
        po_no=po_no,
        keyword=keyword,
        reconcile_status=reconcile_status,
        timeout_only=timeout_only,
        over_tolerance_only=over_tolerance_only,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[InboundDiffItem]](data=data)


@router.post(
    "/fulfillment-and-inbound-diff",
    response_model=ApiResponse[FulfillmentAndInboundResponse],
)
@idempotent(api_code="API-031", required=False)
async def api_031_fulfillment_and_inbound_diff(
    body: FulfillmentAndInboundRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[FulfillmentAndInboundResponse]:
    """API-031: Delivery follow-up (CHK-056/046), daily patrol & WMS net-inbound reconcile (CHK-047)."""
    client_ip = request.client.host if request.client else ""
    if not (set(user_ctx.perm_codes) & _RECONCILE_PERMS):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "mode": body.mode,
                "required_any_perm": sorted(_RECONCILE_PERMS),
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少采购交期跟进或仓库出入库对账权限")

    res = await run_fulfillment_and_inbound_reconcile(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[FulfillmentAndInboundResponse](data=res)


@router.post(
    "/inbound-diffs/import-wms",
    response_model=ApiResponse[WmsExcelImportResponse],
)
@idempotent(api_code="API-031-IMPORT", required=False)
async def api_import_wms_inbound_excel(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(require_perms("proc:inbound:reconcile")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[WmsExcelImportResponse]:
    """Import `.xlsx` / `.csv` WMS daily inbound & return sheet via `WmsDualChannelAdapter`."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_wms_inbound_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "wms_inbound.xlsx",
        client_ip=client_ip,
    )
    return ApiResponse[WmsExcelImportResponse](data=res)
