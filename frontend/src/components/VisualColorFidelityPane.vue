<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { Check, Close, Lock, Setting, Upload, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  archiveRawPhotoUpload,
  extractDeltaEExceededError,
  extractMissingRawVaultError,
  fetchRawPreviewBlobUrl,
  fetchWhiteBgPreviewBlobUrl,
  formatCraftTagLabel,
  isNonRegularCraftTag,
  measureUploadWhiteBg,
  runVisualColorAudit,
  runWhiteBgPipeline,
  type CraftTag,
  type VisualColorAuditDecision,
  type VisualColorAuditResponse,
  type VisualPackageDetail,
  type WhiteBgGeneratedCrop,
  type WhiteBgPipelineResponse,
} from '@/api/visualPackages'
import AjChannelChip from '@/components/AjChannelChip.vue'
import ImageOverlayCompare from '@/components/ImageOverlayCompare.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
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
  { code: 'REGULAR', label: '常规款 (80% AI 锁纹理白底)' },
  { code: 'HOLLOW_LACE', label: '镂空蕾丝 (转人工精修)' },
  { code: 'SHEER_MESH', label: '透明薄纱/网纱 (转人工精修)' },
  { code: 'SEQUIN_REFLECT', label: '强反光珠片/亮片 (转人工精修)' },
  { code: 'FUR_COMPLEX', label: '复杂毛领/皮草 (转人工精修)' },
]

const STANDARD_CROP_LABELS: Record<
  string,
  { label: string; platform_hint: string; channel?: string }
> = {
  tmall_white_bg_800: { label: '天猫白底主图', platform_hint: '天猫 / 800×800', channel: 'TMALL' },
  square_1_1_800: { label: '通用 1:1 主图', platform_hint: '全渠道 / 800×800' },
  portrait_3_4_900x1200: {
    label: '竖版 3:4 竖图',
    platform_hint: '小红书·抖音 / 900×1200',
    channel: 'XIAOHONGSHU',
  },
  douyin_card_800: {
    label: '抖音商品卡白底',
    platform_hint: '抖音商城 / 800×800',
    channel: 'DOUYIN',
  },
}

function normalizeCraftTagForSelect(rawTag?: string | null): CraftTag {
  const upper = (rawTag || 'REGULAR').trim().toUpperCase()
  if (upper === 'SHEER' || upper === 'SHEER_MESH') {
    return 'SHEER_MESH'
  }
  if (upper === 'SEQUIN' || upper === 'SEQUIN_REFLECT') {
    return 'SEQUIN_REFLECT'
  }
  if (upper === 'FUR' || upper === 'FUR_COMPLEX') {
    return 'FUR_COMPLEX'
  }
  if (upper === 'HOLLOW_LACE') {
    return 'HOLLOW_LACE'
  }
  return 'REGULAR'
}

function isInternalStorageUrl(url?: string | null): boolean {
  const trimmed = (url || '').trim().toLowerCase()
  return (
    trimmed.startsWith('s3://') ||
    trimmed.startsWith('minio://') ||
    trimmed.startsWith('/api/v1/visual/') ||
    trimmed.startsWith('/v1/visual/')
  )
}

function isDirectRenderableExternalUrl(url?: string | null): boolean {
  const trimmed = (url || '').trim().toLowerCase()
  return (
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://') ||
    trimmed.startsWith('data:image/') ||
    trimmed.startsWith('blob:')
  )
}

/**
 * P2-06 防 404 守卫：仅当存在真实内部 S3 对象或后端 preview_path 时才调用
 * fetchWhiteBgPreviewBlobUrl，外部纯 URL 资产包绝不发起无意义的 404 预览请求。
 */
function hasInternalWhiteBgPreview(crop: WhiteBgGeneratedCrop): boolean {
  if (crop.preview_path && crop.preview_path.trim().length > 0) {
    return true
  }
  return isInternalStorageUrl(crop.url)
}

function cropChannelCode(cropKey: string): string | null {
  return STANDARD_CROP_LABELS[cropKey]?.channel ?? null
}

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
const cropBlobUrls = ref<Record<string, string>>({})
const selectedCompareBlobUrl = ref<string>('')
const selectedCompareExternalUrl = ref<string>('')
const selectedCompareLabel = ref<string>('')
const loadingCompareCropKey = ref<string>('')
const archivingRaw = ref<boolean>(false)
const runningPipeline = ref<boolean>(false)
const selectedCraftTags = ref<CraftTag[]>(['REGULAR'])
const whiteBgAsyncMode = ref<boolean>(false)
const whiteBgExposureEv = ref<string>('')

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

const isUnmounted = ref<boolean>(false)

function revokeAllCropBlobs(): void {
  for (const url of Object.values(cropBlobUrls.value)) {
    revokeBlob(url)
  }
  cropBlobUrls.value = {}
  revokeBlob(selectedCompareBlobUrl.value)
  selectedCompareBlobUrl.value = ''
  selectedCompareExternalUrl.value = ''
  selectedCompareLabel.value = ''
}

