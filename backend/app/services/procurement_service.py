"""Business service for DEV-019 API-030: 3-factor PO calc, CHK-045 hard intercept & GM approval.

Enforces:
- REQ-047 / RULE-032: Pure-Decimal 3-factor calculation & Hamilton SKU size split.
- REQ-016 / REQ-048: Active supplier (`42221`) & manual capacity verification (`42220`).
- REQ-049 / REQ-050 / RULE-033: Dynamic `CHK-045` (`>20%` inflation or `>10%` size ratio) hard-lock
  into `RISK_INTERCEPTED` + `CHK-044` historical/category price diff alert.
- Walkthrough Path 2 & Redline #4: `RISK_INTERCEPTED` blocks submitter self-review & non-GM
  unilateral `FORCE_APPROVE` (`403 / 40303` + immutable audit + 0 DB mutation); ONLY non-self
  `ROLE_GM` may execute `APPROVE_INTERCEPTED` / `FORCE_APPROVE`.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext, record_security_audit
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.rules.procurement_engine import (
    DEFAULT_MAX_OVER_CAT_AVG_PCT,
    DEFAULT_MAX_OVER_HIST_PCT,
    DEFAULT_MAX_OVER_ORDER_RATE_PCT,
    DEFAULT_MAX_SIZE_RATIO_DEV_PCT,
    calc_reorder_forecast_range,
    calc_three_factor_purchase_qty,
    evaluate_purchase_order_risk,
    evaluate_shipment_deviation,
    q2,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, quantize_money, to_shanghai_iso
from app.schemas.procurement import (
    CalcAndSubmitPoRequest,
    CalcAndSubmitPoResponse,
    ForecastBasisItem,
    ForecastRangeDto,
    InboundDiffItem,
    PoSkuLineItem,
    PurchaseOrderDetailResponse,
    PurchaseOrderItem,
    PurchaseOrderStatus,
    PurchaseOrderType,
)
from app.services.procurement_collab_service import (
    build_enriched_supplier_capacity_summary,
    compute_spu_price_compare,
    process_live_sales_tiers,
    run_reorder_forecast_step,
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _lines_from_po(po: ProcPurchaseOrder) -> list[PoSkuLineItem]:
    lines: list[PoSkuLineItem] = []
    raw_lines = po.sku_order_lines_json or []
    total_manual = max(po.manual_total_order_qty, 1)
    for row in raw_lines:
        if not isinstance(row, dict):
            continue
        code = str(row.get("sku_code") or "").strip().upper()
        if not code:
            continue
        m_qty = int(row.get("manual_qty") or 0)
        ai_qty = int(row.get("ai_suggest_qty") or 0)
        share = q2((Decimal(m_qty) / Decimal(total_manual)) * Decimal("100"))
        hr = row.get("hist_size_ratio")
        lines.append(
            PoSkuLineItem(
                sku_code=code,
                ai_suggest_qty=ai_qty,
                manual_qty=m_qty,
                hist_size_ratio=str(hr) if hr is not None else None,
                actual_size_share_pct=str(share),
            )
        )
    return lines


def _po_to_dto(
    po: ProcPurchaseOrder,
    spu_name: str,
    supplier_code: str,
    supplier_name: str,
    *,
    today: date,
) -> PurchaseOrderItem:
    is_overdue = (
        po.po_status in ("APPROVED", "ORDERED", "PARTIAL_INBOUND")
        and today > po.promised_delivery_date
    )
    return PurchaseOrderItem(
        po_id=po.id,
        po_no=po.po_no,
        order_type=cast(PurchaseOrderType, po.order_type),
        spu_id=po.spu_id,
        spu_code=po.spu_code,
        spu_name=spu_name,
        supplier_id=po.supplier_id,
        supplier_code=supplier_code,
        supplier_name=supplier_name,
        forecast_three_factors_json=dict(po.forecast_three_factors_json or {}),
        sku_order_lines=_lines_from_po(po),
        ai_total_suggest_qty=po.ai_total_suggest_qty,
        manual_total_order_qty=po.manual_total_order_qty,
        over_order_rate=str(q2(po.over_order_rate)),
        is_ratio_abnormal=po.is_ratio_abnormal,
        unit_cost_price=str(quantize_money(po.unit_cost_price)),
        total_order_amount=str(quantize_money(po.total_order_amount)),
        hist_price_diff_rate=str(q2(po.hist_price_diff_rate)),
        coop_mode_snapshot=po.coop_mode_snapshot,
        capacity_verified_flag=po.capacity_verified_flag,
        capacity_verify_note=po.capacity_verify_note,
        promised_delivery_date=po.promised_delivery_date.isoformat(),
        latest_eta_date=po.latest_eta_date.isoformat(),
        is_delivery_overdue=is_overdue,
        po_status=cast(PurchaseOrderStatus, po.po_status),
        created_by=po.created_by,
        version=po.version,
        created_at=to_shanghai_iso(po.created_at),
        updated_at=to_shanghai_iso(po.updated_at),
    )


def build_inbound_diff_dto(diff: ProcPurchaseInboundDiff, spu_code: str) -> InboundDiffItem:
    """Convert `ProcPurchaseInboundDiff` ORM row into `InboundDiffItem` DTO."""
    shp_eval = evaluate_shipment_deviation(
        ordered_qty=diff.ordered_qty,
        shipped_qty=diff.supplier_shipped_qty,
    )
    return InboundDiffItem(
        diff_id=diff.id,
        po_id=diff.po_id,
        po_no=diff.po_no,
        spu_code=spu_code,
        sku_code=diff.sku_code,
        ordered_qty=diff.ordered_qty,
        supplier_shipped_qty=diff.supplier_shipped_qty,
        shipment_diff_rate=str(shp_eval.shipment_diff_rate),
        logistics_signed_at=to_shanghai_iso(diff.logistics_signed_at)
        if diff.logistics_signed_at
        else None,
        first_inbound_at=to_shanghai_iso(diff.first_inbound_at) if diff.first_inbound_at else None,
        is_inbound_timeout=diff.is_inbound_timeout,
        inbound_timeout_24h=diff.is_inbound_timeout,
        warehouse_inbound_good_qty=diff.warehouse_inbound_good_qty,
        purchase_return_out_qty=diff.purchase_return_out_qty,
        net_inbound_qty=diff.net_inbound_qty,
        tolerance_diff_rate=str(q2(diff.tolerance_diff_rate)),
        applied_tolerance_limit_pct=str(q2(diff.applied_tolerance_limit_pct)),
        is_over_tolerance=diff.reconcile_status == "OVER_TOLERANCE",
        reconcile_status=diff.reconcile_status,
        follow_and_diff_remark=diff.follow_and_diff_remark,
        version=diff.version,
        updated_at=to_shanghai_iso(diff.updated_at),
    )


async def list_purchase_orders(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    po_status: str | None = None,
    supplier_id: int | None = None,
    intercepted_only: bool = False,
    overdue_only: bool = False,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PaginatedData[PurchaseOrderItem]:
    """Paginated purchase order list (`RULE-036` auto-strips cost fields for non-cost roles)."""
    today = _to_shanghai(now).date()
    stmt = (
        select(
            ProcPurchaseOrder,
            ProdSpuMaster.spu_name,
            SupSupplierProfile.supplier_code,
            SupSupplierProfile.supplier_name,
        )
        .join(ProdSpuMaster, ProcPurchaseOrder.spu_id == ProdSpuMaster.id)
        .join(SupSupplierProfile, ProcPurchaseOrder.supplier_id == SupSupplierProfile.id)
        .where(ProcPurchaseOrder.is_deleted.is_(False))
    )
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProcPurchaseOrder.po_no.ilike(kw),
                ProcPurchaseOrder.spu_code.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
                SupSupplierProfile.supplier_name.ilike(kw),
            )
        )
    if po_status:
        stmt = stmt.where(ProcPurchaseOrder.po_status == po_status)
    if supplier_id is not None:
        stmt = stmt.where(ProcPurchaseOrder.supplier_id == supplier_id)
    if intercepted_only:
        stmt = stmt.where(ProcPurchaseOrder.po_status == "RISK_INTERCEPTED")

    rows = (
        await session.execute(
            stmt.order_by(ProcPurchaseOrder.updated_at.desc(), ProcPurchaseOrder.id.desc())
        )
    ).all()

    items = [
        _po_to_dto(po, str(spu_name), str(s_code), str(s_name), today=today)
        for po, spu_name, s_code, s_name in rows
    ]
    if overdue_only:
        items = [it for it in items if it.is_delivery_overdue]

    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[PurchaseOrderItem](
        total=total,
        page=page,
        page_size=page_size,
        records=page_items,
    )


async def get_purchase_order_detail(
    session: AsyncSession,
    po_no: str,
    *,
    now: datetime | None = None,
) -> PurchaseOrderDetailResponse:
    """Fetch single PO detail + supplier capacity summary + inbound reconciliation rows."""
    today = _to_shanghai(now).date()
    norm_po = po_no.strip().upper()
    row = (
        await session.execute(
            select(ProcPurchaseOrder, ProdSpuMaster.spu_name, SupSupplierProfile)
            .join(ProdSpuMaster, ProcPurchaseOrder.spu_id == ProdSpuMaster.id)
            .join(SupSupplierProfile, ProcPurchaseOrder.supplier_id == SupSupplierProfile.id)
            .where(
                ProcPurchaseOrder.po_no == norm_po,
                ProcPurchaseOrder.is_deleted.is_(False),
            )
        )
    ).first()
    if row is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"采购单不存在: {norm_po}", http_status=404)

    po, spu_name, supplier = row
    cap = await build_enriched_supplier_capacity_summary(
        session,
        supplier,
        spu_id=po.spu_id,
        now=now,
    )
    diffs = (
        await session.execute(
            select(ProcPurchaseInboundDiff)
            .where(
                ProcPurchaseInboundDiff.po_id == po.id,
                ProcPurchaseInboundDiff.is_deleted.is_(False),
            )
            .order_by(ProcPurchaseInboundDiff.id.asc())
        )
    ).scalars().all()

    return PurchaseOrderDetailResponse(
        order=_po_to_dto(po, str(spu_name), supplier.supplier_code, supplier.supplier_name, today=today),
        supplier_capacity=cap,
        inbound_diffs=[build_inbound_diff_dto(d, po.spu_code) for d in diffs],
    )


async def _load_chk044_045_thresholds(
    session: AsyncSession,
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    chk045 = await RuleLoader.get_rule(session, "CHK-045")
    chk044 = await RuleLoader.get_rule(session, "CHK-044")
    max_over_order = (
        chk045.get_decimal("max_over_order_rate_pct", DEFAULT_MAX_OVER_ORDER_RATE_PCT)
        if chk045
        else DEFAULT_MAX_OVER_ORDER_RATE_PCT
    )
    max_ratio_dev = (
        chk045.get_decimal("max_size_ratio_dev_pct", DEFAULT_MAX_SIZE_RATIO_DEV_PCT)
        if chk045
        else DEFAULT_MAX_SIZE_RATIO_DEV_PCT
    )
    max_over_hist = (
        chk044.get_decimal("max_over_hist_pct", DEFAULT_MAX_OVER_HIST_PCT)
        if chk044
        else DEFAULT_MAX_OVER_HIST_PCT
    )
    max_over_cat = (
        chk044.get_decimal("max_over_cat_avg_pct", DEFAULT_MAX_OVER_CAT_AVG_PCT)
        if chk044
        else DEFAULT_MAX_OVER_CAT_AVG_PCT
    )
    return max_over_order, max_ratio_dev, max_over_hist, max_over_cat


async def calc_or_submit_purchase_order(
    session: AsyncSession,
    user_ctx: UserContext,
    req: CalcAndSubmitPoRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> CalcAndSubmitPoResponse:
    """API-030: CALC_PREVIEW, CREATE_SUBMIT_PO, REVIEW_INTERCEPTED_PO, APPROVE_PO, ISSUE/WITHDRAW/CANCEL."""
    current = _to_shanghai(now)

    # ------------------------------------------------------------------
    # DEV-024 Branch 0: LIVE_TIER (REQ-045) & FORECAST (REQ-046)
    # ------------------------------------------------------------------
    if req.step == "LIVE_TIER":
        tier_dtos, audit_id = await process_live_sales_tiers(
            session,
            user_ctx,
            items=req.live_tier_items,
            confirm_ops_tier=req.confirm_ops_tier,
            default_schedule_code=req.schedule_code,
            default_spu_code=req.spu_code,
            default_version=req.version,
            client_ip=client_ip,
            now=current,
        )
        return CalcAndSubmitPoResponse(
            step="LIVE_TIER",
            tier_label=tier_dtos[0].sales_tier_label if tier_dtos else None,
            live_tier_items=tier_dtos,
            version=tier_dtos[0].version if tier_dtos else None,
            audit_log_id=audit_id,
            operated_at=to_shanghai_iso(current),
        )

    if req.step == "FORECAST":
        return await run_reorder_forecast_step(session, req, now=current)

    max_over_order, max_ratio_dev, max_over_hist, max_over_cat = await _load_chk044_045_thresholds(session)

    # ------------------------------------------------------------------
    # Branch A: Review / Approve / Issue / Withdraw / Cancel existing PO
    # ------------------------------------------------------------------
    if req.step in (
        "REVIEW_INTERCEPTED_PO",
        "APPROVE_PO",
        "ISSUE_ORDER",
        "WITHDRAW_TO_DRAFT",
        "CANCEL_PO",
    ):
        if not req.po_no or not req.po_no.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"{req.step} 必须指定有效的 po_no")
        norm_po = req.po_no.strip().upper()
        po = (
            await session.execute(
                select(ProcPurchaseOrder).where(
                    ProcPurchaseOrder.po_no == norm_po,
                    ProcPurchaseOrder.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if po is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"采购单不存在: {norm_po}", http_status=404)

        expected_ver = req.version if req.version is not None else po.version
        assert_version_match(po, expected_ver, entity_type="proc_purchase_order", entity_id=norm_po)
        before_snap = serialize_audit_snapshot(po)
        roles = set(user_ctx.roles)
        is_gm = RoleCode.ROLE_GM.value in roles
        is_proc_head = RoleCode.ROLE_DEPT_HEAD.value in roles and user_ctx.dept_code == "PROC"

        if req.step == "WITHDRAW_TO_DRAFT":
            if po.po_status not in ("PENDING_REVIEW", "RISK_INTERCEPTED"):
                raise BizError(
                    ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                    f"仅待审或拦截态采购单允许无损撤回，当前状态为 {po.po_status}",
                    http_status=409,
                )
            new_status: PurchaseOrderStatus = "CALC_DRAFT"
        elif req.step == "CANCEL_PO":
            if po.po_status in ("COMPLETED", "CANCELLED"):
                raise BizError(
                    ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                    f"采购单已处于终态 {po.po_status}，无法取消",
                    http_status=409,
                )
            if po.po_status in ("ORDERED", "PARTIAL_INBOUND") and not (is_gm or is_proc_head):
                await record_security_audit(
                    session,
                    action_code="RBAC_FORBIDDEN",
                    entity_type="proc_purchase_order",
                    entity_id=norm_po,
                    user_ctx=user_ctx,
                    detail={"reason": "cancel_ordered_po_requires_head_or_gm"},
                    client_ip=client_ip,
                )
                raise BizError(ErrorCode.RBAC_FORBIDDEN, "已下达采购单须由采购主管或总经理审批取消")
            new_status = "CANCELLED"
        elif req.step == "ISSUE_ORDER":
            if po.po_status != "APPROVED":
                raise BizError(
                    ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                    f"仅已核准(APPROVED)采购单可正式下发供应商，当前状态为 {po.po_status}",
                    http_status=409,
                )
            new_status = "ORDERED"
        else:
            # REVIEW_INTERCEPTED_PO or APPROVE_PO
            decision = req.decision or ("APPROVE_INTERCEPTED" if po.po_status == "RISK_INTERCEPTED" else "APPROVE")

            # Strict RULE-001 Anti-Self-Review (403 / 40303 + immutable audit, 0 DB mutation!)
            if po.created_by == user_ctx.user_id and decision in (
                "APPROVE",
                "APPROVE_INTERCEPTED",
                "FORCE_APPROVE",
            ):
                await record_security_audit(
                    session,
                    action_code="SOD_SELF_REVIEW_BLOCKED",
                    entity_type="proc_purchase_order",
                    entity_id=norm_po,
                    user_ctx=user_ctx,
                    detail={
                        "step": req.step,
                        "decision": decision,
                        "po_status": po.po_status,
                        "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN),
                    },
                    client_ip=client_ip,
                )
                raise BizError(
                    ErrorCode.SOD_SELF_REVIEW_FORBIDDEN,
                    "虚高拦截/待审采购单须人工复核审批，提交人本人禁止自审放行",
                )

            if po.po_status == "RISK_INTERCEPTED":
                if decision in ("REJECT", "CANCEL"):
                    if not (is_gm or is_proc_head):
                        await record_security_audit(
                            session,
                            action_code="RBAC_FORBIDDEN",
                            entity_type="proc_purchase_order",
                            entity_id=norm_po,
                            user_ctx=user_ctx,
                            detail={"reason": "reject_intercepted_requires_head_or_gm"},
                            client_ip=client_ip,
                        )
                        raise BizError(ErrorCode.RBAC_FORBIDDEN, "仅采购主管或总经理可驳回拦截采购单")
                    new_status = "CANCELLED" if decision == "CANCEL" else "CALC_DRAFT"
                else:
                    # Walkthrough Path 2 Step 2: ONLY non-self ROLE_GM may force/special-approve RISK_INTERCEPTED!
                    if not is_gm:
                        await record_security_audit(
                            session,
                            action_code="SOD_SELF_REVIEW_BLOCKED",
                            entity_type="proc_purchase_order",
                            entity_id=norm_po,
                            user_ctx=user_ctx,
                            detail={
                                "step": req.step,
                                "decision": decision,
                                "reason": "risk_intercepted_requires_gm_special_approval",
                                "actual_roles": list(user_ctx.roles),
                                "error_code": int(ErrorCode.SOD_SELF_REVIEW_FORBIDDEN),
                            },
                            client_ip=client_ip,
                        )
                        raise BizError(
                            ErrorCode.SOD_SELF_REVIEW_FORBIDDEN,
                            "虚高拦截采购单须总经理(ROLE_GM)特批签章方可放行，普通专员或主管无权单签放行",
                        )
                    new_status = "ORDERED" if req.issue_immediately else "APPROVED"
            elif po.po_status == "PENDING_REVIEW":
                if not (is_gm or is_proc_head):
                    await record_security_audit(
                        session,
                        action_code="RBAC_FORBIDDEN",
                        entity_type="proc_purchase_order",
                        entity_id=norm_po,
                        user_ctx=user_ctx,
                        detail={"reason": "po_approval_requires_proc_head_or_gm"},
                        client_ip=client_ip,
                    )
                    raise BizError(ErrorCode.RBAC_FORBIDDEN, "仅采购主管或总经理可审批采购单")
                if decision in ("REJECT", "CANCEL"):
                    new_status = "CANCELLED" if decision == "CANCEL" else "CALC_DRAFT"
                else:
                    new_status = "ORDERED" if req.issue_immediately else "APPROVED"
            else:
                raise BizError(
                    ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                    f"采购单当前状态为 {po.po_status}，无法执行审批动作",
                    http_status=409,
                )

        updated_po = await update_with_version(
            session,
            ProcPurchaseOrder,
            entity_id=po.id,
            expected_version=expected_ver,
            values={"po_status": new_status},
            updated_by=user_ctx.user_id,
        )
        assert updated_po is not None

        audit_row = await write_audit_log(
            session,
            module_code="M05_PROCUREMENT",
            action_code=f"PO_{req.step}",
            entity_type="proc_purchase_order",
            entity_id=norm_po,
            before_snapshot=before_snap,
            after_snapshot={
                "po": serialize_audit_snapshot(updated_po),
                "decision": req.decision or "",
                "review_comment": req.review_comment,
            },
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        return CalcAndSubmitPoResponse(
            step=req.step,
            po_no=updated_po.po_no,
            po_status=cast(PurchaseOrderStatus, updated_po.po_status),
            ai_total_suggest_qty=updated_po.ai_total_suggest_qty,
            manual_total_order_qty=updated_po.manual_total_order_qty,
            over_order_rate=str(q2(updated_po.over_order_rate)),
            is_inflated=updated_po.po_status == "RISK_INTERCEPTED",
            is_ratio_abnormal=updated_po.is_ratio_abnormal,
            unit_cost_price=str(quantize_money(updated_po.unit_cost_price)),
            total_order_amount=str(quantize_money(updated_po.total_order_amount)),
            hist_price_diff_rate=str(q2(updated_po.hist_price_diff_rate)),
            coop_mode_snapshot=updated_po.coop_mode_snapshot,
            sku_order_lines=_lines_from_po(updated_po),
            version=updated_po.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch B: CALC_PREVIEW or CREATE_SUBMIT_PO
    # ------------------------------------------------------------------
    if not req.spu_code or req.supplier_id is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"{req.step} 必须指定 spu_code 与 supplier_id")

    norm_spu = req.spu_code.strip().upper()
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"商品 SPU 不存在: {norm_spu}", http_status=404)

    supplier = (
        await session.execute(
            select(SupSupplierProfile).where(
                SupSupplierProfile.id == req.supplier_id,
                SupSupplierProfile.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if supplier is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"供应商档案不存在: {req.supplier_id}", http_status=404)

    # Load active SKUs under this SPU
    spu_skus = (
        await session.execute(
            select(ProdSkuMaster).where(
                ProdSkuMaster.spu_id == spu.id,
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    sku_by_code = {s.sku_code: s for s in spu_skus}

    # Pre-submit hard gates (TC-015 42221 + TC-027 42220)
    effective_cap_verified = bool(req.capacity_verified_flag or req.capacity_verified)
    if req.step == "CREATE_SUBMIT_PO":
        if supplier.profile_status != "ACTIVE":
            raise BizError(
                ErrorCode.SUPPLIER_NOT_ACTIVE,
                f"供应商({supplier.supplier_name})档案未处于 ACTIVE 生效态，禁止下达正式采购单",
            )
        if not effective_cap_verified:
            raise BizError(
                ErrorCode.SUPPLIER_CAPACITY_NOT_VERIFIED,
                "下单前必须人工核实供应商排产产能并勾选确认(capacity_verified_flag=true)",
            )
        if req.unit_cost_price is None or req.unit_cost_price <= Decimal("0"):
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "提交采购单必须填写有效的含税采购单价(unit_cost_price)")
        if not req.sku_items or sum(it.manual_qty for it in req.sku_items) <= 0:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "采购单人工填报总量必须大于 0")

    # Build ratios & manual maps
    hist_ratios: dict[str, Decimal] = {}
    manual_map: dict[str, int] = {}
    for item in req.sku_items:
        code = item.sku_code.strip().upper()
        if sku_by_code and code not in sku_by_code:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"SKU {code} 不属于商品 {norm_spu}")
        manual_map[code] = manual_map.get(code, 0) + item.manual_qty
        if item.hist_size_ratio is not None:
            hist_ratios[code] = item.hist_size_ratio

    if not hist_ratios and manual_map:
        for code in manual_map:
            hist_ratios[code] = Decimal("1")
    elif not hist_ratios and sku_by_code:
        for code in sku_by_code:
            hist_ratios[code] = Decimal("1")

    lead_days = (
        req.three_factors.supplier_lead_days
        if req.three_factors.supplier_lead_days is not None
        else supplier.standard_lead_days
    )
    calc_out = calc_three_factor_purchase_qty(
        first_day_net_sales=req.three_factors.first_day_net_sales,
        first_day_weight=req.three_factors.first_day_weight,
        daily_avg_net_sales=req.three_factors.daily_avg_net_sales,
        supplier_lead_days=lead_days,
        safety_stock_days=req.three_factors.safety_stock_days,
        growth_rate_pct=req.three_factors.growth_rate_pct,
        current_good_stock=req.three_factors.current_good_stock,
        in_transit_po_qty=req.three_factors.in_transit_po_qty,
        expected_return_qty=req.three_factors.expected_return_qty,
        moq_round_step=req.three_factors.moq_round_step,
        sku_ratios=hist_ratios,
    )
    effective_ai_suggest = (
        req.ai_suggest_override
        if req.ai_suggest_override is not None
        else calc_out.ai_total_suggest_qty
    )
    sku_suggest_map = (
        calc_out.sku_suggest_map
        if req.ai_suggest_override is None
        else calc_three_factor_purchase_qty(
            first_day_net_sales=effective_ai_suggest,
            first_day_weight=Decimal("1"),
            daily_avg_net_sales=Decimal("0"),
            supplier_lead_days=0,
            safety_stock_days=0,
            sku_ratios=hist_ratios,
        ).sku_suggest_map
    )

    # Resolve historical & 180-day same-category P50 cost benchmarks (REQ-049 / CHK-044)
    cost_for_eval = quantize_money(req.unit_cost_price) if req.unit_cost_price is not None else Decimal("0.00")
    price_out, price_compare_dto = await compute_spu_price_compare(
        session,
        spu,
        supplier=supplier,
        unit_cost_price=req.unit_cost_price,
        explicit_hist_cost=req.hist_unit_cost_price,
        explicit_cat_p50=req.category_avg_cost_price,
        coop_mode_snapshot=req.coop_mode_snapshot,
        max_over_hist_pct=max_over_hist,
        max_over_cat_avg_pct=max_over_cat,
        now=current,
    )

    explicit_hist_ratios = (
        {it.sku_code.strip().upper(): it.hist_size_ratio for it in req.sku_items if it.hist_size_ratio is not None}
    )
    risk = evaluate_purchase_order_risk(
        ai_total_suggest_qty=effective_ai_suggest,
        manual_sku_qtys=manual_map if manual_map else sku_suggest_map,
        hist_sku_ratios=explicit_hist_ratios or None,
        unit_cost_price=cost_for_eval,
        hist_unit_cost_price=price_out.hist_latest_unit_cost_price,
        category_avg_cost_price=price_out.category_p50_unit_cost_price,
        max_over_order_rate_pct=max_over_order,
        max_size_ratio_dev_pct=max_ratio_dev,
        max_over_hist_pct=max_over_hist,
        max_over_cat_avg_pct=max_over_cat,
    )

    forecast_out = calc_reorder_forecast_range(
        first_day_net_sales=req.three_factors.first_day_net_sales,
        first_day_weight=req.three_factors.first_day_weight,
        daily_avg_net_sales=req.three_factors.daily_avg_net_sales,
        supplier_lead_days=lead_days,
        safety_stock_days=req.three_factors.safety_stock_days,
        growth_rate_pct=req.three_factors.growth_rate_pct,
        current_good_stock=req.three_factors.current_good_stock,
        in_transit_po_qty=req.three_factors.in_transit_po_qty,
        expected_return_qty=req.three_factors.expected_return_qty,
        moq_round_step=req.three_factors.moq_round_step,
        is_new_style_under_24h=req.is_new_style_under_24h,
        category_decay_factor=req.category_decay_factor,
        planned_live_sessions_7d=req.planned_live_sessions_7d,
        return_rate_pct=req.return_rate_pct,
    )
    forecast_range_dto = ForecastRangeDto(
        low=forecast_out.conservative_qty,
        base=forecast_out.baseline_qty,
        high=forecast_out.optimistic_qty,
        conservative_qty=forecast_out.conservative_qty,
        baseline_qty=forecast_out.baseline_qty,
        optimistic_qty=forecast_out.optimistic_qty,
        is_new_style_analogy=forecast_out.is_new_style_analogy,
        analogy_note=forecast_out.analogy_note,
    )
    forecast_basis_dtos = [
        ForecastBasisItem(
            factor_key=b.factor_key,
            label=b.label,
            value_display=b.value_display,
            detail=b.detail,
        )
        for b in forecast_out.basis_items
    ]

    cap_summary = await build_enriched_supplier_capacity_summary(
        session,
        supplier,
        spu_id=spu.id,
        projected_add_qty=risk.manual_total_order_qty,
        now=current,
    )

    line_dtos: list[PoSkuLineItem] = []
    line_json_payload: list[dict[str, Any]] = []
    denom = max(risk.manual_total_order_qty, 1)
    for code in sorted(set(manual_map.keys()) | set(sku_suggest_map.keys())):
        m_q = manual_map.get(code, sku_suggest_map.get(code, 0))
        ai_q = sku_suggest_map.get(code, 0)
        hr = explicit_hist_ratios.get(code)
        share_pct = q2((Decimal(m_q) / Decimal(denom)) * Decimal("100"))
        line_dtos.append(
            PoSkuLineItem(
                sku_code=code,
                ai_suggest_qty=ai_q,
                manual_qty=m_q,
                hist_size_ratio=str(hr) if hr is not None else None,
                actual_size_share_pct=str(share_pct),
            )
        )
        line_json_payload.append(
            {
                "sku_code": code,
                "ai_suggest_qty": ai_q,
                "manual_qty": m_q,
                "hist_size_ratio": str(hr) if hr is not None else None,
            }
        )

    total_amt = quantize_money(cost_for_eval * Decimal(risk.manual_total_order_qty))

    if req.step == "CALC_PREVIEW":
        return CalcAndSubmitPoResponse(
            step="CALC_PREVIEW",
            po_status="RISK_INTERCEPTED" if risk.should_intercept else "CALC_DRAFT",
            forecast_range=forecast_range_dto,
            forecast_basis_items=forecast_basis_dtos,
            ai_total_suggest_qty=effective_ai_suggest,
            manual_total_order_qty=risk.manual_total_order_qty,
            over_order_rate=str(risk.over_order_rate),
            is_inflated=risk.is_inflated,
            is_ratio_abnormal=risk.is_ratio_abnormal,
            max_ratio_dev_pct=str(risk.max_ratio_dev_pct),
            unit_cost_price=str(cost_for_eval) if req.unit_cost_price is not None else None,
            total_order_amount=str(total_amt) if req.unit_cost_price is not None else None,
            hist_price_diff_rate=str(risk.hist_price_diff_rate),
            coop_mode_snapshot=req.coop_mode_snapshot or str(supplier.settlement_terms_json.get("mode", "")),
            price_compare=price_compare_dto,
            formula_desc=calc_out.formula_desc,
            intercept_reasons=list(risk.intercept_reasons),
            price_reasons=list(price_out.price_reasons),
            sku_order_lines=line_dtos,
            supplier_capacity=cap_summary,
            operated_at=to_shanghai_iso(current),
        )

    # CREATE_SUBMIT_PO: atomic insert + CHK-045 / CHK-044 alert tickets + audit log
    po_no = (
        req.po_no.strip().upper()
        if (req.po_no and req.po_no.strip())
        else f"PO-{current.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    )
    target_status: PurchaseOrderStatus = "RISK_INTERCEPTED" if risk.should_intercept else "PENDING_REVIEW"
    promised_dt = req.promised_delivery_date or (current.date() + timedelta(days=lead_days))
    coop_snap = req.coop_mode_snapshot.strip() or str(supplier.settlement_terms_json.get("mode", ""))

    po_row = ProcPurchaseOrder(
        po_no=po_no,
        order_type=req.order_type,
        spu_id=spu.id,
        spu_code=spu.spu_code,
        supplier_id=supplier.id,
        forecast_three_factors_json={
            "first_day_net_sales": req.three_factors.first_day_net_sales,
            "first_day_weight": str(req.three_factors.first_day_weight),
            "daily_avg_net_sales": str(req.three_factors.daily_avg_net_sales),
            "supplier_lead_days": lead_days,
            "safety_stock_days": req.three_factors.safety_stock_days,
            "growth_rate_pct": str(req.three_factors.growth_rate_pct),
            "current_good_stock": req.three_factors.current_good_stock,
            "in_transit_po_qty": req.three_factors.in_transit_po_qty,
            "expected_return_qty": req.three_factors.expected_return_qty,
            "formula_desc": calc_out.formula_desc,
            "forecast_range": forecast_range_dto.model_dump(),
            "forecast_basis_items": [b.model_dump() for b in forecast_basis_dtos],
        },
        sku_order_lines_json=line_json_payload,
        ai_total_suggest_qty=effective_ai_suggest,
        manual_total_order_qty=risk.manual_total_order_qty,
        over_order_rate=risk.over_order_rate,
        is_ratio_abnormal=risk.is_ratio_abnormal,
        unit_cost_price=cost_for_eval,
        total_order_amount=total_amt,
        hist_price_diff_rate=risk.hist_price_diff_rate,
        coop_mode_snapshot=coop_snap,
        capacity_verified_flag=True,
        capacity_verify_note=req.capacity_verify_note.strip(),
        promised_delivery_date=promised_dt,
        latest_eta_date=promised_dt,
        po_status=target_status,
        created_by=user_ctx.user_id,
        updated_by=user_ctx.user_id,
    )
    session.add(po_row)
    await session.flush()

    ticket_nos: list[str] = []
    if risk.should_intercept:
        t45 = await AlertEngine.trigger_alert(
            session,
            rule_code="CHK-045",
            target_entity_type="PO",
            target_entity_key=po_no,
            error_summary=f"采购单 {po_no}({spu.spu_code}) 触发虚高/比例硬拦截：{'；'.join(risk.intercept_reasons)}",
            assignee_user_id=user_ctx.user_id,
            ai_evidence_snapshot={
                "po_no": po_no,
                "spu_code": spu.spu_code,
                "ai_total_suggest_qty": effective_ai_suggest,
                "manual_total_order_qty": risk.manual_total_order_qty,
                "over_order_rate": str(risk.over_order_rate),
                "is_ratio_abnormal": risk.is_ratio_abnormal,
                "max_ratio_dev_pct": str(risk.max_ratio_dev_pct),
            },
            actor_user_id=user_ctx.user_id,
            now=current,
        )
        ticket_nos.append(t45.ticket_no)

    if price_out.is_price_high:
        ratio_parts: list[str] = []
        if (
            price_out.hist_price_diff_rate is not None
            and price_out.hist_price_diff_rate > Decimal("0")
        ):
            ratio_parts.append(f"较历史采购价 +{price_out.hist_price_diff_rate}%")
        if (
            price_out.category_p50_diff_rate is not None
            and price_out.category_p50_diff_rate > Decimal("0")
        ):
            ratio_parts.append(f"较品类180天P50 +{price_out.category_p50_diff_rate}%")
        ratio_suffix = f"({'，'.join(ratio_parts)})" if ratio_parts else ""
        t44 = await AlertEngine.trigger_alert(
            session,
            rule_code="CHK-044",
            target_entity_type="PO",
            target_entity_key=po_no,
            error_summary=(
                f"采购单 {po_no}({spu.spu_code}) 触发历史价/品类180天P50比价超阈值预警"
                f"{ratio_suffix}，需采购主管议价复核"
            ),
            assignee_user_id=user_ctx.user_id,
            ai_evidence_snapshot={
                "po_no": po_no,
                "spu_code": spu.spu_code,
                "hist_price_diff_rate": str(risk.hist_price_diff_rate),
                "category_p50_diff_rate": (
                    str(price_out.category_p50_diff_rate)
                    if price_out.category_p50_diff_rate is not None
                    else None
                ),
                "coop_mode_snapshot": coop_snap,
                "price_reasons": list(price_out.price_reasons),
            },
            actor_user_id=user_ctx.user_id,
            now=current,
        )
        ticket_nos.append(t44.ticket_no)

    audit_row = await write_audit_log(
        session,
        module_code="M05_PROCUREMENT",
        action_code="PO_SUBMIT",
        entity_type="proc_purchase_order",
        entity_id=po_no,
        before_snapshot={},
        after_snapshot={
            "po": serialize_audit_snapshot(po_row),
            "ticket_nos": ticket_nos,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return CalcAndSubmitPoResponse(
        step="CREATE_SUBMIT_PO",
        po_no=po_row.po_no,
        po_status=target_status,
        forecast_range=forecast_range_dto,
        forecast_basis_items=forecast_basis_dtos,
        ai_total_suggest_qty=po_row.ai_total_suggest_qty,
        manual_total_order_qty=po_row.manual_total_order_qty,
        over_order_rate=str(q2(po_row.over_order_rate)),
        is_inflated=risk.is_inflated,
        is_ratio_abnormal=po_row.is_ratio_abnormal,
        max_ratio_dev_pct=str(risk.max_ratio_dev_pct),
        unit_cost_price=str(quantize_money(po_row.unit_cost_price)),
        total_order_amount=str(quantize_money(po_row.total_order_amount)),
        hist_price_diff_rate=str(q2(po_row.hist_price_diff_rate)),
        coop_mode_snapshot=po_row.coop_mode_snapshot,
        price_compare=price_compare_dto,
        formula_desc=calc_out.formula_desc,
        intercept_reasons=list(risk.intercept_reasons),
        price_reasons=list(price_out.price_reasons),
        sku_order_lines=line_dtos,
        supplier_capacity=cap_summary,
        ticket_nos=ticket_nos,
        version=po_row.version,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )
