"""Real deterministic pixel CIELAB ΔE2000 & high-frequency Laplacian SSIM engine (DEV-026 / REQ-023).

Enforces GEMINI.md Redline #3:
- 9-grid foreground median RGB -> sRGB -> CIE XYZ (D65) -> CIELAB -> exact Sharma (2005) CIEDE2000.
- Inner-15% core garment region discrete 3x3 Laplacian high-frequency response -> structural SSIM.
- Wrapped with strict 10s `asyncio.wait_for` (`AI_ENGINE_TIMEOUT_SEC`) circuit breaker degrading
  cleanly to `degraded_to_manual=True` with structured manual checklist on timeout or corrupt input.
- Output metrics quantized cleanly as pure `Decimal` (`0.01` for ΔE2000, `0.0001` for SSIM).
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from PIL import Image, ImageOps, UnidentifiedImageError

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_TWO_DP = Decimal("0.01")
_FOUR_DP = Decimal("0.0001")
_NORMALIZED_SIZE = (128, 128)
_WHITE_BG_THRESHOLD = 248

MANUAL_COLOR_AUDIT_CHECKLIST: tuple[str, ...] = (
    "在标准 D65 色温灯箱/校准屏下对比实拍原图与白底成品图主体色相与明度",
    "局部 200% 放大核心面料区，核验编织纹路、针脚、蕾丝/暗纹未被 AI 重绘或涂抹失真",
    "核验服装边缘无灰边、抠图缺口及背景非纯白(#FFFFFF)残留",
    "确认无色差与纹理失真后手工签批，发现异常立即退回重做并上报 CHK-032",
)


@dataclass(frozen=True, slots=True)
class ColorFidelityMeasurement:
    """Deterministic CIELAB ΔE2000 & high-frequency Laplacian SSIM result."""

    measured_delta_e: Decimal | None
    texture_ssim_score: Decimal | None
    sampled_grid_cells: int = 0
    degraded_to_manual: bool = False
    degraded_reason: str = ""
    manual_checklist: tuple[str, ...] = ()


MeasureCallable = Callable[[bytes, bytes], Awaitable[ColorFidelityMeasurement]]


def _to_dec2(val: object) -> Decimal:
    return Decimal(f"{val:.6f}").quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _to_dec4(val: object) -> Decimal:
    clamped = max(0.0, min(1.0, val)) if isinstance(val, int | float) else 0.0
    return Decimal(f"{clamped:.6f}").quantize(_FOUR_DP, rounding=ROUND_HALF_UP)


def _median_int(values: list[int]) -> int:
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) // 2


def _median_num(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def _srgb_channel_to_linear(c_255: int) -> float:
    v = c_255 / 255.0
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


def rgb_to_cielab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert 8-bit sRGB (0..255) to CIE L*a*b* under D65 2-degree standard illuminant."""
    rl = _srgb_channel_to_linear(r)
    gl = _srgb_channel_to_linear(g)
    bl = _srgb_channel_to_linear(b)

    # sRGB -> CIE XYZ (D65)
    x = rl * 0.4124564 + gl * 0.3575761 + bl * 0.1804375
    y = rl * 0.2126729 + gl * 0.7151522 + bl * 0.0721750
    z = rl * 0.0193339 + gl * 0.1191920 + bl * 0.9503041

    # Normalize by D65 reference white
    xr = x / 0.95047
    yr = y / 1.00000
    zr = z / 1.08883

    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > eps else (kappa * t + 16.0) / 116.0

    fx, fy, fz = _f(xr), _f(yr), _f(zr)
    l_star = 116.0 * fy - 16.0
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return l_star, a_star, b_star


