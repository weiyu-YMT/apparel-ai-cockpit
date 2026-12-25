"""Procurement 3-factor calc, CHK-045 inflation guard & WMS net-inbound routes (DEV-019: API-030/031)."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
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
    LiveSalesTierBatchResponse,
    LiveSalesTierItem,
    PriceCompareSummary,
    PurchaseOrderDetailResponse,
    PurchaseOrderItem,
    SupplierCapacitySummary,
    WmsExcelImportResponse,
)
from app.services.procurement_collab_service import (
    build_live_tier_template_xlsx,
    get_price_compare_preview,
    get_supplier_capacity_summary_by_id,
    import_live_tiers_excel,
    list_live_sales_tiers,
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

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(prefix="/procurement", tags=["procurement"])

_PO_SUBMIT_PERMS: frozenset[str] = frozenset(
    {"proc:po:write", "proc:po:dept_approve", "proc:po:gm_approve"}
)
_LIVE_COLLAB_PERMS: frozenset[str] = frozenset(
    {"proc:live_tier:collab", "proc:po:write", "proc:po:dept_approve", "proc:po:gm_approve"}
)
_LIVE_READ_PERMS: frozenset[str] = frozenset({"proc:live_tier:collab", "proc:po:read"})
_RECONCILE_PERMS: frozenset[str] = frozenset(
    {"proc:po:write", "proc:inbound:reconcile", "proc:po:dept_approve", "proc:po:gm_approve"}
)


@router.get("/live-tiers", response_model=ApiResponse[PaginatedData[LiveSalesTierItem]])
async def api_list_live_sales_tiers(
    request: Request,
    schedule_code: str | None = Query(default=None, description="按直播场次编码筛选"),
    spu_code: str | None = Query(default=None, description="按商品货号筛选"),
    tier_label: str | None = Query(default=None, description="按爆/热/平/滞分层筛选"),
    confirmed_only: bool = Query(default=False, description="仅看运营已确认一致记录"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[LiveSalesTierItem]]:
    """List post-show live sales tiering & ops confirmation status (REQ-045; zero cost fields)."""
    if not (set(user_ctx.perm_codes) & _LIVE_READ_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_LIVE_READ_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权查看播后销售分层清单")

    data = await list_live_sales_tiers(
        session,
        schedule_code=schedule_code,
        spu_code=spu_code,
        tier_label=tier_label,
        confirmed_only=confirmed_only,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[LiveSalesTierItem]](data=data)


@router.get("/live-tiers/template")
async def api_download_live_tier_template(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download zero-cost `.xlsx` post-show live sales tiering template (`REQ-045`)."""
    if not (set(user_ctx.perm_codes) & _LIVE_READ_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_LIVE_READ_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权下载播后销售分层模板")

    xlsx_bytes = build_live_tier_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="live_post_show_tier_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/live-tiers/import-excel", response_model=ApiResponse[LiveSalesTierBatchResponse])
@idempotent(api_code="API-030-LIVE-IMPORT", required=False)
async def api_import_live_tiers_excel(
    request: Request,
    file: UploadFile = File(...),
    schedule_code: str | None = Form(default=None),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[LiveSalesTierBatchResponse]:
    """Import `.xlsx`/`.csv` post-show live sales sheet with row-level `ExcelRowError[]`."""
    client_ip = request.client.host if request.client else ""
    if not (set(user_ctx.perm_codes) & _LIVE_COLLAB_PERMS):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_LIVE_COLLAB_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权导入直播播后销售分层数据")

    file_bytes = await file.read()
    res = await import_live_tiers_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "live_tiers.xlsx",
        default_schedule_code=schedule_code,
        client_ip=client_ip,
    )
    return ApiResponse[LiveSalesTierBatchResponse](data=res)


@router.get(
    "/suppliers/{supplier_id}/capacity-summary",
    response_model=ApiResponse[SupplierCapacitySummary],
)
async def api_get_supplier_capacity_summary(
    supplier_id: int,
    request: Request,
    spu_code: str | None = Query(default=None, description="可选目标商品货号(关联直播表产能与计划量)"),
    projected_add_qty: int = Query(default=0, ge=0, description="本次拟新增采购件数"),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[SupplierCapacitySummary]:
    """Fetch right-pane supplier capacity, live demand & in-transit load summary (`REQ-048`)."""
    if not (set(user_ctx.perm_codes) & _LIVE_READ_PERMS):
        client_ip = request.client.host if request.client else ""
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={"required_any_perm": sorted(_LIVE_READ_PERMS)},
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权查看供应商产能负荷摘要")

    summary = await get_supplier_capacity_summary_by_id(
        session,
        supplier_id,
        spu_code=spu_code,
        projected_add_qty=projected_add_qty,
    )
    return ApiResponse[SupplierCapacitySummary](data=summary)


@router.get("/price-compare", response_model=ApiResponse[PriceCompareSummary])
async def api_get_price_compare(
    spu_code: str = Query(..., min_length=6, max_length=32, description="目标商品货号"),
    supplier_id: int | None = Query(default=None, ge=1, description="可选承接供应商ID"),
    unit_cost_price: Decimal | None = Query(default=None, gt=0, description="本次拟报价含税单价"),
    coop_mode_snapshot: str = Query(default="", max_length=256, description="拟采用合作结算方式"),
    _user_ctx: UserContext = Depends(require_perms("proc:cost:view")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PriceCompareSummary]:
    """Same-SPU historical & 180-day category P50 price compare (`REQ-049`; strictly `proc:cost:view`)."""
    summary = await get_price_compare_preview(
        session,
        spu_code=spu_code,
        supplier_id=supplier_id,
        unit_cost_price=unit_cost_price,
        coop_mode_snapshot=coop_mode_snapshot,
    )
    return ApiResponse[PriceCompareSummary](data=summary)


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
    """API-030: Live tiering, forecast range, 3-factor PO calc, CHK-044/045 & GM special approval."""
    client_ip = request.client.host if request.client else ""
    required_perms = _LIVE_COLLAB_PERMS if body.step in ("LIVE_TIER", "FORECAST") else _PO_SUBMIT_PERMS
    if not (set(user_ctx.perm_codes) & required_perms):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "step": body.step,
                "required_any_perm": sorted(required_perms),
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "当前岗位无权执行该采购协同或采购单审批操作")

    res = await calc_or_submit_purchase_order(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[CalcAndSubmitPoResponse](data=res)


@router.get("/inbound-diffs", response_model=ApiResponse[PaginatedData[InboundDiffItem]])
async def api_list_inbound_diffs(
    request: Request,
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
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[InboundDiffItem]]:
    """Paginated warehouse net-inbound tolerance & 24h timeout discrepancy list."""
    if not (set(user_ctx.perm_codes) & {"proc:po:read", "proc:inbound:reconcile"}):
        client_ip = request.client.host if request.client else ""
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
