import http, { type ApiResponse } from './http'
import type { AlertTicketItem } from './alerts'

export type CockpitScopeMode = 'GLOBAL' | 'DEPT_SCOPED'

export interface CockpitDeptRow {
  dept_code: string
  dept_name: string
  is_highlighted: boolean
  emp_cnt: number
  chk_cnt: number
  gm_sum_cnt: number
  total_cnt: number
  high_risk_rule_cnt: number
  active_red_cnt: number
  active_yellow_cnt: number
  active_blue_cnt: number
  active_total_cnt: number
  overdue_cnt: number
  pending_review_cnt: number
}

export interface CockpitTotals {
  emp_cnt: number
  chk_cnt: number
  gm_sum_cnt: number
  total_cnt: number
  high_risk_rule_cnt: number
  active_red_cnt: number
  active_yellow_cnt: number
  active_blue_cnt: number
  active_total_cnt: number
  overdue_cnt: number
  pending_review_cnt: number
}

export interface CockpitSummaryCard {
  card_key: string
  rule_code: string
  title: string
  status_label: string
  badge_text: string
  target_route: string
}

export interface CockpitBusinessStrip {
  active_spu_cnt: number
  risk_intercepted_po_cnt: number
  low_stock_sku_cnt: number
  negative_pool_sku_cnt: number
  near_or_overdue_order_cnt: number
  gm_summary_cards: CockpitSummaryCard[]
}

export interface CockpitOverviewResponse {
  api_id: string
  scope_mode: CockpitScopeMode
  highlighted_dept_code: string | null
  include_inactive: boolean
  matrix: CockpitDeptRow[]
  totals: CockpitTotals
  top_priority_alerts: AlertTicketItem[]
  business_strip: CockpitBusinessStrip
  ai_disclaimer: string
  refreshed_at: string
}

/**
 * API-002 GET /api/v1/cockpit/dept-overview
 * 实时聚合五部门 27+30+3=60 项基线矩阵、红黄蓝活跃工单统计与经营风险总览（0 成本敏感键）
 */
export async function getCockpitOverview(
  includeInactive = false,
  topLimit = 10,
): Promise<CockpitOverviewResponse> {
  const response = await http.get<ApiResponse<CockpitOverviewResponse>>(
    '/v1/cockpit/dept-overview',
    {
      params: {
        include_inactive: includeInactive,
        top_limit: topLimit,
      },
    },
  )
  return response.data.data
}
