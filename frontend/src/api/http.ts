import axios, {
  AxiosHeaders,
  type AxiosInstance,
  type AxiosRequestConfig,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from 'axios'
import { ElMessage } from 'element-plus'
import { getActivePinia } from 'pinia'
import pinia from '@/stores'
import { useAuthStore } from '@/stores/authStore'
import { useConflictStore } from '@/stores/conflictStore'
import { useDraftRecoveryStore } from '@/stores/draftRecoveryStore'

/**
 * 后端统一响应信封（对齐 docs/specs/02_前端交互与后端接口方案.md 第四章）
 */
export interface ApiResponse<T = unknown> {
  code: number
  message: string
  trace_id: string
  data: T
}

/**
 * 通用分页查询参数
 */
export interface PaginationQuery {
  page?: number
  page_size?: number
  sort_by?: string
  sort_order?: 'asc' | 'desc'
}

/**
 * 通用分页响应数据结构
 */
export interface PaginatedData<T> {
  total: number
  page: number
  page_size: number
  records: T[]
}

/**
 * 40901 乐观锁冲突附加数据结构
 */
export interface OptimisticConflictPayload {
  entity_label?: string
  entity_type?: string
  entity_id?: string | number
  reason?: string
  expected_version?: number
  current_version?: number
  new_version?: number
  latest_record?: Record<string, unknown> | null
  server_snapshot?: Record<string, unknown> | null
  [key: string]: unknown
}

/**
 * Axios 请求元信息扩展：支持断网草稿保护与 40901 冲突自动拉新重提
 */
export interface RequestInterceptorMeta {
  skipAuth?: boolean
  skipIdempotency?: boolean
  skipErrorToast?: boolean
  draftKey?: string
  draftLabel?: string
  draftPayload?: Record<string, unknown>
  conflictEntityLabel?: string
  conflictFieldLabels?: Record<string, string>
  fetchLatest?: () => Promise<{
    version: number
    record: Record<string, unknown>
  }>
  onConflictResolved?: (response: AxiosResponse) => void
  onConflictAdopted?: (serverSnapshot: Record<string, unknown> | null, newVersion: number) => void
}

declare module 'axios' {
  interface AxiosRequestConfig {
    meta?: RequestInterceptorMeta
  }
  interface InternalAxiosRequestConfig {
    meta?: RequestInterceptorMeta
  }
}

/**
 * 业务五位错误码常量表（40001 ~ 50301，对齐 Spec 02）
 */
export const BIZ_ERROR_CODES = {
  OK: 0,
  // 400/422 通用参数校验
  INVALID_ENUM_FILTER: 40001,
  INVALID_PROMO_TIER: 40002,
  MISSING_ORDER_PROMISE_TIME: 40003,
  // 401 鉴权
  TOKEN_EXPIRED: 40101,
  // 403 RBAC 与职责分离
  NO_COCKPIT_ACCESS: 40301,
  ONLY_GM_CAN_LOCK_ROI: 40302,
  SELF_REVIEW_FORBIDDEN: 40303,
  DUAL_SIGN_REQUIRED: 40304,
  WELFARE_PRICE_UNAPPROVED: 40305,
  // 409 乐观锁与唯一键冲突
  OPTIMISTIC_LOCK_CONFLICT: 40901,
  DUPLICATE_SPU_OR_SKU: 40902,
  DUPLICATE_CREDIT_CODE: 40903,
  DUPLICATE_SAMPLE_SEQ: 40904,
  SAMPLE_ALREADY_LOANED: 40905,
  // 422 业务域规则拦截
  RED_SLA_OUT_OF_WINDOW: 42201,
  EXCEL_TEMPLATE_INVALID: 42202,
  MISSING_PERIOD_TARGET: 42203,
  COMPETITOR_NOT_WHITELISTED: 42204,
  INVALID_AD_METRIC: 42205,
  MISSING_RECTIFY_EVIDENCE: 42206,
  DUAL_LOOP_CLOSE_UNMET: 42207,
  MISSING_SPEC_OR_SIZE_CHART: 42208,
  INVALID_GB18401_CLASS: 42209,
  FABRIC_COMPOSITION_INVALID: 42210,
  PROMOTION_PAUSED_SPU_BLOCKED: 42211,
  SPU_MASTER_NOT_ACTIVE: 42212,
  MISSING_RAW_VAULT_HASH: 42213,
  DELTA_E_EXCEEDED: 42214,
  SPU_PAUSED_OR_INCOMPLETE: 42215,
  INTERCEPTED_DRAFT_IN_BATCH: 42216,
  MISSING_INVENTORY_REPORT_REASON: 42217,
  REVIEW_CHANNEL_MISMATCH: 42218,
  PROGRESS_REASON_TOO_SHORT: 42219,
  CAPACITY_NOT_VERIFIED: 42220,
  SUPPLIER_NOT_ACTIVE: 42221,
  MISSING_NEW_ETA: 42222,
  DEFECT_TABLE_MISSING_COLS: 42223,
  // 429 频控
  PATROL_SCAN_RATE_LIMITED: 42901,
  // 5xx 外部系统与基础设施依赖
  INTERNAL_ERROR: 50001,
  ERP_GATEWAY_TIMEOUT: 50201,
  SERVICE_UNAVAILABLE: 50301,
} as const

export type BizErrorCode = (typeof BIZ_ERROR_CODES)[keyof typeof BIZ_ERROR_CODES]

export interface ApiBizErrorInit<T = unknown> {
  httpStatus: number
  code: number
  message: string
  traceId: string
  data?: T | null
}

/**
 * 标准化前后端业务错误对象（供视图与 DEV-005 全局拦截器统一处理）
 */
export class ApiBizError<T = unknown> extends Error {
  public readonly httpStatus: number
  public readonly code: number
  public readonly traceId: string
  public readonly data: T | null

  constructor(init: ApiBizErrorInit<T>) {
    super(init.message)
    this.name = 'ApiBizError'
    this.httpStatus = init.httpStatus
    this.code = init.code
    this.traceId = init.traceId
    this.data = init.data ?? null
  }
}

export function isApiResponse<T = unknown>(payload: unknown): payload is ApiResponse<T> {
  if (!payload || typeof payload !== 'object') {
    return false
  }
  const obj = payload as Record<string, unknown>
  return (
    typeof obj.code === 'number' &&
    typeof obj.message === 'string' &&
    typeof obj.trace_id === 'string' &&
    'data' in obj
  )
}

const MUTATING_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

/**
 * 生成 RFC4122 UUIDv4 幂等键（优先使用 crypto.randomUUID，兼容无 randomUUID 环境）
 */
export function generateIdempotencyKey(): string {
  const cryptoObj = globalThis.crypto
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') {
    return cryptoObj.randomUUID()
  }
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
    const bytes = new Uint8Array(16)
    cryptoObj.getRandomValues(bytes)
    bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40
    bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (char) => {
    const rand = Math.floor(Math.random() * 16)
    const val = char === 'x' ? rand : (rand & 0x3) | 0x8
    return val.toString(16)
  })
}

