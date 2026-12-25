import type { AxiosResponse } from 'axios'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  type ApiResponse,
  type PaginatedData,
  type PaginationQuery,
} from './http'

export type RiskChannelCode = 'DOUYIN' | 'TMALL' | 'WECHAT_VIDEO' | 'XIAOHONGSHU'
export type PriceLedgerAction =
  | 'UPDATE_PRICE'
  | 'REGISTER_WELFARE'
  | 'UNFREEZE_AFTER_FIX'
  | 'PATROL_PRICE_LEDGER'
export type FullReduceMode = 'NONE' | 'EVERY_STEP' | 'PROPORTIONAL_POOL' | 'TIERED'
export type PatrolScanScope =
  | 'BANNER_LINK'
  | 'MAIN_IMG'
  | 'SIZE_TABLE'
  | 'FABRIC_HANGTAG'
  | 'LIVE_SCRIPT'

// =====================================================================
// API-023: Four-Tier Price Ledger, Welfare Registration & Freeze
// =====================================================================

export interface PriceLedgerRowItem {
  sku_id: number
  spu_id: number
  spu_code: string
  spu_name: string
  sku_code: string
  color_name: string
  size_code: string
  tag_orig_price: string
  daily_sell_price: string
  promo_floor_price: string
  unit_cost_price?: string | null
  welfare_registered: boolean
  welfare_price: string | null
  welfare_valid_until: string | null
  welfare_active: boolean
  price_freeze_flag: boolean
  version: number
  updated_at: string
}

export interface ListPriceLedgerQuery extends PaginationQuery {
  keyword?: string
  welfare_registered?: boolean
  price_freeze_flag?: boolean
}

export interface PricePatrolItemInput {
  sku_code: string
  channel_code?: RiskChannelCode
  online_sell_price?: string | number | null
  display_price?: string | number | null
  activity_price?: string | number | null
  is_promo_active?: boolean
}

export interface PriceLedgerRequest {
  action: PriceLedgerAction
  sku_code?: string | null
  channel_code?: RiskChannelCode
  tag_orig_price?: string | number | null
  daily_sell_price?: string | number | null
  promo_floor_price?: string | number | null
  welfare_price?: string | number | null
  welfare_valid_until?: string | null
  welfare_note?: string | null
  version?: number | null
  patrol_items?: PricePatrolItemInput[]
}

export interface PricePatrolResultItem {
  sku_code: string
  spu_code: string
  channel_code: RiskChannelCode
  expected_anchor_price: string
  observed_sell_price: string | null
  observed_display_price: string | null
  is_exempt_welfare: boolean
  welfare_expired: boolean
  sell_price_mismatch: boolean
  display_price_mismatch: boolean
  price_freeze_flag: boolean
  reasons: string[]
  ticket_nos: string[]
}

export interface PriceLedgerResponse {
  api_id: string
  action: PriceLedgerAction
  sku_code: string | null
  ledger_version: number | null
  tag_orig_price: string | null
  daily_sell_price: string | null
  promo_floor_price: string | null
  welfare_registered: boolean | null
  welfare_price: string | null
  welfare_valid_until: string | null
  price_freeze_flag: boolean | null
  patrol_results: PricePatrolResultItem[]
  frozen_sku_codes: string[]
  alert_tickets: string[]
  audit_log_id: number | null
  operated_at: string
}

// =====================================================================
// API-024: Promo / Coupon Recalculator & Expiry +15min Patrol
// =====================================================================

export interface PromoTierInput {
  threshold: string | number
  reduce_amt: string | number
}

export interface PromoCouponInput {
  min_spend: string | number
  discount_amt: string | number
  label?: string
}

export interface PromoRulePayload {
  full_reduce_mode: FullReduceMode
  step_threshold?: string | number | null
  step_reduce_amt?: string | number | null
  tiers?: PromoTierInput[]
  coupons?: PromoCouponInput[]
  instant_discount_amt?: string | number
}

export interface PromoSkuClaimInput {
  sku_code: string
  activity_price?: string | number | null
  page_claimed_final_price: string | number
}

export interface PromoRecalcPatrolRequest {
  activity_id: string
  channel_code?: RiskChannelCode
  activity_start_at?: string | null
  activity_end_at?: string | null
  banner_still_online?: boolean
  rule_json: PromoRulePayload
  skus: PromoSkuClaimInput[]
  dry_run?: boolean
}

