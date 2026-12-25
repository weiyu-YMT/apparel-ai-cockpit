"""Business service for DEV-018 API-027 (ORDER_OVERDUE & URGE_FEEDBACK, CHK-007).

Enforces:
- REQ-038 / RULE-028: 4-tier (24H/48H/3D/7D) pending order aging & lead-time warning windows
  loaded dynamically from `cfg_check_rule_dict(CHK-007)`.
- `422 / 40003` (`MISSING_ORDER_PROMISED_SHIP_AT`) when `promise_latest_ship_at` is missing.
- `CHK-007` (`MEDIUM`) alert to 运营主管+总经理 on `NEAR_OVERDUE` & `OVERDUE` orders (zero false
  alarms on safe buckets like `7D` with `50h > 24h`).
- `URGE_FEEDBACK` writeback (`URGED_SHIPPED` / `REPORTED_DELAY` + `tracking_no_feedback`) with
  optimistic lock `40901`, syncing `ops_channel_inventory_snap.overdue_order_buckets_json`.
- `.xlsx`/`.csv` multi-platform pending-order import returning `ExcelRowError[]`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.models.channel import OpsChannelInventorySnap, OpsPendingOrderAging
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.inventory_engine import (
    BUCKET_CODES,
    BUCKET_TO_API_KEY,
    FOUR_CHANNELS,
    SlaBucketCode,
    classify_pending_order_aging,
    parse_aging_rule_params,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.inventory_orders import (
    InventoryChannelCode,
    OrderBucketSummary,
    OverdueBucketsGroup,
    PendingOrderInput,
    PendingOrderItem,
    PendingOrderListResponse,
    PendingOrdersExcelImportResponse,
    ShopHealthMonitorRequest,
    ShopHealthMonitorResponse,
)
from app.schemas.product import ExcelRowError
from app.services.inventory_service import _read_tabular_rows

_ORDER_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "channel_code": "channel_code",
    "渠道": "channel_code",
    "平台渠道": "channel_code",
    "platform_order_no": "platform_order_no",
    "订单号": "platform_order_no",
    "平台订单号": "platform_order_no",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "sku": "sku_code",
    "order_qty": "order_qty",
    "件数": "order_qty",
    "数量": "order_qty",
    "paid_at": "paid_at",
    "支付时间": "paid_at",
    "下单时间": "paid_at",
    "promise_latest_ship_at": "promise_latest_ship_at",
    "承诺最晚发货时间": "promise_latest_ship_at",
    "最晚发货时间": "promise_latest_ship_at",
    "sla_bucket": "sla_bucket",
    "时效档位": "sla_bucket",
    "发货档位": "sla_bucket",
}


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _parse_dt_cell(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return _to_shanghai(raw)
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    normalized = cleaned.replace("/", "-").replace(" ", "T", 1) if (" " in cleaned and "T" not in cleaned) else cleaned
    try:
        parsed = datetime.fromisoformat(normalized)
        return _to_shanghai(parsed)
    except ValueError:
        return None


def _build_bucket_summary(
    items: list[PendingOrderItem],
    warn_leads: tuple[int, int, int, int],
) -> OverdueBucketsGroup:
    by_bucket: dict[SlaBucketCode, dict[str, int]] = {
        b: {
            "total": 0,
            "normal": 0,
            "near": 0,
            "overdue": 0,
            "shipped": 0,
            "delayed": 0,
        }
        for b in BUCKET_CODES
    }
    for it in items:
        stat = by_bucket[it.sla_bucket]
        stat["total"] += 1
        if it.urge_status == "NORMAL":
            stat["normal"] += 1
        elif it.urge_status == "NEAR_OVERDUE":
            stat["near"] += 1
        elif it.urge_status == "OVERDUE":
            stat["overdue"] += 1
        elif it.urge_status == "URGED_SHIPPED":
            stat["shipped"] += 1
        elif it.urge_status == "REPORTED_DELAY":
            stat["delayed"] += 1

    summaries: dict[str, OrderBucketSummary] = {}
    for idx, b in enumerate(BUCKET_CODES):
        s = by_bucket[b]
        summaries[BUCKET_TO_API_KEY[b]] = OrderBucketSummary(
            bucket_code=b,
            warn_lead_hours=warn_leads[idx],
            total_cnt=s["total"],
            normal_cnt=s["normal"],
            near_overdue_cnt=s["near"],
            overdue_cnt=s["overdue"],
            urged_shipped_cnt=s["shipped"],
            reported_delay_cnt=s["delayed"],
        )

    return OverdueBucketsGroup(
        H24=summaries["H24"],
        H48=summaries["H48"],
        D3=summaries["D3"],
        D7=summaries["D7"],
    )


async def _sync_inventory_snap_order_buckets(
    session: AsyncSession,
    sku_ids: set[int],
) -> None:
    """Refresh `ops_channel_inventory_snap.overdue_order_buckets_json` for touched SKUs."""
    if not sku_ids:
        return
    snaps = (
        await session.execute(
            select(OpsChannelInventorySnap).where(
                OpsChannelInventorySnap.sku_id.in_(sku_ids),
                OpsChannelInventorySnap.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    if not snaps:
        return

    orders = (
        await session.execute(
            select(OpsPendingOrderAging).where(
                OpsPendingOrderAging.sku_id.in_(sku_ids),
                OpsPendingOrderAging.is_deleted.is_(False),
            )
        )
    ).scalars().all()

    counts_by_sku: dict[int, dict[str, int]] = {
        sid: {"H24": 0, "H48": 0, "D3": 0, "D7": 0} for sid in sku_ids
    }
    for ord_row in orders:
        if ord_row.urge_status in ("NEAR_OVERDUE", "OVERDUE") and ord_row.sla_bucket in BUCKET_CODES:
            key = BUCKET_TO_API_KEY[ord_row.sla_bucket]
            counts_by_sku[ord_row.sku_id][key] += 1

    for snap in snaps:
        snap.overdue_order_buckets_json = counts_by_sku.get(
            snap.sku_id, {"H24": 0, "H48": 0, "D3": 0, "D7": 0}
        )


def _to_order_dto(
    ord_row: OpsPendingOrderAging,
    spu_code: str,
    spu_name: str,
    *,
    now: datetime,
    buckets_hours: tuple[int, int, int, int],
    warn_leads: tuple[int, int, int, int],
    chk007_ticket_no: str | None = None,
) -> PendingOrderItem:
    outcome = classify_pending_order_aging(
        paid_at=_to_shanghai(ord_row.paid_at),
        promise_latest_ship_at=_to_shanghai(ord_row.promise_latest_ship_at),
        now=now,
        explicit_sla_bucket=ord_row.sla_bucket,
        current_urge_status=ord_row.urge_status,
        buckets_hours=buckets_hours,
        warn_lead_hours=warn_leads,
    )
    ch: InventoryChannelCode = (
        ord_row.channel_code  # type: ignore[assignment]
        if ord_row.channel_code in FOUR_CHANNELS
        else "TMALL"
    )
    return PendingOrderItem(
        order_id=ord_row.id,
        channel_code=ch,
        platform_order_no=ord_row.platform_order_no,
        sku_id=ord_row.sku_id,
        sku_code=ord_row.sku_code,
        spu_code=spu_code,
        spu_name=spu_name,
        order_qty=ord_row.order_qty,
        paid_at=to_shanghai_iso(ord_row.paid_at),
        promise_latest_ship_at=to_shanghai_iso(ord_row.promise_latest_ship_at),
        sla_bucket=outcome.sla_bucket,
        remaining_hours=str(outcome.remaining_hours),
        warn_lead_hours=outcome.warn_lead_hours,
        urge_status=ord_row.urge_status,
        tracking_no_feedback=ord_row.tracking_no_feedback,
        chk007_ticket_no=chk007_ticket_no,
        version=ord_row.version,
        updated_at=to_shanghai_iso(ord_row.updated_at),
    )


async def list_pending_orders(
    session: AsyncSession,
    *,
    channel_code: str | None = None,
    sla_bucket: str | None = None,
    urge_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
    now: datetime | None = None,
) -> PendingOrderListResponse:
    """Paginated pending orders + live 4-tier bucket summary cards (`GET /api/v1/ops/pending-orders`)."""
    current = _to_shanghai(now)
    chk007 = await RuleLoader.get_rule(session, "CHK-007")
    buckets_hours, warn_leads = parse_aging_rule_params(chk007.threshold_params if chk007 else None)

    base_stmt = (
        select(OpsPendingOrderAging, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
        .join(ProdSkuMaster, OpsPendingOrderAging.sku_id == ProdSkuMaster.id)
        .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
        .where(
            OpsPendingOrderAging.is_deleted.is_(False),
            ProdSkuMaster.is_deleted.is_(False),
        )
    )
    if channel_code and channel_code in FOUR_CHANNELS:
        base_stmt = base_stmt.where(OpsPendingOrderAging.channel_code == channel_code)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        base_stmt = base_stmt.where(
            or_(
                OpsPendingOrderAging.platform_order_no.ilike(kw),
                OpsPendingOrderAging.sku_code.ilike(kw),
                ProdSpuMaster.spu_code.ilike(kw),
                ProdSpuMaster.spu_name.ilike(kw),
            )
        )

    all_rows = (
        await session.execute(
            base_stmt.order_by(OpsPendingOrderAging.promise_latest_ship_at.asc(), OpsPendingOrderAging.id.asc())
        )
    ).all()

    all_dtos = [
        _to_order_dto(
            ord_row,
            str(spu_code),
            str(spu_name),
            now=current,
            buckets_hours=buckets_hours,
            warn_leads=warn_leads,
        )
        for ord_row, spu_code, spu_name in all_rows
    ]
    summary = _build_bucket_summary(all_dtos, warn_leads)

    filtered = [
        it
        for it in all_dtos
        if (not sla_bucket or it.sla_bucket == sla_bucket)
        and (not urge_status or it.urge_status == urge_status)
    ]
    # Priority: OVERDUE -> NEAR_OVERDUE -> NORMAL -> URGED_SHIPPED -> REPORTED_DELAY
    rank = {
        "OVERDUE": 0,
        "NEAR_OVERDUE": 1,
        "NORMAL": 2,
        "REPORTED_DELAY": 3,
        "URGED_SHIPPED": 4,
    }
    filtered.sort(key=lambda x: (rank.get(x.urge_status, 9), x.promise_latest_ship_at))

    total = len(filtered)
    page_items = filtered[(page - 1) * page_size : page * page_size]
    return PendingOrderListResponse(
        total=total,
        page=page,
        page_size=page_size,
        overdue_buckets=summary,
        records=page_items,
    )


async def run_order_overdue_monitor(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: ShopHealthMonitorRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> ShopHealthMonitorResponse:
    """API-027 (`ORDER_OVERDUE` & `URGE_FEEDBACK`): 4-tier aging scan, CHK-007 & tracking writeback."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    chk007 = await RuleLoader.get_rule(session, "CHK-007")
    buckets_hours, warn_leads = parse_aging_rule_params(chk007.threshold_params if chk007 else None)

    # ------------------------------------------------------------------
    # Branch A: URGE_FEEDBACK (logistics tracking or delay-report writeback with 40901)
    # ------------------------------------------------------------------
    if req.monitor_type == "URGE_FEEDBACK":
        if not req.feedback_items:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "URGE_FEEDBACK 至少须提供 1 条催发回传记录")

        touched_sku_ids: set[int] = set()
        updated_dtos: list[PendingOrderItem] = []

        for fb in req.feedback_items:
            stmt = (
                select(OpsPendingOrderAging, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
                .join(ProdSkuMaster, OpsPendingOrderAging.sku_id == ProdSkuMaster.id)
                .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
                .where(OpsPendingOrderAging.is_deleted.is_(False))
            )
            if fb.order_id is not None:
                stmt = stmt.where(OpsPendingOrderAging.id == fb.order_id)
            elif fb.channel_code and fb.platform_order_no:
                stmt = stmt.where(
                    OpsPendingOrderAging.channel_code == fb.channel_code,
                    OpsPendingOrderAging.platform_order_no == fb.platform_order_no.strip(),
                )
            else:
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    "每条催发回传记录必须提供 order_id 或 (channel_code + platform_order_no)",
                )

            found = (await session.execute(stmt)).first()
            if found is None:
                raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "待发订单记录不存在", http_status=404)

            ord_row, spu_code, spu_name = found
            assert_version_match(
                ord_row,
                fb.version,
                entity_type="ops_pending_order_aging",
                entity_id=ord_row.platform_order_no,
            )
            before_snap = serialize_audit_snapshot(ord_row)
            updated_row = await update_with_version(
                session,
                OpsPendingOrderAging,
                entity_id=ord_row.id,
                expected_version=fb.version,
                values={
                    "urge_status": fb.urge_status,
                    "tracking_no_feedback": fb.tracking_no_feedback.strip(),
                },
                updated_by=actor_id,
            )
            assert updated_row is not None
            touched_sku_ids.add(updated_row.sku_id)

            await write_audit_log(
                session,
                module_code="M04_ORDER_AGING",
                action_code="ORDER_URGE_FEEDBACK",
                entity_type="ops_pending_order_aging",
                entity_id=updated_row.platform_order_no[:64],
                before_snapshot=before_snap,
                after_snapshot=serialize_audit_snapshot(updated_row),
                user_ctx=user_ctx,
                operator_id=actor_id,
                client_ip=client_ip,
                flush=True,
            )
            updated_dtos.append(
                _to_order_dto(
                    updated_row,
                    str(spu_code),
                    str(spu_name),
                    now=current,
                    buckets_hours=buckets_hours,
                    warn_leads=warn_leads,
                )
            )

        await _sync_inventory_snap_order_buckets(session, touched_sku_ids)
        audit_row = await write_audit_log(
            session,
            module_code="M04_ORDER_AGING",
            action_code="BATCH_ORDER_URGE_FEEDBACK",
            entity_type="ops_pending_order_aging",
            entity_id=f"FB-{uuid.uuid4().hex[:8].upper()}",
            before_snapshot={},
            after_snapshot={
                "order_nos": [d.platform_order_no for d in updated_dtos],
                "count": len(updated_dtos),
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        full_view = await list_pending_orders(
            session, channel_code=req.channel_code, page=1, page_size=1, now=current
        )
        return ShopHealthMonitorResponse(
            monitor_type="URGE_FEEDBACK",
            processed_cnt=len(updated_dtos),
            alert_triggered_cnt=0,
            overdue_buckets=full_view.overdue_buckets,
            chk007_tickets=[],
            orders=updated_dtos,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch B: ORDER_OVERDUE (upsert incoming orders if supplied + sweep DB -> CHK-007)
    # ------------------------------------------------------------------
    touched_sku_ids = set()

    if req.orders:
        # Strict 422 / 40003 guard on missing promise_latest_ship_at
        for idx, ord_in in enumerate(req.orders, start=1):
            if ord_in.promise_latest_ship_at is None:
                raise BizError(
                    ErrorCode.MISSING_ORDER_PROMISED_SHIP_AT,
                    f"订单缺少承诺最晚发货时间戳 (订单号: {ord_in.platform_order_no}, 第 {idx} 条)",
                )

        sku_codes = sorted({o.sku_code.strip().upper() for o in req.orders})
        sku_rows = (
            await session.execute(
                select(ProdSkuMaster).where(
                    ProdSkuMaster.sku_code.in_(sku_codes),
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).scalars().all()
        sku_map = {s.sku_code: s for s in sku_rows}
        missing_skus = [c for c in sku_codes if c not in sku_map]
        if missing_skus:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"待发订单关联 SKU 不存在: {', '.join(missing_skus)}",
                http_status=404,
            )

        for ord_in in req.orders:
            assert ord_in.promise_latest_ship_at is not None
            norm_sku = ord_in.sku_code.strip().upper()
            sku = sku_map[norm_sku]
            ord_no = ord_in.platform_order_no.strip()
            existing = (
                await session.execute(
                    select(OpsPendingOrderAging).where(
                        OpsPendingOrderAging.channel_code == ord_in.channel_code,
                        OpsPendingOrderAging.platform_order_no == ord_no,
                    )
                )
            ).scalar_one_or_none()

            outcome = classify_pending_order_aging(
                paid_at=_to_shanghai(ord_in.paid_at),
                promise_latest_ship_at=_to_shanghai(ord_in.promise_latest_ship_at),
                now=current,
                explicit_sla_bucket=ord_in.sla_bucket,
                current_urge_status=existing.urge_status if existing else "NORMAL",
                buckets_hours=buckets_hours,
                warn_lead_hours=warn_leads,
            )

            if existing is None:
                row = OpsPendingOrderAging(
                    channel_code=ord_in.channel_code,
                    platform_order_no=ord_no,
                    sku_id=sku.id,
                    sku_code=sku.sku_code,
                    order_qty=ord_in.order_qty,
                    paid_at=_to_shanghai(ord_in.paid_at),
                    promise_latest_ship_at=_to_shanghai(ord_in.promise_latest_ship_at),
                    sla_bucket=outcome.sla_bucket,
                    urge_status=outcome.urge_status,
                    created_by=actor_id,
                    updated_by=actor_id,
                )
                session.add(row)
            else:
                existing.sku_id = sku.id
                existing.sku_code = sku.sku_code
                existing.order_qty = ord_in.order_qty
                existing.paid_at = _to_shanghai(ord_in.paid_at)
                existing.promise_latest_ship_at = _to_shanghai(ord_in.promise_latest_ship_at)
                existing.sla_bucket = outcome.sla_bucket
                existing.urge_status = outcome.urge_status
                existing.is_deleted = False
                existing.updated_by = actor_id
            touched_sku_ids.add(sku.id)

        await session.flush()

    # Sweep active orders (filtered by channel_code if requested)
    sweep_stmt = (
        select(OpsPendingOrderAging, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
        .join(ProdSkuMaster, OpsPendingOrderAging.sku_id == ProdSkuMaster.id)
        .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
        .where(
            OpsPendingOrderAging.is_deleted.is_(False),
            ProdSkuMaster.is_deleted.is_(False),
        )
    )
    if req.channel_code:
        sweep_stmt = sweep_stmt.where(OpsPendingOrderAging.channel_code == req.channel_code)

    swept_rows = (
        await session.execute(
            sweep_stmt.order_by(OpsPendingOrderAging.promise_latest_ship_at.asc(), OpsPendingOrderAging.id.asc())
        )
    ).all()

    dtos: list[PendingOrderItem] = []
    chk007_tickets: list[str] = []

    for ord_row, spu_code, spu_name in swept_rows:
        outcome = classify_pending_order_aging(
            paid_at=_to_shanghai(ord_row.paid_at),
            promise_latest_ship_at=_to_shanghai(ord_row.promise_latest_ship_at),
            now=current,
            explicit_sla_bucket=ord_row.sla_bucket,
            current_urge_status=ord_row.urge_status,
            buckets_hours=buckets_hours,
            warn_lead_hours=warn_leads,
        )
        ord_row.sla_bucket = outcome.sla_bucket
        ord_row.urge_status = outcome.urge_status
        ord_row.updated_by = actor_id
        touched_sku_ids.add(ord_row.sku_id)

        tkt_no: str | None = None
        if outcome.needs_alert:
            status_label = "已超时" if outcome.urge_status == "OVERDUE" else f"临期(剩余{outcome.remaining_hours}h)"
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-007",
                target_entity_type="PENDING_ORDER",
                target_entity_key=f"{ord_row.channel_code}:{ord_row.platform_order_no}",
                error_summary=(
                    f"[{ord_row.sla_bucket}档] {ord_row.channel_code} 订单 {ord_row.platform_order_no} "
                    f"(SKU {ord_row.sku_code}×{ord_row.order_qty}) 发货{status_label}，请立即催发并回传物流单号"
                ),
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "channel_code": ord_row.channel_code,
                    "platform_order_no": ord_row.platform_order_no,
                    "sku_code": ord_row.sku_code,
                    "sla_bucket": outcome.sla_bucket,
                    "remaining_hours": str(outcome.remaining_hours),
                    "warn_lead_hours": outcome.warn_lead_hours,
                    "urge_status": outcome.urge_status,
                },
                actor_user_id=actor_id,
                now=current,
            )
            tkt_no = alert.ticket_no
            chk007_tickets.append(tkt_no)

        dtos.append(
            _to_order_dto(
                ord_row,
                str(spu_code),
                str(spu_name),
                now=current,
                buckets_hours=buckets_hours,
                warn_leads=warn_leads,
                chk007_ticket_no=tkt_no,
            )
        )

    await _sync_inventory_snap_order_buckets(session, touched_sku_ids)
    bucket_summary = _build_bucket_summary(dtos, warn_leads)

    audit_row = await write_audit_log(
        session,
        module_code="M04_ORDER_AGING",
        action_code="ORDER_OVERDUE_PATROL",
        entity_type="ops_pending_order_aging",
        entity_id=f"ORD-{current.strftime('%Y%m%d%H%M%S')}",
        before_snapshot={},
        after_snapshot={
            "processed_cnt": len(dtos),
            "alert_triggered_cnt": len(chk007_tickets),
            "chk007_tickets": chk007_tickets,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        operator_name_role="JOB-006(SYSTEM)" if user_ctx is None else None,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return ShopHealthMonitorResponse(
        monitor_type="ORDER_OVERDUE",
        processed_cnt=len(dtos),
        alert_triggered_cnt=len(chk007_tickets),
        overdue_buckets=bucket_summary,
        chk007_tickets=chk007_tickets,
        orders=dtos,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def import_pending_orders_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    client_ip: str = "",
    now: datetime | None = None,
) -> PendingOrdersExcelImportResponse:
    """Parse `.xlsx`/`.csv` pending orders, validate missing `promise_latest_ship_at` (40003) & patrol."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "待发订单导入模板至少须包含表头与 1 行订单数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _ORDER_EXCEL_HEADER_ALIASES.get(hdr.lower()) or _ORDER_EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    required_cols = ("channel_code", "platform_order_no", "sku_code", "paid_at", "promise_latest_ship_at")
    missing_cols = [c for c in required_cols if c not in col_map]
    if missing_cols:
        err_code = (
            ErrorCode.MISSING_ORDER_PROMISED_SHIP_AT
            if "promise_latest_ship_at" in missing_cols
            else ErrorCode.EXCEL_TEMPLATE_INVALID
        )
        raise BizError(
            err_code,
            f"待发订单模板缺少必需列: {', '.join(missing_cols)}",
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
    missing_ship_ts_error = False
    parsed_orders: list[PendingOrderInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        ch = str(_cell(row, "channel_code") or "").strip().upper()
        if ch not in FOUR_CHANNELS:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="channel_code",
                    raw_value=ch,
                    error_msg="渠道编码须为 DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU",
                )
            )
            continue

        ord_no = str(_cell(row, "platform_order_no") or "").strip()
        if len(ord_no) < 3:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="platform_order_no",
                    raw_value=ord_no,
                    error_msg="平台订单号不能为空且长度至少 3 位",
                )
            )
            continue

        sku_code = str(_cell(row, "sku_code") or "").strip().upper()
        if len(sku_code) < 6:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="sku_code",
                    raw_value=sku_code,
                    error_msg="SKU 编码格式无效",
                )
            )
            continue

        qty_raw = _cell(row, "order_qty")
        try:
            qty = int(qty_raw) if (qty_raw is not None and str(qty_raw).strip() != "") else 1
            if qty < 1:
                raise ValueError("qty < 1")
        except (TypeError, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="order_qty",
                    raw_value=str(qty_raw or ""),
                    error_msg="订单件数必须为正整数",
                )
            )
            continue

        paid_dt = _parse_dt_cell(_cell(row, "paid_at"))
        if paid_dt is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="paid_at",
                    raw_value=str(_cell(row, "paid_at") or ""),
                    error_msg="下单/支付时间格式非法（推荐 ISO-8601 或 YYYY-MM-DD HH:MM:SS）",
                )
            )
            continue

        ship_dt = _parse_dt_cell(_cell(row, "promise_latest_ship_at"))
        if ship_dt is None:
            missing_ship_ts_error = True
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="promise_latest_ship_at",
                    raw_value=str(_cell(row, "promise_latest_ship_at") or ""),
                    error_msg="订单缺少承诺最晚发货时间戳",
                )
            )
            continue

        bucket_raw = str(_cell(row, "sla_bucket") or "").strip().upper()
        bucket_val: SlaBucketCode | None = (
            bucket_raw
            if bucket_raw in BUCKET_CODES
            else None
        )

        parsed_orders.append(
            PendingOrderInput(
                channel_code=ch,
                platform_order_no=ord_no,
                sku_code=sku_code,
                order_qty=qty,
                paid_at=paid_dt,
                promise_latest_ship_at=ship_dt,
                sla_bucket=bucket_val,
            )
        )

    if errors:
        raise BizError(
            ErrorCode.MISSING_ORDER_PROMISED_SHIP_AT
            if missing_ship_ts_error
            else ErrorCode.EXCEL_TEMPLATE_INVALID,
            "订单缺少承诺最晚发货时间戳"
            if missing_ship_ts_error
            else f"待发订单导入存在 {len(errors)} 处校验错误",
            data={"errors": [e.model_dump() for e in errors]},
        )

    if not parsed_orders:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效待发订单行")

    mon_res = await run_order_overdue_monitor(
        session,
        user_ctx,
        ShopHealthMonitorRequest(monitor_type="ORDER_OVERDUE", orders=parsed_orders),
        client_ip=client_ip,
        now=now,
    )
    return PendingOrdersExcelImportResponse(
        imported_cnt=len(parsed_orders),
        alert_triggered_cnt=mon_res.alert_triggered_cnt,
        overdue_buckets=mon_res.overdue_buckets,
        chk007_tickets=mon_res.chk007_tickets,
        errors=[],
        operated_at=mon_res.operated_at,
    )
