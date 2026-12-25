"""Business service for DEV-032 API-006: 5-Competitor Anti-Hallucination Reports (REQ-007 / TC-006).

Guarantees:
- Whitelist dynamically loaded from `cfg_check_rule_dict(SUM-015)` (5 flagship stores:
  JNBY官方旗舰店 / AP官方旗舰店 / 致知服饰旗舰店 / 麦檬官方旗舰店 / moco官方旗舰店).
- Anti-hallucination iron rule: missing stores ALWAYS output `collection_status="NOT_COLLECTED"`
  with null metrics and `insights=[]`; every generated insight and counter-strategy binds
  non-empty verifiable `source_record_ids` & `collected_at`.
- Pure-Decimal arithmetic, 10s `asyncio.wait_for` AI timeout circuit breaker (`degraded_to_manual`),
  optimistic locking (`409 / 40901`), `.xlsx`/`.csv` import (`422 / 42202` `ExcelRowError[]`),
  same-tx `gov_audit_log`, and `RULE-036` zero cost leakage.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.config import Settings, get_settings
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import UserContext
from app.models.channel import OpsReviewCompetitorInsight
from app.rules.competitor_and_knowledge_engine import (
    BuiltCompetitorReport,
    CompetitorBrandSpec,
    RawCompetitorObs,
    build_five_competitor_report,
    normalize_competitor_brand,
    resolve_whitelist_specs,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.product import ExcelRowError
from app.schemas.reports import (
    CompetitorActionSuggestion,
    CompetitorDataSourceRef,
    CompetitorInsightItem,
    CompetitorMatrixItem,
    CompetitorPeriodType,
    CompetitorPublishStatus,
    CompetitorRecordInput,
    CompetitorReportGenerateRequest,
    CompetitorReportResponse,
)

logger = logging.getLogger(__name__)

MAX_COMPETITOR_EXCEL_BYTES = 10 * 1024 * 1024
_TWO_DP = Decimal("0.01")
_SPLIT_KW_RE = re.compile(r"[,，、;；/|]+")

CompetitorAiCallable = Callable[[BuiltCompetitorReport], Awaitable[str]]

_EXCEL_HEADERS: tuple[str, ...] = (
    "记录ID(选填)",
    "竞品店铺名(白名单5家)*",
    "上新款数",
    "主力均价(元)",
    "主力价格带",
    "TOP热销销量(件)",
    "活动机制",
    "高频差评词(顿号分隔)",
    "监测备注",
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ) if dt.tzinfo else dt.replace(tzinfo=SHANGHAI_TZ)


def _target_key_for_period(period_type: CompetitorPeriodType) -> str:
    return f"FIVE_BRANDS_{period_type}"


async def _load_whitelist_specs(session: AsyncSession) -> tuple[CompetitorBrandSpec, ...]:
    rule = await RuleLoader.get_rule(session, "SUM-015")
    return resolve_whitelist_specs(rule.threshold_params if rule else None)


async def _synthesize_competitor_advice_with_timeout(
    built: BuiltCompetitorReport,
    *,
    settings: Settings | None = None,
    ai_callable: CompetitorAiCallable | None = None,
) -> tuple[str, bool]:
    """Wrap AI advice generation in strict 10s circuit breaker degrading cleanly to deterministic draft."""
    cfg = settings or get_settings()
    if ai_callable is None:
        return built.action_advice_markdown, False
    try:
        text = await asyncio.wait_for(
            ai_callable(built),
            timeout=cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        cleaned = (text or "").strip()
        return (cleaned or built.action_advice_markdown), False
    except TimeoutError:
        logger.warning(
            "API-006 competitor AI synthesis exceeded %ss timeout; degrading cleanly to manual draft",
            cfg.AI_ENGINE_TIMEOUT_SEC,
        )
        return (
            f"【AI 洞察生成超时降级 · 人工复核草稿】\n{built.action_advice_markdown}",
            True,
        )
    except Exception as exc:
        logger.warning("API-006 competitor AI synthesis failed (%s); degrading to manual draft", exc)
        return (
            f"【AI 洞察节点降级 · 人工复核草稿】\n{built.action_advice_markdown}",
            True,
        )


def _insight_row_to_response(
    row: OpsReviewCompetitorInsight,
    *,
    period_type: CompetitorPeriodType,
    history_periods: list[str],
    audit_log_id: int | None = None,
) -> CompetitorReportResponse:
    payload = dict(row.benchmark_diff_json or {})
    meta = dict(row.selling_points_and_looks_json or {})
    matrix = [
        CompetitorMatrixItem.model_validate(item)
        for item in (payload.get("competitor_matrix") or [])
        if isinstance(item, dict)
    ]
    suggestions = [
        CompetitorActionSuggestion.model_validate(item)
        for item in (payload.get("ai_response_suggestions") or [])
        if isinstance(item, dict)
    ]
    refs = [
        CompetitorDataSourceRef.model_validate(item)
        for item in (payload.get("data_source_refs") or [])
        if isinstance(item, dict)
    ]
    pub_status: CompetitorPublishStatus = (
        "PUBLISHED" if row.publish_status == "PUBLISHED" else "DRAFT"
    )
    return CompetitorReportResponse(
        report_id=row.id,
        period_type=cast(CompetitorPeriodType, meta.get("period_type") or period_type),
        period_code=row.period_code,
        publish_status=pub_status,
        version=row.version,
        whitelist_shops=[str(s) for s in (payload.get("whitelist_shops") or [])],
        covered_shops=[str(s) for s in (payload.get("covered_shops") or [])],
        missing_shops=[str(s) for s in (payload.get("missing_shops") or [])],
        competitor_matrix=matrix,
        ai_response_suggestions=suggestions,
        data_source_refs=refs,
        ai_action_advice=row.ai_action_advice or "",
        degraded_to_manual=bool(meta.get("degraded_to_manual", False)),
        history_periods=history_periods,
        audit_log_id=audit_log_id,
        operated_at=to_shanghai_iso(row.updated_at),
    )


async def get_competitor_report_summary(
    session: AsyncSession,
    *,
    period_type: CompetitorPeriodType = "WEEKLY",
    period_code: str | None = None,
    now: datetime | None = None,
) -> CompetitorReportResponse:
    """Read latest or specified period 5-competitor report (empty state shows 5 NOT_COLLECTED shops)."""
    current = _to_shanghai(now)
    target_key = _target_key_for_period(period_type)

    all_rows = list(
        (
            await session.execute(
                select(OpsReviewCompetitorInsight)
                .where(
                    OpsReviewCompetitorInsight.is_deleted.is_(False),
                    OpsReviewCompetitorInsight.insight_type == "COMPETITOR_PERIOD_REPORT",
                    OpsReviewCompetitorInsight.target_key == target_key,
                )
                .order_by(
                    OpsReviewCompetitorInsight.period_code.desc(),
                    OpsReviewCompetitorInsight.updated_at.desc(),
                )
            )
        )
        .scalars()
        .all()
    )
    history = [r.period_code for r in all_rows[:24]]

    chosen: OpsReviewCompetitorInsight | None = None
    if period_code and period_code.strip():
        norm_p = period_code.strip()
        chosen = next((r for r in all_rows if r.period_code == norm_p), None)
    elif all_rows:
        chosen = all_rows[0]

    if chosen is not None:
        return _insight_row_to_response(
            chosen,
            period_type=period_type,
            history_periods=history,
        )

    # Zero-hallucination empty state: all 5 whitelisted shops explicitly NOT_COLLECTED
    whitelist_specs = await _load_whitelist_specs(session)
    empty_built = build_five_competitor_report([], whitelist_specs)
    default_period = (
        period_code.strip()
        if period_code and period_code.strip()
        else (
            f"{current.isocalendar().year}-W{current.isocalendar().week:02d}"
            if period_type == "WEEKLY"
            else current.strftime("%Y-%m")
        )
    )
    return CompetitorReportResponse(
        report_id=None,
        period_type=period_type,
        period_code=default_period,
        publish_status="DRAFT",
        version=1,
        whitelist_shops=list(empty_built.whitelist_shops),
        covered_shops=[],
        missing_shops=list(empty_built.missing_shops),
        competitor_matrix=[
            CompetitorMatrixItem(
                brand_code=m.brand_code,
                shop_name=m.shop_name,
                collection_status=m.collection_status,
                status_label=m.status_label,
            )
            for m in empty_built.matrix
        ],
        ai_response_suggestions=[],
        data_source_refs=[],
        ai_action_advice=empty_built.action_advice_markdown,
        degraded_to_manual=False,
        history_periods=history,
        operated_at=to_shanghai_iso(current),
    )


async def generate_competitor_report(
    session: AsyncSession,
    user_ctx: UserContext,
    req: CompetitorReportGenerateRequest,
    *,
    client_ip: str = "",
    ai_callable: CompetitorAiCallable | None = None,
    now: datetime | None = None,
) -> CompetitorReportResponse:
    """API-006: Validate 5-shop whitelist, aggregate strictly from raw records & persist report."""
    current = _to_shanghai(now)
    current_iso = to_shanghai_iso(current)
    period_code = req.period_code.strip()
    target_key = _target_key_for_period(req.period_type)

    whitelist_specs = await _load_whitelist_specs(session)
    whitelist_names = [s.shop_name for s in whitelist_specs]

    observations: list[RawCompetitorObs] = []
    data_refs: list[CompetitorDataSourceRef] = []
    invalid_shops: list[str] = []

    for idx, rec in enumerate(req.competitor_records, start=1):
        matched = normalize_competitor_brand(rec.shop_name, whitelist_override=whitelist_names)
        if matched is None:
            invalid_shops.append(rec.shop_name)
            continue
        brand_code, canonical_shop = matched
        rec_id = (rec.record_id or "").strip() or f"COMP-{period_code}-{brand_code}-{idx:03d}"
        ts_iso = to_shanghai_iso(_to_shanghai(rec.collected_at)) if rec.collected_at else current_iso
        avg_p = rec.avg_price.quantize(_TWO_DP, rounding=ROUND_HALF_UP) if rec.avg_price is not None else None
        neg_kws = tuple(k.strip() for k in rec.negative_keywords if k and k.strip())

        observations.append(
            RawCompetitorObs(
                record_id=rec_id,
                brand_code=brand_code,
                shop_name=canonical_shop,
                new_spu_cnt=rec.new_spu_cnt,
                avg_price=avg_p,
                price_band=rec.price_band.strip(),
                top_hot_sales_qty=rec.top_hot_sales_qty,
                promo_mechanism=rec.promo_mechanism.strip(),
                negative_keywords=neg_kws,
                observation_note=rec.observation_note.strip(),
                collected_at=ts_iso,
            )
        )
        summary_bits: list[str] = []
        if rec.new_spu_cnt is not None:
            summary_bits.append(f"上新{rec.new_spu_cnt}款")
        if avg_p is not None:
            summary_bits.append(f"均价¥{avg_p}")
        if rec.promo_mechanism.strip():
            summary_bits.append(rec.promo_mechanism.strip())
        data_refs.append(
            CompetitorDataSourceRef(
                record_id=rec_id,
                brand_code=brand_code,
                shop_name=canonical_shop,
                collected_at=ts_iso,
                summary="；".join(summary_bits) or "基础监测记录",
            )
        )

    if invalid_shops:
        raise BizError(
            ErrorCode.INVALID_PARAM_OR_ENUM,
            f"存在非五大白名单竞品店铺: {', '.join(invalid_shops)}（仅允许 {', '.join(whitelist_names)}）",
            data={"invalid_shops": invalid_shops, "whitelist_shops": whitelist_names},
        )

    built = build_five_competitor_report(observations, whitelist_specs)
    advice_text, degraded = await _synthesize_competitor_advice_with_timeout(
        built,
        ai_callable=ai_callable,
    )

    matrix_dtos = [
        CompetitorMatrixItem(
            brand_code=m.brand_code,
            shop_name=m.shop_name,
            collection_status=m.collection_status,
            status_label=m.status_label,
            new_spu_cnt=m.new_spu_cnt,
            avg_price=f"{m.avg_price:.2f}" if m.avg_price is not None else None,
            price_band=m.price_band,
            top_hot_sales_qty=m.top_hot_sales_qty,
            promo_mechanism=m.promo_mechanism,
            negative_keywords=list(m.negative_keywords),
            insights=[
                CompetitorInsightItem(
                    title=ins.title,
                    detail=ins.detail,
                    source_record_ids=list(ins.source_record_ids),
                    collected_at=ins.collected_at,
                )
                for ins in m.insights
            ],
            source_record_ids=list(m.source_record_ids),
            collected_at=m.collected_at,
        )
        for m in built.matrix
    ]
    suggestion_dtos = [
        CompetitorActionSuggestion(
            suggestion_id=s.suggestion_id,
            title=s.title,
            action_detail=s.action_detail,
            priority=s.priority,
            target_shop_names=list(s.target_shop_names),
            source_record_ids=list(s.source_record_ids),
        )
        for s in built.suggestions
    ]

    bench_payload = {
        "whitelist_shops": list(built.whitelist_shops),
        "covered_shops": list(built.covered_shops),
        "missing_shops": list(built.missing_shops),
        "competitor_matrix": [m.model_dump() for m in matrix_dtos],
        "ai_response_suggestions": [s.model_dump() for s in suggestion_dtos],
        "data_source_refs": [r.model_dump() for r in data_refs],
    }
    meta_payload = {
        "period_type": req.period_type,
        "degraded_to_manual": degraded,
        "covered_cnt": len(built.covered_shops),
        "missing_cnt": len(built.missing_shops),
        "raw_record_cnt": len(data_refs),
        "generated_at": current_iso,
    }
    next_pub: CompetitorPublishStatus = "PUBLISHED" if req.publish else "DRAFT"

    existing = (
        await session.execute(
            select(OpsReviewCompetitorInsight).where(
                OpsReviewCompetitorInsight.insight_type == "COMPETITOR_PERIOD_REPORT",
                OpsReviewCompetitorInsight.period_code == period_code,
                OpsReviewCompetitorInsight.target_key == target_key,
                OpsReviewCompetitorInsight.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing is None:
        if req.version is not None and req.version != 1:
            raise BizError(
                ErrorCode.OPTIMISTIC_LOCK_CONFLICT,
                f"竞品周/月报 {period_code} 尚未创建，version 必须为 1 或省略",
            )
        before_snap: dict[str, Any] = {}
        saved = OpsReviewCompetitorInsight(
            insight_type="COMPETITOR_PERIOD_REPORT",
            period_code=period_code,
            target_key=target_key,
            channels_covered_json=list(built.covered_shops),
            selling_points_and_looks_json=meta_payload,
            benchmark_diff_json=bench_payload,
            ai_action_advice=advice_text,
            publish_status=next_pub,
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(saved)
        await session.flush()
    else:
        ver_to_check = req.version if req.version is not None else existing.version
        assert_version_match(
            existing,
            ver_to_check,
            entity_type="ops_review_competitor_insight",
            entity_id=f"{target_key}:{period_code}",
        )
        before_snap = serialize_audit_snapshot(existing)
        updated = await update_with_version(
            session,
            OpsReviewCompetitorInsight,
            entity_id=existing.id,
            expected_version=ver_to_check,
            values={
                "channels_covered_json": list(built.covered_shops),
                "selling_points_and_looks_json": meta_payload,
                "benchmark_diff_json": bench_payload,
                "ai_action_advice": advice_text,
                "publish_status": next_pub,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        saved = updated

    audit_row = await write_audit_log(
        session,
        module_code="M01_COMPETITOR_REPORT",
        action_code="COMPETITOR_REPORT_PUBLISHED" if req.publish else "COMPETITOR_REPORT_GENERATED",
        entity_type="ops_review_competitor_insight",
        entity_id=f"{target_key}:{period_code}"[:64],
        before_snapshot=before_snap,
        after_snapshot={
            "report_id": saved.id,
            "period_type": req.period_type,
            "period_code": period_code,
            "covered_shops": list(built.covered_shops),
            "missing_shops": list(built.missing_shops),
            "raw_record_cnt": len(data_refs),
            "publish_status": next_pub,
            "degraded_to_manual": degraded,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    hist_rows = list(
        (
            await session.execute(
                select(OpsReviewCompetitorInsight.period_code)
                .where(
                    OpsReviewCompetitorInsight.is_deleted.is_(False),
                    OpsReviewCompetitorInsight.insight_type == "COMPETITOR_PERIOD_REPORT",
                    OpsReviewCompetitorInsight.target_key == target_key,
                )
                .order_by(OpsReviewCompetitorInsight.period_code.desc())
                .limit(24)
            )
        )
        .scalars()
        .all()
    )
    return _insight_row_to_response(
        saved,
        period_type=req.period_type,
        history_periods=hist_rows,
        audit_log_id=audit_row.id,
    )


def build_competitor_template_xlsx() -> bytes:
    """Generate standard zero-cost `.xlsx` template for 5-competitor monitoring import."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "五大竞品监测模板"
    ws.append(list(_EXCEL_HEADERS))
    # Provide 4 collected example rows (intentionally omitting moco to illustrate anti-hallucination!)
    ws.append(
        [
            "COMP-EX-001",
            "JNBY官方旗舰店",
            18,
            "899.00",
            "699-1299元",
            1420,
            "跨店满300减50+会员赠定制衣架",
            "偏大、容易皱",
            "设计师款风衣主推",
        ]
    )
    ws.append(
        [
            "COMP-EX-002",
            "AP官方旗舰店",
            12,
            "1180.00",
            "899-1699元",
            860,
            "新品9折+运费险",
            "袖长偏长",
            "早春针织开衫热卖",
        ]
    )
    ws.append(
        [
            "COMP-EX-003",
            "致知服饰旗舰店",
            9,
            "760.00",
            "599-1099元",
            980,
            "直播间满赠真丝发圈",
            "发货偏慢",
            "极简醋酸衬衫反响佳",
        ]
    )
    ws.append(
        [
            "COMP-EX-004",
            "麦檬官方旗舰店",
            15,
            "680.00",
            "499-899元",
            1150,
            "2件88折",
            "色差略偏暗",
            "职场西装套装上新集中",
        ]
    )
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _parse_sheet_rows(file_bytes: bytes, filename: str) -> list[list[str]]:
    lower = (filename or "").lower()
    if lower.endswith(".csv"):
        try:
            text_data = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text_data = file_bytes.decode("gbk", errors="replace")
        reader = csv.reader(io.StringIO(text_data))
        return [[str(c or "").strip() for c in row] for row in reader]

    try:
        wb = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
        ws = wb.active
        if ws is None:
            return []
        rows: list[list[str]] = []
        for raw_row in ws.iter_rows(values_only=True):
            rows.append(["" if c is None else str(c).strip() for c in raw_row])
        wb.close()
        return rows
    except Exception as exc:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, f"无法解析上传表格文件: {exc}") from exc


