import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'
import { extractExcelErrorsFromError, type ExcelRowError } from './products'

export type PurchaseOrderType = 'FIRST_ORDER' | 'REORDER_CHASE'

export type PurchaseOrderStatus =
  | 'CALC_DRAFT'
  | 'PENDING_REVIEW'
  | 'RISK_INTERCEPTED'
  | 'APPROVED'
  | 'ORDERED'
  | 'PARTIAL_INBOUND'
  | 'COMPLETED'
  | 'DIFF_LOCKED'
  | 'CANCELLED'

export type ProcurementStep =
  | 'LIVE_TIER'
  | 'FORECAST'
  | 'CALC_PREVIEW'
  | 'CREATE_SUBMIT_PO'
  | 'REVIEW_INTERCEPTED_PO'
  | 'APPROVE_PO'
  | 'ISSUE_ORDER'
  | 'WITHDRAW_TO_DRAFT'
  | 'CANCEL_PO'

export type SalesTierLabel = 'HOT_EXPLOSIVE' | 'FAST_MOVING' | 'NORMAL' | 'SLOW_MOVING'

export type ReviewDecision =
  | 'APPROVE_INTERCEPTED'
  | 'FORCE_APPROVE'
  | 'APPROVE'
  | 'REJECT'
  | 'CANCEL'

export type ReconcileMode = 'FOLLOW_DELIVERY' | 'RECONCILE_INBOUND' | 'DAILY_DELIVERY_PATROL'
export type DelayDisposalDecision = 'DELAY_CONFIRM' | 'URGE_SPLIT' | 'ADJUST_LIVE' | 'CANCEL_PO'
export type ReconcileStatus =
  | 'PENDING'
  | 'MATCHED'
  | 'SHIP_RECV_DIFF'
  | 'OVER_TOLERANCE'
  | 'RESOLVED'

export type CapacitySourceLabel = 'SUPPLIER_PROFILE' | 'LIVE_SCHEDULE' | 'BOTH' | 'MISSING'

export type ForecastFactorKey =
  | 'first_day_sales'
  | 'daily_avg_sales'
  | 'supplier_lead_days'
  | 'expected_return_flow'

export interface ThreeFactorInputs {
  first_day_net_sales?: number
  first_day_weight?: string | number
  daily_avg_net_sales?: string | number
  supplier_lead_days?: number | null
  safety_stock_days?: number
  growth_rate_pct?: string | number
  current_good_stock?: number
  in_transit_po_qty?: number
  expected_return_qty?: number
  moq_round_step?: number
}

export interface PoSkuLineInput {
  sku_code: string
  manual_qty: number
  hist_size_ratio?: string | number | null
}

export interface LiveSalesTierInput {
  schedule_id?: number
  schedule_code?: string
  spu_code?: string
  post_live_net_sold_qty?: number
  gross_sold_qty?: number
  refund_qty?: number
  gmv_amt?: string | number
  impressions_cnt?: number
  clicks_cnt?: number
  manual_override_tier?: SalesTierLabel | null
  override_reason?: string
  version?: number | null
}

export interface LiveSalesTierItem {
  schedule_id: number
  schedule_code: string
  channel_code: string
  live_start_at: string
  spu_id: number
  spu_code: string
  spu_name: string
  planned_stock_qty: number | null
  supplier_weekly_capacity: number | null
  post_live_net_sold_qty: number | null
  gross_sold_qty: number
  refund_qty: number
  gmv_amt: string
  impressions_cnt: number
  clicks_cnt: number
  sell_through_rate_pct: string | null
  return_rate_pct: string | null
  ai_suggested_tier: SalesTierLabel | null
  sales_tier_label: SalesTierLabel | null
  tier_short_tag: string | null
  tier_display_label: string | null
  has_tier_discrepancy: boolean
  override_reason: string
  ops_tier_confirmed: boolean
  ops_confirmed_by_name: string | null
  ops_confirmed_at: string | null
  version: number
  updated_at: string
}

