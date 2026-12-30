import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import {
  devAutoLoginApi,
  fetchAuthMeApi,
  loginApi,
  type AuthMeData,
  type LoginRequest,
  type LoginResponseData,
  type WorkbenchTier,
} from '@/api/auth'
import { resolveUserDefaultHome } from '@/config/navigation'

export const AUTH_TOKEN_STORAGE_KEY = 'apparel_cockpit_access_token'
export const AUTH_TIER_STORAGE_KEY = 'apparel_cockpit_active_tier'
export const AUTH_MANUAL_LOGOUT_STORAGE_KEY = 'aj_manual_logout'
export const AUTH_ME_CACHE_TTL_MS = 5 * 60 * 1000

export interface DevQuickRoleOption {
  username: string
  label: string
  deptTag: string
  maskedCost: boolean
}

export const DEFAULT_DEV_QUICK_ROLES: readonly DevQuickRoleOption[] = [
  { username: 'gm', label: '总经理', deptTag: '总经办', maskedCost: false },
  { username: 'designer', label: '视觉设计师', deptTag: '视觉组', maskedCost: true },
  { username: 'cs_spec', label: '一线客服', deptTag: '客服组', maskedCost: true },
  { username: 'proc_spec', label: '采购专员', deptTag: '采购组', maskedCost: false },
  { username: 'ops_head', label: '运营主管', deptTag: '运营组', maskedCost: true },
  { username: 'prod_spec', label: '商品专员', deptTag: '商品组', maskedCost: true },
  { username: 'warehouse_qc', label: '后道仓管', deptTag: '仓储质检', maskedCost: true },
]

let devAutoLoginTestOverride: boolean | null = null

export function setDevAutoLoginOverrideForTest(enabled: boolean | null): void {
  devAutoLoginTestOverride = enabled
}

export function isDevAutoLoginEnabled(): boolean {
  if (devAutoLoginTestOverride !== null) {
    return devAutoLoginTestOverride
  }
  return import.meta.env.VITE_DEV_AUTO_LOGIN === 'true'
}

export function isManualLogout(): boolean {
  try {
    return (
      typeof sessionStorage !== 'undefined' &&
      sessionStorage.getItem(AUTH_MANUAL_LOGOUT_STORAGE_KEY) === '1'
    )
  } catch {
    return false
  }
}

export function setManualLogoutFlag(loggedOut: boolean): void {
  try {
    if (typeof sessionStorage !== 'undefined') {
      if (loggedOut) {
        sessionStorage.setItem(AUTH_MANUAL_LOGOUT_STORAGE_KEY, '1')
      } else {
        sessionStorage.removeItem(AUTH_MANUAL_LOGOUT_STORAGE_KEY)
      }
    }
  } catch {
    // Ignore restricted storage environments
  }
}

const VALID_TIERS: readonly WorkbenchTier[] = ['EMP', 'MGMT', 'GM', 'ADMIN']

function isValidTier(value: unknown): value is WorkbenchTier {
  return typeof value === 'string' && VALID_TIERS.includes(value as WorkbenchTier)
}

function safeReadStorage(key: string): string {
  try {
    const fromSession = typeof sessionStorage !== 'undefined' ? sessionStorage.getItem(key) : null
    if (fromSession) {
      return fromSession
    }
    const fromLocal = typeof localStorage !== 'undefined' ? localStorage.getItem(key) : null
    return fromLocal ?? ''
  } catch {
    return ''
  }
}

function safeWriteToken(token: string, persistLocal = false): void {
  try {
    if (typeof sessionStorage !== 'undefined') {
      if (token) {
        sessionStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token)
      } else {
        sessionStorage.removeItem(AUTH_TOKEN_STORAGE_KEY)
      }
    }
    if (typeof localStorage !== 'undefined') {
      if (token && persistLocal) {
        localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token)
      } else if (!token) {
        localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY)
      }
    }
  } catch {
    // Ignore restricted storage environments
  }
}

function safeWriteActiveTier(tier: WorkbenchTier | null): void {
  try {
    if (typeof sessionStorage !== 'undefined') {
      if (tier) {
        sessionStorage.setItem(AUTH_TIER_STORAGE_KEY, tier)
      } else {
        sessionStorage.removeItem(AUTH_TIER_STORAGE_KEY)
      }
    }
  } catch {
    // Ignore restricted storage environments
  }
}

export function getDefaultRouteForTier(tier: WorkbenchTier): string {
  switch (tier) {
    case 'GM':
      return '/cockpit'
    case 'ADMIN':
      return '/system-health'
    case 'MGMT':
    case 'EMP':
    default:
      return '/alerts'
  }
}

