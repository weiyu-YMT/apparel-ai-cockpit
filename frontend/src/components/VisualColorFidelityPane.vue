<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import {
  Check,
  Close,
  Lock,
  Setting,
  Upload,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  archiveRawPhotoUpload,
  extractDeltaEExceededError,
  extractMissingRawVaultError,
  fetchRawPreviewBlobUrl,
  measureUploadWhiteBg,
  runVisualColorAudit,
  runWhiteBgPipeline,
  type CraftTag,
  type VisualColorAuditDecision,
  type VisualColorAuditResponse,
  type VisualPackageDetail,
  type WhiteBgPipelineResponse,
} from '@/api/visualPackages'
import ImageOverlayCompare from '@/components/ImageOverlayCompare.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'

const props = defineProps<{
  detail: VisualPackageDetail | null
}>()

const emit = defineEmits<{
  (e: 'updated', spuCode: string): void
}>()

const authStore = useAuthStore()
const canRunWhiteBg = computed<boolean>(() =>
  authStore.hasPerm(['visual:white_bg:run', 'visual:package:write']),
)
const canAuditColor = computed<boolean>(() => authStore.hasPerm('visual:white_bg:audit'))

const CRAFT_TAG_OPTIONS: { code: CraftTag; label: string }[] = [
  { code: 'REGULAR', label: '常规款 (80% AI 白底)' },
  { code: 'HOLLOW_LACE', label: '镂空蕾丝 (转人工精修)' },
  { code: 'SHEER', label: '透明薄纱 (转人工精修)' },
  { code: 'SEQUIN', label: '强反光珠片 (转人工精修)' },
  { code: 'FUR', label: '复杂毛领 (转人工精修)' },
]

// 实时响应状态（合并 detail 与最新接口返回值）
const lastPipelineResp = ref<WhiteBgPipelineResponse | null>(null)
const lastAuditResp = ref<VisualColorAuditResponse | null>(null)
const err42213 = ref<string>('')
const err42214 = ref<string>('')
const generalError = ref<string>('')
const actionSuccess = ref<string>('')

// 原图 WORM 上传与白底图流水线
const selectedRawFile = ref<File | null>(null)
const selectedWhiteBgFile = ref<File | null>(null)
const localRawBlobUrl = ref<string>('')
const remoteRawBlobUrl = ref<string>('')
const localWhiteBgBlobUrl = ref<string>('')
const archivingRaw = ref<boolean>(false)
const runningPipeline = ref<boolean>(false)
const selectedCraftTags = ref<CraftTag[]>(['REGULAR'])

// 光影基准参数配置表单 (SET_BENCHMARK)
const benchmarkOpen = ref<boolean>(false)
const savingBenchmark = ref<boolean>(false)
const benchmarkDirty = ref<boolean>(false)
const benchmarkForm = reactive({
  color_temp_k: 5500,
  exposure_ev: '0.00',
  color_family: '中性基础色',
  max_delta_e: '2.50',
  min_texture_ssim: '0.9800',
})

useUnsavedGuard({
  formKey: 'page008:lighting-benchmark',
  label: '光影与色差基准参数配置',
  isDirty: () => benchmarkOpen.value && benchmarkDirty.value,
  getDraftPayload: () => ({
    spu_code: props.detail?.spu_code ?? '',
    ...benchmarkForm,
  }),
})

// 审核意见与人工降级核对勾选
const auditing = ref<boolean>(false)
const auditComment = ref<string>('')
const manualChecklistChecked = ref<Record<number, boolean>>({})

function revokeBlob(url: string): void {
  if (url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url)
  }
}

onBeforeUnmount(() => {
  revokeBlob(localRawBlobUrl.value)
  revokeBlob(remoteRawBlobUrl.value)
  revokeBlob(localWhiteBgBlobUrl.value)
})

async function loadAuthenticatedRawPreview(spuCode: string): Promise<void> {
  if (import.meta.env.MODE === 'test' || !spuCode) {
    return
  }
  try {
    const blobUrl = await fetchRawPreviewBlobUrl(spuCode)
    revokeBlob(remoteRawBlobUrl.value)
    remoteRawBlobUrl.value = blobUrl ?? ''
  } catch {
    // 无可读预览时自动降级展示 WORM 元数据卡片
  }
}

