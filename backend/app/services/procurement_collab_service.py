"""Collaboration & analytics services for DEV-024 (REQ-045/046/048/049).

Implements:
- REQ-045: Post-show live sales tiering (`HOT_EXPLOSIVE`/`FAST_MOVING`/`NORMAL`/`SLOW_MOVING`),
  `.xlsx`/`.csv` import (`ExcelRowError[]`), template download, and online ops confirmation.
- REQ-046: Reorder forecast range (Conservative/Baseline/Optimistic) + 4 structured bases +
  10s AI circuit-breaker rationale.
- REQ-048: Enriched supplier capacity summary aggregating supplier profile, live schedule
  planned demand/capacity, active in-transit POs (strictly excluding `RISK_INTERCEPTED`),
  and 90-day delivery/incident history.
- REQ-049: Automated DB resolution of same-SPU historical latest/min unit cost & 180-day
  same-category P50 median price with `CHK-044` negotiation check.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from openpyxl import Workbook, load_workbook
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai_engine.procurement_advisor import (
    LlmForecastCallable,
    generate_reorder_forecast_rationale,
)
from app.core.audit import serialize_audit_snapshot, write_audit_log
from app.core.exceptions import BizError, ErrorCode
from app.core.logging import SHANGHAI_TZ
from app.core.optimistic_lock import assert_version_match, update_with_version
from app.core.security import RoleCode, UserContext, record_security_audit
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdLiveScheduleItem, ProdSkuMaster, ProdSpuMaster
from app.models.supplier import SupFulfillmentIncident, SupSupplierProfile
from app.rules.inventory_engine import ELIGIBLE_IN_TRANSIT_PO_STATUSES
from app.rules.procurement_engine import (
    DEFAULT_MAX_OVER_CAT_AVG_PCT,
    DEFAULT_MAX_OVER_HIST_PCT,
    SALES_TIER_META,
    CapacitySourceLabel,
    PriceCompareOutcome,
    SalesTierLabel,
    calc_capacity_utilization_pct,
    calc_decimal_p50,
    calc_live_sales_tier,
    calc_reorder_forecast_range,
    evaluate_price_compare,
    normalize_sales_tier_label,
    q2,
)
from app.rules.rule_loader import RuleLoader
from app.schemas.common import PaginatedData, to_shanghai_iso
from app.schemas.procurement import (
    CalcAndSubmitPoRequest,
    CalcAndSubmitPoResponse,
    ForecastBasisItem,
    ForecastRangeDto,
    LiveSalesTierBatchResponse,
    LiveSalesTierInput,
    LiveSalesTierItem,
    PoSkuLineItem,
    PriceCompareSummary,
    SupplierCapacitySummary,
)
from app.schemas.product import ExcelRowError

_LIVE_TIER_HEADER_ALIASES: dict[str, str] = {
    "schedule_code": "schedule_code",
    "直播场次": "schedule_code",
    "场次编码": "schedule_code",
    "spu_code": "spu_code",
    "款号": "spu_code",
    "货号": "spu_code",
    "post_live_net_sold_qty": "post_live_net_sold_qty",
    "净成交件数": "post_live_net_sold_qty",
    "净销件数": "post_live_net_sold_qty",
    "净销量": "post_live_net_sold_qty",
    "gross_sold_qty": "gross_sold_qty",
    "总成交件数": "gross_sold_qty",
    "成交件数": "gross_sold_qty",
    "refund_qty": "refund_qty",
    "退货件数": "refund_qty",
    "秒退件数": "refund_qty",
    "gmv_amt": "gmv_amt",
    "成交金额": "gmv_amt",
    "gmv": "gmv_amt",
    "impressions_cnt": "impressions_cnt",
    "曝光量": "impressions_cnt",
    "曝光": "impressions_cnt",
    "clicks_cnt": "clicks_cnt",
    "点击量": "clicks_cnt",
    "点击": "clicks_cnt",
    "manual_override_tier": "manual_override_tier",
    "人工调整分层": "manual_override_tier",
    "分层调整": "manual_override_tier",
    "override_reason": "override_reason",
    "调整备注": "override_reason",
    "分歧备注": "override_reason",
}


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


def _secondary_category_prefix(category_path: str) -> str:
    """Extract 2-level secondary category prefix (e.g. `女装/外套/毛呢大衣` -> `女装/外套`)."""
    parts = [p.strip() for p in (category_path or "").split("/") if p.strip()]
    if len(parts) >= 2:
        return "/".join(parts[:2])
    return (category_path or "").strip()


def _is_ops_tier_confirmer(user_ctx: UserContext) -> bool:
    roles = set(user_ctx.roles)
    if RoleCode.ROLE_GM.value in roles or RoleCode.ROLE_OPS_CHANNEL.value in roles:
        return True
    return RoleCode.ROLE_DEPT_HEAD.value in roles and user_ctx.dept_code == "OPS"


def _schedule_row_to_tier_dto(
    sched: ProdLiveScheduleItem,
    spu_code: str,
    spu_name: str,
) -> LiveSalesTierItem:
    cc = sched.consistency_check_json if isinstance(sched.consistency_check_json, dict) else {}
    snap_raw = cc.get("post_live_tier_snapshot")
    snap: dict[str, Any] = snap_raw if isinstance(snap_raw, dict) else {}

    eff_tier = normalize_sales_tier_label(sched.sales_tier_label)
    ai_tier = normalize_sales_tier_label(str(snap.get("ai_suggested_tier") or "")) or eff_tier
    short_tag, disp_label = SALES_TIER_META[eff_tier] if eff_tier else (None, None)

    sell_through = snap.get("sell_through_rate_pct")
    if (
        sell_through is None
        and sched.post_live_net_sold_qty is not None
        and sched.planned_stock_qty
        and sched.planned_stock_qty > 0
    ):
        sell_through = str(
            q2((Decimal(sched.post_live_net_sold_qty) / Decimal(sched.planned_stock_qty)) * Decimal("100"))
        )

    ret_rate = snap.get("return_rate_pct")
    return LiveSalesTierItem(
        schedule_id=sched.id,
        schedule_code=sched.schedule_code,
        channel_code=sched.channel_code,
        live_start_at=to_shanghai_iso(sched.live_start_at),
        spu_id=sched.spu_id,
        spu_code=spu_code,
        spu_name=spu_name,
        planned_stock_qty=sched.planned_stock_qty,
        supplier_weekly_capacity=sched.supplier_weekly_capacity,
        post_live_net_sold_qty=sched.post_live_net_sold_qty,
        gross_sold_qty=int(snap.get("gross_sold_qty") or (sched.post_live_net_sold_qty or 0)),
        refund_qty=int(snap.get("refund_qty") or 0),
        gmv_amt=str(snap.get("gmv_amt") or "0.00"),
        impressions_cnt=int(snap.get("impressions_cnt") or 0),
        clicks_cnt=int(snap.get("clicks_cnt") or 0),
        sell_through_rate_pct=str(sell_through) if sell_through is not None else None,
        return_rate_pct=str(ret_rate) if ret_rate is not None else None,
        ai_suggested_tier=ai_tier,
        sales_tier_label=eff_tier,
        tier_short_tag=short_tag,
        tier_display_label=disp_label,
        has_tier_discrepancy=bool(snap.get("has_tier_discrepancy", False)),
        override_reason=str(snap.get("override_reason") or ""),
        ops_tier_confirmed=bool(sched.ops_tier_confirmed),
        ops_confirmed_by_name=str(snap["ops_confirmed_by_name"]) if snap.get("ops_confirmed_by_name") else None,
        ops_confirmed_at=str(snap["ops_confirmed_at"]) if snap.get("ops_confirmed_at") else None,
        version=sched.version,
        updated_at=to_shanghai_iso(sched.updated_at),
    )


def build_live_tier_template_xlsx() -> bytes:
    """Generate zero-cost `.xlsx` post-show live sales tiering template (`REQ-045`)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "LivePostShowTierTemplate"
    ws.append(
        [
            "schedule_code",
            "spu_code",
            "post_live_net_sold_qty",
            "gross_sold_qty",
            "refund_qty",
            "gmv_amt",
            "impressions_cnt",
            "clicks_cnt",
            "manual_override_tier",
            "override_reason",
        ]
    )
    ws.append(["LIVE-DY-20261225-PM", "SPU-2026AW-088", 112, 128, 16, "145488.00", 86000, 5200, "", ""])
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


