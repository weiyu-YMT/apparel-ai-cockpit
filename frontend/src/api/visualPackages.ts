import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type PackageCompleteStatus = 'INCOMPLETE' | 'COMPLETE'
export type WhiteBgRouteMode = 'PENDING' | 'AI_BATCH' | 'MANUAL_DESIGNER'
export type ColorAuditStatus = 'UNAUDITED' | 'APPROVED' | 'REJECTED_RED_ALERT'
export type WhiteBgPipelineAction = 'ARCHIVE_RAW' | 'RUN_WHITE_BG'
export type WhiteBgPipelineStatus =
  | 'ARCHIVED'
  | 'COMPLETED'
  | 'ROUTED_MANUAL'
  | 'QUEUED_ASYNC'
  | 'DEGRADED_MANUAL'
export type CraftTag =
  | 'REGULAR'
  | 'HOLLOW_LACE'
  | 'SHEER'
  | 'SHEER_MESH'
  | 'SEQUIN'
  | 'SEQUIN_REFLECT'
  | 'FUR'
  | 'FUR_COMPLEX'
export type VisualColorAuditMode = 'SET_BENCHMARK' | 'AUDIT_IMAGE'
export type VisualColorAuditDecision =
  | 'AUTO_EVALUATE'
  | 'PASS'
  | 'REJECT_RED_ALERT'
  | 'FORCE_PASS_VIOLATION'

export interface WhiteBgGeneratedCrop {
  crop_key: string
  label: string
  platform_hint: string
  width: number
  height: number
  url: string
  preview_path: string
  bg_corner_rgb: number[] | null
  bg_pure_white_ok: boolean
  size_bytes: number
}

export interface VisualAssetMeta {
  url: string
  width?: number | null
  height?: number | null
  size_kb?: number | null
  is_size_chart?: boolean
  detected_color?: string | null
  dominant_hue?: number | null
  ocr_text?: string | null
  bg_white_ok?: boolean | null
}

export interface VisualPackageItemInput {
  spu_code: string
  main_1x1_assets?: Array<VisualAssetMeta | string>
  main_3x4_assets?: Array<VisualAssetMeta | string>
  white_bg_assets?: Record<string, VisualAssetMeta | string>
  skc_color_imgs?: Record<string, VisualAssetMeta | string>
  detail_slices?: Array<VisualAssetMeta | string>
  create_new_version?: boolean
  version?: number | null
}

export interface VisualPackageCollectRequest {
  batch_no?: string | null
  spu_codes?: string[]
  storage_prefix?: string | null
  items?: VisualPackageItemInput[]
}

export interface VisualPackageCollectResult {
  spu_code: string
  spu_name: string
  package_id: number
  package_version: number
  package_complete_status: PackageCompleteStatus
  is_complete: boolean
  main_1x1_ok: boolean
  main_3x4_ok: boolean
  white_bg_ok: boolean
  skc_colors_ok: boolean
  detail_slices_ok: boolean
  has_size_chart_slice: boolean
  missing_skc_colors: string[]
  missing_slots: string[]
  slot_issues: string[]
  detail_slices_cnt: number
  version: number
}

export interface VisualPackageCollectResponse {
  api_id: string
  batch_no: string | null
  total_count: number
  complete_count: number
  incomplete_count: number
  results: VisualPackageCollectResult[]
  audit_log_id: number | null
  operated_at: string
}

