"""Pure unit tests for pure-Decimal promotion / coupon recalculator (DEV-016 / API-024)."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.core.exceptions import BizError, ErrorCode
from app.rules.calculators import (
    PromoCoupon,
    PromoRuleInput,
    PromoTier,
    calc_promo_final_price,
    validate_promo_rule,
)


@pytest.mark.unit
def test_formula_4_every_step_plus_coupon() -> None:
    """Spec 01 Formula #4: 1299 with every 300-40 (4 steps = -160) & 500-50 coupon -> 1089.00."""
    rule = PromoRuleInput(
        full_reduce_mode="EVERY_STEP",
        step_threshold=Decimal("300"),
        step_reduce_amt=Decimal("40"),
        coupons=(PromoCoupon(min_spend=Decimal("500"), discount_amt=Decimal("50")),),
    )
    out = calc_promo_final_price(activity_price=Decimal("1299"), rule=rule)
    assert out.activity_price == Decimal("1299.00")
    assert out.full_reduce_amt == Decimal("160.00")
    assert out.coupon_discount_amt == Decimal("50.00")
    assert out.instant_discount_amt == Decimal("0.00")
    assert out.system_calc_price == Decimal("1089.00")


@pytest.mark.unit
def test_tc023_tiered_full_reduce_1299_minus_150() -> None:
    """TC-023 exact math: 1299 with tiered 满1000减150 (plus smaller 满500减60) -> 1149.00."""
    rule = PromoRuleInput(
        full_reduce_mode="TIERED",
        tiers=(
            PromoTier(threshold=Decimal("500"), reduce_amt=Decimal("60")),
            PromoTier(threshold=Decimal("1000"), reduce_amt=Decimal("150")),
        ),
    )
    out = calc_promo_final_price(activity_price=Decimal("1299.00"), rule=rule)
    assert out.full_reduce_amt == Decimal("150.00")
    assert out.system_calc_price == Decimal("1149.00")


@pytest.mark.unit
def test_proportional_pool_rounding_and_best_coupon() -> None:
    """Proportional cross-store pooling uses Decimal ROUND_HALF_UP with zero float drift."""
    rule = PromoRuleInput(
        full_reduce_mode="PROPORTIONAL_POOL",
        step_threshold=Decimal("300"),
        step_reduce_amt=Decimal("50"),
        coupons=(
            PromoCoupon(min_spend=Decimal("100"), discount_amt=Decimal("10")),
            PromoCoupon(min_spend=Decimal("150"), discount_amt=Decimal("20")),
            PromoCoupon(min_spend=Decimal("300"), discount_amt=Decimal("50")),
        ),
        instant_discount_amt=Decimal("5.50"),
    )
    # 199 * (50/300) = 33.166666... -> 33.17; best qualifying coupon on 199 is 20.00
    # 199.00 - 33.17 - 20.00 - 5.50 = 140.33
    out = calc_promo_final_price(activity_price=Decimal("199"), rule=rule)
    assert out.full_reduce_amt == Decimal("33.17")
    assert out.coupon_discount_amt == Decimal("20.00")
    assert out.instant_discount_amt == Decimal("5.50")
    assert out.system_calc_price == Decimal("140.33")


@pytest.mark.unit
def test_final_price_clamps_to_zero_never_negative() -> None:
    """Overlapping discounts never produce a negative calculated price."""
    rule = PromoRuleInput(
        full_reduce_mode="NONE",
        coupons=(PromoCoupon(min_spend=Decimal("80"), discount_amt=Decimal("70")),),
        instant_discount_amt=Decimal("30"),
    )
    out = calc_promo_final_price(activity_price=Decimal("90"), rule=rule)
    assert out.system_calc_price == Decimal("0.00")


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_rule",
    [
        # Negative step threshold
        PromoRuleInput(
            full_reduce_mode="EVERY_STEP",
            step_threshold=Decimal("-300"),
            step_reduce_amt=Decimal("40"),
        ),
        # Step reduce >= threshold
        PromoRuleInput(
            full_reduce_mode="EVERY_STEP",
            step_threshold=Decimal("200"),
            step_reduce_amt=Decimal("200"),
        ),
        # Empty tiers for TIERED mode
        PromoRuleInput(full_reduce_mode="TIERED", tiers=()),
        # Duplicate threshold in TIERED mode
        PromoRuleInput(
            full_reduce_mode="TIERED",
            tiers=(
                PromoTier(threshold=Decimal("500"), reduce_amt=Decimal("50")),
                PromoTier(threshold=Decimal("500"), reduce_amt=Decimal("80")),
            ),
        ),
        # Contradictory higher threshold with lower reduction
        PromoRuleInput(
            full_reduce_mode="TIERED",
            tiers=(
                PromoTier(threshold=Decimal("500"), reduce_amt=Decimal("100")),
                PromoTier(threshold=Decimal("1000"), reduce_amt=Decimal("80")),
            ),
        ),
        # Negative coupon discount
        PromoRuleInput(
            full_reduce_mode="NONE",
            coupons=(PromoCoupon(min_spend=Decimal("100"), discount_amt=Decimal("-10")),),
        ),
        # Negative instant discount
        PromoRuleInput(full_reduce_mode="NONE", instant_discount_amt=Decimal("-1")),
    ],
)
def test_invalid_promo_rules_raise_40002(bad_rule: PromoRuleInput) -> None:
    """Contradictory or zero/negative promo rules fail fast with 422 / 40002."""
    with pytest.raises(BizError) as exc_info:
        validate_promo_rule(bad_rule)
    assert exc_info.value.code == ErrorCode.PROMO_TIER_CONFLICT
    assert exc_info.value.http_status == 422
