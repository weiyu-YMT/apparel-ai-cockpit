import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type ReviewChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type ProgressChannelCode = ReviewChannelCode | 'ALL_CHANNELS'
export type ReviewClusterMode = 'SELF_CLUSTER' | 'COMPETITOR_BENCHMARK'
export type ReviewInsightType = 'SELF_REVIEW_LOOK' | 'COMPETITOR_EVAL_BENCH'
export type ReviewSentiment = 'POSITIVE' | 'NEUTRAL' | 'NEGATIVE'
export type ProgressPeriodType = 'WEEKLY' | 'MONTHLY'
export type TaskCompletionStatus = 'COMPLETED' | 'IN_PROGRESS' | 'UNFINISHED' | 'DELAYED'
export type TeamProgressAction =
  | 'SAVE_DRAFT'
  | 'SUBMIT'
  | 'PATROL_CHECK'
  | 'PUBLISH'
  | 'REUSE'
  | 'PATROL_SOP_GAP'
export type WorkProgressStatus = 'DRAFT' | 'SUBMITTED' | 'ABNORMAL_UNEXPLAINED' | 'PUBLISHED'
export type KnowledgeCategory = 'SOP_REVIEW' | 'WEEKLY_SELLING_POINT' | 'AI_PROMPT_TEMPLATE'

// =====================================================================
// API-028: 3-Channel Hot-Style Masked Review Clustering (REQ-032)
// =====================================================================

export interface BuyerShowUrlInput {
  img_url: string
  is_face_privacy_masked?: boolean
  caption?: string
}

export interface ReviewInputItem {
  channel_code: ReviewChannelCode
  buyer_nick: string
  content: string
  rating?: number
  reviewed_at?: string | null
  platform_item_id?: string | null
  likes_cnt?: number
  buyer_show_urls?: Array<string | BuyerShowUrlInput>
}

export interface ReviewClusterRequest {
  mode: ReviewClusterMode
  spu_code: string
  period_code?: string | null
  channel_codes?: ReviewChannelCode[]
  reviews_payload?: ReviewInputItem[]
  competitor_brand?: string | null
  competitor_reviews_payload?: ReviewInputItem[]
  self_reviews_payload?: ReviewInputItem[]
  publish_now?: boolean
  version?: number | null
}

export interface ReviewBenchmarkDiffItem {
  theme_code: string
  theme_label: string
  self_neg_cnt: number
  self_neg_rate_pct: string
  comp_neg_cnt: number
  comp_neg_rate_pct: string
  diff_pp: string
  ratio_vs_competitor: string | null
  self_pos_rate_pct: string
  comp_pos_rate_pct: string
  is_self_only_pain_point: boolean
  is_differentiated_advantage: boolean
  self_evidence_quotes: string[]
  competitor_evidence_quotes: string[]
}

export interface ReviewThemeCluster {
  theme_code: string
  theme_label: string
  total_mentions: number
  positive_mentions: number
  negative_mentions: number
  positive_rate_pct: string
  negative_rate_pct: string
  sample_quotes: string[]
}

export interface ReviewPointItem {
  tag: string
  theme_label: string
  mention_cnt: number
  channel_sources: string[]
  sample_quotes: string[]
}

export interface MaskedLookImage {
  img_url: string
  channel_code: ReviewChannelCode
  buyer_nick_masked: string
  caption_masked: string
  likes_cnt: number
  is_face_privacy_masked: boolean
  privacy_mask_note: string
}

export interface MaskedReviewSample {
  review_id: string
  channel_code: ReviewChannelCode
  rating: number
  sentiment: ReviewSentiment
  theme_tags: string[]
  buyer_nick_masked: string
  content_masked: string
  pii_redacted_types: string[]
  reviewed_at: string
}

export interface PiiRedactionSummary {
  masked_phone_cnt: number
  masked_id_cnt: number
  masked_address_cnt: number
  masked_wechat_cnt: number
  masked_nick_cnt: number
}

