"""Inventory calculation engine & 4-tier pending order aging routes (DEV-018: API-026 & API-027)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db_session
from app.core.exceptions import BizError, ErrorCode
from app.core.idempotency import idempotent
from app.core.security import UserContext, get_current_user, record_security_audit, require_perms
from app.schemas.common import ApiResponse, PaginatedData
from app.schemas.inventory_orders import (
    InventoryExcelImportResponse,
    InventoryFormulaInspectCard,
    InventoryRecalcAndReportRequest,
    InventoryRecalcAndReportResponse,
    InventorySnapshotItem,
    PendingOrderListResponse,
    PendingOrdersExcelImportResponse,
    ShopHealthMonitorRequest,
    ShopHealthMonitorResponse,
)
from app.services.inventory_service import (
    import_inventory_snapshot_excel,
    inspect_sku_formula,
    list_inventory_snapshots,
    recalculate_and_report_inventory,
)
from app.services.order_aging_service import (
    import_pending_orders_excel,
    list_pending_orders,
    run_order_overdue_monitor,
)

router = APIRouter(tags=["inventory-orders"])


@router.get(
    "/inventory/snapshots",
    response_model=ApiResponse[PaginatedData[InventorySnapshotItem]],
)
async def api_list_inventory_snapshots(
    keyword: str | None = Query(default=None, description="按 SKU 编码 / SPU 货号 / 商品名检索"),
    stock_stage_type: str | None = Query(
        default=None,
        description="PURCHASE_UNARRIVED / NEW_INBOUND / OLD_RETURN_STOCK",
    ),
    low_stock_only: bool = Query(default=False, description="仅看低库存预警(CHK-006)款"),
    negative_pool_only: bool = Query(default=False, description="仅看账面负库存缺口款"),
    abnormal_status: str | None = Query(
        default=None,
        description="NORMAL / NEED_REPORT / REPORTED / UNREPORTED_ALERT",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("ops:inventory:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PaginatedData[InventorySnapshotItem]]:
    """Same-source shared four-channel sellable inventory view for OPS and PROC (PAGE-011 Tab 1)."""
    data = await list_inventory_snapshots(
        session,
        keyword=keyword,
        stock_stage_type=stock_stage_type,
        low_stock_only=low_stock_only,
        negative_pool_only=negative_pool_only,
        abnormal_status=abnormal_status,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PaginatedData[InventorySnapshotItem]](data=data)


@router.get(
    "/inventory/snapshots/{sku_code}/formula",
    response_model=ApiResponse[InventoryFormulaInspectCard],
)
async def api_inspect_sku_formula(
    sku_code: str,
    _user_ctx: UserContext = Depends(require_perms("ops:inventory:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[InventoryFormulaInspectCard]:
    """Single-SKU formula verification card showing exact factors & Redline #4 excluded PO qty."""
    card = await inspect_sku_formula(session, sku_code)
    return ApiResponse[InventoryFormulaInspectCard](data=card)