onBeforeUnmount(() => {
  isUnmounted.value = true
  revokeBlob(localRawBlobUrl.value)
  revokeBlob(remoteRawBlobUrl.value)
  revokeBlob(localWhiteBgBlobUrl.value)
  revokeAllCropBlobs()
})

async function loadAuthenticatedRawPreview(spuCode: string): Promise<void> {
  if (import.meta.env.MODE === 'test' || !spuCode) {
    return
  }
  const vaultUrl = currentRawVaultUrl.value
  if (vaultUrl && !isInternalStorageUrl(vaultUrl)) {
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
  if (
    primary &&
    typeof primary === 'object' &&
    typeof (primary as { url?: unknown }).url === 'string'
  ) {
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
    whiteBgAsyncMode.value = false
    whiteBgExposureEv.value = ''
    selectedCraftTags.value = [normalizeCraftTagForSelect(props.detail?.craft_complexity_tag)]
    revokeAllCropBlobs()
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
  () =>
    activePipelineResp.value?.raw_sha256 ??
    props.detail?.raw_sha256_hash ??
    lastPipelineResp.value?.raw_sha256 ??
    null,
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
  if (selectedCompareBlobUrl.value) {
    return selectedCompareBlobUrl.value
  }
  if (selectedCompareExternalUrl.value) {
    return selectedCompareExternalUrl.value
  }
  const fromPipeline = extractFirstUrlFromWhiteBg(activePipelineResp.value?.output_white_bg_urls)
  if (fromPipeline) {
    return fromPipeline
  }
  return extractFirstUrlFromWhiteBg(props.detail?.white_bg_urls_json)
})

const candidateDisplayLabel = computed<string>(
  () => selectedCompareLabel.value || '锁纹理白底图',
)

const currentCraftTag = computed<string>(
  () =>
    activePipelineResp.value?.craft_complexity_tag ??
    props.detail?.craft_complexity_tag ??
    selectedCraftTags.value[0] ??
    'REGULAR',
)

const isCurrentCraftNonRegular = computed<boolean>(() =>
  isNonRegularCraftTag(currentCraftTag.value),
)

const currentRouteMode = computed<string>(
  () =>
    activePipelineResp.value?.white_bg_route_mode ??
    props.detail?.white_bg_route_mode ??
    'PENDING',
)

const currentRoutingReason = computed<string>(
  () => activePipelineResp.value?.routing_reason ?? props.detail?.routing_reason ?? '',
)

const isSsimCircuitBroken = computed<boolean>(() =>
  activePipelineResp.value
    ? Boolean(activePipelineResp.value.ssim_circuit_broken)
    : Boolean(props.detail?.ssim_circuit_broken),
)

const currentBgCornerRgb = computed<number[] | null>(
  () => activePipelineResp.value?.bg_corner_rgb ?? props.detail?.bg_corner_rgb ?? null,
)

const currentBgPureWhiteOk = computed<boolean | null>(() => {
  const resp = activePipelineResp.value
  if (resp) {
    const measured =
      resp.pipeline_status === 'COMPLETED' ||
      resp.bg_corner_rgb != null ||
      resp.bg_pure_white_ok === true
    return measured ? Boolean(resp.bg_pure_white_ok) : null
  }
  const d = props.detail
  if (!d) {
    return null
  }
  const detailMeasured = d.bg_pure_white_ok === true || d.bg_corner_rgb != null
  return detailMeasured ? Boolean(d.bg_pure_white_ok) : null
})

const formattedBgCornerRgb = computed<string>(() => {
  const rgb = currentBgCornerRgb.value
  if (Array.isArray(rgb) && rgb.length >= 3) {
    return `RGB(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`
  }
  return currentBgPureWhiteOk.value === true ? 'RGB(255, 255, 255)' : '底色未测算'
})

const currentAsyncTaskId = computed<string | null>(() =>
  activePipelineResp.value?.pipeline_status === 'QUEUED_ASYNC'
    ? (activePipelineResp.value.async_task_id ?? null)
    : null,
)

const generatedCrops = computed<WhiteBgGeneratedCrop[]>(() => {
  if (activePipelineResp.value?.generated_crops?.length) {
    return activePipelineResp.value.generated_crops
  }
  if (
    lastPipelineResp.value &&
    lastPipelineResp.value.spu_code === props.detail?.spu_code &&
    lastPipelineResp.value.generated_crops?.length
  ) {
    return lastPipelineResp.value.generated_crops
  }
  const map = props.detail?.white_bg_urls_json
  if (!map || typeof map !== 'object') {
    return []
  }
  const crops: WhiteBgGeneratedCrop[] = []
  for (const [key, val] of Object.entries(map)) {
    if (key === 'aligned_master') {
      continue
    }
    const stdMeta = STANDARD_CROP_LABELS[key]
    if (val && typeof val === 'object') {
      const obj = val as Record<string, unknown>
      const cropKey = typeof obj.crop_key === 'string' ? obj.crop_key : key
      if (!stdMeta && typeof obj.crop_key !== 'string' && typeof obj.preview_path !== 'string') {
        continue
      }
      const url = typeof obj.url === 'string' ? obj.url : ''
      crops.push({
        crop_key: cropKey,
        label: typeof obj.label === 'string' ? obj.label : (stdMeta?.label ?? cropKey),
        platform_hint:
          typeof obj.platform_hint === 'string'
            ? obj.platform_hint
            : (stdMeta?.platform_hint ?? '多平台白底图'),
        width: typeof obj.width === 'number' ? obj.width : 800,
        height: typeof obj.height === 'number' ? obj.height : 800,
        url,
        preview_path: typeof obj.preview_path === 'string' ? obj.preview_path : '',
        bg_corner_rgb: Array.isArray(obj.bg_corner_rgb) ? (obj.bg_corner_rgb as number[]) : null,
        bg_pure_white_ok:
          typeof obj.bg_pure_white_ok === 'boolean'
            ? obj.bg_pure_white_ok
            : typeof obj.bg_white_ok === 'boolean'
              ? obj.bg_white_ok
              : true,
        size_bytes: typeof obj.size_bytes === 'number' ? obj.size_bytes : 0,
      })
    } else if (stdMeta && typeof val === 'string' && val.trim()) {
      crops.push({
        crop_key: key,
        label: stdMeta.label,
        platform_hint: stdMeta.platform_hint,
        width: key.includes('900x1200') ? 900 : 800,
        height: key.includes('900x1200') ? 1200 : 800,
        url: val.trim(),
        preview_path: '',
        bg_corner_rgb: [255, 255, 255],
        bg_pure_white_ok: true,
        size_bytes: 0,
      })
    }
  }
  return crops
})

const alignedMasterPreviewPath = computed<string | null>(
  () =>
    activePipelineResp.value?.aligned_master_preview_path ??
    props.detail?.aligned_master_preview_path ??
    null,
)

const preferredOverlayCropKey = computed<string>(() => {
  const previewPath = alignedMasterPreviewPath.value?.trim()
  if (previewPath) {
    const marker = '/white-bg-preview/'
    const idx = previewPath.lastIndexOf(marker)
    if (idx >= 0) {
      const derived = decodeURIComponent(
        (previewPath.slice(idx + marker.length).split('?')[0] || '').trim(),
      )
      if (derived) {
        return derived
      }
    }
  }
  const firstInternal = generatedCrops.value.find((c) => hasInternalWhiteBgPreview(c))
  return firstInternal?.crop_key || generatedCrops.value[0]?.crop_key || 'aligned_master'
})

const canLoadAlignedOverlay = computed<boolean>(
  () =>
    Boolean(alignedMasterPreviewPath.value) ||
    generatedCrops.value.some(
      (c) => hasInternalWhiteBgPreview(c) || isDirectRenderableExternalUrl(c.url),
    ),
)

function resolveCropThumbSrc(crop: WhiteBgGeneratedCrop): string {
  if (cropBlobUrls.value[crop.crop_key]) {
    return cropBlobUrls.value[crop.crop_key] ?? ''
  }
  if (!hasInternalWhiteBgPreview(crop) && isDirectRenderableExternalUrl(crop.url)) {
    return crop.url
  }
  return ''
}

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

const isViolation = computed<boolean>(
  () => deltaEExceeded.value || ssimBelowMin.value || isSsimCircuitBroken.value,
)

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
  const fromAudit = activeAuditResp.value?.manual_checklist ?? []
  if (fromAudit.length > 0) {
    return fromAudit
  }
  const fromPipeline = activePipelineResp.value?.manual_checklist ?? []
  if (fromPipeline.length > 0) {
    return fromPipeline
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
  if (file) {
    selectedCompareLabel.value = `本地待测白底图 (${file.name})`
  }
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

const cropHydrationToken = ref<number>(0)

async function loadCropGalleryBlobs(spuCode: string, crops: WhiteBgGeneratedCrop[]): Promise<void> {
  if (!spuCode || crops.length === 0) {
    return
  }
  const runToken = ++cropHydrationToken.value
  const validKeys = new Set(crops.map((c) => c.crop_key))
  const nextUrls: Record<string, string> = {}
  for (const [k, url] of Object.entries(cropBlobUrls.value)) {
    if (validKeys.has(k)) {
      nextUrls[k] = url
    } else {
      revokeBlob(url)
    }
  }
  cropBlobUrls.value = nextUrls

  for (const crop of crops) {
    // P2-06: 外部 URL 资产包（无 preview_path 且非 s3:// / minio:// 内部路径）跳过预览接口，避免 404
    if (!hasInternalWhiteBgPreview(crop)) {
      continue
    }
    if (cropBlobUrls.value[crop.crop_key]) {
      continue
    }
    try {
      const blobUrl = await fetchWhiteBgPreviewBlobUrl(spuCode, crop.crop_key)
      if (!blobUrl) {
        continue
      }
      if (
        isUnmounted.value ||
        props.detail?.spu_code !== spuCode ||
        cropHydrationToken.value !== runToken
      ) {
        revokeBlob(blobUrl)
        return
      }
      const old = cropBlobUrls.value[crop.crop_key]
      if (old) {
        revokeBlob(old)
      }
      cropBlobUrls.value = {
        ...cropBlobUrls.value,
        [crop.crop_key]: blobUrl,
      }
    } catch {
      // 忽略单张缩略图预览拉取失败，仍展示元信息卡片
    }
  }
}

watch(
  [() => props.detail?.spu_code, generatedCrops],
  ([spuCode, crops], [prevSpu]) => {
    if (prevSpu && prevSpu !== spuCode) {
      cropHydrationToken.value += 1
      revokeAllCropBlobs()
    }
    if (spuCode && crops.length > 0) {
      void loadCropGalleryBlobs(spuCode, crops)
    }
  },
  { immediate: true },
)

async function loadCropIntoOverlayCompare(cropKey?: string, label?: string): Promise<void> {
  if (!props.detail) {
    return
  }
  const spuCode = props.detail.spu_code
  const targetKey = cropKey || preferredOverlayCropKey.value
  const matchedCrop = generatedCrops.value.find((c) => c.crop_key === targetKey)
  const targetLabel =
    label ||
    (targetKey === 'aligned_master'
      ? '锁纹理白底成品 (aligned_master 像素对齐)'
      : matchedCrop
        ? `${matchedCrop.label} (${matchedCrop.width}×${matchedCrop.height})`
        : `白底图成品 (${targetKey})`)

  const canFetchInternal =
    Boolean(alignedMasterPreviewPath.value && (!cropKey || cropKey === preferredOverlayCropKey.value)) ||
    Boolean(matchedCrop && hasInternalWhiteBgPreview(matchedCrop))

  // P2-06: 外部 URL 资产包不请求 /white-bg-preview/{crop_key}，直接载入外链地址比对
  if (!canFetchInternal) {
    revokeBlob(localWhiteBgBlobUrl.value)
    localWhiteBgBlobUrl.value = ''
    revokeBlob(selectedCompareBlobUrl.value)
    selectedCompareBlobUrl.value = ''
    selectedCompareExternalUrl.value = matchedCrop?.url ?? ''
    selectedCompareLabel.value = targetLabel
    actionSuccess.value = `已将 ${targetLabel} 载入右侧叠影/滑动比对审核窗`
    ElMessage.success(actionSuccess.value)
    return
  }

  loadingCompareCropKey.value = targetKey
  try {
    const blobUrl = await fetchWhiteBgPreviewBlobUrl(spuCode, targetKey)
    if (isUnmounted.value || props.detail?.spu_code !== spuCode) {
      if (blobUrl) {
        revokeBlob(blobUrl)
      }
      return
    }
    if (blobUrl) {
      revokeBlob(localWhiteBgBlobUrl.value)
      localWhiteBgBlobUrl.value = ''
      revokeBlob(selectedCompareBlobUrl.value)
      selectedCompareBlobUrl.value = blobUrl
      selectedCompareExternalUrl.value = ''
      selectedCompareLabel.value = targetLabel
      actionSuccess.value = `已将 ${targetLabel} 载入右侧叠影/卷帘色差审核窗 (API-019)`
      ElMessage.success(actionSuccess.value)
    } else if (matchedCrop?.url) {
      selectedCompareExternalUrl.value = matchedCrop.url
      selectedCompareLabel.value = targetLabel
    }
  } catch (err: unknown) {
    generalError.value = err instanceof Error ? err.message : '拉取白底图预览失败'
  } finally {
    loadingCompareCropKey.value = ''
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
    const payload: Parameters<typeof runWhiteBgPipeline>[0] = {
      action: 'RUN_WHITE_BG',
      spu_code: spuCode,
      craft_tags: selectedCraftTags.value.length > 0 ? selectedCraftTags.value : ['REGULAR'],
      async_mode: whiteBgAsyncMode.value,
      version: currentVersion.value,
    }
    if (whiteBgExposureEv.value.trim()) {
      payload.exposure_ev = whiteBgExposureEv.value.trim()
    }
    const res = await runWhiteBgPipeline(payload, {
      onConflictResolved: (resolved) => {
        if (lastAuditResp.value && resolved.version > lastAuditResp.value.version) {
          lastAuditResp.value = null
        }
        lastPipelineResp.value = resolved
        emit('updated', spuCode)
      },
      onConflictAdopted: () => {
        lastPipelineResp.value = null
        lastAuditResp.value = null
        emit('updated', spuCode)
      },
    })
    if (lastAuditResp.value && res.version > lastAuditResp.value.version) {
      lastAuditResp.value = null
    }
    if (res.generated_crops && res.generated_crops.length > 0) {
      for (const url of Object.values(cropBlobUrls.value)) {
        revokeBlob(url)
      }
      cropBlobUrls.value = {}
    }
    lastPipelineResp.value = res
    if (res.pipeline_status === 'QUEUED_ASYNC') {
      actionSuccess.value = `已提交 Celery 异步白底图流水线队列 (Task ID: ${res.async_task_id ?? '已入队'})`
      ElMessage.success(actionSuccess.value)
    } else if (res.ssim_circuit_broken) {
      ElMessage.warning(
        `SSIM (${res.texture_ssim ?? '—'}) 低于保真阈值，已自动熔断并转入设计师人工精修队列 (MANUAL_DESIGNER)`,
      )
    } else if (res.degraded_to_manual) {
      ElMessage.warning('白底图 AI 处理触发 10s 超时保护，已安全降级转人工精修队列并展开核对清单')
    } else if (res.route_mode === 'MANUAL_QUEUE') {
      actionSuccess.value =
        res.routing_reason ||
        '检测到非常规工艺标签，已自动分流至设计师人工精修队列 (MANUAL_DESIGNER)'
      ElMessage.warning(actionSuccess.value)
    } else {
      const cropCount = res.generated_crops?.length ?? 0
      actionSuccess.value = `锁纹理零重绘白底图流水线完成：已生成 ${cropCount || 4} 组四平台纯白底裁切，ΔE2000=${res.color_delta_e ?? '—'} · SSIM=${res.texture_ssim ?? '—'}`
      ElMessage.success(actionSuccess.value)
    }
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
        onConflictAdopted: () => {
          lastPipelineResp.value = null
          lastAuditResp.value = null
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

function auditBadgeStatus(status: string): BadgeStatus {
  if (status === 'APPROVED') {
    return 'success'
  }
  if (status === 'REJECTED_RED_ALERT') {
    return 'danger'
  }
  return 'muted'
}

defineExpose({
  benchmarkForm,
  auditComment,
  lastPipelineResp,
  lastAuditResp,
  selectedRawFile,
  selectedWhiteBgFile,
  selectedCraftTags,
  whiteBgAsyncMode,
  whiteBgExposureEv,
  handleArchiveRawUpload,
  handleRunWhiteBgPipeline,
  handleSaveBenchmark,
  handleMeasureUploadWhiteBg,
  handleAuditDecision,
  loadCropIntoOverlayCompare,
})
</script>

<template>
  <section v-if="detail" class="fidelity-pane" data-testid="visual-color-fidelity-pane">
    <!-- 顶部只读 raw-vault 锁条 + 宝石色量化遥测胶囊 -->
    <header class="vault-topbar" data-testid="raw-worm-archive-box">
      <div class="vault-topbar__left">
        <span class="vault-lock-chip">
          <el-icon><Lock /></el-icon>
          <strong v-if="currentRawSha256">实拍原图已归档只读保险库</strong>
          <strong v-else>实拍原图未归档 (raw-vault)</strong>
        </span>

        <span
          v-if="currentRawSha256"
          class="aj-pill aj-pill--success aj-mono"
          data-testid="raw-sha256-badge"
        >
          <span class="aj-pill__dot" aria-hidden="true" />
          raw-vault V{{ currentRawArchiveCnt }} · SHA-256: {{ currentRawSha256.slice(0, 12) }}…
        </span>
        <StatusBadge
          v-else
          status="danger"
          pulse
          label="未归档实拍原图（禁止执行白底图与色差审核 · 42213）"
          data-testid="raw-missing-badge"
        />
      </div>

      <div class="vault-topbar__right">
        <div
          v-if="currentBgPureWhiteOk !== null || currentSsim !== null || currentDeltaE !== null"
          class="telemetry-bar"
          data-testid="white-bg-telemetry-bar"
        >
          <StatusBadge
            v-if="currentDeltaE !== null"
            :status="deltaEExceeded ? 'danger' : 'success'"
            :pulse="deltaEExceeded"
            :label="`CIELAB ΔE2000: ${currentDeltaE} (≤ ${effectiveMaxDeltaE})`"
            data-testid="pipeline-delta-e-badge"
          />
          <StatusBadge
            v-if="currentSsim !== null && !isSsimCircuitBroken && !ssimBelowMin"
            status="success"
            :label="`高频纹理 SSIM: ${currentSsim} (≥ ${effectiveMinSsim} 零重绘)`"
            data-testid="texture-lock-badge"
          />
          <StatusBadge
            v-if="currentBgPureWhiteOk !== null"
            :status="currentBgPureWhiteOk ? 'success' : 'danger'"
            :label="
              currentBgPureWhiteOk
                ? `背景四角 ${formattedBgCornerRgb}`
                : `纯白底未达标 · ${formattedBgCornerRgb}`
            "
            data-testid="bg-pure-white-badge"
          />
        </div>

        <StatusBadge :status="auditBadgeStatus(currentAuditStatus)" :label="currentAuditStatus" />

        <el-button
          v-perm="'visual:white_bg:audit'"
          size="small"
          plain
          :icon="Setting"
          data-testid="toggle-benchmark-btn"
          @click="benchmarkOpen = !benchmarkOpen"
        >
          光影基准
        </el-button>
      </div>
    </header>

    <div v-if="currentRawVaultUrl" class="vault-url-line aj-mono" data-testid="raw-vault-url-text">
      保险库位置：{{ currentRawVaultUrl }}
    </div>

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

    <div v-if="!currentRawSha256" class="banner-warn" data-testid="raw-prereq-warning">
      违反原 28 条红线前置：请先上传并归档不可篡改实拍原图至
      <code class="aj-mono">raw-vault</code>，归档成功后自动解锁白底图批处理与色差放行。
    </div>

    <!-- 主视觉画布：实拍原图 vs 锁纹理白底图 CompareSlider -->
    <ImageOverlayCompare
      :raw-url="rawDisplayUrl"
      :candidate-url="candidateDisplayUrl"
      :candidate-label="candidateDisplayLabel"
      :raw-sha256="currentRawSha256"
    />

    <!-- 工艺路由与遥测摘要 + 4 平台纯白底裁切画廊 -->
    <div class="craft-route-row" data-testid="craft-route-banner">
      <StatusBadge
        :status="isCurrentCraftNonRegular ? 'violet' : 'success'"
        :label="formatCraftTagLabel(currentCraftTag)"
        data-testid="craft-complexity-badge"
      />
      <StatusBadge
        :status="
          currentRouteMode === 'AI_BATCH'
            ? 'success'
            : currentRouteMode === 'MANUAL_DESIGNER'
              ? 'violet'
              : 'muted'
        "
        :label="
          currentRouteMode === 'AI_BATCH'
            ? '当前分流：AI 锁纹理批处理 (AI_BATCH)'
            : currentRouteMode === 'MANUAL_DESIGNER'
              ? '当前分流：设计师人工精修队列 (MANUAL_DESIGNER)'
              : '当前分流：待触发 (PENDING)'
        "
        data-testid="white-bg-route-mode-badge"
      />
      <span
        v-if="currentRoutingReason"
        class="routing-reason-text"
        data-testid="routing-reason-text"
      >
        分流依据：{{ currentRoutingReason }}
      </span>
    </div>

    <!-- SSIM < 0.9800 纹理保真熔断转人工红框 -->
    <div
      v-if="isSsimCircuitBroken"
      class="banner-danger"
      data-testid="ssim-circuit-broken-banner"
    >
      <el-icon><WarningFilled /></el-icon>
      <div>
        <strong>SSIM 纹理保真熔断转人工 (MANUAL_DESIGNER)</strong>
        <div>
          核心面料高频纹理 SSIM={{ currentSsim ?? '—' }} 低于保真门限
          {{ effectiveMinSsim }}，系统已自动阻断 AI 输出并分流至设计师人工精修队列！
        </div>
      </div>
    </div>

    <!-- 异步 Celery 任务入队提示 -->
    <div
      v-if="currentAsyncTaskId"
      class="banner-info"
      data-testid="white-bg-async-queued-banner"
    >
      异步白底图流水线已提交至 Celery 队列（<code class="aj-mono">queue_ai_patrol</code>），Task ID：
      <code class="aj-mono">{{ currentAsyncTaskId }}</code>
    </div>

    <!-- 四平台多尺寸锁纹理白底成品画廊 -->
    <div
      v-if="generatedCrops.length > 0"
      class="crop-gallery-box"
      data-testid="white-bg-crop-gallery"
    >
      <div class="crop-gallery-head">
        <strong>四平台纯白底成品裁切（严禁修改 raw-vault · 存入 biz-assets/white-bg/）</strong>
        <el-button
          v-if="canLoadAlignedOverlay"
          size="small"
          plain
          :loading="loadingCompareCropKey === preferredOverlayCropKey"
          data-testid="load-aligned-overlay-btn"
          @click="loadCropIntoOverlayCompare()"
        >
          载入画布叠影审核 (API-019)
        </el-button>
      </div>
      <div class="crop-grid">
        <article
          v-for="crop in generatedCrops"
          :key="crop.crop_key"
          class="crop-card"
          :data-testid="`white-bg-crop-card-${crop.crop_key}`"
        >
          <div class="crop-thumb">
            <img
              v-if="resolveCropThumbSrc(crop)"
              :src="resolveCropThumbSrc(crop)"
              :alt="crop.label"
              class="crop-thumb-img"
            />
            <div v-else class="crop-thumb-placeholder aj-num">
              <span>{{ crop.width }}×{{ crop.height }}</span>
              <small>{{ crop.platform_hint }}</small>
            </div>
          </div>
          <div class="crop-meta">
            <div class="crop-title-row">
              <AjChannelChip
                v-if="cropChannelCode(crop.crop_key)"
                :channel="cropChannelCode(crop.crop_key) || ''"
                size="sm"
              />
              <span class="crop-title">{{ crop.label }}</span>
            </div>
            <div class="crop-sub aj-num">
              {{ crop.width }}×{{ crop.height }}
              <template v-if="crop.size_bytes > 0">
                · {{ Math.max(1, Math.round(crop.size_bytes / 1024)) }}KB
              </template>
            </div>
            <div class="crop-footer">
              <StatusBadge
                :status="crop.bg_pure_white_ok ? 'success' : 'danger'"
                :label="crop.bg_pure_white_ok ? 'RGB(255,255,255)' : '底色待复核'"
              />
              <el-button
                link
                size="small"
                :loading="loadingCompareCropKey === crop.crop_key"
                :data-testid="`load-crop-compare-btn-${crop.crop_key}`"
                @click="
                  loadCropIntoOverlayCompare(
                    crop.crop_key,
                    `${crop.label} (${crop.width}×${crop.height})`,
                  )
                "
              >
                载入比对
              </el-button>
            </div>
          </div>
        </article>
      </div>
    </div>

    <!-- CIELAB ΔE2000 & Laplacian SSIM 量化指标卡 -->
    <div class="metrics-grid">
      <div
        class="metric-card"
        :class="deltaEExceeded ? 'metric-card--danger' : currentDeltaE ? 'metric-card--ok' : ''"
        data-testid="metric-delta-e"
      >
        <span class="metric-label">CIELAB 主体色差 ΔE2000</span>
        <strong class="metric-val aj-num">{{ currentDeltaE ?? '待测算' }}</strong>
        <span class="metric-rule aj-num">
          {{
            deltaEExceeded ? `超标！阈值 ≤ ${effectiveMaxDeltaE}` : `合格标准 ≤ ${effectiveMaxDeltaE}`
          }}
        </span>
      </div>

      <div
        class="metric-card"
        :class="ssimBelowMin ? 'metric-card--danger' : currentSsim ? 'metric-card--ok' : ''"
        data-testid="metric-texture-ssim"
      >
        <span class="metric-label">高频拉普拉斯纹理保真 SSIM</span>
        <strong class="metric-val aj-num">{{ currentSsim ?? '待测算' }}</strong>
        <span class="metric-rule aj-num">
          {{
            ssimBelowMin
              ? `纹理失真/疑重绘！阈值 ≥ ${effectiveMinSsim}`
              : `合格标准 ≥ ${effectiveMinSsim}`
          }}
        </span>
      </div>
    </div>

    <!-- 超标强锁红灯提示 -->
    <div v-if="isViolation" class="banner-danger" data-testid="color-fidelity-violation-banner">
      <el-icon><WarningFilled /></el-icon>
      <div>
        <strong>色差或面料纹理超标，【通过放行】按钮已硬性锁定！</strong>
        <div>
          ΔE2000 > {{ effectiveMaxDeltaE }} 或 SSIM &lt; {{ effectiveMinSsim }}
          禁止快速放行；请点击【驳回返修并触发 CHK-032 红灯】通知设计师重做并直报总经理。
        </div>
      </div>
    </div>

    <!-- CHK-032 红色预警工单号 -->
    <div v-if="activeChk032Ticket" class="ticket-row" data-testid="chk032-ticket-badge">
      <StatusBadge
        status="danger"
        pulse
        :label="`CHK-032 高风险红灯工单（直推总经理）：${activeChk032Ticket}`"
      />
    </div>

    <!-- 10s 超时 / 图片不可读安全降级人工清单 -->
    <div v-if="isDegradedToManual" class="degraded-box" data-testid="color-degraded-manual-box">
      <strong>AI 预检像素测算降级：请完成以下人工保真核对清单（绝不默认绿灯放行）</strong>
      <div class="checklist-items">
        <label v-for="(item, idx) in manualChecklistItems" :key="idx" class="check-line">
          <input v-model="manualChecklistChecked[idx]" type="checkbox" />
          <span>{{ item }}</span>
        </label>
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

    <!-- 原图留档 & 锁纹理白底图触发栏 -->
    <div v-if="canRunWhiteBg" class="sub-box">
      <div class="sub-box__head">
        <strong>实拍原图留档与锁纹理白底图流水线 (API-018)</strong>
      </div>
      <div class="inline-controls">
        <input
          type="file"
          accept="image/*"
          class="file-input"
          data-testid="raw-file-upload-input"
          @change="handleRawFileChange"
        />
        <el-button
          size="small"
          plain
          :icon="Upload"
          :loading="archivingRaw"
          data-testid="archive-raw-upload-btn"
          @click="handleArchiveRawUpload"
        >
          归档实拍原图 (WORM)
        </el-button>
      </div>
      <div class="inline-controls">
        <el-select
          v-model="selectedCraftTags"
          multiple
          collapse-tags
          size="small"
          placeholder="选择面料工艺标签"
          style="width: 230px"
          data-testid="craft-tags-select"
        >
          <el-option
            v-for="tag in CRAFT_TAG_OPTIONS"
            :key="tag.code"
            :label="tag.label"
            :value="tag.code"
          />
        </el-select>
        <el-input
          v-model="whiteBgExposureEv"
          size="small"
          placeholder="曝光微调 EV (如 0.15)"
          style="width: 145px"
          data-testid="white-bg-exposure-ev-input"
        />
        <el-checkbox
          v-model="whiteBgAsyncMode"
          size="small"
          data-testid="white-bg-async-checkbox"
        >
          异步队列
        </el-checkbox>
        <el-button
          size="small"
          type="primary"
          :loading="runningPipeline"
          data-testid="run-white-bg-btn"
          @click="handleRunWhiteBgPipeline"
        >
          生成锁纹理白底图 (API-018)
        </el-button>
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
          :loading="auditing"
          data-testid="measure-upload-btn"
          @click="handleMeasureUploadWhiteBg"
        >
          上传候选白底图测算 ΔE / SSIM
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
          plain
          size="small"
          :icon="Close"
          :loading="auditing"
          data-testid="audit-reject-red-btn"
          @click="handleAuditDecision('REJECT_RED_ALERT')"
        >
          驳回触发 CHK-032
        </el-button>
        <el-button
          v-if="isViolation"
          v-perm="'visual:white_bg:audit'"
          plain
          size="small"
          :loading="auditing"
          data-testid="audit-force-violation-btn"
          @click="handleAuditDecision('FORCE_PASS_VIOLATION')"
        >
          记录违规流转直报 GM (CHK-032)
        </el-button>
        <el-button
          v-perm="'visual:white_bg:audit'"
          type="primary"
          size="small"
          :icon="Check"
          :disabled="fastPassLocked || auditing"
          :loading="auditing"
          data-testid="audit-pass-btn"
          @click="handleAuditDecision('PASS')"
        >
          色差通过放行 (APPROVED)
        </el-button>
      </div>
    </div>
    <StatusBadge
      v-else
      status="muted"
      label="仅资深设计师 / 视觉主管 (visual:white_bg:audit) 有权配置光影基准与执行色差终审"
      data-testid="audit-role-readonly-hint"
    />
  </section>
</template>

<style scoped>
.fidelity-pane {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.vault-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
}

.vault-topbar__left,
.vault-topbar__right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.vault-lock-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.vault-url-line {
  font-size: 11.5px;
  color: var(--aj-ink-3, #78736b);
  word-break: break-all;
}

.telemetry-bar,
.craft-route-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.routing-reason-text {
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
}

.sub-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
}

.sub-box__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.inline-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.audit-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.file-input {
  font-size: 12px;
  max-width: 230px;
  color: var(--aj-ink-2, #5f5a53);
}

.benchmark-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.mini-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
}

.metrics-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.metric-card {
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.metric-card--ok {
  border-color: rgba(0, 166, 126, 0.3);
  background-color: var(--aj-emerald-tint, #e0f5ef);
}

.metric-card--danger {
  border-color: rgba(229, 72, 77, 0.32);
  background-color: var(--aj-risk-high-tint, #fdecec);
}

.metric-label {
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
}

.metric-val {
  font-size: 22px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.metric-card--danger .metric-val,
.metric-card--danger .metric-rule {
  color: var(--aj-risk-high-ink, #b42318);
}

.metric-card--ok .metric-val,
.metric-card--ok .metric-rule {
  color: var(--aj-emerald-ink, #00785b);
}

.metric-rule {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.banner-danger {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 14px;
  border-radius: 10px;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.32);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: 12.5px;
}

.banner-warn {
  padding: 10px 14px;
  border-radius: 10px;
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
  font-size: 12.5px;
}

.banner-success {
  padding: 10px 14px;
  border-radius: 10px;
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink, #00785b);
  font-size: 12.5px;
}

.banner-info {
  padding: 10px 14px;
  border-radius: 10px;
  background-color: var(--aj-cobalt-tint, #e8eeff);
  border: 1px solid rgba(45, 91, 255, 0.25);
  color: var(--aj-cobalt-ink, #1f45d6);
  font-size: 12.5px;
}

.degraded-box {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
  font-size: 12.5px;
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
  gap: 8px;
  color: var(--aj-ink, #1f1f1f);
  cursor: pointer;
}

.ticket-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

/* 4 平台纯白底裁切画廊 */
.crop-gallery-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 12px;
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
}

.crop-gallery-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12.5px;
  color: var(--aj-ink, #1f1f1f);
}

.crop-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.crop-card {
  display: flex;
  gap: 10px;
  padding: 10px;
  border-radius: 10px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
}

.crop-thumb {
  width: 60px;
  height: 76px;
  border-radius: 8px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: #ffffff;
  overflow: hidden;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.crop-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.crop-thumb-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  text-align: center;
  font-size: 10px;
  color: var(--aj-ink-3, #78736b);
  padding: 4px;
}

.crop-meta {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  flex: 1;
  min-width: 0;
  gap: 4px;
}

.crop-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.crop-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.crop-sub {
  font-size: 11.5px;
  color: var(--aj-ink-3, #78736b);
}

.crop-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}
</style>
