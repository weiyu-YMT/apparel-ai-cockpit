"""Pydantic v2 DTOs for API-012 live schedule admission audit & supplier capacity sync (DEV-013)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

LiveChannelCode = Literal["DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"]
LiveScheduleAction = Literal["SUBMIT_CHECK", "HEAD_AUDIT", "DEADLINE_PATROL"]
LiveAuditStatus = Literal["FILLING", "RETURNED_FIX", "APPROVED_FOR_LIVE"]


class LiveScheduleItemInput(BaseModel):
    """Single SPU entry submitted in API-012 `items[]`."""

    spu_code: str = Field(..., min_length=6, max_length=32, description="标准货号")
    live_planned_price: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        description="直播间申报机制价(元)，须在价格台账核准范围内",
    )
    planned_stock_qty: int | None = Field(
        default=None,
        ge=0,
        le=500_000,
        description="计划上播库存数(件)，须<=当前可售库存池",
    )
    handcard_selling_points: str | None = Field(
        default=None,
        max_length=4000,
        description="主播手卡核心卖点与成分口径",
    )
    supplier_weekly_capacity: int | None = Field(
        default=None,
        ge=0,
        le=500_000,
        description="供应商提供周产能(件/周)，将同步回写供应商档案(REQ-048)",
    )
    version: int | None = Field(
        default=None,
        ge=1,
        description="编辑已有排期行时的乐观锁版本号(40901)",
    )


class LiveScheduleSubmitAuditRequest(BaseModel):
    """API-012 POST /api/v1/live-schedules/submit-and-audit request payload."""

    action: LiveScheduleAction = "SUBMIT_CHECK"
    schedule_code: str | None = Field(
        default=None,
        min_length=4,
        max_length=32,
        description="直播场次编码(如 LIVE-DY-20261225-PM)；DEADLINE_PATROL 可留空扫描全部逾期场次",
    )
    channel_code: LiveChannelCode = "DOUYIN"
    live_start_at: datetime | None = Field(
        default=None,
        description="计划开播时间(ISO-8601 +08:00)；新建场次必填",
    )
    submit_deadline: datetime | None = Field(
        default=None,
        description="资料提交截止时间；未传时按 CHK-054 配置默认取开播前 24 小时",
    )
    items: list[LiveScheduleItemInput] = Field(
        default_factory=list,
        description="拟上播商品明细；HEAD_AUDIT 留空时审核整场已有排期行",
    )
    allow_late_override: bool = Field(
        default=False,
        description="仅主管/总经理 HEAD_AUDIT 生效：补齐整改后允许放行逾截止时间条目",
    )
    operator_note: str | None = Field(default=None, max_length=512)


class LiveScheduleRejectedItem(DesensitizedBaseModel):
    """Single rejected SPU item with itemized reasons & generated CHK-054 ticket."""

    schedule_code: str
    spu_code: str
    spu_name: str
    field_completion_rate: int = Field(..., ge=0, le=100)
    audit_status: LiveAuditStatus = "RETURNED_FIX"
    reject_reasons: list[str] = Field(default_factory=list)
    ticket_no: str | None = None


class SupplierCapacitySyncItem(DesensitizedBaseModel):
    """Audit record of supplier weekly capacity written back to sup_supplier_profile (REQ-048)."""

    spu_code: str
    supplier_code: str
    supplier_name: str
    previous_weekly_capacity: int = Field(..., ge=0)
    new_weekly_capacity: int = Field(..., ge=0)


class LiveScheduleItemDetail(DesensitizedBaseModel):
    """Enriched row of `prod_live_schedule_item` for PAGE-005 schedule audit matrix."""

    id: int
    schedule_code: str
    channel_code: str
    live_start_at: str
    submit_deadline: str
    spu_id: int
    spu_code: str
    spu_name: str
    standard_title: str
    master_status: str
    promotion_paused: bool
    live_planned_price: str | None = None
    tag_orig_price_max: str | None = None
    daily_sell_price_min: str | None = None
    promo_floor_price_min: str | None = None
    welfare_active: bool = False
    welfare_price_min: str | None = None
    price_freeze_flag: bool = False
    planned_stock_qty: int | None = None
    available_sellable_qty: int = Field(default=0, ge=0)
    inventory_snapshot_available: bool = False
    handcard_selling_points: str | None = None
    supplier_code: str | None = None
    supplier_name: str | None = None
    supplier_weekly_capacity: int | None = None
    field_completion_rate: int = Field(..., ge=0, le=100)
    consistency_check_json: dict[str, Any] = Field(default_factory=dict)
    reject_reasons: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    ticket_no: str | None = None
    audit_status: LiveAuditStatus
    is_overdue: bool = False
    version: int
    created_at: str
    updated_at: str


class LiveScheduleSessionSummary(DesensitizedBaseModel):
    """Aggregated live session row for GET /api/v1/live-schedules."""

    schedule_code: str
    channel_code: str
    live_start_at: str
    submit_deadline: str
    total_items: int = 0
    approved_count: int = 0
    filling_count: int = 0
    returned_count: int = 0
    completion_rate: int = Field(default=0, ge=0, le=100)
    is_past_deadline: bool = False
    latest_updated_at: str


class LiveScheduleSessionDetail(DesensitizedBaseModel):
    """Detailed live session payload for GET /api/v1/live-schedules/{schedule_code}."""

    schedule_code: str
    channel_code: str
    live_start_at: str
    submit_deadline: str
    total_items: int = 0
    approved_count: int = 0
    filling_count: int = 0
    returned_count: int = 0
    completion_rate: int = Field(default=0, ge=0, le=100)
    is_past_deadline: bool = False
    items: list[LiveScheduleItemDetail] = Field(default_factory=list)


class LiveScheduleSubmitAuditResponse(DesensitizedBaseModel):
    """API-012 POST /api/v1/live-schedules/submit-and-audit response data."""

    api_id: str = "API-012"
    action: LiveScheduleAction
    schedule_id: str
    schedule_code: str
    channel_code: str
    live_start_at: str | None = None
    submit_deadline: str | None = None
    completion_rate: int = Field(default=0, ge=0, le=100)
    total_items: int = 0
    approved_count: int = 0
    filling_count: int = 0
    returned_count: int = 0
    passed_spus: list[str] = Field(default_factory=list)
    rejected_spus: list[LiveScheduleRejectedItem] = Field(default_factory=list)
    synced_supplier_capacities: list[SupplierCapacitySyncItem] = Field(default_factory=list)
    items: list[LiveScheduleItemDetail] = Field(default_factory=list)
    audit_log_id: int | None = None
    operated_at: str
