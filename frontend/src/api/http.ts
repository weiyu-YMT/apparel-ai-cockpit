import axios, { type AxiosInstance, type AxiosResponse } from 'axios'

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

export const http: AxiosInstance = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || '/api',
  timeout: 15000,
  headers: {
    Accept: 'application/json',
  },
})

/**
 * 请求拦截器扩展位：
 * - DEV-005 将在此处注入 Authorization Bearer JWT 与写请求 UUIDv4 Idempotency-Key 头
 */
http.interceptors.request.use((config) => config)

/**
 * 响应拦截器：
 * - 统一解析 { code, message, trace_id, data } 信封并标准化为 ApiBizError
 * - DEV-005 将在此处扩展 40101 登录跳转、40901 乐观锁冲突弹窗与断网草稿保护
 */
http.interceptors.response.use(
  (response: AxiosResponse) => {
    const payload = response.data
    if (isApiResponse(payload) && payload.code !== BIZ_ERROR_CODES.OK) {
      return Promise.reject(
        new ApiBizError({
          httpStatus: response.status,
          code: payload.code,
          message: payload.message,
          traceId: payload.trace_id,
          data: payload.data,
        }),
      )
    }
    return response
  },
  (error: unknown) => {
    if (axios.isAxiosError(error)) {
      const status = error.response?.status ?? 0
      const payload = error.response?.data
      if (isApiResponse(payload)) {
        return Promise.reject(
          new ApiBizError({
            httpStatus: status,
            code: payload.code,
            message: payload.message,
            traceId: payload.trace_id,
            data: payload.data,
          }),
        )
      }
      return Promise.reject(
        new ApiBizError({
          httpStatus: status,
          code: BIZ_ERROR_CODES.SERVICE_UNAVAILABLE,
          message: error.message || '网络请求失败，请检查后端服务连接',
          traceId: '',
          data: null,
        }),
      )
    }
    return Promise.reject(error)
  },
)

export default http