export interface VisualPackageSummary {
  package_id: number
  spu_id: number
  spu_code: string
  spu_name: string
  master_status: string
  package_version: number
  is_current: boolean
  package_complete_status: PackageCompleteStatus
  is_complete: boolean
  main_1x1_ok: boolean
  main_3x4_ok: boolean
  white_bg_ok: boolean
  skc_colors_ok: boolean
  detail_slices_ok: boolean
  has_size_chart_slice: boolean
  missing_skc_colors: string[]
  missing_slots: string[]
  slot_issues: string[]
  main_1x1_cnt: number
  main_3x4_cnt: number
  white_bg_cnt: number
  skc_color_cnt: number
  required_skc_cnt: number
  detail_slices_cnt: number
  color_audit_status: ColorAuditStatus | string
  white_bg_route_mode: WhiteBgRouteMode | string
  /** DEV-026 REQ-021/023 fields (optional on TS interface for backward compatibility) */
  raw_sha256_hash?: string | null
  raw_archive_cnt?: number
  measured_delta_e?: string | null
  texture_ssim_score?: string | null
  max_delta_e?: string
  min_texture_ssim?: string
  /** DEV-030 REQ-022 locked-texture white-bg & craft routing fields */
  craft_complexity_tag?: CraftTag | string
  routing_reason?: string | null
  ssim_circuit_broken?: boolean
  bg_pure_white_ok?: boolean | null
  bg_corner_rgb?: number[] | null
  aligned_master_preview_path?: string | null
  version: number
  updated_at: string
}

export interface VisualPackageDetail extends VisualPackageSummary {
  main_1x1_urls_json: unknown[]
  main_3x4_urls_json: unknown[]
  white_bg_urls_json: Record<string, unknown>
  skc_color_imgs_json: Record<string, unknown>
  detail_slices_json: unknown[]
  required_skc_map: Record<string, string>
  /** DEV-026 raw WORM archive manifest & lighting benchmark */
  raw_archive_urls_json?: Array<Record<string, unknown>>
  lighting_benchmark_json?: Record<string, unknown>
}

export interface RawFileBase64Input {
  filename: string
  content_base64: string
  content_type?: string
}

export interface WhiteBgPipelineRequest {
  action: WhiteBgPipelineAction
  spu_code: string
  raw_files?: RawFileBase64Input[]
  craft_tags?: CraftTag[]
  candidate_white_bg_base64?: string | null
  exposure_ev?: string | null
  crop_keys?: string[]
  async_mode?: boolean
  version?: number | null
}

export interface WhiteBgPipelineResponse {
  api_id: string
  action: WhiteBgPipelineAction
  package_id: number
  spu_code: string
  raw_version: number
  raw_sha256: string | null
  raw_vault_url: string | null
  raw_archive_urls_json: Array<Record<string, unknown>>
  route_mode: 'AI_BATCH' | 'MANUAL_QUEUE' | 'PENDING'
  white_bg_route_mode: WhiteBgRouteMode
  output_white_bg_urls: Record<string, unknown>
  color_delta_e: string | null
  texture_ssim: string | null
  degraded_to_manual: boolean
  /** DEV-030 REQ-022 fields (optional for DEV-026 test backward compatibility) */
  pipeline_status?: WhiteBgPipelineStatus | string
  craft_complexity_tag?: CraftTag | string
  routing_reason?: string | null
  bg_corner_rgb?: number[] | null
  bg_pure_white_ok?: boolean
  ssim_circuit_broken?: boolean
  delta_e_exceeded?: boolean
  max_delta_e?: string
  min_texture_ssim?: string
  aligned_master_preview_path?: string | null
  generated_crops?: WhiteBgGeneratedCrop[]
  manual_checklist?: string[]
  async_task_id?: string | null
  version: number
  audit_log_id: number | null
  operated_at: string
}

export interface WhiteBgBatchRunRequest {
  spu_codes: string[]
  craft_tag_overrides?: Record<string, CraftTag[]>
  exposure_ev?: string
  async_mode?: boolean
}

export interface WhiteBgBatchRunItemResult {
  spu_code: string
  ok: boolean
  error_code: number | null
  error_msg: string | null
  pipeline_status: WhiteBgPipelineStatus | string | null
  route_mode: 'AI_BATCH' | 'MANUAL_QUEUE' | 'PENDING' | string | null
  white_bg_route_mode: WhiteBgRouteMode | string | null
  craft_complexity_tag: CraftTag | string | null
  routing_reason: string | null
  color_delta_e: string | null
  texture_ssim: string | null
  ssim_circuit_broken: boolean
  bg_pure_white_ok: boolean
  generated_crop_count: number
  async_task_id: string | null
  version: number | null
}

