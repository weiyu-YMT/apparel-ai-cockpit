"""Pydantic v2 DTOs for DEV-021 API-002 GM Cockpit 5-Dept Overview & Risk Aggregation.

All response models inherit `DesensitizedBaseModel` (`RULE-036`) and expose zero cost fields.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from app.core.desensitize import DesensitizedBaseModel
from app.schemas.alert import AlertTicketItem

CockpitScopeMode = Literal["GLOBAL", "DEPT_SCOPED"]

AI_ASSIST_DISCLAIMER = (
    "说明：AI仅做预检与提示，违规/价格/合规类判定权在平台与人工复核；本看板用于发现问题并派单闭环。"
)


class CockpitDeptRow(DesensitizedBaseModel):
    """Single department row in the 5-department baseline + active risk matrix (111.xlsx)."""

    dept_code: str
    dept_name: str
    is_highlighted: bool = False
    emp_cnt: int = 0
    chk_cnt: int = 0
    gm_sum_cnt: int = 0
    total_cnt: int = 0
    high_risk_rule_cnt: int = 0
    active_red_cnt: int = 0
    active_yellow_cnt: int = 0
    active_blue_cnt: int = 0
    active_total_cnt: int = 0
    overdue_cnt: int = 0
    pending_review_cnt: int = 0


class CockpitTotals(DesensitizedBaseModel):
    """Bottom-row aggregate totals across all 5 business departments (baseline 27+30+3=60, high=7)."""

    emp_cnt: int = 0
    chk_cnt: int = 0
    gm_sum_cnt: int = 0
    total_cnt: int = 0
    high_risk_rule_cnt: int = 0
    active_red_cnt: int = 0
    active_yellow_cnt: int = 0
    active_blue_cnt: int = 0
    active_total_cnt: int = 0
    overdue_cnt: int = 0
    pending_review_cnt: int = 0


class CockpitSummaryCard(DesensitizedBaseModel):
    """PAGE-001 Zone 3 GM summary report quick-entry card (SUM-012 / SUM-015 / SUM-016)."""

    card_key: str
    rule_code: str
    title: str
    status_label: str
    badge_text: str
    target_route: str


class CockpitBusinessStrip(DesensitizedBaseModel):
    """Live V1.0 cross-module operational risk strip + Zone 3 GM summary cards."""

    active_spu_cnt: int = 0
    risk_intercepted_po_cnt: int = 0
    low_stock_sku_cnt: int = 0
    negative_pool_sku_cnt: int = 0
    near_or_overdue_order_cnt: int = 0
    gm_summary_cards: list[CockpitSummaryCard] = Field(default_factory=list)


class CockpitOverviewResponse(DesensitizedBaseModel):
    """API-002 GET /api/v1/cockpit/dept-overview (and /overview alias) response data."""

    api_id: str = "API-002"
    scope_mode: CockpitScopeMode
    highlighted_dept_code: str | None = None
    include_inactive: bool = False
    matrix: list[CockpitDeptRow] = Field(default_factory=list)
    totals: CockpitTotals = Field(default_factory=CockpitTotals)
    top_priority_alerts: list[AlertTicketItem] = Field(default_factory=list)
    business_strip: CockpitBusinessStrip = Field(default_factory=CockpitBusinessStrip)
    ai_disclaimer: str = AI_ASSIST_DISCLAIMER
    refreshed_at: str