export interface PromoSkuCalcResult {
  sku_code: string
  spu_code: string
  activity_price: string
  full_reduce_amt: string
  coupon_discount_amt: string
  instant_discount_amt: string
  system_calc_price: string
  claimed_price: string
  diff_amt: string
  protection_floor_price: string
  below_floor: boolean
  is_expired_online: boolean
  is_error: boolean
  error_reasons: string[]
  formula_desc: string
  red_ticket_id: number | null
  red_ticket_no: string | null
}

export interface PromoRecalcPatrolResponse {
  api_id: string
  activity_id: string
  channel_code: RiskChannelCode
  dry_run: boolean
  error_count: number
  calc_results: PromoSkuCalcResult[]
  audit_log_id: number | null
  operated_at: string
}

// =====================================================================
// API-025: Omnichannel Compliance Patrol & Live Handcard Scan
// =====================================================================

export interface PatrolScanTargetInput {
  spu_code?: string | null
  channel_code?: RiskChannelCode
  main_img_ocr_text?: string | null
  main_img_text_coverage_pct?: string | number | null
  detail_size_table_sizes?: string[] | null
  detail_size_dimensions?: string[] | null
  detail_fabric_text?: string | null
  live_script_text?: string | null
  assignee_user_id?: number | null
}

export interface PatrolScanRequest {
  scan_scopes: PatrolScanScope[]
  spu_codes?: string[]
  channel_code?: RiskChannelCode | null
  is_full_shop_scan?: boolean
  dry_run?: boolean
  scan_text?: string | null
  trademark_whitelist?: string[]
  targets?: PatrolScanTargetInput[]
  /** DEV-026 BANNER_LINK optional live HTTP probe flag (default false) */
  probe_live_urls?: boolean
}

export type BannerPatrolResultStatus = 'OK' | 'DEAD_LINK' | 'TARGET_MISMATCH'

export interface BannerPatrolItem {
  id: number
  channel_code: RiskChannelCode
  shop_code: string
  slot_code: string
  banner_img_url: string
  target_jump_url: string
  expected_spu_id: number | null
  expected_spu_code: string | null
  expected_topic_keyword: string
  is_online: boolean
  last_http_status: number
  patrol_result: BannerPatrolResultStatus
  last_patrol_at: string | null
  degraded_to_manual: boolean
  version: number
  updated_at: string
}

export interface BannerRegisterRequest {
  banner_id?: number | null
  channel_code: RiskChannelCode
  shop_code?: string
  slot_code: string
  banner_img_url: string
  target_jump_url: string
  expected_spu_code?: string | null
  expected_topic_keyword?: string
  is_online?: boolean
  version?: number | null
}

export interface ListBannersQuery extends PaginationQuery {
  channel_code?: RiskChannelCode | ''
  patrol_result?: BannerPatrolResultStatus | ''
  is_online?: boolean
}

export interface BannerManualCheckItem {
  banner_id: number
  channel_code: RiskChannelCode
  shop_code: string
  slot_code: string
  target_jump_url: string
  expected_spu_code: string | null
  reason: string
  checklist_title: string
}

