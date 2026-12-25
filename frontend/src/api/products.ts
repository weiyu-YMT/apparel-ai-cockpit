import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'
import type { FabricPartComposition } from '@/utils/apparelStandards'

export type SkinContactType = 'INFANT' | 'DIRECT_SKIN' | 'NON_DIRECT'
export type OriginType = 'DOMESTIC' | 'IMPORTED'
export type CraftComplexityTag =
  | 'REGULAR'
  | 'HOLLOW_LACE'
  | 'SHEER_MESH'
  | 'SEQUIN_REFLECT'
  | 'FUR_COMPLEX'
export type SafetyCategory = 'A' | 'B' | 'C'
export type ShipWindow = '24H' | '48H' | '3D' | '7D'
export type StockStageType = 'PURCHASE_UNARRIVED' | 'NEW_INBOUND' | 'OLD_RETURN_STOCK'
export type MasterStatus = 'DRAFT' | 'VALIDATED_ACTIVE' | 'ARCHIVED'
export type ErpSyncStatus = 'UNSYNCED' | 'PENDING_CONFIRM' | 'SYNCED' | 'DIFF_ABNORMAL'
export type ErpSyncMode = 'PUSH_SINGLE' | 'BATCH_PATROL' | 'CONFIRM_MANUAL_RECEIPT'

export interface SkuInputPayload {
  sku_code: string
  skc_color_code: string
  color_name: string
  size_code: string
  stock_stage_type?: StockStageType
  oversell_factor_k?: string | number
  safety_stock_threshold?: number
  is_clearance_no_replenish?: boolean
  tag_orig_price: string | number
  daily_sell_price: string | number
  promo_floor_price: string | number
  unit_cost_price?: string | number | null
  welfare_registered?: boolean
  welfare_price?: string | number | null
  welfare_valid_until?: string | null
}

export interface SpuSaveValidateRequest {
  spu_id?: number | null
  version?: number | null
  spu_code: string
  spu_name: string
  standard_title?: string
  category_path?: string | null
  category_code?: string | null
  skin_contact_type: SkinContactType
  origin_type: OriginType
  craft_complexity_tag: CraftComplexityTag
  exec_standard?: string
  safety_category: SafetyCategory
  qc_report_url?: string | null
  customs_decl_url?: string | null
  hangtag_img_url?: string | null
  fabric_composition_json?: FabricPartComposition[] | null
  size_table_json?: Record<string, unknown>
  care_and_selling_json?: Record<string, unknown>
  primary_supplier_id?: number | null
  default_ship_window: ShipWindow
  skus: SkuInputPayload[]
}

export interface SkuDetailItem {
  id: number
  spu_id: number
  spu_code: string
  skc_color_code: string
  color_name: string
  size_code: string
  sku_code: string
  stock_stage_type: string
  oversell_factor_k: string
  safety_stock_threshold: number
  is_clearance_no_replenish: boolean
  tag_orig_price: string
  daily_sell_price: string
  promo_floor_price?: string | null
  unit_cost_price?: string | null
  welfare_registered: boolean
  welfare_price?: string | null
  welfare_valid_until?: string | null
  price_freeze_flag: boolean
  version: number
}