async def list_live_sales_tiers(
    session: AsyncSession,
    *,
    schedule_code: str | None = None,
    spu_code: str | None = None,
    tier_label: str | None = None,
    confirmed_only: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedData[LiveSalesTierItem]:
    """List live schedule items with their post-show sales tiering & ops confirmation status."""
    stmt = (
        select(ProdLiveScheduleItem, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
        .join(ProdSpuMaster, ProdLiveScheduleItem.spu_id == ProdSpuMaster.id)
        .where(ProdLiveScheduleItem.is_deleted.is_(False))
    )
    if schedule_code and schedule_code.strip():
        stmt = stmt.where(ProdLiveScheduleItem.schedule_code == schedule_code.strip().upper())
    if spu_code and spu_code.strip():
        stmt = stmt.where(ProdSpuMaster.spu_code == spu_code.strip().upper())
    if tier_label and tier_label.strip():
        norm_t = normalize_sales_tier_label(tier_label)
        if norm_t is not None:
            stmt = stmt.where(ProdLiveScheduleItem.sales_tier_label == norm_t)
    if confirmed_only:
        stmt = stmt.where(ProdLiveScheduleItem.ops_tier_confirmed.is_(True))

    rows = (
        await session.execute(
            stmt.order_by(ProdLiveScheduleItem.live_start_at.desc(), ProdLiveScheduleItem.id.desc())
        )
    ).all()
    items = [_schedule_row_to_tier_dto(sched, str(code), str(name)) for sched, code, name in rows]
    total = len(items)
    sliced = items[(page - 1) * page_size : page * page_size]
    return PaginatedData[LiveSalesTierItem](
        total=total,
        page=page,
        page_size=page_size,
        records=sliced,
    )


async def process_live_sales_tiers(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    items: list[LiveSalesTierInput],
    confirm_ops_tier: bool = False,
    default_schedule_code: str | None = None,
    default_spu_code: str | None = None,
    default_version: int | None = None,
    client_ip: str = "",
    now: datetime | None = None,
) -> tuple[list[LiveSalesTierItem], int | None]:
    """Import/update live post-show sales tiering & optionally execute online Ops confirmation."""
    current = _to_shanghai(now)

    if confirm_ops_tier and not _is_ops_tier_confirmer(user_ctx):
        await record_security_audit(
            session,
            action_code="RBAC_FORBIDDEN",
            entity_type="prod_live_schedule_item",
            entity_id=default_schedule_code or default_spu_code or "LIVE_TIER_CONFIRM",
            user_ctx=user_ctx,
            detail={
                "reason": "ops_tier_confirmation_requires_ops_or_gm",
                "actual_roles": list(user_ctx.roles),
                "dept_code": user_ctx.dept_code,
            },
            client_ip=client_ip,
        )
        raise BizError(
            ErrorCode.RBAC_FORBIDDEN,
            "仅渠道/直播运营(ROLE_OPS_CHANNEL/运营主管)或总经理可执行播后销售分层在线确认一致",
        )

    effective_inputs = list(items)
    if not effective_inputs and (default_schedule_code or default_spu_code):
        effective_inputs.append(
            LiveSalesTierInput(
                schedule_code=default_schedule_code,
                spu_code=default_spu_code,
                version=default_version,
            )
        )
    if not effective_inputs:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "LIVE_TIER 步骤至少须提供 1 条直播场次商品明细")

    result_dtos: list[LiveSalesTierItem] = []
    audit_entries: list[dict[str, Any]] = []

    for inp in effective_inputs:
        sched_code = (inp.schedule_code or default_schedule_code or "").strip().upper()
        spu_code_in = (inp.spu_code or default_spu_code or "").strip().upper()

        row: Any = None
        if inp.schedule_id is not None:
            row = (
                await session.execute(
                    select(ProdLiveScheduleItem, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
                    .join(ProdSpuMaster, ProdLiveScheduleItem.spu_id == ProdSpuMaster.id)
                    .where(
                        ProdLiveScheduleItem.id == inp.schedule_id,
                        ProdLiveScheduleItem.is_deleted.is_(False),
                    )
                )
            ).first()
        elif sched_code and spu_code_in:
            row = (
                await session.execute(
                    select(ProdLiveScheduleItem, ProdSpuMaster.spu_code, ProdSpuMaster.spu_name)
                    .join(ProdSpuMaster, ProdLiveScheduleItem.spu_id == ProdSpuMaster.id)
                    .where(
                        ProdLiveScheduleItem.schedule_code == sched_code,
                        ProdSpuMaster.spu_code == spu_code_in,
                        ProdLiveScheduleItem.is_deleted.is_(False),
                    )
                )
            ).first()
        else:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                "每条播后分层记录必须提供 schedule_id 或 (schedule_code + spu_code)",
            )

        if row is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"未找到对应直播排期记录({sched_code or inp.schedule_id} / {spu_code_in})",
                http_status=404,
            )

        sched: ProdLiveScheduleItem = row[0]
        spu_code_str = str(row[1])
        spu_name_str = str(row[2])

        expected_ver = inp.version if inp.version is not None else default_version
        if expected_ver is not None:
            assert_version_match(
                sched,
                expected_ver,
                entity_type="prod_live_schedule_item",
                entity_id=f"{sched.schedule_code}:{spu_code_str}",
            )
        else:
            expected_ver = sched.version

        manual_override: SalesTierLabel | None = None
        if inp.manual_override_tier is not None and inp.manual_override_tier.strip():
            manual_override = normalize_sales_tier_label(inp.manual_override_tier)
            if manual_override is None:
                raise BizError(
                    ErrorCode.INVALID_PARAM_OR_ENUM,
                    f"非法分层标签: {inp.manual_override_tier}（允许 HOT_EXPLOSIVE/FAST_MOVING/NORMAL/SLOW_MOVING）",
                )

        existing_cc = dict(sched.consistency_check_json or {})
        existing_snap = (
            dict(existing_cc["post_live_tier_snapshot"])
            if isinstance(existing_cc.get("post_live_tier_snapshot"), dict)
            else {}
        )

        net_qty = (
            inp.post_live_net_sold_qty
            if inp.post_live_net_sold_qty is not None
            else (sched.post_live_net_sold_qty if sched.post_live_net_sold_qty is not None else 0)
        )
        if confirm_ops_tier and inp.post_live_net_sold_qty is None and sched.post_live_net_sold_qty is None:
            raise BizError(
                ErrorCode.INVALID_PARAM_OR_ENUM,
                f"款号 {spu_code_str} 尚未录入播后净销件数，无法确认分层一致",
            )

        gross_in = (
            inp.gross_sold_qty
            if inp.gross_sold_qty is not None
            else (int(existing_snap["gross_sold_qty"]) if existing_snap.get("gross_sold_qty") is not None else None)
        )
        refund_in = (
            inp.refund_qty
            if inp.post_live_net_sold_qty is not None or inp.refund_qty > 0
            else int(existing_snap.get("refund_qty") or 0)
        )

        tier_out = calc_live_sales_tier(
            net_sold_qty=net_qty,
            planned_stock_qty=sched.planned_stock_qty,
            gross_sold_qty=gross_in,
            refund_qty=refund_in,
            manual_override_tier=manual_override,
        )

        # Preserve prior manual override during pure ops confirmation if none supplied in request
        effective_tier = tier_out.effective_tier
        has_disc = tier_out.has_tier_discrepancy
        override_reason = inp.override_reason.strip() or str(existing_snap.get("override_reason") or "")
        if confirm_ops_tier and manual_override is None and sched.sales_tier_label:
            prev_tier = normalize_sales_tier_label(sched.sales_tier_label)
            if prev_tier is not None:
                effective_tier = prev_tier
                has_disc = prev_tier != tier_out.ai_suggested_tier

        new_snap: dict[str, Any] = {
            **existing_snap,
            "gross_sold_qty": tier_out.gross_sold_qty,
            "refund_qty": tier_out.refund_qty,
            "gmv_amt": str(q2(inp.gmv_amt))
            if inp.gmv_amt > Decimal("0.00")
            else str(existing_snap.get("gmv_amt") or "0.00"),
            "impressions_cnt": inp.impressions_cnt
            if inp.impressions_cnt > 0
            else int(existing_snap.get("impressions_cnt") or 0),
            "clicks_cnt": inp.clicks_cnt if inp.clicks_cnt > 0 else int(existing_snap.get("clicks_cnt") or 0),
            "sell_through_rate_pct": (
                str(tier_out.sell_through_rate_pct) if tier_out.sell_through_rate_pct is not None else None
            ),
            "return_rate_pct": str(tier_out.return_rate_pct) if tier_out.return_rate_pct is not None else None,
            "ai_suggested_tier": tier_out.ai_suggested_tier,
            "has_tier_discrepancy": has_disc,
            "override_reason": override_reason,
        }
        new_confirmed = bool(sched.ops_tier_confirmed)
        if confirm_ops_tier:
            new_confirmed = True
            new_snap["ops_confirmed_by_id"] = user_ctx.user_id
            new_snap["ops_confirmed_by_name"] = user_ctx.real_name
            new_snap["ops_confirmed_at"] = to_shanghai_iso(current)
        elif inp.post_live_net_sold_qty is not None or manual_override is not None:
            # Re-importing sales figures or overriding tier resets confirmation until ops confirms again
            new_confirmed = False

        existing_cc["post_live_tier_snapshot"] = new_snap
        before_snap = serialize_audit_snapshot(sched)
        updated = await update_with_version(
            session,
            ProdLiveScheduleItem,
            entity_id=sched.id,
            expected_version=expected_ver,
            values={
                "post_live_net_sold_qty": net_qty,
                "sales_tier_label": effective_tier,
                "ops_tier_confirmed": new_confirmed,
                "consistency_check_json": existing_cc,
            },
            updated_by=user_ctx.user_id,
        )
        assert updated is not None
        result_dtos.append(_schedule_row_to_tier_dto(updated, spu_code_str, spu_name_str))
        audit_entries.append(
            {
                "schedule_id": updated.id,
                "schedule_code": updated.schedule_code,
                "spu_code": spu_code_str,
                "before_tier": before_snap.get("sales_tier_label"),
                "after_tier": effective_tier,
                "net_sold_qty": net_qty,
                "ops_tier_confirmed": new_confirmed,
            }
        )

    action_code = "LIVE_TIER_OPS_CONFIRM" if confirm_ops_tier else "LIVE_TIER_IMPORT_TAG"
    audit_row = await write_audit_log(
        session,
        module_code="M05_PROCUREMENT",
        action_code=action_code,
        entity_type="prod_live_schedule_item",
        entity_id=result_dtos[0].schedule_code if result_dtos else "LIVE_TIER",
        before_snapshot={},
        after_snapshot={"items": audit_entries, "confirm_ops_tier": confirm_ops_tier},
        user_ctx=user_ctx,
        client_ip=client_ip,
        flush=True,
    )
    await session.commit()
    return result_dtos, audit_row.id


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
            f"无法解析播后销售模板（支持标准 .xlsx / .csv）: {type(exc).__name__}",
        ) from exc