export interface WhiteBgBatchRunResponse {
  api_id: string
  total_count: number
  ai_completed_count: number
  routed_manual_count: number
  degraded_manual_count: number
  queued_async_count: number
  blocked_count: number
  results: WhiteBgBatchRunItemResult[]
  operated_at: string
}

export interface ManualDesignerQueueQuery extends PaginationQuery {
  keyword?: string
  craft_tag?: string
  only_circuit_broken?: boolean
}

export interface ManualDesignerQueueRecord {
  package_id: number
  spu_id: number
  spu_code: string
  spu_name: string
  craft_complexity_tag: CraftTag | string
  white_bg_route_mode: WhiteBgRouteMode | string
  routing_reason: string | null
  ssim_circuit_broken: boolean
  degraded_to_manual: boolean
  measured_delta_e: string | null
  texture_ssim_score: string | null
  max_delta_e: string
  min_texture_ssim: string
  raw_sha256_hash: string | null
  raw_preview_path: string | null
  color_audit_status: ColorAuditStatus | string
  version: number
  updated_at: string
}

export interface ManualDesignerQueueResponse {
  total: number
  page: number
  page_size: number
  regular_craft_count: number
  non_regular_craft_count: number
  ai_batch_count: number
  manual_designer_count: number
  ssim_circuit_broken_count: number
  records: ManualDesignerQueueRecord[]
}

export interface VisualColorAuditRequest {
  mode: VisualColorAuditMode
  package_id?: number | null
  spu_code?: string | null
  max_delta_e?: string | number | null
  min_texture_ssim?: string | number | null
  color_temp_k?: number | null
  exposure_ev?: string | number | null
  color_family?: string | null
  raw_image_base64?: string | null
  white_bg_image_base64?: string | null
  measured_delta_e?: string | number | null
  texture_ssim_score?: string | number | null
  audit_decision?: VisualColorAuditDecision
  audit_comment?: string
  version?: number | null
}

export interface VisualColorAuditResponse {
  api_id: string
  mode: VisualColorAuditMode
  package_id: number
  spu_code: string
  color_audit_status: ColorAuditStatus
  lighting_benchmark_json: Record<string, unknown>
  max_delta_e: string
  min_texture_ssim: string
  delta_e_measured: string | null
  texture_ssim_score: string | null
  delta_e_exceeded: boolean
  ssim_below_min: boolean
  fast_pass_locked: boolean
  degraded_to_manual: boolean
  manual_checklist: string[]
  alert_ticket_no: string | null
  version: number
  audit_log_id: number | null
  operated_at: string
}

export interface VisualMutationOptions<T> {
  draftKey?: string
  onConflictResolved?: (data: T) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export interface ListVisualPackagesQuery extends PaginationQuery {
  keyword?: string
  package_complete_status?: string
}

export interface SpuNotActiveBlockError {
  message: string
  inactive_spu_codes: string[]
}

export function extractSpuNotActiveError(err: unknown): SpuNotActiveBlockError | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.SPU_MASTER_NOT_ACTIVE) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const codes = Array.isArray(raw.inactive_spu_codes)
    ? raw.inactive_spu_codes.map(String)
    : Array.isArray(raw.spu_codes)
      ? raw.spu_codes.map(String)
      : typeof raw.spu_code === 'string'
        ? [raw.spu_code]
        : []
  return {
    message: err.message,
    inactive_spu_codes: codes,
  }
}

export async function listVisualPackages(
  query: ListVisualPackagesQuery = {},
): Promise<PaginatedData<VisualPackageSummary>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.package_complete_status) {
    params.package_complete_status = query.package_complete_status
  }
  const response = await http.get<ApiResponse<PaginatedData<VisualPackageSummary>>>(
    '/v1/visual/packages',
    { params },
  )
  return response.data.data
}

export async function getVisualPackageDetail(spuCode: string): Promise<VisualPackageDetail> {
  const response = await http.get<ApiResponse<VisualPackageDetail>>(
    `/v1/visual/packages/${encodeURIComponent(spuCode.trim())}`,
  )
  return response.data.data
}

