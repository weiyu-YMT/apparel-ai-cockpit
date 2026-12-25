"""Business service for DEV-028: API-028 (SELF_CLUSTER) & API-029 (WORK_PROGRESS / CHK-013).

Enforces:
- Redline #1 / RULE-036: 100% buyer PII (phone, landline, ID, WeChat/QQ, detailed address, nickname)
  masked via `pii_masking.py` IMMEDIATELY upon ingestion — raw PII NEVER enters PostgreSQL,
  external LLM prompts, `gov_audit_log`, `gov_alert_ticket`, or API responses.
- REQ-032 / API-028 (`SELF_CLUSTER`): 3-channel (DOUYIN/TMALL/WECHAT_VIDEO + XIAOHONGSHU)
  sentiment & 7-theme clustering, `422/42218` SPU/item mapping verification, masked buyer-show
  outfit gallery, 《卖点-买家需求清单》 with 10s AI timeout breaker (`degraded_to_manual=True`),
  optimistic lock (`40901`), `.xlsx` template & import (`422/42202` `ExcelRowError[]`).
- REQ-043 / API-029 (`WORK_PROGRESS`): Weekly/Monthly channel work plans & result reports,
  pure-Decimal completion rate, dynamic `CHK-013` `min_reason_len` (default 10 non-whitespace chars),
  `ABNORMAL_UNEXPLAINED` + `CHK-013` yellow alert to Ops Head + GM (or `422/42219` in strict mode),
  `PATROL_CHECK` (manual & Friday 20:00 `JOB-011`), `40901` optimistic lock, same-tx audit log.
"""

from __future__ import annotations

