"""Business services for DEV-022: API-005 sales summary & API-007 ad ROI funnel + GM target lock.

Enforces:
- REQ-006 / RULE-006 / TC-005: Pure-Decimal net sales, completion rate (None when target==0),
  sales gap, channel DataScope enforcement, Excel/CSV import (`ExcelRowError[]`), template export,
  10s AI circuit breaker (`degraded_to_manual`), optimistic lock `40901`, `gov_audit_log`.
- REQ-008 / RULE-008 / TC-007: Pure-Decimal 4-platform ad ROI/CTR/CVR funnel, provisional vs
  GM-locked targets persisted in `cfg_check_rule_dict(SUM-016)` + `RuleLoader.invalidate_cache()`,
  strict `ROLE_GM`-only lock (`403 / 40302` + durable audit for any non-GM), `422 / 42205` invalid
  spend/impression/click validation, Excel/CSV import, `40901`, `gov_audit_log`.
"""

from __future__ import annotations

import contextlib
import csv
import io
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, cast

from openpyxl import Workbook, load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.report_advisor import (
    LlmDraftCallable,
    generate_ad_roi_advice_draft,
    generate_sales_diagnosis_draft,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext, record_security_audit
from app.models.channel import OpsChannelMetricDaily, OpsReportAndKnowledge
from app.models.governance import CfgCheckRuleDict
from app.rules.reports_engine import (
    AD_PLATFORMS_ORDERED,
    DEFAULT_ROI_TARGETS,
    SALES_CHANNELS_ORDERED,
    AdPlatformCode,
    AdPlatformOutcome,
    AdPlatformRawInput,
    SalesChannelCode,
    SalesChannelOutcome,
    calc_ad_platform_metrics,
    calc_sales_channel_metric,
    q2,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import to_shanghai_iso
from app.schemas.product import ExcelRowError
from app.schemas.reports import (
    AdMetricRowInput,
    AdPlatformMetricItem,
    AdRoiAnalyzeOrConfirmRequest,
    AdRoiReportResponse,
    ReportDocStatus,
    ReportPeriodType,
    SalesChannelSummaryItem,
    SalesMetricRowInput,
    SalesReportResponse,
    SalesReportUploadRequest,
    SalesTrendPoint,
)

_ZERO = Decimal("0.00")
_MIN_ROI_TARGET = Decimal("0.10")
_MAX_ROI_TARGET = Decimal("200.00")

_SALES_HEADER_ALIASES: dict[str, str] = {
    "stat_date": "stat_date",
    "日期": "stat_date",
    "统计日期": "stat_date",
    "channel_code": "channel_code",
    "渠道": "channel_code",
    "渠道编码": "channel_code",
    "target_sales_amt": "target_sales_amt",
    "目标销售额": "target_sales_amt",
    "目标": "target_sales_amt",
    "gross_gmv_amt": "gross_gmv_amt",
    "支付gmv": "gross_gmv_amt",
    "gmv": "gross_gmv_amt",
    "成交额": "gross_gmv_amt",
    "refund_amt": "refund_amt",
    "退款金额": "refund_amt",
    "退款": "refund_amt",
}

_SALES_CHANNEL_ALIASES: dict[str, SalesChannelCode] = {
    "DOUYIN": "DOUYIN",
    "抖音": "DOUYIN",
    "抖音旗舰店": "DOUYIN",
    "TMALL": "TMALL",
    "天猫": "TMALL",
    "天猫旗舰店": "TMALL",
    "WECHAT_VIDEO": "WECHAT_VIDEO",
    "视频号": "WECHAT_VIDEO",
    "视频号小店": "WECHAT_VIDEO",
    "XIAOHONGSHU": "XIAOHONGSHU",
    "小红书": "XIAOHONGSHU",
    "小红书店铺": "XIAOHONGSHU",
}

_AD_HEADER_ALIASES: dict[str, str] = {
    "stat_date": "stat_date",
    "日期": "stat_date",
    "统计日期": "stat_date",
    "platform_code": "platform_code",
    "channel": "platform_code",
    "投放渠道": "platform_code",
    "投放平台": "platform_code",
    "ad_cost_amt": "ad_cost_amt",
    "cost": "ad_cost_amt",
    "消耗": "ad_cost_amt",
    "广告消耗": "ad_cost_amt",
    "gross_gmv_amt": "gross_gmv_amt",
    "gmv": "gross_gmv_amt",
    "成交额": "gross_gmv_amt",
    "引导成交额": "gross_gmv_amt",
    "impressions_cnt": "impressions_cnt",
    "impressions": "impressions_cnt",
    "曝光量": "impressions_cnt",
    "曝光": "impressions_cnt",
    "clicks_cnt": "clicks_cnt",
    "clicks": "clicks_cnt",
    "点击量": "clicks_cnt",
    "点击": "clicks_cnt",
    "paid_orders_cnt": "paid_orders_cnt",
    "paid_orders": "paid_orders_cnt",
    "成交笔数": "paid_orders_cnt",
    "成交单数": "paid_orders_cnt",
}

_AD_PLATFORM_ALIASES: dict[str, AdPlatformCode] = {
    "QIANCHUAN_CARD": "QIANCHUAN_CARD",
    "千川": "QIANCHUAN_CARD",
    "千川商品卡": "QIANCHUAN_CARD",
    "ZHITONGCHE": "ZHITONGCHE",
    "直通车": "ZHITONGCHE",
    "YINLI_MOFANG": "YINLI_MOFANG",
    "引力魔方": "YINLI_MOFANG",
    "WECHAT_HEAT": "WECHAT_HEAT",
    "视频号": "WECHAT_HEAT",
    "视频号加热": "WECHAT_HEAT",
}


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _read_tabular_rows(file_bytes: bytes, filename: str) -> list[list[Any]]:
    lower_name = (filename or "").lower()
    if lower_name.endswith(".csv"):
        text_content = ""
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                text_content = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if not text_content:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "无法解码 CSV 文件，请保存为 UTF-8 或标准 .xlsx")
        return [list(r) for r in csv.reader(io.StringIO(text_content))]
    try:
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        ws = wb.active
        if ws is None:
            raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "Excel 工作簿不包含有效工作表")
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    except BizError:
        raise
    except Exception as exc:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"无法解析上传模板（支持标准 .xlsx / .csv）: {type(exc).__name__}",
        ) from exc


