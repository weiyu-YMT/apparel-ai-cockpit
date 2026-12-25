"""Business service for DEV-018 API-026: 3-stage sellable inventory engine & abnormal reporting.

Enforces:
- REQ-036 / RULE-026: 3 exact formulas, pure Decimal, negative pool clamped to 0 externally.
- Redline #4: `po_unarrived_qty` strictly sums `APPROVED`/`ORDERED`/`PARTIAL_INBOUND` POs ONLY
  (never `RISK_INTERCEPTED`!).
- REQ-037 / RULE-027: `CHK-006` (`MEDIUM`) low-stock alert to 采购+运营主管+总经理; clearance exempt.
- 30s Redis debounce (`lock:inv:recalc_debounce`), `SUBMIT_ABNORMAL_REPORT` (`422 / 42217`),
  optimistic lock (`40901`), post-commit `cs:spu_card:{spu_code}` invalidation, Excel/CSV import.
"""

from __future__ import annotations

import csv
import io
import logging
import uuid
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import load_workbook
from redis.asyncio import Redis
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.config import get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.redis_client import get_redis
from app.core.security import UserContext
from app.models.channel import OpsChannelInventorySnap
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.inventory_engine import (
    DEFAULT_OVERSELL_FACTOR,
    DEFAULT_SAFETY_THRESHOLD,
    ELIGIBLE_IN_TRANSIT_PO_STATUSES,
    AllocMode,
    StockStageType,
    calc_sku_inventory,
)
from app.rules.rule_loader import RuleLoader
from app.rules.shop_health_engine import (
    Chk048Thresholds,
    is_past_report_cutoff,
    parse_chk048_params,
)
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.inventory_orders import (
    AbnormalReportStatus,
    InventoryExcelImportResponse,
    InventoryFactorInput,
    InventoryFormulaInspectCard,
    InventoryRecalcAndReportRequest,
    InventoryRecalcAndReportResponse,
    InventorySnapshotItem,
)
from app.schemas.product import ExcelRowError
from app.services.cs_service import invalidate_cs_spu_card_cache

logger = logging.getLogger(__name__)

INVENTORY_RECALC_DEBOUNCE_KEY = "lock:inv:recalc_debounce"
INVENTORY_RECALC_DEBOUNCE_SEC = 30

_INV_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "sku": "sku_code",
    "stock_stage_type": "stock_stage_type",
    "货品阶段": "stock_stage_type",
    "阶段": "stock_stage_type",
    "oversell_factor_k": "oversell_factor_k",
    "放大系数": "oversell_factor_k",
    "系数k": "oversell_factor_k",
    "safety_stock_threshold": "safety_stock_threshold",
    "安全库存": "safety_stock_threshold",
    "po_unarrived_qty": "po_unarrived_qty",
    "采购在途": "po_unarrived_qty",
    "采购未入库": "po_unarrived_qty",
    "new_inbound_total_qty": "new_inbound_total_qty",
    "新品入库": "new_inbound_total_qty",
    "shipped_order_qty": "shipped_order_qty",
    "已发货": "shipped_order_qty",
    "unshipped_valid_order_qty": "unshipped_valid_order_qty",
    "未发订单": "unshipped_valid_order_qty",
    "订单": "unshipped_valid_order_qty",
    "return_in_transit_qty": "return_in_transit_qty",
    "销退在途": "return_in_transit_qty",
    "return_in_warehouse_qty": "return_in_warehouse_qty",
    "销退在仓": "return_in_warehouse_qty",
    "defect_frozen_qty": "defect_frozen_qty",
    "次品冻结": "defect_frozen_qty",
}