function extractFirstUrlFromWhiteBg(obj: Record<string, unknown> | undefined): string {
  if (!obj) {
    return ''
  }
  const primary = obj.main ?? Object.values(obj)[0]
  if (typeof primary === 'string') {
    return primary
  }
  if (primary && typeof primary === 'object' && typeof (primary as { url?: unknown }).url === 'string') {
    return (primary as { url: string }).url
  }
  return ''
}

function syncFromDetail(d: VisualPackageDetail | null): void {
  if (!d) {
    return
  }
  const bm = d.lighting_benchmark_json || {}
  benchmarkForm.color_temp_k = Number(bm.color_temp_k ?? 5500) || 5500
  benchmarkForm.exposure_ev = String(bm.exposure_ev ?? '0.00')
  benchmarkForm.color_family = String(bm.color_family ?? '中性基础色')
  benchmarkForm.max_delta_e = String(d.max_delta_e ?? bm.max_delta_e ?? '2.50')
  benchmarkForm.min_texture_ssim = String(d.min_texture_ssim ?? bm.min_texture_ssim ?? '0.9800')
  benchmarkDirty.value = false
}

watch(
  () => props.detail?.package_id,
  () => {
    lastPipelineResp.value = null
    lastAuditResp.value = null
    err42213.value = ''
    err42214.value = ''
    generalError.value = ''
    actionSuccess.value = ''
    auditComment.value = ''
    manualChecklistChecked.value = {}
    syncFromDetail(props.detail)
  },
  { immediate: true },
)

watch(
  () => props.detail?.version,
  (newVer) => {
    if (typeof newVer !== 'number') {
      return
    }
    if (lastAuditResp.value && newVer > lastAuditResp.value.version) {
      lastAuditResp.value = null
    }
    if (lastPipelineResp.value && newVer > lastPipelineResp.value.version) {
      lastPipelineResp.value = null
    }
  },
)

watch(
  () => props.detail,
  (val) => {
    syncFromDetail(val)
  },
)

const currentVersion = computed<number>(
  () =>
    Math.max(
      props.detail?.version ?? 0,
      lastPipelineResp.value?.version ?? 0,
      lastAuditResp.value?.version ?? 0,
    ) || 1,
)

const activePipelineResp = computed<WhiteBgPipelineResponse | null>(() => {
  const resp = lastPipelineResp.value
  if (!resp) {
    return null
  }
  return resp.version >= currentVersion.value ? resp : null
})

const activeAuditResp = computed<VisualColorAuditResponse | null>(() => {
  const resp = lastAuditResp.value
  if (!resp) {
    return null
  }
  return resp.version >= currentVersion.value ? resp : null
})

const currentRawSha256 = computed<string | null>(
  () => activePipelineResp.value?.raw_sha256 ?? props.detail?.raw_sha256_hash ?? lastPipelineResp.value?.raw_sha256 ?? null,
)

const currentRawArchiveCnt = computed<number>(() => {
  if (activePipelineResp.value?.raw_archive_urls_json?.length) {
    return activePipelineResp.value.raw_archive_urls_json.length
  }
  if (props.detail?.raw_archive_urls_json?.length) {
    return props.detail.raw_archive_urls_json.length
  }
  if (lastPipelineResp.value?.raw_archive_urls_json?.length) {
    return lastPipelineResp.value.raw_archive_urls_json.length
  }
  return props.detail?.raw_archive_cnt ?? (currentRawSha256.value ? 1 : 0)
})

const currentRawVaultUrl = computed<string>(() => {
  if (activePipelineResp.value?.raw_vault_url) {
    return activePipelineResp.value.raw_vault_url
  }
  const list = props.detail?.raw_archive_urls_json
  if (Array.isArray(list) && list.length > 0) {
    const last = list[list.length - 1]
    if (last && typeof last.raw_vault_url === 'string') {
      return last.raw_vault_url
    }
    if (last && typeof last.url === 'string') {
      return last.url
    }
  }
  return lastPipelineResp.value?.raw_vault_url ?? ''
})

const rawDisplayUrl = computed<string>(() => {
  if (localRawBlobUrl.value) {
    return localRawBlobUrl.value
  }
  if (remoteRawBlobUrl.value) {
    return remoteRawBlobUrl.value
  }
  return currentRawVaultUrl.value
})

