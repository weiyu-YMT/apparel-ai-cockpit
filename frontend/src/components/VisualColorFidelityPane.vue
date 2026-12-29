<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import {
  Check,
  Close,
  FolderOpened,
  InfoFilled,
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
  fetchWhiteBgPreviewBlobUrl,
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

const props = withDefaults(
  defineProps<{
    detail: VisualPackageDetail | null
    isComplete?: boolean
    canGoListing?: boolean
  }>(),
  {
    isComplete: false,
    canGoListing: false,
  },
)

const emit = defineEmits<{
  (e: 'updated', spuCode: string): void
  (e: 'go-listing', spuCode: string): void
  (e: 'open-collect'): void
}>()

const authStore = useAuthStore()
const canRunWhiteBg = computed<boolean>(() =>
  authStore.hasPerm(['visual:white_bg:run', 'visual:package:write']),
)
const canAuditColor = computed<boolean>(() => authStore.hasPerm('visual:white_bg:audit'))
const canWritePackage = computed<boolean>(() => authStore.hasPerm('visual:package:write'))

const CRAFT_TAG_OPTIONS: { code: CraftTag; label: string }[] = [
  { code: 'REGULAR', label: '常规面料（走 AI 锁纹理通道）' },
  { code: 'HOLLOW_LACE', label: '镂空蕾丝（分流人工精修）' },
  { code: 'SHEER_MESH', label: '透明薄纱（分流人工精修）' },
  { code: 'SEQUIN_REFLECT', label: '珠片反光（分流人工精修）' },
  { code: 'FUR_COMPLEX', label: '复杂皮草（分流人工精修）' },
]

const CLEAN_CRAFT_LABELS: Record<string, string> = {
  REGULAR: '常规面料',
  HOLLOW_LACE: '镂空蕾丝',
  SHEER: '透明薄纱',
  SHEER_MESH: '透明薄纱',
  SEQUIN: '珠片反光',
  SEQUIN_REFLECT: '珠片反光',
  FUR: '复杂皮草',
  FUR_COMPLEX: '复杂皮草',
}

const STANDARD_CROP_LABELS: Record<
  string,
  { label: string; platform_hint: string; channel?: string }
> = {
  tmall_white_bg_800: { label: '天猫纯白底主图', platform_hint: '天猫 · 800×800', channel: 'TMALL' },
  square_1_1_800: { label: '通用 1:1 方形白底', platform_hint: '四渠道 · 800×800' },
  portrait_3_4_900x1200: {
    label: '竖版 3:4 白底主图',
    platform_hint: '小红书/抖音 · 900×1200',
    channel: 'XIAOHONGSHU',
  },
  douyin_card_800: {
    label: '抖音商品卡白底',
    platform_hint: '抖音商城 · 800×800',
    channel: 'DOUYIN',
  },
}

function formatCleanCraftLabel(rawTag?: string | null): string {
  const upper = (rawTag || 'REGULAR').trim().toUpperCase()
  return CLEAN_CRAFT_LABELS[upper] ?? '特殊工艺'
}

function formatCleanRouteLabel(mode?: string | null, nonRegular = false): string {
  const upper = (mode || '').trim().toUpperCase()
  if (upper === 'MANUAL_DESIGNER' || upper === 'MANUAL_QUEUE' || nonRegular) {
    return '分流人工精修'
  }
  if (upper === 'AI_BATCH') {
    return '常规AI通道'
  }
  return '待生成白底'
}

function formatCleanAuditStatus(status?: string | null): string {
  if (status === 'APPROVED') {
    return '保真已通过'
  }
  if (status === 'REJECTED_RED_ALERT') {
    return '已退回重修'
  }
  return '待保真审核'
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

// 抽屉与实时响应状态
const studioDrawerVisible = ref<boolean>(false)
const lastPipelineResp = ref<WhiteBgPipelineResponse | null>(null)
const lastAuditResp = ref<VisualColorAuditResponse | null>(null)
const err42213 = ref<string>('')
const err42214 = ref<string>('')
const generalError = ref<string>('')
const actionSuccess = ref<string>('')

// 原图只读留档与白底图流水线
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

// 光影基准参数配置表单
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
  isDirty: () => studioDrawerVisible.value && benchmarkOpen.value && benchmarkDirty.value,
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
    // 无可读预览时优雅降级为占位图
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

const candidateDisplayLabel = computed<string>(() => selectedCompareLabel.value || '白底成品')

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
  return currentBgPureWhiteOk.value === true ? 'RGB(255, 255, 255)' : '底色待复核'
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
            : (stdMeta?.platform_hint ?? '多渠道白底图'),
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

function formatSsimPercent(score: string | null): string {
  if (!score) {
    return ''
  }
  const num = Number(score)
  if (!Number.isFinite(num)) {
    return score
  }
  const pct = num <= 1 ? (num * 100).toFixed(1) : num.toFixed(1)
  return `${pct}%`
}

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
      '放大 200% 核对实拍原图与白底成品的主体色相与明暗一致性',
      '核对领口、袖口与面料织纹细节未被重绘涂抹',
      '确认纯白底边缘无灰边、无锯齿、无误抠漏抠',
    ]
  }
  return []
})

const activeChk032Ticket = computed<string | null>(() => activeAuditResp.value?.alert_ticket_no ?? null)

const isReadyForListingFlow = computed<boolean>(
  () => props.isComplete && props.canGoListing && currentAuditStatus.value === 'APPROVED' && !isViolation.value,
)

function openAssetsDrawer(showBenchmark = false): void {
  studioDrawerVisible.value = true
  if (showBenchmark) {
    benchmarkOpen.value = true
  }
}

function toggleBenchmarkDrawer(): void {
  if (!studioDrawerVisible.value) {
    studioDrawerVisible.value = true
    benchmarkOpen.value = true
  } else {
    benchmarkOpen.value = !benchmarkOpen.value
  }
}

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
    selectedCompareLabel.value = `待测白底图 (${file.name})`
  }
}

async function handleArchiveRawUpload(): Promise<void> {
  if (!props.detail) {
    return
  }
  clearBanners()
  if (!selectedRawFile.value) {
    generalError.value = '请先选择待归档的实拍原图文件'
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
    actionSuccess.value = `实拍原图已锁定留档（V${res.raw_version}），防篡改校验已生效`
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
    // P2-06: 外部 URL 资产包跳过预览接口，避免 404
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
      // 忽略单张缩略图拉取失败，仍展示裁切元信息卡片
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
      ? '锁纹理白底成品（像素对齐）'
      : matchedCrop
        ? `${matchedCrop.label} (${matchedCrop.width}×${matchedCrop.height})`
        : '白底图成品')

  const canFetchInternal =
    Boolean(alignedMasterPreviewPath.value && (!cropKey || cropKey === preferredOverlayCropKey.value)) ||
    Boolean(matchedCrop && hasInternalWhiteBgPreview(matchedCrop))

  // P2-06: 外部 URL 资产包不请求内部预览接口，直接载入外链地址比对
  if (!canFetchInternal) {
    revokeBlob(localWhiteBgBlobUrl.value)
    localWhiteBgBlobUrl.value = ''
    revokeBlob(selectedCompareBlobUrl.value)
    selectedCompareBlobUrl.value = ''
    selectedCompareExternalUrl.value = matchedCrop?.url ?? ''
    selectedCompareLabel.value = targetLabel
    actionSuccess.value = `已将 ${targetLabel} 载入主画布比对`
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
      actionSuccess.value = `已将 ${targetLabel} 载入主画布比对`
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
      actionSuccess.value = '白底图生成任务已转入后台队列处理'
      ElMessage.success(actionSuccess.value)
    } else if (res.ssim_circuit_broken) {
      ElMessage.warning(
        `面料纹理保真度 (${res.texture_ssim ?? '—'}) 低于阈值，已自动熔断并转入设计师人工精修`,
      )
    } else if (res.degraded_to_manual) {
      ElMessage.warning('白底图处理超过 10 秒保护时限，已切换为人工核对清单')
    } else if (res.route_mode === 'MANUAL_QUEUE') {
      actionSuccess.value = res.routing_reason || '检测到特殊面料工艺，已自动分流至人工精修队列'
      ElMessage.warning(actionSuccess.value)
    } else {
      const cropCount = res.generated_crops?.length ?? 0
      actionSuccess.value = `白底图生成完成：已产出 ${cropCount || 4} 组四渠道纯白底裁切`
      ElMessage.success(actionSuccess.value)
    }
    emit('updated', spuCode)
  } catch (err: unknown) {
    const rawErr = extractMissingRawVaultError(err)
    if (rawErr) {
      err42213.value = rawErr
      return
    }
    generalError.value = err instanceof Error ? err.message : '执行白底图生成失败'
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
    generalError.value = '色差阈值须在 0.50 ~ 6.00 之间'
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
    actionSuccess.value = `光影基准已更新（色差 ≤ ${res.max_delta_e}，纹理 ≥ ${res.min_texture_ssim}）`
    ElMessage.success(actionSuccess.value)
    emit('updated', spuCode)
  } catch (err: unknown) {
    generalError.value = err instanceof Error ? err.message : '保存光影基准失败'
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
      ElMessage.warning('像素测算超时降级，请完成人工逐项核对清单')
    } else if (res.delta_e_exceeded || res.ssim_below_min) {
      ElMessage.error(
        `实测色差 ${res.delta_e_measured ?? '—'} / 纹理 ${res.texture_ssim_score ?? '—'} 超出阈值，已锁定放行`,
      )
    } else {
      actionSuccess.value = `实测达标：色差 ΔE ${res.delta_e_measured}，纹理 ${res.texture_ssim_score}`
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
      actionSuccess.value = '白底图色差与纹理保真审核已通过'
      ElMessage.success(actionSuccess.value)
    } else if (decision === 'REJECT_RED_ALERT' || decision === 'FORCE_PASS_VIOLATION') {
      actionSuccess.value = res.alert_ticket_no
        ? `已退回重修并生成高风险督办工单：${res.alert_ticket_no}`
        : '已退回设计师重新精修'
      ElMessage.warning(actionSuccess.value)
    } else {
      actionSuccess.value = `已完成保真量化评估（色差 ${res.delta_e_measured ?? '—'}，纹理 ${res.texture_ssim_score ?? '—'}）`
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
    generalError.value = err instanceof Error ? err.message : '保真审核提交失败'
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
  studioDrawerVisible,
  benchmarkOpen,
  openAssetsDrawer,
  handleArchiveRawUpload,
  handleRunWhiteBgPipeline,
  handleSaveBenchmark,
  handleMeasureUploadWhiteBg,
  handleAuditDecision,
  loadCropIntoOverlayCompare,
})
</script>

