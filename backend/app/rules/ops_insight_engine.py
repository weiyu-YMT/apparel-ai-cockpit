"""Pure-Decimal review clustering & work-progress rule engine for DEV-028 (REQ-032 & REQ-043).

Zero floating-point arithmetic anywhere: all ratios use `Decimal` with `ROUND_HALF_UP` and
explicit zero-division guards. Dynamic `CHK-013` thresholds are parsed from `cfg_check_rule_dict`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

_ZERO = Decimal("0.00")
_HUNDRED = Decimal("100.00")
_TWO_DP = Decimal("0.01")
_WHITESPACE_RE = re.compile(r"\s+")

DEFAULT_MIN_UNFINISHED_REASON_LEN = 10

ReviewSentiment = Literal["POSITIVE", "NEUTRAL", "NEGATIVE"]
WorkTaskStatus = Literal["COMPLETED", "IN_PROGRESS", "UNFINISHED", "DELAYED"]


@dataclass(frozen=True, slots=True)
class ThemeSpec:
    """Apparel review clustering dimension taxonomy."""

    code: str
    label: str
    keywords: tuple[str, ...]
    pos_tag: str
    neg_tag: str


REVIEW_THEMES: tuple[ThemeSpec, ...] = (
    ThemeSpec(
        code="FIT_CUT",
        label="版型剪裁",
        keywords=("版型", "显瘦", "修身", "遮肉", "垂感", "剪裁", "收腰", "轮廓", "挺括", "上身效果", "穿搭"),
        pos_tag="版型显瘦垂感佳",
        neg_tag="版型不合身/显胖",
    ),
    ThemeSpec(
        code="FABRIC_FEEL",
        label="面料质感",
        keywords=(
            "面料",
            "布料",
            "手感",
            "柔软",
            "舒服",
            "舒适",
            "透气",
            "真丝",
            "羊毛",
            "纯棉",
            "起球",
            "扎人",
            "缩水",
            "皱",
        ),
        pos_tag="面料柔软透气亲肤",
        neg_tag="面料起球/缩水/易皱",
    ),
    ThemeSpec(
        code="SIZE_ACCURACY",
        label="尺码准度",
        keywords=("尺码", "码数", "偏大", "偏小", "合身", "刚刚好", "标准码", "衣长", "袖长", "肩宽", "腰围"),
        pos_tag="尺码标准合身度高",
        neg_tag="尺码偏小/偏大不准",
    ),
    ThemeSpec(
        code="COLOR_FIDELITY",
        label="色差还原",
        keywords=("颜色", "色差", "显白", "高级感", "实拍", "图片一样", "无色差", "发黄", "暗沉", "掉色"),
        pos_tag="颜色高级显白无色差",
        neg_tag="实物存在色差/易掉色",
    ),
    ThemeSpec(
        code="WORKMANSHIP",
        label="细节做工",
        keywords=("做工", "走线", "线头", "拉链", "纽扣", "扣子", "开线", "卡顿", "脱线", "质感", "精致", "内衬"),
        pos_tag="走线精致细节做工扎实",
        neg_tag="拉链卡顿/线头开线等做工瑕疵",
    ),
    ThemeSpec(
        code="LOGISTICS_SERVICE",
        label="物流与服务",
        keywords=("物流", "发货", "快递", "包装", "客服", "售后", "退换", "慢", "快"),
        pos_tag="发货迅速包装精致",
        neg_tag="发货慢/包装或服务待优化",
    ),
    ThemeSpec(
        code="VALUE_FOR_MONEY",
        label="性价比",
        keywords=("性价比", "划算", "值", "便宜", "贵", "价格", "物超所值", "回购"),
        pos_tag="高性价比复购意愿强",
        neg_tag="性价比感知偏低",
    ),
)

_POSITIVE_LEXICON: tuple[str, ...] = (
    "喜欢",
    "好看",
    "显瘦",
    "舒服",
    "舒适",
    "质感",
    "高级",
    "惊艳",
    "满意",
    "合身",
    "显白",
    "无色差",
    "精致",
    "物超所值",
    "回购",
    "好评",
    "推荐",
    "百搭",
    "垂感",
    "柔软",
    "划算",
)
_NEGATIVE_LEXICON: tuple[str, ...] = (
    "差评",
    "色差",
    "偏小",
    "偏大",
    "缩水",
    "起球",
    "开线",
    "脱线",
    "线头",
    "卡顿",
    "拉链坏",
    "扎人",
    "掉色",
    "破损",
    "太薄",
    "透",
    "退货",
    "失望",
    "廉价",
    "不值",
    "发货慢",
    "难看",
    "显胖",
    "异味",
)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def _safe_pct(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return _ZERO
    return _q2((Decimal(max(numerator, 0)) / Decimal(denominator)) * _HUNDRED)


@dataclass(frozen=True, slots=True)
class MaskedReviewRecord:
    """Strictly PII-masked review unit consumed by the deterministic clustering engine."""

    review_id: str
    channel_code: str
    rating: int
    buyer_nick_masked: str
    content_masked: str
    pii_redacted_types: tuple[str, ...]
    reviewed_at: str


@dataclass(frozen=True, slots=True)
class ClassifiedReviewRecord:
    """Masked review annotated with deterministic sentiment and matched theme tags."""

    review_id: str
    channel_code: str
    rating: int
    sentiment: ReviewSentiment
    theme_codes: tuple[str, ...]
    theme_labels: tuple[str, ...]
    buyer_nick_masked: str
    content_masked: str
    pii_redacted_types: tuple[str, ...]
    reviewed_at: str


@dataclass(frozen=True, slots=True)
class ThemeClusterOutcome:
    """Pure-Decimal metrics for one apparel review dimension."""

    theme_code: str
    theme_label: str
    total_mentions: int
    positive_mentions: int
    negative_mentions: int
    positive_rate_pct: Decimal
    negative_rate_pct: Decimal
    sample_quotes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SellingPointDemandOutcome:
    """One 《卖点-买家需求清单》 entry backed by real masked review quotes."""

    tag: str
    theme_label: str
    mention_cnt: int
    channel_sources: tuple[str, ...]
    sample_quotes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ReviewClusteringOutcome:
    """Full deterministic clustering result for one SPU across 3+ channels."""

    total_reviews_cnt: int
    positive_cnt: int
    neutral_cnt: int
    negative_cnt: int
    positive_rate_pct: Decimal
    negative_rate_pct: Decimal
    classified_reviews: tuple[ClassifiedReviewRecord, ...]
    theme_clusters: tuple[ThemeClusterOutcome, ...]
    selling_points: tuple[SellingPointDemandOutcome, ...]
    buyer_pain_points: tuple[SellingPointDemandOutcome, ...]


def classify_review_sentiment(content_masked: str, rating: int) -> ReviewSentiment:
    """Classify masked review sentiment deterministically using rating + apparel lexicon."""
    pos_hits = sum(1 for kw in _POSITIVE_LEXICON if kw in content_masked)
    neg_hits = sum(1 for kw in _NEGATIVE_LEXICON if kw in content_masked)

    if rating <= 2:
        return "NEGATIVE"
    if rating == 3:
        if neg_hits > pos_hits:
            return "NEGATIVE"
        if pos_hits > neg_hits:
            return "POSITIVE"
        return "NEUTRAL"
    # rating 4 or 5: override to NEGATIVE if strong negative complaint keywords dominate
    if neg_hits >= 2 and neg_hits > pos_hits:
        return "NEGATIVE"
    if neg_hits > 0 and pos_hits == 0:
        return "NEGATIVE"
    return "POSITIVE"


def cluster_masked_reviews(reviews: Sequence[MaskedReviewRecord]) -> ReviewClusteringOutcome:
    """Perform deterministic sentiment + 7-dimension apparel theme clustering (zero float)."""
    classified: list[ClassifiedReviewRecord] = []
    pos_cnt = 0
    neu_cnt = 0
    neg_cnt = 0

    theme_stats: dict[str, dict[str, object]] = {
        spec.code: {
            "spec": spec,
            "total": 0,
            "pos": 0,
            "neg": 0,
            "pos_channels": set(),
            "neg_channels": set(),
            "pos_quotes": [],
            "neg_quotes": [],
            "all_quotes": [],
        }
        for spec in REVIEW_THEMES
    }

    for rev in reviews:
        sentiment = classify_review_sentiment(rev.content_masked, rev.rating)
        if sentiment == "POSITIVE":
            pos_cnt += 1
        elif sentiment == "NEGATIVE":
            neg_cnt += 1
        else:
            neu_cnt += 1

        matched_specs = [
            spec for spec in REVIEW_THEMES if any(kw in rev.content_masked for kw in spec.keywords)
        ]
        if not matched_specs:
            # Default bucket: FIT_CUT for general apparel praise/complaint
            matched_specs = [REVIEW_THEMES[0]]

        snippet = rev.content_masked[:120]
        quote_entry = f"[{rev.channel_code}/{rev.buyer_nick_masked}] {snippet}"

        for spec in matched_specs:
            bucket = theme_stats[spec.code]
            bucket["total"] = int(bucket["total"]) + 1  # type: ignore[call-overload]
            all_q: list[str] = bucket["all_quotes"]  # type: ignore[assignment]
            if len(all_q) < 4:
                all_q.append(quote_entry)
            if sentiment == "POSITIVE":
                bucket["pos"] = int(bucket["pos"]) + 1  # type: ignore[call-overload]
                pos_ch: set[str] = bucket["pos_channels"]  # type: ignore[assignment]
                pos_ch.add(rev.channel_code)
                pos_q: list[str] = bucket["pos_quotes"]  # type: ignore[assignment]
                if len(pos_q) < 3:
                    pos_q.append(quote_entry)
            elif sentiment == "NEGATIVE":
                bucket["neg"] = int(bucket["neg"]) + 1  # type: ignore[call-overload]
                neg_ch: set[str] = bucket["neg_channels"]  # type: ignore[assignment]
                neg_ch.add(rev.channel_code)
                neg_q: list[str] = bucket["neg_quotes"]  # type: ignore[assignment]
                if len(neg_q) < 3:
                    neg_q.append(quote_entry)

        classified.append(
            ClassifiedReviewRecord(
                review_id=rev.review_id,
                channel_code=rev.channel_code,
                rating=rev.rating,
                sentiment=sentiment,
                theme_codes=tuple(s.code for s in matched_specs),
                theme_labels=tuple(s.label for s in matched_specs),
                buyer_nick_masked=rev.buyer_nick_masked,
                content_masked=rev.content_masked,
                pii_redacted_types=rev.pii_redacted_types,
                reviewed_at=rev.reviewed_at,
            )
        )

    total_cnt = len(reviews)
    clusters: list[ThemeClusterOutcome] = []
    selling_points: list[SellingPointDemandOutcome] = []
    pain_points: list[SellingPointDemandOutcome] = []

    for spec in REVIEW_THEMES:
        b = theme_stats[spec.code]
        t_tot = int(b["total"])  # type: ignore[call-overload]
        if t_tot <= 0:
            continue
        t_pos = int(b["pos"])  # type: ignore[call-overload]
        t_neg = int(b["neg"])  # type: ignore[call-overload]
        all_q_list: list[str] = b["all_quotes"]  # type: ignore[assignment]
        clusters.append(
            ThemeClusterOutcome(
                theme_code=spec.code,
                theme_label=spec.label,
                total_mentions=t_tot,
                positive_mentions=t_pos,
                negative_mentions=t_neg,
                positive_rate_pct=_safe_pct(t_pos, t_tot),
                negative_rate_pct=_safe_pct(t_neg, t_tot),
                sample_quotes=tuple(all_q_list),
            )
        )
        if t_pos > 0:
            pos_ch_set: set[str] = b["pos_channels"]  # type: ignore[assignment]
            pos_q_list: list[str] = b["pos_quotes"]  # type: ignore[assignment]
            selling_points.append(
                SellingPointDemandOutcome(
                    tag=spec.pos_tag,
                    theme_label=spec.label,
                    mention_cnt=t_pos,
                    channel_sources=tuple(sorted(pos_ch_set)),
                    sample_quotes=tuple(pos_q_list),
                )
            )
        if t_neg > 0:
            neg_ch_set: set[str] = b["neg_channels"]  # type: ignore[assignment]
            neg_q_list: list[str] = b["neg_quotes"]  # type: ignore[assignment]
            pain_points.append(
                SellingPointDemandOutcome(
                    tag=spec.neg_tag,
                    theme_label=spec.label,
                    mention_cnt=t_neg,
                    channel_sources=tuple(sorted(neg_ch_set)),
                    sample_quotes=tuple(neg_q_list),
                )
            )

    clusters.sort(key=lambda c: (-c.total_mentions, c.theme_code))
    selling_points.sort(key=lambda s: (-s.mention_cnt, s.tag))
    pain_points.sort(key=lambda p: (-p.mention_cnt, p.tag))

    return ReviewClusteringOutcome(
        total_reviews_cnt=total_cnt,
        positive_cnt=pos_cnt,
        neutral_cnt=neu_cnt,
        negative_cnt=neg_cnt,
        positive_rate_pct=_safe_pct(pos_cnt, total_cnt),
        negative_rate_pct=_safe_pct(neg_cnt, total_cnt),
        classified_reviews=tuple(classified),
        theme_clusters=tuple(clusters),
        selling_points=tuple(selling_points),
        buyer_pain_points=tuple(pain_points),
    )


# =====================================================================
# REQ-043 / RULE-031 / CHK-013: Weekly/Monthly Work Progress Evaluator
# =====================================================================


@dataclass(frozen=True, slots=True)
class Chk013Thresholds:
    """Dynamic parameters parsed from `cfg_check_rule_dict(CHK-013)`."""

    min_reason_len: int = DEFAULT_MIN_UNFINISHED_REASON_LEN


def parse_chk013_params(params: Mapping[str, object] | None) -> Chk013Thresholds:
    """Parse `CHK-013` minimum unfinished-reason character count (default 10)."""
    if not params:
        return Chk013Thresholds()
    raw = params.get("min_reason_len")
    if raw is None or isinstance(raw, bool):
        return Chk013Thresholds()
    try:
        val = int(Decimal(str(raw).strip()))
        return Chk013Thresholds(min_reason_len=max(val, 1))
    except (InvalidOperation, ValueError):
        return Chk013Thresholds()


def count_meaningful_chars(text: str | None) -> int:
    """Count non-whitespace characters in `unfinished_reason` (prevents space-padding bypass)."""
    if not text:
        return 0
    return len(_WHITESPACE_RE.sub("", text))


@dataclass(frozen=True, slots=True)
class EvaluatedWorkTask:
    """Single evaluated work-progress plan item."""

    task_id: str
    task_title: str
    completion_status: WorkTaskStatus
    result_summary: str
    delivery_link: str | None
    unfinished_reason: str
    unfinished_reason_char_cnt: int
    is_reason_valid: bool
    expected_finish_date: str | None
    upstream_ticket_no: str | None
    next_action_plan: str


@dataclass(frozen=True, slots=True)
class WorkProgressEvaluation:
    """Pure-Decimal summary of one weekly/monthly work progress report."""

    total_tasks_cnt: int
    completed_tasks_cnt: int
    unfinished_tasks_cnt: int
    unexplained_unfinished_cnt: int
    completion_rate: Decimal
    min_reason_len: int
    tasks: tuple[EvaluatedWorkTask, ...]


def evaluate_work_progress_tasks(
    tasks: Sequence[Mapping[str, object]],
    *,
    min_reason_len: int = DEFAULT_MIN_UNFINISHED_REASON_LEN,
) -> WorkProgressEvaluation:
    """Evaluate completion rate (zero-div safe) and CHK-013 unfinished reason compliance."""
    eff_min = max(int(min_reason_len), 1)
    evaluated: list[EvaluatedWorkTask] = []
    completed_cnt = 0
    unfinished_cnt = 0
    unexplained_cnt = 0

    for idx, raw in enumerate(tasks, start=1):
        task_id = str(raw.get("task_id") or f"T{idx:02d}").strip()
        title = str(raw.get("task_title") or "").strip()
        status_raw = str(raw.get("completion_status") or "UNFINISHED").strip().upper()
        status: WorkTaskStatus = (
            status_raw  # type: ignore[assignment]
            if status_raw in ("COMPLETED", "IN_PROGRESS", "UNFINISHED", "DELAYED")
            else "UNFINISHED"
        )
        res_summary = str(raw.get("result_summary") or "").strip()
        deliv = str(raw.get("delivery_link") or "").strip() or None
        reason = str(raw.get("unfinished_reason") or "").strip()
        exp_date = str(raw.get("expected_finish_date") or "").strip() or None
        up_tkt = str(raw.get("upstream_ticket_no") or "").strip() or None
        next_plan = str(raw.get("next_action_plan") or "").strip()

        char_cnt = count_meaningful_chars(reason)
        if status == "COMPLETED":
            completed_cnt += 1
            reason_valid = True
        else:
            unfinished_cnt += 1
            reason_valid = char_cnt >= eff_min
            if not reason_valid:
                unexplained_cnt += 1

        evaluated.append(
            EvaluatedWorkTask(
                task_id=task_id,
                task_title=title,
                completion_status=status,
                result_summary=res_summary,
                delivery_link=deliv,
                unfinished_reason=reason,
                unfinished_reason_char_cnt=char_cnt,
                is_reason_valid=reason_valid,
                expected_finish_date=exp_date,
                upstream_ticket_no=up_tkt,
                next_action_plan=next_plan,
            )
        )

    total_cnt = len(evaluated)
    return WorkProgressEvaluation(
        total_tasks_cnt=total_cnt,
        completed_tasks_cnt=completed_cnt,
        unfinished_tasks_cnt=unfinished_cnt,
        unexplained_unfinished_cnt=unexplained_cnt,
        completion_rate=_safe_pct(completed_cnt, total_cnt),
        min_reason_len=eff_min,
        tasks=tuple(evaluated),
    )
