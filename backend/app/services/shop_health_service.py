"""Business service for DEV-027 API-027: TRAFFIC_ATTRIBUTION (CHK-009) & RETURN_BATCH_TRACE (CHK-010).

Enforces:
- REQ-040 / RULE-029 / CHK-009: Pure-Decimal UV & CVR 7-day anomaly detection with dynamic
  `cfg_check_rule_dict(CHK-009)` thresholds (`min_uv_sample`, `uv_fluct_pct`, `cvr_drop_pct`),
  small-sample suppression, real 48h DB clue correlation (price ledger changes, SKU size-breaks,
  negative reviews, recent compliance alerts, ad spend drop), and 10s AI timeout breaker.
- REQ-041 / RULE-030 / CHK-010: Pure-Decimal 7-day refund/return/quality return rate monitor
  against `cfg_check_rule_dict(CHK-010)` thresholds, automatic 15-day `proc_purchase_order` batch
  locator with ZERO RULE-036 cost/settlement fields, and cross-dept CHK-010 alerts (Ops+CS+GM).
- `.xlsx`/`.csv` upload with row-level `ExcelRowError[]` (`422 / 42202`) & template generation.
"""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import Workbook
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.shop_health_advisor import (
    LlmShopHealthCallable,
    generate_return_joint_review_advice,
    generate_traffic_attribution_summary,
)
from app.core.audit import write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.security import UserContext
from app.models.channel import (
    OpsChannelInventorySnap,
    OpsChannelMetricDaily,
    OpsReviewCompetitorInsight,
)
from app.models.governance import GovAlertTicket, GovAuditLog
from app.models.procurement import ProcPurchaseInboundDiff, ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupSupplierProfile
from app.rules.alert_engine import AlertEngine
from app.rules.inventory_engine import FOUR_CHANNELS
from app.rules.rule_loader import RuleLoader
from app.rules.shop_health_engine import (
    evaluate_return_batch_anomaly,
    evaluate_traffic_anomaly,
    parse_chk009_params,
    parse_chk010_params,
    parse_chk048_params,
)
from app.schemas.common import to_shanghai_iso
from app.schemas.inventory_orders import (
    AbnormalStockCountSummary,
    InventoryChannelCode,
    RelatedPoBatchItem,
    ReturnBatchTraceItem,
    ReturnRateMetricInput,
    ReturnReasonOutput,
    ReturnReasonStat,
    ShopHealthMonitorRequest,
    ShopHealthMonitorResponse,
    ShopHealthSummaryResponse,
    ShopHealthThresholdsSummary,
    TrafficAttributionItem,
    TrafficClueItem,
    TrafficMetricInput,
)
from app.schemas.product import ExcelRowError
from app.services.inventory_service import _read_tabular_rows

_MAX_NUMERIC_7_2 = Decimal("99999.99")
_MIN_NUMERIC_7_2 = Decimal("-99999.99")
_NEG_REVIEW_KEYWORDS: tuple[str, ...] = (
    "差评",
    "色差",
    "缩水",
    "起球",
    "偏小",
    "偏大",
    "开线",
    "破损",
    "异味",
    "质量",
    "版型差",
)

_TRAFFIC_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "spu货号": "spu_code",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "channel_code": "channel_code",
    "渠道": "channel_code",
    "渠道编码": "channel_code",
    "stat_date": "stat_date",
    "日期": "stat_date",
    "统计日期": "stat_date",
    "current_uv": "current_uv",
    "当日uv": "current_uv",
    "访客数": "current_uv",
    "baseline_7d_uv": "baseline_7d_uv",
    "7日均uv": "baseline_7d_uv",
    "近7日日均uv": "baseline_7d_uv",
    "current_pv": "current_pv",
    "当日pv": "current_pv",
    "current_paid_buyers": "current_paid_buyers",
    "支付买家数": "current_paid_buyers",
    "current_cvr_pct": "current_cvr_pct",
    "当日转化率": "current_cvr_pct",
    "当日cvr": "current_cvr_pct",
    "baseline_7d_cvr_pct": "baseline_7d_cvr_pct",
    "7日均转化率": "baseline_7d_cvr_pct",
    "近7日均cvr": "baseline_7d_cvr_pct",
    "ad_spend_change_pct": "ad_spend_change_pct",
    "投放消耗变化率": "ad_spend_change_pct",
    "is_promo_calendar_day": "is_promo_calendar_day",
    "大促日": "is_promo_calendar_day",
}

_RETURN_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "spu货号": "spu_code",
    "sku_code": "sku_code",
    "sku编码": "sku_code",
    "channel_code": "channel_code",
    "渠道": "channel_code",
    "渠道编码": "channel_code",
    "stat_window_days": "stat_window_days",
    "统计窗口天数": "stat_window_days",
    "paid_orders_7d": "paid_orders_7d",
    "7日支付单数": "paid_orders_7d",
    "支付单数": "paid_orders_7d",
    "refund_orders_7d": "refund_orders_7d",
    "7日退款单数": "refund_orders_7d",
    "退款单数": "refund_orders_7d",
    "shipped_orders_7d": "shipped_orders_7d",
    "7日已发单数": "shipped_orders_7d",
    "已发货单数": "shipped_orders_7d",
    "return_orders_7d": "return_orders_7d",
    "7日退货单数": "return_orders_7d",
    "退货退款单数": "return_orders_7d",
    "quality_return_orders_7d": "quality_return_orders_7d",
    "品质退货单数": "quality_return_orders_7d",
    "质量退货单数": "quality_return_orders_7d",
    "top_return_reasons": "top_return_reasons",
    "top退货原因": "top_return_reasons",
    "主要退货原因": "top_return_reasons",
}


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _clamp_numeric_7_2(val: Decimal) -> Decimal:
    if val > _MAX_NUMERIC_7_2:
        return _MAX_NUMERIC_7_2
    if val < _MIN_NUMERIC_7_2:
        return _MIN_NUMERIC_7_2
    return val