watch(
  [() => props.detail?.spu_code, currentRawSha256],
  ([spuCode, sha]) => {
    if (spuCode && sha && !localRawBlobUrl.value) {
      void loadAuthenticatedRawPreview(spuCode)
    } else if (!sha) {
      revokeBlob(remoteRawBlobUrl.value)
      remoteRawBlobUrl.value = ''
    }
  },
  { immediate: true },
)

const candidateDisplayUrl = computed<string>(() => {
  if (localWhiteBgBlobUrl.value) {
    return localWhiteBgBlobUrl.value
  }
  const fromPipeline = extractFirstUrlFromWhiteBg(activePipelineResp.value?.output_white_bg_urls)
  if (fromPipeline) {
    return fromPipeline
  }
  return extractFirstUrlFromWhiteBg(props.detail?.white_bg_urls_json)
})

const effectiveMaxDeltaE = computed<string>(
  () =>
    activeAuditResp.value?.max_delta_e ??
    props.detail?.max_delta_e ??
    benchmarkForm.max_delta_e ??
    '2.50',
)

const effectiveMinSsim = computed<string>(
  () =>
    activeAuditResp.value?.min_texture_ssim ??
    props.detail?.min_texture_ssim ??
    benchmarkForm.min_texture_ssim ??
    '0.9800',
)

const currentDeltaE = computed<string | null>(
  () =>
    activeAuditResp.value?.delta_e_measured ??
    activePipelineResp.value?.color_delta_e ??
    props.detail?.measured_delta_e ??
    null,
)

const currentSsim = computed<string | null>(
  () =>
    activeAuditResp.value?.texture_ssim_score ??
    activePipelineResp.value?.texture_ssim ??
    props.detail?.texture_ssim_score ??
    null,
)

const currentAuditStatus = computed<string>(
  () => activeAuditResp.value?.color_audit_status ?? props.detail?.color_audit_status ?? 'UNAUDITED',
)

const deltaEExceeded = computed<boolean>(() => {
  if (activeAuditResp.value && typeof activeAuditResp.value.delta_e_exceeded === 'boolean') {
    return activeAuditResp.value.delta_e_exceeded
  }
  if (currentDeltaE.value === null) {
    return false
  }
  return Number(currentDeltaE.value) > Number(effectiveMaxDeltaE.value)
})

const ssimBelowMin = computed<boolean>(() => {
  if (activeAuditResp.value && typeof activeAuditResp.value.ssim_below_min === 'boolean') {
    return activeAuditResp.value.ssim_below_min
  }
  if (currentSsim.value === null) {
    return false
  }
  return Number(currentSsim.value) < Number(effectiveMinSsim.value)
})

const isViolation = computed<boolean>(() => deltaEExceeded.value || ssimBelowMin.value)

const fastPassLocked = computed<boolean>(() => {
  if (!currentRawSha256.value) {
    return true
  }
  if (activeAuditResp.value?.fast_pass_locked) {
    return true
  }
  return isViolation.value
})

const isDegradedToManual = computed<boolean>(
  () =>
    Boolean(activeAuditResp.value?.degraded_to_manual) ||
    Boolean(activePipelineResp.value?.degraded_to_manual),
)

const manualChecklistItems = computed<string[]>(() => {
  const fromResp = activeAuditResp.value?.manual_checklist ?? []
  if (fromResp.length > 0) {
    return fromResp
  }
  if (isDegradedToManual.value) {
    return [
      '人工放大 200% 核对实拍原图与白底成品的主体色相与明暗一致性',
      '人工核对领口/袖口/面料织纹细节未被 AI 重绘涂抹',
      '确认纯白底边缘无灰边、无锯齿、无误抠漏抠',
    ]
  }
  return []
})

const activeChk032Ticket = computed<string | null>(() => activeAuditResp.value?.alert_ticket_no ?? null)

function clearBanners(): void {
  err42213.value = ''
  err42214.value = ''
  generalError.value = ''
  actionSuccess.value = ''
}

function handleRawFileChange(ev: Event): void {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  selectedRawFile.value = file
  revokeBlob(localRawBlobUrl.value)
  localRawBlobUrl.value =
    file && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
      ? URL.createObjectURL(file)
      : ''
}

function handleWhiteBgFileChange(ev: Event): void {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  selectedWhiteBgFile.value = file
  revokeBlob(localWhiteBgBlobUrl.value)
  localWhiteBgBlobUrl.value =
    file && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
      ? URL.createObjectURL(file)
      : ''
}

