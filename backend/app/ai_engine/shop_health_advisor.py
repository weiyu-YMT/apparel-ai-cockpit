"""10s timeout-guarded AI attribution & joint-review advisor for DEV-027 (REQ-040 & REQ-041).

Strictly adheres to GEMINI.md Redline #6 (`AI_ENGINE_TIMEOUT_SEC = 10` circuit breaker ->
`degraded_to_manual = True` structured rule-based fallback) and RULE-036 (never consumes or
emits any procurement cost/settlement fields).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

import httpx

from app.adapters.base import is_endpoint_configured
from app.core.config import Settings, get_settings
from app.rules.shop_health_engine import ReturnRateOutcome, TrafficAnomalyOutcome

logger = logging.getLogger(__name__)

LlmShopHealthCallable = Callable[[str], Awaitable[str]]


def _build_rule_based_traffic_summary(
    *,
    spu_code: str,
    spu_name: str,
    channel_code: str,
    outcome: TrafficAnomalyOutcome,
    clue_summaries: Sequence[str],
    degraded_reason: str,
) -> str:
    if outcome.sample_skipped:
        return (
            f"【小样本观察】{channel_code} 款号 `{spu_code}`（{spu_name}）当日 UV={outcome.current_uv} "
            "低于最小样本门槛，暂作观察不触发 CHK-009 工单。"
        )
    if not outcome.is_anomalous:
        return (
            f"【流量与转化正常】{channel_code} 款号 `{spu_code}`（{spu_name}）UV 较7日均值变化 "
            f"{outcome.uv_7d_change_pct}%、CVR 变化 {outcome.cvr_7d_change_pct}%，均在配置阈值内。"
        )

    lines = [
        f"【流量/转化异动归因 · 规则兜底】{channel_code} 款号 `{spu_code}`（{spu_name}）触发 CHK-009：",
        f"- 异动指标：{'；'.join(outcome.anomaly_reasons)}",
    ]
    if clue_summaries:
        lines.append(f"- 近48h系统自动关联线索（{len(clue_summaries)}条）：{'；'.join(clue_summaries)}")
    else:
        lines.append("- 近48h系统未检出调价/断码/置顶差评记录，建议排查平台搜索权重、竞品低价冲击及投放计划消耗。")
    lines.append(f"- 降级说明：{degraded_reason}。")
    return "\n".join(lines)


def _build_rule_based_return_advice(
    *,
    spu_code: str,
    spu_name: str,
    channel_code: str,
    outcome: ReturnRateOutcome,
    related_po_nos: Sequence[str],
    degraded_reason: str,
) -> str:
    if outcome.sample_skipped:
        return (
            f"【小样本观察】{channel_code} 款号 `{spu_code}`（{spu_name}）近7日样本单量不足门槛，"
            "暂作观察不误发跨部门 CHK-010 工单。"
        )
    if not outcome.is_anomalous:
        return (
            f"【退货率受控】{channel_code} 款号 `{spu_code}`（{spu_name}）近7日总退款率 "
            f"{outcome.refund_rate_7d}%、退货率 {outcome.return_rate_7d}%、品质退货率 "
            f"{outcome.quality_return_rate_7d}%，均低于预警阈值。"
        )

    po_desc = "、".join(related_po_nos) if related_po_nos else "近15天暂无关联入库采购批次"
    top_desc = (
        "、".join(f"{r.reason_label}({r.ratio_pct}%)" for r in outcome.top_return_reasons)
        if outcome.top_return_reasons
        else "待补录退货原因分布"
    )
    lines = [
        f"【高退货批次联合复盘建议 · 规则兜底】{channel_code} 款号 `{spu_code}`（{spu_name}）触发 CHK-010：",
        f"- 超标指标：{'；'.join(outcome.anomaly_reasons)}",
        f"- 关联近15天采购批次：{po_desc}；TOP退货原因：{top_desc}",
        "- 建议三方协同动作：①运营评估限流/优化详情页尺码与色差说明；②客服与后道仓管立即抽检在库批次；"
        "③若确认大货品质翻车，一键转供应商履约异常档案(REQ-017)追责扣款。",
        f"- 降级说明：{degraded_reason}。",
    ]
    return "\n".join(lines)


async def _call_openai_compat_llm(system_prompt: str, user_prompt: str, settings: Settings) -> str:
    url = settings.LLM_API_BASE_URL.rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.LLM_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    async with httpx.AsyncClient(timeout=settings.AI_ENGINE_TIMEOUT_SEC) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        return str(data["choices"][0]["message"]["content"]).strip()


async def generate_traffic_attribution_summary(
    *,
    spu_code: str,
    spu_name: str,
    channel_code: str,
    outcome: TrafficAnomalyOutcome,
    clue_summaries: Sequence[str],
    settings: Settings | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> tuple[str, bool]:
    """Generate 48h traffic/CVR attribution summary with strict 10s timeout circuit breaker."""
    if not outcome.is_anomalous:
        return (
            _build_rule_based_traffic_summary(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                clue_summaries=clue_summaries,
                degraded_reason="指标正常无需外部大模型归因",
            ),
            False,
        )

    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_traffic_summary(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                clue_summaries=clue_summaries,
                degraded_reason="本地未配置外部LLM密钥，已自动切换规则化48h归因摘要",
            ),
            True,
        )

    prompt = (
        f"渠道={channel_code}, 款号={spu_code}({spu_name}), "
        f"UV变化={outcome.uv_7d_change_pct}%, CVR变化={outcome.cvr_7d_change_pct}%, "
        f"异动={'; '.join(outcome.anomaly_reasons)}, "
        f"近48h线索={'; '.join(clue_summaries) if clue_summaries else '无系统记录'}"
    )
    sys_prompt = (
        "你是女装电商运营增长分析师。请基于真实指标与近48h系统线索输出简明中文归因摘要与排查动作，"
        "严禁捏造未提供的数字或任何采购成本信息。"
    )
    runner = (
        llm_callable
        if llm_callable is not None
        else (lambda p: _call_openai_compat_llm(sys_prompt, p, cfg))
    )
    try:
        text = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return text.strip(), False
        raise ValueError("empty llm traffic attribution")
    except TimeoutError:
        logger.warning(
            "Traffic attribution AI exceeded %ss timeout; degrading to rule-based summary",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_traffic_summary(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                clue_summaries=clue_summaries,
                degraded_reason=f"AI归因分析超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Traffic attribution AI failed (%s); degrading to rule-based summary",
            type(exc).__name__,
        )
        return (
            _build_rule_based_traffic_summary(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                clue_summaries=clue_summaries,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化归因摘要",
            ),
            True,
        )


async def generate_return_joint_review_advice(
    *,
    spu_code: str,
    spu_name: str,
    channel_code: str,
    outcome: ReturnRateOutcome,
    related_po_nos: Sequence[str],
    settings: Settings | None = None,
    llm_callable: LlmShopHealthCallable | None = None,
) -> tuple[str, bool]:
    """Generate 3-party return batch joint-review advice with strict 10s timeout circuit breaker."""
    if not outcome.is_anomalous:
        return (
            _build_rule_based_return_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                related_po_nos=related_po_nos,
                degraded_reason="指标正常无需外部大模型复盘建议",
            ),
            False,
        )

    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_return_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                related_po_nos=related_po_nos,
                degraded_reason="本地未配置外部LLM密钥，已自动切换规则化三方复盘止损建议",
            ),
            True,
        )

    top_str = ", ".join(f"{r.reason_label}:{r.ratio_pct}%" for r in outcome.top_return_reasons)
    prompt = (
        f"渠道={channel_code}, 款号={spu_code}({spu_name}), "
        f"7日总退款率={outcome.refund_rate_7d}%, 退货率={outcome.return_rate_7d}%, "
        f"品质退货率={outcome.quality_return_rate_7d}%, 关联近15天PO={','.join(related_po_nos) or '无'}, "
        f"TOP退货原因={top_str or '未提供'}"
    )
    sys_prompt = (
        "你是女装电商商品与品控复盘顾问。请面向运营主管+客服主管+总经理输出简洁止损建议，"
        "区分尺码表偏差、色差预期偏差与大货批次质量问题，严禁输出或猜测任何采购成本单价。"
    )
    runner = (
        llm_callable
        if llm_callable is not None
        else (lambda p: _call_openai_compat_llm(sys_prompt, p, cfg))
    )
    try:
        text = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return text.strip(), False
        raise ValueError("empty llm return review advice")
    except TimeoutError:
        logger.warning(
            "Return review AI exceeded %ss timeout; degrading to rule-based advice",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_return_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                related_po_nos=related_po_nos,
                degraded_reason=f"AI复盘建议超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Return review AI failed (%s); degrading to rule-based advice",
            type(exc).__name__,
        )
        return (
            _build_rule_based_return_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channel_code=channel_code,
                outcome=outcome,
                related_po_nos=related_po_nos,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化止损建议",
            ),
            True,
        )
