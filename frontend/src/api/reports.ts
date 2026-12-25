import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
} from './http'
import { extractExcelErrorsFromError, type ExcelRowError } from './products'

export type ReportPeriodType = 'DAILY' | 'WEEKLY' | 'MONTHLY'
export type CompetitorPeriodType = 'WEEKLY' | 'MONTHLY'
export type CompetitorCollectionStatus = 'COLLECTED' | 'NOT_COLLECTED'
export type CompetitorBrandCode = 'JNBY' | 'AP' | '致知' | '麦檬' | 'moco'
export type SalesChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'

export const COMPETITOR_WHITELIST: readonly {
  brand_code: CompetitorBrandCode
  shop_name: string
}[] = [
  { brand_code: 'JNBY', shop_name: 'JNBY官方旗舰店' },
  { brand_code: 'AP', shop_name: 'AP官方旗舰店' },
  { brand_code: '致知', shop_name: '致知服饰旗舰店' },
  { brand_code: '麦檬', shop_name: '麦檬官方旗舰店' },
  { brand_code: 'moco', shop_name: 'moco官方旗舰店' },
] as const
export type SalesStatusTag = 'EXCEEDED' | 'NORMAL' | 'WARNING' | 'CRITICAL' | 'NO_TARGET'
export type ReportDocStatus = 'DRAFT' | 'SUBMITTED' | 'PUBLISHED'

export type AdPlatformCode = 'QIANCHUAN_CARD' | 'ZHITONGCHE' | 'YINLI_MOFANG' | 'WECHAT_HEAT'
export type AdFunnelIssueTag =
  | 'HEALTHY'
  | 'ZERO_CONVERSION'
  | 'LOW_CTR_CREATIVE'
  | 'LOW_CVR_LANDING'
  | 'BELOW_ROI_TARGET'
  | 'NO_SPEND'
export type AdRoiAction = 'IMPORT_ANALYZE' | 'GM_CONFIRM_TARGETS' | 'PUBLISH_REPORT'

export const SALES_CHANNELS: readonly { code: SalesChannelCode; label: string }[] = [
  { code: 'DOUYIN', label: '抖音' },
  { code: 'TMALL', label: '天猫' },
  { code: 'WECHAT_VIDEO', label: '视频号' },
  { code: 'XIAOHONGSHU', label: '小红书' },
] as const

export const AD_PLATFORMS: readonly {
  code: AdPlatformCode
  label: string
  defaultTarget: string
}[] = [
  { code: 'QIANCHUAN_CARD', label: '千川商品卡', defaultTarget: '35.00' },
  { code: 'ZHITONGCHE', label: '直通车', defaultTarget: '15.00' },
  { code: 'YINLI_MOFANG', label: '引力魔方', defaultTarget: '15.00' },
  { code: 'WECHAT_HEAT', label: '视频号加热', defaultTarget: '15.00' },
] as const

// =========================================================================
// API-005: 渠道销售日报/周报/月报与业绩缺口汇总
// =========================================================================

export interface SalesRowInput {
  stat_date: string
  channel_code: SalesChannelCode
  target_sales_amt: string
  gross_gmv_amt: string
  refund_amt: string
}

export interface SalesReportUploadRequest {
  period_type: ReportPeriodType
  period_code: string
  rows: SalesRowInput[]
  publish?: boolean
  version?: number | null
}

export interface SalesChannelSummaryItem {
  channel_code: SalesChannelCode | string
  channel_label: string
  target_amt: string
  gross_gmv_amt: string
  refund_amt: string
  net_sales_amt: string
  completion_rate: string | null
  gap_amount: string
  excess_amount: string
  status_tag: SalesStatusTag | string
}

export interface SalesTrendPoint {
  stat_date: string
  net_sales_amt: string
  target_amt: string
  gap_amount: string
}

export interface SalesReportResponse {
  api_id: string
  report_id: number | null
  record_code: string | null
  period_type: ReportPeriodType
  period_code: string
  status: ReportDocStatus | string
  version: number
  summary_table: SalesChannelSummaryItem[]
  total_target_amt: string
  total_gross_gmv_amt: string
  total_refund_amt: string
  total_net_sales_amt: string
  total_completion_rate: string | null
  total_gap_amount: string
  trend_points: SalesTrendPoint[]
  ai_diagnosis_draft: string
  degraded_to_manual: boolean
  history_periods: string[]
  audit_log_id: number | null
  operated_at: string
}

