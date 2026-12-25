import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

export interface ConflictDiffField {
  field: string
  label: string
  serverValue: unknown
  localValue: unknown
  changed: boolean
}

export type RetryWithNewVersionHandler = (
  newVersion: number,
  mergedPayload: Record<string, unknown>,
) => Promise<unknown>

export type AdoptServerHandler = (
  serverSnapshot: Record<string, unknown> | null,
  newVersion: number,
) => void

export interface OpenConflictOptions {
  entityLabel?: string
  expectedVersion: number
  newVersion: number
  serverSnapshot: Record<string, unknown> | null
  localDraft: Record<string, unknown> | null
  fieldLabels?: Record<string, string>
  traceId?: string
  message?: string
  onRetryWithNewVersion?: RetryWithNewVersionHandler
  onAdoptServer?: AdoptServerHandler
}

const DEFAULT_FIELD_LABELS: Record<string, string> = {
  version: '乐观锁版本号',
  status: '业务状态',
  ticket_status: '工单状态',
  severity_level: '风险等级',
  rectify_summary: '整改处理说明',
  supervise_comment: '督办指令说明',
  review_comment: '复核审批意见',
  spu_code: '商品款号 (SPU)',
  sku_code: 'SKU 编码',
  title: '商品标题',
  tag_price: '吊牌价',
  live_price: '直播价',
  promo_price: '大促价',
  order_qty: '采购数量',
  eta_date: '预计交期',
  remark: '备注说明',
  updated_by: '最后修改人',
  updated_at: '最后更新时间',
}

function stableStringify(value: unknown): string {
  if (value === undefined) {
    return '__UNDEFINED__'
  }
  if (value === null || typeof value !== 'object') {
    return JSON.stringify(value)
  }
  if (Array.isArray(value)) {
    return `[${value.map((item) => stableStringify(item)).join(',')}]`
  }
  const entries = Object.entries(value as Record<string, unknown>).sort(([a], [b]) =>
    a.localeCompare(b),
  )
  return `{${entries.map(([k, v]) => `${JSON.stringify(k)}:${stableStringify(v)}`).join(',')}}`
}

export function computeConflictDiffFields(
  serverSnapshot: Record<string, unknown> | null,
  localDraft: Record<string, unknown> | null,
  fieldLabels?: Record<string, string>,
): ConflictDiffField[] {
  const serverObj = serverSnapshot ?? {}
  const localObj = localDraft ?? {}
  const keySet = new Set<string>([...Object.keys(serverObj), ...Object.keys(localObj)])

  const fields: ConflictDiffField[] = []
  for (const field of keySet) {
    if (field === 'version') {
      continue
    }
    const serverValue = field in serverObj ? serverObj[field] : undefined
    const localValue = field in localObj ? localObj[field] : undefined
    const changed = stableStringify(serverValue) !== stableStringify(localValue)
    const label = fieldLabels?.[field] ?? DEFAULT_FIELD_LABELS[field] ?? field
    fields.push({
      field,
      label,
      serverValue,
      localValue,
      changed,
    })
  }

  // Sort changed fields first so the user immediately sees conflicting edits
  return fields.sort((a, b) => {
    if (a.changed !== b.changed) {
      return a.changed ? -1 : 1
    }
    return a.field.localeCompare(b.field)
  })
}

export const useConflictStore = defineStore('conflict', () => {
  const visible = ref<boolean>(false)
  const submitting = ref<boolean>(false)
  const submitError = ref<string | null>(null)
  const entityLabel = ref<string>('业务单据')
  const expectedVersion = ref<number>(0)
  const newVersion = ref<number>(0)
  const serverSnapshot = ref<Record<string, unknown> | null>(null)
  const localDraft = ref<Record<string, unknown> | null>(null)
  const diffFields = ref<ConflictDiffField[]>([])
  const traceId = ref<string>('')
  const message = ref<string>('')
  const onRetryWithNewVersion = ref<RetryWithNewVersionHandler | undefined>(undefined)
  const onAdoptServer = ref<AdoptServerHandler | undefined>(undefined)

  const changedCount = computed<number>(
    () => diffFields.value.filter((item) => item.changed).length,
  )

  function openConflict(options: OpenConflictOptions): void {
    entityLabel.value = options.entityLabel || '业务单据'
    expectedVersion.value = options.expectedVersion
    newVersion.value = options.newVersion
    serverSnapshot.value = options.serverSnapshot ? { ...options.serverSnapshot } : null
    localDraft.value = options.localDraft ? { ...options.localDraft } : null
    diffFields.value = computeConflictDiffFields(
      serverSnapshot.value,
      localDraft.value,
      options.fieldLabels,
    )
    traceId.value = options.traceId ?? ''
    message.value = options.message ?? '数据已被同事更新，请核对最新服务端状态后决定是否继续提交'
    onRetryWithNewVersion.value = options.onRetryWithNewVersion
    onAdoptServer.value = options.onAdoptServer
    submitError.value = null
    submitting.value = false
    visible.value = true
  }

  async function retryWithNewVersion(): Promise<boolean> {
    if (!onRetryWithNewVersion.value) {
      closeConflict()
      return false
    }
    submitting.value = true
    submitError.value = null
    try {
      const mergedPayload: Record<string, unknown> = {
        ...(localDraft.value ?? {}),
        version: newVersion.value,
      }
      await onRetryWithNewVersion.value(newVersion.value, mergedPayload)
      closeConflict()
      return true
    } catch (err: unknown) {
      submitError.value = err instanceof Error ? err.message : '基于最新版本重新提交失败，请重试'
      return false
    } finally {
      submitting.value = false
    }
  }

  function adoptServerLatest(): void {
    const callback = onAdoptServer.value
    const snapshot = serverSnapshot.value ? { ...serverSnapshot.value } : null
    const latestVersion = newVersion.value
    closeConflict()
    callback?.(snapshot, latestVersion)
  }

  function closeConflict(): void {
    visible.value = false
    submitting.value = false
    submitError.value = null
  }

  function reset(): void {
    closeConflict()
    entityLabel.value = '业务单据'
    expectedVersion.value = 0
    newVersion.value = 0
    serverSnapshot.value = null
    localDraft.value = null
    diffFields.value = []
    traceId.value = ''
    message.value = ''
    onRetryWithNewVersion.value = undefined
    onAdoptServer.value = undefined
  }

  return {
    visible,
    submitting,
    submitError,
    entityLabel,
    expectedVersion,
    newVersion,
    serverSnapshot,
    localDraft,
    diffFields,
    traceId,
    message,
    onRetryWithNewVersion,
    onAdoptServer,
    changedCount,
    openConflict,
    retryWithNewVersion,
    adoptServerLatest,
    closeConflict,
    reset,
  }
})