export const useAuthStore = defineStore('auth', () => {
  const token = ref<string>(safeReadStorage(AUTH_TOKEN_STORAGE_KEY))
  const user = ref<AuthMeData | null>(null)
  const storedTier = safeReadStorage(AUTH_TIER_STORAGE_KEY)
  const activeTier = ref<WorkbenchTier>(isValidTier(storedTier) ? storedTier : 'EMP')
  const loading = ref<boolean>(false)
  const hydrated = ref<boolean>(false)
  const lastFetchedAt = ref<number | null>(null)

  let inFlightMePromise: Promise<AuthMeData> | null = null
  let inFlightAutoLoginPromise: Promise<LoginResponseData> | null = null

  const isAuthenticated = computed<boolean>(() => Boolean(token.value))

  const permCodes = computed<Set<string>>(() => new Set(user.value?.perm_codes ?? []))

  const roles = computed<string[]>(() => user.value?.roles ?? [])

  /**
   * RULE-036 Fail-Closed：未登录或上下文未就绪时默认 true（强制脱敏隐藏成本列）
   */
  const maskCostPrice = computed<boolean>(() =>
    user.value ? Boolean(user.value.mask_cost_price) : true,
  )

  const tierLevel = computed<WorkbenchTier>(() => user.value?.tier_level ?? 'EMP')

  const availableTiers = computed<WorkbenchTier[]>(() => {
    if (!user.value) {
      return []
    }
    if (user.value.available_tiers.length > 0) {
      return user.value.available_tiers
    }
    return [user.value.tier_level]
  })

  const isMultiTier = computed<boolean>(() => availableTiers.value.length > 1)

  function setToken(newToken: string, remember = false): void {
    token.value = newToken.trim()
    safeWriteToken(token.value, remember)
  }

  function setUser(me: AuthMeData): void {
    user.value = me
    hydrated.value = true
    lastFetchedAt.value = Date.now()
    const allowed = me.available_tiers.length > 0 ? me.available_tiers : [me.tier_level]
    if (!allowed.includes(activeTier.value)) {
      activeTier.value = me.tier_level
      safeWriteActiveTier(me.tier_level)
    }
  }

  function setActiveTier(tier: WorkbenchTier): boolean {
    if (!availableTiers.value.includes(tier)) {
      return false
    }
    activeTier.value = tier
    safeWriteActiveTier(tier)
    return true
  }

  async function login(payload: LoginRequest, remember = false): Promise<LoginResponseData> {
    loading.value = true
    try {
      const data = await loginApi(payload)
      setManualLogoutFlag(false)
      setToken(data.access_token, remember)
      // 登录时优先切入用户默认工作台层级
      activeTier.value = data.user.tier_level
      safeWriteActiveTier(data.user.tier_level)
      setUser(data.user)
      return data
    } finally {
      loading.value = false
    }
  }

  async function autoLoginAs(username?: string): Promise<LoginResponseData> {
    if (!username && inFlightAutoLoginPromise) {
      return inFlightAutoLoginPromise
    }
    loading.value = true
    const req = devAutoLoginApi(username)
      .then((data) => {
        setManualLogoutFlag(false)
        setToken(data.access_token, false)
        activeTier.value = data.user.tier_level
        safeWriteActiveTier(data.user.tier_level)
        setUser(data.user)
        return data
      })
      .finally(() => {
        loading.value = false
        if (!username) {
          inFlightAutoLoginPromise = null
        }
      })

    if (!username) {
      inFlightAutoLoginPromise = req
    }
    return req
  }

  async function fetchMe(force = false): Promise<AuthMeData> {
    if (!token.value) {
      throw new Error('缺少身份认证令牌，无法获取用户信息')
    }
    const isCacheFresh =
      !force &&
      user.value !== null &&
      lastFetchedAt.value !== null &&
      Date.now() - lastFetchedAt.value < AUTH_ME_CACHE_TTL_MS

    if (isCacheFresh && user.value) {
      return user.value
    }
    if (inFlightMePromise) {
      return inFlightMePromise
    }

    loading.value = true
    inFlightMePromise = fetchAuthMeApi()
      .then((me) => {
        setUser(me)
        return me
      })
      .finally(() => {
        loading.value = false
        inFlightMePromise = null
      })

    return inFlightMePromise
  }

  function clearSession(): void {
    token.value = ''
    user.value = null
    activeTier.value = 'EMP'
    hydrated.value = false
    lastFetchedAt.value = null
    inFlightMePromise = null
    safeWriteToken('')
    safeWriteActiveTier(null)
  }

  function logout(options?: { manual?: boolean }): void {
    clearSession()
    if (options?.manual) {
      setManualLogoutFlag(true)
    }
  }

  function hasPerm(code: string | string[], match: 'any' | 'all' = 'any'): boolean {
    if (!user.value) {
      return false
    }
    if (Array.isArray(code)) {
      if (code.length === 0) {
        return true
      }
      return match === 'all'
        ? code.every((item) => permCodes.value.has(item))
        : code.some((item) => permCodes.value.has(item))
    }
    if (!code) {
      return true
    }
    return permCodes.value.has(code)
  }

  function hasAnyRole(targetRoles: string[]): boolean {
    if (!user.value || targetRoles.length === 0) {
      return false
    }
    const currentRoles = new Set(user.value.roles)
    return targetRoles.some((role) => currentRoles.has(role))
  }

  function defaultRouteForTier(tier?: WorkbenchTier): string {
    const resolvedTier = tier ?? activeTier.value ?? tierLevel.value
    if (user.value) {
      return resolveUserDefaultHome(user.value, resolvedTier)
    }
    return getDefaultRouteForTier(resolvedTier)
  }

  return {
    token,
    user,
    activeTier,
    loading,
    hydrated,
    lastFetchedAt,
    isAuthenticated,
    permCodes,
    roles,
    maskCostPrice,
    tierLevel,
    availableTiers,
    isMultiTier,
    setToken,
    setUser,
    setActiveTier,
    login,
    autoLoginAs,
    fetchMe,
    clearSession,
    logout,
    hasPerm,
    hasAnyRole,
    defaultRouteForTier,
  }
})
