"""Pydantic v2 DTOs for DEV-018 & DEV-027: API-026 inventory/abnormal-report & API-027 shop-health."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.desensitize import DesensitizedBaseModel
from app.rules.inventory_engine import AllocMode, OrderUrgeStatus, SlaBucketCode, StockStageType
from app.schemas.product import ExcelRowError

InventoryChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
InventoryAction = Literal[
    "RECALC_ALL",
    "FORMULA_INSPECT",
    "SUBMIT_ABNORMAL_REPORT",
    "PATROL_UNREPORTED_1800",
]
AbnormalReportStatus = Literal["NORMAL", "NEED_REPORT", "REPORTED", "UNREPORTED_ALERT"]
ShopHealthMonitorType = Literal[
    "ORDER_OVERDUE",
    "URGE_FEEDBACK",
    "TRAFFIC_ATTRIBUTION",
    "RETURN_BATCH_TRACE",
]
TrafficClueType = Literal[
    "PRICE_CHANGE",
    "STOCK_SIZE_BREAK",
    "NEGATIVE_REVIEW",
    "COMPLIANCE_ALERT",
    "AD_SPEND_DROP",
]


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
    # PATROL_UNREPORTED_1800 fields (DEV-027 REQ-053 / CHK-048)
    patrol_at: datetime | None = Field(
        default=None,
        description="巡检参考时间(ISO-8601 +08:00)，默认当前上海时间",
    )
    force_after_cutoff: bool = Field(
        default=False,
        description="是否强制视同已过当日 18:00 截止线触发未报备升级巡检",
    )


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
    # DEV-027 enriched shop-health & abnormal GM report metadata
    uv_7d_change_pct: str | None = None
    cvr_7d_change_pct: str | None = None
    refund_rate_7d: str | None = None
    return_rate_7d: str | None = None
    abnormal_report_reason: str | None = None
    abnormal_disposal_plan: str | None = None
    reported_to_gm_at: str | None = None
    reported_by_name: str | None = None
    chk048_ticket_no: str | None = None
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
    reported_to_gm_at: str | None = None
    chk048_ticket_no: str | None = None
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
    unreported_alert_cnt: int = 0
    chk006_tickets: list[str] = Field(default_factory=list)
    chk048_tickets: list[str] = Field(default_factory=list)
    cutoff_hhmm: str = "18:00"
    cutoff_reached: bool = False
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
# API-027: Pending Orders (DEV-018) + Traffic Attribution & Return Batch Trace (DEV-027)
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


class TrafficMetricInput(BaseModel):
    """Single SPU/channel daily UV & CVR metric payload for `TRAFFIC_ATTRIBUTION` (`CHK-009`)."""

    spu_code: str = Field(..., min_length=3, max_length=32)
    sku_code: str | None = Field(default=None, min_length=6, max_length=48)
    channel_code: InventoryChannelCode = "TMALL"
    stat_date: date | None = None
    current_uv: int = Field(..., ge=0)
    baseline_7d_uv: Decimal = Field(..., ge=Decimal("0"))
    prev_day_uv: int | None = Field(default=None, ge=0)
    current_pv: int | None = Field(default=None, ge=0)
    current_paid_buyers: int | None = Field(default=None, ge=0)
    current_cvr_pct: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    baseline_7d_cvr_pct: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))
    ad_spend_change_pct: Decimal | None = None
    is_promo_calendar_day: bool = False


class ReturnReasonStat(BaseModel):
    """One return reason count / optional share entry."""

    reason_label: str = Field(..., min_length=1, max_length=64)
    count: int = Field(..., ge=0)
    ratio_pct: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("100"))


class ReturnRateMetricInput(BaseModel):
    """Single SPU/channel 7-day refund/return metric payload for `RETURN_BATCH_TRACE` (`CHK-010`)."""

    spu_code: str = Field(..., min_length=3, max_length=32)
    sku_code: str | None = Field(default=None, min_length=6, max_length=48)
    channel_code: InventoryChannelCode = "TMALL"
    stat_window_days: int = Field(default=7, ge=1, le=30)
    paid_orders_7d: int = Field(..., ge=0)
    refund_orders_7d: int = Field(..., ge=0)
    shipped_orders_7d: int = Field(..., ge=0)
    return_orders_7d: int = Field(..., ge=0)
    quality_return_orders_7d: int = Field(default=0, ge=0)
    top_return_reasons: list[ReturnReasonStat] = Field(default_factory=list)


class ShopHealthMonitorRequest(BaseModel):
    """API-027 POST /api/v1/ops/shop-health-monitor (ORDER_OVERDUE / TRAFFIC / RETURN)."""

    monitor_type: ShopHealthMonitorType = "ORDER_OVERDUE"
    channel_code: InventoryChannelCode | None = None
    orders: list[PendingOrderInput] = Field(default_factory=list)
    feedback_items: list[OrderUrgeFeedbackItem] = Field(default_factory=list)
    traffic_items: list[TrafficMetricInput] = Field(default_factory=list)
    return_items: list[ReturnRateMetricInput] = Field(default_factory=list)

    @field_validator("monitor_type", mode="before")
    @classmethod
    def _normalize_monitor_type_aliases(cls, value: object) -> object:
        if isinstance(value, str):
            upper = value.strip().upper()
            if upper == "TRAFFIC_FLUCTUATION":
                return "TRAFFIC_ATTRIBUTION"
            if upper == "RETURN_RATE":
                return "RETURN_BATCH_TRACE"
            return upper
        return value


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


class TrafficClueItem(DesensitizedBaseModel):
    """One auto-correlated recent-48h clue for a traffic/CVR anomaly (`CHK-009`)."""

    clue_type: TrafficClueType
    occurred_at: str
    summary: str
    ref_key: str | None = None


class TrafficAttributionItem(DesensitizedBaseModel):
    """Evaluated UV/CVR anomaly card with 48h DB clues & 10s AI attribution summary."""

    spu_code: str
    spu_name: str
    sku_code: str | None = None
    channel_code: InventoryChannelCode
    stat_date: str
    current_uv: int
    baseline_7d_uv: str
    uv_7d_change_pct: str
    current_cvr_pct: str
    baseline_7d_cvr_pct: str
    cvr_7d_change_pct: str
    is_promo_calendar_day: bool = False
    sample_skipped: bool = False
    is_anomalous: bool = False
    anomaly_reasons: list[str] = Field(default_factory=list)
    clues_48h: list[TrafficClueItem] = Field(default_factory=list)
    ai_attribution_summary: str = ""
    degraded_to_manual: bool = False
    chk009_ticket_no: str | None = None


class ReturnReasonOutput(DesensitizedBaseModel):
    """Normalized return reason entry with pure-Decimal percentage string."""

    reason_label: str
    count: int
    ratio_pct: str


class RelatedPoBatchItem(DesensitizedBaseModel):
    """15-day purchase order batch traced for `CHK-010` — STRICTLY ZERO RULE-036 cost fields."""

    po_id: int
    po_no: str
    order_type: str
    po_status: str
    supplier_id: int
    supplier_code: str
    supplier_name: str
    ordered_qty: int
    net_inbound_qty: int = 0
    promised_delivery_date: str
    latest_eta_date: str
    first_inbound_at: str | None = None


class ReturnBatchTraceItem(DesensitizedBaseModel):
    """Evaluated 7-day return-rate card with 15-day non-cost PO batch locator (`CHK-010`)."""

    spu_code: str
    spu_name: str
    sku_code: str | None = None
    channel_code: InventoryChannelCode
    stat_window_days: int = 7
    paid_orders_7d: int
    refund_orders_7d: int
    shipped_orders_7d: int
    return_orders_7d: int
    quality_return_orders_7d: int = 0
    refund_rate_7d: str
    return_rate_7d: str
    quality_return_rate_7d: str
    top_return_reasons: list[ReturnReasonOutput] = Field(default_factory=list)
    sample_skipped: bool = False
    is_anomalous: bool = False
    anomaly_reasons: list[str] = Field(default_factory=list)
    related_po_batches: list[RelatedPoBatchItem] = Field(default_factory=list)
    ai_joint_review_advice: str = ""
    degraded_to_manual: bool = False
    chk010_ticket_no: str | None = None


class ShopHealthMonitorResponse(DesensitizedBaseModel):
    """API-027 unified response data across all 4 monitor modes."""

    api_id: str = "API-027"
    monitor_type: ShopHealthMonitorType
    processed_cnt: int = 0
    alert_triggered_cnt: int = 0
    skipped_small_sample_cnt: int = 0
    overdue_buckets: OverdueBucketsGroup | None = None
    chk007_tickets: list[str] = Field(default_factory=list)
    chk009_tickets: list[str] = Field(default_factory=list)
    chk010_tickets: list[str] = Field(default_factory=list)
    orders: list[PendingOrderItem] = Field(default_factory=list)
    traffic_alerts: list[TrafficAttributionItem] = Field(default_factory=list)
    return_alerts: list[ReturnBatchTraceItem] = Field(default_factory=list)
    degraded_to_manual: bool = False
    ai_summary: str = ""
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


class AbnormalStockCountSummary(DesensitizedBaseModel):
    """Counts of abnormal stock report statuses for PAGE-011 overview KPIs."""

    need_report_cnt: int = 0
    reported_cnt: int = 0
    unreported_alert_cnt: int = 0


class ShopHealthThresholdsSummary(DesensitizedBaseModel):
    """Dynamic threshold snapshot read live from `cfg_check_rule_dict`."""

    chk009: dict[str, str | int]
    chk010: dict[str, str | int]
    chk048: dict[str, str | int]


class ShopHealthSummaryResponse(DesensitizedBaseModel):
    """Read-only summary payload (`GET /api/v1/ops/shop-health/summary`) for PAGE-011 Tabs 3 & 4."""

    thresholds: ShopHealthThresholdsSummary
    traffic_snapshots: list[TrafficAttributionItem] = Field(default_factory=list)
    return_snapshots: list[ReturnBatchTraceItem] = Field(default_factory=list)
    abnormal_stock_summary: AbnormalStockCountSummary
    generated_at: str
