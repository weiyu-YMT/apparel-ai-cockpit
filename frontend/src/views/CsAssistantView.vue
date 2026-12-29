<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Check, CopyDocument, Search, Timer, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  CS_CHANNEL_LABELS,
  CS_CHANNEL_OPTIONS,
  getCsSpuCardByCode,
  queryCsSpuCard,
  searchCsSpuCandidates,
  type CsAssistantResponse,
  type CsChannelCode,
  type CsSpuParamCard,
  type CsSpuSearchCandidate,
  type CsStockStatus,
} from '@/api/cs'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import CsImageSearchPanel from '@/components/CsImageSearchPanel.vue'
import CsModeBWorkbench from '@/components/CsModeBWorkbench.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import { useCrossPageFlow } from '@/utils/crossPageFlows'

const RECENT_STORAGE_KEY = 'apparel_cockpit_cs_recent_spus'
const MAX_RECENT_ITEMS = 8

interface RecentSpuEntry {
  spu_code: string
  spu_name: string
}

const MODE_OPTIONS: AjSegmentedOption[] = [
  { value: 'modeA', label: '一线秒查', testId: 'cs-mode-a-btn' },
  { value: 'modeB', label: '话术与次品闭环', testId: 'cs-mode-b-btn' },
]

const LEFT_SEARCH_OPTIONS: AjSegmentedOption[] = [
  { value: 'keyword', label: '款号搜索', testId: 'cs-search-tab-keyword' },
  { value: 'image', label: '以图搜款', testId: 'cs-search-tab-image' },
]

const RIGHT_SUBTAB_OPTIONS: AjSegmentedOption[] = [
  { value: 'scripts', label: '标准话术', testId: 'cs-subtab-scripts' },
  { value: 'specs', label: '成分与尺码', testId: 'cs-subtab-specs' },
  { value: 'qcLoop', label: '次品闭环', testId: 'cs-subtab-qc' },
]

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const activeMode = ref<'modeA' | 'modeB'>('modeA')
const leftSearchTab = ref<'keyword' | 'image'>('keyword')
const rightSubTab = ref<'scripts' | 'specs' | 'qcLoop'>('scripts')
const modeBSubTab = ref<'qa' | 'scripts' | 'defects'>('qa')
const modeBSpuCode = ref<string>('')

const searchKeyword = ref<string>('')
const focusChannel = ref<'' | CsChannelCode>('')
const includeGeneralScripts = ref<boolean>(true)
const scriptFilterKeyword = ref<string>('')

const searchingCandidates = ref<boolean>(false)
const loadingCard = ref<boolean>(false)
const queryError = ref<string>('')

const candidates = ref<CsSpuSearchCandidate[]>([])
const lastResponse = ref<CsAssistantResponse | null>(null)
const copiedKey = ref<string>('')
const recentSpus = ref<RecentSpuEntry[]>(loadRecentSpus())

let debounceTimer: ReturnType<typeof setTimeout> | null = null
let copiedResetTimer: ReturnType<typeof setTimeout> | null = null

const card = computed<CsSpuParamCard | null>(() => lastResponse.value?.spu_param_card ?? null)

const filteredScripts = computed(() => {
  const list = card.value?.approved_scripts ?? []
  const kw = scriptFilterKeyword.value.trim().toLowerCase()
  if (!kw) {
    return list
  }
  return list.filter(
    (item) =>
      item.issue_theme_tag.toLowerCase().includes(kw) ||
      item.approved_standard_text.toLowerCase().includes(kw) ||
      item.entry_code.toLowerCase().includes(kw),
  )
})

interface NormalizedSizeTable {
  columns: Array<{ key: string; label: string }>
  rows: Array<Record<string, string>>
}

const SIZE_COLUMN_LABELS: Readonly<Record<string, string>> = {
  size: '尺码',
  size_code: '尺码',
  尺码: '尺码',
  bust: '胸围',
  chest: '胸围',
  length: '衣长',
  garment_length: '衣长',
  sleeve: '袖长',
  sleeve_length: '袖长',
  shoulder: '肩宽',
  shoulder_width: '肩宽',
  waist: '腰围',
  hip: '臀围',
  hips: '臀围',
  hem: '下摆',
  cuff: '袖口',
  inseam: '裤长',
  pants_length: '裤长',
  skirt_length: '裙长',
  height_cm: '建议身高',
  weight_kg: '建议体重(kg)',
  recommended_weight: '建议体重',
}

const SIZE_COLUMN_ORDER: readonly string[] = [
  'size',
  'size_code',
  '尺码',
  'bust',
  'chest',
  'shoulder',
  'shoulder_width',
  'length',
  'garment_length',
  'sleeve',
  'sleeve_length',
  'waist',
  'hip',
  'hips',
  'hem',
  'cuff',
  'inseam',
  'pants_length',
  'skirt_length',
  'height_cm',
  'weight_kg',
  'recommended_weight',
]

function translateSizeColumn(rawKey: string): string {
  return SIZE_COLUMN_LABELS[rawKey] ?? SIZE_COLUMN_LABELS[rawKey.toLowerCase()] ?? rawKey
}

