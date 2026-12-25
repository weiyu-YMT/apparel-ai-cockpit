"""Business service for DEV-032: API-028 COMPETITOR_BENCHMARK (CHK-005) & API-029 KNOWLEDGE_BASE (CHK-014).

Enforces:
- REQ-033 / TC-026 / CHK-005: Pre-persistence buyer PII masking on BOTH self & competitor reviews,
  pure-Decimal 7-dimension negative rate comparison, dynamic `CHK-005` thresholds (min sample size,
  self negative rate floor, ratio multiplier), self-only pain-point detection -> `CHK-005` alert
  ticket for Product + Ops joint review, and sample-size insufficiency guard (`<20` no alert).
- REQ-044 / TC-026 / CHK-014: Ops Knowledge Base CRUD (`SOP_REVIEW` / `WEEKLY_SELLING_POINT` /
  `AI_PROMPT_TEMPLATE`), keyword/category/tag/rule search, atomic `reuse_count` increment, and
  30-day rolling recurring alert SOP gap patrol (`repeat_cnt >= 3` without published SOP -> `CHK-014`).
- `RULE-036`: Zero cost/floor/supplier leakage across all persisted JSON and API responses.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from typing import Any, cast

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.pii_masking import mask_buyer_nickname, mask_pii_text
from app.core.security import UserContext
from app.models.channel import OpsReportAndKnowledge, OpsReviewCompetitorInsight
from app.models.governance import CfgCheckRuleDict, GovAlertTicket
from app.models.product import ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.competitor_and_knowledge_engine import (
    KnowledgeApiCategory,
    KnowledgeDbCategory,
    compute_competitor_review_benchmark,
    normalize_competitor_brand,
    normalize_knowledge_category,
    parse_chk005_thresholds,
    parse_chk014_thresholds,
    resolve_whitelist_specs,
)
from app.rules.ops_insight_engine import MaskedReviewRecord, cluster_masked_reviews
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.ops_insight_progress import (
    InsightPublishStatus,
    KnowledgeBaseListResponse,
    KnowledgeBaseSummary,
    KnowledgeEntryItem,
    MaskedReviewSampleItem,
    PiiRedactionSummary,
    ProgressPeriodType,
    ProgressRecordStatus,
    RawReviewInput,
    ReviewBenchmarkDiffItem,
    ReviewChannelCode,
    ReviewClusterRequest,
    ReviewClusterResponse,
    ReviewThemeClusterItem,
    SellingPointDemandItem,
    SopGapItem,
    TeamProgressAndKnowledgeRequest,
    TeamProgressAndKnowledgeResponse,
)

_KNOWLEDGE_DB_CATEGORIES: tuple[KnowledgeDbCategory, ...] = (
    "KNOWLEDGE_SOP",
    "WEEKLY_NEW_SELLING_PT",
    "AI_PROMPT_TEMPLATE",
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)


def _default_iso_week(now: datetime) -> str:
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _mask_raw_review_batch(
    raw_reviews: list[RawReviewInput],
    *,
    prefix: str,
    now: datetime,
) -> tuple[list[MaskedReviewRecord], PiiRedactionSummary, list[str]]:
    """Mask 100% of buyer PII before clustering or persistence (Redline #1)."""
    masked: list[MaskedReviewRecord] = []
    phone_cnt = id_cnt = addr_cnt = wx_cnt = nick_cnt = 0
    channels: set[str] = set()

    for idx, rev in enumerate(raw_reviews, start=1):
        channels.add(rev.channel_code)
        rev_id = (rev.review_id or f"{prefix}-{idx:03d}-{uuid.uuid4().hex[:6].upper()}").strip()
        nick_masked, was_nick = mask_buyer_nickname(rev.buyer_nick)
        if was_nick:
            nick_cnt += 1
        txt = mask_pii_text(rev.content)
        phone_cnt += txt.masked_phone_cnt
        id_cnt += txt.masked_id_cnt
        addr_cnt += txt.masked_address_cnt
        wx_cnt += txt.masked_wechat_cnt

        redacted_types = list(txt.redacted_types)
        if was_nick and "NICKNAME" not in redacted_types:
            redacted_types.append("NICKNAME")

        masked.append(
            MaskedReviewRecord(
                review_id=rev_id,
                channel_code=rev.channel_code,
                rating=rev.rating,
                buyer_nick_masked=nick_masked,
                content_masked=txt.masked_text,
                pii_redacted_types=tuple(redacted_types),
                reviewed_at=to_shanghai_iso(_to_shanghai(rev.reviewed_at) if rev.reviewed_at else now),
            )
        )

    return (
        masked,
        PiiRedactionSummary(
            masked_phone_cnt=phone_cnt,
            masked_id_cnt=id_cnt,
            masked_address_cnt=addr_cnt,
            masked_wechat_cnt=wx_cnt,
            masked_nick_cnt=nick_cnt,
        ),
        sorted(channels),
    )


def build_benchmark_response_from_row(
    row: OpsReviewCompetitorInsight,
    *,
    spu_name: str,
    audit_log_id: int | None = None,
) -> ReviewClusterResponse:
    """Hydrate `ReviewClusterResponse` from a `COMPETITOR_EVAL_BENCH` insight row."""
    self_payload = (
        row.selling_points_and_looks_json
        if isinstance(row.selling_points_and_looks_json, dict)
        else {}
    )
    bench_payload = row.benchmark_diff_json if isinstance(row.benchmark_diff_json, dict) else {}
    spu_code = str(bench_payload.get("spu_code") or row.target_key.split(":", 1)[0])
    pub_status: InsightPublishStatus = (
        "PUBLISHED" if row.publish_status == "PUBLISHED" else "DRAFT"
    )
    pii_raw = self_payload.get("pii_redaction_summary")
    pii_summary = (
        PiiRedactionSummary.model_validate(pii_raw)
        if isinstance(pii_raw, dict)
        else PiiRedactionSummary()
    )
    diffs = [
        ReviewBenchmarkDiffItem.model_validate(d)
        for d in (bench_payload.get("benchmark_diffs") or [])
        if isinstance(d, dict)
    ]
    pains = [d for d in diffs if d.is_self_only_pain_point]
    advs = [d for d in diffs if d.is_differentiated_advantage]

    return ReviewClusterResponse(
        mode="COMPETITOR_BENCHMARK",
        insight_id=row.id,
        insight_type=row.insight_type,
        spu_code=spu_code,
        spu_name=spu_name,
        period_code=row.period_code,
        channels_covered=[str(c) for c in (row.channels_covered_json or [])],
        publish_status=pub_status,
        version=row.version,
        total_reviews_cnt=int(self_payload.get("total_reviews_cnt", 0)),
        positive_cnt=int(self_payload.get("positive_cnt", 0)),
        neutral_cnt=int(self_payload.get("neutral_cnt", 0)),
        negative_cnt=int(self_payload.get("negative_cnt", 0)),
        positive_rate_pct=str(self_payload.get("positive_rate_pct", "0.00")),
        negative_rate_pct=str(self_payload.get("negative_rate_pct", "0.00")),
        theme_clusters=[
            ReviewThemeClusterItem.model_validate(t)
            for t in (self_payload.get("theme_clusters") or [])
            if isinstance(t, dict)
        ],
        selling_points=[
            SellingPointDemandItem.model_validate(s)
            for s in (self_payload.get("selling_points") or [])
            if isinstance(s, dict)
        ],
        buyer_pain_points=[
            SellingPointDemandItem.model_validate(p)
            for p in (self_payload.get("buyer_pain_points") or [])
            if isinstance(p, dict)
        ],
        masked_review_samples=[
            MaskedReviewSampleItem.model_validate(r)
            for r in (self_payload.get("masked_review_samples") or [])
            if isinstance(r, dict)
        ],
        pii_redaction_summary=pii_summary,
        ai_action_advice=row.ai_action_advice or "",
        degraded_to_manual=bool(self_payload.get("degraded_to_manual", False)),
        competitor_brand=str(bench_payload.get("competitor_brand") or ""),
        competitor_shop_name=str(bench_payload.get("competitor_shop_name") or ""),
        competitor_reviews_cnt=int(bench_payload.get("competitor_reviews_cnt", 0)),
        sample_size_insufficient=bool(bench_payload.get("sample_size_insufficient", False)),
        min_sample_size=int(bench_payload.get("min_sample_size", 20)),
        benchmark_diffs=diffs,
        self_only_pain_points=pains,
        differentiated_advantages=advs,
        chk005_ticket_no=cast(str | None, bench_payload.get("chk005_ticket_no")),
        audit_log_id=audit_log_id,
        operated_at=to_shanghai_iso(row.updated_at),
    )


async def run_competitor_review_benchmark(
    session: AsyncSession,
    user_ctx: UserContext,
    req: ReviewClusterRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> ReviewClusterResponse:
    """API-028 `COMPETITOR_BENCHMARK` (`REQ-033` / `TC-026` / `CHK-005`)."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id
    norm_spu = req.spu_code.strip().upper()
    eff_period = (req.period_code or _default_iso_week(current)).strip()

    if not req.competitor_brand or not req.competitor_brand.strip():
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "COMPETITOR_BENCHMARK 必须指定对标竞品品牌(competitor_brand)")

    sum015_rule = await RuleLoader.get_rule(session, "SUM-015")
    wl_specs = resolve_whitelist_specs(sum015_rule.threshold_params if sum015_rule else None)
    wl_names = [s.shop_name for s in wl_specs]
    matched_brand = normalize_competitor_brand(req.competitor_brand, whitelist_override=wl_names)
    if matched_brand is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"对标竞品 {req.competitor_brand} 不在五大白名单内（允许：{'/'.join(wl_names)}）",
        )
    brand_code, shop_name = matched_brand

    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(
            ErrorCode.REVIEW_CHANNEL_MAPPING_MISMATCH,
            f"评价渠道标识与店铺商品映射不一致：未找到有效款号 {norm_spu}",
        )

    if not req.competitor_reviews_payload:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            "COMPETITOR_BENCHMARK 至少须提供 1 条竞品评价数据(competitor_reviews_payload)",
        )

    # 1. Resolve self reviews (explicit payload OR persisted masked samples from SELF_REVIEW_LOOK)
    raw_self_inputs = list(req.self_reviews_payload or req.reviews_payload)
    self_pii = PiiRedactionSummary()
    self_channels: list[str] = []
    self_masked: list[MaskedReviewRecord] = []

    if raw_self_inputs:
        self_masked, self_pii, self_channels = _mask_raw_review_batch(
            raw_self_inputs,
            prefix="SELF",
            now=current,
        )
    else:
        prior_self = (
            await session.execute(
                select(OpsReviewCompetitorInsight)
                .where(
                    OpsReviewCompetitorInsight.insight_type == "SELF_REVIEW_LOOK",
                    OpsReviewCompetitorInsight.target_key == norm_spu,
                    OpsReviewCompetitorInsight.is_deleted.is_(False),
                )
                .order_by(OpsReviewCompetitorInsight.updated_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if prior_self and isinstance(prior_self.selling_points_and_looks_json, dict):
            stored_samples = prior_self.selling_points_and_looks_json.get("masked_review_samples") or []
            for s in stored_samples:
                if isinstance(s, dict):
                    self_masked.append(
                        MaskedReviewRecord(
                            review_id=str(s.get("review_id") or "SELF-STORED"),
                            channel_code=str(s.get("channel_code") or "TMALL"),
                            rating=int(s.get("rating") or 3),
                            buyer_nick_masked=str(s.get("buyer_nick_masked") or "匿***"),
                            content_masked=str(s.get("content_masked") or ""),
                            pii_redacted_types=tuple(str(t) for t in (s.get("pii_redacted_types") or [])),
                            reviewed_at=str(s.get("reviewed_at") or to_shanghai_iso(current)),
                        )
                    )
            self_channels = [str(c) for c in (prior_self.channels_covered_json or [])]

    if not self_masked:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"请传入我方评价(self_reviews_payload / reviews_payload)或先为 {norm_spu} 完成三渠道评价聚类",
        )

    # 2. Mask competitor reviews 100% before clustering or persistence
    comp_masked, comp_pii, comp_channels = _mask_raw_review_batch(
        list(req.competitor_reviews_payload),
        prefix="COMP",
        now=current,
    )
    combined_pii = PiiRedactionSummary(
        masked_phone_cnt=self_pii.masked_phone_cnt + comp_pii.masked_phone_cnt,
        masked_id_cnt=self_pii.masked_id_cnt + comp_pii.masked_id_cnt,
        masked_address_cnt=self_pii.masked_address_cnt + comp_pii.masked_address_cnt,
        masked_wechat_cnt=self_pii.masked_wechat_cnt + comp_pii.masked_wechat_cnt,
        masked_nick_cnt=self_pii.masked_nick_cnt + comp_pii.masked_nick_cnt,
    )
    channels_covered = sorted(set(self_channels) | set(comp_channels))

    # 3. Deterministic pure-Decimal clustering & CHK-005 benchmark evaluation
    self_outcome = cluster_masked_reviews(self_masked)
    comp_outcome = cluster_masked_reviews(comp_masked)

    chk005_rule = await RuleLoader.get_rule(session, "CHK-005")
    min_sample, min_self_neg, min_ratio = parse_chk005_thresholds(
        chk005_rule.threshold_params if chk005_rule else None
    )
    bench_eval = compute_competitor_review_benchmark(
        self_outcome,
        comp_outcome,
        min_sample_size=min_sample,
        min_self_neg_rate_pct=min_self_neg,
        min_ratio_vs_competitor=min_ratio,
    )

    diff_dtos = [
        ReviewBenchmarkDiffItem(
            theme_code=d.theme_code,
            theme_label=d.theme_label,
            self_neg_cnt=d.self_neg_cnt,
            self_neg_rate_pct=f"{d.self_neg_rate_pct:.2f}",
            comp_neg_cnt=d.comp_neg_cnt,
            comp_neg_rate_pct=f"{d.comp_neg_rate_pct:.2f}",
            diff_pp=f"{d.diff_pp:.2f}",
            ratio_vs_competitor=f"{d.ratio_vs_competitor:.2f}",
            self_pos_rate_pct=f"{d.self_pos_rate_pct:.2f}",
            comp_pos_rate_pct=f"{d.comp_pos_rate_pct:.2f}",
            is_self_only_pain_point=d.is_self_only_pain_point,
            is_differentiated_advantage=d.is_differentiated_advantage,
            self_evidence_quotes=list(d.self_evidence_quotes),
            competitor_evidence_quotes=list(d.competitor_evidence_quotes),
        )
        for d in bench_eval.diffs
    ]

    # 4. Trigger CHK-005 (LOW blue alert to Ops + Prod joint review) on self-only concentrated pain points
    chk005_ticket_no: str | None = None
    target_key = f"{norm_spu}:{brand_code}"[:64]
    if not bench_eval.sample_size_insufficient and bench_eval.self_only_pain_points:
        top_pains = "; ".join(
            f"{p.theme_label}(我方{p.self_neg_rate_pct}% vs {brand_code} {p.comp_neg_rate_pct}%)"
            for p in bench_eval.self_only_pain_points[:3]
        )
        alert = await AlertEngine.trigger_alert(
            session,
            rule_code="CHK-005",
            target_entity_type="REVIEW_BENCHMARK",
            target_entity_key=target_key,
            error_summary=(
                f"竞品评价对标发现我方独有集中差评 {norm_spu} vs {shop_name}：{top_pains}，"
                "请联动商品组+运营组复盘改版或优化详情预期管理"
            )[:512],
            assignee_user_id=actor_id,
            ai_evidence_snapshot={
                "spu_code": norm_spu,
                "competitor_brand": brand_code,
                "competitor_shop_name": shop_name,
                "self_reviews_cnt": self_outcome.total_reviews_cnt,
                "competitor_reviews_cnt": comp_outcome.total_reviews_cnt,
                "self_only_pain_points": [
                    d.model_dump() for d in diff_dtos if d.is_self_only_pain_point
                ],
            },
            actor_user_id=actor_id,
            now=current,
        )
        chk005_ticket_no = alert.ticket_no

    # 5. Persist strictly masked payloads in `ops_review_competitor_insight` (COMPETITOR_EVAL_BENCH)
    self_json: dict[str, Any] = {
        "total_reviews_cnt": self_outcome.total_reviews_cnt,
        "positive_cnt": self_outcome.positive_cnt,
        "neutral_cnt": self_outcome.neutral_cnt,
        "negative_cnt": self_outcome.negative_cnt,
        "positive_rate_pct": str(self_outcome.positive_rate_pct),
        "negative_rate_pct": str(self_outcome.negative_rate_pct),
        "theme_clusters": [
            ReviewThemeClusterItem(
                theme_code=c.theme_code,
                theme_label=c.theme_label,
                total_mentions=c.total_mentions,
                positive_mentions=c.positive_mentions,
                negative_mentions=c.negative_mentions,
                positive_rate_pct=str(c.positive_rate_pct),
                negative_rate_pct=str(c.negative_rate_pct),
                sample_quotes=list(c.sample_quotes),
            ).model_dump()
            for c in self_outcome.theme_clusters
        ],
        "selling_points": [
            SellingPointDemandItem(
                tag=s.tag,
                theme_label=s.theme_label,
                mention_cnt=s.mention_cnt,
                channel_sources=list(s.channel_sources),
                sample_quotes=list(s.sample_quotes),
            ).model_dump()
            for s in self_outcome.selling_points
        ],
        "buyer_pain_points": [
            SellingPointDemandItem(
                tag=p.tag,
                theme_label=p.theme_label,
                mention_cnt=p.mention_cnt,
                channel_sources=list(p.channel_sources),
                sample_quotes=list(p.sample_quotes),
            ).model_dump()
            for p in self_outcome.buyer_pain_points
        ],
        "masked_review_samples": [
            MaskedReviewSampleItem(
                review_id=r.review_id,
                channel_code=cast(ReviewChannelCode, r.channel_code),
                rating=r.rating,
                sentiment=r.sentiment,
                theme_tags=list(r.theme_labels),
                buyer_nick_masked=r.buyer_nick_masked,
                content_masked=r.content_masked,
                pii_redacted_types=list(r.pii_redacted_types),
                reviewed_at=r.reviewed_at,
            ).model_dump()
            for r in self_outcome.classified_reviews[:30]
        ],
        "pii_redaction_summary": combined_pii.model_dump(),
        "degraded_to_manual": False,
    }
    bench_json: dict[str, Any] = {
        "spu_code": norm_spu,
        "competitor_brand": brand_code,
        "competitor_shop_name": shop_name,
        "competitor_reviews_cnt": comp_outcome.total_reviews_cnt,
        "sample_size_insufficient": bench_eval.sample_size_insufficient,
        "min_sample_size": min_sample,
        "benchmark_diffs": [d.model_dump() for d in diff_dtos],
        "chk005_ticket_no": chk005_ticket_no,
    }
    pub_status: InsightPublishStatus = "PUBLISHED" if req.publish_now else "DRAFT"

    existing = (
        await session.execute(
            select(OpsReviewCompetitorInsight).where(
                OpsReviewCompetitorInsight.insight_type == "COMPETITOR_EVAL_BENCH",
                OpsReviewCompetitorInsight.period_code == eff_period,
                OpsReviewCompetitorInsight.target_key == target_key,
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        row = OpsReviewCompetitorInsight(
            insight_type="COMPETITOR_EVAL_BENCH",
            period_code=eff_period,
            target_key=target_key,
            channels_covered_json=channels_covered,
            selling_points_and_looks_json=self_json,
            benchmark_diff_json=bench_json,
            ai_action_advice=bench_eval.summary_markdown,
            publish_status=pub_status,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row)
        await session.flush()
        before_snap: dict[str, Any] = {}
    else:
        if req.version is not None:
            assert_version_match(
                existing,
                req.version,
                entity_type="ops_review_competitor_insight",
                entity_id=f"{target_key}:{eff_period}",
            )
        before_snap = serialize_audit_snapshot(existing)
        updated = await update_with_version(
            session,
            OpsReviewCompetitorInsight,
            entity_id=existing.id,
            expected_version=req.version if req.version is not None else existing.version,
            values={
                "channels_covered_json": channels_covered,
                "selling_points_and_looks_json": self_json,
                "benchmark_diff_json": bench_json,
                "ai_action_advice": bench_eval.summary_markdown,
                "publish_status": pub_status,
                "is_deleted": False,
            },
            updated_by=actor_id,
        )
        assert updated is not None
        row = updated

    audit_row = await write_audit_log(
        session,
        module_code="M04_REVIEW_INSIGHT",
        action_code="COMPETITOR_REVIEW_BENCHMARK",
        entity_type="ops_review_competitor_insight",
        entity_id=f"{target_key}:{eff_period}"[:64],
        before_snapshot=before_snap,
        after_snapshot={
            "insight_id": row.id,
            "spu_code": norm_spu,
            "competitor_brand": brand_code,
            "self_reviews_cnt": self_outcome.total_reviews_cnt,
            "competitor_reviews_cnt": comp_outcome.total_reviews_cnt,
            "sample_size_insufficient": bench_eval.sample_size_insufficient,
            "self_only_pain_count": len(bench_eval.self_only_pain_points),
            "chk005_ticket_no": chk005_ticket_no,
            "pii_redaction_summary": combined_pii.model_dump(),
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    return build_benchmark_response_from_row(row, spu_name=spu.spu_name, audit_log_id=audit_row.id)


# =====================================================================
# API-029 KNOWLEDGE_BASE: Ops Knowledge Hub & 30d Uncaptured SOP Patrol (REQ-044 / CHK-014)
# =====================================================================


def _knowledge_row_to_item(row: OpsReportAndKnowledge) -> KnowledgeEntryItem:
    m = row.structured_metrics_json if isinstance(row.structured_metrics_json, dict) else {}
    norm_pair = normalize_knowledge_category(row.record_category)
    api_cat: KnowledgeApiCategory = norm_pair[0] if norm_pair else "SOP_REVIEW"
    linked_rules = [str(r).strip().upper() for r in (m.get("linked_rule_codes") or []) if str(r).strip()]
    channels = [str(c).strip() for c in (m.get("applicable_channels") or []) if str(c).strip()]
    tags = [str(t).strip() for t in (row.tags_json or []) if str(t).strip()]
    spu_val = str(m.get("spu_code") or "").strip() or None
    st: ProgressRecordStatus = cast(
        ProgressRecordStatus,
        row.status if row.status in ("DRAFT", "SUBMITTED", "ABNORMAL_UNEXPLAINED", "PUBLISHED") else "DRAFT",
    )
    pt: ProgressPeriodType = cast(
        ProgressPeriodType,
        row.period_type if row.period_type in ("WEEKLY", "MONTHLY", "EVERGREEN") else "EVERGREEN",
    )
    return KnowledgeEntryItem(
        record_id=row.id,
        record_code=row.record_code,
        knowledge_category=api_cat,
        record_category=row.record_category,
        period_type=pt,
        period_code=row.period_code or "",
        title=row.title,
        content_markdown=row.content_markdown or "",
        tags=tags,
        linked_rule_codes=linked_rules,
        applicable_channels=channels,
        spu_code=spu_val,
        owner_user_id=row.owner_user_id,
        owner_name=str(m.get("owner_name") or ""),
        reuse_count=int(row.reuse_count or 0),
        status=st,
        version=row.version,
        updated_at=to_shanghai_iso(row.updated_at),
    )


async def list_knowledge_base(
    session: AsyncSession,
    *,
    category: str | None = None,
    keyword: str | None = None,
    tag: str | None = None,
    linked_rule_code: str | None = None,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> KnowledgeBaseListResponse:
    """List & filter Ops Knowledge Base entries (`GET /api/v1/ops/knowledge-base`)."""
    all_rows = list(
        (
            await session.execute(
                select(OpsReportAndKnowledge)
                .where(
                    OpsReportAndKnowledge.is_deleted.is_(False),
                    OpsReportAndKnowledge.record_category.in_(_KNOWLEDGE_DB_CATEGORIES),
                )
                .order_by(
                    OpsReportAndKnowledge.reuse_count.desc(),
                    OpsReportAndKnowledge.updated_at.desc(),
                    OpsReportAndKnowledge.id.desc(),
                )
            )
        )
        .scalars()
        .all()
    )

    sop_cnt = selling_cnt = prompt_cnt = total_reuse = 0
    all_items: list[KnowledgeEntryItem] = []
    for row in all_rows:
        item = _knowledge_row_to_item(row)
        total_reuse += item.reuse_count
        if item.knowledge_category == "SOP_REVIEW":
            sop_cnt += 1
        elif item.knowledge_category == "WEEKLY_SELLING_POINT":
            selling_cnt += 1
        else:
            prompt_cnt += 1
        all_items.append(item)

    filter_db_cat: str | None = None
    if category and category.strip():
        pair = normalize_knowledge_category(category)
        if pair is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法知识中台分类: {category}")
        filter_db_cat = pair[1]

    kw_lower = keyword.strip().lower() if keyword and keyword.strip() else ""
    tag_lower = tag.strip().lower() if tag and tag.strip() else ""
    rule_upper = linked_rule_code.strip().upper() if linked_rule_code and linked_rule_code.strip() else ""
    st_upper = status_filter.strip().upper() if status_filter and status_filter.strip() else ""

    filtered: list[KnowledgeEntryItem] = []
    for item in all_items:
        if filter_db_cat and item.record_category != filter_db_cat:
            continue
        if st_upper and item.status != st_upper:
            continue
        if tag_lower and not any(tag_lower in t.lower() for t in item.tags):
            continue
        if rule_upper and rule_upper not in item.linked_rule_codes:
            continue
        if kw_lower:
            haystack = " ".join(
                [
                    item.record_code,
                    item.title,
                    item.content_markdown,
                    " ".join(item.tags),
                    " ".join(item.linked_rule_codes),
                    item.spu_code or "",
                ]
            ).lower()
            if kw_lower not in haystack:
                continue
        filtered.append(item)

    total = len(filtered)
    page_items = filtered[(page - 1) * page_size : page * page_size]
    return KnowledgeBaseListResponse(
        total=total,
        page=page,
        page_size=page_size,
        summary=KnowledgeBaseSummary(
            total_cnt=len(all_items),
            sop_review_cnt=sop_cnt,
            weekly_selling_point_cnt=selling_cnt,
            ai_prompt_cnt=prompt_cnt,
            total_reuse_cnt=total_reuse,
        ),
        records=page_items,
    )


async def reuse_knowledge_entry(
    session: AsyncSession,
    user_ctx: UserContext,
    record_id: int,
    *,
    client_ip: str = "",
) -> KnowledgeEntryItem:
    """Atomically increment `reuse_count` on one Ops Knowledge Base entry (1-click copy reuse)."""
    row = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.id == record_id,
                OpsReportAndKnowledge.record_category.in_(_KNOWLEDGE_DB_CATEGORIES),
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"知识中台条目不存在: {record_id}",
            http_status=status.HTTP_404_NOT_FOUND,
        )

    before_cnt = int(row.reuse_count or 0)
    updated = await update_with_version(
        session,
        OpsReportAndKnowledge,
        entity_id=row.id,
        expected_version=row.version,
        values={"reuse_count": before_cnt + 1},
        updated_by=user_ctx.user_id,
    )
    assert updated is not None

    await write_audit_log(
        session,
        module_code="M04_KNOWLEDGE_BASE",
        action_code="KNOWLEDGE_ENTRY_REUSED",
        entity_type="ops_report_and_knowledge",
        entity_id=updated.record_code,
        before_snapshot={"reuse_count": before_cnt},
        after_snapshot={"reuse_count": updated.reuse_count},
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    return _knowledge_row_to_item(updated)


async def execute_knowledge_base_action(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: TeamProgressAndKnowledgeRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> TeamProgressAndKnowledgeResponse:
    """API-029 `domain='KNOWLEDGE_BASE'`: CRUD, reuse & 30d uncaptured SOP gap patrol (`CHK-014`)."""
    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    owner_name = user_ctx.real_name if user_ctx is not None else "JOB-011(SYSTEM)"

    # ------------------------------------------------------------------
    # Branch 1: REUSE (increment reuse_count)
    # ------------------------------------------------------------------
    if req.action == "REUSE":
        if req.record_id is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "REUSE 必须指定 record_id")
        assert user_ctx is not None
        item = await reuse_knowledge_entry(session, user_ctx, req.record_id, client_ip=client_ip)
        return TeamProgressAndKnowledgeResponse(
            domain="KNOWLEDGE_BASE",
            action="REUSE",
            record_id=item.record_id,
            record_code=item.record_code,
            period_type=item.period_type,
            period_code=item.period_code,
            title=item.title,
            owner_user_id=item.owner_user_id,
            owner_name=item.owner_name,
            status=item.status,
            version=item.version,
            content_markdown=item.content_markdown,
            knowledge_item=item,
            knowledge_items=[item],
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 2: PATROL_SOP_GAP / PATROL_CHECK (30d >=3 recurring alerts without SOP -> CHK-014)
    # ------------------------------------------------------------------
    if req.action in ("PATROL_SOP_GAP", "PATROL_CHECK"):
        chk014_rule = await RuleLoader.get_rule(session, "CHK-014")
        cfg_window, cfg_min_repeat = parse_chk014_thresholds(
            chk014_rule.threshold_params if chk014_rule else None
        )
        window_days = req.window_days if req.window_days is not None else cfg_window
        min_repeat = req.min_repeat_cnt if req.min_repeat_cnt is not None else cfg_min_repeat
        cutoff = current - timedelta(days=window_days)

        # 2a. Collect all active PUBLISHED KNOWLEDGE_SOP covered rule codes
        sop_rows = (
            await session.execute(
                select(OpsReportAndKnowledge).where(
                    OpsReportAndKnowledge.is_deleted.is_(False),
                    OpsReportAndKnowledge.record_category == "KNOWLEDGE_SOP",
                    OpsReportAndKnowledge.status == "PUBLISHED",
                )
            )
        ).scalars().all()
        covered_rule_codes: set[str] = set()
        for srow in sop_rows:
            sm = srow.structured_metrics_json if isinstance(srow.structured_metrics_json, dict) else {}
            for rc in sm.get("linked_rule_codes") or []:
                if str(rc).strip():
                    covered_rule_codes.add(str(rc).strip().upper())
            for tg in srow.tags_json or []:
                tg_u = str(tg).strip().upper()
                if tg_u.startswith(("CHK-", "SUM-")):
                    covered_rule_codes.add(tg_u)

        # 2b. Scan gov_alert_ticket over rolling window_days grouped by rule_code (exclude CHK-014 itself)
        recent_tickets = (
            await session.execute(
                select(GovAlertTicket).where(
                    GovAlertTicket.is_deleted.is_(False),
                    GovAlertTicket.rule_code != "CHK-014",
                    GovAlertTicket.created_at >= cutoff,
                )
            )
        ).scalars().all()

        agg_by_rule: dict[str, dict[str, Any]] = {}
        for tkt in recent_tickets:
            rc = str(tkt.rule_code).strip().upper()
            bucket = agg_by_rule.setdefault(
                rc,
                {
                    "repeat_cnt": 0,
                    "dept_name": tkt.dept_name,
                    "severity_level": tkt.severity_level,
                    "ticket_nos": [],
                },
            )
            bucket["repeat_cnt"] += max(1, int(tkt.hit_count or 1))
            if len(bucket["ticket_nos"]) < 5:
                bucket["ticket_nos"].append(tkt.ticket_no)

        rule_meta_rows = (
            await session.execute(
                select(CfgCheckRuleDict).where(CfgCheckRuleDict.rule_code.in_(list(agg_by_rule.keys())))
            )
        ).scalars().all() if agg_by_rule else []
        rule_meta_by_code = {r.rule_code: r for r in rule_meta_rows}

        sop_gaps: list[SopGapItem] = []
        generated_tickets: list[str] = []

        for rc, info in sorted(agg_by_rule.items(), key=lambda kv: (-kv[1]["repeat_cnt"], kv[0])):
            rep_cnt = int(info["repeat_cnt"])
            if rep_cnt < min_repeat:
                continue
            is_covered = rc in covered_rule_codes
            rmeta = rule_meta_by_code.get(rc)
            rule_desc = str(rmeta.item_title) if rmeta is not None else rc
            chk014_no: str | None = None

            if not is_covered:
                alert = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-014",
                    target_entity_type="SOP_GAP",
                    target_entity_key=rc,
                    error_summary=(
                        f"近 {window_days} 天异常规则 {rc}（{rule_desc}）已重复触发 {rep_cnt} 次"
                        f"（阈值≥{min_repeat}次），但运营《组内知识中台》尚未沉淀已发布的复盘 SOP"
                    )[:512],
                    assignee_user_id=actor_id,
                    ai_evidence_snapshot={
                        "gap_rule_code": rc,
                        "rule_desc": rule_desc,
                        "window_days": window_days,
                        "min_repeat_cnt": min_repeat,
                        "repeat_cnt": rep_cnt,
                        "sample_ticket_nos": list(info["ticket_nos"]),
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                chk014_no = alert.ticket_no
                generated_tickets.append(alert.ticket_no)

            sop_gaps.append(
                SopGapItem(
                    rule_code=rc,
                    rule_desc=rule_desc,
                    dept_name=str(info["dept_name"]),
                    severity_level=str(info["severity_level"]),
                    repeat_cnt=rep_cnt,
                    window_days=window_days,
                    covered_by_sop=is_covered,
                    chk014_ticket_no=chk014_no,
                    sample_ticket_nos=list(info["ticket_nos"]),
                )
            )

        audit_row = await write_audit_log(
            session,
            module_code="M04_KNOWLEDGE_BASE",
            action_code="KNOWLEDGE_SOP_GAP_PATROL",
            entity_type="ops_report_and_knowledge",
            entity_id=f"SOP-PATROL-{current.strftime('%Y%m%d%H%M%S')}"[:64],
            before_snapshot={},
            after_snapshot={
                "window_days": window_days,
                "min_repeat_cnt": min_repeat,
                "gap_rules": [g.rule_code for g in sop_gaps if not g.covered_by_sop],
                "covered_rules": [g.rule_code for g in sop_gaps if g.covered_by_sop],
                "generated_tickets": generated_tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-011(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        return TeamProgressAndKnowledgeResponse(
            domain="KNOWLEDGE_BASE",
            action="PATROL_SOP_GAP",
            period_type="EVERGREEN",
            period_code=_default_iso_week(current),
            channel_code="ALL_CHANNELS",
            title=f"近{window_days}天高频重复异常未沉淀SOP巡检(CHK-014)",
            owner_user_id=actor_id,
            owner_name=owner_name,
            status="ABNORMAL_UNEXPLAINED" if generated_tickets else "PUBLISHED",
            generated_tickets=generated_tickets,
            sop_gaps=sop_gaps,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch 3: SAVE_DRAFT / SUBMIT / PUBLISH knowledge entry (with 40901)
    # ------------------------------------------------------------------
    cat_pair = normalize_knowledge_category(req.knowledge_category or "SOP_REVIEW")
    if cat_pair is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法知识中台分类: {req.knowledge_category}")
    _api_cat, db_cat = cat_pair

    title = (req.title or "").strip()
    content_md = (req.content_markdown or "").strip()
    if not title:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "知识中台条目标题(title)不能为空")
    if not content_md:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "知识中台条目正文(content_markdown)不能为空")

    linked_rules = sorted({c.strip().upper() for c in req.linked_rule_codes if c and c.strip()})
    tags_clean = list(dict.fromkeys(t.strip() for t in req.tags if t and t.strip()))
    channels_clean: list[str] = (
        [str(c) for c in req.applicable_channels]
        if req.applicable_channels
        else [str(req.channel_code)]
    )
    spu_clean = req.spu_code.strip().upper() if req.spu_code and req.spu_code.strip() else None

    target_status: ProgressRecordStatus = (
        "DRAFT" if req.action == "SAVE_DRAFT" else "PUBLISHED"
    )
    eff_period_type: ProgressPeriodType = (
        "WEEKLY" if db_cat == "WEEKLY_NEW_SELLING_PT" else "EVERGREEN"
    )
    eff_period_code = (
        req.period_code.strip()
        if req.period_code and req.period_code.strip()
        else (_default_iso_week(current) if eff_period_type == "WEEKLY" else "EVERGREEN")
    )
    metrics_json: dict[str, Any] = {
        "owner_name": owner_name,
        "linked_rule_codes": linked_rules,
        "applicable_channels": channels_clean,
        "spu_code": spu_clean,
    }

    existing_row: OpsReportAndKnowledge | None = None
    if req.record_id is not None:
        existing_row = (
            await session.execute(
                select(OpsReportAndKnowledge).where(
                    OpsReportAndKnowledge.id == req.record_id,
                    OpsReportAndKnowledge.record_category.in_(_KNOWLEDGE_DB_CATEGORIES),
                    OpsReportAndKnowledge.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if existing_row is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"知识中台条目不存在: {req.record_id}",
                http_status=status.HTTP_404_NOT_FOUND,
            )

    if existing_row is None:
        prefix = "SOP" if db_cat == "KNOWLEDGE_SOP" else ("SPT" if db_cat == "WEEKLY_NEW_SELLING_PT" else "PRM")
        rec_code = f"KB-{prefix}-{current.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"[:40]
        row = OpsReportAndKnowledge(
            record_code=rec_code,
            record_category=db_cat,
            period_type=eff_period_type,
            period_code=eff_period_code,
            title=title[:256],
            structured_metrics_json=metrics_json,
            content_markdown=content_md,
            tags_json=tags_clean,
            owner_user_id=actor_id,
            reuse_count=0,
            status=target_status,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row)
        await session.flush()
        before_snap: dict[str, Any] = {}
    else:
        ver_check = req.version if req.version is not None else existing_row.version
        assert_version_match(
            existing_row,
            ver_check,
            entity_type="ops_report_and_knowledge",
            entity_id=existing_row.record_code,
        )
        before_snap = serialize_audit_snapshot(existing_row)
        updated = await update_with_version(
            session,
            OpsReportAndKnowledge,
            entity_id=existing_row.id,
            expected_version=ver_check,
            values={
                "record_category": db_cat,
                "period_type": eff_period_type,
                "period_code": eff_period_code,
                "title": title[:256],
                "structured_metrics_json": metrics_json,
                "content_markdown": content_md,
                "tags_json": tags_clean,
                "status": target_status,
            },
            updated_by=actor_id,
        )
        assert updated is not None
        row = updated

    audit_row = await write_audit_log(
        session,
        module_code="M04_KNOWLEDGE_BASE",
        action_code="KNOWLEDGE_ENTRY_PUBLISHED" if target_status == "PUBLISHED" else "KNOWLEDGE_ENTRY_SAVED",
        entity_type="ops_report_and_knowledge",
        entity_id=row.record_code,
        before_snapshot=before_snap,
        after_snapshot={
            "record_id": row.id,
            "record_code": row.record_code,
            "record_category": db_cat,
            "title": row.title,
            "linked_rule_codes": linked_rules,
            "tags": tags_clean,
            "status": target_status,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    item = _knowledge_row_to_item(row)
    return TeamProgressAndKnowledgeResponse(
        domain="KNOWLEDGE_BASE",
        action=req.action,
        record_id=item.record_id,
        record_code=item.record_code,
        period_type=item.period_type,
        period_code=item.period_code,
        channel_code=req.channel_code,
        title=item.title,
        owner_user_id=item.owner_user_id,
        owner_name=item.owner_name,
        status=item.status,
        version=item.version,
        content_markdown=item.content_markdown,
        knowledge_item=item,
        knowledge_items=[item],
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )
