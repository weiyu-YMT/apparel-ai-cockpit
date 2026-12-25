"""10s timeout-guarded AI reorder forecast rationale advisor for DEV-024 (REQ-046)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

import httpx

from app.adapters.base import is_endpoint_configured
from app.core.config import Settings, get_settings
from app.rules.procurement_engine import ReorderForecastOutcome

logger = logging.getLogger(__name__)

LlmForecastCallable = Callable[[str], Awaitable[str]]


def _build_rule_based_forecast_rationale(
    *,
    spu_code: str,
    spu_name: str,
    forecast: ReorderForecastOutcome,
    degraded_reason: str,
) -> str:
    lines = [
        (
            f"【AI追单销量预估依据 · 待采销复核】款号 `{spu_code}`（{spu_name}）建议追单区间："
            f"保守 `{forecast.conservative_qty}件` / 基准 `{forecast.baseline_qty}件` / "
            f"乐观 `{forecast.optimistic_qty}件`。"
        ),
        f"- 降级说明：{degraded_reason}，以下为基于 `RULE-032` 四项数据因子生成的结构化推演：",
    ]
    for item in forecast.basis_items:
        lines.append(f"- **{item.label}**：`{item.value_display}` — {item.detail}")
    if forecast.is_new_style_analogy and forecast.analogy_note:
        lines.append(f"- **新款类比提示**：{forecast.analogy_note}")
    lines.append(f"- **三要素复算公式**：`{forecast.baseline_calc.formula_desc}`")
    return "\n".join(lines)


async def _call_openai_compat_llm(prompt: str, settings: Settings) -> str:
    url = settings.LLM_API_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是女装快反供应链追单分析师。请基于输入的四项数据因子生成简洁中文Markdown追单预估依据，"
                    "严禁捏造任何成本价或未给出的数字。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }
    async with httpx.AsyncClient(timeout=settings.AI_ENGINE_TIMEOUT_SEC) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return str(data["choices"][0]["message"]["content"]).strip()


async def generate_reorder_forecast_rationale(
    *,
    spu_code: str,
    spu_name: str,
    forecast: ReorderForecastOutcome,
    settings: Settings | None = None,
    llm_callable: LlmForecastCallable | None = None,
) -> tuple[str, bool]:
    """Generate 4-factor reorder rationale with strict 10s timeout circuit breaker."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_forecast_rationale(
                spu_code=spu_code,
                spu_name=spu_name,
                forecast=forecast,
                degraded_reason="本地未配置外部LLM密钥，已自动切换规则化四因子预估说明",
            ),
            True,
        )

    prompt = (
        f"款号={spu_code}({spu_name}), 保守={forecast.conservative_qty}, "
        f"基准={forecast.baseline_qty}, 乐观={forecast.optimistic_qty}; "
        + "; ".join(f"{b.label}:{b.value_display}" for b in forecast.basis_items)
    )
    runner = llm_callable if llm_callable is not None else (lambda p: _call_openai_compat_llm(p, cfg))
    try:
        text = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return text.strip(), False
        raise ValueError("empty llm forecast rationale")
    except TimeoutError:
        logger.warning(
            "Procurement forecast AI rationale exceeded %ss timeout; degrading to rule-based draft",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_forecast_rationale(
                spu_code=spu_code,
                spu_name=spu_name,
                forecast=forecast,
                degraded_reason=f"AI预估推演超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Procurement forecast AI rationale failed (%s); degrading to rule-based draft",
            type(exc).__name__,
        )
        return (
            _build_rule_based_forecast_rationale(
                spu_code=spu_code,
                spu_name=spu_name,
                forecast=forecast,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化四因子说明",
            ),
            True,
        )
