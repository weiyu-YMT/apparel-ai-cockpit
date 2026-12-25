"""Business services for API-009 (SPU/SKU master + Excel import) and API-010 (compliance)."""

from __future__ import annotations

import io
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import status
from openpyxl import load_workbook
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.ocr_compliance import OcrComplianceEngine
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.desensitize import can_view_cost
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext
from app.models.channel import OpsChannelListing
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.rules.apparel_standards import (
    validate_composition_and_title,
    validate_exec_standard_and_safety,
)
from app.schemas.common import PaginatedData, quantize_money, to_shanghai_iso
from app.schemas.product import (
    ComplianceValidateRequest,
    ComplianceValidateResponse,
    ExcelRowError,
    SkuDetailItem,
    SkuInputSchema,
    SpuBatchImportResponse,
    SpuDetailItem,
    SpuSaveValidateRequest,
    SpuSaveValidateResponse,
    SpuSummaryItem,
)
from app.services.cs_service import invalidate_cs_spu_card_cache

SPU_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{5,31}$")
SKU_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{5,47}$")

VALID_MASTER_STATUSES: frozenset[str] = frozenset({"DRAFT", "VALIDATED_ACTIVE", "ARCHIVED"})
VALID_ERP_STATUSES: frozenset[str] = frozenset(
    {"UNSYNCED", "PENDING_CONFIRM", "SYNCED", "DIFF_ABNORMAL"}
)

_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "标准货号": "spu_code",
    "spu_name": "spu_name",
    "款名": "spu_name",
    "商品名称": "spu_name",
    "standard_title": "standard_title",
    "标准标题": "standard_title",
    "category_path": "category_path",
    "category_code": "category_path",
    "类目": "category_path",
    "品类": "category_path",
    "skin_contact_type": "skin_contact_type",
    "贴身属性": "skin_contact_type",
    "origin_type": "origin_type",
    "产地": "origin_type",
    "skc_color_code": "skc_color_code",
    "skc编码": "skc_color_code",
    "color_name": "color_name",
    "颜色": "color_name",
    "size_code": "size_code",
    "尺码": "size_code",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "tag_orig_price": "tag_orig_price",
    "吊牌原价": "tag_orig_price",
    "daily_sell_price": "daily_sell_price",
    "日常售卖价": "daily_sell_price",
    "promo_floor_price": "promo_floor_price",
    "大促底价": "promo_floor_price",
    "unit_cost_price": "unit_cost_price",
    "采购成本价": "unit_cost_price",
    "size_table_json": "size_table_json",
    "尺码表": "size_table_json",
}

_REQUIRED_EXCEL_FIELDS: tuple[str, ...] = (
    "spu_code",
    "spu_name",
    "category_path",
    "skc_color_code",
    "color_name",
    "size_code",
    "sku_code",
    "tag_orig_price",
    "daily_sell_price",
    "promo_floor_price",
)


def _is_cs_only_user(user_ctx: UserContext) -> bool:
    roles = set(user_ctx.roles)
    if RoleCode.ROLE_CS_SPEC.value not in roles:
        return False
    elevated = {
        RoleCode.ROLE_GM.value,
        RoleCode.ROLE_DEPT_HEAD.value,
        RoleCode.ROLE_PROC_SPEC.value,
        RoleCode.ROLE_PROD_SPEC.value,
        RoleCode.ROLE_DATA_SPEC.value,
    }
    return not bool(roles & elevated)


def _format_money(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return str(quantize_money(val))


def _sku_to_dto(sku: ProdSkuMaster, *, hide_cs_internal: bool = False) -> SkuDetailItem:
    return SkuDetailItem(
        id=sku.id,
        spu_id=sku.spu_id,
        spu_code=sku.spu_code,
        skc_color_code=sku.skc_color_code,
        color_name=sku.color_name,
        size_code=sku.size_code,
        sku_code=sku.sku_code,
        stock_stage_type=sku.stock_stage_type,
        oversell_factor_k=str(quantize_money(sku.oversell_factor_k)),
        safety_stock_threshold=sku.safety_stock_threshold,
        is_clearance_no_replenish=sku.is_clearance_no_replenish,
        tag_orig_price=str(quantize_money(sku.tag_orig_price)),
        daily_sell_price=str(quantize_money(sku.daily_sell_price)),
        promo_floor_price=None if hide_cs_internal else _format_money(sku.promo_floor_price),
        unit_cost_price=_format_money(sku.unit_cost_price),
        welfare_registered=sku.welfare_registered,
        welfare_price=_format_money(sku.welfare_price),
        welfare_valid_until=(
            to_shanghai_iso(sku.welfare_valid_until) if sku.welfare_valid_until else None
        ),
        price_freeze_flag=sku.price_freeze_flag,
        version=sku.version,
    )


def _extract_compliance_meta(care_json: dict[str, Any] | None) -> tuple[str, str, bool]:
    snap = (care_json or {}).get("_compliance_snapshot")
    if isinstance(snap, dict):
        return (
            str(snap.get("std_check_status", "PENDING")),
            str(snap.get("comp_check_status", "PENDING")),
            bool(snap.get("degraded_to_manual", False)),
        )
    return "PENDING", "PENDING", False


def _validate_size_table_and_prices(
    *,
    spu_code: str,
    category_path: str,
    size_table_json: dict[str, Any],
    skus: list[SkuInputSchema],
) -> None:
    if not SPU_CODE_RE.match(spu_code):
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"标准货号格式不规范({spu_code})：须为6~32位大写字母/数字/连字符/下划线",
        )
    if not category_path.strip():
        raise BizError(ErrorCode.MISSING_SPEC_OR_SIZE_CHART, "商品标准类目路径(category_path)不可为空")
    if not skus:
        raise BizError(ErrorCode.MISSING_SPEC_OR_SIZE_CHART, "至少须录入1条有效SKU规格明细")
    if not size_table_json:
        raise BizError(
            ErrorCode.MISSING_SPEC_OR_SIZE_CHART,
            "必填标准实测尺码表(size_table_json)缺失，禁止保存主数据",
        )

    seen_sku_codes: set[str] = set()
    seen_color_sizes: set[tuple[str, str]] = set()
    for sku in skus:
        code = sku.sku_code.strip().upper()
        if not SKU_CODE_RE.match(code):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"SKU编码格式不规范({sku.sku_code})：须为6~48位大写字母/数字/连字符/下划线",
            )
        if code in seen_sku_codes:
            raise BizError(
                ErrorCode.DUPLICATE_SPU_OR_SKU,
                f"提交明细中存在重复SKU编码: {code}",
                data={"duplicate_sku_code": code},
            )
        seen_sku_codes.add(code)

        cs_key = (sku.skc_color_code.strip(), sku.size_code.strip().upper())
        if cs_key in seen_color_sizes:
            raise BizError(
                ErrorCode.DUPLICATE_SPU_OR_SKU,
                f"同一SPU下颜色尺码组合重复: SKC={cs_key[0]}, 尺码={cs_key[1]}",
                data={"skc_color_code": cs_key[0], "size_code": cs_key[1]},
            )
        seen_color_sizes.add(cs_key)

        if sku.daily_sell_price > sku.tag_orig_price:
            raise BizError(
                ErrorCode.MISSING_SPEC_OR_SIZE_CHART,
                f"SKU {code} 日常售卖价({sku.daily_sell_price})不得高于吊牌原价({sku.tag_orig_price})",
            )
        if sku.promo_floor_price > sku.daily_sell_price:
            raise BizError(
                ErrorCode.MISSING_SPEC_OR_SIZE_CHART,
                f"SKU {code} 大促底价({sku.promo_floor_price})不得高于日常售卖价({sku.daily_sell_price})",
            )


