import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import axios, {
  AxiosError,
  AxiosHeaders,
  type AxiosAdapter,
  type InternalAxiosRequestConfig,
} from 'axios'
import { ElMessage } from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import http, {
  ApiBizError,
  BIZ_ERROR_CODES,
  registerUnauthorizedHandler,
} from '@/api/http'
import { useAuthStore } from '@/stores/authStore'

const UUID_V4_RE =
  /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

function createMockOkAdapter(
  captured: InternalAxiosRequestConfig[],
): AxiosAdapter {
  return async (config) => {
    captured.push(config)
    return {
      data: {
        code: 0,
        message: 'ok',
        trace_id: 'tr-test-001',
        data: { ok: true },
      },
      status: 200,
      statusText: 'OK',
      headers: {},
      config,
    }
  }
}

describe('Axios 请求/响应拦截器：JWT、UUIDv4 Idempotency-Key 与 401/40101 处理', () => {
  const originalAdapter = http.defaults.adapter

  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    http.defaults.adapter = originalAdapter
    registerUnauthorizedHandler(null)
  })

  it('POST / PUT / PATCH / DELETE 自动注入有效 UUIDv4 Idempotency-Key，GET 不注入', async () => {
    const captured: InternalAxiosRequestConfig[] = []
    http.defaults.adapter = createMockOkAdapter(captured)

    const authStore = useAuthStore()
    authStore.setToken('valid-jwt-token')

    await http.get('/v1/products')
    await http.post('/v1/products', { spu_code: 'SPU-1' })
    await http.put('/v1/products/1', { title: 'Updated' })
    await http.patch('/v1/listings/1', { listing_status: 'PUBLISHED' })
    await http.delete('/v1/products/1')
    const formData = new FormData()
    formData.append('file', new Blob(['xlsx-bytes']), 'import.xlsx')
    await http.post('/v1/cs/image-search', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
    await http.post('/v1/ops/knowledge-base/1/reuse')

    expect(captured).toHaveLength(7)

    // GET: 有 Bearer，无 Idempotency-Key
    const getHeaders = AxiosHeaders.from(captured[0]!.headers)
    expect(getHeaders.get('Authorization')).toBe('Bearer valid-jwt-token')
    expect(getHeaders.has('Idempotency-Key')).toBe(false)

    // POST (含 multipart/form-data & 无 body reuse) / PUT / PATCH / DELETE: 均有独立 UUIDv4 Idempotency-Key 与 Bearer
    const keys = new Set<string>()
    for (const idx of [1, 2, 3, 4, 5, 6]) {
      const headers = AxiosHeaders.from(captured[idx]!.headers)
      expect(headers.get('Authorization')).toBe('Bearer valid-jwt-token')
      const key = String(headers.get('Idempotency-Key') ?? '')
      expect(key).toMatch(UUID_V4_RE)
      keys.add(key)
    }
    expect(keys.size).toBe(6)
  })

  it('登录接口 /v1/auth/login 不注入 Authorization 与 Idempotency-Key；显式传入的幂等键不被覆盖', async () => {
    const captured: InternalAxiosRequestConfig[] = []
    http.defaults.adapter = createMockOkAdapter(captured)

    const authStore = useAuthStore()
    authStore.setToken('existing-token')

    await http.post('/v1/auth/login', { username: 'gm', password: 'pw' })
    await http.post(
      '/v1/procurement/orders',
      { qty: 100 },
      { headers: { 'Idempotency-Key': 'custom-caller-key-123' } },
    )

    const loginHeaders = AxiosHeaders.from(captured[0]!.headers)
    expect(loginHeaders.has('Authorization')).toBe(false)
    expect(loginHeaders.has('Idempotency-Key')).toBe(false)

    const customHeaders = AxiosHeaders.from(captured[1]!.headers)
    expect(customHeaders.get('Idempotency-Key')).toBe('custom-caller-key-123')
  })

  it('收到 HTTP 401 / 40101 时清空登录态并触发跳转至 /login', async () => {
    const redirectSpy = vi.fn()
    registerUnauthorizedHandler(redirectSpy)

    const authStore = useAuthStore()
    authStore.setToken('expired-token')
    authStore.setUser({
      user_id: 1,
      username: 'ops_user',
      name: '运营专员',
      dept_code: 'OPS',
      dept_name: '运营组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_OPS_CHANNEL'],
      managed_channels: ['TMALL'],
      perm_codes: ['cockpit:alerts:read'],
      mask_cost_price: true,
    })

    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Request failed with status code 401',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 401,
          statusText: 'Unauthorized',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.TOKEN_EXPIRED,
            message: '登录态已过期，请重新登录',
            trace_id: 'tr-401',
            data: null,
          },
        },
      )
    }

    await expect(http.get('/v1/auth/me')).rejects.toBeInstanceOf(ApiBizError)
    expect(authStore.token).toBe('')
    expect(authStore.user).toBeNull()
    expect(redirectSpy).toHaveBeenCalledTimes(1)
  })

  it('Axios 实例保持干净错误封装（非 401/409 业务错误如 42210 正常转为 ApiBizError）', async () => {
    expect(axios.isAxiosError(new Error('plain'))).toBe(false)
    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Unprocessable',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 422,
          statusText: 'Unprocessable Entity',
          headers: {},
          config,
          data: {
            code: BIZ_ERROR_CODES.FABRIC_COMPOSITION_INVALID,
            message: '面料成分百分比合计必须等于 100%',
            trace_id: 'tr-42210',
            data: { total: 95 },
          },
        },
      )
    }

    await expect(http.post('/v1/products', { fabric: '95%' })).rejects.toMatchObject({
      httpStatus: 422,
      code: BIZ_ERROR_CODES.FABRIC_COMPOSITION_INVALID,
      traceId: 'tr-42210',
    })
  })

  it('responseType=blob 下载遇 HTTP 403 JSON 业务错误信封（如 40301 越权下载含成本 ERP 包）自动解码为精确 ApiBizError(40301)', async () => {
    const jsonBlob = new Blob(
      [
        JSON.stringify({
          code: BIZ_ERROR_CODES.NO_COCKPIT_ACCESS,
          message: '当前岗位角色无权下载包含采购成本字段的 ERP 导出包',
          trace_id: 'tr-blob-40301',
          data: { package_name: 'erp-SPU-088-cost.xlsx' },
        }),
      ],
      { type: 'application/json' },
    )

    http.defaults.adapter = async (config) => {
      throw new AxiosError(
        'Request failed with status code 403',
        'ERR_BAD_REQUEST',
        config,
        {},
        {
          status: 403,
          statusText: 'Forbidden',
          headers: { 'content-type': 'application/json' },
          config,
          data: jsonBlob,
        },
      )
    }

    await expect(
      http.get<Blob>('/v1/products/erp-packages/erp-SPU-088-cost.xlsx', {
        responseType: 'blob',
      }),
    ).rejects.toMatchObject({
      httpStatus: 403,
      code: BIZ_ERROR_CODES.NO_COCKPIT_ACCESS,
      message: '当前岗位角色无权下载包含采购成本字段的 ERP 导出包',
      traceId: 'tr-blob-40301',
    })
  })
})