async function handleArchiveRawUpload(): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  if (!selectedRawFile.value) {
    generalError.value = '请先选择待归档的实拍原图文件 (JPG/PNG)'
    return
  }
  archivingRaw.value = true
  try {
    const res = await archiveRawPhotoUpload(
      props.detail.spu_code,
      selectedRawFile.value,
      currentVersion.value,
    )
    if (lastAuditResp.value && res.version > lastAuditResp.value.version) {
      lastAuditResp.value = null
    }
    lastPipelineResp.value = res
    actionSuccess.value = `实拍原图已只读写入 raw-vault (V${res.raw_version})，SHA-256 已锁定防篡改`
    ElMessage.success(actionSuccess.value)
    emit('updated', props.detail.spu_code)
  } catch (err: unknown) {
    const rawErr = extractMissingRawVaultError(err)
    if (rawErr) {
      err42213.value = rawErr
      return
    }
    generalError.value = err instanceof Error ? err.message : '实拍原图留档失败'
  } finally {
    archivingRaw.value = false
  }
}

async function handleRunWhiteBgPipeline(): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  runningPipeline.value = true
  const spuCode = props.detail.spu_code
  try {
    const res = await runWhiteBgPipeline(
      {
        action: 'RUN_WHITE_BG',
        spu_code: spuCode,
        craft_tags: selectedCraftTags.value.length > 0 ? selectedCraftTags.value : ['REGULAR'],
        version: currentVersion.value,
      },
      {
        onConflictResolved: (resolved) => {
          if (lastAuditResp.value && resolved.version > lastAuditResp.value.version) {
            lastAuditResp.value = null
          }
          lastPipelineResp.value = resolved
          emit('updated', spuCode)
        },
      },
    )
    if (lastAuditResp.value && res.version > lastAuditResp.value.version) {
      lastAuditResp.value = null
    }
    lastPipelineResp.value = res
    actionSuccess.value =
      res.route_mode === 'MANUAL_QUEUE'
        ? '检测到特殊工艺标签，已自动分流至人工设计师精修队列 (MANUAL_DESIGNER)'
        : 'AI 白底图流水线执行完成，已输出色差与纹理保真度初测值'
    ElMessage.success(actionSuccess.value)
    emit('updated', spuCode)
  } catch (err: unknown) {
    const rawErr = extractMissingRawVaultError(err)
    if (rawErr) {
      err42213.value = rawErr
      return
    }
    generalError.value = err instanceof Error ? err.message : '执行白底图流水线失败'
  } finally {
    runningPipeline.value = false
  }
}

async function handleSaveBenchmark(): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  const maxDe = Number(benchmarkForm.max_delta_e)
  if (!Number.isFinite(maxDe) || maxDe < 0.5 || maxDe > 6.0) {
    generalError.value = 'ΔE 阈值须在 0.50 ~ 6.00 之间'
    return
  }
  savingBenchmark.value = true
  const spuCode = props.detail.spu_code
  try {
    const res = await runVisualColorAudit(
      {
        mode: 'SET_BENCHMARK',
        package_id: props.detail.package_id,
        spu_code: spuCode,
        color_temp_k: benchmarkForm.color_temp_k,
        exposure_ev: benchmarkForm.exposure_ev,
        color_family: benchmarkForm.color_family.trim() || '中性基础色',
        max_delta_e: benchmarkForm.max_delta_e,
        min_texture_ssim: benchmarkForm.min_texture_ssim,
        version: currentVersion.value,
      },
      {
        onConflictResolved: (resolved) => {
          lastAuditResp.value = resolved
          benchmarkDirty.value = false
          emit('updated', spuCode)
        },
      },
    )
    lastAuditResp.value = res
    benchmarkDirty.value = false
    actionSuccess.value = `光影基准参数已保存（ΔE ≤ ${res.max_delta_e}，SSIM ≥ ${res.min_texture_ssim}）`
    ElMessage.success(actionSuccess.value)
    emit('updated', spuCode)
  } catch (err: unknown) {
    generalError.value = err instanceof Error ? err.message : '保存光影基准参数失败'
  } finally {
    savingBenchmark.value = false
  }
}

