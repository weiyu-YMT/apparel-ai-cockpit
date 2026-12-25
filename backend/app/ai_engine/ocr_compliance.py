"""Hangtag/wash-label OCR compliance engine with strict 10s timeout circuit breaker (REQ-005/011)."""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

import httpx

from app.core.config import Settings, get_settings
from app.rules.apparel_standards import COLLOQUIAL_FIBER_ALIASES

logger = logging.getLogger(__name__)

_PART_HEADER_RE = re.compile(r"(面料|里料|填充物|拼接料|罗纹|胆布|配料|主料|辅料)\s*[:：]?")
_FIBER_PCT_RE = re.compile(r"([\u4e00-\u9fa5A-Za-z]+?)\s*(\d+(?:\.\d+)?)\s*[%％]")
_ONE_DECIMAL = Decimal("0.1")

DEFAULT_MANUAL_CHECKLIST: tuple[str, ...] = (
    "人工核对实物吊牌/水洗唛与录入分部位面料成分名称（GB/T 29862 学名）是否逐字一致",
    "人工确认每个独立部位（面料/里料/填充物等）纤维百分比加总精确等于 100.0%",
    "人工确认商品标题未出现实物吊牌中不存在的高价值材质词（如羊绒/真丝/鹅绒等）",
    "人工确认执行标准号为现行有效国标/行标且 GB 18401 安全类别符合贴身穿着规范",
)


class OcrProvider(Protocol):
    """Pluggable OCR backend protocol (external PaddleOCR HTTP microservice or test stub)."""

    async def extract_text(self, image_url: str) -> str: ...


@dataclass(frozen=True, slots=True)
class OcrVerificationOutcome:
    """Structured OCR extraction & hangtag-vs-entered composition diff outcome."""

    ocr_executed: bool
    degraded_to_manual: bool
    degraded_reason: str | None = None
    raw_ocr_text: str = ""
    extracted_parts: list[dict[str, Any]] = field(default_factory=list)
    ocr_diff_warnings: list[str] = field(default_factory=list)
    manual_checklist: tuple[str, ...] = ()


def parse_hangtag_composition_text(raw_text: str) -> list[dict[str, Any]]:
    """Parse Chinese hangtag OCR text into structured per-part Decimal fiber percentages.

    Example input:
        "面料：绵羊毛85% 桑蚕丝15%\\n里料：聚酯纤维100%"
    Output:
        [
            {"part": "面料", "fibers": [{"name": "绵羊毛", "pct": "85.0"}, {"name": "桑蚕丝", "pct": "15.0"}]},
            {"part": "里料", "fibers": [{"name": "聚酯纤维", "pct": "100.0"}]},
        ]
    """
    if not raw_text or not raw_text.strip():
        return []

    cleaned = raw_text.replace("；", "\n").replace(";", "\n").replace("/", "\n")
    parts_order: list[str] = []
    parts_map: dict[str, list[dict[str, str]]] = {}

    current_part = "面料"
    for line in cleaned.splitlines():
        segment = line.strip()
        if not segment:
            continue
        header_match = _PART_HEADER_RE.search(segment)
        if header_match:
            current_part = header_match.group(1)
            segment = segment[header_match.end() :].strip()

        matches = _FIBER_PCT_RE.findall(segment)
        if not matches:
            continue
        if current_part not in parts_map:
            parts_order.append(current_part)
            parts_map[current_part] = []
        for raw_name, raw_pct in matches:
            fname = raw_name.strip().lstrip(":：,，、 ")
            try:
                pct_dec = Decimal(raw_pct).quantize(_ONE_DECIMAL)
            except InvalidOperation:
                continue
            parts_map[current_part].append({"name": fname, "pct": str(pct_dec)})

    return [{"part": part, "fibers": parts_map[part]} for part in parts_order if parts_map[part]]


