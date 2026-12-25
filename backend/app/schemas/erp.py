"""Pydantic v2 DTOs for API-011 ERP dual-channel sync & published-SPU patrol (REQ-013)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

ErpSyncMode = Literal["PUSH_SINGLE", "BATCH_PATROL", "CONFIRM_MANUAL_RECEIPT"]


class ErpSnapshotInput(BaseModel):
    """Optional ERP archive record supplied during BATCH_PATROL (e.g., daily Excel ERP export)."""

    spu_code: str = Field(..., min_length=1, max_length=32)
    erp_spu_code: str | None = Field(default=None, max_length=64)
    spu_name: str = Field(default="", max_length=128)
    sku_prices: dict[str, Decimal] = Field(
        default_factory=dict,
        description="ERP中该款各SKU的日常基准售价映射 {sku_code: Decimal}",
    )


class ErpSyncAndCheckRequest(BaseModel):
    """API-011 POST /api/v1/products/erp-sync-and-check request body."""

    mode: ErpSyncMode
    spu_codes: list[str] = Field(default_factory=list, max_length=200)
    manual_confirm: bool = Field(
        default=True,
        description="PUSH_SINGLE 人工核对映射确认开关（false 仅返回草稿预览不落库）",
    )
    manual_erp_receipts: dict[str, str] = Field(
        default_factory=dict,
        description="CONFIRM_MANUAL_RECEIPT 模式下手工回填的 {spu_code: erp_spu_code} 映射",
    )
    erp_snapshots: list[ErpSnapshotInput] | None = Field(
        default=None,
        description="BATCH_PATROL 可选传入的每日ERP快照（未配OpenAPI时走Excel双通道对账）",
    )


class ErpAbnormalSpuItem(DesensitizedBaseModel):
    """Single ERP inconsistency item detected by BATCH_PATROL (CHK-055)."""

    spu_code: str
    diff_reason: str
    promotion_paused: bool = True
    ticket_no: str


class ErpSyncAndCheckResponse(DesensitizedBaseModel):
    """API-011 unified response DTO (aligned with Spec 02 & PAGE-004)."""

    mode: ErpSyncMode
    adapter_mode: str
    preview_only: bool = False
    synced_count: int = 0
    synced_spu_codes: list[str] = Field(default_factory=list)
    unpaused_spu_codes: list[str] = Field(default_factory=list)
    diff_abnormal_spus: list[ErpAbnormalSpuItem] = Field(default_factory=list)
    degraded_to_excel: bool = False
    fallback_error_code: int | None = None
    fallback_reason: str | None = None
    erp_export_file_url: str | None = None
    erp_export_package_name: str | None = None
    erp_draft_preview: list[dict[str, Any]] = Field(default_factory=list)
    audit_log_id: int | None = None
