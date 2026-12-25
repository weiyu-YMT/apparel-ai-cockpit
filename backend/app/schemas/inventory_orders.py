"""Pydantic v2 DTOs for DEV-018: API-026 inventory engine & API-027 ORDER_OVERDUE monitor."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.inventory_engine import AllocMode, OrderUrgeStatus, SlaBucketCode, StockStageType
from app.schemas.product import ExcelRowError

InventoryChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
InventoryAction = Literal["RECALC_ALL", "FORMULA_INSPECT", "SUBMIT_ABNORMAL_REPORT"]
AbnormalReportStatus = Literal["NORMAL", "NEED_REPORT", "REPORTED", "UNREPORTED_ALERT"]
ShopHealthMonitorType = Literal["ORDER_OVERDUE", "URGE_FEEDBACK"]


# =====================================================================
# API-026: Four-Channel Sellable Inventory & Abnormal Report (PAGE-011 Tab 1)
# =====================================================================


class InventoryFactorInput(BaseModel):
    """Optional factor override for one SKU during RECALC_ALL or manual snapshot update."""

    sku_code: str = Field(..., min_length=6, max_length=48)
    stock_stage_type: StockStageType | None = None
    oversell_factor_k: Decimal | None = Field(default=None, ge=Decimal("0.50"), le=Decimal("10.00"))
    safety_stock_threshold: int | None = Field(default=None, ge=0)
    po_unarrived_qty: int | None = Field(default=None, ge=0)
    new_inbound_total_qty: int | None = Field(default=None, ge=0)
    shipped_order_qty: int | None = Field(default=None, ge=0)
    unshipped_valid_order_qty: int | None = Field(default=None, ge=0)
    return_in_transit_qty: int | None = Field(default=None, ge=0)
    return_in_warehouse_qty: int | None = Field(default=None, ge=0)
    defect_frozen_qty: int | None = Field(default=None, ge=0)


class InventoryRecalcAndReportRequest(BaseModel):
    """API-026 POST /api/v1/inventory/recalculate-and-report request payload."""

    action: InventoryAction = "RECALC_ALL"
    sku_codes: list[str] = Field(default_factory=list)
    factor_overrides: list[InventoryFactorInput] = Field(default_factory=list)
    sync_po_from_db: bool = Field(
        default=True,
        description="是否自动从 proc_purchase_order 聚合在途量（严格剔除 RISK_INTERCEPTED 拦截单）",
    )
    force: bool = Field(
        default=False,
        description="是否绕过 30 秒租户防抖锁强制重算",
    )
    # SUBMIT_ABNORMAL_REPORT fields (42217 if missing)
    abnormal_reason: str | None = Field(default=None, max_length=500)
    disposal_plan: str | None = Field(default=None, max_length=1000)
    version: int | None = Field(default=None, ge=1)


class InventorySnapshotItem(DesensitizedBaseModel):
    """Unified OPS + PROC same-source inventory snapshot row (RULE-036 compliant, 0 cost fields)."""

    snap_id: int | None = None
    sku_id: int
    spu_id: int
    spu_code: str
    spu_name: str
    sku_code: str
    color_name: str
    size_code: str
    stock_stage_type: StockStageType
    oversell_factor_k: str
    safety_stock_threshold: int
    alloc_mode: AllocMode
    po_unarrived_qty: int
    new_inbound_total_qty: int
    shipped_order_qty: int
    unshipped_valid_order_qty: int
    return_in_transit_qty: int
    return_in_warehouse_qty: int
    defect_frozen_qty: int
    applied_formula_desc: str
    raw_sellable_pool_qty: int
    sellable_total_qty: int
    channel_sellable_json: dict[str, int]
    is_negative_pool: bool = False
    is_low_stock: bool = False
    low_stock_channels: list[str] = Field(default_factory=list)
    abnormal_stock_report_status: AbnormalReportStatus = "NORMAL"
    chk006_ticket_no: str | None = None
    overdue_order_buckets_json: dict[str, int] = Field(default_factory=dict)
    version: int = 1
    last_calc_at: str


class InventoryFormulaInspectCard(DesensitizedBaseModel):
    """Single-SKU formula verification card (`GET /api/v1/inventory/snapshots/{sku_code}/formula`)."""

    sku_code: str
    spu_code: str
    spu_name: str
    stock_stage_type: StockStageType
    oversell_factor_k: str
    alloc_mode: AllocMode
    po_unarrived_qty: int
    excluded_intercepted_po_qty: int = 0
    new_inbound_total_qty: int
    shipped_order_qty: int
    unshipped_valid_order_qty: int
    return_in_transit_qty: int
    return_in_warehouse_qty: int
    raw_sellable_pool_qty: int
    sellable_total_qty: int
    channel_sellable_json: dict[str, int]
    applied_formula_desc: str
    safety_stock_threshold: int
    is_negative_pool: bool
    is_low_stock: bool
    low_stock_channels: list[str] = Field(default_factory=list)
    abnormal_stock_report_status: AbnormalReportStatus = "NORMAL"
    last_calc_at: str


class InventoryRecalcAndReportResponse(DesensitizedBaseModel):
    """API-026 response data."""

    api_id: str = "API-026"
    action: InventoryAction
    calc_batch_no: str
    debounced: bool = False
    alloc_mode: AllocMode
    updated_sku_cnt: int = 0
    low_stock_alert_cnt: int = 0
    negative_pool_cnt: int = 0
    chk006_tickets: list[str] = Field(default_factory=list)
    sku_snapshots: list[InventorySnapshotItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class InventoryExcelImportResponse(DesensitizedBaseModel):
    """Result payload for `.xlsx`/`.csv` inventory factor snapshot import."""

    imported_sku_cnt: int
    calc_batch_no: str
    low_stock_alert_cnt: int
    negative_pool_cnt: int
    chk006_tickets: list[str] = Field(default_factory=list)
    errors: list[ExcelRowError] = Field(default_factory=list)
    operated_at: str


# =====================================================================
# API-027 (ORDER_OVERDUE & URGE_FEEDBACK): 4-Tier Pending Orders (PAGE-011 Tab 2)
# =====================================================================


class PendingOrderInput(BaseModel):
    """Single pending order item supplied to API-027 ORDER_OVERDUE monitor."""

    channel_code: InventoryChannelCode
    platform_order_no: str = Field(..., min_length=3, max_length=64)
    sku_code: str = Field(..., min_length=6, max_length=48)
    order_qty: int = Field(default=1, ge=1)
    paid_at: datetime
    promise_latest_ship_at: datetime | None = Field(
        default=None,
        description="平台承诺最晚发货时间；缺省触发 422 / 40003 硬校验拦截",
    )
    sla_bucket: SlaBucketCode | None = None


class OrderUrgeFeedbackItem(BaseModel):
    """Logistics tracking or platform-delay feedback writeback payload."""

    order_id: int | None = Field(default=None, ge=1)
    channel_code: InventoryChannelCode | None = None
    platform_order_no: str | None = Field(default=None, min_length=3, max_length=64)
    urge_status: Literal["URGED_SHIPPED", "REPORTED_DELAY"]
    tracking_no_feedback: str = Field(..., min_length=2, max_length=256)
    version: int = Field(..., ge=1)


class ShopHealthMonitorRequest(BaseModel):
    """API-027 POST /api/v1/ops/shop-health-monitor (DEV-018 ORDER_OVERDUE & URGE_FEEDBACK)."""

    monitor_type: ShopHealthMonitorType = "ORDER_OVERDUE"
    channel_code: InventoryChannelCode | None = None
    orders: list[PendingOrderInput] = Field(default_factory=list)
    feedback_items: list[OrderUrgeFeedbackItem] = Field(default_factory=list)


class OrderBucketSummary(DesensitizedBaseModel):
    """Counts for one SLA bucket (`24H` / `48H` / `3D` / `7D`)."""

    bucket_code: SlaBucketCode
    warn_lead_hours: int
    total_cnt: int = 0
    normal_cnt: int = 0
    near_overdue_cnt: int = 0
    overdue_cnt: int = 0
    urged_shipped_cnt: int = 0
    reported_delay_cnt: int = 0


class OverdueBucketsGroup(DesensitizedBaseModel):
    """Spec 02 API-027 `overdue_buckets{H24, H48, D3, D7}` summary."""

    H24: OrderBucketSummary
    H48: OrderBucketSummary
    D3: OrderBucketSummary
    D7: OrderBucketSummary


class PendingOrderItem(DesensitizedBaseModel):
    """Single row in GET /api/v1/ops/pending-orders & API-027 response."""

    order_id: int
    channel_code: InventoryChannelCode
    platform_order_no: str
    sku_id: int
    sku_code: str
    spu_code: str
    spu_name: str
    order_qty: int
    paid_at: str
    promise_latest_ship_at: str
    sla_bucket: SlaBucketCode
    remaining_hours: str
    warn_lead_hours: int
    urge_status: OrderUrgeStatus
    tracking_no_feedback: str
    chk007_ticket_no: str | None = None
    version: int
    updated_at: str


class PendingOrderListResponse(DesensitizedBaseModel):
    """Paginated pending orders response with live 4-tier bucket summary cards."""

    total: int
    page: int
    page_size: int
    overdue_buckets: OverdueBucketsGroup
    records: list[PendingOrderItem] = Field(default_factory=list)


class ShopHealthMonitorResponse(DesensitizedBaseModel):
    """API-027 response data (DEV-018 ORDER_OVERDUE & URGE_FEEDBACK branch)."""

    api_id: str = "API-027"
    monitor_type: ShopHealthMonitorType
    processed_cnt: int = 0
    alert_triggered_cnt: int = 0
    overdue_buckets: OverdueBucketsGroup
    chk007_tickets: list[str] = Field(default_factory=list)
    orders: list[PendingOrderItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class PendingOrdersExcelImportResponse(DesensitizedBaseModel):
    """Result payload for `.xlsx`/`.csv` pending orders upload."""

    imported_cnt: int
    alert_triggered_cnt: int
    overdue_buckets: OverdueBucketsGroup
    chk007_tickets: list[str] = Field(default_factory=list)
    errors: list[ExcelRowError] = Field(default_factory=list)
    operated_at: str
