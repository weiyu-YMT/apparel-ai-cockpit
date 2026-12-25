import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'
import type { ExcelRowError } from './products'

export type InventoryChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type StockStageType = 'PURCHASE_UNARRIVED' | 'NEW_INBOUND' | 'OLD_RETURN_STOCK'
export type AllocMode = 'QUOTA_SPLIT' | 'SHARED_POOL'
export type AbnormalReportStatus = 'NORMAL' | 'NEED_REPORT' | 'REPORTED' | 'UNREPORTED_ALERT'
export type InventoryAction =
  | 'RECALC_ALL'
  | 'FORMULA_INSPECT'
  | 'SUBMIT_ABNORMAL_REPORT'
  | 'PATROL_UNREPORTED_1800'
export type SlaBucketCode = '24H' | '48H' | '3D' | '7D'
export type OrderUrgeStatus =
  | 'NORMAL'
  | 'NEAR_OVERDUE'
  | 'OVERDUE'
  | 'URGED_SHIPPED'
  | 'REPORTED_DELAY'
export type ShopHealthMonitorType =
  | 'ORDER_OVERDUE'
  | 'URGE_FEEDBACK'
  | 'TRAFFIC_ATTRIBUTION'
  | 'RETURN_BATCH_TRACE'
export type TrafficClueType =
  | 'PRICE_CHANGE'
  | 'STOCK_SIZE_BREAK'
  | 'NEGATIVE_REVIEW'
  | 'COMPLIANCE_ALERT'
  | 'AD_SPEND_DROP'

// =====================================================================
// API-026: Four-Channel Sellable Inventory & Abnormal Report
// =====================================================================

export interface InventoryFactorInput {
  sku_code: string
  stock_stage_type?: StockStageType | null
  oversell_factor_k?: string | number | null
  safety_stock_threshold?: number | null
  po_unarrived_qty?: number | null
  new_inbound_total_qty?: number | null
  shipped_order_qty?: number | null
  unshipped_valid_order_qty?: number | null
  return_in_transit_qty?: number | null
  return_in_warehouse_qty?: number | null
  defect_frozen_qty?: number | null
}

export interface InventoryRecalcAndReportRequest {
  action: InventoryAction
  sku_codes?: string[]
  factor_overrides?: InventoryFactorInput[]
  sync_po_from_db?: boolean
  force?: boolean
  abnormal_reason?: string | null
  disposal_plan?: string | null
  version?: number | null
  patrol_at?: string | null
  force_after_cutoff?: boolean
}

export interface InventorySnapshotItem {
  snap_id: number | null
  sku_id: number
  spu_id: number
  spu_code: string
  spu_name: string
  sku_code: string
  color_name: string
  size_code: string
  stock_stage_type: StockStageType
  oversell_factor_k: string
  safety_stock_threshold: number
  alloc_mode: AllocMode | string
  po_unarrived_qty: number
  new_inbound_total_qty: number
  shipped_order_qty: number
  unshipped_valid_order_qty: number
  return_in_transit_qty: number
  return_in_warehouse_qty: number
  defect_frozen_qty: number
  applied_formula_desc: string
  raw_sellable_pool_qty: number
  sellable_total_qty: number
  channel_sellable_json: Record<string, number>
  is_negative_pool: boolean
  is_low_stock: boolean
  low_stock_channels: string[]
  abnormal_stock_report_status: AbnormalReportStatus
  chk006_ticket_no: string | null
  overdue_order_buckets_json: Record<string, number>
  /** DEV-027 REQ-053/040/041 optional snapshot fields */
  uv_7d_change_pct?: string | null
  cvr_7d_change_pct?: string | null
  refund_rate_7d?: string | null
  return_rate_7d?: string | null
  abnormal_report_reason?: string | null
  abnormal_disposal_plan?: string | null
  reported_to_gm_at?: string | null
  reported_by_name?: string | null
  chk048_ticket_no?: string | null
  version: number
  last_calc_at: string
}

export interface InventoryFormulaInspectCard {
  sku_code: string
  spu_code: string
  spu_name: string
  stock_stage_type: StockStageType
  oversell_factor_k: string
  alloc_mode: AllocMode | string
  po_unarrived_qty: number
  excluded_intercepted_po_qty: number
  new_inbound_total_qty: number
  shipped_order_qty: number
  unshipped_valid_order_qty: number
  return_in_transit_qty: number
  return_in_warehouse_qty: number
  raw_sellable_pool_qty: number
  sellable_total_qty: number
  channel_sellable_json: Record<string, number>
  applied_formula_desc: string
  safety_stock_threshold: number
  is_negative_pool: boolean
  is_low_stock: boolean
  low_stock_channels: string[]
  abnormal_stock_report_status: AbnormalReportStatus
  reported_to_gm_at?: string | null
  chk048_ticket_no?: string | null
  last_calc_at: string
}