function isLoginEndpoint(url?: string): boolean {
  if (!url) {
    return false
  }
  const cleanPath = url.split('?')[0] ?? ''
  return (
    cleanPath.endsWith('/v1/auth/login') ||
    cleanPath === '/auth/login' ||
    cleanPath.endsWith('/v1/auth/dev-auto-login') ||
    cleanPath.endsWith('/v1/auth/dev-accounts')
  )
}

function resolvePiniaInstance() {
  return getActivePinia() ?? pinia
}

function ensureHeaders(config: InternalAxiosRequestConfig): AxiosHeaders {
  if (config.headers instanceof AxiosHeaders) {
    return config.headers
  }
  const headers = AxiosHeaders.from(config.headers)
  config.headers = headers
  return headers
}

function extractRecordFromData(raw: unknown): Record<string, unknown> | null {
  if (!raw) {
    return null
  }
  if (typeof raw === 'string') {
    try {
      const parsed: unknown = JSON.parse(raw)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        return parsed as Record<string, unknown>
      }
      return null
    } catch {
      return null
    }
  }
  if (typeof raw === 'object' && !Array.isArray(raw)) {
    return { ...(raw as Record<string, unknown>) }
  }
  return null
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value)
}

async function decodeErrorPayload(raw: unknown): Promise<unknown> {
  if (typeof Blob !== 'undefined' && raw instanceof Blob) {
    try {
      const text =
        typeof raw.text === 'function'
          ? await raw.text()
          : await new Response(raw).text()
      const trimmed = text.trim()
      if (trimmed.startsWith('{') || trimmed.startsWith('[')) {
        return JSON.parse(trimmed) as unknown
      }
    } catch {
      return raw
    }
  }
  return raw
}

export type UnauthorizedRedirectHandler = (redirectFullPath: string) => void

let unauthorizedRedirectHandler: UnauthorizedRedirectHandler | null = null

/**
 * 由路由模块注册 401/40101 跳转处理，避免 http.ts 与 router 形成循环依赖
 */
export function registerUnauthorizedHandler(handler: UnauthorizedRedirectHandler | null): void {
  unauthorizedRedirectHandler = handler
}

function getCurrentRouteFullPath(): string {
  if (typeof window === 'undefined') {
    return '/'
  }
  return `${window.location.pathname}${window.location.search}${window.location.hash}` || '/'
}

