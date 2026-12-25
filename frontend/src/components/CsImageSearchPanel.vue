<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Delete, Picture, Timer, UploadFilled, WarningFilled } from '@element-plus/icons-vue'
import { ApiBizError } from '@/api/http'
import {
  fetchCsAuthorizedPreviewBlobUrl,
  getCsImageSearchStats,
  searchCsByImage,
  type CsChannelCode,
  type CsImageSearchMatchItem,
  type CsImageSearchResponse,
  type CsImageSearchStatsResponse,
  type CsStockStatus,
} from '@/api/cs'
import { useAuthStore } from '@/stores/authStore'

const MAX_IMAGE_BYTES = 5 * 1024 * 1024
const ALLOWED_MIME_TYPES = new Set<string>(['image/jpeg', 'image/jpg', 'image/png', 'image/webp'])
const ALLOWED_EXT_RE = /\.(jpe?g|png|webp)$/i
const INVALID_IMAGE_MSG = '请上传清晰的JPG/PNG/WebP格式服装图片(≤5MB)'

const props = withDefaults(
  defineProps<{
    activeSpuCode?: string
    focusChannel?: '' | CsChannelCode
  }>(),
  {
    activeSpuCode: '',
    focusChannel: '',
  },
)

const emit = defineEmits<{
  (e: 'select-spu', spuCode: string): void
}>()

const authStore = useAuthStore()

const fileInputRef = ref<HTMLInputElement | null>(null)
const isDragging = ref<boolean>(false)
const searching = ref<boolean>(false)
const searchError = ref<string>('')
const queryPreviewUrl = ref<string>('')
const queryFileName = ref<string>('')
const queryFileSizeKb = ref<number>(0)
const lastResult = ref<CsImageSearchResponse | null>(null)
const stats = ref<CsImageSearchStatsResponse | null>(null)
const matchThumbUrls = ref<Record<string, string>>({})
const brokenDirectThumbs = ref<Record<string, boolean>>({})

const isUnmounted = ref<boolean>(false)
let activeAbortController: AbortController | null = null
let searchSeq = 0
let thumbHydrationToken = 0

const topMatches = computed<CsImageSearchMatchItem[]>(() => lastResult.value?.top_matches ?? [])

function revokeUrl(url: string): void {
  if (url && typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url)
  }
}

function revokeAllMatchThumbs(): void {
  for (const url of Object.values(matchThumbUrls.value)) {
    revokeUrl(url)
  }
  matchThumbUrls.value = {}
  brokenDirectThumbs.value = {}
}

function revokeQueryPreview(): void {
  revokeUrl(queryPreviewUrl.value)
  queryPreviewUrl.value = ''
  queryFileName.value = ''
  queryFileSizeKb.value = 0
}

function isAbortError(err: unknown): boolean {
  if (!err || typeof err !== 'object') {
    return false
  }
  const rec = err as { name?: unknown; code?: unknown }
  return rec.name === 'AbortError' || rec.name === 'CanceledError' || rec.code === 'ERR_CANCELED'
}

function isSupportedImageFile(file: File): boolean {
  if (file.size <= 0 || file.size > MAX_IMAGE_BYTES) {
    return false
  }
  const mime = (file.type || '').trim().toLowerCase()
  if (mime) {
    return ALLOWED_MIME_TYPES.has(mime)
  }
  return ALLOWED_EXT_RE.test(file.name || '')
}

function clampStock(qty: unknown): number {
  const num = Number(qty ?? 0)
  return Number.isFinite(num) && num > 0 ? Math.floor(num) : 0
}

function stockTagType(status: CsStockStatus | string): 'success' | 'warning' | 'danger' {
  if (status === 'IN_STOCK') {
    return 'success'
  }
  if (status === 'LOW_STOCK') {
    return 'warning'
  }
  return 'danger'
}

function salesStatusLabel(status: string): string {
  switch (status) {
    case 'ON_SALE':
      return '在售'
    case 'PROMO_PAUSED':
      return '暂停推广'
    case 'OUT_OF_STOCK':
      return '暂缺货'
    case 'DRAFT':
      return '草稿'
    default:
      return status || '在售'
  }
}

function isDirectRenderableUrl(url?: string | null): boolean {
  if (!url) {
    return false
  }
  const trimmed = url.trim()
  return (
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://') ||
    trimmed.startsWith('data:image/') ||
    trimmed.startsWith('blob:')
  )
}