export interface InventoryRecalcAndReportResponse {
  api_id: string
  action: InventoryAction
  calc_batch_no: string
  debounced: boolean
  alloc_mode: AllocMode | string
  updated_sku_cnt: number
  low_stock_alert_cnt: number
  negative_pool_cnt: number
  chk006_tickets: string[]
  sku_snapshots: InventorySnapshotItem[]
  /** DEV-027 REQ-053 CHK-048 18:00 patrol fields */
  unreported_alert_cnt?: number
  chk048_tickets?: string[]
  cutoff_hhmm?: string
  cutoff_reached?: boolean
  audit_log_id: number | null
  operated_at: string
}

export interface InventoryMutationOptions {
  draftKey?: string
  onConflictResolved?: (data: InventoryRecalcAndReportResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export interface InventoryExcelImportResponse {
  imported_sku_cnt: number
  calc_batch_no: string
  low_stock_alert_cnt: number
  negative_pool_cnt: number
  chk006_tickets: string[]
  errors: ExcelRowError[]
  operated_at: string
}

export interface ListInventorySnapshotsQuery extends PaginationQuery {
  keyword?: string
  stock_stage_type?: string
  low_stock_only?: boolean
  negative_pool_only?: boolean
  abnormal_status?: string
}

// =====================================================================
// API-027 (ORDER_OVERDUE & URGE_FEEDBACK): 4-Tier Pending Orders
// =====================================================================

export interface PendingOrderInput {
  channel_code: InventoryChannelCode
  platform_order_no: string
  sku_code: string
  order_qty?: number
  paid_at: string
  promise_latest_ship_at?: string | null
  sla_bucket?: SlaBucketCode | null
}

export interface OrderUrgeFeedbackItem {
  order_id?: number | null
  channel_code?: InventoryChannelCode | null
  platform_order_no?: string | null
  urge_status: 'URGED_SHIPPED' | 'REPORTED_DELAY'
  tracking_no_feedback: string
  version: number
}

export interface TrafficMetricInput {
  spu_code: string
  sku_code?: string | null
  channel_code: InventoryChannelCode
  stat_date?: string | null
  current_uv: number
  baseline_7d_uv: number
  prev_day_uv?: number | null
  current_pv?: number | null
  current_paid_buyers?: number | null
  current_cvr_pct?: string | number | null
  baseline_7d_cvr_pct?: string | number | null
  ad_spend_change_pct?: string | number | null
  is_promo_calendar_day?: boolean
}

export interface ReturnReasonInput {
  reason_label: string
  count: number
  ratio_pct?: string | number | null
}

export interface ReturnMetricInput {
  spu_code: string
  sku_code?: string | null
  channel_code: InventoryChannelCode
  stat_window_days?: number
  paid_orders_7d: number
  refund_orders_7d: number
  shipped_orders_7d: number
  return_orders_7d: number
  quality_return_orders_7d?: number
  top_return_reasons?: ReturnReasonInput[]
}

export interface TrafficClueItem {
  clue_type: TrafficClueType
  occurred_at: string
  summary: string
  ref_key?: string | null
}

export interface TrafficAttributionItem {
  spu_code: string
  spu_name: string
  sku_code?: string | null
  channel_code: InventoryChannelCode
  stat_date: string
  current_uv: number
  baseline_7d_uv: number
  uv_7d_change_pct: string
  current_cvr_pct: string
  baseline_7d_cvr_pct: string
  cvr_7d_change_pct: string
  is_promo_calendar_day: boolean
  sample_skipped: boolean
  is_anomalous: boolean
  anomaly_reasons: string[]
  clues_48h: TrafficClueItem[]
  ai_attribution_summary: string
  degraded_to_manual: boolean
  chk009_ticket_no?: string | null
}

/** RULE-036 strict zero-cost PO batch trace item (no unit_cost_price/total_order_amount/settlement) */
export interface RelatedPoBatchItem {
  po_id: number
  po_no: string
  order_type: string
  po_status: string
  supplier_id: number
  supplier_code: string
  supplier_name: string
  ordered_qty: number
  net_inbound_qty: number
  promised_delivery_date: string | null
  latest_eta_date: string | null
  first_inbound_at?: string | null
}

export interface ReturnReasonDisplayItem {
  reason_label: string
  count: number
  ratio_pct: string
}

export interface ReturnBatchTraceItem {
  spu_code: string
  spu_name: string
  sku_code?: string | null
  channel_code: InventoryChannelCode
  stat_window_days: number
  paid_orders_7d: number
  refund_orders_7d: number
  shipped_orders_7d: number
  return_orders_7d: number
  quality_return_orders_7d: number
  refund_rate_7d: string
  return_rate_7d: string
  quality_return_rate_7d: string
  top_return_reasons: ReturnReasonDisplayItem[]
  sample_skipped: boolean
  is_anomalous: boolean
  anomaly_reasons: string[]
  related_po_batches: RelatedPoBatchItem[]
  ai_joint_review_advice: string
  degraded_to_manual: boolean
  chk010_ticket_no?: string | null
}

export interface ShopHealthSummaryResponse {
  thresholds: {
    chk009: Record<string, unknown>
    chk010: Record<string, unknown>
    chk048: Record<string, unknown>
  }
  traffic_snapshots: TrafficAttributionItem[]
  return_snapshots: ReturnBatchTraceItem[]
  abnormal_stock_summary: {
    need_report_cnt: number
    reported_cnt: number
    unreported_alert_cnt: number
  }
  generated_at: string
}

export interface ShopHealthMonitorRequest {
  monitor_type: ShopHealthMonitorType
  channel_code?: InventoryChannelCode | null
  orders?: PendingOrderInput[]
  feedback_items?: OrderUrgeFeedbackItem[]
  traffic_items?: TrafficMetricInput[]
  return_items?: ReturnMetricInput[]
}

export interface OrderBucketSummary {
  bucket_code: SlaBucketCode
  warn_lead_hours: number
  total_cnt: number
  normal_cnt: number
  near_overdue_cnt: number
  overdue_cnt: number
  urged_shipped_cnt: number
  reported_delay_cnt: number
}

export interface OverdueBucketsGroup {
  H24: OrderBucketSummary
  H48: OrderBucketSummary
  D3: OrderBucketSummary
  D7: OrderBucketSummary
}

export interface PendingOrderItem {
  order_id: number
  channel_code: InventoryChannelCode
  platform_order_no: string
  sku_id: number
  sku_code: string
  spu_code: string
  spu_name: string
  order_qty: number
  paid_at: string
  promise_latest_ship_at: string
  sla_bucket: SlaBucketCode
  remaining_hours: string
  warn_lead_hours: number
  urge_status: OrderUrgeStatus
  tracking_no_feedback: string
  chk007_ticket_no: string | null
  version: number
  updated_at: string
}

export interface PendingOrderListResponse {
  total: number
  page: number
  page_size: number
  overdue_buckets: OverdueBucketsGroup
  records: PendingOrderItem[]
}

export interface ShopHealthMonitorResponse {
  api_id: string
  monitor_type: ShopHealthMonitorType
  processed_cnt: number
  alert_triggered_cnt: number
  overdue_buckets: OverdueBucketsGroup | null
  chk007_tickets: string[]
  orders: PendingOrderItem[]
  /** DEV-027 CHK-009 / CHK-010 extensions (optional for DEV-018 test compat) */
  chk009_tickets?: string[]
  chk010_tickets?: string[]
  skipped_small_sample_cnt?: number
  degraded_to_manual?: boolean
  ai_summary?: string
  traffic_alerts?: TrafficAttributionItem[]
  return_alerts?: ReturnBatchTraceItem[]
  audit_log_id: number | null
  operated_at: string
}

export interface PendingOrdersExcelImportResponse {
  imported_cnt: number
  alert_triggered_cnt: number
  overdue_buckets: OverdueBucketsGroup
  chk007_tickets: string[]
  errors: ExcelRowError[]
  operated_at: string
}

export interface ListPendingOrdersQuery extends PaginationQuery {
  channel_code?: string
  sla_bucket?: string
  urge_status?: string
  keyword?: string
}

export function extractAbnormalReportError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.MISSING_INVENTORY_REPORT_REASON) {
    return null
  }
  return err.message
}