async function handleMeasureUploadWhiteBg(): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  if (!selectedWhiteBgFile.value) {
    generalError.value = '请先选择待测算的白底图候选成品文件'
    return
  }
  auditing.value = true
  const spuCode = props.detail.spu_code
  try {
    const res = await measureUploadWhiteBg(props.detail.package_id, {
      white_bg_file: selectedWhiteBgFile.value,
      raw_file: selectedRawFile.value,
      audit_decision: 'AUTO_EVALUATE',
      audit_comment: auditComment.value.trim(),
      version: currentVersion.value,
    })
    lastAuditResp.value = res
    if (res.degraded_to_manual) {
      ElMessage.warning('像素计算超时或降级，已切换至人工逐项核对清单')
    } else if (res.delta_e_exceeded || res.ssim_below_min) {
      ElMessage.error(
        `实测 ΔE2000=${res.delta_e_measured ?? '—'} / SSIM=${res.texture_ssim_score ?? '—'} 超出保真阈值，已锁定【通过放行】`,
      )
    } else {
      actionSuccess.value = `实测通过初检：ΔE2000=${res.delta_e_measured}，SSIM=${res.texture_ssim_score}`
      ElMessage.success(actionSuccess.value)
    }
    emit('updated', spuCode)
  } catch (err: unknown) {
    const rawErr = extractMissingRawVaultError(err)
    if (rawErr) {
      err42213.value = rawErr
      return
    }
    const deErr = extractDeltaEExceededError(err)
    if (deErr) {
      err42214.value = deErr
      return
    }
    generalError.value = err instanceof Error ? err.message : '上传测算白底图失败'
  } finally {
    auditing.value = false
  }
}

async function handleAuditDecision(decision: VisualColorAuditDecision): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  auditing.value = true
  const spuCode = props.detail.spu_code
  try {
    const res = await runVisualColorAudit(
      {
        mode: 'AUDIT_IMAGE',
        package_id: props.detail.package_id,
        spu_code: spuCode,
        measured_delta_e: currentDeltaE.value,
        texture_ssim_score: currentSsim.value,
        audit_decision: decision,
        audit_comment: auditComment.value.trim(),
        version: currentVersion.value,
      },
      {
        onConflictResolved: (resolved) => {
          lastAuditResp.value = resolved
          emit('updated', spuCode)
        },
      },
    )
    lastAuditResp.value = res
    if (decision === 'PASS') {
      actionSuccess.value = '白底图色差与纹理保真度审核通过 (APPROVED)'
      ElMessage.success(actionSuccess.value)
    } else if (decision === 'REJECT_RED_ALERT' || decision === 'FORCE_PASS_VIOLATION') {
      actionSuccess.value = res.alert_ticket_no
        ? `已驳回/记录违规并触发 CHK-032 红色预警直推总经理：${res.alert_ticket_no}`
        : '已驳回返修并标记色差/纹理红灯预警 (REJECTED_RED_ALERT)'
      ElMessage.warning(actionSuccess.value)
    } else {
      actionSuccess.value = `已完成像素色差与纹理保真量化评估（ΔE=${res.delta_e_measured ?? '—'}，SSIM=${res.texture_ssim_score ?? '—'}）`
    }
    emit('updated', spuCode)
  } catch (err: unknown) {
    const rawErr = extractMissingRawVaultError(err)
    if (rawErr) {
      err42213.value = rawErr
      return
    }
    const deErr = extractDeltaEExceededError(err)
    if (deErr) {
      err42214.value = deErr
      return
    }
    generalError.value = err instanceof Error ? err.message : '色差与纹理保真审核提交失败'
  } finally {
    auditing.value = false
  }
}

function auditStatusTagType(status: string): 'success' | 'danger' | 'info' {
  if (status === 'APPROVED') {
    return 'success'
  }
  if (status === 'REJECTED_RED_ALERT') {
    return 'danger'
  }
  return 'info'
}

defineExpose({
  benchmarkForm,
  auditComment,
  lastPipelineResp,
  lastAuditResp,
  selectedRawFile,
  selectedWhiteBgFile,
  handleArchiveRawUpload,
  handleRunWhiteBgPipeline,
  handleSaveBenchmark,
  handleMeasureUploadWhiteBg,
  handleAuditDecision,
})
</script>