export interface SpuSummaryItem {
  id: number
  spu_code: string
  spu_name: string
  standard_title: string
  category_path: string
  skin_contact_type: SkinContactType | string
  origin_type: OriginType | string
  craft_complexity_tag: CraftComplexityTag | string
  exec_standard: string
  safety_category: SafetyCategory | string
  erp_spu_code: string | null
  erp_sync_status: ErpSyncStatus | string
  promotion_paused: boolean
  master_status: MasterStatus | string
  std_check_status: string
  comp_check_status: string
  sku_count: number
  unit_cost_price?: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface SpuDetailItem {
  id: number
  spu_code: string
  spu_name: string
  standard_title: string
  category_path: string
  skin_contact_type: SkinContactType
  origin_type: OriginType
  craft_complexity_tag: CraftComplexityTag
  exec_standard: string
  safety_category: SafetyCategory
  qc_report_url: string | null
  customs_decl_url: string | null
  hangtag_img_url: string | null
  fabric_composition_json: FabricPartComposition[]
  size_table_json: Record<string, unknown>
  care_and_selling_json: Record<string, unknown>
  primary_supplier_id: number | null
  default_ship_window: ShipWindow
  erp_spu_code: string | null
  erp_sync_status: ErpSyncStatus | string
  promotion_paused: boolean
  master_status: MasterStatus | string
  std_check_status: string
  comp_check_status: string
  degraded_to_manual: boolean
  skus: SkuDetailItem[]
  version: number
  created_at: string
  updated_at: string
}

export interface SpuSaveValidateResponse {
  spu_id: number
  spu_code: string
  master_version: number
  version: number
  sku_count: number
  master_status: string
  validation_passed: boolean
  downstream_recheck_triggered: boolean
  affected_listing_count: number
  audit_log_id: number
  skus: SkuDetailItem[]
}

export interface ExcelRowError {
  row_index: number
  column_name: string
  raw_value: string
  error_msg: string
}

export interface SpuBatchImportResponse {
  imported_spu_count: number
  imported_sku_count: number
  spu_codes: string[]
  errors: ExcelRowError[]
}

export interface ComplianceValidateRequest {
  exec_standard: string
  safety_category: SafetyCategory
  qc_report_url?: string | null
  customs_decl_url?: string | null
  hangtag_img_url?: string | null
  hangtag_ocr_text?: string | null
  standard_title?: string | null
  fabric_composition_json?: FabricPartComposition[] | null
  manual_confirm?: boolean
  version?: number | null
}

export interface ComplianceValidateResponse {
  spu_code: string
  master_status: string
  std_check_status: 'PASS' | 'FAIL'
  comp_check_status: 'PASS' | 'FAIL'
  degraded_to_manual: boolean
  degraded_reason: string | null
  manual_checklist: string[]
  ocr_diff_warnings: string[]
  forbidden_words_hit: string[]
  normalized_title_suggestion: string
  downstream_recheck_triggered: boolean
  affected_listing_count: number
  new_version: number
  version: number
  audit_log_id: number
}

export interface ErpSnapshotInput {
  spu_code: string
  erp_spu_code?: string | null
  spu_name?: string
  sku_prices?: Record<string, string | number>
}

export interface ErpSyncAndCheckRequest {
  mode: ErpSyncMode
  spu_codes?: string[]
  manual_confirm?: boolean
  manual_erp_receipts?: Record<string, string>
  erp_snapshots?: ErpSnapshotInput[] | null
}

export interface ErpAbnormalSpuItem {
  spu_code: string
  diff_reason: string
  promotion_paused: boolean
  ticket_no: string
}

export interface ErpSyncAndCheckResponse {
  mode: ErpSyncMode
  adapter_mode: string
  preview_only: boolean
  synced_count: number
  synced_spu_codes: string[]
  unpaused_spu_codes: string[]
  diff_abnormal_spus: ErpAbnormalSpuItem[]
  degraded_to_excel: boolean
  fallback_error_code: number | null
  fallback_reason: string | null
  erp_export_file_url: string | null
  erp_export_package_name: string | null
  erp_draft_preview: Record<string, unknown>[]
  audit_log_id: number | null
}

export interface ListSpusQuery extends PaginationQuery {
  keyword?: string
  master_status?: string
  erp_sync_status?: string
  promotion_paused?: boolean | null
}

/**
 * 分页查询商品 SPU 主数据列表
 */
export async function listSpus(query: ListSpusQuery = {}): Promise<PaginatedData<SpuSummaryItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.master_status) {
    params.master_status = query.master_status
  }
  if (query.erp_sync_status) {
    params.erp_sync_status = query.erp_sync_status
  }
  if (typeof query.promotion_paused === 'boolean') {
    params.promotion_paused = query.promotion_paused
  }

  const response = await http.get<ApiResponse<PaginatedData<SpuSummaryItem>>>('/v1/products/spu', {
    params,
  })
  return response.data.data
}

/**
 * 读取单款 SPU + SKU 完整主数据详情（后端自动执行 RULE-036 成本物理脱敏）
 */
export async function getSpuDetail(spuCode: string): Promise<SpuDetailItem> {
  const response = await http.get<ApiResponse<SpuDetailItem>>(
    `/v1/products/spu/${encodeURIComponent(spuCode)}`,
  )
  return response.data.data
}

