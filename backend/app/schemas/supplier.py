"""Pydantic v2 DTOs for API-013 supplier onboarding profile & weekly completeness patrol."""

from __future__ import annotations

from datetime import date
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
