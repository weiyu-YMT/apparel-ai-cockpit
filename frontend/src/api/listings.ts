import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginationQuery,
} from './http'

export type ListingChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type PrecheckItemStatus = 'PENDING' | 'PASS' | 'INTERCEPTED'
export type ListingLifecycleStatus =
  | 'DRAFT'
  | 'AI_CHECKING'
  | 'INTERCEPTED'
  | 'READY_TO_PUBLISH'
  | 'PUBLISHED'
  | 'OFFLINE_RECTIFYING'
export type VisualCheckKey =
  | 'color_hue_consistency'
  | 'image_ocr_forbidden_words'
  | 'sku_color_image_match'
  | 'dimension_and_margin_compliance'
export type PublishMode = 'PUBLISH_READY' | 'PATROL_BYPASS'

export interface ListingDraftGenerateRequest {
  spu_codes: string[]
  target_channels: ListingChannelCode[]
  shop_code?: string
  channel_overrides?: Record<string, Record<string, unknown>>
  strict_all_valid?: boolean
}

export interface CreatedDraftItem {
  listing_id: number
  spu_code: string
  channel_code: ListingChannelCode
  shop_code: string
  channel_title: string
  draft_status: ListingLifecycleStatus
  asset_package_id: number
  version: number
}

export interface SkippedSpuItem {
  spu_code: string
  reason: string
}

export interface ListingDraftGenerateResponse {
  api_id: string
  created_drafts: CreatedDraftItem[]
  skipped_spus: SkippedSpuItem[]
  audit_log_id: number | null
  operated_at: string
}

export interface ListingPatchRequest {
  version: number
  channel_title?: string | null
  pit_mapping_payload_json?: Record<string, unknown> | null
}

export interface VisualOverrideItem {
  listing_id: number
  check_key: VisualCheckKey
  override_reason: string
}

export interface ListingPrecheckRequest {
  listing_ids: number[]
  strict_ai_required?: boolean
  manual_overrides?: VisualOverrideItem[]
}

export interface AttrCheckItemResult {
  key: string
  label: string
  passed: boolean
  status: 'PASS' | 'FAIL' | 'EXEMPT_DOMESTIC'
  detail: string
}

export interface VisualCheckItemResult {
  key: VisualCheckKey
  label: string
  passed: boolean
  status: 'PASS' | 'FAIL' | 'PENDING_MANUAL' | 'EXEMPTED'
  detail: string
  annotations: Record<string, unknown>[]
}

export interface ListingPrecheckItemResult {
  listing_id: number
  spu_code: string
  channel_code: ListingChannelCode
  attr_12_passed: boolean
  attr_items: AttrCheckItemResult[]
  failed_attrs: string[]
  visual_4_passed: boolean
  visual_items: VisualCheckItemResult[]
  failed_visual_items: string[]
  overall_status: ListingLifecycleStatus
  observation_only: boolean
  degraded_to_manual: boolean
  fallback_error_code: number | null
  degraded_reason: string | null
  manual_checklist: string[]
  ticket_nos: string[]
  version: number
}

export interface ListingPrecheckResponse {
  api_id: string
  observation_only: boolean
  ready_count: number
  intercepted_count: number
  degraded_count: number
  results: ListingPrecheckItemResult[]
  audit_log_id: number | null
  operated_at: string
}

export interface OnlineListingSnapshotInput {
  spu_code: string
  channel_code: ListingChannelCode
  shop_code?: string
  platform_item_id: string
  platform_item_url?: string | null
}

export interface ListingBatchPublishRequest {
  mode: PublishMode
  listing_ids?: number[]
  strict_fail_on_intercepted?: boolean
  online_listings?: OnlineListingSnapshotInput[]
}

export interface PublishedListingItem {
  listing_id: number
  spu_code: string
  channel_code: ListingChannelCode
  shop_code: string
  platform_item_id: string
  platform_item_url: string
  pit_mapping_ok: boolean
  version: number
}

