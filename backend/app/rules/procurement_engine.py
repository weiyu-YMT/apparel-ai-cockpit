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
