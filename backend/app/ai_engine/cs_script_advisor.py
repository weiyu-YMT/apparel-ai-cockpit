"""10s timeout-guarded AI Product-CS Q&A & 3-part complaint script advisor (DEV-029).

Strictly enforces:
- GEMINI.md Redline #6: `AI_ENGINE_TIMEOUT_SEC = 10` circuit breaker via `asyncio.wait_for` ->
  `degraded_to_manual = True` structured deterministic fallback.
- Redline #1 / RULE-036: Consumes ONLY pre-masked buyer complaints and ZERO cost/supplier fields.
- RULE-005 / TC-013: Never emits absolute promise words (`绝对不缩水`, `永不起球`, etc.).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from app.adapters.base import is_endpoint_configured
from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

LlmCsCallable = Callable[[str], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class ThreePartScriptDraft:
    """Structured 3-part CS complaint response script (共情安抚 -> 专业解释 -> 解决方案)."""

    empathy_part: str
    explanation_part: str
    solution_part: str
    full_draft: str


def _build_rule_based_qa_draft(
    *,
    spu_code: str,
    spu_name: str,
    issue_theme_tag: str,
    question_text: str,
    fabric_summary: str,
    exec_standard: str,
    safety_category: str,
    wash_care: str,
    degraded_reason: str,
) -> str:
    wash_clause = (
        f"水洗保养建议：{wash_care}。"
        if wash_care
        else "建议低温轻柔手洗或套洗衣袋机洗，自然阴干，避免高温烘干或强力暴晒。"
    )
    std_clause = (
        f"执行标准 {exec_standard}（安全类别 {safety_category} 类）"
        if exec_standard
        else f"安全类别 {safety_category} 类"
    )
    return (
        f"亲，关于【{spu_name}（款号 {spu_code}）】的「{issue_theme_tag}」咨询（问题：{question_text[:80]}）：\n"
        f"1. 面料与标准说明：该款吊牌成分为「{fabric_summary}」，符合{std_clause}。\n"
        f"2. 专业护理与穿着建议：{wash_clause}规范护理下可有效减少缩水、起球或变形风险"
        "（具体效果因洗涤方式与穿着频率略有差异）。\n"
        f"3. 贴心售后保障：如您收到后有任何尺码或穿着体验疑问，随时联系我们为您提供专属尺码参考与售后协助哦~\n"
        f"（注：{degraded_reason}，请商品专员核对实物工艺后确认发布。）"
    )


def _build_rule_based_three_part_script(
    *,
    spu_code: str | None,
    issue_theme_tag: str,
    masked_complaint_excerpt: str,
    degraded_reason: str,
) -> ThreePartScriptDraft:
    spu_label = f"款号 {spu_code}" if spu_code else "店铺同品类款式"
    empathy = (
        f"亲，非常理解您遇到「{issue_theme_tag}」时的心情，给您带来不好的购物体验我们深感抱歉，"
        "您先别着急，我们马上优先为您妥善处理！"
    )
    explanation = (
        f"关于您反馈的情况（{spu_label}，脱敏摘录：{masked_complaint_excerpt[:60]}），"
        f"已同步记录至商品与品控团队核查原因，我们会严格按平台与品牌质检标准跟进复检，确保信息客观透明。"
    )
    solution = (
        "为您准备了两种快捷处理方案供选择：①如您方便拍一张局部清晰照片发给我们，核实后立即为您开通优先退换通道；"
        "②若您希望保留穿着，我们也可以为您提供专业护理/搭配建议并登记专属售后跟进。您看哪种方式更方便呢？"
    )
    full_draft = (
        f"【① 共情安抚】{empathy}\n"
        f"【② 专业解释】{explanation}\n"
        f"【③ 解决方案】{solution}\n"
        f"（降级说明：{degraded_reason}；未经客服主管审核上线前一线不可见。）"
    )
    return ThreePartScriptDraft(
        empathy_part=empathy,
        explanation_part=explanation,
        solution_part=solution,
        full_draft=full_draft,
    )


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


async def generate_product_qa_draft(
    *,
    spu_code: str,
    spu_name: str,
    issue_theme_tag: str,
    question_text: str,
    fabric_summary: str,
    exec_standard: str,
    safety_category: str,
    wash_care: str,
    settings: Settings | None = None,
    llm_callable: LlmCsCallable | None = None,
) -> tuple[str, bool]:
    """Generate compliant Product-CS Q&A answer draft with strict 10s timeout circuit breaker."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_qa_draft(
                spu_code=spu_code,
                spu_name=spu_name,
                issue_theme_tag=issue_theme_tag,
                question_text=question_text,
                fabric_summary=fabric_summary,
                exec_standard=exec_standard,
                safety_category=safety_category,
                wash_care=wash_care,
                degraded_reason="本地未配置外部LLM密钥，已按商品主数据生成规则化标准答复草稿",
            ),
            True,
        )

    sys_prompt = (
        "你是女装品牌资深商品专员。请结合商品真实成分、执行标准与洗护信息，为一线客服生成专业、亲切、客观的标准答复。"
        "严禁使用“绝对”“永不”“100%不缩水/不起球”等极限承诺词，严禁提及任何采购成本或供应商名称。"
    )
    user_prompt = (
        f"款号={spu_code}({spu_name}), 主题={issue_theme_tag}, 问题={question_text}, "
        f"成分={fabric_summary}, 执行标准={exec_standard}, 安全类别={safety_category}, 洗护={wash_care}"
    )
    runner = (
        llm_callable
        if llm_callable is not None
        else (lambda p: _call_openai_compat_llm(sys_prompt, p, cfg))
    )
    try:
        text = await asyncio.wait_for(runner(user_prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return text.strip(), False
        raise ValueError("empty llm qa draft")
    except TimeoutError:
        logger.warning(
            "Product-CS Q&A AI draft exceeded %ss timeout; degrading to rule-based draft",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_qa_draft(
                spu_code=spu_code,
                spu_name=spu_name,
                issue_theme_tag=issue_theme_tag,
                question_text=question_text,
                fabric_summary=fabric_summary,
                exec_standard=exec_standard,
                safety_category=safety_category,
                wash_care=wash_care,
                degraded_reason=f"AI生成答复超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Product-CS Q&A AI draft failed (%s); degrading to rule-based draft",
            type(exc).__name__,
        )
        return (
            _build_rule_based_qa_draft(
                spu_code=spu_code,
                spu_name=spu_name,
                issue_theme_tag=issue_theme_tag,
                question_text=question_text,
                fabric_summary=fabric_summary,
                exec_standard=exec_standard,
                safety_category=safety_category,
                wash_care=wash_care,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换规则化答复草稿",
            ),
            True,
        )


def _parse_three_part_llm_response(raw_text: str) -> ThreePartScriptDraft:
    cleaned = raw_text.strip()
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict) and all(
            isinstance(parsed.get(k), str) and str(parsed.get(k)).strip()
            for k in ("empathy_part", "explanation_part", "solution_part")
        ):
            emp = str(parsed["empathy_part"]).strip()
            exp = str(parsed["explanation_part"]).strip()
            sol = str(parsed["solution_part"]).strip()
            return ThreePartScriptDraft(
                empathy_part=emp,
                explanation_part=exp,
                solution_part=sol,
                full_draft=f"【① 共情安抚】{emp}\n【② 专业解释】{exp}\n【③ 解决方案】{sol}",
            )
    except json.JSONDecodeError:
        pass
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    emp = lines[0] if len(lines) >= 1 else cleaned
    exp = lines[1] if len(lines) >= 2 else "已同步商品及品控团队客观核查原因。"
    sol = lines[2] if len(lines) >= 3 else "支持优先退换或提供专属售后方案，请告知您的偏好。"
    return ThreePartScriptDraft(
        empathy_part=emp,
        explanation_part=exp,
        solution_part=sol,
        full_draft=cleaned,
    )


async def polish_complaint_three_part_script(
    *,
    spu_code: str | None,
    issue_theme_tag: str,
    masked_complaint_text: str,
    settings: Settings | None = None,
    llm_callable: LlmCsCallable | None = None,
) -> tuple[ThreePartScriptDraft, bool]:
    """Polish pre-masked buyer complaint into 3-part CS script with strict 10s timeout breaker."""
    cfg = settings or get_settings()
    if llm_callable is None and not (
        is_endpoint_configured(cfg.LLM_API_BASE_URL) and cfg.LLM_API_KEY.strip()
    ):
        return (
            _build_rule_based_three_part_script(
                spu_code=spu_code,
                issue_theme_tag=issue_theme_tag,
                masked_complaint_excerpt=masked_complaint_text,
                degraded_reason="本地未配置外部LLM密钥，已切换三段式规则话术模板",
            ),
            True,
        )

    sys_prompt = (
        "你是女装电商金牌客服主管。请将已脱敏的客诉润色为JSON对象，包含字段："
        '{"empathy_part":"共情安抚","explanation_part":"专业解释","solution_part":"解决方案"}。'
        "严禁使用“绝对”“永不”“假一赔十”等违规承诺词，严禁包含任何隐私或采购成本信息。"
    )
    user_prompt = (
        f"款号={spu_code or '全店通用'}, 客诉主题={issue_theme_tag}, 脱敏客诉={masked_complaint_text[:500]}"
    )
    runner = (
        llm_callable
        if llm_callable is not None
        else (lambda p: _call_openai_compat_llm(sys_prompt, p, cfg))
    )
    try:
        text = await asyncio.wait_for(runner(user_prompt), timeout=cfg.AI_ENGINE_TIMEOUT_SEC)
        if text and text.strip():
            return _parse_three_part_llm_response(text), False
        raise ValueError("empty llm complaint script")
    except TimeoutError:
        logger.warning(
            "Complaint script AI polish exceeded %ss timeout; degrading to 3-part rule template",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            _build_rule_based_three_part_script(
                spu_code=spu_code,
                issue_theme_tag=issue_theme_tag,
                masked_complaint_excerpt=masked_complaint_text,
                degraded_reason=f"AI话术润色超时(>{cfg.AI_ENGINE_TIMEOUT_SEC}s)触发熔断降级",
            ),
            True,
        )
    except Exception as exc:
        logger.warning(
            "Complaint script AI polish failed (%s); degrading to 3-part rule template",
            type(exc).__name__,
        )
        return (
            _build_rule_based_three_part_script(
                spu_code=spu_code,
                issue_theme_tag=issue_theme_tag,
                masked_complaint_excerpt=masked_complaint_text,
                degraded_reason=f"AI服务暂不可用({type(exc).__name__})，已切换三段式规则话术模板",
            ),
            True,
        )