export function extractMissingRawVaultError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.MISSING_RAW_VAULT_HASH ? err.message : null
}

export function extractDeltaEExceededError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  return err.code === BIZ_ERROR_CODES.DELTA_E_EXCEEDED ? err.message : null
}

export function getRawPreviewUrl(spuCode: string): string {
  return `/api/v1/visual/packages/${encodeURIComponent(spuCode.trim())}/raw-preview`
}

export async function fetchRawPreviewBlobUrl(spuCode: string): Promise<string | null> {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return null
  }
  const response = await http.get<Blob>(
    `/v1/visual/packages/${encodeURIComponent(spuCode.trim())}/raw-preview`,
    {
      responseType: 'blob',
      meta: { skipErrorToast: true },
    },
  )
  return response.data ? URL.createObjectURL(response.data) : null
}

export async function archiveRawPhotoUpload(
  spuCode: string,
  file: File,
  version?: number | null,
): Promise<WhiteBgPipelineResponse> {
  const formData = new FormData()
  formData.append('spu_code', spuCode.trim())
  formData.append('file', file)
  if (typeof version === 'number' && version > 0) {
    formData.append('version', String(version))
  }
  const response = await http.post<ApiResponse<WhiteBgPipelineResponse>>(
    '/v1/visual/white-bg/archive-raw',
    formData,
    {
      timeout: 30000,
    },
  )
  return response.data.data
}

