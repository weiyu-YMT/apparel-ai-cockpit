"""Unit tests for DEV-028 buyer PII masking, pure-Decimal review clustering, AI timeout & CHK-013."""

from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest

from app.ai_engine.review_cluster_advisor import generate_selling_point_demand_advice
from app.core.config import Settings
from app.core.pii_masking import contains_raw_pii, mask_buyer_nickname, mask_pii_text
from app.rules.ops_insight_engine import (
    MaskedReviewRecord,
    cluster_masked_reviews,
    count_meaningful_chars,
    evaluate_work_progress_tasks,
    parse_chk013_params,
)


@pytest.mark.unit
def test_pii_masking_covers_phone_id_wechat_address_and_nickname() -> None:
    """Redline #1 / RULE-036: 100% buyer PII masked cleanly with zero raw leakage."""
    raw = (
        "面料非常舒服，联系我手机13812348888或139-8765-4321，座机0571-88886666，"
        "身份证330106199508123456，微信号alice_wx99，寄到浙江省杭州市西湖区文三路99号阳光小区3栋2单元501室。"
    )
    res = mask_pii_text(raw)
    assert res.masked_phone_cnt == 3
    assert res.masked_id_cnt == 1
    assert res.masked_wechat_cnt == 1
    assert res.masked_address_cnt >= 1
    assert "138****8888" in res.masked_text
    assert "139****4321" in res.masked_text
    assert "3301**********3456" in res.masked_text
    assert "[联系方式已脱敏]" in res.masked_text
    assert "[详细地址已脱敏]" in res.masked_text
    for leaked in ("13812348888", "8765-4321", "88886666", "19950812", "alice_wx99", "文三路99号", "501室"):
        assert leaked not in res.masked_text
    assert contains_raw_pii(res.masked_text) is False

    assert mask_buyer_nickname("张小明123") == ("张***3", True)
    assert mask_buyer_nickname("李四") == ("李**", True)
    assert mask_buyer_nickname("13812348888") == ("138****8888", True)
    assert mask_buyer_nickname("") == ("匿名买家", False)


@pytest.mark.unit
def test_review_clustering_pure_decimal_and_zero_div() -> None:
    """Verify 3-channel clustering, pure-Decimal ratios, selling points vs pain points & zero-div."""
    empty_out = cluster_masked_reviews([])
    assert empty_out.total_reviews_cnt == 0
    assert empty_out.positive_rate_pct == Decimal("0.00")
    assert empty_out.negative_rate_pct == Decimal("0.00")

    samples = [
        MaskedReviewRecord(
            review_id="R1",
            channel_code="DOUYIN",
            rating=5,
            buyer_nick_masked="张***3",
            content_masked="版型特别显瘦垂感很好，面料柔软透气无色差！",
            pii_redacted_types=("NICKNAME",),
            reviewed_at="2026-12-25T10:00:00+08:00",
        ),
        MaskedReviewRecord(
            review_id="R2",
            channel_code="TMALL",
            rating=5,
            buyer_nick_masked="李**",
            content_masked="颜色显白高级感满满，版型剪裁修身，性价比很高！",
            pii_redacted_types=("NICKNAME",),
            reviewed_at="2026-12-25T11:00:00+08:00",
        ),
        MaskedReviewRecord(
            review_id="R3",
            channel_code="WECHAT_VIDEO",
            rating=2,
            buyer_nick_masked="王***8",
            content_masked="拉链卡顿而且袖口开线，尺码偏小一码，准备退货。",
            pii_redacted_types=("NICKNAME", "PHONE"),
            reviewed_at="2026-12-25T12:00:00+08:00",
        ),
    ]
    out = cluster_masked_reviews(samples)
    assert out.total_reviews_cnt == 3
    assert out.positive_cnt == 2
    assert out.negative_cnt == 1
    assert out.positive_rate_pct == Decimal("66.67")
    assert out.negative_rate_pct == Decimal("33.33")
    assert any(s.theme_label == "版型剪裁" and s.mention_cnt == 2 for s in out.selling_points)
    assert any(p.theme_label == "细节做工" for p in out.buyer_pain_points)
    assert any(p.theme_label == "尺码准度" for p in out.buyer_pain_points)


@pytest.mark.unit
async def test_review_cluster_ai_timeout_circuit_breaker() -> None:
    """Verify strict AI timeout breaker degrades cleanly to deterministic lexicon summary."""
    fast_cfg = Settings(AI_ENGINE_TIMEOUT_SEC=1)

    async def _slow_llm(_prompt: str) -> str:
        await asyncio.sleep(2.5)
        return "too late"

    async def _ok_llm(_prompt: str) -> str:
        return "AI清单：主推版型显瘦卖点，详情页补充尺码建议并排查拉链品控。"

    out = cluster_masked_reviews(
        [
            MaskedReviewRecord(
                review_id="R1",
                channel_code="DOUYIN",
                rating=5,
                buyer_nick_masked="张***3",
                content_masked="版型显瘦垂感好",
                pii_redacted_types=("NICKNAME",),
                reviewed_at="2026-12-25T10:00:00+08:00",
            )
        ]
    )
    deg_text, degraded = await generate_selling_point_demand_advice(
        spu_code="SPU-REV-01",
        spu_name="法式连衣裙",
        channels_covered=["DOUYIN"],
        outcome=out,
        settings=fast_cfg,
        llm_callable=_slow_llm,
    )
    assert degraded is True
    assert "熔断降级" in deg_text
    assert "SPU-REV-01" in deg_text

    ok_text, degraded_ok = await generate_selling_point_demand_advice(
        spu_code="SPU-REV-01",
        spu_name="法式连衣裙",
        channels_covered=["DOUYIN"],
        outcome=out,
        settings=fast_cfg,
        llm_callable=_ok_llm,
    )
    assert degraded_ok is False
    assert "AI清单" in ok_text


@pytest.mark.unit
def test_work_progress_chk013_char_counter_and_completion_rate() -> None:
    """REQ-043 / CHK-013: space-padded short reasons caught, >=10 non-whitespace chars valid."""
    assert parse_chk013_params({"min_reason_len": 12}).min_reason_len == 12
    assert parse_chk013_params({}).min_reason_len == 10
    assert count_meaningful_chars("  因 货 期 延 误  ") == 5

    eval_res = evaluate_work_progress_tasks(
        [
            {"task_title": "完成双12主图更新", "completion_status": "COMPLETED"},
            {
                "task_title": "推进天猫短视频种草",
                "completion_status": "UNFINISHED",
                "unfinished_reason": "   还没来得及做   ",
            },
            {
                "task_title": "完成抖音达人坑位对接",
                "completion_status": "DELAYED",
                "unfinished_reason": "上游样衣物流延误2天导致达人寄样推迟，预计下周二完成开播",
            },
        ],
        min_reason_len=10,
    )
    assert eval_res.total_tasks_cnt == 3
    assert eval_res.completed_tasks_cnt == 1
    assert eval_res.unfinished_tasks_cnt == 2
    assert eval_res.unexplained_unfinished_cnt == 1
    assert eval_res.completion_rate == Decimal("33.33")
    assert eval_res.tasks[1].unfinished_reason_char_cnt == 6
    assert eval_res.tasks[1].is_reason_valid is False
    assert eval_res.tasks[2].is_reason_valid is True

    empty_eval = evaluate_work_progress_tasks([], min_reason_len=10)
    assert empty_eval.completion_rate == Decimal("0.00")