def _parts_to_lookup(parts: list[dict[str, Any]]) -> dict[str, dict[str, Decimal]]:
    lookup: dict[str, dict[str, Decimal]] = {}
    for entry in parts:
        part_name = str(entry.get("part", "")).strip() or "面料"
        fiber_dict = lookup.setdefault(part_name, {})
        for f_item in entry.get("fibers", []):
            fname = str(f_item.get("name", "")).strip()
            # Map colloquial OCR outputs only if exact academic alias is unambiguous? Keep literal for strict diff!
            raw_pct = str(f_item.get("pct", "0")).strip().rstrip("%％")
            try:
                pct_dec = Decimal(raw_pct).quantize(_ONE_DECIMAL)
            except InvalidOperation:
                continue
            fiber_dict[fname] = fiber_dict.get(fname, Decimal("0.0")) + pct_dec
    return lookup


def compare_ocr_with_entered_composition(
    ocr_parts: list[dict[str, Any]],
    entered_parts: list[dict[str, Any]],
) -> list[str]:
    """Compare OCR-extracted hangtag composition with user-entered composition using Decimal."""
    if not ocr_parts:
        return []

    ocr_map = _parts_to_lookup(ocr_parts)
    entered_map = _parts_to_lookup(entered_parts)
    warnings: list[str] = []

    all_parts = sorted(set(ocr_map.keys()) | set(entered_map.keys()))
    for part in all_parts:
        ocr_fibers = ocr_map.get(part)
        ent_fibers = entered_map.get(part)
        if ocr_fibers is None:
            warnings.append(f"录入部位[{part}]在吊牌OCR结果中未识别到，请人工核对吊牌原图")
            continue
        if ent_fibers is None:
            warnings.append(f"吊牌OCR识别到[{part}]部位成分，但商品主数据尚未录入该部位")
            continue

        all_fibers = sorted(set(ocr_fibers.keys()) | set(ent_fibers.keys()))
        for fiber in all_fibers:
            o_pct = ocr_fibers.get(fiber)
            e_pct = ent_fibers.get(fiber)
            if o_pct is None:
                warnings.append(f"[{part}]录入纤维[{fiber} {e_pct}%]在吊牌OCR结果中不存在")
            elif e_pct is None:
                alias_hint = (
                    f"（注意吊牌俗称[{fiber}]应规范为[{COLLOQUIAL_FIBER_ALIASES[fiber]}]）"
                    if fiber in COLLOQUIAL_FIBER_ALIASES
                    else ""
                )
                warnings.append(
                    f"[{part}]吊牌OCR识别到[{fiber} {o_pct}%]，但主数据成分表中缺失{alias_hint}"
                )
            elif o_pct != e_pct:
                warnings.append(
                    f"[{part}]纤维[{fiber}]录入比例 {e_pct}% 与吊牌OCR识别 {o_pct}% 不一致"
                )

    return warnings