export interface BannerSaveOptions {
  draftKey?: string
  onConflictResolved?: (data: BannerPatrolItem) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export interface PatrolHitSummary {
  HIGH: number
  MEDIUM: number
  LOW: number
}

export interface PatrolHitDetail {
  rule_code: string
  severity_level: 'HIGH' | 'MEDIUM' | 'LOW'
  scope: PatrolScanScope
  spu_code: string | null
  channel_code: string | null
  evidence_snippet: string
  matched_terms: string[]
  replacements: Record<string, string>
  suggested_fix: string
  ticket_id: number | null
  ticket_no: string | null
}

export interface PatrolScanResponse {
  api_id: string
  job_id: string
  dry_run: boolean
  scanned_cnt: number
  hit_summary: PatrolHitSummary
  hit_details: PatrolHitDetail[]
  sanitized_text: string | null
  /** DEV-026 REQ-026 BANNER_LINK patrol extension (optional for DEV-017 test compat) */
  banner_degraded_to_manual?: boolean
  banner_patrol_results?: BannerPatrolItem[]
  manual_banner_checklist?: BannerManualCheckItem[]
  audit_log_id: number | null
  operated_at: string
}

export interface ParsedScriptReplacement {
  term: string
  replacement: string
  guidance: string
  actionType: 'replace' | 'remove'
}

export interface RateLimitErrorDetail {
  message: string
  cooldown_sec: number
}

/**
 * 解析 API-025 `hit_details[].suggested_fix`（如 "将「包治关节寒气」替换为「...」"），用于一键合规替换
 */
export function parseScriptReplacements(hitDetails: PatrolHitDetail[]): ParsedScriptReplacement[] {
  const results: ParsedScriptReplacement[] = []
  const seenTerms = new Set<string>()

  for (const hit of hitDetails) {
    // 优先采用后端结构化 replacements 字典 (1:1 对齐 backend/app/schemas/risk_compliance.py)
    for (const [rawTerm, rawRepl] of Object.entries(hit.replacements || {})) {
      const term = rawTerm.trim()
      const replacement = String(rawRepl ?? '').trim()
      if (term && !seenTerms.has(term)) {
        seenTerms.add(term)
        results.push({
          term,
          replacement,
          guidance: replacement ? `将「${term}」替换为「${replacement}」` : `删除违规词「${term}」`,
          actionType: replacement ? 'replace' : 'remove',
        })
      }
    }

    const fixText = hit.suggested_fix || ''
    const replaceRegex = /将「([^」]+)」替换为「([^」]+)」/g
    let match: RegExpExecArray | null = replaceRegex.exec(fixText)
    while (match !== null) {
      const term = match[1]?.trim() ?? ''
      const replacement = match[2]?.trim() ?? ''
      if (term && !seenTerms.has(term)) {
        seenTerms.add(term)
        results.push({
          term,
          replacement,
          guidance: `将「${term}」替换为「${replacement}」`,
          actionType: 'replace',
        })
      }
      match = replaceRegex.exec(fixText)
    }

    for (const rawTerm of hit.matched_terms || []) {
      const term = rawTerm.trim()
      if (term && !seenTerms.has(term)) {
        seenTerms.add(term)
        results.push({
          term,
          replacement: '',
          guidance: `删除或柔化高风险违规词「${term}」`,
          actionType: 'remove',
        })
      }
    }
  }

  return results
}

export function extractWelfareUnapprovedError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.WELFARE_PRICE_UNAPPROVED) {
    return null
  }
  return err.message
}

export function extractPromoTierConflictError(err: unknown): string | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.INVALID_PROMO_TIER) {
    return null
  }
  return err.message
}

export function extractPatrolRateLimitError(err: unknown): RateLimitErrorDetail | null {
  if (!(err instanceof ApiBizError)) {
    return null
  }
  if (err.code !== BIZ_ERROR_CODES.PATROL_SCAN_RATE_LIMITED) {
    return null
  }
  const raw = err.data && typeof err.data === 'object' ? (err.data as Record<string, unknown>) : {}
  const cooldown = Number(raw.cooldown_sec ?? raw.retry_after_sec ?? 300)
  return {
    message: err.message,
    cooldown_sec: Number.isFinite(cooldown) && cooldown > 0 ? cooldown : 300,
  }
}

export async function listPriceLedger(
  query: ListPriceLedgerQuery = {},
): Promise<PaginatedData<PriceLedgerRowItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.keyword && query.keyword.trim()) {
    params.keyword = query.keyword.trim()
  }
  if (typeof query.welfare_registered === 'boolean') {
    params.welfare_registered = query.welfare_registered
  }
  if (typeof query.price_freeze_flag === 'boolean') {
    params.price_freeze_flag = query.price_freeze_flag
  }
  const response = await http.get<ApiResponse<PaginatedData<PriceLedgerRowItem>>>(
    '/v1/risk/price-ledger',
    { params },
  )
  return response.data.data
}