export interface GetSalesSummaryQuery {
  period_type?: ReportPeriodType
  period_code?: string
  channel_code?: SalesChannelCode | ''
}

// =========================================================================
// API-007: 四渠道投放效果 ROI 漏斗周报与总经理目标锁定
// =========================================================================

export interface AdRoiRowInput {
  stat_date: string
  platform_code: AdPlatformCode
  ad_cost_amt: string
  gross_gmv_amt: string
  impressions_cnt: number
  clicks_cnt: number
  paid_orders_cnt: number
}

export interface AdRoiAnalyzeOrConfirmRequest {
  action: AdRoiAction
  period_code: string
  ad_rows?: AdRoiRowInput[]
  roi_targets?: Record<string, string>
  version?: number | null
  rule_version?: number | null
}

export interface AdRoiTargetsUpdateRequest {
  roi_targets: Record<string, string>
  period_code?: string
  rule_version?: number | null
  version?: number | null
}

export interface AdChannelMetricItem {
  platform_code: AdPlatformCode | string
  platform_label: string
  cost: string
  gmv: string
  impressions: number
  clicks: number
  paid_orders: number
  actual_roi: string | null
  target_roi: string
  roi_diff: string | null
  is_below_target: boolean
  is_zero_conversion: boolean
  ctr: string | null
  cvr: string | null
  funnel_issue_tag: AdFunnelIssueTag | string
}

export interface AdRoiReportResponse {
  api_id: string
  report_id: number | null
  record_code: string | null
  period_code: string
  status: ReportDocStatus | string
  version: number
  rule_version: number
  target_confirmed_by_gm: boolean
  roi_targets: Record<string, string>
  channel_metrics: AdChannelMetricItem[]
  total_cost: string
  total_gmv: string
  blended_roi: string | null
  ai_opt_advice: string
  degraded_to_manual: boolean
  history_periods: string[]
  audit_log_id: number | null
  operated_at: string
}

export interface GetAdRoiSummaryQuery {
  period_code?: string
  platform_code?: AdPlatformCode | ''
}

export interface ReportMutationOptions<TRes> {
  draftKey?: string
  onConflictResolved?: (data: TRes) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

// =========================================================================
// 错误提取辅助
// =========================================================================

export function extractGmOnlyRoiLockError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.ONLY_GM_CAN_LOCK_ROI ? err.message : null
}

export function extractInvalidAdMetricError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.INVALID_AD_METRIC ? err.message : null
}

export function extractReportExcelErrors(err: unknown): ExcelRowError[] {
  const fromStandard = extractExcelErrorsFromError(err)
  if (fromStandard.length > 0) {
    return fromStandard
  }
  if (
    err instanceof ApiBizError &&
    err.code === BIZ_ERROR_CODES.INVALID_AD_METRIC &&
    err.data &&
    typeof err.data === 'object'
  ) {
    const raw = (err.data as { errors?: unknown }).errors
    if (Array.isArray(raw)) {
      return raw.filter(
        (item): item is ExcelRowError =>
          Boolean(item) && typeof item === 'object' && 'row_index' in item && 'error_msg' in item,
      )
    }
  }
  return []
}

// =========================================================================
// API-005 调用封装
// =========================================================================

export async function getSalesReportSummary(
  query: GetSalesSummaryQuery = {},
): Promise<SalesReportResponse> {
  const params: Record<string, unknown> = {
    period_type: query.period_type ?? 'DAILY',
  }
  if (query.period_code && query.period_code.trim()) {
    params.period_code = query.period_code.trim()
  }
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  const response = await http.get<ApiResponse<SalesReportResponse>>('/v1/reports/sales/summary', {
    params,
  })
  return response.data.data
}

export async function downloadSalesReportTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/reports/sales/template', {
    responseType: 'blob',
    timeout: 30000,
  })
  return response.data
}