function orderSizeColumns(keys: string[]): Array<{ key: string; label: string }> {
  const rankOf = (key: string): number => {
    const idx = SIZE_COLUMN_ORDER.indexOf(key.toLowerCase())
    if (idx !== -1) return idx
    const exactIdx = SIZE_COLUMN_ORDER.indexOf(key)
    return exactIdx !== -1 ? exactIdx : 999
  }
  return [...keys]
    .sort((a, b) => rankOf(a) - rankOf(b))
    .map((key) => ({ key, label: translateSizeColumn(key) }))
}

const normalizedSizeTable = computed<NormalizedSizeTable>(() => {
  const raw = card.value?.size_table_json
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { columns: [], rows: [] }
  }
  if (Array.isArray(raw.rows) && raw.rows.length > 0) {
    const firstRow = raw.rows[0]
    if (firstRow && typeof firstRow === 'object' && !Array.isArray(firstRow)) {
      const colSet = new Set<string>()
      for (const item of raw.rows) {
        if (item && typeof item === 'object' && !Array.isArray(item)) {
          for (const k of Object.keys(item as Record<string, unknown>)) {
            colSet.add(k)
          }
        }
      }
      const columns = orderSizeColumns(Array.from(colSet))
      const rows = raw.rows.map((item) => {
        const obj = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>
        const row: Record<string, string> = {}
        for (const col of columns) {
          const cell = obj[col.key]
          row[col.key] = cell === null || cell === undefined ? '-' : String(cell)
        }
        return row
      })
      return { columns, rows }
    }
  }
  const entries = Object.entries(raw)
  if (entries.length === 0) {
    return { columns: [], rows: [] }
  }

  const firstVal = entries[0]?.[1]
  if (firstVal && typeof firstVal === 'object' && !Array.isArray(firstVal)) {
    const colSet = new Set<string>()
    for (const [, val] of entries) {
      if (val && typeof val === 'object' && !Array.isArray(val)) {
        for (const k of Object.keys(val as Record<string, unknown>)) {
          colSet.add(k)
        }
      }
    }
    const metricCols = orderSizeColumns(Array.from(colSet))
    const columns = [{ key: '__size__', label: '尺码' }, ...metricCols]
    const rows = entries.map(([sizeKey, val]) => {
      const obj = (val && typeof val === 'object' ? val : {}) as Record<string, unknown>
      const row: Record<string, string> = { __size__: sizeKey }
      for (const col of metricCols) {
        const cell = obj[col.key]
        row[col.key] = cell === null || cell === undefined ? '-' : String(cell)
      }
      return row
    })
    return { columns, rows }
  }

  return {
    columns: [
      { key: 'label', label: '规格项' },
      { key: 'value', label: '参数值' },
    ],
    rows: entries.map(([k, v]) => ({
      label: translateSizeColumn(k),
      value: v === null || v === undefined ? '-' : typeof v === 'object' ? JSON.stringify(v) : String(v),
    })),
  }
})

function loadRecentSpus(): RecentSpuEntry[] {
  try {
    if (typeof sessionStorage === 'undefined') {
      return []
    }
    const raw = sessionStorage.getItem(RECENT_STORAGE_KEY)
    if (!raw) {
      return []
    }
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) {
      return []
    }
    return parsed
      .filter(
        (item): item is RecentSpuEntry =>
          Boolean(item) &&
          typeof (item as RecentSpuEntry).spu_code === 'string' &&
          typeof (item as RecentSpuEntry).spu_name === 'string',
      )
      .slice(0, MAX_RECENT_ITEMS)
  } catch {
    return []
  }
}

function recordRecentSpu(entry: RecentSpuEntry): void {
  const next = [entry, ...recentSpus.value.filter((item) => item.spu_code !== entry.spu_code)].slice(
    0,
    MAX_RECENT_ITEMS,
  )
  recentSpus.value = next
  try {
    if (typeof sessionStorage !== 'undefined') {
      sessionStorage.setItem(RECENT_STORAGE_KEY, JSON.stringify(next))
    }
  } catch {
    // Ignore restricted storage
  }
}

function handleKeywordInput(): void {
  if (debounceTimer) {
    clearTimeout(debounceTimer)
    debounceTimer = null
  }
  const kw = searchKeyword.value.trim()
  if (!kw) {
    candidates.value = []
    return
  }
  debounceTimer = setTimeout(() => {
    void runCandidateSearch(kw)
  }, 200)
}

async function runCandidateSearch(kw: string): Promise<void> {
  searchingCandidates.value = true
  try {
    candidates.value = await searchCsSpuCandidates(kw, 10)
  } catch {
    // Keep existing candidates silently on transient search error
  } finally {
    searchingCandidates.value = false
  }
}

async function handleLookupEnter(): Promise<void> {
  const kw = searchKeyword.value.trim()
  if (!kw) {
    queryError.value = '请输入货号、SKU 编码、平台商品 ID 或商品简称'
    return
  }
  loadingCard.value = true
  queryError.value = ''
  try {
    const res = await queryCsSpuCard({
      keyword: kw,
      channel_code: focusChannel.value || null,
      include_general_scripts: includeGeneralScripts.value,
    })
    lastResponse.value = res
    if (res.candidate_spus.length > 0) {
      candidates.value = res.candidate_spus
    }
    recordRecentSpu({
      spu_code: res.spu_param_card.spu_code,
      spu_name: res.spu_param_card.spu_name,
    })
  } catch (err: unknown) {
    lastResponse.value = null
    queryError.value =
      err instanceof ApiBizError
        ? `[${err.code}] ${err.message}`
        : err instanceof Error
          ? err.message
          : '款号参数检索失败，请稍后重试'
  } finally {
    loadingCard.value = false
  }
}

