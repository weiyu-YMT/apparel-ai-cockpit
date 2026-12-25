"""Unit tests for DEV-032 pure-Decimal competitor report, review benchmark & knowledge engine."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.rules.competitor_and_knowledge_engine import (
    CANONICAL_COMPETITOR_BRANDS,
    RawCompetitorObs,
    build_five_competitor_report,
    compute_competitor_review_benchmark,
    normalize_competitor_brand,
    normalize_knowledge_category,
    parse_chk005_thresholds,
    parse_chk014_thresholds,
)
from app.rules.ops_insight_engine import MaskedReviewRecord, cluster_masked_reviews


@pytest.mark.unit
def test_five_competitor_whitelist_normalization_and_anti_hallucination() -> None:
    """TC-006 core: 4 collected shops + 1 missing shop (moco) -> NOT_COLLECTED, zero hallucination."""
    assert normalize_competitor_brand("JNBY") == ("JNBY", "JNBY官方旗舰店")
    assert normalize_competitor_brand("mo&co") == ("moco", "moco官方旗舰店")
    assert normalize_competitor_brand("致知") == ("致知", "致知服饰旗舰店")
    assert normalize_competitor_brand("非白名单杂牌店") is None

    obs = [
        RawCompetitorObs(
            record_id="REC-JNBY-1",
            brand_code="JNBY",
            shop_name="JNBY官方旗舰店",
            new_spu_cnt=18,
            avg_price=Decimal("899.00"),
            price_band="699-1299",
            top_hot_sales_qty=1400,
            promo_mechanism="满300减50",
            negative_keywords=("偏大", "易皱"),
            observation_note="风衣热卖",
            collected_at="2026-12-26T09:00:00+08:00",
        ),
        RawCompetitorObs(
            record_id="REC-AP-1",
            brand_code="AP",
            shop_name="AP官方旗舰店",
            new_spu_cnt=12,
            avg_price=Decimal("1180.00"),
            price_band="899-1699",
            top_hot_sales_qty=860,
            promo_mechanism="新品9折",
            negative_keywords=("袖长偏长",),
            observation_note="",
            collected_at="2026-12-26T09:05:00+08:00",
        ),
        RawCompetitorObs(
            record_id="REC-ZZ-1",
            brand_code="致知",
            shop_name="致知服饰旗舰店",
            new_spu_cnt=9,
            avg_price=Decimal("760.00"),
            price_band="599-1099",
            top_hot_sales_qty=950,
            promo_mechanism="直播满赠",
            negative_keywords=("发货慢",),
            observation_note="",
            collected_at="2026-12-26T09:10:00+08:00",
        ),
        RawCompetitorObs(
            record_id="REC-MM-1",
            brand_code="麦檬",
            shop_name="麦檬官方旗舰店",
            new_spu_cnt=15,
            avg_price=Decimal("680.00"),
            price_band="499-899",
            top_hot_sales_qty=1100,
            promo_mechanism="2件88折",
            negative_keywords=("色差",),
            observation_note="",
            collected_at="2026-12-26T09:15:00+08:00",
        ),
    ]

    built = build_five_competitor_report(obs, CANONICAL_COMPETITOR_BRANDS)
    assert len(built.whitelist_shops) == 5
    assert len(built.covered_shops) == 4
    assert built.missing_shops == ("moco官方旗舰店",)
    assert len(built.matrix) == 5

    by_shop = {m.shop_name: m for m in built.matrix}
    moco = by_shop["moco官方旗舰店"]
    assert moco.collection_status == "NOT_COLLECTED"
    assert "未采集" in moco.status_label
    assert moco.new_spu_cnt is None
    assert moco.avg_price is None
    assert moco.top_hot_sales_qty is None
    assert moco.insights == ()
    assert moco.source_record_ids == ()

    for shop in built.covered_shops:
        row = by_shop[shop]
        assert row.collection_status == "COLLECTED"
        assert len(row.source_record_ids) >= 1
        assert len(row.insights) >= 1
        for ins in row.insights:
            assert len(ins.source_record_ids) >= 1

    assert len(built.suggestions) >= 3
    for sug in built.suggestions:
        assert len(sug.source_record_ids) >= 1
        assert "moco官方旗舰店" not in sug.target_shop_names


@pytest.mark.unit
def test_competitor_review_benchmark_pure_decimal_self_only_pain_and_sample_guard() -> None:
    """REQ-033 / TC-026: 16% vs 4% workmanship pain triggers self-only alert; <20 sample guarded."""

    def _make_batch(total: int, bad_zipper_cnt: int, prefix: str) -> list[MaskedReviewRecord]:
        out: list[MaskedReviewRecord] = []
        for i in range(total):
            if i < bad_zipper_cnt:
                out.append(
                    MaskedReviewRecord(
                        review_id=f"{prefix}-{i}",
                        channel_code="TMALL",
                        rating=1,
                        buyer_nick_masked="买***",
                        content_masked="拉链卡顿做工粗糙还有线头开线，很失望",
                        pii_redacted_types=(),
                        reviewed_at="2026-12-26T10:00:00+08:00",
                    )
                )
            else:
                out.append(
                    MaskedReviewRecord(
                        review_id=f"{prefix}-{i}",
                        channel_code="DOUYIN",
                        rating=5,
                        buyer_nick_masked="买***",
                        content_masked="版型显瘦面料柔软舒服，非常喜欢！",
                        pii_redacted_types=(),
                        reviewed_at="2026-12-26T10:00:00+08:00",
                    )
                )
        return out

    self_c = cluster_masked_reviews(_make_batch(25, 4, "S"))  # 4/25 = 16.00%
    comp_c = cluster_masked_reviews(_make_batch(25, 1, "C"))  # 1/25 = 4.00%
    ev = compute_competitor_review_benchmark(self_c, comp_c)

    assert ev.sample_size_insufficient is False
    assert len(ev.self_only_pain_points) == 1
    pain = ev.self_only_pain_points[0]
    assert pain.theme_code == "WORKMANSHIP"
    assert pain.self_neg_rate_pct == Decimal("16.00")
    assert pain.comp_neg_rate_pct == Decimal("4.00")
    assert pain.diff_pp == Decimal("12.00")
    assert pain.ratio_vs_competitor == Decimal("4.00")
    assert len(pain.self_evidence_quotes) >= 2

    # Sample-size guard (<20 reviews -> no pain-point trigger)
    small_self = cluster_masked_reviews(_make_batch(10, 3, "SS"))
    small_comp = cluster_masked_reviews(_make_batch(10, 0, "SC"))
    ev_small = compute_competitor_review_benchmark(small_self, small_comp)
    assert ev_small.sample_size_insufficient is True
    assert ev_small.self_only_pain_points == ()


@pytest.mark.unit
def test_knowledge_category_and_dynamic_threshold_parsers() -> None:
    """Verify category alias mapping & dynamic CHK-005 / CHK-014 threshold parsers."""
    assert normalize_knowledge_category("SOP_REVIEW") == ("SOP_REVIEW", "KNOWLEDGE_SOP")
    assert normalize_knowledge_category("KNOWLEDGE_SOP") == ("SOP_REVIEW", "KNOWLEDGE_SOP")
    assert normalize_knowledge_category("WEEKLY_SELLING_POINT") == (
        "WEEKLY_SELLING_POINT",
        "WEEKLY_NEW_SELLING_PT",
    )
    assert normalize_knowledge_category("AI_PROMPT_TEMPLATE") == (
        "AI_PROMPT_TEMPLATE",
        "AI_PROMPT_TEMPLATE",
    )
    assert normalize_knowledge_category("INVALID_CAT") is None

    assert parse_chk005_thresholds(
        {
            "min_sample_size": 30,
            "min_self_neg_rate_pct": "12.50",
            "min_ratio_vs_competitor": "2.5",
        }
    ) == (
        30,
        Decimal("12.50"),
        Decimal("2.50"),
    )
    assert parse_chk014_thresholds({"window_days": 14, "min_repeat_cnt": 5}) == (14, 5)
