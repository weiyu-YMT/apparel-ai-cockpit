<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { Check, CopyDocument, Picture, Search, Timer, WarningFilled } from '@element-plus/icons-vue'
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
import CsModeBWorkbench from '@/components/CsModeBWorkbench.vue'
import { useAuthStore } from '@/stores/authStore'

const RECENT_STORAGE_KEY = 'apparel_cockpit_cs_recent_spus'
const MAX_RECENT_ITEMS = 8

interface RecentSpuEntry {
  spu_code: string
  spu_name: string
}

const route = useRoute()
const authStore = useAuthStore()

const activeMode = ref<'modeA' | 'modeB'>('modeA')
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
  columns: string[]
  rows: Array<Record<string, string>>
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
      const columns = Array.from(colSet)
      const rows = raw.rows.map((item) => {
        const obj = (item && typeof item === 'object' ? item : {}) as Record<string, unknown>
        const row: Record<string, string> = {}
        for (const col of columns) {
          const cell = obj[col]
          row[col] = cell === null || cell === undefined ? '-' : String(cell)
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
    const columns = ['尺码', ...Array.from(colSet)]
    const rows = entries.map(([sizeKey, val]) => {
      const obj = (val && typeof val === 'object' ? val : {}) as Record<string, unknown>
      const row: Record<string, string> = { 尺码: sizeKey }
      for (const col of colSet) {
        const cell = obj[col]
        row[col] = cell === null || cell === undefined ? '-' : String(cell)
      }
      return row
    })
    return { columns, rows }
  }

  return {
    columns: ['规格项', '参数值'],
    rows: entries.map(([k, v]) => ({
      规格项: k,
      参数值: v === null || v === undefined ? '-' : typeof v === 'object' ? JSON.stringify(v) : String(v),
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
    queryError.value = '请输入货号 (SPU)、SKU 编码、平台商品 ID 或商品简称'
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
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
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

function stockStatusTagType(status: CsStockStatus | string): 'success' | 'warning' | 'danger' {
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
      return '平台链接 ID 命中'
    default:
      return '关键词智能匹配'
  }
}

onMounted(() => {
  const initialMode = typeof route.query.mode === 'string' ? route.query.mode.trim() : ''
  const initialSpu = typeof route.query.spu_code === 'string' ? route.query.spu_code.trim() : ''

  if (initialMode === 'qa' || initialMode === 'scripts' || initialMode === 'defects') {
    activeMode.value = 'modeB'
    modeBSubTab.value = initialMode
    modeBSpuCode.value = initialSpu
    return
  }
  if (initialMode === 'modeB') {
    activeMode.value = 'modeB'
    modeBSpuCode.value = initialSpu
    return
  }
  // 非一线客服且无 Mode A 权限的角色（如仅持品控/话术审批权限）自动落位 Mode B
  if (authStore.user && !authStore.hasPerm('cs:assistant:use')) {
    activeMode.value = 'modeB'
    if (authStore.hasPerm('cs:qc_defect:warehouse_sign') || authStore.hasPerm('cs:qc_defect:import')) {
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
  <section class="cs-page" data-testid="cs-assistant-view">
    <div class="cs-hero">
      <div>
        <div class="cs-hero__title-row">
          <h1 class="cs-hero__title">一线客服款号参数秒查与标准话术助手</h1>
          <el-tag size="small" type="primary" effect="plain">PAGE-014 · API-032 V1.0</el-tag>
        </div>
        <p class="cs-hero__subtitle">
          输入货号、SKU、平台商品 ID 或商品简称秒级展示吊牌成分、实测尺码表、洗护说明、实时可售库存与已审核标准话术（仅含公开接待参数）
        </p>
      </div>

      <div class="cs-hero__right">
        <el-radio-group
          v-model="activeMode"
          size="small"
          data-testid="cs-mode-switcher"
        >
          <el-radio-button value="modeA">Mode A 一线秒查</el-radio-button>
          <el-radio-button value="modeB">Mode B 话术协同与品控双闭环</el-radio-button>
        </el-radio-group>

        <div v-if="activeMode === 'modeA' && lastResponse" class="cs-perf-pills" data-testid="cs-latency-badge">
          <el-tag size="small" type="success" effect="light">
            <el-icon><Timer /></el-icon>
            <span> {{ lastResponse.query_ms }} ms</span>
          </el-tag>
          <el-tag
            size="small"
            :type="lastResponse.cache_hit ? 'primary' : 'info'"
            effect="plain"
          >
            {{ lastResponse.cache_hit ? 'Redis 热点缓存命中' : '实时聚合查询' }}
          </el-tag>
          <el-tag size="small" type="info" effect="plain">
            {{ matchedByLabel(lastResponse.matched_by) }}
          </el-tag>
        </div>
      </div>
    </div>

    <CsModeBWorkbench
      v-if="activeMode === 'modeB'"
      :initial-sub-tab="modeBSubTab"
      :initial-spu-code="modeBSpuCode"
    />

    <div v-else class="cs-workspace">
      <!-- 左栏：秒查搜索、渠道聚焦、最近查款与候选列表 -->
      <aside class="cs-left-col">
        <el-card shadow="never" class="cs-card">
          <div class="cs-search-block">
            <label class="block-label" for="cs-search-box">款号 / SKU / 简称快速检索</label>
            <div class="search-input-row">
              <input
                id="cs-search-box"
                v-model="searchKeyword"
                type="text"
                class="cs-search-input"
                placeholder="输入 SPU、SKU、平台ID 或简称后回车"
                data-testid="cs-search-input"
                @input="handleKeywordInput"
                @keyup.enter="handleLookupEnter"
              />
              <el-button
                type="primary"
                size="small"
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
            <span class="block-label">当前接待渠道高亮</span>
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
                {{ opt.label }}
              </button>
            </div>
          </div>

          <!-- 最近查询历史快捷切换 -->
          <div v-if="recentSpus.length > 0" class="recent-block">
            <span class="block-label">最近查款记录</span>
            <div class="recent-pills">
              <button
                v-for="item in recentSpus"
                :key="item.spu_code"
                type="button"
                class="recent-pill"
                :class="{ 'is-active': card?.spu_code === item.spu_code }"
                @click="handleSelectSpuCode(item.spu_code)"
              >
                <span class="mono">{{ item.spu_code }}</span>
              </button>
            </div>
          </div>

          <!-- 候选款列表 -->
          <div class="candidate-block">
            <div class="candidate-block__head">
              <span class="block-label">候选商品 ({{ candidates.length }})</span>
              <span v-if="searchingCandidates" class="searching-hint">检索中...</span>
            </div>

            <div v-if="candidates.length === 0" class="candidate-empty">
              输入款号或关键词后将实时联想候选商品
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
                  <span class="mono fw-bold">{{ cand.spu_code }}</span>
                  <el-tag
                    size="small"
                    :type="cand.has_stock ? 'success' : 'danger'"
                    effect="light"
                  >
                    {{ cand.has_stock ? `可售 ${clampNonNegative(cand.total_sellable_qty)}` : '无现货' }}
                  </el-tag>
                </div>
                <div class="candidate-item__name">{{ cand.spu_name }}</div>
                <div class="candidate-item__meta">
                  <span>{{ cand.category_path }}</span>
                  <span>· {{ cand.default_ship_window }} 发货</span>
                </div>
              </button>
            </div>
          </div>
        </el-card>

        <!-- V1.2 DEV-031 以图搜款预留规划卡（无伪造交互） -->
        <el-card shadow="never" class="cs-card v12-slot-card">
          <div class="v12-slot">
            <el-icon class="v12-slot__icon"><Picture /></el-icon>
            <div>
              <div class="v12-slot__title">
                局部细节 Ctrl+V 以图搜款
                <el-tag size="small" type="info" effect="plain">V1.2 · DEV-031 规划位</el-tag>
              </div>
              <p class="v12-slot__desc">
                V1.2 将接入 pgvector 视觉特征索引，支持粘贴领口/袖口截图 3 秒召回 TOP5 相似款并联动右侧参数卡。
              </p>
            </div>
          </div>
        </el-card>
      </aside>

      <!-- 右栏：一屏通参数卡与一键复制话术面板 -->
      <div class="cs-right-col">
        <el-alert
          v-if="queryError"
          type="error"
          show-icon
          :closable="false"
          :title="queryError"
          data-testid="cs-query-error"
        />

        <el-skeleton :loading="loadingCard" animated :rows="10">
          <template v-if="card">
            <!-- 1. SPU 核心概览卡 -->
            <el-card shadow="never" class="cs-card" data-testid="cs-spu-param-card">
              <div class="card-header">
                <div>
                  <div class="card-header__code-row">
                    <span class="mono card-spu-code">{{ card.spu_code }}</span>
                    <el-tag
                      size="small"
                      :type="card.compliance_verified ? 'success' : 'warning'"
                      effect="light"
                    >
                      {{ card.compliance_verified ? '合规洗唛已核验' : '待核验' }}
                    </el-tag>
                    <el-tag size="small" type="primary" effect="plain">
                      {{ card.safety_category_label || `${card.safety_category}类` }}
                    </el-tag>
                    <el-tag size="small" type="info" effect="plain">
                      {{ card.exec_standard || '执行标准待补' }}
                    </el-tag>
                    <el-tag
                      v-if="card.promotion_paused"
                      size="small"
                      type="danger"
                      effect="dark"
                    >
                      暂停推广/直播
                    </el-tag>
                  </div>
                  <h2 class="card-title">{{ card.standard_title || card.spu_name }}</h2>
                  <div class="card-sub-meta">
                    <span>款名：{{ card.spu_name }}</span>
                    <span>· 品类：{{ card.category_path }}</span>
                    <span>· 贴身属性：{{ card.skin_contact_label }}</span>
                    <span>· 产地：{{ card.origin_label }}</span>
                    <span>· 发货时效：<strong>{{ card.ship_window_desc }}</strong></span>
                  </div>
                </div>

                <div class="card-price-box">
                  <div class="price-line">
                    <span class="price-label">日常售卖价</span>
                    <strong class="price-daily">
                      ¥{{ card.price_range.daily_min ?? '-' }}
                      <template v-if="card.price_range.daily_max && card.price_range.daily_max !== card.price_range.daily_min">
                        ~ ¥{{ card.price_range.daily_max }}
                      </template>
                    </strong>
                  </div>
                  <div class="price-line">
                    <span class="price-label">吊牌原价</span>
                    <span class="price-tag">¥{{ card.price_range.tag_min ?? '-' }}</span>
                  </div>
                  <div class="price-line">
                    <span class="price-label">全渠道可售</span>
                    <strong class="stock-total">{{ clampNonNegative(card.total_sellable_qty) }} 件</strong>
                  </div>
                </div>
              </div>
            </el-card>

            <!-- 2. 四大高频咨询场景一键复制快捷话术 -->
            <el-card shadow="never" class="cs-card" data-testid="cs-quick-snippets">
              <template #header>
                <div class="section-head">
                  <span>四大高频咨询一键复制答复（REQ-055）</span>
                  <span class="section-hint">点击按钮立即写入剪贴板，可直接粘贴回复客户</span>
                </div>
              </template>

              <div class="snippet-grid">
                <div
                  v-for="snippet in card.quick_reply_snippets"
                  :key="snippet.scenario_code"
                  class="snippet-card"
                  :class="{ 'is-unready': !snippet.ready }"
                  :data-testid="`quick-snippet-${snippet.scenario_code}`"
                >
                  <div class="snippet-card__head">
                    <strong>{{ snippet.scenario_label }}</strong>
                    <el-button
                      size="small"
                      :type="copiedKey === `snippet:${snippet.scenario_code}` ? 'success' : 'primary'"
                      plain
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
            </el-card>

            <!-- 3. 吊牌成分 + 实测尺码表 + 洗护与卖点 -->
            <el-row :gutter="14" class="info-row">
              <el-col :xs="24" :lg="12">
                <el-card shadow="never" class="cs-card full-h">
                  <template #header>
                    <div class="section-head">
                      <span>吊牌面料成分与洗护卖点</span>
                    </div>
                  </template>

                  <div class="detail-group">
                    <div class="detail-subtitle">权威吊牌成分摘要</div>
                    <div class="composition-summary" data-testid="cs-composition-summary">
                      {{ card.fabric_composition_summary || '暂无成分摘要' }}
                    </div>

                    <div v-if="card.fabric_composition_json.length > 0" class="part-chips">
                      <div
                        v-for="(part, idx) in card.fabric_composition_json"
                        :key="idx"
                        class="part-chip"
                      >
                        <strong>{{ String(part.part ?? '面料') }}：</strong>
                        <span>{{ formatPartFibers(part) }}</span>
                      </div>
                    </div>

                    <div class="detail-subtitle mt-10">洗护保养说明</div>
                    <div class="wash-care-box" data-testid="cs-wash-care">
                      {{ card.wash_care_instructions || '请参考水洗唛常规轻柔护理' }}
                    </div>

                    <div v-if="card.selling_points.length > 0" class="selling-points">
                      <el-tag
                        v-for="pt in card.selling_points"
                        :key="pt"
                        size="small"
                        type="success"
                        effect="plain"
                      >
                        {{ pt }}
                      </el-tag>
                    </div>

                    <div
                      v-if="card.missing_experience_fields.length > 0"
                      class="missing-exp-box"
                      data-testid="cs-missing-exp-box"
                    >
                      <el-icon><WarningFilled /></el-icon>
                      <span>
                        以下试穿体感信息待补充（{{ card.missing_experience_fields.join('、') }}），后续版本支持一键向商品专员发起协同提问。
                      </span>
                    </div>
                  </div>
                </el-card>
              </el-col>

              <el-col :xs="24" :lg="12">
                <el-card shadow="never" class="cs-card full-h">
                  <template #header>
                    <div class="section-head">
                      <span>实测尺码表与可选色码</span>
                      <span class="section-hint">
                        颜色：{{ card.available_colors.join('/') || '-' }} · 尺码：{{ card.available_sizes.join('/') || '-' }}
                      </span>
                    </div>
                  </template>

                  <div
                    v-if="normalizedSizeTable.rows.length > 0"
                    class="size-table-wrap"
                    data-testid="cs-size-table"
                  >
                    <table class="size-table">
                      <thead>
                        <tr>
                          <th v-for="col in normalizedSizeTable.columns" :key="col">{{ col }}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(row, rIdx) in normalizedSizeTable.rows" :key="rIdx">
                          <td v-for="col in normalizedSizeTable.columns" :key="col">
                            {{ row[col] }}
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                  <div v-else class="empty-block">该款暂未录入结构化尺码表</div>
                </el-card>
              </el-col>
            </el-row>

            <!-- 4. SKU 颜色/尺码与四渠道实时可售库存矩阵 -->
            <el-card shadow="never" class="cs-card" data-testid="cs-sku-stock-card">
              <template #header>
                <div class="section-head">
                  <span>SKU 颜色尺码与四渠道实时可售库存</span>
                  <div class="channel-totals">
                    <span
                      v-for="ch in (['DOUYIN', 'TMALL', 'WECHAT_VIDEO', 'XIAOHONGSHU'] as const)"
                      :key="ch"
                      class="ch-total-pill"
                      :class="{ 'is-focused': focusChannel === ch }"
                    >
                      {{ CS_CHANNEL_LABELS[ch] }}：{{ clampNonNegative(card.channel_totals[ch]) }}
                    </span>
                  </div>
                </div>
              </template>

              <el-table :data="card.skus" border stripe size="small" style="width: 100%">
                <el-table-column prop="sku_code" label="SKU 编码" width="175" />
                <el-table-column prop="color_name" label="颜色" width="90" />
                <el-table-column prop="size_code" label="尺码" width="68" align="center" />
                <el-table-column prop="tag_orig_price" label="吊牌价" width="92" align="right" />
                <el-table-column label="日常售卖价 / 福利活动价" min-width="155">
                  <template #default="{ row }">
                    <div class="sku-price-cell">
                      <strong>¥{{ row.daily_sell_price }}</strong>
                      <el-tag
                        v-if="row.welfare_active && row.welfare_price"
                        size="small"
                        type="danger"
                        effect="light"
                      >
                        福利价 ¥{{ row.welfare_price }}
                      </el-tag>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="抖/猫/视/红可售" min-width="180">
                  <template #default="{ row }">
                    <div class="sku-ch-stock">
                      <span>抖:{{ clampNonNegative(row.channel_sellable?.DOUYIN) }}</span>
                      <span>猫:{{ clampNonNegative(row.channel_sellable?.TMALL) }}</span>
                      <span>视:{{ clampNonNegative(row.channel_sellable?.WECHAT_VIDEO) }}</span>
                      <span>红:{{ clampNonNegative(row.channel_sellable?.XIAOHONGSHU) }}</span>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="库存状态" width="110" align="center">
                  <template #default="{ row }">
                    <el-tag size="small" :type="stockStatusTagType(row.stock_status)">
                      {{ stockStatusLabel(row.stock_status) }} ({{ clampNonNegative(row.total_sellable_qty) }})
                    </el-tag>
                  </template>
                </el-table-column>
              </el-table>
            </el-card>

            <!-- 5. 已审核标准应答话术与商品专业 QA（仅展示 APPROVED） -->
            <el-card shadow="never" class="cs-card" data-testid="cs-approved-scripts-card">
              <template #header>
                <div class="section-head">
                  <span>已审核标准话术与商品专业问答（仅展示 APPROVED 生效条目）</span>
                  <div class="scripts-toolbar">
                    <el-checkbox
                      v-model="includeGeneralScripts"
                      size="small"
                      @change="handleToggleGeneralScripts"
                    >
                      包含全店通用话术
                    </el-checkbox>
                    <el-input
                      v-model="scriptFilterKeyword"
                      clearable
                      size="small"
                      placeholder="筛选话术主题或正文"
                      style="width: 185px"
                    />
                  </div>
                </div>
              </template>

              <div v-if="filteredScripts.length === 0" class="empty-block">
                当前款号暂无已审核发布的标准应答话术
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
                      <el-tag
                        size="small"
                        :type="item.scope === 'SPU_SPECIFIC' ? 'primary' : 'info'"
                      >
                        {{ item.scope === 'SPU_SPECIFIC' ? '本款专属' : '全店通用' }}
                      </el-tag>
                      <el-tag size="small" type="success" effect="plain">
                        {{ item.entry_type === 'PRODUCT_QA' ? '商品专业 QA' : '标准客诉话术' }}
                      </el-tag>
                      <strong class="script-theme">{{ item.issue_theme_tag }}</strong>
                    </div>

                    <el-button
                      size="small"
                      :type="copiedKey === `script:${item.id}` ? 'success' : 'primary'"
                      plain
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
            </el-card>
          </template>

          <el-card v-else shadow="never" class="cs-card cs-empty-state">
            <div class="cs-empty-state__title">欢迎使用一线客服款号参数秒查助手</div>
            <p class="cs-empty-state__desc">
              请在左侧输入框录入货号（如 <code>SPU-2026AW-088</code>）、SKU 编码、平台商品 ID 或商品简称后按回车，系统将在 500ms 内完整呈现吊牌成分、实测尺码、洗护说明、实时可售库存与一键复制标准话术。
            </p>
          </el-card>
        </el-skeleton>
      </div>
    </div>
  </section>
</template>

<style scoped>
.cs-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.cs-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.cs-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.cs-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.cs-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.cs-hero__right {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 8px;
}

.cs-perf-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cs-workspace {
  display: grid;
  grid-template-columns: 330px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.cs-left-col,
.cs-right-col {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.cs-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.full-h {
  height: 100%;
}

.cs-search-block,
.channel-block,
.recent-block,
.candidate-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.channel-block,
.recent-block,
.candidate-block {
  margin-top: 14px;
}

.block-label {
  font-size: 12px;
  font-weight: 700;
  color: #475569;
}

.search-input-row {
  display: flex;
  gap: 6px;
}

.cs-search-input {
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 10px;
  border: 1px solid #cbd5e1;
  border-radius: 6px;
  font-size: 13px;
  color: #0f172a;
}

.cs-search-input:focus {
  outline: none;
  border-color: #2563eb;
}

.channel-pills,
.recent-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.channel-pill,
.recent-pill {
  border: 1px solid #e2e8f0;
  background-color: #f8fafc;
  color: #475569;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.channel-pill.is-active,
.recent-pill.is-active {
  background-color: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
}

.candidate-block__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.searching-hint {
  font-size: 11px;
  color: #2563eb;
}

.candidate-empty {
  padding: 14px;
  text-align: center;
  font-size: 12px;
  color: #94a3b8;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
}

.candidate-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 340px;
  overflow-y: auto;
}

.candidate-item {
  width: 100%;
  text-align: left;
  border: 1px solid #e2e8f0;
  background-color: #f8fafc;
  border-radius: 8px;
  padding: 10px;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: border-color 0.15s ease;
}

.candidate-item:hover,
.candidate-item.is-active {
  border-color: #2563eb;
  background-color: #eff6ff;
}

.candidate-item__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.candidate-item__name {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.candidate-item__meta {
  font-size: 11px;
  color: #64748b;
}

.v12-slot-card {
  background-color: #f8fafc;
  border-style: dashed;
}

.v12-slot {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

.v12-slot__icon {
  font-size: 22px;
  color: #64748b;
  flex-shrink: 0;
  margin-top: 2px;
}

.v12-slot__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  color: #334155;
  flex-wrap: wrap;
}

.v12-slot__desc {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
}

.card-header {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.card-header__code-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.card-spu-code {
  font-size: 16px;
  font-weight: 700;
  color: #1d4ed8;
}

.card-title {
  margin: 8px 0 4px;
  font-size: 17px;
  font-weight: 700;
  color: #0f172a;
}

.card-sub-meta {
  font-size: 12px;
  color: #475569;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.card-price-box {
  min-width: 190px;
  padding: 10px 14px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.price-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 12px;
}

.price-label {
  color: #64748b;
}

.price-daily {
  font-size: 15px;
  color: #dc2626;
}

.price-tag {
  color: #64748b;
  text-decoration: line-through;
}

.stock-total {
  color: #15803d;
}

.section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
}

.section-hint {
  font-size: 12px;
  font-weight: 400;
  color: #64748b;
}

.snippet-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 10px;
}

.snippet-card {
  padding: 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.snippet-card.is-unready {
  background-color: #fffbeb;
  border-color: #fde68a;
}

.snippet-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}

.snippet-card__text {
  margin: 0;
  font-size: 12px;
  color: #334155;
  line-height: 1.6;
  white-space: pre-wrap;
}

.info-row {
  row-gap: 14px;
}

.detail-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.detail-subtitle {
  font-size: 12px;
  font-weight: 700;
  color: #475569;
}

.composition-summary {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #eff6ff;
  border: 1px solid #bfdbfe;
  font-size: 13px;
  font-weight: 600;
  color: #1e3a8a;
}

.part-chips {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.part-chip {
  font-size: 12px;
  color: #334155;
  padding: 4px 8px;
  border-radius: 6px;
  background-color: #f8fafc;
}

.wash-care-box {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12px;
  color: #1e293b;
  line-height: 1.6;
}

.selling-points {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.missing-exp-box {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background-color: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
  font-size: 12px;
  line-height: 1.5;
}

.size-table-wrap {
  overflow-x: auto;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.size-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.size-table th {
  background-color: #f8fafc;
  color: #334155;
  padding: 8px 10px;
  text-align: left;
  border-bottom: 1px solid #e2e8f0;
}

.size-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #f1f5f9;
  color: #1e293b;
}

.channel-totals {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.ch-total-pill {
  font-size: 12px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background-color: #f1f5f9;
  color: #475569;
}

.ch-total-pill.is-focused {
  background-color: #dbeafe;
  color: #1d4ed8;
}

.sku-price-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sku-ch-stock {
  display: flex;
  gap: 8px;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.scripts-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.script-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.script-item {
  padding: 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background-color: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 8px;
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
  gap: 6px;
  flex-wrap: wrap;
}

.script-theme {
  font-size: 13px;
  color: #0f172a;
}

.script-item__text {
  margin: 0;
  font-size: 13px;
  color: #1e293b;
  line-height: 1.6;
  white-space: pre-wrap;
}

.empty-block {
  padding: 20px;
  text-align: center;
  font-size: 12px;
  color: #64748b;
}

.cs-empty-state {
  padding: 36px 24px;
  text-align: center;
}

.cs-empty-state__title {
  font-size: 16px;
  font-weight: 700;
  color: #0f172a;
  margin-bottom: 8px;
}

.cs-empty-state__desc {
  margin: 0 auto;
  max-width: 560px;
  font-size: 13px;
  color: #64748b;
  line-height: 1.7;
}

.mt-10 {
  margin-top: 8px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.fw-bold {
  font-weight: 700;
}

@media (max-width: 960px) {
  .cs-workspace {
    grid-template-columns: 1fr;
  }
}
</style>