export function extractMissingPromiseTimeError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.MISSING_ORDER_PROMISE_TIME) {
    return null
  }
  return err.message
}

export async function listInventorySnapshots(
  query: ListInventorySnapshotsQuery = {},
): Promise<PaginatedData<InventorySnapshotItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.stock_stage_type) {
    params.stock_stage_type = query.stock_stage_type
  }
  if (query.abnormal_status) {
    params.abnormal_status = query.abnormal_status
  }
  if (query.low_stock_only) {
    params.low_stock_only = true
  }
  if (query.negative_pool_only) {
    params.negative_pool_only = true
  }
  const response = await http.get<ApiResponse<PaginatedData<InventorySnapshotItem>>>(
    '/v1/inventory/snapshots',
    { params },
  )
  return response.data.data
}

export async function getSkuFormulaCard(skuCode: string): Promise<InventoryFormulaInspectCard> {
  const response = await http.get<ApiResponse<InventoryFormulaInspectCard>>(
    `/v1/inventory/snapshots/${encodeURIComponent(skuCode.trim())}/formula`,
  )
  return response.data.data
}

export async function recalculateOrReportInventory(
  payload: InventoryRecalcAndReportRequest,
  options?: InventoryMutationOptions,
): Promise<InventoryRecalcAndReportResponse> {
  const skuKey = payload.sku_codes?.[0] || 'batch'
  const isAbnormalReport = payload.action === 'SUBMIT_ABNORMAL_REPORT'
  const response = await http.post<ApiResponse<InventoryRecalcAndReportResponse>>(
    '/v1/inventory/recalculate-and-report',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: isAbnormalReport
          ? options?.draftKey ?? `page011:abnormal-report:${skuKey}`
          : undefined,
        draftLabel: isAbnormalReport ? `异常库存报备单 ${skuKey}` : undefined,
        draftPayload: isAbnormalReport
          ? (payload as unknown as Record<string, unknown>)
          : undefined,
        conflictEntityLabel: isAbnormalReport ? `异常库存报备 ${skuKey}` : undefined,
        fetchLatest:
          isAbnormalReport && skuKey !== 'batch'
            ? async () => {
                const res = await listInventorySnapshots({ keyword: skuKey, page: 1, page_size: 5 })
                const matched = res.records.find((r) => r.sku_code === skuKey) ?? res.records[0]
                return {
                  version: matched?.version ?? 1,
                  record: (matched ?? {}) as unknown as Record<string, unknown>,
                }
              }
            : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<InventoryRecalcAndReportResponse>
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

export async function importInventorySnapshotExcel(
  file: File,
): Promise<InventoryExcelImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<InventoryExcelImportResponse>>(
    '/v1/inventory/import-snapshot',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function listPendingOrders(
  query: ListPendingOrdersQuery = {},
): Promise<PendingOrderListResponse> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  if (query.sla_bucket) {
    params.sla_bucket = query.sla_bucket
  }
  if (query.urge_status) {
    params.urge_status = query.urge_status
  }
  const response = await http.get<ApiResponse<PendingOrderListResponse>>('/v1/ops/pending-orders', {
    params,
  })
  return response.data.data
}

export async function importPendingOrdersExcel(
  file: File,
): Promise<PendingOrdersExcelImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<PendingOrdersExcelImportResponse>>(
    '/v1/ops/pending-orders/import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export interface OrderMonitorOptions {
  draftKey?: string
  onConflictResolved?: (data: ShopHealthMonitorResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export async function runOrderOverdueMonitor(
  payload: ShopHealthMonitorRequest,
  options?: OrderMonitorOptions,
): Promise<ShopHealthMonitorResponse> {
  const firstFeedback = payload.feedback_items?.[0]
  const orderKey =
    firstFeedback?.platform_order_no || String(firstFeedback?.order_id ?? '')
  const response = await http.post<ApiResponse<ShopHealthMonitorResponse>>(
    '/v1/ops/shop-health-monitor',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey:
          payload.monitor_type === 'URGE_FEEDBACK'
            ? options?.draftKey ?? `page011:order-urge:${orderKey}`
            : undefined,
        draftLabel:
          payload.monitor_type === 'URGE_FEEDBACK' ? `订单催发回执 ${orderKey}` : undefined,
        draftPayload:
          payload.monitor_type === 'URGE_FEEDBACK'
            ? (payload as unknown as Record<string, unknown>)
            : undefined,
        conflictEntityLabel:
          payload.monitor_type === 'URGE_FEEDBACK' ? `待发订单 ${orderKey}` : undefined,
        fetchLatest:
          payload.monitor_type === 'URGE_FEEDBACK' && orderKey
            ? async () => {
                const res = await listPendingOrders({ keyword: orderKey, page: 1, page_size: 5 })
                const matched =
                  res.records.find((r) => r.order_id === firstFeedback?.order_id) ??
                  res.records[0]
                return {
                  version: matched?.version ?? 1,
                  record: (matched ?? {}) as unknown as Record<string, unknown>,
                }
              }
            : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<ShopHealthMonitorResponse>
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

// =====================================================================
// DEV-027: Shop Health Summary, Traffic/Return Excel Import & Templates
// =====================================================================

export async function getShopHealthSummary(
  query: { channel_code?: string; keyword?: string } = {},
): Promise<ShopHealthSummaryResponse> {
  const params: Record<string, unknown> = {}
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<ShopHealthSummaryResponse>>(
    '/v1/ops/shop-health/summary',
    { params },
  )
  return response.data.data
}

export async function importTrafficMetricsExcel(file: File): Promise<ShopHealthMonitorResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<ShopHealthMonitorResponse>>(
    '/v1/ops/shop-health/traffic-import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function importReturnMetricsExcel(file: File): Promise<ShopHealthMonitorResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<ShopHealthMonitorResponse>>(
    '/v1/ops/shop-health/return-import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function downloadTrafficTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/ops/shop-health/traffic-template', {
    responseType: 'blob',
  })
  return response.data
}

export async function downloadReturnTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/ops/shop-health/return-template', {
    responseType: 'blob',
  })
  return response.data
}
