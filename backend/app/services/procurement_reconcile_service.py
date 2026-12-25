"""Business service for DEV-019 API-031: delivery follow-up (CHK-056/046) & WMS net-inbound (CHK-047).

Enforces:
- REQ-015 / TC-014: `promised_delivery_date` is strictly immutable on delay; missing `latest_eta_date`
  on delay disposal raises `422 / 42222`; overdue unshipped PO triggers `CHK-056` (采购主管+总经理).
- REQ-051 / TC-028: Supplier shipment deviation `|rate| > max_shipment_diff_pct (5%)` triggers `CHK-046`.
- REQ-052 / TC-028: Net inbound `net_inbound_qty = warehouse_inbound_good_qty - purchase_return_out_qty`,
  `±3%` tolerance (`OVER_TOLERANCE` + `po.po_status = 'DIFF_LOCKED'` + `CHK-047`), ship/recv diff,
  and signed `>24h` un-inbound timeout (`is_inbound_timeout = True` + `CHK-047`).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import cast

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.wms_adapter import WmsDualChannelAdapter
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.rules.alert_engine import AlertEngine
from app.rules.inventory_engine import ELIGIBLE_IN_TRANSIT_PO_STATUSES
from app.rules.procurement_engine import (
    DEFAULT_MAX_INBOUND_DELAY_HOURS,
    DEFAULT_MAX_INBOUND_TOLERANCE_PCT,
    DEFAULT_MAX_SHIPMENT_DIFF_PCT,
    evaluate_inbound_reconciliation,
    evaluate_shipment_deviation,
    q2,
    summarize_sku_order_lines,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.procurement import (
    FulfillmentAndInboundRequest,
    FulfillmentAndInboundResponse,
    InboundDiffItem,
    InboundReconcileItemInput,
    PurchaseOrderStatus,
    WmsExcelImportResponse,
)
from app.services.procurement_service import build_inbound_diff_dto


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


async def _load_reconcile_thresholds(
    session: AsyncSession,
) -> tuple[Decimal, Decimal, Decimal]:
    chk046 = await RuleLoader.get_rule(session, "CHK-046")
    chk047 = await RuleLoader.get_rule(session, "CHK-047")
    max_ship_diff = (
        chk046.get_decimal("max_shipment_diff_pct", DEFAULT_MAX_SHIPMENT_DIFF_PCT)
        if chk046
        else DEFAULT_MAX_SHIPMENT_DIFF_PCT
    )
    max_tol = (
        chk047.get_decimal("max_inbound_tolerance_pct", DEFAULT_MAX_INBOUND_TOLERANCE_PCT)
        if chk047
        else DEFAULT_MAX_INBOUND_TOLERANCE_PCT
    )
    max_delay_h = (
        chk047.get_decimal("max_inbound_delay_hours", DEFAULT_MAX_INBOUND_DELAY_HOURS)
        if chk047
        else DEFAULT_MAX_INBOUND_DELAY_HOURS
    )
    return max_ship_diff, max_tol, max_delay_h


async def list_inbound_diffs(
    session: AsyncSession,
    *,
    po_no: str | None = None,
    keyword: str | None = None,
    reconcile_status: str | None = None,
    timeout_only: bool = False,
    over_tolerance_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[InboundDiffItem]:
    """Paginated warehouse net-inbound tolerance & 24h timeout discrepancy list."""
    stmt = (
        select(ProcPurchaseInboundDiff, ProcPurchaseOrder.spu_code)
        .join(ProcPurchaseOrder, ProcPurchaseInboundDiff.po_id == ProcPurchaseOrder.id)
        .where(
            ProcPurchaseInboundDiff.is_deleted.is_(False),
            ProcPurchaseOrder.is_deleted.is_(False),
        )
    )
    if po_no and po_no.strip():
        stmt = stmt.where(ProcPurchaseInboundDiff.po_no == po_no.strip().upper())
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                ProcPurchaseInboundDiff.po_no.ilike(kw),
                ProcPurchaseInboundDiff.sku_code.ilike(kw),
                ProcPurchaseOrder.spu_code.ilike(kw),
            )
        )
    if reconcile_status:
        stmt = stmt.where(ProcPurchaseInboundDiff.reconcile_status == reconcile_status)
    if timeout_only:
        stmt = stmt.where(ProcPurchaseInboundDiff.is_inbound_timeout.is_(True))
    if over_tolerance_only:
        stmt = stmt.where(ProcPurchaseInboundDiff.reconcile_status == "OVER_TOLERANCE")

    rows = (
        await session.execute(
            stmt.order_by(
                ProcPurchaseInboundDiff.is_inbound_timeout.desc(),
                ProcPurchaseInboundDiff.updated_at.desc(),
                ProcPurchaseInboundDiff.id.desc(),
            )
        )
    ).all()
    items = [build_inbound_diff_dto(diff, str(spu_code)) for diff, spu_code in rows]
    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[InboundDiffItem](
        total=total,
        page=page,
        page_size=page_size,
        records=page_items,
    )


async def run_fulfillment_and_inbound_reconcile(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: FulfillmentAndInboundRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> FulfillmentAndInboundResponse:
    """API-031: FOLLOW_DELIVERY (CHK-056/046), DAILY_DELIVERY_PATROL, or RECONCILE_INBOUND (CHK-047)."""
    current = _to_shanghai(now)
    today = current.date()
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    max_ship_diff, max_tol, max_delay_h = await _load_reconcile_thresholds(session)

    # ------------------------------------------------------------------
    # Mode 1: DAILY_DELIVERY_PATROL (JOB-001 08:30 daily sweep -> CHK-056)
    # ------------------------------------------------------------------
    if req.mode == "DAILY_DELIVERY_PATROL":
        active_pos = (
            await session.execute(
                select(ProcPurchaseOrder)
                .where(
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProcPurchaseOrder.po_status.in_(ELIGIBLE_IN_TRANSIT_PO_STATUSES),
                )
                .order_by(ProcPurchaseOrder.promised_delivery_date.asc())
            )
        ).scalars().all()

        due_soon: list[str] = []
        overdue: list[str] = []
        tickets: list[str] = []

        for po in active_pos:
            if today > po.promised_delivery_date and po.latest_eta_date <= po.promised_delivery_date:
                overdue.append(po.po_no)
                t56 = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-056",
                    target_entity_type="PO",
                    target_entity_key=po.po_no,
                    error_summary=(
                        f"采购单 {po.po_no}({po.spu_code}) 原约定交期 {po.promised_delivery_date.isoformat()} "
                        f"已超期未到货且无延期回写，请立即催货并回写新预计交期与处置决策"
                    ),
                    assignee_user_id=po.created_by or actor_id,
                    ai_evidence_snapshot={
                        "po_no": po.po_no,
                        "spu_code": po.spu_code,
                        "promised_delivery_date": po.promised_delivery_date.isoformat(),
                        "latest_eta_date": po.latest_eta_date.isoformat(),
                        "scan_date": today.isoformat(),
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                tickets.append(t56.ticket_no)
            elif po.promised_delivery_date <= today + timedelta(days=2):
                due_soon.append(po.po_no)

        audit_row = await write_audit_log(
            session,
            module_code="M05_PROCUREMENT",
            action_code="DAILY_DELIVERY_PATROL",
            entity_type="proc_purchase_order",
            entity_id=f"PATROL-{today.isoformat()}",
            before_snapshot={},
            after_snapshot={
                "due_soon_po_nos": due_soon,
                "overdue_po_nos": overdue,
                "tickets": tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-001(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        return FulfillmentAndInboundResponse(
            mode="DAILY_DELIVERY_PATROL",
            is_delivery_overdue=bool(overdue),
            due_soon_po_nos=due_soon,
            overdue_po_nos=overdue,
            ticket_nos=tickets,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Mode 2: FOLLOW_DELIVERY (TC-014 immutable promised_date, 42222, CHK-056 & CHK-046)
    # ------------------------------------------------------------------
    if req.mode == "FOLLOW_DELIVERY":
        if not req.po_no or not req.po_no.strip():
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "FOLLOW_DELIVERY 必须指定有效的 po_no")
        norm_po = req.po_no.strip().upper()
        target_po = (
            await session.execute(
                select(ProcPurchaseOrder).where(
                    ProcPurchaseOrder.po_no == norm_po,
                    ProcPurchaseOrder.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if target_po is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"采购单不存在: {norm_po}", http_status=404)

        if (req.is_delayed or req.disposal_decision == "DELAY_CONFIRM") and req.latest_eta_date is None:
            raise BizError(
                ErrorCode.PO_DELAY_MISSING_NEW_ETA,
                "延期处置未回写更新后的预计交期(latest_eta_date)",
            )

        expected_ver = req.version if req.version is not None else target_po.version
        assert_version_match(target_po, expected_ver, entity_type="proc_purchase_order", entity_id=norm_po)
        before_snap = serialize_audit_snapshot(target_po)

        # Immutable `promised_delivery_date` (TC-014!): ONLY update `latest_eta_date` (and optionally CANCEL_PO)
        update_vals: dict[str, object] = {}
        new_eta = req.latest_eta_date if req.latest_eta_date is not None else target_po.latest_eta_date
        if req.latest_eta_date is not None:
            update_vals["latest_eta_date"] = req.latest_eta_date
        if req.disposal_decision == "CANCEL_PO":
            update_vals["po_status"] = "CANCELLED"

        if update_vals:
            po_updated = await update_with_version(
                session,
                ProcPurchaseOrder,
                entity_id=target_po.id,
                expected_version=expected_ver,
                values=update_vals,
                updated_by=actor_id,
            )
            assert po_updated is not None
            updated_po: ProcPurchaseOrder = po_updated
        else:
            updated_po = target_po

        follow_tickets: list[str] = []
        is_overdue = (
            today > updated_po.promised_delivery_date
            or req.is_delayed
            or (req.linked_live_date is not None and new_eta > req.linked_live_date)
        )
        if is_overdue and req.disposal_decision != "CANCEL_PO":
            reason_parts = []
            if today > updated_po.promised_delivery_date:
                reason_parts.append(f"超原约定交期({updated_po.promised_delivery_date.isoformat()})")
            if req.linked_live_date is not None and new_eta > req.linked_live_date:
                reason_parts.append(
                    f"新预计交期({new_eta.isoformat()})晚于关联直播日({req.linked_live_date.isoformat()})"
                )
            if not reason_parts:
                reason_parts.append(f"供应商延期至 {new_eta.isoformat()}")
            t56 = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-056",
                target_entity_type="PO",
                target_entity_key=norm_po,
                error_summary=f"采购单 {norm_po}({updated_po.spu_code}) 货期超期预警：{'；'.join(reason_parts)}",
                assignee_user_id=updated_po.created_by or actor_id,
                ai_evidence_snapshot={
                    "po_no": norm_po,
                    "promised_delivery_date": updated_po.promised_delivery_date.isoformat(),
                    "latest_eta_date": new_eta.isoformat(),
                    "disposal_decision": req.disposal_decision,
                    "remark": req.remark,
                },
                actor_user_id=actor_id,
                now=current,
            )
            follow_tickets.append(t56.ticket_no)

        # Evaluate shipment deviation (CHK-046)
        sku_ordered_map = summarize_sku_order_lines(updated_po.sku_order_lines_json or [])
        ship_diff_rate = Decimal("0.00")

        if req.shipment_items:
            total_ord = 0
            total_shp = 0
            for shp_it in req.shipment_items:
                s_code = shp_it.sku_code.strip().upper()
                o_qty = sku_ordered_map.get(s_code, updated_po.manual_total_order_qty)
                total_ord += o_qty
                total_shp += shp_it.shipped_qty
                shp_ev = evaluate_shipment_deviation(
                    ordered_qty=o_qty,
                    shipped_qty=shp_it.shipped_qty,
                    max_shipment_diff_pct=max_ship_diff,
                )
                if shp_ev.is_shipment_diff_abnormal:
                    t46 = await AlertEngine.trigger_alert(
                        session,
                        rule_code="CHK-046",
                        target_entity_type="PO_SHIPMENT",
                        target_entity_key=f"{norm_po}:{s_code}",
                        error_summary=(
                            f"采购单 {norm_po} SKU {s_code} 供应商出货量({shp_it.shipped_qty}件) 较下单量({o_qty}件) "
                            f"偏差 {shp_ev.shipment_diff_rate}%，超出 ±{q2(max_ship_diff)}% 阈值"
                        ),
                        assignee_user_id=updated_po.created_by or actor_id,
                        ai_evidence_snapshot={
                            "po_no": norm_po,
                            "sku_code": s_code,
                            "ordered_qty": o_qty,
                            "shipped_qty": shp_it.shipped_qty,
                            "shipment_diff_rate": str(shp_ev.shipment_diff_rate),
                        },
                        actor_user_id=actor_id,
                        now=current,
                    )
                    follow_tickets.append(t46.ticket_no)
            ship_diff_rate = evaluate_shipment_deviation(
                ordered_qty=total_ord,
                shipped_qty=total_shp,
                max_shipment_diff_pct=max_ship_diff,
            ).shipment_diff_rate
        elif req.shipped_qty is not None:
            shp_ev = evaluate_shipment_deviation(
                ordered_qty=updated_po.manual_total_order_qty,
                shipped_qty=req.shipped_qty,
                max_shipment_diff_pct=max_ship_diff,
            )
            ship_diff_rate = shp_ev.shipment_diff_rate
            if shp_ev.is_shipment_diff_abnormal:
                t46 = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-046",
                    target_entity_type="PO_SHIPMENT",
                    target_entity_key=norm_po,
                    error_summary=(
                        f"采购单 {norm_po} 供应商申报出货({req.shipped_qty}件)"
                        f"较采购单量({updated_po.manual_total_order_qty}件) "
                        f"偏差 {shp_ev.shipment_diff_rate}%，超出 ±{q2(max_ship_diff)}% 阈值"
                    ),
                    assignee_user_id=updated_po.created_by or actor_id,
                    ai_evidence_snapshot={
                        "po_no": norm_po,
                        "ordered_qty": updated_po.manual_total_order_qty,
                        "shipped_qty": req.shipped_qty,
                        "shipment_diff_rate": str(shp_ev.shipment_diff_rate),
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                follow_tickets.append(t46.ticket_no)

        audit_row = await write_audit_log(
            session,
            module_code="M05_PROCUREMENT",
            action_code="PO_FOLLOW_DELIVERY",
            entity_type="proc_purchase_order",
            entity_id=norm_po,
            before_snapshot=before_snap,
            after_snapshot={
                "promised_delivery_date": updated_po.promised_delivery_date.isoformat(),
                "latest_eta_date": updated_po.latest_eta_date.isoformat(),
                "disposal_decision": req.disposal_decision,
                "shipment_diff_rate": str(ship_diff_rate),
                "ticket_nos": follow_tickets,
                "remark": req.remark,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        return FulfillmentAndInboundResponse(
            mode="FOLLOW_DELIVERY",
            po_no=updated_po.po_no,
            po_status=cast(PurchaseOrderStatus, updated_po.po_status),
            promised_delivery_date=updated_po.promised_delivery_date.isoformat(),
            latest_eta_date=updated_po.latest_eta_date.isoformat(),
            is_delivery_overdue=is_overdue,
            shipment_diff_rate=str(ship_diff_rate),
            ticket_nos=follow_tickets,
            version=updated_po.version,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Mode 3: RECONCILE_INBOUND (TC-028 net = good - return_out, ±3% CHK-047 & 24h timeout)
    # ------------------------------------------------------------------
    items_to_reconcile: list[InboundReconcileItemInput] = list(req.inbound_items)
    reconciled_dtos: list[InboundDiffItem] = []
    over_tol_dtos: list[InboundDiffItem] = []
    timeout_dtos: list[InboundDiffItem] = []
    tickets = []
    touched_po_ids: set[int] = set()

    if items_to_reconcile:
        po_nos = sorted(
            {
                (it.po_no or req.po_no or "").strip().upper()
                for it in items_to_reconcile
                if (it.po_no or req.po_no)
            }
        )
        if not po_nos:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "RECONCILE_INBOUND 必须指定 po_no")
        pos = (
            await session.execute(
                select(ProcPurchaseOrder).where(
                    ProcPurchaseOrder.po_no.in_(po_nos),
                    ProcPurchaseOrder.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        po_by_no = {p.po_no: p for p in pos}
        missing_pos = [pno for pno in po_nos if pno not in po_by_no]
        if missing_pos:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"对账采购单不存在: {', '.join(missing_pos)}",
                http_status=404,
            )

        for item in items_to_reconcile:
            pno = (item.po_no or req.po_no or "").strip().upper()
            po = po_by_no[pno]
            sku_code = item.sku_code.strip().upper()
            sku_ordered_map = summarize_sku_order_lines(po.sku_order_lines_json or [])
            ord_q = item.ordered_qty or sku_ordered_map.get(sku_code) or po.manual_total_order_qty

            signed_dt = _to_shanghai(item.logistics_signed_at) if item.logistics_signed_at else None
            inb_dt = _to_shanghai(item.first_inbound_at) if item.first_inbound_at else None

            ev = evaluate_inbound_reconciliation(
                ordered_qty=ord_q,
                supplier_shipped_qty=item.supplier_shipped_qty,
                warehouse_inbound_good_qty=item.warehouse_inbound_good_qty,
                purchase_return_out_qty=item.purchase_return_out_qty,
                logistics_signed_at=signed_dt,
                first_inbound_at=inb_dt,
                now=current,
                max_inbound_tolerance_pct=max_tol,
                max_inbound_delay_hours=max_delay_h,
            )

            existing = (
                await session.execute(
                    select(ProcPurchaseInboundDiff).where(
                        ProcPurchaseInboundDiff.po_id == po.id,
                        ProcPurchaseInboundDiff.sku_code == sku_code,
                    )
                )
            ).scalar_one_or_none()

            if existing is None:
                diff_row = ProcPurchaseInboundDiff(
                    po_id=po.id,
                    po_no=po.po_no,
                    sku_code=sku_code,
                    ordered_qty=ev.ordered_qty,
                    supplier_shipped_qty=ev.supplier_shipped_qty,
                    logistics_signed_at=signed_dt,
                    first_inbound_at=inb_dt,
                    is_inbound_timeout=ev.is_inbound_timeout,
                    warehouse_inbound_good_qty=ev.warehouse_inbound_good_qty,
                    purchase_return_out_qty=ev.purchase_return_out_qty,
                    net_inbound_qty=ev.net_inbound_qty,
                    tolerance_diff_rate=ev.tolerance_diff_rate,
                    applied_tolerance_limit_pct=ev.applied_tolerance_limit_pct,
                    reconcile_status=ev.reconcile_status,
                    follow_and_diff_remark=item.remark or req.remark or "；".join(ev.reasons),
                    created_by=actor_id,
                    updated_by=actor_id,
                )
                session.add(diff_row)
                await session.flush()
            else:
                existing.ordered_qty = ev.ordered_qty
                existing.supplier_shipped_qty = ev.supplier_shipped_qty
                if signed_dt is not None:
                    existing.logistics_signed_at = signed_dt
                if inb_dt is not None:
                    existing.first_inbound_at = inb_dt
                existing.is_inbound_timeout = ev.is_inbound_timeout
                existing.warehouse_inbound_good_qty = ev.warehouse_inbound_good_qty
                existing.purchase_return_out_qty = ev.purchase_return_out_qty
                existing.net_inbound_qty = ev.net_inbound_qty
                existing.tolerance_diff_rate = ev.tolerance_diff_rate
                existing.applied_tolerance_limit_pct = ev.applied_tolerance_limit_pct
                existing.reconcile_status = ev.reconcile_status
                existing.follow_and_diff_remark = (
                    item.remark or req.remark or "；".join(ev.reasons) or existing.follow_and_diff_remark
                )
                existing.is_deleted = False
                existing.updated_by = actor_id
                diff_row = existing
                await session.flush()

            touched_po_ids.add(po.id)
            dto = build_inbound_diff_dto(diff_row, po.spu_code)
            reconciled_dtos.append(dto)
            if ev.is_over_tolerance:
                over_tol_dtos.append(dto)
            if ev.is_inbound_timeout:
                timeout_dtos.append(dto)

            if ev.is_over_tolerance or ev.is_ship_recv_diff or ev.is_inbound_timeout:
                t47 = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-047",
                    target_entity_type="PO_INBOUND_DIFF",
                    target_entity_key=f"{po.po_no}:{sku_code}",
                    error_summary=f"采购单 {po.po_no} SKU {sku_code} 仓库出入库异常：{'；'.join(ev.reasons)}",
                    assignee_user_id=po.created_by or actor_id,
                    ai_evidence_snapshot={
                        "po_no": po.po_no,
                        "sku_code": sku_code,
                        "ordered_qty": ev.ordered_qty,
                        "net_inbound_qty": ev.net_inbound_qty,
                        "tolerance_diff_rate": str(ev.tolerance_diff_rate),
                        "is_inbound_timeout": ev.is_inbound_timeout,
                        "reconcile_status": ev.reconcile_status,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                tickets.append(t47.ticket_no)

        # Update touched PO statuses (DIFF_LOCKED if any OVER_TOLERANCE, else PARTIAL_INBOUND/COMPLETED)
        for pid in touched_po_ids:
            po_obj = (
                await session.execute(select(ProcPurchaseOrder).where(ProcPurchaseOrder.id == pid))
            ).scalar_one()
            if po_obj.po_status in ("CANCELLED", "RISK_INTERCEPTED", "CALC_DRAFT"):
                continue
            po_diffs = (
                await session.execute(
                    select(ProcPurchaseInboundDiff).where(
                        ProcPurchaseInboundDiff.po_id == pid,
                        ProcPurchaseInboundDiff.is_deleted.is_(False),
                    )
                )
            ).scalars().all()
            if any(d.reconcile_status == "OVER_TOLERANCE" for d in po_diffs):
                po_obj.po_status = "DIFF_LOCKED"
            elif po_diffs and all(d.reconcile_status in ("MATCHED", "RESOLVED") for d in po_diffs):
                po_obj.po_status = "COMPLETED"
            else:
                po_obj.po_status = "PARTIAL_INBOUND"
            po_obj.updated_by = actor_id
    else:
        # JOB-009 daily 21:00 sweep of existing open `proc_purchase_inbound_diff` rows
        open_rows = (
            await session.execute(
                select(ProcPurchaseInboundDiff, ProcPurchaseOrder)
                .join(ProcPurchaseOrder, ProcPurchaseInboundDiff.po_id == ProcPurchaseOrder.id)
                .where(
                    ProcPurchaseInboundDiff.is_deleted.is_(False),
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProcPurchaseInboundDiff.reconcile_status != "RESOLVED",
                )
            )
        ).all()
        for diff_row, po in open_rows:
            ev = evaluate_inbound_reconciliation(
                ordered_qty=diff_row.ordered_qty,
                supplier_shipped_qty=diff_row.supplier_shipped_qty,
                warehouse_inbound_good_qty=diff_row.warehouse_inbound_good_qty,
                purchase_return_out_qty=diff_row.purchase_return_out_qty,
                logistics_signed_at=diff_row.logistics_signed_at,
                first_inbound_at=diff_row.first_inbound_at,
                now=current,
                max_inbound_tolerance_pct=max_tol,
                max_inbound_delay_hours=max_delay_h,
            )
            diff_row.net_inbound_qty = ev.net_inbound_qty
            diff_row.tolerance_diff_rate = ev.tolerance_diff_rate
            diff_row.applied_tolerance_limit_pct = ev.applied_tolerance_limit_pct
            diff_row.is_inbound_timeout = ev.is_inbound_timeout
            diff_row.reconcile_status = ev.reconcile_status
            diff_row.updated_by = actor_id

            dto = build_inbound_diff_dto(diff_row, po.spu_code)
            reconciled_dtos.append(dto)
            if ev.is_over_tolerance:
                over_tol_dtos.append(dto)
                po.po_status = "DIFF_LOCKED"
            if ev.is_inbound_timeout:
                timeout_dtos.append(dto)
            if ev.is_over_tolerance or ev.is_ship_recv_diff or ev.is_inbound_timeout:
                t47 = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-047",
                    target_entity_type="PO_INBOUND_DIFF",
                    target_entity_key=f"{po.po_no}:{diff_row.sku_code}",
                    error_summary=f"JOB-009日对账：{po.po_no} SKU {diff_row.sku_code} {'；'.join(ev.reasons)}",
                    assignee_user_id=po.created_by or actor_id,
                    ai_evidence_snapshot={
                        "po_no": po.po_no,
                        "sku_code": diff_row.sku_code,
                        "net_inbound_qty": ev.net_inbound_qty,
                        "tolerance_diff_rate": str(ev.tolerance_diff_rate),
                        "is_inbound_timeout": ev.is_inbound_timeout,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                tickets.append(t47.ticket_no)

    await session.flush()
    primary_dto = reconciled_dtos[0] if reconciled_dtos else None
    audit_row = await write_audit_log(
        session,
        module_code="M05_PROCUREMENT",
        action_code="WMS_INBOUND_RECONCILE",
        entity_type="proc_purchase_inbound_diff",
        entity_id=(req.po_no or f"RECON-{today.isoformat()}")[:64],
        before_snapshot={},
        after_snapshot={
            "reconciled_cnt": len(reconciled_dtos),
            "over_tolerance_cnt": len(over_tol_dtos),
            "timeout_24h_cnt": len(timeout_dtos),
            "ticket_nos": tickets,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        operator_name_role="JOB-009(SYSTEM)" if user_ctx is None else None,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return FulfillmentAndInboundResponse(
        mode="RECONCILE_INBOUND",
        po_no=primary_dto.po_no if primary_dto else req.po_no,
        net_inbound_qty=primary_dto.net_inbound_qty if primary_dto else 0,
        tolerance_diff_rate=primary_dto.tolerance_diff_rate if primary_dto else "0.00",
        is_over_tolerance=bool(over_tol_dtos),
        is_inbound_timeout=bool(timeout_dtos),
        inbound_timeout_24h=bool(timeout_dtos),
        over_po_detail_rows=over_tol_dtos,
        timeout_24h_rows=timeout_dtos,
        all_reconciled_rows=reconciled_dtos,
        ticket_nos=tickets,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def import_wms_inbound_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    client_ip: str = "",
    now: datetime | None = None,
) -> WmsExcelImportResponse:
    """Parse `.xlsx`/`.csv` via `WmsDualChannelAdapter` and run `RECONCILE_INBOUND`."""
    adapter = WmsDualChannelAdapter()
    rows = adapter.parse_inbound_sheet(file_bytes, filename)
    inbound_inputs = [
        InboundReconcileItemInput(
            po_no=r.po_no,
            sku_code=r.sku_code,
            ordered_qty=r.ordered_qty,
            supplier_shipped_qty=r.supplier_shipped_qty,
            warehouse_inbound_good_qty=r.warehouse_inbound_good_qty,
            purchase_return_out_qty=r.purchase_return_out_qty,
            logistics_signed_at=r.logistics_signed_at,
            first_inbound_at=r.first_inbound_at,
            remark=r.remark,
        )
        for r in rows
    ]
    res = await run_fulfillment_and_inbound_reconcile(
        session,
        user_ctx,
        FulfillmentAndInboundRequest(mode="RECONCILE_INBOUND", inbound_items=inbound_inputs),
        client_ip=client_ip,
        now=now,
    )
    return WmsExcelImportResponse(
        imported_row_cnt=len(res.all_reconciled_rows),
        over_tolerance_cnt=len(res.over_po_detail_rows),
        timeout_24h_cnt=len(res.timeout_24h_rows),
        ticket_nos=res.ticket_nos,
        reconciled_rows=res.all_reconciled_rows,
        errors=[],
        operated_at=res.operated_at,
    )