export interface LiveSalesTierBatchResponse {
  imported_count: number
  confirmed_count: number
  items: LiveSalesTierItem[]
  audit_log_id: number | null
  operated_at: string
}

export interface ForecastRangeDto {
  low: number
  base: number
  high: number
  conservative_qty: number
  baseline_qty: number
  optimistic_qty: number
  is_new_style_analogy: boolean
  analogy_note: string
}

export interface ForecastBasisItem {
  factor_key: ForecastFactorKey | string
  label: string
  value_display: string
  detail: string
}

export interface PriceCompareSummary {
  /** RULE-036: entire PriceCompareSummary object is physically stripped for non-cost roles */
  unit_cost_price?: string | null
  hist_latest_unit_cost_price?: string | null
  hist_min_unit_cost_price?: string | null
  hist_sample_count: number
  hist_price_diff_rate?: string | null
  category_p50_unit_cost_price?: string | null
  category_p50_sample_count: number
  category_p50_diff_rate?: string | null
  max_over_hist_pct: string
  max_over_cat_avg_pct: string
  is_price_high: boolean
  triggers_chk044: boolean
  coop_mode_snapshot?: string
  supplier_default_coop_mode?: string
  coop_mode_matches_profile: boolean
  suggest_major_change_dual_sign: boolean
  price_reasons?: string[]
  negotiation_hints?: string[]
}

export interface CalcAndSubmitPoRequest {
  step: ProcurementStep
  po_no?: string | null
  order_type?: PurchaseOrderType
  spu_code?: string | null
  supplier_id?: number | null
  three_factors?: ThreeFactorInputs
  ai_suggest_override?: number | null
  sku_items?: PoSkuLineInput[]
  unit_cost_price?: string | number | null
  hist_unit_cost_price?: string | number | null
  category_avg_cost_price?: string | number | null
  coop_mode_snapshot?: string
  capacity_verified_flag?: boolean
  capacity_verified?: boolean
  capacity_verify_note?: string
  promised_delivery_date?: string | null
  decision?: ReviewDecision | null
  review_comment?: string
  issue_immediately?: boolean
  version?: number | null
  // DEV-024 extensions (LIVE_TIER & FORECAST)
  live_tier_items?: LiveSalesTierInput[]
  confirm_ops_tier?: boolean
  schedule_code?: string
  is_new_style_under_24h?: boolean
  category_decay_factor?: string | number
  planned_live_sessions_7d?: number
  return_rate_pct?: string | number
}

export interface PoSkuLineItem {
  sku_code: string
  ai_suggest_qty: number
  manual_qty: number
  hist_size_ratio: string | null
  actual_size_share_pct: string | null
}

export interface SupplierCapacitySummary {
  supplier_id: number
  supplier_code: string
  supplier_name: string
  profile_status: string
  standard_lead_days: number
  weekly_capacity_qty: number
  active_in_transit_qty: number
  projected_load_qty: number
  capacity_overload_warning: boolean
  /** RULE-036: physically stripped by backend DesensitizedBaseModel for non-cost roles */
  settlement_terms_json?: Record<string, unknown>
  // DEV-024 REQ-048 extensions
  live_schedule_weekly_capacity?: number | null
  effective_weekly_capacity_qty?: number
  capacity_source_label?: CapacitySourceLabel | string
  missing_capacity_warning?: boolean
  active_live_planned_qty?: number
  utilization_rate_pct?: string | null
  recent_90d_on_time_rate_pct?: string | null
  recent_90d_quality_incident_cnt?: number
}