def _parse_date_cell(raw: Any) -> date | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    cleaned = str(raw).strip().replace("/", "-")
    if not cleaned:
        return None
    try:
        return date.fromisoformat(cleaned[:10])
    except ValueError:
        return None


def _allowed_sales_channels(user_ctx: UserContext) -> set[SalesChannelCode]:
    """Resolve DataScope allowed sales channels (GM/OPS Head see all 4; OPS emp respects managed_channels)."""
    roles = set(user_ctx.roles)
    if RoleCode.ROLE_GM.value in roles or (
        RoleCode.ROLE_DEPT_HEAD.value in roles and user_ctx.dept_code == "OPS"
    ):
        return set(SALES_CHANNELS_ORDERED)
    managed = [c.strip().upper() for c in user_ctx.managed_channels if c and c.strip()]
    if not managed or "ALL" in managed:
        return set(SALES_CHANNELS_ORDERED)
    managed_set = set(managed)
    return {ch for ch in SALES_CHANNELS_ORDERED if ch in managed_set}


def _sales_outcome_to_dto(out: SalesChannelOutcome) -> SalesChannelSummaryItem:
    return SalesChannelSummaryItem(
        channel_code=out.channel_code,
        channel_label=out.channel_label,
        target_amt=str(out.target_amt),
        gross_gmv_amt=str(out.gross_gmv_amt),
        refund_amt=str(out.refund_amt),
        net_sales_amt=str(out.net_sales_amt),
        completion_rate=str(out.completion_rate) if out.completion_rate is not None else None,
        gap_amount=str(out.gap_amount),
        excess_amount=str(out.excess_amount),
        status_tag=out.status_tag,
    )


def _ad_outcome_to_dto(out: AdPlatformOutcome) -> AdPlatformMetricItem:
    return AdPlatformMetricItem(
        platform_code=out.platform_code,
        platform_label=out.platform_label,
        cost=str(out.cost),
        gmv=str(out.gmv),
        impressions=out.impressions,
        clicks=out.clicks,
        paid_orders=out.paid_orders,
        actual_roi=str(out.actual_roi) if out.actual_roi is not None else None,
        target_roi=str(out.target_roi),
        roi_diff=str(out.roi_diff) if out.roi_diff is not None else None,
        is_below_target=out.is_below_target,
        is_zero_conversion=out.is_zero_conversion,
        ctr=str(out.ctr) if out.ctr is not None else None,
        cvr=str(out.cvr) if out.cvr is not None else None,
        funnel_issue_tag=out.funnel_issue_tag,
    )


def build_sales_template_xlsx() -> bytes:
    """Generate zero-cost `.xlsx` sales report template."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "SalesReportTemplate"
    ws.append(["stat_date", "channel_code", "target_sales_amt", "gross_gmv_amt", "refund_amt"])
    ws.append(["2026-12-25", "TMALL", "100000.00", "95000.00", "15000.00"])
    ws.append(["2026-12-25", "DOUYIN", "150000.00", "162000.00", "12000.00"])
    ws.append(["2026-12-25", "XIAOHONGSHU", "0.00", "8000.00", "0.00"])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def build_ad_roi_template_xlsx() -> bytes:
    """Generate zero-cost `.xlsx` 4-platform ad ROI funnel template."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "AdRoiReportTemplate"
    ws.append(
        [
            "stat_date",
            "platform_code",
            "ad_cost_amt",
            "gross_gmv_amt",
            "impressions_cnt",
            "clicks_cnt",
            "paid_orders_cnt",
        ]
    )
    ws.append(["2026-12-25", "QIANCHUAN_CARD", "5000.00", "181000.00", 260000, 10400, 145])
    ws.append(["2026-12-25", "ZHITONGCHE", "10000.00", "120000.00", 180000, 6800, 95])
    ws.append(["2026-12-25", "YINLI_MOFANG", "3000.00", "48000.00", 95000, 3200, 40])
    ws.append(["2026-12-25", "WECHAT_HEAT", "2000.00", "32000.00", 70000, 2100, 26])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


