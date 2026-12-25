"""Pydantic v2 DTOs for DEV-028: API-028 (SELF_CLUSTER) & API-029 (WORK_PROGRESS / CHK-013)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel
from app.rules.ops_insight_engine import ReviewSentiment, WorkTaskStatus

ReviewChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
ReviewClusterMode = Literal["SELF_CLUSTER", "COMPETITOR_BENCHMARK"]
InsightPublishStatus = Literal["DRAFT", "PUBLISHED"]

ProgressDomain = Literal["WORK_PROGRESS", "KNOWLEDGE_BASE"]
ProgressAction = Literal[
    "SAVE_DRAFT",
    "SUBMIT",
    "PATROL_CHECK",
    "PUBLISH",
    "REUSE",
    "PATROL_SOP_GAP",
]
ProgressPeriodType = Literal["WEEKLY", "MONTHLY", "EVERGREEN"]
ProgressChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU", "ALL_CHANNELS"]
ProgressRecordStatus = Literal["DRAFT", "SUBMITTED", "ABNORMAL_UNEXPLAINED", "PUBLISHED"]
KnowledgeCategoryInput = Literal[
    "SOP_REVIEW",
    "KNOWLEDGE_SOP",
    "WEEKLY_SELLING_POINT",
    "WEEKLY_NEW_SELLING_PT",
    "AI_PROMPT_TEMPLATE",
]
KnowledgeCategoryCode = Literal["SOP_REVIEW", "WEEKLY_SELLING_POINT", "AI_PROMPT_TEMPLATE"]


# =====================================================================
# API-028: 3-Channel Masked Hot-Style Review Clustering (PAGE-012 Tab 1)
# =====================================================================


class BuyerShowUploadInput(BaseModel):
    """Single buyer-show outfit image entry attached to a review."""

    img_url: str = Field(..., min_length=4, max_length=512)
    is_face_privacy_masked: bool = Field(
        default=True,
        description="是否已完成买家面部/头像隐私打码核验",
    )
    caption: str = Field(default="", max_length=300)


class RawReviewInput(BaseModel):
    """Raw review entry ingested by API-028 (all PII is masked immediately prior to storage)."""

    review_id: str | None = Field(default=None, max_length=64)
    channel_code: ReviewChannelCode
    buyer_nick: str = Field(default="匿名买家", max_length=64)
    content: str = Field(..., min_length=1, max_length=2000)
    rating: int = Field(default=5, ge=1, le=5)
    reviewed_at: datetime | None = None
    platform_item_id: str | None = Field(default=None, max_length=64)
    likes_cnt: int = Field(default=0, ge=0)
    buyer_show_urls: list[BuyerShowUploadInput | str] = Field(default_factory=list)


def _default_review_channels() -> list[ReviewChannelCode]:
    return ["DOUYIN", "TMALL", "WECHAT_VIDEO"]


class ReviewClusterRequest(BaseModel):
    """API-028 POST /api/v1/ops/reviews/cluster-and-benchmark request payload."""

    mode: ReviewClusterMode = "SELF_CLUSTER"
    spu_code: str = Field(..., min_length=3, max_length=32)
    period_code: str | None = Field(default=None, max_length=20)
    channel_codes: list[ReviewChannelCode] = Field(default_factory=_default_review_channels)
    reviews_payload: list[RawReviewInput] = Field(default_factory=list)
    # DEV-032 COMPETITOR_BENCHMARK fields (REQ-033 / CHK-005)
    competitor_brand: str | None = Field(default=None, max_length=64)
    self_reviews_payload: list[RawReviewInput] = Field(default_factory=list)
    competitor_reviews_payload: list[RawReviewInput] = Field(default_factory=list)
    publish_now: bool = False
    version: int | None = Field(default=None, ge=1)


class ReviewBenchmarkDiffItem(DesensitizedBaseModel):
    """Per-dimension self vs competitor negative-rate comparison row (`REQ-033` / `CHK-005`)."""

    theme_code: str
    theme_label: str
    self_neg_cnt: int = 0
    self_neg_rate_pct: str = "0.00"
    comp_neg_cnt: int = 0
    comp_neg_rate_pct: str = "0.00"
    diff_pp: str = "0.00"
    ratio_vs_competitor: str = "0.00"
    self_pos_rate_pct: str = "0.00"
    comp_pos_rate_pct: str = "0.00"
    is_self_only_pain_point: bool = False
    is_differentiated_advantage: bool = False
    self_evidence_quotes: list[str] = Field(default_factory=list)
    competitor_evidence_quotes: list[str] = Field(default_factory=list)


class ReviewThemeClusterItem(DesensitizedBaseModel):
    """One sentiment-clustered apparel review theme."""

    theme_code: str
    theme_label: str
    total_mentions: int
    positive_mentions: int
    negative_mentions: int
    positive_rate_pct: str
    negative_rate_pct: str
    sample_quotes: list[str] = Field(default_factory=list)


class SellingPointDemandItem(DesensitizedBaseModel):
    """One item in 《卖点-买家需求清单》 with channel provenance & masked sample quotes."""

    tag: str
    theme_label: str
    mention_cnt: int
    channel_sources: list[str] = Field(default_factory=list)
    sample_quotes: list[str] = Field(default_factory=list)


class MaskedBuyerShowItem(DesensitizedBaseModel):
    """PII-masked buyer-show outfit gallery photo entry."""

    img_url: str
    channel_code: ReviewChannelCode
    buyer_nick_masked: str
    caption_masked: str = ""
    likes_cnt: int = 0
    is_face_privacy_masked: bool = True
    privacy_mask_note: str = "买家头像及面部已核验脱敏打码"


class MaskedReviewSampleItem(DesensitizedBaseModel):
    """PII-masked buyer review sample for transparent evidence drilldown."""

    review_id: str
    channel_code: ReviewChannelCode
    rating: int
    sentiment: ReviewSentiment
    theme_tags: list[str] = Field(default_factory=list)
    buyer_nick_masked: str
    content_masked: str
    pii_redacted_types: list[str] = Field(default_factory=list)
    reviewed_at: str


class PiiRedactionSummary(DesensitizedBaseModel):
    """Count of masked sensitive buyer PII items applied prior to persistence."""

    masked_phone_cnt: int = 0
    masked_id_cnt: int = 0
    masked_address_cnt: int = 0
    masked_wechat_cnt: int = 0
    masked_nick_cnt: int = 0


class ReviewClusterResponse(DesensitizedBaseModel):
    """API-028 response DTO & GET /api/v1/ops/reviews/insights item (RULE-036 compliant)."""

    api_id: str = "API-028"
    mode: ReviewClusterMode = "SELF_CLUSTER"
    insight_id: int
    insight_type: str = "SELF_REVIEW_LOOK"
    spu_code: str
    spu_name: str
    period_code: str
    channels_covered: list[str] = Field(default_factory=list)
    publish_status: InsightPublishStatus = "DRAFT"
    version: int = 1
    total_reviews_cnt: int = 0
    positive_cnt: int = 0
    neutral_cnt: int = 0
    negative_cnt: int = 0
    positive_rate_pct: str = "0.00"
    negative_rate_pct: str = "0.00"
    theme_clusters: list[ReviewThemeClusterItem] = Field(default_factory=list)
    selling_points: list[SellingPointDemandItem] = Field(default_factory=list)
    buyer_pain_points: list[SellingPointDemandItem] = Field(default_factory=list)
    masked_look_imgs: list[MaskedBuyerShowItem] = Field(default_factory=list)
    masked_review_samples: list[MaskedReviewSampleItem] = Field(default_factory=list)
    pii_redaction_summary: PiiRedactionSummary = Field(default_factory=PiiRedactionSummary)
    ai_action_advice: str = ""
    degraded_to_manual: bool = False
    # DEV-032 COMPETITOR_BENCHMARK fields (REQ-033 / CHK-005)
    competitor_brand: str | None = None
    competitor_shop_name: str | None = None
    competitor_reviews_cnt: int = 0
    sample_size_insufficient: bool = False
    min_sample_size: int = 20
    benchmark_diffs: list[ReviewBenchmarkDiffItem] = Field(default_factory=list)
    self_only_pain_points: list[ReviewBenchmarkDiffItem] = Field(default_factory=list)
    differentiated_advantages: list[ReviewBenchmarkDiffItem] = Field(default_factory=list)
    chk005_ticket_no: str | None = None
    audit_log_id: int | None = None
    operated_at: str


# =====================================================================
# API-029: Weekly/Monthly Channel Work Progress & CHK-013 (PAGE-012 Tab 2)
# =====================================================================


class WorkProgressTaskInput(BaseModel):
    """One plan item inside a weekly or monthly channel work progress report."""

    task_id: str | None = Field(default=None, max_length=32)
    task_title: str = Field(..., min_length=1, max_length=200)
    completion_status: WorkTaskStatus = "IN_PROGRESS"
    result_summary: str = Field(default="", max_length=500)
    delivery_link: str | None = Field(default=None, max_length=512)
    unfinished_reason: str = Field(default="", max_length=500)
    expected_finish_date: str | None = Field(default=None, max_length=32)
    upstream_ticket_no: str | None = Field(default=None, max_length=40)
    next_action_plan: str = Field(default="", max_length=500)


class TeamProgressAndKnowledgeRequest(BaseModel):
    """API-029 POST /api/v1/ops/team-progress-and-knowledge request payload."""

    domain: ProgressDomain = "WORK_PROGRESS"
    action: ProgressAction = "SUBMIT"
    record_id: int | None = Field(default=None, ge=1)
    period_type: ProgressPeriodType = "WEEKLY"
    period_code: str | None = Field(default=None, max_length=20)
    channel_code: ProgressChannelCode = "TMALL"
    title: str | None = Field(default=None, max_length=256)
    tasks: list[WorkProgressTaskInput] = Field(default_factory=list)
    content_markdown: str | None = Field(default=None, max_length=10000)
    strict_validate_reason: bool = Field(
        default=False,
        description="为 True 时未完成原因不足最小字数直接返回 422/42219；默认落库 ABNORMAL_UNEXPLAINED 并触发 CHK-013",
    )
    # DEV-032 KNOWLEDGE_BASE fields (REQ-044 / CHK-014)
    knowledge_category: KnowledgeCategoryInput | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    linked_rule_codes: list[str] = Field(default_factory=list, max_length=20)
    applicable_channels: list[ProgressChannelCode] = Field(default_factory=list)
    spu_code: str | None = Field(default=None, max_length=32)
    window_days: int | None = Field(default=None, ge=1, le=365)
    min_repeat_cnt: int | None = Field(default=None, ge=1, le=100)
    version: int | None = Field(default=None, ge=1)


class KnowledgeEntryItem(DesensitizedBaseModel):
    """Single Ops Knowledge Base entry (`SOP_REVIEW` / `WEEKLY_SELLING_POINT` / `AI_PROMPT_TEMPLATE`)."""

    record_id: int
    record_code: str
    knowledge_category: KnowledgeCategoryCode
    record_category: str
    period_type: ProgressPeriodType = "EVERGREEN"
    period_code: str = ""
    title: str
    content_markdown: str = ""
    tags: list[str] = Field(default_factory=list)
    linked_rule_codes: list[str] = Field(default_factory=list)
    applicable_channels: list[str] = Field(default_factory=list)
    spu_code: str | None = None
    owner_user_id: int = 0
    owner_name: str = ""
    reuse_count: int = 0
    status: ProgressRecordStatus = "PUBLISHED"
    version: int = 1
    updated_at: str


class KnowledgeBaseSummary(DesensitizedBaseModel):
    """Category KPI counts for PAGE-012 Tab 3B."""

    total_cnt: int = 0
    sop_review_cnt: int = 0
    weekly_selling_point_cnt: int = 0
    ai_prompt_cnt: int = 0
    total_reuse_cnt: int = 0


class KnowledgeBaseListResponse(DesensitizedBaseModel):
    """Paginated response for `GET /api/v1/ops/knowledge-base`."""

    total: int
    page: int
    page_size: int
    summary: KnowledgeBaseSummary
    records: list[KnowledgeEntryItem] = Field(default_factory=list)


class SopGapItem(DesensitizedBaseModel):
    """One recurring alert rule lacking a published SOP over rolling window (`CHK-014`)."""

    rule_code: str
    rule_desc: str = ""
    dept_name: str = ""
    severity_level: str = "LOW"
    repeat_cnt: int = 0
    window_days: int = 30
    covered_by_sop: bool = False
    chk014_ticket_no: str | None = None
    sample_ticket_nos: list[str] = Field(default_factory=list)


class KnowledgeSopPatrolRequest(BaseModel):
    """Optional override params for `POST /api/v1/ops/knowledge-base/patrol-sop-gap`."""

    window_days: int | None = Field(default=None, ge=1, le=365)
    min_repeat_cnt: int | None = Field(default=None, ge=1, le=100)


class WorkProgressTaskOutput(DesensitizedBaseModel):
    """Evaluated work-progress task item with real non-whitespace char count & validity flag."""

    task_id: str
    task_title: str
    completion_status: WorkTaskStatus
    result_summary: str = ""
    delivery_link: str | None = None
    unfinished_reason: str = ""
    unfinished_reason_char_cnt: int = 0
    is_reason_valid: bool = True
    expected_finish_date: str | None = None
    upstream_ticket_no: str | None = None
    next_action_plan: str = ""


class WorkProgressRecordItem(DesensitizedBaseModel):
    """Single work progress report row returned by GET /api/v1/ops/team-progress & PATROL_CHECK."""

    record_id: int
    record_code: str
    period_type: ProgressPeriodType
    period_code: str
    channel_code: ProgressChannelCode
    title: str
    owner_user_id: int
    owner_name: str
    status: ProgressRecordStatus
    version: int
    total_tasks_cnt: int
    completed_tasks_cnt: int
    unfinished_tasks_cnt: int
    completion_rate: str
    unexplained_unfinished_cnt: int
    chk013_ticket_no: str | None = None
    tasks: list[WorkProgressTaskOutput] = Field(default_factory=list)
    content_markdown: str = ""
    updated_at: str


class WorkProgressSummaryStats(DesensitizedBaseModel):
    """Top KPI stats for PAGE-012 Tab 2."""

    total_reports: int = 0
    submitted_cnt: int = 0
    abnormal_unexplained_cnt: int = 0
    draft_cnt: int = 0
    avg_completion_rate: str = "0.00"


class WorkProgressListResponse(DesensitizedBaseModel):
    """Paginated response for GET /api/v1/ops/team-progress."""

    total: int
    page: int
    page_size: int
    min_reason_len: int = 10
    summary: WorkProgressSummaryStats
    records: list[WorkProgressRecordItem] = Field(default_factory=list)


class TeamProgressAndKnowledgeResponse(DesensitizedBaseModel):
    """API-029 response data (WORK_PROGRESS now; KNOWLEDGE_BASE extensible for DEV-032)."""

    api_id: str = "API-029"
    domain: ProgressDomain = "WORK_PROGRESS"
    action: ProgressAction
    record_id: int | None = None
    record_code: str = ""
    period_type: ProgressPeriodType = "WEEKLY"
    period_code: str = ""
    channel_code: ProgressChannelCode = "TMALL"
    title: str = ""
    owner_user_id: int = 0
    owner_name: str = ""
    status: ProgressRecordStatus = "DRAFT"
    version: int = 1
    min_reason_len: int = 10
    total_tasks_cnt: int = 0
    completed_tasks_cnt: int = 0
    unfinished_tasks_cnt: int = 0
    completion_rate: str = "0.00"
    unexplained_unfinished_cnt: int = 0
    tasks: list[WorkProgressTaskOutput] = Field(default_factory=list)
    content_markdown: str = ""
    generated_tickets: list[str] = Field(default_factory=list)
    patrolled_records: list[WorkProgressRecordItem] = Field(default_factory=list)
    knowledge_item: KnowledgeEntryItem | None = None
    knowledge_items: list[KnowledgeEntryItem] = Field(default_factory=list)
    sop_gaps: list[SopGapItem] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str
