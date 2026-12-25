"""Pure-Decimal inventory calculation engine & 4-tier pending order aging classifier (DEV-018).

Zero floating-point arithmetic anywhere: uses `Decimal` with `ROUND_FLOOR` / `ROUND_HALF_UP`
and explicit zero-division guards. Implements:
- REQ-036 / RULE-026: 3 stock-stage sellable pool formulas + negative clamping to 0 + channel alloc.
- REQ-037 / RULE-027: Safety-stock low-stock evaluation (CHK-006).
- REQ-038 / RULE-028: 4-tier (24H/48H/3D/7D) pending order lead-time aging (CHK-007).
- Redline #4: `ELIGIBLE_IN_TRANSIT_PO_STATUSES` strictly excludes `RISK_INTERCEPTED` POs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

StockStageType = Literal["PURCHASE_UNARRIVED", "NEW_INBOUND", "OLD_RETURN_STOCK"]
AllocMode = Literal["SHARED_POOL", "QUOTA_SPLIT", "SHARED_POOL_QUOTA"]
SlaBucketCode = Literal["24H", "48H", "3D", "7D"]
OrderUrgeStatus = Literal["NORMAL", "NEAR_OVERDUE", "URGED_SHIPPED", "REPORTED_DELAY", "OVERDUE"]

FOUR_CHANNELS: tuple[str, ...] = ("DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU")
DEFAULT_OVERSELL_FACTOR = Decimal("3.00")
DEFAULT_SAFETY_THRESHOLD = 15

DEFAULT_CHANNEL_WEIGHTS: dict[str, Decimal] = {
    "DOUYIN": Decimal("0.50"),
    "TMALL": Decimal("0.30"),
    "WECHAT_VIDEO": Decimal("0.12"),
    "XIAOHONGSHU": Decimal("0.08"),
}

BUCKET_CODES: tuple[SlaBucketCode, ...] = ("24H", "48H", "3D", "7D")
BUCKET_TO_API_KEY: dict[SlaBucketCode, str] = {
    "24H": "H24",
    "48H": "H48",
    "3D": "D3",
    "7D": "D7",
}
DEFAULT_BUCKETS_HOURS: tuple[int, int, int, int] = (24, 48, 72, 168)
DEFAULT_WARN_LEAD_HOURS: tuple[int, int, int, int] = (4, 8, 18, 24)

# Redline #4: ONLY approved/ordered/partial-inbound POs may enter `po_unarrived_qty`.
# `RISK_INTERCEPTED`, `CALC_DRAFT`, `PENDING_REVIEW`, `CANCELLED` MUST NEVER be counted!
ELIGIBLE_IN_TRANSIT_PO_STATUSES: tuple[str, ...] = (
    "APPROVED",
    "ORDERED",
    "PARTIAL_INBOUND",
)

_TWO_DP = Decimal("0.01")


def _floor_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


def _ceil_int(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _safe_nonneg_int(val: int | None) -> int:
    if val is None:
        return 0
    return max(int(val), 0)


def parse_channel_weights(raw_weights: Mapping[str, object] | None) -> dict[str, Decimal]:
    """Parse positive channel weight map with zero-division guard falling back to Spec 01 defaults."""
    if not raw_weights:
        return dict(DEFAULT_CHANNEL_WEIGHTS)
    parsed: dict[str, Decimal] = {}
    for ch in FOUR_CHANNELS:
        raw = raw_weights.get(ch)
        if raw is None:
            parsed[ch] = Decimal("0")
            continue
        try:
            dec = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            dec = Decimal("0")
        parsed[ch] = dec if dec > Decimal("0") else Decimal("0")

    total = sum(parsed.values(), Decimal("0"))
    if total <= Decimal("0"):
        return dict(DEFAULT_CHANNEL_WEIGHTS)
    return parsed


@dataclass(frozen=True, slots=True)
class InventoryCalcOutcome:
    """Pure deterministic outcome of a single SKU's 3-formula sellable inventory calculation."""

    stage_type: StockStageType
    factor_k: Decimal
    alloc_mode: AllocMode
    po_unarrived_qty: int
    new_inbound_total_qty: int
    shipped_order_qty: int
    unshipped_valid_order_qty: int
    return_in_transit_qty: int
    return_in_warehouse_qty: int
    raw_sellable_pool_qty: int
    sellable_total_qty: int
    channel_sellable_json: dict[str, int]
    applied_formula_desc: str
    safety_stock_threshold: int
    is_negative_pool: bool
    is_low_stock: bool
    low_stock_channels: tuple[str, ...]


