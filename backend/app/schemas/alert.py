"""Pydantic v2 request/response DTOs for API-003, API-004, and API-008 alert workflows."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

AlertSeverity = Literal["HIGH", "MEDIUM", "LOW"]
AlertTicketStatus = Literal[
    "DETECTED",
    "DISPATCHED",
    "RECTIFYING",
    "PENDING_REVIEW",
    "REJECTED_REOPEN",
    "CLOSED",
    "FALSE_POSITIVE_ARCHIVED",
]
AlertWorkflowAction = Literal[
    "SUBMIT_RECTIFY",
    "APPROVE_CLOSE",
    "REJECT_REOPEN",
    "ARCHIVE_FALSE_POSITIVE",
]


class AlertTicketItem(DesensitizedBaseModel):
    """Unified API-003 / PAGE-001 / PAGE-003 alert ticket DTO with Layer-1 RULE-036 stripping."""

    id: int
    ticket_no: str
    rule_code: str
    orig_no: str = ""
    dept_name: str
    dept_code: str
    check_title: str = ""
    severity_level: str
    target_entity_type: str
    target_entity_key: str
    target_spu: str | None = None
    error_summary: str
    error_detail: str
    ai_evidence_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    hit_count: int = 1
    resp_role: str = ""
    assignee_user_id: int
    resp_user_name: str = ""
    notify_targets: str = ""
    notify_roles_snapshot: str = ""
    gm_supervised_flag: bool = False
    supervise_instruction: str | None = None
    status: str
    ticket_status: str
    sla_deadline: str
    is_overdue: bool = False
    rectify_summary: str | None = None
    rectify_attachments_json: list[str] = Field(default_factory=list)
    reviewer_user_id: int | None = None
    compliance_reviewer_id: int | None = None
    requires_compliance_dual_sign: bool = False
    reject_count: int = 0
    closed_at: str | None = None
    version: int
    created_at: str
    updated_at: str


class AlertSuperviseRequest(BaseModel):
    """API-004 POST /api/v1/alerts/{ticket_no}/supervise request body."""

    assignee_user_id: int | None = Field(
        default=None,
        ge=1,
        description="转派或确认目标责任人 ID（可选，不传则沿用当前责任人）",
    )
    supervise_comment: str = Field(
        ...,
        min_length=2,
        max_length=500,
        description="总经理/主管督办指令说明（2~500 字符）",
    )
    sla_deadline: datetime | None = Field(
        default=None,
        description="可选调整后的 SLA 截止时间（红灯项不得跨出当日规定窗口）",
    )
    version: int = Field(..., ge=1, description="乐观锁版本号")


class AlertSuperviseResponse(DesensitizedBaseModel):
    """API-004 supervise execution response."""

    ticket_no: str
    status: str
    ticket_status: str
    assignee_user_id: int
    assignee_name: str
    gm_supervised_flag: bool
    supervised_by: str
    supervised_at: str
    supervise_instruction: str
    sla_deadline: str
    im_push_status: str
    audit_log_id: int
    new_version: int
    version: int


class AlertRectifyOrReviewRequest(BaseModel):
    """API-008 POST /api/v1/alerts/{ticket_no}/rectify-or-review request body."""

    action: AlertWorkflowAction
    comment: str = Field(default="", max_length=2000, description="整改说明、复核意见或误报原因")
    attachment_urls: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="整改留痕截图凭证 URL 列表（红灯项必填；CHK-021 至少 2 张改前改后截图）",
    )
    linked_script_id: int | None = Field(
        default=None,
        ge=1,
        description="CHK-036 品控复盘关联已审核标准话术 ID",
    )
    version: int = Field(..., ge=1, description="乐观锁版本号")


class AlertWorkflowResponse(DesensitizedBaseModel):
    """API-008 rectification / review / close / archive workflow response."""

    ticket_no: str
    prev_status: str
    current_status: str
    closed_at: str | None = None
    reviewer_name: str | None = None
    reviewer_user_id: int | None = None
    compliance_reviewer_id: int | None = None
    dual_sign_pending: bool = False
    pending_role: str | None = None
    note: str | None = None
    reject_count: int = 0
    audit_log_id: int
    new_version: int
    version: int