<template>
  <section v-if="detail" class="fidelity-studio" data-testid="visual-color-fidelity-pane">
    <!-- 顶部清爽款式栏 + 右上角紧凑「原图已锁定 ⓘ」气泡胶囊 -->
    <header class="studio-head">
      <div class="studio-head__title-group">
        <h3 class="studio-title">{{ detail.spu_name || '标准商品款式' }}</h3>
        <span class="studio-spu-code aj-num">{{ detail.spu_code }}</span>
        <StatusBadge
          :status="isCurrentCraftNonRegular ? 'violet' : 'muted'"
          :label="formatCleanCraftLabel(currentCraftTag)"
          data-testid="craft-complexity-badge"
        />
        <StatusBadge
          :status="
            currentRouteMode === 'AI_BATCH'
              ? 'success'
              : currentRouteMode === 'MANUAL_DESIGNER' || isCurrentCraftNonRegular
                ? 'violet'
                : 'muted'
          "
          :label="formatCleanRouteLabel(currentRouteMode, isCurrentCraftNonRegular)"
          data-testid="white-bg-route-mode-badge"
        />
      </div>

      <div class="studio-head__actions" data-testid="raw-worm-archive-box">
        <el-popover
          v-if="currentRawSha256"
          placement="bottom-end"
          :width="360"
          trigger="click"
          :teleported="false"
        >
          <template #reference>
            <button type="button" class="vault-lock-pill" data-testid="raw-lock-popover-trigger">
              <el-icon><Lock /></el-icon>
              <span>原图已锁定</span>
              <el-icon class="vault-info-icon"><InfoFilled /></el-icon>
            </button>
          </template>
          <div class="vault-popover">
            <div class="vault-popover__head">
              <span class="vault-popover__title">实拍原图只读保护已生效</span>
              <StatusBadge
                :status="auditBadgeStatus(currentAuditStatus)"
                :label="formatCleanAuditStatus(currentAuditStatus)"
              />
            </div>
            <div class="vault-popover__meta aj-mono" data-testid="raw-sha256-badge">
              V{{ currentRawArchiveCnt }} · 校验指纹 {{ currentRawSha256.slice(0, 16) }}…
            </div>
            <div
              v-if="currentRawVaultUrl"
              class="vault-popover__path aj-mono"
              data-testid="raw-vault-url-text"
            >
              归档位置：{{ currentRawVaultUrl }}
            </div>
            <div class="vault-popover__foot">
              <button
                type="button"
                class="aj-btn aj-btn--secondary aj-btn--sm"
                @click="openAssetsDrawer(false)"
              >
                打开素材与裁切库
              </button>
            </div>
          </div>
        </el-popover>

        <button
          v-else
          type="button"
          class="vault-missing-pill"
          data-testid="raw-missing-badge"
          @click="openAssetsDrawer(false)"
        >
          <span class="aj-pill__dot aj-breathe-dot" aria-hidden="true" />
          <span>未锁定原图 · 去上传</span>
        </button>

        <button
          type="button"
          class="aj-btn aj-btn--secondary"
          data-testid="open-studio-assets-drawer-btn"
          @click="openAssetsDrawer(false)"
        >
          <el-icon><FolderOpened /></el-icon>
          <span>素材与裁切库</span>
        </button>

        <button
          v-perm="'visual:white_bg:audit'"
          type="button"
          class="aj-btn aj-btn--ghost"
          data-testid="toggle-benchmark-btn"
          @click="toggleBenchmarkDrawer"
        >
          <el-icon><Setting /></el-icon>
          <span>光影基准</span>
        </button>
      </div>
    </header>

    <!-- 仅在存在真实异常/前置缺失时按需展示单行提示，常态 0 横幅堆叠 -->
    <div v-if="!currentRawSha256" class="studio-notice studio-notice--warn" data-testid="raw-prereq-warning">
      <span>请先上传并锁定实拍原图基准，完成后自动解锁白底图生成与保真放行。</span>
      <button type="button" class="notice-inline-btn" @click="openAssetsDrawer(false)">
        上传实拍原图 →
      </button>
    </div>

    <div v-if="err42213" class="studio-notice studio-notice--danger" data-testid="visual-42213-banner">
      <span>实拍原图未锁定拦截（42213）：{{ err42213 }}</span>
    </div>

    <div v-if="err42214" class="studio-notice studio-notice--danger" data-testid="visual-42214-banner">
      <span>色差或纹理超标禁止放行（42214）：{{ err42214 }}</span>
    </div>

    <el-alert v-if="generalError" :title="generalError" type="error" show-icon :closable="false" />

    <div
      v-if="isSsimCircuitBroken"
      class="studio-notice studio-notice--danger"
      data-testid="ssim-circuit-broken-banner"
    >
      <el-icon><WarningFilled /></el-icon>
      <span>
        面料高频纹理保真度 {{ currentSsim ?? '—' }} 低于标准 {{ effectiveMinSsim }}，已自动熔断并转入设计师人工精修队列。
      </span>
    </div>

    <div
      v-if="isViolation && !isSsimCircuitBroken"
      class="studio-notice studio-notice--danger"
      data-testid="color-fidelity-violation-banner"
    >
      <el-icon><WarningFilled /></el-icon>
      <span>
        实测色差（&gt; {{ effectiveMaxDeltaE }}）或面料纹理（&lt; {{ effectiveMinSsim }}）超出保真标准，放行按钮已锁定，请退回重修。
      </span>
    </div>

    <div v-if="activeChk032Ticket" class="ticket-row" data-testid="chk032-ticket-badge">
      <StatusBadge status="danger" pulse :label="`高风险退修工单：${activeChk032Ticket}`" />
    </div>

    <div
      v-if="currentRoutingReason && (isCurrentCraftNonRegular || currentRouteMode === 'MANUAL_DESIGNER')"
      class="routing-note"
      data-testid="routing-reason-text"
    >
      分流说明：{{ currentRoutingReason }}
    </div>

    <div v-if="currentAsyncTaskId" class="studio-notice studio-notice--info" data-testid="white-bg-async-queued-banner">
      <span>白底图后台处理已入队，任务编号：<span class="aj-mono">{{ currentAsyncTaskId }}</span></span>
    </div>

    <div v-if="isDegradedToManual" class="degraded-box" data-testid="color-degraded-manual-box">
      <div class="degraded-box__title">像素预检超时降级：请逐项完成人工保真核对清单</div>
      <div class="checklist-items">
        <label v-for="(item, idx) in manualChecklistItems" :key="idx" class="check-line">
          <input v-model="manualChecklistChecked[idx]" type="checkbox" />
          <span>{{ item }}</span>
        </label>
      </div>
    </div>

    <!-- 主视觉画布：实拍原图 vs 锁纹理白底成品 -->
    <ImageOverlayCompare
      :raw-url="rawDisplayUrl"
      :candidate-url="candidateDisplayUrl"
      :candidate-label="candidateDisplayLabel"
      :raw-sha256="currentRawSha256"
    />

    <!-- 底部单行遥测胶囊与决策流转栏（对齐效果图 09） -->
    <footer class="studio-bottom-bar" data-testid="white-bg-telemetry-bar">
      <div class="telemetry-pills">
        <span
          class="aj-pill aj-num"
          :class="
            currentDeltaE === null
              ? 'aj-pill--muted'
              : deltaEExceeded
                ? 'aj-pill--danger'
                : 'aj-pill--success'
          "
          data-testid="metric-delta-e"
        >
          <span class="aj-pill__dot" aria-hidden="true" />
          <span data-testid="pipeline-delta-e-badge">
            {{
              currentDeltaE === null
                ? `色差 ΔE 待测算（≤ ${effectiveMaxDeltaE}）`
                : `色差 ΔE ${currentDeltaE} ${deltaEExceeded ? '超标' : '达标'}`
            }}
          </span>
        </span>

        <span
          class="aj-pill aj-num"
          :class="
            currentSsim === null
              ? 'aj-pill--muted'
              : ssimBelowMin || isSsimCircuitBroken
                ? 'aj-pill--danger'
                : 'aj-pill--success'
          "
          data-testid="metric-texture-ssim"
        >
          <span class="aj-pill__dot" aria-hidden="true" />
          <span
            :data-testid="
              currentSsim !== null && !isSsimCircuitBroken && !ssimBelowMin
                ? 'texture-lock-badge'
                : undefined
            "
          >
            {{
              currentSsim === null
                ? `纹理保真 待测算（≥ ${effectiveMinSsim}）`
                : `纹理 ${formatSsimPercent(currentSsim)} (${currentSsim}) ${ssimBelowMin || isSsimCircuitBroken ? '待精修' : '零重绘'}`
            }}
          </span>
        </span>

        <span
          v-if="currentBgPureWhiteOk !== null"
          class="aj-pill aj-num"
          :class="currentBgPureWhiteOk ? 'aj-pill--success' : 'aj-pill--danger'"
          data-testid="bg-pure-white-badge"
        >
          <span class="aj-pill__dot" aria-hidden="true" />
          <span>
            {{
              currentBgPureWhiteOk
                ? `纯白底 ${formattedBgCornerRgb}`
                : `底色待复核 · ${formattedBgCornerRgb}`
            }}
          </span>
        </span>
      </div>

      <div v-if="canAuditColor" class="decision-actions">
        <button
          type="button"
          class="aj-btn aj-btn--ghost"
          :disabled="auditing"
          data-testid="audit-evaluate-btn"
          @click="handleAuditDecision('AUTO_EVALUATE')"
        >
          量化复测
        </button>

        <button
          v-perm="'visual:white_bg:audit'"
          type="button"
          class="aj-btn aj-btn--secondary"
          :disabled="auditing"
          data-testid="audit-reject-red-btn"
          @click="handleAuditDecision('REJECT_RED_ALERT')"
        >
          <el-icon><Close /></el-icon>
          <span>退回重修</span>
        </button>

        <button
          v-if="isViolation"
          v-perm="'visual:white_bg:audit'"
          type="button"
          class="aj-btn aj-btn--danger"
          :disabled="auditing"
          data-testid="audit-force-violation-btn"
          @click="handleAuditDecision('FORCE_PASS_VIOLATION')"
        >
          记录异常上报
        </button>

        <template v-if="isReadyForListingFlow">
          <button
            v-perm="'visual:white_bg:audit'"
            type="button"
            class="aj-btn aj-btn--ghost"
            :disabled="fastPassLocked || auditing"
            data-testid="audit-pass-btn"
            @click="handleAuditDecision('PASS')"
          >
            重新核准
          </button>
          <button
            type="button"
            class="aj-btn aj-btn--primary"
            data-testid="go-listing-flow-btn"
            @click="emit('go-listing', detail.spu_code)"
          >
            <span>通过 · 去上架 →</span>
          </button>
        </template>

        <button
          v-else
          v-perm="'visual:white_bg:audit'"
          type="button"
          class="aj-btn aj-btn--primary"
          :disabled="fastPassLocked || auditing"
          data-testid="audit-pass-btn"
          @click="handleAuditDecision('PASS')"
        >
          <el-icon><Check /></el-icon>
          <span>通过保真审核</span>
        </button>
      </div>

      <StatusBadge
        v-else
        status="muted"
        label="仅视觉主管或资深设计师可执行保真终审"
        data-testid="audit-role-readonly-hint"
      />
    </footer>

    <!-- 按需滑出抽屉：素材与裁切图库（收纳五槽位概览、原图上传、白底生成、四渠道裁切画廊、基准配置） -->
    <el-drawer
      v-model="studioDrawerVisible"
      title="素材与裁切图库"
      size="580px"
      :append-to-body="false"
      data-testid="studio-assets-drawer"
    >
      <div class="drawer-stack">
        <div v-if="actionSuccess" class="studio-notice studio-notice--ok" data-testid="visual-fidelity-success">
          {{ actionSuccess }}
        </div>

        <!-- 1. 五槽位齐套速览 -->
        <section class="drawer-card">
          <div class="drawer-card__head">
            <h4 class="drawer-card__title">五槽位素材齐套状态</h4>
            <button
              v-if="canWritePackage"
              type="button"
              class="aj-flow-link aj-flow-link--accent"
              @click="emit('open-collect')"
            >
              补齐或更新素材 ↗
            </button>
          </div>
          <div class="drawer-slots-grid">
            <div class="drawer-slot" :class="detail.main_1x1_ok ? 'is-ok' : 'is-err'">
              <span>1:1 方形主图</span>
              <span class="aj-num">{{ detail.main_1x1_ok ? `${detail.main_1x1_cnt} 张` : '缺失' }}</span>
            </div>
            <div class="drawer-slot" :class="detail.main_3x4_ok ? 'is-ok' : 'is-err'">
              <span>3:4 竖版主图</span>
              <span class="aj-num">{{ detail.main_3x4_ok ? `${detail.main_3x4_cnt} 张` : '缺失' }}</span>
            </div>
            <div class="drawer-slot" :class="detail.white_bg_ok ? 'is-ok' : 'is-err'">
              <span>纯白底主图</span>
              <span class="aj-num">{{ detail.white_bg_ok ? `${detail.white_bg_cnt} 张` : '缺失' }}</span>
            </div>
            <div
              class="drawer-slot"
              :class="detail.skc_colors_ok && detail.missing_skc_colors.length === 0 ? 'is-ok' : 'is-err'"
            >
              <span>全色系规格图</span>
              <span class="aj-num">
                {{
                  detail.skc_colors_ok && detail.missing_skc_colors.length === 0
                    ? `${detail.skc_color_cnt}/${detail.required_skc_cnt} 色`
                    : `缺 ${detail.missing_skc_colors.join('、')}`
                }}
              </span>
            </div>
            <div class="drawer-slot" :class="detail.detail_slices_ok ? 'is-ok' : 'is-err'">
              <span>详情页切片</span>
              <span class="aj-num">{{ detail.detail_slices_ok ? `${detail.detail_slices_cnt} 张` : '缺失' }}</span>
            </div>
          </div>
        </section>

        <!-- 2. 原图留档与白底图生成 -->
        <section v-if="canRunWhiteBg" class="drawer-card">
          <div class="drawer-card__head">
            <h4 class="drawer-card__title">实拍原图锁定与白底图生成</h4>
          </div>

          <div class="drawer-controls-row">
            <input
              type="file"
              accept="image/*"
              class="file-input"
              data-testid="raw-file-upload-input"
              @change="handleRawFileChange"
            />
            <el-button
              plain
              :icon="Upload"
              :loading="archivingRaw"
              data-testid="archive-raw-upload-btn"
              @click="handleArchiveRawUpload"
            >
              上传并锁定原图
            </el-button>
          </div>

          <div class="drawer-controls-row">
            <el-select
              v-model="selectedCraftTags"
              multiple
              collapse-tags
              placeholder="选择面料工艺分类"
              style="width: 220px"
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
              placeholder="曝光微调 EV (如 0.15)"
              style="width: 155px"
              data-testid="white-bg-exposure-ev-input"
            />
            <el-checkbox v-model="whiteBgAsyncMode" data-testid="white-bg-async-checkbox">
              后台异步
            </el-checkbox>
            <el-button
              type="primary"
              :loading="runningPipeline"
              data-testid="run-white-bg-btn"
              @click="handleRunWhiteBgPipeline"
            >
              生成锁纹理白底图
            </el-button>
          </div>
        </section>

        <!-- 3. 四渠道纯白底裁切画廊 -->
        <section
          v-if="generatedCrops.length > 0"
          class="drawer-card"
          data-testid="white-bg-crop-gallery"
        >
          <div class="drawer-card__head">
            <h4 class="drawer-card__title">四渠道纯白底裁切成品</h4>
            <el-button
              v-if="canLoadAlignedOverlay"
              plain
              :loading="loadingCompareCropKey === preferredOverlayCropKey"
              data-testid="load-aligned-overlay-btn"
              @click="loadCropIntoOverlayCompare()"
            >
              载入主画布比对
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
                    :label="crop.bg_pure_white_ok ? '纯白底达标' : '底色待复核'"
                  />
                  <button
                    type="button"
                    class="aj-flow-link aj-flow-link--accent"
                    :disabled="loadingCompareCropKey === crop.crop_key"
                    :data-testid="`load-crop-compare-btn-${crop.crop_key}`"
                    @click="
                      loadCropIntoOverlayCompare(
                        crop.crop_key,
                        `${crop.label} (${crop.width}×${crop.height})`,
                      )
                    "
                  >
                    载入比对
                  </button>
                </div>
              </div>
            </article>
          </div>
        </section>

        <!-- 4. 候选成品上传复测与审核备注 -->
        <section v-if="canAuditColor" class="drawer-card">
          <div class="drawer-card__head">
            <h4 class="drawer-card__title">外部精修白底上传测算与审核说明</h4>
          </div>
          <div class="drawer-controls-row">
            <input
              type="file"
              accept="image/*"
              class="file-input"
              data-testid="white-bg-measure-file-input"
              @change="handleWhiteBgFileChange"
            />
            <el-button
              plain
              :loading="auditing"
              data-testid="measure-upload-btn"
              @click="handleMeasureUploadWhiteBg"
            >
              上传测算色差与纹理
            </el-button>
          </div>
          <el-input
            v-model="auditComment"
            type="textarea"
            :rows="2"
            placeholder="选填保真审核备注（写入审计记录）"
            data-testid="color-audit-comment-input"
          />
        </section>

        <!-- 5. 光影与色差基准参数配置 -->
        <section
          v-if="canAuditColor && benchmarkOpen"
          class="drawer-card"
          data-testid="lighting-benchmark-panel"
        >
          <div class="drawer-card__head">
            <h4 class="drawer-card__title">光影与色差基准设置</h4>
          </div>
          <div class="benchmark-grid">
            <label class="mini-field">
              <span>标准色温 (K)</span>
              <el-input-number
                v-model="benchmarkForm.color_temp_k"
                :min="2700"
                :max="9000"
                :step="100"
                @change="benchmarkDirty = true"
              />
            </label>
            <label class="mini-field">
              <span>曝光补偿 (EV)</span>
              <el-input v-model="benchmarkForm.exposure_ev" @input="benchmarkDirty = true" />
            </label>
            <label class="mini-field">
              <span>色系分组</span>
              <el-input v-model="benchmarkForm.color_family" @input="benchmarkDirty = true" />
            </label>
            <label class="mini-field">
              <span>最大色差阈值 ΔE</span>
              <el-input
                v-model="benchmarkForm.max_delta_e"
                data-testid="benchmark-max-delta-e-input"
                @input="benchmarkDirty = true"
              />
            </label>
            <label class="mini-field">
              <span>最低纹理保真阈值</span>
              <el-input v-model="benchmarkForm.min_texture_ssim" @input="benchmarkDirty = true" />
            </label>
          </div>
          <div class="drawer-controls-row">
            <el-button
              v-perm="'visual:white_bg:audit'"
              type="primary"
              :loading="savingBenchmark"
              data-testid="save-benchmark-btn"
              @click="handleSaveBenchmark"
            >
              保存基准参数
            </el-button>
          </div>
        </section>
      </div>
    </el-drawer>
  </section>
