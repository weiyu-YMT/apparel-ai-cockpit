"""Pure-Decimal CS script compliance, defect-rate & monthly QC comparison engine (DEV-029).

Zero floating-point arithmetic anywhere: all calculations use `Decimal` with `ROUND_HALF_UP`
and explicit zero-division guards. Dynamic `CHK-036` thresholds are parsed from
`cfg_check_rule_dict`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

_ZERO = Decimal("0.00")
_HUNDRED = Decimal("100.00")
_TWO_DP = Decimal("0.01")

DEFAULT_MIN_DEFECT_QTY = 5
DEFAULT_MIN_DEFECT_RATE_PCT = Decimal("3.00")

# Forbidden absolute / extreme promise phrases blocked on QA_PUBLISH & SCRIPT_AUDIT (TC-013 / REQ-014 / REQ-056)
FORBIDDEN_PROMISE_PHRASES: tuple[str, ...] = (
    "绝对不缩水",
    "绝对不起球",
    "绝对不掉色",
    "绝对不变形",
    "永不缩水",
    "永不起球",
    "永不掉色",
    "永不变形",
    "100%不缩水",
    "100%不起球",
    "100%不掉色",
    "绝对",
    "永不",
    "假一赔十",
    "全网第一",
    "顶级",
    "国家级",
    "根治",
    "包退运费无限期",
)

MAJOR_DEFECT_KEYWORDS: tuple[str, ...] = (
    "染色",
    "破损",
    "开线",
    "脱线",
    "破洞",
    "拉链损坏",
    "拉链卡顿",
    "严重色差",
    "掉色",
    "发霉",
    "异味",
    "划痕",
)

QualityTrend = Literal["IMPROVED", "WORSENED", "UNCHANGED", "NEW_ISSUE"]


def _q2(val: Decimal) -> Decimal:
    return val.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _clamp_pct(val: Decimal) -> Decimal:
    if val < _ZERO:
        return _ZERO
    if val > _HUNDRED:
        return _HUNDRED
    return _q2(val)


def scan_forbidden_promise_words(text: str | None) -> tuple[str, ...]:
    """Scan Q&A or CS script text for absolute/extreme promise phrases (TC-013 / RULE-005)."""
    if not text:
        return ()
    cleaned = text.strip()
    hits: list[str] = []
    for phrase in FORBIDDEN_PROMISE_PHRASES:
        if phrase in cleaned:
            # Avoid duplicate shorter sub-phrase if a more specific phrase already captured it
            if any(phrase in existing and phrase != existing for existing in hits):
                continue
            hits.append(phrase)
    return tuple(hits)


@dataclass(frozen=True, slots=True)
class Chk036Thresholds:
    """Dynamic parameters parsed from `cfg_check_rule_dict(CHK-036)`."""

    min_defect_qty: int = DEFAULT_MIN_DEFECT_QTY
    min_defect_rate_pct: Decimal = DEFAULT_MIN_DEFECT_RATE_PCT


def parse_chk036_params(params: Mapping[str, object] | None) -> Chk036Thresholds:
    """Parse `CHK-036` high-frequency defect thresholds with Spec 01 RULE-035 defaults (5件 & 3%)."""
    if not params:
        return Chk036Thresholds()
    min_qty = DEFAULT_MIN_DEFECT_QTY
    raw_qty = params.get("min_defect_qty")
    if raw_qty is not None and not isinstance(raw_qty, bool):
        try:
            min_qty = max(int(Decimal(str(raw_qty).strip())), 1)
        except (InvalidOperation, ValueError):
            min_qty = DEFAULT_MIN_DEFECT_QTY

    min_rate = DEFAULT_MIN_DEFECT_RATE_PCT
    raw_rate = params.get("min_defect_rate_pct")
    if raw_rate is not None and not isinstance(raw_rate, bool):
        try:
            min_rate = _clamp_pct(Decimal(str(raw_rate).strip()))
        except (InvalidOperation, ValueError):
            min_rate = DEFAULT_MIN_DEFECT_RATE_PCT

    return Chk036Thresholds(min_defect_qty=min_qty, min_defect_rate_pct=min_rate)


def prev_year_month(review_month: str) -> str:
    """Compute previous YYYY-MM month string deterministically (e.g. 2026-01 -> 2025-12)."""
    cleaned = review_month.strip()
    parts = cleaned.split("-")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        year, month = int(parts[0]), int(parts[1])
        if 1 <= month <= 12:
            if month == 1:
                return f"{year - 1:04d}-12"
            return f"{year:04d}-{month - 1:02d}"
    return cleaned


def is_major_defect_theme(issue_theme_tag: str, explicit_flag: bool = False) -> bool:
    """Return True if defect theme is a major defect (stain/tear/open seam/etc.)."""
    if explicit_flag:
        return True
    tag = (issue_theme_tag or "").strip()
    return any(kw in tag for kw in MAJOR_DEFECT_KEYWORDS)


@dataclass(frozen=True, slots=True)
class DefectEvalOutcome:
    """Pure-Decimal evaluation result for one imported defect-table SPU+theme row."""

    defect_qty: int
    shipped_qty: int
    curr_defect_rate_pct: Decimal
    prev_defect_rate_pct: Decimal | None
    delta_pp: Decimal | None
    is_major_defect: bool
    is_high_freq: bool
    is_repeated_prev_month: bool
    needs_chk036_dual_loop: bool
    trend: QualityTrend


def evaluate_defect_record(
    *,
    defect_qty: int,
    shipped_qty: int,
    issue_theme_tag: str,
    prev_defect_rate_pct: Decimal | None = None,
    explicit_major_defect: bool = False,
    has_approved_script: bool = False,
    thresholds: Chk036Thresholds | None = None,
) -> DefectEvalOutcome:
    """Evaluate defect rate, high-freq / major defect flag, CHK-036 trigger & MoM trend."""
    cfg = thresholds or Chk036Thresholds()
    d_qty = max(int(defect_qty), 0)
    s_qty = max(int(shipped_qty), 0)

    curr_rate = (
        _clamp_pct((Decimal(d_qty) / Decimal(s_qty)) * _HUNDRED) if s_qty > 0 else _ZERO
    )
    prev_rate = (
        _clamp_pct(Decimal(str(prev_defect_rate_pct)))
        if prev_defect_rate_pct is not None
        else None
    )

    delta_pp: Decimal | None = None
    trend: QualityTrend
    if prev_rate is None:
        trend = "NEW_ISSUE"
    else:
        delta_pp = _q2(curr_rate - prev_rate)
        if delta_pp < _ZERO:
            trend = "IMPROVED"
        elif delta_pp > _ZERO:
            trend = "WORSENED"
        else:
            trend = "UNCHANGED"

    major = is_major_defect_theme(issue_theme_tag, explicit_flag=explicit_major_defect)
    high_freq = (d_qty >= cfg.min_defect_qty and curr_rate >= cfg.min_defect_rate_pct) or (
        major and d_qty > 0
    )
    repeated = prev_rate is not None and prev_rate > _ZERO

    # RULE-035 & REQ-057: high-freq/major issue lacking approved script OR repeating from prior month triggers CHK-036
    needs_dual_loop = high_freq and ((not has_approved_script) or repeated)

    return DefectEvalOutcome(
        defect_qty=d_qty,
        shipped_qty=s_qty,
        curr_defect_rate_pct=curr_rate,
        prev_defect_rate_pct=prev_rate,
        delta_pp=delta_pp,
        is_major_defect=major,
        is_high_freq=high_freq,
        is_repeated_prev_month=repeated,
        needs_chk036_dual_loop=needs_dual_loop,
        trend=trend,
    )


@dataclass(frozen=True, slots=True)
class MonthlyComparisonAggregate:
    """Zero-div safe pure-Decimal MoM aggregate stats for 《月度次品率改善对比表》."""

    spu_cnt: int
    improved_cnt: int
    worsened_cnt: int
    unchanged_cnt: int
    avg_curr_defect_rate_pct: Decimal
    avg_prev_defect_rate_pct: Decimal
    avg_delta_pp: Decimal


def compute_monthly_comparison_summary(
    rows: Sequence[tuple[Decimal, Decimal | None, QualityTrend]],
) -> MonthlyComparisonAggregate:
    """Compute MoM defect-rate averages & trend counts using pure Decimal math."""
    spu_cnt = len(rows)
    if spu_cnt == 0:
        return MonthlyComparisonAggregate(
            spu_cnt=0,
            improved_cnt=0,
            worsened_cnt=0,
            unchanged_cnt=0,
            avg_curr_defect_rate_pct=_ZERO,
            avg_prev_defect_rate_pct=_ZERO,
            avg_delta_pp=_ZERO,
        )

    improved = sum(1 for _c, _p, tr in rows if tr == "IMPROVED")
    worsened = sum(1 for _c, _p, tr in rows if tr == "WORSENED")
    unchanged = sum(1 for _c, _p, tr in rows if tr == "UNCHANGED")

    avg_curr = _q2(sum((c for c, _p, _tr in rows), _ZERO) / Decimal(spu_cnt))
    prev_vals = [p for _c, p, _tr in rows if p is not None]
    if prev_vals:
        avg_prev = _q2(sum(prev_vals, _ZERO) / Decimal(len(prev_vals)))
        avg_delta = _q2(avg_curr - avg_prev)
    else:
        avg_prev = _ZERO
        avg_delta = _ZERO

    return MonthlyComparisonAggregate(
        spu_cnt=spu_cnt,
        improved_cnt=improved,
        worsened_cnt=worsened,
        unchanged_cnt=unchanged,
        avg_curr_defect_rate_pct=avg_curr,
        avg_prev_defect_rate_pct=avg_prev,
        avg_delta_pp=avg_delta,
    )
