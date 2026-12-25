"""Pure-Decimal deterministic financial & promo calculation formulas (Spec 01 §7.4 / Redline #4).

ZERO `float` operations are permitted in this module. All currency calculations use `Decimal`
quantized via `ROUND_HALF_UP` to `0.01` with explicit zero-division and tier-consistency guards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from app.core.exceptions import BizError, ErrorCode

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")

FullReduceMode = Literal["NONE", "EVERY_STEP", "PROPORTIONAL_POOL", "TIERED"]


def q2(value: Decimal) -> Decimal:
    """Quantize a Decimal to exact 2 decimal places using ROUND_HALF_UP."""
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class PromoTier:
    """Single tiered full-reduction threshold (e.g. 满 1200 减 150)."""

    threshold: Decimal
    reduce_amt: Decimal


@dataclass(frozen=True, slots=True)
class PromoCoupon:
    """Single stackable shop/item coupon (e.g. 满 1000 减 50 店铺券)."""

    min_spend: Decimal
    discount_amt: Decimal
    label: str = "店铺券"


@dataclass(frozen=True, slots=True)
class PromoRuleInput:
    """Structured promotion stacking rules for API-024 recalculation (REQ-031 / RULE-025)."""

    full_reduce_mode: FullReduceMode = "NONE"
    step_threshold: Decimal | None = None
    step_reduce_amt: Decimal | None = None
    tiers: tuple[PromoTier, ...] = ()
    coupons: tuple[PromoCoupon, ...] = ()
    instant_discount_amt: Decimal = _ZERO


@dataclass(frozen=True, slots=True)
class PromoCalcOutcome:
    """Deterministic pure-Decimal post-discount price breakdown."""

    activity_price: Decimal
    full_reduce_amt: Decimal
    coupon_discount_amt: Decimal
    instant_discount_amt: Decimal
    system_calc_price: Decimal
    applied_steps: int = 0
    formula_desc: str = ""
    breakdown_parts: list[str] = field(default_factory=list)


def validate_promo_rule(rule: PromoRuleInput) -> None:
    """Validate promo tiers, step thresholds & coupons; raises HTTP 422 / 40002 on contradiction."""
    if rule.instant_discount_amt < _ZERO:
        raise BizError(
            ErrorCode.PROMO_TIER_CONFLICT,
            f"限时立减金额({rule.instant_discount_amt})不可为负数",
        )

    if rule.full_reduce_mode in ("EVERY_STEP", "PROPORTIONAL_POOL"):
        if rule.step_threshold is None or rule.step_reduce_amt is None:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                f"满减模式 {rule.full_reduce_mode} 必须配置 step_threshold 与 step_reduce_amt",
            )
        if rule.step_threshold <= _ZERO:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                f"满减门槛({rule.step_threshold})必须大于 0",
            )
        if rule.step_reduce_amt < _ZERO or rule.step_reduce_amt >= rule.step_threshold:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                f"每满减额({rule.step_reduce_amt})须满足 0 <= 减额 < 满减门槛({rule.step_threshold})",
            )

    elif rule.full_reduce_mode == "TIERED":
        if not rule.tiers:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                "阶梯满减模式(TIERED)至少须配置 1 档满减阶梯(tiers)",
            )
        seen_thresholds: dict[Decimal, Decimal] = {}
        for t in rule.tiers:
            if t.threshold <= _ZERO:
                raise BizError(
                    ErrorCode.PROMO_TIER_CONFLICT,
                    f"满减阶梯门槛({t.threshold})必须大于 0",
                )
            if t.reduce_amt < _ZERO or t.reduce_amt >= t.threshold:
                raise BizError(
                    ErrorCode.PROMO_TIER_CONFLICT,
                    f"满减阶梯(满{t.threshold}减{t.reduce_amt})逻辑矛盾：减额必须小于门槛且非负",
                )
            prev = seen_thresholds.get(t.threshold)
            if prev is not None and prev != t.reduce_amt:
                raise BizError(
                    ErrorCode.PROMO_TIER_CONFLICT,
                    f"满减阶梯存在重复门槛({t.threshold})但不同减额({prev} vs {t.reduce_amt})",
                )
            seen_thresholds[t.threshold] = t.reduce_amt

        ordered = sorted(rule.tiers, key=lambda x: x.threshold)
        for i in range(1, len(ordered)):
            if ordered[i].reduce_amt < ordered[i - 1].reduce_amt:
                raise BizError(
                    ErrorCode.PROMO_TIER_CONFLICT,
                    f"满减阶梯门槛配置逻辑自相矛盾：更高门槛(满{ordered[i].threshold}减{ordered[i].reduce_amt})"
                    f"的优惠额低于低门槛(满{ordered[i - 1].threshold}减{ordered[i - 1].reduce_amt})",
                )

    for c in rule.coupons:
        if c.min_spend <= _ZERO:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                f"优惠券门槛({c.min_spend})必须大于 0",
            )
        if c.discount_amt < _ZERO or c.discount_amt >= c.min_spend:
            raise BizError(
                ErrorCode.PROMO_TIER_CONFLICT,
                f"优惠券(满{c.min_spend}减{c.discount_amt})逻辑矛盾：面额须小于门槛且非负",
            )


def calc_promo_final_price(
    *,
    activity_price: Decimal,
    rule: PromoRuleInput,
) -> PromoCalcOutcome:
    """Compute exact post-discount final price using pure Decimal (Spec 01 Formula #4 / TC-023)."""
    validate_promo_rule(rule)
    base_price = q2(activity_price)
    if base_price <= _ZERO:
        raise BizError(
            ErrorCode.PROMO_TIER_CONFLICT,
            f"活动标价({base_price})必须大于 0",
        )

    full_reduce_amt = _ZERO
    applied_steps = 0
    parts: list[str] = [f"活动标价 {base_price}"]

    if rule.full_reduce_mode == "EVERY_STEP":
        assert rule.step_threshold is not None and rule.step_reduce_amt is not None
        applied_steps = int(base_price // rule.step_threshold)
        if applied_steps > 0:
            full_reduce_amt = q2(Decimal(applied_steps) * rule.step_reduce_amt)
            step_t = q2(rule.step_threshold)
            step_r = q2(rule.step_reduce_amt)
            parts.append(
                f"跨店满减 -{full_reduce_amt}(每满{step_t}减{step_r}×{applied_steps})"
            )
    elif rule.full_reduce_mode == "PROPORTIONAL_POOL":
        assert rule.step_threshold is not None and rule.step_reduce_amt is not None
        full_reduce_amt = q2((base_price * rule.step_reduce_amt) / rule.step_threshold)
        if full_reduce_amt > _ZERO:
            parts.append(
                f"凑单平行满减 -{full_reduce_amt}({base_price}×{q2(rule.step_reduce_amt)}/{q2(rule.step_threshold)})"
            )
    elif rule.full_reduce_mode == "TIERED":
        qualifying = [t for t in rule.tiers if base_price >= t.threshold]
        if qualifying:
            best_tier = max(qualifying, key=lambda t: (t.threshold, t.reduce_amt))
            full_reduce_amt = q2(best_tier.reduce_amt)
            applied_steps = 1
            parts.append(f"阶梯满减 -{full_reduce_amt}(满{q2(best_tier.threshold)}减{full_reduce_amt})")

    # Best single stackable shop/item coupon where activity_price >= min_spend
    coupon_discount_amt = _ZERO
    qualifying_coupons = [c for c in rule.coupons if base_price >= c.min_spend]
    if qualifying_coupons:
        best_coupon = max(qualifying_coupons, key=lambda c: c.discount_amt)
        coupon_discount_amt = q2(best_coupon.discount_amt)
        parts.append(
            f"{best_coupon.label} -{coupon_discount_amt}(满{q2(best_coupon.min_spend)}减{coupon_discount_amt})"
        )

    instant_amt = q2(rule.instant_discount_amt)
    if instant_amt > _ZERO:
        parts.append(f"限时立减 -{instant_amt}")

    raw_final = q2(base_price - full_reduce_amt - coupon_discount_amt - instant_amt)
    final_price = raw_final if raw_final > _ZERO else _ZERO
    formula_desc = " ".join(parts) + f" = {final_price}"

    return PromoCalcOutcome(
        activity_price=base_price,
        full_reduce_amt=full_reduce_amt,
        coupon_discount_amt=coupon_discount_amt,
        instant_discount_amt=instant_amt,
        system_calc_price=final_price,
        applied_steps=applied_steps,
        formula_desc=formula_desc,
        breakdown_parts=parts,
    )