export async function runWhiteBgPipeline(
  payload: WhiteBgPipelineRequest,
  options?: VisualMutationOptions<WhiteBgPipelineResponse>,
): Promise<WhiteBgPipelineResponse> {
  const spuCode = payload.spu_code.trim()
  const response = await http.post<ApiResponse<WhiteBgPipelineResponse>>(
    '/v1/visual/white-bg/pipeline',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page008:white-bg-pipeline:${spuCode}`,
        draftLabel: `白底图流水线 ${spuCode}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `视觉素材包 ${spuCode}`,
        fetchLatest: spuCode
          ? async () => {
              const latest = await getVisualPackageDetail(spuCode)
              return {
                version: latest.version,
                record: latest as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const env = res.data as ApiResponse<WhiteBgPipelineResponse>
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

export async function runVisualColorAudit(
  payload: VisualColorAuditRequest,
  options?: VisualMutationOptions<VisualColorAuditResponse>,
): Promise<VisualColorAuditResponse> {
  const spuCode = payload.spu_code?.trim() || ''
  const response = await http.post<ApiResponse<VisualColorAuditResponse>>(
    '/v1/visual/white-bg/audit-and-benchmark',
    payload,
    {
      timeout: 30000,
      meta: {
        draftKey: options?.draftKey ?? `page008:color-audit:${spuCode || payload.package_id || 'new'}`,
        draftLabel: `白底图色差与纹理保真审核 ${spuCode || `#${payload.package_id ?? ''}`}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `白底图色差审核 ${spuCode || `#${payload.package_id ?? ''}`}`,
        fetchLatest: spuCode
          ? async () => {
              const latest = await getVisualPackageDetail(spuCode)
              return {
                version: latest.version,
                record: latest as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const env = res.data as ApiResponse<VisualColorAuditResponse>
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

export async function measureUploadWhiteBg(
  packageId: number,
  params: {
    white_bg_file: File
    raw_file?: File | null
    audit_decision?: VisualColorAuditDecision
    audit_comment?: string
    version?: number | null
  },
): Promise<VisualColorAuditResponse> {
  const formData = new FormData()
  formData.append('white_bg_file', params.white_bg_file)
  if (params.raw_file) {
    formData.append('raw_file', params.raw_file)
  }
  if (params.audit_decision) {
    formData.append('audit_decision', params.audit_decision)
  }
  if (params.audit_comment && params.audit_comment.trim()) {
    formData.append('audit_comment', params.audit_comment.trim())
  }
  if (typeof params.version === 'number' && params.version > 0) {
    formData.append('version', String(params.version))
  }
  const response = await http.post<ApiResponse<VisualColorAuditResponse>>(
    `/v1/visual/white-bg/${packageId}/measure-upload`,
    formData,
    {
      timeout: 30000,
    },
  )
  return response.data.data
}

export function collectVisualPackages(
  payload: VisualPackageCollectRequest,
  draftKey?: string,
): Promise<VisualPackageCollectResponse> {
  return http
    .post<ApiResponse<VisualPackageCollectResponse>>('/v1/visual/packages/collect', payload, {
      meta: {
        draftKey: draftKey ?? 'page008:visual-package-collect',
        draftLabel: '五槽位视觉素材归集表单',
        draftPayload: payload as unknown as Record<string, unknown>,
      },
    })
    .then((response) => response.data.data)
}

export const NON_REGULAR_CRAFT_TAGS = new Set<string>([
  'HOLLOW_LACE',
  'SHEER',
  'SHEER_MESH',
  'SEQUIN',
  'SEQUIN_REFLECT',
  'FUR',
  'FUR_COMPLEX',
])

export function isNonRegularCraftTag(tag?: string | null): boolean {
  if (!tag) {
    return false
  }
  return NON_REGULAR_CRAFT_TAGS.has(tag.trim().toUpperCase())
}

export function formatCraftTagLabel(tag?: string | null): string {
  const normalized = (tag || 'REGULAR').trim().toUpperCase()
  const labels: Record<string, string> = {
    REGULAR: '常规款 (REGULAR · 80% AI 锁纹理通道)',
    HOLLOW_LACE: '镂空蕾丝 (HOLLOW_LACE · 20% 人工精修)',
    SHEER: '透明薄纱 (SHEER · 20% 人工精修)',
    SHEER_MESH: '透明薄纱/网纱 (SHEER_MESH · 20% 人工精修)',
    SEQUIN: '强反光珠片 (SEQUIN · 20% 人工精修)',
    SEQUIN_REFLECT: '强反光亮片 (SEQUIN_REFLECT · 20% 人工精修)',
    FUR: '复杂毛领/皮草 (FUR · 20% 人工精修)',
    FUR_COMPLEX: '复杂毛领/皮草 (FUR_COMPLEX · 20% 人工精修)',
  }
  return labels[normalized] ?? normalized
}

export function getWhiteBgPreviewUrl(spuCode: string, cropKey: string): string {
  return `/api/v1/visual/packages/${encodeURIComponent(spuCode.trim())}/white-bg-preview/${encodeURIComponent(cropKey.trim())}`
}

export async function fetchWhiteBgPreviewBlobUrl(
  spuCode: string,
  cropKey: string,
): Promise<string | null> {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return null
  }
  const response = await http.get<Blob>(
    `/v1/visual/packages/${encodeURIComponent(spuCode.trim())}/white-bg-preview/${encodeURIComponent(cropKey.trim())}`,
    {
      responseType: 'blob',
      meta: { skipErrorToast: true },
    },
  )
  return response.data ? URL.createObjectURL(response.data) : null
}

export async function runWhiteBgBatch(
  payload: WhiteBgBatchRunRequest,
): Promise<WhiteBgBatchRunResponse> {
  const response = await http.post<ApiResponse<WhiteBgBatchRunResponse>>(
    '/v1/visual/white-bg/batch-run',
    payload,
    {
      timeout: 60000,
      meta: {
        draftKey: 'page008:white-bg-batch-run',
        draftLabel: '白底图批量流水线提交',
        draftPayload: payload as unknown as Record<string, unknown>,
      },
    },
  )
  return response.data.data
}

export async function listManualDesignerQueue(
  query: ManualDesignerQueueQuery = {},
): Promise<ManualDesignerQueueResponse> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
    only_circuit_broken: Boolean(query.only_circuit_broken),
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (query.craft_tag && query.craft_tag.trim()) {
    params.craft_tag = query.craft_tag.trim()
  }
  const response = await http.get<ApiResponse<ManualDesignerQueueResponse>>(
    '/v1/visual/white-bg/manual-queue',
    { params },
  )
  return response.data.data
}
