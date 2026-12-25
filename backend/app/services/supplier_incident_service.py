"""Business service for DEV-025 API-014: 7 supplier fulfillment incidents & 5 major dual-sign.

Enforces:
- REQ-017 / RULE-016 / TC-016:
  * Exact 7 fulfillment incident categories (`DELIVERY_DELAY`, `DOC_ERROR`, `PRICE_MISMATCH`,
    `STOCK_MISMATCH`, `SHORT_OR_WRONG_SHIP`, `QUALITY_DEFECT`, `AFTERSALE_TIMEOUT`).
  * Exact 5 major commercial matters (`COOP_STATUS`, `ELIMINATE`, `PRICE_CHANGE`, `DEDUCTION`,
    `TERMS_CHANGE`) forced into strict serial dual-sign:
    `PENDING_DEPT_HEAD` (商品/采购主管初审) -> `PENDING_GM` (总经理终审) -> `CLOSED_EXECUTED`.
  * Master `sup_supplier_profile` & `prod_sku_master.unit_cost_price` remain 100% LOCKED after
    Step 1 (`DEPT_HEAD_APPROVE`, `supplier_updated=False`) and mutate atomically ONLY inside
    Step 2 (`GM_APPROVE`, `supplier_updated=True`) with full before/after `gov_audit_log`.
  * Strict security gates: `40302` (non-GM GM-step), `40303` (anti-self-review / same-person
    dual-sign), `40304` (skipping Step 1 / unauthorized Step 1 / `CLOSE_NORMAL` on major matter).
  * 48h unclosed escalation (`OVERDUE_PATROL`) triggering `CHK-NEW1` yellow alert via `AlertEngine`.
  * Pure `Decimal` arithmetic (zero `float`), `40901` optimistic lock, `RULE-036` physical stripping.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, cast

from fastapi import status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext, record_security_audit
from app.models.governance import SysUser
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupFulfillmentIncident, SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, quantize_money, to_shanghai_iso
from app.schemas.supplier import (
    ApprovalStage,
    MajorChangeType,
    SupplierIncidentItem,
    SupplierIncidentStatus,
    SupplierIncidentType,
    SupplierIncidentWorkflowRequest,
    SupplierIncidentWorkflowResponse,
)

_TWO_DP = Decimal("0.01")
_ZERO = Decimal("0.00")
DEFAULT_INCIDENT_OVERDUE_HOURS = 48

INCIDENT_TYPE_LABELS: dict[SupplierIncidentType, str] = {
    "DELIVERY_DELAY": "交期延期",
    "DOC_ERROR": "资料错误",
    "PRICE_MISMATCH": "价格不一致",
    "STOCK_MISMATCH": "库存不符",
    "SHORT_OR_WRONG_SHIP": "少发错发",
    "QUALITY_DEFECT": "质量问题",
    "AFTERSALE_TIMEOUT": "售后处理超时",
}

MAJOR_CHANGE_LABELS: dict[MajorChangeType, str] = {
    "NONE": "一般履约异常(无重大变更)",
    "COOP_STATUS": "合作准入/暂停调整",
    "ELIMINATE": "淘汰拉黑停用",
    "PRICE_CHANGE": "供货单价变更",
    "DEDUCTION": "违约扣款",
    "TERMS_CHANGE": "合同/结算条款变更",
}

_ACTIVE_INCIDENT_STATUSES: tuple[str, ...] = (
    "OPEN",
    "RECTIFYING",
    "PENDING_DEPT_HEAD",
    "PENDING_GM",
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _exact_hours_between(start_dt: datetime, end_dt: datetime) -> Decimal:
    """Pure integer-microsecond -> Decimal hours (zero float)."""
    s = _to_shanghai(start_dt)
    e = _to_shanghai(end_dt)
    delta = e - s
    total_micro = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    if total_micro < 0:
        return _ZERO
    return (Decimal(total_micro) / Decimal(3_600_000_000)).quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _resolve_approval_stage(
    incident_status: SupplierIncidentStatus,
    major_change_type: MajorChangeType,
) -> ApprovalStage:
    if incident_status == "CLOSED_EXECUTED":
        return "DUAL_APPROVED_EXECUTED" if major_change_type != "NONE" else "NORMAL_CLOSED"
    return cast(ApprovalStage, incident_status)


async def _load_user_names(session: AsyncSession, user_ids: set[int]) -> dict[int, str]:
    valid_ids = {uid for uid in user_ids if uid and uid > 0}
    if not valid_ids:
        return {}
    rows = (
        await session.execute(select(SysUser.id, SysUser.real_name).where(SysUser.id.in_(valid_ids)))
    ).all()
    return {int(uid): str(name) for uid, name in rows}


def _incident_to_dto(
    inc: SupFulfillmentIncident,
    sup: SupSupplierProfile,
    user_names: dict[int, str],
    *,
    now: datetime,
    overdue_hours: int = DEFAULT_INCIDENT_OVERDUE_HOURS,
) -> SupplierIncidentItem:
    inc_type = cast(SupplierIncidentType, inc.incident_type)
    major_type = cast(MajorChangeType, inc.major_change_type)
    inc_status = cast(SupplierIncidentStatus, inc.incident_status)
    payload = dict(inc.change_payload_json or {})

    elapsed = _exact_hours_between(inc.created_at, now)
    is_overdue = inc_status in _ACTIVE_INCIDENT_STATUSES and elapsed >= Decimal(overdue_hours)

    target_status_raw = payload.get("target_profile_status")
    target_status = str(target_status_raw) if target_status_raw else None
    cur_price_raw = payload.get("current_unit_cost_price")
    prop_price_raw = payload.get("proposed_unit_cost_price")
    prop_terms_raw = payload.get("proposed_settlement_terms")

    return SupplierIncidentItem(
        id=inc.id,
        incident_no=inc.incident_no,
        supplier_id=inc.supplier_id,
        supplier_code=sup.supplier_code,
        supplier_name=sup.supplier_name,
        supplier_profile_status=sup.profile_status,
        related_spu_code=inc.related_spu_code,
        related_po_no=inc.related_po_no,
        incident_type=inc_type,
        incident_type_label=INCIDENT_TYPE_LABELS[inc_type],
        incident_desc=inc.incident_desc,
        rectify_result=inc.rectify_result,
        major_change_type=major_type,
        major_change_label=MAJOR_CHANGE_LABELS[major_type],
        is_major_change=(major_type != "NONE"),
        target_profile_status=target_status,
        deduction_amount=str(quantize_money(inc.deduction_amount)),
        current_unit_cost_price=str(cur_price_raw) if cur_price_raw is not None else None,
        proposed_unit_cost_price=str(prop_price_raw) if prop_price_raw is not None else None,
        proposed_settlement_terms=dict(prop_terms_raw) if isinstance(prop_terms_raw, dict) else None,
        change_payload_json=payload,
        dept_head_approver_id=inc.dept_head_approver_id,
        dept_head_approver_name=(
            user_names.get(inc.dept_head_approver_id) if inc.dept_head_approver_id else None
        ),
        dept_head_approved_at=(
            to_shanghai_iso(inc.dept_head_approved_at) if inc.dept_head_approved_at else None
        ),
        gm_approver_id=inc.gm_approver_id,
        gm_approver_name=user_names.get(inc.gm_approver_id) if inc.gm_approver_id else None,
        gm_approved_at=to_shanghai_iso(inc.gm_approved_at) if inc.gm_approved_at else None,
        incident_status=inc_status,
        approval_stage=_resolve_approval_stage(inc_status, major_type),
        is_overdue_48h=is_overdue,
        elapsed_hours=str(elapsed),
        created_by=inc.created_by,
        created_by_name=user_names.get(inc.created_by, "系统" if inc.created_by == 0 else f"用户#{inc.created_by}"),
        version=inc.version,
        created_at=to_shanghai_iso(inc.created_at),
        updated_at=to_shanghai_iso(inc.updated_at),
    )


async def list_supplier_incidents(
    session: AsyncSession,
    *,
    supplier_id: int | None = None,
    supplier_code: str | None = None,
    incident_type: str | None = None,
    major_change_type: str | None = None,
    incident_status: str | None = None,
    overdue_only: bool = False,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PaginatedData[SupplierIncidentItem]:
    """Paginated supplier fulfillment incident & dual-sign ledger for PAGE-006 Tab 2."""
    current = _to_shanghai(now)
    stmt = (
        select(SupFulfillmentIncident, SupSupplierProfile)
        .join(SupSupplierProfile, SupFulfillmentIncident.supplier_id == SupSupplierProfile.id)
        .where(SupFulfillmentIncident.is_deleted.is_(False))
    )
    if supplier_id is not None:
        stmt = stmt.where(SupFulfillmentIncident.supplier_id == supplier_id)
    if supplier_code and supplier_code.strip():
        stmt = stmt.where(SupSupplierProfile.supplier_code == supplier_code.strip().upper())
    if incident_type and incident_type.strip():
        it = incident_type.strip().upper()
        if it not in INCIDENT_TYPE_LABELS:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法履约异常类别: {incident_type}")
        stmt = stmt.where(SupFulfillmentIncident.incident_type == it)
    if major_change_type and major_change_type.strip():
        mc = major_change_type.strip().upper()
        if mc not in MAJOR_CHANGE_LABELS:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法重大变更类别: {major_change_type}")
        stmt = stmt.where(SupFulfillmentIncident.major_change_type == mc)
    if incident_status and incident_status.strip():
        st = incident_status.strip().upper()
        if st not in (
            "OPEN",
            "RECTIFYING",
            "PENDING_DEPT_HEAD",
            "PENDING_GM",
            "CLOSED_EXECUTED",
            "REJECTED",
        ):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法异常状态枚举: {incident_status}")
        stmt = stmt.where(SupFulfillmentIncident.incident_status == st)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                SupFulfillmentIncident.incident_no.ilike(kw),
                SupFulfillmentIncident.related_spu_code.ilike(kw),
                SupFulfillmentIncident.related_po_no.ilike(kw),
                SupFulfillmentIncident.incident_desc.ilike(kw),
                SupSupplierProfile.supplier_code.ilike(kw),
                SupSupplierProfile.supplier_name.ilike(kw),
            )
        )

    rows = (
        await session.execute(
            stmt.order_by(SupFulfillmentIncident.updated_at.desc(), SupFulfillmentIncident.id.desc())
        )
    ).all()

    user_ids: set[int] = set()
    for inc, _sup in rows:
        user_ids.add(inc.created_by)
        if inc.dept_head_approver_id:
            user_ids.add(inc.dept_head_approver_id)
        if inc.gm_approver_id:
            user_ids.add(inc.gm_approver_id)
    user_names = await _load_user_names(session, user_ids)

    items = [_incident_to_dto(inc, sup, user_names, now=current) for inc, sup in rows]
    if overdue_only:
        items = [it for it in items if it.is_overdue_48h]

    total = len(items)
    sliced = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[SupplierIncidentItem](
        total=total,
        page=page,
        page_size=page_size,
        records=sliced,
    )


async def get_supplier_incident_detail(
    session: AsyncSession,
    incident_id: int,
    *,
    now: datetime | None = None,
) -> SupplierIncidentItem:
    """Fetch single supplier fulfillment incident detail (RULE-036 strips cost keys)."""
    current = _to_shanghai(now)
    row = (
        await session.execute(
            select(SupFulfillmentIncident, SupSupplierProfile)
            .join(SupSupplierProfile, SupFulfillmentIncident.supplier_id == SupSupplierProfile.id)
            .where(
                SupFulfillmentIncident.id == incident_id,
                SupFulfillmentIncident.is_deleted.is_(False),
            )
        )
    ).first()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"供应商履约异常单不存在: incident_id={incident_id}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    inc, sup = row
    uids = {inc.created_by}
    if inc.dept_head_approver_id:
        uids.add(inc.dept_head_approver_id)
    if inc.gm_approver_id:
        uids.add(inc.gm_approver_id)
    user_names = await _load_user_names(session, uids)
    return _incident_to_dto(inc, sup, user_names, now=current)


async def _prepare_major_change_payload(
    session: AsyncSession,
    sup: SupSupplierProfile,
    *,
    major_change_type: MajorChangeType,
    related_spu_code: str | None,
    deduction_amount: Decimal,
    proposed_unit_cost_price: Decimal | None,
    target_profile_status: str | None,
    proposed_settlement_terms: dict[str, Any] | None,
) -> dict[str, Any]:
    """Validate and freeze before/after snapshot for any of the 5 major commercial matters."""
    if major_change_type == "NONE":
        return {}

    payload: dict[str, Any] = {
        "major_change_type": major_change_type,
        "current_profile_status": sup.profile_status,
    }
    if deduction_amount > _ZERO:
        payload["deduction_amount"] = str(quantize_money(deduction_amount))

    if major_change_type == "ELIMINATE":
        payload["target_profile_status"] = "ELIMINATED"
        return payload

    if major_change_type == "COOP_STATUS":
        if target_profile_status not in ("ACTIVE", "PAUSED"):
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "合作状态变更(COOP_STATUS)必须指定目标状态 ACTIVE 或 PAUSED",
            )
        payload["target_profile_status"] = target_profile_status
        return payload

    if major_change_type == "DEDUCTION":
        if deduction_amount <= _ZERO:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "违约扣款重大事项(DEDUCTION)必须填写大于 0 的扣款金额",
            )
        return payload

    if major_change_type == "TERMS_CHANGE":
        if not isinstance(proposed_settlement_terms, dict) or not proposed_settlement_terms:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "合同/结算条款变更(TERMS_CHANGE)必须提供目标条款内容(proposed_settlement_terms)",
            )
        payload["current_settlement_terms"] = dict(sup.settlement_terms_json or {})
        payload["proposed_settlement_terms"] = dict(proposed_settlement_terms)
        return payload

    # PRICE_CHANGE: requires valid SPU + proposed_unit_cost_price > 0
    if not related_spu_code or not related_spu_code.strip():
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "供货单价变更(PRICE_CHANGE)必须关联有效的商品货号(related_spu_code)",
        )
    if proposed_unit_cost_price is None or proposed_unit_cost_price <= _ZERO:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "供货单价变更(PRICE_CHANGE)必须填写大于 0 的目标采购单价(proposed_unit_cost_price)",
        )
    norm_spu = related_spu_code.strip().upper()
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"关联商品 SPU 不存在: {norm_spu}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    # Snapshot current cost from SKU master or latest non-cancelled PO
    cur_sku_cost = (
        await session.execute(
            select(ProdSkuMaster.unit_cost_price)
            .where(
                ProdSkuMaster.spu_id == spu.id,
                ProdSkuMaster.is_deleted.is_(False),
                ProdSkuMaster.unit_cost_price.is_not(None),
            )
            .order_by(ProdSkuMaster.id.asc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if cur_sku_cost is None:
        cur_sku_cost = (
            await session.execute(
                select(ProcPurchaseOrder.unit_cost_price)
                .where(
                    ProcPurchaseOrder.spu_id == spu.id,
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProcPurchaseOrder.po_status.not_in(("CANCELLED", "CALC_DRAFT")),
                )
                .order_by(ProcPurchaseOrder.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    payload["spu_code"] = norm_spu
    payload["current_unit_cost_price"] = (
        str(quantize_money(Decimal(str(cur_sku_cost)))) if cur_sku_cost is not None else None
    )
    payload["proposed_unit_cost_price"] = str(quantize_money(proposed_unit_cost_price))
    return payload


async def _apply_dual_approved_major_change(
    session: AsyncSession,
    inc: SupFulfillmentIncident,
    sup: SupSupplierProfile,
    *,
    actor_user_id: int,
    approved_at: datetime,
) -> tuple[bool, dict[str, Any], dict[str, Any]]:
    """Atomically apply approved major change to master tables ONLY upon GM Step 2 sign-off."""
    major_type = cast(MajorChangeType, inc.major_change_type)
    payload = dict(inc.change_payload_json or {})
    before_master: dict[str, Any] = {
        "supplier_code": sup.supplier_code,
        "profile_status": sup.profile_status,
        "settlement_terms_json": dict(sup.settlement_terms_json or {}),
    }
    after_master: dict[str, Any] = {}

    if major_type == "NONE":
        return False, before_master, after_master

    if major_type in ("COOP_STATUS", "ELIMINATE"):
        target_st = "ELIMINATED" if major_type == "ELIMINATE" else str(payload.get("target_profile_status") or "")
        if target_st not in ("ACTIVE", "PAUSED", "ELIMINATED"):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"重大变更目标状态非法: {target_st}")
        sup.profile_status = target_st
        sup.version += 1
        sup.updated_by = actor_user_id
        after_master = {"supplier_code": sup.supplier_code, "profile_status": sup.profile_status}
        return True, before_master, after_master

    if major_type == "TERMS_CHANGE":
        prop_terms = payload.get("proposed_settlement_terms")
        if not isinstance(prop_terms, dict) or not prop_terms:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "缺失目标结算条款快照，无法生效")
        merged_terms = {**dict(sup.settlement_terms_json or {}), **prop_terms}
        sup.settlement_terms_json = merged_terms
        sup.version += 1
        sup.updated_by = actor_user_id
        after_master = {"supplier_code": sup.supplier_code, "settlement_terms_json": merged_terms}
        return True, before_master, after_master

    if major_type == "DEDUCTION":
        terms = dict(sup.settlement_terms_json or {})
        deductions = list(terms.get("approved_deductions") or [])
        deductions.append(
            {
                "incident_no": inc.incident_no,
                "deduction_amount": str(quantize_money(inc.deduction_amount)),
                "approved_at": to_shanghai_iso(approved_at),
            }
        )
        terms["approved_deductions"] = deductions
        sup.settlement_terms_json = terms
        sup.version += 1
        sup.updated_by = actor_user_id
        after_master = {
            "supplier_code": sup.supplier_code,
            "approved_deduction": str(quantize_money(inc.deduction_amount)),
        }
        return True, before_master, after_master

    # PRICE_CHANGE: atomically update all active SKUs of related_spu_code + supplier terms price ledger
    raw_prop_price = payload.get("proposed_unit_cost_price")
    norm_spu = (inc.related_spu_code or str(payload.get("spu_code") or "")).strip().upper()
    if not norm_spu or raw_prop_price is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "调价快照缺失货号或目标单价，无法生效")
    new_price = quantize_money(Decimal(str(raw_prop_price)))

    skus = (
        await session.execute(
            select(ProdSkuMaster).where(
                ProdSkuMaster.spu_code == norm_spu,
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    before_sku_costs = {s.sku_code: str(s.unit_cost_price) for s in skus}
    for s in skus:
        s.unit_cost_price = new_price
        s.version += 1
        s.updated_by = actor_user_id

    terms = dict(sup.settlement_terms_json or {})
    price_book = dict(terms.get("approved_unit_prices") or {})
    price_book[norm_spu] = str(new_price)
    terms["approved_unit_prices"] = price_book
    if inc.deduction_amount > _ZERO:
        deductions = list(terms.get("approved_deductions") or [])
        deductions.append(
            {
                "incident_no": inc.incident_no,
                "deduction_amount": str(quantize_money(inc.deduction_amount)),
                "approved_at": to_shanghai_iso(approved_at),
            }
        )
        terms["approved_deductions"] = deductions
    sup.settlement_terms_json = terms
    sup.version += 1
    sup.updated_by = actor_user_id

    before_master["sku_unit_costs"] = before_sku_costs
    after_master = {
        "supplier_code": sup.supplier_code,
        "spu_code": norm_spu,
        "new_unit_cost_price": str(new_price),
        "updated_sku_count": len(skus),
        "deduction_amount": str(quantize_money(inc.deduction_amount)),
    }
    return True, before_master, after_master


async def execute_supplier_incident_workflow(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: SupplierIncidentWorkflowRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> SupplierIncidentWorkflowResponse:
    """API-014 unified workflow: CREATE, RECTIFY, CLOSE_NORMAL, DEPT_HEAD_APPROVE, GM_APPROVE, REJECT, PATROL."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0

    # ------------------------------------------------------------------
    # Branch 1: OVERDUE_PATROL (48h unclosed escalation -> CHK-NEW1)
    # ------------------------------------------------------------------
    if req.action == "OVERDUE_PATROL":
        rule = await RuleLoader.get_rule(session, "CHK-NEW1")
        threshold_hours = (
            req.overdue_hours
            if req.overdue_hours is not None
            else (
                int(rule.get_decimal("overdue_hours", Decimal(DEFAULT_INCIDENT_OVERDUE_HOURS)))
                if rule
                else DEFAULT_INCIDENT_OVERDUE_HOURS
            )
        )
        cutoff = current - timedelta(hours=threshold_hours)
        active_rows = (
            await session.execute(
                select(SupFulfillmentIncident, SupSupplierProfile)
                .join(SupSupplierProfile, SupFulfillmentIncident.supplier_id == SupSupplierProfile.id)
                .where(
                    SupFulfillmentIncident.is_deleted.is_(False),
                    SupFulfillmentIncident.incident_status.in_(_ACTIVE_INCIDENT_STATUSES),
                )
                .order_by(SupFulfillmentIncident.created_at.asc())
            )
        ).all()

        overdue_nos: list[str] = []
        ticket_nos: list[str] = []
        for inc, sup in active_rows:
            if _to_shanghai(inc.created_at) <= cutoff:
                elapsed = _exact_hours_between(inc.created_at, current)
                inc_type = cast(SupplierIncidentType, inc.incident_type)
                alert = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-NEW1",
                    target_entity_type="SUPPLIER_INCIDENT",
                    target_entity_key=inc.incident_no,
                    error_summary=(
                        f"供应商 {sup.supplier_name}({sup.supplier_code}) 履约异常 {inc.incident_no}"
                        f"[{INCIDENT_TYPE_LABELS[inc_type]}] 已超 {elapsed}h(>={threshold_hours}h) 未闭环"
                    ),
                    assignee_user_id=inc.created_by if inc.created_by > 0 else actor_id,
                    ai_evidence_snapshot={
                        "incident_no": inc.incident_no,
                        "supplier_code": sup.supplier_code,
                        "incident_type": inc.incident_type,
                        "incident_status": inc.incident_status,
                        "elapsed_hours": str(elapsed),
                        "threshold_hours": threshold_hours,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                overdue_nos.append(inc.incident_no)
                ticket_nos.append(alert.ticket_no)

        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_OVERDUE_PATROL",
            entity_type="sup_fulfillment_incident",
            entity_id="OVERDUE_PATROL",
            before_snapshot={},
            after_snapshot={
                "checked_count": len(active_rows),
                "overdue_incident_nos": overdue_nos,
                "ticket_nos": ticket_nos,
                "threshold_hours": threshold_hours,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-SUPPLIER-INCIDENT-48H(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return SupplierIncidentWorkflowResponse(
            action="OVERDUE_PATROL",
            supplier_updated=False,
            ticket_no=ticket_nos[0] if ticket_nos else None,
            ticket_nos=ticket_nos,
            overdue_incident_nos=overdue_nos,
            checked_count=len(active_rows),
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    assert user_ctx is not None

    # ------------------------------------------------------------------
    # Branch 2: CREATE (7 fulfillment incidents + optional 5 major matters)
    # ------------------------------------------------------------------
    if req.action == "CREATE":
        if "supplier:incident:create" not in set(user_ctx.perm_codes):
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="sup_fulfillment_incident",
                entity_id="CREATE",
                user_ctx=user_ctx,
                detail={"required_perm": "supplier:incident:create"},
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.RBAC_FORBIDDEN, "当前角色无权提报供应商履约异常")

        if req.supplier_id is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "提报履约异常必须指定 supplier_id")
        if req.incident_type is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "提报履约异常必须选择七类履约异常枚举之一")
        if not req.incident_desc.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "请填写异常事实与证据描述(incident_desc)")

        sup = (
            await session.execute(
                select(SupSupplierProfile).where(
                    SupSupplierProfile.id == req.supplier_id,
                    SupSupplierProfile.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if sup is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"供应商档案不存在: supplier_id={req.supplier_id}",
                http_status=status.HTTP_404_NOT_FOUND,
            )

        raw_deduction = (
            req.deduction_amount
            if req.deduction_amount is not None
            else (req.deduction_amt if req.deduction_amt is not None else _ZERO)
        )
        deduction_dec = quantize_money(raw_deduction)
        norm_spu = (
            req.related_spu_code.strip().upper()
            if req.related_spu_code and req.related_spu_code.strip()
            else None
        )
        norm_po = req.related_po_no.strip().upper() if req.related_po_no and req.related_po_no.strip() else None

        change_payload = await _prepare_major_change_payload(
            session,
            sup,
            major_change_type=req.major_change_type,
            related_spu_code=norm_spu,
            deduction_amount=deduction_dec,
            proposed_unit_cost_price=req.proposed_unit_cost_price,
            target_profile_status=req.target_profile_status,
            proposed_settlement_terms=req.proposed_settlement_terms,
        )

        # Iron Gate: ANY of 5 major matters MUST enter PENDING_DEPT_HEAD; ordinary starts at OPEN
        init_status: SupplierIncidentStatus = (
            "PENDING_DEPT_HEAD" if req.major_change_type != "NONE" else "OPEN"
        )
        inc_no = f"INC-{current.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
        new_inc = SupFulfillmentIncident(
            incident_no=inc_no,
            supplier_id=sup.id,
            related_spu_code=norm_spu,
            related_po_no=norm_po,
            incident_type=req.incident_type,
            incident_desc=req.incident_desc.strip(),
            rectify_result=req.rectify_result.strip() or None,
            major_change_type=req.major_change_type,
            deduction_amount=deduction_dec,
            change_payload_json=change_payload,
            incident_status=init_status,
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(new_inc)
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_CREATED",
            entity_type="sup_fulfillment_incident",
            entity_id=inc_no,
            before_snapshot={},
            after_snapshot=serialize_audit_snapshot(new_inc),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        user_names = await _load_user_names(session, {user_ctx.user_id})
        dto = _incident_to_dto(new_inc, sup, user_names, now=current)
        return SupplierIncidentWorkflowResponse(
            action="CREATE",
            incident_id=new_inc.id,
            incident_no=new_inc.incident_no,
            status=init_status,
            approval_stage=dto.approval_stage,
            supplier_updated=False,
            incident=dto,
            version=new_inc.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branches 3..7 operate on an existing incident (load + optimistic lock)
    # ------------------------------------------------------------------
    if req.incident_id is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"{req.action} 必须指定有效的 incident_id")

    pair = (
        await session.execute(
            select(SupFulfillmentIncident, SupSupplierProfile)
            .join(SupSupplierProfile, SupFulfillmentIncident.supplier_id == SupSupplierProfile.id)
            .where(
                SupFulfillmentIncident.id == req.incident_id,
                SupFulfillmentIncident.is_deleted.is_(False),
            )
        )
    ).first()
    if pair is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"供应商履约异常单不存在: incident_id={req.incident_id}",
            http_status=status.HTTP_404_NOT_FOUND,
        )
    inc, sup = pair
    cur_status = cast(SupplierIncidentStatus, inc.incident_status)
    cur_major = cast(MajorChangeType, inc.major_change_type)
    expected_ver = req.version if req.version is not None else inc.version
    assert_version_match(
        inc,
        expected_ver,
        entity_type="sup_fulfillment_incident",
        entity_id=inc.incident_no,
    )
    before_inc = serialize_audit_snapshot(inc)
    roles = set(user_ctx.roles)
    perms = set(user_ctx.perm_codes)
    is_gm = RoleCode.ROLE_GM.value in roles
    is_dept_approver = "supplier:incident:dept_approve" in perms

    # ------------------------------------------------------------------
    # Branch 3: RECTIFY (supplier rectification writeback / upgrade to major)
    # ------------------------------------------------------------------
    if req.action == "RECTIFY":
        if "supplier:incident:create" not in perms:
            raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权更新供应商整改回写结果")
        if cur_status not in ("OPEN", "RECTIFYING", "REJECTED"):
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前状态 {cur_status} 不可修改整改记录",
                http_status=status.HTTP_409_CONFLICT,
            )
        if not req.rectify_result.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "请填写供应商整改回写结论(rectify_result)")

        new_major = req.major_change_type if req.major_change_type != "NONE" else cur_major
        values: dict[str, Any] = {
            "rectify_result": req.rectify_result.strip(),
            "incident_status": "PENDING_DEPT_HEAD" if new_major != "NONE" else "RECTIFYING",
        }
        if new_major != "NONE":
            raw_ded = (
                req.deduction_amount
                if req.deduction_amount is not None
                else (req.deduction_amt if req.deduction_amt is not None else inc.deduction_amount)
            )
            ded_dec = quantize_money(raw_ded)
            if req.major_change_type != "NONE" or cur_status == "REJECTED":
                payload = await _prepare_major_change_payload(
                    session,
                    sup,
                    major_change_type=new_major,
                    related_spu_code=req.related_spu_code or inc.related_spu_code,
                    deduction_amount=ded_dec,
                    proposed_unit_cost_price=req.proposed_unit_cost_price,
                    target_profile_status=req.target_profile_status,
                    proposed_settlement_terms=req.proposed_settlement_terms,
                )
                values["major_change_type"] = new_major
                values["deduction_amount"] = ded_dec
                values["change_payload_json"] = payload
                values["dept_head_approver_id"] = None
                values["dept_head_approved_at"] = None
                values["gm_approver_id"] = None
                values["gm_approved_at"] = None

        updated_inc = await update_with_version(
            session,
            SupFulfillmentIncident,
            entity_id=inc.id,
            expected_version=expected_ver,
            values=values,
            updated_by=user_ctx.user_id,
        )
        assert updated_inc is not None
        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_RECTIFIED",
            entity_type="sup_fulfillment_incident",
            entity_id=inc.incident_no,
            before_snapshot=before_inc,
            after_snapshot=serialize_audit_snapshot(updated_inc),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        user_names = await _load_user_names(session, {updated_inc.created_by})
        dto = _incident_to_dto(updated_inc, sup, user_names, now=current)
        return SupplierIncidentWorkflowResponse(
            action="RECTIFY",
            incident_id=updated_inc.id,
            incident_no=updated_inc.incident_no,
            status=dto.incident_status,
            approval_stage=dto.approval_stage,
            supplier_updated=False,
            incident=dto,
            version=updated_inc.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 4: CLOSE_NORMAL (ordinary non-major incidents ONLY)
    # ------------------------------------------------------------------
    if req.action == "CLOSE_NORMAL":
        if cur_major != "NONE":
            await record_security_audit(
                session,
                action_code="SUPPLIER_DUAL_SIGN_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "reason": "cannot_normal_close_major_change",
                    "major_change_type": cur_major,
                    "error_code": int(ErrorCode.MISSING_DUAL_SIGN_APPROVAL),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                "涉及五大重大事项变更严禁直接普通闭环，必须走完商品/采购主管初审 + 总经理终审串行双签",
            )
        if not (is_dept_approver or is_gm or "supplier:incident:create" in perms):
            raise BizError(ErrorCode.RBAC_FORBIDDEN, "无权闭环一般供应商履约异常")
        if cur_status not in ("OPEN", "RECTIFYING"):
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前状态 {cur_status} 不可执行普通闭环",
                http_status=status.HTTP_409_CONFLICT,
            )
        final_rectify = req.rectify_result.strip() or (inc.rectify_result or "").strip()
        if not final_rectify:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "闭环前必须填写供应商整改回写结论(rectify_result)")

        updated_inc = await update_with_version(
            session,
            SupFulfillmentIncident,
            entity_id=inc.id,
            expected_version=expected_ver,
            values={"rectify_result": final_rectify, "incident_status": "CLOSED_EXECUTED"},
            updated_by=user_ctx.user_id,
        )
        assert updated_inc is not None
        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_NORMAL_CLOSED",
            entity_type="sup_fulfillment_incident",
            entity_id=inc.incident_no,
            before_snapshot=before_inc,
            after_snapshot=serialize_audit_snapshot(updated_inc),
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        user_names = await _load_user_names(session, {updated_inc.created_by})
        dto = _incident_to_dto(updated_inc, sup, user_names, now=current)
        return SupplierIncidentWorkflowResponse(
            action="CLOSE_NORMAL",
            incident_id=updated_inc.id,
            incident_no=updated_inc.incident_no,
            status="CLOSED_EXECUTED",
            approval_stage="NORMAL_CLOSED",
            supplier_updated=False,
            incident=dto,
            version=updated_inc.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 5: DEPT_HEAD_APPROVE (Step 1: PENDING_DEPT_HEAD -> PENDING_GM, master LOCKED!)
    # ------------------------------------------------------------------
    if req.action == "DEPT_HEAD_APPROVE":
        if not is_dept_approver:
            await record_security_audit(
                session,
                action_code="SUPPLIER_DUAL_SIGN_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "reason": "step1_requires_prod_or_proc_dept_head",
                    "actual_roles": list(user_ctx.roles),
                    "dept_code": user_ctx.dept_code,
                    "error_code": int(ErrorCode.MISSING_DUAL_SIGN_APPROVAL),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                "重大事项初审仅限商品主管或采购主管(ROLE_DEPT_HEAD)执行",
            )
        if cur_status != "PENDING_DEPT_HEAD":
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前单据状态为 {cur_status}，仅 PENDING_DEPT_HEAD 可执行主管初审",
                http_status=status.HTTP_409_CONFLICT,
            )
        if inc.created_by == user_ctx.user_id:
            await record_security_audit(
                session,
                action_code="SOD_SELF_REVIEW_BLOCKED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "action": "DEPT_HEAD_APPROVE",
                    "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.SOD_SELF_REVIEW_FORBIDDEN,
                "职责分离限制：重大事项提报人本人禁止自审初审",
            )

        payload_copy = dict(inc.change_payload_json or {})
        if req.approval_comment.strip():
            payload_copy["dept_head_comment"] = req.approval_comment.strip()

        updated_inc = await update_with_version(
            session,
            SupFulfillmentIncident,
            entity_id=inc.id,
            expected_version=expected_ver,
            values={
                "dept_head_approver_id": user_ctx.user_id,
                "dept_head_approved_at": current,
                "incident_status": "PENDING_GM",
                "change_payload_json": payload_copy,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated_inc is not None

        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_DEPT_HEAD_APPROVED",
            entity_type="sup_fulfillment_incident",
            entity_id=inc.incident_no,
            before_snapshot=before_inc,
            after_snapshot={
                "incident_status": "PENDING_GM",
                "dept_head_approver_id": user_ctx.user_id,
                "supplier_updated": False,
                "comment": req.approval_comment.strip(),
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        user_names = await _load_user_names(session, {updated_inc.created_by, user_ctx.user_id})
        dto = _incident_to_dto(updated_inc, sup, user_names, now=current)
        return SupplierIncidentWorkflowResponse(
            action="DEPT_HEAD_APPROVE",
            incident_id=updated_inc.id,
            incident_no=updated_inc.incident_no,
            status="PENDING_GM",
            approval_stage="PENDING_GM",
            supplier_updated=False,
            incident=dto,
            version=updated_inc.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 6: GM_APPROVE (Step 2: PENDING_GM -> CLOSED_EXECUTED + atomic master mutation!)
    # ------------------------------------------------------------------
    if req.action == "GM_APPROVE":
        # Strict serial order: CANNOT skip Step 1 even if caller is ROLE_GM!
        if cur_status == "PENDING_DEPT_HEAD":
            await record_security_audit(
                session,
                action_code="SUPPLIER_DUAL_SIGN_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "reason": "cannot_skip_dept_head_step1",
                    "incident_status": cur_status,
                    "error_code": int(ErrorCode.MISSING_DUAL_SIGN_APPROVAL),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.MISSING_DUAL_SIGN_APPROVAL,
                "重大变更未经商品/采购主管初审通过，禁止总经理越级终审生效",
            )
        if not is_gm:
            await record_security_audit(
                session,
                action_code="GM_ONLY_APPROVAL_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "reason": "step2_requires_role_gm",
                    "actual_roles": list(user_ctx.roles),
                    "error_code": int(ErrorCode.GM_ONLY_ROI_LOCK),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.GM_ONLY_ROI_LOCK,
                "重大事项终审仅限总经理(ROLE_GM)签批生效，非总经理严禁越权终审",
            )
        if cur_status != "PENDING_GM":
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"当前单据状态为 {cur_status}，仅 PENDING_GM 可执行总经理终审",
                http_status=status.HTTP_409_CONFLICT,
            )
        if inc.created_by == user_ctx.user_id or inc.dept_head_approver_id == user_ctx.user_id:
            await record_security_audit(
                session,
                action_code="SOD_SELF_REVIEW_BLOCKED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={
                    "action": "GM_APPROVE",
                    "reason": "same_user_submitter_or_step1_approver",
                    "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.SOD_SELF_REVIEW_FORBIDDEN,
                "职责分离限制：终审人不得与提报人或初审主管为同一人",
            )

        payload_copy = dict(inc.change_payload_json or {})
        if req.approval_comment.strip():
            payload_copy["gm_comment"] = req.approval_comment.strip()

        updated_inc = await update_with_version(
            session,
            SupFulfillmentIncident,
            entity_id=inc.id,
            expected_version=expected_ver,
            values={
                "gm_approver_id": user_ctx.user_id,
                "gm_approved_at": current,
                "incident_status": "CLOSED_EXECUTED",
                "change_payload_json": payload_copy,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated_inc is not None

        supplier_updated, before_master, after_master = await _apply_dual_approved_major_change(
            session,
            updated_inc,
            sup,
            actor_user_id=user_ctx.user_id,
            approved_at=current,
        )
        await session.flush()

        audit_row = await write_audit_log(
            session,
            module_code="M02_SUPPLIER",
            action_code="SUPPLIER_INCIDENT_GM_DUAL_APPROVED",
            entity_type="sup_fulfillment_incident",
            entity_id=inc.incident_no,
            before_snapshot={"incident": before_inc, "master": before_master},
            after_snapshot={
                "incident": serialize_audit_snapshot(updated_inc),
                "master": after_master,
                "supplier_updated": supplier_updated,
                "comment": req.approval_comment.strip(),
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        uids = {updated_inc.created_by, user_ctx.user_id}
        if updated_inc.dept_head_approver_id:
            uids.add(updated_inc.dept_head_approver_id)
        user_names = await _load_user_names(session, uids)
        dto = _incident_to_dto(updated_inc, sup, user_names, now=current)
        return SupplierIncidentWorkflowResponse(
            action="GM_APPROVE",
            incident_id=updated_inc.id,
            incident_no=updated_inc.incident_no,
            status="CLOSED_EXECUTED",
            approval_stage="DUAL_APPROVED_EXECUTED",
            supplier_updated=supplier_updated,
            incident=dto,
            version=updated_inc.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 7: REJECT (master remains 100% untouched)
    # ------------------------------------------------------------------
    if cur_status == "PENDING_DEPT_HEAD":
        if not (is_dept_approver or is_gm):
            await record_security_audit(
                session,
                action_code="SUPPLIER_DUAL_SIGN_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={"reason": "reject_step1_requires_dept_head_or_gm"},
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.MISSING_DUAL_SIGN_APPROVAL, "仅商品/采购主管或总经理可驳回待初审重大变更")
    elif cur_status == "PENDING_GM":
        if not is_gm:
            await record_security_audit(
                session,
                action_code="GM_ONLY_APPROVAL_DENIED",
                entity_type="sup_fulfillment_incident",
                entity_id=inc.incident_no,
                user_ctx=user_ctx,
                detail={"reason": "reject_step2_requires_gm"},
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.GM_ONLY_ROI_LOCK, "待总经理终审单据仅限总经理(ROLE_GM)驳回")
    else:
        raise BizError(
            ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
            f"当前状态 {cur_status} 不支持驳回操作",
            http_status=status.HTTP_409_CONFLICT,
        )

    payload_copy = dict(inc.change_payload_json or {})
    if req.approval_comment.strip():
        payload_copy["reject_reason"] = req.approval_comment.strip()

    updated_inc = await update_with_version(
        session,
        SupFulfillmentIncident,
        entity_id=inc.id,
        expected_version=expected_ver,
        values={"incident_status": "REJECTED", "change_payload_json": payload_copy},
        updated_by=user_ctx.user_id,
    )
    assert updated_inc is not None

    audit_row = await write_audit_log(
        session,
        module_code="M02_SUPPLIER",
        action_code="SUPPLIER_INCIDENT_REJECTED",
        entity_type="sup_fulfillment_incident",
        entity_id=inc.incident_no,
        before_snapshot=before_inc,
        after_snapshot={
            "incident_status": "REJECTED",
            "reject_reason": req.approval_comment.strip(),
            "supplier_updated": False,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    uids = {updated_inc.created_by}
    if updated_inc.dept_head_approver_id:
        uids.add(updated_inc.dept_head_approver_id)
    user_names = await _load_user_names(session, uids)
    dto = _incident_to_dto(updated_inc, sup, user_names, now=current)
    return SupplierIncidentWorkflowResponse(
        action="REJECT",
        incident_id=updated_inc.id,
        incident_no=updated_inc.incident_no,
        status="REJECTED",
        approval_stage="REJECTED",
        supplier_updated=False,
        incident=dto,
        version=updated_inc.version,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )
