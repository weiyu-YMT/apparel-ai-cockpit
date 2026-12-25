"""Unit tests for apparel_standards (GB 18401 / GB/T 29862) & 10s OcrComplianceEngine."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.ai_engine.ocr_compliance import (
    HttpOcrProvider,
    OcrComplianceEngine,
    compare_ocr_with_entered_composition,
    parse_hangtag_composition_text,
)
from app.rules.apparel_standards import (
    validate_composition_and_title,
    validate_exec_standard_and_safety,
)


@pytest.mark.unit
def test_exec_standard_gb18401_matrix_deprecated_and_imported_rules() -> None:
    """REQ-010: GB 18401 safety matrix, deprecated std replacements, and IMPORTED customs gate."""
    # Valid DIRECT_SKIN + B + active standard
    ok = validate_exec_standard_and_safety(
        exec_standard="gb/t 2664-2017",
        safety_category="B",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
    )
    assert ok.passed is True
    assert ok.normalized_standard == "GB/T 2664-2017"

    # TC-009: DIRECT_SKIN cannot select C
    bad_skin = validate_exec_standard_and_safety(
        exec_standard="GB/T 2664-2017",
        safety_category="C",
        skin_contact_type="DIRECT_SKIN",
        origin_type="DOMESTIC",
    )
    assert bad_skin.passed is False
    assert any("C类" in v for v in bad_skin.violations)

    # INFANT requires A only
    bad_infant = validate_exec_standard_and_safety(
        exec_standard="GB 31701-2015",
        safety_category="B",
        skin_contact_type="INFANT",
        origin_type="DOMESTIC",
    )
    assert bad_infant.passed is False
    assert any("A类" in v for v in bad_infant.violations)

    # Deprecated standard blocked with replacement suggestion
    deprecated = validate_exec_standard_and_safety(
        exec_standard="GB/T 2664-2009",
        safety_category="B",
        skin_contact_type="NON_DIRECT",
        origin_type="DOMESTIC",
    )
    assert deprecated.passed is False
    assert deprecated.recommended_replacement == "GB/T 2664-2017"

    # IMPORTED requires customs_decl_url
    no_customs = validate_exec_standard_and_safety(
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        skin_contact_type="NON_DIRECT",
        origin_type="IMPORTED",
        customs_decl_url="",
    )
    assert no_customs.passed is False
    assert any("报关单" in v for v in no_customs.violations)

    with_customs = validate_exec_standard_and_safety(
        exec_standard="GB/T 2664-2017",
        safety_category="B",
        skin_contact_type="NON_DIRECT",
        origin_type="IMPORTED",
        customs_decl_url="https://oss/customs-088.pdf",
    )
    assert with_customs.passed is True


@pytest.mark.unit
def test_composition_decimal_100_sum_academic_names_and_title_antifraud() -> None:
    """REQ-011 / TC-010: Exact Decimal 100.0% sum, GB/T 29862 academic names & title checks."""
    valid_comp = [
        {
            "part": "面料",
            "fibers": [
                {"name": "绵羊毛", "pct": "85.0"},
                {"name": "桑蚕丝", "pct": "15.0"},
            ],
        },
        {
            "part": "里料",
            "fibers": [{"name": "聚酯纤维", "pct": "100.0"}],
        },
    ]
    res_ok = validate_composition_and_title(
        fabric_composition=valid_comp,
        standard_title="桑蚕丝绵羊毛双面呢大衣女2026秋冬新款",
    )
    assert res_ok.passed is True
    assert res_ok.forbidden_words_hit == []
    assert res_ok.unverified_material_words == []

    # Sum = 99.0% blocked
    res_99 = validate_composition_and_title(
        fabric_composition=[
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "84.0"}, {"name": "桑蚕丝", "pct": "15.0"}]}
        ],
        standard_title="桑蚕丝绵羊毛大衣",
    )
    assert res_99.passed is False
    assert any("99.0%" in v for v in res_99.violations)

    # Sum = 100.5% blocked
    res_1005 = validate_composition_and_title(
        fabric_composition=[
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.5"}, {"name": "桑蚕丝", "pct": "15.0"}]}
        ],
        standard_title="桑蚕丝绵羊毛大衣",
    )
    assert res_1005.passed is False
    assert any("100.5%" in v for v in res_1005.violations)

    # Colloquial fiber aliases rejected with academic guidance
    for colloquial, expected_hint in (("涤纶", "聚酯纤维"), ("冰丝", "粘纤"), ("天丝", "莱赛尔"), ("纯棉", "棉")):
        res_col = validate_composition_and_title(
            fabric_composition=[{"part": "面料", "fibers": [{"name": colloquial, "pct": "100.0"}]}],
            standard_title="秋冬修身通勤衬衫",
        )
        assert res_col.passed is False
        assert any(expected_hint in v for v in res_col.violations)

    # TC-010: Unverified cashmere / silk in title blocked
    res_fake_cashmere = validate_composition_and_title(
        fabric_composition=valid_comp,
        standard_title="奢华山羊绒双面呢大衣",
    )
    assert res_fake_cashmere.passed is False
    assert "山羊绒" in res_fake_cashmere.unverified_material_words

    # Exclusive 100% / 纯 claim when wool is only 85%
    res_fake_pure = validate_composition_and_title(
        fabric_composition=valid_comp,
        standard_title="纯羊毛双面呢大衣",
    )
    assert res_fake_pure.passed is False
    assert any("85.0%" in v for v in res_fake_pure.violations)

    # Advertising Law extreme words detected & cleaned in suggestion
    res_ad = validate_composition_and_title(
        fabric_composition=valid_comp,
        standard_title="全网销量第一最顶级桑蚕丝绵羊毛大衣",
    )
    assert res_ad.passed is False
    assert "全网销量第一" in res_ad.forbidden_words_hit
    assert "最顶级" in res_ad.forbidden_words_hit
    assert "全网销量第一" not in res_ad.normalized_title_suggestion


@pytest.mark.unit
async def test_ocr_compliance_engine_hangtag_parsing_diff_and_10s_timeout_fallback() -> None:
    """Verify hangtag OCR parsing, exact Decimal diff, HTTP provider & timeout circuit breaker."""
    parsed = parse_hangtag_composition_text("面料：绵羊毛85% 桑蚕丝15%\n里料：聚酯纤维100%")
    assert parsed == [
        {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "15.0"}]},
        {"part": "里料", "fibers": [{"name": "聚酯纤维", "pct": "100.0"}]},
    ]
    assert compare_ocr_with_entered_composition(parsed, parsed) == []

    diffs = compare_ocr_with_entered_composition(
        [{"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "100.0"}]}],
        [{"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "15.0"}]}],
    )
    assert len(diffs) >= 2

    # 1. Timeout > configured threshold degrades cleanly to manual checklist (never blocks)
    class _SlowOcrProvider:
        async def extract_text(self, _image_url: str) -> str:
            await asyncio.sleep(0.5)
            return "面料：绵羊毛100%"

    slow_engine = OcrComplianceEngine(provider=_SlowOcrProvider(), timeout_sec=0.05)
    degraded = await slow_engine.verify_hangtag(
        hangtag_img_url="https://oss/hangtag-088.jpg",
        entered_composition=parsed,
    )
    assert degraded.ocr_executed is False
    assert degraded.degraded_to_manual is True
    assert degraded.degraded_reason is not None and "超时" in degraded.degraded_reason
    assert len(degraded.manual_checklist) >= 3

    # 2. HTTP OCR provider returning valid hangtag JSON
    def _ok_ocr(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "面料：绵羊毛85% 桑蚕丝15%\n里料：聚酯纤维100%"})

    mock_http = httpx.AsyncClient(transport=httpx.MockTransport(_ok_ocr))
    try:
        http_engine = OcrComplianceEngine(
            provider=HttpOcrProvider("http://ocr.local/extract", http_client=mock_http),
            timeout_sec=2.0,
        )
        ok_out = await http_engine.verify_hangtag(
            hangtag_img_url="https://oss/hangtag-088.jpg",
            entered_composition=parsed,
        )
        assert ok_out.ocr_executed is True
        assert ok_out.degraded_to_manual is False
        assert ok_out.ocr_diff_warnings == []
    finally:
        await mock_http.aclose()

    # 3. Unconfigured OCR service degrades gracefully without error
    default_engine = OcrComplianceEngine()
    unconf = await default_engine.verify_hangtag(
        hangtag_img_url="https://oss/hangtag-088.jpg",
        entered_composition=parsed,
    )
    assert unconf.degraded_to_manual is True
    assert len(unconf.manual_checklist) >= 3

    # 4. Blurry / unreadable OCR text with zero parseable fiber % MUST degrade to manual
    blurry_text_res = await default_engine.verify_hangtag(
        hangtag_img_url="https://oss/hangtag-blurry.jpg",
        entered_composition=parsed,
        hangtag_ocr_text="洗标图片模糊无法辨认文字",
    )
    assert blurry_text_res.ocr_executed is True
    assert blurry_text_res.degraded_to_manual is True
    assert len(blurry_text_res.manual_checklist) >= 3

    class _EmptyOcrProvider:
        async def extract_text(self, _image_url: str) -> str:
            return "洗标模糊"

    blurry_provider_res = await OcrComplianceEngine(provider=_EmptyOcrProvider()).verify_hangtag(
        hangtag_img_url="https://oss/hangtag-blurry.jpg",
        entered_composition=parsed,
    )
    assert blurry_provider_res.ocr_executed is True
    assert blurry_provider_res.degraded_to_manual is True
    assert len(blurry_provider_res.manual_checklist) >= 3
