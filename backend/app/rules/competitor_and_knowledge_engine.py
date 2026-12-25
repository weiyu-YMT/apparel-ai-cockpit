"""Pure-Decimal deterministic engines for DEV-032 (REQ-007, REQ-033, REQ-044).

Zero floating-point arithmetic anywhere: all monetary averages, negative mention rates, diffs,
and ratios use `Decimal` with `ROUND_HALF_UP` and explicit zero-division guards.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from app.rules.ops_insight_engine import (
    REVIEW_THEMES,
    ReviewClusteringOutcome,
)

_ZERO = Decimal("0.00")
_TWO_DP = Decimal("0.01")
_HUNDRED = Decimal("100.00")
_MAX_RATIO = Decimal("99.99")

DEFAULT_CHK005_MIN_SAMPLE_SIZE = 20
DEFAULT_CHK005_MIN_SELF_NEG_PCT = Decimal("10.00")
DEFAULT_CHK005_MIN_RATIO = Decimal("2.00")
DEFAULT_CHK014_WINDOW_DAYS = 30
DEFAULT_CHK014_MIN_REPEAT_CNT = 3

KnowledgeApiCategory = Literal["SOP_REVIEW", "WEEKLY_SELLING_POINT", "AI_PROMPT_TEMPLATE"]
KnowledgeDbCategory = Literal["KNOWLEDGE_SOP", "WEEKLY_NEW_SELLING_PT", "AI_PROMPT_TEMPLATE"]


@dataclass(frozen=True, slots=True)
class CompetitorBrandSpec:
    """Whitelisted competitor flagship store definition (`SUM-015` / `REQ-007`)."""

    brand_code: str
    shop_name: str
    aliases: tuple[str, ...]


CANONICAL_COMPETITOR_BRANDS: tuple[CompetitorBrandSpec, ...] = (
    CompetitorBrandSpec(
        brand_code="JNBY",
        shop_name="JNBY官方旗舰店",
        aliases=("JNBY", "JNBY官方旗舰店", "江南布衣", "江南布衣官方旗舰店"),
    ),
    CompetitorBrandSpec(
        brand_code="AP",
        shop_name="AP官方旗舰店",
        aliases=("AP", "AP官方旗舰店", "A.P", "A.P."),
    ),
    CompetitorBrandSpec(
        brand_code="致知",
        shop_name="致知服饰旗舰店",
        aliases=("致知", "致知服饰", "致知服饰旗舰店", "致知官方旗舰店", "ZHIZHI"),
    ),
    CompetitorBrandSpec(
        brand_code="麦檬",
        shop_name="麦檬官方旗舰店",
        aliases=("麦檬", "麦檬官方旗舰店", "MEILLEURMOMENT", "MM"),
    ),
    CompetitorBrandSpec(
        brand_code="moco",
        shop_name="moco官方旗舰店",
        aliases=("MOCO", "MO&CO", "MO&CO.", "MOCO官方旗舰店", "MO&CO官方旗舰店"),
    ),
)

_ALIAS_TO_BRAND: dict[str, CompetitorBrandSpec] = {}
for _spec in CANONICAL_COMPETITOR_BRANDS:
    for _alias in _spec.aliases:
        _ALIAS_TO_BRAND[_alias.strip().upper()] = _spec

_API_TO_DB_KNOWLEDGE: dict[str, KnowledgeDbCategory] = {
    "SOP_REVIEW": "KNOWLEDGE_SOP",
    "KNOWLEDGE_SOP": "KNOWLEDGE_SOP",
    "WEEKLY_SELLING_POINT": "WEEKLY_NEW_SELLING_PT",
    "WEEKLY_NEW_SELLING_PT": "WEEKLY_NEW_SELLING_PT",
    "AI_PROMPT_TEMPLATE": "AI_PROMPT_TEMPLATE",
}
_DB_TO_API_KNOWLEDGE: dict[str, KnowledgeApiCategory] = {
    "KNOWLEDGE_SOP": "SOP_REVIEW",
    "WEEKLY_NEW_SELLING_PT": "WEEKLY_SELLING_POINT",
    "AI_PROMPT_TEMPLATE": "AI_PROMPT_TEMPLATE",
}


def _q2(val: Decimal) -> Decimal:
    return val.quantize(_TWO_DP, rounding=ROUND_HALF_UP)


def normalize_competitor_brand(
    raw_name: str,
    whitelist_override: Sequence[str] | None = None,
) -> tuple[str, str] | None:
    """Resolve raw brand/shop name to canonical `(brand_code, shop_name)` in the 5-shop whitelist."""
    cleaned = raw_name.strip()
    if not cleaned:
        return None
    spec = _ALIAS_TO_BRAND.get(cleaned.upper())
    if spec is None:
        return None
    if whitelist_override:
        allowed = {s.strip() for s in whitelist_override if str(s).strip()}
        if allowed and spec.shop_name not in allowed:
            return None
    return spec.brand_code, spec.shop_name


def resolve_whitelist_specs(
    rule_params: Mapping[str, object] | None = None,
) -> tuple[CompetitorBrandSpec, ...]:
    """Read whitelisted 5 flagship stores dynamically from `SUM-015` (ordered fallback to spec)."""
    if not rule_params:
        return CANONICAL_COMPETITOR_BRANDS
    raw_list = rule_params.get("competitors")
    if not isinstance(raw_list, list) or not raw_list:
        return CANONICAL_COMPETITOR_BRANDS
    resolved: list[CompetitorBrandSpec] = []
    seen: set[str] = set()
    for item in raw_list:
        matched = normalize_competitor_brand(str(item))
        if matched is not None and matched[1] not in seen:
            spec = _ALIAS_TO_BRAND[matched[0].upper()]
            resolved.append(spec)
            seen.add(spec.shop_name)
    return tuple(resolved) if resolved else CANONICAL_COMPETITOR_BRANDS


def normalize_knowledge_category(
    raw_category: str,
) -> tuple[KnowledgeApiCategory, KnowledgeDbCategory] | None:
    """Map either API alias (`SOP_REVIEW`) or DB enum (`KNOWLEDGE_SOP`) to canonical pair."""
    key = raw_category.strip().upper()
    db_cat = _API_TO_DB_KNOWLEDGE.get(key)
    if db_cat is None:
        return None
    return _DB_TO_API_KNOWLEDGE[db_cat], db_cat


# =====================================================================
# 1. API-006: 5-Competitor Anti-Hallucination Aggregation Engine (REQ-007)
# =====================================================================


@dataclass(frozen=True, slots=True)
class RawCompetitorObs:
    """Normalized raw observation row for one whitelisted competitor flagship store."""

    record_id: str
    brand_code: str
    shop_name: str
    new_spu_cnt: int | None
    avg_price: Decimal | None
    price_band: str
    top_hot_sales_qty: int | None
    promo_mechanism: str
    negative_keywords: tuple[str, ...]
    observation_note: str
    collected_at: str


@dataclass(frozen=True, slots=True)
class BuiltCompetitorInsight:
    title: str
    detail: str
    source_record_ids: tuple[str, ...]
    collected_at: str


@dataclass(frozen=True, slots=True)
class BuiltCompetitorMatrixRow:
    brand_code: str
    shop_name: str
    collection_status: Literal["COLLECTED", "NOT_COLLECTED"]
    status_label: str
    new_spu_cnt: int | None
    avg_price: Decimal | None
    price_band: str
    top_hot_sales_qty: int | None
    promo_mechanism: str
    negative_keywords: tuple[str, ...]
    insights: tuple[BuiltCompetitorInsight, ...]
    source_record_ids: tuple[str, ...]
    collected_at: str | None


@dataclass(frozen=True, slots=True)
class BuiltCompetitorSuggestion:
    suggestion_id: str
    title: str
    action_detail: str
    priority: Literal["HIGH", "MEDIUM", "LOW"]
    target_shop_names: tuple[str, ...]
    source_record_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class BuiltCompetitorReport:
    whitelist_shops: tuple[str, ...]
    covered_shops: tuple[str, ...]
    missing_shops: tuple[str, ...]
    matrix: tuple[BuiltCompetitorMatrixRow, ...]
    suggestions: tuple[BuiltCompetitorSuggestion, ...]
    action_advice_markdown: str


def build_five_competitor_report(
    observations: Sequence[RawCompetitorObs],
    whitelist_specs: Sequence[CompetitorBrandSpec] = CANONICAL_COMPETITOR_BRANDS,
) -> BuiltCompetitorReport:
    """Aggregate 5 whitelisted shops strictly from submitted records — ZERO hallucination on gaps."""
    grouped: dict[str, list[RawCompetitorObs]] = {spec.shop_name: [] for spec in whitelist_specs}
    for obs in observations:
        if obs.shop_name in grouped:
            grouped[obs.shop_name].append(obs)

    whitelist_shops = tuple(spec.shop_name for spec in whitelist_specs)
    covered: list[str] = []
    missing: list[str] = []
    matrix: list[BuiltCompetitorMatrixRow] = []

    for spec in whitelist_specs:
        rows = grouped[spec.shop_name]
        if not rows:
            missing.append(spec.shop_name)
            matrix.append(
                BuiltCompetitorMatrixRow(
                    brand_code=spec.brand_code,
                    shop_name=spec.shop_name,
                    collection_status="NOT_COLLECTED",
                    status_label="该店当期数据未采集，暂不臆造结论",
                    new_spu_cnt=None,
                    avg_price=None,
                    price_band="",
                    top_hot_sales_qty=None,
                    promo_mechanism="",
                    negative_keywords=(),
                    insights=(),
                    source_record_ids=(),
                    collected_at=None,
                )
            )
            continue

        covered.append(spec.shop_name)
        rec_ids = tuple(dict.fromkeys(r.record_id for r in rows))
        latest_ts = max(r.collected_at for r in rows)

        spu_vals = [r.new_spu_cnt for r in rows if r.new_spu_cnt is not None]
        total_new_spu = sum(spu_vals) if spu_vals else None

        price_vals = [r.avg_price for r in rows if r.avg_price is not None]
        mean_price = (
            _q2(sum(price_vals, Decimal("0.00")) / Decimal(len(price_vals)))
            if price_vals
            else None
        )

        sales_vals = [r.top_hot_sales_qty for r in rows if r.top_hot_sales_qty is not None]
        top_sales = max(sales_vals) if sales_vals else None

        bands = list(dict.fromkeys(r.price_band.strip() for r in rows if r.price_band.strip()))
        promos = list(dict.fromkeys(r.promo_mechanism.strip() for r in rows if r.promo_mechanism.strip()))
        neg_kws: list[str] = []
        for r in rows:
            for kw in r.negative_keywords:
                cleaned_kw = kw.strip()
                if cleaned_kw and cleaned_kw not in neg_kws:
                    neg_kws.append(cleaned_kw)

        insights: list[BuiltCompetitorInsight] = []
        metric_parts: list[str] = []
        if total_new_spu is not None:
            metric_parts.append(f"上新 {total_new_spu} 款")
        if mean_price is not None:
            metric_parts.append(f"均价 ¥{mean_price}")
        if bands:
            metric_parts.append(f"主力价格带 {' / '.join(bands)}")
        if top_sales is not None:
            metric_parts.append(f"TOP热销款销量 {top_sales} 件")
        if metric_parts:
            insights.append(
                BuiltCompetitorInsight(
                    title=f"{spec.brand_code} 上新与价格带动态",
                    detail="；".join(metric_parts),
                    source_record_ids=rec_ids,
                    collected_at=latest_ts,
                )
            )
        if promos:
            insights.append(
                BuiltCompetitorInsight(
                    title=f"{spec.brand_code} 促销活动机制",
                    detail="；".join(promos),
                    source_record_ids=rec_ids,
                    collected_at=latest_ts,
                )
            )
        if neg_kws:
            insights.append(
                BuiltCompetitorInsight(
                    title=f"{spec.brand_code} 差评高频痛点（我方差异化机会）",
                    detail=f"竞品集中差评词：{'、'.join(neg_kws[:8])}",
                    source_record_ids=rec_ids,
                    collected_at=latest_ts,
                )
            )
        notes = [r.observation_note.strip() for r in rows if r.observation_note.strip()]
        if notes:
            insights.append(
                BuiltCompetitorInsight(
                    title=f"{spec.brand_code} 运营监测纪要",
                    detail="；".join(notes[:3]),
                    source_record_ids=rec_ids,
                    collected_at=latest_ts,
                )
            )
        if not insights:
            insights.append(
                BuiltCompetitorInsight(
                    title=f"{spec.brand_code} 基础监测已入库",
                    detail=f"已收录 {len(rec_ids)} 条有效原始监测记录",
                    source_record_ids=rec_ids,
                    collected_at=latest_ts,
                )
            )

        matrix.append(
            BuiltCompetitorMatrixRow(
                brand_code=spec.brand_code,
                shop_name=spec.shop_name,
                collection_status="COLLECTED",
                status_label="已采集",
                new_spu_cnt=total_new_spu,
                avg_price=mean_price,
                price_band=" / ".join(bands),
                top_hot_sales_qty=top_sales,
                promo_mechanism="；".join(promos),
                negative_keywords=tuple(neg_kws[:12]),
                insights=tuple(insights),
                source_record_ids=rec_ids,
                collected_at=latest_ts,
            )
        )

    # Generate evidence-bound counter-strategy suggestions strictly from COLLECTED shops
    suggestions: list[BuiltCompetitorSuggestion] = []
    collected_rows = [m for m in matrix if m.collection_status == "COLLECTED"]

    priced_rows = [m for m in collected_rows if m.avg_price is not None]
    if priced_rows:
        sorted_by_price = sorted(
            priced_rows,
            key=lambda x: x.avg_price if x.avg_price is not None else _ZERO,
        )
        low_p = sorted_by_price[0]
        high_p = sorted_by_price[-1]
        price_src = tuple(dict.fromkeys(rid for r in priced_rows for rid in r.source_record_ids))
        suggestions.append(
            BuiltCompetitorSuggestion(
                suggestion_id="SUG-PRICE-01",
                title="主力价格带卡位与分层定价建议",
                action_detail=(
                    f"已采集 {len(priced_rows)} 家竞品均价区间为 ¥{low_p.avg_price}（{low_p.brand_code}）"
                    f"~ ¥{high_p.avg_price}（{high_p.brand_code}），建议我方主推款锚定中枢价格带并强化面料质感背书。"
                ),
                priority="HIGH",
                target_shop_names=tuple(r.shop_name for r in priced_rows),
                source_record_ids=price_src,
            )
        )

    promo_rows = [m for m in collected_rows if m.promo_mechanism]
    if promo_rows:
        promo_src = tuple(dict.fromkeys(rid for r in promo_rows for rid in r.source_record_ids))
        promo_summary = "；".join(f"{r.brand_code}({r.promo_mechanism})" for r in promo_rows[:3])
        suggestions.append(
            BuiltCompetitorSuggestion(
                suggestion_id="SUG-PROMO-02",
                title="大促机制应对与直播间权益组合",
                action_detail=(
                    f"依据监测到的竞品活动机制：{promo_summary}，建议在严守活动底价红线前提下，"
                    "以满赠洗护袋/运费险/连带组合券应对，避免盲目破价。"
                ),
                priority="MEDIUM",
                target_shop_names=tuple(r.shop_name for r in promo_rows),
                source_record_ids=promo_src,
            )
        )

    neg_rows = [m for m in collected_rows if m.negative_keywords]
    if neg_rows:
        neg_src = tuple(dict.fromkeys(rid for r in neg_rows for rid in r.source_record_ids))
        top_neg_desc = "；".join(
            f"{r.brand_code}被吐槽[{'/'.join(r.negative_keywords[:3])}]" for r in neg_rows[:3]
        )
        suggestions.append(
            BuiltCompetitorSuggestion(
                suggestion_id="SUG-SELLING-03",
                title="借势竞品差评短板强化我方详情页卖点",
                action_detail=(
                    f"针对竞品集中负评：{top_neg_desc}，建议我方详情页首屏与直播话术重点突出实拍质检与版型细节，"
                    "承接竞品流失客群。"
                ),
                priority="HIGH",
                target_shop_names=tuple(r.shop_name for r in neg_rows),
                source_record_ids=neg_src,
            )
        )

    if not suggestions and collected_rows:
        all_src = tuple(dict.fromkeys(rid for r in collected_rows for rid in r.source_record_ids))
        suggestions.append(
            BuiltCompetitorSuggestion(
                suggestion_id="SUG-BASE-01",
                title="持续跟踪已采集竞品上新节奏",
                action_detail=(
                    f"当期已采集 {len(collected_rows)} 家竞品旗舰店（{', '.join(covered)}），"
                    "建议持续补齐价格带与活动监测以支持下周期深度对标。"
                ),
                priority="LOW",
                target_shop_names=tuple(covered),
                source_record_ids=all_src,
            )
        )

    advice_lines = [
        f"【五大竞品动态摘要】当期有效采集 {len(covered)}/{len(whitelist_shops)} 家旗舰店"
        + (f"；未采集店铺（严格留白不臆造）：{'、'.join(missing)}。" if missing else "（5家白名单全部齐备）。")
    ]
    for sug in suggestions:
        refs = ",".join(sug.source_record_ids[:4])
        advice_lines.append(f"- [{sug.priority}] {sug.title}：{sug.action_detail}（依据原文ID: {refs}）")

    return BuiltCompetitorReport(
        whitelist_shops=whitelist_shops,
        covered_shops=tuple(covered),
        missing_shops=tuple(missing),
        matrix=tuple(matrix),
        suggestions=tuple(suggestions),
        action_advice_markdown="\n".join(advice_lines),
    )


# =====================================================================
# 2. API-028 COMPETITOR_BENCHMARK: 7-Dimension Negative Diff Engine (REQ-033 / CHK-005)
# =====================================================================


@dataclass(frozen=True, slots=True)
class BenchmarkThemeDiff:
    """Pure-Decimal comparison of one apparel review dimension (self vs competitor)."""

    theme_code: str
    theme_label: str
    self_neg_cnt: int
    self_neg_rate_pct: Decimal
    comp_neg_cnt: int
    comp_neg_rate_pct: Decimal
    diff_pp: Decimal
    ratio_vs_competitor: Decimal
    self_pos_rate_pct: Decimal
    comp_pos_rate_pct: Decimal
    is_self_only_pain_point: bool
    is_differentiated_advantage: bool
    self_evidence_quotes: tuple[str, ...]
    competitor_evidence_quotes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CompetitorBenchmarkEvaluation:
    """Complete REQ-033 / CHK-005 evaluation result."""

    sample_size_insufficient: bool
    min_sample_size: int
    min_self_neg_rate_pct: Decimal
    min_ratio_vs_competitor: Decimal
    diffs: tuple[BenchmarkThemeDiff, ...]
    self_only_pain_points: tuple[BenchmarkThemeDiff, ...]
    differentiated_advantages: tuple[BenchmarkThemeDiff, ...]
    summary_markdown: str


def parse_chk005_thresholds(
    rule_params: Mapping[str, object] | None,
) -> tuple[int, Decimal, Decimal]:
    """Read dynamic CHK-005 thresholds from `cfg_check_rule_dict(CHK-005)`."""
    min_sample = DEFAULT_CHK005_MIN_SAMPLE_SIZE
    min_neg = DEFAULT_CHK005_MIN_SELF_NEG_PCT
    min_ratio = DEFAULT_CHK005_MIN_RATIO
    if not rule_params:
        return min_sample, min_neg, min_ratio

    raw_s = rule_params.get("min_sample_size")
    if isinstance(raw_s, int) and raw_s >= 1:
        min_sample = raw_s
    elif isinstance(raw_s, str) and raw_s.strip().isdigit():
        min_sample = max(1, int(raw_s.strip()))

    for key_neg in ("min_self_neg_rate_pct", "self_neg_rate_threshold_pct"):
        if rule_params.get(key_neg) is not None:
            try:
                min_neg = _q2(Decimal(str(rule_params[key_neg])))
                break
            except InvalidOperation:
                pass

    for key_r in ("min_ratio_vs_competitor", "neg_rate_ratio_multiplier"):
        if rule_params.get(key_r) is not None:
            try:
                min_ratio = _q2(Decimal(str(rule_params[key_r])))
                break
            except InvalidOperation:
                pass

    return min_sample, min_neg, min_ratio


def parse_chk014_thresholds(
    rule_params: Mapping[str, object] | None,
) -> tuple[int, int]:
    """Read dynamic CHK-014 `(window_days, min_repeat_cnt)` from `cfg_check_rule_dict(CHK-014)`."""
    window_days = DEFAULT_CHK014_WINDOW_DAYS
    min_repeat = DEFAULT_CHK014_MIN_REPEAT_CNT
    if not rule_params:
        return window_days, min_repeat

    for wk in ("window_days", "lookback_days"):
        raw_w = rule_params.get(wk)
        if isinstance(raw_w, int) and raw_w >= 1:
            window_days = raw_w
            break
        if isinstance(raw_w, str) and raw_w.strip().isdigit():
            window_days = max(1, int(raw_w.strip()))
            break

    for rk in ("min_repeat_cnt", "repeat_threshold"):
        raw_r = rule_params.get(rk)
        if isinstance(raw_r, int) and raw_r >= 1:
            min_repeat = raw_r
            break
        if isinstance(raw_r, str) and raw_r.strip().isdigit():
            min_repeat = max(1, int(raw_r.strip()))
            break

    return window_days, min_repeat


def _safe_rate_pct(count: int, total: int) -> Decimal:
    if total <= 0:
        return _ZERO
    return _q2((Decimal(max(0, count)) / Decimal(total)) * _HUNDRED)


def compute_competitor_review_benchmark(
    self_summary: ReviewClusteringOutcome,
    comp_summary: ReviewClusteringOutcome,
    *,
    min_sample_size: int = DEFAULT_CHK005_MIN_SAMPLE_SIZE,
    min_self_neg_rate_pct: Decimal = DEFAULT_CHK005_MIN_SELF_NEG_PCT,
    min_ratio_vs_competitor: Decimal = DEFAULT_CHK005_MIN_RATIO,
) -> CompetitorBenchmarkEvaluation:
    """Compare self vs competitor negative rates across all 7 apparel dimensions (pure Decimal)."""
    self_by_code = {c.theme_code: c for c in self_summary.theme_clusters}
    comp_by_code = {c.theme_code: c for c in comp_summary.theme_clusters}
    self_total = self_summary.total_reviews_cnt
    comp_total = comp_summary.total_reviews_cnt

    # Collect per-theme negative quotes directly from classified masked records
    self_neg_quotes: dict[str, list[str]] = {t.code: [] for t in REVIEW_THEMES}
    for rec in self_summary.classified_reviews:
        if rec.sentiment == "NEGATIVE":
            for code in rec.theme_codes:
                if code in self_neg_quotes and len(self_neg_quotes[code]) < 4:
                    self_neg_quotes[code].append(f"[{rec.channel_code}] {rec.content_masked[:120]}")

    comp_neg_quotes: dict[str, list[str]] = {t.code: [] for t in REVIEW_THEMES}
    for rec in comp_summary.classified_reviews:
        if rec.sentiment == "NEGATIVE":
            for code in rec.theme_codes:
                if code in comp_neg_quotes and len(comp_neg_quotes[code]) < 4:
                    comp_neg_quotes[code].append(f"[{rec.channel_code}] {rec.content_masked[:120]}")

    sample_insufficient = self_total < min_sample_size or comp_total < min_sample_size
    diffs: list[BenchmarkThemeDiff] = []

    for spec in REVIEW_THEMES:
        sc = self_by_code.get(spec.code)
        cc = comp_by_code.get(spec.code)
        s_neg_cnt = sc.negative_mentions if sc else 0
        c_neg_cnt = cc.negative_mentions if cc else 0
        s_pos_cnt = sc.positive_mentions if sc else 0
        c_pos_cnt = cc.positive_mentions if cc else 0

        s_neg_rate = _safe_rate_pct(s_neg_cnt, self_total)
        c_neg_rate = _safe_rate_pct(c_neg_cnt, comp_total)
        s_pos_rate = _safe_rate_pct(s_pos_cnt, self_total)
        c_pos_rate = _safe_rate_pct(c_pos_cnt, comp_total)
        diff_pp = _q2(s_neg_rate - c_neg_rate)

        if c_neg_rate > _ZERO:
            ratio = _q2(s_neg_rate / c_neg_rate)
        elif s_neg_rate > _ZERO:
            ratio = _MAX_RATIO
        else:
            ratio = _ZERO

        is_pain = (
            not sample_insufficient
            and s_neg_rate >= min_self_neg_rate_pct
            and (c_neg_rate == _ZERO or s_neg_rate >= _q2(c_neg_rate * min_ratio_vs_competitor))
        )
        is_adv = (
            not sample_insufficient
            and (
                (s_pos_rate - c_pos_rate >= Decimal("10.00"))
                or (c_neg_rate >= min_self_neg_rate_pct and s_neg_rate <= _q2(c_neg_rate / Decimal("2.00")))
            )
        )

        s_quotes = tuple(self_neg_quotes[spec.code] or (sc.sample_quotes if sc else ()))
        c_quotes = tuple(comp_neg_quotes[spec.code] or (cc.sample_quotes if cc else ()))

        diffs.append(
            BenchmarkThemeDiff(
                theme_code=spec.code,
                theme_label=spec.label,
                self_neg_cnt=s_neg_cnt,
                self_neg_rate_pct=s_neg_rate,
                comp_neg_cnt=c_neg_cnt,
                comp_neg_rate_pct=c_neg_rate,
                diff_pp=diff_pp,
                ratio_vs_competitor=ratio,
                self_pos_rate_pct=s_pos_rate,
                comp_pos_rate_pct=c_pos_rate,
                is_self_only_pain_point=is_pain,
                is_differentiated_advantage=is_adv,
                self_evidence_quotes=s_quotes[:4],
                competitor_evidence_quotes=c_quotes[:4],
            )
        )

    pain_points = tuple(sorted((d for d in diffs if d.is_self_only_pain_point), key=lambda x: x.diff_pp, reverse=True))
    advantages = tuple(d for d in diffs if d.is_differentiated_advantage)

    if sample_insufficient:
        summary_md = (
            f"【样本量不足仅供参考】我方有效评价 {self_total} 条、竞品有效评价 {comp_total} 条，"
            f"低于最小对标样本量 {min_sample_size} 条，本次仅展示维度对比，不触发 CHK-005 异常派单。"
        )
    elif pain_points:
        pain_desc = "；".join(
            f"{p.theme_label}（我方差评率 {p.self_neg_rate_pct}% vs 竞品 {p.comp_neg_rate_pct}%，高出 +{p.diff_pp}pp）"
            for p in pain_points[:3]
        )
        summary_md = (
            f"【命中我方独有集中差评 · 触发 CHK-005】发现 {len(pain_points)} 项显著落后维度：{pain_desc}。"
            "建议立即联动商品组与运营组复盘工艺改版或详情页预期管理。"
        )
    else:
        summary_md = (
            f"【评价对标健康】我方（{self_total} 条）与竞品（{comp_total} 条）交叉比对未发现我方独有集中差评短板"
            + (
                f"；优势维度：{'、'.join(a.theme_label for a in advantages[:3])}。"
                if advantages
                else "。"
            )
        )

    return CompetitorBenchmarkEvaluation(
        sample_size_insufficient=sample_insufficient,
        min_sample_size=min_sample_size,
        min_self_neg_rate_pct=min_self_neg_rate_pct,
        min_ratio_vs_competitor=min_ratio_vs_competitor,
        diffs=tuple(diffs),
        self_only_pain_points=pain_points,
        differentiated_advantages=advantages,
        summary_markdown=summary_md,
    )