@router.post(
    "/inventory/recalculate-and-report",
    response_model=ApiResponse[InventoryRecalcAndReportResponse],
)
@idempotent(api_code="API-026", required=False)
async def api_026_inventory_recalculate_and_report(
    body: InventoryRecalcAndReportRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[InventoryRecalcAndReportResponse]:
    """API-026: 3-stage sellable inventory recalc (CHK-006), formula inspect & abnormal report (42217)."""
    client_ip = request.client.host if request.client else ""
    perms = set(user_ctx.perm_codes)
    if body.action == "FORMULA_INSPECT":
        req_perm = "ops:inventory:read"
    elif body.action == "SUBMIT_ABNORMAL_REPORT":
        req_perm = "ops:inventory:report_abnormal"
    else:
        req_perm = "ops:inventory:recalc"

    if req_perm not in perms:
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "action": body.action,
                "required_perm": req_perm,
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, f"缺少必要功能权限({req_perm})，操作已拦截")

    res = await recalculate_and_report_inventory(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[InventoryRecalcAndReportResponse](data=res)


@router.post(
    "/inventory/import-snapshot",
    response_model=ApiResponse[InventoryExcelImportResponse],
)
@idempotent(api_code="API-026-IMPORT", required=False)
async def api_import_inventory_snapshot(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(require_perms("ops:inventory:recalc")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[InventoryExcelImportResponse]:
    """Import `.xlsx` / `.csv` inventory factor snapshot and recalculate 4-channel sellable pools."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_inventory_snapshot_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "inventory_snapshot.xlsx",
        client_ip=client_ip,
    )
    return ApiResponse[InventoryExcelImportResponse](data=res)


@router.get(
    "/ops/pending-orders",
    response_model=ApiResponse[PendingOrderListResponse],
)
async def api_list_pending_orders(
    channel_code: str | None = Query(
        default=None, description="DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU"
    ),
    sla_bucket: str | None = Query(default=None, description="24H / 48H / 3D / 7D"),
    urge_status: str | None = Query(
        default=None,
        description="NORMAL / NEAR_OVERDUE / OVERDUE / URGED_SHIPPED / REPORTED_DELAY",
    ),
    keyword: str | None = Query(default=None, description="按平台订单号 / SKU / 货号检索"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    _user_ctx: UserContext = Depends(require_perms("ops:orders:read")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PendingOrderListResponse]:
    """Paginated pending orders with 4-tier (24H/48H/3D/7D) bucket summary cards (PAGE-011 Tab 2)."""
    data = await list_pending_orders(
        session,
        channel_code=channel_code,
        sla_bucket=sla_bucket,
        urge_status=urge_status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return ApiResponse[PendingOrderListResponse](data=data)


@router.post(
    "/ops/pending-orders/import",
    response_model=ApiResponse[PendingOrdersExcelImportResponse],
)
@idempotent(api_code="API-027-IMPORT", required=False)
async def api_import_pending_orders(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(require_perms("ops:orders:urge")),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[PendingOrdersExcelImportResponse]:
    """Import `.xlsx` / `.csv` pending orders, validate `promise_latest_ship_at` (40003) & trigger CHK-007."""
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_pending_orders_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "pending_orders.xlsx",
        client_ip=client_ip,
    )
    return ApiResponse[PendingOrdersExcelImportResponse](data=res)


@router.post(
    "/ops/shop-health-monitor",
    response_model=ApiResponse[ShopHealthMonitorResponse],
)
@idempotent(api_code="API-027", required=False)
async def api_027_shop_health_monitor(
    body: ShopHealthMonitorRequest,
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ShopHealthMonitorResponse]:
    """API-027 (DEV-018 ORDER_OVERDUE & URGE_FEEDBACK): 4-tier aging monitor (CHK-007) & writeback."""
    client_ip = request.client.host if request.client else ""
    perms = set(user_ctx.perm_codes)
    if body.monitor_type == "URGE_FEEDBACK":
        allowed = "ops:orders:urge" in perms
        req_desc = "ops:orders:urge"
    else:
        allowed = bool(perms & {"ops:orders:read", "ops:orders:urge"})
        req_desc = "ops:orders:read|ops:orders:urge"

    if not allowed:
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="api_endpoint",
            entity_id=f"{request.method} {request.url.path}",
            user_ctx=user_ctx,
            detail={
                "monitor_type": body.monitor_type,
                "required_perm": req_desc,
                "actual_roles": list(user_ctx.roles),
                "error_code": int(ErrorCode.RBAC_FORBIDDEN),
            },
            client_ip=client_ip,
        )
        raise BizError(ErrorCode.RBAC_FORBIDDEN, "缺少待发订单超时巡检或催发权限，操作已拦截")

    res = await run_order_overdue_monitor(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ShopHealthMonitorResponse](data=res)