export interface InterceptedListingItem {
  listing_id: number
  spu_code: string
  channel_code: ListingChannelCode
  listing_status: string
  block_reasons: string[]
}

export interface BypassPatrolFinding {
  spu_code: string
  channel_code: ListingChannelCode
  shop_code: string
  platform_item_id: string
  reason: string
  ticket_no: string
}

export interface ListingBatchPublishResponse {
  api_id: string
  mode: PublishMode
  adapter_mode: string
  published_list: PublishedListingItem[]
  intercepted_list: InterceptedListingItem[]
  bypass_findings: BypassPatrolFinding[]
  bypass_alert_tickets: string[]
  export_package_name: string | null
  export_file_url: string | null
  degraded_to_excel: boolean
  fallback_error_code: number | null
  audit_log_id: number | null
  operated_at: string
}

export interface ListingTabCounts {
  all: number
  pending_check: number
  intercepted: number
  ready_to_publish: number
  published: number
}

export interface ListingSummaryItem {
  id: number
  spu_id: number
  spu_code: string
  spu_name: string
  asset_package_id: number
  channel_code: ListingChannelCode
  shop_code: string
  channel_title: string
  attr_check_status: PrecheckItemStatus
  visual_precheck_status: PrecheckItemStatus
  listing_status: ListingLifecycleStatus
  platform_item_id: string | null
  platform_item_url: string | null
  need_recheck: boolean
  failed_attr_count: number
  failed_visual_count: number
  ticket_nos: string[]
  version: number
  created_at: string
  updated_at: string
}

export interface ListingDetailItem extends ListingSummaryItem {
  pit_mapping_payload_json: Record<string, unknown>
  attr_12_check_json: Record<string, unknown>
  visual_4_precheck_json: Record<string, unknown>
  online_patrol_snapshot_json: Record<string, unknown>
}

export interface ListingListResponse {
  total: number
  page: number
  page_size: number
  tab_counts: ListingTabCounts
  records: ListingSummaryItem[]
}

export interface ListListingsQuery extends PaginationQuery {
  keyword?: string
  channel_code?: string
  listing_status?: string
  attr_check_status?: string
  visual_precheck_status?: string
}

export interface ListingPreconditionErrorDetail {
  message: string
  skipped_spus: SkippedSpuItem[]
}

export interface ListingInterceptedBatchErrorDetail {
  message: string
  intercepted_list: InterceptedListingItem[]
}

export interface ListingAiTimeoutErrorDetail {
  message: string
  manual_checklist: string[]
}

export function extractPreconditionError(err: unknown): ListingPreconditionErrorDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SPU_PAUSED_OR_INCOMPLETE) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const skipped = Array.isArray(raw.skipped_spus)
    ? raw.skipped_spus.map((entry) => {
        const obj = entry && typeof entry === 'object' ? (entry as Record<string, unknown>) : {}
        return {
          spu_code: String(obj.spu_code ?? ''),
          reason: String(obj.reason ?? err.message),
        }
      })
    : []
  return {
    message: err.message,
    skipped_spus: skipped,
  }
}

export function extractInterceptedBatchError(
  err: unknown,
): ListingInterceptedBatchErrorDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.INTERCEPTED_DRAFT_IN_BATCH) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const intercepted = Array.isArray(raw.intercepted_list)
    ? raw.intercepted_list.map((entry) => {
        const obj = entry && typeof entry === 'object' ? (entry as Record<string, unknown>) : {}
        return {
          listing_id: Number(obj.listing_id ?? 0),
          spu_code: String(obj.spu_code ?? ''),
          channel_code: String(obj.channel_code ?? 'DOUYIN') as ListingChannelCode,
          listing_status: obj.listing_status ? String(obj.listing_status) : 'INTERCEPTED',
          block_reasons: Array.isArray(obj.block_reasons) ? obj.block_reasons.map(String) : [],
        }
      })
    : []
  return {
    message: err.message,
    intercepted_list: intercepted,
  }
}