async function handleSelectSpuCode(spuCode: string): Promise<void> {
  const cleanCode = spuCode.trim()
  if (!cleanCode) {
    return
  }
  loadingCard.value = true
  queryError.value = ''
  try {
    const res = await getCsSpuCardByCode(
      cleanCode,
      focusChannel.value || null,
      includeGeneralScripts.value,
    )
    lastResponse.value = res
    recordRecentSpu({
      spu_code: res.spu_param_card.spu_code,
      spu_name: res.spu_param_card.spu_name,
    })
  } catch (err: unknown) {
    queryError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '加载款号参数卡失败'
  } finally {
    loadingCard.value = false
  }
}

function handleChannelChange(ch: '' | CsChannelCode): void {
  focusChannel.value = ch
  if (card.value) {
    void handleSelectSpuCode(card.value.spu_code)
  }
}

function handleToggleGeneralScripts(): void {
  if (card.value) {
    void handleSelectSpuCode(card.value.spu_code)
  }
}

async function writeTextToClipboard(text: string): Promise<boolean> {
  if (
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === 'function'
  ) {
    await navigator.clipboard.writeText(text)
    return true
  }
  if (typeof document !== 'undefined') {
    const textarea = document.createElement('textarea')
    textarea.value = text
    textarea.style.position = 'fixed'
    textarea.style.opacity = '0'
    document.body.appendChild(textarea)
    textarea.select()
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false
    document.body.removeChild(textarea)
    return ok
  }
  return false
}

async function handleCopyText(key: string, text: string): Promise<void> {
  if (!text.trim()) {
    return
  }
  try {
    await writeTextToClipboard(text)
    copiedKey.value = key
    if (copiedResetTimer) {
      clearTimeout(copiedResetTimer)
    }
    copiedResetTimer = setTimeout(() => {
      if (copiedKey.value === key) {
        copiedKey.value = ''
      }
    }, 2000)
    ElMessage.success('已复制，可直接粘贴发送客户')
  } catch {
    ElMessage.warning('浏览器未授权剪贴板访问，请手动选中复制')
  }
}

function formatPartFibers(part: Record<string, unknown>): string {
  if (!Array.isArray(part.fibers)) {
    return '-'
  }
  return part.fibers
    .map((f: Record<string, unknown>) => `${String(f.name ?? '')}${String(f.pct ?? '')}%`)
    .join(' ')
}