export interface PurchaseOrderItem {
  po_id: number
  po_no: string
  order_type: PurchaseOrderType
  spu_id: number
  spu_code: string
  spu_name: string
  supplier_id: number
  supplier_code: string
  supplier_name: string
  forecast_three_factors_json: Record<string, unknown>
  sku_order_lines: PoSkuLineItem[]
  ai_total_suggest_qty: number
  manual_total_order_qty: number
  over_order_rate: string
  is_ratio_abnormal: boolean
  /** RULE-036 sensitive cost fields (physically omitted for non-cost roles) */
  unit_cost_price?: string
  total_order_amount?: string
  hist_price_diff_rate?: string
  coop_mode_snapshot?: string
  capacity_verified_flag: boolean
  capacity_verify_note: string
  promised_delivery_date: string
  latest_eta_date: string
  is_delivery_overdue: boolean
  po_status: PurchaseOrderStatus
  created_by: number
  version: number
  created_at: string
  updated_at: string
}

export interface InboundDiffItem {
  diff_id: number
  po_id: number
  po_no: string
  spu_code: string
  sku_code: string
  ordered_qty: number
  supplier_shipped_qty: number
  shipment_diff_rate: string
  logistics_signed_at: string | null
  first_inbound_at: string | null
  is_inbound_timeout: boolean
  inbound_timeout_24h: boolean
  warehouse_inbound_good_qty: number
  purchase_return_out_qty: number
  net_inbound_qty: number
  tolerance_diff_rate: string
  applied_tolerance_limit_pct: string
  is_over_tolerance: boolean
  reconcile_status: ReconcileStatus
  follow_and_diff_remark: string
  /** RULE-036 optional sensitive deduction field (physically masked when maskCostPrice=true) */
  deduction_amount?: string | null
  version: number
  updated_at: string
}

export interface PurchaseOrderDetailResponse {
  order: PurchaseOrderItem
  supplier_capacity: SupplierCapacitySummary
  inbound_diffs: InboundDiffItem[]
}

export interface CalcAndSubmitPoResponse {
  api_id: string
  step: ProcurementStep
  po_no: string | null
  po_status: PurchaseOrderStatus | null
  ai_total_suggest_qty: number
  manual_total_order_qty: number
  over_order_rate: string
  is_inflated: boolean
  is_ratio_abnormal: boolean
  max_ratio_dev_pct: string
  unit_cost_price?: string | null
  total_order_amount?: string | null
  hist_price_diff_rate?: string
  coop_mode_snapshot?: string | null
  formula_desc: string
  intercept_reasons: string[]
  price_reasons?: string[]
  sku_order_lines: PoSkuLineItem[]
  supplier_capacity: SupplierCapacitySummary | null
  ticket_nos: string[]
  version: number | null
  audit_log_id: number | null
  operated_at: string
  // DEV-024 extensions
  tier_label?: SalesTierLabel | null
  live_tier_items?: LiveSalesTierItem[]
  forecast_range?: ForecastRangeDto | null
  forecast_basis_items?: ForecastBasisItem[]
  ai_forecast_rationale?: string
  degraded_to_manual?: boolean
  price_compare?: PriceCompareSummary | null
}

export interface ShipmentFollowItemInput {
  sku_code: string
  shipped_qty: number
}

export interface InboundReconcileItemInput {
  po_no?: string | null
  sku_code: string
  ordered_qty?: number | null
  supplier_shipped_qty?: number
  warehouse_inbound_good_qty?: number
  purchase_return_out_qty?: number
  logistics_signed_at?: string | null
  first_inbound_at?: string | null
  remark?: string
}

export interface FulfillmentAndInboundRequest {
  mode: ReconcileMode
  po_no?: string | null
  latest_eta_date?: string | null
  is_delayed?: boolean
  disposal_decision?: DelayDisposalDecision | null
  linked_live_date?: string | null
  shipped_qty?: number | null
  shipment_items?: ShipmentFollowItemInput[]
  inbound_items?: InboundReconcileItemInput[]
  remark?: string
  version?: number | null
}

