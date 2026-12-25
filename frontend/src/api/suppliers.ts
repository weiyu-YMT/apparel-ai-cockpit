import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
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

// =========================================================================
// DEV-025 API-014: 供应商七类履约异常与五大重大事项串行双签枚举
// =========================================================================

export type SupplierIncidentType =
  | 'DELIVERY_DELAY'
  | 'DOC_ERROR'
  | 'PRICE_MISMATCH'
  | 'STOCK_MISMATCH'
  | 'SHORT_OR_WRONG_SHIP'
  | 'QUALITY_DEFECT'
  | 'AFTERSALE_TIMEOUT'

export type MajorChangeType =
  | 'NONE'
  | 'COOP_STATUS'
  | 'ELIMINATE'
  | 'PRICE_CHANGE'
  | 'DEDUCTION'
  | 'TERMS_CHANGE'

export type SupplierIncidentStatus =
  | 'OPEN'
  | 'RECTIFYING'
  | 'PENDING_DEPT_HEAD'
  | 'PENDING_GM'
  | 'CLOSED_EXECUTED'
  | 'REJECTED'

export type SupplierIncidentAction =
  | 'CREATE'
  | 'RECTIFY'
  | 'CLOSE_NORMAL'
  | 'DEPT_HEAD_APPROVE'
  | 'GM_APPROVE'
  | 'REJECT'
  | 'OVERDUE_PATROL'

export type ApprovalStage =
  | 'OPEN'
  | 'RECTIFYING'
  | 'PENDING_DEPT_HEAD'
  | 'PENDING_GM'
  | 'NORMAL_CLOSED'
  | 'DUAL_APPROVED_EXECUTED'
  | 'REJECTED'

export const SUPPLIER_INCIDENT_TYPES: readonly {
  code: SupplierIncidentType
  label: string
}[] = [
  { code: 'DELIVERY_DELAY', label: '交期延期' },
  { code: 'DOC_ERROR', label: '资料错误' },
  { code: 'PRICE_MISMATCH', label: '价格不一致' },
  { code: 'STOCK_MISMATCH', label: '库存不符' },
  { code: 'SHORT_OR_WRONG_SHIP', label: '少发错发' },
  { code: 'QUALITY_DEFECT', label: '质量问题' },
  { code: 'AFTERSALE_TIMEOUT', label: '售后处理超时' },
] as const

export const MAJOR_CHANGE_TYPES: readonly {
  code: MajorChangeType
  label: string
  isMajor: boolean
}[] = [
  { code: 'NONE', label: '非重大变更（普通履约整改）', isMajor: false },
  { code: 'COOP_STATUS', label: '合作准入 / 暂停调整（双签）', isMajor: true },
  { code: 'ELIMINATE', label: '淘汰停用拉黑（双签）', isMajor: true },
  { code: 'PRICE_CHANGE', label: '供货单价调整（双签）', isMajor: true },
  { code: 'DEDUCTION', label: '违约质量扣款（双签）', isMajor: true },
  { code: 'TERMS_CHANGE', label: '结算条款变更（双签）', isMajor: true },
] as const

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

export interface SupplierIncidentItem {
  id: number
  incident_no: string
  supplier_id: number
  supplier_code: string
  supplier_name: string
  supplier_profile_status: string
  related_spu_code: string | null
  related_po_no: string | null
  incident_type: SupplierIncidentType
  incident_type_label: string
  incident_desc: string
  rectify_result: string | null
  major_change_type: MajorChangeType
  major_change_label: string
  is_major_change: boolean
  target_profile_status: string | null
  /** RULE-036 sensitive fields physically stripped by backend for non-cost roles */
  deduction_amount?: string
  current_unit_cost_price?: string | null
  proposed_unit_cost_price?: string | null
  proposed_settlement_terms?: Record<string, unknown> | null
  change_payload_json?: Record<string, unknown>
  dept_head_approver_id: number | null
  dept_head_approver_name: string | null
  dept_head_approved_at: string | null
  gm_approver_id: number | null
  gm_approver_name: string | null
  gm_approved_at: string | null
  incident_status: SupplierIncidentStatus
  approval_stage: ApprovalStage
  is_overdue_48h: boolean
  elapsed_hours: string
  created_by: number
  created_by_name: string
  version: number
  created_at: string
  updated_at: string
}

export interface ListSupplierIncidentsQuery extends PaginationQuery {
  supplier_id?: number
  supplier_code?: string
  incident_type?: SupplierIncidentType | ''
  major_change_type?: MajorChangeType | ''
  incident_status?: SupplierIncidentStatus | ''
  overdue_only?: boolean
  keyword?: string
}

