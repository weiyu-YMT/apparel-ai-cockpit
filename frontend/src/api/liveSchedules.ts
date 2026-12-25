import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type LiveChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type LiveScheduleAction = 'SUBMIT_CHECK' | 'HEAD_AUDIT' | 'DEADLINE_PATROL'
export type LiveAuditStatus = 'FILLING' | 'RETURNED_FIX' | 'APPROVED_FOR_LIVE'

export interface LiveScheduleItemInput {
  spu_code: string
  live_planned_price?: string | number | null
  planned_stock_qty?: number | null
  handcard_selling_points?: string | null
  supplier_weekly_capacity?: number | null
  version?: number | null
}

export interface LiveScheduleSubmitAuditRequest {
  action: LiveScheduleAction
  schedule_code?: string | null
  channel_code?: LiveChannelCode
  live_start_at?: string | null
  submit_deadline?: string | null
  items?: LiveScheduleItemInput[]
  allow_late_override?: boolean
  operator_note?: string | null
}

export interface LiveScheduleRejectedItem {
  schedule_code: string
  spu_code: string
  spu_name: string
  field_completion_rate: number
  audit_status: LiveAuditStatus
  reject_reasons: string[]
  ticket_no: string | null
}

export interface SupplierCapacitySyncItem {
  spu_code: string
  supplier_code: string
  supplier_name: string
  previous_weekly_capacity: number
  new_weekly_capacity: number
}

export interface LiveScheduleItemDetail {
  id: number
  schedule_code: string
  channel_code: string
  live_start_at: string
  submit_deadline: string
  spu_id: number
  spu_code: string
  spu_name: string
  standard_title: string
  master_status: string
  promotion_paused: boolean
  live_planned_price: string | null
  tag_orig_price_max: string | null
  daily_sell_price_min: string | null
  promo_floor_price_min: string | null
  welfare_active: boolean
  welfare_price_min: string | null
  price_freeze_flag: boolean
  planned_stock_qty: number | null
  available_sellable_qty: number
  inventory_snapshot_available: boolean
  handcard_selling_points: string | null
  supplier_code: string | null
  supplier_name: string | null
  supplier_weekly_capacity: number | null
  field_completion_rate: number
  consistency_check_json: Record<string, unknown>
  reject_reasons: string[]
  warnings: string[]
  ticket_no: string | null
  audit_status: LiveAuditStatus
  is_overdue: boolean
  version: number
  created_at: string
  updated_at: string
}

export interface LiveScheduleSessionSummary {
  schedule_code: string
  channel_code: string
  live_start_at: string
  submit_deadline: string
  total_items: number
  approved_count: number
  filling_count: number
  returned_count: number
  completion_rate: number
  is_past_deadline: boolean
  latest_updated_at: string
}

export interface LiveScheduleSessionDetail {
  schedule_code: string
  channel_code: string
  live_start_at: string
  submit_deadline: string
  total_items: number
  approved_count: number
  filling_count: number
  returned_count: number
  completion_rate: number
  is_past_deadline: boolean
  items: LiveScheduleItemDetail[]
}

export interface LiveScheduleSubmitAuditResponse {
  api_id: string
  action: LiveScheduleAction
  schedule_id: string
  schedule_code: string
  channel_code: string
  live_start_at: string | null
  submit_deadline: string | null
  completion_rate: number
  total_items: number
  approved_count: number
  filling_count: number
  returned_count: number
  passed_spus: string[]
  rejected_spus: LiveScheduleRejectedItem[]
  synced_supplier_capacities: SupplierCapacitySyncItem[]
  items: LiveScheduleItemDetail[]
  audit_log_id: number | null
  operated_at: string
}

export interface ListLiveSchedulesQuery extends PaginationQuery {
  keyword?: string
  channel_code?: string
  audit_status?: string
}

export interface PausedSpuBlockDetail {
  message: string
  paused_spu_codes: string[]
}

/**
 * 提取 42211 (PROMOTION_PAUSED_SPU_BLOCKED) 暂停推广商品硬拦截明细
 */
export function extractPausedSpuBlockError(err: unknown): PausedSpuBlockDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.PROMOTION_PAUSED_SPU_BLOCKED) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const codes = Array.isArray(raw.paused_spu_codes)
    ? raw.paused_spu_codes.map(String)
    : typeof raw.spu_code === 'string'
      ? [raw.spu_code]
      : []

  return {
    message: err.message,
    paused_spu_codes: codes,
  }
}

/**
 * 合并单条排期项的 reject_reasons 与 consistency_check_json 细分原因，去重展示
 */
export function extractItemCheckReasons(item: LiveScheduleItemDetail): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  const pushList = (list: unknown) => {
    if (!Array.isArray(list)) {
      return
    }
    for (const entry of list) {
      const text = String(entry ?? '').trim()
      if (text && !seen.has(text)) {
        seen.add(text)
        out.push(text)
      }
    }
  }

  pushList(item.reject_reasons)
  const check = item.consistency_check_json
  if (check && typeof check === 'object') {
    pushList(check.reject_reasons)
    pushList(check.reasons)
    pushList(check.missing_fields)
    pushList(check.price_errors)
    pushList(check.stock_errors)
    pushList(check.handcard_errors)
  }
  return out
}

export async function listLiveSchedules(
  query: ListLiveSchedulesQuery = {},
): Promise<PaginatedData<LiveScheduleSessionSummary>> {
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
  if (query.audit_status) {
    params.audit_status = query.audit_status
  }
  const response = await http.get<ApiResponse<PaginatedData<LiveScheduleSessionSummary>>>(
    '/v1/live-schedules',
    { params },
  )
  return response.data.data
}

export async function getLiveScheduleDetail(
  scheduleCode: string,
): Promise<LiveScheduleSessionDetail> {
  const response = await http.get<ApiResponse<LiveScheduleSessionDetail>>(
    `/v1/live-schedules/${encodeURIComponent(scheduleCode.trim())}`,
  )
  return response.data.data
}

export interface LiveScheduleSubmitOptions {
  draftKey?: string
  onConflictResolved?: (data: LiveScheduleSubmitAuditResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export async function submitOrAuditLiveSchedule(
  payload: LiveScheduleSubmitAuditRequest,
  options?: LiveScheduleSubmitOptions,
): Promise<LiveScheduleSubmitAuditResponse> {
  const scheduleCode = payload.schedule_code?.trim() || ''
  const response = await http.post<ApiResponse<LiveScheduleSubmitAuditResponse>>(
    '/v1/live-schedules/submit-and-audit',
    payload,
    {
      meta: {
        draftKey: options?.draftKey ?? `live-schedule:${scheduleCode || 'new'}`,
        draftLabel: `直播排期 ${scheduleCode || '新建场次'}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `直播排期 ${scheduleCode || ''}`.trim(),
        fetchLatest: scheduleCode
          ? async () => {
              const latest = await getLiveScheduleDetail(scheduleCode)
              const maxVer = latest.items.reduce((acc, item) => Math.max(acc, item.version), 1)
              return {
                version: maxVer,
                record: latest as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<LiveScheduleSubmitAuditResponse>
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
