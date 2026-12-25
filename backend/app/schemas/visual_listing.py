"""Pydantic v2 DTOs for DEV-014: API-017 visual packages & API-020/021/022 4-channel listings."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

ListingChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
PackageCompleteStatus = Literal["INCOMPLETE", "COMPLETE"]
PrecheckItemStatus = Literal["PENDING", "PASS", "INTERCEPTED"]
ListingLifecycleStatus = Literal[
    "DRAFT",
    "AI_CHECKING",
    "INTERCEPTED",
    "READY_TO_PUBLISH",
    "PUBLISHED",
    "OFFLINE_RECTIFYING",
]
VisualCheckKey = Literal[
    "color_hue_consistency",
    "image_ocr_forbidden_words",
    "sku_color_image_match",
    "dimension_and_margin_compliance",
]
PublishMode = Literal["PUBLISH_READY", "PATROL_BYPASS"]


# =====================================================================
# API-017: Five-Slot Visual Asset Package DTOs (PAGE-008)
# =====================================================================


class VisualAssetMeta(BaseModel):
    """Structured image descriptor stored in vis_asset_package JSONB slots."""

    url: str = Field(..., min_length=1, max_length=512)
    width: int | None = Field(default=None, ge=1, le=20_000)
    height: int | None = Field(default=None, ge=1, le=20_000)
    size_kb: int | None = Field(default=None, ge=1, le=102_400)
    is_size_chart: bool = False
    detected_color: str | None = Field(default=None, max_length=64)
    dominant_hue: int | None = Field(default=None, ge=0, le=359)
    ocr_text: str | None = Field(default=None, max_length=4000)
    bg_white_ok: bool | None = None


class VisualPackageItemInput(BaseModel):
    """Per-SPU five-slot media submission for API-017."""

    spu_code: str = Field(..., min_length=6, max_length=32)
    main_1x1_assets: list[VisualAssetMeta | str] = Field(default_factory=list)
    main_3x4_assets: list[VisualAssetMeta | str] = Field(default_factory=list)
    white_bg_assets: dict[str, VisualAssetMeta | str] = Field(default_factory=dict)
    skc_color_imgs: dict[str, VisualAssetMeta | str] = Field(default_factory=dict)
    detail_slices: list[VisualAssetMeta | str] = Field(default_factory=list)
    create_new_version: bool = False
    version: int | None = Field(default=None, ge=1)


class VisualPackageCollectRequest(BaseModel):
    """API-017 POST /api/v1/visual/packages/collect request payload."""

    batch_no: str | None = Field(default=None, max_length=64)
    spu_codes: list[str] = Field(default_factory=list)
    storage_prefix: str | None = Field(
        default=None,
        max_length=256,
        description="可选：MinIO biz-assets 目录前缀，按货号自动扫描归集五槽位素材",
    )
    items: list[VisualPackageItemInput] = Field(default_factory=list)


class VisualPackageCollectResult(DesensitizedBaseModel):
    """Five-slot completeness evaluation outcome for one SPU."""

    spu_code: str
    spu_name: str
    package_id: int
    package_version: int
    package_complete_status: PackageCompleteStatus
    is_complete: bool
    main_1x1_ok: bool
    main_3x4_ok: bool
    white_bg_ok: bool
    skc_colors_ok: bool
    detail_slices_ok: bool
    has_size_chart_slice: bool
    missing_skc_colors: list[str] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    slot_issues: list[str] = Field(default_factory=list)
    detail_slices_cnt: int = 0
    version: int


class VisualPackageCollectResponse(DesensitizedBaseModel):
    """API-017 response data."""

    api_id: str = "API-017"
    batch_no: str | None = None
    total_count: int = 0
    complete_count: int = 0
    incomplete_count: int = 0
    results: list[VisualPackageCollectResult] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class VisualPackageSummary(DesensitizedBaseModel):
    """Paginated visual package row for PAGE-008."""

    package_id: int
    spu_id: int
    spu_code: str
    spu_name: str
    master_status: str
    package_version: int
    is_current: bool
    package_complete_status: PackageCompleteStatus
    is_complete: bool
    main_1x1_ok: bool
    main_3x4_ok: bool
    white_bg_ok: bool
    skc_colors_ok: bool
    detail_slices_ok: bool
    has_size_chart_slice: bool
    missing_skc_colors: list[str] = Field(default_factory=list)
    missing_slots: list[str] = Field(default_factory=list)
    slot_issues: list[str] = Field(default_factory=list)
    main_1x1_cnt: int = 0
    main_3x4_cnt: int = 0
    white_bg_cnt: int = 0
    skc_color_cnt: int = 0
    required_skc_cnt: int = 0
    detail_slices_cnt: int = 0
    raw_sha256_hash: str | None = None
    raw_archive_cnt: int = 0
    measured_delta_e: str | None = None
    texture_ssim_score: str | None = None
    max_delta_e: str = "2.50"
    min_texture_ssim: str = "0.9800"
    color_audit_status: str
    white_bg_route_mode: str
    craft_complexity_tag: str = "REGULAR"
    routing_reason: str = ""
    ssim_circuit_broken: bool = False
    bg_pure_white_ok: bool = False
    bg_corner_rgb: list[int] | None = None
    aligned_master_preview_path: str | None = None
    version: int
    updated_at: str


class VisualPackageDetail(VisualPackageSummary):
    """Full visual package detail including five-slot JSONB payloads."""

    raw_archive_urls_json: list[Any] = Field(default_factory=list)
    lighting_benchmark_json: dict[str, Any] = Field(default_factory=dict)
    main_1x1_urls_json: list[Any] = Field(default_factory=list)
    main_3x4_urls_json: list[Any] = Field(default_factory=list)
    white_bg_urls_json: dict[str, Any] = Field(default_factory=dict)
    skc_color_imgs_json: dict[str, Any] = Field(default_factory=dict)
    detail_slices_json: list[Any] = Field(default_factory=list)
    required_skc_map: dict[str, str] = Field(default_factory=dict)


# =====================================================================
# DEV-026 & DEV-030: API-018 Raw WORM Vault + Locked-Texture White-BG Pipeline & API-019 Audit
# =====================================================================

CraftComplexityTag = Literal[
    "REGULAR",
    "HOLLOW_LACE",
    "SHEER",
    "SHEER_MESH",
    "SEQUIN",
    "SEQUIN_REFLECT",
    "FUR",
    "FUR_COMPLEX",
]
WhiteBgPipelineAction = Literal["ARCHIVE_RAW", "RUN_WHITE_BG"]
WhiteBgPipelineStatus = Literal[
    "ARCHIVED",
    "COMPLETED",
    "ROUTED_MANUAL",
    "QUEUED_ASYNC",
    "DEGRADED_MANUAL",
]
VisualAuditMode = Literal["SET_BENCHMARK", "AUDIT_IMAGE"]
VisualAuditDecision = Literal[
    "AUTO_EVALUATE",
    "PASS",
    "REJECT_RED_ALERT",
    "FORCE_PASS_VIOLATION",
]


class RawArchiveFileInput(BaseModel):
    """Single base64-encoded raw studio photo submitted via JSON API-018 ARCHIVE_RAW."""

    filename: str = Field(..., min_length=1, max_length=128)
    content_base64: str = Field(..., min_length=8)
    content_type: str = Field(default="image/png", max_length=64)


class WhiteBgCropItem(DesensitizedBaseModel):
    """Single generated multi-platform pure-white-bg PNG crop descriptor."""

    crop_key: str
    label: str
    platform_hint: str
    width: int
    height: int
    url: str
    preview_path: str
    bg_corner_rgb: list[int] = Field(default_factory=lambda: [255, 255, 255])
    bg_pure_white_ok: bool = True
    size_bytes: int = 0


class WhiteBgPipelineRequest(BaseModel):
    """API-018 POST /api/v1/visual/white-bg/pipeline request payload."""

    action: WhiteBgPipelineAction = "ARCHIVE_RAW"
    spu_code: str = Field(..., min_length=6, max_length=32)
    raw_files: list[RawArchiveFileInput] = Field(default_factory=list, max_length=10)
    craft_tags: list[CraftComplexityTag] = Field(default_factory=list)
    candidate_white_bg_base64: str | None = None
    exposure_ev: Decimal | None = Field(default=None, ge=Decimal("-1.50"), le=Decimal("1.50"))
    crop_keys: list[str] | None = Field(default=None, max_length=8)
    async_mode: bool = False
    version: int | None = Field(default=None, ge=1)


class WhiteBgPipelineResponse(DesensitizedBaseModel):
    """API-018 response data (zero cost fields)."""

    api_id: str = "API-018"
    action: WhiteBgPipelineAction
    pipeline_status: WhiteBgPipelineStatus = "ARCHIVED"
    package_id: int
    spu_code: str
    raw_version: int
    raw_sha256: str | None = None
    raw_vault_url: str | None = None
    raw_archive_urls_json: list[dict[str, Any]] = Field(default_factory=list)
    craft_complexity_tag: str = "REGULAR"
    route_mode: Literal["AI_BATCH", "MANUAL_QUEUE", "PENDING"] = "PENDING"
    white_bg_route_mode: Literal["PENDING", "AI_BATCH", "MANUAL_DESIGNER"] = "PENDING"
    routing_reason: str = ""
    output_white_bg_urls: dict[str, Any] = Field(default_factory=dict)
    aligned_master_preview_path: str | None = None
    generated_crops: list[WhiteBgCropItem] = Field(default_factory=list)
    bg_corner_rgb: list[int] | None = None
    bg_pure_white_ok: bool = False
    color_delta_e: str | None = None
    texture_ssim: str | None = None
    max_delta_e: str = "2.50"
    min_texture_ssim: str = "0.9800"
    delta_e_exceeded: bool = False
    ssim_circuit_broken: bool = False
    degraded_to_manual: bool = False
    manual_checklist: list[str] = Field(default_factory=list)
    async_task_id: str | None = None
    version: int
    audit_log_id: int | None = None
    operated_at: str


class WhiteBgBatchRunRequest(BaseModel):
    """API-018 batch white-bg execution request payload."""

    spu_codes: list[str] = Field(..., min_length=1, max_length=50)
    craft_tag_overrides: dict[str, list[CraftComplexityTag]] = Field(default_factory=dict)
    exposure_ev: Decimal | None = Field(default=None, ge=Decimal("-1.50"), le=Decimal("1.50"))
    crop_keys: list[str] | None = Field(default=None, max_length=8)
    async_mode: bool = False


class WhiteBgBatchItemResult(DesensitizedBaseModel):
    """Per-SPU outcome row in batch RUN_WHITE_BG execution."""

    spu_code: str
    ok: bool
    error_code: int | None = None
    error_msg: str | None = None
    pipeline_status: WhiteBgPipelineStatus | None = None
    route_mode: Literal["AI_BATCH", "MANUAL_QUEUE", "PENDING"] | None = None
    white_bg_route_mode: Literal["PENDING", "AI_BATCH", "MANUAL_DESIGNER"] | None = None
    craft_complexity_tag: str | None = None
    routing_reason: str = ""
    color_delta_e: str | None = None
    texture_ssim: str | None = None
    ssim_circuit_broken: bool = False
    bg_pure_white_ok: bool = False
    generated_crop_count: int = 0
    async_task_id: str | None = None
    version: int | None = None


class WhiteBgBatchRunResponse(DesensitizedBaseModel):
    """Batch RUN_WHITE_BG summary response."""

    api_id: str = "API-018"
    total_count: int = 0
    ai_completed_count: int = 0
    routed_manual_count: int = 0
    degraded_manual_count: int = 0
    queued_async_count: int = 0
    blocked_count: int = 0
    results: list[WhiteBgBatchItemResult] = Field(default_factory=list)
    operated_at: str


class ManualDesignerQueueItem(DesensitizedBaseModel):
    """Row DTO for GET /api/v1/visual/white-bg/manual-queue."""

    package_id: int
    spu_id: int
    spu_code: str
    spu_name: str
    craft_complexity_tag: str
    white_bg_route_mode: str
    routing_reason: str
    ssim_circuit_broken: bool = False
    degraded_to_manual: bool = False
    measured_delta_e: str | None = None
    texture_ssim_score: str | None = None
    max_delta_e: str = "2.50"
    min_texture_ssim: str = "0.9800"
    raw_sha256_hash: str | None = None
    raw_preview_path: str | None = None
    color_audit_status: str
    version: int
    updated_at: str


class ManualDesignerQueueResponse(DesensitizedBaseModel):
    """Paginated manual designer精修 queue & 80/20 routing metrics for PAGE-008."""

    total: int
    page: int
    page_size: int
    regular_craft_count: int = 0
    non_regular_craft_count: int = 0
    ai_batch_count: int = 0
    manual_designer_count: int = 0
    ssim_circuit_broken_count: int = 0
    records: list[ManualDesignerQueueItem] = Field(default_factory=list)


class VisualColorAuditRequest(BaseModel):
    """API-019 POST /api/v1/visual/white-bg/audit-and-benchmark request payload."""

    mode: VisualAuditMode = "AUDIT_IMAGE"
    package_id: int | None = Field(default=None, ge=1)
    spu_code: str | None = Field(default=None, min_length=6, max_length=32)
    # Lighting benchmark fields (SET_BENCHMARK)
    max_delta_e: Decimal | None = Field(default=None, gt=Decimal("0"), le=Decimal("20.00"))
    min_texture_ssim: Decimal | None = Field(default=None, ge=Decimal("0.5000"), le=Decimal("1.0000"))
    color_temp_k: int | None = Field(default=None, ge=2500, le=9000)
    exposure_ev: Decimal | None = Field(default=None, ge=Decimal("-3.00"), le=Decimal("3.00"))
    color_family: str | None = Field(default=None, max_length=32)
    # Pixel measurement / audit fields (AUDIT_IMAGE)
    raw_image_base64: str | None = None
    white_bg_image_base64: str | None = None
    measured_delta_e: Decimal | None = Field(default=None, ge=Decimal("0"))
    texture_ssim_score: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1"))
    audit_decision: VisualAuditDecision = "AUTO_EVALUATE"
    audit_comment: str = Field(default="", max_length=500)
    version: int | None = Field(default=None, ge=1)


class VisualColorAuditResponse(DesensitizedBaseModel):
    """API-019 response data (zero cost fields)."""

    api_id: str = "API-019"
    mode: VisualAuditMode
    package_id: int
    spu_code: str
    color_audit_status: Literal["UNAUDITED", "APPROVED", "REJECTED_RED_ALERT"]
    lighting_benchmark_json: dict[str, Any] = Field(default_factory=dict)
    max_delta_e: str = "2.50"
    min_texture_ssim: str = "0.9800"
    delta_e_measured: str | None = None
    texture_ssim_score: str | None = None
    delta_e_exceeded: bool = False
    ssim_below_min: bool = False
    fast_pass_locked: bool = False
    degraded_to_manual: bool = False
    manual_checklist: list[str] = Field(default_factory=list)
    alert_ticket_no: str | None = None
    version: int
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-020 / API-021 / API-022: 4-Channel Listing Pipeline DTOs (PAGE-009)
# =====================================================================


def _default_target_channels() -> list[ListingChannelCode]:
    return ["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]


class ListingDraftGenerateRequest(BaseModel):
    """API-020 POST /api/v1/listings/drafts/batch-generate request payload."""

    spu_codes: list[str] = Field(..., min_length=1, max_length=100)
    target_channels: list[ListingChannelCode] = Field(
        default_factory=_default_target_channels,
        min_length=1,
    )
    shop_code: str = Field(default="MAIN_FLAGSHIP", min_length=1, max_length=32)
    channel_overrides: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="可选：按渠道覆写发货模板ID/类目属性/标题等草稿字段",
    )
    strict_all_valid: bool = False


class CreatedDraftItem(DesensitizedBaseModel):
    """Single generated/refreshed 4-channel listing draft."""

    listing_id: int
    spu_code: str
    channel_code: ListingChannelCode
    shop_code: str
    channel_title: str
    draft_status: ListingLifecycleStatus
    asset_package_id: int
    version: int


class SkippedSpuItem(DesensitizedBaseModel):
    """SPU skipped during API-020 draft generation due to unmet preconditions."""

    spu_code: str
    reason: str


class ListingDraftGenerateResponse(DesensitizedBaseModel):
    """API-020 response data."""

    api_id: str = "API-020"
    created_drafts: list[CreatedDraftItem] = Field(default_factory=list)
    skipped_spus: list[SkippedSpuItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class ListingPatchRequest(BaseModel):
    """PATCH /api/v1/listings/{listing_id} request payload with optimistic locking."""

    version: int = Field(..., ge=1)
    channel_title: str | None = Field(default=None, min_length=1, max_length=256)
    pit_mapping_payload_json: dict[str, Any] | None = None


class VisualOverrideItem(BaseModel):
    """Visual Dept Head / GM logged false-positive exemption for a visual QA item (REQ-024 Branch A)."""

    listing_id: int = Field(..., ge=1)
    check_key: VisualCheckKey = "image_ocr_forbidden_words"
    override_reason: str = Field(..., min_length=4, max_length=512)


class ListingPrecheckRequest(BaseModel):
    """API-021 POST /api/v1/listings/precheck request payload."""

    listing_ids: list[int] = Field(..., min_length=1, max_length=100)
    strict_ai_required: bool = Field(
        default=False,
        description="为 true 时，AI 10s 超时直接返回 HTTP 503/50301；默认 false 降级为人工4项核对清单",
    )
    manual_overrides: list[VisualOverrideItem] = Field(
        default_factory=list,
        description="可选：视觉主管/总经理对 OCR 误报留痕复核豁免项",
    )


class AttrCheckItemResult(DesensitizedBaseModel):
    """Single attribute result in the 12-item full-listing check (REQ-035 / CHK-003)."""

    key: str
    label: str
    passed: bool
    status: Literal["PASS", "FAIL", "EXEMPT_DOMESTIC"]
    detail: str


class VisualCheckItemResult(DesensitizedBaseModel):
    """Single visual QA item result in the 4-item precheck (REQ-024 / CHK-025)."""

    key: VisualCheckKey
    label: str
    passed: bool
    status: Literal["PASS", "FAIL", "PENDING_MANUAL", "EXEMPTED"]
    detail: str
    annotations: list[dict[str, Any]] = Field(default_factory=list)


class ListingPrecheckItemResult(DesensitizedBaseModel):
    """Dual precheck (12-attr + 4-visual) result for one channel listing draft."""

    listing_id: int
    spu_code: str
    channel_code: ListingChannelCode
    attr_12_passed: bool
    attr_items: list[AttrCheckItemResult] = Field(default_factory=list)
    failed_attrs: list[str] = Field(default_factory=list)
    visual_4_passed: bool
    visual_items: list[VisualCheckItemResult] = Field(default_factory=list)
    failed_visual_items: list[str] = Field(default_factory=list)
    overall_status: ListingLifecycleStatus
    observation_only: bool = False
    degraded_to_manual: bool = False
    fallback_error_code: int | None = None
    degraded_reason: str | None = None
    manual_checklist: list[str] = Field(default_factory=list)
    ticket_nos: list[str] = Field(default_factory=list)
    version: int


class ListingPrecheckResponse(DesensitizedBaseModel):
    """API-021 response data."""

    api_id: str = "API-021"
    observation_only: bool = False
    ready_count: int = 0
    intercepted_count: int = 0
    degraded_count: int = 0
    results: list[ListingPrecheckItemResult] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str


class OnlineListingSnapshotInput(BaseModel):
    """Live store link snapshot submitted to API-022 PATROL_BYPASS mode (TC-020 Step 3 / CHK-027)."""

    spu_code: str = Field(..., min_length=6, max_length=32)
    channel_code: ListingChannelCode
    shop_code: str = Field(default="MAIN_FLAGSHIP", min_length=1, max_length=32)
    platform_item_id: str = Field(..., min_length=1, max_length=64)
    platform_item_url: str | None = Field(default=None, max_length=512)


class ListingBatchPublishRequest(BaseModel):
    """API-022 POST /api/v1/listings/batch-publish request payload."""

    mode: PublishMode = "PUBLISH_READY"
    listing_ids: list[int] = Field(default_factory=list)
    strict_fail_on_intercepted: bool = False
    online_listings: list[OnlineListingSnapshotInput] = Field(default_factory=list)


class PublishedListingItem(DesensitizedBaseModel):
    """Single successfully published / pit-mapped listing row (《上架完成清单》)."""

    listing_id: int
    spu_code: str
    channel_code: ListingChannelCode
    shop_code: str
    platform_item_id: str
    platform_item_url: str
    pit_mapping_ok: bool = True
    version: int


class InterceptedListingItem(DesensitizedBaseModel):
    """Single blocked listing row routed to 《异常拦截清单》 (NEVER exported)."""

    listing_id: int
    spu_code: str
    channel_code: ListingChannelCode
    listing_status: str
    block_reasons: list[str] = Field(default_factory=list)


class BypassPatrolFinding(DesensitizedBaseModel):
    """Single unverified online link caught by PATROL_BYPASS (CHK-027)."""

    spu_code: str
    channel_code: ListingChannelCode
    shop_code: str
    platform_item_id: str
    reason: str
    ticket_no: str


class ListingBatchPublishResponse(DesensitizedBaseModel):
    """API-022 response data."""

    api_id: str = "API-022"
    mode: PublishMode
    adapter_mode: str = "EXCEL_FALLBACK"
    published_list: list[PublishedListingItem] = Field(default_factory=list)
    intercepted_list: list[InterceptedListingItem] = Field(default_factory=list)
    bypass_findings: list[BypassPatrolFinding] = Field(default_factory=list)
    bypass_alert_tickets: list[str] = Field(default_factory=list)
    export_package_name: str | None = None
    export_file_url: str | None = None
    degraded_to_excel: bool = False
    fallback_error_code: int | None = None
    audit_log_id: int | None = None
    operated_at: str


class ListingTabCounts(DesensitizedBaseModel):
    """PAGE-009 status tab badges."""

    all: int = 0
    pending_check: int = 0
    intercepted: int = 0
    ready_to_publish: int = 0
    published: int = 0


class ListingSummaryItem(DesensitizedBaseModel):
    """Row DTO for GET /api/v1/listings."""

    id: int
    spu_id: int
    spu_code: str
    spu_name: str
    asset_package_id: int
    channel_code: ListingChannelCode
    shop_code: str
    channel_title: str
    attr_check_status: PrecheckItemStatus
    visual_precheck_status: PrecheckItemStatus
    listing_status: ListingLifecycleStatus
    platform_item_id: str | None = None
    platform_item_url: str | None = None
    need_recheck: bool = False
    failed_attr_count: int = 0
    failed_visual_count: int = 0
    ticket_nos: list[str] = Field(default_factory=list)
    version: int
    created_at: str
    updated_at: str


class ListingDetailItem(ListingSummaryItem):
    """Full channel listing detail including pit payload, 12-attr grid & 4-visual QA report."""

    pit_mapping_payload_json: dict[str, Any] = Field(default_factory=dict)
    attr_12_check_json: dict[str, Any] = Field(default_factory=dict)
    visual_4_precheck_json: dict[str, Any] = Field(default_factory=dict)
    online_patrol_snapshot_json: dict[str, Any] = Field(default_factory=dict)


class ListingListResponse(DesensitizedBaseModel):
    """Paginated listing pipeline response with PAGE-009 tab counts."""

    total: int
    page: int
    page_size: int
    tab_counts: ListingTabCounts = Field(default_factory=ListingTabCounts)
    records: list[ListingSummaryItem] = Field(default_factory=list)
