import http, { ApiBizError, BIZ_ERROR_CODES, type ApiResponse } from './http'

/**
 * 精确对齐 DDL prod_sample_garment.sample_status 9 类状态枚举
 */
export type SampleStatus =
  | 'IN_LIBRARY'
  | 'PENDING_CONFIRM'
  | 'PENDING_SHOOTING'
  | 'BORROWED_LIVE'
  | 'PENDING_RETURN'
  | 'RETURNED_SUPPLIER'
  | 'MISSING_NOT_FOUND'
  | 'DAMAGED'
  | 'LOST'

export type SampleLoanAction =
  | 'BORROW'
  | 'RETURN_OK'
  | 'REPORT_ABNORMAL'
  | 'FOLLOW_ABNORMAL'
  | 'RETURN_SUPPLIER'
  | 'DAILY_PATROL'

export type SampleAbnormalStatus = 'DAMAGED' | 'LOST' | 'MISSING_NOT_FOUND'
export type SampleBorrowPurpose = 'SHOOTING' | 'LIVE' | 'CONFIRM' | 'RETURN_PENDING'

export interface SampleStatusMeta {
  value: SampleStatus
  label: string
  tagType: 'success' | 'warning' | 'danger' | 'info' | 'primary'
}

export const SAMPLE_STATUS_LIST: readonly SampleStatusMeta[] = [
  { value: 'IN_LIBRARY', label: '在库可用', tagType: 'success' },
  { value: 'PENDING_CONFIRM', label: '待确认', tagType: 'primary' },
  { value: 'PENDING_SHOOTING', label: '借出拍摄', tagType: 'primary' },
  { value: 'BORROWED_LIVE', label: '借出直播', tagType: 'warning' },
  { value: 'PENDING_RETURN', label: '待归还', tagType: 'warning' },
  { value: 'RETURNED_SUPPLIER', label: '已退供应商', tagType: 'info' },
  { value: 'MISSING_NOT_FOUND', label: '找不到', tagType: 'danger' },
  { value: 'DAMAGED', label: '已损坏', tagType: 'danger' },
  { value: 'LOST', label: '已丢失', tagType: 'danger' },
]

export const SAMPLE_STATUS_MAP: Readonly<Record<string, SampleStatusMeta>> = Object.fromEntries(
  SAMPLE_STATUS_LIST.map((item) => [item.value, item]),
)

export interface SampleCreateRequest {
  sample_code?: string | null
  spu_code?: string | null
  spu_id?: number | null
  temp_style_name?: string | null
  color_name?: string
  size_code?: string
  supplier_id?: number | null
  storage_zone: string
  condition_remark?: string
}

export interface SampleCreateResponse {
  sample_id: number
  sample_code: string
  status: string
  sample_status: SampleStatus | string
  temp_style_name: string
  storage_zone: string
  qr_label_payload: string
  loan_log_id: number
  audit_log_id: number
  version: number
}

export interface SampleLoanLogItem {
  id: number
  sample_id: number
  action_type: string
  borrower_user_id: number
  borrower_name: string
  loan_purpose: string | null
  from_status: string
  to_status: string
  condition_remark: string
  created_at: string
}

export interface SampleGarmentItem {
  id: number
  sample_code: string
  spu_id: number | null
  spu_code: string | null
  temp_style_name: string
  supplier_id: number | null
  storage_zone: string
  status: string
  sample_status: SampleStatus | string
  current_holder_id: number | null
  current_holder_name: string
  expected_return_at: string | null
  is_overdue: boolean
  abnormal_detected_at: string | null
  abnormal_follow_note: string | null
  escalated_to_head: boolean
  qr_label_payload: string
  version: number
  created_at: string
  updated_at: string
}

export interface SampleGarmentDetail extends SampleGarmentItem {
  loan_logs: SampleLoanLogItem[]
}

export interface SampleLedgerStats {
  total_count: number
  in_library_count: number
  borrowed_active_count: number
  overdue_count: number
  abnormal_count: number
}

export interface SampleLedgerPage {
  total: number
  page: number
  page_size: number
  stats: SampleLedgerStats
  records: SampleGarmentItem[]
}

