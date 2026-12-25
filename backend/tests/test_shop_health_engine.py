"""Unit tests for DEV-027 pure-Decimal shop health engine & 10s AI timeout breaker."""

from __future__ import annotations

import asyncio
from datetime import datetime
from decimal import Decimal

import pytest

from app.ai_engine.shop_health_advisor import (
    generate_return_joint_review_advice,
    generate_traffic_attribution_summary,
)
from app.core.config import Settings
from app.core.logging import SHANGHAI_TZ
from app.rules.shop_health_engine import (
    Chk009Thresholds,
    Chk010Thresholds,
    evaluate_return_batch_anomaly,
    evaluate_traffic_anomaly,
    is_past_report_cutoff,
    parse_chk009_params,
    parse_chk010_params,
    parse_chk048_params,
)


@pytest.mark.unit
def test_parse_dynamic_thresholds_and_cutoff() -> None:
    """Verify dynamic parsing of CHK-009, CHK-010, CHK-048 params & 18:00 Shanghai cutoff."""
    t009 = parse_chk009_params({"min_uv_sample": 120, "uv_fluct_pct": "28.5", "cvr_drop_pct": 20})
    assert t009 == Chk009Thresholds(
        min_uv_sample=120,
        uv_fluct_pct=Decimal("28.50"),
        cvr_drop_pct=Decimal("20.00"),
    )

    t010 = parse_chk010_params(
        {
            "min_order_sample": 25,
            "max_refund_rate_pct": 40,
            "max_return_rate_pct": 52.5,
            "max_quality_return_pct": 7.5,
        }
    )
    assert t010 == Chk010Thresholds(
        min_order_sample=25,
        max_refund_rate_pct=Decimal("40.00"),
        max_return_rate_pct=Decimal("52.50"),
        max_quality_return_pct=Decimal("7.50"),
    )

    t048 = parse_chk048_params({"report_deadline_hhmm": "17:30", "abnormal_defect_qty_threshold": 30})
    assert t048.report_deadline_hhmm == "17:30"
    assert t048.abnormal_defect_qty_threshold == 30

    assert is_past_report_cutoff(datetime(2026, 12, 25, 17, 59, tzinfo=SHANGHAI_TZ), "18:00") is False
    assert is_past_report_cutoff(datetime(2026, 12, 25, 18, 0, tzinfo=SHANGHAI_TZ), "18:00") is True
    assert is_past_report_cutoff(datetime(2026, 12, 25, 18, 5, tzinfo=SHANGHAI_TZ), "18:00") is True


@pytest.mark.unit
def test_traffic_anomaly_tc025_small_sample_promo_and_zero_div() -> None:
    """TC-025 UV drop (-46.67%), CVR drop, small-sample suppression, promo surge & zero-div."""
    # TC-025 SPU D: UV 1500 -> 800 (-46.67%) & CVR 3.50% -> 2.10% (-40.00%)
    out_d = evaluate_traffic_anomaly(
        current_uv=800,
        baseline_7d_uv=Decimal("1500"),
        current_cvr_pct=Decimal("2.10"),
        baseline_7d_cvr_pct=Decimal("3.50"),
    )
    assert out_d.sample_skipped is False
    assert out_d.is_anomalous is True
    assert out_d.uv_7d_change_pct == Decimal("-46.67")
    assert out_d.cvr_7d_change_pct == Decimal("-40.00")
    assert len(out_d.anomaly_reasons) == 2

    # Small sample UV < 100 must NEVER fire noise alert
    out_small = evaluate_traffic_anomaly(
        current_uv=50,
        baseline_7d_uv=Decimal("200"),
        current_cvr_pct=Decimal("0.50"),
        baseline_7d_cvr_pct=Decimal("5.00"),
    )
    assert out_small.sample_skipped is True
    assert out_small.is_anomalous is False
    assert out_small.anomaly_reasons == ()

    # Promo calendar day suppresses positive UV spike, but still catches CVR crash
    out_promo_ok = evaluate_traffic_anomaly(
        current_uv=3000,
        baseline_7d_uv=Decimal("1000"),
        current_cvr_pct=Decimal("3.20"),
        baseline_7d_cvr_pct=Decimal("3.50"),
        is_promo_calendar_day=True,
    )
    assert out_promo_ok.uv_7d_change_pct == Decimal("200.00")
    assert out_promo_ok.is_anomalous is False

    # Zero-division safety + derived CVR from paid_buyers/uv
    out_zero = evaluate_traffic_anomaly(
        current_uv=0,
        baseline_7d_uv=Decimal("0"),
        current_paid_buyers=5,
        baseline_7d_cvr_pct=Decimal("0"),
    )
    assert out_zero.uv_7d_change_pct == Decimal("0.00")
    assert out_zero.current_cvr_pct == Decimal("0.00")
    assert out_zero.cvr_7d_change_pct == Decimal("0.00")
    assert out_zero.sample_skipped is True


