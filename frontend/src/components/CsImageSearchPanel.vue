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
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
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

function stockBadgeStatus(status: CsStockStatus | string): BadgeStatus {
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
  if (isDirectRenderableUrl(item.main_image_url)) {
    return item.main_image_url as string
  }
  return ''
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
      // 无权限或暂不可读时降级为默认剪影占位
    }
  }
}

async function handleImageFile(file: File): Promise<void> {
  searchError.value = ''
  if (!isSupportedImageFile(file)) {
    searchError.value = INVALID_IMAGE_MSG
    return
  }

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
  <section class="aj-panel cs-img-panel" data-testid="cs-image-search-panel">
    <div class="img-panel-head">
      <div class="img-panel-title-row">
        <el-icon class="img-panel-icon"><Picture /></el-icon>
        <h3 class="aj-section-title">Ctrl+V 局部细节图以图搜款</h3>
      </div>
      <span
        v-if="stats && stats.indexed_spu_count > 0"
        class="aj-pill aj-pill--success aj-num"
        data-testid="cs-image-stats-pill"
      >
        <span class="aj-pill__dot" />
        <span>pgvector · 已索引 {{ stats.indexed_spu_count }} 款 · {{ stats.embedding_dim }}维 HNSW</span>
      </span>
      <span v-else class="aj-pill aj-pill--info">pgvector 512维 · ≤3s SLA</span>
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
          <div class="query-sub aj-num">
            {{ queryFileSizeKb }} KB · {{ searching ? '特征匹配检索中 (≤3s)...' : '可随时 Ctrl+V 粘贴新图覆盖' }}
          </div>
          <div class="query-actions">
            <el-button
              size="small"
              plain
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
        <div class="dropzone-sub">支持 JPG / PNG / WebP（≤5MB），秒级召回 TOP5 相似款与实时库存</div>
      </div>
    </div>

    <!-- 文件校验或接口错误提示 -->
    <div v-if="searchError" class="img-banner img-banner--error" data-testid="cs-image-error-banner">
      <el-icon><WarningFilled /></el-icon>
      <span>{{ searchError }}</span>
    </div>

    <!-- 检索耗时与 SLA 指标条 -->
    <div v-if="lastResult" class="img-result-meta" data-testid="cs-image-latency-badge">
      <span
        class="aj-pill aj-num"
        :class="lastResult.within_sla ? 'aj-pill--success' : 'aj-pill--warning'"
      >
        <el-icon><Timer /></el-icon>
        <span>检索耗时 {{ lastResult.elapsed_ms }} ms · ≤{{ Math.round(lastResult.sla_ms / 1000) }}s SLA</span>
      </span>
      <span class="img-meta-count aj-num">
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

    <!-- TOP 5 相似款召回卡片列表（AjGarmentCell + 相似度/切片/实时库存胶囊） -->
    <div
      v-if="topMatches.length > 0"
      class="img-match-section"
      data-testid="cs-image-results-list"
    >
      <div class="match-list-head">TOP {{ topMatches.length }} 相似款召回</div>
      <div class="img-match-list">
        <button
          v-for="item in topMatches"
          :key="`${item.rank}-${item.spu_code}`"
          type="button"
          class="img-match-card"
          :class="{ 'is-active': activeSpuCode === item.spu_code }"
          :data-testid="`cs-image-match-${item.spu_code}`"
          @click="handleSelectMatch(item.spu_code)"
        >
          <AjGarmentCell
            :title="item.spu_name"
            :code="`TOP ${item.rank} · ${item.spu_code}`"
            :subtitle="`${salesStatusLabel(item.sales_status)}${item.default_ship_window ? ` · ${item.default_ship_window}` : ''}`"
            :image-url="resolvedThumbSrc(item)"
            compact
          />

          <div class="match-tags-row">
            <span
              class="aj-pill aj-num"
              :class="item.is_low_confidence ? 'aj-pill--warning' : 'aj-pill--info'"
              :data-testid="`cs-image-sim-${item.spu_code}`"
            >
              <span class="aj-pill__dot" />
              <span>相似度 {{ item.similarity_pct }}%</span>
            </span>
            <span
              class="aj-pill aj-pill--muted"
              :data-testid="`cs-image-slice-${item.spu_code}`"
            >
              {{ item.matched_slice_label || item.matched_slice_type }}
            </span>
            <StatusBadge
              :status="stockBadgeStatus(item.stock_status)"
              :label="clampStock(item.total_available_stock) > 0 ? `现货 ${clampStock(item.total_available_stock)} 件` : '无现货 (0)'"
              :data-testid="`cs-image-stock-${item.spu_code}`"
            />
          </div>
        </button>
      </div>
    </div>

    <div
      v-else-if="lastResult && !lastResult.degraded_to_manual && !searching"
      class="img-empty-hint"
      data-testid="cs-image-empty-hint"
    >
      暂无匹配的图库商品，请确认商品素材包已完成齐套建索引或改用上方关键词检索。
    </div>

    <div class="img-advisory-foot">
      AI 预检视觉检索建议，回复客户前请人工核对实物细节与右侧参数卡一致。
    </div>
  </section>
</template>

<style scoped>
.cs-img-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.img-panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.img-panel-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.img-panel-icon {
  font-size: 16px;
  color: var(--aj-cobalt);
}

.img-dropzone {
  border: 1.5px dashed var(--aj-line-strong);
  border-radius: var(--aj-r-md);
  padding: 14px;
  background-color: var(--aj-surface-sunken);
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.img-dropzone:hover,
.img-dropzone.is-dragging,
.img-dropzone.is-searching {
  border-color: var(--aj-cobalt);
  background-color: var(--aj-cobalt-tint);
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
  color: var(--aj-cobalt);
}

.dropzone-main {
  font-size: 12.5px;
  color: var(--aj-ink);
}

.dropzone-sub {
  font-size: 11.5px;
  color: var(--aj-ink-3);
}

.query-preview-row {
  display: flex;
  gap: 12px;
  align-items: center;
}

.query-thumb {
  width: 68px;
  height: 68px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  object-fit: cover;
  background-color: var(--aj-surface);
  flex-shrink: 0;
}

.query-meta {
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex: 1;
  min-width: 0;
}

.query-filename {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.query-sub {
  font-size: 11.5px;
  color: var(--aj-ink-2);
}

.query-actions {
  display: flex;
  gap: 6px;
}

.img-banner {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  font-size: 12.5px;
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.img-banner--error {
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.28);
  color: var(--aj-risk-high-ink);
}

.img-banner--warn {
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.38);
  color: var(--aj-sun-ink);
}

.img-banner--degraded {
  background-color: var(--aj-tangerine-tint);
  border: 1px solid rgba(255, 107, 44, 0.35);
  color: var(--aj-tangerine-ink);
}

.banner-detail {
  margin: 3px 0 0;
  line-height: 1.5;
}

.img-result-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.img-meta-count {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.img-match-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.match-list-head {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-ink-2);
}

.img-match-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.img-match-card {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    box-shadow var(--aj-dur-hover) var(--aj-ease-standard);
}

.img-match-card:hover {
  border-color: var(--aj-cobalt);
  background-color: var(--aj-surface-hover);
}

.img-match-card.is-active {
  border-color: var(--aj-cobalt);
  background-color: var(--aj-cobalt-tint);
  box-shadow: 0 0 0 1px rgba(45, 91, 255, 0.25);
}

.match-tags-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.img-empty-hint {
  font-size: 12.5px;
  color: var(--aj-ink-3);
  text-align: center;
  padding: 14px;
  background-color: var(--aj-surface-sunken);
  border-radius: var(--aj-r-md);
}

.img-advisory-foot {
  font-size: 11.5px;
  color: var(--aj-ink-3);
  border-top: 1px solid var(--aj-line);
  padding-top: 8px;
}
</style>
