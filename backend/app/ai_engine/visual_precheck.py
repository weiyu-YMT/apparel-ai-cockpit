"""4-item pre-publish visual AI QA engine with strict 10s circuit breaker (REQ-024 / CHK-025).

Executes the 4 deterministic/AI visual checks required by RULE-021:
1. `color_hue_consistency`: same-SKC multi-image dominant hue consistency.
2. `image_ocr_forbidden_words`: image OCR Advertising Law & anti-fraud scan (reusing `apparel_standards`).
3. `sku_color_image_match`: SKU color name vs mapped SKC color image semantic color consistency.
4. `dimension_and_margin_compliance`: platform-specific pixel dimensions, aspect ratios & size limits.

Strict 10s timeout circuit breaker (REQ-005 / Redline #5):
Wrapped in `asyncio.wait_for(..., timeout=settings.AI_ENGINE_TIMEOUT_SEC)`; on timeout or upstream
outage, degrades gracefully to `degraded_to_manual=True` + 4-item structured manual QA checklist
(`fallback_error_code=50301`) without ever falsely marking visual QA as PASS.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from app.core.config import Settings, get_settings
from app.core.exceptions import ErrorCode
from app.rules.apparel_standards import FORBIDDEN_AD_WORDS, validate_composition_and_title

logger = logging.getLogger(__name__)

VISUAL_MANUAL_CHECKLIST: tuple[str, ...] = (
    "人工核对同款同色号多张主图/细节图色调色相是否一致，无明显偏色发灰",
    "人工核查所有主图、氛围框及详情切片中是否含广告法极限词（如第一/最/顶级/包治）或虚假材质宣称",
    "人工逐一核对每个 SKU 颜色名称（如藏青色/驼色）与所挂颜色规格图服装实物颜色是否 100% 匹配",
    "人工核查目标平台（抖音/天猫/视频号/小红书）主图 1:1(>=800x800)、3:4(>=750x1000) 及白底图尺寸留白规范",
)

# Semantic color family dictionary for Chinese apparel SKU color-image matching
_COLOR_FAMILIES: dict[str, tuple[str, ...]] = {
    "BLACK": ("黑", "曜石黑", "炭黑", "墨黑", "玄黑", "black"),
    "WHITE": ("白", "米白", "奶白", "象牙白", "本白", "纯白", "月白", "white", "ivory"),
    "NAVY": ("藏青", "藏蓝", "深蓝", "海军蓝", "午夜蓝", "靛蓝", "navy", "dark_blue"),
    "BLUE": ("浅蓝", "天蓝", "雾霾蓝", "牛仔蓝", "宝蓝", "克莱因蓝", "湖蓝", "蓝", "blue"),
    "CAMEL": ("驼", "卡其", "焦糖", "燕麦", "米驼", "浅驼", "奶茶", "沙色", "杏", "camel", "khaki", "beige"),
    "BROWN": ("棕", "咖", "摩卡", "巧克力", "栗", "美拉德", "深咖", "brown", "coffee"),
    "RED": ("酒红", "枣红", "车厘子", "正红", "大红", "砖红", "暗红", "绯红", "红", "red", "burgundy", "wine"),
    "PINK": ("粉", "裸粉", "樱花粉", "橡皮粉", "玫红", "桃粉", "pink", "rose"),
    "GRAY": ("灰", "麻灰", "浅灰", "深灰", "炭灰", "花灰", "银灰", "gray", "grey"),
    "GREEN": ("绿", "军绿", "墨绿", "牛油果", "橄榄绿", "薄荷绿", "浅绿", "青绿", "green"),
    "YELLOW": ("黄", "姜黄", "鹅黄", "柠檬黄", "芥末黄", "yellow"),
    "PURPLE": ("紫", "香芋紫", "丁香紫", "梅子紫", "深紫", "purple", "lavender"),
    "ORANGE": ("橘", "橙", "南瓜", "脏橘", "珊瑚", "orange"),
}

_MAX_RATIO_ERR_PCT = Decimal("1.0")
_ONE_HUNDRED = Decimal("100")
_RATIO_3_4 = Decimal("0.75")


def normalize_color_family(color_text: str | None) -> str | None:
    """Map Chinese/English apparel color label to canonical color family."""
    if not color_text or not color_text.strip():
        return None
    cleaned = color_text.strip().lower()
    # Check specific multi-char families (e.g. NAVY before BLUE)
    for family, keywords in _COLOR_FAMILIES.items():
        if any(kw in cleaned for kw in keywords):
            return family
    return cleaned


@dataclass(frozen=True, slots=True)
class VisualPrecheckInput:
    """Normalized visual QA payload extracted from a listing draft & its visual asset package."""

    spu_code: str
    channel_code: str
    fabric_composition_json: list[dict[str, Any]]
    sku_color_map: dict[str, str]  # skc_color_code -> color_name
    main_1x1_assets: list[dict[str, Any]]
    main_3x4_assets: list[dict[str, Any]]
    white_bg_assets: dict[str, Any]
    skc_color_imgs: dict[str, Any]
    detail_slices: list[dict[str, Any]]
    max_hue_diff: int = 25
    max_image_size_kb: int = 5120


@dataclass(frozen=True, slots=True)
class VisualCheckOutcomeItem:
    """Single item result of the 4 visual prechecks."""

    key: str
    label: str
    passed: bool
    status: str
    detail: str
    annotations: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class VisualPrecheckOutcome:
    """Aggregated outcome of all 4 visual prechecks (or degraded manual checklist on timeout)."""

    passed: bool
    degraded_to_manual: bool = False
    fallback_error_code: int | None = None
    degraded_reason: str | None = None
    items: list[VisualCheckOutcomeItem] = field(default_factory=list)
    failed_items: list[str] = field(default_factory=list)
    manual_checklist: tuple[str, ...] = ()


class VisualAiProvider(Protocol):
    """Pluggable async visual QA provider (replaceable in tests to simulate 10s timeout)."""

    async def evaluate(self, payload: VisualPrecheckInput) -> VisualPrecheckOutcome: ...


def _as_asset_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        return {"url": raw.strip()}
    return {}


def _check_aspect_ratio_ok(width: int, height: int, target_ratio: Decimal) -> bool:
    if width <= 0 or height <= 0:
        return False
    actual = Decimal(width) / Decimal(height)
    err_pct = (abs(actual - target_ratio) / target_ratio) * _ONE_HUNDRED
    return err_pct <= _MAX_RATIO_ERR_PCT


class DefaultVisualAiProvider:
    """Deterministic visual QA evaluator running all 4 RULE-021 checks on package metadata."""

    async def evaluate(self, payload: VisualPrecheckInput) -> VisualPrecheckOutcome:
        results: list[VisualCheckOutcomeItem] = []
        failed_labels: list[str] = []

        # --------------------------------------------------------------
        # 1. Color Hue Consistency across same-SKC / main images
        # --------------------------------------------------------------
        hue_issues: list[str] = []
        hue_annotations: list[dict[str, Any]] = []
        main_hues: list[int] = []
        for idx, raw_img in enumerate(payload.main_1x1_assets + payload.main_3x4_assets):
            meta = _as_asset_dict(raw_img)
            hue = meta.get("dominant_hue")
            if isinstance(hue, int) and not isinstance(hue, bool) and 0 <= hue <= 359:
                main_hues.append(hue)
                if len(main_hues) >= 2:
                    base_hue = main_hues[0]
                    raw_diff = abs(hue - base_hue)
                    circ_diff = min(raw_diff, 360 - raw_diff)
                    if circ_diff > payload.max_hue_diff:
                        hue_issues.append(
                            f"主图#{idx + 1}主色相({hue}°)与首图({base_hue}°)"
                            f"偏差 {circ_diff}° > 阈值 {payload.max_hue_diff}°"
                        )
                        hue_annotations.append(
                            {
                                "url": meta.get("url", ""),
                                "hue": hue,
                                "base_hue": base_hue,
                                "diff_deg": circ_diff,
                            }
                        )
        hue_ok = len(hue_issues) == 0
        results.append(
            VisualCheckOutcomeItem(
                key="color_hue_consistency",
                label="同款色号一致性校验",
                passed=hue_ok,
                status="PASS" if hue_ok else "FAIL",
                detail="同款多图主色相一致性校验通过" if hue_ok else "；".join(hue_issues),
                annotations=hue_annotations,
            )
        )
        if not hue_ok:
            failed_labels.append("同款色号一致性校验")

        # --------------------------------------------------------------
        # 2. Image OCR Forbidden Words & Anti-Fraud Material Check
        # --------------------------------------------------------------
        ocr_issues: list[str] = []
        ocr_annotations: list[dict[str, Any]] = []
        all_images: list[tuple[str, dict[str, Any]]] = []
        for i, raw in enumerate(payload.main_1x1_assets):
            all_images.append((f"1:1主图#{i + 1}", _as_asset_dict(raw)))
        for i, raw in enumerate(payload.main_3x4_assets):
            all_images.append((f"3:4主图#{i + 1}", _as_asset_dict(raw)))
        for k, raw in payload.white_bg_assets.items():
            all_images.append((f"白底图[{k}]", _as_asset_dict(raw)))
        for k, raw in payload.skc_color_imgs.items():
            all_images.append((f"SKU颜色图[{k}]", _as_asset_dict(raw)))
        for i, raw in enumerate(payload.detail_slices):
            all_images.append((f"详情切片#{i + 1}", _as_asset_dict(raw)))

        for slot_label, meta in all_images:
            ocr_text = str(meta.get("ocr_text") or "").strip()
            if not ocr_text:
                continue
            hits: list[str] = []
            for word in FORBIDDEN_AD_WORDS:
                if word in ocr_text and not any(word in h for h in hits):
                    hits.append(word)
            if hits:
                ocr_issues.append(f"{slot_label} OCR 命中广告法违禁/极限词: {', '.join(hits)}")
                ocr_annotations.append(
                    {"slot": slot_label, "url": meta.get("url", ""), "hits": hits}
                )
            if payload.fabric_composition_json:
                comp_res = validate_composition_and_title(
                    fabric_composition=payload.fabric_composition_json,
                    standard_title=ocr_text,
                )
                if comp_res.unverified_material_words:
                    ocr_issues.append(
                        f"{slot_label} OCR 含吊牌未出现/夸大材质词: {', '.join(comp_res.unverified_material_words)}"
                    )
                    ocr_annotations.append(
                        {
                            "slot": slot_label,
                            "url": meta.get("url", ""),
                            "unverified_materials": comp_res.unverified_material_words,
                        }
                    )

        ocr_ok = len(ocr_issues) == 0
        results.append(
            VisualCheckOutcomeItem(
                key="image_ocr_forbidden_words",
                label="页面违禁词OCR检查",
                passed=ocr_ok,
                status="PASS" if ocr_ok else "FAIL",
                detail="全部主图与详情切片OCR零违禁词" if ocr_ok else "；".join(ocr_issues),
                annotations=ocr_annotations,
            )
        )
        if not ocr_ok:
            failed_labels.append("页面违禁词OCR检查")

        # --------------------------------------------------------------
        # 3. SKU Color Name vs Mapped Color Image Semantic Match (TC-020!)
        # --------------------------------------------------------------
        color_issues: list[str] = []
        color_annotations: list[dict[str, Any]] = []
        for skc_code, expected_color_name in payload.sku_color_map.items():
            raw_slot = (
                payload.skc_color_imgs.get(skc_code)
                or payload.skc_color_imgs.get(expected_color_name)
            )
            meta = _as_asset_dict(raw_slot)
            url = str(meta.get("url") or "").strip()
            if not url:
                color_issues.append(f"SKU颜色[{expected_color_name}]({skc_code})缺失对应规格颜色图")
                color_annotations.append({"skc_color_code": skc_code, "expected": expected_color_name})
                continue

            detected_raw = meta.get("detected_color")
            if isinstance(detected_raw, str) and detected_raw.strip():
                expected_fam = normalize_color_family(expected_color_name)
                detected_fam = normalize_color_family(detected_raw)
                if expected_fam and detected_fam and expected_fam != detected_fam:
                    color_issues.append(
                        f"SKU颜色[{expected_color_name}]({skc_code})所挂规格图视觉识别为[{detected_raw}]，颜色错配"
                    )
                    color_annotations.append(
                        {
                            "skc_color_code": skc_code,
                            "expected_color": expected_color_name,
                            "detected_color": detected_raw,
                            "url": url,
                        }
                    )

        color_ok = len(color_issues) == 0
        results.append(
            VisualCheckOutcomeItem(
                key="sku_color_image_match",
                label="SKU与规格颜色图一致性",
                passed=color_ok,
                status="PASS" if color_ok else "FAIL",
                detail="全部在售SKC颜色与所挂规格图视觉颜色一致" if color_ok else "；".join(color_issues),
                annotations=color_annotations,
            )
        )
        if not color_ok:
            failed_labels.append("SKU与规格颜色图一致性")

        # --------------------------------------------------------------
        # 4. Platform-Specific Image Dimensions & Aspect Ratio Compliance
        # --------------------------------------------------------------
        dim_issues: list[str] = []
        dim_annotations: list[dict[str, Any]] = []
        if not payload.main_1x1_assets:
            dim_issues.append("缺少1:1正方形主图")
        else:
            for idx, raw in enumerate(payload.main_1x1_assets):
                meta = _as_asset_dict(raw)
                w, h = meta.get("width"), meta.get("height")
                sz = meta.get("size_kb")
                if (
                    isinstance(w, int)
                    and isinstance(h, int)
                    and (w < 800 or h < 800 or not _check_aspect_ratio_ok(w, h, Decimal("1")))
                ):
                    dim_issues.append(
                        f"1:1主图#{idx + 1}尺寸({w}x{h})不符合平台要求(>=800x800且比例误差<=1%)"
                    )
                    dim_annotations.append({"slot": f"1:1#{idx + 1}", "width": w, "height": h})
                if isinstance(sz, int) and sz > payload.max_image_size_kb:
                    dim_issues.append(
                        f"1:1主图#{idx + 1}体积({sz}KB)超过上限({payload.max_image_size_kb}KB)"
                    )

        if not payload.main_3x4_assets:
            dim_issues.append("缺少3:4竖版主图")
        else:
            for idx, raw in enumerate(payload.main_3x4_assets):
                meta = _as_asset_dict(raw)
                w, h = meta.get("width"), meta.get("height")
                if (
                    isinstance(w, int)
                    and isinstance(h, int)
                    and (w < 750 or h < 1000 or not _check_aspect_ratio_ok(w, h, _RATIO_3_4))
                ):
                    dim_issues.append(
                        f"3:4主图#{idx + 1}尺寸({w}x{h})不符合平台要求(>=750x1000且比例误差<=1%)"
                    )
                    dim_annotations.append({"slot": f"3:4#{idx + 1}", "width": w, "height": h})

        if not payload.white_bg_assets:
            dim_issues.append("缺少纯白底图槽位")

        dim_ok = len(dim_issues) == 0
        results.append(
            VisualCheckOutcomeItem(
                key="dimension_and_margin_compliance",
                label="尺寸与平台规范合规裁剪",
                passed=dim_ok,
                status="PASS" if dim_ok else "FAIL",
                detail=f"{payload.channel_code} 渠道图片尺寸与比例全部达标" if dim_ok else "；".join(dim_issues),
                annotations=dim_annotations,
            )
        )
        if not dim_ok:
            failed_labels.append("尺寸与平台规范合规裁剪")

        return VisualPrecheckOutcome(
            passed=(len(failed_labels) == 0),
            degraded_to_manual=False,
            items=results,
            failed_items=failed_labels,
        )


class VisualPrecheckEngine:
    """Facade wrapping VisualAiProvider with strict 10s asyncio timeout circuit breaker."""

    def __init__(
        self,
        *,
        provider: VisualAiProvider | None = None,
        timeout_sec: float | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._provider = provider if provider is not None else DefaultVisualAiProvider()
        self._timeout_sec = (
            timeout_sec if timeout_sec is not None else cfg.AI_ENGINE_TIMEOUT_SEC
        )

    async def run_four_checks(self, payload: VisualPrecheckInput) -> VisualPrecheckOutcome:
        """Execute 4-item visual QA with strict 10s breaker; degrades to manual checklist on outage."""
        try:
            return await asyncio.wait_for(
                self._provider.evaluate(payload),
                timeout=self._timeout_sec,
            )
        except TimeoutError:
            reason = (
                f"视觉AI前置质检子服务超过 {self._timeout_sec}s 熔断超时，"
                "已自动降级为人工4项逐项核对清单模式"
            )
            logger.warning("VisualPrecheckEngine timeout for %s/%s: %s", payload.spu_code, payload.channel_code, reason)
            return self._build_degraded_outcome(reason)
        except Exception as exc:
            reason = (
                f"视觉AI前置质检子服务暂不可用({type(exc).__name__})，"
                "已自动降级为人工4项逐项核对清单模式"
            )
            logger.warning("VisualPrecheckEngine error for %s/%s: %s", payload.spu_code, payload.channel_code, exc)
            return self._build_degraded_outcome(reason)

    @staticmethod
    def _build_degraded_outcome(reason: str) -> VisualPrecheckOutcome:
        pending_items = [
            VisualCheckOutcomeItem(
                key="color_hue_consistency",
                label="同款色号一致性校验",
                passed=False,
                status="PENDING_MANUAL",
                detail="AI超时降级，待人工核对",
            ),
            VisualCheckOutcomeItem(
                key="image_ocr_forbidden_words",
                label="页面违禁词OCR检查",
                passed=False,
                status="PENDING_MANUAL",
                detail="AI超时降级，待人工核对",
            ),
            VisualCheckOutcomeItem(
                key="sku_color_image_match",
                label="SKU与规格颜色图一致性",
                passed=False,
                status="PENDING_MANUAL",
                detail="AI超时降级，待人工核对",
            ),
            VisualCheckOutcomeItem(
                key="dimension_and_margin_compliance",
                label="尺寸与平台规范合规裁剪",
                passed=False,
                status="PENDING_MANUAL",
                detail="AI超时降级，待人工核对",
            ),
        ]
        return VisualPrecheckOutcome(
            passed=False,
            degraded_to_manual=True,
            fallback_error_code=int(ErrorCode.DEPENDENCY_OR_AI_UNAVAILABLE),
            degraded_reason=reason,
            items=pending_items,
            failed_items=["AI视觉质检超时待人工核对"],
            manual_checklist=VISUAL_MANUAL_CHECKLIST,
        )