async def import_live_tiers_excel(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    file_bytes: bytes,
    filename: str,
    default_schedule_code: str | None = None,
    client_ip: str = "",
    now: datetime | None = None,
) -> LiveSalesTierBatchResponse:
    """Parse `.xlsx`/`.csv` post-show live sales sheet returning row-level `ExcelRowError[]`."""
    current = _to_shanghai(now)
    all_rows = _read_tabular_rows(file_bytes, filename)
    if len(all_rows) < 2:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "播后销售模板至少须包含表头与 1 行数据")

    raw_headers = [str(c).strip() if c is not None else "" for c in all_rows[0]]
    col_map: dict[str, int] = {}
    for idx, hdr in enumerate(raw_headers):
        canon = _LIVE_TIER_HEADER_ALIASES.get(hdr.lower()) or _LIVE_TIER_HEADER_ALIASES.get(hdr)
        if canon:
            col_map[canon] = idx

    required = ["spu_code", "post_live_net_sold_qty"]
    if not default_schedule_code:
        required.insert(0, "schedule_code")
    missing = [c for c in required if c not in col_map]
    if missing:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"播后销售模板缺少必需列: {', '.join(missing)}",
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
    parsed: list[LiveSalesTierInput] = []

    def _cell(row: list[Any], key: str) -> Any:
        pos = col_map.get(key)
        return row[pos] if (pos is not None and pos < len(row)) else None

    def _int_val(row_idx: int, row: list[Any], key: str, *, required_field: bool = False) -> int:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            if required_field:
                errors.append(
                    ExcelRowError(row_index=row_idx, column_name=key, raw_value="", error_msg=f"{key} 不能为空")
                )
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

    def _dec_val(row_idx: int, row: list[Any], key: str) -> Decimal:
        raw = _cell(row, key)
        if raw is None or str(raw).strip() == "":
            return Decimal("0.00")
        try:
            v = Decimal(str(raw).strip().replace(",", ""))
            if v < Decimal("0"):
                raise ValueError("negative")
            return q2(v)
        except (InvalidOperation, ValueError):
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name=key,
                    raw_value=str(raw),
                    error_msg=f"{key} 必须为非负金额",
                )
            )
            return Decimal("0.00")

    for row_idx, row in enumerate(all_rows[1:], start=2):
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        sc = str(_cell(row, "schedule_code") or default_schedule_code or "").strip().upper()
        spu_c = str(_cell(row, "spu_code") or "").strip().upper()
        if not sc:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="schedule_code",
                    raw_value="",
                    error_msg="场次编码不能为空",
                )
            )
            continue
        if len(spu_c) < 6:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=spu_c,
                    error_msg="款号格式非法(长度须≥6)",
                )
            )
            continue

        net_q = _int_val(row_idx, row, "post_live_net_sold_qty", required_field=True)
        gross_raw = _cell(row, "gross_sold_qty")
        gross_q = _int_val(row_idx, row, "gross_sold_qty") if gross_raw not in (None, "") else None
        ref_q = _int_val(row_idx, row, "refund_qty")
        gmv_v = _dec_val(row_idx, row, "gmv_amt")
        imp_v = _int_val(row_idx, row, "impressions_cnt")
        clk_v = _int_val(row_idx, row, "clicks_cnt")
        if clk_v > imp_v:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="clicks_cnt",
                    raw_value=str(clk_v),
                    error_msg=f"点击量({clk_v})不得大于曝光量({imp_v})",
                )
            )

        raw_override = str(_cell(row, "manual_override_tier") or "").strip()
        norm_override: str | None = None
        if raw_override:
            resolved_t = normalize_sales_tier_label(raw_override)
            if resolved_t is None:
                errors.append(
                    ExcelRowError(
                        row_index=row_idx,
                        column_name="manual_override_tier",
                        raw_value=raw_override,
                        error_msg="分层标签仅支持 爆款/热销款/平销观察款/滞销款 或标准英文枚举",
                    )
                )
            else:
                norm_override = resolved_t

        # Verify target (schedule_code, spu_code) exists in live schedule table
        exists = (
            await session.execute(
                select(ProdLiveScheduleItem.id)
                .join(ProdSpuMaster, ProdLiveScheduleItem.spu_id == ProdSpuMaster.id)
                .where(
                    ProdLiveScheduleItem.schedule_code == sc,
                    ProdSpuMaster.spu_code == spu_c,
                    ProdLiveScheduleItem.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if exists is None:
            errors.append(
                ExcelRowError(
                    row_index=row_idx,
                    column_name="spu_code",
                    raw_value=f"{sc}/{spu_c}",
                    error_msg="该直播场次下未找到对应排期商品记录(请先完成直播排期提报)",
                )
            )
            continue

        parsed.append(
            LiveSalesTierInput(
                schedule_id=int(exists),
                schedule_code=sc,
                spu_code=spu_c,
                post_live_net_sold_qty=net_q,
                gross_sold_qty=gross_q,
                refund_qty=ref_q,
                gmv_amt=gmv_v,
                impressions_cnt=imp_v,
                clicks_cnt=clk_v,
                manual_override_tier=norm_override,
                override_reason=str(_cell(row, "override_reason") or "").strip(),
            )
        )

    if errors:
        raise BizError(
            ErrorCode.EXCEL_TEMPLATE_INVALID,
            f"播后销售模板导入存在 {len(errors)} 处校验错误",
            data={"errors": [e.model_dump() for e in errors]},
        )
    if not parsed:
        raise BizError(ErrorCode.EXCEL_TEMPLATE_INVALID, "导入文件未包含任何有效播后销售行")

    dtos, audit_id = await process_live_sales_tiers(
        session,
        user_ctx,
        items=parsed,
        confirm_ops_tier=False,
        default_schedule_code=default_schedule_code,
        client_ip=client_ip,
        now=current,
    )
    return LiveSalesTierBatchResponse(
        imported_count=len(dtos),
        confirmed_count=sum(1 for it in dtos if it.ops_tier_confirmed),
        items=dtos,
        audit_log_id=audit_id,
        operated_at=to_shanghai_iso(current),
    )


# =====================================================================
# REQ-048: Enriched Supplier Capacity Summary (Redline #4 compliant)
# =====================================================================


async def build_enriched_supplier_capacity_summary(
    session: AsyncSession,
    supplier: SupSupplierProfile,
    *,
    spu_id: int | None = None,
    projected_add_qty: int = 0,
    now: datetime | None = None,
) -> SupplierCapacitySummary:
    """Aggregate supplier profile capacity, live schedule capacity/demand, in-transit POs & 90d KPI."""
    current = _to_shanghai(now)
    cutoff_90d = current - timedelta(days=90)

    # 1. Active in-transit PO load — strictly ELIGIBLE_IN_TRANSIT_PO_STATUSES (excludes RISK_INTERCEPTED!)
    active_qty = (
        await session.execute(
            select(func.coalesce(func.sum(ProcPurchaseOrder.manual_total_order_qty), 0)).where(
                ProcPurchaseOrder.supplier_id == supplier.id,
                ProcPurchaseOrder.is_deleted.is_(False),
                ProcPurchaseOrder.po_status.in_(ELIGIBLE_IN_TRANSIT_PO_STATUSES),
            )
        )
    ).scalar_one()
    in_transit = int(active_qty or 0)

    # 2. Live schedule capacity & planned stock demand (for target SPU or SPUs produced by this supplier)
    live_spu_ids: list[int] = []
    if spu_id is not None:
        live_spu_ids = [spu_id]
    else:
        po_spu_ids = (
            await session.execute(
                select(ProcPurchaseOrder.spu_id)
                .where(
                    ProcPurchaseOrder.supplier_id == supplier.id,
                    ProcPurchaseOrder.is_deleted.is_(False),
                )
                .distinct()
            )
        ).scalars().all()
        live_spu_ids = [int(sid) for sid in po_spu_ids]

    live_weekly_cap: int | None = None
    active_live_planned = 0
    if live_spu_ids:
        live_rows = (
            await session.execute(
                select(ProdLiveScheduleItem)
                .where(
                    ProdLiveScheduleItem.spu_id.in_(live_spu_ids),
                    ProdLiveScheduleItem.is_deleted.is_(False),
                )
                .order_by(ProdLiveScheduleItem.live_start_at.desc(), ProdLiveScheduleItem.id.desc())
            )
        ).scalars().all()
        for lr in live_rows:
            if live_weekly_cap is None and lr.supplier_weekly_capacity is not None and lr.supplier_weekly_capacity > 0:
                live_weekly_cap = int(lr.supplier_weekly_capacity)
            # Upcoming or un-settled live sessions count toward planned live demand
            if lr.planned_stock_qty and lr.planned_stock_qty > 0 and lr.post_live_net_sold_qty is None:
                active_live_planned += int(lr.planned_stock_qty)

    profile_cap = max(int(supplier.weekly_capacity_qty or 0), 0)
    if profile_cap > 0 and live_weekly_cap is not None and live_weekly_cap > 0:
        cap_source: CapacitySourceLabel = "BOTH"
        effective_cap = profile_cap
    elif profile_cap > 0:
        cap_source = "SUPPLIER_PROFILE"
        effective_cap = profile_cap
    elif live_weekly_cap is not None and live_weekly_cap > 0:
        cap_source = "LIVE_SCHEDULE"
        effective_cap = live_weekly_cap
    else:
        cap_source = "MISSING"
        effective_cap = 0

    projected = in_transit + max(int(projected_add_qty), 0)
    util_pct = calc_capacity_utilization_pct(projected, effective_cap)
    overload = effective_cap > 0 and projected > effective_cap

    # 3. Recent 90-day on-time delivery rate & quality/fulfillment incident count
    recent_pos = (
        await session.execute(
            select(ProcPurchaseOrder.promised_delivery_date, ProcPurchaseOrder.latest_eta_date).where(
                ProcPurchaseOrder.supplier_id == supplier.id,
                ProcPurchaseOrder.is_deleted.is_(False),
                ProcPurchaseOrder.created_at >= cutoff_90d,
                ProcPurchaseOrder.po_status.in_(("ORDERED", "PARTIAL_INBOUND", "COMPLETED")),
            )
        )
    ).all()
    on_time_rate: str | None = None
    if recent_pos:
        on_time_cnt = sum(1 for promised, eta in recent_pos if eta <= promised)
        on_time_rate = str(q2((Decimal(on_time_cnt) / Decimal(len(recent_pos))) * Decimal("100")))

    incident_cnt = int(
        (
            await session.execute(
                select(func.count(SupFulfillmentIncident.id)).where(
                    SupFulfillmentIncident.supplier_id == supplier.id,
                    SupFulfillmentIncident.is_deleted.is_(False),
                    SupFulfillmentIncident.created_at >= cutoff_90d,
                )
            )
        ).scalar_one()
        or 0
    )

    return SupplierCapacitySummary(
        supplier_id=supplier.id,
        supplier_code=supplier.supplier_code,
        supplier_name=supplier.supplier_name,
        profile_status=supplier.profile_status,
        standard_lead_days=supplier.standard_lead_days,
        weekly_capacity_qty=profile_cap,
        live_schedule_weekly_capacity=live_weekly_cap,
        effective_weekly_capacity_qty=effective_cap,
        capacity_source_label=cap_source,
        missing_capacity_warning=(effective_cap <= 0),
        active_live_planned_qty=active_live_planned,
        active_in_transit_qty=in_transit,
        projected_load_qty=projected,
        utilization_rate_pct=str(util_pct) if util_pct is not None else None,
        capacity_overload_warning=overload,
        recent_90d_on_time_rate_pct=on_time_rate,
        recent_90d_quality_incident_cnt=incident_cnt,
        settlement_terms_json=dict(supplier.settlement_terms_json or {}),
    )


async def get_supplier_capacity_summary_by_id(
    session: AsyncSession,
    supplier_id: int,
    *,
    spu_code: str | None = None,
    projected_add_qty: int = 0,
    now: datetime | None = None,
) -> SupplierCapacitySummary:
    """Resolve supplier + optional SPU and return enriched REQ-048 capacity summary."""
    supplier = (
        await session.execute(
            select(SupSupplierProfile).where(
                SupSupplierProfile.id == supplier_id,
                SupSupplierProfile.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if supplier is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"供应商档案不存在: {supplier_id}", http_status=404)

    spu_id: int | None = None
    if spu_code and spu_code.strip():
        spu_id = (
            await session.execute(
                select(ProdSpuMaster.id).where(
                    ProdSpuMaster.spu_code == spu_code.strip().upper(),
                    ProdSpuMaster.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()

    return await build_enriched_supplier_capacity_summary(
        session,
        supplier,
        spu_id=spu_id,
        projected_add_qty=projected_add_qty,
        now=now,
    )


# =====================================================================
# REQ-049: Same-SPU Historical & 180-Day Category P50 Price Compare
# =====================================================================


async def compute_spu_price_compare(
    session: AsyncSession,
    spu: ProdSpuMaster,
    *,
    supplier: SupSupplierProfile | None = None,
    unit_cost_price: Decimal | None = None,
    explicit_hist_cost: Decimal | None = None,
    explicit_cat_p50: Decimal | None = None,
    coop_mode_snapshot: str = "",
    max_over_hist_pct: Decimal | None = None,
    max_over_cat_avg_pct: Decimal | None = None,
    now: datetime | None = None,
) -> tuple[PriceCompareOutcome, PriceCompareSummary]:
    """Resolve same-SPU historical cost & 180d same-category P50 median and evaluate CHK-044."""
    current = _to_shanghai(now)
    cutoff_180d = current - timedelta(days=180)

    if max_over_hist_pct is None or max_over_cat_avg_pct is None:
        chk044 = await RuleLoader.get_rule(session, "CHK-044")
        hist_lim = (
            chk044.get_decimal("max_over_hist_pct", DEFAULT_MAX_OVER_HIST_PCT)
            if chk044
            else DEFAULT_MAX_OVER_HIST_PCT
        )
        cat_lim = (
            chk044.get_decimal("max_over_cat_avg_pct", DEFAULT_MAX_OVER_CAT_AVG_PCT)
            if chk044
            else DEFAULT_MAX_OVER_CAT_AVG_PCT
        )
    else:
        hist_lim = max_over_hist_pct
        cat_lim = max_over_cat_avg_pct

    # 1. Same-SPU historical PO unit cost prices
    spu_hist_prices = list(
        (
            await session.execute(
                select(ProcPurchaseOrder.unit_cost_price)
                .where(
                    ProcPurchaseOrder.spu_id == spu.id,
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProcPurchaseOrder.po_status.not_in(("CANCELLED", "CALC_DRAFT")),
                )
                .order_by(ProcPurchaseOrder.created_at.desc(), ProcPurchaseOrder.id.desc())
            )
        ).scalars().all()
    )
    hist_decimals = [Decimal(str(p)) for p in spu_hist_prices if p is not None and Decimal(str(p)) > Decimal("0")]
    hist_latest = (
        explicit_hist_cost
        if explicit_hist_cost is not None
        else (hist_decimals[0] if hist_decimals else None)
    )
    hist_min = min(hist_decimals) if hist_decimals else hist_latest
    hist_count = len(hist_decimals)

    # 2. 180-day same-secondary-category P50 median unit cost price
    cat_prefix = _secondary_category_prefix(spu.category_path)
    cat_prices: list[Decimal] = []
    if cat_prefix:
        raw_cat_prices = (
            await session.execute(
                select(ProcPurchaseOrder.unit_cost_price)
                .join(ProdSpuMaster, ProcPurchaseOrder.spu_id == ProdSpuMaster.id)
                .where(
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProdSpuMaster.is_deleted.is_(False),
                    ProcPurchaseOrder.created_at >= cutoff_180d,
                    ProcPurchaseOrder.po_status.not_in(("CANCELLED", "CALC_DRAFT")),
                    ProdSpuMaster.category_path.like(f"{cat_prefix}%"),
                )
            )
        ).scalars().all()
        cat_prices = [Decimal(str(p)) for p in raw_cat_prices if p is not None and Decimal(str(p)) > Decimal("0")]

    db_cat_p50 = calc_decimal_p50(cat_prices)
    effective_cat_p50 = explicit_cat_p50 if explicit_cat_p50 is not None else db_cat_p50

    default_coop = ""
    if supplier is not None and isinstance(supplier.settlement_terms_json, dict):
        default_coop = str(supplier.settlement_terms_json.get("mode") or "").strip()

    outcome = evaluate_price_compare(
        unit_cost_price=unit_cost_price,
        hist_latest_unit_cost_price=hist_latest,
        hist_min_unit_cost_price=hist_min,
        hist_sample_count=hist_count,
        category_p50_unit_cost_price=effective_cat_p50,
        category_p50_sample_count=len(cat_prices),
        coop_mode_snapshot=coop_mode_snapshot,
        supplier_default_coop_mode=default_coop,
        max_over_hist_pct=hist_lim,
        max_over_cat_avg_pct=cat_lim,
    )
    dto = PriceCompareSummary(
        unit_cost_price=str(outcome.unit_cost_price) if outcome.unit_cost_price is not None else None,
        hist_latest_unit_cost_price=(
            str(outcome.hist_latest_unit_cost_price) if outcome.hist_latest_unit_cost_price is not None else None
        ),
        hist_min_unit_cost_price=(
            str(outcome.hist_min_unit_cost_price) if outcome.hist_min_unit_cost_price is not None else None
        ),
        hist_sample_count=outcome.hist_sample_count,
        hist_price_diff_rate=(
            str(outcome.hist_price_diff_rate) if outcome.hist_price_diff_rate is not None else None
        ),
        category_p50_unit_cost_price=(
            str(outcome.category_p50_unit_cost_price) if outcome.category_p50_unit_cost_price is not None else None
        ),
        category_p50_sample_count=outcome.category_p50_sample_count,
        category_p50_diff_rate=(
            str(outcome.category_p50_diff_rate) if outcome.category_p50_diff_rate is not None else None
        ),
        max_over_hist_pct=str(outcome.max_over_hist_pct),
        max_over_cat_avg_pct=str(outcome.max_over_cat_avg_pct),
        is_price_high=outcome.is_price_high,
        triggers_chk044=outcome.is_price_high,
        coop_mode_snapshot=outcome.coop_mode_snapshot,
        supplier_default_coop_mode=outcome.supplier_default_coop_mode,
        coop_mode_matches_profile=outcome.coop_mode_matches_profile,
        suggest_major_change_dual_sign=outcome.suggest_major_change_dual_sign,
        price_reasons=list(outcome.price_reasons),
        negotiation_hints=list(outcome.negotiation_hints),
    )
    return outcome, dto


async def get_price_compare_preview(
    session: AsyncSession,
    *,
    spu_code: str,
    supplier_id: int | None = None,
    unit_cost_price: Decimal | None = None,
    coop_mode_snapshot: str = "",
    now: datetime | None = None,
) -> PriceCompareSummary:
    """Cost-authorized preview endpoint for PAGE-013 historical & 180d category P50 price compare."""
    norm_spu = spu_code.strip().upper()
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"商品 SPU 不存在: {norm_spu}", http_status=404)

    supplier: SupSupplierProfile | None = None
    if supplier_id is not None:
        supplier = (
            await session.execute(
                select(SupSupplierProfile).where(
                    SupSupplierProfile.id == supplier_id,
                    SupSupplierProfile.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()

    _, summary = await compute_spu_price_compare(
        session,
        spu,
        supplier=supplier,
        unit_cost_price=unit_cost_price,
        coop_mode_snapshot=coop_mode_snapshot,
        now=now,
    )
    return summary


# =====================================================================
# REQ-046: Reorder Forecast Range & 4-Factor Basis (`step="FORECAST"`)
# =====================================================================


async def run_reorder_forecast_step(
    session: AsyncSession,
    req: CalcAndSubmitPoRequest,
    *,
    llm_callable: LlmForecastCallable | None = None,
    now: datetime | None = None,
) -> CalcAndSubmitPoResponse:
    """API-030 `step="FORECAST"`: Conservative/Baseline/Optimistic interval, 4 bases & 10s AI rationale."""
    current = _to_shanghai(now)
    if not req.spu_code or not req.spu_code.strip():
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, "FORECAST 步骤必须指定有效的 spu_code")

    norm_spu = req.spu_code.strip().upper()
    spu = (
        await session.execute(
            select(ProdSpuMaster).where(
                ProdSpuMaster.spu_code == norm_spu,
                ProdSpuMaster.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if spu is None:
        raise BizError(ErrorCode.INVALID_PARAM_OR_ENUM, f"商品 SPU 不存在: {norm_spu}", http_status=404)

    supplier: SupSupplierProfile | None = None
    if req.supplier_id is not None:
        supplier = (
            await session.execute(
                select(SupSupplierProfile).where(
                    SupSupplierProfile.id == req.supplier_id,
                    SupSupplierProfile.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()

    spu_skus = (
        await session.execute(
            select(ProdSkuMaster).where(
                ProdSkuMaster.spu_id == spu.id,
                ProdSkuMaster.is_deleted.is_(False),
            )
        )
    ).scalars().all()

    sku_ratios: dict[str, Decimal] = {}
    for it in req.sku_items:
        code = it.sku_code.strip().upper()
        if it.hist_size_ratio is not None:
            sku_ratios[code] = it.hist_size_ratio
    if not sku_ratios:
        for s in spu_skus:
            sku_ratios[s.sku_code] = Decimal("1")

    lead_days = (
        req.three_factors.supplier_lead_days
        if req.three_factors.supplier_lead_days is not None
        else (supplier.standard_lead_days if supplier is not None else 7)
    )

    forecast_out = calc_reorder_forecast_range(
        first_day_net_sales=req.three_factors.first_day_net_sales,
        first_day_weight=req.three_factors.first_day_weight,
        daily_avg_net_sales=req.three_factors.daily_avg_net_sales,
        supplier_lead_days=lead_days,
        safety_stock_days=req.three_factors.safety_stock_days,
        growth_rate_pct=req.three_factors.growth_rate_pct,
        current_good_stock=req.three_factors.current_good_stock,
        in_transit_po_qty=req.three_factors.in_transit_po_qty,
        expected_return_qty=req.three_factors.expected_return_qty,
        moq_round_step=req.three_factors.moq_round_step,
        sku_ratios=sku_ratios,
        is_new_style_under_24h=req.is_new_style_under_24h,
        category_decay_factor=req.category_decay_factor,
        planned_live_sessions_7d=req.planned_live_sessions_7d,
        return_rate_pct=req.return_rate_pct,
    )

    rationale, degraded = await generate_reorder_forecast_rationale(
        spu_code=spu.spu_code,
        spu_name=spu.spu_name,
        forecast=forecast_out,
        llm_callable=llm_callable,
    )

    cap_summary: SupplierCapacitySummary | None = None
    if supplier is not None:
        cap_summary = await build_enriched_supplier_capacity_summary(
            session,
            supplier,
            spu_id=spu.id,
            projected_add_qty=forecast_out.baseline_qty,
            now=current,
        )

    base_total = max(forecast_out.baseline_qty, 1)
    line_dtos = [
        PoSkuLineItem(
            sku_code=code,
            ai_suggest_qty=qty,
            manual_qty=qty,
            hist_size_ratio=str(sku_ratios[code]) if code in sku_ratios else None,
            actual_size_share_pct=str(q2((Decimal(qty) / Decimal(base_total)) * Decimal("100"))),
        )
        for code, qty in sorted(forecast_out.baseline_calc.sku_suggest_map.items())
    ]

    latest_tier_row = (
        await session.execute(
            select(ProdLiveScheduleItem.sales_tier_label)
            .where(
                ProdLiveScheduleItem.spu_id == spu.id,
                ProdLiveScheduleItem.is_deleted.is_(False),
                ProdLiveScheduleItem.sales_tier_label.is_not(None),
            )
            .order_by(ProdLiveScheduleItem.updated_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    latest_tier = normalize_sales_tier_label(latest_tier_row)

    return CalcAndSubmitPoResponse(
        step="FORECAST",
        tier_label=latest_tier,
        forecast_range=ForecastRangeDto(
            low=forecast_out.conservative_qty,
            base=forecast_out.baseline_qty,
            high=forecast_out.optimistic_qty,
            conservative_qty=forecast_out.conservative_qty,
            baseline_qty=forecast_out.baseline_qty,
            optimistic_qty=forecast_out.optimistic_qty,
            is_new_style_analogy=forecast_out.is_new_style_analogy,
            analogy_note=forecast_out.analogy_note,
        ),
        forecast_basis_items=[
            ForecastBasisItem(
                factor_key=b.factor_key,
                label=b.label,
                value_display=b.value_display,
                detail=b.detail,
            )
            for b in forecast_out.basis_items
        ],
        ai_forecast_rationale=rationale,
        degraded_to_manual=degraded,
        ai_total_suggest_qty=forecast_out.baseline_qty,
        manual_total_order_qty=forecast_out.baseline_qty,
        formula_desc=forecast_out.baseline_calc.formula_desc,
        sku_order_lines=line_dtos,
        supplier_capacity=cap_summary,
        operated_at=to_shanghai_iso(current),
    )