export interface PriceLedgerOperateOptions {
  draftKey?: string
  onConflictResolved?: (data: PriceLedgerResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

export async function operatePriceLedger(
  payload: PriceLedgerRequest,
  options?: PriceLedgerOperateOptions,
): Promise<PriceLedgerResponse> {
  const skuCode = payload.sku_code?.trim() || ''
  const response = await http.post<ApiResponse<PriceLedgerResponse>>(
    '/v1/risk/price-ledger',
    payload,
    {
      meta: {
        draftKey: options?.draftKey ?? `page010:price-ledger:${skuCode || payload.action}`,
        draftLabel: `四级价格台账 ${skuCode || payload.action}`,
        draftPayload: payload as unknown as Record<string, unknown>,
        conflictEntityLabel: `SKU 价格台账 ${skuCode}`,
        fetchLatest: skuCode
          ? async () => {
              const res = await listPriceLedger({ keyword: skuCode, page: 1, page_size: 5 })
              const matched = res.records.find((r) => r.sku_code === skuCode) ?? res.records[0]
              return {
                version: matched?.version ?? 1,
                record: (matched ?? {}) as unknown as Record<string, unknown>,
              }
            }
          : undefined,
        onConflictResolved: options?.onConflictResolved
          ? (res: AxiosResponse) => {
              const envelope = res.data as ApiResponse<PriceLedgerResponse>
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

export async function runPromoRecalcPatrol(
  payload: PromoRecalcPatrolRequest,
): Promise<PromoRecalcPatrolResponse> {
  const response = await http.post<ApiResponse<PromoRecalcPatrolResponse>>(
    '/v1/risk/promo-recalc-patrol',
    payload,
    {
      meta: {
        skipIdempotency: Boolean(payload.dry_run),
      },
    },
  )
  return response.data.data
}

export async function runRiskPatrolScan(
  payload: PatrolScanRequest,
): Promise<PatrolScanResponse> {
  const response = await http.post<ApiResponse<PatrolScanResponse>>(
    '/v1/risk/patrol-scan',
    payload,
    {
      timeout: 30000,
      meta: {
        skipIdempotency: Boolean(payload.dry_run),
      },
    },
  )
  return response.data.data
}

// =====================================================================
// DEV-026 REQ-026: Homepage Banner Dead-Link Patrol (API-025 BANNER_LINK)
// =====================================================================

export async function listRiskBanners(
  query: ListBannersQuery = {},
): Promise<PaginatedData<BannerPatrolItem>> {
  const params: Record<string, unknown> = {
    page: query.page ?? 1,
    page_size: query.page_size ?? 20,
  }
  if (query.channel_code) {
    params.channel_code = query.channel_code
  }
  if (query.patrol_result) {
    params.patrol_result = query.patrol_result
  }
  if (typeof query.is_online === 'boolean') {
    params.is_online = query.is_online
  }
  const response = await http.get<ApiResponse<PaginatedData<BannerPatrolItem>>>('/v1/risk/banners', {
    params,
  })
  return response.data.data
}

export async function saveRiskBanner(
  payload: BannerRegisterRequest,
  options?: BannerSaveOptions,
): Promise<BannerPatrolItem> {
  const bannerId = payload.banner_id
  const response = await http.post<ApiResponse<BannerPatrolItem>>('/v1/risk/banners', payload, {
    meta: {
      draftKey:
        options?.draftKey ?? `page010:banner:${payload.channel_code}:${payload.slot_code || 'new'}`,
      draftLabel: `首页海报坑位 ${payload.channel_code}/${payload.slot_code}`,
      draftPayload: payload as unknown as Record<string, unknown>,
      conflictEntityLabel: `首页海报坑位 ${payload.channel_code}/${payload.slot_code}`,
      fetchLatest:
        typeof bannerId === 'number'
          ? async () => {
              const res = await listRiskBanners({
                channel_code: payload.channel_code,
                page: 1,
                page_size: 100,
              })
              const matched = res.records.find((b) => b.id === bannerId)
              return {
                version: matched?.version ?? 1,
                record: (matched ?? {}) as unknown as Record<string, unknown>,
              }
            }
          : undefined,
      onConflictResolved: options?.onConflictResolved
        ? (res: AxiosResponse) => {
            const env = res.data as ApiResponse<BannerPatrolItem>
            if (env?.data) {
              options.onConflictResolved?.(env.data)
            }
          }
        : undefined,
      onConflictAdopted: options?.onConflictAdopted,
    },
  })
  return response.data.data
}
