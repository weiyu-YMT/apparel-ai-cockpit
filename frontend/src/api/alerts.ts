import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type AlertSeverity = 'HIGH' | 'MEDIUM' | 'LOW'

export type AlertTicketStatus =
  | 'DETECTED'
  | 'DISPATCHED'
  | 'RECTIFYING'
  | 'PENDING_REVIEW'
  | 'REJECTED_REOPEN'
  | 'CLOSED'
  | 'FALSE_POSITIVE_ARCHIVED'

export type AlertWorkflowAction =
  | 'SUBMIT_RECTIFY'
  | 'APPROVE_CLOSE'
  | 'REJECT_REOPEN'
  | 'ARCHIVE_FALSE_POSITIVE'

export interface AlertTicketItem {
  id: number
  ticket_no: string
  rule_code: string
  orig_no: string
  dept_name: string
  dept_code: string
  check_title: string
  severity_level: AlertSeverity | string
  target_entity_type: string
  target_entity_key: string
  target_spu: string | null
  error_summary: string
  error_detail: string
  ai_evidence_snapshot_json: Record<string, unknown>
  hit_count: number
  resp_role: string
  assignee_user_id: number
  resp_user_name: string
  notify_targets: string
  notify_roles_snapshot: string
  gm_supervised_flag: boolean
  supervise_instruction: string | null
  status: AlertTicketStatus | string
  ticket_status: AlertTicketStatus | string
  sla_deadline: string
  is_overdue: boolean
  rectify_summary: string | null
  rectify_attachments_json: string[]
  reviewer_user_id: number | null
  compliance_reviewer_id: number | null
  requires_compliance_dual_sign: boolean
  reject_count: number
  closed_at: string | null
  version: number
  created_at: string
  updated_at: string
}

export interface ListAlertsQuery extends PaginationQuery {
  severity?: AlertSeverity | ''
  dept_code?: string
  rule_code?: string
  status?: AlertTicketStatus | ''
  overdue_only?: boolean
  active_only?: boolean
  target_entity_key?: string
  spu_code?: string
}

export interface AlertSuperviseRequest {
  assignee_user_id?: number | null
  supervise_comment: string
  sla_deadline?: string | null
  version: number
}

export interface AlertSuperviseResponse {
  ticket_no: string
  status: string
  ticket_status: string
  assignee_user_id: number
  assignee_name: string
  gm_supervised_flag: boolean
  supervised_by: string
  supervised_at: string
  supervise_instruction: string
  sla_deadline: string
  im_push_status: string
  audit_log_id: number
  new_version: number
  version: number
}

export interface AlertRectifyOrReviewRequest {
  action: AlertWorkflowAction
  comment: string
  attachment_urls?: string[]
  linked_script_id?: number | null
  version: number
}

export interface AlertWorkflowResponse {
  ticket_no: string
  prev_status: string
  current_status: string
  closed_at: string | null
  reviewer_name: string | null
  reviewer_user_id: number | null
  compliance_reviewer_id: number | null
  dual_sign_pending: boolean
  pending_role: string | null
  note: string | null
  reject_count: number
  audit_log_id: number
  new_version: number
  version: number
}

export interface AlertMutationOptions<TRes> {
  draftKey?: string
  onConflictResolved?: (data: TRes) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export function extractRedSlaWindowError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.RED_SLA_OUT_OF_WINDOW ? err.message : null
}

export function extractSelfReviewError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN ? err.message : null
}

export function extractDualSignRequiredError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.DUAL_SIGN_REQUIRED ? err.message : null
}

export function extractMissingEvidenceError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.MISSING_RECTIFY_EVIDENCE ? err.message : null
}

export function extractDualLoopCloseError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.DUAL_LOOP_CLOSE_UNMET ? err.message : null
}

