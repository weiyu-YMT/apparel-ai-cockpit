import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export interface CockpitAlertCounts {
  redCount: number
  yellowCount: number
  blueCount: number
  overdueCount: number
}

/**
 * 总经理驾驶舱与全局顶栏红/黄/蓝异常徽标计数 Store（DEV-005 强类型壳，供 DEV-006/DEV-021 注入实时轮询数据）
 */
export const useCockpitAlertStore = defineStore('cockpitAlert', () => {
  const redCount = ref<number>(0)
  const yellowCount = ref<number>(0)
  const blueCount = ref<number>(0)
  const overdueCount = ref<number>(0)
  const lastSyncedAt = ref<string | null>(null)
  const loading = ref<boolean>(false)

  const totalActiveCount = computed<number>(
    () => redCount.value + yellowCount.value + blueCount.value,
  )

  const hasRedAlert = computed<boolean>(() => redCount.value > 0)

  function setCounts(counts: Partial<CockpitAlertCounts>, syncedAt?: string): void {
    if (typeof counts.redCount === 'number') {
      redCount.value = Math.max(0, counts.redCount)
    }
    if (typeof counts.yellowCount === 'number') {
      yellowCount.value = Math.max(0, counts.yellowCount)
    }
    if (typeof counts.blueCount === 'number') {
      blueCount.value = Math.max(0, counts.blueCount)
    }
    if (typeof counts.overdueCount === 'number') {
      overdueCount.value = Math.max(0, counts.overdueCount)
    }
    lastSyncedAt.value = syncedAt ?? new Date().toISOString()
  }

  function reset(): void {
    redCount.value = 0
    yellowCount.value = 0
    blueCount.value = 0
    overdueCount.value = 0
    lastSyncedAt.value = null
    loading.value = false
  }

  return {
    redCount,
    yellowCount,
    blueCount,
    overdueCount,
    lastSyncedAt,
    loading,
    totalActiveCount,
    hasRedAlert,
    setCounts,
    reset,
  }
})