export interface FulfillmentAndInboundResponse {
  api_id: string
  mode: ReconcileMode
  po_no: string | null
  po_status: PurchaseOrderStatus | null
  promised_delivery_date: string | null
  latest_eta_date: string | null
  is_delivery_overdue: boolean
  due_soon_po_nos: string[]
  overdue_po_nos: string[]
  shipment_diff_rate: string
  net_inbound_qty: number
  tolerance_diff_rate: string
  is_over_tolerance: boolean
  is_inbound_timeout: boolean
  inbound_timeout_24h: boolean
  over_po_detail_rows: InboundDiffItem[]
  timeout_24h_rows: InboundDiffItem[]
  all_reconciled_rows: InboundDiffItem[]
  ticket_nos: string[]
  version: number | null
  audit_log_id: number | null
  operated_at: string
}

export interface WmsExcelImportResponse {
  imported_row_cnt: number
  over_tolerance_cnt: number
  timeout_24h_cnt: number
  ticket_nos: string[]
  reconciled_rows: InboundDiffItem[]
  errors: ExcelRowError[]
  operated_at: string
}

export interface ListPurchaseOrdersQuery extends PaginationQuery {
  keyword?: string
  po_status?: string
  supplier_id?: number
  intercepted_only?: boolean
  overdue_only?: boolean
}

export interface ListInboundDiffsQuery extends PaginationQuery {
  po_no?: string
  keyword?: string
  reconcile_status?: string
  timeout_only?: boolean
  over_tolerance_only?: boolean
}

export interface ListLiveTiersQuery extends PaginationQuery {
  schedule_code?: string
  spu_code?: string
  tier_label?: SalesTierLabel | ''
  confirmed_only?: boolean
}

export interface PriceCompareQuery {
  spu_code: string
  supplier_id?: number
  unit_cost_price?: string | number
  coop_mode_snapshot?: string
}

export function extractCapacityNotVerifiedError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.CAPACITY_NOT_VERIFIED) {
    return null
  }
  return err.message
}

export function extractSupplierNotActiveError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SUPPLIER_NOT_ACTIVE) {
    return null
  }
  return err.message
}

export function extractSodSelfReviewError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN) {
    return null
  }
  return err.message
}

export function extractMissingNewEtaError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.MISSING_NEW_ETA) {
    return null
  }
  return err.message
}

export function extractLiveTierExcelErrors(err: unknown): ExcelRowError[] {
  return extractExcelErrorsFromError(err)
}

export async function listLiveSalesTiers(
  query: ListLiveTiersQuery = {},
): Promise<PaginatedData<LiveSalesTierItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.schedule_code && query.schedule_code.trim()) {
    params.schedule_code = query.schedule_code.trim()
  }
  if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query.tier_label) {
    params.tier_label = query.tier_label
  }
  if (query.confirmed_only) {
    params.confirmed_only = true
  }
  const response = await http.get<ApiResponse<PaginatedData<LiveSalesTierItem>>>(
    '/v1/procurement/live-tiers',
    { params },
  )
  return response.data.data
}

export async function downloadLiveTierTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/procurement/live-tiers/template', {
    responseType: 'blob',
    timeout: 30000,
  })
  return response.data
}