function clampNonNegative(qty: unknown): number {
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

function stockStatusLabel(status: CsStockStatus | string): string {
  if (status === 'IN_STOCK') {
    return '现货充足'
  }
  if (status === 'LOW_STOCK') {
    return '库存偏低'
  }
  return '暂时缺货'
}

function matchedByLabel(matchedBy: string): string {
  switch (matchedBy) {
    case 'EXACT_SPU_CODE':
      return '货号精确命中'
    case 'SKU_CODE':
      return 'SKU 精确命中'
    case 'PLATFORM_ITEM_ID':
      return '平台链接命中'
    default:
      return '关键词智能匹配'
  }
}

function openModeBForCurrentSpu(targetSubTab: 'qa' | 'scripts' | 'defects'): void {
  modeBSpuCode.value = card.value?.spu_code || ''
  modeBSubTab.value = targetSubTab
  activeMode.value = 'modeB'
}

onMounted(() => {
  const q = readFlowQuery()
  const initialMode = q.mode || ''
  const initialSpu = q.spu || q.spu_code || ''
  const initialSubTab = q.subTab || q.tab || ''

  if (initialMode === 'qa' || initialMode === 'scripts' || initialMode === 'defects') {
    activeMode.value = 'modeB'
    modeBSubTab.value = initialMode
    modeBSpuCode.value = initialSpu
    return
  }
  if (initialMode === 'modeB') {
    activeMode.value = 'modeB'
    if (initialSubTab === 'qa' || initialSubTab === 'scripts' || initialSubTab === 'defects') {
      modeBSubTab.value = initialSubTab
    } else if (authStore.hasPerm('cs:qc_defect:import') || authStore.hasPerm('cs:qc_defect:warehouse_sign')) {
      modeBSubTab.value = initialSpu ? 'defects' : 'qa'
    }
    modeBSpuCode.value = initialSpu
    return
  }

  // 非一线客服且无一线秒查权限的角色自动落位协同闭环工作台
  if (authStore.user && !authStore.hasPerm('cs:assistant:use')) {
    activeMode.value = 'modeB'
    if (
      authStore.hasPerm('cs:qc_defect:warehouse_sign') ||
      authStore.hasPerm('cs:qc_defect:import')
    ) {
      modeBSubTab.value = 'defects'
    } else if (authStore.hasPerm('cs:script:approve')) {
      modeBSubTab.value = 'scripts'
    } else {
      modeBSubTab.value = 'qa'
    }
    modeBSpuCode.value = initialSpu
    return
  }

  if (initialSpu) {
    searchKeyword.value = initialSpu
    void handleSelectSpuCode(initialSpu)
  }
})

onBeforeUnmount(() => {
  if (debounceTimer) {
    clearTimeout(debounceTimer)
  }
  if (copiedResetTimer) {
    clearTimeout(copiedResetTimer)
  }
})

defineExpose({
  activeMode,
  leftSearchTab,
  rightSubTab,
  modeBSubTab,
  searchKeyword,
  handleLookupEnter,
  handleSelectSpuCode,
  handleCopyText,
  lastResponse,
  card,
  copiedKey,
})
</script>

<template>
  <section class="aj-page cs-page" data-testid="cs-assistant-view">
    <!-- 顶部页头 -->
    <AjPageHeader
      title="客服智能工作台"
      status-pill="响应正常"
      status-tone="success"
    >
      <template #actions>
        <div
          v-if="activeMode === 'modeA' && lastResponse"
          class="cs-perf-pills"
          data-testid="cs-latency-badge"
        >
          <span class="aj-pill aj-pill--success aj-num">
            <el-icon><Timer /></el-icon>
            <span>{{ lastResponse.query_ms }} ms</span>
          </span>
          <span
            class="aj-pill"
            :class="lastResponse.cache_hit ? 'aj-pill--info' : 'aj-pill--muted'"
          >
            {{ lastResponse.cache_hit ? '热点缓存命中' : '实时聚合查询' }}
          </span>
          <span class="aj-pill aj-pill--muted">
            {{ matchedByLabel(lastResponse.matched_by) }}
          </span>
        </div>

        <AjSegmented
          v-model="activeMode"
          :options="MODE_OPTIONS"
          tone="dark"
          aria-label="客服工作模式切换"
          data-testid="cs-mode-switcher"
        />
      </template>
    </AjPageHeader>

    <CsModeBWorkbench
      v-if="activeMode === 'modeB'"
      :initial-sub-tab="modeBSubTab"
      :initial-spu-code="modeBSpuCode"
    />

    <!-- 一线秒查：左 350px 合并搜索卡 + 右 一屏零滚动三子页签详情卡 -->
    <div v-else class="cs-workspace">
      <!-- 左侧 350px：统一合并 [款号搜索 | 以图搜款] 卡片 -->
      <aside class="aj-panel cs-left-card">
        <AjSegmented
          v-model="leftSearchTab"
          :options="LEFT_SEARCH_OPTIONS"
          aria-label="检索方式切换"
          data-testid="cs-left-search-tabs"
        />

        <!-- 方式 1：款号搜索 -->
        <div v-show="leftSearchTab === 'keyword'" class="cs-keyword-pane">
          <div class="cs-search-block">
            <div class="search-input-row">
              <input
                id="cs-search-box"
                v-model="searchKeyword"
                type="text"
                class="cs-search-input"
                placeholder="输入货号、SKU 或简称回车"
                data-testid="cs-search-input"
                @input="handleKeywordInput"
                @keyup.enter="handleLookupEnter"
              />
              <el-button
                type="primary"
                :icon="Search"
                :loading="loadingCard"
                data-testid="cs-search-submit-btn"
                @click="handleLookupEnter"
              >
                秒查
              </el-button>
            </div>
          </div>

          <div class="channel-block">
            <span class="block-label">当前接待渠道</span>
            <div class="channel-pills" data-testid="cs-channel-pills">
              <button
                v-for="opt in CS_CHANNEL_OPTIONS"
                :key="opt.value || 'ALL'"
                type="button"
                class="channel-pill"
                :class="{ 'is-active': focusChannel === opt.value }"
                :data-testid="`cs-channel-${opt.value || 'ALL'}`"
                @click="handleChannelChange(opt.value)"
              >
                <AjChannelChip v-if="opt.value" :channel="opt.value" :label="opt.label" size="sm" />
                <span v-else>{{ opt.label }}</span>
              </button>
            </div>
          </div>

          <div v-if="recentSpus.length > 0" class="recent-block">
            <span class="block-label">最近查款</span>
            <div class="recent-pills">
              <button
                v-for="item in recentSpus"
                :key="item.spu_code"
                type="button"
                class="recent-pill aj-num"
                :class="{ 'is-active': card?.spu_code === item.spu_code }"
                @click="handleSelectSpuCode(item.spu_code)"
              >
                {{ item.spu_code }}
              </button>
            </div>
          </div>

          <div class="candidate-block">
            <div class="candidate-block__head">
              <span class="block-label">候选商品 ({{ candidates.length }})</span>
              <span v-if="searchingCandidates" class="searching-hint">检索中...</span>
            </div>

            <div v-if="candidates.length === 0" class="candidate-empty">
              输入款号或简称实时联想，或直接按 Ctrl+V 粘贴买家截图搜同款
            </div>
            <div v-else class="candidate-list" data-testid="cs-candidate-list">
              <button
                v-for="cand in candidates"
                :key="cand.spu_code"
                type="button"
                class="candidate-item"
                :class="{ 'is-active': card?.spu_code === cand.spu_code }"
                :data-testid="`cs-candidate-${cand.spu_code}`"
                @click="handleSelectSpuCode(cand.spu_code)"
              >
                <div class="candidate-item__top">
                  <span class="aj-num item-code">{{ cand.spu_code }}</span>
                  <StatusBadge
                    :status="cand.has_stock ? 'success' : 'danger'"
                    :label="cand.has_stock ? `可售 ${clampNonNegative(cand.total_sellable_qty)}` : '无现货'"
                  />
                </div>
                <div class="candidate-item__name">{{ cand.spu_name }}</div>
                <div class="candidate-item__meta">
                  <span>{{ cand.category_path }}</span>
                  <span>· {{ cand.default_ship_window }} 发货</span>
                </div>
              </button>
            </div>
          </div>
        </div>

        <!-- 方式 2：以图搜款（共享同一左侧面板，全局 Ctrl+V 自动切至此面板） -->
        <div v-show="leftSearchTab === 'image'" class="cs-image-pane">
          <CsImageSearchPanel
            embedded
            :active-spu-code="card?.spu_code ?? ''"
            :focus-channel="focusChannel"
            @select-spu="handleSelectSpuCode"
            @image-activity="leftSearchTab = 'image'"
          />
        </div>
      </aside>

      <!-- 右栏：一屏零滚动（固定紧凑商品头 + 三子页签 [标准话术 | 成分与尺码 | 次品闭环]） -->
      <div class="cs-right-col">
        <el-alert
          v-if="queryError"
          type="error"
          show-icon
          :closable="false"
          :title="queryError"
          data-testid="cs-query-error"
        />

        <el-skeleton :loading="loadingCard" animated :rows="8">
          <section v-if="card" class="aj-panel cs-detail-card" data-testid="cs-spu-param-card">
            <!-- 固定商品头部 -->
            <header class="spu-sticky-head">
              <div class="spu-sticky-head__main">
                <AjGarmentCell
                  :title="card.standard_title || card.spu_name"
                  :code="card.spu_code"
                  :subtitle="`${card.category_path} · ${card.ship_window_desc}`"
                  :image-url="card.hangtag_img_url || ''"
                />
                <div class="spu-price-and-stock">
                  <div class="price-inline aj-num">
                    <span class="price-daily">
                      ¥{{ card.price_range.daily_min ?? '-' }}
                      <template
                        v-if="
                          card.price_range.daily_max &&
                            card.price_range.daily_max !== card.price_range.daily_min
                        "
                      >
                        ~ ¥{{ card.price_range.daily_max }}
                      </template>
                    </span>
                    <span v-if="card.price_range.tag_min" class="price-tag">
                      吊牌 ¥{{ card.price_range.tag_min }}
                    </span>
                    <span class="stock-total">全渠道可售 {{ clampNonNegative(card.total_sellable_qty) }} 件</span>
                  </div>
                  <div class="channel-stock-chips">
                    <AjChannelChip
                      v-for="ch in (['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'] as const)"
                      :key="ch"
                      :channel="ch"
                      :label="`${CS_CHANNEL_LABELS[ch]} ${clampNonNegative(card.channel_totals[ch])}`"
                    />
                  </div>
                </div>
              </div>

              <div class="spu-sticky-head__right">
                <button
                  type="button"
                  class="aj-flow-link aj-flow-link--accent"
                  data-testid="cs-flow-to-inventory"
                  @click="goToFlow('/ops/inventory-orders', { tab: 'inventory', spu: card.spu_code })"
                >
                  库存台 ↗
                </button>
                <div class="compliance-pills">
                  <StatusBadge
                    :status="card.compliance_verified ? 'success' : 'warning'"
                    :label="card.compliance_verified ? '合规洗唛已核验' : '待核验'"
                  />
                  <span class="aj-pill aj-pill--info">
                    {{ card.safety_category_label || `${card.safety_category}类` }}
                  </span>
                  <StatusBadge
                    v-if="card.promotion_paused"
                    status="danger"
                    label="暂停推广"
                    :pulse="true"
                  />
                </div>
              </div>
            </header>

            <!-- 三子页签切换条 -->
            <div class="right-subtabs-bar">
              <AjSegmented
                v-model="rightSubTab"
                :options="RIGHT_SUBTAB_OPTIONS"
                aria-label="接待信息子页签"
                data-testid="cs-right-subtabs"
              />
            </div>

            <!-- ==================== 子页签 1：标准话术 ==================== -->
            <div v-show="rightSubTab === 'scripts'" class="subtab-pane" data-testid="cs-quick-snippets">
              <div class="snippet-grid">
                <div
                  v-for="snippet in card.quick_reply_snippets"
                  :key="snippet.scenario_code"
                  class="snippet-card"
                  :class="{ 'is-unready': !snippet.ready }"
                  :data-testid="`quick-snippet-${snippet.scenario_code}`"
                >
                  <div class="snippet-card__head">
                    <span class="item-title">{{ snippet.scenario_label }}</span>
                    <el-button
                      :type="copiedKey === `snippet:${snippet.scenario_code}` ? 'success' : 'primary'"
                      :icon="copiedKey === `snippet:${snippet.scenario_code}` ? Check : CopyDocument"
                      :data-testid="`copy-snippet-btn-${snippet.scenario_code}`"
                      @click="handleCopyText(`snippet:${snippet.scenario_code}`, snippet.copy_text)"
                    >
                      {{ copiedKey === `snippet:${snippet.scenario_code}` ? '已复制' : '一键复制' }}
                    </el-button>
                  </div>
                  <p class="snippet-card__text">{{ snippet.copy_text }}</p>
                </div>
              </div>

              <div class="approved-scripts-section" data-testid="cs-approved-scripts-card">
                <div class="aj-toolbar-inline">
                  <span class="item-title">已核准标准话术与专业答复</span>
                  <div class="scripts-toolbar">
                    <el-checkbox
                      v-model="includeGeneralScripts"
                      @change="handleToggleGeneralScripts"
                    >
                      含全店通用话术
                    </el-checkbox>
                    <el-input
                      v-model="scriptFilterKeyword"
                      clearable
                      placeholder="筛选话术主题"
                      style="width: 185px"
                    />
                  </div>
                </div>

                <div v-if="filteredScripts.length === 0" class="empty-block">
                  当前款号暂无已核准发布的专属应答话术
                </div>
                <div v-else class="script-list">
                  <div
                    v-for="item in filteredScripts"
                    :key="item.id"
                    class="script-item"
                    :data-testid="`approved-script-${item.id}`"
                  >
                    <div class="script-item__head">
                      <div class="script-item__tags">
                        <StatusBadge status="success" label="已核准" />
                        <span
                          class="aj-pill"
                          :class="item.scope === 'SPU_SPECIFIC' ? 'aj-pill--info' : 'aj-pill--muted'"
                        >
                          {{ item.scope === 'SPU_SPECIFIC' ? '本款专属' : '全店通用' }}
                        </span>
                        <span class="aj-pill aj-pill--violet">
                          {{ item.entry_type === 'PRODUCT_QA' ? '商品专业问答' : '标准客诉话术' }}
                        </span>
                        <span class="item-title">{{ item.issue_theme_tag }}</span>
                      </div>

                      <el-button
                        :type="copiedKey === `script:${item.id}` ? 'success' : 'primary'"
                        :icon="copiedKey === `script:${item.id}` ? Check : CopyDocument"
                        :data-testid="`copy-script-btn-${item.id}`"
                        @click="handleCopyText(`script:${item.id}`, item.approved_standard_text)"
                      >
                        {{ copiedKey === `script:${item.id}` ? '已复制' : '一键复制' }}
                      </el-button>
                    </div>
                    <p class="script-item__text">{{ item.approved_standard_text }}</p>
                  </div>
                </div>
              </div>

              <div class="loop-ready-strip">
                <span class="aj-pill aj-pill--success">
                  <span class="aj-pill__dot" />
                  <span>售后双闭环：仅展示已核准公开接待话术与权威参数</span>
                </span>
              </div>
            </div>

            <!-- ==================== 子页签 2：成分与尺码 ==================== -->
            <div v-show="rightSubTab === 'specs'" class="subtab-pane">
              <div class="aj-grid-2">
                <div class="detail-group">
                  <div class="detail-subtitle">权威吊牌成分与执行标准</div>
                  <div class="composition-summary" data-testid="cs-composition-summary">
                    {{ card.fabric_composition_summary || '暂无成分摘要' }}
                  </div>
                  <div class="sub-line">
                    执行标准：{{ card.exec_standard || '待补录' }} · {{ card.skin_contact_label }} · {{ card.origin_label }}
                  </div>

                  <div v-if="card.fabric_composition_json.length > 0" class="part-chips">
                    <div
                      v-for="(part, idx) in card.fabric_composition_json"
                      :key="idx"
                      class="part-chip"
                    >
                      <span class="item-title">{{ String(part.part ?? '面料') }}：</span>
                      <span>{{ formatPartFibers(part) }}</span>
                    </div>
                  </div>

                  <div class="detail-subtitle">洗护保养与核心卖点</div>
                  <div class="wash-care-box" data-testid="cs-wash-care">
                    {{ card.wash_care_instructions || '请参考水洗唛常规轻柔护理' }}
                  </div>

                  <div v-if="card.selling_points.length > 0" class="selling-points">
                    <span v-for="pt in card.selling_points" :key="pt" class="aj-pill aj-pill--success">
                      <span class="aj-pill__dot" />
                      <span>{{ pt }}</span>
                    </span>
                  </div>

                  <div
                    v-if="card.missing_experience_fields.length > 0"
                    class="missing-exp-box"
                    data-testid="cs-missing-exp-box"
                  >
                    <el-icon><WarningFilled /></el-icon>
                    <span>
                      试穿体感待补充（{{ card.missing_experience_fields.join('、') }}）
                    </span>
                    <button
                      type="button"
                      class="aj-flow-link aj-flow-link--accent"
                      @click="openModeBForCurrentSpu('qa')"
                    >
                      向商品专员提问 →
                    </button>
                  </div>
                </div>

                <div class="detail-group">
                  <div class="detail-subtitle">
                    实测尺码表（{{ card.available_colors.join('/') || '-' }} · {{ card.available_sizes.join('/') || '-' }}）
                  </div>
                  <div
                    v-if="normalizedSizeTable.rows.length > 0"
                    class="size-table-wrap"
                    data-testid="cs-size-table"
                  >
                    <table class="size-table aj-num">
                      <thead>
                        <tr>
                          <th v-for="col in normalizedSizeTable.columns" :key="col.key">{{ col.label }}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(row, rIdx) in normalizedSizeTable.rows" :key="rIdx">
                          <td v-for="col in normalizedSizeTable.columns" :key="col.key">
                            {{ row[col.key] }}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div v-else class="empty-block">该款暂未录入结构化尺码表</div>
                </div>
              </div>

              <!-- SKU 颜色尺码与四渠道可售库存（封顶 6 列） -->
              <div class="sku-stock-section" data-testid="cs-sku-stock-card">
                <div class="detail-subtitle">单码颜色售价与四渠道实时可售</div>
                <div class="aj-table">
                  <el-table :data="card.skus" style="width: 100%">
                    <el-table-column prop="sku_code" label="SKU 编码" min-width="180" />
                    <el-table-column label="颜色与尺码" width="130">
                      <template #default="{ row }">
                        <span>{{ row.color_name }} / {{ row.size_code }}</span>
                      </template>
                    </el-table-column>
                    <el-table-column prop="tag_orig_price" label="吊牌价" width="95" align="right" />
                    <el-table-column label="日常与活动价" min-width="155">
                      <template #default="{ row }">
                        <div class="sku-price-cell">
                          <span class="item-code aj-num">¥{{ row.daily_sell_price }}</span>
                          <StatusBadge
                            v-if="row.welfare_active && row.welfare_price"
                            status="fuchsia"
                            :label="`福利 ¥${row.welfare_price}`"
                          />
                        </div>
                      </template>
                    </el-table-column>
                    <el-table-column label="四渠道可售" min-width="195">
                      <template #default="{ row }">
                        <div class="sku-ch-stock aj-num">
                          <span>猫 {{ clampNonNegative(row.channel_sellable?.TMALL) }}</span>
                          <span>抖 {{ clampNonNegative(row.channel_sellable?.DOUYIN) }}</span>
                          <span>视 {{ clampNonNegative(row.channel_sellable?.WECHAT_VIDEO) }}</span>
                          <span>红 {{ clampNonNegative(row.channel_sellable?.XIAOHONGSHU) }}</span>
                        </div>
                      </template>
                    </el-table-column>
                    <el-table-column label="库存状态" width="140" align="center">
                      <template #default="{ row }">
                        <StatusBadge
                          :status="stockBadgeStatus(row.stock_status)"
                          :label="`${stockStatusLabel(row.stock_status)} (${clampNonNegative(row.total_sellable_qty)})`"
                        />
                      </template>
                    </el-table-column>
                  </el-table>
                </div>
              </div>
            </div>

            <!-- ==================== 子页签 3：次品闭环 ==================== -->
            <div v-show="rightSubTab === 'qcLoop'" class="subtab-pane">
              <div class="qc-loop-summary-card">
                <div class="qc-loop-head">
                  <div>
                    <span class="item-title">本款售后与品控双闭环协同</span>
                    <div class="sub-line">
                      遇高频品质反馈、线头或尺码争议时，可一键发起客诉脱敏润色或核验后道仓管全检闭环状态
                    </div>
                  </div>
                  <div class="channel-pills">
                    <el-button plain @click="openModeBForCurrentSpu('scripts')">
                      提报客诉话术润色
                    </el-button>
                    <el-button type="primary" @click="openModeBForCurrentSpu('defects')">
                      查看本款次品双闭环 →
                    </el-button>
                  </div>
                </div>
                <div class="loop-steps-grid">
                  <div class="loop-step-box">
                    <span class="aj-pill aj-pill--info">闭环条件 ①</span>
                    <span class="item-title">已核准标准应答话术</span>
                    <span class="sub-line">
                      当前本款已生效标准话术 {{ card.approved_scripts.length }} 条，严禁向客户承诺未经核准的绝对化表述。
                    </span>
                  </div>
                  <div class="loop-step-box">
                    <span class="aj-pill aj-pill--violet">闭环条件 ②</span>
                    <span class="item-title">后道仓管全检返修签收</span>
                    <span class="sub-line">
                      高频次品款须同时具备生效话术与仓管全检签收方案方可结案。
                    </span>
                  </div>
                </div>
              </div>
            </div>
          </section>

          <section v-else class="aj-panel cs-empty-state">
            <div class="cs-empty-state__title">欢迎使用客服智能工作台</div>
            <p class="cs-empty-state__desc">
              在左侧录入货号（如 <code>SPU-2026AW-088</code>）、SKU 或简称回车，或直接按 <code>Ctrl+V</code> 粘贴买家局部细节截图，一屏查看标准话术、吊牌成分、实测尺码与四渠道实时库存。
            </p>
          </section>
        </el-skeleton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.cs-perf-pills {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cs-workspace {
  display: grid;
  grid-template-columns: 350px minmax(0, 1fr);
  gap: var(--aj-section-gap);
  align-items: start;
}

.cs-left-card,
.cs-keyword-pane,
.cs-right-col,
.cs-detail-card,
.subtab-pane {
  display: flex;
  flex-direction: column;
  gap: 16px;
  min-width: 0;
}

.cs-search-block,
.channel-block,
.recent-block,
.candidate-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.block-label {
  font-size: var(--aj-fs-caption);
  font-weight: 500;
  color: var(--aj-ink-2);
}

.search-input-row {
  display: flex;
  gap: 8px;
}

.cs-search-input {
  flex: 1;
  min-width: 0;
  height: var(--aj-control-h);
  padding: 0 12px;
  border: 1px solid var(--aj-line-strong);
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  font-size: var(--aj-fs-body);
  color: var(--aj-ink);
  transition: border-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.cs-search-input:focus {
  outline: none;
  border-color: var(--aj-focus);
}

.channel-pills,
.recent-pills,
.compliance-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  align-items: center;
}

.channel-pill,
.recent-pill {
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-2);
  padding: 4px 10px;
  border-radius: var(--aj-r-full);
  font-size: var(--aj-fs-caption);
  font-weight: 500;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    color var(--aj-dur-hover) var(--aj-ease-standard);
}

.channel-pill.is-active,
.recent-pill.is-active {
  background-color: var(--aj-ink);
  border-color: var(--aj-ink);
  color: var(--aj-on-hero);
}

.candidate-block__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.searching-hint {
  font-size: var(--aj-fs-caption);
  color: var(--aj-cobalt-ink);
}

.candidate-empty {
  padding: 16px;
  text-align: center;
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
  border: 1px dashed var(--aj-line-strong);
  border-radius: var(--aj-r-md);
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 360px;
  overflow-y: auto;
}

.candidate-item {
  width: 100%;
  text-align: left;
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  border-radius: var(--aj-r-md);
  padding: 12px 14px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.candidate-item:hover,
.candidate-item.is-active {
  border-color: var(--aj-cobalt);
  background-color: var(--aj-cobalt-tint);
}

.candidate-item__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  font-size: var(--aj-fs-label);
}

.candidate-item__name {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.candidate-item__meta {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

/* 右侧固定紧凑商品头 */
.spu-sticky-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--aj-line);
}

.spu-sticky-head__main {
  display: flex;
  flex-direction: column;
  gap: 10px;
  flex: 1;
  min-width: 260px;
}

.spu-sticky-head__right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
}

