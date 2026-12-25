"""Pure unit tests for DEV-018 3-stage sellable inventory engine & 4-tier order aging."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from app.core.logging import SHANGHAI_TZ
from app.rules.inventory_engine import (
    calc_sku_inventory,
    classify_pending_order_aging,
)


@pytest.mark.unit
def test_tc024_formula_1_purchase_unarrived_low_stock() -> None:
    """TC-024 A: 100 * 3.00 - 290 = 10 (< 15 -> low stock CHK-006)."""
    out = calc_sku_inventory(
        stage_type="PURCHASE_UNARRIVED",
        factor_k=Decimal("3.00"),
        po_unarrived_qty=100,
        unshipped_valid_order_qty=290,
        safety_stock_threshold=15,
        alloc_mode="QUOTA_SPLIT",
    )
    assert out.raw_sellable_pool_qty == 10
    assert out.sellable_total_qty == 10
    assert sum(out.channel_sellable_json.values()) == 10
    assert out.is_negative_pool is False
    assert out.is_low_stock is True


@pytest.mark.unit
def test_tc024_formula_2_new_inbound_normal_quota_split() -> None:
    """TC-024 B: 120 * 3.00 - 180 - 90 = 90 -> DOUYIN 45, TMALL 27, WECHAT 11, XHS 7 (NORMAL)."""
    out = calc_sku_inventory(
        stage_type="NEW_INBOUND",
        factor_k=Decimal("3.00"),
        new_inbound_total_qty=120,
        shipped_order_qty=180,
        unshipped_valid_order_qty=90,
        safety_stock_threshold=15,
        alloc_mode="QUOTA_SPLIT",
    )
    assert out.raw_sellable_pool_qty == 90
    assert out.sellable_total_qty == 90
    assert out.channel_sellable_json == {
        "DOUYIN": 45,
        "TMALL": 27,
        "WECHAT_VIDEO": 11,
        "XIAOHONGSHU": 7,
    }
    assert out.is_negative_pool is False
    assert out.is_low_stock is False


@pytest.mark.unit
def test_tc024_formula_3_old_return_negative_clamps_channels_to_zero() -> None:
    """TC-024 C: (10 + 20) * 3.00 - 110 = -20 -> raw=-20, external 4 channels strictly 0."""
    out = calc_sku_inventory(
        stage_type="OLD_RETURN_STOCK",
        factor_k=Decimal("3.00"),
        return_in_transit_qty=10,
        return_in_warehouse_qty=20,
        unshipped_valid_order_qty=110,
        safety_stock_threshold=15,
        alloc_mode="QUOTA_SPLIT",
    )
    assert out.raw_sellable_pool_qty == -20
    assert out.sellable_total_qty == 0
    assert out.channel_sellable_json == {
        "DOUYIN": 0,
        "TMALL": 0,
        "WECHAT_VIDEO": 0,
        "XIAOHONGSHU": 0,
    }
    assert out.is_negative_pool is True
    assert out.is_low_stock is True
    assert "对外渠道可售强制归零" in out.applied_formula_desc


@pytest.mark.unit
def test_shared_pool_mode_zero_weight_guard_and_null_inputs() -> None:
    """SHARED_POOL gives each channel full sellable pool; 0 weights fall back safely; None -> 0."""
    shared = calc_sku_inventory(
        stage_type="NEW_INBOUND",
        factor_k=Decimal("2.50"),
        new_inbound_total_qty=40,
        shipped_order_qty=None,
        unshipped_valid_order_qty=20,
        alloc_mode="SHARED_POOL",
        safety_stock_threshold=15,
    )
    assert shared.raw_sellable_pool_qty == 80
    assert shared.channel_sellable_json == {
        "DOUYIN": 80,
        "TMALL": 80,
        "WECHAT_VIDEO": 80,
        "XIAOHONGSHU": 80,
    }
    assert shared.is_low_stock is False

    # Zero/negative weights never raise ZeroDivisionError
    guarded = calc_sku_inventory(
        stage_type="PURCHASE_UNARRIVED",
        factor_k=Decimal("3.00"),
        po_unarrived_qty=30,
        unshipped_valid_order_qty=0,
        alloc_mode="QUOTA_SPLIT",
        channel_weights={"DOUYIN": 0, "TMALL": 0, "WECHAT_VIDEO": -1, "XIAOHONGSHU": 0},
    )
    assert guarded.raw_sellable_pool_qty == 90
    assert sum(guarded.channel_sellable_json.values()) == 90


@pytest.mark.unit
def test_tc025_four_tier_order_aging_boundaries() -> None:
    """TC-025 exact 4 buckets: 24H(3h), 48H(6h), 3D(15h) -> NEAR_OVERDUE; 7D(50h) -> NORMAL; <=0 -> OVERDUE."""
    now = datetime(2026, 12, 25, 12, 0, 0, tzinfo=SHANGHAI_TZ)

    # 24H bucket, remaining 3h (<= 4h lead) -> NEAR_OVERDUE
    o24 = classify_pending_order_aging(
        paid_at=now - timedelta(hours=21),
        promise_latest_ship_at=now + timedelta(hours=3),
        now=now,
    )
    assert o24.sla_bucket == "24H"
    assert o24.urge_status == "NEAR_OVERDUE"
    assert o24.needs_alert is True

    # 48H bucket, remaining 6h (<= 8h lead) -> NEAR_OVERDUE
    o48 = classify_pending_order_aging(
        paid_at=now - timedelta(hours=42),
        promise_latest_ship_at=now + timedelta(hours=6),
        now=now,
    )
    assert o48.sla_bucket == "48H"
    assert o48.urge_status == "NEAR_OVERDUE"
    assert o48.needs_alert is True

    # 3D bucket, remaining 15h (<= 18h lead) -> NEAR_OVERDUE
    o3d = classify_pending_order_aging(
        paid_at=now - timedelta(hours=57),
        promise_latest_ship_at=now + timedelta(hours=15),
        now=now,
    )
    assert o3d.sla_bucket == "3D"
    assert o3d.urge_status == "NEAR_OVERDUE"
    assert o3d.needs_alert is True

    # 7D bucket, remaining 50h (> 24h lead) -> NORMAL (zero false alarm!)
    o7d = classify_pending_order_aging(
        paid_at=now - timedelta(hours=118),
        promise_latest_ship_at=now + timedelta(hours=50),
        now=now,
    )
    assert o7d.sla_bucket == "7D"
    assert o7d.urge_status == "NORMAL"
    assert o7d.needs_alert is False

    # Already past deadline -> OVERDUE
    past = classify_pending_order_aging(
        paid_at=now - timedelta(hours=30),
        promise_latest_ship_at=now - timedelta(hours=1),
        now=now,
    )
    assert past.urge_status == "OVERDUE"
    assert past.needs_alert is True

    # Already URGED_SHIPPED stays handled (no re-alert)
    done = classify_pending_order_aging(
        paid_at=now - timedelta(hours=30),
        promise_latest_ship_at=now - timedelta(hours=1),
        now=now,
        current_urge_status="URGED_SHIPPED",
    )
    assert done.urge_status == "URGED_SHIPPED"
    assert done.needs_alert is False
