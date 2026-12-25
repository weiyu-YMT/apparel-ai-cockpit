"""Pydantic v2 DTOs for API-013 supplier onboarding profile & weekly completeness patrol."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

SupplierActionMode = Literal["SAVE_ONE", "WEEKLY_PATROL"]
SupplierType = Literal["NEW", "EXISTING"]
SupplierProfileStatus = Literal[
    "DRAFT",
    "INCOMPLETE_WARNING",
    "ACTIVE",
    "PAUSED",
    "ELIMINATED",
]


class SupplierSaveAndPatrolRequest(BaseModel):
    """API-013 POST /api/v1/suppliers/save-and-patrol request payload."""

    mode: SupplierActionMode = "SAVE_ONE"
    # Fields for SAVE_ONE
    supplier_id: int | None = Field(default=None, ge=1)
    version: int | None = Field(default=None, ge=1)
    supplier_code: str | None = Field(default=None, max_length=32)
    supplier_name: str | None = Field(default=None, max_length=128)
    supplier_type: SupplierType = "NEW"
    credit_code: str | None = Field(default=None, max_length=32)
    license_url: list[str] = Field(default_factory=list, max_length=20)
    license_expire_date: date | None = None
    main_category: str = Field(default="", max_length=64)
    weekly_capacity_qty: int = Field(default=0, ge=0)
    standard_lead_days: int = Field(default=7, ge=1)
    settlement_terms_json: dict[str, Any] | None = None
    qc_contact_info: str = Field(default="", max_length=128)
    # Optional filter for WEEKLY_PATROL
    supplier_codes: list[str] = Field(default_factory=list, max_length=200)


class SupplierProfileItem(DesensitizedBaseModel):
    """Supplier profile DTO with Layer-1 RULE-036 stripping of `settlement_terms_json`."""

    id: int
    supplier_code: str
    supplier_name: str
    supplier_type: str
    credit_code: str | None = None
    license_url: list[str] = Field(default_factory=list)
    license_expire_date: str | None = None
    license_expired: bool = False
    main_category: str = ""
    weekly_capacity_qty: int = 0
    standard_lead_days: int = 7
    settlement_terms_json: dict[str, Any] | None = None
    qc_contact_info: str = ""
    completeness_rate: int = 0
    missing_fields: list[str] = Field(default_factory=list)
    status: str
    profile_status: str
    version: int
    created_at: str
    updated_at: str


class SupplierPatrolAlertItem(DesensitizedBaseModel):
    """Single incomplete/expired supplier flagged during WEEKLY_PATROL (CHK-NEW1)."""

    supplier_id: int
    supplier_code: str
    supplier_name: str
    completeness_rate: int
    missing_fields: list[str] = Field(default_factory=list)
    status: str
    alert_ticket_no: str


class SupplierSaveAndPatrolResponse(DesensitizedBaseModel):
    """Unified API-013 response for SAVE_ONE and WEEKLY_PATROL."""

    mode: SupplierActionMode
    # SAVE_ONE summary fields (aligned with Spec 02 API-013)
    supplier_id: int | None = None
    supplier_code: str | None = None
    completeness_rate: int | None = None
    missing_fields: list[str] = Field(default_factory=list)
    status: str | None = None
    alert_ticket_no: str | None = None
    version: int | None = None
    profile: SupplierProfileItem | None = None
    # WEEKLY_PATROL summary fields
    checked_count: int = 0
    active_count: int = 0
    warning_items: list[SupplierPatrolAlertItem] = Field(default_factory=list)
    audit_log_id: int | None = None


# =====================================================================
# DEV-025: API-014 Supplier 7 Fulfillment Incidents & 5 Major Dual-Sign
# =====================================================================

SupplierIncidentType = Literal[
    "DELIVERY_DELAY",
    "DOC_ERROR",
    "PRICE_MISMATCH",
    "STOCK_MISMATCH",
    "SHORT_OR_WRONG_SHIP",
    "QUALITY_DEFECT",
    "AFTERSALE_TIMEOUT",
]

MajorChangeType = Literal[
    "NONE",
    "COOP_STATUS",
    "ELIMINATE",
    "PRICE_CHANGE",
    "DEDUCTION",
    "TERMS_CHANGE",
]

SupplierIncidentStatus = Literal[
    "OPEN",
    "RECTIFYING",
    "PENDING_DEPT_HEAD",
    "PENDING_GM",
    "CLOSED_EXECUTED",
    "REJECTED",
]

SupplierIncidentAction = Literal[
    "CREATE",
    "RECTIFY",
    "CLOSE_NORMAL",
    "DEPT_HEAD_APPROVE",
    "GM_APPROVE",
    "REJECT",
    "OVERDUE_PATROL",
]

ApprovalStage = Literal[
    "OPEN",
    "RECTIFYING",
    "PENDING_DEPT_HEAD",
    "PENDING_GM",
    "NORMAL_CLOSED",
    "DUAL_APPROVED_EXECUTED",
    "REJECTED",
]

TargetSupplierStatus = Literal["ACTIVE", "PAUSED", "ELIMINATED"]


class SupplierIncidentWorkflowRequest(BaseModel):
    """API-014 POST /api/v1/suppliers/incidents/workflow request payload."""

    action: SupplierIncidentAction = "CREATE"
    incident_id: int | None = Field(default=None, ge=1)
    version: int | None = Field(default=None, ge=1)
    # CREATE fields
    supplier_id: int | None = Field(default=None, ge=1)
    related_spu_code: str | None = Field(default=None, max_length=32)
    related_po_no: str | None = Field(default=None, max_length=32)
    incident_type: SupplierIncidentType | None = None
    incident_desc: str = Field(default="", max_length=2000)
    # RECTIFY / CLOSE_NORMAL fields
    rectify_result: str = Field(default="", max_length=2000)
    # 5 Major Change Matters fields
    major_change_type: MajorChangeType = "NONE"
    deduction_amount: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    deduction_amt: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    proposed_unit_cost_price: Decimal | None = Field(default=None, gt=Decimal("0.00"))
    target_profile_status: TargetSupplierStatus | None = None
    proposed_settlement_terms: dict[str, Any] | None = None
    # Approval / rejection comment
    approval_comment: str = Field(default="", max_length=500)
    # Optional threshold override for OVERDUE_PATROL (defaults to 48h)
    overdue_hours: int | None = Field(default=None, ge=1, le=720)


class SupplierIncidentApproveRequest(BaseModel):
    """REST alias payload for POST /api/v1/suppliers/incidents/{incident_id}/approve."""

    action: Literal["DEPT_HEAD_APPROVE", "GM_APPROVE", "REJECT"]
    approval_comment: str = Field(default="", max_length=500)
    version: int | None = Field(default=None, ge=1)


class SupplierIncidentItem(DesensitizedBaseModel):
    """Single fulfillment incident & dual-sign progress DTO (`RULE-036` strips cost/terms keys)."""

    id: int
    incident_no: str
    supplier_id: int
    supplier_code: str
    supplier_name: str
    supplier_profile_status: str
    related_spu_code: str | None = None
    related_po_no: str | None = None
    incident_type: SupplierIncidentType
    incident_type_label: str
    incident_desc: str
    rectify_result: str | None = None
    major_change_type: MajorChangeType
    major_change_label: str
    is_major_change: bool
    target_profile_status: str | None = None
    # RULE-036 sensitive fields (physically stripped by DesensitizedBaseModel & middleware)
    deduction_amount: str = "0.00"
    current_unit_cost_price: str | None = None
    proposed_unit_cost_price: str | None = None
    proposed_settlement_terms: dict[str, Any] | None = None
    change_payload_json: dict[str, Any] = Field(default_factory=dict)
    # Serial dual-sign trace
    dept_head_approver_id: int | None = None
    dept_head_approver_name: str | None = None
    dept_head_approved_at: str | None = None
    gm_approver_id: int | None = None
    gm_approver_name: str | None = None
    gm_approved_at: str | None = None
    incident_status: SupplierIncidentStatus
    approval_stage: ApprovalStage
    is_overdue_48h: bool = False
    elapsed_hours: str = "0.00"
    created_by: int
    created_by_name: str
    version: int
    created_at: str
    updated_at: str


class SupplierIncidentWorkflowResponse(DesensitizedBaseModel):
    """Unified API-014 response covering CREATE, RECTIFY, CLOSE_NORMAL, dual-sign & OVERDUE_PATROL."""

    api_id: str = "API-014"
    action: SupplierIncidentAction
    incident_id: int | None = None
    incident_no: str | None = None
    status: SupplierIncidentStatus | None = None
    approval_stage: ApprovalStage | None = None
    supplier_updated: bool = False
    ticket_no: str | None = None
    ticket_nos: list[str] = Field(default_factory=list)
    overdue_incident_nos: list[str] = Field(default_factory=list)
    checked_count: int = 0
    incident: SupplierIncidentItem | None = None
    version: int | None = None
    audit_log_id: int | None = None
    operated_at: str