@pytest.mark.unit
def test_return_batch_anomaly_tc025_small_sample_and_zero_div() -> None:
    """TC-025 62% return rate (>55%), quality return (>8%), small-sample guard & zero-div."""
    out_e = evaluate_return_batch_anomaly(
        paid_orders_7d=120,
        refund_orders_7d=66,
        shipped_orders_7d=100,
        return_orders_7d=62,
        quality_return_orders_7d=12,
        raw_return_reasons=[
            ("尺码偏小", 35, None),
            ("色差", 15, None),
            ("开线质量问题", 12, None),
            ("其他", 2, None),
        ],
    )
    assert out_e.sample_skipped is False
    assert out_e.is_anomalous is True
    assert out_e.refund_rate_7d == Decimal("55.00")
    assert out_e.return_rate_7d == Decimal("62.00")
    assert out_e.quality_return_rate_7d == Decimal("12.00")
    assert len(out_e.anomaly_reasons) == 3
    assert len(out_e.top_return_reasons) == 3
    assert out_e.top_return_reasons[0].reason_label == "尺码偏小"
    assert out_e.top_return_reasons[0].ratio_pct == Decimal("56.45")

    # Small sample (<20 orders) must NEVER trigger CHK-010
    out_small = evaluate_return_batch_anomaly(
        paid_orders_7d=12,
        refund_orders_7d=10,
        shipped_orders_7d=10,
        return_orders_7d=8,
        quality_return_orders_7d=5,
    )
    assert out_small.sample_skipped is True
    assert out_small.is_anomalous is False

    # Zero-division safety
    out_zero = evaluate_return_batch_anomaly(
        paid_orders_7d=0,
        refund_orders_7d=0,
        shipped_orders_7d=0,
        return_orders_7d=0,
    )
    assert out_zero.refund_rate_7d == Decimal("0.00")
    assert out_zero.return_rate_7d == Decimal("0.00")
    assert out_zero.quality_return_rate_7d == Decimal("0.00")
    assert out_zero.sample_skipped is True


@pytest.mark.unit
async def test_shop_health_ai_timeout_circuit_breaker() -> None:
    """Verify strict AI timeout breaker degrades cleanly to rule-based manual summary."""
    fast_timeout_settings = Settings(AI_ENGINE_TIMEOUT_SEC=1)

    async def _slow_llm(_prompt: str) -> str:
        await asyncio.sleep(2.5)
        return "too late"

    async def _fast_llm(_prompt: str) -> str:
        return "AI诊断：近48h调价导致转化承压，建议核查竞品价格带。"

    t_out = evaluate_traffic_anomaly(
        current_uv=800,
        baseline_7d_uv=Decimal("1500"),
        current_cvr_pct=Decimal("2.00"),
        baseline_7d_cvr_pct=Decimal("3.50"),
    )
    text_deg, degraded = await generate_traffic_attribution_summary(
        spu_code="SPU-TEST-01",
        spu_name="法式连衣裙",
        channel_code="TMALL",
        outcome=t_out,
        clue_summaries=["近48h发生调价+100.00元"],
        settings=fast_timeout_settings,
        llm_callable=_slow_llm,
    )
    assert degraded is True
    assert "熔断降级" in text_deg
    assert "SPU-TEST-01" in text_deg

    text_ok, degraded_ok = await generate_traffic_attribution_summary(
        spu_code="SPU-TEST-01",
        spu_name="法式连衣裙",
        channel_code="TMALL",
        outcome=t_out,
        clue_summaries=["近48h发生调价+100.00元"],
        settings=fast_timeout_settings,
        llm_callable=_fast_llm,
    )
    assert degraded_ok is False
    assert "AI诊断" in text_ok

    r_out = evaluate_return_batch_anomaly(
        paid_orders_7d=100,
        refund_orders_7d=60,
        shipped_orders_7d=100,
        return_orders_7d=62,
        quality_return_orders_7d=12,
    )
    ret_deg, r_degraded = await generate_return_joint_review_advice(
        spu_code="SPU-TEST-02",
        spu_name="真丝衬衫",
        channel_code="DOUYIN",
        outcome=r_out,
        related_po_nos=["PO-1210"],
        settings=fast_timeout_settings,
        llm_callable=_slow_llm,
    )
    assert r_degraded is True
    assert "PO-1210" in ret_deg
    assert "熔断降级" in ret_deg