.spu-price-and-stock {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.price-inline {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 12px;
}

.price-daily {
  font-size: 20px;
  font-weight: 600;
  color: var(--aj-ink);
}

.price-tag {
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-3);
  text-decoration: line-through;
}

.stock-total {
  font-size: var(--aj-fs-label);
  font-weight: 500;
  color: var(--aj-emerald-ink);
}

.channel-stock-chips {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.right-subtabs-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.snippet-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.snippet-card {
  padding: 16px 18px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.snippet-card.is-unready {
  background-color: var(--aj-sun-tint);
  border-color: rgba(255, 184, 0, 0.35);
}

.snippet-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.snippet-card__text {
  margin: 0;
  font-size: var(--aj-fs-body);
  color: var(--aj-ink-2);
  line-height: 1.6;
  white-space: pre-wrap;
}

.approved-scripts-section,
.sku-stock-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 8px;
  border-top: 1px solid var(--aj-line);
}

.scripts-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.script-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.script-item {
  padding: 16px 18px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.script-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.script-item__tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.script-item__text {
  margin: 0;
  font-size: var(--aj-fs-body);
  color: var(--aj-ink);
  line-height: 1.6;
  white-space: pre-wrap;
}

.loop-ready-strip {
  display: flex;
  align-items: center;
}

.detail-group {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-subtitle {
  font-size: var(--aj-fs-label);
  font-weight: 600;
  color: var(--aj-ink);
}

.composition-summary {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-cobalt-tint);
  border: 1px solid rgba(45, 91, 255, 0.22);
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-cobalt-ink);
}

.part-chips {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.part-chip {
  font-size: var(--aj-fs-label);
  color: var(--aj-ink);
  padding: 8px 12px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface-sunken);
}

.wash-care-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-body);
  color: var(--aj-ink);
  line-height: 1.6;
}