<template>
  <section v-if="detail" class="fidelity-pane" data-testid="visual-color-fidelity-pane">
    <header class="pane-head">
      <div>
        <div class="pane-title-row">
          <h4>白底图只读原图保险库与 CIELAB ΔE2000 / SSIM 保真审核台</h4>
          <el-tag :type="auditStatusTagType(currentAuditStatus)" effect="dark" size="small">
            {{ currentAuditStatus }}
          </el-tag>
        </div>
        <p class="pane-sub">
          REQ-021 (raw-vault WORM 不可篡改) · REQ-023 (ΔE2000 ≤ {{ effectiveMaxDeltaE }} · SSIM ≥ {{ effectiveMinSsim }}) · CHK-032 红灯直推 GM
        </p>
      </div>
      <el-button
        v-perm="'visual:white_bg:audit'"
        size="small"
        plain
        :icon="Setting"
        data-testid="toggle-benchmark-btn"
        @click="benchmarkOpen = !benchmarkOpen"
      >
        光影基准参数
      </el-button>
    </header>

    <!-- 错误与状态反馈横幅 -->
    <div v-if="err42213" class="banner-danger" data-testid="visual-42213-banner">
      <strong>42213 实拍原图留档前置红线拦截：</strong>{{ err42213 }}
    </div>
    <div v-if="err42214" class="banner-danger" data-testid="visual-42214-banner">
      <strong>42214 色差/纹理超标禁止放行拦截：</strong>{{ err42214 }}
    </div>
    <el-alert v-if="generalError" :title="generalError" type="error" show-icon :closable="false" />
    <div v-if="actionSuccess" class="banner-success" data-testid="visual-fidelity-success">
      {{ actionSuccess }}
    </div>

    <!-- Step 1: 实拍原图 WORM 保险库 (API-018 ARCHIVE_RAW) -->
    <div class="sub-box" data-testid="raw-worm-archive-box">
      <div class="sub-box__head">
        <strong>① 实拍原图只读保险库 (raw-vault WORM)</strong>
        <el-tag
          v-if="currentRawSha256"
          type="success"
          effect="dark"
          size="small"
          data-testid="raw-sha256-badge"
        >
          <el-icon><Lock /></el-icon>
          WORM 已锁 V{{ currentRawArchiveCnt }} · SHA-256: {{ currentRawSha256.slice(0, 12) }}…
        </el-tag>
        <el-tag v-else type="danger" effect="dark" size="small" data-testid="raw-missing-badge">
          未归档实拍原图（禁止执行白底图与色差审核 · 42213）
        </el-tag>
      </div>

      <div v-if="currentRawVaultUrl" class="mono-line" data-testid="raw-vault-url-text">
        保险库位置：{{ currentRawVaultUrl }}
      </div>
      <div v-if="!currentRawSha256" class="banner-warn" data-testid="raw-prereq-warning">
        违反原 28 条红线前置：请先上传并归档不可篡改实拍原图至 <code>raw-vault</code>，归档成功后自动解锁白底图批处理与色差放行。
      </div>

      <div v-if="canRunWhiteBg" class="inline-controls">
        <input
          type="file"
          accept="image/*"
          class="file-input"
          data-testid="raw-file-upload-input"
          @change="handleRawFileChange"
        />
        <el-button
          type="primary"
          size="small"
          :icon="Upload"
          :loading="archivingRaw"
          data-testid="archive-raw-upload-btn"
          @click="handleArchiveRawUpload"
        >
          归档实拍原图 (WORM)
        </el-button>
      </div>

      <div v-if="canRunWhiteBg" class="inline-controls">
        <el-select
          v-model="selectedCraftTags"
          multiple
          collapse-tags
          size="small"
          placeholder="选择面料工艺标签"
          style="width: 240px"
          data-testid="craft-tags-select"
        >
          <el-option
            v-for="tag in CRAFT_TAG_OPTIONS"
            :key="tag.code"
            :label="tag.label"
            :value="tag.code"
          />
        </el-select>
        <el-button
          size="small"
          type="primary"
          plain
          :loading="runningPipeline"
          data-testid="run-white-bg-btn"
          @click="handleRunWhiteBgPipeline"
        >
          执行白底图分流流水线 (API-018)
        </el-button>
      </div>
    </div>

    <!-- 可选展开：光影与色差基准参数配置 (SET_BENCHMARK) -->
    <div v-if="benchmarkOpen" class="sub-box" data-testid="lighting-benchmark-panel">
      <div class="sub-box__head">
        <strong>光影与色差基准参数配置 (SET_BENCHMARK · 仅设计师/视觉主管)</strong>
      </div>
      <div class="benchmark-grid">
        <label class="mini-field">
          <span>标准色温 (K)</span>
          <el-input-number
            v-model="benchmarkForm.color_temp_k"
            size="small"
            :min="2700"
            :max="9000"
            :step="100"
            @change="benchmarkDirty = true"
          />
        </label>
        <label class="mini-field">
          <span>曝光补偿 (EV)</span>
          <el-input
            v-model="benchmarkForm.exposure_ev"
            size="small"
            @input="benchmarkDirty = true"
          />
        </label>
        <label class="mini-field">
          <span>色系分组</span>
          <el-input
            v-model="benchmarkForm.color_family"
            size="small"
            @input="benchmarkDirty = true"
          />
        </label>
        <label class="mini-field">
          <span>最大色差阈值 ΔE2000</span>
          <el-input
            v-model="benchmarkForm.max_delta_e"
            size="small"
            data-testid="benchmark-max-delta-e-input"
            @input="benchmarkDirty = true"
          />
        </label>
        <label class="mini-field">
          <span>最低纹理保真 SSIM</span>
          <el-input
            v-model="benchmarkForm.min_texture_ssim"
            size="small"
            @input="benchmarkDirty = true"
          />
        </label>
      </div>
      <div class="inline-controls">
        <el-button
          v-perm="'visual:white_bg:audit'"
          type="primary"
          size="small"
          :loading="savingBenchmark"
          data-testid="save-benchmark-btn"
          @click="handleSaveBenchmark"
        >
          保存光影基准参数
        </el-button>
      </div>
    </div>

    <!-- Step 2: 实拍原图 vs 白底候选成品 叠影 / 卷帘比对窗 -->
    <ImageOverlayCompare
      :raw-url="rawDisplayUrl"
      :candidate-url="candidateDisplayUrl"
      :raw-sha256="currentRawSha256"
    />

    <!-- Step 3: CIELAB ΔE2000 & Laplacian SSIM 量化指标卡与审核操作 -->
    <div class="metrics-grid">
      <div
        class="metric-card"
        :class="deltaEExceeded ? 'metric-card--danger' : currentDeltaE ? 'metric-card--ok' : ''"
        data-testid="metric-delta-e"
      >
        <span class="metric-label">CIELAB 主体色差 ΔE2000</span>
        <strong class="metric-val mono">{{ currentDeltaE ?? '待测算' }}</strong>
        <span class="metric-rule">
          {{ deltaEExceeded ? `超标！阈值 ≤ ${effectiveMaxDeltaE}` : `合格标准 ≤ ${effectiveMaxDeltaE}` }}
        </span>
      </div>

      <div
        class="metric-card"
        :class="ssimBelowMin ? 'metric-card--danger' : currentSsim ? 'metric-card--ok' : ''"
        data-testid="metric-texture-ssim"
      >
        <span class="metric-label">高频拉普拉斯纹理保真 SSIM</span>
        <strong class="metric-val mono">{{ currentSsim ?? '待测算' }}</strong>
        <span class="metric-rule">
          {{ ssimBelowMin ? `纹理失真/疑重绘！阈值 ≥ ${effectiveMinSsim}` : `合格标准 ≥ ${effectiveMinSsim}` }}
        </span>
      </div>
    </div>

    <!-- 超标强锁红灯提示 -->
    <div v-if="isViolation" class="banner-danger" data-testid="color-fidelity-violation-banner">
      <el-icon><WarningFilled /></el-icon>
      <div>
        <strong>色差或面料纹理超标，【通过放行】按钮已硬性锁定！</strong>
        <div>
          ΔE2000 > {{ effectiveMaxDeltaE }} 或 SSIM &lt; {{ effectiveMinSsim }} 禁止快速放行；请点击【驳回返修并触发 CHK-032 红灯】通知设计师重做并直报总经理。
        </div>
      </div>
    </div>

    <!-- CHK-032 红色预警工单号 -->
    <div v-if="activeChk032Ticket" class="ticket-row" data-testid="chk032-ticket-badge">
      <el-tag type="danger" effect="dark" size="small">
        CHK-032 高风险红灯工单（直推总经理）：{{ activeChk032Ticket }}
      </el-tag>
    </div>

    <!-- 10s 超时 / 图片不可读安全降级人工清单 -->
    <div v-if="isDegradedToManual" class="degraded-box" data-testid="color-degraded-manual-box">
      <strong>AI 像素测算超时安全降级：请完成以下人工保真核对清单（绝不默认绿灯放行）</strong>
      <div class="checklist-items">
        <label v-for="(item, idx) in manualChecklistItems" :key="idx" class="check-line">
          <input v-model="manualChecklistChecked[idx]" type="checkbox" />
          <span>{{ item }}</span>
        </label>
      </div>
    </div>

    <!-- 候选成品文件上传测算 + 终审决策操作区 -->
    <div v-if="canAuditColor" class="sub-box">
      <div class="inline-controls">
        <input
          type="file"
          accept="image/*"
          class="file-input"
          data-testid="white-bg-measure-file-input"
          @change="handleWhiteBgFileChange"
        />
        <el-button
          size="small"
          plain
          type="primary"
          :loading="auditing"
          data-testid="measure-upload-btn"
          @click="handleMeasureUploadWhiteBg"
        >
          上传候选白底图实时测算 ΔE / SSIM
        </el-button>
        <el-button
          size="small"
          plain
          :loading="auditing"
          data-testid="audit-evaluate-btn"
          @click="handleAuditDecision('AUTO_EVALUATE')"
        >
          触发保真量化复测
        </el-button>
      </div>

      <el-input
        v-model="auditComment"
        type="textarea"
        :rows="2"
        size="small"
        placeholder="填写色差与纹理保真审核说明（写入不可篡改审计日志）"
        data-testid="color-audit-comment-input"
      />

      <div class="audit-actions">
        <el-button
          v-perm="'visual:white_bg:audit'"
          type="success"
          size="small"
          :icon="Check"
          :disabled="fastPassLocked || auditing"
          :loading="auditing"
          data-testid="audit-pass-btn"
          @click="handleAuditDecision('PASS')"
        >
          通过放行 (APPROVED)
        </el-button>
        <el-button
          v-perm="'visual:white_bg:audit'"
          type="danger"
          size="small"
          :icon="Close"
          :loading="auditing"
          data-testid="audit-reject-red-btn"
          @click="handleAuditDecision('REJECT_RED_ALERT')"
        >
          驳回返修并触发 CHK-032 红灯
        </el-button>
        <el-button
          v-if="isViolation"
          v-perm="'visual:white_bg:audit'"
          type="warning"
          plain
          size="small"
          :loading="auditing"
          data-testid="audit-force-violation-btn"
          @click="handleAuditDecision('FORCE_PASS_VIOLATION')"
        >
          记录违规流转直报 GM (CHK-032)
        </el-button>
      </div>
    </div>
    <el-tag v-else type="info" effect="plain" size="small" data-testid="audit-role-readonly-hint">
      仅资深设计师 / 视觉主管 (visual:white_bg:audit) 有权配置光影基准与执行色差终审
    </el-tag>
  </section>
