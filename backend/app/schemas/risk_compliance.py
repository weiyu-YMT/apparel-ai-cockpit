"""Pydantic v2 DTOs for DEV-016: API-023 price ledger, API-024 promo recalc & API-025 patrol scan."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.calculators import FullReduceMode

RiskChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
PriceLedgerAction = Literal[
    "UPDATE_PRICE",
    "REGISTER_WELFARE",
    "UNFREEZE_AFTER_FIX",
    "PATROL_PRICE_LEDGER",
]
PatrolScanScope = Literal[
    "BANNER_LINK",
    "MAIN_IMG",
    "SIZE_TABLE",
    "FABRIC_HANGTAG",
    "LIVE_SCRIPT",
]


# =====================================================================
# API-023: Four-Tier Price Ledger, Welfare Registration & Freeze (PAGE-010 Tab 1)
# =====================================================================


class PriceLedgerRowItem(DesensitizedBaseModel):
    """Single SKU row in GET /api/v1/risk/price-ledger (RULE-036 auto-strips unit_cost_price)."""

    sku_id: int
    spu_id: int
    spu_code: str
    spu_name: str
    sku_code: str
    color_name: str
    size_code: str
    tag_orig_price: str
    daily_sell_price: str
    promo_floor_price: str
    unit_cost_price: str | None = None
    welfare_registered: bool
    welfare_price: str | None = None
    welfare_valid_until: str | None = None
    welfare_active: bool
    price_freeze_flag: bool
    version: int
    updated_at: str


class PricePatrolItemInput(BaseModel):
    """Observed live channel price snapshot checked against 4-tier ledger (CHK-008/020)."""

    sku_code: str = Field(..., min_length=6, max_length=48)
    channel_code: RiskChannelCode = "TMALL"
    online_sell_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    display_price: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="主图氛围框/详情海报 OCR 提取展示价（偏离台账触发 CHK-020 红灯）",
    )
    activity_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    is_promo_active: bool = False


class PriceLedgerRequest(BaseModel):
    """API-023 POST /api/v1/risk/price-ledger request payload."""

    action: PriceLedgerAction = "UPDATE_PRICE"
    sku_code: str | None = Field(default=None, min_length=6, max_length=48)
    channel_code: RiskChannelCode = "TMALL"
    tag_orig_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    daily_sell_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    promo_floor_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    welfare_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    welfare_valid_until: datetime | None = None
    welfare_note: str | None = Field(default=None, max_length=256)
    version: int | None = Field(default=None, ge=1)
    patrol_items: list[PricePatrolItemInput] = Field(default_factory=list)


class PricePatrolResultItem(DesensitizedBaseModel):
    """Per-SKU price patrol evaluation outcome (CHK-008 sell/welfare + CHK-020 display)."""

    sku_code: str
    spu_code: str
    channel_code: RiskChannelCode
    expected_anchor_price: str
    observed_sell_price: str | None = None
    observed_display_price: str | None = None
    is_exempt_welfare: bool = False
    welfare_expired: bool = False
    sell_price_mismatch: bool = False
    display_price_mismatch: bool = False
    price_freeze_flag: bool = False
    reasons: list[str] = Field(default_factory=list)
    ticket_nos: list[str] = Field(default_factory=list)


class PriceLedgerResponse(DesensitizedBaseModel):
    """API-023 response data."""

    api_id: str = "API-023"
    action: PriceLedgerAction
    sku_code: str | None = None
    ledger_version: int | None = None
    tag_orig_price: str | None = None
    daily_sell_price: str | None = None
    promo_floor_price: str | None = None
    welfare_registered: bool | None = None
    welfare_price: str | None = None
    welfare_valid_until: str | None = None
    price_freeze_flag: bool | None = None
    patrol_results: list[PricePatrolResultItem] = Field(default_factory=list)
    frozen_sku_codes: list[str] = Field(default_factory=list)
    alert_tickets: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-024: Promo / Coupon Recalculator & Expiry +15min Patrol (PAGE-010 Tab 2)
# =====================================================================


class PromoTierInput(BaseModel):
    threshold: Decimal
    reduce_amt: Decimal


class PromoCouponInput(BaseModel):
    min_spend: Decimal
    discount_amt: Decimal
    label: str = Field(default="店铺券", max_length=64)


class PromoRulePayload(BaseModel):
    """Structured full-reduction + coupon + instant-discount config."""

    full_reduce_mode: FullReduceMode = "NONE"
    step_threshold: Decimal | None = None
    step_reduce_amt: Decimal | None = None
    tiers: list[PromoTierInput] = Field(default_factory=list)
    coupons: list[PromoCouponInput] = Field(default_factory=list)
    instant_discount_amt: Decimal = Field(default=Decimal("0.00"))


class PromoSkuClaimInput(BaseModel):
    sku_code: str = Field(..., min_length=6, max_length=48)
    activity_price: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="活动标价；缺省自动取台账 daily_sell_price",
    )
    page_claimed_final_price: Decimal = Field(..., ge=Decimal("0"))


class PromoRecalcPatrolRequest(BaseModel):
    """API-024 POST /api/v1/risk/promo-recalc-patrol request payload."""

    activity_id: str = Field(..., min_length=1, max_length=64)
    channel_code: RiskChannelCode = "TMALL"
    activity_start_at: datetime | None = None
    activity_end_at: datetime | None = None
    banner_still_online: bool = False
    rule_json: PromoRulePayload = Field(default_factory=PromoRulePayload)
    skus: list[PromoSkuClaimInput] = Field(..., min_length=1, max_length=200)
    dry_run: bool = Field(
        default=False,
        description="为 true 时仅实时试算返回预览，不写库不发红灯工单",
    )


class PromoSkuCalcResult(DesensitizedBaseModel):
    """Exact pure-Decimal promo recalculation result for one SKU."""

    sku_code: str
    spu_code: str
    activity_price: str
    full_reduce_amt: str
    coupon_discount_amt: str
    instant_discount_amt: str
    system_calc_price: str
    claimed_price: str
    diff_amt: str
    protection_floor_price: str
    below_floor: bool = False
    is_expired_online: bool = False
    is_error: bool = False
    error_reasons: list[str] = Field(default_factory=list)
    formula_desc: str = ""
    red_ticket_id: int | None = None
    red_ticket_no: str | None = None


class PromoRecalcPatrolResponse(DesensitizedBaseModel):
    """API-024 response data."""

    api_id: str = "API-024"
    activity_id: str
    channel_code: RiskChannelCode
    dry_run: bool = False
    error_count: int = 0
    calc_results: list[PromoSkuCalcResult] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-025: Omnichannel Compliance Patrol & Live Handcard Scan (PAGE-010 Tab 3 & 4)
# =====================================================================


class PatrolScanTargetInput(BaseModel):
    """Optional page/OCR/script snapshot provided directly for a target SPU."""

    spu_code: str | None = Field(default=None, min_length=6, max_length=32)
    channel_code: RiskChannelCode = "TMALL"
    main_img_ocr_text: str | None = Field(default=None, max_length=4000)
    main_img_text_coverage_pct: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        le=Decimal("100"),
    )
    detail_size_table_sizes: list[str] | None = None
    detail_size_dimensions: list[str] | None = None
    detail_fabric_text: str | None = Field(default=None, max_length=4000)
    live_script_text: str | None = Field(default=None, max_length=50_000)
    assignee_user_id: int | None = Field(default=None, ge=1)


class PatrolScanRequest(BaseModel):
    """API-025 POST /api/v1/risk/patrol-scan request payload."""

    scan_scopes: list[PatrolScanScope] = Field(..., min_length=1)
    spu_codes: list[str] = Field(default_factory=list)
    channel_code: RiskChannelCode | None = None
    is_full_shop_scan: bool = False
    dry_run: bool = Field(
        default=False,
        description="直播话术/文案上线前即时预检模式（高亮风险词与替换建议，不建红灯单）",
    )
    scan_text: str | None = Field(
        default=None,
        max_length=50_000,
        description="可选：粘贴的直播话术手卡或详情页文案文本",
    )
    trademark_whitelist: list[str] = Field(
        default_factory=list,
        description="可选：品牌注册商标白名单词条（免报 CHK-018 误伤）",
    )
    targets: list[PatrolScanTargetInput] = Field(default_factory=list)
    probe_live_urls: bool = Field(
        default=False,
        description="为 true 时对 is_online=TRUE 首页海报执行实时 HTTP 可达性与落地页匹配探测",
    )


BannerPatrolResult = Literal["OK", "DEAD_LINK", "TARGET_MISMATCH"]


class BannerRegisterRequest(BaseModel):
    """Register or update a shop homepage banner slot for REQ-026 / JOB-003 dead-link patrol."""

    banner_id: int | None = Field(default=None, ge=1)
    channel_code: RiskChannelCode
    shop_code: str = Field(default="MAIN_FLAGSHIP", min_length=1, max_length=32)
    slot_code: str = Field(..., min_length=1, max_length=32)
    banner_img_url: str = Field(..., min_length=1, max_length=512)
    target_jump_url: str = Field(..., min_length=1, max_length=512)
    expected_spu_code: str | None = Field(default=None, max_length=32)
    expected_topic_keyword: str = Field(default="", max_length=128)
    is_online: bool = True
    version: int | None = Field(default=None, ge=1)


class BannerPatrolItem(DesensitizedBaseModel):
    """Single registered shop homepage banner patrol row (`vis_shop_banner_patrol`)."""

    id: int
    channel_code: RiskChannelCode
    shop_code: str
    slot_code: str
    banner_img_url: str
    target_jump_url: str
    expected_spu_id: int | None = None
    expected_spu_code: str | None = None
    expected_topic_keyword: str = ""
    is_online: bool
    last_http_status: int
    patrol_result: BannerPatrolResult
    last_patrol_at: str | None = None
    degraded_to_manual: bool = False
    version: int
    updated_at: str


class BannerManualCheckItem(DesensitizedBaseModel):
    """Fallback manual patrol checklist item when anti-bot/CAPTCHA/timeout hits (`JOB-003`)."""

    banner_id: int
    channel_code: RiskChannelCode
    shop_code: str
    slot_code: str
    target_jump_url: str
    expected_spu_code: str | None = None
    reason: str
    checklist_title: str = "视觉装修岗每日巡店打卡单"


class PatrolHitSummary(DesensitizedBaseModel):
    HIGH: int = 0
    MEDIUM: int = 0
    LOW: int = 0


class PatrolHitDetail(DesensitizedBaseModel):
    """Single compliance violation hit returned by API-025."""

    rule_code: str
    severity_level: Literal["HIGH", "MEDIUM", "LOW"]
    scope: PatrolScanScope
    spu_code: str | None = None
    channel_code: str | None = None
    evidence_snippet: str
    matched_terms: list[str] = Field(default_factory=list)
    replacements: dict[str, str] = Field(default_factory=dict)
    suggested_fix: str
    ticket_id: int | None = None
    ticket_no: str | None = None


class PatrolScanResponse(DesensitizedBaseModel):
    """API-025 response data."""

    api_id: str = "API-025"
    job_id: str
    dry_run: bool = False
    scanned_cnt: int = 0
    hit_summary: PatrolHitSummary = Field(default_factory=PatrolHitSummary)
    hit_details: list[PatrolHitDetail] = Field(default_factory=list)
    sanitized_text: str | None = None
    banner_degraded_to_manual: bool = False
    banner_patrol_results: list[BannerPatrolItem] = Field(default_factory=list)
    manual_banner_checklist: list[BannerManualCheckItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str