_VALID_STAGE_TYPES: frozenset[str] = frozenset(
    {"PURCHASE_UNARRIVED", "NEW_INBOUND", "OLD_RETURN_STOCK"}
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


async def _load_po_in_transit_by_sku(
    session: AsyncSession,
    sku_codes: list[str],
) -> tuple[dict[str, int], dict[str, int]]:
    """Aggregate eligible vs RISK_INTERCEPTED PO quantities per SKU (Redline #4!).

    Returns `(eligible_po_unarrived_map, excluded_intercepted_po_map)`:
    - Eligible: ONLY `po_status IN ('APPROVED', 'ORDERED', 'PARTIAL_INBOUND')`, minus net inbound good qty.
    - Intercepted: `po_status == 'RISK_INTERCEPTED'` tracked purely for formula-card transparency (NEVER added!).
    """
    if not sku_codes:
        return {}, {}
    sku_set = set(sku_codes)

    po_rows = (
        await session.execute(
            select(ProcPurchaseOrder).where(
                ProcPurchaseOrder.is_deleted.is_(False),
                ProcPurchaseOrder.po_status.in_(
                    (*ELIGIBLE_IN_TRANSIT_PO_STATUSES, "RISK_INTERCEPTED")
                ),
            )
        )
    ).scalars().all()

    eligible_po_ids = [
        po.id for po in po_rows if po.po_status in ELIGIBLE_IN_TRANSIT_PO_STATUSES
    ]
    inbound_map: dict[tuple[int, str], int] = {}
    if eligible_po_ids:
        inb_rows = (
            await session.execute(
                select(
                    ProcPurchaseInboundDiff.po_id,
                    ProcPurchaseInboundDiff.sku_code,
                    func.sum(
                        ProcPurchaseInboundDiff.warehouse_inbound_good_qty
                        - ProcPurchaseInboundDiff.purchase_return_out_qty
                    ),
                )
                .where(
                    ProcPurchaseInboundDiff.is_deleted.is_(False),
                    ProcPurchaseInboundDiff.po_id.in_(eligible_po_ids),
                    ProcPurchaseInboundDiff.sku_code.in_(sku_codes),
                )
                .group_by(ProcPurchaseInboundDiff.po_id, ProcPurchaseInboundDiff.sku_code)
            )
        ).all()
        for po_id, s_code, net_in in inb_rows:
            inbound_map[(int(po_id), str(s_code))] = max(int(net_in or 0), 0)

    eligible_totals: dict[str, int] = {}
    intercepted_totals: dict[str, int] = {}

    for po in po_rows:
        lines = po.sku_order_lines_json or []
        if not isinstance(lines, list):
            continue
        for line in lines:
            if not isinstance(line, dict):
                continue
            code = str(line.get("sku_code") or "").strip().upper()
            if code not in sku_set:
                continue
            qty_raw = line.get("manual_qty")
            if qty_raw is None:
                qty_raw = line.get("ordered_qty")
            if qty_raw is None:
                qty_raw = line.get("qty")
            try:
                ordered_qty = max(int(qty_raw or 0), 0)
            except (TypeError, ValueError):
                ordered_qty = 0

            if po.po_status in ELIGIBLE_IN_TRANSIT_PO_STATUSES:
                already_in = inbound_map.get((po.id, code), 0)
                unarrived = max(ordered_qty - already_in, 0)
                eligible_totals[code] = eligible_totals.get(code, 0) + unarrived
            elif po.po_status == "RISK_INTERCEPTED":
                intercepted_totals[code] = intercepted_totals.get(code, 0) + ordered_qty

    return eligible_totals, intercepted_totals


async def _load_inventory_rule_params(
    session: AsyncSession,
) -> tuple[Decimal, AllocMode, dict[str, Any] | None, int]:
    """Read EMP-004 (factor k, alloc_mode, channel_weights) & CHK-006 (min_safety_stock_qty)."""
    cfg = get_settings()
    emp004 = await RuleLoader.get_rule(session, "EMP-004")
    chk006 = await RuleLoader.get_rule(session, "CHK-006")

    global_k = (
        emp004.get_decimal("oversell_factor", DEFAULT_OVERSELL_FACTOR)
        if emp004
        else DEFAULT_OVERSELL_FACTOR
    )
    raw_mode = (
        str(emp004.threshold_params.get("alloc_mode") or cfg.INVENTORY_CHANNEL_ALLOC_MODE)
        if emp004
        else cfg.INVENTORY_CHANNEL_ALLOC_MODE
    )
    alloc_mode: AllocMode = (
        raw_mode  # type: ignore[assignment]
        if raw_mode in ("SHARED_POOL", "QUOTA_SPLIT", "SHARED_POOL_QUOTA")
        else "QUOTA_SPLIT"
    )
    raw_weights = (
        emp004.threshold_params.get("channel_weights")
        if emp004 and isinstance(emp004.threshold_params.get("channel_weights"), dict)
        else None
    )
    global_safety = (
        chk006.get_int("min_safety_stock_qty", DEFAULT_SAFETY_THRESHOLD)
        if chk006
        else DEFAULT_SAFETY_THRESHOLD
    )
    return global_k, alloc_mode, raw_weights, global_safety


def _resolve_sku_factor_k(sku: ProdSkuMaster, global_k: Decimal) -> Decimal:
    """Resolve effective k: per-SKU custom value if modified from 3.00, else EMP-004 rule value."""
    sku_k = Decimal(str(sku.oversell_factor_k))
    if sku_k != DEFAULT_OVERSELL_FACTOR:
        return sku_k
    return global_k


def _resolve_sku_safety(sku: ProdSkuMaster, global_safety: int) -> int:
    """Resolve per-SKU safety threshold if customized from default 15, else CHK-006 rule value."""
    if sku.safety_stock_threshold != DEFAULT_SAFETY_THRESHOLD:
        return int(sku.safety_stock_threshold)
    return global_safety


def _build_snapshot_dto(
    sku: ProdSkuMaster,
    spu: ProdSpuMaster,
    snap: OpsChannelInventorySnap | None,
    *,
    alloc_mode: AllocMode,
    global_k: Decimal,
    raw_weights: dict[str, Any] | None,
    global_safety: int,
    chk006_ticket_no: str | None = None,
) -> InventorySnapshotItem:
    stage: StockStageType = (
        sku.stock_stage_type  # type: ignore[assignment]
        if sku.stock_stage_type in _VALID_STAGE_TYPES
        else "PURCHASE_UNARRIVED"
    )
    eff_k = _resolve_sku_factor_k(sku, global_k)
    eff_safety = _resolve_sku_safety(sku, global_safety)
    clearance = spu.master_status == "ARCHIVED"

    outcome = calc_sku_inventory(
        stage_type=stage,
        factor_k=eff_k,
        po_unarrived_qty=snap.po_unarrived_qty if snap else 0,
        new_inbound_total_qty=snap.new_inbound_total_qty if snap else 0,
        shipped_order_qty=snap.shipped_order_qty if snap else 0,
        unshipped_valid_order_qty=snap.unshipped_valid_order_qty if snap else 0,
        return_in_transit_qty=snap.return_in_transit_qty if snap else 0,
        return_in_warehouse_qty=snap.return_in_warehouse_qty if snap else 0,
        safety_stock_threshold=eff_safety,
        alloc_mode=alloc_mode,
        channel_weights=raw_weights,
        clearance_exempt=clearance,
    )
    raw_status = snap.abnormal_stock_report_status if snap else "NORMAL"
    ab_status: AbnormalReportStatus = (
        raw_status  # type: ignore[assignment]
        if raw_status in ("NORMAL", "NEED_REPORT", "REPORTED", "UNREPORTED_ALERT")
        else "NORMAL"
    )
    buckets_raw = snap.overdue_order_buckets_json if snap and isinstance(snap.overdue_order_buckets_json, dict) else {}
    buckets_clean = {str(k): int(v) for k, v in buckets_raw.items() if isinstance(v, (int, str)) and str(v).isdigit()}
    promo_json = (
        snap.promo_recalc_snapshot_json
        if snap and isinstance(snap.promo_recalc_snapshot_json, dict)
        else {}
    )
    ab_meta_raw = promo_json.get("abnormal_report")
    ab_meta: dict[str, Any] = ab_meta_raw if isinstance(ab_meta_raw, dict) else {}

    return InventorySnapshotItem(
        snap_id=snap.id if snap else None,
        sku_id=sku.id,
        spu_id=spu.id,
        spu_code=spu.spu_code,
        spu_name=spu.spu_name,
        sku_code=sku.sku_code,
        color_name=sku.color_name,
        size_code=sku.size_code,
        stock_stage_type=stage,
        oversell_factor_k=str(outcome.factor_k),
        safety_stock_threshold=eff_safety,
        alloc_mode=alloc_mode,
        po_unarrived_qty=outcome.po_unarrived_qty,
        new_inbound_total_qty=outcome.new_inbound_total_qty,
        shipped_order_qty=outcome.shipped_order_qty,
        unshipped_valid_order_qty=outcome.unshipped_valid_order_qty,
        return_in_transit_qty=outcome.return_in_transit_qty,
        return_in_warehouse_qty=outcome.return_in_warehouse_qty,
        defect_frozen_qty=snap.defect_frozen_qty if snap else 0,
        applied_formula_desc=(
            snap.applied_formula_desc
            if (snap and snap.applied_formula_desc)
            else outcome.applied_formula_desc
        ),
        raw_sellable_pool_qty=snap.raw_sellable_pool_qty if snap else outcome.raw_sellable_pool_qty,
        sellable_total_qty=outcome.sellable_total_qty,
        channel_sellable_json=(
            {str(k): max(int(v), 0) for k, v in snap.channel_sellable_json.items()}
            if (snap and snap.channel_sellable_json)
            else outcome.channel_sellable_json
        ),
        is_negative_pool=outcome.is_negative_pool,
        is_low_stock=outcome.is_low_stock,
        low_stock_channels=list(outcome.low_stock_channels),
        abnormal_stock_report_status=ab_status,
        chk006_ticket_no=chk006_ticket_no,
        overdue_order_buckets_json=buckets_clean,
        uv_7d_change_pct=(
            str(snap.uv_7d_change_pct)
            if (snap is not None and snap.uv_7d_change_pct is not None)
            else None
        ),
        cvr_7d_change_pct=(
            str(snap.cvr_7d_change_pct)
            if (snap is not None and snap.cvr_7d_change_pct is not None)
            else None
        ),
        refund_rate_7d=(
            str(snap.refund_rate_7d)
            if (snap is not None and snap.refund_rate_7d is not None)
            else None
        ),
        return_rate_7d=(
            str(snap.return_rate_7d)
            if (snap is not None and snap.return_rate_7d is not None)
            else None
        ),
        abnormal_report_reason=(
            str(ab_meta["abnormal_reason"]) if ab_meta.get("abnormal_reason") else None
        ),
        abnormal_disposal_plan=(
            str(ab_meta["disposal_plan"]) if ab_meta.get("disposal_plan") else None
        ),
        reported_to_gm_at=(
            str(ab_meta["reported_to_gm_at"]) if ab_meta.get("reported_to_gm_at") else None
        ),
        reported_by_name=(
            str(ab_meta["reported_by_name"]) if ab_meta.get("reported_by_name") else None
        ),
        chk048_ticket_no=(
            str(ab_meta["chk048_ticket_no"]) if ab_meta.get("chk048_ticket_no") else None
        ),
        version=snap.version if snap else 1,
        last_calc_at=to_shanghai_iso(snap.last_calc_at if snap else sku.updated_at),
    )


async def list_inventory_snapshots(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    stock_stage_type: str | None = None,
    low_stock_only: bool = False,
    negative_pool_only: bool = False,
    abnormal_status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[InventorySnapshotItem]:
    """Same-source shared inventory snapshot view for OPS and PROC (`GET /api/v1/inventory/snapshots`)."""
    global_k, alloc_mode, raw_weights, global_safety = await _load_inventory_rule_params(session)

    stmt = (
        select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
        .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
        .outerjoin(
            OpsChannelInventorySnap,
            (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
            & (OpsChannelInventorySnap.is_deleted.is_(False)),
        )
        .where(
            ProdSkuMaster.is_deleted.is_(False),
            ProdSpuMaster.is_deleted.is_(False),
        )
    )
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProdSkuMaster.sku_code.ilike(kw),
                ProdSkuMaster.spu_code.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
            )
        )
    if stock_stage_type and stock_stage_type in _VALID_STAGE_TYPES:
        stmt = stmt.where(ProdSkuMaster.stock_stage_type == stock_stage_type)

    rows = (
        await session.execute(
            stmt.order_by(ProdSkuMaster.updated_at.desc(), ProdSkuMaster.id.asc())
        )
    ).all()

    items: list[InventorySnapshotItem] = []
    for sku, spu, snap in rows:
        dto = _build_snapshot_dto(
            sku,
            spu,
            snap,
            alloc_mode=alloc_mode,
            global_k=global_k,
            raw_weights=raw_weights,
            global_safety=global_safety,
        )
        if low_stock_only and not dto.is_low_stock:
            continue
        if negative_pool_only and not dto.is_negative_pool:
            continue
        if abnormal_status and dto.abnormal_stock_report_status != abnormal_status:
            continue
        items.append(dto)

    # Sort: negative/low-stock risks first, then SKU code
    items.sort(key=lambda x: (not x.is_negative_pool, not x.is_low_stock, x.sku_code))
    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[InventorySnapshotItem](
        total=total,
        page=page,
        page_size=page_size,
        records=page_items,
    )


async def inspect_sku_formula(
    session: AsyncSession,
    sku_code: str,
) -> InventoryFormulaInspectCard:
    """Return single-SKU formula verification card including Redline #4 excluded PO count."""
    norm_sku = sku_code.strip().upper()
    row = (
        await session.execute(
            select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
            .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
            .outerjoin(
                OpsChannelInventorySnap,
                (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                & (OpsChannelInventorySnap.is_deleted.is_(False)),
            )
            .where(
                ProdSkuMaster.sku_code == norm_sku,
                ProdSkuMaster.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).first()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"SKU 不存在: {norm_sku}",
            http_status=404,
        )
    sku, spu, snap = row
    global_k, alloc_mode, raw_weights, global_safety = await _load_inventory_rule_params(session)
    _eligible_po, intercepted_po = await _load_po_in_transit_by_sku(session, [norm_sku])

    dto = _build_snapshot_dto(
        sku,
        spu,
        snap,
        alloc_mode=alloc_mode,
        global_k=global_k,
        raw_weights=raw_weights,
        global_safety=global_safety,
    )
    return InventoryFormulaInspectCard(
        sku_code=dto.sku_code,
        spu_code=dto.spu_code,
        spu_name=dto.spu_name,
        stock_stage_type=dto.stock_stage_type,
        oversell_factor_k=dto.oversell_factor_k,
        alloc_mode=dto.alloc_mode,
        po_unarrived_qty=dto.po_unarrived_qty,
        excluded_intercepted_po_qty=intercepted_po.get(norm_sku, 0),
        new_inbound_total_qty=dto.new_inbound_total_qty,
        shipped_order_qty=dto.shipped_order_qty,
        unshipped_valid_order_qty=dto.unshipped_valid_order_qty,
        return_in_transit_qty=dto.return_in_transit_qty,
        return_in_warehouse_qty=dto.return_in_warehouse_qty,
        raw_sellable_pool_qty=dto.raw_sellable_pool_qty,
        sellable_total_qty=dto.sellable_total_qty,
        channel_sellable_json=dto.channel_sellable_json,
        applied_formula_desc=dto.applied_formula_desc,
        safety_stock_threshold=dto.safety_stock_threshold,
        is_negative_pool=dto.is_negative_pool,
        is_low_stock=dto.is_low_stock,
        low_stock_channels=dto.low_stock_channels,
        abnormal_stock_report_status=dto.abnormal_stock_report_status,
        reported_to_gm_at=dto.reported_to_gm_at,
        chk048_ticket_no=dto.chk048_ticket_no,
        last_calc_at=dto.last_calc_at,
    )


async def _load_chk048_thresholds(session: AsyncSession) -> Chk048Thresholds:
    chk048 = await RuleLoader.get_rule(session, "CHK-048")
    return parse_chk048_params(chk048.threshold_params if chk048 else None)


async def recalculate_and_report_inventory(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: InventoryRecalcAndReportRequest,
    *,
    client_ip: str = "",
    redis_client: Redis | None = None,
    now: datetime | None = None,
) -> InventoryRecalcAndReportResponse:
    """API-026: RECALC_ALL, FORMULA_INSPECT, SUBMIT_ABNORMAL_REPORT (42217) & PATROL_UNREPORTED_1800 (CHK-048)."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    batch_no = f"INV-{current.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6].upper()}"
    global_k, alloc_mode, raw_weights, global_safety = await _load_inventory_rule_params(session)
    chk048_cfg = await _load_chk048_thresholds(session)

    # ------------------------------------------------------------------
    # Action 1: FORMULA_INSPECT (read-only verification of selected SKUs)
    # ------------------------------------------------------------------
    if req.action == "FORMULA_INSPECT":
        if not req.sku_codes:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "FORMULA_INSPECT 至少需指定 1 个 sku_code")
        norm_codes = sorted({c.strip().upper() for c in req.sku_codes if c and c.strip()})
        rows = (
            await session.execute(
                select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
                .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
                .outerjoin(
                    OpsChannelInventorySnap,
                    (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                    & (OpsChannelInventorySnap.is_deleted.is_(False)),
                )
                .where(
                    ProdSkuMaster.sku_code.in_(norm_codes),
                    ProdSkuMaster.is_deleted.is_(False),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).all()
        dtos = [
            _build_snapshot_dto(
                sku,
                spu,
                snap,
                alloc_mode=alloc_mode,
                global_k=global_k,
                raw_weights=raw_weights,
                global_safety=global_safety,
            )
            for sku, spu, snap in rows
        ]
        return InventoryRecalcAndReportResponse(
            action="FORMULA_INSPECT",
            calc_batch_no=batch_no,
            alloc_mode=alloc_mode,
            updated_sku_cnt=len(dtos),
            low_stock_alert_cnt=sum(1 for d in dtos if d.is_low_stock),
            negative_pool_cnt=sum(1 for d in dtos if d.is_negative_pool),
            sku_snapshots=dtos,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Action 2: SUBMIT_ABNORMAL_REPORT (422 / 42217 if reason or disposal_plan missing)
    # ------------------------------------------------------------------
    if req.action == "SUBMIT_ABNORMAL_REPORT":
        reason_clean = (req.abnormal_reason or "").strip()
        plan_clean = (req.disposal_plan or "").strip()
        if not reason_clean or not plan_clean:
            raise BizError(
                ErrorCode.ABNORMAL_INVENTORY_REPORT_INCOMPLETE,
                "异常库存报备缺少原因或处置方案说明",
            )
        if not req.sku_codes:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "异常库存报备必须指定至少 1 个 sku_code")

        norm_codes = sorted({c.strip().upper() for c in req.sku_codes if c and c.strip()})
        rows = (
            await session.execute(
                select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
                .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
                .join(
                    OpsChannelInventorySnap,
                    (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                    & (OpsChannelInventorySnap.is_deleted.is_(False)),
                )
                .where(
                    ProdSkuMaster.sku_code.in_(norm_codes),
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).all()
        if not rows:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"未找到可报备的库存快照记录: {', '.join(norm_codes)}",
                http_status=404,
            )

        updated_dtos: list[InventorySnapshotItem] = []
        reported_at_iso = to_shanghai_iso(current)
        reporter_label = (
            f"{user_ctx.real_name}({user_ctx.dept_code})"
            if user_ctx is not None
            else "SYSTEM"
        )
        for sku, spu, snap in rows:
            if req.version is not None and len(rows) == 1:
                assert_version_match(
                    snap,
                    req.version,
                    entity_type="ops_channel_inventory_snap",
                    entity_id=sku.sku_code,
                )
            before_snap = serialize_audit_snapshot(snap)
            merged_promo = dict(snap.promo_recalc_snapshot_json or {})
            prev_ab_meta = (
                dict(merged_promo["abnormal_report"])
                if isinstance(merged_promo.get("abnormal_report"), dict)
                else {}
            )
            prev_ab_meta.update(
                {
                    "abnormal_reason": reason_clean,
                    "disposal_plan": plan_clean,
                    "reported_to_gm_at": reported_at_iso,
                    "reported_by_id": actor_id,
                    "reported_by_name": reporter_label,
                    "previous_status": snap.abnormal_stock_report_status,
                }
            )
            merged_promo["abnormal_report"] = prev_ab_meta
            updated_snap = await update_with_version(
                session,
                OpsChannelInventorySnap,
                entity_id=snap.id,
                expected_version=snap.version,
                values={
                    "abnormal_stock_report_status": "REPORTED",
                    "promo_recalc_snapshot_json": merged_promo,
                },
                updated_by=actor_id,
            )
            assert updated_snap is not None
            await write_audit_log(
                session,
                module_code="M04_INVENTORY",
                action_code="SUBMIT_ABNORMAL_STOCK_REPORT",
                entity_type="ops_channel_inventory_snap",
                entity_id=sku.sku_code,
                before_snapshot=before_snap,
                after_snapshot={
                    "sku_code": sku.sku_code,
                    "abnormal_stock_report_status": "REPORTED",
                    "abnormal_reason": reason_clean,
                    "disposal_plan": plan_clean,
                    "reported_to_gm_at": reported_at_iso,
                    "reported_by_name": reporter_label,
                    "raw_sellable_pool_qty": updated_snap.raw_sellable_pool_qty,
                },
                user_ctx=user_ctx,
                operator_id=actor_id,
                client_ip=client_ip,
                flush=True,
            )
            updated_dtos.append(
                _build_snapshot_dto(
                    sku,
                    spu,
                    updated_snap,
                    alloc_mode=alloc_mode,
                    global_k=global_k,
                    raw_weights=raw_weights,
                    global_safety=global_safety,
                )
            )

        audit_row = await write_audit_log(
            session,
            module_code="M04_INVENTORY",
            action_code="BATCH_ABNORMAL_STOCK_REPORT",
            entity_type="ops_channel_inventory_snap",
            entity_id=batch_no[:64],
            before_snapshot={},
            after_snapshot={
                "sku_codes": [d.sku_code for d in updated_dtos],
                "abnormal_reason": reason_clean,
                "disposal_plan": plan_clean,
                "reported_to_gm_at": reported_at_iso,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return InventoryRecalcAndReportResponse(
            action="SUBMIT_ABNORMAL_REPORT",
            calc_batch_no=batch_no,
            alloc_mode=alloc_mode,
            updated_sku_cnt=len(updated_dtos),
            low_stock_alert_cnt=sum(1 for d in updated_dtos if d.is_low_stock),
            negative_pool_cnt=sum(1 for d in updated_dtos if d.is_negative_pool),
            cutoff_hhmm=chk048_cfg.report_deadline_hhmm,
            cutoff_reached=is_past_report_cutoff(current, chk048_cfg.report_deadline_hhmm),
            sku_snapshots=updated_dtos,
            audit_log_id=audit_row.id,
            operated_at=reported_at_iso,
        )

    # ------------------------------------------------------------------
    # Action 2B: PATROL_UNREPORTED_1800 (REQ-053 / RULE-027 / CHK-048 direct to GM)
    # ------------------------------------------------------------------
    if req.action == "PATROL_UNREPORTED_1800":
        patrol_time = _to_shanghai(req.patrol_at) if req.patrol_at is not None else current
        cutoff_reached = req.force_after_cutoff or is_past_report_cutoff(
            patrol_time, chk048_cfg.report_deadline_hhmm
        )
        if not cutoff_reached:
            return InventoryRecalcAndReportResponse(
                action="PATROL_UNREPORTED_1800",
                calc_batch_no=batch_no,
                alloc_mode=alloc_mode,
                updated_sku_cnt=0,
                unreported_alert_cnt=0,
                chk048_tickets=[],
                cutoff_hhmm=chk048_cfg.report_deadline_hhmm,
                cutoff_reached=False,
                sku_snapshots=[],
                operated_at=to_shanghai_iso(patrol_time),
            )

        norm_filter = sorted({c.strip().upper() for c in req.sku_codes if c and c.strip()})
        patrol_stmt = (
            select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
            .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
            .join(
                OpsChannelInventorySnap,
                (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                & (OpsChannelInventorySnap.is_deleted.is_(False)),
            )
            .where(
                ProdSkuMaster.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
                OpsChannelInventorySnap.abnormal_stock_report_status != "REPORTED",
                or_(
                    OpsChannelInventorySnap.abnormal_stock_report_status.in_(
                        ("NEED_REPORT", "UNREPORTED_ALERT")
                    ),
                    OpsChannelInventorySnap.raw_sellable_pool_qty < 0,
                    OpsChannelInventorySnap.defect_frozen_qty
                    >= chk048_cfg.abnormal_defect_qty_threshold,
                ),
            )
        )
        if norm_filter:
            patrol_stmt = patrol_stmt.where(ProdSkuMaster.sku_code.in_(norm_filter))

        overdue_rows = (
            await session.execute(patrol_stmt.order_by(ProdSkuMaster.sku_code.asc()))
        ).all()

        escalated_dtos: list[InventorySnapshotItem] = []
        chk048_tickets: list[str] = []
        patrol_iso = to_shanghai_iso(patrol_time)

        for sku, spu, snap in overdue_rows:
            before_snap = serialize_audit_snapshot(snap)
            reason_tag = (
                f"账面负库存({snap.raw_sellable_pool_qty}件)"
                if snap.raw_sellable_pool_qty < 0
                else (
                    f"次品冻结积压({snap.defect_frozen_qty}件≥"
                    f"{chk048_cfg.abnormal_defect_qty_threshold}件)"
                )
            )
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-048",
                target_entity_type="SKU_ABNORMAL_STOCK",
                target_entity_key=sku.sku_code,
                error_summary=(
                    f"异常库存逾{chk048_cfg.report_deadline_hhmm}未报备：{sku.sku_code}"
                    f"({spu.spu_name}) 存在{reason_tag}，请采购/仓库立即向总经理补交《异常库存报备单》"
                ),
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "calc_batch_no": batch_no,
                    "sku_code": sku.sku_code,
                    "spu_code": spu.spu_code,
                    "spu_name": spu.spu_name,
                    "raw_sellable_pool_qty": snap.raw_sellable_pool_qty,
                    "defect_frozen_qty": snap.defect_frozen_qty,
                    "applied_formula_desc": snap.applied_formula_desc,
                    "cutoff_hhmm": chk048_cfg.report_deadline_hhmm,
                    "patrol_at": patrol_iso,
                    "previous_status": snap.abnormal_stock_report_status,
                },
                actor_user_id=actor_id,
                now=patrol_time,
            )
            chk048_tickets.append(alert.ticket_no)

            merged_promo = dict(snap.promo_recalc_snapshot_json or {})
            ab_meta = (
                dict(merged_promo["abnormal_report"])
                if isinstance(merged_promo.get("abnormal_report"), dict)
                else {}
            )
            ab_meta.update(
                {
                    "chk048_ticket_no": alert.ticket_no,
                    "escalated_at": patrol_iso,
                    "cutoff_hhmm": chk048_cfg.report_deadline_hhmm,
                }
            )
            merged_promo["abnormal_report"] = ab_meta

            snap.abnormal_stock_report_status = "UNREPORTED_ALERT"
            snap.promo_recalc_snapshot_json = merged_promo
            snap.updated_by = actor_id
            await session.flush()

            await write_audit_log(
                session,
                module_code="M04_INVENTORY",
                action_code="ESCALATE_UNREPORTED_ABNORMAL_STOCK",
                entity_type="ops_channel_inventory_snap",
                entity_id=sku.sku_code,
                before_snapshot=before_snap,
                after_snapshot={
                    "sku_code": sku.sku_code,
                    "abnormal_stock_report_status": "UNREPORTED_ALERT",
                    "chk048_ticket_no": alert.ticket_no,
                    "cutoff_hhmm": chk048_cfg.report_deadline_hhmm,
                    "patrol_at": patrol_iso,
                },
                user_ctx=user_ctx,
                operator_id=actor_id,
                operator_name_role="JOB-014(SYSTEM)" if user_ctx is None else None,
                client_ip=client_ip,
                flush=True,
            )
            escalated_dtos.append(
                _build_snapshot_dto(
                    sku,
                    spu,
                    snap,
                    alloc_mode=alloc_mode,
                    global_k=global_k,
                    raw_weights=raw_weights,
                    global_safety=global_safety,
                )
            )

        audit_row = await write_audit_log(
            session,
            module_code="M04_INVENTORY",
            action_code="PATROL_UNREPORTED_ABNORMAL_1800",
            entity_type="ops_channel_inventory_snap",
            entity_id=batch_no[:64],
            before_snapshot={},
            after_snapshot={
                "cutoff_hhmm": chk048_cfg.report_deadline_hhmm,
                "patrol_at": patrol_iso,
                "unreported_alert_cnt": len(escalated_dtos),
                "chk048_tickets": chk048_tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-014(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return InventoryRecalcAndReportResponse(
            action="PATROL_UNREPORTED_1800",
            calc_batch_no=batch_no,
            alloc_mode=alloc_mode,
            updated_sku_cnt=len(escalated_dtos),
            low_stock_alert_cnt=sum(1 for d in escalated_dtos if d.is_low_stock),
            negative_pool_cnt=sum(1 for d in escalated_dtos if d.is_negative_pool),
            unreported_alert_cnt=len(escalated_dtos),
            chk048_tickets=chk048_tickets,
            cutoff_hhmm=chk048_cfg.report_deadline_hhmm,
            cutoff_reached=True,
            sku_snapshots=escalated_dtos,
            audit_log_id=audit_row.id,
            operated_at=patrol_iso,
        )

    # ------------------------------------------------------------------
    # Action 3: RECALC_ALL (30s debounce for unfiltered global runs, 3 formulas + CHK-006)
    # ------------------------------------------------------------------
    is_global_unforced = (
        not req.force
        and not req.sku_codes
        and not req.factor_overrides
        and user_ctx is not None
    )
    if is_global_unforced:
        try:
            r_client = redis_client if redis_client is not None else get_redis()
            acquired = await r_client.set(
                INVENTORY_RECALC_DEBOUNCE_KEY,
                batch_no,
                nx=True,
                ex=INVENTORY_RECALC_DEBOUNCE_SEC,
            )
            if not acquired:
                existing = await list_inventory_snapshots(session, page=1, page_size=100)
                return InventoryRecalcAndReportResponse(
                    action="RECALC_ALL",
                    calc_batch_no=batch_no,
                    debounced=True,
                    alloc_mode=alloc_mode,
                    updated_sku_cnt=0,
                    low_stock_alert_cnt=sum(1 for r in existing.records if r.is_low_stock),
                    negative_pool_cnt=sum(1 for r in existing.records if r.is_negative_pool),
                    sku_snapshots=existing.records,
                    operated_at=to_shanghai_iso(current),
                )
        except Exception as exc:
            logger.warning("Inventory 30s debounce skipped due to Redis error: %s", exc)

    overrides_by_sku: dict[str, InventoryFactorInput] = {
        ov.sku_code.strip().upper(): ov for ov in req.factor_overrides
    }
    target_codes = sorted(
        {c.strip().upper() for c in req.sku_codes if c and c.strip()} | set(overrides_by_sku.keys())
    )

    stmt = (
        select(ProdSkuMaster, ProdSpuMaster, OpsChannelInventorySnap)
        .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
        .outerjoin(
            OpsChannelInventorySnap,
            (OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
            & (OpsChannelInventorySnap.is_deleted.is_(False)),
        )
        .where(
            ProdSkuMaster.is_deleted.is_(False),
            ProdSpuMaster.is_deleted.is_(False),
        )
    )
    if target_codes:
        stmt = stmt.where(ProdSkuMaster.sku_code.in_(target_codes))

    rows = (await session.execute(stmt.order_by(ProdSkuMaster.id.asc()))).all()
    if target_codes:
        found_codes = {sku.sku_code for sku, _spu, _snap in rows}
        missing = [c for c in target_codes if c not in found_codes]
        if missing:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"SKU 主数据不存在: {', '.join(missing)}",
                http_status=404,
            )

    all_sku_codes = [sku.sku_code for sku, _spu, _snap in rows]
    eligible_po_map: dict[str, int] = {}
    if req.sync_po_from_db and all_sku_codes:
        eligible_po_map, _intercepted_map = await _load_po_in_transit_by_sku(session, all_sku_codes)

    result_dtos: list[InventorySnapshotItem] = []
    chk006_tickets: list[str] = []
    low_cnt = 0
    neg_cnt = 0
    evict_spus: list[str] = []

    for sku, spu, snap in rows:
        ov = overrides_by_sku.get(sku.sku_code)

        # Apply optional stage / factor / safety updates to SKU master
        if ov is not None:
            if ov.stock_stage_type is not None:
                sku.stock_stage_type = ov.stock_stage_type
            if ov.oversell_factor_k is not None:
                sku.oversell_factor_k = ov.oversell_factor_k
            if ov.safety_stock_threshold is not None:
                sku.safety_stock_threshold = ov.safety_stock_threshold

        if snap is None:
            snap = OpsChannelInventorySnap(
                sku_id=sku.id,
                sku_code=sku.sku_code,
                spu_code=spu.spu_code,
                created_by=actor_id,
                updated_by=actor_id,
            )
            session.add(snap)
            await session.flush()

        # Resolve factor inputs (explicit override > DB PO aggregation for po_unarrived > existing snap)
        if ov is not None and ov.po_unarrived_qty is not None:
            po_qty = ov.po_unarrived_qty
        elif req.sync_po_from_db and sku.sku_code in eligible_po_map:
            po_qty = eligible_po_map[sku.sku_code]
        else:
            po_qty = snap.po_unarrived_qty

        inbound_qty = (
            ov.new_inbound_total_qty
            if (ov is not None and ov.new_inbound_total_qty is not None)
            else snap.new_inbound_total_qty
        )
        shipped_qty = (
            ov.shipped_order_qty
            if (ov is not None and ov.shipped_order_qty is not None)
            else snap.shipped_order_qty
        )
        unshipped_qty = (
            ov.unshipped_valid_order_qty
            if (ov is not None and ov.unshipped_valid_order_qty is not None)
            else snap.unshipped_valid_order_qty
        )
        ret_transit = (
            ov.return_in_transit_qty
            if (ov is not None and ov.return_in_transit_qty is not None)
            else snap.return_in_transit_qty
        )
        ret_wh = (
            ov.return_in_warehouse_qty
            if (ov is not None and ov.return_in_warehouse_qty is not None)
            else snap.return_in_warehouse_qty
        )
        defect_qty = (
            ov.defect_frozen_qty
            if (ov is not None and ov.defect_frozen_qty is not None)
            else snap.defect_frozen_qty
        )

        stage: StockStageType = (
            cast(StockStageType, sku.stock_stage_type)
            if sku.stock_stage_type in _VALID_STAGE_TYPES
            else "PURCHASE_UNARRIVED"
        )
        eff_k = _resolve_sku_factor_k(sku, global_k)
        eff_safety = _resolve_sku_safety(sku, global_safety)
        clearance = spu.master_status == "ARCHIVED"

        outcome = calc_sku_inventory(
            stage_type=stage,
            factor_k=eff_k,
            po_unarrived_qty=po_qty,
            new_inbound_total_qty=inbound_qty,
            shipped_order_qty=shipped_qty,
            unshipped_valid_order_qty=unshipped_qty,
            return_in_transit_qty=ret_transit,
            return_in_warehouse_qty=ret_wh,
            safety_stock_threshold=eff_safety,
            alloc_mode=alloc_mode,
            channel_weights=raw_weights,
            clearance_exempt=clearance,
        )

        # Persist updated snapshot fields
        snap.po_unarrived_qty = outcome.po_unarrived_qty
        snap.new_inbound_total_qty = outcome.new_inbound_total_qty
        snap.shipped_order_qty = outcome.shipped_order_qty
        snap.unshipped_valid_order_qty = outcome.unshipped_valid_order_qty
        snap.return_in_transit_qty = outcome.return_in_transit_qty
        snap.return_in_warehouse_qty = outcome.return_in_warehouse_qty
        snap.defect_frozen_qty = defect_qty
        snap.applied_formula_desc = outcome.applied_formula_desc
        snap.raw_sellable_pool_qty = outcome.raw_sellable_pool_qty
        snap.channel_sellable_json = dict(outcome.channel_sellable_json)
        snap.last_calc_at = current
        snap.updated_by = actor_id
        is_abnormal_stock = (
            outcome.is_negative_pool
            or defect_qty >= chk048_cfg.abnormal_defect_qty_threshold
        )
        if is_abnormal_stock and snap.abnormal_stock_report_status == "NORMAL":
            snap.abnormal_stock_report_status = "NEED_REPORT"
        elif not is_abnormal_stock and snap.abnormal_stock_report_status == "NEED_REPORT":
            snap.abnormal_stock_report_status = "NORMAL"

        tkt_no: str | None = None
        if outcome.is_negative_pool:
            neg_cnt += 1
        if outcome.is_low_stock:
            low_cnt += 1
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-006",
                target_entity_type="SKU_INVENTORY",
                target_entity_key=sku.sku_code,
                error_summary=(
                    f"{sku.sku_code}({spu.spu_name}) 可售库存低于安全线({eff_safety}件)："
                    f"{outcome.applied_formula_desc}，请采购与运营评估补货或调拨"
                ),
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "calc_batch_no": batch_no,
                    "sku_code": sku.sku_code,
                    "spu_code": spu.spu_code,
                    "stage_type": stage,
                    "factor_k": str(outcome.factor_k),
                    "raw_sellable_pool_qty": outcome.raw_sellable_pool_qty,
                    "channel_sellable_json": outcome.channel_sellable_json,
                    "safety_stock_threshold": eff_safety,
                    "low_stock_channels": list(outcome.low_stock_channels),
                },
                actor_user_id=actor_id,
                now=current,
            )
            tkt_no = alert.ticket_no
            chk006_tickets.append(tkt_no)

        evict_spus.append(spu.spu_code)
        result_dtos.append(
            _build_snapshot_dto(
                sku,
                spu,
                snap,
                alloc_mode=alloc_mode,
                global_k=global_k,
                raw_weights=raw_weights,
                global_safety=global_safety,
                chk006_ticket_no=tkt_no,
            )
        )

    await session.flush()
    audit_row = await write_audit_log(
        session,
        module_code="M04_INVENTORY",
        action_code="RECALC_SELLABLE_INVENTORY",
        entity_type="ops_channel_inventory_snap",
        entity_id=batch_no[:64],
        before_snapshot={},
        after_snapshot={
            "calc_batch_no": batch_no,
            "alloc_mode": alloc_mode,
            "updated_sku_cnt": len(result_dtos),
            "low_stock_alert_cnt": low_cnt,
            "negative_pool_cnt": neg_cnt,
            "chk006_tickets": chk006_tickets,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        operator_name_role="JOB-005(SYSTEM)" if user_ctx is None else None,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    if evict_spus:
        await invalidate_cs_spu_card_cache(evict_spus)

    return InventoryRecalcAndReportResponse(
        action="RECALC_ALL",
        calc_batch_no=batch_no,
        debounced=False,
        alloc_mode=alloc_mode,
        updated_sku_cnt=len(result_dtos),
        low_stock_alert_cnt=low_cnt,
        negative_pool_cnt=neg_cnt,
        chk006_tickets=chk006_tickets,
        sku_snapshots=result_dtos,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


def _read_tabular_rows(file_bytes: bytes, filename: str) -> list[list[Any]]:
    """Read `.xlsx` or `.csv` uploaded bytes into a 2D row matrix."""
    lower_name = (filename or "").lower()
    if lower_name.endswith(".csv"):
        text_content = ""
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text_content = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text_content:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "无法解码 CSV 文件，请保存为 UTF-8 或标准 .xlsx")
        return [list(r) for r in csv.reader(io.StringIO(text_content))]

    try:
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        ws = wb.active
        if ws is None:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "Excel 工作簿不包含任何有效工作表")
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    except BizError:
        raise
    except Exception as exc:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"无法解析库存快照文件（支持标准 .xlsx / .csv）: {type(exc).__name__}",
        ) from exc


async def import_inventory_snapshot_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    client_ip: str = "",
    now: datetime | None = None,
) -> InventoryExcelImportResponse:
    """Parse `.xlsx`/`.csv` inventory snapshot, validate row-by-row (`ExcelRowError`) & recalc."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "库存快照模板至少须包含表头与 1 行 SKU 数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _INV_EXCEL_HEADER_ALIASES.get(hdr.lower()) or _INV_EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    if "sku_code" not in col_map:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            "库存快照模板缺少必需列: sku_code (SKU编码)",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name="sku_code",
                        raw_value="",
                        error_msg="表头缺少必需列 sku_code",
                    ).model_dump()
                ]
            },
        )

    errors: list[ExcelRowError] = []
    overrides: list[InventoryFactorInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _parse_opt_int(row_idx: int, row: list[Any], key: str) -> int | None:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            return None
        try:
            dec = Decimal(str(raw).strip())
            val = int(dec)
            if dec != Decimal(val) or val < 0:
                raise ValueError("must be non-negative int")
            return val
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw),
                    error_msg=f"{key} 必须为非负整数",
                )
            )
            return None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        sku_code = str(_cell(row, "sku_code") or "").strip().upper()
        if len(sku_code) < 6:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="sku_code",
                    raw_value=sku_code,
                    error_msg="sku_code 不能为空且长度至少 6 位",
                )
            )
            continue

        stage_raw = str(_cell(row, "stock_stage_type") or "").strip().upper()
        stage_val: StockStageType | None = None
        if stage_raw:
            if stage_raw not in _VALID_STAGE_TYPES:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="stock_stage_type",
                        raw_value=stage_raw,
                        error_msg="货品阶段枚举须为 PURCHASE_UNARRIVED / NEW_INBOUND / OLD_RETURN_STOCK",
                    )
                )
            else:
                stage_val = cast(StockStageType, stage_raw)

        k_raw = _cell(row, "oversell_factor_k")
        k_val: Decimal | None = None
        if k_raw is not None and str(k_raw).strip() != "":
            try:
                k_dec = Decimal(str(k_raw).strip())
                if k_dec < Decimal("0.50") or k_dec > Decimal("10.00"):
                    raise ValueError("out of range")
                k_val = k_dec
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="oversell_factor_k",
                        raw_value=str(k_raw),
                        error_msg="放大系数 k 须在 [0.50, 10.00] 区间内",
                    )
                )

        overrides.append(
            InventoryFactorInput(
                sku_code=sku_code,
                stock_stage_type=stage_val,
                oversell_factor_k=k_val,
                safety_stock_threshold=_parse_opt_int(row_idx, row, "safety_stock_threshold"),
                po_unarrived_qty=_parse_opt_int(row_idx, row, "po_unarrived_qty"),
                new_inbound_total_qty=_parse_opt_int(row_idx, row, "new_inbound_total_qty"),
                shipped_order_qty=_parse_opt_int(row_idx, row, "shipped_order_qty"),
                unshipped_valid_order_qty=_parse_opt_int(row_idx, row, "unshipped_valid_order_qty"),
                return_in_transit_qty=_parse_opt_int(row_idx, row, "return_in_transit_qty"),
                return_in_warehouse_qty=_parse_opt_int(row_idx, row, "return_in_warehouse_qty"),
                defect_frozen_qty=_parse_opt_int(row_idx, row, "defect_frozen_qty"),
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"库存快照导入存在 {len(errors)} 处校验错误，已保留上一版有效库存快照",
            data={"errors": [e.model_dump() for e in errors]},
        )

    if not overrides:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效 SKU 数据行")

    recalc_res = await recalculate_and_report_inventory(
        session,
        user_ctx,
        InventoryRecalcAndReportRequest(
            action="RECALC_ALL",
            factor_overrides=overrides,
            sync_po_from_db=False,
            force=True,
        ),
        client_ip=client_ip,
        now=now,
    )
    return InventoryExcelImportResponse(
        imported_sku_cnt=recalc_res.updated_sku_cnt,
        calc_batch_no=recalc_res.calc_batch_no,
        low_stock_alert_cnt=recalc_res.low_stock_alert_cnt,
        negative_pool_cnt=recalc_res.negative_pool_cnt,
        chk006_tickets=recalc_res.chk006_tickets,
        errors=[],
        operated_at=recalc_res.operated_at,
    )
