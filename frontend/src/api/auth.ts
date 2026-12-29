import http, { type ApiResponse } from './http'

/**
 * 三层工作台 + 系统运维层级枚举（严格对齐 backend/app/core/security.py WorkbenchTier）
 */
export type WorkbenchTier = 'EMP' | 'MGMT' | 'GM' | 'ADMIN'

/**
 * Spec 01 §5.1 权威 13 类 RBAC 角色编码
 */
export type RoleCode =
  | 'ROLE_PROD_SPEC'
  | 'ROLE_DATA_SPEC'
  | 'ROLE_ASSET_SPEC'
  | 'ROLE_DESIGNER'
  | 'ROLE_LISTING_SPEC'
  | 'ROLE_OPS_CHANNEL'
  | 'ROLE_PROC_SPEC'
  | 'ROLE_WAREHOUSE_QC'
  | 'ROLE_CS_SPEC'
  | 'ROLE_DEPT_HEAD'
  | 'ROLE_COMPLIANCE'
  | 'ROLE_GM'
  | 'ROLE_SYS_ADMIN'

/**
 * POST /api/v1/auth/login 请求体（对齐 backend/app/schemas/auth.py LoginRequest）
 */
export interface LoginRequest {
  username: string
  password: string
}

/**
 * API-001 GET /api/v1/auth/me 响应数据体（对齐 backend/app/schemas/auth.py AuthMeData）
 */
export interface AuthMeData {
  user_id: number
  username: string
  name: string
  dept_code: string
  dept_name: string
  tier_level: WorkbenchTier
  available_tiers: WorkbenchTier[]
  roles: string[]
  managed_channels: string[]
  perm_codes: string[]
  mask_cost_price: boolean
}

/**
 * POST /api/v1/auth/login 响应数据体（对齐 backend/app/schemas/auth.py LoginResponseData）
 */
export interface LoginResponseData {
  access_token: string
  token_type: string
  expires_in: number
  user: AuthMeData
}

/**
 * 开发态免密预览账号摘要（对齐 GET /api/v1/auth/dev-accounts，不含任何密码与成本数据）
 */
export interface DevSandboxAccount {
  username: string
  real_name: string
  dept_code: string
  role_codes: string[]
  name?: string
  dept_name?: string
  mask_cost_price?: boolean
}

/**
 * 账号密码登录并签发 JWT Bearer 令牌
 */
export async function loginApi(payload: LoginRequest): Promise<LoginResponseData> {
  const response = await http.post<ApiResponse<LoginResponseData>>('/v1/auth/login', payload, {
    meta: {
      skipAuth: true,
      skipIdempotency: true,
      skipErrorToast: true,
    },
  })
  return response.data.data
}

/**
 * 仅开发环境免密预览：免密码签发真实 HS256 JWT（生产环境 403 硬阻断）
 */
export async function devAutoLoginApi(username?: string): Promise<LoginResponseData> {
  const payload = username && username.trim() ? { username: username.trim() } : {}
  const response = await http.post<ApiResponse<LoginResponseData>>(
    '/v1/auth/dev-auto-login',
    payload,
    {
      meta: {
        skipAuth: true,
        skipIdempotency: true,
        skipErrorToast: true,
      },
    },
  )
  return response.data.data
}

/**
 * 仅开发环境免密预览：拉取可一键切换的沙盒演示账号列表（无密码/无成本数据）
 */
export async function listDevAccountsApi(): Promise<DevSandboxAccount[]> {
  const response = await http.get<
    ApiResponse<DevSandboxAccount[] | { accounts?: DevSandboxAccount[] }>
  >('/v1/auth/dev-accounts', {
    headers: {
      'Cache-Control': 'no-store',
    },
    meta: {
      skipAuth: true,
      skipErrorToast: true,
    },
  })
  const data = response.data.data
  if (Array.isArray(data)) {
    return data
  }
  if (data && Array.isArray(data.accounts)) {
    return data.accounts
  }
  return []
}

/**
 * API-001 获取当前登录用户权限与三层工作台路由信息
 */
export async function fetchAuthMeApi(): Promise<AuthMeData> {
  const response = await http.get<ApiResponse<AuthMeData>>('/v1/auth/me', {
    headers: {
      'Cache-Control': 'no-store',
    },
  })
  return response.data.data
}
