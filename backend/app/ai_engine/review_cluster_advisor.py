"""10s timeout-guarded AI 《卖点-买家需求清单》 advisor for DEV-028 (REQ-032).

Consumes ONLY pre-masked review clusters (zero raw buyer PII) and obeys GEMINI.md Redline #6
(`AI_ENGINE_TIMEOUT_SEC = 10` circuit breaker -> `degraded_to_manual = True` fallback).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence

import httpx

from app.adapters.base import is_endpoint_configured
from app.core.config import Settings, get_settings
from app.rules.ops_insight_engine import ReviewClusteringOutcome

logger = logging.getLogger(__name__)

LlmReviewCallable = Callable[[str], Awaitable[str]]


def _build_rule_based_selling_demand_advice(
    *,
    spu_code: str,
    spu_name: str,
    channels_covered: Sequence[str],
    outcome: ReviewClusteringOutcome,
    degraded_reason: str,
) -> str:
    ch_str = "/".join(channels_covered) if channels_covered else "多渠道"
    lines = [
        (
            f"【卖点-买家需求清单 · 规则聚类兜底】款号 `{spu_code}`（{spu_name}）"
            f"覆盖 {ch_str} 共 `{outcome.total_reviews_cnt}` 条脱敏评价"
            f"（好评率 `{outcome.positive_rate_pct}%` / 差评率 `{outcome.negative_rate_pct}%`）："
        ),
    ]
    if outcome.selling_points:
        top_sp = "；".join(
            f"{sp.tag}({sp.mention_cnt}次)" for sp in outcome.selling_points[:3]
        )
        lines.append(f"- **核心直播/详情卖点**：{top_sp}")
    if outcome.buyer_pain_points:
        top_pp = "；".join(
            f"{pp.tag}({pp.mention_cnt}次)" for pp in outcome.buyer_pain_points[:3]
        )
        lines.append(f"- **高频槽点与改版/预期管理需求**：{top_pp}")
    else:
        lines.append("- **高频槽点**：本批次未检出明显集中负面槽点，可优先复用买家好评原话至直播手卡与详情首屏。")
    lines.append(f"- **降级说明**：{degraded_reason}。")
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
                    "你是女装电商商品卖点与消费者洞察顾问。请基于已脱敏的三渠道聚类数据输出简洁中文Markdown"
                    "《卖点-买家需求清单》（区分直播话术卖点与详情页/版型改进建议），严禁输出任何成本价或隐私信息。"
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


async def generate_selling_point_demand_advice(
    *,
    spu_code: str,
    spu_name: str,
    channels_covered: Sequence[str],
    outcome: ReviewClusteringOutcome,
    settings: Settings | None = None,
    llm_callable: LlmReviewCallable | None = None,
) -> tuple[str, bool]:
    """Generate 《卖点-买家需求清单》 advice with strict 10s timeout circuit breaker."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_selling_demand_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channels_covered=channels_covered,
                outcome=outcome,
                degraded_reason="本地未配置外部LLM密钥，已自动切换词典聚类生成卖点需求清单",
            ),
            True,
        )

    sp_desc = "; ".join(f"{s.tag}:{s.mention_cnt}" for s in outcome.selling_points[:4]) or "无"
    pp_desc = "; ".join(f"{p.tag}:{p.mention_cnt}" for p in outcome.buyer_pain_points[:4]) or "无"
    prompt = (
        f"款号={spu_code}({spu_name}), 渠道={','.join(channels_covered)}, "
        f"总评={outcome.total_reviews_cnt}, 好评率={outcome.positive_rate_pct}%, "
        f"差评率={outcome.negative_rate_pct}%, 核心卖点={sp_desc}, 高频槽点={pp_desc}"
    )
    runner = llm_callable if llm_callable is not None else (lambda p: _call_openai_compat_llm(p, cfg))
    try:
        text = await asyncio.wait_for(runner(prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return text.strip(), False
        raise ValueError("empty llm review insight")
    except TimeoutError:
        logger.warning(
            "Review cluster AI advice exceeded %ss timeout; degrading to deterministic lexicon summary",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_selling_demand_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channels_covered=channels_covered,
                outcome=outcome,
                degraded_reason=f"AI卖点聚类超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Review cluster AI advice failed (%s); degrading to deterministic lexicon summary",
            type(exc).__name__,
        )
        return (
            _build_rule_based_selling_demand_advice(
                spu_code=spu_code,
                spu_name=spu_name,
                channels_covered=channels_covered,
                outcome=outcome,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则词典聚类",
            ),
            True,
        )