export interface SupplierIncidentWorkflowRequest {
  action: SupplierIncidentAction
  incident_id?: number | null
  version?: number | null
  supplier_id?: number | null
  related_spu_code?: string | null
  related_po_no?: string | null
  incident_type?: SupplierIncidentType | null
  incident_desc?: string
  rectify_result?: string
  major_change_type?: MajorChangeType
  deduction_amount?: string | number | null
  deduction_amt?: string | number | null
  proposed_unit_cost_price?: string | number | null
  target_profile_status?: 'ACTIVE' | 'PAUSED' | 'ELIMINATED' | null
  proposed_settlement_terms?: Record<string, unknown> | null
  approval_comment?: string
  overdue_hours?: number
}

export interface SupplierIncidentApproveRequest {
  action: 'DEPT_HEAD_APPROVE' | 'GM_APPROVE' | 'REJECT'
  approval_comment?: string
  version?: number | null
}

export interface SupplierIncidentWorkflowResponse {
  api_id: string
  action: SupplierIncidentAction
  incident_id: number | null
  incident_no: string | null
  status: SupplierIncidentStatus | null
  approval_stage: ApprovalStage | null
  supplier_updated: boolean
  ticket_no: string | null
  ticket_nos: string[]
  overdue_incident_nos: string[]
  checked_count: number
  incident: SupplierIncidentItem | null
  version: number | null
  audit_log_id: number | null
  operated_at: string
}

export interface IncidentMutationOptions {
  draftKey?: string
  onConflictResolved?: (data: SupplierIncidentWorkflowResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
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

export function extractIncidentGmOnlyError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.ONLY_GM_CAN_LOCK_ROI ? err.message : null
}

export function extractIncidentSelfReviewError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN ? err.message : null
}

export function extractIncidentDualSignError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.DUAL_SIGN_REQUIRED ? err.message : null
}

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

// =========================================================================
// DEV-025 API-014 履约异常与五大重大事项串行双签客户端
// =========================================================================

export async function listSupplierIncidents(
  query: ListSupplierIncidentsQuery = {},
): Promise<PaginatedData<SupplierIncidentItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.supplier_id !== undefined) {
    params.supplier_id = query.supplier_id
  }
  if (query.supplier_code && query.supplier_code.trim()) {
    params.supplier_code = query.supplier_code.trim()
  }
  if (query.incident_type) {
    params.incident_type = query.incident_type
  }
  if (query.major_change_type) {
    params.major_change_type = query.major_change_type
  }
  if (query.incident_status) {
    params.incident_status = query.incident_status
  }
  if (query.overdue_only) {
    params.overdue_only = true
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<PaginatedData<SupplierIncidentItem>>>(
    '/v1/suppliers/incidents',
    { params },
  )
  return response.data.data
}

export async function getSupplierIncidentDetail(incidentId: number): Promise<SupplierIncidentItem> {
  const response = await http.get<ApiResponse<SupplierIncidentItem>>(
    `/v1/suppliers/incidents/${incidentId}`,
  )
  return response.data.data
}

export async function runSupplierIncidentWorkflow(
  payload: SupplierIncidentWorkflowRequest,
  options?: IncidentMutationOptions,
): Promise<SupplierIncidentWorkflowResponse> {
  const incId = payload.incident_id
  const response = await http.post<ApiResponse<SupplierIncidentWorkflowResponse>>(
    '/v1/suppliers/incidents/workflow',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey:
          payload.action === 'CREATE'
            ? options?.draftKey ?? `page006:incident-create:${payload.supplier_id || 'new'}`
            : undefined,
        draftLabel: `供应商履约异常 ${incId ? `#${incId}` : '提报'}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `供应商履约异常单 #${incId ?? ''}`.trim(),
        fetchLatest:
          typeof incId === 'number'
            ? async () => {
                const latest = await getSupplierIncidentDetail(incId)
                return {
                  version: latest.version,
                  record: latest as unknown as Record<string, unknown>,
                }
              }
            : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<SupplierIncidentWorkflowResponse>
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

export async function approveSupplierIncident(
  incidentId: number,
  payload: SupplierIncidentApproveRequest,
  options?: IncidentMutationOptions,
): Promise<SupplierIncidentWorkflowResponse> {
  const response = await http.post<ApiResponse<SupplierIncidentWorkflowResponse>>(
    `/v1/suppliers/incidents/${incidentId}/approve`,
    payload,
    {
      timeout: 30000,
      meta: {
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `供应商履约重大双签单 #${incidentId}`,
        fetchLatest: async () => {
          const latest = await getSupplierIncidentDetail(incidentId)
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<SupplierIncidentWorkflowResponse>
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