def calc_sku_inventory(
    *,
    stage_type: StockStageType,
    factor_k: Decimal = DEFAULT_OVERSELL_FACTOR,
    po_unarrived_qty: int | None = 0,
    new_inbound_total_qty: int | None = 0,
    shipped_order_qty: int | None = 0,
    unshipped_valid_order_qty: int | None = 0,
    return_in_transit_qty: int | None = 0,
    return_in_warehouse_qty: int | None = 0,
    safety_stock_threshold: int = DEFAULT_SAFETY_THRESHOLD,
    alloc_mode: AllocMode = "QUOTA_SPLIT",
    channel_weights: Mapping[str, object] | None = None,
    clearance_exempt: bool = False,
) -> InventoryCalcOutcome:
    """Compute SKU raw sellable pool, clamped 4-channel allocations, formula string & CHK-006 flag."""
    k = _q2(Decimal(str(factor_k)))
    if k <= Decimal("0"):
        k = DEFAULT_OVERSELL_FACTOR

    po_qty = _safe_nonneg_int(po_unarrived_qty)
    inbound_qty = _safe_nonneg_int(new_inbound_total_qty)
    shipped_qty = _safe_nonneg_int(shipped_order_qty)
    unshipped_qty = _safe_nonneg_int(unshipped_valid_order_qty)
    ret_transit = _safe_nonneg_int(return_in_transit_qty)
    ret_wh = _safe_nonneg_int(return_in_warehouse_qty)
    safety = max(int(safety_stock_threshold), 0)

    # 1. Exact 3-stage formulas (Spec 01 §7.4 & RULE-026)
    if stage_type == "PURCHASE_UNARRIVED":
        raw_pool = _floor_int(Decimal(po_qty) * k) - unshipped_qty
        formula_expr = f"采购已审在途({po_qty}) × {k} - 未发订单({unshipped_qty}) = {raw_pool}件"
    elif stage_type == "NEW_INBOUND":
        raw_pool = _floor_int(Decimal(inbound_qty) * k) - shipped_qty - unshipped_qty
        formula_expr = (
            f"新品入库({inbound_qty}) × {k} - 已发({shipped_qty}) - 未发订单({unshipped_qty}) = {raw_pool}件"
        )
    else:  # OLD_RETURN_STOCK
        ret_sum = ret_transit + ret_wh
        raw_pool = _floor_int(Decimal(ret_sum) * k) - unshipped_qty
        formula_expr = (
            f"(销退在途({ret_transit}) + 销退在仓({ret_wh})) × {k} - 未发订单({unshipped_qty}) = {raw_pool}件"
        )

    is_negative = raw_pool < 0
    sellable_total = max(raw_pool, 0)
    if is_negative:
        formula_expr += " → 账面欠货标红，对外渠道可售强制归零"

    # 2. Allocate across 4 channels (strictly non-negative, zero-div guarded)
    weights = parse_channel_weights(channel_weights)
    weight_sum = sum(weights.values(), Decimal("0"))

    if sellable_total == 0:
        channel_alloc = {ch: 0 for ch in FOUR_CHANNELS}
    elif alloc_mode in ("SHARED_POOL", "SHARED_POOL_QUOTA"):
        channel_alloc = {ch: sellable_total for ch in FOUR_CHANNELS}
    else:  # QUOTA_SPLIT: Largest Remainder (Hamilton) apportionment matching Spec 01 §7.4 (90 -> 45/27/11/7)
        channel_alloc = {}
        remainders: list[tuple[Decimal, Decimal, str]] = []
        allocated_sum = 0
        for ch in FOUR_CHANNELS:
            exact_share = Decimal(sellable_total) * weights[ch] / weight_sum
            qty = max(_floor_int(exact_share), 0)
            frac = exact_share - Decimal(qty)
            channel_alloc[ch] = qty
            allocated_sum += qty
            remainders.append((frac, weights[ch], ch))
        remainder = sellable_total - allocated_sum
        if remainder > 0:
            remainders.sort(key=lambda item: (item[0], item[1]), reverse=True)
            for idx in range(remainder):
                target_ch = remainders[idx % len(remainders)][2]
                channel_alloc[target_ch] += 1

    # 3. Safety-stock low-stock evaluation (CHK-006, clearance SPUs exempt)
    if clearance_exempt:
        low_channels: list[str] = []
        is_low = False
    elif alloc_mode in ("SHARED_POOL", "SHARED_POOL_QUOTA"):
        is_low = raw_pool < safety
        low_channels = [ch for ch in FOUR_CHANNELS if channel_alloc[ch] < safety] if is_low else []
    else:
        # QUOTA_SPLIT: raw pool below safety OR any channel below its proportional safety share
        # Ensures TC-024 B (raw=90, alloc=45/27/11/7, safety=15) is NORMAL while A(10) & C(-20) fire CHK-006!
        low_channels = []
        for ch in FOUR_CHANNELS:
            ch_threshold = (
                max(_ceil_int(Decimal(safety) * weights[ch] / weight_sum), 1) if safety > 0 else 0
            )
            if channel_alloc[ch] < ch_threshold or (raw_pool < safety and channel_alloc[ch] < safety):
                low_channels.append(ch)
        is_low = (raw_pool < safety) or bool(low_channels)

    return InventoryCalcOutcome(
        stage_type=stage_type,
        factor_k=k,
        alloc_mode=alloc_mode,
        po_unarrived_qty=po_qty,
        new_inbound_total_qty=inbound_qty,
        shipped_order_qty=shipped_qty,
        unshipped_valid_order_qty=unshipped_qty,
        return_in_transit_qty=ret_transit,
        return_in_warehouse_qty=ret_wh,
        raw_sellable_pool_qty=raw_pool,
        sellable_total_qty=sellable_total,
        channel_sellable_json=channel_alloc,
        applied_formula_desc=formula_expr,
        safety_stock_threshold=safety,
        is_negative_pool=is_negative,
        is_low_stock=is_low,
        low_stock_channels=tuple(low_channels),
    )