export async function importLiveTierExcel(
  file: File,
  scheduleCode?: string,
): Promise<LiveSalesTierBatchResponse> {
  const formData = new FormData()
  formData.append('file', file)
  if (scheduleCode && scheduleCode.trim()) {
    formData.append('schedule_code', scheduleCode.trim())
  }
  const response = await http.post<ApiResponse<LiveSalesTierBatchResponse>>(
    '/v1/procurement/live-tiers/import-excel',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function getSupplierCapacitySummary(
  supplierId: number,
  query?: { spu_code?: string; projected_add_qty?: number },
): Promise<SupplierCapacitySummary> {
  const params: Record<string, unknown> = {}
  if (query?.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query?.projected_add_qty !== undefined) {
    params.projected_add_qty = query.projected_add_qty
  }
  const response = await http.get<ApiResponse<SupplierCapacitySummary>>(
    `/v1/procurement/suppliers/${supplierId}/capacity-summary`,
    { params },
  )
  return response.data.data
}

export async function getPriceCompareSummary(
  query: PriceCompareQuery,
): Promise<PriceCompareSummary> {
  const params: Record<string, unknown> = {
    spu_code: query.spu_code.trim(),
  }
  if (query.supplier_id !== undefined) {
    params.supplier_id = query.supplier_id
  }
  if (query.unit_cost_price !== undefined && String(query.unit_cost_price).trim() !== '') {
    params.unit_cost_price = query.unit_cost_price
  }
  if (query.coop_mode_snapshot && query.coop_mode_snapshot.trim()) {
    params.coop_mode_snapshot = query.coop_mode_snapshot.trim()
  }
  const response = await http.get<ApiResponse<PriceCompareSummary>>(
    '/v1/procurement/price-compare',
    { params },
  )
  return response.data.data
}

export async function listPurchaseOrders(
  query: ListPurchaseOrdersQuery = {},
): Promise<PaginatedData<PurchaseOrderItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.po_status) {
    params.po_status = query.po_status
  }
  if (query.supplier_id !== undefined) {
    params.supplier_id = query.supplier_id
  }
  if (query.intercepted_only) {
    params.intercepted_only = true
  }
  if (query.overdue_only) {
    params.overdue_only = true
  }
  const response = await http.get<ApiResponse<PaginatedData<PurchaseOrderItem>>>(
    '/v1/procurement/orders',
    { params },
  )
  return response.data.data
}

export async function getPurchaseOrderDetail(poNo: string): Promise<PurchaseOrderDetailResponse> {
  const response = await http.get<ApiResponse<PurchaseOrderDetailResponse>>(
    `/v1/procurement/orders/${encodeURIComponent(poNo.trim())}`,
  )
  return response.data.data
}

