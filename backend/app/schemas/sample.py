"""Pydantic v2 DTOs for API-015 sample garment ledger & API-016 loan/patrol workflow."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

# Exact 9 DDL `prod_sample_garment.sample_status` states
SampleStatus = Literal[
    "IN_LIBRARY",
    "PENDING_CONFIRM",
    "PENDING_SHOOTING",
    "BORROWED_LIVE",
    "PENDING_RETURN",
    "RETURNED_SUPPLIER",
    "MISSING_NOT_FOUND",
    "DAMAGED",
    "LOST",
]

# API-016 workflow actions
SampleLoanAction = Literal[
    "BORROW",
    "RETURN_OK",
    "REPORT_ABNORMAL",
    "FOLLOW_ABNORMAL",
    "RETURN_SUPPLIER",
    "DAILY_PATROL",
]

SampleAbnormalStatus = Literal["DAMAGED", "LOST", "MISSING_NOT_FOUND"]
SampleBorrowPurpose = Literal["SHOOTING", "LIVE", "CONFIRM", "RETURN_PENDING"]


class SampleCreateRequest(BaseModel):
    """API-015 POST /api/v1/samples request payload."""

    sample_code: str | None = Field(default=None, min_length=4, max_length=32)
    spu_code: str | None = Field(default=None, max_length=32)
    spu_id: int | None = Field(default=None, ge=1)
    temp_style_name: str | None = Field(default=None, max_length=128)
    color_name: str = Field(default="", max_length=32)
    size_code: str = Field(default="", max_length=16)
    supplier_id: int | None = Field(default=None, ge=1)
    storage_zone: str = Field(default="默认样衣区", min_length=1, max_length=32)
    condition_remark: str = Field(default="到样核验完好入库", max_length=512)


class SampleCreateResponse(DesensitizedBaseModel):
    """API-015 sample inbound creation response."""

    sample_id: int
    sample_code: str
    status: str
    sample_status: str
    temp_style_name: str
    storage_zone: str
    qr_label_payload: str
    loan_log_id: int
    audit_log_id: int
    version: int


class SampleLoanLogItem(DesensitizedBaseModel):
    """Immutable append-only `prod_sample_loan_log` timeline entry."""

    id: int
    sample_id: int
    action_type: str
    borrower_user_id: int
    borrower_name: str = ""
    loan_purpose: str | None = None
    from_status: str
    to_status: str
    condition_remark: str = ""
    created_at: str


class SampleGarmentItem(DesensitizedBaseModel):
    """Sample garment ledger row DTO (PAGE-007)."""

    id: int
    sample_code: str
    spu_id: int | None = None
    spu_code: str | None = None
    temp_style_name: str
    supplier_id: int | None = None
    storage_zone: str
    status: str
    sample_status: str
    current_holder_id: int | None = None
    current_holder_name: str = ""
    expected_return_at: str | None = None
    is_overdue: bool = False
    abnormal_detected_at: str | None = None
    abnormal_follow_note: str | None = None
    escalated_to_head: bool = False
    qr_label_payload: str
    version: int
    created_at: str
    updated_at: str


class SampleGarmentDetail(SampleGarmentItem):
    """Sample garment detail including append-only loan timeline."""

    loan_logs: list[SampleLoanLogItem] = Field(default_factory=list)


class SampleLedgerStats(BaseModel):
    """PAGE-007 top quick-filter counter cards."""

    total_count: int = 0
    in_library_count: int = 0
    borrowed_active_count: int = 0
    overdue_count: int = 0
    abnormal_count: int = 0


class SampleLedgerPage(DesensitizedBaseModel):
    """Paginated sample ledger with summary counters."""

    total: int = 0
    page: int = 1
    page_size: int = 20
    stats: SampleLedgerStats = Field(default_factory=SampleLedgerStats)
    records: list[SampleGarmentItem] = Field(default_factory=list)


class SampleLoanAndPatrolRequest(BaseModel):
    """API-016 POST /api/v1/samples/loan-and-patrol request payload."""

    action: SampleLoanAction
    sample_code: str | None = Field(default=None, max_length=32)
    borrower_user_id: int | None = Field(default=None, ge=1)
    purpose: SampleBorrowPurpose = "SHOOTING"
    expected_return_at: datetime | None = None
    abnormal_status: SampleAbnormalStatus = "DAMAGED"
    remark: str = Field(default="", max_length=512)
    version: int | None = Field(default=None, ge=1)


class SampleLoanAndPatrolResponse(DesensitizedBaseModel):
    """API-016 unified response for loan actions and DAILY_PATROL."""

    action: SampleLoanAction
    sample_code: str | None = None
    prev_status: str | None = None
    current_status: str | None = None
    current_holder_id: int | None = None
    current_holder_name: str | None = None
    expected_return_at: str | None = None
    loan_log_id: int | None = None
    new_version: int | None = None
    version: int | None = None
    # DAILY_PATROL summary fields
    reminded_sample_codes: list[str] = Field(default_factory=list)
    escalated_sample_codes: list[str] = Field(default_factory=list)
    escalated_tickets: list[str] = Field(default_factory=list)
    audit_log_id: int | None = None