export interface ReviewClusterResponse {
  api_id: string
  mode: ReviewClusterMode
  insight_id: number
  insight_type: string
  spu_code: string
  spu_name: string
  period_code: string
  channels_covered: string[]
  publish_status: 'DRAFT' | 'PUBLISHED'
  version: number
  total_reviews_cnt: number
  positive_cnt: number
  neutral_cnt: number
  negative_cnt: number
  positive_rate_pct: string
  negative_rate_pct: string
  theme_clusters: ReviewThemeCluster[]
  selling_points: ReviewPointItem[]
  buyer_pain_points: ReviewPointItem[]
  masked_look_imgs: MaskedLookImage[]
  masked_review_samples: MaskedReviewSample[]
  pii_redaction_summary: PiiRedactionSummary
  ai_action_advice: string
  degraded_to_manual: boolean
  benchmark_diffs: ReviewBenchmarkDiffItem[]
  /** DEV-032 COMPETITOR_BENCHMARK fields (optional for DEV-028 backward compatibility) */
  competitor_brand?: string | null
  competitor_shop_name?: string | null
  competitor_reviews_cnt?: number
  sample_size_insufficient?: boolean
  min_sample_size?: number
  self_only_pain_points?: ReviewBenchmarkDiffItem[]
  differentiated_advantages?: ReviewBenchmarkDiffItem[]
  chk005_ticket_no?: string | null
  audit_log_id: number | null
  operated_at: string
}

export interface ListReviewInsightsQuery extends PaginationQuery {
  spu_code?: string
  channel_code?: ReviewChannelCode | ''
  period_code?: string
  publish_status?: 'DRAFT' | 'PUBLISHED' | ''
  insight_type?: ReviewInsightType
  keyword?: string
}

// =====================================================================
// API-029: Weekly/Monthly Work Progress & CHK-013 Patrol (REQ-043)
// =====================================================================

export interface WorkProgressTaskInput {
  task_id?: string | null
  task_title: string
  completion_status: TaskCompletionStatus
  result_summary?: string
  delivery_link?: string | null
  unfinished_reason?: string
  expected_finish_date?: string | null
  upstream_ticket_no?: string | null
  next_action_plan?: string
}

export interface WorkProgressTaskItem {
  task_id: string
  task_title: string
  completion_status: TaskCompletionStatus
  result_summary: string
  delivery_link?: string | null
  unfinished_reason: string
  unfinished_reason_char_cnt: number
  is_reason_valid: boolean
  expected_finish_date?: string | null
  upstream_ticket_no?: string | null
  next_action_plan: string
}

export interface WorkProgressRecordItem {
  record_id: number
  record_code: string
  period_type: ProgressPeriodType
  period_code: string
  channel_code: ProgressChannelCode
  title: string
  owner_user_id: number
  owner_name: string
  status: WorkProgressStatus
  version: number
  total_tasks_cnt: number
  completed_tasks_cnt: number
  unfinished_tasks_cnt: number
  completion_rate: string
  unexplained_unfinished_cnt: number
  chk013_ticket_no: string | null
  tasks: WorkProgressTaskItem[]
  content_markdown: string
  updated_at: string
}

export interface WorkProgressListSummary {
  total_reports: number
  submitted_cnt: number
  abnormal_unexplained_cnt: number
  draft_cnt: number
  avg_completion_rate: string
}

export interface WorkProgressListResponse {
  total: number
  page: number
  page_size: number
  min_reason_len: number
  summary: WorkProgressListSummary
  records: WorkProgressRecordItem[]
}

export interface ListWorkProgressQuery extends PaginationQuery {
  period_type?: ProgressPeriodType | ''
  period_code?: string
  channel_code?: ProgressChannelCode | ''
  status?: WorkProgressStatus | ''
  keyword?: string
}

export interface KnowledgeEntryItem {
  record_id: number
  record_code: string
  knowledge_category: KnowledgeCategory | string
  record_category: string
  period_type: string
  period_code: string
  title: string
  content_markdown: string
  tags: string[]
  linked_rule_codes: string[]
  applicable_channels: string[]
  spu_code: string | null
  owner_user_id: number
  owner_name: string
  reuse_count: number
  status: string
  version: number
  updated_at: string
}

export interface KnowledgeBaseSummary {
  total_cnt: number
  sop_review_cnt: number
  weekly_selling_point_cnt: number
  ai_prompt_cnt: number
  total_reuse_cnt: number
}

export interface KnowledgeBaseListResponse {
  total: number
  page: number
  page_size: number
  summary: KnowledgeBaseSummary
  records: KnowledgeEntryItem[]
}

export interface ListKnowledgeBaseQuery extends PaginationQuery {
  category?: KnowledgeCategory | ''
  keyword?: string
  tag?: string
  linked_rule_code?: string
  status?: string
}

export interface SopGapItem {
  rule_code: string
  rule_desc: string
  dept_name: string
  severity_level: string
  repeat_cnt: number
  window_days: number
  covered_by_sop: boolean
  chk014_ticket_no: string | null
  sample_ticket_nos: string[]
}