class HttpOcrProvider:
    """Async HTTP OCR client targeting optional external PaddleOCR microservice."""

    def __init__(
        self,
        service_url: str,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._service_url = service_url.strip()
        self._injected_client = http_client

    async def extract_text(self, image_url: str) -> str:
        payload = {"image_url": image_url}
        if self._injected_client is not None:
            resp = await self._injected_client.post(self._service_url, json=payload)
        else:
            async with httpx.AsyncClient() as client:
                resp = await client.post(self._service_url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return str(data.get("text", "") or data.get("ocr_text", ""))


class OcrComplianceEngine:
    """Orchestrates hangtag OCR with strict 10s `asyncio.wait_for` degradation (REQ-005)."""

    def __init__(
        self,
        *,
        provider: OcrProvider | None = None,
        settings: Settings | None = None,
        timeout_sec: float | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._timeout_sec = (
            timeout_sec if timeout_sec is not None else self._settings.AI_ENGINE_TIMEOUT_SEC
        )
        if provider is not None:
            self._provider: OcrProvider | None = provider
        elif self._settings.OCR_SERVICE_URL.strip():
            self._provider = HttpOcrProvider(self._settings.OCR_SERVICE_URL)
        else:
            self._provider = None

    async def verify_hangtag(
        self,
        *,
        hangtag_img_url: str | None,
        entered_composition: list[dict[str, Any]],
        hangtag_ocr_text: str | None = None,
    ) -> OcrVerificationOutcome:
        """Verify hangtag image against entered composition with 10s circuit-breaker fallback."""
        # Fast path: structured OCR text already extracted/supplied by caller or upstream OCR pipeline
        if hangtag_ocr_text is not None and hangtag_ocr_text.strip():
            raw_clean = hangtag_ocr_text.strip()
            extracted = parse_hangtag_composition_text(raw_clean)
            if not extracted:
                return OcrVerificationOutcome(
                    ocr_executed=True,
                    degraded_to_manual=True,
                    degraded_reason=(
                        "吊牌OCR文本未识别出有效纤维成分百分比（图片模糊或缺少成分字段），"
                        "已自动降级为人工逐项核对清单"
                    ),
                    raw_ocr_text=raw_clean,
                    extracted_parts=[],
                    ocr_diff_warnings=[],
                    manual_checklist=DEFAULT_MANUAL_CHECKLIST,
                )
            diffs = compare_ocr_with_entered_composition(extracted, entered_composition)
            return OcrVerificationOutcome(
                ocr_executed=True,
                degraded_to_manual=False,
                raw_ocr_text=raw_clean,
                extracted_parts=extracted,
                ocr_diff_warnings=diffs,
            )

        if not (hangtag_img_url and hangtag_img_url.strip()):
            return OcrVerificationOutcome(
                ocr_executed=False,
                degraded_to_manual=True,
                degraded_reason="未上传吊牌实拍图URL，已切换人工自检核对模式",
                manual_checklist=DEFAULT_MANUAL_CHECKLIST,
            )

        if self._provider is None:
            return OcrVerificationOutcome(
                ocr_executed=False,
                degraded_to_manual=True,
                degraded_reason="外部AI OCR服务未配置(OCR_SERVICE_URL为空)，已自动降级为人工逐项核对清单",
                manual_checklist=DEFAULT_MANUAL_CHECKLIST,
            )

        try:
            raw_text = await asyncio.wait_for(
                self._provider.extract_text(hangtag_img_url.strip()),
                timeout=self._timeout_sec,
            )
        except TimeoutError:
            logger.warning(
                "Hangtag OCR timed out after %.1fs; degrading cleanly to manual checklist.",
                self._timeout_sec,
            )
            return OcrVerificationOutcome(
                ocr_executed=False,
                degraded_to_manual=True,
                degraded_reason=f"AI OCR预检服务响应超时(>{self._timeout_sec:.0f}s)，已自动降级为人工逐项核对清单",
                manual_checklist=DEFAULT_MANUAL_CHECKLIST,
            )
        except Exception as exc:
            safe_msg = self._settings.sanitize_text(f"{type(exc).__name__}: {exc}")
            logger.warning("Hangtag OCR failed (%s); degrading to manual checklist.", safe_msg)
            return OcrVerificationOutcome(
                ocr_executed=False,
                degraded_to_manual=True,
                degraded_reason=f"AI OCR预检服务暂不可用({safe_msg})，已自动降级为人工逐项核对清单",
                manual_checklist=DEFAULT_MANUAL_CHECKLIST,
            )

        raw_clean = (raw_text or "").strip()
        extracted = parse_hangtag_composition_text(raw_clean)
        if not extracted:
            return OcrVerificationOutcome(
                ocr_executed=True,
                degraded_to_manual=True,
                degraded_reason=(
                    "AI OCR未从吊牌图片中识别出有效纤维成分百分比（图片模糊或无文字），"
                    "已自动降级为人工逐项核对清单"
                ),
                raw_ocr_text=raw_clean,
                extracted_parts=[],
                ocr_diff_warnings=[],
                manual_checklist=DEFAULT_MANUAL_CHECKLIST,
            )
        diffs = compare_ocr_with_entered_composition(extracted, entered_composition)
        return OcrVerificationOutcome(
            ocr_executed=True,
            degraded_to_manual=False,
            raw_ocr_text=raw_clean,
            extracted_parts=extracted,
            ocr_diff_warnings=diffs,
        )
