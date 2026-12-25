"""Pydantic v2 DTOs for DEV-019: API-030 procurement calc/submit & API-031 delivery/WMS reconcile.

All response models inherit `DesensitizedBaseModel` so Redline #1 (`RULE-036`) physically strips
`unit_cost_price`, `total_order_amount`, `hist_price_diff_rate`, `coop_mode_snapshot`,
`settlement_terms_json`, and `deduction_amount` for unauthorized roles prior to serialization.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.procurement_engine import (
    CapacitySourceLabel,
    ForecastFactorKey,
    ReconcileStatus,
    SalesTierLabel,
)
from app.schemas.product import ExcelRowError

PurchaseOrderType = Literal["FIRST_ORDER", "REORDER_CHASE"]
PurchaseOrderStatus = Literal[
    "CALC_DRAFT",
    "PENDING_REVIEW",
    "RISK_INTERCEPTED",
    "APPROVED",
    "ORDERED",
    "PARTIAL_INBOUND",
    "COMPLETED",
    "DIFF_LOCKED",
    "CANCELLED",
]
ProcurementStep = Literal[
    "LIVE_TIER",
    "FORECAST",
    "CALC_PREVIEW",
    "CREATE_SUBMIT_PO",
    "REVIEW_INTERCEPTED_PO",
    "APPROVE_PO",
    "ISSUE_ORDER",
    "WITHDRAW_TO_DRAFT",
    "CANCEL_PO",
]
ReviewDecision = Literal["APPROVE_INTERCEPTED", "FORCE_APPROVE", "APPROVE", "REJECT", "CANCEL"]
ReconcileMode = Literal["FOLLOW_DELIVERY", "RECONCILE_INBOUND", "DAILY_DELIVERY_PATROL"]
DelayDisposalDecision = Literal["DELAY_CONFIRM", "URGE_SPLIT", "ADJUST_LIVE", "CANCEL_PO"]


# =====================================================================
# API-030: 3-Factor Calc, Inflation Guard (CHK-045) & PO Lifecycle
# =====================================================================


class ThreeFactorInputs(BaseModel):
    """3-factor demand parameters (`RULE-032`)."""

    first_day_net_sales: int = Field(default=0, ge=0)
    first_day_weight: Decimal = Field(default=Decimal("1.00"), ge=Decimal("0"))
    daily_avg_net_sales: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    supplier_lead_days: int | None = Field(default=None, ge=0)
    safety_stock_days: int = Field(default=5, ge=0)
    growth_rate_pct: Decimal = Field(default=Decimal("0.00"))
    current_good_stock: int = Field(default=0, ge=0)
    in_transit_po_qty: int = Field(default=0, ge=0)
    expected_return_qty: int = Field(default=0, ge=0)
    moq_round_step: int = Field(default=0, ge=0)


class PoSkuLineInput(BaseModel):
    """Per-SKU manual order quantity + optional historical size ratio."""

    sku_code: str = Field(..., min_length=6, max_length=48)
    manual_qty: int = Field(..., ge=0)
    hist_size_ratio: Decimal | None = Field(default=None, ge=Decimal("0"))


class LiveSalesTierInput(BaseModel):
    """Single live session post-show sales tiering / ops confirmation row (`REQ-045`)."""

    schedule_id: int | None = Field(default=None, ge=1)
    schedule_code: str | None = Field(default=None, min_length=3, max_length=32)
    spu_code: str | None = Field(default=None, min_length=6, max_length=32)
    post_live_net_sold_qty: int | None = Field(default=None, ge=0)
    gross_sold_qty: int | None = Field(default=None, ge=0)
    refund_qty: int = Field(default=0, ge=0)
    gmv_amt: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    impressions_cnt: int = Field(default=0, ge=0)
    clicks_cnt: int = Field(default=0, ge=0)
    manual_override_tier: str | None = Field(default=None, max_length=24)
    override_reason: str = Field(default="", max_length=256)
    version: int | None = Field(default=None, ge=1)


class LiveSalesTierItem(DesensitizedBaseModel):
    """Persisted post-show live sales tiering & ops alignment row (`REQ-045`, zero cost)."""

    schedule_id: int
    schedule_code: str
    channel_code: str
    live_start_at: str
    spu_id: int
    spu_code: str
    spu_name: str
    planned_stock_qty: int | None = None
    supplier_weekly_capacity: int | None = None
    post_live_net_sold_qty: int | None = None
    gross_sold_qty: int = 0
    refund_qty: int = 0
    gmv_amt: str = "0.00"
    impressions_cnt: int = 0
    clicks_cnt: int = 0
    sell_through_rate_pct: str | None = None
    return_rate_pct: str | None = None
    ai_suggested_tier: SalesTierLabel | None = None
    sales_tier_label: SalesTierLabel | None = None
    tier_short_tag: str | None = None
    tier_display_label: str | None = None
    has_tier_discrepancy: bool = False
    override_reason: str = ""
    ops_tier_confirmed: bool = False
    ops_confirmed_by_name: str | None = None
    ops_confirmed_at: str | None = None
    version: int
    updated_at: str


class LiveSalesTierBatchResponse(DesensitizedBaseModel):
    """Response for `.xlsx`/`.csv` live post-show sales import (`REQ-045`)."""

    imported_count: int
    confirmed_count: int = 0
    items: list[LiveSalesTierItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class ForecastRangeDto(DesensitizedBaseModel):
    """Conservative / Baseline / Optimistic reorder forecast range (`REQ-046`)."""

    low: int
    base: int
    high: int
    conservative_qty: int
    baseline_qty: int
    optimistic_qty: int
    is_new_style_analogy: bool = False
    analogy_note: str = ""


class ForecastBasisItem(DesensitizedBaseModel):
    """Single structured data basis among the 4 mandatory REQ-046 factors."""

    factor_key: ForecastFactorKey
    label: str
    value_display: str
    detail: str


class PriceCompareSummary(DesensitizedBaseModel):
    """Historical same-SPU & 180-day category P50 price compare (`REQ-049` / `CHK-044`).

    Strictly stripped by `RULE-036` for all non-cost roles.
    """

    unit_cost_price: str | None = None
    hist_latest_unit_cost_price: str | None = None
    hist_min_unit_cost_price: str | None = None
    hist_sample_count: int = 0
    hist_price_diff_rate: str | None = None
    category_p50_unit_cost_price: str | None = None
    category_p50_sample_count: int = 0
    category_p50_diff_rate: str | None = None
    max_over_hist_pct: str = "0.00"
    max_over_cat_avg_pct: str = "10.00"
    is_price_high: bool = False
    triggers_chk044: bool = False
    coop_mode_snapshot: str = ""
    supplier_default_coop_mode: str = ""
    coop_mode_matches_profile: bool = True
    suggest_major_change_dual_sign: bool = False
    price_reasons: list[str] = Field(default_factory=list)
    negotiation_hints: list[str] = Field(default_factory=list)


class CalcAndSubmitPoRequest(BaseModel):
    """API-030 POST /api/v1/procurement/orders/calc-and-submit request payload."""

    step: ProcurementStep = "CREATE_SUBMIT_PO"
    po_no: str | None = Field(default=None, max_length=32)
    order_type: PurchaseOrderType = "REORDER_CHASE"
    spu_code: str | None = Field(default=None, min_length=6, max_length=32)
    supplier_id: int | None = Field(default=None, ge=1)
    # REQ-045 LIVE_TIER fields
    schedule_code: str | None = Field(default=None, max_length=32)
    live_tier_items: list[LiveSalesTierInput] = Field(default_factory=list)
    confirm_ops_tier: bool = False
    # REQ-046 FORECAST fields
    three_factors: ThreeFactorInputs = Field(default_factory=ThreeFactorInputs)
    is_new_style_under_24h: bool = False
    category_decay_factor: Decimal = Field(default=Decimal("0.85"), gt=Decimal("0"))
    planned_live_sessions_7d: int = Field(default=0, ge=0)
    return_rate_pct: Decimal = Field(default=Decimal("15.00"), ge=Decimal("0"))
    # REQ-047~050 PO calc/submit fields
    ai_suggest_override: int | None = Field(
        default=None,
        ge=0,
        description="可选：显式传入测算基准建议总量（否则自动按 three_factors 实时计算）",
    )
    sku_items: list[PoSkuLineInput] = Field(default_factory=list)
    unit_cost_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    hist_unit_cost_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    category_avg_cost_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    coop_mode_snapshot: str = Field(default="", max_length=256)
    capacity_verified_flag: bool = False
    capacity_verified: bool | None = None
    capacity_verify_note: str = Field(default="", max_length=256)
    promised_delivery_date: date | None = None
    # Review / approval / withdrawal fields
    decision: ReviewDecision | None = None
    review_comment: str = Field(default="", max_length=500)
    issue_immediately: bool = False
    version: int | None = Field(default=None, ge=1)


class PoSkuLineItem(DesensitizedBaseModel):
    sku_code: str
    ai_suggest_qty: int
    manual_qty: int
    hist_size_ratio: str | None = None
    actual_size_share_pct: str | None = None


class SupplierCapacitySummary(DesensitizedBaseModel):
    """Supplier capacity load summary shown in PAGE-013 sidebar (`REQ-048`)."""

    supplier_id: int
    supplier_code: str
    supplier_name: str
    profile_status: str
    standard_lead_days: int
    weekly_capacity_qty: int
    live_schedule_weekly_capacity: int | None = None
    effective_weekly_capacity_qty: int = 0
    capacity_source_label: CapacitySourceLabel = "MISSING"
    missing_capacity_warning: bool = False
    active_live_planned_qty: int = 0
    active_in_transit_qty: int
    projected_load_qty: int
    utilization_rate_pct: str | None = None
    capacity_overload_warning: bool
    recent_90d_on_time_rate_pct: str | None = None
    recent_90d_quality_incident_cnt: int = 0
    settlement_terms_json: dict[str, Any] = Field(default_factory=dict)


class PurchaseOrderItem(DesensitizedBaseModel):
    """Single PO row (`RULE-036` auto-strips sensitive cost & settlement keys)."""

    po_id: int
    po_no: str
    order_type: PurchaseOrderType
    spu_id: int
    spu_code: str
    spu_name: str
    supplier_id: int
    supplier_code: str
    supplier_name: str
    forecast_three_factors_json: dict[str, Any] = Field(default_factory=dict)
    sku_order_lines: list[PoSkuLineItem] = Field(default_factory=list)
    ai_total_suggest_qty: int
    manual_total_order_qty: int
    over_order_rate: str
    is_ratio_abnormal: bool
    unit_cost_price: str
    total_order_amount: str
    hist_price_diff_rate: str
    coop_mode_snapshot: str
    capacity_verified_flag: bool
    capacity_verify_note: str
    promised_delivery_date: str
    latest_eta_date: str
    is_delivery_overdue: bool = False
    po_status: PurchaseOrderStatus
    created_by: int
    version: int
    created_at: str
    updated_at: str


class InboundDiffItem(DesensitizedBaseModel):
    """Single SKU delivery & net-inbound tolerance reconciliation row (`API-031`)."""

    diff_id: int
    po_id: int
    po_no: str
    spu_code: str
    sku_code: str
    ordered_qty: int
    supplier_shipped_qty: int
    shipment_diff_rate: str
    logistics_signed_at: str | None = None
    first_inbound_at: str | None = None
    is_inbound_timeout: bool
    inbound_timeout_24h: bool
    warehouse_inbound_good_qty: int
    purchase_return_out_qty: int
    net_inbound_qty: int
    tolerance_diff_rate: str
    applied_tolerance_limit_pct: str
    is_over_tolerance: bool
    reconcile_status: ReconcileStatus
    follow_and_diff_remark: str
    version: int
    updated_at: str


class PurchaseOrderDetailResponse(DesensitizedBaseModel):
    """Full PO detail with supplier capacity summary & inbound diff lines."""

    order: PurchaseOrderItem
    supplier_capacity: SupplierCapacitySummary
    inbound_diffs: list[InboundDiffItem] = Field(default_factory=list)


class CalcAndSubmitPoResponse(DesensitizedBaseModel):
    """API-030 response data (`RULE-036` strips sensitive cost fields for non-cost roles)."""

    api_id: str = "API-030"
    step: ProcurementStep
    po_no: str | None = None
    po_status: PurchaseOrderStatus | None = None
    tier_label: SalesTierLabel | None = None
    live_tier_items: list[LiveSalesTierItem] = Field(default_factory=list)
    forecast_range: ForecastRangeDto | None = None
    forecast_basis_items: list[ForecastBasisItem] = Field(default_factory=list)
    ai_forecast_rationale: str = ""
    degraded_to_manual: bool = False
    ai_total_suggest_qty: int = 0
    manual_total_order_qty: int = 0
    over_order_rate: str = "0.00"
    is_inflated: bool = False
    is_ratio_abnormal: bool = False
    max_ratio_dev_pct: str = "0.00"
    unit_cost_price: str | None = None
    total_order_amount: str | None = None
    hist_price_diff_rate: str = "0.00"
    coop_mode_snapshot: str | None = None
    price_compare: PriceCompareSummary | None = None
    formula_desc: str = ""
    intercept_reasons: list[str] = Field(default_factory=list)
    price_reasons: list[str] = Field(default_factory=list)
    sku_order_lines: list[PoSkuLineItem] = Field(default_factory=list)
    supplier_capacity: SupplierCapacitySummary | None = None
    ticket_nos: list[str] = Field(default_factory=list)
    version: int | None = None
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-031: Delivery Follow-up (CHK-056/046) & WMS Net-Inbound (CHK-047)
# =====================================================================


class ShipmentFollowItemInput(BaseModel):
    sku_code: str = Field(..., min_length=6, max_length=48)
    shipped_qty: int = Field(..., ge=0)


class InboundReconcileItemInput(BaseModel):
    po_no: str | None = Field(default=None, max_length=32)
    sku_code: str = Field(..., min_length=6, max_length=48)
    ordered_qty: int | None = Field(default=None, ge=1)
    supplier_shipped_qty: int = Field(default=0, ge=0)
    warehouse_inbound_good_qty: int = Field(default=0, ge=0)
    purchase_return_out_qty: int = Field(default=0, ge=0)
    logistics_signed_at: datetime | None = None
    first_inbound_at: datetime | None = None
    remark: str = Field(default="", max_length=512)


class FulfillmentAndInboundRequest(BaseModel):
    """API-031 POST /api/v1/procurement/fulfillment-and-inbound-diff request payload."""

    mode: ReconcileMode = "FOLLOW_DELIVERY"
    po_no: str | None = Field(default=None, max_length=32)
    latest_eta_date: date | None = None
    is_delayed: bool = False
    disposal_decision: DelayDisposalDecision | None = None
    linked_live_date: date | None = None
    shipped_qty: int | None = Field(default=None, ge=0)
    shipment_items: list[ShipmentFollowItemInput] = Field(default_factory=list)
    inbound_items: list[InboundReconcileItemInput] = Field(default_factory=list)
    remark: str = Field(default="", max_length=512)
    version: int | None = Field(default=None, ge=1)


class FulfillmentAndInboundResponse(DesensitizedBaseModel):
    """API-031 response data."""

    api_id: str = "API-031"
    mode: ReconcileMode
    po_no: str | None = None
    po_status: PurchaseOrderStatus | None = None
    promised_delivery_date: str | None = None
    latest_eta_date: str | None = None
    is_delivery_overdue: bool = False
    due_soon_po_nos: list[str] = Field(default_factory=list)
    overdue_po_nos: list[str] = Field(default_factory=list)
    shipment_diff_rate: str = "0.00"
    net_inbound_qty: int = 0
    tolerance_diff_rate: str = "0.00"
    is_over_tolerance: bool = False
    is_inbound_timeout: bool = False
    inbound_timeout_24h: bool = False
    over_po_detail_rows: list[InboundDiffItem] = Field(default_factory=list)
    timeout_24h_rows: list[InboundDiffItem] = Field(default_factory=list)
    all_reconciled_rows: list[InboundDiffItem] = Field(default_factory=list)
    ticket_nos: list[str] = Field(default_factory=list)
    version: int | None = None
    audit_log_id: int | None = None
    operated_at: str


class WmsExcelImportResponse(DesensitizedBaseModel):
    """Result payload for `.xlsx`/`.csv` WMS inbound reconciliation upload."""

    imported_row_cnt: int
    over_tolerance_cnt: int
    timeout_24h_cnt: int
    ticket_nos: list[str] = Field(default_factory=list)
    reconciled_rows: list[InboundDiffItem] = Field(default_factory=list)
    errors: list[ExcelRowError] = Field(default_factory=list)
    operated_at: str
