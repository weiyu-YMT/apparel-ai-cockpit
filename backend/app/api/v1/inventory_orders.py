"""Inventory calculation engine, 18:00 abnormal patrol, order aging & shop health routes (API-026/027)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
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
    ShopHealthSummaryResponse,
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
from app.services.shop_health_service import (
    build_return_template_xlsx,
    build_traffic_template_xlsx,
    get_shop_health_summary,
    import_return_metrics_excel,
    import_traffic_metrics_excel,
    run_return_batch_trace_monitor,
    run_traffic_attribution_monitor,
)

router = APIRouter(tags=["inventory-orders"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


async def _assert_any_perm(
    session: AsyncSession,
    request: Request,
    user_ctx: UserContext,
    required_any: set[str],
    *,
    action_label: str,
    denied_msg: str,
) -> None:
    perms = set(user_ctx.perm_codes)
    if perms & required_any:
        return
    client_ip = request.client.host if request.client else ""
    await record_security_audit(
        session,
        action_code="RBAC_FORBIDDEN",
        entity_type="api_endpoint",
        entity_id=f"{request.method} {request.url.path}",
        user_ctx=user_ctx,
        detail={
            "action": action_label,
            "required_any_perm": sorted(required_any),
            "actual_roles": list(user_ctx.roles),
            "error_code": int(ErrorCode.RBAC_FORBIDDEN),
        },
        client_ip=client_ip,
    )
    raise BizError(ErrorCode.RBAC_FORBIDDEN, denied_msg)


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
    """API-026: 3-stage sellable inventory recalc, formula inspect, GM report (42217) & 18:00 CHK-048 patrol."""
    client_ip = request.client.host if request.client else ""
    if body.action == "FORMULA_INSPECT":
        req_any = {"ops:inventory:read"}
    elif body.action == "SUBMIT_ABNORMAL_REPORT":
        req_any = {"ops:inventory:report_abnormal"}
    elif body.action == "PATROL_UNREPORTED_1800":
        req_any = {"ops:inventory:recalc", "ops:inventory:report_abnormal"}
    else:
        req_any = {"ops:inventory:recalc"}

    await _assert_any_perm(
        session,
        request,
        user_ctx,
        req_any,
        action_label=body.action,
        denied_msg=f"缺少必要功能权限({'|'.join(sorted(req_any))})，操作已拦截",
    )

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


@router.get(
    "/ops/shop-health/summary",
    response_model=ApiResponse[ShopHealthSummaryResponse],
)
async def api_get_shop_health_summary(
    request: Request,
    channel_code: str | None = Query(
        default=None, description="DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU"
    ),
    keyword: str | None = Query(default=None, description="按 SPU 货号 / 商品名检索"),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ShopHealthSummaryResponse]:
    """Persisted traffic attribution & return batch trace summary + dynamic thresholds (PAGE-011 Tab 3)."""
    await _assert_any_perm(
        session,
        request,
        user_ctx,
        {"ops:orders:read", "ops:inventory:read"},
        action_label="SHOP_HEALTH_SUMMARY",
        denied_msg="缺少店铺健康监控查看权限，操作已拦截",
    )
    data = await get_shop_health_summary(
        session,
        channel_code=channel_code,
        keyword=keyword,
    )
    return ApiResponse[ShopHealthSummaryResponse](data=data)


@router.get("/ops/shop-health/traffic-template")
async def api_download_traffic_template(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download zero-cost `.xlsx` template for traffic/CVR anomaly monitoring (`CHK-009`)."""
    await _assert_any_perm(
        session,
        request,
        user_ctx,
        {"ops:orders:read", "ops:inventory:read"},
        action_label="TRAFFIC_TEMPLATE",
        denied_msg="缺少流量监控模板下载权限，操作已拦截",
    )
    xlsx_bytes = build_traffic_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="traffic_attribution_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/ops/shop-health/traffic-import",
    response_model=ApiResponse[ShopHealthMonitorResponse],
)
@idempotent(api_code="API-027-TRAFFIC-IMPORT", required=False)
async def api_import_traffic_metrics(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ShopHealthMonitorResponse]:
    """Import `.xlsx` / `.csv` daily UV/CVR metrics (`422/42202` row errors) & run `CHK-009`."""
    await _assert_any_perm(
        session,
        request,
        user_ctx,
        {"ops:orders:read", "ops:orders:urge", "ops:inventory:recalc"},
        action_label="TRAFFIC_IMPORT",
        denied_msg="缺少流量异动监控导入权限，操作已拦截",
    )
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_traffic_metrics_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "traffic_metrics.xlsx",
        client_ip=client_ip,
    )
    return ApiResponse[ShopHealthMonitorResponse](data=res)