function resolvedThumbSrc(item: CsImageSearchMatchItem): string {
  const blobUrl = matchThumbUrls.value[item.spu_code]
  if (blobUrl) {
    return blobUrl
  }
  if (isDirectRenderableUrl(item.main_image_url) && !brokenDirectThumbs.value[item.spu_code]) {
    return item.main_image_url as string
  }
  return ''
}

function markDirectThumbBroken(spuCode: string): void {
  brokenDirectThumbs.value = {
    ...brokenDirectThumbs.value,
    [spuCode]: true,
  }
}

async function hydrateMatchThumbnails(matches: CsImageSearchMatchItem[]): Promise<void> {
  const token = ++thumbHydrationToken
  revokeAllMatchThumbs()
  if (matches.length === 0) {
    return
  }
  for (const item of matches) {
    const rawPath = (item.main_image_url || '').trim()
    if (!rawPath || !rawPath.startsWith('/api/v1/')) {
      continue
    }
    try {
      const blobUrl = await fetchCsAuthorizedPreviewBlobUrl(rawPath)
      if (!blobUrl) {
        continue
      }
      if (isUnmounted.value || token !== thumbHydrationToken) {
        revokeUrl(blobUrl)
        return
      }
      const old = matchThumbUrls.value[item.spu_code]
      if (old) {
        revokeUrl(old)
      }
      matchThumbUrls.value = {
        ...matchThumbUrls.value,
        [item.spu_code]: blobUrl,
      }
    } catch {
      // 无权限或暂不可读时降级为 SPU 视觉占位标识，不干扰接待流程
    }
  }
}

async function handleImageFile(file: File): Promise<void> {
  searchError.value = ''
  if (!isSupportedImageFile(file)) {
    searchError.value = INVALID_IMAGE_MSG
    return
  }

  // 新图自动取消上一次尚未返回的检索请求，避免竞态覆写
  if (activeAbortController) {
    activeAbortController.abort()
    activeAbortController = null
  }
  const controller = new AbortController()
  activeAbortController = controller
  const seq = ++searchSeq

  revokeQueryPreview()
  queryFileName.value = file.name || 'clipboard_detail.png'
  queryFileSizeKb.value = Math.max(1, Math.round(file.size / 1024))
  if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
    queryPreviewUrl.value = URL.createObjectURL(file)
  }

  searching.value = true
  try {
    const res = await searchCsByImage(file, {
      top_k: 5,
      channel_code: props.focusChannel || null,
      signal: controller.signal,
    })
    if (isUnmounted.value || seq !== searchSeq) {
      return
    }
    lastResult.value = res
    void hydrateMatchThumbnails(res.top_matches)
  } catch (err: unknown) {
    if (isUnmounted.value || seq !== searchSeq || isAbortError(err)) {
      return
    }
    lastResult.value = null
    revokeAllMatchThumbs()
    searchError.value =
      err instanceof ApiBizError
        ? `[${err.code}] ${err.message}`
        : err instanceof Error
          ? err.message
          : '以图搜款请求失败，请改用上方关键词检索或重试'
  } finally {
    if (!isUnmounted.value && seq === searchSeq) {
      searching.value = false
      if (activeAbortController === controller) {
        activeAbortController = null
      }
    }
  }
}

function extractClipboardImageFile(ev: ClipboardEvent): File | null {
  const data = ev.clipboardData
  if (!data) {
    return null
  }
  if (data.items && data.items.length > 0) {
    for (let i = 0; i < data.items.length; i += 1) {
      const item = data.items[i]
      if (item && item.kind === 'file' && item.type.startsWith('image/')) {
        const file = item.getAsFile()
        if (file) {
          return file
        }
      }
    }
  }
  if (data.files && data.files.length > 0) {
    for (let i = 0; i < data.files.length; i += 1) {
      const file = data.files[i]
      if (file && (file.type.startsWith('image/') || ALLOWED_EXT_RE.test(file.name))) {
        return file
      }
    }
  }
  return null
}

function handleWindowPaste(ev: ClipboardEvent): void {
  const imgFile = extractClipboardImageFile(ev)
  if (!imgFile) {
    // 纯文本粘贴（如款号粘贴至搜索框）原样放行，不拦截
    return
  }
  ev.preventDefault()
  void handleImageFile(imgFile)
}

function handleFileInputChange(ev: Event): void {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0] ?? null
  input.value = ''
  if (file) {
    void handleImageFile(file)
  }
}

