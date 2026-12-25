"""10s timeout-guarded AI attribution advisor for DEV-022 sales & ad ROI reports (REQ-005/006/008)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from decimal import Decimal

import httpx

from app.adapters.base import is_endpoint_configured
from app.core.config import Settings, get_settings
from app.rules.reports_engine import AdPlatformOutcome, SalesChannelOutcome

logger = logging.getLogger(__name__)

LlmDraftCallable = Callable[[str], Awaitable[str]]


def _build_rule_based_sales_draft(
    period_code: str,
    channels: Sequence[SalesChannelOutcome],
    total_net: Decimal,
    total_target: Decimal,
    total_gap: Decimal,
    *,
    degraded_reason: str,
) -> str:
    lines = [
        (
            f"【AI归因草稿 · 待人工复核】周期 `{period_code}` 全渠道净销售额 `{total_net}元`"
            f"（目标 `{total_target}元`，总缺口 `{total_gap}元`）。"
        ),
        f"- 降级说明：{degraded_reason}，以下为基于 `RULE-006` 口径自动生成的结构化复盘草稿：",
    ]
    for ch in channels:
        if ch.status_tag == "NO_TARGET":
            lines.append(
                f"- **{ch.channel_label}**：净销 `{ch.net_sales_amt}元`，"
                "当期未设销售目标（建议运营主管补录考核基线）。"
            )
        elif ch.status_tag == "EXCEEDED":
            lines.append(
                f"- **{ch.channel_label}**：完成度 `{ch.completion_rate}%`"
                f"（超额 `+{ch.excess_amount}元`），建议沉淀主推款打法复用至其余渠道。"
            )
        elif ch.status_tag in ("WARNING", "CRITICAL"):
            lines.append(
                f"- **{ch.channel_label}**：完成度 `{ch.completion_rate}%`，"
                f"缺口 `{ch.gap_amount}元`（退款 `{ch.refund_amt}元`），"
                "建议优先排查高退货款断码/主图点击率及直播排期衔接。"
            )
        else:
            lines.append(
                f"- **{ch.channel_label}**：完成度 `{ch.completion_rate}%`，"
                f"距目标差 `{ch.gap_amount}元`，节奏基本正常。"
            )
    return "\n".join(lines)


def _build_rule_based_ad_roi_draft(
    period_code: str,
    metrics: Sequence[AdPlatformOutcome],
    target_confirmed_by_gm: bool,
    *,
    degraded_reason: str,
) -> str:
    lock_note = "已由总经理签章锁定" if target_confirmed_by_gm else "当前为暂定目标，待总经理确认锁定"
    lines = [
        f"【AI投放漏斗诊断草稿 · 待投放负责人复核】周期 `{period_code}`（ROI目标状态：{lock_note}）。",
        f"- 降级说明：{degraded_reason}，以下为基于 `RULE-008` 漏斗自动诊断建议：",
    ]
    for m in metrics:
        if m.funnel_issue_tag == "NO_SPEND":
            lines.append(f"- **{m.platform_label}**：本期无消耗。")
        elif m.funnel_issue_tag == "ZERO_CONVERSION":
            lines.append(
                f"- **{m.platform_label}**：消耗 `{m.cost}元` 零成交（`ROI=0.00`，置顶预警），"
                "建议立即止损排查落地页与人群定向。"
            )
        elif m.funnel_issue_tag == "LOW_CTR_CREATIVE":
            lines.append(
                f"- **{m.platform_label}**：实际 ROI `{m.actual_roi}` 低于目标 `{m.target_roi}`（差 `{m.roi_diff}`），"
                f"CTR `{m.ctr}%` 偏低，建议优先迭代主图/短视频前3秒素材。"
            )
        elif m.funnel_issue_tag == "LOW_CVR_LANDING":
            lines.append(
                f"- **{m.platform_label}**：实际 ROI `{m.actual_roi}` 低于目标 `{m.target_roi}`（差 `{m.roi_diff}`），"
                f"CVR `{m.cvr}%` 偏低，建议核查主力款断码库存、详情页首屏卖点与价格机制。"
            )
        elif m.funnel_issue_tag == "BELOW_ROI_TARGET":
            lines.append(
                f"- **{m.platform_label}**：实际 ROI `{m.actual_roi}` 低于目标 `{m.target_roi}`"
                f"（差 `{m.roi_diff}`），建议收紧出价与无效计划。"
            )
        else:
            lines.append(
                f"- **{m.platform_label}**：实际 ROI `{m.actual_roi}` 达标"
                f"（超目标 `+{m.roi_diff}`，CTR `{m.ctr}%` / CVR `{m.cvr}%`），可适度扩量。"
            )
    return "\n".join(lines)


async def _call_openai_compat_llm(prompt: str, settings: Settings) -> str:
    """Call configured OpenAI-compatible LLM endpoint (only when non-placeholder URL & key exist)."""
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
                "content": "你是女装多渠道电商经营分析师。输出简洁客观的中文Markdown归因草稿，绝不编造输入之外的数值。",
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


async def generate_sales_diagnosis_draft(
    *,
    period_code: str,
    channels: Sequence[SalesChannelOutcome],
    total_net: Decimal,
    total_target: Decimal,
    total_gap: Decimal,
    settings: Settings | None = None,
    llm_callable: LlmDraftCallable | None = None,
) -> tuple[str, bool]:
    """Generate sales gap AI draft with strict 10s timeout circuit breaker -> `(draft, degraded)`."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_sales_draft(
                period_code,
                channels,
                total_net,
                total_target,
                total_gap,
                degraded_reason="本地未配置外部LLM密钥，已自动切换规则化人工复核草稿",
            ),
            True,
        )

    prompt = (
        f"周期={period_code}, 总净销={total_net}, 总目标={total_target}, 总缺口={total_gap}; "
        + "; ".join(
            f"{c.channel_label}(净销{c.net_sales_amt}/目标{c.target_amt}/完成度{c.completion_rate}%/缺口{c.gap_amount})"
            for c in channels
        )
    )
    runner = llm_callable if llm_callable is not None else (lambda p: _call_openai_compat_llm(p, cfg))
    try:
        draft = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if draft and draft.strip():
            return draft.strip(), False
        raise ValueError("empty llm draft")
    except TimeoutError:
        logger.warning(
            "Sales AI diagnosis exceeded %ss timeout; degrading to rule-based draft",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_sales_draft(
                period_code,
                channels,
                total_net,
                total_target,
                total_gap,
                degraded_reason=f"AI分析超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning("Sales AI diagnosis failed (%s); degrading to rule-based draft", type(exc).__name__)
        return (
            _build_rule_based_sales_draft(
                period_code,
                channels,
                total_net,
                total_target,
                total_gap,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化草稿",
            ),
            True,
        )


async def generate_ad_roi_advice_draft(
    *,
    period_code: str,
    metrics: Sequence[AdPlatformOutcome],
    target_confirmed_by_gm: bool,
    settings: Settings | None = None,
    llm_callable: LlmDraftCallable | None = None,
) -> tuple[str, bool]:
    """Generate ad ROI funnel AI draft with strict 10s timeout breaker -> `(draft, degraded)`."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_ad_roi_draft(
                period_code,
                metrics,
                target_confirmed_by_gm,
                degraded_reason="本地未配置外部LLM密钥，已自动切换规则化漏斗诊断草稿",
            ),
            True,
        )

    prompt = f"周期={period_code}; " + "; ".join(
        f"{m.platform_label}(消耗{m.cost}/GMV{m.gmv}/ROI{m.actual_roi}vs目标{m.target_roi}/CTR{m.ctr}%/CVR{m.cvr}%)"
        for m in metrics
    )
    runner = llm_callable if llm_callable is not None else (lambda p: _call_openai_compat_llm(p, cfg))
    try:
        draft = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if draft and draft.strip():
            return draft.strip(), False
        raise ValueError("empty llm draft")
    except TimeoutError:
        logger.warning(
            "Ad ROI AI advice exceeded %ss timeout; degrading to rule-based draft",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_ad_roi_draft(
                period_code,
                metrics,
                target_confirmed_by_gm,
                degraded_reason=f"AI分析超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning("Ad ROI AI advice failed (%s); degrading to rule-based draft", type(exc).__name__)
        return (
            _build_rule_based_ad_roi_draft(
                period_code,
                metrics,
                target_confirmed_by_gm,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化草稿",
            ),
            True,
        )
