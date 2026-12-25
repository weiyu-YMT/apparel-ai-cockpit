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
export type CraftTag = 'REGULAR' | 'HOLLOW_LACE' | 'SHEER' | 'SEQUIN' | 'FUR'
export type VisualColorAuditMode = 'SET_BENCHMARK' | 'AUDIT_IMAGE'
export type VisualColorAuditDecision =
  | 'AUTO_EVALUATE'
  | 'PASS'
  | 'REJECT_RED_ALERT'
  | 'FORCE_PASS_VIOLATION'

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
  version: number
  audit_log_id: number | null
  operated_at: string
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

export async function collectVisualPackages(
  payload: VisualPackageCollectRequest,
  draftKey?: string,
): Promise<VisualPackageCollectResponse> {
  const response = await http.post<ApiResponse<VisualPackageCollectResponse>>(
    '/v1/visual/packages/collect',
    payload,
    {
      meta: {
        draftKey: draftKey ?? 'page008:visual-package-collect',
        draftLabel: '五槽位视觉素材归集表单',
        draftPayload: payload as unknown as Record<string, unknown>,
      },
    },
  )
  return response.data.data
}