function handleDrop(ev: DragEvent): void {
  isDragging.value = false
  const file = ev.dataTransfer?.files?.[0] ?? null
  if (file) {
    void handleImageFile(file)
  }
}

function triggerFilePicker(): void {
  fileInputRef.value?.click()
}

function handleClearSearch(): void {
  if (activeAbortController) {
    activeAbortController.abort()
    activeAbortController = null
  }
  searchSeq += 1
  thumbHydrationToken += 1
  searching.value = false
  searchError.value = ''
  lastResult.value = null
  revokeQueryPreview()
  revokeAllMatchThumbs()
}

function handleSelectMatch(spuCode: string): void {
  emit('select-spu', spuCode)
}

async function loadStats(): Promise<void> {
  if (!authStore.token) {
    return
  }
  try {
    stats.value = await getCsImageSearchStats()
  } catch {
    // 统计探针失败静默忽略，不阻塞搜图
  }
}

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('paste', handleWindowPaste)
  }
  void loadStats()
})

onBeforeUnmount(() => {
  isUnmounted.value = true
  if (typeof window !== 'undefined') {
    window.removeEventListener('paste', handleWindowPaste)
  }
  if (activeAbortController) {
    activeAbortController.abort()
    activeAbortController = null
  }
  thumbHydrationToken += 1
  revokeQueryPreview()
  revokeAllMatchThumbs()
})

defineExpose({
  searching,
  searchError,
  queryPreviewUrl,
  lastResult,
  handleImageFile,
  handleClearSearch,
})
</script>

