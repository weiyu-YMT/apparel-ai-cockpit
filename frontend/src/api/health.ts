import http, { ApiBizError, type ApiResponse } from './http'

export interface PostgresHealth {
  ok: boolean
  latency_ms: number | null
  current_user: string | null
  database: string | null
  table_count: number | null
  expected_table_count?: number | null
  rule_seed_count: number | null
  pgvector_available: boolean
  pgvector_installed: boolean
  error: string | null
}

export interface RedisHealth {
  ok: boolean
  latency_ms: number | null
  db_index: number | null
  error: string | null
}

export interface MinioRawVaultHealth {
  bucket: string
  exists: boolean
  versioning_status: string | null
  object_lock_enabled: boolean
}

export interface MinioBizAssetsHealth {
  bucket: string
  exists: boolean
}

export interface MinioHealth {
  ok: boolean
  latency_ms: number | null
  endpoint: string
  raw_vault: MinioRawVaultHealth
  biz_assets: MinioBizAssetsHealth
  error: string | null
}

export interface HealthzDependencies {
  postgres: PostgresHealth
  redis: RedisHealth
  minio: MinioHealth
}

export interface HealthzData {
  status: 'healthy' | 'degraded'
  service: string
  version: string
  env: string
  timezone: string
  checked_at: string
  dependencies: HealthzDependencies
}

export interface HealthCheckResult {
  httpStatus: number
  envelope: ApiResponse<HealthzData>
}

function isHealthzData(payload: unknown): payload is HealthzData {
  if (!payload || typeof payload !== 'object') {
    return false
  }
  const obj = payload as Record<string, unknown>
  return (
    typeof obj.status === 'string' &&
    typeof obj.service === 'string' &&
    typeof obj.dependencies === 'object' &&
    obj.dependencies !== null
  )
}

/**
 * 调用后端 GET /api/v1/healthz 实时探测 PG16 / Redis 7 / MinIO 双桶连通与隔离状态。
 * 当后端返回 HTTP 503 + code=50301 且仍携带结构化 dependencies 诊断数据时，正常透传给页面展示明细。
 */
export async function fetchSystemHealth(): Promise<HealthCheckResult> {
  try {
    const response = await http.get<ApiResponse<HealthzData>>('/v1/healthz', {
      headers: {
        'Cache-Control': 'no-store',
      },
    })
    return {
      httpStatus: response.status,
      envelope: response.data,
    }
  } catch (err: unknown) {
    if (err instanceof ApiBizError && isHealthzData(err.data)) {
      return {
        httpStatus: err.httpStatus,
        envelope: {
          code: err.code,
          message: err.message,
          trace_id: err.traceId,
          data: err.data,
        },
      }
    }
    throw err
  }
}
