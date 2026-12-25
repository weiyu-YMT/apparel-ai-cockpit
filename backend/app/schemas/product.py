"""Pydantic v2 DTOs for API-009 (SPU/SKU master & Excel import) and API-010 (compliance)."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.core.desensitize import DesensitizedBaseModel

SkinContactType = Literal["INFANT", "DIRECT_SKIN", "NON_DIRECT"]
OriginType = Literal["DOMESTIC", "IMPORTED"]
CraftComplexityTag = Literal[
    "REGULAR",
    "HOLLOW_LACE",
    "SHEER_MESH",
    "SEQUIN_REFLECT",
    "FUR_COMPLEX",
]
SafetyCategory = Literal["A", "B", "C"]
ShipWindow = Literal["24H", "48H", "3D", "7D"]
StockStageType = Literal["PURCHASE_UNARRIVED", "NEW_INBOUND", "OLD_RETURN_STOCK"]


class SkuInputSchema(BaseModel):
    """Single SKU row submitted under API-009 save-validate."""

    sku_code: str = Field(..., min_length=6, max_length=48)
    skc_color_code: str = Field(..., min_length=1, max_length=40)
    color_name: str = Field(..., min_length=1, max_length=32)
    size_code: str = Field(..., min_length=1, max_length=16)
    stock_stage_type: StockStageType = "PURCHASE_UNARRIVED"
    oversell_factor_k: Decimal = Field(default=Decimal("3.00"), ge=Decimal("0.50"), le=Decimal("10.00"))
    safety_stock_threshold: int = Field(default=15, ge=0)
    is_clearance_no_replenish: bool = False
    tag_orig_price: Decimal = Field(..., gt=Decimal("0"))
    daily_sell_price: Decimal = Field(..., gt=Decimal("0"))
    promo_floor_price: Decimal = Field(..., gt=Decimal("0"))
    unit_cost_price: Decimal | None = Field(default=None, ge=Decimal("0"))
    welfare_registered: bool = False
    welfare_price: Decimal | None = Field(default=None, gt=Decimal("0"))
    welfare_valid_until: datetime | None = None


class SpuSaveValidateRequest(BaseModel):
    """API-009 POST /api/v1/products/spu/save-validate request payload."""

    spu_id: int | None = Field(default=None, ge=1)
    version: int | None = Field(default=None, ge=1)
    spu_code: str = Field(..., min_length=6, max_length=32)
    spu_name: str = Field(..., min_length=1, max_length=128)
    standard_title: str = Field(default="", max_length=256)
    category_path: str | None = Field(default=None, max_length=128)
    category_code: str | None = Field(default=None, max_length=128)
    skin_contact_type: SkinContactType = "NON_DIRECT"
    origin_type: OriginType = "DOMESTIC"
    craft_complexity_tag: CraftComplexityTag = "REGULAR"
    exec_standard: str = Field(default="", max_length=64)
    safety_category: SafetyCategory = "B"
    qc_report_url: str | None = Field(default=None, max_length=512)
    customs_decl_url: str | None = Field(default=None, max_length=512)
    hangtag_img_url: str | None = Field(default=None, max_length=512)
    fabric_composition_json: list[dict[str, Any]] | None = None
    size_table_json: dict[str, Any] = Field(default_factory=dict)
    care_and_selling_json: dict[str, Any] = Field(default_factory=dict)
    primary_supplier_id: int | None = Field(default=None, ge=1)
    default_ship_window: ShipWindow = "48H"
    skus: list[SkuInputSchema] = Field(default_factory=list)


class SkuDetailItem(DesensitizedBaseModel):
    """SKU response DTO with exact Decimal string formatting & Layer-1 RULE-036 cost stripping."""

    id: int
    spu_id: int
    spu_code: str
    skc_color_code: str
    color_name: str
    size_code: str
    sku_code: str
    stock_stage_type: str
    oversell_factor_k: str
    safety_stock_threshold: int
    is_clearance_no_replenish: bool
    tag_orig_price: str
    daily_sell_price: str
    promo_floor_price: str | None = None
    unit_cost_price: str | None = None
    welfare_registered: bool
    welfare_price: str | None = None
    welfare_valid_until: str | None = None
    price_freeze_flag: bool
    version: int


class SpuSummaryItem(DesensitizedBaseModel):
    """Paginated SPU list row DTO."""

    id: int
    spu_code: str
    spu_name: str
    standard_title: str
    category_path: str
    skin_contact_type: str
    origin_type: str
    craft_complexity_tag: str
    exec_standard: str
    safety_category: str
    erp_spu_code: str | None = None
    erp_sync_status: str
    promotion_paused: bool
    master_status: str
    std_check_status: str = "PENDING"
    comp_check_status: str = "PENDING"
    sku_count: int = 0
    version: int
    created_at: str
    updated_at: str


class SpuDetailItem(DesensitizedBaseModel):
    """Full SPU + nested SKUs detail DTO with RULE-036 stripping."""

    id: int
    spu_code: str
    spu_name: str
    standard_title: str
    category_path: str
    skin_contact_type: str
    origin_type: str
    craft_complexity_tag: str
    exec_standard: str
    safety_category: str
    qc_report_url: str | None = None
    customs_decl_url: str | None = None
    hangtag_img_url: str | None = None
    fabric_composition_json: list[dict[str, Any]] = Field(default_factory=list)
    size_table_json: dict[str, Any] = Field(default_factory=dict)
    care_and_selling_json: dict[str, Any] = Field(default_factory=dict)
    primary_supplier_id: int | None = None
    default_ship_window: str
    erp_spu_code: str | None = None
    erp_sync_status: str
    promotion_paused: bool
    master_status: str
    std_check_status: str = "PENDING"
    comp_check_status: str = "PENDING"
    degraded_to_manual: bool = False
    skus: list[SkuDetailItem] = Field(default_factory=list)
    version: int
    created_at: str
    updated_at: str


class SpuSaveValidateResponse(DesensitizedBaseModel):
    """API-009 save-validate result."""

    spu_id: int
    spu_code: str
    master_version: int
    version: int
    sku_count: int
    master_status: str
    validation_passed: bool
    downstream_recheck_triggered: bool
    affected_listing_count: int = 0
    audit_log_id: int
    skus: list[SkuDetailItem] = Field(default_factory=list)


class ExcelRowError(BaseModel):
    """Spec 07 Ch4 standard Excel row/column-level validation error."""

    row_index: int
    column_name: str
    raw_value: str
    error_msg: str


class SpuBatchImportResponse(DesensitizedBaseModel):
    """Result payload for `.xlsx` batch SPU/SKU master import."""

    imported_spu_count: int
    imported_sku_count: int
    spu_codes: list[str] = Field(default_factory=list)
    errors: list[ExcelRowError] = Field(default_factory=list)


class ComplianceValidateRequest(BaseModel):
    """API-010 POST /api/v1/products/{spu_code}/compliance-validate request payload."""

    exec_standard: str = Field(..., max_length=64)
    safety_category: SafetyCategory
    qc_report_url: str | None = Field(default=None, max_length=512)
    customs_decl_url: str | None = Field(default=None, max_length=512)
    hangtag_img_url: str | None = Field(default=None, max_length=512)
    hangtag_ocr_text: str | None = Field(
        default=None,
        max_length=4000,
        description="可选：已提取的吊牌/洗唛 OCR 原文，用于逐部位成分比对",
    )
    standard_title: str | None = Field(default=None, max_length=256)
    fabric_composition_json: list[dict[str, Any]] | None = None
    manual_confirm: bool = True
    version: int | None = Field(default=None, ge=1)


class ComplianceValidateResponse(DesensitizedBaseModel):
    """API-010 compliance validation outcome."""

    spu_code: str
    master_status: str
    std_check_status: Literal["PASS", "FAIL"]
    comp_check_status: Literal["PASS", "FAIL"]
    degraded_to_manual: bool = False
    degraded_reason: str | None = None
    manual_checklist: list[str] = Field(default_factory=list)
    ocr_diff_warnings: list[str] = Field(default_factory=list)
    forbidden_words_hit: list[str] = Field(default_factory=list)
    normalized_title_suggestion: str = ""
    downstream_recheck_triggered: bool = False
    affected_listing_count: int = 0
    new_version: int
    version: int
    audit_log_id: int
