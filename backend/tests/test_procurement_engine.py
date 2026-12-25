"""Pure unit tests for DEV-019 procurement 3-factor calculator, inflation guard & WMS tolerance."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.core.logging import SHANGHAI_TZ
from app.rules.procurement_engine import (
    calc_three_factor_purchase_qty,
    evaluate_inbound_reconciliation,
    evaluate_purchase_order_risk,
    evaluate_shipment_deviation,
)


@pytest.mark.unit
def test_spec01_worked_three_factor_example_308_to_300() -> None:
    """Spec 01 §7.4 #5: (80*1 + 35*(7+5))*1.10 = 550; 550 - 142 - 100 = 308 -> MOQ10 = 300."""
    out = calc_three_factor_purchase_qty(
        first_day_net_sales=80,
        first_day_weight=Decimal("1.00"),
        daily_avg_net_sales=Decimal("35"),
        supplier_lead_days=7,
        safety_stock_days=5,
        growth_rate_pct=Decimal("10"),
        current_good_stock=142,
        in_transit_po_qty=100,
        expected_return_qty=0,
        moq_round_step=10,
        sku_ratios={
            "SKU-S": Decimal("20"),
            "SKU-M": Decimal("45"),
            "SKU-L": Decimal("25"),
            "SKU-XL": Decimal("10"),
        },
    )
    assert out.gross_demand_qty == 550
    assert out.raw_suggest_qty == 308
    assert out.ai_total_suggest_qty == 300
    assert out.sku_suggest_map == {"SKU-S": 60, "SKU-M": 135, "SKU-L": 75, "SKU-XL": 30}


@pytest.mark.unit
def test_tc027_inflation_66_67_pct_and_size_ratio_deviation_and_zero_div_guard() -> None:
    """TC-027 / Walkthrough Path 2: 500 vs 300 -> +66.67%; size ratio >10%; ai=0 zero-div safe."""
    risk = evaluate_purchase_order_risk(
        ai_total_suggest_qty=300,
        manual_sku_qtys={"SKU-M": 500},
        unit_cost_price=Decimal("360.00"),
        hist_unit_cost_price=Decimal("320.00"),
    )
    assert risk.over_order_rate == Decimal("66.67")
    assert risk.is_inflated is True
    assert risk.should_intercept is True
    assert risk.hist_price_diff_rate == Decimal("12.50")
    assert risk.is_price_high is True

    # Size-ratio deviation (>10pp) triggers intercept even when total == AI suggest (0% inflation)
    ratio_risk = evaluate_purchase_order_risk(
        ai_total_suggest_qty=100,
        manual_sku_qtys={"SKU-S": 60, "SKU-M": 40},
        hist_sku_ratios={"SKU-S": Decimal("20"), "SKU-M": Decimal("80")},
        unit_cost_price=Decimal("320.00"),
    )
    assert ratio_risk.is_inflated is False
    assert ratio_risk.is_ratio_abnormal is True
    assert ratio_risk.max_ratio_dev_pct == Decimal("40.00")
    assert ratio_risk.should_intercept is True

    # Zero AI suggest with manual > 0 -> 100.00% inflation without ZeroDivisionError
    zero_ai = evaluate_purchase_order_risk(
        ai_total_suggest_qty=0,
        manual_sku_qtys={"SKU-M": 50},
        unit_cost_price=Decimal("320.00"),
    )
    assert zero_ai.over_order_rate == Decimal("100.00")
    assert zero_ai.is_inflated is True
    assert zero_ai.should_intercept is True


@pytest.mark.unit
def test_tc028_shipment_diff_and_net_inbound_tolerance_and_24h_timeout() -> None:
    """TC-028: PO-009 125 vs 135 (-7.41%); PO-010 142-0 (+5.19%, 28h) -> return 7 -> 135 MATCHED."""
    shp = evaluate_shipment_deviation(ordered_qty=135, shipped_qty=125)
    assert shp.shipment_diff_rate == Decimal("-7.41")
    assert shp.is_shipment_diff_abnormal is True

    signed = datetime(2026, 12, 24, 10, 0, 0, tzinfo=SHANGHAI_TZ)
    inb_28h = signed + timedelta(hours=28)

    # 142 good - 0 return = 142 -> +5.19% > 3.00% & 28h > 24h -> OVER_TOLERANCE + timeout
    over = evaluate_inbound_reconciliation(
        ordered_qty=135,
        supplier_shipped_qty=142,
        warehouse_inbound_good_qty=142,
        purchase_return_out_qty=0,
        logistics_signed_at=signed,
        first_inbound_at=inb_28h,
    )
    assert over.net_inbound_qty == 142
    assert over.tolerance_diff_rate == Decimal("5.19")
    assert over.is_over_tolerance is True
    assert over.is_inbound_timeout is True
    assert over.reconcile_status == "OVER_TOLERANCE"

    # After 7 pcs returned out: net = 142 - 7 = 135 -> 0.00% -> MATCHED!
    matched = evaluate_inbound_reconciliation(
        ordered_qty=135,
        supplier_shipped_qty=142,
        warehouse_inbound_good_qty=142,
        purchase_return_out_qty=7,
        logistics_signed_at=signed,
        first_inbound_at=signed + timedelta(hours=12),
    )
    assert matched.net_inbound_qty == 135
    assert matched.tolerance_diff_rate == Decimal("0.00")
    assert matched.is_over_tolerance is False
    assert matched.is_inbound_timeout is False
    assert matched.reconcile_status == "MATCHED"
