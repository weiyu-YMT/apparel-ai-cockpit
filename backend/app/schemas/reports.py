"""Pydantic v2 DTOs for DEV-022 Business Reports (API-005 Sales & API-007 Ad ROI Funnel).

All response models inherit `DesensitizedBaseModel` (`RULE-036`) and serialize pure-Decimal strings.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.reports_engine import (
    AdPlatformCode,
    FunnelIssueTag,
    SalesChannelCode,
    SalesStatusTag,
)

ReportPeriodType = Literal["DAILY", "WEEKLY", "MONTHLY"]
ReportDocStatus = Literal["DRAFT", "SUBMITTED", "PUBLISHED"]
AdRoiAction = Literal["IMPORT_ANALYZE", "GM_CONFIRM_TARGETS", "PUBLISH_REPORT"]


# =====================================================================
# API-005: Multi-Channel Sales Report & Gap Summary (PAGE-002 Tab 1)
# =====================================================================


class SalesMetricRowInput(BaseModel):
    """Single channel-day sales input row (target, gross GMV, settled refund)."""

    stat_date: date
    channel_code: SalesChannelCode
    target_sales_amt: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    gross_gmv_amt: Decimal = Field(..., ge=Decimal("0.00"))
    refund_amt: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))


class SalesReportUploadRequest(BaseModel):
    """API-005 POST /api/v1/reports/sales/upload-summarize request payload."""

    period_type: ReportPeriodType = "DAILY"
    period_code: str = Field(..., min_length=4, max_length=20)
    rows: list[SalesMetricRowInput] = Field(..., min_length=1, max_length=500)
    publish: bool = False
    version: int | None = Field(default=None, ge=1)


class SalesChannelSummaryItem(DesensitizedBaseModel):
    """Per-channel completion rate & gap output row (`RULE-006`)."""

    channel_code: SalesChannelCode
    channel_label: str
    target_amt: str
    gross_gmv_amt: str
    refund_amt: str
    net_sales_amt: str
    completion_rate: str | None = None
    gap_amount: str
    excess_amount: str
    status_tag: SalesStatusTag


class SalesTrendPoint(DesensitizedBaseModel):
    """Daily trend point for PAGE-002 Tab 1 ECharts visualization."""

    stat_date: str
    net_sales_amt: str
    target_amt: str
    gap_amount: str


class SalesReportResponse(DesensitizedBaseModel):
    """API-005 response data."""

    api_id: str = "API-005"
    report_id: int | None = None
    record_code: str | None = None
    period_type: ReportPeriodType
    period_code: str
    status: ReportDocStatus = "DRAFT"
    version: int = 1
    summary_table: list[SalesChannelSummaryItem] = Field(default_factory=list)
    total_target_amt: str = "0.00"
    total_gross_gmv_amt: str = "0.00"
    total_refund_amt: str = "0.00"
    total_net_sales_amt: str = "0.00"
    total_completion_rate: str | None = None
    total_gap_amount: str = "0.00"
    trend_points: list[SalesTrendPoint] = Field(default_factory=list)
    ai_diagnosis_draft: str = ""
    degraded_to_manual: bool = False
    history_periods: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-007: 4-Platform Ad ROI Funnel & GM Target Lock (PAGE-002 Tab 3)
# =====================================================================


class AdMetricRowInput(BaseModel):
    """Single ad platform funnel input row."""

    stat_date: date
    platform_code: AdPlatformCode
    ad_cost_amt: Decimal = Field(..., ge=Decimal("0.00"))
    gross_gmv_amt: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0.00"))
    impressions_cnt: int = Field(default=0, ge=0)
    clicks_cnt: int = Field(default=0, ge=0)
    paid_orders_cnt: int = Field(default=0, ge=0)


class AdRoiAnalyzeOrConfirmRequest(BaseModel):
    """API-007 POST /api/v1/reports/ad-roi/analyze-or-confirm request payload."""

    action: AdRoiAction = "IMPORT_ANALYZE"
    period_code: str = Field(..., min_length=4, max_length=20)
    ad_rows: list[AdMetricRowInput] = Field(default_factory=list)
    roi_targets: dict[str, Decimal] | None = None
    version: int | None = Field(default=None, ge=1)
    rule_version: int | None = Field(default=None, ge=1)


class AdRoiTargetsUpdateRequest(BaseModel):
    """PUT /api/v1/reports/ad-roi/targets GM-only target lock request payload."""

    roi_targets: dict[str, Decimal]
    period_code: str | None = Field(default=None, max_length=20)
    rule_version: int | None = Field(default=None, ge=1)
    version: int | None = Field(default=None, ge=1)


class AdPlatformMetricItem(DesensitizedBaseModel):
    """Per-platform ROI, CTR, CVR & funnel diagnosis output row (`RULE-008`)."""

    platform_code: AdPlatformCode
    platform_label: str
    cost: str
    gmv: str
    impressions: int
    clicks: int
    paid_orders: int
    actual_roi: str | None = None
    target_roi: str
    roi_diff: str | None = None
    is_below_target: bool = False
    is_zero_conversion: bool = False
    ctr: str | None = None
    cvr: str | None = None
    funnel_issue_tag: FunnelIssueTag


class AdRoiReportResponse(DesensitizedBaseModel):
    """API-007 response data."""

    api_id: str = "API-007"
    report_id: int | None = None
    record_code: str | None = None
    period_code: str
    status: ReportDocStatus = "DRAFT"
    version: int = 1
    rule_version: int = 1
    target_confirmed_by_gm: bool = False
    roi_targets: dict[str, str] = Field(default_factory=dict)
    channel_metrics: list[AdPlatformMetricItem] = Field(default_factory=list)
    total_cost: str = "0.00"
    total_gmv: str = "0.00"
    blended_roi: str | None = None
    ai_opt_advice: str = ""
    degraded_to_manual: bool = False
    history_periods: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# DEV-032 / API-006: 5-Competitor Anti-Hallucination Reports (PAGE-002 Tab 2)
# =====================================================================

CompetitorPeriodType = Literal["WEEKLY", "MONTHLY"]
CompetitorCollectionStatus = Literal["COLLECTED", "NOT_COLLECTED"]
CompetitorPublishStatus = Literal["DRAFT", "PUBLISHED"]


class CompetitorRecordInput(BaseModel):
    """Single raw observation record for one whitelisted competitor flagship store."""

    record_id: str | None = Field(default=None, max_length=64)
    shop_name: str = Field(..., min_length=1, max_length=64)
    new_spu_cnt: int | None = Field(default=None, ge=0, le=100_000)
    avg_price: Decimal | None = Field(default=None, ge=Decimal("0.00"), le=Decimal("999999.99"))
    price_band: str = Field(default="", max_length=64)
    top_hot_sales_qty: int | None = Field(default=None, ge=0, le=10_000_000)
    promo_mechanism: str = Field(default="", max_length=256)
    negative_keywords: list[str] = Field(default_factory=list, max_length=20)
    observation_note: str = Field(default="", max_length=500)
    collected_at: datetime | None = None


class CompetitorReportGenerateRequest(BaseModel):
    """API-006 POST /api/v1/reports/competitors/generate request payload."""

    period_type: CompetitorPeriodType = "WEEKLY"
    period_code: str = Field(..., min_length=4, max_length=20)
    competitor_records: list[CompetitorRecordInput] = Field(default_factory=list, max_length=200)
    publish: bool = False
    version: int | None = Field(default=None, ge=1)


class CompetitorInsightItem(DesensitizedBaseModel):
    """Evidence-bound insight bullet citing verifiable source_record_ids."""

    title: str
    detail: str
    source_record_ids: list[str] = Field(default_factory=list)
    collected_at: str


class CompetitorMatrixItem(DesensitizedBaseModel):
    """Per-shop row covering all 5 whitelisted brands (explicit NOT_COLLECTED when missing)."""

    brand_code: str
    shop_name: str
    collection_status: CompetitorCollectionStatus
    status_label: str
    new_spu_cnt: int | None = None
    avg_price: str | None = None
    price_band: str = ""
    top_hot_sales_qty: int | None = None
    promo_mechanism: str = ""
    negative_keywords: list[str] = Field(default_factory=list)
    insights: list[CompetitorInsightItem] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)
    collected_at: str | None = None


class CompetitorActionSuggestion(DesensitizedBaseModel):
    """Evidence-bound counter-strategy recommendation derived strictly from collected shops."""

    suggestion_id: str
    title: str
    action_detail: str
    priority: Literal["HIGH", "MEDIUM", "LOW"] = "MEDIUM"
    target_shop_names: list[str] = Field(default_factory=list)
    source_record_ids: list[str] = Field(default_factory=list)


class CompetitorDataSourceRef(DesensitizedBaseModel):
    """1:1 traceable raw observation reference bound into API-006 output."""

    record_id: str
    brand_code: str
    shop_name: str
    collected_at: str
    summary: str


class CompetitorReportResponse(DesensitizedBaseModel):
    """API-006 response DTO for PAGE-002 Tab 2 (zero RULE-036 cost fields)."""

    api_id: str = "API-006"
    report_id: int | None = None
    period_type: CompetitorPeriodType = "WEEKLY"
    period_code: str
    publish_status: CompetitorPublishStatus = "DRAFT"
    version: int = 1
    whitelist_shops: list[str] = Field(default_factory=list)
    covered_shops: list[str] = Field(default_factory=list)
    missing_shops: list[str] = Field(default_factory=list)
    competitor_matrix: list[CompetitorMatrixItem] = Field(default_factory=list)
    ai_response_suggestions: list[CompetitorActionSuggestion] = Field(default_factory=list)
    data_source_refs: list[CompetitorDataSourceRef] = Field(default_factory=list)
    ai_action_advice: str = ""
    degraded_to_manual: bool = False
    history_periods: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str