<template>
  <el-card shadow="never" class="cs-img-card" data-testid="cs-image-search-panel">
    <div class="img-panel-head">
      <div class="img-panel-title-row">
        <el-icon class="img-panel-icon"><Picture /></el-icon>
        <span class="img-panel-title">局部细节 Ctrl+V 以图搜款</span>
        <el-tag size="small" type="primary" effect="plain">REQ-054 · pgvector</el-tag>
      </div>
      <span
        v-if="stats && stats.indexed_spu_count > 0"
        class="img-stats-pill"
        data-testid="cs-image-stats-pill"
      >
        已索引 {{ stats.indexed_spu_count }} 款 · {{ stats.embedding_dim }}维 HNSW
      </span>
    </div>

    <!-- 粘贴 / 拖拽 / 点击选图区 -->
    <div
      class="img-dropzone"
      :class="{ 'is-dragging': isDragging, 'is-searching': searching }"
      data-testid="cs-image-dropzone"
      @dragover.prevent="isDragging = true"
      @dragleave.prevent="isDragging = false"
      @drop.prevent="handleDrop"
      @click="triggerFilePicker"
    >
      <input
        ref="fileInputRef"
        type="file"
        accept="image/jpeg,image/png,image/webp"
        class="hidden-file-input"
        data-testid="cs-image-file-input"
        @change="handleFileInputChange"
      />

      <div v-if="queryPreviewUrl" class="query-preview-row" @click.stop>
        <img
          :src="queryPreviewUrl"
          alt="待检索局部细节图"
          class="query-thumb"
          data-testid="cs-image-query-preview"
        />
        <div class="query-meta">
          <div class="query-filename">{{ queryFileName }}</div>
          <div class="query-sub">
            {{ queryFileSizeKb }} KB · {{ searching ? '特征匹配检索中 (≤3s)...' : '可随时 Ctrl+V 粘贴新图覆盖' }}
          </div>
          <div class="query-actions">
            <el-button
              size="small"
              plain
              type="primary"
              :disabled="searching"
              @click="triggerFilePicker"
            >
              换图重搜
            </el-button>
            <el-button
              size="small"
              plain
              :icon="Delete"
              data-testid="cs-image-clear-btn"
              @click="handleClearSearch"
            >
              清空
            </el-button>
          </div>
        </div>
      </div>

      <div v-else class="dropzone-idle">
        <el-icon class="dropzone-icon"><UploadFilled /></el-icon>
        <div class="dropzone-main">直接按 <strong>Ctrl+V</strong> 粘贴领口/袖口/面料截图，或拖拽/点击选图</div>
        <div class="dropzone-sub">支持 JPG / PNG / WebP（≤5MB），秒级返回 TOP5 相似款与实时库存</div>
      </div>
    </div>

    <!-- 文件校验或接口错误提示 -->
    <div v-if="searchError" class="img-banner img-banner--error" data-testid="cs-image-error-banner">
      <el-icon><WarningFilled /></el-icon>
      <span>{{ searchError }}</span>
    </div>

    <!-- 检索耗时与 SLA 指标条 -->
    <div v-if="lastResult" class="img-result-meta" data-testid="cs-image-latency-badge">
      <el-tag
        size="small"
        :type="lastResult.within_sla ? 'success' : 'warning'"
        effect="light"
      >
        <el-icon><Timer /></el-icon>
        <span> 检索耗时 {{ lastResult.elapsed_ms }} ms · ≤{{ Math.round(lastResult.sla_ms / 1000) }}s SLA</span>
      </el-tag>
      <span class="img-meta-count">
        命中 {{ topMatches.length }} 款 / 库内 {{ lastResult.indexed_spu_count }} 款
      </span>
    </div>

    <!-- 超时或异常安全降级提示 (degraded_to_manual) -->
    <div
      v-if="lastResult?.degraded_to_manual"
      class="img-banner img-banner--degraded"
      data-testid="cs-image-degraded-banner"
    >
      <el-icon><WarningFilled /></el-icon>
      <div>
        <strong>以图搜款服务降级 · 请切换人工关键词快速检索</strong>
        <p class="banner-detail">
          {{
            lastResult.manual_guidance_tip ||
              lastResult.degraded_reason ||
              '当前图片特征解析超时或图像受损，请引导客户发送完整款图、吊牌或直接通过上方款号/品类关键词检索。'
          }}
        </p>
      </div>
    </div>

    <!-- 低相似度人工引导核实提示 (low_confidence_warning) -->
    <div
      v-else-if="lastResult?.low_confidence_warning"
      class="img-banner img-banner--warn"
      data-testid="cs-image-low-confidence-banner"
    >
      <el-icon><WarningFilled /></el-icon>
      <div>
        <strong>低相似度人工引导核实提示</strong>
        <p class="banner-detail">
          {{
            lastResult.manual_guidance_tip ||
              '未命中高置信度同款，请人工核对细节并引导客户补充完整穿搭图、吊牌或订单号核实。'
          }}
        </p>
      </div>
    </div>

    <!-- TOP 5 相似款候选卡片列表（点击直连右侧 GET_SPU_CARD 参数卡） -->
    <div
      v-if="topMatches.length > 0"
      class="img-match-list"
      data-testid="cs-image-results-list"
    >
      <button
        v-for="item in topMatches"
        :key="`${item.rank}-${item.spu_code}`"
        type="button"
        class="img-match-card"
        :class="{ 'is-active': activeSpuCode === item.spu_code }"
        :data-testid="`cs-image-match-${item.spu_code}`"
        @click="handleSelectMatch(item.spu_code)"
      >
        <div class="match-thumb-box">
          <img
            v-if="resolvedThumbSrc(item)"
            :src="resolvedThumbSrc(item)"
            :alt="item.spu_name"
            class="match-thumb-img"
            @error="markDirectThumbBroken(item.spu_code)"
          />
          <div v-else class="match-thumb-placeholder">
            <span class="rank-pill">TOP {{ item.rank }}</span>
            <small>{{ item.spu_code.slice(-6) }}</small>
          </div>
        </div>

        <div class="match-body">
          <div class="match-top-row">
            <span class="rank-inline">TOP {{ item.rank }}</span>
            <span class="mono fw-bold">{{ item.spu_code }}</span>
            <el-tag
              size="small"
              :type="item.is_low_confidence ? 'warning' : 'success'"
              effect="dark"
              :data-testid="`cs-image-sim-${item.spu_code}`"
            >
              相似度 {{ item.similarity_pct }}%
            </el-tag>
          </div>

          <div class="match-name">{{ item.spu_name }}</div>

          <div class="match-tags-row">
            <el-tag
              size="small"
              type="info"
              effect="plain"
              :data-testid="`cs-image-slice-${item.spu_code}`"
            >
              {{ item.matched_slice_label || item.matched_slice_type }}
            </el-tag>
            <el-tag
              size="small"
              :type="stockTagType(item.stock_status)"
              effect="light"
              :data-testid="`cs-image-stock-${item.spu_code}`"
            >
              {{
                clampStock(item.total_available_stock) > 0
                  ? `现货 ${clampStock(item.total_available_stock)} 件`
                  : '无现货 (0)'
              }}
            </el-tag>
            <span class="match-meta-chip">{{ salesStatusLabel(item.sales_status) }}</span>
            <span v-if="item.default_ship_window" class="match-meta-chip">
              {{ item.default_ship_window }}
            </span>
          </div>
        </div>
      </button>
    </div>

    <div
      v-else-if="lastResult && !lastResult.degraded_to_manual && !searching"
      class="img-empty-hint"
      data-testid="cs-image-empty-hint"
    >
      暂无匹配的图库商品，请确认商品素材包已完成齐套建索引或改用上方关键词检索。
    </div>

    <div class="img-advisory-foot">
      AI 视觉检索建议，回复客户前请人工核对实物细节与右侧参数卡一致。
    </div>
  </el-card>