def _parse_bool_cell(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return False
    return str(raw).strip().lower() in ("1", "true", "yes", "y", "是")


def _parse_date_cell(raw: Any) -> date | None:
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    cleaned = str(raw).strip().replace("/", "-")
    try:
        return date.fromisoformat(cleaned[:10])
    except ValueError:
        return None


async def _ensure_spu_inventory_snaps(
    session: AsyncSession,
    *,
    spu: ProdSpuMaster,
    sku_code: str | None,
    actor_id: int,
    now: datetime,
) -> tuple[list[ProdSkuMaster], list[OpsChannelInventorySnap]]:
    """Fetch active SKUs & existing inventory snapshots for an SPU (auto-create primary snap if none)."""
    sku_stmt = (
        select(ProdSkuMaster)
        .where(
            ProdSkuMaster.spu_id == spu.id,
            ProdSkuMaster.is_deleted.is_(False),
        )
        .order_by(ProdSkuMaster.id.asc())
    )
    all_skus = list((await session.execute(sku_stmt)).scalars().all())
    if sku_code:
        norm_sku = sku_code.strip().upper()
        target_skus = [s for s in all_skus if s.sku_code == norm_sku]
        if not target_skus:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"SKU {norm_sku} 不存在或不属于款号 {spu.spu_code}",
                http_status=404,
            )
    else:
        target_skus = all_skus

    if not target_skus:
        return all_skus, []

    target_sku_ids = [s.id for s in target_skus]
    snaps = list(
        (
            await session.execute(
                select(OpsChannelInventorySnap).where(
                    OpsChannelInventorySnap.sku_id.in_(target_sku_ids),
                    OpsChannelInventorySnap.is_deleted.is_(False),
                )
            )
        )
        .scalars()
        .all()
    )
    if not snaps:
        primary_sku = target_skus[0]
        new_snap = OpsChannelInventorySnap(
            sku_id=primary_sku.id,
            sku_code=primary_sku.sku_code,
            spu_code=spu.spu_code,
            last_calc_at=now,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(new_snap)
        await session.flush()
        snaps = [new_snap]

    return all_skus, snaps


async def _collect_48h_traffic_clues(
    session: AsyncSession,
    *,
    spu: ProdSpuMaster,
    skus: list[ProdSkuMaster],
    channel_code: InventoryChannelCode,
    ad_spend_change_pct: Decimal | None,
    now: datetime,
) -> list[TrafficClueItem]:
    """Correlate real DB events in the past 48 hours: price, stock size-break, reviews, alerts, ads."""
    window_start = now - timedelta(hours=48)
    sku_codes = [s.sku_code for s in skus]
    clues: list[TrafficClueItem] = []

    # 1. Price ledger / welfare changes in last 48h (`gov_audit_log`)
    price_entity_keys = [spu.spu_code, *sku_codes]
    price_logs = (
        await session.execute(
            select(GovAuditLog)
            .where(
                GovAuditLog.operated_at >= window_start,
                GovAuditLog.module_code == "M04_PRICE_LEDGER",
                GovAuditLog.entity_id.in_(price_entity_keys),
            )
            .order_by(GovAuditLog.operated_at.desc())
            .limit(8)
        )
    ).scalars().all()

    for log_row in price_logs:
        before = log_row.before_snapshot_json if isinstance(log_row.before_snapshot_json, dict) else {}
        after = log_row.after_snapshot_json if isinstance(log_row.after_snapshot_json, dict) else {}
        after_sku = after.get("sku") if isinstance(after.get("sku"), dict) else after
        before_daily = before.get("daily_sell_price")
        after_daily = after_sku.get("daily_sell_price") if isinstance(after_sku, dict) else None
        summary_msg = f"近48h价格台账发生变更({log_row.action_code}，SKU {log_row.entity_id})"
        if before_daily is not None and after_daily is not None:
            try:
                b_dec = Decimal(str(before_daily))
                a_dec = Decimal(str(after_daily))
                diff = a_dec - b_dec
                if diff > Decimal("0"):
                    summary_msg = (
                        f"近48h发生调价+{diff.quantize(Decimal('0.01'))}元"
                        f"（{b_dec.quantize(Decimal('0.01'))}→{a_dec.quantize(Decimal('0.01'))}元，"
                        f"SKU {log_row.entity_id}）"
                    )
                elif diff < Decimal("0"):
                    summary_msg = (
                        f"近48h发生降价{diff.quantize(Decimal('0.01'))}元"
                        f"（{b_dec.quantize(Decimal('0.01'))}→{a_dec.quantize(Decimal('0.01'))}元，"
                        f"SKU {log_row.entity_id}）"
                    )
            except (InvalidOperation, ValueError):
                pass
        elif log_row.action_code == "PRICE_LEDGER_REGISTER_WELFARE":
            summary_msg = f"近48h登记福利款低价活动（SKU {log_row.entity_id}）"

        clues.append(
            TrafficClueItem(
                clue_type="PRICE_CHANGE",
                occurred_at=to_shanghai_iso(log_row.operated_at),
                summary=summary_msg,
                ref_key=log_row.entity_id,
            )
        )

    # Check active price-freeze flag on SKUs
    frozen_skus = [s.sku_code for s in skus if s.price_freeze_flag]
    if frozen_skus:
        clues.append(
            TrafficClueItem(
                clue_type="PRICE_CHANGE",
                occurred_at=to_shanghai_iso(now),
                summary=f"当前有 {len(frozen_skus)} 个SKU处于价格异常冻结态(CHK-008)：{', '.join(frozen_skus[:3])}",
                ref_key=frozen_skus[0],
            )
        )

    # 2. SKU size-break / low-stock / negative-pool in `ops_channel_inventory_snap`
    if skus:
        snap_rows = (
            await session.execute(
                select(OpsChannelInventorySnap, ProdSkuMaster)
                .join(ProdSkuMaster, OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                .where(
                    ProdSkuMaster.spu_id == spu.id,
                    OpsChannelInventorySnap.is_deleted.is_(False),
                    ProdSkuMaster.is_deleted.is_(False),
                )
            )
        ).all()
        zero_or_neg_sizes: list[str] = []
        low_stock_sizes: list[str] = []
        latest_snap_ts = now
        for snap, sku_m in snap_rows:
            ch_map = snap.channel_sellable_json if isinstance(snap.channel_sellable_json, dict) else {}
            ch_qty = int(ch_map.get(channel_code, snap.raw_sellable_pool_qty)) if ch_map else snap.raw_sellable_pool_qty
            if snap.raw_sellable_pool_qty <= 0 or (ch_map and ch_qty <= 0):
                zero_or_neg_sizes.append(f"{sku_m.color_name}/{sku_m.size_code}")
                latest_snap_ts = snap.last_calc_at
            elif snap.raw_sellable_pool_qty < sku_m.safety_stock_threshold:
                low_stock_sizes.append(f"{sku_m.color_name}/{sku_m.size_code}")
                latest_snap_ts = snap.last_calc_at

        if zero_or_neg_sizes:
            clues.append(
                TrafficClueItem(
                    clue_type="STOCK_SIZE_BREAK",
                    occurred_at=to_shanghai_iso(latest_snap_ts),
                    summary=(
                        f"断码/售罄预警：{', '.join(zero_or_neg_sizes[:4])} 等 "
                        f"{len(zero_or_neg_sizes)} 个规格在 {channel_code} 可售为0或负库存"
                    ),
                    ref_key=spu.spu_code,
                )
            )
        elif low_stock_sizes:
            clues.append(
                TrafficClueItem(
                    clue_type="STOCK_SIZE_BREAK",
                    occurred_at=to_shanghai_iso(latest_snap_ts),
                    summary=(
                        f"库存告急：{', '.join(low_stock_sizes[:4])} 等 "
                        f"{len(low_stock_sizes)} 个规格低于安全库存线"
                    ),
                    ref_key=spu.spu_code,
                )
            )

    # 3. Recent 48h negative review insights (`ops_review_competitor_insight`)
    review_rows = (
        await session.execute(
            select(OpsReviewCompetitorInsight)
            .where(
                OpsReviewCompetitorInsight.is_deleted.is_(False),
                OpsReviewCompetitorInsight.target_key == spu.spu_code,
                OpsReviewCompetitorInsight.updated_at >= window_start,
            )
            .order_by(OpsReviewCompetitorInsight.updated_at.desc())
            .limit(4)
        )
    ).scalars().all()
    for rev in review_rows:
        blob = f"{rev.selling_points_and_looks_json} {rev.ai_action_advice}"
        matched_kw = [kw for kw in _NEG_REVIEW_KEYWORDS if kw in blob]
        if matched_kw:
            clues.append(
                TrafficClueItem(
                    clue_type="NEGATIVE_REVIEW",
                    occurred_at=to_shanghai_iso(rev.updated_at),
                    summary=f"近48h买家评价/复盘洞察检出负面反馈词({', '.join(matched_kw[:3])})",
                    ref_key=f"{rev.insight_type}:{rev.period_code}",
                )
            )

    # 4. Recent 48h compliance / promo / visual alerts (`gov_alert_ticket`)
    alert_filters = [
        GovAlertTicket.target_entity_key == spu.spu_code,
        GovAlertTicket.target_entity_key.ilike(f"%{spu.spu_code}%"),
    ]
    if sku_codes:
        alert_filters.append(GovAlertTicket.target_entity_key.in_(sku_codes))
    recent_alerts = (
        await session.execute(
            select(GovAlertTicket)
            .where(
                GovAlertTicket.is_deleted.is_(False),
                GovAlertTicket.created_at >= window_start,
                GovAlertTicket.rule_code.in_(
                    ("CHK-008", "CHK-011", "CHK-017", "CHK-020", "CHK-022", "CHK-025", "CHK-006")
                ),
                or_(*alert_filters),
            )
            .order_by(GovAlertTicket.created_at.desc())
            .limit(5)
        )
    ).scalars().all()
    for tkt in recent_alerts:
        clues.append(
            TrafficClueItem(
                clue_type="COMPLIANCE_ALERT",
                occurred_at=to_shanghai_iso(tkt.created_at),
                summary=f"近48h触发风控工单 {tkt.ticket_no}({tkt.rule_code})：{tkt.error_summary[:80]}",
                ref_key=tkt.ticket_no,
            )
        )

    # 5. Ad spend drop clue (explicit payload signal OR recent `ops_channel_metric_daily` drop)
    if ad_spend_change_pct is not None and ad_spend_change_pct <= Decimal("-30.00"):
        clues.append(
            TrafficClueItem(
                clue_type="AD_SPEND_DROP",
                occurred_at=to_shanghai_iso(now),
                summary=(
                    f"近48h投放消耗骤降 {ad_spend_change_pct.quantize(Decimal('0.01'))}%，"
                    "疑似影响自然与付费流量衔接"
                ),
                ref_key=channel_code,
            )
        )
    else:
        ad_rows = (
            await session.execute(
                select(OpsChannelMetricDaily)
                .where(
                    OpsChannelMetricDaily.is_deleted.is_(False),
                    OpsChannelMetricDaily.metric_domain == "AD_PLATFORM",
                    OpsChannelMetricDaily.stat_date >= (now - timedelta(days=3)).date(),
                )
                .order_by(OpsChannelMetricDaily.stat_date.desc())
                .limit(2)
            )
        ).scalars().all()
        if len(ad_rows) == 2 and ad_rows[1].ad_cost_amt > Decimal("0"):
            drop_pct = (
                (ad_rows[0].ad_cost_amt - ad_rows[1].ad_cost_amt)
                / ad_rows[1].ad_cost_amt
                * Decimal("100")
            ).quantize(Decimal("0.01"))
            if drop_pct <= Decimal("-30.00"):
                clues.append(
                    TrafficClueItem(
                        clue_type="AD_SPEND_DROP",
                        occurred_at=to_shanghai_iso(ad_rows[0].updated_at),
                        summary=(
                            f"近48h投放日消耗下滑 {drop_pct}% ({ad_rows[0].channel_or_platform}: "
                            f"{ad_rows[1].ad_cost_amt}→{ad_rows[0].ad_cost_amt})"
                        ),
                        ref_key=ad_rows[0].channel_or_platform,
                    )
                )

    return clues


async def _locate_15d_po_batches(
    session: AsyncSession,
    *,
    spu_code: str,
    now: datetime,
) -> list[RelatedPoBatchItem]:
    """Locate recent 15-day `proc_purchase_order` batches for `spu_code` with ZERO RULE-036 cost fields."""
    cutoff_dt = now - timedelta(days=15)
    cutoff_date = cutoff_dt.date()

    # Explicitly select ONLY non-cost operational columns (RULE-036 defense-in-depth!)
    po_rows = (
        await session.execute(
            select(
                ProcPurchaseOrder.id,
                ProcPurchaseOrder.po_no,
                ProcPurchaseOrder.order_type,
                ProcPurchaseOrder.po_status,
                ProcPurchaseOrder.supplier_id,
                SupSupplierProfile.supplier_code,
                SupSupplierProfile.supplier_name,
                ProcPurchaseOrder.manual_total_order_qty,
                ProcPurchaseOrder.promised_delivery_date,
                ProcPurchaseOrder.latest_eta_date,
                ProcPurchaseOrder.created_at,
            )
            .join(SupSupplierProfile, ProcPurchaseOrder.supplier_id == SupSupplierProfile.id)
            .where(
                ProcPurchaseOrder.spu_code == spu_code,
                ProcPurchaseOrder.is_deleted.is_(False),
                ProcPurchaseOrder.po_status.notin_(("CANCELLED", "RISK_INTERCEPTED")),
            )
            .order_by(ProcPurchaseOrder.created_at.desc(), ProcPurchaseOrder.id.desc())
            .limit(30)
        )
    ).all()
    if not po_rows:
        return []

    po_ids = [int(r.id) for r in po_rows]
    inb_rows = (
        await session.execute(
            select(
                ProcPurchaseInboundDiff.po_id,
                func.coalesce(func.sum(ProcPurchaseInboundDiff.net_inbound_qty), 0),
                func.max(ProcPurchaseInboundDiff.first_inbound_at),
            )
            .where(
                ProcPurchaseInboundDiff.po_id.in_(po_ids),
                ProcPurchaseInboundDiff.is_deleted.is_(False),
            )
            .group_by(ProcPurchaseInboundDiff.po_id)
        )
    ).all()
    inb_map: dict[int, tuple[int, datetime | None]] = {
        int(po_id): (int(net_qty or 0), first_inb) for po_id, net_qty, first_inb in inb_rows
    }

    batches: list[RelatedPoBatchItem] = []
    for row in po_rows:
        po_id = int(row.id)
        net_inb, first_inb = inb_map.get(po_id, (0, None))
        in_window = (
            (first_inb is not None and _to_shanghai(first_inb) >= cutoff_dt)
            or row.latest_eta_date >= cutoff_date
            or row.promised_delivery_date >= cutoff_date
            or _to_shanghai(row.created_at) >= cutoff_dt
        )
        if not in_window:
            continue
        batches.append(
            RelatedPoBatchItem(
                po_id=po_id,
                po_no=str(row.po_no),
                order_type=str(row.order_type),
                po_status=str(row.po_status),
                supplier_id=int(row.supplier_id),
                supplier_code=str(row.supplier_code),
                supplier_name=str(row.supplier_name),
                ordered_qty=int(row.manual_total_order_qty),
                net_inbound_qty=net_inb,
                promised_delivery_date=row.promised_delivery_date.isoformat(),
                latest_eta_date=row.latest_eta_date.isoformat(),
                first_inbound_at=to_shanghai_iso(first_inb) if first_inb is not None else None,
            )
        )
        if len(batches) >= 10:
            break

    return batches


async def run_traffic_attribution_monitor(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: ShopHealthMonitorRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> ShopHealthMonitorResponse:
    """API-027 (`TRAFFIC_ATTRIBUTION`): UV/CVR anomaly detection + 48h clues + 10s AI + `CHK-009`."""
    if not req.traffic_items:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "TRAFFIC_ATTRIBUTION 至少须提供 1 条流量指标记录")

    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    chk009 = await RuleLoader.get_rule(session, "CHK-009")
    thresholds = parse_chk009_params(chk009.threshold_params if chk009 else None)

    spu_codes = sorted({it.spu_code.strip().upper() for it in req.traffic_items})
    spu_rows = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code.in_(spu_codes),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    spu_map = {s.spu_code: s for s in spu_rows}
    missing_spus = [c for c in spu_codes if c not in spu_map]
    if missing_spus:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"流量监控关联款号(SPU)不存在: {', '.join(missing_spus)}",
            http_status=404,
        )

    items_out: list[TrafficAttributionItem] = []
    chk009_tickets: list[str] = []
    skipped_cnt = 0
    any_degraded = False
    summary_lines: list[str] = []

    for item in req.traffic_items:
        norm_spu = item.spu_code.strip().upper()
        spu = spu_map[norm_spu]
        eff_channel: InventoryChannelCode = item.channel_code
        eff_date = item.stat_date or current.date()

        all_skus, snaps = await _ensure_spu_inventory_snaps(
            session,
            spu=spu,
            sku_code=item.sku_code,
            actor_id=actor_id,
            now=current,
        )
        outcome = evaluate_traffic_anomaly(
            current_uv=item.current_uv,
            baseline_7d_uv=item.baseline_7d_uv,
            current_paid_buyers=item.current_paid_buyers,
            current_cvr_pct=item.current_cvr_pct,
            baseline_7d_cvr_pct=item.baseline_7d_cvr_pct,
            is_promo_calendar_day=item.is_promo_calendar_day,
            thresholds=thresholds,
        )
        if outcome.sample_skipped:
            skipped_cnt += 1

        clues = (
            await _collect_48h_traffic_clues(
                session,
                spu=spu,
                skus=all_skus,
                channel_code=eff_channel,
                ad_spend_change_pct=item.ad_spend_change_pct,
                now=current,
            )
            if not outcome.sample_skipped
            else []
        )
        clue_texts = [c.summary for c in clues]

        ai_text, degraded = await generate_traffic_attribution_summary(
            spu_code=spu.spu_code,
            spu_name=spu.spu_name,
            channel_code=eff_channel,
            outcome=outcome,
            clue_summaries=clue_texts,
            llm_callable=llm_callable,
        )
        if degraded:
            any_degraded = True

        tkt_no: str | None = None
        if outcome.is_anomalous:
            clue_brief = clue_texts[0] if clue_texts else "近48h未见改价/断码/置顶差评，请排查流量与搜索权重"
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-009",
                target_entity_type="SPU_TRAFFIC",
                target_entity_key=f"{eff_channel}:{spu.spu_code}",
                error_summary=(
                    f"[{eff_channel}] {spu.spu_code}({spu.spu_name}) 流量/转化异常："
                    f"{'；'.join(outcome.anomaly_reasons)}｜线索：{clue_brief}"
                )[:512],
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "channel_code": eff_channel,
                    "spu_code": spu.spu_code,
                    "spu_name": spu.spu_name,
                    "stat_date": eff_date.isoformat(),
                    "current_uv": outcome.current_uv,
                    "baseline_7d_uv": str(outcome.baseline_7d_uv),
                    "uv_7d_change_pct": str(outcome.uv_7d_change_pct),
                    "current_cvr_pct": str(outcome.current_cvr_pct),
                    "baseline_7d_cvr_pct": str(outcome.baseline_7d_cvr_pct),
                    "cvr_7d_change_pct": str(outcome.cvr_7d_change_pct),
                    "anomaly_reasons": list(outcome.anomaly_reasons),
                    "clues_48h": [c.model_dump() for c in clues],
                    "ai_attribution_summary": ai_text,
                    "degraded_to_manual": degraded,
                },
                actor_user_id=actor_id,
                now=current,
            )
            tkt_no = alert.ticket_no
            chk009_tickets.append(tkt_no)
            summary_lines.append(f"{spu.spu_code}({eff_channel}): {tkt_no}")

        dto = TrafficAttributionItem(
            spu_code=spu.spu_code,
            spu_name=spu.spu_name,
            sku_code=item.sku_code.strip().upper() if item.sku_code else None,
            channel_code=eff_channel,
            stat_date=eff_date.isoformat(),
            current_uv=outcome.current_uv,
            baseline_7d_uv=str(outcome.baseline_7d_uv),
            uv_7d_change_pct=str(outcome.uv_7d_change_pct),
            current_cvr_pct=str(outcome.current_cvr_pct),
            baseline_7d_cvr_pct=str(outcome.baseline_7d_cvr_pct),
            cvr_7d_change_pct=str(outcome.cvr_7d_change_pct),
            is_promo_calendar_day=outcome.is_promo_calendar_day,
            sample_skipped=outcome.sample_skipped,
            is_anomalous=outcome.is_anomalous,
            anomaly_reasons=list(outcome.anomaly_reasons),
            clues_48h=clues,
            ai_attribution_summary=ai_text,
            degraded_to_manual=degraded,
            chk009_ticket_no=tkt_no,
        )
        items_out.append(dto)

        # Persist traffic metrics & snapshot onto `ops_channel_inventory_snap`
        for snap in snaps:
            snap.uv_7d_change_pct = _clamp_numeric_7_2(outcome.uv_7d_change_pct)
            snap.cvr_7d_change_pct = _clamp_numeric_7_2(outcome.cvr_7d_change_pct)
            merged_promo = dict(snap.promo_recalc_snapshot_json or {})
            traffic_by_ch = (
                dict(merged_promo["traffic_monitor"])
                if isinstance(merged_promo.get("traffic_monitor"), dict)
                else {}
            )
            traffic_by_ch[eff_channel] = dto.model_dump()
            merged_promo["traffic_monitor"] = traffic_by_ch
            snap.promo_recalc_snapshot_json = merged_promo
            snap.updated_by = actor_id

    await session.flush()
    audit_row = await write_audit_log(
        session,
        module_code="M04_SHOP_HEALTH",
        action_code="TRAFFIC_ATTRIBUTION_PATROL",
        entity_type="ops_channel_inventory_snap",
        entity_id=f"TRF-{current.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
        before_snapshot={},
        after_snapshot={
            "processed_cnt": len(items_out),
            "alert_triggered_cnt": len(chk009_tickets),
            "skipped_small_sample_cnt": skipped_cnt,
            "chk009_tickets": chk009_tickets,
            "degraded_to_manual": any_degraded,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    batch_summary = (
        f"本次共巡检 {len(items_out)} 个单品流量指标：触发 CHK-009 预警 {len(chk009_tickets)} 条"
        f"（小样本跳过 {skipped_cnt} 条）。"
        + (f" 异常单据：{', '.join(summary_lines)}" if summary_lines else "")
    )
    return ShopHealthMonitorResponse(
        monitor_type="TRAFFIC_ATTRIBUTION",
        processed_cnt=len(items_out),
        alert_triggered_cnt=len(chk009_tickets),
        skipped_small_sample_cnt=skipped_cnt,
        overdue_buckets=None,
        chk009_tickets=chk009_tickets,
        traffic_alerts=items_out,
        degraded_to_manual=any_degraded,
        ai_summary=batch_summary,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def run_return_batch_trace_monitor(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: ShopHealthMonitorRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> ShopHealthMonitorResponse:
    """API-027 (`RETURN_BATCH_TRACE`): 7d refund/return monitor + 15d non-cost PO locator + `CHK-010`."""
    if not req.return_items:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "RETURN_BATCH_TRACE 至少须提供 1 条退货率指标记录")

    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    chk010 = await RuleLoader.get_rule(session, "CHK-010")
    thresholds = parse_chk010_params(chk010.threshold_params if chk010 else None)

    spu_codes = sorted({it.spu_code.strip().upper() for it in req.return_items})
    spu_rows = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code.in_(spu_codes),
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()
    spu_map = {s.spu_code: s for s in spu_rows}
    missing_spus = [c for c in spu_codes if c not in spu_map]
    if missing_spus:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"退货率监控关联款号(SPU)不存在: {', '.join(missing_spus)}",
            http_status=404,
        )

    items_out: list[ReturnBatchTraceItem] = []
    chk010_tickets: list[str] = []
    skipped_cnt = 0
    any_degraded = False
    summary_lines: list[str] = []

    for item in req.return_items:
        norm_spu = item.spu_code.strip().upper()
        spu = spu_map[norm_spu]
        eff_channel: InventoryChannelCode = item.channel_code

        _all_skus, snaps = await _ensure_spu_inventory_snaps(
            session,
            spu=spu,
            sku_code=item.sku_code,
            actor_id=actor_id,
            now=current,
        )
        raw_reasons = [
            (r.reason_label, r.count, r.ratio_pct) for r in item.top_return_reasons
        ]
        outcome = evaluate_return_batch_anomaly(
            paid_orders_7d=item.paid_orders_7d,
            refund_orders_7d=item.refund_orders_7d,
            shipped_orders_7d=item.shipped_orders_7d,
            return_orders_7d=item.return_orders_7d,
            quality_return_orders_7d=item.quality_return_orders_7d,
            raw_return_reasons=raw_reasons,
            thresholds=thresholds,
        )
        if outcome.sample_skipped:
            skipped_cnt += 1

        batches = (
            await _locate_15d_po_batches(session, spu_code=spu.spu_code, now=current)
            if not outcome.sample_skipped
            else []
        )
        po_nos = [b.po_no for b in batches]

        ai_advice, degraded = await generate_return_joint_review_advice(
            spu_code=spu.spu_code,
            spu_name=spu.spu_name,
            channel_code=eff_channel,
            outcome=outcome,
            related_po_nos=po_nos,
            llm_callable=llm_callable,
        )
        if degraded:
            any_degraded = True

        tkt_no: str | None = None
        if outcome.is_anomalous:
            po_label = "、".join(po_nos[:3]) if po_nos else "无近15天关联PO"
            alert = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-010",
                target_entity_type="SPU_RETURN_BATCH",
                target_entity_key=f"{eff_channel}:{spu.spu_code}",
                error_summary=(
                    f"[{eff_channel}] {spu.spu_code}({spu.spu_name}) 退货/退款率超标："
                    f"{'；'.join(outcome.anomaly_reasons)}｜关联批次：{po_label}"
                )[:512],
                assignee_user_id=actor_id,
                ai_evidence_snapshot={
                    "channel_code": eff_channel,
                    "spu_code": spu.spu_code,
                    "spu_name": spu.spu_name,
                    "stat_window_days": item.stat_window_days,
                    "paid_orders_7d": outcome.paid_orders_7d,
                    "refund_orders_7d": outcome.refund_orders_7d,
                    "shipped_orders_7d": outcome.shipped_orders_7d,
                    "return_orders_7d": outcome.return_orders_7d,
                    "quality_return_orders_7d": outcome.quality_return_orders_7d,
                    "refund_rate_7d": str(outcome.refund_rate_7d),
                    "return_rate_7d": str(outcome.return_rate_7d),
                    "quality_return_rate_7d": str(outcome.quality_return_rate_7d),
                    "anomaly_reasons": list(outcome.anomaly_reasons),
                    "related_po_nos": po_nos,
                    # Strictly non-cost batch summary (RULE-036 compliant)
                    "related_po_batches": [b.model_dump() for b in batches],
                    "ai_joint_review_advice": ai_advice,
                    "degraded_to_manual": degraded,
                },
                actor_user_id=actor_id,
                now=current,
            )
            tkt_no = alert.ticket_no
            chk010_tickets.append(tkt_no)
            summary_lines.append(f"{spu.spu_code}({eff_channel}->{po_label}): {tkt_no}")

        dto = ReturnBatchTraceItem(
            spu_code=spu.spu_code,
            spu_name=spu.spu_name,
            sku_code=item.sku_code.strip().upper() if item.sku_code else None,
            channel_code=eff_channel,
            stat_window_days=item.stat_window_days,
            paid_orders_7d=outcome.paid_orders_7d,
            refund_orders_7d=outcome.refund_orders_7d,
            shipped_orders_7d=outcome.shipped_orders_7d,
            return_orders_7d=outcome.return_orders_7d,
            quality_return_orders_7d=outcome.quality_return_orders_7d,
            refund_rate_7d=str(outcome.refund_rate_7d),
            return_rate_7d=str(outcome.return_rate_7d),
            quality_return_rate_7d=str(outcome.quality_return_rate_7d),
            top_return_reasons=[
                ReturnReasonOutput(
                    reason_label=r.reason_label,
                    count=r.count,
                    ratio_pct=str(r.ratio_pct),
                )
                for r in outcome.top_return_reasons
            ],
            sample_skipped=outcome.sample_skipped,
            is_anomalous=outcome.is_anomalous,
            anomaly_reasons=list(outcome.anomaly_reasons),
            related_po_batches=batches,
            ai_joint_review_advice=ai_advice,
            degraded_to_manual=degraded,
            chk010_ticket_no=tkt_no,
        )
        items_out.append(dto)

        # Persist 7d refund & return rates onto `ops_channel_inventory_snap`
        for snap in snaps:
            snap.refund_rate_7d = outcome.refund_rate_7d
            snap.return_rate_7d = outcome.return_rate_7d
            merged_promo = dict(snap.promo_recalc_snapshot_json or {})
            return_by_ch = (
                dict(merged_promo["return_monitor"])
                if isinstance(merged_promo.get("return_monitor"), dict)
                else {}
            )
            return_by_ch[eff_channel] = dto.model_dump()
            merged_promo["return_monitor"] = return_by_ch
            snap.promo_recalc_snapshot_json = merged_promo
            snap.updated_by = actor_id

    await session.flush()
    audit_row = await write_audit_log(
        session,
        module_code="M04_SHOP_HEALTH",
        action_code="RETURN_BATCH_TRACE_PATROL",
        entity_type="ops_channel_inventory_snap",
        entity_id=f"RET-{current.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
        before_snapshot={},
        after_snapshot={
            "processed_cnt": len(items_out),
            "alert_triggered_cnt": len(chk010_tickets),
            "skipped_small_sample_cnt": skipped_cnt,
            "chk010_tickets": chk010_tickets,
            "degraded_to_manual": any_degraded,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    batch_summary = (
        f"本次共巡检 {len(items_out)} 个单品7日退货指标：触发 CHK-010 预警 {len(chk010_tickets)} 条"
        f"（小样本跳过 {skipped_cnt} 条）。"
        + (f" 异常批次：{', '.join(summary_lines)}" if summary_lines else "")
    )
    return ShopHealthMonitorResponse(
        monitor_type="RETURN_BATCH_TRACE",
        processed_cnt=len(items_out),
        alert_triggered_cnt=len(chk010_tickets),
        skipped_small_sample_cnt=skipped_cnt,
        overdue_buckets=None,
        chk010_tickets=chk010_tickets,
        return_alerts=items_out,
        degraded_to_manual=any_degraded,
        ai_summary=batch_summary,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def get_shop_health_summary(
    session: AsyncSession,
    *,
    channel_code: str | None = None,
    keyword: str | None = None,
    now: datetime | None = None,
) -> ShopHealthSummaryResponse:
    """Read persisted traffic attribution, return batch traces, dynamic thresholds & abnormal counts."""
    current = _to_shanghai(now)
    chk009_rule = await RuleLoader.get_rule(session, "CHK-009")
    chk010_rule = await RuleLoader.get_rule(session, "CHK-010")
    chk048_rule = await RuleLoader.get_rule(session, "CHK-048")
    t009 = parse_chk009_params(chk009_rule.threshold_params if chk009_rule else None)
    t010 = parse_chk010_params(chk010_rule.threshold_params if chk010_rule else None)
    t048 = parse_chk048_params(chk048_rule.threshold_params if chk048_rule else None)

    snaps = (
        await session.execute(
            select(OpsChannelInventorySnap)
            .where(OpsChannelInventorySnap.is_deleted.is_(False))
            .order_by(OpsChannelInventorySnap.updated_at.desc())
        )
    ).scalars().all()

    need_cnt = 0
    reported_cnt = 0
    unreported_cnt = 0
    traffic_dedup: dict[tuple[str, str], TrafficAttributionItem] = {}
    return_dedup: dict[tuple[str, str], ReturnBatchTraceItem] = {}
    kw_lower = keyword.strip().lower() if keyword and keyword.strip() else ""

    for snap in snaps:
        if snap.abnormal_stock_report_status == "NEED_REPORT":
            need_cnt += 1
        elif snap.abnormal_stock_report_status == "REPORTED":
            reported_cnt += 1
        elif snap.abnormal_stock_report_status == "UNREPORTED_ALERT":
            unreported_cnt += 1

        pj = snap.promo_recalc_snapshot_json if isinstance(snap.promo_recalc_snapshot_json, dict) else {}
        t_map = pj.get("traffic_monitor")
        if isinstance(t_map, dict):
            for ch_key, raw_item in t_map.items():
                if not isinstance(raw_item, dict):
                    continue
                if channel_code and ch_key != channel_code:
                    continue
                try:
                    parsed_t = TrafficAttributionItem.model_validate(raw_item)
                except Exception:
                    continue
                if kw_lower and kw_lower not in f"{parsed_t.spu_code} {parsed_t.spu_name}".lower():
                    continue
                dedup_k = (parsed_t.spu_code, parsed_t.channel_code)
                if dedup_k not in traffic_dedup:
                    traffic_dedup[dedup_k] = parsed_t

        r_map = pj.get("return_monitor")
        if isinstance(r_map, dict):
            for ch_key, raw_item in r_map.items():
                if not isinstance(raw_item, dict):
                    continue
                if channel_code and ch_key != channel_code:
                    continue
                try:
                    parsed_r = ReturnBatchTraceItem.model_validate(raw_item)
                except Exception:
                    continue
                if kw_lower and kw_lower not in f"{parsed_r.spu_code} {parsed_r.spu_name}".lower():
                    continue
                dedup_k = (parsed_r.spu_code, parsed_r.channel_code)
                if dedup_k not in return_dedup:
                    return_dedup[dedup_k] = parsed_r

    traffic_list = sorted(
        traffic_dedup.values(),
        key=lambda x: (not x.is_anomalous, x.spu_code, x.channel_code),
    )
    return_list = sorted(
        return_dedup.values(),
        key=lambda x: (not x.is_anomalous, x.spu_code, x.channel_code),
    )

    return ShopHealthSummaryResponse(
        thresholds=ShopHealthThresholdsSummary(
            chk009={
                "min_uv_sample": t009.min_uv_sample,
                "uv_fluct_pct": str(t009.uv_fluct_pct),
                "cvr_drop_pct": str(t009.cvr_drop_pct),
            },
            chk010={
                "min_order_sample": t010.min_order_sample,
                "max_refund_rate_pct": str(t010.max_refund_rate_pct),
                "max_return_rate_pct": str(t010.max_return_rate_pct),
                "max_quality_return_pct": str(t010.max_quality_return_pct),
            },
            chk048={
                "report_deadline_hhmm": t048.report_deadline_hhmm,
                "abnormal_defect_qty_threshold": t048.abnormal_defect_qty_threshold,
            },
        ),
        traffic_snapshots=traffic_list,
        return_snapshots=return_list,
        abnormal_stock_summary=AbnormalStockCountSummary(
            need_report_cnt=need_cnt,
            reported_cnt=reported_cnt,
            unreported_alert_cnt=unreported_cnt,
        ),
        generated_at=to_shanghai_iso(current),
    )


def build_traffic_template_xlsx() -> bytes:
    """Build standard zero-cost `.xlsx` template for `TRAFFIC_ATTRIBUTION` (`CHK-009`)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "流量转化监控导入模板"
    ws.append(
        [
            "spu_code",
            "channel_code",
            "stat_date",
            "current_uv",
            "baseline_7d_uv",
            "current_cvr_pct",
            "baseline_7d_cvr_pct",
            "ad_spend_change_pct",
            "is_promo_calendar_day",
        ]
    )
    ws.append(
        [
            "SPU-2026AW-088",
            "TMALL",
            datetime.now(SHANGHAI_TZ).date().isoformat(),
            800,
            "1500.00",
            "2.10",
            "3.50",
            "-35.00",
            "FALSE",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def build_return_template_xlsx() -> bytes:
    """Build standard zero-cost `.xlsx` template for `RETURN_BATCH_TRACE` (`CHK-010`)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "退货批次定位导入模板"
    ws.append(
        [
            "spu_code",
            "channel_code",
            "stat_window_days",
            "paid_orders_7d",
            "refund_orders_7d",
            "shipped_orders_7d",
            "return_orders_7d",
            "quality_return_orders_7d",
            "top_return_reasons",
        ]
    )
    ws.append(
        [
            "SPU-2026AW-088",
            "DOUYIN",
            7,
            120,
            66,
            100,
            62,
            12,
            "尺码偏小:35;色差问题:15;走线开线:12",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _parse_return_reasons_cell(raw: Any) -> list[ReturnReasonStat]:
    if raw is None or not str(raw).strip():
        return []
    text_val = str(raw).strip()
    out: list[ReturnReasonStat] = []
    for seg in text_val.replace("；", ";").replace("，", ",").split(";"):
        part = seg.strip()
        if not part:
            continue
        if ":" in part or "：" in part:
            label, cnt_s = part.replace("：", ":", 1).split(":", 1)
            try:
                cnt = max(int(Decimal(cnt_s.strip())), 0)
            except (InvalidOperation, ValueError):
                cnt = 1
            if label.strip():
                out.append(ReturnReasonStat(reason_label=label.strip()[:64], count=cnt))
        else:
            out.append(ReturnReasonStat(reason_label=part[:64], count=1))
    return out


async def import_traffic_metrics_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> ShopHealthMonitorResponse:
    """Parse `.xlsx`/`.csv` traffic metrics, return row-level `ExcelRowError[]` (42202) or run CHK-009."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "流量监控模板至少须包含表头与 1 行有效数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _TRAFFIC_EXCEL_HEADER_ALIASES.get(hdr.lower()) or _TRAFFIC_EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    required = ("spu_code", "channel_code", "current_uv", "baseline_7d_uv")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"流量监控导入模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_items: list[TrafficMetricInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _opt_pct(cur_row_idx: int, cur_row: list[Any], col_key: str) -> Decimal | None:
        raw_v = _cell(cur_row, col_key)
        if raw_v is None or str(raw_v).strip() == "":
            return None
        try:
            d = Decimal(str(raw_v).strip().rstrip("%"))
            if d < Decimal("0") or d > Decimal("100"):
                raise ValueError("pct range")
            return d
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=cur_row_idx,
                    column_name=col_key,
                    raw_value=str(raw_v),
                    error_msg=f"{col_key} 必须在 0~100 区间内",
                )
            )
            return None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        spu_code = str(_cell(row, "spu_code") or "").strip().upper()
        if len(spu_code) < 3:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=spu_code,
                    error_msg="款号(spu_code)不能为空且长度至少3位",
                )
            )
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

        uv_raw = _cell(row, "current_uv")
        try:
            uv_dec = Decimal(str(uv_raw).strip())
            cur_uv = int(uv_dec)
            if uv_dec != Decimal(cur_uv) or cur_uv < 0:
                raise ValueError("invalid uv")
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="current_uv",
                    raw_value=str(uv_raw or ""),
                    error_msg="当日UV必须为非负整数",
                )
            )
            continue

        base_uv_raw = _cell(row, "baseline_7d_uv")
        try:
            base_uv = Decimal(str(base_uv_raw).strip())
            if base_uv < Decimal("0"):
                raise ValueError("neg base uv")
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="baseline_7d_uv",
                    raw_value=str(base_uv_raw or ""),
                    error_msg="7日均UV必须为非负数字",
                )
            )
            continue

        cur_cvr = _opt_pct(row_idx, row, "current_cvr_pct")
        base_cvr = _opt_pct(row_idx, row, "baseline_7d_cvr_pct")

        ad_chg_raw = _cell(row, "ad_spend_change_pct")
        ad_chg: Decimal | None = None
        if ad_chg_raw is not None and str(ad_chg_raw).strip() != "":
            try:
                ad_chg = Decimal(str(ad_chg_raw).strip().rstrip("%"))
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="ad_spend_change_pct",
                        raw_value=str(ad_chg_raw),
                        error_msg="投放消耗变化率必须为合法数字",
                    )
                )
                continue

        sku_raw = str(_cell(row, "sku_code") or "").strip().upper() or None
        parsed_items.append(
            TrafficMetricInput(
                spu_code=spu_code,
                sku_code=sku_raw,
                channel_code=cast(InventoryChannelCode, ch),
                stat_date=_parse_date_cell(_cell(row, "stat_date")),
                current_uv=cur_uv,
                baseline_7d_uv=base_uv,
                current_cvr_pct=cur_cvr,
                baseline_7d_cvr_pct=base_cvr,
                ad_spend_change_pct=ad_chg,
                is_promo_calendar_day=_parse_bool_cell(_cell(row, "is_promo_calendar_day")),
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"流量监控导入存在 {len(errors)} 处校验错误，已回滚本次导入",
            data={"errors": [e.model_dump() for e in errors]},
        )
    if not parsed_items:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效流量数据行")

    return await run_traffic_attribution_monitor(
        session,
        user_ctx,
        ShopHealthMonitorRequest(monitor_type="TRAFFIC_ATTRIBUTION", traffic_items=parsed_items),
        client_ip=client_ip,
        now=now,
        llm_callable=llm_callable,
    )


async def import_return_metrics_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> ShopHealthMonitorResponse:
    """Parse `.xlsx`/`.csv` 7d return metrics, return `ExcelRowError[]` (42202) or run CHK-010."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "退货监控模板至少须包含表头与 1 行有效数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _RETURN_EXCEL_HEADER_ALIASES.get(hdr.lower()) or _RETURN_EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    required = (
        "spu_code",
        "channel_code",
        "paid_orders_7d",
        "refund_orders_7d",
        "shipped_orders_7d",
        "return_orders_7d",
    )
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"退货监控导入模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_items: list[ReturnRateMetricInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _req_nonneg_int(row_idx: int, row: list[Any], key: str, default: int | None = None) -> int | None:
        raw_v = _cell(row, key)
        if raw_v is None or str(raw_v).strip() == "":
            if default is not None:
                return default
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value="",
                    error_msg=f"{key} 不能为空且必须为非负整数",
                )
            )
            return None
        try:
            d = Decimal(str(raw_v).strip())
            iv = int(d)
            if d != Decimal(iv) or iv < 0:
                raise ValueError("neg int")
            return iv
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw_v),
                    error_msg=f"{key} 必须为非负整数",
                )
            )
            return None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        spu_code = str(_cell(row, "spu_code") or "").strip().upper()
        if len(spu_code) < 3:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=spu_code,
                    error_msg="款号(spu_code)不能为空且长度至少3位",
                )
            )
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

        paid = _req_nonneg_int(row_idx, row, "paid_orders_7d")
        refund = _req_nonneg_int(row_idx, row, "refund_orders_7d")
        shipped = _req_nonneg_int(row_idx, row, "shipped_orders_7d")
        ret = _req_nonneg_int(row_idx, row, "return_orders_7d")
        qual = _req_nonneg_int(row_idx, row, "quality_return_orders_7d", default=0)
        win_days = _req_nonneg_int(row_idx, row, "stat_window_days", default=7)
        if None in (paid, refund, shipped, ret, qual, win_days):
            continue

        assert paid is not None and refund is not None and shipped is not None
        assert ret is not None and qual is not None and win_days is not None
        win_clamped = min(max(win_days, 1), 30)
        sku_raw = str(_cell(row, "sku_code") or "").strip().upper() or None
        parsed_items.append(
            ReturnRateMetricInput(
                spu_code=spu_code,
                sku_code=sku_raw,
                channel_code=cast(InventoryChannelCode, ch),
                stat_window_days=win_clamped,
                paid_orders_7d=paid,
                refund_orders_7d=refund,
                shipped_orders_7d=shipped,
                return_orders_7d=ret,
                quality_return_orders_7d=qual,
                top_return_reasons=_parse_return_reasons_cell(_cell(row, "top_return_reasons")),
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"退货监控导入存在 {len(errors)} 处校验错误，已回滚本次导入",
            data={"errors": [e.model_dump() for e in errors]},
        )
    if not parsed_items:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效退货数据行")

    return await run_return_batch_trace_monitor(
        session,
        user_ctx,
        ShopHealthMonitorRequest(monitor_type="RETURN_BATCH_TRACE", return_items=parsed_items),
        client_ip=client_ip,
        now=now,
        llm_callable=llm_callable,
    )


async def patrol_traffic_and_returns_from_snapshots(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """JOB-008 scheduled patrol: scan `ops_channel_inventory_snap` for CHK-009 & CHK-010 anomalies.

    Dynamically reads `CHK-009` and `CHK-010` thresholds from `cfg_check_rule_dict`, locates 48h
    traffic clues & 15-day non-cost PO batches, and emits deduped alert tickets with zero cost fields.
    """
    current = _to_shanghai(now)
    chk009_rule = await RuleLoader.get_rule(session, "CHK-009")
    chk010_rule = await RuleLoader.get_rule(session, "CHK-010")
    chk009 = parse_chk009_params(chk009_rule.threshold_params if chk009_rule else None)
    chk010 = parse_chk010_params(chk010_rule.threshold_params if chk010_rule else None)

    rows = (
        await session.execute(
            select(OpsChannelInventorySnap, ProdSkuMaster, ProdSpuMaster)
            .join(ProdSkuMaster, OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
            .join(ProdSpuMaster, ProdSkuMaster.spu_id == ProdSpuMaster.id)
            .where(
                OpsChannelInventorySnap.is_deleted.is_(False),
                ProdSkuMaster.is_deleted.is_(False),
                ProdSpuMaster.is_deleted.is_(False),
                or_(
                    OpsChannelInventorySnap.uv_7d_change_pct.is_not(None),
                    OpsChannelInventorySnap.cvr_7d_change_pct.is_not(None),
                    OpsChannelInventorySnap.refund_rate_7d.is_not(None),
                    OpsChannelInventorySnap.return_rate_7d.is_not(None),
                ),
            )
            .order_by(OpsChannelInventorySnap.last_calc_at.desc(), OpsChannelInventorySnap.id.desc())
        )
    ).all()

    # Aggregate worst-case snapshot metrics per SPU so each SPU triggers at most one deduped ticket
    by_spu: dict[str, tuple[ProdSpuMaster, list[ProdSkuMaster], list[OpsChannelInventorySnap]]] = {}
    for snap, sku, spu in rows:
        bucket = by_spu.setdefault(spu.spu_code, (spu, [], []))
        bucket[1].append(sku)
        bucket[2].append(snap)

    chk009_tickets: list[str] = []
    chk010_tickets: list[str] = []

    for spu_code, (spu, spu_skus, snaps) in by_spu.items():
        assignee_id = int(snaps[0].updated_by or snaps[0].created_by or spu.updated_by or 0)

        # 1. Traffic / CVR drop patrol -> CHK-009
        uv_vals = [s.uv_7d_change_pct for s in snaps if s.uv_7d_change_pct is not None]
        cvr_vals = [s.cvr_7d_change_pct for s in snaps if s.cvr_7d_change_pct is not None]
        worst_uv = min(uv_vals) if uv_vals else None
        worst_cvr = min(cvr_vals) if cvr_vals else None
        uv_hit = worst_uv is not None and abs(worst_uv) >= chk009.uv_fluct_pct and worst_uv < Decimal("0")
        cvr_hit = worst_cvr is not None and worst_cvr <= -chk009.cvr_drop_pct

        if uv_hit or cvr_hit:
            clues = await _collect_48h_traffic_clues(
                session,
                spu=spu,
                skus=spu_skus,
                channel_code="DOUYIN",
                ad_spend_change_pct=None,
                now=current,
            )
            reasons: list[str] = []
            if uv_hit and worst_uv is not None:
                reasons.append(f"近7日UV环比下滑 {worst_uv}% (阈值 -{chk009.uv_fluct_pct}%)")
            if cvr_hit and worst_cvr is not None:
                reasons.append(f"近7日CVR环比下滑 {worst_cvr}% (阈值 -{chk009.cvr_drop_pct}%)")
            tkt09 = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-009",
                target_entity_type="SPU_TRAFFIC_HEALTH",
                target_entity_key=f"{spu_code}:DAILY_PATROL",
                error_summary=(
                    f"JOB-008每日流量巡检：{spu_code}({spu.spu_name}) {'；'.join(reasons)}，"
                    f"已关联 {len(clues)} 条48小时系统变更线索"
                ),
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "spu_code": spu_code,
                    "uv_7d_change_pct": str(worst_uv) if worst_uv is not None else None,
                    "cvr_7d_change_pct": str(worst_cvr) if worst_cvr is not None else None,
                    "clue_count": len(clues),
                    "clues": [c.model_dump() for c in clues[:5]],
                },
                actor_user_id=0,
                now=current,
            )
            chk009_tickets.append(tkt09.ticket_no)

        # 2. 7-day high refund/return rate patrol -> CHK-010 (non-cost 15d PO batch trace)
        ref_vals = [s.refund_rate_7d for s in snaps if s.refund_rate_7d is not None]
        ret_vals = [s.return_rate_7d for s in snaps if s.return_rate_7d is not None]
        max_ref = max(ref_vals) if ref_vals else None
        max_ret = max(ret_vals) if ret_vals else None
        ref_hit = max_ref is not None and max_ref >= chk010.max_refund_rate_pct
        ret_hit = max_ret is not None and max_ret >= chk010.max_return_rate_pct

        if ref_hit or ret_hit:
            batches = await _locate_15d_po_batches(session, spu_code=spu_code, now=current)
            reasons10: list[str] = []
            if ret_hit and max_ret is not None:
                reasons10.append(f"近7日退货率 {max_ret}% >= 阈值 {chk010.max_return_rate_pct}%")
            if ref_hit and max_ref is not None:
                reasons10.append(f"近7日退款率 {max_ref}% >= 阈值 {chk010.max_refund_rate_pct}%")
            tkt10 = await AlertEngine.trigger_alert(
                session,
                rule_code="CHK-010",
                target_entity_type="SPU_RETURN_HEALTH",
                target_entity_key=f"{spu_code}:DAILY_PATROL",
                error_summary=(
                    f"JOB-008每日退货率巡检：{spu_code}({spu.spu_name}) {'；'.join(reasons10)}，"
                    f"已定位近15天 {len(batches)} 个采购入库批次供联合复盘"
                ),
                assignee_user_id=assignee_id,
                ai_evidence_snapshot={
                    "spu_code": spu_code,
                    "refund_rate_7d": str(max_ref) if max_ref is not None else None,
                    "return_rate_7d": str(max_ret) if max_ret is not None else None,
                    "related_po_batches": [b.model_dump() for b in batches[:5]],
                },
                actor_user_id=0,
                now=current,
            )
            chk010_tickets.append(tkt10.ticket_no)

    if chk009_tickets or chk010_tickets:
        await write_audit_log(
            session,
            module_code="M04_SHOP_HEALTH",
            action_code="JOB_008_SHOP_HEALTH_PATROL",
            entity_type="ops_channel_inventory_snap",
            entity_id=f"DAILY-{current.date().isoformat()}",
            before_snapshot={},
            after_snapshot={
                "scanned_spu_cnt": len(by_spu),
                "chk009_tickets": chk009_tickets,
                "chk010_tickets": chk010_tickets,
            },
            operator_id=0,
            operator_name_role="JOB-008(SYSTEM)",
            flush=True,
        )
        await session.commit()

    return {
        "scanned_spu_cnt": len(by_spu),
        "chk009_tickets": chk009_tickets,
        "chk010_tickets": chk010_tickets,
    }