export async function listAlerts(
  query: ListAlertsQuery = {},
): Promise<PaginatedData<AlertTicketItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.severity) {
    params.severity = query.severity
  }
  if (query.dept_code && query.dept_code.trim()) {
    params.dept_code = query.dept_code.trim()
  }
  if (query.rule_code && query.rule_code.trim()) {
    params.rule_code = query.rule_code.trim()
  }
  if (query.status) {
    params.status = query.status
  }
  if (query.overdue_only) {
    params.overdue_only = true
  }
  if (query.active_only) {
    params.active_only = true
  }
  if (query.target_entity_key && query.target_entity_key.trim()) {
    params.target_entity_key = query.target_entity_key.trim()
  } else if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query.sort_by) {
    params.sort_by = query.sort_by
  }
  if (query.sort_order) {
    params.sort_order = query.sort_order
  }
  const response = await http.get<ApiResponse<PaginatedData<AlertTicketItem>>>('/v1/alerts', {
    params,
  })
  return response.data.data
}

export async function getAlertDetail(ticketNo: string): Promise<AlertTicketItem> {
  const response = await http.get<ApiResponse<AlertTicketItem>>(
    `/v1/alerts/${encodeURIComponent(ticketNo.trim())}`,
  )
  return response.data.data
}

/**
 * API-004 POST /api/v1/alerts/{ticket_no}/supervise（接入 40901 自动拉新 + 断网草稿保护 + 幂等键）
 */
export async function superviseAlert(
  ticketNo: string,
  payload: AlertSuperviseRequest,
  options?: AlertMutationOptions<AlertSuperviseResponse>,
): Promise<AlertSuperviseResponse> {
  const normNo = ticketNo.trim()
  const response = await http.post<ApiResponse<AlertSuperviseResponse>>(
    `/v1/alerts/${encodeURIComponent(normNo)}/supervise`,
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page003:supervise:${normNo}`,
        draftLabel: `异常工单督办 ${normNo}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `异常工单 ${normNo}`,
        fetchLatest: async () => {
          const latest = await getAlertDetail(normNo)
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<AlertSuperviseResponse>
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
 * API-008 POST /api/v1/alerts/{ticket_no}/rectify-or-review（接入 40901 自动拉新 + 断网草稿保护 + 幂等键）
 */
export async function rectifyOrReviewAlert(
  ticketNo: string,
  payload: AlertRectifyOrReviewRequest,
  options?: AlertMutationOptions<AlertWorkflowResponse>,
): Promise<AlertWorkflowResponse> {
  const normNo = ticketNo.trim()
  const response = await http.post<ApiResponse<AlertWorkflowResponse>>(
    `/v1/alerts/${encodeURIComponent(normNo)}/rectify-or-review`,
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page003:workflow:${normNo}:${payload.action}`,
        draftLabel: `异常工单整改/复核 ${normNo}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `异常工单 ${normNo}`,
        fetchLatest: async () => {
          const latest = await getAlertDetail(normNo)
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<AlertWorkflowResponse>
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

export function formatAlertStatusLabel(status: string): string {
  const map: Record<string, string> = {
    DETECTED: '已触发待派发',
    DISPATCHED: '已派发待整改',
    RECTIFYING: '整改处理中',
    PENDING_REVIEW: '待主管/合规复核',
    REJECTED_REOPEN: '复核驳回重改',
    CLOSED: '已复核闭环',
    FALSE_POSITIVE_ARCHIVED: '误报已归档',
  }
  return map[status] ?? status
}

export function alertStatusTagType(
  status: string,
): 'danger' | 'warning' | 'success' | 'info' | 'primary' {
  if (status === 'REJECTED_REOPEN' || status === 'DETECTED') {
    return 'danger'
  }
  if (status === 'DISPATCHED' || status === 'RECTIFYING') {
    return 'warning'
  }
  if (status === 'PENDING_REVIEW') {
    return 'primary'
  }
  if (status === 'CLOSED') {
    return 'success'
  }
  return 'info'
}