async def import_competitor_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    period_type: CompetitorPeriodType,
    period_code: str,
    publish: bool = False,
    client_ip: str = "",
    ai_callable: CompetitorAiCallable | None = None,
    now: datetime | None = None,
) -> CompetitorReportResponse:
    """Parse `.xlsx`/`.csv` competitor monitoring sheet (`422/42202` `ExcelRowError[]`) & generate API-006."""
    if not file_bytes:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "上传文件为空")
    if len(file_bytes) > MAX_COMPETITOR_EXCEL_BYTES:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "上传文件不得超过 10MB")

    rows = _parse_sheet_rows(file_bytes, filename)
    if len(rows) < 2:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            "竞品监测表格缺少有效数据行（至少包含表头与 1 行监测数据）",
        )

    whitelist_specs = await _load_whitelist_specs(session)
    whitelist_names = [s.shop_name for s in whitelist_specs]

    row_errors: list[ExcelRowError] = []
    parsed_records: list[CompetitorRecordInput] = []

    for row_idx, cols in enumerate(rows[1:], start=2):
        padded = cols + [""] * max(0, 9 - len(cols))
        if not any(padded[:9]):
            continue
        rec_id, shop_raw, spu_raw, price_raw, band_raw, sales_raw, promo_raw, neg_raw, note_raw = padded[:9]

        if not shop_raw:
            row_errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="竞品店铺名(白名单5家)*",
                    raw_value="",
                    error_msg="竞品店铺名不能为空",
                )
            )
            continue
        if normalize_competitor_brand(shop_raw, whitelist_override=whitelist_names) is None:
            row_errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="竞品店铺名(白名单5家)*",
                    raw_value=shop_raw,
                    error_msg=f"不在五大白名单店铺内（允许：{'/'.join(whitelist_names)}）",
                )
            )
            continue

        new_spu: int | None = None
        if spu_raw:
            try:
                spu_dec = Decimal(spu_raw)
                if spu_dec < 0 or spu_dec != int(spu_dec):
                    raise ValueError("must be non-negative integer")
                new_spu = int(spu_dec)
            except (InvalidOperation, ValueError):
                row_errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="上新款数",
                        raw_value=spu_raw,
                        error_msg="上新款数必须为非负整数",
                    )
                )

        avg_price: Decimal | None = None
        if price_raw:
            try:
                parsed_p = Decimal(price_raw).quantize(_TWO_DP, rounding=ROUND_HALF_UP)
                if parsed_p < Decimal("0.00"):
                    raise ValueError("negative price")
                avg_price = parsed_p
            except (InvalidOperation, ValueError):
                row_errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="主力均价(元)",
                        raw_value=price_raw,
                        error_msg="主力均价必须为非负数字",
                    )
                )

        top_sales: int | None = None
        if sales_raw:
            try:
                s_dec = Decimal(sales_raw)
                if s_dec < 0 or s_dec != int(s_dec):
                    raise ValueError("must be non-negative integer")
                top_sales = int(s_dec)
            except (InvalidOperation, ValueError):
                row_errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="TOP热销销量(件)",
                        raw_value=sales_raw,
                        error_msg="TOP热销销量必须为非负整数",
                    )
                )

        if row_errors:
            continue

        neg_list = [k.strip() for k in _SPLIT_KW_RE.split(neg_raw) if k.strip()] if neg_raw else []
        parsed_records.append(
            CompetitorRecordInput(
                record_id=rec_id or None,
                shop_name=shop_raw,
                new_spu_cnt=new_spu,
                avg_price=avg_price,
                price_band=band_raw,
                top_hot_sales_qty=top_sales,
                promo_mechanism=promo_raw,
                negative_keywords=neg_list,
                observation_note=note_raw,
            )
        )

    if row_errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"竞品监测表格校验失败，共 {len(row_errors)} 处错误，请修正后重新上传",
            data={"errors": [e.model_dump() for e in row_errors]},
        )

    return await generate_competitor_report(
        session,
        user_ctx,
        CompetitorReportGenerateRequest(
            period_type=period_type,
            period_code=period_code,
            competitor_records=parsed_records,
            publish=publish,
        ),
        client_ip=client_ip,
        ai_callable=ai_callable,
        now=now,
    )
