"""Unit tests for DEV-030 deterministic 4-step locked-texture AI white-bg pipeline."""

from __future__ import annotations

import asyncio
import io
from decimal import Decimal

import pytest
from PIL import Image

from app.ai_engine.color_fidelity_engine import rgb_to_cielab
from app.ai_engine.white_bg_pipeline import (
    STANDARD_WHITE_BG_CROPS,
    WhiteBgPipelineOutput,
    cielab_to_rgb,
    run_white_bg_pipeline_sync,
    run_white_bg_pipeline_with_timeout,
)
from app.core.config import Settings


def _build_studio_garment_png(
    size: tuple[int, int] = (160, 200),
    garment_rgb: tuple[int, int, int] = (164, 118, 84),
    bg_rgb: tuple[int, int, int] = (218, 214, 208),
    add_white_buttons: bool = True,
) -> bytes:
    """Create a realistic studio garment PNG with woven texture & interior bright buttons."""
    w, h = size
    img = Image.new("RGB", (w, h), bg_rgb)
    px = img.load()
    assert px is not None
    r0, g0, b0 = garment_rgb

    gx0, gx1 = w // 5, w - (w // 5)
    gy0, gy1 = h // 7, h - (h // 7)

    for y in range(gy0, gy1):
        for x in range(gx0, gx1):
            # High-frequency diagonal twill weave pattern
            weave = 20 if ((x * 2 + y) % 4 < 2) else -18
            px[x, y] = (
                max(0, min(240, r0 + weave)),
                max(0, min(240, g0 + weave)),
                max(0, min(240, b0 + weave)),
            )

    if add_white_buttons and (gy1 - gy0) >= 90:
        cx = (gx0 + gx1) // 2
        for by in (gy0 + 24, gy0 + 52, gy0 + 80):
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    px[cx + dx, by + dy] = (248, 246, 242)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.unit
def test_cielab_roundtrip_accuracy() -> None:
    """Verify inverse CIELAB -> sRGB conversion matches original apparel colors within 1 RGB step."""
    samples = [
        (164, 118, 84),
        (32, 48, 86),
        (138, 34, 48),
        (236, 232, 224),
        (42, 42, 46),
    ]
    for r, g, b in samples:
        lab = rgb_to_cielab(r, g, b)
        rr, rg, rb = cielab_to_rgb(*lab)
        assert abs(rr - r) <= 1
        assert abs(rg - g) <= 1
        assert abs(rb - b) <= 1


@pytest.mark.unit
def test_regular_garment_locked_texture_pure_white_and_4_platform_crops() -> None:
    """Verify M=1.0 core pixel lock, pure RGB(255,255,255) corners, ΔE<=0.50, SSIM>=0.99 & 4 crops."""
    raw_bytes = _build_studio_garment_png()
    out = run_white_bg_pipeline_sync(raw_bytes)

    assert out.degraded_to_manual is False
    assert out.edge_confidence_low is False
    assert out.bg_pure_white_ok is True
    assert out.bg_corner_rgb == (255, 255, 255)
    assert out.aligned_master_bytes is not None
    assert out.aligned_master_width == 160
    assert out.aligned_master_height == 200
    assert out.measured_delta_e is not None
    assert out.measured_delta_e <= Decimal("0.50")
    assert out.texture_ssim_score is not None
    assert out.texture_ssim_score >= Decimal("0.9900")

    # Verify strict M=1.0 core pixel preservation (including interior white buttons!)
    with Image.open(io.BytesIO(raw_bytes)) as raw_im, Image.open(
        io.BytesIO(out.aligned_master_bytes)
    ) as master_im:
        assert master_im.getpixel((0, 0)) == (255, 255, 255)
        assert master_im.getpixel((159, 199)) == (255, 255, 255)
        # Inner core coordinates must be bit-for-bit identical to raw sensor pixels
        for y in range(45, 155, 7):
            for x in range(45, 115, 7):
                assert master_im.getpixel((x, y)) == raw_im.getpixel((x, y))

    # Verify all 4 standard multi-platform crops
    assert len(out.crops) == len(STANDARD_WHITE_BG_CROPS)
    crop_map = {c.crop_key: c for c in out.crops}
    assert set(crop_map.keys()) == {
        "tmall_white_bg_800",
        "square_1_1_800",
        "portrait_3_4_900x1200",
        "douyin_card_800",
    }
    assert (crop_map["tmall_white_bg_800"].width, crop_map["tmall_white_bg_800"].height) == (800, 800)
    assert (
        crop_map["portrait_3_4_900x1200"].width,
        crop_map["portrait_3_4_900x1200"].height,
    ) == (900, 1200)

    for crop in out.crops:
        assert crop.bg_pure_white_ok is True
        assert crop.bg_corner_rgb == (255, 255, 255)
        assert crop.size_bytes > 500
        with Image.open(io.BytesIO(crop.png_bytes)) as cim:
            assert cim.size == (crop.width, crop.height)
            assert cim.getpixel((0, 0)) == (255, 255, 255)
            assert cim.getpixel((crop.width - 1, 0)) == (255, 255, 255)
            assert cim.getpixel((0, crop.height - 1)) == (255, 255, 255)
            assert cim.getpixel((crop.width - 1, crop.height - 1)) == (255, 255, 255)


