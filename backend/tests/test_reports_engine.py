"""Pure unit tests for DEV-022 calculation engines & 10s AI circuit breaker (TC-005 / TC-007)."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.ai_engine.report_advisor import (
    generate_ad_roi_advice_draft,
    generate_sales_diagnosis_draft,
)
from app.core.config import Settings
from app.rules.reports_engine import (
    DEFAULT_ROI_TARGETS,
    AdPlatformRawInput,
    calc_ad_platform_metrics,
    calc_sales_channel_metric,
)


@pytest.mark.unit
def test_tc005_sales_metric_pure_decimal_and_zero_target_guard() -> None:
    """TC-005: TMALL net=80000/100000->80.00% gap=20000.00; XHS target=0->None & NO_TARGET."""
    tmall = calc_sales_channel_metric(
        channel_code="TMALL",
        target_amt=Decimal("100000.00"),
        gross_gmv_amt=Decimal("95000.00"),
        refund_amt=Decimal("15000.00"),
    )
    assert tmall.net_sales_amt == Decimal("80000.00")
    assert tmall.completion_rate == Decimal("80.00")
    assert tmall.gap_amount == Decimal("20000.00")
    assert tmall.excess_amount == Decimal("0.00")
    assert tmall.status_tag == "NORMAL"

    xhs = calc_sales_channel_metric(
        channel_code="XIAOHONGSHU",
        target_amt=Decimal("0.00"),
        gross_gmv_amt=Decimal("8000.00"),
        refund_amt=Decimal("0.00"),
    )
    assert xhs.net_sales_amt == Decimal("8000.00")
    assert xhs.completion_rate is None
    assert xhs.gap_amount == Decimal("0.00")
    assert xhs.excess_amount == Decimal("0.00")
    assert xhs.status_tag == "NO_TARGET"

    douyin = calc_sales_channel_metric(
        channel_code="DOUYIN",
        target_amt=Decimal("100000.00"),
        gross_gmv_amt=Decimal("130000.00"),
        refund_amt=Decimal("10000.00"),
    )
    assert douyin.net_sales_amt == Decimal("120000.00")
    assert douyin.completion_rate == Decimal("120.00")
    assert douyin.gap_amount == Decimal("0.00")
    assert douyin.excess_amount == Decimal("20000.00")
    assert douyin.status_tag == "EXCEEDED"

    critical = calc_sales_channel_metric(
        channel_code="WECHAT_VIDEO",
        target_amt=Decimal("50000.00"),
        gross_gmv_amt=Decimal("25000.00"),
        refund_amt=Decimal("5000.00"),
    )
    assert critical.completion_rate == Decimal("40.00")
    assert critical.gap_amount == Decimal("30000.00")
    assert critical.status_tag == "CRITICAL"


@pytest.mark.unit
def test_tc007_ad_roi_funnel_precision_and_zero_div_boundaries() -> None:
    """Spec 01 §7.4 #3 & TC-007: Qianchuan 36.20, Zhitongche 12.00(-3.00), zero-conv & no-spend."""
    outcomes = calc_ad_platform_metrics(
        {
            "QIANCHUAN_CARD": AdPlatformRawInput(
                platform_code="QIANCHUAN_CARD",
                cost=Decimal("5000.00"),
                gmv=Decimal("181000.00"),
                impressions=260000,
                clicks=10400,
                paid_orders=145,
            ),
            "ZHITONGCHE": AdPlatformRawInput(
                platform_code="ZHITONGCHE",
                cost=Decimal("10000.00"),
                gmv=Decimal("120000.00"),
                impressions=200000,
                clicks=3000,
                paid_orders=90,
            ),
            "YINLI_MOFANG": AdPlatformRawInput(
                platform_code="YINLI_MOFANG",
                cost=Decimal("800.00"),
                gmv=Decimal("0.00"),
                impressions=20000,
                clicks=600,
                paid_orders=0,
            ),
            "WECHAT_HEAT": AdPlatformRawInput(
                platform_code="WECHAT_HEAT",
                cost=Decimal("0.00"),
                gmv=Decimal("0.00"),
                impressions=0,
                clicks=0,
                paid_orders=0,
            ),
        },
        DEFAULT_ROI_TARGETS,
    )
    by_code = {o.platform_code: o for o in outcomes}

    qc = by_code["QIANCHUAN_CARD"]
    assert qc.actual_roi == Decimal("36.20")
    assert qc.target_roi == Decimal("35.00")
    assert qc.roi_diff == Decimal("1.20")
    assert qc.is_below_target is False
    assert qc.is_zero_conversion is False
    assert qc.ctr == Decimal("4.00")
    assert qc.cvr == Decimal("1.39")
    assert qc.funnel_issue_tag == "HEALTHY"

    ztc = by_code["ZHITONGCHE"]
    assert ztc.actual_roi == Decimal("12.00")
    assert ztc.target_roi == Decimal("15.00")
    assert ztc.roi_diff == Decimal("-3.00")
    assert ztc.is_below_target is True
    assert ztc.ctr == Decimal("1.50")
    assert ztc.cvr == Decimal("3.00")
    assert ztc.funnel_issue_tag == "LOW_CTR_CREATIVE"

    yl = by_code["YINLI_MOFANG"]
    assert yl.actual_roi == Decimal("0.00")
    assert yl.is_below_target is True
    assert yl.is_zero_conversion is True
    assert yl.funnel_issue_tag == "ZERO_CONVERSION"

    wx = by_code["WECHAT_HEAT"]
    assert wx.actual_roi is None
    assert wx.roi_diff is None
    assert wx.ctr is None
    assert wx.cvr is None
    assert wx.is_below_target is False
    assert wx.funnel_issue_tag == "NO_SPEND"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_ai_report_advisor_10s_circuit_breaker_degrades_gracefully() -> None:
    """When LLM callable exceeds AI_ENGINE_TIMEOUT_SEC, circuit breaker degrades cleanly."""

    async def _slow_llm(_prompt: str) -> str:
        await asyncio.sleep(2.0)
        return "should never return"

    fast_cfg = Settings(AI_ENGINE_TIMEOUT_SEC=1)
    channels = [
        calc_sales_channel_metric(
            channel_code="TMALL",
            target_amt=Decimal("100000.00"),
            gross_gmv_amt=Decimal("95000.00"),
            refund_amt=Decimal("15000.00"),
        )
    ]
    ad_metrics = calc_ad_platform_metrics(
        {
            "ZHITONGCHE": AdPlatformRawInput(
                platform_code="ZHITONGCHE",
                cost=Decimal("10000.00"),
                gmv=Decimal("120000.00"),
                impressions=100000,
                clicks=2000,
                paid_orders=10,
            )
        },
        DEFAULT_ROI_TARGETS,
    )

    (draft, degraded), (advice, ad_degraded) = await asyncio.gather(
        generate_sales_diagnosis_draft(
            period_code="2026-12-25",
            channels=channels,
            total_net=Decimal("80000.00"),
            total_target=Decimal("100000.00"),
            total_gap=Decimal("20000.00"),
            settings=fast_cfg,
            llm_callable=_slow_llm,
        ),
        generate_ad_roi_advice_draft(
            period_code="2026-W52",
            metrics=ad_metrics,
            target_confirmed_by_gm=False,
            settings=fast_cfg,
            llm_callable=_slow_llm,
        ),
    )
    assert degraded is True
    assert "熔断降级" in draft
    assert "天猫" in draft
    assert ad_degraded is True
    assert "熔断降级" in advice
    assert "待总经理确认" in advice
    assert "直通车" in advice