export interface TeamProgressAndKnowledgeRequest {
  domain: 'WORK_PROGRESS' | 'KNOWLEDGE_BASE'
  action: TeamProgressAction
  record_id?: number | null
  period_type?: ProgressPeriodType
  period_code?: string
  channel_code?: ProgressChannelCode
  title?: string
  tasks?: WorkProgressTaskInput[]
  content_markdown?: string
  strict_validate_reason?: boolean
  knowledge_category?: KnowledgeCategory
  tags?: string[]
  linked_rule_codes?: string[]
  applicable_channels?: string[]
  spu_code?: string | null
  window_days?: number
  min_repeat_cnt?: number
  version?: number | null
}

export interface TeamProgressAndKnowledgeResponse {
  api_id: string
  domain: 'WORK_PROGRESS' | 'KNOWLEDGE_BASE'
  action: TeamProgressAction
  record_id: number | null
  record_code: string | null
  period_type: ProgressPeriodType | null
  period_code: string | null
  channel_code: ProgressChannelCode | null
  title: string | null
  owner_user_id: number | null
  owner_name: string | null
  status: WorkProgressStatus | null
  version: number | null
  min_reason_len: number
  total_tasks_cnt: number
  completed_tasks_cnt: number
  unfinished_tasks_cnt: number
  completion_rate: string
  unexplained_unfinished_cnt: number
  tasks: WorkProgressTaskItem[]
  content_markdown: string
  generated_tickets: string[]
  patrolled_records: WorkProgressRecordItem[]
  knowledge_item?: KnowledgeEntryItem | null
  knowledge_items: KnowledgeEntryItem[]
  sop_gaps?: SopGapItem[]
  audit_log_id: number | null
  operated_at: string
}

export interface OpsMutationOptions<T> {
  draftKey?: string
  onConflictResolved?: (data: T) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export function extractReviewChannelMismatchError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.REVIEW_CHANNEL_MISMATCH ? err.message : null
}

export function extractProgressReasonTooShortError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.PROGRESS_REASON_TOO_SHORT ? err.message : null
}

export async function listReviewInsights(
  query: ListReviewInsightsQuery = {},
): Promise<PaginatedData<ReviewClusterResponse>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.spu_code && query.spu_code.trim()) {
    params.spu_code = query.spu_code.trim()
  }
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  if (query.period_code && query.period_code.trim()) {
    params.period_code = query.period_code.trim()
  }
  if (query.publish_status) {
    params.publish_status = query.publish_status
  }
  if (query.insight_type) {
    params.insight_type = query.insight_type
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<PaginatedData<ReviewClusterResponse>>>(
    '/v1/ops/reviews/insights',
    { params },
  )
  return response.data.data
}

export async function downloadReviewsTemplate(): Promise<Blob> {
  const response = await http.get<Blob>('/v1/ops/reviews/template', {
    responseType: 'blob',
  })
  return response.data
}

export async function importReviewsExcel(
  file: File,
  params?: { spu_code?: string; period_code?: string; publish_now?: boolean },
): Promise<ReviewClusterResponse> {
  const formData = new FormData()
  formData.append('file', file)
  if (params?.spu_code && params.spu_code.trim()) {
    formData.append('spu_code', params.spu_code.trim())
  }
  if (params?.period_code && params.period_code.trim()) {
    formData.append('period_code', params.period_code.trim())
  }
  if (typeof params?.publish_now === 'boolean') {
    formData.append('publish_now', String(params.publish_now))
  }
  const response = await http.post<ApiResponse<ReviewClusterResponse>>(
    '/v1/ops/reviews/import',
    formData,
    {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 60000,
    },
  )
  return response.data.data
}