function handleUnauthorized(config: AxiosRequestConfig | undefined, message: string): void {
  if (isLoginEndpoint(config?.url)) {
    return
  }
  const authStore = useAuthStore(resolvePiniaInstance())
  authStore.clearSession()

  if (!config?.meta?.skipErrorToast) {
    ElMessage.warning(message || '登录态已过期，请重新登录')
  }

  const currentPath = getCurrentRouteFullPath()
  if (unauthorizedRedirectHandler) {
    unauthorizedRedirectHandler(currentPath)
  }
}

function handleNetworkDrop(config: AxiosRequestConfig | undefined): void {
  const draftStore = useDraftRecoveryStore(resolvePiniaInstance())
  draftStore.setOffline(true)

  const draftKey = config?.meta?.draftKey
  if (draftKey) {
    const payload = config?.meta?.draftPayload ?? extractRecordFromData(config?.data)
    if (payload) {
      draftStore.saveDraft(draftKey, payload, {
        label: config?.meta?.draftLabel ?? draftKey,
        networkProtected: true,
        routePath: getCurrentRouteFullPath(),
      })
    } else {
      draftStore.markNetworkProtected(draftKey)
    }
  }

  draftStore.protectAllActiveDrafts()

  if (!config?.meta?.skipErrorToast) {
    ElMessage.warning('网络中断，已为您自动本地暂存表单草稿，恢复后可一键续传')
  }
}

async function handleOptimisticConflict(
  config: AxiosRequestConfig | undefined,
  apiError: ApiBizError,
): Promise<void> {
  const conflictData: OptimisticConflictPayload = isPlainRecord(apiError.data)
    ? (apiError.data as OptimisticConflictPayload)
    : {}

  // 对齐后端 DEV-004 idempotency.py：幂等载荷冲突 / 处理中超时不误弹版本 Diff 弹窗
  if (
    conflictData.reason === 'idempotency_payload_mismatch' ||
    conflictData.reason === 'idempotency_in_progress'
  ) {
    if (!config?.meta?.skipErrorToast) {
      ElMessage.warning(
        apiError.message ||
          (conflictData.reason === 'idempotency_in_progress'
            ? '相同请求正在处理中，请稍候片刻再试'
            : '幂等键重复但请求参数已变化，请重新提交'),
      )
    }
    return
  }

  const conflictStore = useConflictStore(resolvePiniaInstance())

  const localDraft =
    config?.meta?.draftPayload ?? extractRecordFromData(config?.data) ?? null

  const draftVersion =
    localDraft && typeof localDraft.version === 'number' ? localDraft.version : 0

  const expectedVersion =
    typeof conflictData.expected_version === 'number'
      ? conflictData.expected_version
      : draftVersion

  let newVersion =
    typeof conflictData.new_version === 'number'
      ? conflictData.new_version
      : typeof conflictData.current_version === 'number'
        ? conflictData.current_version
        : expectedVersion + 1

  let serverSnapshot: Record<string, unknown> | null = isPlainRecord(conflictData.latest_record)
    ? conflictData.latest_record
    : isPlainRecord(conflictData.server_snapshot)
      ? conflictData.server_snapshot
      : null

  if (!serverSnapshot && config?.meta?.fetchLatest) {
    try {
      const latest = await config.meta.fetchLatest()
      if (latest && isPlainRecord(latest.record)) {
        serverSnapshot = latest.record
      }
      if (typeof latest?.version === 'number') {
        newVersion = latest.version
      }
    } catch {
      // Fall back to conflict payload even if secondary fetch fails
    }
  }

  const derivedBackendEntityLabel =
    typeof conflictData.entity_type === 'string' && conflictData.entity_type
      ? conflictData.entity_id !== undefined && conflictData.entity_id !== ''
        ? `${conflictData.entity_type} #${conflictData.entity_id}`
        : conflictData.entity_type
      : null

  const entityLabel =
    config?.meta?.conflictEntityLabel ??
    (typeof conflictData.entity_label === 'string' && conflictData.entity_label
      ? conflictData.entity_label
      : derivedBackendEntityLabel ?? '业务单据')

  conflictStore.openConflict({
    entityLabel,
    expectedVersion,
    newVersion,
    serverSnapshot,
    localDraft,
    fieldLabels: config?.meta?.conflictFieldLabels,
    traceId: apiError.traceId,
    message: apiError.message,
    onAdoptServer: config?.meta?.onConflictAdopted,
    onRetryWithNewVersion: async (targetVersion, mergedPayload) => {
      if (!config) {
        throw new Error('缺少原始请求配置，无法自动重试')
      }
      const rawHeaders =
        config.headers instanceof AxiosHeaders
          ? config.headers.toJSON()
          : config.headers
      const nextHeaders = new AxiosHeaders(rawHeaders as Record<string, string>)
      // 使用新的幂等键提交合并后的新版本数据（克隆头对象避免污染原请求快照）
      nextHeaders.set('Idempotency-Key', generateIdempotencyKey())
      const retryConfig: AxiosRequestConfig = {
        ...config,
        headers: nextHeaders,
        data: {
          ...mergedPayload,
          version: targetVersion,
        },
        meta: {
          ...config.meta,
          draftPayload: {
            ...mergedPayload,
            version: targetVersion,
          },
        },
      }
      const response = await http.request(retryConfig)
      config.meta?.onConflictResolved?.(response)
      return response
    },
  })
}

