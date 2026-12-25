import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type CsActionType =
  | 'GET_SPU_CARD'
  | 'IMAGE_SEARCH'
  | 'QA_ASK'
  | 'QA_DRAFT'
  | 'QA_PUBLISH'
  | 'COMPLAINT_POLISH'
  | 'SCRIPT_AUDIT'
  | 'IMPORT_DEFECT_TABLE'
  | 'SIGN_WAREHOUSE_WARN'
  | 'CLOSE_DEFECT_LOOP'
export type CsChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type CsMatchedBy = 'EXACT_SPU_CODE' | 'SKU_CODE' | 'PLATFORM_ITEM_ID' | 'KEYWORD_MATCH'
export type CsStockStatus = 'IN_STOCK' | 'LOW_STOCK' | 'OUT_OF_STOCK'
export type CsScriptScope = 'SPU_SPECIFIC' | 'GENERAL'
export type CsSnippetScenario = 'COMPOSITION' | 'SIZE' | 'WASH_CARE' | 'SHIPPING_STOCK'
export type CsScriptDisplayStage = 'PENDING_ANSWER' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED'
export type CsWarehouseSignStatus = 'NOT_REQUIRED' | 'UNSIGNED' | 'SIGNED_EXECUTING'
export type CsDefectApprovalStatus = 'DRAFT' | 'DUAL_LOOP_OPEN' | 'DUAL_LOOP_CLOSED'
export type CsMonthlyTrend = 'IMPROVED' | 'WORSENED' | 'UNCHANGED' | 'NEW_ISSUE'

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
  image_search_result?: CsImageSearchResponse | null
  top_matches?: CsImageSearchMatchItem[]
  degraded_to_manual?: boolean
  operated_at: string
}

// =====================================================================
// DEV-031: API-032 IMAGE_SEARCH (pgvector HNSW Local-Detail Search <=3s)
// =====================================================================

export type CsImageSalesStatus = 'ON_SALE' | 'PROMO_PAUSED' | 'OUT_OF_STOCK' | 'DRAFT'

export interface CsImageSearchMatchItem {
  rank: number
  spu_code: string
  spu_name: string
  standard_title: string
  category_name: string
  main_image_url: string | null
  matched_slice_type: string
  matched_slice_label: string
  similarity_score: string
  similarity_pct: string
  total_available_stock: number
  in_stock_qty: number
  channel_stocks: Record<CsChannelCode, number>
  stock_status: CsStockStatus
  sales_status: CsImageSalesStatus | string
  master_status: string
  promotion_paused: boolean
  default_ship_window: string
  is_low_confidence: boolean
}

export interface CsImageSearchResponse {
  api_id: string
  action: 'IMAGE_SEARCH'
  elapsed_ms: number
  sla_ms: number
  within_sla: boolean
  low_confidence_threshold: string
  low_confidence_warning: boolean
  manual_guidance_tip: string
  degraded_to_manual: boolean
  degraded_reason: string
  indexed_spu_count: number
  top_matches: CsImageSearchMatchItem[]
  operated_at: string
}

export interface CsImageSearchStatsResponse {
  indexed_spu_count: number
  indexed_vector_count: number
  embedding_dim: number
  index_type: string
  sla_ms: number
}

export interface CsImageIndexRequest {
  spu_code: string
  package_id?: number | null
  images?: Array<{
    slice_type: string
    slice_label?: string
    source_url?: string
    image_base64: string
  }>
  include_storage_assets?: boolean
}

// =====================================================================
// DEV-029: Mode B (REQ-014 QA, REQ-056 Scripts, REQ-057 CHK-036 Defects)
// =====================================================================

export interface CsPiiSummary {
  masked_phone_cnt?: number
  masked_id_cnt?: number
  masked_address_cnt?: number
  masked_wechat_cnt?: number
  masked_nick_cnt?: number
  [key: string]: number | undefined
}

export interface CsQaScriptItem {
  id: number
  entry_code: string
  entry_type: 'PRODUCT_QA' | 'CS_SCRIPT'
  spu_code?: string | null
  spu_name?: string | null
  issue_theme_tag: string
  question_text: string
  masked_complaint_excerpt: string
  ai_draft_text: string
  empathy_part: string
  explanation_part: string
  solution_part: string
  approved_standard_text?: string | null
  compliance_warnings: string[]
  pii_redaction_summary: CsPiiSummary
  approval_status: 'DRAFT' | 'APPROVED' | 'REJECTED'
  display_stage: CsScriptDisplayStage
  frontline_visible: boolean
  reject_reason: string
  degraded_to_manual: boolean
  created_by: number
  created_by_name: string
  version: number
  updated_at: string
}