@router.get("/ops/shop-health/return-template")
async def api_download_return_template(
    request: Request,
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download zero-cost `.xlsx` template for 7-day return-rate & 15-day PO locator (`CHK-010`)."""
    await _assert_any_perm(
        session,
        request,
        user_ctx,
        {"ops:orders:read", "ops:inventory:read"},
        action_label="RETURN_TEMPLATE",
        denied_msg="缺少退货监控模板下载权限，操作已拦截",
    )
    xlsx_bytes = build_return_template_xlsx()
    return Response(
        content=xlsx_bytes,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": 'attachment; filename="return_batch_trace_template.xlsx"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/ops/shop-health/return-import",
    response_model=ApiResponse[ShopHealthMonitorResponse],
)
@idempotent(api_code="API-027-RETURN-IMPORT", required=False)
async def api_import_return_metrics(
    request: Request,
    file: UploadFile = File(...),
    user_ctx: UserContext = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> ApiResponse[ShopHealthMonitorResponse]:
    """Import `.xlsx` / `.csv` 7-day return-rate metrics (`422/42202` row errors) & run `CHK-010`."""
    await _assert_any_perm(
        session,
        request,
        user_ctx,
        {"ops:orders:read", "ops:orders:urge", "ops:inventory:recalc"},
        action_label="RETURN_IMPORT",
        denied_msg="缺少退货批次监控导入权限，操作已拦截",
    )
    file_bytes = await file.read()
    client_ip = request.client.host if request.client else ""
    res = await import_return_metrics_excel(
        session,
        user_ctx,
        file_bytes=file_bytes,
        filename=file.filename or "return_metrics.xlsx",
        client_ip=client_ip,
    )
    return ApiResponse[ShopHealthMonitorResponse](data=res)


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
    """API-027: ORDER_OVERDUE / URGE_FEEDBACK, TRAFFIC_ATTRIBUTION & RETURN_BATCH_TRACE."""
    client_ip = request.client.host if request.client else ""
    if body.monitor_type == "URGE_FEEDBACK":
        req_any = {"ops:orders:urge"}
        denied_msg = "缺少待发订单催发回传权限，操作已拦截"
    elif body.monitor_type in ("TRAFFIC_ATTRIBUTION", "RETURN_BATCH_TRACE"):
        req_any = {"ops:orders:read", "ops:orders:urge", "ops:inventory:recalc"}
        denied_msg = "缺少店铺流量/退货健康监控权限，操作已拦截"
    else:
        req_any = {"ops:orders:read", "ops:orders:urge"}
        denied_msg = "缺少待发订单超时巡检或催发权限，操作已拦截"

    await _assert_any_perm(
        session,
        request,
        user_ctx,
        req_any,
        action_label=body.monitor_type,
        denied_msg=denied_msg,
    )

    if body.monitor_type == "TRAFFIC_ATTRIBUTION":
        res = await run_traffic_attribution_monitor(session, user_ctx, body, client_ip=client_ip)
    elif body.monitor_type == "RETURN_BATCH_TRACE":
        res = await run_return_batch_trace_monitor(session, user_ctx, body, client_ip=client_ip)
    else:
        res = await run_order_overdue_monitor(session, user_ctx, body, client_ip=client_ip)
    return ApiResponse[ShopHealthMonitorResponse](data=res)