export const http: AxiosInstance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 15000,
  headers: {
    Accept: 'application/json',
  },
})

/**
 * 请求拦截器（DEV-005）：
 * 1. 自动注入 Authorization Bearer JWT（登录接口除外）
 * 2. 为所有写方法（POST/PUT/PATCH/DELETE，登录接口除外）自动生成并注入 UUIDv4 Idempotency-Key
 */
http.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const headers = ensureHeaders(config)
  const loginReq = isLoginEndpoint(config.url)

  if (!loginReq && !config.meta?.skipAuth && !headers.has('Authorization')) {
    const authStore = useAuthStore(resolvePiniaInstance())
    if (authStore.token) {
      headers.set('Authorization', `Bearer ${authStore.token}`)
    }
  }

  const method = (config.method ?? 'GET').toUpperCase()
  if (
    !loginReq &&
    !config.meta?.skipIdempotency &&
    MUTATING_METHODS.has(method) &&
    !headers.has('Idempotency-Key')
  ) {
    headers.set('Idempotency-Key', generateIdempotencyKey())
  }

  return config
})

/**
 * 响应与异常拦截器（DEV-005）：
 * 1. 统一解析 { code, message, trace_id, data } 信封并标准化为 ApiBizError
 * 2. 401 / 40101 自动清理会话并跳转 /login?redirect=...
 * 3. 网络中断/离线自动触发 sessionStorage 表单草稿保护并温和提示
 * 4. 409 / 40901 乐观锁冲突自动拉取最新版本并弹出全局左右 Diff 合并恢复弹窗
 */
http.interceptors.response.use(
  async (response: AxiosResponse) => {
    const payload = response.data
    if (isApiResponse(payload) && payload.code !== BIZ_ERROR_CODES.OK) {
      const bizErr = new ApiBizError({
        httpStatus: response.status,
        code: payload.code,
        message: payload.message,
        traceId: payload.trace_id,
        data: payload.data,
      })
      if (bizErr.code === BIZ_ERROR_CODES.TOKEN_EXPIRED) {
        handleUnauthorized(response.config, bizErr.message)
      } else if (bizErr.code === BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT) {
        await handleOptimisticConflict(response.config, bizErr)
      }
      return Promise.reject(bizErr)
    }
    return response
  },
  async (error: unknown) => {
    if (axios.isAxiosError(error)) {
      const config = error.config
      const status = error.response?.status ?? 0

      // 网络断开 / 无服务端响应
      if (!error.response || error.code === 'ERR_NETWORK') {
        handleNetworkDrop(config)
        return Promise.reject(
          new ApiBizError({
            httpStatus: 0,
            code: BIZ_ERROR_CODES.SERVICE_UNAVAILABLE,
            message: '网络中断，已为您自动本地暂存表单草稿，恢复后可一键续传',
            traceId: '',
            data: null,
          }),
        )
      }

      const payload = await decodeErrorPayload(error.response.data)

      const bizErr = isApiResponse(payload)
        ? new ApiBizError({
            httpStatus: status,
            code: payload.code,
            message: payload.message,
            traceId: payload.trace_id,
            data: payload.data,
          })
        : new ApiBizError({
            httpStatus: status,
            code:
              status === 401
                ? BIZ_ERROR_CODES.TOKEN_EXPIRED
                : status === 409
                  ? BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT
                  : BIZ_ERROR_CODES.SERVICE_UNAVAILABLE,
            message: error.message || '网络请求失败，请检查后端服务连接',
            traceId: '',
            data: isPlainRecord(payload) ? payload : null,
          })

      if (status === 401 || bizErr.code === BIZ_ERROR_CODES.TOKEN_EXPIRED) {
        handleUnauthorized(config, bizErr.message)
      } else if (
        bizErr.code === BIZ_ERROR_CODES.OPTIMISTIC_LOCK_CONFLICT ||
        (status === 409 && !isApiResponse(payload))
      ) {
        await handleOptimisticConflict(config, bizErr)
      }

      return Promise.reject(bizErr)
    }
    return Promise.reject(error)
  },
)

export default http