export interface PoSubmitOptions {
  draftKey?: string
  onConflictResolved?: (data: CalcAndSubmitPoResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export async function calcOrSubmitPurchaseOrder(
  payload: CalcAndSubmitPoRequest,
  options?: PoSubmitOptions,
): Promise<CalcAndSubmitPoResponse> {
  const poNo = payload.po_no?.trim() || ''
  const scheduleCode = payload.schedule_code?.trim() || ''
  const spuCode = payload.spu_code?.trim() || ''
  const fetchLatest = poNo
    ? async () => {
        const latest = await getPurchaseOrderDetail(poNo)
        return {
          version: latest.order.version,
          record: latest.order as unknown as Record<string, unknown>,
        }
      }
    : payload.step === 'LIVE_TIER' && scheduleCode && spuCode
      ? async () => {
          const pageData = await listLiveSalesTiers({
            schedule_code: scheduleCode,
            spu_code: spuCode,
            page: 1,
            page_size: 1,
          })
          const latest = pageData.records[0]
          return {
            version: latest?.version ?? (payload.version ?? 1),
            record: (latest ?? {}) as unknown as Record<string, unknown>,
          }
        }
      : undefined
  const response = await http.post<ApiResponse<CalcAndSubmitPoResponse>>(
    '/v1/procurement/orders/calc-and-submit',
    payload,
    {
      timeout: 30000,
      meta: {
        skipIdempotency: payload.step === 'CALC_PREVIEW' || payload.step === 'FORECAST',
        draftKey:
          payload.step === 'CREATE_SUBMIT_PO'
            ? options?.draftKey ?? `page013:po-submit:${payload.spu_code || 'new'}`
            : undefined,
        draftLabel: `采购下单 ${payload.spu_code || poNo}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel:
          payload.step === 'LIVE_TIER'
            ? `播后销量分层 ${scheduleCode} ${spuCode}`.trim()
            : `采购单 ${poNo || spuCode}`.trim(),
        fetchLatest,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<CalcAndSubmitPoResponse>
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

export async function listInboundDiffs(
  query: ListInboundDiffsQuery = {},
): Promise<PaginatedData<InboundDiffItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.po_no && query.po_no.trim()) {
    params.po_no = query.po_no.trim()
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.reconcile_status) {
    params.reconcile_status = query.reconcile_status
  }
  if (query.timeout_only) {
    params.timeout_only = true
  }
  if (query.over_tolerance_only) {
    params.over_tolerance_only = true
  }
  const response = await http.get<ApiResponse<PaginatedData<InboundDiffItem>>>(
    '/v1/procurement/inbound-diffs',
    { params },
  )
  return response.data.data
}

export async function runFulfillmentOrReconcile(
  payload: FulfillmentAndInboundRequest,
  options?: {
    onConflictResolved?: (data: FulfillmentAndInboundResponse) => void
  },
): Promise<FulfillmentAndInboundResponse> {
  const poNo = payload.po_no?.trim() || ''
  const response = await http.post<ApiResponse<FulfillmentAndInboundResponse>>(
    '/v1/procurement/fulfillment-and-inbound-diff',
    payload,
    {
      timeout: 30000,
      meta:
        payload.mode === 'FOLLOW_DELIVERY' && poNo
          ? {
              draftKey: `page013:po-delay:${poNo}`,
              draftLabel: `采购单交期跟进 ${poNo}`,
              draftPayload: payload as unknown as Record<string, unknown>,
              conflictEntityLabel: `采购单交期 ${poNo}`,
              fetchLatest: async () => {
                const latest = await getPurchaseOrderDetail(poNo)
                return {
                  version: latest.order.version,
                  record: latest.order as unknown as Record<string, unknown>,
                }
              },
              onConflictResolved: options?.onConflictResolved
                ? (res: AxiosResponse) => {
                    const envelope = res.data as ApiResponse<FulfillmentAndInboundResponse>
                    if (envelope?.data) {
                      options.onConflictResolved?.(envelope.data)
                    }
                  }
                : undefined,
            }
          : undefined,
    },
  )
  return response.data.data
}

export async function importWmsInboundExcel(file: File): Promise<WmsExcelImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<WmsExcelImportResponse>>(
    '/v1/procurement/inbound-diffs/import-wms',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

function escapeCsvCell(val: unknown): string {
  const text = String(val ?? '')
  if (text.includes(',') || text.includes('"') || text.includes('\n')) {
    return `"${text.replace(/"/g, '""')}"`
  }
  return text
}

/**
 * 导出超 ±3% 净入库容差与 24h 超时未入库清单 CSV（UTF-8 BOM，严格遵守 RULE-036 成本零泄漏）
 */
export function buildInboundDiscrepancyCsv(rows: InboundDiffItem[], maskCostPrice: boolean): string {
  const headers = [
    '采购单号',
    'SPU货号',
    'SKU编码',
    '核准采购量',
    '供应商发货数',
    '出货偏差率(%)',
    '仓库良品入库',
    '采购退货出库',
    '净入库(良品-采退)',
    '容差偏差率(%)',
    '允许容差阈值(%)',
    '物流签收时间',
    '首次入库时间',
    '24h超时未入库',
    '对账状态',
    '备注与异常原因',
  ]
  if (!maskCostPrice) {
    headers.push('扣款金额')
  }

  const lines: string[] = [headers.map(escapeCsvCell).join(',')]
  for (const row of rows) {
    const cells: unknown[] = [
      row.po_no,
      row.spu_code,
      row.sku_code,
      row.ordered_qty,
      row.supplier_shipped_qty,
      row.shipment_diff_rate,
      row.warehouse_inbound_good_qty,
      row.purchase_return_out_qty,
      row.net_inbound_qty,
      row.tolerance_diff_rate,
      row.applied_tolerance_limit_pct,
      row.logistics_signed_at ?? '',
      row.first_inbound_at ?? '',
      row.inbound_timeout_24h ? '是' : '否',
      row.reconcile_status,
      row.follow_and_diff_remark,
    ]
    if (!maskCostPrice) {
      cells.push(row.deduction_amount ?? '')
    }
    lines.push(cells.map(escapeCsvCell).join(','))
  }
  return `\uFEFF${lines.join('\n')}`
}