def ciede2000_delta_e(
    lab1: tuple[float, float, float],
    lab2: tuple[float, float, float],
) -> float:
    """Exact Sharma, Wu & Dalal (2005) CIEDE2000 color difference formula (kL=kC=kH=1)."""
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2

    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = (c1 + c2) / 2.0
    c_bar7 = c_bar**7
    g_factor = 0.5 * (1.0 - math.sqrt(c_bar7 / (c_bar7 + 25.0**7)))

    a1_prime = (1.0 + g_factor) * a1
    a2_prime = (1.0 + g_factor) * a2
    c1_prime = math.hypot(a1_prime, b1)
    c2_prime = math.hypot(a2_prime, b2)

    def _hue_deg(ap: float, bp: float) -> float:
        if ap == 0.0 and bp == 0.0:
            return 0.0
        deg = math.degrees(math.atan2(bp, ap))
        return deg + 360.0 if deg < 0.0 else deg

    h1_prime = _hue_deg(a1_prime, b1)
    h2_prime = _hue_deg(a2_prime, b2)

    delta_l_prime = l2 - l1
    delta_c_prime = c2_prime - c1_prime

    c_prod = c1_prime * c2_prime
    if c_prod == 0.0:
        delta_h_prime = 0.0
        h_bar_prime = h1_prime + h2_prime
    else:
        dh = h2_prime - h1_prime
        if abs(dh) <= 180.0:
            delta_h_prime = dh
        elif dh > 180.0:
            delta_h_prime = dh - 360.0
        else:
            delta_h_prime = dh + 360.0

        h_sum = h1_prime + h2_prime
        if abs(h1_prime - h2_prime) <= 180.0:
            h_bar_prime = h_sum / 2.0
        elif h_sum < 360.0:
            h_bar_prime = (h_sum + 360.0) / 2.0
        else:
            h_bar_prime = (h_sum - 360.0) / 2.0

    delta_big_h_prime = 2.0 * math.sqrt(c_prod) * math.sin(math.radians(delta_h_prime / 2.0))

    l_bar_prime = (l1 + l2) / 2.0
    c_bar_prime = (c1_prime + c2_prime) / 2.0

    t_factor = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar_prime - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar_prime))
        + 0.32 * math.cos(math.radians(3.0 * h_bar_prime + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar_prime - 63.0))
    )

    delta_theta = 30.0 * math.exp(-(((h_bar_prime - 275.0) / 25.0) ** 2))
    c_bar_prime7 = c_bar_prime**7
    r_c = 2.0 * math.sqrt(c_bar_prime7 / (c_bar_prime7 + 25.0**7))
    l_diff_sq = (l_bar_prime - 50.0) ** 2
    s_l = 1.0 + (0.015 * l_diff_sq) / math.sqrt(20.0 + l_diff_sq)
    s_c = 1.0 + 0.045 * c_bar_prime
    s_h = 1.0 + 0.015 * c_bar_prime * t_factor
    r_t = -math.sin(math.radians(2.0 * delta_theta)) * r_c

    term_l = delta_l_prime / s_l
    term_c = delta_c_prime / s_c
    term_h = delta_big_h_prime / s_h
    val = term_l**2 + term_c**2 + term_h**2 + r_t * term_c * term_h
    return math.sqrt(max(val, 0.0))


def _load_normalized_rgb(img_bytes: bytes) -> tuple[int, int, list[tuple[int, int, int]]]:
    with Image.open(io.BytesIO(img_bytes)) as img:
        oriented = ImageOps.exif_transpose(img)
        rgb_img = oriented.convert("RGB").resize(_NORMALIZED_SIZE, Image.Resampling.LANCZOS)
        w, h = rgb_img.size
        raw_bytes = rgb_img.tobytes()
        pixels = [
            (raw_bytes[i], raw_bytes[i + 1], raw_bytes[i + 2])
            for i in range(0, len(raw_bytes), 3)
        ]
        return w, h, pixels


def _compute_laplacian_ssim(
    raw_px: list[tuple[int, int, int]],
    cand_px: list[tuple[int, int, int]],
    w: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
) -> float:
    """Compute structural similarity on discrete 3x3 Laplacian high-frequency response."""
    box_w = x1 - x0 + 1
    box_h = y1 - y0 + 1
    inset_x = max(1, int(box_w * 0.15))
    inset_y = max(1, int(box_h * 0.15))
    cx0 = max(1, x0 + inset_x)
    cy0 = max(1, y0 + inset_y)
    cx1 = min(w - 2, x1 - inset_x)
    cy1 = min(w - 2, y1 - inset_y)
    if cx1 <= cx0 or cy1 <= cy0:
        cx0, cy0, cx1, cy1 = 1, 1, w - 2, w - 2

    def _luma(px: tuple[int, int, int]) -> float:
        return (0.299 * px[0] + 0.587 * px[1] + 0.114 * px[2]) / 255.0

    lap_x: list[float] = []
    lap_y: list[float] = []
    for y in range(cy0, cy1 + 1):
        row_off = y * w
        up_off = (y - 1) * w
        dn_off = (y + 1) * w
        for x in range(cx0, cx1 + 1):
            idx = row_off + x
            lx = (
                4.0 * _luma(raw_px[idx])
                - _luma(raw_px[up_off + x])
                - _luma(raw_px[dn_off + x])
                - _luma(raw_px[idx - 1])
                - _luma(raw_px[idx + 1])
            )
            ly = (
                4.0 * _luma(cand_px[idx])
                - _luma(cand_px[up_off + x])
                - _luma(cand_px[dn_off + x])
                - _luma(cand_px[idx - 1])
                - _luma(cand_px[idx + 1])
            )
            lap_x.append(lx)
            lap_y.append(ly)

    n = len(lap_x)
    if n == 0:
        return 1.0

    mu_x = sum(lap_x) / n
    mu_y = sum(lap_y) / n
    var_x = sum((a - mu_x) ** 2 for a in lap_x) / n
    var_y = sum((b - mu_y) ** 2 for b in lap_y) / n
    cov_xy = sum((a - mu_x) * (b - mu_y) for a, b in zip(lap_x, lap_y, strict=True)) / n

    # Stabilized SSIM on Laplacian range (dynamic range L=1.0, fine C1/C2 sensitive to fabric blur)
    c1 = 0.0001
    c2 = 0.0009
    num = (2.0 * mu_x * mu_y + c1) * (2.0 * cov_xy + c2)
    den = (mu_x**2 + mu_y**2 + c1) * (var_x + var_y + c2)
    if den <= 0.0:
        return 1.0
    return max(0.0, min(1.0, num / den))