export interface CsComplaintImportResponse {
  imported_cnt: number
  pii_redaction_summary: CsPiiSummary
  scripts: CsQaScriptItem[]
  degraded_to_manual: boolean
  audit_log_id: number | null
  operated_at: string
}

export interface CsDefectRowInput {
  spu_code: string
  sku_code?: string | null
  issue_theme_tag: string
  defect_qty: number
  shipped_qty: number
  prev_month_defect_rate?: string | number | null
  is_major_defect?: boolean
  supplier_batch_hint?: string | null
}

export interface CsDefectReviewItem {
  id: number
  entry_code: string
  spu_code: string
  spu_name: string
  review_month: string
  issue_theme_tag: string
  defect_qty: number
  shipped_qty: number
  curr_defect_rate_pct: string
  prev_defect_rate_pct?: string | null
  delta_pp?: string | null
  is_high_freq: boolean
  is_major_defect: boolean
  is_repeated_prev_month: boolean
  linked_standard_script_id?: number | null
  linked_script_code?: string | null
  linked_script_approved: boolean
  warehouse_warn_no?: string | null
  warehouse_sign_status: CsWarehouseSignStatus
  warehouse_signed_by_name?: string | null
  warehouse_signed_at?: string | null
  rework_plan: string
  chk036_ticket_no?: string | null
  cc_procurement_notified: boolean
  approval_status: CsDefectApprovalStatus
  dual_loop_ready: boolean
  missing_conditions: string[]
  version: number
  updated_at: string
}

export interface CsDefectImportResponse {
  imported_cnt: number
  high_freq_cnt: number
  chk036_tickets: string[]
  high_freq_defect_spus: CsDefectReviewItem[]
  operated_at: string
}

export interface CsDefectReviewListResponse {
  total: number
  page: number
  page_size: number
  summary: {
    total_cnt: number
    dual_loop_open_cnt: number
    dual_loop_closed_cnt: number
    unsigned_warn_cnt: number
  }
  records: CsDefectReviewItem[]
}

export interface CsMonthlyComparisonItem {
  id: number
  entry_code: string
  spu_code: string
  spu_name: string
  issue_theme_tag: string
  review_month: string
  defect_qty: number
  prev_month_defect_rate: string | null
  curr_defect_rate: string
  delta_pp: string | null
  trend: CsMonthlyTrend
  approval_status: CsDefectApprovalStatus
  warehouse_sign_status: CsWarehouseSignStatus
  linked_standard_script_id?: number | null
  chk036_ticket_no?: string | null
}

export interface CsMonthlyComparisonResponse {
  review_month: string
  prev_month: string
  summary: {
    spu_cnt: number
    improved_cnt: number
    worsened_cnt: number
    unchanged_cnt: number
    avg_curr_defect_rate_pct: string
    avg_prev_defect_rate_pct: string
    avg_delta_pp: string
  }
  items: CsMonthlyComparisonItem[]
  generated_at: string
}

export interface CsModeBActionRequest {
  action: Exclude<CsActionType, 'GET_SPU_CARD'>
  entry_id?: number | null
  spu_code?: string | null
  issue_theme_tag?: string | null
  question_text?: string | null
  raw_complaint_text?: string | null
  approved_standard_text?: string | null
  decision?: 'APPROVE' | 'REJECT' | null
  reject_reason?: string | null
  review_month?: string | null
  defect_rows?: CsDefectRowInput[]
  rework_plan?: string | null
  linked_script_id?: number | null
  close_note?: string | null
  version?: number | null
}

export interface CsModeBActionResponse {
  action: Exclude<CsActionType, 'GET_SPU_CARD'>
  api_id: string
  qa_item?: CsQaScriptItem | null
  script_item?: CsQaScriptItem | null
  defect_item?: CsDefectReviewItem | null
  defect_import_result?: CsDefectImportResponse | null
  pii_redaction_summary?: CsPiiSummary | null
  degraded_to_manual?: boolean
  audit_log_id?: number | null
  operated_at: string
}

