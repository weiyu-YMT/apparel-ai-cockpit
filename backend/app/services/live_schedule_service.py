"""Business services for API-012 live schedule admission audit & supplier capacity sync (DEV-013).

Implements REQ-012, REQ-048 (weekly capacity writeback), RULE-012, and TC-011:
- Hard gate: any submitted SPU with `promotion_paused=True` aborts with HTTP 422 / 42211
  (`PROMOTION_PAUSED_SPU_BLOCKED`, 0 DB writes).
- Partial-pass isolation: valid peers proceed (`FILLING` on SUBMIT_CHECK, `APPROVED_FOR_LIVE`
  on HEAD_AUDIT) while defective items transition to `RETURNED_FIX` + trigger `CHK-054` (LOW,
  notify 商品主管+总经理) via `AlertEngine`.
- Pure-Decimal 6-check engine (4 mandatory fields completeness 0..100, VALIDATED_ACTIVE master,
  price ledger & unexpired welfare check, clamped non-negative live sellable inventory check,
  handcard anti-fraud/forbidden-words check via `validate_composition_and_title`, cutoff deadline).
- Atomic `sup_supplier_profile.weekly_capacity_qty` writeback for non-ELIMINATED linked suppliers.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext, record_security_audit
from app.models.channel import OpsChannelInventorySnap
from app.models.product import ProdLiveScheduleItem, ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.rules.apparel_standards import validate_composition_and_title
from app.rules.rule_loader import RuleConfig, RuleLoader
from app.schemas.common import PaginatedData, quantize_money, to_shanghai_iso
from app.schemas.live_schedule import (
    LiveAuditStatus,
    LiveScheduleItemDetail,
    LiveScheduleRejectedItem,
    LiveScheduleSessionDetail,
    LiveScheduleSessionSummary,
    LiveScheduleSubmitAuditRequest,
    LiveScheduleSubmitAuditResponse,
    SupplierCapacitySyncItem,
)
from app.services.cs_service import _clamp_channel_inventory

SCHEDULE_CODE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{3,31}$")
VALID_LIVE_CHANNELS: frozenset[str] = frozenset(
    {"DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU"}
)
VALID_AUDIT_STATUSES: frozenset[str] = frozenset(
    {"FILLING", "RETURNED_FIX", "APPROVED_FOR_LIVE"}
)
_REQUIRED_FIELD_COUNT = Decimal("4")
_HUNDRED = Decimal("100")


def _to_shanghai(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _format_money(val: Decimal | None) -> str | None:
    if val is None:
        return None
    return str(quantize_money(val))


def _calc_avg_completion_rate(items: Sequence[ProdLiveScheduleItem]) -> int:
    if not items:
        return 0
    total = sum((Decimal(int(it.field_completion_rate)) for it in items), Decimal("0"))
    avg = (total / Decimal(len(items))).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return max(0, min(100, int(avg)))


@dataclass(slots=True)
class _SpuAuditContext:
    spu: ProdSpuMaster
    skus: list[ProdSkuMaster]
    supplier: SupSupplierProfile | None
    available_sellable_qty: int
    inventory_snapshot_available: bool
    tag_orig_price_max: Decimal | None
    daily_sell_price_min: Decimal | None
    promo_floor_price_min: Decimal | None
    welfare_active: bool
    welfare_price_min: Decimal | None
    price_freeze_flag: bool


@dataclass(slots=True)
class _ItemEvaluation:
    field_completion_rate: int
    missing_fields: list[str]
    reject_reasons: list[str]
    warnings: list[str]
    is_overdue: bool
    consistency_check_json: dict[str, Any]

    @property
    def passed(self) -> bool:
        return len(self.reject_reasons) == 0


async def _load_spu_audit_contexts(
    session: AsyncSession,
    spu_ids: list[int],
    *,
    now: datetime,
    live_start_at: datetime | None,
) -> dict[int, _SpuAuditContext]:
    if not spu_ids:
        return {}
    unique_ids = sorted(set(spu_ids))
    spus = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.id.in_(unique_ids),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    if not spus:
        return {}

    skus = (
        await session.execute(
            select(ProdSkuMaster)
            .where(
                ProdSkuMaster.spu_id.in_(unique_ids),
                ProdSkuMaster.is_deleted.is_(False),
            )
            .order_by(ProdSkuMaster.id.asc())
        )
    ).scalars().all()
    skus_by_spu: dict[int, list[ProdSkuMaster]] = {sid: [] for sid in unique_ids}
    sku_ids: list[int] = []
    for sku in skus:
        skus_by_spu[sku.spu_id].append(sku)
        sku_ids.append(sku.id)

    inv_by_sku: dict[int, OpsChannelInventorySnap] = {}
    if sku_ids:
        inv_rows = (
            await session.execute(
                select(OpsChannelInventorySnap).where(
                    OpsChannelInventorySnap.sku_id.in_(sku_ids),
                    OpsChannelInventorySnap.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        inv_by_sku = {r.sku_id: r for r in inv_rows}

    sup_ids = sorted({s.primary_supplier_id for s in spus if s.primary_supplier_id is not None})
    sup_by_id: dict[int, SupSupplierProfile] = {}
    if sup_ids:
        sup_rows = (
            await session.execute(
                select(SupSupplierProfile).where(
                    SupSupplierProfile.id.in_(sup_ids),
                    SupSupplierProfile.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        sup_by_id = {r.id: r for r in sup_rows}

    effective_ref_time = live_start_at if live_start_at is not None else now
    contexts: dict[int, _SpuAuditContext] = {}
    for spu in spus:
        spu_skus = skus_by_spu.get(spu.id, [])
        has_snap = False
        total_sellable = 0
        tag_prices: list[Decimal] = []
        daily_prices: list[Decimal] = []
        promo_floors: list[Decimal] = []
        active_welfare_prices: list[Decimal] = []
        frozen = False

        for sku in spu_skus:
            tag_prices.append(quantize_money(sku.tag_orig_price))
            daily_prices.append(quantize_money(sku.daily_sell_price))
            promo_floors.append(quantize_money(sku.promo_floor_price))
            if sku.price_freeze_flag:
                frozen = True
            if sku.welfare_registered and sku.welfare_price is not None:
                valid_until = (
                    _to_shanghai(sku.welfare_valid_until) if sku.welfare_valid_until else None
                )
                if valid_until is None or (valid_until > now and valid_until >= effective_ref_time):
                    active_welfare_prices.append(quantize_money(sku.welfare_price))

            snap = inv_by_sku.get(sku.id)
            if snap is not None:
                has_snap = True
                _, sku_qty = _clamp_channel_inventory(
                    int(snap.raw_sellable_pool_qty),
                    dict(snap.channel_sellable_json or {}),
                )
                total_sellable += sku_qty

        supplier = (
            sup_by_id.get(spu.primary_supplier_id) if spu.primary_supplier_id is not None else None
        )
        contexts[spu.id] = _SpuAuditContext(
            spu=spu,
            skus=spu_skus,
            supplier=supplier,
            available_sellable_qty=total_sellable,
            inventory_snapshot_available=has_snap,
            tag_orig_price_max=max(tag_prices) if tag_prices else None,
            daily_sell_price_min=min(daily_prices) if daily_prices else None,
            promo_floor_price_min=min(promo_floors) if promo_floors else None,
            welfare_active=bool(active_welfare_prices),
            welfare_price_min=min(active_welfare_prices) if active_welfare_prices else None,
            price_freeze_flag=frozen,
        )
    return contexts


def _evaluate_schedule_item(
    *,
    ctx: _SpuAuditContext,
    live_planned_price: Decimal | None,
    planned_stock_qty: int | None,
    handcard_selling_points: str | None,
    supplier_weekly_capacity: int | None,
    submit_deadline: datetime,
    now: datetime,
    rule_cfg: RuleConfig | None,
    allow_late_override: bool = False,
) -> _ItemEvaluation:
    """Run all 6 deterministic RULE-012 checks using pure Decimal & zero hardcoded thresholds."""
    min_completion = rule_cfg.get_int("min_completion_rate", 100) if rule_cfg else 100
    price_floor_field = (
        str(rule_cfg.get_param("price_floor_field", "promo_floor_price"))
        if rule_cfg
        else "promo_floor_price"
    )
    strict_require_inv = (
        rule_cfg.get_bool("strict_require_inventory_snapshot", False) if rule_cfg else False
    )

    missing_fields: list[str] = []
    reject_reasons: list[str] = []
    warnings: list[str] = []

    # 1. 4 Mandatory Fields Completeness (pure Decimal 0..100)
    filled = 0
    if live_planned_price is not None and live_planned_price > Decimal("0"):
        filled += 1
    else:
        missing_fields.append("直播机制价(live_planned_price)")

    if planned_stock_qty is not None and planned_stock_qty > 0:
        filled += 1
    else:
        missing_fields.append("计划上播库存(planned_stock_qty)")

    clean_handcard = (handcard_selling_points or "").strip()
    if clean_handcard:
        filled += 1
    else:
        missing_fields.append("主播手卡卖点与成分口径(handcard_selling_points)")

    if supplier_weekly_capacity is not None and supplier_weekly_capacity >= 0:
        filled += 1
    else:
        missing_fields.append("供应商周产能(supplier_weekly_capacity)")

    completion_rate = int(
        (Decimal(filled) * _HUNDRED / _REQUIRED_FIELD_COUNT).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    if completion_rate < min_completion:
        reject_reasons.append(
            f"直播表必填项完整率仅 {completion_rate}%（要求 {min_completion}%），缺失: {'、'.join(missing_fields)}"
        )

    # 2. Master data & promotion_paused defense-in-depth
    spu = ctx.spu
    if spu.promotion_paused:
        reject_reasons.append("该款已被标记暂停推广(ERP异常 promotion_paused=TRUE)，禁止准入正式直播排期")
    if spu.master_status != "VALIDATED_ACTIVE":
        reject_reasons.append(
            f"商品主数据尚未校验生效(当前状态={spu.master_status}，须为 VALIDATED_ACTIVE)"
        )
    if not (spu.exec_standard or "").strip() or not spu.fabric_composition_json:
        reject_reasons.append("商品主数据缺少执行标准或标准吊牌面料成分")
    if not spu.size_table_json:
        reject_reasons.append("商品主数据缺少标准实测尺码表")

    # 3. Price Ledger & Unexpired Welfare Registration Consistency
    price_ok = True
    allowed_floor: Decimal | None = None
    if not ctx.skus:
        price_ok = False
        reject_reasons.append("商品主数据缺少有效SKU及四级价格台账")
    else:
        if ctx.price_freeze_flag:
            price_ok = False
            reject_reasons.append("该款存在价格异常冻结标记(price_freeze_flag=TRUE)，禁止加入直播排期")

        base_floor = (
            ctx.daily_sell_price_min
            if price_floor_field == "daily_sell_price"
            else ctx.promo_floor_price_min
        )
        if base_floor is not None:
            allowed_floor = (
                min(base_floor, ctx.welfare_price_min)
                if (ctx.welfare_active and ctx.welfare_price_min is not None)
                else base_floor
            )

        if live_planned_price is not None and live_planned_price > Decimal("0"):
            q_live = quantize_money(live_planned_price)
            if ctx.tag_orig_price_max is not None and q_live > ctx.tag_orig_price_max:
                price_ok = False
                reject_reasons.append(
                    f"直播机制价({q_live}元)高于吊牌原价({ctx.tag_orig_price_max}元)"
                )
            if allowed_floor is not None and q_live < allowed_floor:
                price_ok = False
                reject_reasons.append(
                    f"直播机制价({q_live}元)低于价格台账核准底价({allowed_floor}元)且无有效福利款备案"
                )

    # 4. Planned Stock vs Clamped Live Sellable Inventory Pool
    stock_ok = True
    if planned_stock_qty is not None and planned_stock_qty > 0:
        if ctx.inventory_snapshot_available:
            if planned_stock_qty > ctx.available_sellable_qty:
                stock_ok = False
                reject_reasons.append(
                    f"计划上播库存({planned_stock_qty}件)超出当前可售库存池({ctx.available_sellable_qty}件)"
                )
        elif strict_require_inv:
            stock_ok = False
            reject_reasons.append("尚未生成可售库存快照，禁止排期准入")
        else:
            warnings.append("尚未生成可售库存快照，暂按供应商产能口径核验")

    # 5. Handcard Selling Points Anti-Fraud & Ad Law Forbidden Words Check
    handcard_ok = True
    handcard_violations: list[str] = []
    if clean_handcard and spu.fabric_composition_json:
        comp_check = validate_composition_and_title(
            fabric_composition=list(spu.fabric_composition_json),
            standard_title=clean_handcard,
        )
        if comp_check.forbidden_words_hit:
            handcard_ok = False
            msg = f"主播手卡命中直播/广告法违禁极限词: {', '.join(comp_check.forbidden_words_hit)}"
            handcard_violations.append(msg)
            reject_reasons.append(msg)
        if comp_check.unverified_material_words:
            handcard_ok = False
            msg = (
                "主播手卡卖点与主数据吊牌成分不一致，含未验证/夸大受控材质词: "
                + ", ".join(comp_check.unverified_material_words)
            )
            handcard_violations.append(msg)
            reject_reasons.append(msg)

    # 6. Cutoff Deadline Check
    deadline_local = _to_shanghai(submit_deadline)
    is_overdue = now > deadline_local
    if is_overdue and not allow_late_override:
        reject_reasons.append(
            f"已超过直播资料提交截止时间({to_shanghai_iso(deadline_local)})，未按时过审"
        )
    elif is_overdue and allow_late_override:
        warnings.append("主管已确认逾期补齐特批放行(allow_late_override=TRUE)")

    consistency_json: dict[str, Any] = {
        "checked_at": to_shanghai_iso(now),
        "field_completion_rate": completion_rate,
        "missing_fields": missing_fields,
        "master_active_ok": spu.master_status == "VALIDATED_ACTIVE" and not spu.promotion_paused,
        "price_ok": price_ok,
        "allowed_floor_price": str(allowed_floor) if allowed_floor is not None else None,
        "welfare_active": ctx.welfare_active,
        "stock_ok": stock_ok,
        "available_sellable_qty": ctx.available_sellable_qty,
        "inventory_snapshot_available": ctx.inventory_snapshot_available,
        "handcard_ok": handcard_ok,
        "handcard_violations": handcard_violations,
        "is_overdue": is_overdue,
        "warnings": warnings,
        "reject_reasons": reject_reasons,
    }
    return _ItemEvaluation(
        field_completion_rate=completion_rate,
        missing_fields=missing_fields,
        reject_reasons=reject_reasons,
        warnings=warnings,
        is_overdue=is_overdue,
        consistency_check_json=consistency_json,
    )


def _row_to_item_detail(
    row: ProdLiveScheduleItem,
    ctx: _SpuAuditContext,
    *,
    now: datetime,
) -> LiveScheduleItemDetail:
    cons = dict(row.consistency_check_json or {})
    raw_reasons = cons.get("reject_reasons")
    reasons = [str(r) for r in raw_reasons] if isinstance(raw_reasons, list) else []
    raw_warnings = cons.get("warnings")
    warnings = [str(w) for w in raw_warnings] if isinstance(raw_warnings, list) else []
    ticket_no = str(cons["ticket_no"]) if cons.get("ticket_no") else None
    deadline_local = _to_shanghai(row.submit_deadline)
    audit_st: LiveAuditStatus = (
        row.audit_status  # type: ignore[assignment]
        if row.audit_status in VALID_AUDIT_STATUSES
        else "FILLING"
    )
    return LiveScheduleItemDetail(
        id=row.id,
        schedule_code=row.schedule_code,
        channel_code=row.channel_code,
        live_start_at=to_shanghai_iso(row.live_start_at),
        submit_deadline=to_shanghai_iso(row.submit_deadline),
        spu_id=row.spu_id,
        spu_code=ctx.spu.spu_code,
        spu_name=ctx.spu.spu_name,
        standard_title=ctx.spu.standard_title,
        master_status=ctx.spu.master_status,
        promotion_paused=ctx.spu.promotion_paused,
        live_planned_price=_format_money(row.live_planned_price),
        tag_orig_price_max=_format_money(ctx.tag_orig_price_max),
        daily_sell_price_min=_format_money(ctx.daily_sell_price_min),
        promo_floor_price_min=_format_money(ctx.promo_floor_price_min),
        welfare_active=ctx.welfare_active,
        welfare_price_min=_format_money(ctx.welfare_price_min),
        price_freeze_flag=ctx.price_freeze_flag,
        planned_stock_qty=row.planned_stock_qty,
        available_sellable_qty=ctx.available_sellable_qty,
        inventory_snapshot_available=ctx.inventory_snapshot_available,
        handcard_selling_points=row.handcard_selling_points,
        supplier_code=ctx.supplier.supplier_code if ctx.supplier else None,
        supplier_name=ctx.supplier.supplier_name if ctx.supplier else None,
        supplier_weekly_capacity=row.supplier_weekly_capacity,
        field_completion_rate=row.field_completion_rate,
        consistency_check_json=cons,
        reject_reasons=reasons,
        warnings=warnings,
        ticket_no=ticket_no,
        audit_status=audit_st,
        is_overdue=(now > deadline_local and row.audit_status != "APPROVED_FOR_LIVE"),
        version=row.version,
        created_at=to_shanghai_iso(row.created_at),
        updated_at=to_shanghai_iso(row.updated_at),
    )


async def _enforce_action_rbac(
    session: AsyncSession,
    user_ctx: UserContext | None,
    *,
    required_perm: str,
    action: str,
    client_ip: str = "",
) -> None:
    if user_ctx is None:
        return  # System Celery Beat job
    if required_perm in user_ctx.perm_codes:
        return
    await record_security_audit(
        session,
        action_code="RBAC_FORBIDDEN",
        entity_type="api_endpoint",
        entity_id=f"POST /api/v1/live-schedules/submit-and-audit:{action}",
        user_ctx=user_ctx,
        detail={
            "required_perm": required_perm,
            "action": action,
            "actual_roles": list(user_ctx.roles),
            "dept_code": user_ctx.dept_code,
            "error_code": int(ErrorCode.RBAC_FORBIDDEN),
        },
        client_ip=client_ip,
    )
    raise BizError(
        ErrorCode.RBAC_FORBIDDEN,
        f"当前岗位角色无权执行直播排期 {action} 操作（需要权限: {required_perm}）",
    )


async def list_live_schedules(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    channel_code: str | None = None,
    audit_status: str | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PaginatedData[LiveScheduleSessionSummary]:
    """Return paginated live schedule session summaries for PAGE-005."""
    current_time = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    stmt = select(ProdLiveScheduleItem).where(ProdLiveScheduleItem.is_deleted.is_(False))

    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(ProdLiveScheduleItem.schedule_code.ilike(kw))
    if channel_code is not None:
        ch = channel_code.strip().upper()
        if ch not in VALID_LIVE_CHANNELS:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法直播渠道枚举: {channel_code}")
        stmt = stmt.where(ProdLiveScheduleItem.channel_code == ch)
    if audit_status is not None:
        st = audit_status.strip().upper()
        if st not in VALID_AUDIT_STATUSES:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法排期审核状态枚举: {audit_status}")
        stmt = stmt.where(ProdLiveScheduleItem.audit_status == st)

    rows = (
        await session.execute(
            stmt.order_by(ProdLiveScheduleItem.live_start_at.desc(), ProdLiveScheduleItem.id.asc())
        )
    ).scalars().all()

    grouped: dict[str, list[ProdLiveScheduleItem]] = {}
    for row in rows:
        grouped.setdefault(row.schedule_code, []).append(row)

    summaries: list[LiveScheduleSessionSummary] = []
    for sched_code, group_rows in grouped.items():
        first = group_rows[0]
        latest_upd = max(r.updated_at for r in group_rows)
        approved = sum(1 for r in group_rows if r.audit_status == "APPROVED_FOR_LIVE")
        filling = sum(1 for r in group_rows if r.audit_status == "FILLING")
        returned = sum(1 for r in group_rows if r.audit_status == "RETURNED_FIX")
        summaries.append(
            LiveScheduleSessionSummary(
                schedule_code=sched_code,
                channel_code=first.channel_code,
                live_start_at=to_shanghai_iso(first.live_start_at),
                submit_deadline=to_shanghai_iso(first.submit_deadline),
                total_items=len(group_rows),
                approved_count=approved,
                filling_count=filling,
                returned_count=returned,
                completion_rate=_calc_avg_completion_rate(group_rows),
                is_past_deadline=(current_time > _to_shanghai(first.submit_deadline)),
                latest_updated_at=to_shanghai_iso(latest_upd),
            )
        )

    total = len(summaries)
    start_idx = (page - 1) * page_size
    page_records = summaries[start_idx : start_idx + page_size]
    return PaginatedData[LiveScheduleSessionSummary](
        total=total,
        page=page,
        page_size=page_size,
        records=page_records,
    )


async def get_live_schedule_detail(
    session: AsyncSession,
    schedule_code: str,
    *,
    now: datetime | None = None,
) -> LiveScheduleSessionDetail:
    """Return full enriched live schedule session matrix for PAGE-005."""
    current_time = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    norm_code = schedule_code.strip().upper()
    rows = (
        await session.execute(
            select(ProdLiveScheduleItem)
            .where(
                ProdLiveScheduleItem.schedule_code == norm_code,
                ProdLiveScheduleItem.is_deleted.is_(False),
            )
            .order_by(ProdLiveScheduleItem.id.asc())
        )
    ).scalars().all()
    if not rows:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"直播排期场次不存在: {schedule_code}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    first = rows[0]
    contexts = await _load_spu_audit_contexts(
        session,
        [r.spu_id for r in rows],
        now=current_time,
        live_start_at=_to_shanghai(first.live_start_at),
    )
    item_dtos = [
        _row_to_item_detail(r, contexts[r.spu_id], now=current_time)
        for r in rows
        if r.spu_id in contexts
    ]
    approved = sum(1 for r in rows if r.audit_status == "APPROVED_FOR_LIVE")
    filling = sum(1 for r in rows if r.audit_status == "FILLING")
    returned = sum(1 for r in rows if r.audit_status == "RETURNED_FIX")
    return LiveScheduleSessionDetail(
        schedule_code=norm_code,
        channel_code=first.channel_code,
        live_start_at=to_shanghai_iso(first.live_start_at),
        submit_deadline=to_shanghai_iso(first.submit_deadline),
        total_items=len(rows),
        approved_count=approved,
        filling_count=filling,
        returned_count=returned,
        completion_rate=_calc_avg_completion_rate(rows),
        is_past_deadline=(current_time > _to_shanghai(first.submit_deadline)),
        items=item_dtos,
    )


async def submit_and_audit_live_schedule(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: LiveScheduleSubmitAuditRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> LiveScheduleSubmitAuditResponse:
    """API-012: Submit, head-audit, or deadline-patrol live schedule items with CHK-054."""
    current_time = _to_shanghai(now) if now else datetime.now(SHANGHAI_TZ)
    actor_id = user_ctx.user_id if user_ctx is not None else 0

    required_perm: Literal["product:live:submit", "product:live:audit"] = (
        "product:live:submit" if req.action == "SUBMIT_CHECK" else "product:live:audit"
    )
    await _enforce_action_rbac(
        session,
        user_ctx,
        required_perm=required_perm,
        action=req.action,
        client_ip=client_ip,
    )

    rule_cfg = await RuleLoader.get_rule(session, "CHK-054")
    default_deadline_hours = (
        rule_cfg.get_int("default_deadline_hours_before_live", 24) if rule_cfg else 24
    )

    # ------------------------------------------------------------------
    # Branch A: DEADLINE_PATROL (sweep overdue unapproved items -> CHK-054)
    # ------------------------------------------------------------------
    if req.action == "DEADLINE_PATROL":
        patrol_stmt = select(ProdLiveScheduleItem).where(
            ProdLiveScheduleItem.is_deleted.is_(False),
            ProdLiveScheduleItem.audit_status.in_(("FILLING", "RETURNED_FIX")),
            ProdLiveScheduleItem.submit_deadline < current_time,
        )
        norm_sched = req.schedule_code.strip().upper() if req.schedule_code else ""
        if norm_sched:
            patrol_stmt = patrol_stmt.where(ProdLiveScheduleItem.schedule_code == norm_sched)

        overdue_rows = (
            await session.execute(
                patrol_stmt.order_by(
                    ProdLiveScheduleItem.submit_deadline.asc(),
                    ProdLiveScheduleItem.id.asc(),
                )
            )
        ).scalars().all()

        if not overdue_rows:
            return LiveScheduleSubmitAuditResponse(
                action="DEADLINE_PATROL",
                schedule_id=norm_sched or "ALL_OVERDUE",
                schedule_code=norm_sched or "ALL_OVERDUE",
                channel_code=req.channel_code,
                completion_rate=100,
                operated_at=to_shanghai_iso(current_time),
            )

        contexts = await _load_spu_audit_contexts(
            session,
            [r.spu_id for r in overdue_rows],
            now=current_time,
            live_start_at=None,
        )
        rejected_items: list[LiveScheduleRejectedItem] = []
        for row in overdue_rows:
            ctx = contexts.get(row.spu_id)
            if ctx is None:
                continue
            eval_res = _evaluate_schedule_item(
                ctx=ctx,
                live_planned_price=row.live_planned_price,
                planned_stock_qty=row.planned_stock_qty,
                handcard_selling_points=row.handcard_selling_points,
                supplier_weekly_capacity=row.supplier_weekly_capacity,
                submit_deadline=row.submit_deadline,
                now=current_time,
                rule_cfg=rule_cfg,
                allow_late_override=False,
            )
            assignee_id = int(row.updated_by or row.created_by or actor_id)
            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-054",
                target_entity_type="LIVE_SCHEDULE_ITEM",
                target_entity_key=f"{row.schedule_code}:{ctx.spu.spu_code}",
                error_summary=(
                    f"直播场次 {row.schedule_code} 商品 {ctx.spu.spu_code} 资料逾期未过审："
                    + "；".join(eval_res.reject_reasons)
                ),
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "schedule_code": row.schedule_code,
                    "spu_code": ctx.spu.spu_code,
                    "reject_reasons": eval_res.reject_reasons,
                    "field_completion_rate": eval_res.field_completion_rate,
                },
                actor_user_id=actor_id,
                now=current_time,
            )
            cons = dict(eval_res.consistency_check_json)
            cons["ticket_no"] = alert_res.ticket_no
            row.field_completion_rate = eval_res.field_completion_rate
            row.consistency_check_json = cons
            row.audit_status = "RETURNED_FIX"
            row.updated_by = actor_id
            rejected_items.append(
                LiveScheduleRejectedItem(
                    schedule_code=row.schedule_code,
                    spu_code=ctx.spu.spu_code,
                    spu_name=ctx.spu.spu_name,
                    field_completion_rate=eval_res.field_completion_rate,
                    audit_status="RETURNED_FIX",
                    reject_reasons=eval_res.reject_reasons,
                    ticket_no=alert_res.ticket_no,
                )
            )

        await session.flush()
        audit_row = await write_audit_log(
            session,
            module_code="M02_LIVE_SCHEDULE",
            action_code="LIVE_SCHEDULE_DEADLINE_PATROL",
            entity_type="prod_live_schedule_item",
            entity_id=(norm_sched or "ALL_OVERDUE")[:64],
            before_snapshot={},
            after_snapshot={
                "overdue_count": len(rejected_items),
                "rejected_spus": [r.spu_code for r in rejected_items],
                "tickets": [r.ticket_no for r in rejected_items if r.ticket_no],
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-LIVE-DEADLINE(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        item_dtos = [
            _row_to_item_detail(r, contexts[r.spu_id], now=current_time)
            for r in overdue_rows
            if r.spu_id in contexts
        ]
        return LiveScheduleSubmitAuditResponse(
            action="DEADLINE_PATROL",
            schedule_id=norm_sched or "ALL_OVERDUE",
            schedule_code=norm_sched or "ALL_OVERDUE",
            channel_code=overdue_rows[0].channel_code,
            live_start_at=to_shanghai_iso(overdue_rows[0].live_start_at),
            submit_deadline=to_shanghai_iso(overdue_rows[0].submit_deadline),
            completion_rate=_calc_avg_completion_rate(list(overdue_rows)),
            total_items=len(overdue_rows),
            approved_count=0,
            filling_count=0,
            returned_count=len(overdue_rows),
            passed_spus=[],
            rejected_spus=rejected_items,
            items=item_dtos,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current_time),
        )

    # ------------------------------------------------------------------
    # Branch B: SUBMIT_CHECK & HEAD_AUDIT
    # ------------------------------------------------------------------
    if not req.schedule_code or not req.schedule_code.strip():
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "必须传入有效的直播场次编码(schedule_code)")
    norm_sched = req.schedule_code.strip().upper()
    if not SCHEDULE_CODE_RE.match(norm_sched):
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"直播场次编码格式不规范({norm_sched})：须为4~32位大写字母/数字/连字符/下划线",
        )

    existing_rows = list(
        (
            await session.execute(
                select(ProdLiveScheduleItem)
                .where(
                    ProdLiveScheduleItem.schedule_code == norm_sched,
                    ProdLiveScheduleItem.is_deleted.is_(False),
                )
                .order_by(ProdLiveScheduleItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    existing_by_spu_id: dict[int, ProdLiveScheduleItem] = {r.spu_id: r for r in existing_rows}

    # Resolve schedule-level channel, live_start_at & submit_deadline
    if req.live_start_at is not None:
        live_start = _to_shanghai(req.live_start_at)
    elif existing_rows:
        live_start = _to_shanghai(existing_rows[0].live_start_at)
    else:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "新建直播排期场次时必须传入计划开播时间(live_start_at)")

    if req.submit_deadline is not None:
        deadline = _to_shanghai(req.submit_deadline)
    elif existing_rows:
        deadline = _to_shanghai(existing_rows[0].submit_deadline)
    else:
        deadline = live_start - timedelta(hours=default_deadline_hours)

    if deadline >= live_start:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "资料提交截止时间(submit_deadline)必须早于计划开播时间(live_start_at)",
        )

    channel_code = (
        existing_rows[0].channel_code if (existing_rows and not req.items) else req.channel_code
    )

    if req.action == "SUBMIT_CHECK" and not req.items:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "SUBMIT_CHECK 至少须提交 1 条商品排期明细(items)")
    if req.action == "HEAD_AUDIT" and not req.items and not existing_rows:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"直播排期场次不存在或无待审核商品: {norm_sched}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    # Deduplicate submitted spu_codes & check existence + HARD 42211 gate on promotion_paused=True
    submitted_spu_map: dict[str, ProdSpuMaster] = {}
    if req.items:
        seen_req_codes: set[str] = set()
        ordered_codes: list[str] = []
        for it in req.items:
            c = it.spu_code.strip().upper()
            if c in seen_req_codes:
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"同一次提交中存在重复货号: {c}",
                )
            seen_req_codes.add(c)
            ordered_codes.append(c)

        found_spus = (
            await session.execute(
                select(ProdSpuMaster).where(
                    ProdSpuMaster.spu_code.in_(ordered_codes),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        submitted_spu_map = {s.spu_code: s for s in found_spus}
        missing_spus = [c for c in ordered_codes if c not in submitted_spu_map]
        if missing_spus:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"以下商品主数据不存在: {', '.join(missing_spus)}",
                http_status=status.HTTP_404_NOT_FOUND,
            )

        # HARD GATE (REQ-012 Branch A / DoD / API-012 42211): Zero DB writes if ANY submitted SPU is paused!
        paused_codes = [c for c in ordered_codes if submitted_spu_map[c].promotion_paused]
        if paused_codes:
            raise BizError(
                ErrorCode.PROMOTION_PAUSED_SPU_BLOCKED,
                f"含已标记暂停推广(ERP异常)商品禁止进入排期: {', '.join(paused_codes)}",
                data={"paused_spu_codes": paused_codes},
            )

    all_spu_ids = sorted(
        {r.spu_id for r in existing_rows} | {s.id for s in submitted_spu_map.values()}
    )
    contexts = await _load_spu_audit_contexts(
        session,
        all_spu_ids,
        now=current_time,
        live_start_at=live_start,
    )

    # Upsert submitted items (with optimistic lock 40901 + supplier weekly capacity writeback)
    synced_capacities: list[SupplierCapacitySyncItem] = []
    target_rows: list[ProdLiveScheduleItem] = []

    if req.items:
        for item_in in req.items:
            spu = submitted_spu_map[item_in.spu_code.strip().upper()]
            ctx = contexts[spu.id]
            existing = existing_by_spu_id.get(spu.id)

            # Resolve supplier weekly capacity: explicit input -> existing row -> supplier default (>0)
            eff_capacity = item_in.supplier_weekly_capacity
            if eff_capacity is None:
                if existing is not None and existing.supplier_weekly_capacity is not None:
                    eff_capacity = existing.supplier_weekly_capacity
                elif ctx.supplier is not None and ctx.supplier.weekly_capacity_qty > 0:
                    eff_capacity = ctx.supplier.weekly_capacity_qty

            eff_price = (
                quantize_money(item_in.live_planned_price)
                if item_in.live_planned_price is not None
                else None
            )
            eff_stock = item_in.planned_stock_qty
            eff_handcard = (
                item_in.handcard_selling_points.strip()
                if item_in.handcard_selling_points is not None
                else None
            )

            # Atomic supplier weekly capacity writeback (REQ-012 / REQ-048)
            if (
                item_in.supplier_weekly_capacity is not None
                and ctx.supplier is not None
                and ctx.supplier.profile_status != "ELIMINATED"
                and ctx.supplier.weekly_capacity_qty != item_in.supplier_weekly_capacity
            ):
                prev_cap = int(ctx.supplier.weekly_capacity_qty)
                ctx.supplier.weekly_capacity_qty = int(item_in.supplier_weekly_capacity)
                ctx.supplier.updated_by = actor_id
                synced_capacities.append(
                    SupplierCapacitySyncItem(
                        spu_code=spu.spu_code,
                        supplier_code=ctx.supplier.supplier_code,
                        supplier_name=ctx.supplier.supplier_name,
                        previous_weekly_capacity=prev_cap,
                        new_weekly_capacity=int(item_in.supplier_weekly_capacity),
                    )
                )

            if existing is None:
                new_row = ProdLiveScheduleItem(
                    schedule_code=norm_sched,
                    channel_code=channel_code,
                    live_start_at=live_start,
                    submit_deadline=deadline,
                    spu_id=spu.id,
                    live_planned_price=eff_price,
                    planned_stock_qty=eff_stock,
                    handcard_selling_points=eff_handcard,
                    supplier_weekly_capacity=eff_capacity,
                    field_completion_rate=0,
                    consistency_check_json={},
                    audit_status="FILLING",
                    created_by=actor_id,
                    updated_by=actor_id,
                )
                session.add(new_row)
                await session.flush()
                existing_by_spu_id[spu.id] = new_row
                existing_rows.append(new_row)
                target_rows.append(new_row)
            else:
                expected_ver = item_in.version if item_in.version is not None else existing.version
                assert_version_match(
                    existing,
                    expected_ver,
                    entity_type="prod_live_schedule_item",
                    entity_id=f"{norm_sched}:{spu.spu_code}",
                )
                updated_row = await update_with_version(
                    session,
                    ProdLiveScheduleItem,
                    entity_id=existing.id,
                    expected_version=expected_ver,
                    values={
                        "channel_code": channel_code,
                        "live_start_at": live_start,
                        "submit_deadline": deadline,
                        "live_planned_price": eff_price,
                        "planned_stock_qty": eff_stock,
                        "handcard_selling_points": eff_handcard,
                        "supplier_weekly_capacity": eff_capacity,
                    },
                    updated_by=actor_id,
                )
                assert updated_row is not None
                existing_by_spu_id[spu.id] = updated_row
                existing_rows = [
                    updated_row if r.id == updated_row.id else r for r in existing_rows
                ]
                target_rows.append(updated_row)
    else:
        target_rows = list(existing_rows)

    # Evaluate every target item (TC-011 partial-pass isolation)
    passed_spus: list[str] = []
    rejected_spus: list[LiveScheduleRejectedItem] = []
    allow_override = bool(req.allow_late_override and req.action == "HEAD_AUDIT")

    for row in target_rows:
        ctx = contexts[row.spu_id]
        eval_res = _evaluate_schedule_item(
            ctx=ctx,
            live_planned_price=row.live_planned_price,
            planned_stock_qty=row.planned_stock_qty,
            handcard_selling_points=row.handcard_selling_points,
            supplier_weekly_capacity=row.supplier_weekly_capacity,
            submit_deadline=row.submit_deadline,
            now=current_time,
            rule_cfg=rule_cfg,
            allow_late_override=allow_override,
        )

        cons = dict(eval_res.consistency_check_json)
        if eval_res.passed:
            next_status: LiveAuditStatus = (
                "APPROVED_FOR_LIVE" if req.action == "HEAD_AUDIT" else "FILLING"
            )
            cons["ticket_no"] = None
            row.field_completion_rate = eval_res.field_completion_rate
            row.consistency_check_json = cons
            row.audit_status = next_status
            row.updated_by = actor_id
            passed_spus.append(ctx.spu.spu_code)
        else:
            assignee_id = int(row.created_by or actor_id)
            alert_res = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-054",
                target_entity_type="LIVE_SCHEDULE_ITEM",
                target_entity_key=f"{row.schedule_code}:{ctx.spu.spu_code}",
                error_summary=(
                    f"直播场次 {row.schedule_code} 商品 {ctx.spu.spu_code} 准入校验未通过："
                    + "；".join(eval_res.reject_reasons)
                ),
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "schedule_code": row.schedule_code,
                    "spu_code": ctx.spu.spu_code,
                    "field_completion_rate": eval_res.field_completion_rate,
                    "reject_reasons": eval_res.reject_reasons,
                },
                actor_user_id=actor_id,
                now=current_time,
            )
            cons["ticket_no"] = alert_res.ticket_no
            row.field_completion_rate = eval_res.field_completion_rate
            row.consistency_check_json = cons
            row.audit_status = "RETURNED_FIX"
            row.updated_by = actor_id
            rejected_spus.append(
                LiveScheduleRejectedItem(
                    schedule_code=row.schedule_code,
                    spu_code=ctx.spu.spu_code,
                    spu_name=ctx.spu.spu_name,
                    field_completion_rate=eval_res.field_completion_rate,
                    audit_status="RETURNED_FIX",
                    reject_reasons=eval_res.reject_reasons,
                    ticket_no=alert_res.ticket_no,
                )
            )

    await session.flush()

    audit_row = await write_audit_log(
        session,
        module_code="M02_LIVE_SCHEDULE",
        action_code=f"LIVE_SCHEDULE_{req.action}",
        entity_type="prod_live_schedule_item",
        entity_id=norm_sched[:64],
        before_snapshot={},
        after_snapshot={
            "schedule_code": norm_sched,
            "action": req.action,
            "passed_spus": passed_spus,
            "rejected_spus": [r.model_dump() for r in rejected_spus],
            "synced_supplier_capacities": [c.model_dump() for c in synced_capacities],
            "items_snapshot": [serialize_audit_snapshot(r) for r in target_rows[:10]],
            "operator_note": req.operator_note or "",
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    refreshed_rows = list(
        (
            await session.execute(
                select(ProdLiveScheduleItem)
                .where(
                    ProdLiveScheduleItem.schedule_code == norm_sched,
                    ProdLiveScheduleItem.is_deleted.is_(False),
                )
                .order_by(ProdLiveScheduleItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    all_dtos = [
        _row_to_item_detail(r, contexts[r.spu_id], now=current_time)
        for r in refreshed_rows
        if r.spu_id in contexts
    ]
    approved_cnt = sum(1 for r in refreshed_rows if r.audit_status == "APPROVED_FOR_LIVE")
    filling_cnt = sum(1 for r in refreshed_rows if r.audit_status == "FILLING")
    returned_cnt = sum(1 for r in refreshed_rows if r.audit_status == "RETURNED_FIX")

    return LiveScheduleSubmitAuditResponse(
        action=req.action,
        schedule_id=norm_sched,
        schedule_code=norm_sched,
        channel_code=channel_code,
        live_start_at=to_shanghai_iso(live_start),
        submit_deadline=to_shanghai_iso(deadline),
        completion_rate=_calc_avg_completion_rate(refreshed_rows),
        total_items=len(refreshed_rows),
        approved_count=approved_cnt,
        filling_count=filling_cnt,
        returned_count=returned_cnt,
        passed_spus=passed_spus,
        rejected_spus=rejected_spus,
        synced_supplier_capacities=synced_capacities,
        items=all_dtos,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current_time),
    )


async def count_live_schedule_items(session: AsyncSession) -> int:
    """Helper returning active live schedule row count."""
    return int(
        (
            await session.execute(
                select(func.count(ProdLiveScheduleItem.id)).where(
                    ProdLiveScheduleItem.is_deleted.is_(False)
                )
            )
        ).scalar_one()
    )
