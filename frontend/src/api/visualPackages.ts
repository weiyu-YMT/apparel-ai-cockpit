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
