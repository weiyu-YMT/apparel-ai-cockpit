import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { fetchSystemHealth, type HealthzData } from '@/api/health'
import { ApiBizError } from '@/api/http'

export type SystemOverallStatus = 'healthy' | 'degraded' | 'down' | 'unknown'

export const useSystemStore = defineStore('system', () => {
  const health = ref<HealthzData | null>(null)
  const httpStatus = ref<number | null>(null)
  const bizCode = ref<number | null>(null)
  const message = ref<string>('')
  const traceId = ref<string>('')
  const loading = ref<boolean>(false)
  const error = ref<string | null>(null)
  const lastCheckedAt = ref<string | null>(null)

  const overallStatus = computed<SystemOverallStatus>(() => {
    if (health.value) {
      return health.value.status === 'healthy' ? 'healthy' : 'degraded'
    }
    if (error.value) {
      return 'down'
    }
    return 'unknown'
  })

  async function checkHealth(): Promise<void> {
    loading.value = true
    error.value = null
    try {
      const result = await fetchSystemHealth()
      httpStatus.value = result.httpStatus
      bizCode.value = result.envelope.code
      message.value = result.envelope.message
      traceId.value = result.envelope.trace_id
      health.value = result.envelope.data
      lastCheckedAt.value = result.envelope.data.checked_at
    } catch (err: unknown) {
      health.value = null
      if (err instanceof ApiBizError) {
        httpStatus.value = err.httpStatus || null
        bizCode.value = err.code
        message.value = err.message
        traceId.value = err.traceId
        error.value = err.message
      } else if (err instanceof Error) {
        httpStatus.value = null
        bizCode.value = null
        message.value = err.message
        traceId.value = ''
        error.value = err.message
      } else {
        httpStatus.value = null
        bizCode.value = null
        message.value = '未知错误'
        traceId.value = ''
        error.value = '无法连接后端健康检查接口'
      }
      lastCheckedAt.value = new Date().toISOString()
    } finally {
      loading.value = false
    }
  }

  return {
    health,
    httpStatus,
    bizCode,
    message,
    traceId,
    loading,
    error,
    lastCheckedAt,
    overallStatus,
    checkHealth,
  }
})