export interface SaveValidateOptions {
  draftKey?: string
  onConflictResolved?: (data: SpuSaveValidateResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

/**
 * API-009 保存并校验标准商品 SPU/SKU 主数据（自动接入 40901 拉新 Diff 合并与断网草稿保护）
 */
export async function saveValidateSpu(
  payload: SpuSaveValidateRequest,
  options?: SaveValidateOptions,
): Promise<SpuSaveValidateResponse> {
  const response = await http.post<ApiResponse<SpuSaveValidateResponse>>(
    '/v1/products/spu/save-validate',
    payload,
    {
      meta: {
        draftKey: options?.draftKey ?? `spu-master:${payload.spu_code || 'new'}`,
        draftLabel: `商品主数据 ${payload.spu_code || '新建款'}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `商品主数据 ${payload.spu_code}`,
        fetchLatest: payload.spu_code
          ? async () => {
              const latest = await getSpuDetail(payload.spu_code)
              return {
                version: latest.version,
                record: latest as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<SpuSaveValidateResponse>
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

/**
 * 从 42202 异常信封或正常响应体中提取 Spec 07 Ch4 标准 ExcelRowError 数组
 */
export function extractExcelErrorsFromError(err: unknown): ExcelRowError[] {
  if (!(err instanceof ApiBizError) || !err.data || typeof err.data !== 'object') {
    return []
  }
  const rawErrors = (err.data as Record<string, unknown>).errors
  if (!Array.isArray(rawErrors)) {
    return []
  }
  return rawErrors.filter(
    (item): item is ExcelRowError =>
      Boolean(item) &&
      typeof item === 'object' &&
      typeof (item as ExcelRowError).row_index === 'number' &&
      typeof (item as ExcelRowError).column_name === 'string' &&
      typeof (item as ExcelRowError).error_msg === 'string',
  )
}

/**
 * API-009 批量上传 .xlsx 模板导入 SPU/SKU 主数据
 */
export async function batchImportSpusExcel(file: File): Promise<SpuBatchImportResponse> {
  const formData = new FormData()
  formData.append('file', file)
  const response = await http.post<ApiResponse<SpuBatchImportResponse>>(
    '/v1/products/spu/batch-import',
    formData,
    {
      headers: {
        'Content-Type': 'multipart/form-data',
      },
      timeout: 30000,
    },
  )
  return response.data.data
}

/**
 * API-010 执行标准、GB 18401 安全类别、100.0% 洗唛成分与吊牌 OCR 防打假校验
 */
export async function complianceValidateSpu(
  spuCode: string,
  payload: ComplianceValidateRequest,
  options?: {
    onConflictResolved?: (data: ComplianceValidateResponse) => void
  },
): Promise<ComplianceValidateResponse> {
  const response = await http.post<ApiResponse<ComplianceValidateResponse>>(
    `/v1/products/${encodeURIComponent(spuCode)}/compliance-validate`,
    payload,
    {
      timeout: 20000,
      meta: {
        draftKey: `spu-compliance:${spuCode}`,
        draftLabel: `合规洗唛校验 ${spuCode}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `商品合规校验 ${spuCode}`,
        fetchLatest: async () => {
          const latest = await getSpuDetail(spuCode)
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<ComplianceValidateResponse>
              if (envelope?.data) {
                options.onConflictResolved?.(envelope.data)
              }
            }
          : undefined,
      },
    },
  )
  return response.data.data
}

/**
 * API-011 ERP 双通道同步、手工回执确认与已上架新款进度巡检
 */
export async function erpSyncAndCheck(
  payload: ErpSyncAndCheckRequest,
): Promise<ErpSyncAndCheckResponse> {
  const response = await http.post<ApiResponse<ErpSyncAndCheckResponse>>(
    '/v1/products/erp-sync-and-check',
    payload,
    {
      timeout: 30000,
    },
  )
  return response.data.data
}

export interface DownloadedBlobFile {
  blob: Blob
  filename: string
}

/**
 * 认证流式下载 ERP 导入兜底 Excel 包（自动携带 Bearer JWT，后端按 RULE-036 拦截越权下载 -cost.xlsx）
 */
export async function downloadErpPackage(packageNameOrUrl: string): Promise<DownloadedBlobFile> {
  let requestPath = packageNameOrUrl.trim()
  let fallbackFilename = 'erp-import-package.xlsx'

  if (requestPath.startsWith('/api/')) {
    fallbackFilename = decodeURIComponent(requestPath.split('/').pop() || fallbackFilename)
    requestPath = requestPath.slice('/api'.length)
  } else if (requestPath.startsWith('/v1/')) {
    fallbackFilename = decodeURIComponent(requestPath.split('/').pop() || fallbackFilename)
  } else {
    fallbackFilename = requestPath
    requestPath = `/v1/products/erp-packages/${encodeURIComponent(requestPath)}`
  }

  const response = await http.get<Blob>(requestPath, {
    responseType: 'blob',
    timeout: 30000,
  })

  const disposition = String(response.headers['content-disposition'] ?? '')
  const filenameMatch = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition)
  const filename = filenameMatch?.[1] ? decodeURIComponent(filenameMatch[1]) : fallbackFilename

  return {
    blob: response.data,
    filename,
  }
}

export function triggerBrowserBlobDownload(blob: Blob, filename: string): void {
  if (typeof document === 'undefined' || typeof URL === 'undefined') {
    return
  }
  const objectUrl = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(objectUrl)
}