export function extractAiTimeoutError(err: unknown): ListingAiTimeoutErrorDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SERVICE_UNAVAILABLE) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const checklist = Array.isArray(raw.manual_checklist)
    ? raw.manual_checklist.map((entry) => String(entry ?? ''))
    : []
  return {
    message: err.message,
    manual_checklist: checklist.filter(Boolean),
  }
}

export async function listChannelListings(
  query: ListListingsQuery = {},
): Promise<ListingListResponse> {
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
  if (query.listing_status) {
    params.listing_status = query.listing_status
  }
  if (query.attr_check_status) {
    params.attr_check_status = query.attr_check_status
  }
  if (query.visual_precheck_status) {
    params.visual_precheck_status = query.visual_precheck_status
  }
  const response = await http.get<ApiResponse<ListingListResponse>>('/v1/listings', { params })
  return response.data.data
}

export async function getChannelListingDetail(listingId: number): Promise<ListingDetailItem> {
  const response = await http.get<ApiResponse<ListingDetailItem>>(`/v1/listings/${listingId}`)
  return response.data.data
}

export interface PatchListingOptions {
  draftKey?: string
  onConflictResolved?: (data: ListingDetailItem) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export async function patchChannelListing(
  listingId: number,
  payload: ListingPatchRequest,
  options?: PatchListingOptions,
): Promise<ListingDetailItem> {
  const response = await http.patch<ApiResponse<ListingDetailItem>>(
    `/v1/listings/${listingId}`,
    payload,
    {
      meta: {
        draftKey: options?.draftKey ?? `page009:listing-patch:${listingId}`,
        draftLabel: `上架草稿 #${listingId} 补正`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `上架草稿 #${listingId}`,
        fetchLatest: async () => {
          const latest = await getChannelListingDetail(listingId)
          return {
            version: latest.version,
            record: latest as unknown as Record<string, unknown>,
          }
        },
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<ListingDetailItem>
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

export async function batchGenerateDrafts(
  payload: ListingDraftGenerateRequest,
): Promise<ListingDraftGenerateResponse> {
  const response = await http.post<ApiResponse<ListingDraftGenerateResponse>>(
    '/v1/listings/drafts/batch-generate',
    payload,
    {
      meta: {
        draftKey: 'page009:batch-generate-drafts',
        draftLabel: '四渠道上架草稿生成',
        draftPayload: payload as unknown as Record<string, unknown>,
      },
    },
  )
  return response.data.data
}

export async function runListingPrecheck(
  payload: ListingPrecheckRequest,
): Promise<ListingPrecheckResponse> {
  const response = await http.post<ApiResponse<ListingPrecheckResponse>>(
    '/v1/listings/precheck',
    payload,
    {
      timeout: 30000,
    },
  )
  return response.data.data
}

export async function batchPublishOrPatrol(
  payload: ListingBatchPublishRequest,
): Promise<ListingBatchPublishResponse> {
  const response = await http.post<ApiResponse<ListingBatchPublishResponse>>(
    '/v1/listings/batch-publish',
    payload,
    {
      timeout: 30000,
    },
  )
  return response.data.data
}

export interface DownloadedExportBlob {
  blob: Blob
  filename: string
}

/**
 * 认证流式下载批量上架精准坑位回填 Excel 包（0 成本字段）
 */
export async function downloadListingExportPackage(
  packageNameOrUrl: string,
): Promise<DownloadedExportBlob> {
  let requestPath = packageNameOrUrl.trim()
  let fallbackFilename = 'listing-pit-mapping-pack.xlsx'

  if (requestPath.startsWith('/api/')) {
    fallbackFilename = decodeURIComponent(requestPath.split('/').pop() || fallbackFilename)
    requestPath = requestPath.slice('/api'.length)
  } else if (requestPath.startsWith('/v1/')) {
    fallbackFilename = decodeURIComponent(requestPath.split('/').pop() || fallbackFilename)
  } else {
    fallbackFilename = requestPath
    requestPath = `/v1/listings/export-packages/${encodeURIComponent(requestPath)}`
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

export function triggerExportBlobDownload(blob: Blob, filename: string): void {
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