async def _load_sum016_config(
    session: AsyncSession,
) -> tuple[CfgCheckRuleDict | None, dict[str, Decimal], bool, int]:
    """Load SUM-016 ROI targets, `gm_confirmed` boolean & `version` directly from DB."""
    rule_row = (
        await session.execute(
            select(CfgCheckRuleDict).where(
                CfgCheckRuleDict.rule_code == "SUM-016",
                CfgCheckRuleDict.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    targets = dict(DEFAULT_ROI_TARGETS)
    gm_confirmed = False
    rule_ver = 1
    if rule_row is not None:
        rule_ver = rule_row.version
        params = rule_row.threshold_params_json or {}
        if isinstance(params, dict):
            gm_confirmed = bool(params.get("gm_confirmed", False))
            raw_t = params.get("roi_targets")
            if isinstance(raw_t, dict):
                for plat in AD_PLATFORMS_ORDERED:
                    if plat in raw_t:
                        with contextlib.suppress(InvalidOperation, ValueError):
                            targets[plat] = q2(Decimal(str(raw_t[plat])))
    return rule_row, targets, gm_confirmed, rule_ver


# =====================================================================
# API-005: Sales Reports (Upload / Summarize / Read / Excel Import)
# =====================================================================


async def get_sales_report_summary(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    period_type: ReportPeriodType = "DAILY",
    period_code: str | None = None,
    channel_code: str | None = None,
    now: datetime | None = None,
) -> SalesReportResponse:
    """Read latest or requested period sales report filtered by channel DataScope."""
    current = _to_shanghai(now)
    allowed_channels = _allowed_sales_channels(user_ctx)

    hist_rows = (
        await session.execute(
            select(OpsReportAndKnowledge)
            .where(
                OpsReportAndKnowledge.is_deleted.is_(False),
                OpsReportAndKnowledge.record_category == "SALES_SUMMARY",
                OpsReportAndKnowledge.period_type == period_type,
            )
            .order_by(OpsReportAndKnowledge.period_code.desc(), OpsReportAndKnowledge.id.desc())
        )
    ).scalars().all()
    history_periods = [r.period_code for r in hist_rows]

    target_doc: OpsReportAndKnowledge | None = None
    if period_code:
        for r in hist_rows:
            if r.period_code == period_code.strip():
                target_doc = r
                break
    elif hist_rows:
        target_doc = hist_rows[0]

    if target_doc is None:
        return SalesReportResponse(
            period_type=period_type,
            period_code=period_code or current.date().isoformat(),
            history_periods=history_periods,
            operated_at=to_shanghai_iso(current),
        )

    payload = dict(target_doc.structured_metrics_json or {})
    raw_table = payload.get("summary_table") or []
    filtered_table: list[SalesChannelSummaryItem] = []
    for row in raw_table:
        if not isinstance(row, dict):
            continue
        ch = str(row.get("channel_code") or "")
        if ch not in allowed_channels:
            continue
        if channel_code and ch != channel_code.strip().upper():
            continue
        filtered_table.append(SalesChannelSummaryItem.model_validate(row))

    tot_target = sum((Decimal(r.target_amt) for r in filtered_table), _ZERO)
    tot_gmv = sum((Decimal(r.gross_gmv_amt) for r in filtered_table), _ZERO)
    tot_ref = sum((Decimal(r.refund_amt) for r in filtered_table), _ZERO)
    tot_net = q2(tot_gmv - tot_ref)
    tot_rate = q2((tot_net / tot_target) * Decimal("100")) if tot_target > _ZERO else None
    tot_gap = q2(max(tot_target - tot_net, _ZERO)) if tot_target > _ZERO else _ZERO

    trends = [
        SalesTrendPoint.model_validate(tp)
        for tp in (payload.get("trend_points") or [])
        if isinstance(tp, dict)
    ]

    return SalesReportResponse(
        report_id=target_doc.id,
        record_code=target_doc.record_code,
        period_type=cast(ReportPeriodType, target_doc.period_type),
        period_code=target_doc.period_code,
        status=cast(
            ReportDocStatus,
            target_doc.status if target_doc.status in ("DRAFT", "SUBMITTED", "PUBLISHED") else "DRAFT",
        ),
        version=target_doc.version,
        summary_table=filtered_table,
        total_target_amt=str(q2(tot_target)),
        total_gross_gmv_amt=str(q2(tot_gmv)),
        total_refund_amt=str(q2(tot_ref)),
        total_net_sales_amt=str(tot_net),
        total_completion_rate=str(tot_rate) if tot_rate is not None else None,
        total_gap_amount=str(tot_gap),
        trend_points=trends,
        ai_diagnosis_draft=target_doc.content_markdown,
        degraded_to_manual=bool(payload.get("degraded_to_manual", False)),
        history_periods=history_periods,
        operated_at=to_shanghai_iso(target_doc.updated_at),
    )


async def upload_and_summarize_sales(
    session: AsyncSession,
    user_ctx: UserContext,
    req: SalesReportUploadRequest,
    *,
    client_ip: str = "",
    llm_callable: LlmDraftCallable | None = None,
    now: datetime | None = None,
) -> SalesReportResponse:
    """API-005: Upsert daily sales rows, compute completion/gap (zero-div safe) & 10s AI draft."""
    current = _to_shanghai(now)
    allowed_channels = _allowed_sales_channels(user_ctx)

    for r in req.rows:
        if r.channel_code not in allowed_channels:
            await record_security_audit(
                session,
                action_code="RBAC_FORBIDDEN",
                entity_type="ops_channel_metric_daily",
                entity_id=f"{r.channel_code}:{r.stat_date.isoformat()}",
                user_ctx=user_ctx,
                detail={"reason": "channel_scope_denied", "channel_code": r.channel_code},
                client_ip=client_ip,
            )
            raise BizError(ErrorCode.RBAC_FORBIDDEN, f"当前账号无权上传渠道 {r.channel_code} 的销售数据")

    # 1. Upsert `ops_channel_metric_daily` (SALES_CHANNEL) & aggregate per channel + per date
    by_channel: dict[SalesChannelCode, list[Decimal]] = {}
    by_date: dict[date, list[Decimal]] = {}

    for r in req.rows:
        existing = (
            await session.execute(
                select(OpsChannelMetricDaily).where(
                    OpsChannelMetricDaily.stat_date == r.stat_date,
                    OpsChannelMetricDaily.metric_domain == "SALES_CHANNEL",
                    OpsChannelMetricDaily.channel_or_platform == r.channel_code,
                )
            )
        ).scalar_one_or_none()

        t_amt = q2(r.target_sales_amt)
        g_amt = q2(r.gross_gmv_amt)
        ref_amt = q2(r.refund_amt)

        if existing is None:
            session.add(
                OpsChannelMetricDaily(
                    stat_date=r.stat_date,
                    metric_domain="SALES_CHANNEL",
                    channel_or_platform=r.channel_code,
                    target_sales_amt=t_amt,
                    gross_gmv_amt=g_amt,
                    refund_amt=ref_amt,
                    uploaded_by=user_ctx.user_id,
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
            )
        else:
            existing.target_sales_amt = t_amt
            existing.gross_gmv_amt = g_amt
            existing.refund_amt = ref_amt
            existing.uploaded_by = user_ctx.user_id
            existing.is_deleted = False
            existing.updated_by = user_ctx.user_id

        acc_c = by_channel.setdefault(r.channel_code, [_ZERO, _ZERO, _ZERO])
        acc_c[0] += t_amt
        acc_c[1] += g_amt
        acc_c[2] += ref_amt

        acc_d = by_date.setdefault(r.stat_date, [_ZERO, _ZERO, _ZERO])
        acc_d[0] += t_amt
        acc_d[1] += g_amt
        acc_d[2] += ref_amt

    await session.flush()

    # 2. Pure-Decimal RULE-006 calculations per channel & totals
    outcomes: list[SalesChannelOutcome] = []
    for ch in SALES_CHANNELS_ORDERED:
        if ch not in by_channel:
            continue
        t_sum, g_sum, ref_sum = by_channel[ch]
        outcomes.append(
            calc_sales_channel_metric(
                channel_code=ch,
                target_amt=t_sum,
                gross_gmv_amt=g_sum,
                refund_amt=ref_sum,
            )
        )

    tot_target = q2(sum((o.target_amt for o in outcomes), _ZERO))
    tot_gmv = q2(sum((o.gross_gmv_amt for o in outcomes), _ZERO))
    tot_ref = q2(sum((o.refund_amt for o in outcomes), _ZERO))
    tot_net = q2(tot_gmv - tot_ref)
    tot_rate = q2((tot_net / tot_target) * Decimal("100")) if tot_target > _ZERO else None
    tot_gap = q2(max(tot_target - tot_net, _ZERO)) if tot_target > _ZERO else _ZERO

    trend_points: list[SalesTrendPoint] = []
    for dt_key in sorted(by_date.keys()):
        dt_t, dt_g, dt_r = by_date[dt_key]
        dt_net = q2(dt_g - dt_r)
        dt_gap = q2(max(dt_t - dt_net, _ZERO)) if dt_t > _ZERO else _ZERO
        trend_points.append(
            SalesTrendPoint(
                stat_date=dt_key.isoformat(),
                net_sales_amt=str(dt_net),
                target_amt=str(q2(dt_t)),
                gap_amount=str(dt_gap),
            )
        )

    # 3. 10s-bounded AI diagnosis draft
    ai_draft, degraded = await generate_sales_diagnosis_draft(
        period_code=req.period_code.strip(),
        channels=outcomes,
        total_net=tot_net,
        total_target=tot_target,
        total_gap=tot_gap,
        llm_callable=llm_callable,
    )

    # 4. Upsert `ops_report_and_knowledge` (`SALES_SUMMARY`) with optimistic lock `40901`
    norm_period = req.period_code.strip()
    rec_code = f"REP-SALES-{req.period_type[:1]}-{norm_period}"[:40]
    doc_status: ReportDocStatus = "PUBLISHED" if req.publish else "SUBMITTED"
    table_dtos = [_sales_outcome_to_dto(o) for o in outcomes]
    structured_payload = {
        "summary_table": [t.model_dump() for t in table_dtos],
        "trend_points": [tp.model_dump() for tp in trend_points],
        "total_target_amt": str(tot_target),
        "total_net_sales_amt": str(tot_net),
        "total_completion_rate": str(tot_rate) if tot_rate is not None else None,
        "total_gap_amount": str(tot_gap),
        "degraded_to_manual": degraded,
    }

    existing_doc = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.record_code == rec_code,
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_doc is None:
        doc = OpsReportAndKnowledge(
            record_code=rec_code,
            record_category="SALES_SUMMARY",
            period_type=req.period_type,
            period_code=norm_period,
            title=f"{norm_period} 各渠道销售业绩完成度与缺口汇总({req.period_type})",
            structured_metrics_json=structured_payload,
            content_markdown=ai_draft,
            tags_json=["SUM-012", req.period_type],
            owner_user_id=user_ctx.user_id,
            status=doc_status,
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(doc)
        await session.flush()
        before_snap: dict[str, Any] = {}
    else:
        expected_ver = req.version if req.version is not None else existing_doc.version
        assert_version_match(
            existing_doc,
            expected_ver,
            entity_type="ops_report_and_knowledge",
            entity_id=rec_code,
        )
        before_snap = serialize_audit_snapshot(existing_doc)
        updated_doc = await update_with_version(
            session,
            OpsReportAndKnowledge,
            entity_id=existing_doc.id,
            expected_version=expected_ver,
            values={
                "structured_metrics_json": structured_payload,
                "content_markdown": ai_draft,
                "status": doc_status,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated_doc is not None
        doc = updated_doc

    audit_row = await write_audit_log(
        session,
        module_code="M01_REPORTS",
        action_code="SALES_REPORT_UPLOAD_SUMMARIZE",
        entity_type="ops_report_and_knowledge",
        entity_id=rec_code,
        before_snapshot=before_snap,
        after_snapshot={
            "record_code": rec_code,
            "period_type": req.period_type,
            "period_code": norm_period,
            "total_net_sales_amt": str(tot_net),
            "total_gap_amount": str(tot_gap),
            "degraded_to_manual": degraded,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    hist_codes = list(
        (
            await session.execute(
                select(OpsReportAndKnowledge.period_code)
                .where(
                    OpsReportAndKnowledge.is_deleted.is_(False),
                    OpsReportAndKnowledge.record_category == "SALES_SUMMARY",
                    OpsReportAndKnowledge.period_type == req.period_type,
                )
                .order_by(OpsReportAndKnowledge.period_code.desc())
            )
        ).scalars().all()
    )

    return SalesReportResponse(
        report_id=doc.id,
        record_code=doc.record_code,
        period_type=req.period_type,
        period_code=norm_period,
        status=doc_status,
        version=doc.version,
        summary_table=table_dtos,
        total_target_amt=str(tot_target),
        total_gross_gmv_amt=str(tot_gmv),
        total_refund_amt=str(tot_ref),
        total_net_sales_amt=str(tot_net),
        total_completion_rate=str(tot_rate) if tot_rate is not None else None,
        total_gap_amount=str(tot_gap),
        trend_points=trend_points,
        ai_diagnosis_draft=ai_draft,
        degraded_to_manual=degraded,
        history_periods=hist_codes,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def import_sales_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    period_type: ReportPeriodType = "DAILY",
    period_code: str,
    client_ip: str = "",
    llm_callable: LlmDraftCallable | None = None,
) -> SalesReportResponse:
    """Parse `.xlsx`/`.csv` sales sheet returning row-level `ExcelRowError[]` on errors, else summarize."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "销售报表模板至少须包含表头与 1 行数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canon = _SALES_HEADER_ALIASES.get(hdr.lower()) or _SALES_HEADER_ALIASES.get(hdr)
        if canon:
            col_map[canon] = idx

    required = ("stat_date", "channel_code", "gross_gmv_amt")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"销售报表模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=c,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {c}",
                    ).model_dump()
                    for c in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_rows: list[SalesMetricRowInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _dec(row_idx: int, row: list[Any], key: str, *, default_zero: bool = False) -> Decimal:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            if default_zero:
                return _ZERO
            errors.append(
                ExcelRowError(row_index=row_idx, column_name=key, raw_value="", error_msg=f"{key} 不能为空")
            )
            return _ZERO
        try:
            val = Decimal(str(raw).strip().replace(",", ""))
            if val < _ZERO:
                raise ValueError("negative")
            return q2(val)
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw),
                    error_msg=f"{key} 必须为非负金额",
                )
            )
            return _ZERO

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        dt_val = _parse_date_cell(_cell(row, "stat_date"))
        if dt_val is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="stat_date",
                    raw_value=str(_cell(row, "stat_date") or ""),
                    error_msg="统计日期格式非法(须 YYYY-MM-DD)",
                )
            )
            continue

        raw_ch = str(_cell(row, "channel_code") or "").strip()
        ch_code = _SALES_CHANNEL_ALIASES.get(raw_ch.upper()) or _SALES_CHANNEL_ALIASES.get(raw_ch)
        if ch_code is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="channel_code",
                    raw_value=raw_ch,
                    error_msg="渠道编码须为 DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU",
                )
            )
            continue

        t_amt = _dec(row_idx, row, "target_sales_amt", default_zero=True)
        g_amt = _dec(row_idx, row, "gross_gmv_amt", default_zero=False)
        r_amt = _dec(row_idx, row, "refund_amt", default_zero=True)
        parsed_rows.append(
            SalesMetricRowInput(
                stat_date=dt_val,
                channel_code=ch_code,
                target_sales_amt=t_amt,
                gross_gmv_amt=g_amt,
                refund_amt=r_amt,
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"销售报表导入存在 {len(errors)} 处校验错误，原已发布报表不受影响",
            data={"errors": [e.model_dump() for e in errors]},
        )

    if not parsed_rows:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效销售明细行")

    return await upload_and_summarize_sales(
        session,
        user_ctx,
        SalesReportUploadRequest(
            period_type=period_type,
            period_code=period_code,
            rows=parsed_rows,
        ),
        client_ip=client_ip,
        llm_callable=llm_callable,
    )


# =====================================================================
# API-007: 4-Platform Ad ROI Funnel & GM-Only Target Lock (40302)
# =====================================================================


async def get_ad_roi_report_summary(
    session: AsyncSession,
    *,
    period_code: str | None = None,
    platform_code: str | None = None,
    now: datetime | None = None,
) -> AdRoiReportResponse:
    """Read latest or requested Ad ROI weekly report alongside live SUM-016 target status."""
    current = _to_shanghai(now)
    _rule_row, roi_targets, gm_confirmed, rule_ver = await _load_sum016_config(session)

    hist_rows = (
        await session.execute(
            select(OpsReportAndKnowledge)
            .where(
                OpsReportAndKnowledge.is_deleted.is_(False),
                OpsReportAndKnowledge.record_category == "AD_ROI_REPORT",
            )
            .order_by(OpsReportAndKnowledge.period_code.desc(), OpsReportAndKnowledge.id.desc())
        )
    ).scalars().all()
    history_periods = [r.period_code for r in hist_rows]

    target_doc: OpsReportAndKnowledge | None = None
    if period_code:
        for r in hist_rows:
            if r.period_code == period_code.strip():
                target_doc = r
                break
    elif hist_rows:
        target_doc = hist_rows[0]

    target_strs = {k: str(v) for k, v in roi_targets.items()}

    if target_doc is None:
        empty_metrics = [_ad_outcome_to_dto(m) for m in calc_ad_platform_metrics({}, roi_targets)]
        if platform_code:
            empty_metrics = [m for m in empty_metrics if m.platform_code == platform_code.strip().upper()]
        return AdRoiReportResponse(
            period_code=period_code or f"{current.isocalendar().year}-W{current.isocalendar().week:02d}",
            rule_version=rule_ver,
            target_confirmed_by_gm=gm_confirmed,
            roi_targets=target_strs,
            channel_metrics=empty_metrics,
            history_periods=history_periods,
            operated_at=to_shanghai_iso(current),
        )

    payload = dict(target_doc.structured_metrics_json or {})
    raw_by_plat: dict[AdPlatformCode, AdPlatformRawInput] = {}
    for row in payload.get("channel_metrics") or []:
        if not isinstance(row, dict):
            continue
        pc = str(row.get("platform_code") or "")
        for plat in AD_PLATFORMS_ORDERED:
            if pc == plat:
                raw_by_plat[plat] = AdPlatformRawInput(
                    platform_code=plat,
                    cost=Decimal(str(row.get("cost") or "0.00")),
                    gmv=Decimal(str(row.get("gmv") or "0.00")),
                    impressions=int(row.get("impressions") or 0),
                    clicks=int(row.get("clicks") or 0),
                    paid_orders=int(row.get("paid_orders") or 0),
                )
                break

    # Always re-benchmark against live SUM-016 roi_targets so GM lock immediately reflects!
    recomputed = calc_ad_platform_metrics(raw_by_plat, roi_targets)
    dtos = [_ad_outcome_to_dto(m) for m in recomputed]
    if platform_code:
        dtos = [m for m in dtos if m.platform_code == platform_code.strip().upper()]

    tot_cost = q2(sum((Decimal(m.cost) for m in dtos), _ZERO))
    tot_gmv = q2(sum((Decimal(m.gmv) for m in dtos), _ZERO))
    blended = q2(tot_gmv / tot_cost) if tot_cost > _ZERO else None

    return AdRoiReportResponse(
        report_id=target_doc.id,
        record_code=target_doc.record_code,
        period_code=target_doc.period_code,
        status=cast(
            ReportDocStatus,
            target_doc.status if target_doc.status in ("DRAFT", "SUBMITTED", "PUBLISHED") else "DRAFT",
        ),
        version=target_doc.version,
        rule_version=rule_ver,
        target_confirmed_by_gm=gm_confirmed,
        roi_targets=target_strs,
        channel_metrics=dtos,
        total_cost=str(tot_cost),
        total_gmv=str(tot_gmv),
        blended_roi=str(blended) if blended is not None else None,
        ai_opt_advice=target_doc.content_markdown,
        degraded_to_manual=bool(payload.get("degraded_to_manual", False)),
        history_periods=history_periods,
        operated_at=to_shanghai_iso(target_doc.updated_at),
    )


async def analyze_or_confirm_ad_roi(
    session: AsyncSession,
    user_ctx: UserContext,
    req: AdRoiAnalyzeOrConfirmRequest,
    *,
    client_ip: str = "",
    llm_callable: LlmDraftCallable | None = None,
    now: datetime | None = None,
) -> AdRoiReportResponse:
    """API-007: IMPORT_ANALYZE, PUBLISH_REPORT, or GM-only GM_CONFIRM_TARGETS (403 / 40302)."""
    current = _to_shanghai(now)
    rule_row, current_targets, gm_confirmed, rule_ver = await _load_sum016_config(session)
    norm_period = req.period_code.strip()

    # ------------------------------------------------------------------
    # Branch A: GM_CONFIRM_TARGETS (ONLY ROLE_GM -> else 403 / 40302 + durable audit!)
    # ------------------------------------------------------------------
    if req.action == "GM_CONFIRM_TARGETS":
        if RoleCode.ROLE_GM.value not in user_ctx.roles:
            await record_security_audit(
                session,
                action_code="GM_ONLY_ROI_LOCK_DENIED",
                entity_type="cfg_check_rule_dict",
                entity_id="SUM-016",
                user_ctx=user_ctx,
                detail={
                    "reason": "non_gm_attempted_roi_target_lock",
                    "actual_roles": list(user_ctx.roles),
                    "error_code": int(ErrorCode.GM_ONLY_ROI_LOCK),
                },
                client_ip=client_ip,
            )
            raise BizError(
                ErrorCode.GM_ONLY_ROI_LOCK,
                "非总经理尝试锁定ROI目标，仅总经理(ROLE_GM)可确认锁定四渠道ROI基准",
            )

        if rule_row is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "系统规则字典缺失 SUM-016", http_status=404)

        expected_rule_ver = req.rule_version if req.rule_version is not None else rule_row.version
        assert_version_match(
            rule_row,
            expected_rule_ver,
            entity_type="cfg_check_rule_dict",
            entity_id="SUM-016",
        )

        new_targets = dict(current_targets)
        if req.roi_targets:
            for k, v in req.roi_targets.items():
                plat = k.strip().upper()
                if plat not in AD_PLATFORMS_ORDERED:
                    raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"未知投放渠道编码: {k}")
                val_dec = q2(Decimal(str(v)))
                if val_dec < _MIN_ROI_TARGET or val_dec > _MAX_ROI_TARGET:
                    raise BizError(
                        ErrorCode.INVALID_PARAM_OR_ENUM,
                        f"渠道 {plat} ROI 目标须在 [{_MIN_ROI_TARGET}, {_MAX_ROI_TARGET}] 区间内",
                    )
                new_targets[plat] = val_dec

        before_rule = serialize_audit_snapshot(rule_row)
        updated_params = {
            "roi_targets": {k: str(v) for k, v in new_targets.items()},
            "gm_confirmed": True,
            "confirmed_by_user_id": user_ctx.user_id,
            "confirmed_at": to_shanghai_iso(current),
        }
        updated_rule = await update_with_version(
            session,
            CfgCheckRuleDict,
            entity_id=rule_row.id,
            expected_version=expected_rule_ver,
            values={"threshold_params_json": updated_params},
            updated_by=user_ctx.user_id,
        )
        assert updated_rule is not None

        audit_row = await write_audit_log(
            session,
            module_code="M01_REPORTS",
            action_code="GM_CONFIRM_AD_ROI_TARGETS",
            entity_type="cfg_check_rule_dict",
            entity_id="SUM-016",
            before_snapshot=before_rule,
            after_snapshot=updated_params,
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        await RuleLoader.invalidate_cache()

        summary = await get_ad_roi_report_summary(session, period_code=norm_period, now=current)
        summary.audit_log_id = audit_row.id
        summary.operated_at = to_shanghai_iso(current)
        return summary

    # ------------------------------------------------------------------
    # Branch B: PUBLISH_REPORT
    # ------------------------------------------------------------------
    rec_code = f"REP-ADROI-{norm_period}"[:40]
    if req.action == "PUBLISH_REPORT":
        doc = (
            await session.execute(
                select(OpsReportAndKnowledge).where(
                    OpsReportAndKnowledge.record_code == rec_code,
                    OpsReportAndKnowledge.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if doc is None:
            raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"投放周报草稿不存在: {norm_period}", http_status=404)
        expected_ver = req.version if req.version is not None else doc.version
        assert_version_match(doc, expected_ver, entity_type="ops_report_and_knowledge", entity_id=rec_code)
        before_doc = serialize_audit_snapshot(doc)
        updated_doc = await update_with_version(
            session,
            OpsReportAndKnowledge,
            entity_id=doc.id,
            expected_version=expected_ver,
            values={"status": "PUBLISHED"},
            updated_by=user_ctx.user_id,
        )
        assert updated_doc is not None
        audit_row = await write_audit_log(
            session,
            module_code="M01_REPORTS",
            action_code="AD_ROI_REPORT_PUBLISH",
            entity_type="ops_report_and_knowledge",
            entity_id=rec_code,
            before_snapshot=before_doc,
            after_snapshot={"status": "PUBLISHED", "version": updated_doc.version},
            user_ctx=user_ctx,
            client_ip=client_ip,
            flush=True,
        )
        await session.commit()
        summary = await get_ad_roi_report_summary(session, period_code=norm_period, now=current)
        summary.audit_log_id = audit_row.id
        return summary

    # ------------------------------------------------------------------
    # Branch C: IMPORT_ANALYZE (`422 / 42205` invalid funnel inputs)
    # ------------------------------------------------------------------
    if not req.ad_rows:
        raise BizError(ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION, "投放分析至少须提供 1 行投放数据")

    agg_by_plat: dict[AdPlatformCode, list[Any]] = {}
    for idx, row in enumerate(req.ad_rows, start=1):
        if row.ad_cost_amt < _ZERO or row.gross_gmv_amt < _ZERO:
            raise BizError(ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION, f"第 {idx} 行消耗或成交金额不能为负")
        if row.impressions_cnt < 0 or row.clicks_cnt < 0 or row.paid_orders_cnt < 0:
            raise BizError(ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION, f"第 {idx} 行曝光/点击/成交笔数不能为负")
        if row.clicks_cnt > row.impressions_cnt:
            raise BizError(
                ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION,
                f"第 {idx} 行({row.platform_code})点击量({row.clicks_cnt})不得大于曝光量({row.impressions_cnt})",
            )

        existing = (
            await session.execute(
                select(OpsChannelMetricDaily).where(
                    OpsChannelMetricDaily.stat_date == row.stat_date,
                    OpsChannelMetricDaily.metric_domain == "AD_PLATFORM",
                    OpsChannelMetricDaily.channel_or_platform == row.platform_code,
                )
            )
        ).scalar_one_or_none()
        c_amt = q2(row.ad_cost_amt)
        g_amt = q2(row.gross_gmv_amt)
        t_snap = current_targets.get(row.platform_code, DEFAULT_ROI_TARGETS[row.platform_code])

        if existing is None:
            session.add(
                OpsChannelMetricDaily(
                    stat_date=row.stat_date,
                    metric_domain="AD_PLATFORM",
                    channel_or_platform=row.platform_code,
                    ad_cost_amt=c_amt,
                    gross_gmv_amt=g_amt,
                    impressions_cnt=row.impressions_cnt,
                    clicks_cnt=row.clicks_cnt,
                    paid_orders_cnt=row.paid_orders_cnt,
                    target_roi_snapshot=t_snap,
                    uploaded_by=user_ctx.user_id,
                    created_by=user_ctx.user_id,
                    updated_by=user_ctx.user_id,
                )
            )
        else:
            existing.ad_cost_amt = c_amt
            existing.gross_gmv_amt = g_amt
            existing.impressions_cnt = row.impressions_cnt
            existing.clicks_cnt = row.clicks_cnt
            existing.paid_orders_cnt = row.paid_orders_cnt
            existing.target_roi_snapshot = t_snap
            existing.uploaded_by = user_ctx.user_id
            existing.is_deleted = False
            existing.updated_by = user_ctx.user_id

        acc = agg_by_plat.setdefault(row.platform_code, [_ZERO, _ZERO, 0, 0, 0])
        acc[0] += c_amt
        acc[1] += g_amt
        acc[2] += row.impressions_cnt
        acc[3] += row.clicks_cnt
        acc[4] += row.paid_orders_cnt

    await session.flush()

    raw_inputs = {
        plat: AdPlatformRawInput(
            platform_code=plat,
            cost=vals[0],
            gmv=vals[1],
            impressions=vals[2],
            clicks=vals[3],
            paid_orders=vals[4],
        )
        for plat, vals in agg_by_plat.items()
    }
    outcomes = calc_ad_platform_metrics(raw_inputs, current_targets)
    dtos = [_ad_outcome_to_dto(m) for m in outcomes]
    tot_cost = q2(sum((m.cost for m in outcomes), _ZERO))
    tot_gmv = q2(sum((m.gmv for m in outcomes), _ZERO))
    blended = q2(tot_gmv / tot_cost) if tot_cost > _ZERO else None

    ai_advice, degraded = await generate_ad_roi_advice_draft(
        period_code=norm_period,
        metrics=outcomes,
        target_confirmed_by_gm=gm_confirmed,
        llm_callable=llm_callable,
    )

    structured_payload = {
        "channel_metrics": [d.model_dump() for d in dtos],
        "roi_targets": {k: str(v) for k, v in current_targets.items()},
        "target_confirmed_by_gm": gm_confirmed,
        "total_cost": str(tot_cost),
        "total_gmv": str(tot_gmv),
        "blended_roi": str(blended) if blended is not None else None,
        "degraded_to_manual": degraded,
    }

    existing_doc = (
        await session.execute(
            select(OpsReportAndKnowledge).where(
                OpsReportAndKnowledge.record_code == rec_code,
                OpsReportAndKnowledge.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()

    if existing_doc is None:
        doc = OpsReportAndKnowledge(
            record_code=rec_code,
            record_category="AD_ROI_REPORT",
            period_type="WEEKLY",
            period_code=norm_period,
            title=f"{norm_period} 四渠道投放效果ROI与转化漏斗周报",
            structured_metrics_json=structured_payload,
            content_markdown=ai_advice,
            tags_json=["SUM-016", "AD_ROI"],
            owner_user_id=user_ctx.user_id,
            status="SUBMITTED",
            created_by=user_ctx.user_id,
            updated_by=user_ctx.user_id,
        )
        session.add(doc)
        await session.flush()
        before_snap: dict[str, Any] = {}
    else:
        expected_ver = req.version if req.version is not None else existing_doc.version
        assert_version_match(
            existing_doc,
            expected_ver,
            entity_type="ops_report_and_knowledge",
            entity_id=rec_code,
        )
        before_snap = serialize_audit_snapshot(existing_doc)
        updated_doc = await update_with_version(
            session,
            OpsReportAndKnowledge,
            entity_id=existing_doc.id,
            expected_version=expected_ver,
            values={
                "structured_metrics_json": structured_payload,
                "content_markdown": ai_advice,
                "status": "SUBMITTED",
            },
            updated_by=user_ctx.user_id,
        )
        assert updated_doc is not None
        doc = updated_doc

    audit_row = await write_audit_log(
        session,
        module_code="M01_REPORTS",
        action_code="AD_ROI_IMPORT_ANALYZE",
        entity_type="ops_report_and_knowledge",
        entity_id=rec_code,
        before_snapshot=before_snap,
        after_snapshot={
            "record_code": rec_code,
            "period_code": norm_period,
            "total_cost": str(tot_cost),
            "total_gmv": str(tot_gmv),
            "blended_roi": str(blended) if blended is not None else None,
            "degraded_to_manual": degraded,
        },
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()

    hist_codes = list(
        (
            await session.execute(
                select(OpsReportAndKnowledge.period_code)
                .where(
                    OpsReportAndKnowledge.is_deleted.is_(False),
                    OpsReportAndKnowledge.record_category == "AD_ROI_REPORT",
                )
                .order_by(OpsReportAndKnowledge.period_code.desc())
            )
        ).scalars().all()
    )

    return AdRoiReportResponse(
        report_id=doc.id,
        record_code=doc.record_code,
        period_code=norm_period,
        status="SUBMITTED",
        version=doc.version,
        rule_version=rule_ver,
        target_confirmed_by_gm=gm_confirmed,
        roi_targets={k: str(v) for k, v in current_targets.items()},
        channel_metrics=dtos,
        total_cost=str(tot_cost),
        total_gmv=str(tot_gmv),
        blended_roi=str(blended) if blended is not None else None,
        ai_opt_advice=ai_advice,
        degraded_to_manual=degraded,
        history_periods=hist_codes,
        audit_log_id=audit_row.id,
        operated_at=to_shanghai_iso(current),
    )


async def import_ad_roi_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    period_code: str,
    client_ip: str = "",
    llm_callable: LlmDraftCallable | None = None,
) -> AdRoiReportResponse:
    """Parse `.xlsx`/`.csv` ad funnel sheet returning row-level `ExcelRowError[]`, else analyze."""
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "投放报表模板至少须包含表头与 1 行数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canon = _AD_HEADER_ALIASES.get(hdr.lower()) or _AD_HEADER_ALIASES.get(hdr)
        if canon:
            col_map[canon] = idx

    required = ("stat_date", "platform_code", "ad_cost_amt", "gross_gmv_amt")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"投放报表模板缺少必需列: {', '.join(missing)}",
            data={
                "errors": [
                    ExcelRowError(
                        row_index=1,
                        column_name=c,
                        raw_value="",
                        error_msg=f"表头缺少必需列 {c}",
                    ).model_dump()
                    for c in missing
                ]
            },
        )

    errors: list[ExcelRowError] = []
    parsed_rows: list[AdMetricRowInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _dec(row_idx: int, row: list[Any], key: str) -> Decimal:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            return _ZERO
        try:
            val = Decimal(str(raw).strip().replace(",", ""))
            if val < _ZERO:
                raise ValueError("negative")
            return q2(val)
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw),
                    error_msg=f"{key} 必须为非负金额",
                )
            )
            return _ZERO

    def _int(row_idx: int, row: list[Any], key: str) -> int:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            return 0
        try:
            d = Decimal(str(raw).strip().replace(",", ""))
            v = int(d)
            if d != Decimal(v) or v < 0:
                raise ValueError("non-neg int required")
            return v
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw),
                    error_msg=f"{key} 必须为非负整数",
                )
            )
            return 0

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        dt_val = _parse_date_cell(_cell(row, "stat_date"))
        if dt_val is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="stat_date",
                    raw_value=str(_cell(row, "stat_date") or ""),
                    error_msg="统计日期格式非法(须 YYYY-MM-DD)",
                )
            )
            continue

        raw_p = str(_cell(row, "platform_code") or "").strip()
        plat = _AD_PLATFORM_ALIASES.get(raw_p.upper()) or _AD_PLATFORM_ALIASES.get(raw_p)
        if plat is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="platform_code",
                    raw_value=raw_p,
                    error_msg="投放平台须为 QIANCHUAN_CARD / ZHITONGCHE / YINLI_MOFANG / WECHAT_HEAT",
                )
            )
            continue

        cost_v = _dec(row_idx, row, "ad_cost_amt")
        gmv_v = _dec(row_idx, row, "gross_gmv_amt")
        imp_v = _int(row_idx, row, "impressions_cnt")
        clk_v = _int(row_idx, row, "clicks_cnt")
        ord_v = _int(row_idx, row, "paid_orders_cnt")
        if clk_v > imp_v:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="clicks_cnt",
                    raw_value=str(clk_v),
                    error_msg=f"点击量({clk_v})不得大于曝光量({imp_v})",
                )
            )
            continue

        parsed_rows.append(
            AdMetricRowInput(
                stat_date=dt_val,
                platform_code=plat,
                ad_cost_amt=cost_v,
                gross_gmv_amt=gmv_v,
                impressions_cnt=imp_v,
                clicks_cnt=clk_v,
                paid_orders_cnt=ord_v,
            )
        )

    if errors:
        raise BizError(
            ErrorCode.INVALID_AD_SPEND_OR_IMPRESSION,
            f"投放报表导入存在 {len(errors)} 处校验错误",
            data={"errors": [e.model_dump() for e in errors]},
        )

    if not parsed_rows:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效投放明细行")

    return await analyze_or_confirm_ad_roi(
        session,
        user_ctx,
        AdRoiAnalyzeOrConfirmRequest(
            action="IMPORT_ANALYZE",
            period_code=period_code,
            ad_rows=parsed_rows,
        ),
        client_ip=client_ip,
        llm_callable=llm_callable,
    )