export interface SampleLoanAndPatrolRequest {
  action: SampleLoanAction
  sample_code?: string | null
  borrower_user_id?: number | null
  purpose?: SampleBorrowPurpose
  expected_return_at?: string | null
  abnormal_status?: SampleAbnormalStatus
  remark?: string
  version?: number | null
}

export interface SampleLoanAndPatrolResponse {
  action: SampleLoanAction
  sample_code: string | null
  prev_status: string | null
  current_status: string | null
  current_holder_id: number | null
  current_holder_name: string | null
  expected_return_at: string | null
  loan_log_id: number | null
  new_version: number | null
  version: number | null
  reminded_sample_codes: string[]
  escalated_sample_codes: string[]
  escalated_tickets: string[]
  audit_log_id: number | null
}

export interface ListSamplesQuery {
  sample_status?: string
  storage_zone?: string
  holder_user_id?: number
  keyword?: string
  overdue_only?: boolean
  abnormal_only?: boolean
  page?: number
  page_size?: number
}

export interface SampleBorrowConflictDetail {
  sample_code: string
  current_status: string
  current_holder_id: number | null
  current_holder_name: string
  expected_return_at: string | null
  message: string
}

/**
 * 提取 40905 (SAMPLE_ALREADY_BORROWED) 并发抢借冲突中的当前持有人与预计归还时间
 */
export function extractSampleBorrowConflict(err: unknown): SampleBorrowConflictDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SAMPLE_ALREADY_LOANED) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const holderName =
    typeof raw.current_holder_name === 'string' && raw.current_holder_name.trim()
      ? raw.current_holder_name.trim()
      : '他人'
  const currentStatus =
    typeof raw.current_status === 'string' && raw.current_status.trim()
      ? raw.current_status.trim()
      : ''
  const expectedReturnAt =
    typeof raw.expected_return_at === 'string' && raw.expected_return_at.trim()
      ? raw.expected_return_at.trim()
      : null
  const sampleCode =
    typeof raw.sample_code === 'string' && raw.sample_code.trim() ? raw.sample_code.trim() : ''
  const holderId =
    typeof raw.current_holder_id === 'number' ? raw.current_holder_id : null

  return {
    sample_code: sampleCode,
    current_status: currentStatus,
    current_holder_id: holderId,
    current_holder_name: holderName,
    expected_return_at: expectedReturnAt,
    message: err.message,
  }
}

export function formatSampleStatusLabel(status: string | null | undefined): string {
  if (!status) {
    return '-'
  }
  return SAMPLE_STATUS_MAP[status]?.label ?? status
}

export async function listSamples(query: ListSamplesQuery = {}): Promise<SampleLedgerPage> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.sample_status) {
    params.sample_status = query.sample_status
  }
  if (query.storage_zone && query.storage_zone.trim()) {
    params.storage_zone = query.storage_zone.trim()
  }
  if (typeof query.holder_user_id === 'number') {
    params.holder_user_id = query.holder_user_id
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.overdue_only) {
    params.overdue_only = true
  }
  if (query.abnormal_only) {
    params.abnormal_only = true
  }

  const response = await http.get<ApiResponse<SampleLedgerPage>>('/v1/samples', { params })
  return response.data.data
}

export async function getSampleDetail(sampleCode: string): Promise<SampleGarmentDetail> {
  const response = await http.get<ApiResponse<SampleGarmentDetail>>(
    `/v1/samples/${encodeURIComponent(sampleCode.trim())}`,
  )
  return response.data.data
}

export async function inboundSample(payload: SampleCreateRequest): Promise<SampleCreateResponse> {
  const response = await http.post<ApiResponse<SampleCreateResponse>>('/v1/samples', payload)
  return response.data.data
}

export async function loanOrPatrolSample(
  payload: SampleLoanAndPatrolRequest,
): Promise<SampleLoanAndPatrolResponse> {
  const response = await http.post<ApiResponse<SampleLoanAndPatrolResponse>>(
    '/v1/samples/loan-and-patrol',
    payload,
  )
  return response.data.data
}
