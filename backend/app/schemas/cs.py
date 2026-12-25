"""Strict allowlist Pydantic v2 DTOs for API-032 CS instant SPU knowledge card (DEV-012 / REQ-055).

Security Guarantee (DoD + RULE-036):
Every DTO in this module is strictly allowlisted for frontline customer service & cross-dept Q&A.
Procurement cost fields (`unit_cost_price`, `settlement_terms_json`, etc.), internal promo floor
prices (`promo_floor_price`), supplier identities (`primary_supplier_id`, `supplier_name`,
`supplier_code`), and unapproved script drafts (`ai_draft_text`) are physically excluded from all
schemas and cached payloads regardless of caller role.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

CsActionType = Literal["GET_SPU_CARD"]
CsChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
CsMatchedBy = Literal["EXACT_SPU_CODE", "SKU_CODE", "PLATFORM_ITEM_ID", "KEYWORD_MATCH"]
CsStockStatus = Literal["IN_STOCK", "LOW_STOCK", "OUT_OF_STOCK"]
CsScriptScope = Literal["SPU_SPECIFIC", "GENERAL"]
CsSnippetScenario = Literal["COMPOSITION", "SIZE", "WASH_CARE", "SHIPPING_STOCK"]


class CsAssistantActionRequest(BaseModel):
    """API-032 POST /api/v1/cs/assistant-and-qc-loop request payload (V1.0 GET_SPU_CARD branch)."""

    action: CsActionType = "GET_SPU_CARD"
    spu_code: str | None = Field(default=None, max_length=64, description="精确标准货号")
    keyword: str | None = Field(
        default=None,
        max_length=128,
        description="支持货号、SKU编码、商品简称/标准标题关键词或平台商品ID检索",
    )
    channel_code: CsChannelCode | None = Field(
        default=None,
        description="可选：当前接待渠道，用于前端高亮对应渠道可售库存",
    )
    include_general_scripts: bool = Field(
        default=True,
        description="是否同时返回全店通用已审核标准话术（spu_id IS NULL）",
    )


class CsSpuSearchCandidate(DesensitizedBaseModel):
    """Lightweight SPU candidate item for PAGE-014 debounced search dropdown (0 cost/supplier fields)."""

    spu_code: str
    spu_name: str
    standard_title: str
    category_path: str
    master_status: str
    default_ship_window: str
    promotion_paused: bool = False
    total_sellable_qty: int = Field(default=0, ge=0)
    has_stock: bool = False
    matched_by: CsMatchedBy = "KEYWORD_MATCH"


class CsPriceRange(DesensitizedBaseModel):
    """Public SPU price range (tag & daily sell prices only — zero floor/cost prices)."""

    tag_min: str | None = None
    tag_max: str | None = None
    daily_min: str | None = None
    daily_max: str | None = None


class CsSkuStockItem(DesensitizedBaseModel):
    """SKU public specs, public prices, and clamped non-negative multi-channel sellable stock."""

    sku_code: str
    skc_color_code: str
    color_name: str
    size_code: str
    tag_orig_price: str
    daily_sell_price: str
    welfare_active: bool = False
    welfare_price: str | None = None
    welfare_valid_until: str | None = None
    price_freeze_flag: bool = False
    total_sellable_qty: int = Field(default=0, ge=0)
    channel_sellable: dict[str, int] = Field(default_factory=dict)
    stock_status: CsStockStatus = "OUT_OF_STOCK"


class CsApprovedScriptItem(DesensitizedBaseModel):
    """Approved frontline standard script or product Q&A entry (STRICTLY APPROVED-only)."""

    id: int
    entry_code: str
    entry_type: Literal["PRODUCT_QA", "CS_SCRIPT"]
    scope: CsScriptScope
    issue_theme_tag: str
    approved_standard_text: str
    updated_at: str


class CsQuickReplySnippet(DesensitizedBaseModel):
    """One-click copyable structured CS reply snippet for the 4 REQ-055 consultation scenarios."""

    scenario_code: CsSnippetScenario
    scenario_label: str
    copy_text: str
    ready: bool = True


class CsSpuParamCard(DesensitizedBaseModel):
    """Full PAGE-014 instant SPU knowledge card (stored role-independently in Redis cs:spu_card:*)."""

    spu_code: str
    spu_name: str
    standard_title: str
    category_path: str
    skin_contact_type: str
    skin_contact_label: str
    origin_type: str
    origin_label: str
    craft_complexity_tag: str
    exec_standard: str
    safety_category: str
    safety_category_label: str
    hangtag_img_url: str | None = None
    default_ship_window: str
    ship_window_desc: str
    master_status: str
    promotion_paused: bool = False
    compliance_verified: bool = False
    fabric_composition_json: list[dict[str, Any]] = Field(default_factory=list)
    fabric_composition_summary: str = ""
    size_table_json: dict[str, Any] = Field(default_factory=dict)
    available_colors: list[str] = Field(default_factory=list)
    available_sizes: list[str] = Field(default_factory=list)
    care_and_selling_json: dict[str, Any] = Field(default_factory=dict)
    wash_care_instructions: str = ""
    selling_points: list[str] = Field(default_factory=list)
    missing_experience_fields: list[str] = Field(default_factory=list)
    price_range: CsPriceRange = Field(default_factory=CsPriceRange)
    total_sellable_qty: int = Field(default=0, ge=0)
    channel_totals: dict[str, int] = Field(default_factory=dict)
    inventory_snapshot_available: bool = False
    inventory_last_calc_at: str | None = None
    skus: list[CsSkuStockItem] = Field(default_factory=list)
    approved_scripts: list[CsApprovedScriptItem] = Field(default_factory=list)
    quick_reply_snippets: list[CsQuickReplySnippet] = Field(default_factory=list)
    version: int
    updated_at: str


class CsAssistantResponse(DesensitizedBaseModel):
    """API-032 POST /api/v1/cs/assistant-and-qc-loop response envelope data (GET_SPU_CARD)."""

    action: CsActionType = "GET_SPU_CARD"
    api_id: str = "API-032"
    cache_hit: bool = False
    query_ms: int = Field(default=0, ge=0)
    matched_by: CsMatchedBy = "EXACT_SPU_CODE"
    focus_channel: CsChannelCode | None = None
    candidate_spus: list[CsSpuSearchCandidate] = Field(default_factory=list)
    spu_param_card: CsSpuParamCard
    operated_at: str
