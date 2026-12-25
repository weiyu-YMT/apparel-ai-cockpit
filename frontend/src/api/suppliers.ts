import type { AxiosResponse } from 'axios'
import http, {
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type SupplierActionMode = 'SAVE_ONE' | 'WEEKLY_PATROL'
export type SupplierType = 'NEW' | 'EXISTING'
export type SupplierProfileStatus =
  | 'DRAFT'
  | 'INCOMPLETE_WARNING'
  | 'ACTIVE'
  | 'PAUSED'
  | 'ELIMINATED'

export interface SupplierSaveAndPatrolRequest {
  mode: SupplierActionMode
  supplier_id?: number | null
  version?: number | null
  supplier_code?: string | null
  supplier_name?: string | null
  supplier_type?: SupplierType
  credit_code?: string | null
  license_url?: string[]
  license_expire_date?: string | null
  main_category?: string
  weekly_capacity_qty?: number
  standard_lead_days?: number
  /** RULE-036 商业条款：仅成本授权角色可查看/编辑；非授权角色保存时禁止传入以保留原条款 */
  settlement_terms_json?: Record<string, unknown> | null
  qc_contact_info?: string
  supplier_codes?: string[]
}

export interface SupplierProfileItem {
  id: number
  supplier_code: string
  supplier_name: string
  supplier_type: SupplierType | string
  credit_code: string | null
  license_url: string[]
  license_expire_date: string | null
  license_expired: boolean
  main_category: string
  weekly_capacity_qty: number
  standard_lead_days: number
  settlement_terms_json?: Record<string, unknown> | null
  qc_contact_info: string
  completeness_rate: number
  missing_fields: string[]
  status: SupplierProfileStatus | string
  profile_status: SupplierProfileStatus | string
  version: number
  created_at: string
  updated_at: string
}

export interface SupplierPatrolAlertItem {
  supplier_id: number
  supplier_code: string
  supplier_name: string
  completeness_rate: number
  missing_fields: string[]
  status: string
  alert_ticket_no: string
}

export interface SupplierSaveAndPatrolResponse {
  mode: SupplierActionMode
  supplier_id: number | null
  supplier_code: string | null
  completeness_rate: number | null
  missing_fields: string[]
  status: string | null
  alert_ticket_no: string | null
  version: number | null
  profile: SupplierProfileItem | null
  checked_count: number
  active_count: number
  warning_items: SupplierPatrolAlertItem[]
  audit_log_id: number | null
}

export interface ListSuppliersQuery extends PaginationQuery {
  keyword?: string
  profile_status?: string
  supplier_type?: string
}

/**
 * 供应商 7 项必填准入清单（严格对齐 backend/app/services/supplier_service.py RULE-015）
 */
export const SUPPLIER_SEVEN_REQUIRED_ITEMS = [
  { key: 'credit_code', label: '18位统一社会信用代码', matchToken: 'credit_code' },
  { key: 'license', label: '营业执照附件及有效到期日', matchToken: '营业执照' },
  { key: 'main_category', label: '主营品类', matchToken: 'main_category' },
  { key: 'weekly_capacity_qty', label: '周标准产能 (>0)', matchToken: 'weekly_capacity_qty' },
  { key: 'standard_lead_days', label: '标准交期天数 (>=1)', matchToken: 'standard_lead_days' },
  { key: 'settlement_terms_json', label: '结算方式与条款', matchToken: 'settlement_terms_json' },
  { key: 'qc_contact_info', label: '质检联系人与方式', matchToken: 'qc_contact_info' },
] as const

export async function listSuppliers(
  query: ListSuppliersQuery = {},
): Promise<PaginatedData<SupplierProfileItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.profile_status) {
    params.profile_status = query.profile_status
  }
  if (query.supplier_type) {
    params.supplier_type = query.supplier_type
  }

  const response = await http.get<ApiResponse<PaginatedData<SupplierProfileItem>>>(
    '/v1/suppliers',
    { params },
  )
  return response.data.data
}

export async function getSupplierDetail(supplierCode: string): Promise<SupplierProfileItem> {
  const response = await http.get<ApiResponse<SupplierProfileItem>>(
    `/v1/suppliers/${encodeURIComponent(supplierCode)}`,
  )
  return response.data.data
}

export interface SaveSupplierOptions {
  draftKey?: string
  onConflictResolved?: (data: SupplierSaveAndPatrolResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

/**
 * API-013 POST /api/v1/suppliers/save-and-patrol（SAVE_ONE 接入 40901 拉新 Diff 与断网草稿保护）
 */
export async function saveOrPatrolSupplier(
  payload: SupplierSaveAndPatrolRequest,
  options?: SaveSupplierOptions,
): Promise<SupplierSaveAndPatrolResponse> {
  const isSave = payload.mode === 'SAVE_ONE'
  const supplierCode = payload.supplier_code?.trim() || ''

  const response = await http.post<ApiResponse<SupplierSaveAndPatrolResponse>>(
    '/v1/suppliers/save-and-patrol',
    payload,
    isSave
      ? {
          meta: {
            draftKey: options?.draftKey ?? `supplier-profile:${supplierCode || 'new'}`,
            draftLabel: `供应商档案 ${supplierCode || payload.supplier_name || '新建'}`,
            draftPayload: payload as unknown as Record<string, unknown>,
            conflictEntityLabel: `供应商档案 ${supplierCode || payload.supplier_name || ''}`.trim(),
            fetchLatest: supplierCode
              ? async () => {
                  const latest = await getSupplierDetail(supplierCode)
                  return {
                    version: latest.version,
                    record: latest as unknown as Record<string, unknown>,
                  }
                }
              : undefined,
            onConflictResolved: options?.onConflictResolved
              ? (res: AxiosResponse) => {
                  const envelope = res.data as ApiResponse<SupplierSaveAndPatrolResponse>
                  if (envelope?.data) {
                    options.onConflictResolved?.(envelope.data)
                  }
                }
              : undefined,
            onConflictAdopted: options?.onConflictAdopted,
          },
        }
      : undefined,
  )
  return response.data.data
}