</template>

<style scoped>
.cs-img-card {
  border-radius: 10px;
}

.img-panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-bottom: 10px;
}

.img-panel-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.img-panel-icon {
  font-size: 16px;
  color: #1d4ed8;
}

.img-panel-title {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
}

.img-stats-pill {
  font-size: 11px;
  color: #475569;
  background: #f1f5f9;
  padding: 2px 7px;
  border-radius: 999px;
}

.img-dropzone {
  border: 1.5px dashed #93c5fd;
  border-radius: 10px;
  padding: 12px;
  background: #f8fbff;
  cursor: pointer;
  transition: all 0.15s ease;
}

.img-dropzone:hover,
.img-dropzone.is-dragging {
  border-color: #2563eb;
  background: #eff6ff;
}

.img-dropzone.is-searching {
  border-color: #3b82f6;
  background: #eff6ff;
}

.hidden-file-input {
  display: none;
}

.dropzone-idle {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 4px;
}

.dropzone-icon {
  font-size: 24px;
  color: #2563eb;
}

.dropzone-main {
  font-size: 12px;
  color: #1e293b;
}

.dropzone-sub {
  font-size: 11px;
  color: #64748b;
}

.query-preview-row {
  display: flex;
  gap: 10px;
  align-items: center;
}

.query-thumb {
  width: 64px;
  height: 64px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  object-fit: cover;
  background: #ffffff;
  flex-shrink: 0;
}

.query-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  flex: 1;
  min-width: 0;
}

.query-filename {
  font-size: 12px;
  font-weight: 700;
  color: #0f172a;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.query-sub {
  font-size: 11px;
  color: #475569;
}

.query-actions {
  display: flex;
  gap: 6px;
}

.img-banner {
  margin-top: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12px;
  display: flex;
  align-items: flex-start;
  gap: 6px;
}

.img-banner--error {
  background: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
}

.img-banner--warn {
  background: #fffbeb;
  border: 1px solid #fcd34d;
  color: #92400e;
}

.img-banner--degraded {
  background: #fff7ed;
  border: 1px solid #fdba74;
  color: #9a3412;
}

.banner-detail {
  margin: 3px 0 0;
  line-height: 1.45;
}

.img-result-meta {
  margin-top: 10px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.img-meta-count {
  font-size: 11px;
  color: #64748b;
}

.img-match-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.img-match-card {
  width: 100%;
  display: flex;
  gap: 10px;
  align-items: flex-start;
  text-align: left;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
  cursor: pointer;
  transition: all 0.15s ease;
}

.img-match-card:hover {
  border-color: #60a5fa;
  background: #f8fbff;
}

.img-match-card.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.25);
}

.match-thumb-box {
  width: 54px;
  height: 54px;
  border-radius: 6px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  overflow: hidden;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.match-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.match-thumb-placeholder {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  font-size: 10px;
  color: #64748b;
}

.rank-pill {
  font-weight: 700;
  color: #1d4ed8;
}

.match-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.match-top-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}

.rank-inline {
  font-size: 11px;
  font-weight: 700;
  color: #1d4ed8;
  background: #dbeafe;
  padding: 1px 5px;
  border-radius: 4px;
}

.match-name {
  font-size: 12px;
  color: #1e293b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.match-tags-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.match-meta-chip {
  font-size: 11px;
  color: #64748b;
}

.img-empty-hint {
  margin-top: 10px;
  font-size: 12px;
  color: #64748b;
  text-align: center;
  padding: 10px;
  background: #f8fafc;
  border-radius: 8px;
}

.img-advisory-foot {
  margin-top: 10px;
  font-size: 11px;
  color: #64748b;
  border-top: 1px dashed #e2e8f0;
  padding-top: 8px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.fw-bold {
  font-weight: 700;
}
</style>
