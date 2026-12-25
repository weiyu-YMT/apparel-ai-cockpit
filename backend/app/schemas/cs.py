"""Strict allowlist Pydantic v2 DTOs for API-032 CS instant card (DEV-012) & Mode B QC loop (DEV-029).

Security Guarantee (DoD + RULE-036):
Every DTO in this module is strictly allowlisted for frontline customer service, Product-CS Q&A,
script approval, and Warehouse QC defect dual-loop. Procurement cost fields (`unit_cost_price`,
`settlement_terms_json`, etc.), internal promo floor prices (`promo_floor_price`), supplier
settlement identities, and unapproved drafts (`ai_draft_text` in `GET_SPU_CARD`) are physically
excluded from frontline schemas and cached payloads regardless of caller role.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.cs_qc_engine import QualityTrend
from app.schemas.ops_insight_progress import PiiRedactionSummary

CsActionType = Literal[
    "GET_SPU_CARD",
    "IMAGE_SEARCH",
    "INDEX_VISUAL_VECTORS",
    "QA_ASK",
    "QA_DRAFT",
    "QA_PUBLISH",
    "COMPLAINT_POLISH",
    "SCRIPT_AUDIT",
    "IMPORT_DEFECT_TABLE",
    "SIGN_WAREHOUSE_WARN",
    "CLOSE_DEFECT_LOOP",
]
CsVisualSliceType = Literal[
    "FULL_GARMENT",
    "WHITE_BG",
    "DETAIL_SLICE",
    "CROP_UPPER_COLLAR",
    "CROP_CENTER_FABRIC",
    "CROP_LOWER_CUFF",
    "CROP_LEFT_SLEEVE",
    "CROP_RIGHT_SLEEVE",
]
CsSalesStatus = Literal["ON_SALE", "PROMO_PAUSED", "OUT_OF_STOCK", "DRAFT"]
CsChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
CsMatchedBy = Literal["EXACT_SPU_CODE", "SKU_CODE", "PLATFORM_ITEM_ID", "KEYWORD_MATCH"]
CsStockStatus = Literal["IN_STOCK", "LOW_STOCK", "OUT_OF_STOCK"]
CsScriptScope = Literal["SPU_SPECIFIC", "GENERAL"]
CsSnippetScenario = Literal["COMPOSITION", "SIZE", "WASH_CARE", "SHIPPING_STOCK"]
CsQaDisplayStage = Literal["PENDING_ANSWER", "PENDING_APPROVAL", "APPROVED", "REJECTED"]
CsWarehouseSignStatus = Literal["NOT_REQUIRED", "UNSIGNED", "SIGNED_EXECUTING"]
CsDefectApprovalStatus = Literal["DRAFT", "DUAL_LOOP_OPEN", "DUAL_LOOP_CLOSED"]


# =====================================================================
# Mode B Request Sub-Models (DEV-029: REQ-014, REQ-056, REQ-057)
# =====================================================================


class CsDefectRowInput(BaseModel):
    """One row of the imported 《次品表》 for REQ-057 / CHK-036 high-frequency QC detection."""

    spu_code: str = Field(..., min_length=3, max_length=32)
    sku_code: str | None = Field(default=None, max_length=48)
    issue_theme_tag: str = Field(..., min_length=1, max_length=64)
    defect_qty: int = Field(..., ge=0)
    shipped_qty: int = Field(..., ge=0)
    prev_month_defect_rate: Decimal | None = Field(
        default=None, ge=Decimal("0"), le=Decimal("100")
    )
    is_major_defect: bool = False
    supplier_batch_hint: str | None = Field(default=None, max_length=64)


class CsVisualIndexImageInput(BaseModel):
    """Direct base64 image slice submitted for sync pgvector HNSW indexing."""

    slice_type: CsVisualSliceType = "FULL_GARMENT"
    slice_label: str | None = Field(default=None, max_length=64)
    source_url: str | None = Field(default=None, max_length=512)
    image_base64: str = Field(..., min_length=8)


class CsVisualVectorIndexRequest(BaseModel):
    """Explicit sync pgvector HNSW indexing payload (`POST /api/v1/cs/image-search/index`)."""

    spu_code: str = Field(..., min_length=3, max_length=32)
    package_id: int | None = Field(default=None, ge=1)
    images: list[CsVisualIndexImageInput] = Field(default_factory=list, max_length=12)
    include_storage_assets: bool = True


class CsAssistantActionRequest(BaseModel):
    """API-032 POST /api/v1/cs/assistant-and-qc-loop request payload (Mode A + Mode B)."""

    action: CsActionType = "GET_SPU_CARD"
    # Mode A (GET_SPU_CARD & IMAGE_SEARCH — 100% DEV-012 backward compatible)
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
    # DEV-031 IMAGE_SEARCH & INDEX_VISUAL_VECTORS fields
    image_base64: str | None = Field(default=None, description="买家局部图 Base64（支持 DataURL）")
    top_k: int = Field(default=5, ge=1, le=20, description="以图搜款召回候选款数量（默认 TOP5）")
    index_images_base64: list[CsVisualIndexImageInput] = Field(default_factory=list, max_length=12)
    include_storage_assets: bool = True
    # Mode B shared fields (REQ-014 / REQ-056 / REQ-057)
    entry_id: int | None = Field(default=None, ge=1)
    issue_theme_tag: str | None = Field(default=None, max_length=64)
    question_text: str | None = Field(default=None, max_length=1000)
    raw_complaint_text: str | None = Field(default=None, max_length=3000)
    approved_standard_text: str | None = Field(default=None, max_length=3000)
    decision: Literal["APPROVE", "REJECT"] | None = None
    reject_reason: str | None = Field(default=None, max_length=500)
    review_month: str | None = Field(default=None, max_length=10)
    defect_rows: list[CsDefectRowInput] = Field(default_factory=list)
    rework_plan: str | None = Field(default=None, max_length=1000)
    linked_script_id: int | None = Field(default=None, ge=1)
    close_note: str | None = Field(default=None, max_length=500)
    version: int | None = Field(default=None, ge=1)


# =====================================================================
# Mode A Response Models (DEV-012 — 100% preserved)
# =====================================================================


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


# =====================================================================
# Mode B Response Models (DEV-029: REQ-014, REQ-056, REQ-057)
# =====================================================================


class CsQaScriptItem(DesensitizedBaseModel):
    """Product-CS collaborative Q&A or weekly complaint 3-part script workflow record."""

    id: int
    entry_code: str
    entry_type: Literal["PRODUCT_QA", "CS_SCRIPT"]
    spu_code: str | None = None
    spu_name: str | None = None
    issue_theme_tag: str
    question_text: str = ""
    masked_complaint_excerpt: str = ""
    ai_draft_text: str = ""
    empathy_part: str = ""
    explanation_part: str = ""
    solution_part: str = ""
    approved_standard_text: str | None = None
    compliance_warnings: list[str] = Field(default_factory=list)
    pii_redaction_summary: PiiRedactionSummary = Field(default_factory=PiiRedactionSummary)
    approval_status: Literal["DRAFT", "APPROVED", "REJECTED"] = "DRAFT"
    display_stage: CsQaDisplayStage = "PENDING_APPROVAL"
    frontline_visible: bool = False
    reject_reason: str = ""
    degraded_to_manual: bool = False
    created_by: int = 0
    created_by_name: str = ""
    version: int = 1
    updated_at: str


class CsComplaintExcelImportResponse(DesensitizedBaseModel):
    """Batch response for `POST /api/v1/cs/complaints/import`."""

    imported_cnt: int
    pii_redaction_summary: PiiRedactionSummary
    scripts: list[CsQaScriptItem] = Field(default_factory=list)
    degraded_to_manual: bool = False
    audit_log_id: int | None = None
    operated_at: str


class CsDefectReviewItem(DesensitizedBaseModel):
    """One `QC_DEFECT_REVIEW` dual-loop tracking row (0 RULE-036 cost/settlement fields)."""

    id: int
    entry_code: str
    spu_code: str
    spu_name: str
    review_month: str
    issue_theme_tag: str
    defect_qty: int
    shipped_qty: int = 0
    curr_defect_rate_pct: str
    prev_defect_rate_pct: str | None = None
    delta_pp: str | None = None
    is_high_freq: bool = False
    is_major_defect: bool = False
    is_repeated_prev_month: bool = False
    linked_standard_script_id: int | None = None
    linked_script_code: str | None = None
    linked_script_approved: bool = False
    warehouse_warn_no: str | None = None
    warehouse_sign_status: CsWarehouseSignStatus = "NOT_REQUIRED"
    warehouse_signed_by_name: str | None = None
    warehouse_signed_at: str | None = None
    rework_plan: str = ""
    chk036_ticket_no: str | None = None
    cc_procurement_notified: bool = False
    approval_status: CsDefectApprovalStatus = "DRAFT"
    dual_loop_ready: bool = False
    missing_conditions: list[str] = Field(default_factory=list)
    version: int = 1
    updated_at: str


class CsDefectImportResponse(DesensitizedBaseModel):
    """Result payload for `IMPORT_DEFECT_TABLE` / `POST /api/v1/cs/defects/import`."""

    imported_cnt: int
    high_freq_cnt: int
    chk036_tickets: list[str] = Field(default_factory=list)
    high_freq_defect_spus: list[CsDefectReviewItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class CsDefectReviewSummary(DesensitizedBaseModel):
    """Top KPI stats for Mode B Sub-Tab 3."""

    total_cnt: int = 0
    dual_loop_open_cnt: int = 0
    dual_loop_closed_cnt: int = 0
    unsigned_warn_cnt: int = 0


class CsDefectReviewListResponse(DesensitizedBaseModel):
    """Paginated response for `GET /api/v1/cs/defects/reviews`."""

    total: int
    page: int
    page_size: int
    summary: CsDefectReviewSummary
    records: list[CsDefectReviewItem] = Field(default_factory=list)


class CsMonthlyQualityItem(DesensitizedBaseModel):
    """One row of 《月度次品率改善对比表》 (pure-Decimal MoM rates)."""

    id: int
    entry_code: str
    spu_code: str
    spu_name: str
    issue_theme_tag: str
    review_month: str
    defect_qty: int
    prev_month_defect_rate: str | None = None
    curr_defect_rate: str
    delta_pp: str | None = None
    trend: QualityTrend
    approval_status: CsDefectApprovalStatus
    warehouse_sign_status: CsWarehouseSignStatus
    linked_standard_script_id: int | None = None
    chk036_ticket_no: str | None = None


class CsMonthlyQualitySummary(DesensitizedBaseModel):
    """Aggregate KPI summary for 《月度次品率改善对比表》."""

    spu_cnt: int = 0
    improved_cnt: int = 0
    worsened_cnt: int = 0
    unchanged_cnt: int = 0
    avg_curr_defect_rate_pct: str = "0.00"
    avg_prev_defect_rate_pct: str = "0.00"
    avg_delta_pp: str = "0.00"


class CsMonthlyQualityComparisonResponse(DesensitizedBaseModel):
    """Response for `GET /api/v1/cs/defects/monthly-comparison`."""

    review_month: str
    prev_month: str
    summary: CsMonthlyQualitySummary
    items: list[CsMonthlyQualityItem] = Field(default_factory=list)
    generated_at: str


class CsImageSearchMatchItem(DesensitizedBaseModel):
    """One TOP5 pgvector HNSW visual match candidate (strict CS allowlist: 0 cost/supplier fields)."""

    rank: int = Field(..., ge=1)
    spu_code: str
    spu_name: str
    standard_title: str = ""
    category_name: str = ""
    main_image_url: str | None = None
    matched_slice_type: str = "FULL_GARMENT"
    matched_slice_label: str = "全衣主图"
    similarity_score: str = "0.0000"
    similarity_pct: str = "0.0"
    total_available_stock: int = Field(default=0, ge=0)
    in_stock_qty: int = Field(default=0, ge=0)
    channel_stocks: dict[str, int] = Field(default_factory=dict)
    stock_status: CsStockStatus = "OUT_OF_STOCK"
    sales_status: CsSalesStatus = "ON_SALE"
    master_status: str = "VALIDATED_ACTIVE"
    promotion_paused: bool = False
    default_ship_window: str = "48H"
    is_low_confidence: bool = False


class CsImageSearchResponse(DesensitizedBaseModel):
    """Response for `POST /api/v1/cs/image-search` & `API-032 IMAGE_SEARCH` (REQ-054 / TC-029)."""

    api_id: str = "API-032"
    action: Literal["IMAGE_SEARCH"] = "IMAGE_SEARCH"
    elapsed_ms: int = Field(default=0, ge=0)
    sla_ms: int = 3000
    within_sla: bool = True
    low_confidence_threshold: str = "0.6500"
    low_confidence_warning: bool = False
    manual_guidance_tip: str = ""
    degraded_to_manual: bool = False
    degraded_reason: str = ""
    indexed_spu_count: int = 0
    top_matches: list[CsImageSearchMatchItem] = Field(default_factory=list)
    operated_at: str


class CsImageSearchStatsResponse(DesensitizedBaseModel):
    """Readiness stats for PG16 pgvector HNSW visual search index (`GET /api/v1/cs/image-search/stats`)."""

    indexed_spu_count: int = 0
    indexed_vector_count: int = 0
    embedding_dim: int = 512
    index_type: str = "HNSW_COSINE"
    sla_ms: int = 3000


class CsVisualVectorIndexResponse(DesensitizedBaseModel):
    """Result payload after indexing multi-scale garment slices into pgvector HNSW."""

    spu_code: str
    package_id: int
    embedding_dim: int = 512
    embedding_model: str = "apparel-multiscale-512-v1"
    indexed_slice_count: int = 0
    slice_keys: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class CsAssistantResponse(DesensitizedBaseModel):
    """API-032 POST /api/v1/cs/assistant-and-qc-loop unified response (Mode A + Mode B)."""

    action: CsActionType = "GET_SPU_CARD"
    api_id: str = "API-032"
    cache_hit: bool = False
    query_ms: int = Field(default=0, ge=0)
    matched_by: CsMatchedBy = "EXACT_SPU_CODE"
    focus_channel: CsChannelCode | None = None
    candidate_spus: list[CsSpuSearchCandidate] = Field(default_factory=list)
    spu_param_card: CsSpuParamCard | None = None
    # DEV-031 Image Search & Vector Index payloads
    image_search_result: CsImageSearchResponse | None = None
    top_matches: list[CsImageSearchMatchItem] = Field(default_factory=list)
    vector_index_result: CsVisualVectorIndexResponse | None = None
    # Mode B structured payloads
    qa_item: CsQaScriptItem | None = None
    script_item: CsQaScriptItem | None = None
    pii_redaction_summary: PiiRedactionSummary | None = None
    defect_import_result: CsDefectImportResponse | None = None
    defect_item: CsDefectReviewItem | None = None
    chk036_tickets: list[str] = Field(default_factory=list)
    degraded_to_manual: bool = False
    audit_log_id: int | None = None
    operated_at: str