.selling-points {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.missing-exp-box {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.35);
  color: var(--aj-sun-ink);
  font-size: var(--aj-fs-caption);
  line-height: 1.5;
}

.size-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
}

.size-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--aj-fs-label);
}

.size-table th {
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-2);
  font-weight: 500;
  padding: 10px 12px;
  text-align: left;
  border-bottom: 1px solid var(--aj-line);
}

.size-table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--aj-line);
  color: var(--aj-ink);
}

.sku-price-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sku-ch-stock {
  display: flex;
  gap: 10px;
  font-size: var(--aj-fs-label);
}

.qc-loop-summary-card {
  padding: 18px 20px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.qc-loop-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.loop-steps-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.loop-step-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 8px;
  align-items: flex-start;
}

.item-title {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.item-code {
  font-size: var(--aj-fs-body);
  font-weight: 600;
  color: var(--aj-ink);
}

.sub-line {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

.empty-block {
  padding: 20px;
  text-align: center;
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-3);
}

.cs-empty-state {
  padding: 48px 28px;
  text-align: center;
}

.cs-empty-state__title {
  font-size: var(--aj-fs-card);
  font-weight: 600;
  color: var(--aj-ink);
  margin-bottom: 8px;
}

.cs-empty-state__desc {
  margin: 0 auto;
  max-width: 560px;
  font-size: var(--aj-fs-body);
  color: var(--aj-ink-2);
  line-height: 1.7;
}

@media (max-width: 1080px) {
  .cs-workspace {
    grid-template-columns: 1fr;
  }
  .snippet-grid,
  .loop-steps-grid {
    grid-template-columns: 1fr;
  }
}
</style>
