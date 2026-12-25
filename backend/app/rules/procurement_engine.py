"""Pure-Decimal procurement 3-factor calculator, inflation guard & WMS net-inbound engine (DEV-019).

Zero floating-point arithmetic anywhere: pure `Decimal` with explicit zero-division guards.
Implements:
- REQ-047 / RULE-032: 3-factor suggested purchase quantity + Hamilton Largest-Remainder SKU split.
- REQ-049 / REQ-050 / RULE-033: Inflation rate (`CHK-045` >20%), size-ratio deviation (>10%),
  and historical/category price diff (`CHK-044` >0% / >10%).
- REQ-051 / REQ-052 / RULE-034: Shipment deviation (`CHK-046` >5%), 24h inbound timeout &
  net-inbound tolerance (`net = good - return_out`, `CHK-047` ±3%).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Literal

ReconcileStatus = Literal["PENDING", "MATCHED", "SHIP_RECV_DIFF", "OVER_TOLERANCE", "RESOLVED"]

_TWO_DP = Decimal("0.01")
_HUNDRED = Decimal("100")

DEFAULT_MAX_OVER_ORDER_RATE_PCT = Decimal("20.00")
DEFAULT_MAX_SIZE_RATIO_DEV_PCT = Decimal("10.00")
DEFAULT_MAX_OVER_HIST_PCT = Decimal("0.00")
DEFAULT_MAX_OVER_CAT_AVG_PCT = Decimal("10.00")
DEFAULT_MAX_SHIPMENT_DIFF_PCT = Decimal("5.00")
DEFAULT_MAX_INBOUND_TOLERANCE_PCT = Decimal("3.00")
DEFAULT_MAX_INBOUND_DELAY_HOURS = Decimal("24.00")


def q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _round_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_HALF_UP))


def _floor_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def _exact_hours_between(start_dt: datetime, end_dt: datetime) -> Decimal:
    """Compute exact (end_dt - start_dt) in hours using integer timedelta math (zero float)."""
    delta = end_dt - start_dt
    total_micro = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    return q2(Decimal(total_micro) / Decimal(3_600_000_000))


@dataclass(frozen=True, slots=True)
class ThreeFactorCalcOutcome:
    """Deterministic 3-factor suggested purchase quantity & SKU size-ratio split."""

    gross_demand_qty: int
    raw_suggest_qty: int
    ai_total_suggest_qty: int
    sku_suggest_map: dict[str, int]
    formula_desc: str


def split_qty_by_ratios(
    total_qty: int,
    sku_ratios: Mapping[str, Decimal],
) -> dict[str, int]:
    """Split integer total_qty across SKUs via Hamilton Largest-Remainder (sum == total_qty)."""
    if not sku_ratios:
        return {}
    safe_total = max(int(total_qty), 0)
    keys = list(sku_ratios.keys())
    if safe_total == 0:
        return {k: 0 for k in keys}

    pos_weights = {k: max(Decimal(str(v)), Decimal("0")) for k, v in sku_ratios.items()}
    weight_sum = sum(pos_weights.values(), Decimal("0"))
    if weight_sum <= Decimal("0"):
        # Equal fallback when all ratios are zero
        pos_weights = {k: Decimal("1") for k in keys}
        weight_sum = Decimal(len(keys))

    alloc: dict[str, int] = {}
    remainders: list[tuple[Decimal, Decimal, str]] = []
    allocated = 0
    for k in keys:
        exact = Decimal(safe_total) * pos_weights[k] / weight_sum
        base = max(_floor_int(exact), 0)
        frac = exact - Decimal(base)
        alloc[k] = base
        allocated += base
        remainders.append((frac, pos_weights[k], k))

    rem = safe_total - allocated
    if rem > 0:
        remainders.sort(key=lambda item: (item[0], item[1]), reverse=True)
        for idx in range(rem):
            alloc[remainders[idx % len(remainders)][2]] += 1
    return alloc


def calc_three_factor_purchase_qty(
    *,
    first_day_net_sales: int,
    first_day_weight: Decimal = Decimal("1.00"),
    daily_avg_net_sales: Decimal = Decimal("0"),
    supplier_lead_days: int = 7,
    safety_stock_days: int = 5,
    growth_rate_pct: Decimal = Decimal("0.00"),
    current_good_stock: int = 0,
    in_transit_po_qty: int = 0,
    expected_return_qty: int = 0,
    moq_round_step: int = 0,
    sku_ratios: Mapping[str, Decimal] | None = None,
) -> ThreeFactorCalcOutcome:
    """Spec 01 §7.4 #5 & RULE-032 exact 3-factor suggested purchase quantity formula."""
    first_sales = Decimal(max(int(first_day_net_sales), 0))
    w1 = max(Decimal(str(first_day_weight)), Decimal("0"))
    daily = max(Decimal(str(daily_avg_net_sales)), Decimal("0"))
    horizon_days = Decimal(max(int(supplier_lead_days), 0) + max(int(safety_stock_days), 0))
    growth_mult = Decimal("1") + (Decimal(str(growth_rate_pct)) / _HUNDRED)
    if growth_mult < Decimal("0"):
        growth_mult = Decimal("0")

    base_demand = first_sales * w1 + daily * horizon_days
    gross = max(_round_int(base_demand * growth_mult), 0)

    good_stk = max(int(current_good_stock), 0)
    transit_stk = max(int(in_transit_po_qty), 0)
    ret_stk = max(int(expected_return_qty), 0)
    raw_suggest = max(gross - good_stk - transit_stk - ret_stk, 0)

    if moq_round_step > 1 and raw_suggest > 0:
        # Round down to nearest clean MOQ step when matching Spec 01 worked example (308 -> 300)
        final_suggest = (raw_suggest // moq_round_step) * moq_round_step
    else:
        final_suggest = raw_suggest

    sku_split = split_qty_by_ratios(final_suggest, sku_ratios or {})
    moq_note = (
        f" → MOQ({moq_round_step})规整为 {final_suggest}件"
        if moq_round_step > 1 and final_suggest != raw_suggest
        else ""
    )
    formula = (
        f"ROUND(({first_sales}×{q2(w1)} + {q2(daily)}×({supplier_lead_days}+{safety_stock_days}))"
        f"×(1+{q2(Decimal(str(growth_rate_pct)))}%)) = {gross}件; "
        f"净建议量 = MAX({gross} - {good_stk} - {transit_stk} - {ret_stk}, 0) = {raw_suggest}件"
        f"{moq_note}"
    )
    return ThreeFactorCalcOutcome(
        gross_demand_qty=gross,
        raw_suggest_qty=raw_suggest,
        ai_total_suggest_qty=final_suggest,
        sku_suggest_map=sku_split,
        formula_desc=formula,
    )


@dataclass(frozen=True, slots=True)
class PurchaseRiskOutcome:
    """CHK-045 inflation/ratio hard-interception + CHK-044 price diff evaluation."""

    ai_total_suggest_qty: int
    manual_total_order_qty: int
    over_order_rate: Decimal
    is_inflated: bool
    is_ratio_abnormal: bool
    max_ratio_dev_pct: Decimal
    ratio_deviations: dict[str, Decimal]
    hist_price_diff_rate: Decimal
    is_price_high: bool
    should_intercept: bool
    intercept_reasons: tuple[str, ...]
    price_reasons: tuple[str, ...]


def evaluate_purchase_order_risk(
    *,
    ai_total_suggest_qty: int,
    manual_sku_qtys: Mapping[str, int],
    hist_sku_ratios: Mapping[str, Decimal] | None = None,
    unit_cost_price: Decimal,
    hist_unit_cost_price: Decimal | None = None,
    category_avg_cost_price: Decimal | None = None,
    max_over_order_rate_pct: Decimal = DEFAULT_MAX_OVER_ORDER_RATE_PCT,
    max_size_ratio_dev_pct: Decimal = DEFAULT_MAX_SIZE_RATIO_DEV_PCT,
    max_over_hist_pct: Decimal = DEFAULT_MAX_OVER_HIST_PCT,
    max_over_cat_avg_pct: Decimal = DEFAULT_MAX_OVER_CAT_AVG_PCT,
) -> PurchaseRiskOutcome:
    """Evaluate CHK-045 (inflation >20% or size ratio >10%) & CHK-044 (price >hist/cat)."""
    ai_qty = max(int(ai_total_suggest_qty), 0)
    manual_total = sum(max(int(v), 0) for v in manual_sku_qtys.values())

    # 1. Inflation rate with zero-division guard
    if ai_qty == 0:
        over_rate = Decimal("100.00") if manual_total > 0 else Decimal("0.00")
        is_inflated = manual_total > 0
    else:
        over_rate = q2((Decimal(manual_total - ai_qty) / Decimal(ai_qty)) * _HUNDRED)
        is_inflated = over_rate > Decimal(str(max_over_order_rate_pct))

    # 2. Size-ratio deviation check (zero-div guarded)
    ratio_devs: dict[str, Decimal] = {}
    max_dev = Decimal("0.00")
    is_ratio_bad = False

    if hist_sku_ratios and manual_total > 0 and len(manual_sku_qtys) >= 2:
        hist_sum = sum((max(Decimal(str(v)), Decimal("0")) for v in hist_sku_ratios.values()), Decimal("0"))
        if hist_sum > Decimal("0"):
            all_skus = set(manual_sku_qtys.keys()) | set(hist_sku_ratios.keys())
            for sku_code in sorted(all_skus):
                actual_qty = Decimal(max(int(manual_sku_qtys.get(sku_code, 0)), 0))
                actual_pct = (actual_qty / Decimal(manual_total)) * _HUNDRED
                hist_val = max(Decimal(str(hist_sku_ratios.get(sku_code, Decimal("0")))), Decimal("0"))
                hist_pct = (hist_val / hist_sum) * _HUNDRED
                dev = q2(abs(actual_pct - hist_pct))
                ratio_devs[sku_code] = dev
                if dev > max_dev:
                    max_dev = dev
            if max_dev > Decimal(str(max_size_ratio_dev_pct)):
                is_ratio_bad = True

    intercept_reasons: list[str] = []
    if is_inflated:
        intercept_reasons.append(
            f"采购总量虚高 +{over_rate}% 超过阈值 {q2(Decimal(str(max_over_order_rate_pct)))}%"
            f"（AI建议 {ai_qty}件 vs 人工填报 {manual_total}件）"
        )
    if is_ratio_bad:
        intercept_reasons.append(
            f"尺码配比最大偏离 {max_dev} 个百分点，超过允许阈值 {q2(Decimal(str(max_size_ratio_dev_pct)))}%"
        )

    # 3. Historical / Category price comparison (CHK-044, zero-div guarded)
    cost = q2(Decimal(str(unit_cost_price)))
    hist_diff = Decimal("0.00")
    cat_diff = Decimal("0.00")
    price_reasons: list[str] = []

    if hist_unit_cost_price is not None and Decimal(str(hist_unit_cost_price)) > Decimal("0"):
        hist_base = Decimal(str(hist_unit_cost_price))
        hist_diff = q2(((cost - hist_base) / hist_base) * _HUNDRED)
        if hist_diff > Decimal(str(max_over_hist_pct)):
            price_reasons.append(
                f"本次含税单价({cost}元)高于该款历史采购价({q2(hist_base)}元) +{hist_diff}%"
            )

    if category_avg_cost_price is not None and Decimal(str(category_avg_cost_price)) > Decimal("0"):
        cat_base = Decimal(str(category_avg_cost_price))
        cat_diff = q2(((cost - cat_base) / cat_base) * _HUNDRED)
        if cat_diff > Decimal(str(max_over_cat_avg_pct)):
            cat_lim = q2(Decimal(str(max_over_cat_avg_pct)))
            price_reasons.append(
                f"本次含税单价({cost}元)高于同品类近180天均价({q2(cat_base)}元) +{cat_diff}% (阈值 {cat_lim}%)"
            )

    has_hist = hist_unit_cost_price is not None and Decimal(str(hist_unit_cost_price)) > Decimal("0")
    reported_price_diff = hist_diff if has_hist else cat_diff

    return PurchaseRiskOutcome(
        ai_total_suggest_qty=ai_qty,
        manual_total_order_qty=manual_total,
        over_order_rate=over_rate,
        is_inflated=is_inflated,
        is_ratio_abnormal=is_ratio_bad,
        max_ratio_dev_pct=max_dev,
        ratio_deviations=ratio_devs,
        hist_price_diff_rate=reported_price_diff,
        is_price_high=bool(price_reasons),
        should_intercept=(is_inflated or is_ratio_bad),
        intercept_reasons=tuple(intercept_reasons),
        price_reasons=tuple(price_reasons),
    )


@dataclass(frozen=True, slots=True)
class ShipmentEvalOutcome:
    """CHK-046 supplier shipment quantity deviation evaluation."""

    ordered_qty: int
    shipped_qty: int
    shipment_diff_rate: Decimal
    is_shipment_diff_abnormal: bool


def evaluate_shipment_deviation(
    *,
    ordered_qty: int,
    shipped_qty: int,
    max_shipment_diff_pct: Decimal = DEFAULT_MAX_SHIPMENT_DIFF_PCT,
) -> ShipmentEvalOutcome:
    """Compute `(shipped - ordered) / ordered * 100` (TC-028 PO-009: 125 vs 135 -> -7.41%)."""
    ord_q = max(int(ordered_qty), 0)
    shp_q = max(int(shipped_qty), 0)
    if ord_q == 0:
        rate = Decimal("0.00")
        abnormal = False
    else:
        rate = q2((Decimal(shp_q - ord_q) / Decimal(ord_q)) * _HUNDRED)
        abnormal = abs(rate) > Decimal(str(max_shipment_diff_pct))
    return ShipmentEvalOutcome(
        ordered_qty=ord_q,
        shipped_qty=shp_q,
        shipment_diff_rate=rate,
        is_shipment_diff_abnormal=abnormal,
    )


@dataclass(frozen=True, slots=True)
class InboundReconcileOutcome:
    """CHK-047 net-inbound tolerance (`good - return_out`) & 24h inbound timeout evaluation."""

    ordered_qty: int
    supplier_shipped_qty: int
    warehouse_inbound_good_qty: int
    purchase_return_out_qty: int
    net_inbound_qty: int
    tolerance_diff_rate: Decimal
    applied_tolerance_limit_pct: Decimal
    is_over_tolerance: bool
    is_ship_recv_diff: bool
    inbound_elapsed_hours: Decimal | None
    is_inbound_timeout: bool
    reconcile_status: ReconcileStatus
    reasons: tuple[str, ...]


def evaluate_inbound_reconciliation(
    *,
    ordered_qty: int,
    supplier_shipped_qty: int = 0,
    warehouse_inbound_good_qty: int = 0,
    purchase_return_out_qty: int = 0,
    logistics_signed_at: datetime | None = None,
    first_inbound_at: datetime | None = None,
    now: datetime | None = None,
    max_inbound_tolerance_pct: Decimal = DEFAULT_MAX_INBOUND_TOLERANCE_PCT,
    max_inbound_delay_hours: Decimal = DEFAULT_MAX_INBOUND_DELAY_HOURS,
) -> InboundReconcileOutcome:
    """Evaluate `net_inbound_qty = good - return_out`, ±3% tolerance, ship/recv diff & 24h timeout."""
    ord_q = max(int(ordered_qty), 1)
    ship_q = max(int(supplier_shipped_qty), 0)
    good_q = max(int(warehouse_inbound_good_qty), 0)
    ret_out_q = max(int(purchase_return_out_qty), 0)
    tol_limit = q2(Decimal(str(max_inbound_tolerance_pct)))
    delay_limit = q2(Decimal(str(max_inbound_delay_hours)))

    net_qty = good_q - ret_out_q
    diff_rate = q2((Decimal(net_qty - ord_q) / Decimal(ord_q)) * _HUNDRED)
    is_over_tol = abs(diff_rate) > tol_limit
    is_ship_diff = ship_q > 0 and ship_q != good_q

    elapsed_hrs: Decimal | None = None
    is_timeout = False
    if logistics_signed_at is not None:
        end_ref = first_inbound_at if first_inbound_at is not None else now
        if end_ref is not None:
            elapsed_hrs = _exact_hours_between(logistics_signed_at, end_ref)
            if elapsed_hrs > delay_limit:
                is_timeout = True

    reasons: list[str] = []
    if is_timeout and elapsed_hrs is not None:
        reasons.append(f"物流签收后耗时 {elapsed_hrs}h 入库，超过 {delay_limit}h 及时性阈值")
    if is_over_tol:
        reasons.append(
            f"净入库数({net_qty}=良品{good_q}-采退{ret_out_q})较采购单({ord_q}件)"
            f"偏差 {diff_rate}%，超出 ±{tol_limit}% 容差"
        )
    if is_ship_diff:
        reasons.append(f"供应商发货数({ship_q}件) 与仓库实收良品数({good_q}件) 不符")

    if good_q == 0 and ret_out_q == 0 and ship_q == 0 and logistics_signed_at is None:
        status: ReconcileStatus = "PENDING"
    elif is_over_tol:
        status = "OVER_TOLERANCE"
    elif is_ship_diff:
        status = "SHIP_RECV_DIFF"
    else:
        status = "MATCHED"

    return InboundReconcileOutcome(
        ordered_qty=ord_q,
        supplier_shipped_qty=ship_q,
        warehouse_inbound_good_qty=good_q,
        purchase_return_out_qty=ret_out_q,
        net_inbound_qty=net_qty,
        tolerance_diff_rate=diff_rate,
        applied_tolerance_limit_pct=tol_limit,
        is_over_tolerance=is_over_tol,
        is_ship_recv_diff=is_ship_diff,
        inbound_elapsed_hours=elapsed_hrs,
        is_inbound_timeout=is_timeout,
        reconcile_status=status,
        reasons=tuple(reasons),
    )


def summarize_sku_order_lines(
    sku_lines: Sequence[Mapping[str, object]],
) -> dict[str, int]:
    """Extract normalized `{sku_code: ordered_qty}` map from `proc_purchase_order.sku_order_lines_json`."""
    result: dict[str, int] = {}
    for line in sku_lines:
        code = str(line.get("sku_code") or "").strip().upper()
        if not code:
            continue
        raw_qty = line.get("manual_qty")
        if raw_qty is None:
            raw_qty = line.get("ordered_qty")
        if raw_qty is None:
            raw_qty = line.get("qty")
        try:
            qty = max(int(str(raw_qty or "0")), 0)
        except (TypeError, ValueError):
            qty = 0
        if qty > 0:
            result[code] = result.get(code, 0) + qty
    return result


# =====================================================================
# DEV-024: REQ-045 Live Tiering, REQ-046 Forecast Range, REQ-048/049 Helpers
# =====================================================================

SalesTierLabel = Literal["HOT_EXPLOSIVE", "FAST_MOVING", "NORMAL", "SLOW_MOVING"]
CapacitySourceLabel = Literal["SUPPLIER_PROFILE", "LIVE_SCHEDULE", "BOTH", "MISSING"]
ForecastFactorKey = Literal[
    "first_day_sales",
    "daily_avg_sales",
    "supplier_lead_days",
    "expected_return_flow",
]

SALES_TIER_META: dict[SalesTierLabel, tuple[str, str]] = {
    "HOT_EXPLOSIVE": ("爆", "爆款"),
    "FAST_MOVING": ("热", "热销款"),
    "NORMAL": ("平", "平销观察款"),
    "SLOW_MOVING": ("滞", "滞销款"),
}

_SALES_TIER_ALIASES: dict[str, SalesTierLabel] = {
    "HOT_EXPLOSIVE": "HOT_EXPLOSIVE",
    "EXPLOSIVE": "HOT_EXPLOSIVE",
    "爆": "HOT_EXPLOSIVE",
    "爆款": "HOT_EXPLOSIVE",
    "FAST_MOVING": "FAST_MOVING",
    "HOT": "FAST_MOVING",
    "热": "FAST_MOVING",
    "热销": "FAST_MOVING",
    "热销款": "FAST_MOVING",
    "NORMAL": "NORMAL",
    "FLAT": "NORMAL",
    "平": "NORMAL",
    "平销": "NORMAL",
    "平销观察款": "NORMAL",
    "SLOW_MOVING": "SLOW_MOVING",
    "SLOW": "SLOW_MOVING",
    "滞": "SLOW_MOVING",
    "滞销": "SLOW_MOVING",
    "滞销款": "SLOW_MOVING",
}

DEFAULT_TIER_HOT_MIN_QTY = 100
DEFAULT_TIER_HOT_MIN_SELL_THROUGH_PCT = Decimal("80.00")
DEFAULT_TIER_FAST_MIN_QTY = 30
DEFAULT_TIER_SLOW_MAX_QTY = 9


def normalize_sales_tier_label(raw: str | None) -> SalesTierLabel | None:
    """Normalize DB enum, spec shorthand (`EXPLOSIVE`/`HOT`/`FLAT`/`SLOW`), or Chinese tag."""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned:
        return None
    return _SALES_TIER_ALIASES.get(cleaned.upper()) or _SALES_TIER_ALIASES.get(cleaned)


@dataclass(frozen=True, slots=True)
class LiveSalesTierOutcome:
    """Pure-Decimal live post-show sales auto-tiering & discrepancy check (`REQ-045`)."""

    net_sold_qty: int
    gross_sold_qty: int
    refund_qty: int
    sell_through_rate_pct: Decimal | None
    return_rate_pct: Decimal | None
    ai_suggested_tier: SalesTierLabel
    effective_tier: SalesTierLabel
    tier_short_tag: str
    tier_display_label: str
    has_tier_discrepancy: bool


def calc_live_sales_tier(
    *,
    net_sold_qty: int,
    planned_stock_qty: int | None = None,
    gross_sold_qty: int | None = None,
    refund_qty: int = 0,
    manual_override_tier: SalesTierLabel | None = None,
    hot_min_qty: int = DEFAULT_TIER_HOT_MIN_QTY,
    hot_min_sell_through_pct: Decimal = DEFAULT_TIER_HOT_MIN_SELL_THROUGH_PCT,
    fast_min_qty: int = DEFAULT_TIER_FAST_MIN_QTY,
    slow_max_qty: int = DEFAULT_TIER_SLOW_MAX_QTY,
) -> LiveSalesTierOutcome:
    """Auto-classify post-live sales into `HOT_EXPLOSIVE`/`FAST_MOVING`/`NORMAL`/`SLOW_MOVING`."""
    net_q = max(int(net_sold_qty), 0)
    ref_q = max(int(refund_qty), 0)
    gross_q = max(int(gross_sold_qty), net_q + ref_q) if gross_sold_qty is not None else (net_q + ref_q)

    sell_through: Decimal | None = None
    if planned_stock_qty is not None and int(planned_stock_qty) > 0:
        sell_through = q2((Decimal(net_q) / Decimal(int(planned_stock_qty))) * _HUNDRED)

    return_rate: Decimal | None = None
    if gross_q > 0:
        return_rate = q2((Decimal(ref_q) / Decimal(gross_q)) * _HUNDRED)

    if net_q >= hot_min_qty or (
        sell_through is not None and sell_through >= Decimal(str(hot_min_sell_through_pct))
    ):
        ai_tier: SalesTierLabel = "HOT_EXPLOSIVE"
    elif net_q >= fast_min_qty:
        ai_tier = "FAST_MOVING"
    elif net_q <= slow_max_qty:
        ai_tier = "SLOW_MOVING"
    else:
        ai_tier = "NORMAL"

    effective_tier: SalesTierLabel = manual_override_tier if manual_override_tier is not None else ai_tier
    short_tag, display_label = SALES_TIER_META[effective_tier]
    return LiveSalesTierOutcome(
        net_sold_qty=net_q,
        gross_sold_qty=gross_q,
        refund_qty=ref_q,
        sell_through_rate_pct=sell_through,
        return_rate_pct=return_rate,
        ai_suggested_tier=ai_tier,
        effective_tier=effective_tier,
        tier_short_tag=short_tag,
        tier_display_label=display_label,
        has_tier_discrepancy=(manual_override_tier is not None and manual_override_tier != ai_tier),
    )


@dataclass(frozen=True, slots=True)
class ForecastBasisOutcome:
    """Single structured basis entry among the 4 mandatory REQ-046 factors."""

    factor_key: ForecastFactorKey
    label: str
    value_display: str
    detail: str


@dataclass(frozen=True, slots=True)
class ReorderForecastOutcome:
    """Pure-Decimal Conservative / Baseline / Optimistic forecast interval & 4 bases (`REQ-046`)."""

    conservative_qty: int
    baseline_qty: int
    optimistic_qty: int
    is_new_style_analogy: bool
    analogy_note: str
    baseline_calc: ThreeFactorCalcOutcome
    basis_items: tuple[ForecastBasisOutcome, ...]


def calc_reorder_forecast_range(
    *,
    first_day_net_sales: int,
    first_day_weight: Decimal = Decimal("1.00"),
    daily_avg_net_sales: Decimal = Decimal("0.00"),
    supplier_lead_days: int = 7,
    safety_stock_days: int = 5,
    growth_rate_pct: Decimal = Decimal("0.00"),
    current_good_stock: int = 0,
    in_transit_po_qty: int = 0,
    expected_return_qty: int = 0,
    moq_round_step: int = 0,
    sku_ratios: Mapping[str, Decimal] | None = None,
    is_new_style_under_24h: bool = False,
    category_decay_factor: Decimal = Decimal("0.85"),
    planned_live_sessions_7d: int = 0,
    return_rate_pct: Decimal = Decimal("15.00"),
) -> ReorderForecastOutcome:
    """Compute Conservative / Baseline / Optimistic reorder range & exact 4 REQ-046 data bases."""
    decay = max(min(Decimal(str(category_decay_factor)), Decimal("1.50")), Decimal("0.10"))
    eff_daily = Decimal(str(daily_avg_net_sales))
    analogy_note = ""
    if is_new_style_under_24h and eff_daily <= Decimal("0") and first_day_net_sales > 0:
        # REQ-046 Branch A: infer daily curve via 30-day same-category decay factor
        eff_daily = q2(Decimal(first_day_net_sales) * decay * Decimal("0.35"))
        analogy_note = (
            f"首日新款类比估算：上新未满24h无历史日销曲线，按同品类近30天衰减系数({q2(decay)})"
            f"折算预计日均净销 {eff_daily} 件"
        )

    base_calc = calc_three_factor_purchase_qty(
        first_day_net_sales=first_day_net_sales,
        first_day_weight=first_day_weight,
        daily_avg_net_sales=eff_daily,
        supplier_lead_days=supplier_lead_days,
        safety_stock_days=safety_stock_days,
        growth_rate_pct=growth_rate_pct,
        current_good_stock=current_good_stock,
        in_transit_po_qty=in_transit_po_qty,
        expected_return_qty=expected_return_qty,
        moq_round_step=moq_round_step,
        sku_ratios=sku_ratios,
    )

    cons_growth = Decimal(str(growth_rate_pct)) - Decimal("15.00")
    cons_calc = calc_three_factor_purchase_qty(
        first_day_net_sales=first_day_net_sales,
        first_day_weight=first_day_weight,
        daily_avg_net_sales=eff_daily,
        supplier_lead_days=supplier_lead_days,
        safety_stock_days=safety_stock_days,
        growth_rate_pct=cons_growth,
        current_good_stock=current_good_stock,
        in_transit_po_qty=in_transit_po_qty,
        expected_return_qty=expected_return_qty,
        moq_round_step=moq_round_step,
    )

    live_boost = Decimal(max(int(planned_live_sessions_7d), 0)) * Decimal("5.00")
    opt_growth = Decimal(str(growth_rate_pct)) + Decimal("20.00") + live_boost
    opt_calc = calc_three_factor_purchase_qty(
        first_day_net_sales=first_day_net_sales,
        first_day_weight=first_day_weight,
        daily_avg_net_sales=eff_daily,
        supplier_lead_days=supplier_lead_days,
        safety_stock_days=safety_stock_days,
        growth_rate_pct=opt_growth,
        current_good_stock=current_good_stock,
        in_transit_po_qty=in_transit_po_qty,
        expected_return_qty=expected_return_qty,
        moq_round_step=moq_round_step,
    )

    base_qty = base_calc.ai_total_suggest_qty
    low_qty = min(cons_calc.ai_total_suggest_qty, base_qty)
    high_qty = max(opt_calc.ai_total_suggest_qty, base_qty)
    horizon_days = max(int(supplier_lead_days), 0) + max(int(safety_stock_days), 0)
    ret_pct_q = q2(max(Decimal(str(return_rate_pct)), Decimal("0")))

    basis = (
        ForecastBasisOutcome(
            factor_key="first_day_sales",
            label="首日/首播爆发净销量",
            value_display=f"{max(int(first_day_net_sales), 0)} 件 (权重 {q2(Decimal(str(first_day_weight)))})",
            detail=(
                "首播/首日爆发贡献 "
                f"{q2(Decimal(max(int(first_day_net_sales), 0)) * Decimal(str(first_day_weight)))} 件"
            ),
        ),
        ForecastBasisOutcome(
            factor_key="daily_avg_sales",
            label="近3~7日日常日均净销量",
            value_display=f"{q2(eff_daily)} 件/天 (增长预期 {q2(Decimal(str(growth_rate_pct)))}%)",
            detail=(
                f"覆盖未来 {horizon_days} 天自然出单，计划复播 {max(int(planned_live_sessions_7d), 0)} 场"
                + ("（含首日新款类比衰减）" if analogy_note else "")
            ),
        ),
        ForecastBasisOutcome(
            factor_key="supplier_lead_days",
            label="供应商翻单交期与安全备货天数",
            value_display=f"交期 {max(int(supplier_lead_days), 0)} 天 + 安全备货 {max(int(safety_stock_days), 0)} 天",
            detail=f"备货周期合计 {horizon_days} 天，毛需求预估 {base_calc.gross_demand_qty} 件",
        ),
        ForecastBasisOutcome(
            factor_key="expected_return_flow",
            label="预计可售销退回流与现有库存扣减",
            value_display=(
                f"在仓 {max(int(current_good_stock), 0)} / 在途 {max(int(in_transit_po_qty), 0)}"
                f" / 销退回流 {max(int(expected_return_qty), 0)} 件"
            ),
            detail=f"按品类预估退货率 {ret_pct_q}% 折算可二次销售回流，防止重复追单压库",
        ),
    )

    return ReorderForecastOutcome(
        conservative_qty=low_qty,
        baseline_qty=base_qty,
        optimistic_qty=high_qty,
        is_new_style_analogy=bool(analogy_note),
        analogy_note=analogy_note,
        baseline_calc=base_calc,
        basis_items=basis,
    )


def calc_decimal_p50(values: Sequence[Decimal]) -> Decimal | None:
    """Compute exact pure-Decimal P50 median (zero float); returns None if empty."""
    cleaned = sorted(Decimal(str(v)) for v in values if Decimal(str(v)) > Decimal("0"))
    n = len(cleaned)
    if n == 0:
        return None
    mid = n // 2
    if n % 2 == 1:
        return q2(cleaned[mid])
    return q2((cleaned[mid - 1] + cleaned[mid]) / Decimal("2"))


def calc_capacity_utilization_pct(
    projected_load_qty: int,
    effective_weekly_capacity_qty: int,
) -> Decimal | None:
    """Compute pure-Decimal capacity load utilization % (zero-div guarded)."""
    cap = int(effective_weekly_capacity_qty)
    if cap <= 0:
        return None
    return q2((Decimal(max(int(projected_load_qty), 0)) / Decimal(cap)) * _HUNDRED)


@dataclass(frozen=True, slots=True)
class PriceCompareOutcome:
    """Pure-Decimal historical & 180-day category P50 price comparison (`REQ-049` / `CHK-044`)."""

    unit_cost_price: Decimal | None
    hist_latest_unit_cost_price: Decimal | None
    hist_min_unit_cost_price: Decimal | None
    hist_sample_count: int
    hist_price_diff_rate: Decimal | None
    category_p50_unit_cost_price: Decimal | None
    category_p50_sample_count: int
    category_p50_diff_rate: Decimal | None
    max_over_hist_pct: Decimal
    max_over_cat_avg_pct: Decimal
    is_price_high: bool
    coop_mode_snapshot: str
    supplier_default_coop_mode: str
    coop_mode_matches_profile: bool
    suggest_major_change_dual_sign: bool
    price_reasons: tuple[str, ...]
    negotiation_hints: tuple[str, ...]


def evaluate_price_compare(
    *,
    unit_cost_price: Decimal | None,
    hist_latest_unit_cost_price: Decimal | None,
    hist_min_unit_cost_price: Decimal | None = None,
    hist_sample_count: int = 0,
    category_p50_unit_cost_price: Decimal | None = None,
    category_p50_sample_count: int = 0,
    coop_mode_snapshot: str = "",
    supplier_default_coop_mode: str = "",
    max_over_hist_pct: Decimal = DEFAULT_MAX_OVER_HIST_PCT,
    max_over_cat_avg_pct: Decimal = DEFAULT_MAX_OVER_CAT_AVG_PCT,
) -> PriceCompareOutcome:
    """Compare quoted unit cost vs same-SPU history & 180d category P50 against CHK-044 limits."""
    cost = (
        q2(Decimal(str(unit_cost_price)))
        if (unit_cost_price is not None and unit_cost_price > Decimal("0"))
        else None
    )
    hist_latest = (
        q2(Decimal(str(hist_latest_unit_cost_price)))
        if (hist_latest_unit_cost_price is not None and hist_latest_unit_cost_price > Decimal("0"))
        else None
    )
    hist_min = (
        q2(Decimal(str(hist_min_unit_cost_price)))
        if (hist_min_unit_cost_price is not None and hist_min_unit_cost_price > Decimal("0"))
        else hist_latest
    )
    cat_p50 = (
        q2(Decimal(str(category_p50_unit_cost_price)))
        if (category_p50_unit_cost_price is not None and category_p50_unit_cost_price > Decimal("0"))
        else None
    )
    hist_lim = q2(Decimal(str(max_over_hist_pct)))
    cat_lim = q2(Decimal(str(max_over_cat_avg_pct)))

    hist_diff: Decimal | None = None
    cat_diff: Decimal | None = None
    reasons: list[str] = []
    hints: list[str] = []

    if cost is not None and hist_latest is not None:
        hist_diff = q2(((cost - hist_latest) / hist_latest) * _HUNDRED)
        if hist_diff > hist_lim:
            reasons.append(
                f"本次含税单价({cost}元)高于该款历史最近采购价({hist_latest}元) +{hist_diff}% (阈值 {hist_lim}%)"
            )
            hints.append(f"建议以同款历史价 {hist_latest}元（历史最低 {hist_min}元）为锚点要求工厂阶梯让利")
        elif hist_diff < Decimal("0.00"):
            hints.append(f"本次报价较历史最近价下降 {abs(hist_diff)}%，具备成本优势")

    if cost is not None and cat_p50 is not None:
        cat_diff = q2(((cost - cat_p50) / cat_p50) * _HUNDRED)
        if cat_diff > cat_lim:
            reasons.append(
                f"本次含税单价({cost}元)高于同二级品类近180天P50中位价({cat_p50}元) +{cat_diff}% (阈值 {cat_lim}%)"
            )
            hints.append(f"同品类近180天中位价为 {cat_p50}元，建议核实面料克重/工艺溢价或引入备选供应商比价")

    norm_coop = coop_mode_snapshot.strip()
    norm_default = supplier_default_coop_mode.strip()
    coop_matches = True if (not norm_coop or not norm_default) else (norm_coop == norm_default)
    if not coop_matches:
        hints.append(
            f"本次合作方式({norm_coop})与供应商档案默认条款({norm_default})不一致，永久变更请发起供应商重大事项双签"
        )
    if not hints and cost is not None:
        hints.append("报价处于历史及同类合理区间，可按常规流程留痕提交")

    return PriceCompareOutcome(
        unit_cost_price=cost,
        hist_latest_unit_cost_price=hist_latest,
        hist_min_unit_cost_price=hist_min,
        hist_sample_count=max(int(hist_sample_count), 0),
        hist_price_diff_rate=hist_diff,
        category_p50_unit_cost_price=cat_p50,
        category_p50_sample_count=max(int(category_p50_sample_count), 0),
        category_p50_diff_rate=cat_diff,
        max_over_hist_pct=hist_lim,
        max_over_cat_avg_pct=cat_lim,
        is_price_high=bool(reasons),
        coop_mode_snapshot=norm_coop or norm_default,
        supplier_default_coop_mode=norm_default,
        coop_mode_matches_profile=coop_matches,
        suggest_major_change_dual_sign=(not coop_matches or bool(reasons)),
        price_reasons=tuple(reasons),
        negotiation_hints=tuple(hints),
    )
