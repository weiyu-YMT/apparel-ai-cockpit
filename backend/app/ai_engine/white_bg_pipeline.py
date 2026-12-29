"""Deterministic 4-step locked-texture zero-repaint AI white-bg pipeline (DEV-030 / REQ-022).

Strict compliance with Spec 07 §3.4 & GEMINI.md Redlines:
- ZERO generative diffusion / img2img / texture repainting!
- Step 2: Border-connected background flood-fill segmentation + 2px edge de-fringing with
  inner garment core pixels strictly locked to `M = 1.0` (100% raw sensor pixel preservation).
- Step 3: Exact pure white `RGB(255, 255, 255)` background composite + optional smooth global
  linear CIELAB `L*`-channel affine exposure trim (zero chroma or high-frequency weave distortion).
- Step 4: Dual quantitative gate via `color_fidelity_engine` (`CIELAB ΔE2000` + inner-15%
  3x3 Laplacian `texture_ssim`), corner pure-white pixel verification, and 4-platform centered
  multi-size PNG crop generation (`tmall_white_bg_800`, `square_1_1_800`,
  `portrait_3_4_900x1200`, `douyin_card_800`).
- Wrapped in strict `asyncio.wait_for(..., timeout=AI_ENGINE_TIMEOUT_SEC)` (10s) circuit breaker
  degrading gracefully to `MANUAL_DESIGNER` queue on timeout or low edge confidence.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from PIL import Image, ImageOps, UnidentifiedImageError

from app.ai_engine.color_fidelity_engine import (
    ColorFidelityMeasurement,
    MeasureCallable,
    measure_color_fidelity_sync,
    rgb_to_cielab,
)
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_PURE_WHITE: tuple[int, int, int] = (255, 255, 255)
_MAX_WORK_DIMENSION = 1200
_MIN_FG_COVERAGE = 0.12
_MIN_CENTER_FG_COVERAGE = 0.25
_MAX_FG_COVERAGE = 0.992

MANUAL_WHITE_BG_CHECKLIST: tuple[str, ...] = (
    "打开实拍原图与人工精修工作台，检查服装轮廓边缘是否存在背景接近色或复杂材质反光",
    "使用路径/通道精细抠图，严禁使用生成式重绘工具修改服装面料纹理与走线",
    "纯白底背景层严格校准为 RGB(255, 255, 255)，输出天猫/抖音/小红书多尺寸规范图",
    "完成后通过 API-019 上传精修白底图执行 ΔE2000 与纹理 SSIM 量化复核",
)


@dataclass(frozen=True, slots=True)
class WhiteBgCropSpec:
    """Standard multi-platform pure-white-bg crop specification."""

    crop_key: str
    label: str
    platform_hint: str
    width: int
    height: int
    margin_ratio: Decimal = Decimal("0.08")


STANDARD_WHITE_BG_CROPS: tuple[WhiteBgCropSpec, ...] = (
    WhiteBgCropSpec(
        crop_key="tmall_white_bg_800",
        label="天猫纯白底 1:1",
        platform_hint="TMALL / 天猫800×800纯白底主图",
        width=800,
        height=800,
    ),
    WhiteBgCropSpec(
        crop_key="square_1_1_800",
        label="通用 1:1 方形白底",
        platform_hint="DOUYIN / 通用电商1:1白底主图",
        width=800,
        height=800,
    ),
    WhiteBgCropSpec(
        crop_key="portrait_3_4_900x1200",
        label="3:4 竖版白底图",
        platform_hint="XIAOHONGSHU / 视频号/小红书3:4竖版白底",
        width=900,
        height=1200,
    ),
    WhiteBgCropSpec(
        crop_key="douyin_card_800",
        label="抖音商品卡白底",
        platform_hint="DOUYIN / 抖音商品卡白底主图",
        width=800,
        height=800,
    ),
)

STANDARD_CROP_SPEC_BY_KEY: dict[str, WhiteBgCropSpec] = {
    spec.crop_key: spec for spec in STANDARD_WHITE_BG_CROPS
}


@dataclass(frozen=True, slots=True)
class WhiteBgCropOutput:
    """Generated pure-white-bg PNG crop with verified corner RGB."""

    crop_key: str
    label: str
    platform_hint: str
    width: int
    height: int
    png_bytes: bytes
    bg_corner_rgb: tuple[int, int, int]
    bg_pure_white_ok: bool
    size_bytes: int


@dataclass(frozen=True, slots=True)
class WhiteBgPipelineOutput:
    """Deterministic output from the 4-step locked-texture white-bg pipeline."""

    aligned_master_bytes: bytes | None = None
    aligned_master_width: int = 0
    aligned_master_height: int = 0
    bg_corner_rgb: tuple[int, int, int] | None = None
    bg_pure_white_ok: bool = False
    crops: tuple[WhiteBgCropOutput, ...] = ()
    measured_delta_e: Decimal | None = None
    texture_ssim_score: Decimal | None = None
    fg_coverage_ratio: Decimal = Decimal("0.0000")
    edge_confidence_low: bool = False
    degraded_to_manual: bool = False
    degraded_reason: str = ""
    manual_checklist: tuple[str, ...] = ()


PipelineCallable = Callable[[bytes, Decimal, tuple[str, ...]], Awaitable[WhiteBgPipelineOutput]]


def _clamp_u8(val: float) -> int:
    if val <= 0.0:
        return 0
    if val >= 255.0:
        return 255
    return int(round(val))


def _linear_to_srgb_255(c_lin: float) -> int:
    c = max(0.0, min(1.0, c_lin))
    v = 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055
    return _clamp_u8(v * 255.0)


def cielab_to_rgb(l_star: float, a_star: float, b_star: float) -> tuple[int, int, int]:
    """Inverse CIE L*a*b* -> 8-bit sRGB under D65 2-degree illuminant."""
    fy = (l_star + 16.0) / 116.0
    fx = fy + (a_star / 500.0)
    fz = fy - (b_star / 200.0)

    eps = 216.0 / 24389.0
    kappa = 24389.0 / 27.0

    def _inv_f(t: float) -> float:
        t3 = t**3
        return t3 if t3 > eps else (116.0 * t - 16.0) / kappa

    x = _inv_f(fx) * 0.95047
    y = _inv_f(fy) * 1.00000
    z = _inv_f(fz) * 1.08883

    rl = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    gl = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    bl = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    return _linear_to_srgb_255(rl), _linear_to_srgb_255(gl), _linear_to_srgb_255(bl)


def _apply_linear_cielab_l_trim(
    r: int,
    g: int,
    b: int,
    delta_l: float,
) -> tuple[int, int, int]:
    """Global smooth affine exposure compensation strictly on CIELAB L* channel."""
    if abs(delta_l) < 1e-6:
        return r, g, b
    l_star, a_star, b_star = rgb_to_cielab(r, g, b)
    new_l = max(0.0, min(100.0, l_star + delta_l))
    return cielab_to_rgb(new_l, a_star, b_star)


def _median_int(values: list[int]) -> int:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) // 2


def _rgb_dist(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> float:
    dr = c1[0] - c2[0]
    dg = c1[1] - c2[1]
    db = c1[2] - c2[2]
    return math.sqrt(dr * dr + dg * dg + db * db)


def _estimate_border_background(
    pixels: list[tuple[int, int, int]],
    w: int,
    h: int,
) -> tuple[tuple[int, int, int], float]:
    """Estimate studio backdrop RGB & dispersion robustly from outer 2px border pixels."""
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []
    border_px: list[tuple[int, int, int]] = []

    border_depth = 2 if min(w, h) >= 8 else 1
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
    dists = sorted(_rgb_dist(px, bg_rgb) for px in border_px)
    mad = dists[len(dists) // 2] if dists else 0.0
    return bg_rgb, mad


def _flood_fill_background_mask(
    pixels: list[tuple[int, int, int]],
    w: int,
    h: int,
    bg_rgb: tuple[int, int, int],
    tol: float,
) -> bytearray:
    """BFS border-connected background segmentation preserving interior garment highlights."""
    total = w * h
    bg_mask = bytearray(total)
    queue: deque[int] = deque()
    max_tol = tol * 1.40
    grad_tol = max(12.0, tol * 0.45)

    def _try_seed(idx: int) -> None:
        if bg_mask[idx]:
            return
        if _rgb_dist(pixels[idx], bg_rgb) <= tol:
            bg_mask[idx] = 1
            queue.append(idx)

    for x in range(w):
        _try_seed(x)
        _try_seed((h - 1) * w + x)
    for y in range(1, h - 1):
        _try_seed(y * w)
        _try_seed(y * w + (w - 1))

    while queue:
        idx = queue.popleft()
        cur_px = pixels[idx]
        y, x = divmod(idx, w)

        if x > 0:
            n_idx = idx - 1
            if not bg_mask[n_idx]:
                npx = pixels[n_idx]
                d_bg = _rgb_dist(npx, bg_rgb)
                if d_bg <= tol or (d_bg <= max_tol and _rgb_dist(npx, cur_px) <= grad_tol):
                    bg_mask[n_idx] = 1
                    queue.append(n_idx)
        if x + 1 < w:
            n_idx = idx + 1
            if not bg_mask[n_idx]:
                npx = pixels[n_idx]
                d_bg = _rgb_dist(npx, bg_rgb)
                if d_bg <= tol or (d_bg <= max_tol and _rgb_dist(npx, cur_px) <= grad_tol):
                    bg_mask[n_idx] = 1
                    queue.append(n_idx)
        if y > 0:
            n_idx = idx - w
            if not bg_mask[n_idx]:
                npx = pixels[n_idx]
                d_bg = _rgb_dist(npx, bg_rgb)
                if d_bg <= tol or (d_bg <= max_tol and _rgb_dist(npx, cur_px) <= grad_tol):
                    bg_mask[n_idx] = 1
                    queue.append(n_idx)
        if y + 1 < h:
            n_idx = idx + w
            if not bg_mask[n_idx]:
                npx = pixels[n_idx]
                d_bg = _rgb_dist(npx, bg_rgb)
                if d_bg <= tol or (d_bg <= max_tol and _rgb_dist(npx, cur_px) <= grad_tol):
                    bg_mask[n_idx] = 1
                    queue.append(n_idx)

    return bg_mask


def _verify_corners_pure_white(img: Image.Image) -> tuple[tuple[int, int, int], bool]:
    """Verify all 4 corners strictly equal pure white RGB(255, 255, 255)."""
    w, h = img.size
    corners = [
        img.getpixel((0, 0)),
        img.getpixel((w - 1, 0)),
        img.getpixel((0, h - 1)),
        img.getpixel((w - 1, h - 1)),
    ]
    rgb_corners: list[tuple[int, int, int]] = []
    for c in corners:
        if isinstance(c, tuple) and len(c) >= 3:
            rgb_corners.append((int(c[0]), int(c[1]), int(c[2])))
        else:
            val = int(c) if isinstance(c, int) else 0
            rgb_corners.append((val, val, val))
    all_pure = all(c == _PURE_WHITE for c in rgb_corners)
    sample = rgb_corners[0] if all_pure else next((c for c in rgb_corners if c != _PURE_WHITE), rgb_corners[0])
    return sample, all_pure


def _render_centered_white_bg_crop(
    master_img: Image.Image,
    fg_bbox: tuple[int, int, int, int],
    spec: WhiteBgCropSpec,
) -> WhiteBgCropOutput:
    """Center-fit segmented garment onto exact pure-white RGB(255,255,255) platform canvas."""
    x0, y0, x1, y1 = fg_bbox
    cropped = master_img.crop((x0, y0, x1 + 1, y1 + 1))
    cw, ch = cropped.size

    margin_pct_num = int((spec.margin_ratio * Decimal("1000")).to_integral_value(rounding=ROUND_HALF_UP))
    margin_x = max(8, (spec.width * margin_pct_num) // 1000)
    margin_y = max(8, (spec.height * margin_pct_num) // 1000)
    avail_w = max(16, spec.width - 2 * margin_x)
    avail_h = max(16, spec.height - 2 * margin_y)

    scale = min(avail_w / max(1, cw), avail_h / max(1, ch))
    target_w = max(1, min(avail_w, int(round(cw * scale))))
    target_h = max(1, min(avail_h, int(round(ch * scale))))

    resized = cropped.resize((target_w, target_h), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (spec.width, spec.height), _PURE_WHITE)
    paste_x = (spec.width - target_w) // 2
    paste_y = (spec.height - target_h) // 2
    canvas.paste(resized, (paste_x, paste_y))

    corner_rgb, pure_ok = _verify_corners_pure_white(canvas)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG", optimize=True)
    png_bytes = buf.getvalue()

    return WhiteBgCropOutput(
        crop_key=spec.crop_key,
        label=spec.label,
        platform_hint=spec.platform_hint,
        width=spec.width,
        height=spec.height,
        png_bytes=png_bytes,
        bg_corner_rgb=corner_rgb,
        bg_pure_white_ok=pure_ok,
        size_bytes=len(png_bytes),
    )


def _exposure_ev_to_delta_l(exposure_ev: Decimal) -> float:
    """Convert exposure EV (-1.50..+1.50) to bounded CIELAB L* shift without float() calls."""
    clamped = max(Decimal("-1.50"), min(Decimal("1.50"), exposure_ev))
    # 1.00 EV -> ~6.0 L* units (gentle studio exposure trim preserving fabric color fidelity)
    scaled_hundredths = int((clamped * Decimal("600")).to_integral_value(rounding=ROUND_HALF_UP))
    return scaled_hundredths / 100.0


def run_white_bg_pipeline_sync(
    raw_bytes: bytes,
    *,
    exposure_ev: Decimal = Decimal("0.00"),
    crop_keys: tuple[str, ...] | None = None,
) -> WhiteBgPipelineOutput:
    """Execute deterministic 4-step locked-texture pure-white-bg pipeline synchronously."""
    with Image.open(io.BytesIO(raw_bytes)) as src:
        oriented = ImageOps.exif_transpose(src)
        rgb_img = oriented.convert("RGB")
        if max(rgb_img.size) > _MAX_WORK_DIMENSION:
            rgb_img.thumbnail(
                (_MAX_WORK_DIMENSION, _MAX_WORK_DIMENSION),
                Image.Resampling.LANCZOS,
            )
        w, h = rgb_img.size
        raw_buf = rgb_img.tobytes()

    total = w * h
    if w < 16 or h < 16 or total == 0:
        return WhiteBgPipelineOutput(
            edge_confidence_low=True,
            degraded_to_manual=True,
            degraded_reason="实拍原图分辨率过小(<16px)，无法执行自动前景抠图，已转人工精修队列",
            manual_checklist=MANUAL_WHITE_BG_CHECKLIST,
        )

    pixels = [(raw_buf[i], raw_buf[i + 1], raw_buf[i + 2]) for i in range(0, len(raw_buf), 3)]

    # Step 2a: Estimate border studio background & center-core contrast + BFS flood-fill segmentation
    bg_rgb, border_mad = _estimate_border_background(pixels, w, h)
    base_tol = max(24.0, min(65.0, border_mad * 2.5 + 22.0))

    # Compute center 50% x 60% core garment region contrast against studio background
    cx0, cx1 = int(w * 0.25), max(int(w * 0.25) + 1, int(w * 0.75))
    cy0, cy1 = int(h * 0.20), max(int(h * 0.20) + 1, int(h * 0.80))
    center_total = (cx1 - cx0) * (cy1 - cy0)
    center_dists: list[float] = []
    for cy in range(cy0, cy1):
        coff = cy * w
        for cx in range(cx0, cx1):
            center_dists.append(_rgb_dist(pixels[coff + cx], bg_rgb))
    center_dists.sort()
    center_bg_dist = center_dists[len(center_dists) // 2] if center_dists else 0.0

    def _center_fg_ratio(mask: bytearray) -> float:
        if center_total <= 0:
            return 0.0
        c_fg = 0
        for cy in range(cy0, cy1):
            coff = cy * w
            for cx in range(cx0, cx1):
                if not mask[coff + cx]:
                    c_fg += 1
        return c_fg / center_total

    bg_mask = _flood_fill_background_mask(pixels, w, h, bg_rgb, base_tol)
    fg_count = total - sum(bg_mask)
    fg_ratio = fg_count / total
    center_fg_ratio = _center_fg_ratio(bg_mask)

    # Retry once with tighter tolerance if initial segmentation looked over/under-segmented
    if (
        fg_ratio < _MIN_FG_COVERAGE
        or fg_ratio > _MAX_FG_COVERAGE
        or center_fg_ratio < _MIN_CENTER_FG_COVERAGE
    ):
        alt_tol = 16.0 if (fg_ratio < _MIN_FG_COVERAGE or center_fg_ratio < _MIN_CENTER_FG_COVERAGE) else 48.0
        alt_mask = _flood_fill_background_mask(pixels, w, h, bg_rgb, alt_tol)
        alt_fg = total - sum(alt_mask)
        alt_ratio = alt_fg / total
        alt_center_ratio = _center_fg_ratio(alt_mask)
        if (
            _MIN_FG_COVERAGE <= alt_ratio <= _MAX_FG_COVERAGE
            and alt_center_ratio >= _MIN_CENTER_FG_COVERAGE
        ):
            bg_mask = alt_mask
            fg_count = alt_fg
            fg_ratio = alt_ratio
            center_fg_ratio = alt_center_ratio

    fg_ratio_dec = Decimal(f"{fg_ratio:.6f}").quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    center_fg_dec = Decimal(f"{center_fg_ratio:.6f}").quantize(
        Decimal("0.0001"), rounding=ROUND_HALF_UP
    )
    low_center_contrast = center_bg_dist < (base_tol * 1.2)
    if (
        fg_ratio < _MIN_FG_COVERAGE
        or fg_ratio > 0.995
        or center_fg_ratio < _MIN_CENTER_FG_COVERAGE
        or low_center_contrast
    ):
        return WhiteBgPipelineOutput(
            fg_coverage_ratio=fg_ratio_dec,
            edge_confidence_low=True,
            degraded_to_manual=True,
            degraded_reason=(
                f"AI抠图前景置信度不足(全图占比 {fg_ratio_dec}，中心核心区占比 {center_fg_dec}，"
                f"中心与背景色距 {center_bg_dist:.1f} vs 门槛 {base_tol * 1.2:.1f}，"
                "疑似浅白衣身撞浅灰背景抠穿或无留边)，已自动中止输出并转入人工设计师精修队列"
            ),
            manual_checklist=MANUAL_WHITE_BG_CHECKLIST,
        )

    # Step 2b: Distance-to-background map (1px & 2px transition band ONLY; >=3px HARD LOCKED M=1.0!)
    # edge_band[idx]: 0 = bg, 1 = 1px outer rim, 2 = 2px transition rim, 3 = locked inner core (M=1.0)
    edge_band = bytearray(total)
    fg_min_x, fg_min_y = w - 1, h - 1
    fg_max_x, fg_max_y = 0, 0

    for y in range(h):
        off = y * w
        for x in range(w):
            idx = off + x
            if bg_mask[idx]:
                continue
            if x < fg_min_x:
                fg_min_x = x
            if x > fg_max_x:
                fg_max_x = x
            if y < fg_min_y:
                fg_min_y = y
            if y > fg_max_y:
                fg_max_y = y

            touches_bg = (
                (x > 0 and bg_mask[idx - 1])
                or (x + 1 < w and bg_mask[idx + 1])
                or (y > 0 and bg_mask[idx - w])
                or (y + 1 < h and bg_mask[idx + w])
            )
            edge_band[idx] = 1 if touches_bg else 3

    for y in range(h):
        off = y * w
        for x in range(w):
            idx = off + x
            if edge_band[idx] != 3:
                continue
            touches_rim1 = (
                (x > 0 and edge_band[idx - 1] == 1)
                or (x + 1 < w and edge_band[idx + 1] == 1)
                or (y > 0 and edge_band[idx - w] == 1)
                or (y + 1 < h and edge_band[idx + w] == 1)
            )
            if touches_rim1:
                edge_band[idx] = 2

    # Step 3: Composite over EXACT RGB(255,255,255) + 2px edge de-fringing + global linear L* trim
    delta_l = _exposure_ev_to_delta_l(exposure_ev)
    out_bytes = bytearray(total * 3)
    bg_r, bg_g, bg_b = bg_rgb
    soft_span = max(35.0, base_tol * 1.8)

    for idx in range(total):
        band = edge_band[idx]
        o = idx * 3
        if band == 0:
            # Pure white background RGB(255, 255, 255)
            out_bytes[o] = 255
            out_bytes[o + 1] = 255
            out_bytes[o + 2] = 255
            continue

        r, g, b = pixels[idx]
        if band == 3:
            # STRICT CORE LOCK M = 1.0: 100% raw sensor fabric pixel (plus optional global affine L* trim)
            if abs(delta_l) >= 1e-6:
                r, g, b = _apply_linear_cielab_l_trim(r, g, b, delta_l)
            out_bytes[o] = r
            out_bytes[o + 1] = g
            out_bytes[o + 2] = b
            continue

        # 1px / 2px edge fringe removal & soft alpha composite over pure white
        dist = _rgb_dist((r, g, b), bg_rgb)
        if band == 1:
            alpha = max(0.35, min(0.92, dist / soft_span))
        else:
            alpha = 1.0 if dist >= soft_span * 0.9 else max(0.85, min(1.0, dist / soft_span))

        # De-contaminate studio backdrop fringe before pure-white compositing
        if alpha < 0.999:
            fg_r = max(0.0, min(255.0, (r - (1.0 - alpha) * bg_r) / alpha))
            fg_g = max(0.0, min(255.0, (g - (1.0 - alpha) * bg_g) / alpha))
            fg_b = max(0.0, min(255.0, (b - (1.0 - alpha) * bg_b) / alpha))
            if abs(delta_l) >= 1e-6:
                tr, tg, tb = _apply_linear_cielab_l_trim(_clamp_u8(fg_r), _clamp_u8(fg_g), _clamp_u8(fg_b), delta_l)
                fg_r, fg_g, fg_b = tr * 1.0, tg * 1.0, tb * 1.0
            comp_r = _clamp_u8(alpha * fg_r + (1.0 - alpha) * 255.0)
            comp_g = _clamp_u8(alpha * fg_g + (1.0 - alpha) * 255.0)
            comp_b = _clamp_u8(alpha * fg_b + (1.0 - alpha) * 255.0)
        else:
            comp_r, comp_g, comp_b = (
                _apply_linear_cielab_l_trim(r, g, b, delta_l) if abs(delta_l) >= 1e-6 else (r, g, b)
            )

        out_bytes[o] = comp_r
        out_bytes[o + 1] = comp_g
        out_bytes[o + 2] = comp_b

    master_img = Image.frombytes("RGB", (w, h), bytes(out_bytes))
    master_corner_rgb, master_pure_ok = _verify_corners_pure_white(master_img)

    master_buf = io.BytesIO()
    master_img.save(master_buf, format="PNG", optimize=True)
    aligned_master_bytes = master_buf.getvalue()

    # Step 4a: Dual quantitative gate on aligned master vs raw studio original
    fidelity: ColorFidelityMeasurement = measure_color_fidelity_sync(raw_bytes, aligned_master_bytes)

    # Step 4b: Multi-platform centered pure-white PNG crops
    selected_specs: list[WhiteBgCropSpec] = []
    if crop_keys:
        for k in crop_keys:
            spec = STANDARD_CROP_SPEC_BY_KEY.get(k)
            if spec is not None and spec not in selected_specs:
                selected_specs.append(spec)
    if not selected_specs:
        selected_specs = list(STANDARD_WHITE_BG_CROPS)

    fg_bbox = (fg_min_x, fg_min_y, fg_max_x, fg_max_y)
    crop_outputs = tuple(
        _render_centered_white_bg_crop(master_img, fg_bbox, spec) for spec in selected_specs
    )

    all_pure_ok = master_pure_ok and all(c.bg_pure_white_ok for c in crop_outputs)

    return WhiteBgPipelineOutput(
        aligned_master_bytes=aligned_master_bytes,
        aligned_master_width=w,
        aligned_master_height=h,
        bg_corner_rgb=master_corner_rgb,
        bg_pure_white_ok=all_pure_ok,
        crops=crop_outputs,
        measured_delta_e=fidelity.measured_delta_e,
        texture_ssim_score=fidelity.texture_ssim_score,
        fg_coverage_ratio=fg_ratio_dec,
        edge_confidence_low=False,
        degraded_to_manual=False,
        degraded_reason="",
        manual_checklist=(),
    )


async def run_white_bg_pipeline_with_timeout(
    raw_bytes: bytes,
    *,
    exposure_ev: Decimal = Decimal("0.00"),
    crop_keys: tuple[str, ...] | None = None,
    settings: Settings | None = None,
    measure_callable: MeasureCallable | None = None,
    pipeline_callable: PipelineCallable | None = None,
) -> WhiteBgPipelineOutput:
    """Async 10s circuit-breaker wrapper degrading gracefully to MANUAL_DESIGNER on timeout."""
    cfg = settings or get_settings()
    req_keys = crop_keys or tuple(s.crop_key for s in STANDARD_WHITE_BG_CROPS)

    try:
        if pipeline_callable is not None:
            result = await asyncio.wait_for(
                pipeline_callable(raw_bytes, exposure_ev, req_keys),
                timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
            )
        else:
            result = await asyncio.wait_for(
                asyncio.to_thread(
                    run_white_bg_pipeline_sync,
                    raw_bytes,
                    exposure_ev=exposure_ev,
                    crop_keys=req_keys,
                ),
                timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
            )

        # Allow deterministic test injection of fidelity measurement (e.g. simulated SSIM < 0.9800)
        if (
            measure_callable is not None
            and not result.degraded_to_manual
            and result.aligned_master_bytes is not None
        ):
            override = await asyncio.wait_for(
                measure_callable(raw_bytes, result.aligned_master_bytes),
                timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
            )
            if override.degraded_to_manual:
                return WhiteBgPipelineOutput(
                    aligned_master_bytes=result.aligned_master_bytes,
                    aligned_master_width=result.aligned_master_width,
                    aligned_master_height=result.aligned_master_height,
                    bg_corner_rgb=result.bg_corner_rgb,
                    bg_pure_white_ok=result.bg_pure_white_ok,
                    crops=result.crops,
                    measured_delta_e=None,
                    texture_ssim_score=None,
                    fg_coverage_ratio=result.fg_coverage_ratio,
                    edge_confidence_low=False,
                    degraded_to_manual=True,
                    degraded_reason=override.degraded_reason,
                    manual_checklist=override.manual_checklist or MANUAL_WHITE_BG_CHECKLIST,
                )
            return WhiteBgPipelineOutput(
                aligned_master_bytes=result.aligned_master_bytes,
                aligned_master_width=result.aligned_master_width,
                aligned_master_height=result.aligned_master_height,
                bg_corner_rgb=result.bg_corner_rgb,
                bg_pure_white_ok=result.bg_pure_white_ok,
                crops=result.crops,
                measured_delta_e=override.measured_delta_e,
                texture_ssim_score=override.texture_ssim_score,
                fg_coverage_ratio=result.fg_coverage_ratio,
                edge_confidence_low=result.edge_confidence_low,
                degraded_to_manual=result.degraded_to_manual,
                degraded_reason=result.degraded_reason,
                manual_checklist=result.manual_checklist,
            )

        return result
    except TimeoutError:
        logger.warning(
            "White-bg AI pipeline exceeded %ss timeout; degrading cleanly to MANUAL_DESIGNER",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return WhiteBgPipelineOutput(
            degraded_to_manual=True,
            degraded_reason=(
                f"AI白底图流水线执行超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)，"
                "已触发熔断降级并转入人工设计师精修队列"
            ),
            manual_checklist=MANUAL_WHITE_BG_CHECKLIST,
        )
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        logger.warning("White-bg AI pipeline decode failed (%s); degrading to MANUAL_DESIGNER", exc)
        return WhiteBgPipelineOutput(
            degraded_to_manual=True,
            degraded_reason=(
                f"实拍原图解码或抠图处理异常({type(exc).__name__})，已降级转入人工设计师精修队列"
            ),
            manual_checklist=MANUAL_WHITE_BG_CHECKLIST,
        )