def _exact_hours_between(start_dt: datetime, end_dt: datetime) -> Decimal:
    """Compute exact (end_dt - start_dt) in hours using integer timedelta math (zero float)."""
    delta = end_dt - start_dt
    total_micro = (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds
    return _q2(Decimal(total_micro) / Decimal(3_600_000_000))


def parse_aging_rule_params(
    params: Mapping[str, object] | None,
) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """Read `buckets_hours` & `warn_lead_hours` from `cfg_check_rule_dict(CHK-007)`."""
    if not params:
        return DEFAULT_BUCKETS_HOURS, DEFAULT_WARN_LEAD_HOURS
    raw_b = params.get("buckets_hours")
    raw_w = params.get("warn_lead_hours")
    try:
        if isinstance(raw_b, Sequence) and len(raw_b) == 4:
            buckets = (int(raw_b[0]), int(raw_b[1]), int(raw_b[2]), int(raw_b[3]))
        else:
            buckets = DEFAULT_BUCKETS_HOURS
    except (TypeError, ValueError):
        buckets = DEFAULT_BUCKETS_HOURS

    try:
        if isinstance(raw_w, Sequence) and len(raw_w) == 4:
            warns = (int(raw_w[0]), int(raw_w[1]), int(raw_w[2]), int(raw_w[3]))
        else:
            warns = DEFAULT_WARN_LEAD_HOURS
    except (TypeError, ValueError):
        warns = DEFAULT_WARN_LEAD_HOURS

    return buckets, warns


@dataclass(frozen=True, slots=True)
class OrderAgingOutcome:
    """Pure deterministic 4-tier aging & urgency classification for one pending order."""

    sla_bucket: SlaBucketCode
    remaining_hours: Decimal
    warn_lead_hours: int
    urge_status: OrderUrgeStatus
    needs_alert: bool


def classify_pending_order_aging(
    *,
    paid_at: datetime,
    promise_latest_ship_at: datetime,
    now: datetime,
    explicit_sla_bucket: str | None = None,
    current_urge_status: str = "NORMAL",
    buckets_hours: tuple[int, int, int, int] = DEFAULT_BUCKETS_HOURS,
    warn_lead_hours: tuple[int, int, int, int] = DEFAULT_WARN_LEAD_HOURS,
) -> OrderAgingOutcome:
    """Classify order into 24H/48H/3D/7D bucket & evaluate NORMAL/NEAR_OVERDUE/OVERDUE (CHK-007)."""
    if explicit_sla_bucket in BUCKET_CODES:
        bucket: SlaBucketCode = explicit_sla_bucket  # type: ignore[assignment]
    else:
        promised_hours = _exact_hours_between(paid_at, promise_latest_ship_at)
        if promised_hours <= Decimal(buckets_hours[0]):
            bucket = "24H"
        elif promised_hours <= Decimal(buckets_hours[1]):
            bucket = "48H"
        elif promised_hours <= Decimal(buckets_hours[2]):
            bucket = "3D"
        else:
            bucket = "7D"

    bucket_idx = BUCKET_CODES.index(bucket)
    lead_limit = warn_lead_hours[bucket_idx]
    rem_hours = _exact_hours_between(now, promise_latest_ship_at)

    # Preserve already-handled feedback statuses (no redundant alert spam)
    if current_urge_status in ("URGED_SHIPPED", "REPORTED_DELAY"):
        return OrderAgingOutcome(
            sla_bucket=bucket,
            remaining_hours=rem_hours,
            warn_lead_hours=lead_limit,
            urge_status=current_urge_status,  # type: ignore[arg-type]
            needs_alert=False,
        )

    if rem_hours <= Decimal("0"):
        urge: OrderUrgeStatus = "OVERDUE"
        needs_alert = True
    elif rem_hours <= Decimal(lead_limit):
        urge = "NEAR_OVERDUE"
        needs_alert = True
    else:
        urge = "NORMAL"
        needs_alert = False

    return OrderAgingOutcome(
        sla_bucket=bucket,
        remaining_hours=rem_hours,
        warn_lead_hours=lead_limit,
        urge_status=urge,
        needs_alert=needs_alert,
    )