export async function clusterAndBenchmarkReviews(
  payload: ReviewClusterRequest,
  options?: OpsMutationOptions<ReviewClusterResponse>,
): Promise<ReviewClusterResponse> {
  const spu = payload.spu_code.trim()
  const response = await http.post<ApiResponse<ReviewClusterResponse>>(
    '/v1/ops/reviews/cluster-and-benchmark',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page012:review-cluster:${spu || 'new'}`,
        draftLabel: `爆款评价聚类 ${spu}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `评价洞察报告 ${spu}`,
        fetchLatest: spu
          ? async () => {
              const res = await listReviewInsights({
                spu_code: spu,
                insight_type:
                  payload.mode === 'COMPETITOR_BENCHMARK'
                    ? 'COMPETITOR_EVAL_BENCH'
                    : 'SELF_REVIEW_LOOK',
                period_code: payload.period_code || undefined,
                page: 1,
                page_size: 100,
              })
              const targetBrand =
                payload.mode === 'COMPETITOR_BENCHMARK' && payload.competitor_brand
                  ? payload.competitor_brand.trim().toUpperCase()
                  : ''
              const matched =
                (targetBrand
                  ? res.records.find(
                      (r) => (r.competitor_brand || '').trim().toUpperCase() === targetBrand,
                    )
                  : undefined) ?? res.records[0]
              return {
                version: matched?.version ?? 1,
                record: (matched ?? {}) as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const env = res.data as ApiResponse<ReviewClusterResponse>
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

export async function listWorkProgress(
  query: ListWorkProgressQuery = {},
): Promise<WorkProgressListResponse> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.period_type) {
    params.period_type = query.period_type
  }
  if (query.period_code && query.period_code.trim()) {
    params.period_code = query.period_code.trim()
  }
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  if (query.status) {
    params.status = query.status
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  const response = await http.get<ApiResponse<WorkProgressListResponse>>('/v1/ops/team-progress', {
    params,
  })
  return response.data.data
}

export async function operateTeamProgressOrKnowledge(
  payload: TeamProgressAndKnowledgeRequest,
  options?: OpsMutationOptions<TeamProgressAndKnowledgeResponse>,
): Promise<TeamProgressAndKnowledgeResponse> {
  const recId = payload.record_id
  const isPatrol = payload.action === 'PATROL_CHECK' || payload.action === 'PATROL_SOP_GAP'
  const isKb = payload.domain === 'KNOWLEDGE_BASE'
  const response = await http.post<ApiResponse<TeamProgressAndKnowledgeResponse>>(
    '/v1/ops/team-progress-and-knowledge',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: !isPatrol
          ? options?.draftKey ??
            (isKb
              ? `page012:knowledge-base:${recId ?? 'new'}`
              : `page012:work-progress:${recId ?? payload.period_code ?? 'new'}`)
          : undefined,
        draftLabel: !isPatrol
          ? isKb
            ? `运营知识条目 ${payload.title || (recId ? `#${recId}` : '')}`.trim()
            : `运营工作进度汇报 ${payload.period_code || (recId ? `#${recId}` : '')}`.trim()
          : undefined,
        draftPayload: !isPatrol ? (payload as unknown as Record<string, unknown>) : undefined,
        conflictEntityLabel: recId
          ? isKb
            ? `运营知识条目 #${recId}`
            : `工作进度汇报 #${recId}`
          : undefined,
        fetchLatest:
          typeof recId === 'number'
            ? async () => {
                if (isKb) {
                  const res = await listKnowledgeBase({ page: 1, page_size: 100 })
                  const matched = res.records.find((r) => r.record_id === recId)
                  return {
                    version: matched?.version ?? 1,
                    record: (matched ?? {}) as unknown as Record<string, unknown>,
                  }
                }
                const res = await listWorkProgress({
                  page: 1,
                  page_size: 100,
                })
                const matched = res.records.find((r) => r.record_id === recId)
                return {
                  version: matched?.version ?? 1,
                  record: (matched ?? {}) as unknown as Record<string, unknown>,
                }
              }
            : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const env = res.data as ApiResponse<TeamProgressAndKnowledgeResponse>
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

export async function listKnowledgeBase(
  query: ListKnowledgeBaseQuery = {},
): Promise<KnowledgeBaseListResponse> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.category) {
    params.category = query.category
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.tag && query.tag.trim()) {
    params.tag = query.tag.trim()
  }
  if (query.linked_rule_code && query.linked_rule_code.trim()) {
    params.linked_rule_code = query.linked_rule_code.trim()
  }
  if (query.status && query.status.trim()) {
    params.status = query.status.trim()
  }
  const response = await http.get<ApiResponse<KnowledgeBaseListResponse>>(
    '/v1/ops/knowledge-base',
    { params },
  )
  return response.data.data
}

export async function reuseKnowledgeEntry(recordId: number): Promise<KnowledgeEntryItem> {
  const response = await http.post<ApiResponse<KnowledgeEntryItem>>(
    `/v1/ops/knowledge-base/${recordId}/reuse`,
    {},
    { timeout: 15000 },
  )
  return response.data.data
}

export async function patrolKnowledgeSopGap(
  params: { window_days?: number; min_repeat_cnt?: number } = {},
): Promise<TeamProgressAndKnowledgeResponse> {
  const response = await http.post<ApiResponse<TeamProgressAndKnowledgeResponse>>(
    '/v1/ops/knowledge-base/patrol-sop-gap',
    params,
    { timeout: 30000 },
  )
  return response.data.data
}