export interface CsMutationOptions<T> {
  draftKey?: string
  onConflictResolved?: (data: T) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export interface DualLoopUnmetError {
  message: string
  missing_conditions: string[]
}

export interface ForbiddenWordsError {
  message: string
  forbidden_hits: string[]
}

export function extractDualLoopUnmetError(err: unknown): DualLoopUnmetError | null {
  if (!(err instanceof ApiBizError) || err.code !== BIZ_ERROR_CODES.DUAL_LOOP_CLOSE_UNMET) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const missing = Array.isArray(raw.missing_conditions)
    ? raw.missing_conditions.map(String)
    : []
  return { message: err.message, missing_conditions: missing }
}

export function extractCsSelfReviewError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN ? err.message : null
}

export function extractDefectMissingColsError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.DEFECT_TABLE_MISSING_COLS ? err.message : null
}

export function extractForbiddenWordsError(err: unknown): ForbiddenWordsError | null {
  if (!(err instanceof ApiBizError) || err.code !== BIZ_ERROR_CODES.INVALID_ENUM_FILTER) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const hits = Array.isArray(raw.forbidden_hits) ? raw.forbidden_hits.map(String) : []
  if (hits.length === 0 && !err.message.includes('绝对') && !err.message.includes('违禁')) {
    return null
  }
  return { message: err.message, forbidden_hits: hits }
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

// =====================================================================
// DEV-029 Mode B API Clients
// =====================================================================

export async function runCsModeBAction(
  payload: CsModeBActionRequest,
  options?: CsMutationOptions<CsModeBActionResponse>,
): Promise<CsModeBActionResponse> {
  const entryId = payload.entry_id
  const isDefectAction =
    payload.action === 'SIGN_WAREHOUSE_WARN' || payload.action === 'CLOSE_DEFECT_LOOP'
  const isScriptOrQaUpdate =
    payload.action === 'QA_PUBLISH' || payload.action === 'SCRIPT_AUDIT'

  const response = await http.post<ApiResponse<CsModeBActionResponse>>(
    '/v1/cs/assistant-and-qc-loop',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page014:${payload.action}:${entryId ?? payload.spu_code ?? 'new'}`,
        draftLabel: `客服协同与品控操作 ${payload.action}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: entryId ? `客服协同/品控单 #${entryId}` : undefined,
        fetchLatest:
          typeof entryId === 'number' && (isDefectAction || isScriptOrQaUpdate)
            ? async () => {
                if (isDefectAction) {
                  const res = await listCsDefectReviews({ page: 1, page_size: 100 })
                  const matched = res.records.find((r) => r.id === entryId)
                  return {
                    version: matched?.version ?? 1,
                    record: (matched ?? {}) as unknown as Record<string, unknown>,
                  }
                }
                const res = await listCsQaScripts({ page: 1, page_size: 100 })
                const matched = res.records.find((r) => r.id === entryId)
                return {
                  version: matched?.version ?? 1,
                  record: (matched ?? {}) as unknown as Record<string, unknown>,
                }
              }
            : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const env = res.data as ApiResponse<CsModeBActionResponse>
              if (env?.data) {
                options.onConflictResolved?.(env.data)
              }
            }
          : undefined,
        onConflictAdopted: options?.onConflictAdopted,
      },
    },
  )
  return response.data.data
}

export async function listCsQaScripts(
  query: PaginationQuery & {
    entry_type?: 'PRODUCT_QA' | 'CS_SCRIPT' | ''
    spu_code?: string
    approval_status?: 'DRAFT' | 'APPROVED' | 'REJECTED' | ''
    keyword?: string
  } = {},
): Promise<PaginatedData<CsQaScriptItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.entry_type) {
    params.entry_type = query.entry_type
  }
  if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query.approval_status) {
    params.approval_status = query.approval_status
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<PaginatedData<CsQaScriptItem>>>('/v1/cs/qa-scripts', {
    params,
  })
  return response.data.data
}

export async function downloadComplaintsTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/cs/complaints/template', { responseType: 'blob' })
  return response.data
}

export async function importComplaintsExcel(
  file: File,
  spuCode?: string,
): Promise<CsComplaintImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  if (spuCode && spuCode.trim()) {
    formData.append('spu_code', spuCode.trim())
  }
  const response = await http.post<ApiResponse<CsComplaintImportResponse>>(
    '/v1/cs/complaints/import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function downloadDefectsTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/cs/defects/template', { responseType: 'blob' })
  return response.data
}