export async function uploadSummarizeSalesReport(
  payload: SalesReportUploadRequest,
  options?: ReportMutationOptions<SalesReportResponse>,
): Promise<SalesReportResponse> {
  const response = await http.post<ApiResponse<SalesReportResponse>>(
    '/v1/reports/sales/upload-summarize',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey:
          options?.draftKey ?? `page002:sales:${payload.period_type}:${payload.period_code}`,
        draftLabel: `渠道销售汇总 ${payload.period_code}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `销售报表 ${payload.period_code}`,
        fetchLatest: async () => {
          const latest = await getSalesReportSummary({
            period_type: payload.period_type,
            period_code: payload.period_code,
          })
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<SalesReportResponse>
              if (envelope?.data) {
                options.onConflictResolved?.(envelope.data)
              }
            }
          : undefined,
        onConflictAdopted: options?.onConflictAdopted,
      },
    },
  )
  return response.data.data
}

export async function importSalesReportExcel(
  file: File,
  periodType: ReportPeriodType,
  periodCode: string,
): Promise<SalesReportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('period_type', periodType)
  formData.append('period_code', periodCode.trim())
  const response = await http.post<ApiResponse<SalesReportResponse>>(
    '/v1/reports/sales/import-excel',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

// =========================================================================
// API-007 调用封装
// =========================================================================

export async function getAdRoiReportSummary(
  query: GetAdRoiSummaryQuery = {},
): Promise<AdRoiReportResponse> {
  const params: Record<string, unknown> = {}
  if (query.period_code && query.period_code.trim()) {
    params.period_code = query.period_code.trim()
  }
  if (query.platform_code) {
    params.platform_code = query.platform_code
  }
  const response = await http.get<ApiResponse<AdRoiReportResponse>>('/v1/reports/ad-roi/summary', {
    params,
  })
  return response.data.data
}

export async function downloadAdRoiReportTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/reports/ad-roi/template', {
    responseType: 'blob',
    timeout: 30000,
  })
  return response.data
}

export async function analyzeOrConfirmAdRoi(
  payload: AdRoiAnalyzeOrConfirmRequest,
  options?: ReportMutationOptions<AdRoiReportResponse>,
): Promise<AdRoiReportResponse> {
  const response = await http.post<ApiResponse<AdRoiReportResponse>>(
    '/v1/reports/ad-roi/analyze-or-confirm',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page002:ad-roi:${payload.period_code}`,
        draftLabel: `四渠道投放ROI周报 ${payload.period_code}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `投放ROI周报 ${payload.period_code}`,
        fetchLatest: async () => {
          const latest = await getAdRoiReportSummary({ period_code: payload.period_code })
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<AdRoiReportResponse>
              if (envelope?.data) {
                options.onConflictResolved?.(envelope.data)
              }
            }
          : undefined,
        onConflictAdopted: options?.onConflictAdopted,
      },
    },
  )
  return response.data.data
}

export async function lockAdRoiTargets(
  payload: AdRoiTargetsUpdateRequest,
  options?: ReportMutationOptions<AdRoiReportResponse>,
): Promise<AdRoiReportResponse> {
  const response = await http.put<ApiResponse<AdRoiReportResponse>>(
    '/v1/reports/ad-roi/targets',
    payload,
    {
      timeout: 30000,
      meta: {
        conflictEntityLabel: '四渠道 ROI 目标配置 (SUM-016)',
        fetchLatest: async () => {
          const latest = await getAdRoiReportSummary({ period_code: payload.period_code })
          return {
            version: latest.rule_version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<AdRoiReportResponse>
              if (envelope?.data) {
                options.onConflictResolved?.(envelope.data)
              }
            }
          : undefined,
        onConflictAdopted: options?.onConflictAdopted,
      },
    },
  )
  return response.data.data
}

export async function importAdRoiExcel(
  file: File,
  periodCode: string,
): Promise<AdRoiReportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('period_code', periodCode.trim())
  const response = await http.post<ApiResponse<AdRoiReportResponse>>(
    '/v1/reports/ad-roi/import-excel',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

// =========================================================================
// DEV-032 API-006: 五大竞品防幻觉周/月报 (REQ-007 / TC-006)
// =========================================================================

export interface CompetitorRecordInput {
  record_id?: string | null
  shop_name: string
  new_spu_cnt?: number | null
  avg_price?: string | number | null
  price_band?: string
  top_hot_sales_qty?: number | null
  promo_mechanism?: string
  negative_keywords?: string[]
  observation_note?: string
  collected_at?: string | null
}

export interface CompetitorReportGenerateRequest {
  period_type: CompetitorPeriodType
  period_code: string
  competitor_records: CompetitorRecordInput[]
  publish?: boolean
  version?: number | null
}

export interface CompetitorInsightItem {
  title: string
  detail: string
  source_record_ids: string[]
  collected_at: string | null
}

export interface CompetitorMatrixItem {
  brand_code: CompetitorBrandCode | string
  shop_name: string
  collection_status: CompetitorCollectionStatus
  status_label: string
  new_spu_cnt: number | null
  avg_price: string | null
  price_band: string
  top_hot_sales_qty: number | null
  promo_mechanism: string
  negative_keywords: string[]
  insights: CompetitorInsightItem[]
  source_record_ids: string[]
  collected_at: string | null
}

export interface CompetitorAiSuggestionItem {
  suggestion_id: string
  title: string
  action_detail: string
  priority: 'HIGH' | 'MEDIUM' | 'LOW' | string
  target_shop_names: string[]
  source_record_ids: string[]
}

export interface CompetitorDataSourceRef {
  record_id: string
  brand_code: string
  shop_name: string
  collected_at: string | null
  summary: string
}

export interface CompetitorReportResponse {
  api_id: string
  report_id: number | null
  period_type: CompetitorPeriodType
  period_code: string
  publish_status: 'DRAFT' | 'PUBLISHED' | string
  version: number
  whitelist_shops: string[]
  covered_shops: string[]
  missing_shops: string[]
  competitor_matrix: CompetitorMatrixItem[]
  ai_response_suggestions: CompetitorAiSuggestionItem[]
  data_source_refs: CompetitorDataSourceRef[]
  ai_action_advice: string
  degraded_to_manual: boolean
  history_periods: string[]
  audit_log_id: number | null
  operated_at: string
}

export interface GetCompetitorSummaryQuery {
  period_type?: CompetitorPeriodType
  period_code?: string
}

export async function getCompetitorReportSummary(
  query: GetCompetitorSummaryQuery = {},
): Promise<CompetitorReportResponse> {
  const params: Record<string, unknown> = {
    period_type: query.period_type ?? 'WEEKLY',
  }
  if (query.period_code && query.period_code.trim()) {
    params.period_code = query.period_code.trim()
  }
  const response = await http.get<ApiResponse<CompetitorReportResponse>>(
    '/v1/reports/competitors/summary',
    { params },
  )
  return response.data.data
}

export async function downloadCompetitorReportTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/reports/competitors/template', {
    responseType: 'blob',
    timeout: 30000,
  })
  return response.data
}

export async function generateCompetitorReport(
  payload: CompetitorReportGenerateRequest,
  options?: ReportMutationOptions<CompetitorReportResponse>,
): Promise<CompetitorReportResponse> {
  const response = await http.post<ApiResponse<CompetitorReportResponse>>(
    '/v1/reports/competitors/generate',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey:
          options?.draftKey ?? `page002:competitor:${payload.period_type}:${payload.period_code}`,
        draftLabel: `五大竞品周月报 ${payload.period_code}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `五大竞品周月报 ${payload.period_code}`,
        fetchLatest: async () => {
          const latest = await getCompetitorReportSummary({
            period_type: payload.period_type,
            period_code: payload.period_code,
          })
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<CompetitorReportResponse>
              if (envelope?.data) {
                options.onConflictResolved?.(envelope.data)
              }
            }
          : undefined,
        onConflictAdopted: options?.onConflictAdopted,
      },
    },
  )
  return response.data.data
}

export async function importCompetitorReportExcel(
  file: File,
  periodType: CompetitorPeriodType,
  periodCode: string,
  publish = false,
): Promise<CompetitorReportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('period_type', periodType)
  formData.append('period_code', periodCode.trim())
  formData.append('publish', String(publish))
  const response = await http.post<ApiResponse<CompetitorReportResponse>>(
    '/v1/reports/competitors/import-excel',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}