import io
import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import Workbook
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.review_cluster_advisor import (
    LlmReviewCallable,
    generate_selling_point_demand_advice,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.pii_masking import mask_buyer_nickname, mask_pii_text
from app.core.security import UserContext
from app.models.channel import (
    OpsChannelListing,
    OpsReportAndKnowledge,
    OpsReviewCompetitorInsight,
)
from app.models.product import ProdSpuMaster
from app.rules.alert_engine import AlertEngine
from app.rules.inventory_engine import FOUR_CHANNELS
from app.rules.ops_insight_engine import (
    MaskedReviewRecord,
    cluster_masked_reviews,
    evaluate_work_progress_tasks,
    parse_chk013_params,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.ops_insight_progress import (
    BuyerShowUploadInput,
    InsightPublishStatus,
    MaskedBuyerShowItem,
    MaskedReviewSampleItem,
    PiiRedactionSummary,
    ProgressChannelCode,
    ProgressPeriodType,
    ProgressRecordStatus,
    RawReviewInput,
    ReviewChannelCode,
    ReviewClusterRequest,
    ReviewClusterResponse,
    ReviewThemeClusterItem,
    SellingPointDemandItem,
    TeamProgressAndKnowledgeRequest,
    TeamProgressAndKnowledgeResponse,
    WorkProgressListResponse,
    WorkProgressRecordItem,
    WorkProgressSummaryStats,
    WorkProgressTaskOutput,
)
from app.schemas.product import ExcelRowError
from app.services.inventory_service import _read_tabular_rows
from app.services.ops_knowledge_benchmark_service import (
    build_benchmark_response_from_row,
    execute_knowledge_base_action,
    run_competitor_review_benchmark,
)

_REVIEW_EXCEL_HEADER_ALIASES: dict[str, str] = {
    "spu_code": "spu_code",
    "货号": "spu_code",
    "spu货号": "spu_code",
    "channel_code": "channel_code",
    "渠道": "channel_code",
    "渠道编码": "channel_code",
    "buyer_nick": "buyer_nick",
    "买家昵称": "buyer_nick",
    "昵称": "buyer_nick",
    "content": "content",
    "评价内容": "content",
    "评价正文": "content",
    "rating": "rating",
    "评分": "rating",
    "星级": "rating",
    "platform_item_id": "platform_item_id",
    "平台商品id": "platform_item_id",
    "商品id": "platform_item_id",
    "likes_cnt": "likes_cnt",
    "点赞数": "likes_cnt",
    "buyer_show_urls": "buyer_show_urls",
    "买家秀图片": "buyer_show_urls",
    "穿搭图": "buyer_show_urls",
    "is_face_privacy_masked": "is_face_privacy_masked",
    "已打码": "is_face_privacy_masked",
    "reviewed_at": "reviewed_at",
    "评价时间": "reviewed_at",
}

_VALID_PROGRESS_CHANNELS: frozenset[str] = frozenset(
    {"DOUYIN", "TMALL", "WECHAT_VIDEO", "XIAOHONGSHU", "ALL_CHANNELS"}
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _default_iso_week(now: datetime) -> str:
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _default_month_code(now: datetime) -> str:
    return now.strftime("%Y-%m")


def _parse_bool_flag(raw: Any, *, default: bool = True) -> bool:
    if raw is None or str(raw).strip() == "":
        return default
    if isinstance(raw, bool):
        return raw
    return str(raw).strip().lower() in ("1", "true", "yes", "y", "是")


def _parse_opt_dt(raw: Any) -> datetime | None:
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, datetime):
        return _to_shanghai(raw)
    cleaned = str(raw).strip().replace("/", "-")
    if " " in cleaned and "T" not in cleaned:
        cleaned = cleaned.replace(" ", "T", 1)
    try:
        return _to_shanghai(datetime.fromisoformat(cleaned))
    except ValueError:
        return None


def _build_review_response_from_row(
    row: OpsReviewCompetitorInsight,
    *,
    spu_name: str,
    audit_log_id: int | None = None,
) -> ReviewClusterResponse:
    payload = row.selling_points_and_looks_json if isinstance(row.selling_points_and_looks_json, dict) else {}
    channels = [str(c) for c in (row.channels_covered_json or [])]
    pub_status: InsightPublishStatus = (
        "PUBLISHED" if row.publish_status == "PUBLISHED" else "DRAFT"
    )
    pii_raw = payload.get("pii_redaction_summary")
    pii_summary = (
        PiiRedactionSummary.model_validate(pii_raw)
        if isinstance(pii_raw, dict)
        else PiiRedactionSummary()
    )

    return ReviewClusterResponse(
        mode="SELF_CLUSTER",
        insight_id=row.id,
        insight_type=row.insight_type,
        spu_code=row.target_key,
        spu_name=spu_name,
        period_code=row.period_code,
        channels_covered=channels,
        publish_status=pub_status,
        version=row.version,
        total_reviews_cnt=int(payload.get("total_reviews_cnt", 0)),
        positive_cnt=int(payload.get("positive_cnt", 0)),
        neutral_cnt=int(payload.get("neutral_cnt", 0)),
        negative_cnt=int(payload.get("negative_cnt", 0)),
        positive_rate_pct=str(payload.get("positive_rate_pct", "0.00")),
        negative_rate_pct=str(payload.get("negative_rate_pct", "0.00")),
        theme_clusters=[
            ReviewThemeClusterItem.model_validate(t)
            for t in (payload.get("theme_clusters") or [])
            if isinstance(t, dict)
        ],
        selling_points=[
            SellingPointDemandItem.model_validate(s)
            for s in (payload.get("selling_points") or [])
            if isinstance(s, dict)
        ],
        buyer_pain_points=[
            SellingPointDemandItem.model_validate(p)
            for p in (payload.get("buyer_pain_points") or [])
            if isinstance(p, dict)
        ],
        masked_look_imgs=[
            MaskedBuyerShowItem.model_validate(img)
            for img in (payload.get("masked_look_imgs") or [])
            if isinstance(img, dict)
        ],
        masked_review_samples=[
            MaskedReviewSampleItem.model_validate(r)
            for r in (payload.get("masked_review_samples") or [])
            if isinstance(r, dict)
        ],
        pii_redaction_summary=pii_summary,
        ai_action_advice=row.ai_action_advice,
        degraded_to_manual=bool(payload.get("degraded_to_manual", False)),
        benchmark_diffs=[],
        audit_log_id=audit_log_id,
        operated_at=to_shanghai_iso(row.updated_at),
    )


async def run_review_cluster_and_benchmark(
    session: AsyncSession,
    user_ctx: UserContext,
    req: ReviewClusterRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmReviewCallable | None = None,
) -> ReviewClusterResponse:
    """API-028: 3-channel masked SELF_CLUSTER (REQ-032) & COMPETITOR_BENCHMARK (REQ-033 / CHK-005)."""
    if req.mode == "COMPETITOR_BENCHMARK":
        return await run_competitor_review_benchmark(
            session,
            user_ctx,
            req,
            client_ip=client_ip,
            now=now,
        )

    if not req.reviews_payload:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "SELF_CLUSTER 至少须提供 1 条渠道评价数据")

    current = _to_shanghai(now)
    actor_id = user_ctx.user_id
    norm_spu = req.spu_code.strip().upper()
    eff_period = (req.period_code or _default_iso_week(current)).strip()

    # 1. Verify SPU exists & validate any supplied platform_item_id mapping -> 422 / 42218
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

    allowed_channels = set(req.channel_codes) if req.channel_codes else set(FOUR_CHANNELS)
    for idx, raw_rev in enumerate(req.reviews_payload, start=1):
        if raw_rev.channel_code not in allowed_channels:
            raise BizError(
                ErrorCode.REVIEW_CHANNEL_MAPPING_MISMATCH,
                f"评价渠道标识与店铺商品映射不一致：第 {idx} 条评价渠道 {raw_rev.channel_code} 未在本次勾选渠道中",
            )
        if raw_rev.platform_item_id and raw_rev.platform_item_id.strip():
            item_id = raw_rev.platform_item_id.strip()
            listing_match = (
                await session.execute(
                    select(OpsChannelListing).where(
                        OpsChannelListing.channel_code == raw_rev.channel_code,
                        OpsChannelListing.platform_item_id == item_id,
                        OpsChannelListing.is_deleted.is_(False),
                    )
                )
            ).scalar_one_or_none()
            if listing_match is not None and listing_match.spu_code != norm_spu:
                raise BizError(
                    ErrorCode.REVIEW_CHANNEL_MAPPING_MISMATCH,
                    (
                        f"评价渠道标识与店铺商品映射不一致：渠道 {raw_rev.channel_code} 平台商品 "
                        f"{item_id} 归属 {listing_match.spu_code}，与提交货号 {norm_spu} 冲突"
                    ),
                )

    # 2. MANDATORY PRE-PERSISTENCE PII MASKING (Redline #1 / RULE-036)
    masked_records: list[MaskedReviewRecord] = []
    masked_look_imgs: list[MaskedBuyerShowItem] = []
    phone_total = 0
    id_total = 0
    addr_total = 0
    wx_total = 0
    nick_total = 0
    covered_channels_set: set[str] = set()

    for idx, raw_rev in enumerate(req.reviews_payload, start=1):
        covered_channels_set.add(raw_rev.channel_code)
        rev_id = (raw_rev.review_id or f"REV-{idx:03d}-{uuid.uuid4().hex[:6].upper()}").strip()
        nick_masked, was_nick_masked = mask_buyer_nickname(raw_rev.buyer_nick)
        if was_nick_masked:
            nick_total += 1

        text_res = mask_pii_text(raw_rev.content)
        phone_total += text_res.masked_phone_cnt
        id_total += text_res.masked_id_cnt
        addr_total += text_res.masked_address_cnt
        wx_total += text_res.masked_wechat_cnt

        redacted_types = list(text_res.redacted_types)
        if was_nick_masked and "NICKNAME" not in redacted_types:
            redacted_types.append("NICKNAME")

        rev_ts = to_shanghai_iso(raw_rev.reviewed_at or current)
        masked_records.append(
            MaskedReviewRecord(
                review_id=rev_id,
                channel_code=raw_rev.channel_code,
                rating=raw_rev.rating,
                buyer_nick_masked=nick_masked,
                content_masked=text_res.masked_text,
                pii_redacted_types=tuple(redacted_types),
                reviewed_at=rev_ts,
            )
        )

        # Process buyer-show outfit photos with explicit privacy-masking metadata & masked captions
        for raw_img in raw_rev.buyer_show_urls:
            if isinstance(raw_img, BuyerShowUploadInput):
                img_url = raw_img.img_url.strip()
                face_masked = raw_img.is_face_privacy_masked
                cap_res = mask_pii_text(raw_img.caption or text_res.masked_text[:60])
                phone_total += cap_res.masked_phone_cnt
                id_total += cap_res.masked_id_cnt
                addr_total += cap_res.masked_address_cnt
                wx_total += cap_res.masked_wechat_cnt
                caption_masked = cap_res.masked_text
            else:
                img_url = str(raw_img).strip()
                face_masked = True
                caption_masked = text_res.masked_text[:60]

            if not img_url:
                continue
            privacy_note = (
                "买家头像及面部已核验脱敏打码"
                if face_masked
                else "待人工复核面部隐私打码（已隔离未脱敏标识）"
            )
            masked_look_imgs.append(
                MaskedBuyerShowItem(
                    img_url=img_url,
                    channel_code=raw_rev.channel_code,
                    buyer_nick_masked=nick_masked,
                    caption_masked=caption_masked,
                    likes_cnt=raw_rev.likes_cnt,
                    is_face_privacy_masked=face_masked,
                    privacy_mask_note=privacy_note,
                )
            )

    masked_look_imgs.sort(key=lambda x: (-x.likes_cnt, x.channel_code))
    channels_covered = sorted(covered_channels_set)

    # 3. Deterministic pure-Decimal clustering + 10s AI timeout breaker on MASKED data ONLY
    outcome = cluster_masked_reviews(masked_records)
    ai_advice, degraded = await generate_selling_point_demand_advice(
        spu_code=spu.spu_code,
        spu_name=spu.spu_name,
        channels_covered=channels_covered,
        outcome=outcome,
        llm_callable=llm_callable,
    )

    pii_summary = PiiRedactionSummary(
        masked_phone_cnt=phone_total,
        masked_id_cnt=id_total,
        masked_address_cnt=addr_total,
        masked_wechat_cnt=wx_total,
        masked_nick_cnt=nick_total,
    )

    theme_dtos = [
        ReviewThemeClusterItem(
            theme_code=c.theme_code,
            theme_label=c.theme_label,
            total_mentions=c.total_mentions,
            positive_mentions=c.positive_mentions,
            negative_mentions=c.negative_mentions,
            positive_rate_pct=str(c.positive_rate_pct),
            negative_rate_pct=str(c.negative_rate_pct),
            sample_quotes=list(c.sample_quotes),
        )
        for c in outcome.theme_clusters
    ]
    selling_dtos = [
        SellingPointDemandItem(
            tag=s.tag,
            theme_label=s.theme_label,
            mention_cnt=s.mention_cnt,
            channel_sources=list(s.channel_sources),
            sample_quotes=list(s.sample_quotes),
        )
        for s in outcome.selling_points
    ]
    pain_dtos = [
        SellingPointDemandItem(
            tag=p.tag,
            theme_label=p.theme_label,
            mention_cnt=p.mention_cnt,
            channel_sources=list(p.channel_sources),
            sample_quotes=list(p.sample_quotes),
        )
        for p in outcome.buyer_pain_points
    ]
    sample_dtos = [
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
        )
        for r in outcome.classified_reviews
    ]

    persisted_json: dict[str, Any] = {
        "total_reviews_cnt": outcome.total_reviews_cnt,
        "positive_cnt": outcome.positive_cnt,
        "neutral_cnt": outcome.neutral_cnt,
        "negative_cnt": outcome.negative_cnt,
        "positive_rate_pct": str(outcome.positive_rate_pct),
        "negative_rate_pct": str(outcome.negative_rate_pct),
        "theme_clusters": [t.model_dump() for t in theme_dtos],
        "selling_points": [s.model_dump() for s in selling_dtos],
        "buyer_pain_points": [p.model_dump() for p in pain_dtos],
        "masked_look_imgs": [img.model_dump() for img in masked_look_imgs],
        "masked_review_samples": [s.model_dump() for s in sample_dtos],
        "pii_redaction_summary": pii_summary.model_dump(),
        "degraded_to_manual": degraded,
    }
    pub_status: InsightPublishStatus = "PUBLISHED" if req.publish_now else "DRAFT"

    # 4. Upsert `ops_review_competitor_insight` (insight_type='SELF_REVIEW_LOOK') with 40901 guard
    existing = (
        await session.execute(
            select(OpsReviewCompetitorInsight).where(
                OpsReviewCompetitorInsight.insight_type == "SELF_REVIEW_LOOK",
                OpsReviewCompetitorInsight.period_code == eff_period,
                OpsReviewCompetitorInsight.target_key == norm_spu,
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        insight_row = OpsReviewCompetitorInsight(
            insight_type="SELF_REVIEW_LOOK",
            period_code=eff_period,
            target_key=norm_spu,
            channels_covered_json=channels_covered,
            selling_points_and_looks_json=persisted_json,
            benchmark_diff_json={},
            ai_action_advice=ai_advice,
            publish_status=pub_status,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(insight_row)
        await session.flush()
        before_snap: dict[str, Any] = {}
    else:
        if req.version is not None:
            assert_version_match(
                existing,
                req.version,
                entity_type="ops_review_competitor_insight",
                entity_id=f"{norm_spu}:{eff_period}",
            )
        before_snap = {
            "insight_id": existing.id,
            "period_code": existing.period_code,
            "publish_status": existing.publish_status,
            "version": existing.version,
        }
        updated_row = await update_with_version(
            session,
            OpsReviewCompetitorInsight,
            entity_id=existing.id,
            expected_version=req.version if req.version is not None else existing.version,
            values={
                "channels_covered_json": channels_covered,
                "selling_points_and_looks_json": persisted_json,
                "ai_action_advice": ai_advice,
                "publish_status": pub_status,
                "is_deleted": False,
            },
            updated_by=actor_id,
        )
        assert updated_row is not None
        insight_row = updated_row

    # 5. Same-tx immutable audit log (strictly masked metrics ONLY — ZERO raw PII!)
    audit_row = await write_audit_log(
        session,
        module_code="M04_REVIEW_INSIGHT",
        action_code="SELF_REVIEW_CLUSTER",
        entity_type="ops_review_competitor_insight",
        entity_id=f"{norm_spu}:{eff_period}"[:64],
        before_snapshot=before_snap,
        after_snapshot={
            "insight_id": insight_row.id,
            "spu_code": norm_spu,
            "period_code": eff_period,
            "channels_covered": channels_covered,
            "total_reviews_cnt": outcome.total_reviews_cnt,
            "positive_rate_pct": str(outcome.positive_rate_pct),
            "negative_rate_pct": str(outcome.negative_rate_pct),
            "pii_redaction_summary": pii_summary.model_dump(),
            "publish_status": pub_status,
            "degraded_to_manual": degraded,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return _build_review_response_from_row(
        insight_row,
        spu_name=spu.spu_name,
        audit_log_id=audit_row.id,
    )


async def list_review_insights(
    session: AsyncSession,
    *,
    insight_type: str = "SELF_REVIEW_LOOK",
    spu_code: str | None = None,
    channel_code: str | None = None,
    period_code: str | None = None,
    publish_status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[ReviewClusterResponse]:
    """List persisted masked review insights or competitor benchmarks (`GET /api/v1/ops/reviews/insights`)."""
    eff_type = insight_type.strip().upper() if insight_type else "SELF_REVIEW_LOOK"
    if eff_type not in ("SELF_REVIEW_LOOK", "COMPETITOR_EVAL_BENCH"):
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"非法评价洞察类型: {insight_type}")

    stmt = (
        select(OpsReviewCompetitorInsight, ProdSpuMaster.spu_name)
        .outerjoin(
            ProdSpuMaster,
            (ProdSpuMaster.spu_code == OpsReviewCompetitorInsight.target_key)
            & (ProdSpuMaster.is_deleted.is_(False)),
        )
        .where(
            OpsReviewCompetitorInsight.is_deleted.is_(False),
            OpsReviewCompetitorInsight.insight_type == eff_type,
        )
    )
    if spu_code and spu_code.strip():
        norm_spu = spu_code.strip().upper()
        if eff_type == "COMPETITOR_EVAL_BENCH":
            stmt = stmt.where(OpsReviewCompetitorInsight.target_key.like(f"{norm_spu}:%"))
        else:
            stmt = stmt.where(OpsReviewCompetitorInsight.target_key == norm_spu)
    if period_code and period_code.strip():
        stmt = stmt.where(OpsReviewCompetitorInsight.period_code == period_code.strip())
    if publish_status and publish_status in ("DRAFT", "PUBLISHED"):
        stmt = stmt.where(OpsReviewCompetitorInsight.publish_status == publish_status)

    rows = (
        await session.execute(
            stmt.order_by(OpsReviewCompetitorInsight.updated_at.desc(), OpsReviewCompetitorInsight.id.desc())
        )
    ).all()

    # For COMPETITOR_EVAL_BENCH, resolve SPU display names by spu_code prefix in target_key
    spu_name_map: dict[str, str] = {}
    if eff_type == "COMPETITOR_EVAL_BENCH" and rows:
        bench_codes = sorted({r.target_key.split(":", 1)[0] for r, _ in rows})
        spu_res = (
            await session.execute(
                select(ProdSpuMaster.spu_code, ProdSpuMaster.spu_name).where(
                    ProdSpuMaster.spu_code.in_(bench_codes),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).all()
        spu_name_map = {str(c): str(n) for c, n in spu_res}

    kw_lower = keyword.strip().lower() if keyword and keyword.strip() else ""
    items: list[ReviewClusterResponse] = []
    for row, spu_name_raw in rows:
        if eff_type == "COMPETITOR_EVAL_BENCH":
            code_prefix = row.target_key.split(":", 1)[0]
            spu_name = spu_name_map.get(code_prefix, code_prefix)
            dto = build_benchmark_response_from_row(row, spu_name=spu_name)
        else:
            spu_name = str(spu_name_raw or row.target_key)
            dto = _build_review_response_from_row(row, spu_name=spu_name)
        if channel_code and channel_code not in dto.channels_covered:
            continue
        haystack = f"{dto.spu_code} {dto.spu_name} {dto.period_code} {dto.competitor_brand or ''}".lower()
        if kw_lower and kw_lower not in haystack:
            continue
        items.append(dto)

    total = len(items)
    page_items = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[ReviewClusterResponse](
        total=total,
        page=page,
        page_size=page_size,
        records=page_items,
    )


def build_review_template_xlsx() -> bytes:
    """Build standard zero-cost `.xlsx` template for 3-channel hot-style review batch import."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "三渠道评价与买家秀导入模板"
    ws.append(
        [
            "spu_code",
            "channel_code",
            "buyer_nick",
            "rating",
            "content",
            "likes_cnt",
            "buyer_show_urls",
            "is_face_privacy_masked",
            "platform_item_id",
        ]
    )
    ws.append(
        [
            "SPU-2026AW-088",
            "DOUYIN",
            "张小明123",
            5,
            "版型特别显瘦垂感很好，面料柔软透气无色差，身高165穿M码刚刚好！",
            18,
            "https://assets.example.com/look/spu088-look1.jpg",
            "TRUE",
            "",
        ]
    )
    ws.append(
        [
            "SPU-2026AW-088",
            "TMALL",
            "李女士",
            2,
            "拉链有点卡顿且袖口有线头，希望加强品控。",
            6,
            "",
            "TRUE",
            "",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


async def import_reviews_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    spu_code_override: str | None = None,
    period_code: str | None = None,
    publish_now: bool = False,
    client_ip: str = "",
    now: datetime | None = None,
    llm_callable: LlmReviewCallable | None = None,
) -> ReviewClusterResponse:
    """Parse `.xlsx`/`.csv` 3-channel reviews (`422/42202` `ExcelRowError[]`), mask PII & cluster."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "评价导入模板至少须包含表头与 1 行有效评价")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canonical = _REVIEW_EXCEL_HEADER_ALIASES.get(hdr.lower()) or _REVIEW_EXCEL_HEADER_ALIASES.get(hdr)
        if canonical:
            col_map[canonical] = idx

    required = ["channel_code", "content"]
    if not (spu_code_override and spu_code_override.strip()):
        required.insert(0, "spu_code")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"评价导入模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=col,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {col}",
                    ).model_dump()
                    for col in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_reviews: list[RawReviewInput] = []
    detected_spus: set[str] = set()
    if spu_code_override and spu_code_override.strip():
        detected_spus.add(spu_code_override.strip().upper())

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue

        row_spu = str(_cell(row, "spu_code") or spu_code_override or "").strip().upper()
        if len(row_spu) < 3:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=row_spu,
                    error_msg="款号(spu_code)不能为空且长度至少 3 位",
                )
            )
            continue
        detected_spus.add(row_spu)

        ch = str(_cell(row, "channel_code") or "").strip().upper()
        if ch not in FOUR_CHANNELS:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="channel_code",
                    raw_value=ch,
                    error_msg="渠道编码须为 DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU",
                )
            )
            continue

        content_raw = str(_cell(row, "content") or "").strip()
        if not content_raw:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="content",
                    raw_value="",
                    error_msg="评价正文不能为空",
                )
            )
            continue

        rating_raw = _cell(row, "rating")
        rating_val = 5
        if rating_raw is not None and str(rating_raw).strip() != "":
            try:
                r_dec = Decimal(str(rating_raw).strip())
                r_int = int(r_dec)
                if r_dec != Decimal(r_int) or r_int < 1 or r_int > 5:
                    raise ValueError("rating out of range")
                rating_val = r_int
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="rating",
                        raw_value=str(rating_raw),
                        error_msg="评分(rating)必须为 1~5 的整数",
                    )
                )
                continue

        likes_raw = _cell(row, "likes_cnt")
        likes_val = 0
        if likes_raw is not None and str(likes_raw).strip() != "":
            try:
                l_dec = Decimal(str(likes_raw).strip())
                l_int = int(l_dec)
                if l_dec != Decimal(l_int) or l_int < 0:
                    raise ValueError("neg likes")
                likes_val = l_int
            except (InvalidOperation, ValueError):
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="likes_cnt",
                        raw_value=str(likes_raw),
                        error_msg="点赞数(likes_cnt)必须为非负整数",
                    )
                )
                continue

        face_masked = _parse_bool_flag(_cell(row, "is_face_privacy_masked"), default=True)
        raw_urls = str(_cell(row, "buyer_show_urls") or "").strip()
        show_list: list[BuyerShowUploadInput | str] = []
        if raw_urls:
            for seg in raw_urls.replace("；", ";").replace("，", ",").replace(",", ";").split(";"):
                u = seg.strip()
                if u:
                    show_list.append(
                        BuyerShowUploadInput(
                            img_url=u[:512],
                            is_face_privacy_masked=face_masked,
                        )
                    )

        nick_raw = str(_cell(row, "buyer_nick") or "匿名买家").strip()
        item_id_raw = str(_cell(row, "platform_item_id") or "").strip() or None
        parsed_reviews.append(
            RawReviewInput(
                channel_code=cast(ReviewChannelCode, ch),
                buyer_nick=nick_raw[:64],
                content=content_raw[:2000],
                rating=rating_val,
                reviewed_at=_parse_opt_dt(_cell(row, "reviewed_at")),
                platform_item_id=item_id_raw,
                likes_cnt=likes_val,
                buyer_show_urls=show_list,
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"评价导入存在 {len(errors)} 处校验错误，请修正后重新上传",
            data={"errors": [e.model_dump() for e in errors]},
        )

    if not parsed_reviews or not detected_spus:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效评价数据行")

    if len(detected_spus) > 1:
        raise BizError(
            ErrorCode.REVIEW_CHANNEL_MAPPING_MISMATCH,
            f"单次评价聚类导入仅支持同一款号(SPU)，当前文件包含多个货号: {', '.join(sorted(detected_spus))}",
        )

    target_spu = next(iter(detected_spus))
    channels_used: list[ReviewChannelCode] = sorted({r.channel_code for r in parsed_reviews})
    return await run_review_cluster_and_benchmark(
        session,
        user_ctx,
        ReviewClusterRequest(
            mode="SELF_CLUSTER",
            spu_code=target_spu,
            period_code=period_code,
            channel_codes=channels_used,
            reviews_payload=parsed_reviews,
            publish_now=publish_now,
        ),
        client_ip=client_ip,
        now=now,
        llm_callable=llm_callable,
    )


# =====================================================================
# API-029: Weekly/Monthly Channel Work Progress & CHK-013 (REQ-043)
# =====================================================================


async def _load_chk013_min_reason_len(session: AsyncSession) -> int:
    chk013 = await RuleLoader.get_rule(session, "CHK-013")
    return parse_chk013_params(chk013.threshold_params if chk013 else None).min_reason_len


def _build_progress_record_item(row: OpsReportAndKnowledge) -> WorkProgressRecordItem:
    m = row.structured_metrics_json if isinstance(row.structured_metrics_json, dict) else {}
    ch_raw = str(m.get("channel_code") or "TMALL")
    ch: ProgressChannelCode = (
        cast(ProgressChannelCode, ch_raw)
        if ch_raw in _VALID_PROGRESS_CHANNELS
        else "TMALL"
    )
    pt: ProgressPeriodType = "MONTHLY" if row.period_type == "MONTHLY" else "WEEKLY"
    st_raw = row.status
    st: ProgressRecordStatus = (
        cast(ProgressRecordStatus, st_raw)
        if st_raw in ("DRAFT", "SUBMITTED", "ABNORMAL_UNEXPLAINED", "PUBLISHED")
        else "DRAFT"
    )
    tasks_list = [
        WorkProgressTaskOutput.model_validate(t)
        for t in (m.get("tasks") or [])
        if isinstance(t, dict)
    ]
    return WorkProgressRecordItem(
        record_id=row.id,
        record_code=row.record_code,
        period_type=pt,
        period_code=row.period_code,
        channel_code=ch,
        title=row.title,
        owner_user_id=row.owner_user_id,
        owner_name=str(m.get("owner_name") or f"User#{row.owner_user_id}"),
        status=st,
        version=row.version,
        total_tasks_cnt=int(m.get("total_tasks_cnt", len(tasks_list))),
        completed_tasks_cnt=int(m.get("completed_tasks_cnt", 0)),
        unfinished_tasks_cnt=int(m.get("unfinished_tasks_cnt", 0)),
        completion_rate=str(m.get("completion_rate_pct", "0.00")),
        unexplained_unfinished_cnt=int(m.get("unexplained_unfinished_cnt", 0)),
        chk013_ticket_no=str(m["chk013_ticket_no"]) if m.get("chk013_ticket_no") else None,
        tasks=tasks_list,
        content_markdown=row.content_markdown,
        updated_at=to_shanghai_iso(row.updated_at),
    )


def _generate_progress_markdown(
    *,
    title: str,
    period_code: str,
    channel_code: str,
    owner_name: str,
    completion_rate: Decimal,
    tasks: list[WorkProgressTaskOutput],
) -> str:
    lines = [
        f"### {title}",
        f"- 周期：`{period_code}` ｜ 渠道：`{channel_code}` ｜ 汇报人：{owner_name} ｜ 完成率：`{completion_rate}%`",
        "",
    ]
    for t in tasks:
        if t.completion_status == "COMPLETED":
            lines.append(f"- [已完成] **{t.task_title}**：{t.result_summary or '已按期交付'}")
        else:
            flag = "说明合规" if t.is_reason_valid else "⚠原因说明不足"
            lines.append(
                f"- [{t.completion_status} / {flag}] **{t.task_title}**："
                f"{t.unfinished_reason or '（未填写原因）'}"
            )
    return "\n".join(lines)


async def run_team_progress_and_knowledge(
    session: AsyncSession,
    user_ctx: UserContext | None,
    req: TeamProgressAndKnowledgeRequest,
    *,
    client_ip: str = "",
    now: datetime | None = None,
) -> TeamProgressAndKnowledgeResponse:
    """API-029: WORK_PROGRESS (`CHK-013`) & KNOWLEDGE_BASE (`REQ-044` / `CHK-014`)."""
    if req.domain == "KNOWLEDGE_BASE":
        return await execute_knowledge_base_action(
            session,
            user_ctx,
            req,
            client_ip=client_ip,
            now=now,
        )

    current = _to_shanghai(now)
    actor_id = user_ctx.user_id if user_ctx is not None else 0
    owner_name = user_ctx.real_name if user_ctx is not None else "JOB-011(SYSTEM)"
    owner_dept = user_ctx.dept_code if user_ctx is not None else "OPS"
    min_reason_len = await _load_chk013_min_reason_len(session)

    # ------------------------------------------------------------------
    # Branch A: PATROL_CHECK (Manual trigger OR Friday 20:00 JOB-011 sweep -> CHK-013)
    # ------------------------------------------------------------------
    if req.action == "PATROL_CHECK":
        stmt = select(OpsReportAndKnowledge).where(
            OpsReportAndKnowledge.is_deleted.is_(False),
            OpsReportAndKnowledge.record_category == "WORK_PROGRESS",
        )
        if req.period_code and req.period_code.strip():
            stmt = stmt.where(OpsReportAndKnowledge.period_code == req.period_code.strip())

        rows = list(
            (await session.execute(stmt.order_by(OpsReportAndKnowledge.updated_at.desc()))).scalars().all()
        )
        if req.channel_code and req.channel_code != "ALL_CHANNELS":
            rows = [
                r
                for r in rows
                if isinstance(r.structured_metrics_json, dict)
                and r.structured_metrics_json.get("channel_code") == req.channel_code
            ]

        patrolled_items: list[WorkProgressRecordItem] = []
        generated_tickets: list[str] = []
        total_unexplained = 0

        for row in rows:
            m = dict(row.structured_metrics_json or {})
            raw_tasks_obj = m.get("tasks")
            raw_tasks: list[dict[str, object]] = (
                [t for t in raw_tasks_obj if isinstance(t, dict)]
                if isinstance(raw_tasks_obj, list)
                else []
            )
            eval_res = evaluate_work_progress_tasks(raw_tasks, min_reason_len=min_reason_len)

            task_outputs = [
                WorkProgressTaskOutput(
                    task_id=t.task_id,
                    task_title=t.task_title,
                    completion_status=t.completion_status,
                    result_summary=t.result_summary,
                    delivery_link=t.delivery_link,
                    unfinished_reason=t.unfinished_reason,
                    unfinished_reason_char_cnt=t.unfinished_reason_char_cnt,
                    is_reason_valid=t.is_reason_valid,
                    expected_finish_date=t.expected_finish_date,
                    upstream_ticket_no=t.upstream_ticket_no,
                    next_action_plan=t.next_action_plan,
                )
                for t in eval_res.tasks
            ]
            m["tasks"] = [t.model_dump() for t in task_outputs]
            m["total_tasks_cnt"] = eval_res.total_tasks_cnt
            m["completed_tasks_cnt"] = eval_res.completed_tasks_cnt
            m["unfinished_tasks_cnt"] = eval_res.unfinished_tasks_cnt
            m["unexplained_unfinished_cnt"] = eval_res.unexplained_unfinished_cnt
            m["completion_rate_pct"] = str(eval_res.completion_rate)
            m["min_reason_len"] = min_reason_len

            if eval_res.unexplained_unfinished_cnt > 0:
                total_unexplained += eval_res.unexplained_unfinished_cnt
                bad_titles = [
                    f"{t.task_title}({t.unfinished_reason_char_cnt}/{min_reason_len}字)"
                    for t in eval_res.tasks
                    if not t.is_reason_valid
                ]
                alert = await AlertEngine.trigger_alert(
                    session,
                    rule_code="CHK-013",
                    target_entity_type="WORK_PROGRESS",
                    target_entity_key=row.record_code,
                    error_summary=(
                        f"[{row.period_code}] {row.title} 存在 {eval_res.unexplained_unfinished_cnt} 项"
                        f"未完成计划缺少≥{min_reason_len}字客观原因说明：{'; '.join(bad_titles[:3])}"
                    )[:512],
                    assignee_user_id=row.owner_user_id,
                    ai_evidence_snapshot={
                        "record_id": row.id,
                        "record_code": row.record_code,
                        "period_type": row.period_type,
                        "period_code": row.period_code,
                        "channel_code": m.get("channel_code", "TMALL"),
                        "owner_name": m.get("owner_name", ""),
                        "min_reason_len": min_reason_len,
                        "unexplained_unfinished_cnt": eval_res.unexplained_unfinished_cnt,
                        "unexplained_tasks": bad_titles,
                    },
                    actor_user_id=actor_id,
                    now=current,
                )
                m["chk013_ticket_no"] = alert.ticket_no
                generated_tickets.append(alert.ticket_no)
                row.status = "ABNORMAL_UNEXPLAINED"
            elif row.status == "ABNORMAL_UNEXPLAINED":
                row.status = "SUBMITTED"
                m["chk013_ticket_no"] = None

            row.structured_metrics_json = m
            row.updated_by = actor_id
            await session.flush()
            patrolled_items.append(_build_progress_record_item(row))

        audit_row = await write_audit_log(
            session,
            module_code="M04_WORK_PROGRESS",
            action_code="WORK_PROGRESS_CHK013_PATROL",
            entity_type="ops_report_and_knowledge",
            entity_id=f"WP-PATROL-{current.strftime('%Y%m%d%H%M%S')}"[:64],
            before_snapshot={},
            after_snapshot={
                "period_code": req.period_code or "ALL",
                "checked_reports_cnt": len(patrolled_items),
                "unexplained_unfinished_cnt": total_unexplained,
                "generated_tickets": generated_tickets,
            },
            user_ctx=user_ctx,
            operator_id=actor_id,
            operator_name_role="JOB-011(SYSTEM)" if user_ctx is None else None,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()

        eff_period = (
            req.period_code.strip()
            if (req.period_code and req.period_code.strip())
            else _default_iso_week(current)
        )
        return TeamProgressAndKnowledgeResponse(
            action="PATROL_CHECK",
            period_type=req.period_type,
            period_code=eff_period,
            channel_code=req.channel_code,
            title=f"{eff_period} 渠道周/月工作进度截止巡检",
            owner_user_id=actor_id,
            owner_name=owner_name,
            status="ABNORMAL_UNEXPLAINED" if generated_tickets else "SUBMITTED",
            min_reason_len=min_reason_len,
            unexplained_unfinished_cnt=total_unexplained,
            generated_tickets=generated_tickets,
            patrolled_records=patrolled_items,
            audit_log_id=audit_row.id,
            operated_at=to_shanghai_iso(current),
        )

    # ------------------------------------------------------------------
    # Branch B: SAVE_DRAFT / SUBMIT / PUBLISH
    # ------------------------------------------------------------------
    if not req.tasks:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "工作进度汇报至少须包含 1 条计划事项(tasks)")

    eff_period = (
        req.period_code.strip()
        if (req.period_code and req.period_code.strip())
        else (
            _default_month_code(current)
            if req.period_type == "MONTHLY"
            else _default_iso_week(current)
        )
    )
    eff_title = (
        req.title.strip()
        if (req.title and req.title.strip())
        else f"{eff_period} {req.channel_code} {'月度' if req.period_type == 'MONTHLY' else '周度'}工作进度汇报"
    )

    eval_res = evaluate_work_progress_tasks(
        [t.model_dump() for t in req.tasks],
        min_reason_len=min_reason_len,
    )
    if (
        req.action in ("SUBMIT", "PUBLISH")
        and req.strict_validate_reason
        and eval_res.unexplained_unfinished_cnt > 0
    ):
        raise BizError(
            ErrorCode.PROGRESS_INCOMPLETE_REASON_TOO_SHORT,
            f"计划状态为未完成但原因说明少于{min_reason_len}个字",
            data={
                "min_reason_len": min_reason_len,
                "unexplained_unfinished_cnt": eval_res.unexplained_unfinished_cnt,
            },
        )

    task_outputs = [
        WorkProgressTaskOutput(
            task_id=t.task_id,
            task_title=t.task_title,
            completion_status=t.completion_status,
            result_summary=t.result_summary,
            delivery_link=t.delivery_link,
            unfinished_reason=t.unfinished_reason,
            unfinished_reason_char_cnt=t.unfinished_reason_char_cnt,
            is_reason_valid=t.is_reason_valid,
            expected_finish_date=t.expected_finish_date,
            upstream_ticket_no=t.upstream_ticket_no,
            next_action_plan=t.next_action_plan,
        )
        for t in eval_res.tasks
    ]

    content_md = (
        req.content_markdown.strip()
        if (req.content_markdown and req.content_markdown.strip())
        else _generate_progress_markdown(
            title=eff_title,
            period_code=eff_period,
            channel_code=req.channel_code,
            owner_name=owner_name,
            completion_rate=eval_res.completion_rate,
            tasks=task_outputs,
        )
    )

    if req.action == "SAVE_DRAFT":
        target_status: ProgressRecordStatus = "DRAFT"
    elif eval_res.unexplained_unfinished_cnt > 0:
        target_status = "ABNORMAL_UNEXPLAINED"
    elif req.action == "PUBLISH":
        target_status = "PUBLISHED"
    else:
        target_status = "SUBMITTED"

    metrics_json: dict[str, Any] = {
        "channel_code": req.channel_code,
        "owner_name": owner_name,
        "owner_dept": owner_dept,
        "total_tasks_cnt": eval_res.total_tasks_cnt,
        "completed_tasks_cnt": eval_res.completed_tasks_cnt,
        "unfinished_tasks_cnt": eval_res.unfinished_tasks_cnt,
        "unexplained_unfinished_cnt": eval_res.unexplained_unfinished_cnt,
        "completion_rate_pct": str(eval_res.completion_rate),
        "min_reason_len": min_reason_len,
        "tasks": [t.model_dump() for t in task_outputs],
        "chk013_ticket_no": None,
    }

    existing_row: OpsReportAndKnowledge | None = None
    if req.record_id is not None:
        existing_row = (
            await session.execute(
                select(OpsReportAndKnowledge).where(
                    OpsReportAndKnowledge.id == req.record_id,
                    OpsReportAndKnowledge.record_category == "WORK_PROGRESS",
                    OpsReportAndKnowledge.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if existing_row is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "工作进度汇报记录不存在", http_status=404)

    if existing_row is None:
        rec_code = f"WP-{eff_period}-{req.channel_code[:4]}-{uuid.uuid4().hex[:6].upper()}"[:40]
        row = OpsReportAndKnowledge(
            record_code=rec_code,
            record_category="WORK_PROGRESS",
            period_type=req.period_type,
            period_code=eff_period,
            title=eff_title,
            structured_metrics_json=metrics_json,
            content_markdown=content_md,
            tags_json=[req.period_type, req.channel_code],
            owner_user_id=actor_id,
            status=target_status,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row)
        await session.flush()
        before_snap = {}
    else:
        expected_ver = req.version if req.version is not None else existing_row.version
        assert_version_match(
            existing_row,
            expected_ver,
            entity_type="ops_report_and_knowledge",
            entity_id=existing_row.record_code,
        )
        before_snap = serialize_audit_snapshot(existing_row)
        updated = await update_with_version(
            session,
            OpsReportAndKnowledge,
            entity_id=existing_row.id,
            expected_version=expected_ver,
            values={
                "period_type": req.period_type,
                "period_code": eff_period,
                "title": eff_title,
                "structured_metrics_json": metrics_json,
                "content_markdown": content_md,
                "tags_json": [req.period_type, req.channel_code],
                "status": target_status,
            },
            updated_by=actor_id,
        )
        assert updated is not None
        row = updated

    generated_tickets = []
    if req.action in ("SUBMIT", "PUBLISH") and eval_res.unexplained_unfinished_cnt > 0:
        bad_titles = [
            f"{t.task_title}({t.unfinished_reason_char_cnt}/{min_reason_len}字)"
            for t in eval_res.tasks
            if not t.is_reason_valid
        ]
        alert = await AlertEngine.trigger_alert(
            session,
            rule_code="CHK-013",
            target_entity_type="WORK_PROGRESS",
            target_entity_key=row.record_code,
            error_summary=(
                f"[{eff_period}/{req.channel_code}] {owner_name} 汇报存在 "
                f"{eval_res.unexplained_unfinished_cnt} 项未完成计划缺少≥{min_reason_len}字客观原因："
                f"{'; '.join(bad_titles[:3])}"
            )[:512],
            assignee_user_id=row.owner_user_id,
            ai_evidence_snapshot={
                "record_id": row.id,
                "record_code": row.record_code,
                "period_type": req.period_type,
                "period_code": eff_period,
                "channel_code": req.channel_code,
                "owner_name": owner_name,
                "min_reason_len": min_reason_len,
                "unexplained_unfinished_cnt": eval_res.unexplained_unfinished_cnt,
                "unexplained_tasks": bad_titles,
            },
            actor_user_id=actor_id,
            now=current,
        )
        generated_tickets.append(alert.ticket_no)
        updated_m = dict(row.structured_metrics_json or {})
        updated_m["chk013_ticket_no"] = alert.ticket_no
        row.structured_metrics_json = updated_m
        await session.flush()

    audit_row = await write_audit_log(
        session,
        module_code="M04_WORK_PROGRESS",
        action_code=f"WORK_PROGRESS_{req.action}",
        entity_type="ops_report_and_knowledge",
        entity_id=row.record_code[:64],
        before_snapshot=before_snap,
        after_snapshot={
            "record_id": row.id,
            "record_code": row.record_code,
            "period_code": eff_period,
            "channel_code": req.channel_code,
            "status": row.status,
            "completion_rate": str(eval_res.completion_rate),
            "unexplained_unfinished_cnt": eval_res.unexplained_unfinished_cnt,
            "generated_tickets": generated_tickets,
        },
        user_ctx=user_ctx,
        operator_id=actor_id,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    return TeamProgressAndKnowledgeResponse(
        action=req.action,
        record_id=row.id,
        record_code=row.record_code,
        period_type=req.period_type,
        period_code=eff_period,
        channel_code=req.channel_code,
        title=row.title,
        owner_user_id=row.owner_user_id,
        owner_name=owner_name,
        status=cast(ProgressRecordStatus, row.status),
        version=row.version,
        min_reason_len=min_reason_len,
        total_tasks_cnt=eval_res.total_tasks_cnt,
        completed_tasks_cnt=eval_res.completed_tasks_cnt,
        unfinished_tasks_cnt=eval_res.unfinished_tasks_cnt,
        completion_rate=str(eval_res.completion_rate),
        unexplained_unfinished_cnt=eval_res.unexplained_unfinished_cnt,
        tasks=task_outputs,
        content_markdown=row.content_markdown,
        generated_tickets=generated_tickets,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def list_work_progress_reports(
    session: AsyncSession,
    *,
    period_type: str | None = None,
    period_code: str | None = None,
    channel_code: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> WorkProgressListResponse:
    """Paginated weekly/monthly work progress reports with live KPI summary (`GET /api/v1/ops/team-progress`)."""
    min_reason_len = await _load_chk013_min_reason_len(session)
    stmt = select(OpsReportAndKnowledge).where(
        OpsReportAndKnowledge.is_deleted.is_(False),
        OpsReportAndKnowledge.record_category == "WORK_PROGRESS",
    )
    if period_type in ("WEEKLY", "MONTHLY"):
        stmt = stmt.where(OpsReportAndKnowledge.period_type == period_type)
    if period_code and period_code.strip():
        stmt = stmt.where(OpsReportAndKnowledge.period_code == period_code.strip())
    if status in ("DRAFT", "SUBMITTED", "ABNORMAL_UNEXPLAINED", "PUBLISHED"):
        stmt = stmt.where(OpsReportAndKnowledge.status == status)
    if keyword and keyword.strip():
        kw = f"%{keyword.strip()}%"
        stmt = stmt.where(
            or_(
                OpsReportAndKnowledge.title.ilike(kw),
                OpsReportAndKnowledge.record_code.ilike(kw),
                OpsReportAndKnowledge.period_code.ilike(kw),
            )
        )

    rows = list(
        (
            await session.execute(
                stmt.order_by(OpsReportAndKnowledge.updated_at.desc(), OpsReportAndKnowledge.id.desc())
            )
        )
        .scalars()
        .all()
    )
    items = [_build_progress_record_item(r) for r in rows]
    if channel_code and channel_code in _VALID_PROGRESS_CHANNELS and channel_code != "ALL_CHANNELS":
        items = [it for it in items if it.channel_code == channel_code]

    total = len(items)
    submitted_cnt = sum(1 for it in items if it.status in ("SUBMITTED", "PUBLISHED"))
    abnormal_cnt = sum(1 for it in items if it.status == "ABNORMAL_UNEXPLAINED")
    draft_cnt = sum(1 for it in items if it.status == "DRAFT")
    if total > 0:
        avg_rate = (
            sum((Decimal(it.completion_rate) for it in items), Decimal("0.00")) / Decimal(total)
        ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        avg_rate = Decimal("0.00")

    page_items = items[(page - 1) * page_size : page * page_size]
    return WorkProgressListResponse(
        total=total,
        page=page,
        page_size=page_size,
        min_reason_len=min_reason_len,
        summary=WorkProgressSummaryStats(
            total_reports=total,
            submitted_cnt=submitted_cnt,
            abnormal_unexplained_cnt=abnormal_cnt,
            draft_cnt=draft_cnt,
            avg_completion_rate=str(avg_rate),
        ),
        records=page_items,
    )