export async function importDefectsExcel(
  file: File,
  reviewMonth?: string,
): Promise<CsDefectImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  if (reviewMonth && reviewMonth.trim()) {
    formData.append('review_month', reviewMonth.trim())
  }
  const response = await http.post<ApiResponse<CsDefectImportResponse>>(
    '/v1/cs/defects/import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function listCsDefectReviews(
  query: PaginationQuery & {
    review_month?: string
    spu_code?: string
    approval_status?: CsDefectApprovalStatus | ''
    warehouse_sign_status?: CsWarehouseSignStatus | ''
    keyword?: string
  } = {},
): Promise<CsDefectReviewListResponse> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.review_month && query.review_month.trim()) {
    params.review_month = query.review_month.trim()
  }
  if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query.approval_status) {
    params.approval_status = query.approval_status
  }
  if (query.warehouse_sign_status) {
    params.warehouse_sign_status = query.warehouse_sign_status
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<CsDefectReviewListResponse>>(
    '/v1/cs/defects/reviews',
    { params },
  )
  return response.data.data
}

export async function getCsMonthlyDefectComparison(
  query: { review_month?: string; spu_code?: string } = {},
): Promise<CsMonthlyComparisonResponse> {
  const params: Record<string, unknown> = {}
  if (query.review_month && query.review_month.trim()) {
    params.review_month = query.review_month.trim()
  }
  if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  const response = await http.get<ApiResponse<CsMonthlyComparisonResponse>>(
    '/v1/cs/defects/monthly-comparison',
    { params },
  )
  return response.data.data
}

export async function searchCsByImage(
  file: File,
  options: {
    top_k?: number
    channel_code?: CsChannelCode | null
    signal?: AbortSignal
  } = {},
): Promise<CsImageSearchResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('top_k', String(options.top_k ?? 5))
  if (options.channel_code) {
    formData.append('channel_code', options.channel_code)
  }
  const response = await http.post<ApiResponse<CsImageSearchResponse>>(
    '/v1/cs/image-search',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 15000,
      signal: options.signal,
      meta: { skipErrorToast: true },
    },
  )
  return response.data.data
}

export async function searchCsByImageBase64(payload: {
  image_base64: string
  top_k?: number
  channel_code?: CsChannelCode | null
  signal?: AbortSignal
}): Promise<CsImageSearchResponse> {
  const response = await http.post<ApiResponse<CsAssistantResponse>>(
    '/v1/cs/assistant-and-qc-loop',
    {
      action: 'IMAGE_SEARCH',
      image_base64: payload.image_base64,
      top_k: payload.top_k ?? 5,
      channel_code: payload.channel_code ?? null,
    },
    {
      timeout: 15000,
      signal: payload.signal,
      meta: { skipErrorToast: true },
    },
  )
  const data = response.data.data
  if (data.image_search_result) {
    return data.image_search_result
  }
  return {
    api_id: data.api_id || 'API-032',
    action: 'IMAGE_SEARCH',
    elapsed_ms: data.query_ms ?? 0,
    sla_ms: 3000,
    within_sla: (data.query_ms ?? 0) <= 3000,
    low_confidence_threshold: '0.6500',
    low_confidence_warning: (data.top_matches ?? []).length === 0,
    manual_guidance_tip: '',
    degraded_to_manual: Boolean(data.degraded_to_manual),
    degraded_reason: '',
    indexed_spu_count: 0,
    top_matches: data.top_matches ?? [],
    operated_at: data.operated_at,
  }
}

export async function getCsImageSearchStats(): Promise<CsImageSearchStatsResponse> {
  const response = await http.get<ApiResponse<CsImageSearchStatsResponse>>(
    '/v1/cs/image-search/stats',
    {
      meta: { skipErrorToast: true },
    },
  )
  return response.data.data
}

export async function indexCsVisualVectors(
  payload: CsImageIndexRequest,
): Promise<Record<string, unknown>> {
  const response = await http.post<ApiResponse<Record<string, unknown>>>(
    '/v1/cs/image-search/index',
    payload,
    { timeout: 30000 },
  )
  return response.data.data
}

export async function fetchCsAuthorizedPreviewBlobUrl(path: string): Promise<string | null> {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return null
  }
  const trimmed = path.trim()
  if (!trimmed) {
    return null
  }
  const relativePath = trimmed.startsWith('/api/') ? trimmed.slice(4) : trimmed
  const response = await http.get<Blob>(relativePath, {
    responseType: 'blob',
    meta: { skipErrorToast: true },
  })
  return response.data ? URL.createObjectURL(response.data) : null
}