def _estimate_raw_border_bg(
    pixels: list[tuple[int, int, int]],
    w: int,
    h: int,
) -> tuple[tuple[int, int, int], float]:
    """Estimate studio background median RGB and MAD from the 3px outer border of raw image."""
    border_depth = max(1, min(3, w // 12, h // 12))
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    border_px: list[tuple[int, int, int]] = []
    for y in range(h):
        off = y * w
        if y < border_depth or y >= h - border_depth:
            for x in range(w):
                px = pixels[off + x]
                border_px.append(px)
                rs.append(px[0])
                gs.append(px[1])
                bs.append(px[2])
        else:
            for x in range(border_depth):
                px = pixels[off + x]
                border_px.append(px)
                rs.append(px[0])
                gs.append(px[1])
                bs.append(px[2])
            for x in range(w - border_depth, w):
                px = pixels[off + x]
                border_px.append(px)
                rs.append(px[0])
                gs.append(px[1])
                bs.append(px[2])

    bg_rgb = (_median_int(rs), _median_int(gs), _median_int(bs))
    dists = sorted(
        math.sqrt(
            (px[0] - bg_rgb[0]) ** 2
            + (px[1] - bg_rgb[1]) ** 2
            + (px[2] - bg_rgb[2]) ** 2
        )
        for px in border_px
    )
    mad = dists[len(dists) // 2] if dists else 0.0
    return bg_rgb, mad


def measure_color_fidelity_sync(
    raw_bytes: bytes,
    candidate_bytes: bytes,
) -> ColorFidelityMeasurement:
    """Synchronous deterministic 9-grid CIEDE2000 & inner-15% Laplacian SSIM computation.

    P1-02 hardening: samples strictly over the ORIGINAL raw image's foreground/core region
    (never discarding candidate pixels simply because they washed out to `>=248` white!),
    so washed-out light/ivory garments are caught accurately instead of false-passing.
    """
    w, h, raw_px = _load_normalized_rgb(raw_bytes)
    cw, ch, cand_px = _load_normalized_rgb(candidate_bytes)
    if (w, h) != (cw, ch):
        raise ValueError("normalized image dimensions mismatch")

    # Identify original raw garment foreground mask relative to raw border studio background
    raw_bg_rgb, raw_mad = _estimate_raw_border_bg(raw_px, w, h)
    raw_bg_tol = max(8.0, raw_mad * 2.0 + 6.0)
    raw_fg_mask = bytearray(w * h)
    fg_coords: list[tuple[int, int]] = []
    for y in range(h):
        off = y * w
        for x in range(w):
            rr, rg, rb = raw_px[off + x]
            dist_sq = (
                (rr - raw_bg_rgb[0]) ** 2
                + (rg - raw_bg_rgb[1]) ** 2
                + (rb - raw_bg_rgb[2]) ** 2
            )
            if dist_sq > raw_bg_tol * raw_bg_tol:
                raw_fg_mask[off + x] = 1
                fg_coords.append((x, y))

    min_fg_pixels = max(25, (w * h) // 12)
    if len(fg_coords) < min_fg_pixels:
        # Fallback to inner 50% x 60% core garment box without filtering candidate white pixels
        x0, x1 = w // 4, w - (w // 4) - 1
        y0, y1 = h // 5, h - (h // 5) - 1
        use_raw_mask = False
    else:
        xs = [p[0] for p in fg_coords]
        ys = [p[1] for p in fg_coords]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        use_raw_mask = True

    # 9-grid (3x3) foreground median RGB -> CIELAB -> CIEDE2000
    cell_deltas: list[float] = []
    box_w = max(1, x1 - x0 + 1)
    box_h = max(1, y1 - y0 + 1)

    for gy in range(3):
        cy_start = y0 + (gy * box_h) // 3
        cy_end = y0 + ((gy + 1) * box_h) // 3
        if gy == 2:
            cy_end = y1 + 1
        for gx in range(3):
            cx_start = x0 + (gx * box_w) // 3
            cx_end = x0 + ((gx + 1) * box_w) // 3
            if gx == 2:
                cx_end = x1 + 1

            raw_r: list[int] = []
            raw_g: list[int] = []
            raw_b: list[int] = []
            cand_r: list[int] = []
            cand_g: list[int] = []
            cand_b: list[int] = []

            for y in range(cy_start, min(cy_end, h)):
                off = y * w
                for x in range(cx_start, min(cx_end, w)):
                    if use_raw_mask and not raw_fg_mask[off + x]:
                        continue
                    rr, rg, rb = raw_px[off + x]
                    cr, cg, cb = cand_px[off + x]
                    raw_r.append(rr)
                    raw_g.append(rg)
                    raw_b.append(rb)
                    cand_r.append(cr)
                    cand_g.append(cg)
                    cand_b.append(cb)

            if raw_r:
                lab_raw = rgb_to_cielab(_median_int(raw_r), _median_int(raw_g), _median_int(raw_b))
                lab_cand = rgb_to_cielab(_median_int(cand_r), _median_int(cand_g), _median_int(cand_b))
                cell_deltas.append(ciede2000_delta_e(lab_raw, lab_cand))

    if not cell_deltas:
        raise ValueError("no foreground garment pixels detected for color sampling")

    delta_e_val = _median_num(cell_deltas)
    ssim_val = _compute_laplacian_ssim(raw_px, cand_px, w, x0, y0, x1, y1)

    # P1-02 washout guard: if >=30% of original non-white garment foreground pixels were erased
    # into pure white (>=252), penalize texture_ssim_score so washed-out flat/ivory garments
    # cannot false-pass SSIM >= 0.9800.
    fg_nonwhite_raw = 0
    washed_out_fg = 0
    for y in range(y0, min(y1 + 1, h)):
        off = y * w
        for x in range(x0, min(x1 + 1, w)):
            if use_raw_mask and not raw_fg_mask[off + x]:
                continue
            rr, rg, rb = raw_px[off + x]
            if rr < 252 or rg < 252 or rb < 252:
                fg_nonwhite_raw += 1
                cr, cg, cb = cand_px[off + x]
                if cr >= 252 and cg >= 252 and cb >= 252:
                    washed_out_fg += 1

    if fg_nonwhite_raw > 0:
        washed_out_ratio = washed_out_fg / fg_nonwhite_raw
        if washed_out_ratio >= 0.30:
            ssim_val = min(ssim_val, max(0.0, 1.0 - washed_out_ratio))

    return ColorFidelityMeasurement(
        measured_delta_e=_to_dec2(delta_e_val),
        texture_ssim_score=_to_dec4(ssim_val),
        sampled_grid_cells=len(cell_deltas),
        degraded_to_manual=False,
        degraded_reason="",
        manual_checklist=(),
    )


async def measure_color_fidelity_with_timeout(
    raw_bytes: bytes,
    candidate_bytes: bytes,
    *,
    settings: Settings | None = None,
    measure_callable: MeasureCallable | None = None,
) -> ColorFidelityMeasurement:
    """Async 10s circuit-breaker wrapper degrading gracefully on timeout or unreadable image."""
    cfg = settings or get_settings()
    try:
        if measure_callable is not None:
            return await asyncio.wait_for(
                measure_callable(raw_bytes, candidate_bytes),
                timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
            )
        return await asyncio.wait_for(
            asyncio.to_thread(measure_color_fidelity_sync, raw_bytes, candidate_bytes),
            timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
        )
    except TimeoutError:
        logger.warning(
            "Color fidelity CIELAB/SSIM check exceeded %ss timeout; degrading to manual checklist",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return ColorFidelityMeasurement(
            measured_delta_e=None,
            texture_ssim_score=None,
            sampled_grid_cells=0,
            degraded_to_manual=True,
            degraded_reason=f"色差与纹理保真计算超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)，已触发熔断降级人工复核",
            manual_checklist=MANUAL_COLOR_AUDIT_CHECKLIST,
        )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("Color fidelity image decode failed (%s); degrading to manual checklist", exc)
        return ColorFidelityMeasurement(
            measured_delta_e=None,
            texture_ssim_score=None,
            sampled_grid_cells=0,
            degraded_to_manual=True,
            degraded_reason=f"图像解析失败({type(exc).__name__})，已降级为资深设计师人工叠影核验清单",
            manual_checklist=MANUAL_COLOR_AUDIT_CHECKLIST,
        )
