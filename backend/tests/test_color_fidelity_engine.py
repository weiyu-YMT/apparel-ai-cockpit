"""Pure unit tests for DEV-026 real pixel CIELAB ΔE2000, Laplacian SSIM & 10s circuit breaker."""

from __future__ import annotations

import asyncio
import io
from decimal import Decimal

import pytest
from PIL import Image, ImageFilter

from app.ai_engine.color_fidelity_engine import (
    ColorFidelityMeasurement,
    ciede2000_delta_e,
    measure_color_fidelity_sync,
    measure_color_fidelity_with_timeout,
    rgb_to_cielab,
)
from app.core.config import Settings


def _make_textured_garment_png(
    *,
    base_rgb: tuple[int, int, int] = (176, 132, 92),
    stripe_delta: int = 24,
    blur_radius: float = 0.0,
    bg_rgb: tuple[int, int, int] = (232, 230, 226),
) -> bytes:
    """Create a deterministic 128x128 synthetic woven-fabric garment PNG on studio or pure-white bg."""
    img = Image.new("RGB", (128, 128), bg_rgb)
    px = img.load()
    assert px is not None
    r0, g0, b0 = base_rgb
    for y in range(20, 108):
        for x in range(24, 104):
            # Woven diagonal twill + horizontal knit rib high-frequency texture
            wave = stripe_delta if ((x + y) % 4 < 2) else -stripe_delta
            if y % 6 == 0:
                wave += 10
            r = max(0, min(240, r0 + wave))
            g = max(0, min(240, g0 + wave))
            b = max(0, min(240, b0 + wave))
            px[x, y] = (r, g, b)
    if blur_radius > 0.0:
        # Blur ONLY the garment interior while keeping pure-white background clean
        cropped = img.crop((24, 20, 104, 108)).filter(ImageFilter.GaussianBlur(radius=blur_radius))
        img.paste(cropped, (24, 20))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.unit
def test_ciede2000_reference_accuracy_and_identical_image_zero_delta_e() -> None:
    """Identical fabric garment -> ΔE2000 == 0.00 & Laplacian SSIM == 1.0000 (even with white bg)."""
    # Exact identical CIELAB points -> 0.0
    lab_a = rgb_to_cielab(176, 132, 92)
    assert ciede2000_delta_e(lab_a, lab_a) == 0.0
    # Distinct hue shift -> clearly > 2.5
    lab_b = rgb_to_cielab(196, 108, 72)
    assert ciede2000_delta_e(lab_a, lab_b) > 8.0

    raw_png = _make_textured_garment_png(bg_rgb=(220, 218, 215))
    white_bg_same = _make_textured_garment_png(bg_rgb=(255, 255, 255))
    res = measure_color_fidelity_sync(raw_png, white_bg_same)
    assert res.degraded_to_manual is False
    assert res.sampled_grid_cells == 9
    assert res.measured_delta_e == Decimal("0.00")
    assert res.texture_ssim_score == Decimal("1.0000")


@pytest.mark.unit
def test_color_shifted_image_exceeds_delta_e_and_blurred_fabric_fails_ssim() -> None:
    """Color-shifted garment -> ΔE2000 > 2.50; texture-blurred garment -> Laplacian SSIM < 0.9800."""
    raw_png = _make_textured_garment_png(base_rgb=(176, 132, 92), bg_rgb=(225, 222, 218))

    # 1. Color shift (over-saturated warm cast) while preserving weave
    shifted_png = _make_textured_garment_png(base_rgb=(205, 112, 74), bg_rgb=(255, 255, 255))
    res_shift = measure_color_fidelity_sync(raw_png, shifted_png)
    assert res_shift.measured_delta_e is not None
    assert res_shift.measured_delta_e > Decimal("2.50")

    # 2. Texture blur/repaint (same median color, high-frequency weave destroyed)
    blurred_png = _make_textured_garment_png(
        base_rgb=(176, 132, 92),
        blur_radius=2.5,
        bg_rgb=(255, 255, 255),
    )
    res_blur = measure_color_fidelity_sync(raw_png, blurred_png)
    assert res_blur.texture_ssim_score is not None
    assert res_blur.texture_ssim_score < Decimal("0.9800")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_color_fidelity_10s_circuit_breaker_and_corrupt_image_degradation() -> None:
    """Timeout or corrupt bytes degrade cleanly to `degraded_to_manual=True` with checklist."""
    raw_png = _make_textured_garment_png()

    async def _slow_measure(_a: bytes, _b: bytes) -> ColorFidelityMeasurement:
        await asyncio.sleep(2.0)
        return ColorFidelityMeasurement(Decimal("0.00"), Decimal("1.0000"))

    res_timeout = await measure_color_fidelity_with_timeout(
        raw_png,
        raw_png,
        settings=Settings(AI_ENGINE_TIMEOUT_SEC=1),
        measure_callable=_slow_measure,
    )
    assert res_timeout.degraded_to_manual is True
    assert res_timeout.measured_delta_e is None
    assert len(res_timeout.manual_checklist) >= 3

    res_corrupt = await measure_color_fidelity_with_timeout(b"not-an-image", raw_png)
    assert res_corrupt.degraded_to_manual is True
    assert res_corrupt.texture_ssim_score is None
    assert len(res_corrupt.manual_checklist) >= 3
