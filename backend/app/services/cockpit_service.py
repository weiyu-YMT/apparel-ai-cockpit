"""Business service for DEV-021 API-002: real-time 5-dept cockpit matrix & V1.0 operational strip.

Enforces:
- REQ-003 / RULE-004 / TC-003: Dynamically aggregates `cfg_check_rule_dict` across the exact 5
  business departments (`商品组`, `视觉组`, `运营组`, `采购组`, `客服组`), excluding disabled rules
  when `include_inactive=False` (baseline `27 + 30 + 3 = 60`, `high_risk_rule_cnt = 7`).
- Strict row-level `DataScope` via `apply_alert_ticket_scope(stmt, user_ctx)`: GM sees all 5
  departments globally; Dept Heads see own-department & routed active risk counters with
  `highlighted_dept_code = user_ctx.dept_code`.
- Zero cost fields exposed (`RULE-036`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.data_scope import apply_alert_ticket_scope
from app.core.logging import SHANGHAI_TZ
from app.core.security import RoleCode, UserContext
from app.models.channel import (
    OpsChannelInventorySnap,
    OpsPendingOrderAging,
    OpsReportAndKnowledge,
    OpsReviewCompetitorInsight,
)
from app.models.governance import CfgCheckRuleDict, GovAlertTicket
from app.models.procurement import ProcPurchaseOrder
from app.models.product import ProdSkuMaster, ProdSpuMaster
from app.rules.alert_engine import ACTIVE_TERMINAL_STATUSES
from app.schemas.cockpit import (
    AI_ASSIST_DISCLAIMER,
    CockpitBusinessStrip,
    CockpitDeptRow,
    CockpitOverviewResponse,
    CockpitScopeMode,
    CockpitSummaryCard,
    CockpitTotals,
)
from app.schemas.common import to_shanghai_iso
from app.services.alert_service import list_alerts

# Canonical 111.xlsx / TC-003 five-department display order
FIVE_DEPARTMENTS_ORDERED: tuple[tuple[str, str], ...] = (
    ("PROD", "商品组"),
    ("VISUAL", "视觉组"),
    ("OPS", "运营组"),
    ("PROC", "采购组"),
    ("CS", "客服组"),
)


def _to_shanghai(dt: datetime | None) -> datetime:
    if dt is None:
        return datetime.now(SHANGHAI_TZ)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHANGHAI_TZ)
    return dt.astimezone(SHANGHAI_TZ)


async def get_cockpit_dept_overview(
    session: AsyncSession,
    user_ctx: UserContext,
    *,
    include_inactive: bool = False,
    top_limit: int = 10,
    now: datetime | None = None,
) -> CockpitOverviewResponse:
    """API-002: Real-time 5-dept rule baseline + active alert matrix + V1.0 operational strip."""
    current = _to_shanghai(now)
    is_gm = RoleCode.ROLE_GM.value in user_ctx.roles
    scope_mode: CockpitScopeMode = "GLOBAL" if is_gm else "DEPT_SCOPED"
    highlighted_code = None if is_gm else user_ctx.dept_code

    # 1. Dynamic 60-rule baseline aggregation from `cfg_check_rule_dict`
    rule_stmt = select(
        CfgCheckRuleDict.dept_name,
        func.count(case((CfgCheckRuleDict.item_tier == "EMP_EXEC", 1))).label("emp_cnt"),
        func.count(case((CfgCheckRuleDict.item_tier == "MGMT_CHECK", 1))).label("chk_cnt"),
        func.count(case((CfgCheckRuleDict.item_tier == "GM_SUMMARY", 1))).label("gm_sum_cnt"),
        func.count(CfgCheckRuleDict.id).label("total_cnt"),
        func.count(
            case(
                (
                    (CfgCheckRuleDict.item_tier == "MGMT_CHECK")
                    & (CfgCheckRuleDict.severity_level == "HIGH"),
                    1,
                )
            )
        ).label("high_risk_rule_cnt"),
    ).where(CfgCheckRuleDict.is_deleted.is_(False))

    if not include_inactive:
        rule_stmt = rule_stmt.where(CfgCheckRuleDict.is_enabled.is_(True))

    rule_rows = (
        await session.execute(rule_stmt.group_by(CfgCheckRuleDict.dept_name))
    ).all()
    rules_by_dept: dict[str, tuple[int, int, int, int, int]] = {
        str(r.dept_name): (
            int(r.emp_cnt or 0),
            int(r.chk_cnt or 0),
            int(r.gm_sum_cnt or 0),
            int(r.total_cnt or 0),
            int(r.high_risk_rule_cnt or 0),
        )
        for r in rule_rows
    }

    # 2. Active alert counters strictly filtered via `apply_alert_ticket_scope`
    alert_stmt = select(
        GovAlertTicket.dept_name,
        func.count(case((GovAlertTicket.severity_level == "HIGH", 1))).label("red_cnt"),
        func.count(case((GovAlertTicket.severity_level == "MEDIUM", 1))).label("yellow_cnt"),
        func.count(case((GovAlertTicket.severity_level == "LOW", 1))).label("blue_cnt"),
        func.count(GovAlertTicket.id).label("active_total_cnt"),
        func.count(
            case(
                (
                    GovAlertTicket.is_overdue.is_(True)
                    | (GovAlertTicket.sla_deadline < current),
                    1,
                )
            )
        ).label("overdue_cnt"),
        func.count(case((GovAlertTicket.ticket_status == "PENDING_REVIEW", 1))).label(
            "pending_review_cnt"
        ),
    ).where(
        GovAlertTicket.is_deleted.is_(False),
        GovAlertTicket.ticket_status.not_in(ACTIVE_TERMINAL_STATUSES),
    )
    alert_stmt = apply_alert_ticket_scope(alert_stmt, user_ctx)
    alert_rows = (
        await session.execute(alert_stmt.group_by(GovAlertTicket.dept_name))
    ).all()
    alerts_by_dept: dict[str, tuple[int, int, int, int, int, int]] = {
        str(r.dept_name): (
            int(r.red_cnt or 0),
            int(r.yellow_cnt or 0),
            int(r.blue_cnt or 0),
            int(r.active_total_cnt or 0),
            int(r.overdue_cnt or 0),
            int(r.pending_review_cnt or 0),
        )
        for r in alert_rows
    }

    # 3. Assemble canonical 5-department matrix + exact totals
    matrix: list[CockpitDeptRow] = []
    tot_emp = tot_chk = tot_gm = tot_all = tot_high_rules = 0
    tot_red = tot_yel = tot_blu = tot_act = tot_ovd = tot_rev = 0

    for d_code, d_name in FIVE_DEPARTMENTS_ORDERED:
        emp_c, chk_c, gm_c, all_c, high_r = rules_by_dept.get(d_name, (0, 0, 0, 0, 0))
        red_c, yel_c, blu_c, act_c, ovd_c, rev_c = alerts_by_dept.get(d_name, (0, 0, 0, 0, 0, 0))
        matrix.append(
            CockpitDeptRow(
                dept_code=d_code,
                dept_name=d_name,
                is_highlighted=(highlighted_code == d_code),
                emp_cnt=emp_c,
                chk_cnt=chk_c,
                gm_sum_cnt=gm_c,
                total_cnt=all_c,
                high_risk_rule_cnt=high_r,
                active_red_cnt=red_c,
                active_yellow_cnt=yel_c,
                active_blue_cnt=blu_c,
                active_total_cnt=act_c,
                overdue_cnt=ovd_c,
                pending_review_cnt=rev_c,
            )
        )
        tot_emp += emp_c
        tot_chk += chk_c
        tot_gm += gm_c
        tot_all += all_c
        tot_high_rules += high_r
        tot_red += red_c
        tot_yel += yel_c
        tot_blu += blu_c
        tot_act += act_c
        tot_ovd += ovd_c
        tot_rev += rev_c

    totals = CockpitTotals(
        emp_cnt=tot_emp,
        chk_cnt=tot_chk,
        gm_sum_cnt=tot_gm,
        total_cnt=tot_all,
        high_risk_rule_cnt=tot_high_rules,
        active_red_cnt=tot_red,
        active_yellow_cnt=tot_yel,
        active_blue_cnt=tot_blu,
        active_total_cnt=tot_act,
        overdue_cnt=tot_ovd,
        pending_review_cnt=tot_rev,
    )

    # 4. Top priority active alerts (reuses API-003 sorting & DataScope 1:1)
    top_page = await list_alerts(
        session,
        user_ctx,
        active_only=True,
        page=1,
        page_size=top_limit,
    )

    # 5. Live V1.0 cross-module business strip + Zone 3 GM summary cards
    active_spu_cnt = int(
        (
            await session.execute(
                select(func.count(ProdSpuMaster.id)).where(
                    ProdSpuMaster.is_deleted.is_(False),
                    ProdSpuMaster.master_status == "VALIDATED_ACTIVE",
                )
            )
        ).scalar_one()
        or 0
    )
    risk_intercepted_po_cnt = int(
        (
            await session.execute(
                select(func.count(ProcPurchaseOrder.id)).where(
                    ProcPurchaseOrder.is_deleted.is_(False),
                    ProcPurchaseOrder.po_status == "RISK_INTERCEPTED",
                )
            )
        ).scalar_one()
        or 0
    )
    low_stock_sku_cnt = int(
        (
            await session.execute(
                select(func.count(OpsChannelInventorySnap.id))
                .join(ProdSkuMaster, OpsChannelInventorySnap.sku_id == ProdSkuMaster.id)
                .where(
                    OpsChannelInventorySnap.is_deleted.is_(False),
                    ProdSkuMaster.is_deleted.is_(False),
                    OpsChannelInventorySnap.raw_sellable_pool_qty < ProdSkuMaster.safety_stock_threshold,
                )
            )
        ).scalar_one()
        or 0
    )
    negative_pool_sku_cnt = int(
        (
            await session.execute(
                select(func.count(OpsChannelInventorySnap.id)).where(
                    OpsChannelInventorySnap.is_deleted.is_(False),
                    OpsChannelInventorySnap.raw_sellable_pool_qty < 0,
                )
            )
        ).scalar_one()
        or 0
    )
    near_or_overdue_order_cnt = int(
        (
            await session.execute(
                select(func.count(OpsPendingOrderAging.id)).where(
                    OpsPendingOrderAging.is_deleted.is_(False),
                    OpsPendingOrderAging.urge_status.in_(("NEAR_OVERDUE", "OVERDUE")),
                )
            )
        ).scalar_one()
        or 0
    )

    sum016_row = (
        await session.execute(
            select(CfgCheckRuleDict).where(
                CfgCheckRuleDict.rule_code == "SUM-016",
                CfgCheckRuleDict.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    sum016_params = (
        sum016_row.threshold_params_json
        if (sum016_row and isinstance(sum016_row.threshold_params_json, dict))
        else {}
    )
    roi_confirmed = bool(sum016_params.get("gm_confirmed") is True)
    raw_roi_val = sum016_params.get("roi_targets")
    raw_roi_t: dict[str, Any] = raw_roi_val if isinstance(raw_roi_val, dict) else {}
    t_qc = raw_roi_t.get("QIANCHUAN_CARD", 35)
    t_ztc = raw_roi_t.get("ZHITONGCHE", 15)
    t_yl = raw_roi_t.get("YINLI_MOFANG", 15)
    t_wx = raw_roi_t.get("WECHAT_HEAT", 15)

    latest_sales_doc = (
        await session.execute(
            select(OpsReportAndKnowledge)
            .where(
                OpsReportAndKnowledge.is_deleted.is_(False),
                OpsReportAndKnowledge.record_category == "SALES_SUMMARY",
            )
            .order_by(OpsReportAndKnowledge.updated_at.desc(), OpsReportAndKnowledge.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    sales_status_label = "四渠道日报/周报/月报口径对齐(含缺口追踪)"
    sales_badge_text = f"在售SPU {active_spu_cnt}款"
    if latest_sales_doc and isinstance(latest_sales_doc.structured_metrics_json, dict):
        sm = latest_sales_doc.structured_metrics_json
        net_str = str(sm.get("total_net_sales_amt") or "0.00")
        rate_str = sm.get("total_completion_rate")
        sales_status_label = f"最新周期 {latest_sales_doc.period_code} · 净销 ¥{net_str}"
        sales_badge_text = f"达成 {rate_str}%" if rate_str is not None else "无目标基准"

    latest_comp_doc = (
        await session.execute(
            select(OpsReviewCompetitorInsight)
            .where(
                OpsReviewCompetitorInsight.is_deleted.is_(False),
                OpsReviewCompetitorInsight.insight_type == "COMPETITOR_PERIOD_REPORT",
            )
            .order_by(
                OpsReviewCompetitorInsight.updated_at.desc(),
                OpsReviewCompetitorInsight.id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    comp_status_label = "JNBY / AP / 致知 / 麦檬 / moco"
    comp_badge_text = f"活跃红灯 {tot_red}单"
    if latest_comp_doc and isinstance(latest_comp_doc.benchmark_diff_json, dict):
        cov = latest_comp_doc.benchmark_diff_json.get("covered_shops") or []
        miss = latest_comp_doc.benchmark_diff_json.get("missing_shops") or []
        tot_wl = len(latest_comp_doc.benchmark_diff_json.get("whitelist_shops") or []) or 5
        comp_status_label = f"最新 {latest_comp_doc.period_code} · 已采集 {len(cov)}/{tot_wl} 家"
        comp_badge_text = (
            f"缺 {len(miss)} 家未采集" if len(miss) > 0 else "5家白名单已齐备"
        )

    gm_cards = [
        CockpitSummaryCard(
            card_key="sales_summary",
            rule_code="SUM-012",
            title="各渠道销售目标完成度与缺口",
            status_label=sales_status_label,
            badge_text=sales_badge_text,
            target_route="/reports?tab=sales",
        ),
        CockpitSummaryCard(
            card_key="competitor_monitor",
            rule_code="SUM-015",
            title="五大竞品旗舰店动态周/月报",
            status_label=comp_status_label,
            badge_text=comp_badge_text,
            target_route="/reports?tab=competitor",
        ),
        CockpitSummaryCard(
            card_key="ad_roi_funnel",
            rule_code="SUM-016",
            title="四渠道投放ROI目标与转化漏斗",
            status_label=f"千川{t_qc} / 直通车{t_ztc} / 引力魔方{t_yl} / 视频号{t_wx}",
            badge_text="已锁定目标" if roi_confirmed else "待总经理确认ROI目标",
            target_route="/reports?tab=ad-roi",
        ),
    ]

    return CockpitOverviewResponse(
        scope_mode=scope_mode,
        highlighted_dept_code=highlighted_code,
        include_inactive=include_inactive,
        matrix=matrix,
        totals=totals,
        top_priority_alerts=top_page.records,
        business_strip=CockpitBusinessStrip(
            active_spu_cnt=active_spu_cnt,
            risk_intercepted_po_cnt=risk_intercepted_po_cnt,
            low_stock_sku_cnt=low_stock_sku_cnt,
            negative_pool_sku_cnt=negative_pool_sku_cnt,
            near_or_overdue_order_cnt=near_or_overdue_order_cnt,
            gm_summary_cards=gm_cards,
        ),
        ai_disclaimer=AI_ASSIST_DISCLAIMER,
        refreshed_at=to_shanghai_iso(current),
    )
