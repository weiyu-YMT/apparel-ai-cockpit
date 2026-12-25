"""Pure unit tests for DEV-024 engines & 10s AI forecast circuit breaker (REQ-045/046/048/049)."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.ai_engine.procurement_advisor import generate_reorder_forecast_rationale
from app.core.config import Settings
from app.rules.procurement_engine import (
    calc_capacity_utilization_pct,
    calc_decimal_p50,
    calc_live_sales_tier,
    calc_reorder_forecast_range,
    evaluate_price_compare,
    normalize_sales_tier_label,
)


@pytest.mark.unit
def test_req045_live_sales_tiering_pure_decimal_and_discrepancy() -> None:
    """REQ-045: HOT_EXPLOSIVE (>=100 or >=80% sell-through), FAST_MOVING, NORMAL, SLOW_MOVING."""
    hot = calc_live_sales_tier(
        net_sold_qty=112,
        planned_stock_qty=150,
        gross_sold_qty=128,
        refund_qty=16,
    )
    assert hot.ai_suggested_tier == "HOT_EXPLOSIVE"
    assert hot.effective_tier == "HOT_EXPLOSIVE"
    assert hot.tier_short_tag == "爆"
    assert hot.sell_through_rate_pct == Decimal("74.67")
    assert hot.return_rate_pct == Decimal("12.50")
    assert hot.has_tier_discrepancy is False

    # Sell-through >= 80% promotes even when net < 100
    sell_through_hot = calc_live_sales_tier(net_sold_qty=80, planned_stock_qty=100)
    assert sell_through_hot.ai_suggested_tier == "HOT_EXPLOSIVE"
    assert sell_through_hot.sell_through_rate_pct == Decimal("80.00")

    fast = calc_live_sales_tier(net_sold_qty=45, planned_stock_qty=0)
    assert fast.ai_suggested_tier == "FAST_MOVING"
    assert fast.sell_through_rate_pct is None

    normal = calc_live_sales_tier(net_sold_qty=18, planned_stock_qty=100)
    assert normal.ai_suggested_tier == "NORMAL"

    slow_override = calc_live_sales_tier(
        net_sold_qty=5,
        planned_stock_qty=100,
        manual_override_tier="FAST_MOVING",
    )
    assert slow_override.ai_suggested_tier == "SLOW_MOVING"
    assert slow_override.effective_tier == "FAST_MOVING"
    assert slow_override.has_tier_discrepancy is True

    assert normalize_sales_tier_label("EXPLOSIVE") == "HOT_EXPLOSIVE"
    assert normalize_sales_tier_label("爆款") == "HOT_EXPLOSIVE"
    assert normalize_sales_tier_label("HOT") == "FAST_MOVING"
    assert normalize_sales_tier_label("FLAT") == "NORMAL"
    assert normalize_sales_tier_label("滞销") == "SLOW_MOVING"


@pytest.mark.unit
def test_req046_reorder_forecast_range_four_bases_and_new_style_analogy() -> None:
    """REQ-046: Conservative <= Baseline <= Optimistic + exact 4 mandatory bases + <24h analogy."""
    forecast = calc_reorder_forecast_range(
        first_day_net_sales=80,
        daily_avg_net_sales=Decimal("35.00"),
        supplier_lead_days=7,
        safety_stock_days=5,
        growth_rate_pct=Decimal("10.00"),
        current_good_stock=120,
        in_transit_po_qty=100,
        expected_return_qty=22,
        moq_round_step=10,
        planned_live_sessions_7d=2,
    )
    assert forecast.baseline_qty == 300
    assert forecast.conservative_qty < forecast.baseline_qty
    assert forecast.optimistic_qty > forecast.baseline_qty
    assert forecast.is_new_style_analogy is False
    assert [b.factor_key for b in forecast.basis_items] == [
        "first_day_sales",
        "daily_avg_sales",
        "supplier_lead_days",
        "expected_return_flow",
    ]

    # <24h new style with 0 historical daily sales triggers same-category decay analogy
    new_style = calc_reorder_forecast_range(
        first_day_net_sales=100,
        daily_avg_net_sales=Decimal("0.00"),
        supplier_lead_days=7,
        safety_stock_days=5,
        is_new_style_under_24h=True,
        category_decay_factor=Decimal("0.80"),
    )
    assert new_style.is_new_style_analogy is True
    assert "首日新款类比估算" in new_style.analogy_note
    assert new_style.baseline_qty > 100


@pytest.mark.unit
def test_req048_req049_decimal_p50_utilization_and_price_compare() -> None:
    """REQ-048/049: Exact pure-Decimal P50 median, zero-div utilization & CHK-044 diff logic."""
    assert calc_decimal_p50([]) is None
    assert calc_decimal_p50([Decimal("280"), Decimal("360"), Decimal("300")]) == Decimal("300.00")
    assert calc_decimal_p50(
        [Decimal("280"), Decimal("300"), Decimal("320"), Decimal("400")]
    ) == Decimal("310.00")

    assert calc_capacity_utilization_pct(600, 800) == Decimal("75.00")
    assert calc_capacity_utilization_pct(600, 0) is None

    cmp_out = evaluate_price_compare(
        unit_cost_price=Decimal("360.00"),
        hist_latest_unit_cost_price=Decimal("320.00"),
        hist_min_unit_cost_price=Decimal("310.00"),
        hist_sample_count=3,
        category_p50_unit_cost_price=Decimal("300.00"),
        category_p50_sample_count=5,
        coop_mode_snapshot="现结",
        supplier_default_coop_mode="月结30天",
    )
    assert cmp_out.hist_price_diff_rate == Decimal("12.50")
    assert cmp_out.category_p50_diff_rate == Decimal("20.00")
    assert cmp_out.is_price_high is True
    assert cmp_out.coop_mode_matches_profile is False
    assert cmp_out.suggest_major_change_dual_sign is True
    assert len(cmp_out.price_reasons) == 2


@pytest.mark.unit
@pytest.mark.asyncio
async def test_req046_ai_forecast_advisor_10s_circuit_breaker_degrades_gracefully() -> None:
    """When LLM callable exceeds AI_ENGINE_TIMEOUT_SEC, forecast advisor degrades cleanly."""

    async def _slow_llm(_prompt: str) -> str:
        await asyncio.sleep(2.0)
        return "unreachable"

    forecast = calc_reorder_forecast_range(
        first_day_net_sales=112,
        daily_avg_net_sales=Decimal("35.00"),
        supplier_lead_days=7,
        safety_stock_days=5,
    )
    rationale, degraded = await generate_reorder_forecast_rationale(
        spu_code="SPU-2026AW-088",
        spu_name="桑蚕丝羊毛双面呢大衣",
        forecast=forecast,
        settings=Settings(AI_ENGINE_TIMEOUT_SEC=1),
        llm_callable=_slow_llm,
    )
    assert degraded is True
    assert "熔断降级" in rationale
    assert "SPU-2026AW-088" in rationale
