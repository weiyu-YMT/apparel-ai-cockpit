"""Pure-Decimal shop health rules engine for DEV-027 (REQ-040, REQ-041, REQ-053).

Zero floating-point arithmetic anywhere: all calculations use `Decimal` with `ROUND_HALF_UP`
and explicit zero-division guards. Every business threshold is parsed dynamically from
`cfg_check_rule_dict` (`CHK-009`, `CHK-010`, `CHK-048`) with safe spec-aligned defaults.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_ZERO = Decimal("0.00")
_HUNDRED = Decimal("100.00")
_TWO_DP = Decimal("0.01")

# Spec 01 / seeded `cfg_check_rule_dict` fallback defaults (always overridden by DB rule params)
DEFAULT_MIN_UV_SAMPLE = 100
DEFAULT_UV_FLUCT_PCT = Decimal("30.00")
DEFAULT_CVR_DROP_PCT = Decimal("25.00")

DEFAULT_MIN_ORDER_SAMPLE = 20
DEFAULT_MAX_REFUND_RATE_PCT = Decimal("45.00")
DEFAULT_MAX_RETURN_RATE_PCT = Decimal("55.00")
DEFAULT_MAX_QUALITY_RETURN_PCT = Decimal("8.00")

DEFAULT_CHK048_CUTOFF_HHMM = "18:00"
DEFAULT_ABNORMAL_DEFECT_QTY = 50


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _clamp_pct(value: Decimal) -> Decimal:
    if value < _ZERO:
        return _ZERO
    if value > _HUNDRED:
        return _HUNDRED
    return _q2(value)


def _safe_decimal(raw: object, default: Decimal) -> Decimal:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        return _q2(Decimal(str(raw).strip()))
    except (InvalidOperation, ValueError):
        return default


def _safe_int(raw: object, default: int, *, minimum: int = 0) -> int:
    if raw is None or isinstance(raw, bool):
        return default
    try:
        val = int(Decimal(str(raw).strip()))
        return max(val, minimum)
    except (InvalidOperation, ValueError):
        return default


@dataclass(frozen=True, slots=True)
class Chk009Thresholds:
    """Dynamic parameters parsed from `cfg_check_rule_dict(CHK-009)`."""

    min_uv_sample: int = DEFAULT_MIN_UV_SAMPLE
    uv_fluct_pct: Decimal = DEFAULT_UV_FLUCT_PCT
    cvr_drop_pct: Decimal = DEFAULT_CVR_DROP_PCT


@dataclass(frozen=True, slots=True)
class Chk010Thresholds:
    """Dynamic parameters parsed from `cfg_check_rule_dict(CHK-010)`."""

    min_order_sample: int = DEFAULT_MIN_ORDER_SAMPLE
    max_refund_rate_pct: Decimal = DEFAULT_MAX_REFUND_RATE_PCT
    max_return_rate_pct: Decimal = DEFAULT_MAX_RETURN_RATE_PCT
    max_quality_return_pct: Decimal = DEFAULT_MAX_QUALITY_RETURN_PCT


@dataclass(frozen=True, slots=True)
class Chk048Thresholds:
    """Dynamic parameters parsed from `cfg_check_rule_dict(CHK-048)`."""

    report_deadline_hhmm: str = DEFAULT_CHK048_CUTOFF_HHMM
    abnormal_defect_qty_threshold: int = DEFAULT_ABNORMAL_DEFECT_QTY


def parse_chk009_params(params: Mapping[str, object] | None) -> Chk009Thresholds:
    """Parse `CHK-009` traffic/CVR anomaly thresholds with safe defaults."""
    if not params:
        return Chk009Thresholds()
    return Chk009Thresholds(
        min_uv_sample=_safe_int(params.get("min_uv_sample"), DEFAULT_MIN_UV_SAMPLE, minimum=1),
        uv_fluct_pct=_safe_decimal(params.get("uv_fluct_pct"), DEFAULT_UV_FLUCT_PCT),
        cvr_drop_pct=_safe_decimal(params.get("cvr_drop_pct"), DEFAULT_CVR_DROP_PCT),
    )


def parse_chk010_params(params: Mapping[str, object] | None) -> Chk010Thresholds:
    """Parse `CHK-010` 7-day refund/return rate thresholds with safe defaults."""
    if not params:
        return Chk010Thresholds()
    return Chk010Thresholds(
        min_order_sample=_safe_int(
            params.get("min_order_sample"), DEFAULT_MIN_ORDER_SAMPLE, minimum=1
        ),
        max_refund_rate_pct=_safe_decimal(
            params.get("max_refund_rate_pct"), DEFAULT_MAX_REFUND_RATE_PCT
        ),
        max_return_rate_pct=_safe_decimal(
            params.get("max_return_rate_pct"), DEFAULT_MAX_RETURN_RATE_PCT
        ),
        max_quality_return_pct=_safe_decimal(
            params.get("max_quality_return_pct"), DEFAULT_MAX_QUALITY_RETURN_PCT
        ),
    )


def parse_chk048_params(params: Mapping[str, object] | None) -> Chk048Thresholds:
    """Parse `CHK-048` 18:00 unreported abnormal-stock deadline & defect threshold."""
    if not params:
        return Chk048Thresholds()
    raw_hhmm = str(params.get("report_deadline_hhmm") or DEFAULT_CHK048_CUTOFF_HHMM).strip()
    parts = raw_hhmm.split(":")
    valid_hhmm = DEFAULT_CHK048_CUTOFF_HHMM
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        hh, mm = int(parts[0]), int(parts[1])
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            valid_hhmm = f"{hh:02d}:{mm:02d}"
    return Chk048Thresholds(
        report_deadline_hhmm=valid_hhmm,
        abnormal_defect_qty_threshold=_safe_int(
            params.get("abnormal_defect_qty_threshold"),
            DEFAULT_ABNORMAL_DEFECT_QTY,
            minimum=1,
        ),
    )


def is_past_report_cutoff(current_shanghai: datetime, cutoff_hhmm: str = "18:00") -> bool:
    """Return True iff `current_shanghai` time-of-day is >= `cutoff_hhmm` (default 18:00)."""
    parts = cutoff_hhmm.strip().split(":")
    try:
        cutoff_h = int(parts[0])
        cutoff_m = int(parts[1])
    except (IndexError, ValueError):
        cutoff_h, cutoff_m = 18, 0
    return (current_shanghai.hour, current_shanghai.minute) >= (cutoff_h, cutoff_m)


@dataclass(frozen=True, slots=True)
class TrafficAnomalyOutcome:
    """Pure-Decimal evaluation result for one SPU/channel under `CHK-009`."""

    current_uv: int
    baseline_7d_uv: Decimal
    uv_7d_change_pct: Decimal
    current_cvr_pct: Decimal
    baseline_7d_cvr_pct: Decimal
    cvr_7d_change_pct: Decimal
    is_promo_calendar_day: bool
    sample_skipped: bool
    is_anomalous: bool
    anomaly_reasons: tuple[str, ...]


def evaluate_traffic_anomaly(
    *,
    current_uv: int,
    baseline_7d_uv: Decimal,
    current_paid_buyers: int | None = None,
    current_cvr_pct: Decimal | None = None,
    baseline_7d_cvr_pct: Decimal | None = None,
    is_promo_calendar_day: bool = False,
    thresholds: Chk009Thresholds | None = None,
) -> TrafficAnomalyOutcome:
    """Evaluate UV & CVR 7-day deviation with zero-div protection and small-sample gate (`CHK-009`)."""
    cfg = thresholds or Chk009Thresholds()
    uv_cur = max(int(current_uv), 0)
    uv_base = max(_q2(Decimal(str(baseline_7d_uv))), _ZERO)

    # Pure-Decimal UV change percentage vs 7-day baseline (zero-div safe)
    uv_change = (
        _q2(((Decimal(uv_cur) - uv_base) / uv_base) * _HUNDRED) if uv_base > _ZERO else _ZERO
    )

    # Resolve current CVR% (explicit > derived from paid_buyers / current_uv with zero-div guard)
    if current_cvr_pct is not None:
        cvr_cur = _clamp_pct(Decimal(str(current_cvr_pct)))
    elif current_paid_buyers is not None and uv_cur > 0:
        buyers = max(int(current_paid_buyers), 0)
        cvr_cur = _clamp_pct((Decimal(buyers) / Decimal(uv_cur)) * _HUNDRED)
    else:
        cvr_cur = _ZERO

    cvr_base = (
        _clamp_pct(Decimal(str(baseline_7d_cvr_pct)))
        if baseline_7d_cvr_pct is not None
        else _ZERO
    )

    cvr_change = (
        _q2(((cvr_cur - cvr_base) / cvr_base) * _HUNDRED) if cvr_base > _ZERO else _ZERO
    )

    # Small-sample noise guard (TC-025 / RULE-029: UV < min_uv_sample never fires CHK-009)
    if uv_cur < cfg.min_uv_sample:
        return TrafficAnomalyOutcome(
            current_uv=uv_cur,
            baseline_7d_uv=uv_base,
            uv_7d_change_pct=uv_change,
            current_cvr_pct=cvr_cur,
            baseline_7d_cvr_pct=cvr_base,
            cvr_7d_change_pct=cvr_change,
            is_promo_calendar_day=is_promo_calendar_day,
            sample_skipped=True,
            is_anomalous=False,
            anomaly_reasons=(),
        )

    reasons: list[str] = []
    if uv_base > _ZERO:
        if is_promo_calendar_day and uv_change > _ZERO:
            # Promo peak surge on promo calendar day is expected; suppress positive UV false alarm
            pass
        elif abs(uv_change) >= cfg.uv_fluct_pct:
            direction = "暴跌" if uv_change < _ZERO else "异常激增"
            reasons.append(
                f"日UV较7日均值{direction}{uv_change}% (当日{uv_cur} vs 7日均{uv_base}, "
                f"阈值±{cfg.uv_fluct_pct}%)"
            )

    if cvr_base > _ZERO and cvr_change <= -cfg.cvr_drop_pct:
        reasons.append(
            f"支付转化率CVR较7日均值骤降{cvr_change}% (当日{cvr_cur}% vs 7日均{cvr_base}%, "
            f"跌幅阈值-{cfg.cvr_drop_pct}%)"
        )

    return TrafficAnomalyOutcome(
        current_uv=uv_cur,
        baseline_7d_uv=uv_base,
        uv_7d_change_pct=uv_change,
        current_cvr_pct=cvr_cur,
        baseline_7d_cvr_pct=cvr_base,
        cvr_7d_change_pct=cvr_change,
        is_promo_calendar_day=is_promo_calendar_day,
        sample_skipped=False,
        is_anomalous=bool(reasons),
        anomaly_reasons=tuple(reasons),
    )


@dataclass(frozen=True, slots=True)
class NormalizedReturnReason:
    """One top return-reason entry with pure-Decimal share percentage."""

    reason_label: str
    count: int
    ratio_pct: Decimal


@dataclass(frozen=True, slots=True)
class ReturnRateOutcome:
    """Pure-Decimal 7-day refund/return/quality-return evaluation under `CHK-010`."""

    paid_orders_7d: int
    refund_orders_7d: int
    shipped_orders_7d: int
    return_orders_7d: int
    quality_return_orders_7d: int
    refund_rate_7d: Decimal
    return_rate_7d: Decimal
    quality_return_rate_7d: Decimal
    top_return_reasons: tuple[NormalizedReturnReason, ...]
    sample_skipped: bool
    is_anomalous: bool
    anomaly_reasons: tuple[str, ...]


def evaluate_return_batch_anomaly(
    *,
    paid_orders_7d: int,
    refund_orders_7d: int,
    shipped_orders_7d: int,
    return_orders_7d: int,
    quality_return_orders_7d: int = 0,
    raw_return_reasons: Sequence[tuple[str, int, Decimal | None]] = (),
    thresholds: Chk010Thresholds | None = None,
) -> ReturnRateOutcome:
    """Evaluate 7-day refund/return/quality return rates with zero-div & sample guards (`CHK-010`)."""
    cfg = thresholds or Chk010Thresholds()
    paid = max(int(paid_orders_7d), 0)
    refund = max(int(refund_orders_7d), 0)
    shipped = max(int(shipped_orders_7d), 0)
    ret = max(int(return_orders_7d), 0)
    qual = max(int(quality_return_orders_7d), 0)

    refund_rate = _clamp_pct((Decimal(refund) / Decimal(paid)) * _HUNDRED) if paid > 0 else _ZERO
    return_rate = _clamp_pct((Decimal(ret) / Decimal(shipped)) * _HUNDRED) if shipped > 0 else _ZERO
    quality_rate = (
        _clamp_pct((Decimal(qual) / Decimal(shipped)) * _HUNDRED) if shipped > 0 else _ZERO
    )

    # Normalize TOP 3 return reasons with pure-Decimal ratio_pct (zero-div safe)
    reason_sum = sum(max(int(cnt), 0) for _lbl, cnt, _pct in raw_return_reasons)
    denom = ret if ret > 0 else reason_sum
    sorted_reasons = sorted(
        ((lbl.strip(), max(int(cnt), 0), pct) for lbl, cnt, pct in raw_return_reasons if lbl.strip()),
        key=lambda x: x[1],
        reverse=True,
    )[:3]
    normalized_reasons: list[NormalizedReturnReason] = []
    for lbl, cnt, explicit_pct in sorted_reasons:
        if explicit_pct is not None:
            ratio = _clamp_pct(Decimal(str(explicit_pct)))
        elif denom > 0:
            ratio = _clamp_pct((Decimal(cnt) / Decimal(denom)) * _HUNDRED)
        else:
            ratio = _ZERO
        normalized_reasons.append(NormalizedReturnReason(reason_label=lbl, count=cnt, ratio_pct=ratio))

    # Small-sample guard: long-tail SPUs with < min_order_sample orders never fire cross-dept CHK-010
    if paid < cfg.min_order_sample and shipped < cfg.min_order_sample:
        return ReturnRateOutcome(
            paid_orders_7d=paid,
            refund_orders_7d=refund,
            shipped_orders_7d=shipped,
            return_orders_7d=ret,
            quality_return_orders_7d=qual,
            refund_rate_7d=refund_rate,
            return_rate_7d=return_rate,
            quality_return_rate_7d=quality_rate,
            top_return_reasons=tuple(normalized_reasons),
            sample_skipped=True,
            is_anomalous=False,
            anomaly_reasons=(),
        )

    reasons: list[str] = []
    if paid >= cfg.min_order_sample and refund_rate > cfg.max_refund_rate_pct:
        reasons.append(
            f"近7日总退款率{refund_rate}%超阈值{cfg.max_refund_rate_pct}% ({refund}/{paid}单)"
        )
    if shipped >= cfg.min_order_sample and return_rate > cfg.max_return_rate_pct:
        reasons.append(
            f"近7日发货后退货率{return_rate}%超阈值{cfg.max_return_rate_pct}% ({ret}/{shipped}单)"
        )
    if shipped >= cfg.min_order_sample and quality_rate > cfg.max_quality_return_pct:
        reasons.append(
            f"近7日品质原因退货率{quality_rate}%超阈值{cfg.max_quality_return_pct}% ({qual}/{shipped}单)"
        )

    return ReturnRateOutcome(
        paid_orders_7d=paid,
        refund_orders_7d=refund,
        shipped_orders_7d=shipped,
        return_orders_7d=ret,
        quality_return_orders_7d=qual,
        refund_rate_7d=refund_rate,
        return_rate_7d=return_rate,
        quality_return_rate_7d=quality_rate,
        top_return_reasons=tuple(normalized_reasons),
        sample_skipped=False,
        is_anomalous=bool(reasons),
        anomaly_reasons=tuple(reasons),
    )