@pytest.mark.unit
def test_linear_cielab_l_exposure_trim_preserves_high_frequency_texture_ssim() -> None:
    """Global linear CIELAB L* trim shifts brightness mildly while preserving Laplacian SSIM >= 0.99."""
    raw_bytes = _build_studio_garment_png()
    out = run_white_bg_pipeline_sync(
        raw_bytes,
        exposure_ev=Decimal("0.20"),
        crop_keys=("tmall_white_bg_800",),
    )

    assert out.degraded_to_manual is False
    assert out.bg_pure_white_ok is True
    assert out.bg_corner_rgb == (255, 255, 255)
    assert out.measured_delta_e is not None
    assert Decimal("0.20") <= out.measured_delta_e <= Decimal("2.50")
    assert out.texture_ssim_score is not None
    assert out.texture_ssim_score >= Decimal("0.9900")
    assert len(out.crops) == 1
    assert out.crops[0].crop_key == "tmall_white_bg_800"


@pytest.mark.unit
def test_low_edge_confidence_blank_white_image_degrades_to_manual() -> None:
    """Zero-contrast blank white image must abort auto-cutout and route to MANUAL_DESIGNER."""
    blank = Image.new("RGB", (64, 64), (255, 255, 255))
    buf = io.BytesIO()
    blank.save(buf, format="PNG")
    out = run_white_bg_pipeline_sync(buf.getvalue())

    assert out.edge_confidence_low is True
    assert out.degraded_to_manual is True
    assert len(out.crops) == 0
    assert len(out.manual_checklist) >= 3


@pytest.mark.unit
@pytest.mark.asyncio
async def test_timeout_circuit_breaker_degrades_cleanly_to_manual() -> None:
    """Strict timeout wrapper degrades cleanly to MANUAL_DESIGNER with checklist on timeout."""
    raw_bytes = _build_studio_garment_png((64, 64))

    async def _slow_pipeline(
        _raw: bytes,
        _ev: Decimal,
        _keys: tuple[str, ...],
    ) -> WhiteBgPipelineOutput:
        await asyncio.sleep(0.25)
        return WhiteBgPipelineOutput()

    fast_settings = Settings(AI_ENGINE_TIMEOUT_SEC=0.05)
    out = await run_white_bg_pipeline_with_timeout(
        raw_bytes,
        settings=fast_settings,
        pipeline_callable=_slow_pipeline,
    )
    assert out.degraded_to_manual is True
    assert "超时" in out.degraded_reason
    assert len(out.manual_checklist) >= 3
