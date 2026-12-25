import http, { type ApiResponse } from './http'

export type CsActionType = 'GET_SPU_CARD'
export type CsChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type CsMatchedBy = 'EXACT_SPU_CODE' | 'SKU_CODE' | 'PLATFORM_ITEM_ID' | 'KEYWORD_MATCH'
export type CsStockStatus = 'IN_STOCK' | 'LOW_STOCK' | 'OUT_OF_STOCK'
export type CsScriptScope = 'SPU_SPECIFIC' | 'GENERAL'
export type CsSnippetScenario = 'COMPOSITION' | 'SIZE' | 'WASH_CARE' | 'SHIPPING_STOCK'

export interface CsAssistantActionRequest {
  action: CsActionType
  spu_code?: string | null
  keyword?: string | null
  channel_code?: CsChannelCode | null
  include_general_scripts?: boolean
}

export interface CsSpuSearchCandidate {
  spu_code: string
  spu_name: string
  standard_title: string
  category_path: string
  master_status: string
  default_ship_window: string
  promotion_paused: boolean
  total_sellable_qty: number
  has_stock: boolean
  matched_by: CsMatchedBy
}

export interface CsPriceRange {
  tag_min: string | null
  tag_max: string | null
  daily_min: string | null
  daily_max: string | null
}

export interface CsSkuStockItem {
  sku_code: string
  skc_color_code: string
  color_name: string
  size_code: string
  tag_orig_price: string
  daily_sell_price: string
  welfare_active: boolean
  welfare_price: string | null
  welfare_valid_until: string | null
  price_freeze_flag: boolean
  total_sellable_qty: number
  channel_sellable: Record<string, number>
  stock_status: CsStockStatus
}

export interface CsApprovedScriptItem {
  id: number
  entry_code: string
  entry_type: 'PRODUCT_QA' | 'CS_SCRIPT'
  scope: CsScriptScope
  issue_theme_tag: string
  approved_standard_text: string
  updated_at: string
}

export interface CsQuickReplySnippet {
  scenario_code: CsSnippetScenario
  scenario_label: string
  copy_text: string
  ready: boolean
}

export interface CsSpuParamCard {
  spu_code: string
  spu_name: string
  standard_title: string
  category_path: string
  skin_contact_type: string
  skin_contact_label: string
  origin_type: string
  origin_label: string
  craft_complexity_tag: string
  exec_standard: string
  safety_category: string
  safety_category_label: string
  hangtag_img_url: string | null
  default_ship_window: string
  ship_window_desc: string
  master_status: string
  promotion_paused: boolean
  compliance_verified: boolean
  fabric_composition_json: Array<Record<string, unknown>>
  fabric_composition_summary: string
  size_table_json: Record<string, unknown>
  available_colors: string[]
  available_sizes: string[]
  care_and_selling_json: Record<string, unknown>
  wash_care_instructions: string
  selling_points: string[]
  missing_experience_fields: string[]
  price_range: CsPriceRange
  total_sellable_qty: number
  channel_totals: Record<string, number>
  inventory_snapshot_available: boolean
  inventory_last_calc_at: string | null
  skus: CsSkuStockItem[]
  approved_scripts: CsApprovedScriptItem[]
  quick_reply_snippets: CsQuickReplySnippet[]
  version: number
  updated_at: string
}

export interface CsAssistantResponse {
  action: CsActionType
  api_id: string
  cache_hit: boolean
  query_ms: number
  matched_by: CsMatchedBy
  focus_channel: CsChannelCode | null
  candidate_spus: CsSpuSearchCandidate[]
  spu_param_card: CsSpuParamCard
  operated_at: string
}

export const CS_CHANNEL_OPTIONS: ReadonlyArray<{ value: '' | CsChannelCode; label: string }> = [
  { value: '', label: '全渠道' },
  { value: 'DOUYIN', label: '抖音' },
  { value: 'TMALL', label: '天猫' },
  { value: 'WECHAT_VIDEO', label: '视频号' },
  { value: 'XIAOHONGSHU', label: '小红书' },
]

export const CS_CHANNEL_LABELS: Readonly<Record<CsChannelCode, string>> = {
  DOUYIN: '抖音',
  TMALL: '天猫',
  WECHAT_VIDEO: '视频号',
  XIAOHONGSHU: '小红书',
}

/**
 * API-032 POST /api/v1/cs/assistant-and-qc-loop（V1.0 GET_SPU_CARD 秒查分支，只读无幂等键要求）
 */
export async function queryCsSpuCard(
  payload: Omit<CsAssistantActionRequest, 'action'> & { action?: CsActionType },
): Promise<CsAssistantResponse> {
  const response = await http.post<ApiResponse<CsAssistantResponse>>(
    '/v1/cs/assistant-and-qc-loop',
    {
      action: 'GET_SPU_CARD',
      ...payload,
    },
    {
      meta: {
        skipIdempotency: true,
      },
    },
  )
  return response.data.data
}

/**
 * PAGE-014 200ms 防抖候选款检索（GET /api/v1/cs/spu-cards/search）
 */
export async function searchCsSpuCandidates(
  keyword: string,
  limit = 10,
): Promise<CsSpuSearchCandidate[]> {
  const response = await http.get<ApiResponse<CsSpuSearchCandidate[]>>('/v1/cs/spu-cards/search', {
    params: {
      keyword: keyword.trim(),
      limit,
    },
  })
  return response.data.data
}

/**
 * 直链按款号读取一屏通参数卡（GET /api/v1/cs/spu-cards/{spu_code}）
 */
export async function getCsSpuCardByCode(
  spuCode: string,
  channelCode?: CsChannelCode | null,
  includeGeneralScripts = true,
): Promise<CsAssistantResponse> {
  const params: Record<string, unknown> = {
    include_general_scripts: includeGeneralScripts,
  }
  if (channelCode) {
    params.channel_code = channelCode
  }
  const response = await http.get<ApiResponse<CsAssistantResponse>>(
    `/v1/cs/spu-cards/${encodeURIComponent(spuCode.trim())}`,
    { params },
  )
  return response.data.data
}
