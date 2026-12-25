"""Unit tests for DEV-029 CS compliance scanner, defect engine, MoM stats & 10s AI timeout breaker."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.ai_engine.cs_script_advisor import (
    generate_product_qa_draft,
    polish_complaint_three_part_script,
)
from app.core.config import Settings
from app.rules.cs_qc_engine import (
    Chk036Thresholds,
    compute_monthly_comparison_summary,
    evaluate_defect_record,
    parse_chk036_params,
    prev_year_month,
    scan_forbidden_promise_words,
)


@pytest.mark.unit
def test_forbidden_promise_scanner_and_chk036_params() -> None:
    """TC-013: absolute promise words caught; CHK-036 dynamic threshold parsing & month math."""
    hits = scan_forbidden_promise_words("这款羊毛衫绝对不缩水且永不起球，假一赔十！")
    assert "绝对不缩水" in hits
    assert "永不起球" in hits
    assert "假一赔十" in hits
    assert scan_forbidden_promise_words("建议低温轻柔手洗并自然阴干，可有效减少缩水风险。") == ()

    t = parse_chk036_params({"min_defect_qty": 8, "min_defect_rate_pct": "4.5"})
    assert t == Chk036Thresholds(min_defect_qty=8, min_defect_rate_pct=Decimal("4.50"))
    assert parse_chk036_params({}) == Chk036Thresholds(
        min_defect_qty=5, min_defect_rate_pct=Decimal("3.00")
    )

    assert prev_year_month("2026-12") == "2026-11"
    assert prev_year_month("2026-01") == "2025-12"


@pytest.mark.unit
def test_defect_evaluation_and_monthly_comparison_zero_div() -> None:
    """TC-029: pure-Decimal defect rate, CHK-036 trigger, zero-div safety & MoM summary."""
    # TC-029: SPU-052 侧缝开线 14/270 = 5.19% vs prev 5.80% -> IMPROVED (-0.61pp), triggers CHK-036
    out = evaluate_defect_record(
        defect_qty=14,
        shipped_qty=270,
        issue_theme_tag="侧缝开线",
        prev_defect_rate_pct=Decimal("5.80"),
        has_approved_script=False,
    )
    assert out.curr_defect_rate_pct == Decimal("5.19")
    assert out.delta_pp == Decimal("-0.61")
    assert out.trend == "IMPROVED"
    assert out.is_major_defect is True
    assert out.is_high_freq is True
    assert out.is_repeated_prev_month is True
    assert out.needs_chk036_dual_loop is True

    # Low non-major defect below threshold does NOT fire CHK-036
    out_low = evaluate_defect_record(
        defect_qty=2,
        shipped_qty=200,
        issue_theme_tag="线头轻微",
        prev_defect_rate_pct=None,
        has_approved_script=False,
    )
    assert out_low.curr_defect_rate_pct == Decimal("1.00")
    assert out_low.is_high_freq is False
    assert out_low.needs_chk036_dual_loop is False

    # Zero-division safe
    out_zero = evaluate_defect_record(
        defect_qty=0,
        shipped_qty=0,
        issue_theme_tag="轻微褶皱",
    )
    assert out_zero.curr_defect_rate_pct == Decimal("0.00")
    assert out_zero.needs_chk036_dual_loop is False

    # MoM aggregate summary (empty & populated)
    empty_agg = compute_monthly_comparison_summary([])
    assert empty_agg.spu_cnt == 0
    assert empty_agg.avg_curr_defect_rate_pct == Decimal("0.00")

    agg = compute_monthly_comparison_summary(
        [
            (Decimal("5.19"), Decimal("5.80"), "IMPROVED"),
            (Decimal("4.20"), Decimal("3.00"), "WORSENED"),
        ]
    )
    assert agg.spu_cnt == 2
    assert agg.improved_cnt == 1
    assert agg.worsened_cnt == 1
    assert agg.avg_curr_defect_rate_pct == Decimal("4.70")
    assert agg.avg_prev_defect_rate_pct == Decimal("4.40")
    assert agg.avg_delta_pp == Decimal("0.30")


@pytest.mark.unit
async def test_cs_ai_advisors_timeout_circuit_breaker() -> None:
    """Verify 10s AI timeout breaker degrades both QA draft & 3-part complaint polish cleanly."""
    fast_cfg = Settings(AI_ENGINE_TIMEOUT_SEC=1)

    async def _slow_llm(_prompt: str) -> str:
        await asyncio.sleep(2.5)
        return "too late"

    async def _json_llm(_prompt: str) -> str:
        return (
            '{"empathy_part":"亲非常抱歉给您带来不便",'
            '"explanation_part":"已反馈品控复核缝线工艺",'
            '"solution_part":"立即为您安排优先换新并赠送护理袋"}'
        )

    qa_deg, deg1 = await generate_product_qa_draft(
        spu_code="SPU-088",
        spu_name="法式真丝衬衫",
        issue_theme_tag="高温熨烫保养",
        question_text="能否用蒸汽挂烫机高温熨烫？",
        fabric_summary="主面料：桑蚕丝 100.0%",
        exec_standard="GB/T 2660-2017",
        safety_category="B",
        wash_care="低温垫布熨烫，切勿高温直熨",
        settings=fast_cfg,
        llm_callable=_slow_llm,
    )
    assert deg1 is True
    assert "熔断降级" in qa_deg
    assert scan_forbidden_promise_words(qa_deg) == ()

    sc_deg, deg2 = await polish_complaint_three_part_script(
        spu_code="SPU-052",
        issue_theme_tag="侧缝开线",
        masked_complaint_text="收到后发现侧缝开线，手机138****8888",
        settings=fast_cfg,
        llm_callable=_slow_llm,
    )
    assert deg2 is True
    assert "熔断降级" in sc_deg.full_draft
    assert sc_deg.empathy_part and sc_deg.explanation_part and sc_deg.solution_part

    sc_ok, deg3 = await polish_complaint_three_part_script(
        spu_code="SPU-052",
        issue_theme_tag="侧缝开线",
        masked_complaint_text="收到后发现侧缝开线",
        settings=fast_cfg,
        llm_callable=_json_llm,
    )
    assert deg3 is False
    assert "优先换新" in sc_ok.solution_part