</template>

<style scoped>
.fidelity-pane {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
}

.pane-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.pane-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.pane-title-row h4 {
  margin: 0;
  font-size: 15px;
  color: #0f172a;
}

.pane-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.sub-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
}

.sub-box__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.mono-line {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: #334155;
  word-break: break-all;
}

.inline-controls,
.audit-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.file-input {
  font-size: 12px;
  max-width: 240px;
}

.benchmark-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.mini-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #475569;
}

.metrics-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.metric-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.metric-card--ok {
  border-color: #4ade80;
  background: #f0fdf4;
}

.metric-card--danger {
  border-color: #f87171;
  background: #fef2f2;
}

.metric-label {
  font-size: 12px;
  color: #475569;
}

.metric-val {
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.metric-card--danger .metric-val,
.metric-card--danger .metric-rule {
  color: #b91c1c;
}

.metric-card--ok .metric-val,
.metric-card--ok .metric-rule {
  color: #15803d;
}

.metric-rule {
  font-size: 11px;
  color: #64748b;
}

.banner-danger {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 9px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #f87171;
  color: #991b1b;
  font-size: 12px;
}

.banner-warn {
  padding: 8px 10px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.banner-success {
  padding: 8px 10px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #4ade80;
  color: #166534;
  font-size: 12px;
}

.degraded-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.checklist-items {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.check-line {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.ticket-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