</template>

<style scoped>
.fidelity-studio {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.studio-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.studio-head__title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.studio-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.35;
}

.studio-spu-code {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-3, #78736b);
}

.studio-head__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.vault-lock-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.vault-lock-pill:hover {
  background-color: var(--aj-surface-hover, #faf9f7);
  border-color: var(--aj-line-strong, #d6d2cb);
}

.vault-info-icon {
  color: var(--aj-ink-3, #78736b);
}

.vault-missing-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid rgba(229, 72, 77, 0.3);
  background-color: var(--aj-risk-high-tint, #fdecec);
  color: var(--aj-risk-high-ink, #b42318);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
}

.vault-missing-pill .aj-pill__dot {
  background-color: var(--aj-risk-high, #e5484d);
}

.vault-popover {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.vault-popover__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.vault-popover__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.vault-popover__meta {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-emerald-ink, #00785b);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  padding: 6px 10px;
  border-radius: var(--aj-r-sm, 6px);
}

.vault-popover__path {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
  word-break: break-all;
}

.vault-popover__foot {
  display: flex;
  justify-content: flex-end;
}

.studio-notice {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px 16px;
  border-radius: var(--aj-r-md, 10px);
  font-size: var(--aj-fs-label, 13px);
  line-height: 1.5;
}

.studio-notice--warn {
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.35);
  color: var(--aj-sun-ink, #8a6100);
}

.studio-notice--danger {
  justify-content: flex-start;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink, #b42318);
}

.studio-notice--ok {
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink, #00785b);
}

.studio-notice--info {
  background-color: var(--aj-cobalt-tint, #e8eeff);
  border: 1px solid rgba(45, 91, 255, 0.24);
  color: var(--aj-cobalt-ink, #1f45d6);
}

.notice-inline-btn {
  border: 0;
  background: transparent;
  color: var(--aj-sun-ink, #8a6100);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  text-decoration: underline;
  white-space: nowrap;
  cursor: pointer;
}

.routing-note {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

.ticket-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.degraded-box {
  padding: 16px;
  border-radius: 12px;
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.35);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.degraded-box__title {
  font-size: var(--aj-fs-label, 13px);
  font-weight: 600;
  color: var(--aj-sun-ink, #8a6100);
}

.checklist-items {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.check-line {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink, #1f1f1f);
  cursor: pointer;
}

/* 底部单行遥测与决策栏 */
.studio-bottom-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding-top: 4px;
  flex-wrap: wrap;
}

.telemetry-pills {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.decision-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

/* 滑出抽屉内部排版 */
.drawer-stack {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.drawer-card {
  padding: 18px 20px;
  border-radius: 14px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.drawer-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.drawer-card__title {
  margin: 0;
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.drawer-slots-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.drawer-slot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md, 10px);
  font-size: var(--aj-fs-label, 13px);
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
}

.drawer-slot.is-ok {
  color: var(--aj-emerald-ink, #00785b);
  border-color: rgba(0, 166, 126, 0.25);
}

.drawer-slot.is-err {
  color: var(--aj-risk-high-ink, #b42318);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border-color: rgba(229, 72, 77, 0.3);
}

.drawer-controls-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.file-input {
  font-size: var(--aj-fs-caption, 12px);
  max-width: 220px;
  color: var(--aj-ink-2, #5f5a53);
}

.crop-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.crop-card {
  display: flex;
  gap: 12px;
  padding: 12px;
  border-radius: var(--aj-r-md, 10px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
}

.crop-thumb {
  width: 60px;
  height: 76px;
  border-radius: 8px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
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
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
  text-align: center;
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
  font-size: var(--aj-fs-label, 13px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.crop-sub {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.crop-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  flex-wrap: wrap;
}

.benchmark-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.mini-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

@media (max-width: 768px) {
  .crop-grid,
  .drawer-slots-grid,
  .benchmark-grid {
    grid-template-columns: 1fr;
  }
}
</style>