async def _trigger_downstream_listing_recheck(
    session: AsyncSession,
    spu: ProdSpuMaster,
    *,
    reason: str,
    actor_id: int,
) -> int:
    """RULE-009: Mark linked channel listings for recheck after active SPU key-attribute edits."""
    listings = (
        await session.execute(
            select(OpsChannelListing).where(
                OpsChannelListing.spu_id == spu.id,
                OpsChannelListing.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    if not listings:
        return 0

    now_iso = to_shanghai_iso(datetime.now(SHANGHAI_TZ))
    for listing in listings:
        listing.attr_check_status = "PENDING"
        if listing.listing_status == "READY_TO_PUBLISH":
            listing.listing_status = "DRAFT"
        snap = dict(listing.online_patrol_snapshot_json or {})
        snap["need_recheck"] = True
        snap["need_recheck_reason"] = reason
        snap["recheck_triggered_at"] = now_iso
        listing.online_patrol_snapshot_json = snap
        listing.updated_by = actor_id
    await session.flush()
    return len(listings)


async def list_spus(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    master_status: str | None = None,
    erp_sync_status: str | None = None,
    promotion_paused: bool | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[SpuSummaryItem]:
    """Paginated SPU list for PAGE-004."""
    stmt = select(ProdSpuMaster).where(ProdSpuMaster.is_deleted.is_(False))

    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProdSpuMaster.spu_code.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
                ProdSpuMaster.standard_title.ilike(kw),
            )
        )

    if master_status is not None:
        ms = master_status.strip().upper()
        if ms not in VALID_MASTER_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法主数据状态枚举: {master_status}")
        stmt = stmt.where(ProdSpuMaster.master_status == ms)

    if erp_sync_status is not None:
        es = erp_sync_status.strip().upper()
        if es not in VALID_ERP_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法ERP同步状态枚举: {erp_sync_status}")
        stmt = stmt.where(ProdSpuMaster.erp_sync_status == es)

    if promotion_paused is not None:
        stmt = stmt.where(ProdSpuMaster.promotion_paused.is_(promotion_paused))

    total = int((await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one())
    rows = (
        await session.execute(
            stmt.order_by(ProdSpuMaster.updated_at.desc(), ProdSpuMaster.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    spu_ids = [r.id for r in rows]
    sku_counts: dict[int, int] = {}
    if spu_ids:
        cnt_rows = (
            await session.execute(
                select(ProdSkuMaster.spu_id, func.count(ProdSkuMaster.id))
                .where(
                    ProdSkuMaster.spu_id.in_(spu_ids),
                    ProdSkuMaster.is_deleted.is_(False),
                )
                .group_by(ProdSkuMaster.spu_id)
            )
        ).all()
        sku_counts = {int(r[0]): int(r[1]) for r in cnt_rows}

    records: list[SpuSummaryItem] = []
    for spu in rows:
        std_st, comp_st, _ = _extract_compliance_meta(spu.care_and_selling_json)
        records.append(
            SpuSummaryItem(
                id=spu.id,
                spu_code=spu.spu_code,
                spu_name=spu.spu_name,
                standard_title=spu.standard_title,
                category_path=spu.category_path,
                skin_contact_type=spu.skin_contact_type,
                origin_type=spu.origin_type,
                craft_complexity_tag=spu.craft_complexity_tag,
                exec_standard=spu.exec_standard,
                safety_category=spu.safety_category,
                erp_spu_code=spu.erp_spu_code,
                erp_sync_status=spu.erp_sync_status,
                promotion_paused=spu.promotion_paused,
                master_status=spu.master_status,
                std_check_status=std_st,
                comp_check_status=comp_st,
                sku_count=sku_counts.get(spu.id, 0),
                version=spu.version,
                created_at=to_shanghai_iso(spu.created_at),
                updated_at=to_shanghai_iso(spu.updated_at),
            )
        )
    return PaginatedData[SpuSummaryItem](
        total=total,
        page=page,
        page_size=page_size,
        records=records,
    )


async def get_spu_detail(
    session: AsyncSession,
    user_ctx: UserContext,
    spu_code: str,
) -> SpuDetailItem:
    """Return full SPU + SKU detail applying RULE-036 cost stripping & CS internal hiding."""
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == spu_code.strip().upper(),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"商品主数据不存在: {spu_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    skus = (
        await session.execute(
            select(ProdSkuMaster)
            .where(ProdSkuMaster.spu_id == spu.id, ProdSkuMaster.is_deleted.is_(False))
            .order_by(ProdSkuMaster.id.asc())
        )
    ).scalars().all()

    hide_cs = _is_cs_only_user(user_ctx)
    std_st, comp_st, degraded = _extract_compliance_meta(spu.care_and_selling_json)
    public_care = {
        k: v for k, v in (spu.care_and_selling_json or {}).items() if k != "_compliance_snapshot"
    }

    return SpuDetailItem(
        id=spu.id,
        spu_code=spu.spu_code,
        spu_name=spu.spu_name,
        standard_title=spu.standard_title,
        category_path=spu.category_path,
        skin_contact_type=spu.skin_contact_type,
        origin_type=spu.origin_type,
        craft_complexity_tag=spu.craft_complexity_tag,
        exec_standard=spu.exec_standard,
        safety_category=spu.safety_category,
        qc_report_url=spu.qc_report_url,
        customs_decl_url=spu.customs_decl_url,
        hangtag_img_url=spu.hangtag_img_url,
        fabric_composition_json=list(spu.fabric_composition_json or []),
        size_table_json=dict(spu.size_table_json or {}),
        care_and_selling_json=public_care,
        primary_supplier_id=None if hide_cs else spu.primary_supplier_id,
        default_ship_window=spu.default_ship_window,
        erp_spu_code=spu.erp_spu_code,
        erp_sync_status=spu.erp_sync_status,
        promotion_paused=spu.promotion_paused,
        master_status=spu.master_status,
        std_check_status=std_st,
        comp_check_status=comp_st,
        degraded_to_manual=degraded,
        skus=[_sku_to_dto(s, hide_cs_internal=hide_cs) for s in skus],
        version=spu.version,
        created_at=to_shanghai_iso(spu.created_at),
        updated_at=to_shanghai_iso(spu.updated_at),
    )


async def save_and_validate_spu(
    session: AsyncSession,
    user_ctx: UserContext,
    req: SpuSaveValidateRequest,
    *,
    client_ip: str = "",
) -> SpuSaveValidateResponse:
    """API-009: Create or update SPU + SKUs with uniqueness 40902, version 40901 & RULE-009."""
    spu_code = req.spu_code.strip().upper()
    category_path = (req.category_path or req.category_code or "").strip()

    _validate_size_table_and_prices(
        spu_code=spu_code,
        category_path=category_path,
        size_table_json=req.size_table_json,
        skus=req.skus,
    )

    allow_cost_write = can_view_cost(user_ctx)
    req_sku_codes = [s.sku_code.strip().upper() for s in req.skus]

    existing_spu: ProdSpuMaster | None = None
    if req.spu_id is not None:
        existing_spu = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.id == req.spu_id,
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if existing_spu is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"待更新的商品主数据不存在: spu_id={req.spu_id}",
                http_status=status.HTTP_404_NOT_FOUND,
            )
    else:
        by_code = (
            await session.execute(
                select(ProdSpuMaster).where(ProdSpuMaster.spu_code == spu_code)
            )
        ).scalar_one_or_none()
        if by_code is not None:
            if req.version is None:
                raise BizError(
                    ErrorCode.DUPLICATE_SPU_OR_SKU,
                    f"标准货号已存在重复记录: {spu_code}",
                    data={"duplicate_spu_code": spu_code},
                )
            existing_spu = by_code

    # Check SKU global uniqueness across DB (excluding SKUs already owned by existing_spu)
    conflict_sku_stmt = select(ProdSkuMaster).where(ProdSkuMaster.sku_code.in_(req_sku_codes))
    if existing_spu is not None:
        conflict_sku_stmt = conflict_sku_stmt.where(ProdSkuMaster.spu_id != existing_spu.id)
    conflicting_skus = (await session.execute(conflict_sku_stmt)).scalars().all()
    if conflicting_skus:
        dup_codes = sorted({s.sku_code for s in conflicting_skus})
        raise BizError(
            ErrorCode.DUPLICATE_SPU_OR_SKU,
            f"SKU编码全局重复，禁止覆写已有主数据: {', '.join(dup_codes)}",
            data={"duplicate_sku_codes": dup_codes},
        )

    downstream_triggered = False
    affected_listings = 0

    try:
        if existing_spu is None:
            # --- CREATE PATH ---
            new_spu = ProdSpuMaster(
                spu_code=spu_code,
                spu_name=req.spu_name.strip(),
                standard_title=req.standard_title.strip(),
                category_path=category_path,
                skin_contact_type=req.skin_contact_type,
                origin_type=req.origin_type,
                craft_complexity_tag=req.craft_complexity_tag,
                exec_standard=req.exec_standard.strip(),
                safety_category=req.safety_category,
                qc_report_url=req.qc_report_url,
                customs_decl_url=req.customs_decl_url,
                hangtag_img_url=req.hangtag_img_url,
                fabric_composition_json=(
                    req.fabric_composition_json if req.fabric_composition_json is not None else []
                ),
                size_table_json=req.size_table_json,
                care_and_selling_json=req.care_and_selling_json,
                primary_supplier_id=req.primary_supplier_id,
                default_ship_window=req.default_ship_window,
                master_status="DRAFT",
                created_by=user_ctx.user_id,
                updated_by=user_ctx.user_id,
            )
            session.add(new_spu)
            await session.flush()

            created_skus: list[ProdSkuMaster] = []
            for s_in in req.skus:
                sku_row = ProdSkuMaster(
                    spu_id=new_spu.id,
                    spu_code=spu_code,
                    skc_color_code=s_in.skc_color_code.strip(),
                    color_name=s_in.color_name.strip(),
                    size_code=s_in.size_code.strip().upper(),
                    sku_code=s_in.sku_code.strip().upper(),
                    stock_stage_type=s_in.stock_stage_type,
                    oversell_factor_k=quantize_money(s_in.oversell_factor_k),
                    safety_stock_threshold=s_in.safety_stock_threshold,
                    is_clearance_no_replenish=s_in.is_clearance_no_replenish,
                    tag_orig_price=quantize_money(s_in.tag_orig_price),
                    daily_sell_price=quantize_money(s_in.daily_sell_price),
                    promo_floor_price=quantize_money(s_in.promo_floor_price),
                    unit_cost_price=(
                        quantize_money(s_in.unit_cost_price)
                        if (allow_cost_write and s_in.unit_cost_price is not None)
                        else None
                    ),
                    welfare_registered=s_in.welfare_registered,
                    welfare_price=(
                        quantize_money(s_in.welfare_price) if s_in.welfare_price is not None else None
                    ),
                    welfare_valid_until=s_in.welfare_valid_until,
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
                session.add(sku_row)
                created_skus.append(sku_row)
            await session.flush()

            audit_row = await write_audit_log(
                session,
                module_code="M02_PRODUCT_MASTER",
                action_code="SPU_CREATED",
                entity_type="prod_spu_master",
                entity_id=new_spu.spu_code,
                before_snapshot={},
                after_snapshot={
                    "spu": serialize_audit_snapshot(new_spu),
                    "sku_codes": [s.sku_code for s in created_skus],
                },
                user_ctx=user_ctx,
                client_ip=client_ip,
                flush=True,
            )
            await session.commit()
            await invalidate_cs_spu_card_cache(new_spu.spu_code)
            return SpuSaveValidateResponse(
                spu_id=new_spu.id,
                spu_code=new_spu.spu_code,
                master_version=new_spu.version,
                version=new_spu.version,
                sku_count=len(created_skus),
                master_status=new_spu.master_status,
                validation_passed=True,
                downstream_recheck_triggered=False,
                affected_listing_count=0,
                audit_log_id=audit_row.id,
                skus=[_sku_to_dto(s) for s in created_skus],
            )

        # --- UPDATE PATH ---
        if req.version is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "编辑商品主数据时必须传入乐观锁 version")
        assert_version_match(
            existing_spu,
            req.version,
            entity_type="prod_spu_master",
            entity_id=existing_spu.spu_code,
        )

        before_snapshot = serialize_audit_snapshot(existing_spu)
        existing_skus = (
            await session.execute(
                select(ProdSkuMaster).where(
                    ProdSkuMaster.spu_id == existing_spu.id,
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        existing_sku_map = {s.sku_code: s for s in existing_skus}

        # Detect whether key downstream attributes changed on an active SPU (RULE-009)
        effective_fabric_comp = (
            req.fabric_composition_json
            if req.fabric_composition_json is not None
            else list(existing_spu.fabric_composition_json or [])
        )
        key_attr_changed = (
            existing_spu.fabric_composition_json != effective_fabric_comp
            or existing_spu.size_table_json != req.size_table_json
            or (req.standard_title.strip() and existing_spu.standard_title != req.standard_title.strip())
        )
        for s_in in req.skus:
            old_sku = existing_sku_map.get(s_in.sku_code.strip().upper())
            if old_sku is None or (
                old_sku.tag_orig_price != quantize_money(s_in.tag_orig_price)
                or old_sku.daily_sell_price != quantize_money(s_in.daily_sell_price)
                or old_sku.promo_floor_price != quantize_money(s_in.promo_floor_price)
            ):
                key_attr_changed = True

        merged_care = dict(req.care_and_selling_json)
        if "_compliance_snapshot" in (existing_spu.care_and_selling_json or {}):
            merged_care["_compliance_snapshot"] = existing_spu.care_and_selling_json["_compliance_snapshot"]

        update_vals: dict[str, Any] = {
            "spu_name": req.spu_name.strip(),
            "standard_title": req.standard_title.strip() or existing_spu.standard_title,
            "category_path": category_path,
            "skin_contact_type": req.skin_contact_type,
            "origin_type": req.origin_type,
            "craft_complexity_tag": req.craft_complexity_tag,
            "exec_standard": req.exec_standard.strip() or existing_spu.exec_standard,
            "safety_category": req.safety_category,
            "qc_report_url": req.qc_report_url if req.qc_report_url is not None else existing_spu.qc_report_url,
            "customs_decl_url": (
                req.customs_decl_url if req.customs_decl_url is not None else existing_spu.customs_decl_url
            ),
            "hangtag_img_url": (
                req.hangtag_img_url if req.hangtag_img_url is not None else existing_spu.hangtag_img_url
            ),
            "fabric_composition_json": effective_fabric_comp,
            "size_table_json": req.size_table_json,
            "care_and_selling_json": merged_care,
            "default_ship_window": req.default_ship_window,
        }
        if req.primary_supplier_id is not None:
            update_vals["primary_supplier_id"] = req.primary_supplier_id

        if existing_spu.master_status == "VALIDATED_ACTIVE" and key_attr_changed:
            downstream_triggered = True
            if existing_spu.erp_sync_status == "SYNCED":
                update_vals["erp_sync_status"] = "PENDING_CONFIRM"

        updated_spu = await update_with_version(
            session,
            ProdSpuMaster,
            entity_id=existing_spu.id,
            expected_version=req.version,
            values=update_vals,
            updated_by=user_ctx.user_id,
        )
        assert updated_spu is not None

        resulting_skus: list[ProdSkuMaster] = []
        for s_in in req.skus:
            code = s_in.sku_code.strip().upper()
            old_sku = existing_sku_map.get(code)
            if old_sku is not None:
                old_sku.skc_color_code = s_in.skc_color_code.strip()
                old_sku.color_name = s_in.color_name.strip()
                old_sku.size_code = s_in.size_code.strip().upper()
                old_sku.stock_stage_type = s_in.stock_stage_type
                old_sku.oversell_factor_k = quantize_money(s_in.oversell_factor_k)
                old_sku.safety_stock_threshold = s_in.safety_stock_threshold
                old_sku.is_clearance_no_replenish = s_in.is_clearance_no_replenish
                old_sku.tag_orig_price = quantize_money(s_in.tag_orig_price)
                old_sku.daily_sell_price = quantize_money(s_in.daily_sell_price)
                old_sku.promo_floor_price = quantize_money(s_in.promo_floor_price)
                # RULE-036 write protection: preserve existing unit_cost_price unless authorized role supplies new value
                if allow_cost_write and s_in.unit_cost_price is not None:
                    old_sku.unit_cost_price = quantize_money(s_in.unit_cost_price)
                old_sku.welfare_registered = s_in.welfare_registered
                old_sku.welfare_price = (
                    quantize_money(s_in.welfare_price) if s_in.welfare_price is not None else None
                )
                old_sku.welfare_valid_until = s_in.welfare_valid_until
                old_sku.updated_by = user_ctx.user_id
                resulting_skus.append(old_sku)
            else:
                new_sku = ProdSkuMaster(
                    spu_id=updated_spu.id,
                    spu_code=updated_spu.spu_code,
                    skc_color_code=s_in.skc_color_code.strip(),
                    color_name=s_in.color_name.strip(),
                    size_code=s_in.size_code.strip().upper(),
                    sku_code=code,
                    stock_stage_type=s_in.stock_stage_type,
                    oversell_factor_k=quantize_money(s_in.oversell_factor_k),
                    safety_stock_threshold=s_in.safety_stock_threshold,
                    is_clearance_no_replenish=s_in.is_clearance_no_replenish,
                    tag_orig_price=quantize_money(s_in.tag_orig_price),
                    daily_sell_price=quantize_money(s_in.daily_sell_price),
                    promo_floor_price=quantize_money(s_in.promo_floor_price),
                    unit_cost_price=(
                        quantize_money(s_in.unit_cost_price)
                        if (allow_cost_write and s_in.unit_cost_price is not None)
                        else None
                    ),
                    welfare_registered=s_in.welfare_registered,
                    welfare_price=(
                        quantize_money(s_in.welfare_price) if s_in.welfare_price is not None else None
                    ),
                    welfare_valid_until=s_in.welfare_valid_until,
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
                session.add(new_sku)
                resulting_skus.append(new_sku)
        await session.flush()

        if downstream_triggered:
            affected_listings = await _trigger_downstream_listing_recheck(
                session,
                updated_spu,
                reason="已生效主数据修改关键属性(成分/尺码表/基准价格)，触发下游草稿与巡检重检",
                actor_id=user_ctx.user_id,
            )

        audit_row = await write_audit_log(
            session,
            module_code="M02_PRODUCT_MASTER",
            action_code="SPU_UPDATED",
            entity_type="prod_spu_master",
            entity_id=updated_spu.spu_code,
            before_snapshot=before_snapshot,
            after_snapshot={
                "spu": serialize_audit_snapshot(updated_spu),
                "downstream_recheck_triggered": downstream_triggered,
                "affected_listing_count": affected_listings,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await invalidate_cs_spu_card_cache(updated_spu.spu_code)

        return SpuSaveValidateResponse(
            spu_id=updated_spu.id,
            spu_code=updated_spu.spu_code,
            master_version=updated_spu.version,
            version=updated_spu.version,
            sku_count=len(resulting_skus),
            master_status=updated_spu.master_status,
            validation_passed=True,
            downstream_recheck_triggered=downstream_triggered,
            affected_listing_count=affected_listings,
            audit_log_id=audit_row.id,
            skus=[_sku_to_dto(s) for s in resulting_skus],
        )
    except IntegrityError as exc:
        await session.rollback()
        raise BizError(
            ErrorCode.DUPLICATE_SPU_OR_SKU,
            "货号或SKU编码唯一约束冲突，已拦截保存",
        ) from exc


def _parse_decimal_cell(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        return quantize_money(Decimal(s))
    except (InvalidOperation, ValueError):
        return None


async def batch_import_spus_from_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    file_bytes: bytes,
    *,
    client_ip: str = "",
) -> SpuBatchImportResponse:
    """Parse `.xlsx` product master sheet with Spec 07 Ch4 row/col errors & atomic 40902 check."""
    try:
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        ws = wb.active
        if ws is None:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "Excel 工作簿不包含任何有效工作表")
        all_rows = list(ws.iter_rows(values_only=True))
        wb.close()
    except BizError:
        raise
    except Exception as exc:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"无法解析 Excel 文件（请上传标准 .xlsx 模板）: {type(exc).__name__}",
        ) from exc

    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "Excel 模板至少须包含表头与1行商品数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _EXCEL_HEADER_ALIASES.get(hdr.lower()) or _EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    missing_cols = [c for c in _REQUIRED_EXCEL_FIELDS if c not in col_map]
    if missing_cols:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"Excel 模板缺少必需列: {', '.join(missing_cols)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing_cols
                ]
            },
        )

    errors: list[ExcelRowError] = []
    duplicate_errors: list[ExcelRowError] = []
    parsed_rows: list[dict[str, Any]] = []
    file_sku_seen: set[str] = set()
    file_spu_color_size_seen: set[tuple[str, str, str]] = set()

    def _cell(row: tuple[Any, ...], key: str) -> Any:
        pos = col_map.get(key)
        if pos is None or pos >= len(row):
            return None
        return row[pos]

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        spu_code = str(_cell(row, "spu_code") or "").strip().upper()
        spu_name = str(_cell(row, "spu_name") or "").strip()
        category_path = str(_cell(row, "category_path") or "").strip()
        skc_color_code = str(_cell(row, "skc_color_code") or "").strip()
        color_name = str(_cell(row, "color_name") or "").strip()
        size_code = str(_cell(row, "size_code") or "").strip().upper()
        sku_code = str(_cell(row, "sku_code") or "").strip().upper()

        if not SPU_CODE_RE.match(spu_code):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=spu_code,
                    error_msg="货号格式不规范（须为6~32位大写字母/数字/连字符）",
                )
            )
        if not spu_name:
            errors.append(
                ExcelRowError(row_index=row_idx, column_name="spu_name", raw_value="", error_msg="款名不能为空")
            )
        if not category_path:
            errors.append(
                ExcelRowError(
                    row_index=row_idx, column_name="category_path", raw_value="", error_msg="类目不能为空"
                )
            )
        if not skc_color_code:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="skc_color_code",
                    raw_value="",
                    error_msg="SKC颜色编码不能为空",
                )
            )
        if not color_name:
            errors.append(
                ExcelRowError(
                    row_index=row_idx, column_name="color_name", raw_value="", error_msg="标准颜色名不能为空"
                )
            )
        if not size_code:
            errors.append(
                ExcelRowError(
                    row_index=row_idx, column_name="size_code", raw_value="", error_msg="尺码编码不能为空"
                )
            )
        elif spu_code and skc_color_code:
            cs_tuple = (spu_code, skc_color_code, size_code)
            if cs_tuple in file_spu_color_size_seen:
                duplicate_errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="size_code",
                        raw_value=f"{skc_color_code}/{size_code}",
                        error_msg=f"同一货号({spu_code})下颜色尺码组合重复: SKC={skc_color_code}, 尺码={size_code}",
                    )
                )
            else:
                file_spu_color_size_seen.add(cs_tuple)
        if not SKU_CODE_RE.match(sku_code):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="sku_code",
                    raw_value=sku_code,
                    error_msg="SKU编码格式不规范（须为6~48位大写字母/数字/连字符）",
                )
            )
        elif sku_code in file_sku_seen:
            duplicate_errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="sku_code",
                    raw_value=sku_code,
                    error_msg=f"文件内存在重复SKU编码: {sku_code}",
                )
            )
        else:
            file_sku_seen.add(sku_code)

        tag_price = _parse_decimal_cell(_cell(row, "tag_orig_price"))
        sell_price = _parse_decimal_cell(_cell(row, "daily_sell_price"))
        promo_price = _parse_decimal_cell(_cell(row, "promo_floor_price"))
        cost_price = _parse_decimal_cell(_cell(row, "unit_cost_price"))

        if tag_price is None or tag_price <= Decimal("0"):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="tag_orig_price",
                    raw_value=str(_cell(row, "tag_orig_price") or ""),
                    error_msg="吊牌原价须为大于0的精确数值",
                )
            )
        if sell_price is None or sell_price <= Decimal("0"):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="daily_sell_price",
                    raw_value=str(_cell(row, "daily_sell_price") or ""),
                    error_msg="日常售卖价须为大于0的精确数值",
                )
            )
        elif tag_price is not None and sell_price > tag_price:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="daily_sell_price",
                    raw_value=str(sell_price),
                    error_msg="日常售卖价不得高于吊牌原价",
                )
            )
        if promo_price is None or promo_price <= Decimal("0"):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="promo_floor_price",
                    raw_value=str(_cell(row, "promo_floor_price") or ""),
                    error_msg="大促底价须为大于0的精确数值",
                )
            )
        elif sell_price is not None and promo_price > sell_price:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="promo_floor_price",
                    raw_value=str(promo_price),
                    error_msg="大促底价不得高于日常售卖价",
                )
            )

        skin_type = str(_cell(row, "skin_contact_type") or "NON_DIRECT").strip().upper()
        if skin_type not in ("INFANT", "DIRECT_SKIN", "NON_DIRECT"):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="skin_contact_type",
                    raw_value=skin_type,
                    error_msg="贴身属性枚举非法（仅允许 INFANT/DIRECT_SKIN/NON_DIRECT）",
                )
            )
        origin_type = str(_cell(row, "origin_type") or "DOMESTIC").strip().upper()
        if origin_type not in ("DOMESTIC", "IMPORTED"):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="origin_type",
                    raw_value=origin_type,
                    error_msg="产地属性枚举非法（仅允许 DOMESTIC/IMPORTED）",
                )
            )

        size_table_raw = _cell(row, "size_table_json")
        size_table: dict[str, Any] = {"sizes": [size_code]}
        if size_table_raw and str(size_table_raw).strip():
            try:
                parsed_st = json.loads(str(size_table_raw))
                if isinstance(parsed_st, dict):
                    size_table = parsed_st
            except json.JSONDecodeError:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="size_table_json",
                        raw_value=str(size_table_raw)[:60],
                        error_msg="尺码表字段须为合法JSON对象",
                    )
                )

        parsed_rows.append(
            {
                "row_index": row_idx,
                "spu_code": spu_code,
                "spu_name": spu_name,
                "standard_title": str(_cell(row, "standard_title") or "").strip(),
                "category_path": category_path,
                "skin_contact_type": skin_type,
                "origin_type": origin_type,
                "skc_color_code": skc_color_code,
                "color_name": color_name,
                "size_code": size_code,
                "sku_code": sku_code,
                "tag_orig_price": tag_price,
                "daily_sell_price": sell_price,
                "promo_floor_price": promo_price,
                "unit_cost_price": cost_price,
                "size_table_json": size_table,
            }
        )

    if not parsed_rows:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "Excel 文件中未发现有效数据行")

    # Database duplicate check for SPU & SKU codes (TC-008 -> 409 / 40902)
    all_spu_codes = sorted({r["spu_code"] for r in parsed_rows if r["spu_code"]})
    all_sku_codes = sorted({r["sku_code"] for r in parsed_rows if r["sku_code"]})

    existing_spu_codes = set(
        (
            await session.execute(
                select(ProdSpuMaster.spu_code).where(ProdSpuMaster.spu_code.in_(all_spu_codes))
            )
        )
        .scalars()
        .all()
    )
    existing_sku_codes = set(
        (
            await session.execute(
                select(ProdSkuMaster.sku_code).where(ProdSkuMaster.sku_code.in_(all_sku_codes))
            )
        )
        .scalars()
        .all()
    )
    for item in parsed_rows:
        if item["sku_code"] in existing_sku_codes:
            duplicate_errors.append(
                ExcelRowError(
                    row_index=item["row_index"],
                    column_name="sku_code",
                    raw_value=item["sku_code"],
                    error_msg=f"SKU编码 {item['sku_code']} 在历史库中已存在，禁止覆写已有主数据",
                )
            )
        if item["spu_code"] in existing_spu_codes:
            duplicate_errors.append(
                ExcelRowError(
                    row_index=item["row_index"],
                    column_name="spu_code",
                    raw_value=item["spu_code"],
                    error_msg=f"货号 {item['spu_code']} 在历史库中已存在，禁止批量导入覆写",
                )
            )

    if duplicate_errors:
        raise BizError(
            ErrorCode.DUPLICATE_SPU_OR_SKU,
            f"批量导入检测到 {len(duplicate_errors)} 处重复货号/SKU编码，已整批拦截保护历史主数据",
            data={"errors": [e.model_dump() for e in duplicate_errors]},
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"Excel 数据校验失败，共 {len(errors)} 处错误",
            data={"errors": [e.model_dump() for e in errors]},
        )

    allow_cost_write = can_view_cost(user_ctx)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in parsed_rows:
        grouped.setdefault(item["spu_code"], []).append(item)

    imported_spus: list[str] = []
    imported_sku_cnt = 0

    try:
        for code, rows_for_spu in grouped.items():
            first = rows_for_spu[0]
            spu_obj = ProdSpuMaster(
                spu_code=code,
                spu_name=first["spu_name"],
                standard_title=first["standard_title"],
                category_path=first["category_path"],
                skin_contact_type=first["skin_contact_type"],
                origin_type=first["origin_type"],
                size_table_json=first["size_table_json"],
                master_status="DRAFT",
                created_by=user_ctx.user_id,
                updated_by=user_ctx.user_id,
            )
            session.add(spu_obj)
            await session.flush()
            imported_spus.append(code)

            for r in rows_for_spu:
                sku_obj = ProdSkuMaster(
                    spu_id=spu_obj.id,
                    spu_code=code,
                    skc_color_code=r["skc_color_code"],
                    color_name=r["color_name"],
                    size_code=r["size_code"],
                    sku_code=r["sku_code"],
                    tag_orig_price=r["tag_orig_price"],
                    daily_sell_price=r["daily_sell_price"],
                    promo_floor_price=r["promo_floor_price"],
                    unit_cost_price=r["unit_cost_price"] if allow_cost_write else None,
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
                session.add(sku_obj)
                imported_sku_cnt += 1

        await session.flush()
        await write_audit_log(
            session,
            module_code="M02_PRODUCT_MASTER",
            action_code="SPU_BATCH_IMPORTED",
            entity_type="prod_spu_master",
            entity_id=",".join(imported_spus[:5])[:64],
            before_snapshot={},
            after_snapshot={
                "imported_spu_count": len(imported_spus),
                "imported_sku_count": imported_sku_cnt,
                "spu_codes": imported_spus,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await invalidate_cs_spu_card_cache(imported_spus)
    except IntegrityError as exc:
        await session.rollback()
        raise BizError(
            ErrorCode.DUPLICATE_SPU_OR_SKU,
            "批量导入触发货号/SKU/颜色尺码唯一约束冲突，已整批回滚拦截",
        ) from exc

    return SpuBatchImportResponse(
        imported_spu_count=len(imported_spus),
        imported_sku_count=imported_sku_cnt,
        spu_codes=imported_spus,
        errors=[],
    )


async def validate_spu_compliance(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    spu_code: str,
    req: ComplianceValidateRequest,
    client_ip: str = "",
    ocr_engine: OcrComplianceEngine | None = None,
) -> ComplianceValidateResponse:
    """API-010: Execution standard + GB 18401 + 100.0% fiber sum + title + 10s OCR check."""
    norm_spu_code = spu_code.strip().upper()
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu_code,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"商品主数据不存在: {spu_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    expected_version = req.version if req.version is not None else spu.version
    assert_version_match(
        spu,
        expected_version,
        entity_type="prod_spu_master",
        entity_id=spu.spu_code,
    )

    effective_customs_url = (
        req.customs_decl_url if req.customs_decl_url is not None else spu.customs_decl_url
    )
    effective_qc_url = req.qc_report_url if req.qc_report_url is not None else spu.qc_report_url
    effective_hangtag_url = (
        req.hangtag_img_url if req.hangtag_img_url is not None else spu.hangtag_img_url
    )
    effective_title = (
        req.standard_title.strip()
        if req.standard_title is not None
        else (spu.standard_title or spu.spu_name)
    )
    effective_comp = (
        req.fabric_composition_json
        if req.fabric_composition_json is not None
        else list(spu.fabric_composition_json or [])
    )

    # Gate 1: REQ-010 execution standard, deprecated replacement, GB 18401 & IMPORTED customs (42209)
    std_res = validate_exec_standard_and_safety(
        exec_standard=req.exec_standard,
        safety_category=req.safety_category,
        skin_contact_type=spu.skin_contact_type,
        origin_type=spu.origin_type,
        customs_decl_url=effective_customs_url,
    )
    if not std_res.passed:
        raise BizError(
            ErrorCode.SAFETY_CLASS_OR_STD_INVALID,
            "；".join(std_res.violations),
            data={
                "spu_code": spu.spu_code,
                "std_check_status": "FAIL",
                "violations": std_res.violations,
                "recommended_replacement": std_res.recommended_replacement,
            },
        )

    # Gate 2: REQ-011 GB/T 29862 fiber naming, exact 100.0% Decimal sum & title anti-fraud (42210)
    comp_res = validate_composition_and_title(
        fabric_composition=effective_comp,
        standard_title=effective_title,
    )
    if not comp_res.passed:
        raise BizError(
            ErrorCode.FABRIC_COMPOSITION_OR_TITLE_INVALID,
            "；".join(comp_res.violations),
            data={
                "spu_code": spu.spu_code,
                "std_check_status": "PASS",
                "comp_check_status": "FAIL",
                "violations": comp_res.violations,
                "forbidden_words_hit": comp_res.forbidden_words_hit,
                "unverified_material_words": comp_res.unverified_material_words,
                "normalized_title_suggestion": comp_res.normalized_title_suggestion,
            },
        )

    # Gate 3: Hangtag OCR cross-check wrapped in strict 10s circuit breaker (REQ-005)
    engine = ocr_engine if ocr_engine is not None else OcrComplianceEngine()
    ocr_res = await engine.verify_hangtag(
        hangtag_img_url=effective_hangtag_url,
        entered_composition=comp_res.normalized_composition,
        hangtag_ocr_text=req.hangtag_ocr_text,
    )
    if ocr_res.ocr_diff_warnings:
        raise BizError(
            ErrorCode.FABRIC_COMPOSITION_OR_TITLE_INVALID,
            "吊牌实拍图OCR识别成分与录入成分不一致，禁止生效",
            data={
                "spu_code": spu.spu_code,
                "std_check_status": "PASS",
                "comp_check_status": "FAIL",
                "ocr_diff_warnings": ocr_res.ocr_diff_warnings,
                "extracted_parts": ocr_res.extracted_parts,
            },
        )

    before_snapshot = serialize_audit_snapshot(spu)
    key_changed = (
        spu.fabric_composition_json != comp_res.normalized_composition
        or spu.standard_title != effective_title
    )
    downstream_triggered = spu.master_status == "VALIDATED_ACTIVE" and key_changed
    affected_listings = 0

    new_care_json = dict(spu.care_and_selling_json or {})
    new_care_json["_compliance_snapshot"] = {
        "std_check_status": "PASS",
        "comp_check_status": "PASS",
        "degraded_to_manual": ocr_res.degraded_to_manual,
        "degraded_reason": ocr_res.degraded_reason,
        "ocr_diff_warnings": [],
        "forbidden_words_hit": [],
        "normalized_title_suggestion": comp_res.normalized_title_suggestion,
        "verified_at": to_shanghai_iso(datetime.now(SHANGHAI_TZ)),
    }
    next_master_status = "VALIDATED_ACTIVE" if req.manual_confirm else spu.master_status

    updated_spu = await update_with_version(
        session,
        ProdSpuMaster,
        entity_id=spu.id,
        expected_version=expected_version,
        values={
            "exec_standard": std_res.normalized_standard,
            "safety_category": req.safety_category,
            "qc_report_url": effective_qc_url,
            "customs_decl_url": effective_customs_url,
            "hangtag_img_url": effective_hangtag_url,
            "standard_title": effective_title,
            "fabric_composition_json": comp_res.normalized_composition,
            "care_and_selling_json": new_care_json,
            "master_status": next_master_status,
        },
        updated_by=user_ctx.user_id,
    )
    assert updated_spu is not None

    if downstream_triggered:
        affected_listings = await _trigger_downstream_listing_recheck(
            session,
            updated_spu,
            reason="合规校验更新已生效主数据成分/标题，触发下游草稿重检",
            actor_id=user_ctx.user_id,
        )

    audit_row = await write_audit_log(
        session,
        module_code="M02_PRODUCT_COMPLIANCE",
        action_code="SPU_COMPLIANCE_VALIDATED",
        entity_type="prod_spu_master",
        entity_id=updated_spu.spu_code,
        before_snapshot=before_snapshot,
        after_snapshot={
            "spu": serialize_audit_snapshot(updated_spu),
            "degraded_to_manual": ocr_res.degraded_to_manual,
            "downstream_recheck_triggered": downstream_triggered,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    await invalidate_cs_spu_card_cache(updated_spu.spu_code)

    return ComplianceValidateResponse(
        spu_code=updated_spu.spu_code,
        master_status=updated_spu.master_status,
        std_check_status="PASS",
        comp_check_status="PASS",
        degraded_to_manual=ocr_res.degraded_to_manual,
        degraded_reason=ocr_res.degraded_reason,
        manual_checklist=list(ocr_res.manual_checklist),
        ocr_diff_warnings=[],
        forbidden_words_hit=[],
        normalized_title_suggestion=comp_res.normalized_title_suggestion,
        downstream_recheck_triggered=downstream_triggered,
        affected_listing_count=affected_listings,
        new_version=updated_spu.version,
        version=updated_spu.version,
        audit_log_id=audit_row.id,
    )
