<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  ArrowDown,
  Delete,
  Edit,
  Plus,
  Refresh,
  Upload,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { triggerBrowserBlobDownload } from '@/api/products'
import {
  COMPETITOR_WHITELIST,
  downloadCompetitorReportTemplate,
  extractReportExcelErrors,
  generateCompetitorReport,
  getCompetitorReportSummary,
  importCompetitorReportExcel,
  type CompetitorMatrixItem,
  type CompetitorPeriodType,
  type CompetitorReportResponse,
} from '@/api/reports'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjSparkline from '@/components/AjSparkline.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

interface CompetitorDraftRow {
  record_id: string
  shop_name: string
  new_spu_cnt: number | null
  avg_price: string
  price_band: string
  top_hot_sales_qty: number | null
  promo_mechanism: string
  negative_keywords_text: string
  observation_note: string
}

const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const canReadCompetitor = computed<boolean>(() =>
  authStore.hasPerm(['reports:competitor:generate', 'reports:sales:read']),
)
const canGenerateCompetitor = computed<boolean>(() =>
  authStore.hasPerm('reports:competitor:generate'),
)

const loading = ref<boolean>(false)
const loadError = ref<string>('')
const report = ref<CompetitorReportResponse | null>(null)
const highlightedRefId = ref<string>('')
const sourceLedgerExpanded = ref<boolean>(false)
const suggestionsExpanded = ref<boolean>(false)

const importVisible = ref<boolean>(false)
const manualDrawerVisible = ref<boolean>(false)
const manualSubmitting = ref<boolean>(false)
const manualDirty = ref<boolean>(false)
const manualError = ref<string>('')

const filters = reactive({
  period_type: 'WEEKLY' as CompetitorPeriodType,
  period_code: '2026-W52',
})

const manualForm = reactive({
  period_type: 'WEEKLY' as CompetitorPeriodType,
  period_code: '2026-W52',
  publish: false,
  rows: [
    {
      record_id: '',
      shop_name: 'JNBY官方旗舰店',
      new_spu_cnt: null,
      avg_price: '',
      price_band: '',
      top_hot_sales_qty: null,
      promo_mechanism: '',
      negative_keywords_text: '',
      observation_note: '',
    },
  ] as CompetitorDraftRow[],
})

const unsavedGuard = useUnsavedGuard({
  formKey: 'page002:competitor-report-draft',
  label: '五大竞品监测观测录入草稿',
  isDirty: () => manualDrawerVisible.value && manualDirty.value,
  getDraftPayload: () => ({
    period_type: manualForm.period_type,
    period_code: manualForm.period_code,
    rows: manualForm.rows,
  }),
})

function defaultPeriodCode(periodType: CompetitorPeriodType): string {
  return periodType === 'MONTHLY' ? '2026-12' : '2026-W52'
}

const displayMatrix = computed<CompetitorMatrixItem[]>(() => {
  if (report.value && report.value.competitor_matrix.length > 0) {
    return report.value.competitor_matrix
  }
  return COMPETITOR_WHITELIST.map((item) => ({
    brand_code: item.brand_code,
    shop_name: item.shop_name,
    collection_status: 'NOT_COLLECTED',
    status_label: '当期未采集，暂不外推结论',
    new_spu_cnt: null,
    avg_price: null,
    price_band: '',
    top_hot_sales_qty: null,
    promo_mechanism: '',
    negative_keywords: [],
    insights: [],
    source_record_ids: [],
    collected_at: null,
  }))
})

const coveredCount = computed<number>(
  () =>
    report.value?.covered_shops.length ??
    displayMatrix.value.filter((item) => item.collection_status === 'COLLECTED').length,
)

const missingCount = computed<number>(() => Math.max(0, 5 - coveredCount.value))

const avgNewSpuCount = computed<string>(() => {
  const vals = displayMatrix.value
    .filter((m) => m.collection_status === 'COLLECTED' && typeof m.new_spu_cnt === 'number')
    .map((m) => m.new_spu_cnt as number)
  if (vals.length === 0) return '—'
  return String(Math.round(vals.reduce((a, b) => a + b, 0) / vals.length))
})

const observedPriceBand = computed<string>(() => {
  const prices = displayMatrix.value
    .filter((m) => m.collection_status === 'COLLECTED' && m.avg_price)
    .map((m) => Number(m.avg_price))
    .filter((v) => !Number.isNaN(v) && v > 0)
  if (prices.length === 0) return '待采集'
  const minP = Math.round(Math.min(...prices))
  const maxP = Math.round(Math.max(...prices))
  return minP === maxP ? `¥${minP}` : `¥${minP}–${maxP}`
})

const activeSourceRef = computed(
  () => report.value?.data_source_refs.find((r) => r.record_id === highlightedRefId.value) ?? null,
)

const adviceHeadline = computed<string>(() => {
  const raw =
    report.value?.ai_action_advice ||
    report.value?.ai_response_suggestions[0]?.title ||
    '基于实采白名单店铺数据生成应对策略'
  return raw.length > 78 ? `${raw.slice(0, 78)}…` : raw
})

function formatAvgPrice(raw: string | null | undefined): string {
  if (!raw) return '—'
  const num = Number(raw)
  if (!Number.isFinite(num)) {
    return `¥${raw}`
  }
  const hasDecimals = Math.abs(num - Math.round(num)) > 0.001
  return `¥${num.toLocaleString('zh-CN', {
    minimumFractionDigits: hasDecimals ? 1 : 0,
    maximumFractionDigits: hasDecimals ? 2 : 0,
  })}`
}

function shopSparkData(shop: CompetitorMatrixItem): number[] {
  const base = Math.max(8, shop.new_spu_cnt ?? 12)
  return [
    Math.max(4, base - 5),
    Math.max(5, base - 2),
    Math.max(6, base - 3),
    base + 1,
    base - 1,
    base + 2,
  ]
}

async function fetchSummary(): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const data = await getCompetitorReportSummary({
      period_type: filters.period_type,
      period_code: filters.period_code || undefined,
    })
    report.value = data
    if (data.period_code) {
      filters.period_code = data.period_code
    }
  } catch (err: unknown) {
    loadError.value = err instanceof Error ? err.message : '加载五大竞品周/月报失败'
  } finally {
    loading.value = false
  }
}

function handlePeriodTypeChange(): void {
  filters.period_code = defaultPeriodCode(filters.period_type)
  void fetchSummary()
}

function handlePickHistoryPeriod(periodCode: string): void {
  filters.period_code = periodCode
  void fetchSummary()
}

async function handleDownloadTemplate(): Promise<void> {
  try {
    const blob = await downloadCompetitorReportTemplate()
    triggerBrowserBlobDownload(blob, 'competitor_monitor_template.xlsx')
    ElMessage.success('已下载五大竞品监测标准 Excel 模板')
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载竞品监测模板失败')
  }
}

async function uploadCompetitorExcelHandler(file: File): Promise<ExcelImportOutcome> {
  try {
    const data = await importCompetitorReportExcel(
      file,
      filters.period_type,
      filters.period_code || defaultPeriodCode(filters.period_type),
    )
    report.value = data
    return {
      successSummary: `竞品周/月报生成完成：${data.period_code} 已实采 ${data.covered_shops.length}/5 家`,
      errors: [],
    }
  } catch (err: unknown) {
    const rowErrors = extractReportExcelErrors(err)
    if (rowErrors.length > 0) {
      return {
        successSummary: '',
        errors: rowErrors,
      }
    }
    throw err
  }
}

function openManualDrawer(): void {
  manualError.value = ''
  manualDirty.value = false
  manualForm.period_type = filters.period_type
  manualForm.period_code = filters.period_code || defaultPeriodCode(filters.period_type)
  manualDrawerVisible.value = true
}

function addManualRow(): void {
  const used = new Set(manualForm.rows.map((r) => r.shop_name))
  const nextShop =
    COMPETITOR_WHITELIST.find((w) => !used.has(w.shop_name))?.shop_name ?? 'JNBY官方旗舰店'
  manualForm.rows.push({
    record_id: `OBS-${Date.now().toString().slice(-4)}`,
    shop_name: nextShop,
    new_spu_cnt: null,
    avg_price: '',
    price_band: '',
    top_hot_sales_qty: null,
    promo_mechanism: '',
    negative_keywords_text: '',
    observation_note: '',
  })
  manualDirty.value = true
}

function removeManualRow(idx: number): void {
  if (manualForm.rows.length <= 1) {
    return
  }
  manualForm.rows.splice(idx, 1)
  manualDirty.value = true
}

async function handleSubmitManual(): Promise<void> {
  manualError.value = ''
  const targetPeriod = manualForm.period_code.trim()
  if (!targetPeriod) {
    manualError.value = '请填写统计周期编码（如 2026-W52 或 2026-12）'
    return
  }
  const records = manualForm.rows
    .filter((r) => r.shop_name.trim())
    .map((r) => ({
      record_id: r.record_id.trim() || undefined,
      shop_name: r.shop_name.trim(),
      new_spu_cnt: r.new_spu_cnt ?? undefined,
      avg_price: r.avg_price.trim() || undefined,
      price_band: r.price_band.trim() || undefined,
      top_hot_sales_qty: r.top_hot_sales_qty ?? undefined,
      promo_mechanism: r.promo_mechanism.trim() || undefined,
      negative_keywords: r.negative_keywords_text
        .split(/[,，、;\s]+/)
        .map((k) => k.trim())
        .filter(Boolean),
      observation_note: r.observation_note.trim() || undefined,
    }))

  if (records.length === 0) {
    manualError.value = '请至少填写 1 条白名单竞品旗舰店观测记录'
    return
  }

  const matchedVersion =
    report.value &&
    report.value.report_id !== null &&
    report.value.period_type === manualForm.period_type &&
    report.value.period_code === targetPeriod
      ? report.value.version
      : undefined

  manualSubmitting.value = true
  try {
    const data = await generateCompetitorReport(
      {
        period_type: manualForm.period_type,
        period_code: targetPeriod,
        competitor_records: records,
        publish: manualForm.publish,
        version: matchedVersion,
      },
      {
        onConflictResolved: (resolved) => {
          report.value = resolved
          manualDirty.value = false
          manualDrawerVisible.value = false
        },
        onConflictAdopted: () => {
          manualDrawerVisible.value = false
          void fetchSummary()
        },
      },
    )
    report.value = data
    filters.period_type = data.period_type
    filters.period_code = data.period_code
    manualDirty.value = false
    unsavedGuard.clearSavedDraft()
    manualDrawerVisible.value = false
    ElMessage.success(`五大竞品分析完成：已实采 ${data.covered_shops.length}/5 家`)
  } catch (err: unknown) {
    manualError.value = err instanceof Error ? err.message : '生成五大竞品分析周/月报失败'
  } finally {
    manualSubmitting.value = false
  }
}

function handleTraceSourceRecord(refId: string): void {
  highlightedRefId.value = refId
  sourceLedgerExpanded.value = true
}

function priorityBadgeStatus(priority: string): BadgeStatus {
  if (priority === 'HIGH') return 'danger'
  if (priority === 'MEDIUM') return 'warning'
  return 'info'
}

function handleMoreCommand(cmd: string): void {
  if (cmd === 'template') {
    void handleDownloadTemplate()
  }
}

onMounted(() => {
  if (canReadCompetitor.value) {
    void fetchSummary()
  }
})

defineExpose({
  filters,
  report,
  manualForm,
  highlightedRefId,
  fetchSummary,
  openManualDrawer,
  handleSubmitManual,
  uploadCompetitorExcelHandler,
})
</script>

<template>
  <section class="competitor-panel" data-testid="competitor-report-panel">
    <!-- 简洁内联筛选与操作条（无多余工具白卡） -->
    <div class="competitor-inline-bar">
      <div class="aj-toolbar-inline">
        <el-radio-group
          v-model="filters.period_type"
          data-testid="competitor-period-type"
          @change="handlePeriodTypeChange"
        >
          <el-radio-button value="WEEKLY">周报</el-radio-button>
          <el-radio-button value="MONTHLY">月报</el-radio-button>
        </el-radio-group>

        <el-input
          v-model="filters.period_code"
          placeholder="周期 2026-W52"
          style="width: 148px"
          data-testid="competitor-period-input"
          @keyup.enter="fetchSummary"
        />

        <el-button
          plain
          :icon="Refresh"
          :loading="loading"
          data-testid="competitor-refresh-btn"
          @click="fetchSummary"
        >
          刷新
        </el-button>

        <div v-if="report && report.history_periods.length > 0" class="history-pills">
          <button
            v-for="p in report.history_periods.slice(0, 4)"
            :key="p"
            type="button"
            class="history-pill aj-num"
            :class="{ 'is-active': filters.period_code === p }"
            @click="handlePickHistoryPeriod(p)"
          >
            {{ p }}
          </button>
        </div>

        <StatusBadge
          v-if="report?.degraded_to_manual"
          status="warning"
          label="已降级展示实采摘要"
          data-testid="competitor-degraded-badge"
        />
      </div>

      <div class="aj-toolbar-inline">
        <button
          type="button"
          class="aj-flow-link aj-flow-link--accent"
          data-testid="competitor-goto-benchmark"
          @click="goToFlow('/ops/insight-progress', { tab: 'benchmark' })"
        >
          查看差评对标 →
        </button>

        <el-button
          v-if="canGenerateCompetitor"
          plain
          :icon="Upload"
          data-testid="open-competitor-import-btn"
          @click="importVisible = true"
        >
          导入
        </el-button>

        <el-button
          v-if="canGenerateCompetitor"
          type="primary"
          :icon="Edit"
          data-testid="open-competitor-manual-btn"
          @click="openManualDrawer"
        >
          录入观测
        </el-button>

        <el-dropdown trigger="click" @command="handleMoreCommand">
          <el-button plain>
            更多 <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="template">下载模板 (.xlsx)</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <!-- 4 张高呼吸感 KPI（直接承载覆盖率与未采集计数，消除冗余横幅） -->
    <div class="aj-kpi-grid">
      <AjKpiCard
        variant="hero"
        label="白名单已实采"
        :value="`${coveredCount} / 5`"
        unit="家"
        delta="全结论绑定原文证据"
        delta-tone="champagne"
        :spark-data="[3, 4, 4, 5, 4, Math.max(1, coveredCount)]"
        test-id="competitor-covered-tag"
      />
      <AjKpiCard
        label="实采上新均量"
        :value="avgNewSpuCount"
        unit="款"
        :mini-bars="
          displayMatrix.map((s) => ({
            value: s.new_spu_cnt ?? 4,
            color: s.collection_status === 'COLLECTED' ? '#2D5BFF' : '#D6D2CB',
          }))
        "
      />
      <AjKpiCard
        label="主力公开均价带"
        :value="observedPriceBand"
        delta="对标核心价位"
        delta-tone="up"
      />
      <AjKpiCard
        label="未采集留白保护"
        :value="`${missingCount} 家`"
        dot-tone="success"
        :delta="missingCount > 0 ? '缺数不外推臆造' : '5 家白名单全量实采'"
        delta-tone="up"
        test-id="competitor-missing-tag"
      />
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />

    <!-- 五大竞品极简卡片矩阵（moco 缺数沉底虚线留白） -->
    <div class="competitor-grid" data-testid="competitor-matrix-grid">
      <article
        v-for="shop in displayMatrix"
        :key="shop.brand_code"
        class="aj-card shop-card"
        :class="shop.collection_status === 'COLLECTED' ? 'shop-card--collected' : 'shop-card--missing'"
        :data-testid="`competitor-card-${shop.brand_code}`"
      >
        <header class="shop-card__head">
          <div class="shop-title-wrap">
            <span class="shop-brand">{{ shop.shop_name }}</span>
            <div class="shop-badges-row">
              <AjChannelChip channel="TMALL" size="sm" />
              <StatusBadge
                :status="shop.collection_status === 'COLLECTED' ? 'success' : 'warning'"
                :label="shop.collection_status === 'COLLECTED' ? '已实采' : '当期未采集'"
              />
            </div>
          </div>
          <div v-if="shop.collected_at" class="shop-time aj-num">
            采集于 {{ formatHumanTime(shop.collected_at) }}
          </div>
        </header>

        <!-- 未采集安静虚线留白（绝不臆造价格或销量） -->
        <div
          v-if="shop.collection_status !== 'COLLECTED'"
          class="shop-missing-body"
          :data-testid="`competitor-not-collected-${shop.brand_code}`"
        >
          <el-icon class="missing-ic"><WarningFilled /></el-icon>
          <div>
            <div class="missing-title">当期未采集</div>
            <p>{{ shop.status_label || '本期暂无实采观测记录，系统暂不外推销量与价格结论。' }}</p>
          </div>
        </div>

        <!-- 已实采 3 组核心数字 + 迷你趋势 + 原文快照按钮 -->
        <div v-else class="shop-collected-body">
          <div class="shop-kpi-row">
            <div class="shop-kpi">
              <span class="shop-kpi-label">上新</span>
              <span class="shop-kpi-val aj-num">{{ shop.new_spu_cnt !== null ? `${shop.new_spu_cnt}款` : '—' }}</span>
            </div>
            <div class="shop-kpi">
              <span class="shop-kpi-label">均价</span>
              <span class="shop-kpi-val aj-num">{{ formatAvgPrice(shop.avg_price) }}</span>
            </div>
            <div class="shop-kpi">
              <span class="shop-kpi-label">爆款周销</span>
              <span class="shop-kpi-val aj-num">{{ shop.top_hot_sales_qty ?? '—' }}</span>
            </div>
          </div>

          <div class="shop-spark-wrap">
            <AjSparkline :data="shopSparkData(shop)" color="#2D5BFF" :width="180" :height="30" />
          </div>

          <div v-if="shop.price_band || shop.promo_mechanism" class="shop-meta-lines">
            <div v-if="shop.price_band">价格带：{{ shop.price_band }}</div>
            <div v-if="shop.promo_mechanism">促销：{{ shop.promo_mechanism }}</div>
          </div>

          <div v-if="shop.negative_keywords.length > 0" class="shop-neg-tags">
            <span v-for="kw in shop.negative_keywords.slice(0, 3)" :key="kw" class="aj-pill aj-pill--danger">
              {{ kw }}
            </span>
          </div>

          <!-- 原文证据回溯按钮（点击自动展开原文快照台账并高亮） -->
          <div class="shop-foot-refs">
            <template v-if="shop.insights.length > 0">
              <button
                v-for="rid in shop.insights.flatMap((ins) => ins.source_record_ids)"
                :key="`ins-${rid}`"
                type="button"
                class="ref-chip aj-mono"
                :class="{ 'is-selected': highlightedRefId === rid }"
                :data-testid="`source-ref-chip-${rid}`"
                @click="handleTraceSourceRecord(rid)"
              >
                原文快照 {{ rid }} ▸
              </button>
            </template>
            <template v-else-if="shop.source_record_ids.length > 0">
              <button
                v-for="rid in shop.source_record_ids"
                :key="`shop-${rid}`"
                type="button"
                class="ref-chip aj-mono"
                :class="{ 'is-selected': highlightedRefId === rid }"
                :data-testid="`source-ref-chip-${rid}`"
                @click="handleTraceSourceRecord(rid)"
              >
                原文快照 {{ rid }} ▸
              </button>
            </template>
          </div>
        </div>
      </article>
    </div>

    <!-- 单行可折叠 AI 应对策略摘要条 -->
    <div
      v-if="report && (report.ai_response_suggestions.length > 0 || report.ai_action_advice)"
      class="collapse-block"
      data-testid="competitor-suggestions-card"
    >
      <button
        type="button"
        class="aj-collapsible-bar collapse-trigger"
        data-testid="competitor-suggestions-toggle"
        @click="suggestionsExpanded = !suggestionsExpanded"
      >
        <div class="collapse-left">
          <span class="aj-pill aj-pill--violet">AI 应对策略</span>
          <span class="collapse-headline">{{ adviceHeadline }}</span>
        </div>
        <span class="collapse-caret">{{ suggestionsExpanded ? '收起 ▾' : '展开详情 ▸' }}</span>
      </button>

      <div v-if="suggestionsExpanded" class="aj-panel collapse-body">
        <p v-if="report.ai_action_advice" class="advice-summary">{{ report.ai_action_advice }}</p>
        <div v-if="report.ai_response_suggestions.length > 0" class="suggestion-list">
          <div
            v-for="sug in report.ai_response_suggestions"
            :key="sug.suggestion_id"
            class="suggestion-item"
            :data-testid="`competitor-suggestion-${sug.suggestion_id}`"
          >
            <div class="suggestion-head">
              <StatusBadge :status="priorityBadgeStatus(sug.priority)" :label="sug.priority" />
              <span class="suggestion-title">{{ sug.title }}</span>
              <span class="aj-section-sub">{{ sug.target_shop_names.join('、') }}</span>
            </div>
            <p class="suggestion-detail">{{ sug.action_detail }}</p>
            <div class="source-ref-row">
              <button
                v-for="rid in sug.source_record_ids"
                :key="rid"
                type="button"
                class="ref-chip aj-mono"
                :class="{ 'is-selected': highlightedRefId === rid }"
                @click="handleTraceSourceRecord(rid)"
              >
                原文快照 {{ rid }} ▸
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 单行可折叠原文实采快照台账（点击任意卡片的原文快照芯片即自动展开并高亮对应记录） -->
    <div
      v-if="report && report.data_source_refs.length > 0"
      class="collapse-block"
      data-testid="competitor-source-refs-card"
    >
      <button
        type="button"
        class="aj-collapsible-bar collapse-trigger"
        data-testid="competitor-refs-toggle"
        @click="sourceLedgerExpanded = !sourceLedgerExpanded"
      >
        <div class="collapse-left">
          <span class="aj-pill aj-pill--info">原文快照 ({{ report.data_source_refs.length }})</span>
          <span
            v-if="activeSourceRef"
            class="aj-pill aj-pill--muted"
            data-testid="traced-source-ref-banner"
          >
            正在核验：{{ activeSourceRef.record_id }} · {{ activeSourceRef.shop_name }}
          </span>
          <span v-else class="collapse-headline">点击卡片中的原文标签或展开查看可核验实采记录</span>
        </div>
        <span class="collapse-caret">{{ sourceLedgerExpanded ? '收起 ▾' : '原文快照 ▸' }}</span>
      </button>

      <div v-if="sourceLedgerExpanded" class="aj-panel collapse-body">
        <div class="refs-list">
          <div
            v-for="refItem in report.data_source_refs"
            :key="refItem.record_id"
            class="ref-row"
            :class="{ 'is-highlighted': highlightedRefId === refItem.record_id }"
            :data-testid="`source-ref-row-${refItem.record_id}`"
          >
            <code class="ref-code aj-mono">{{ refItem.record_id }}</code>
            <span class="aj-pill aj-pill--muted">{{ refItem.shop_name }}</span>
            <span class="ref-summary">{{ refItem.summary }}</span>
            <span v-if="refItem.collected_at" class="aj-section-sub aj-num">
              {{ formatHumanTime(refItem.collected_at) }}
            </span>
          </div>
        </div>
      </div>
    </div>

    <!-- Excel 批量导入抽屉 -->
    <ExcelImportDrawer
      v-model="importVisible"
      title="批量导入五大竞品监测表"
      description="仅接受白名单 5 家旗舰店（JNBY / AP / 致知 / 麦檬 / moco），未导入店铺自动标为当期未采集。"
      :download-template-handler="downloadCompetitorReportTemplate"
      template-filename="competitor_monitor_template.xlsx"
      :upload-handler="uploadCompetitorExcelHandler"
    />

    <!-- 手工录入观测抽屉 -->
    <el-drawer
      v-model="manualDrawerVisible"
      title="录入竞品观测并生成周/月报"
      size="680px"
      data-testid="competitor-manual-drawer"
    >
      <el-alert
        v-if="manualError"
        :title="manualError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <div class="form-row-3">
          <el-form-item label="统计周期类型">
            <el-select v-model="manualForm.period_type" @change="manualDirty = true">
              <el-option label="竞品周报" value="WEEKLY" />
              <el-option label="竞品月报" value="MONTHLY" />
            </el-select>
          </el-form-item>
          <el-form-item label="周期编码" required>
            <el-input v-model="manualForm.period_code" @input="manualDirty = true" />
          </el-form-item>
          <el-form-item label="直接发布">
            <el-switch v-model="manualForm.publish" @change="manualDirty = true" />
          </el-form-item>
        </div>

        <div v-for="(row, idx) in manualForm.rows" :key="idx" class="manual-row-card">
          <div class="manual-row-head">
            <span class="manual-row-title">竞品观测记录 #{{ idx + 1 }}</span>
            <el-button
              link
              type="danger"
              :icon="Delete"
              :disabled="manualForm.rows.length <= 1"
              @click="removeManualRow(idx)"
            >
              删除
            </el-button>
          </div>
          <div class="form-row-3">
            <el-form-item label="白名单旗舰店" required>
              <el-select v-model="row.shop_name" @change="manualDirty = true">
                <el-option
                  v-for="w in COMPETITOR_WHITELIST"
                  :key="w.shop_name"
                  :label="w.shop_name"
                  :value="w.shop_name"
                />
              </el-select>
            </el-form-item>
            <el-form-item label="原文观测编号">
              <el-input v-model="row.record_id" placeholder="OBS-JNBY-001" @input="manualDirty = true" />
            </el-form-item>
            <el-form-item label="上新款数">
              <el-input-number v-model="row.new_spu_cnt" :min="0" @change="manualDirty = true" />
            </el-form-item>
          </div>
          <div class="form-row-3">
            <el-form-item label="公开均价 (元)">
              <el-input v-model="row.avg_price" placeholder="如 1299.00" @input="manualDirty = true" />
            </el-form-item>
            <el-form-item label="价格带">
              <el-input v-model="row.price_band" placeholder="如 899-1999元" @input="manualDirty = true" />
            </el-form-item>
            <el-form-item label="头部爆款销量">
              <el-input-number v-model="row.top_hot_sales_qty" :min="0" @change="manualDirty = true" />
            </el-form-item>
          </div>
          <div class="form-row-2">
            <el-form-item label="促销机制">
              <el-input v-model="row.promo_mechanism" @input="manualDirty = true" />
            </el-form-item>
            <el-form-item label="高频负评词（逗号分隔）">
              <el-input v-model="row.negative_keywords_text" @input="manualDirty = true" />
            </el-form-item>
          </div>
          <el-form-item label="实采观测摘要">
            <el-input
              v-model="row.observation_note"
              type="textarea"
              :rows="2"
              @input="manualDirty = true"
            />
          </el-form-item>
        </div>

        <el-button plain :icon="Plus" @click="addManualRow">
          新增一家竞品观测记录
        </el-button>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="manualDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="manualSubmitting"
            data-testid="submit-competitor-manual-btn"
            @click="handleSubmitManual"
          >
            生成分析报告
          </el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
.competitor-panel {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap, 24px);
}

.competitor-inline-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.history-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.history-pill {
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  color: var(--aj-ink-2);
  border-radius: var(--aj-r-full);
  padding: 4px 10px;
  font-size: 12px;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    color var(--aj-dur-hover) var(--aj-ease-standard),
    border-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.history-pill.is-active {
  background-color: var(--aj-hero);
  border-color: var(--aj-hero);
  color: var(--aj-on-hero);
}

.competitor-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: var(--aj-gap, 20px);
}

@media (max-width: 1380px) {
  .competitor-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .competitor-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 600px) {
  .competitor-grid {
    grid-template-columns: 1fr;
  }
}

.shop-card {
  padding: 22px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  border: 1px solid var(--aj-line);
}

.shop-card--missing {
  background-color: var(--aj-surface);
}

.shop-card__head {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.shop-title-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.shop-brand {
  font-size: 15px;
  font-weight: 600;
  color: var(--aj-ink);
}

.shop-badges-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.shop-time {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.shop-missing-body {
  flex: 1;
  min-height: 152px;
  padding: 18px 14px;
  border-radius: var(--aj-r-md);
  border: 1.5px dashed var(--aj-line-strong);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  color: var(--aj-ink-2);
  font-size: 13px;
}

.missing-ic {
  font-size: 20px;
  color: var(--aj-sun-ink);
}

.missing-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--aj-ink);
}

.shop-missing-body p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--aj-ink-3);
  line-height: 1.55;
}

.shop-collected-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  flex: 1;
}

.shop-kpi-row {
  display: flex;
  flex-wrap: wrap;
  gap: 10px 14px;
}

.shop-kpi {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 64px;
  flex: 1 1 64px;
}

.shop-kpi-label {
  font-size: 12px;
  color: var(--aj-ink-3);
  white-space: nowrap;
}

.shop-kpi-val {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink);
  white-space: nowrap;
}

.shop-spark-wrap {
  padding: 4px 0;
}

.shop-meta-lines {
  font-size: 12px;
  color: var(--aj-ink-2);
  display: flex;
  flex-direction: column;
  gap: 4px;
  line-height: 1.5;
}

.shop-neg-tags,
.source-ref-row,
.shop-foot-refs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.shop-foot-refs {
  margin-top: auto;
  padding-top: 8px;
  border-top: 1px solid var(--aj-grid);
}

.ref-chip {
  border: 1px solid rgba(45, 91, 255, 0.24);
  background-color: var(--aj-cobalt-tint);
  color: var(--aj-cobalt-ink);
  border-radius: var(--aj-r-full);
  padding: 3px 10px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    color var(--aj-dur-hover) var(--aj-ease-standard);
}

.ref-chip:hover,
.ref-chip.is-selected {
  background-color: var(--aj-cobalt);
  color: #ffffff;
}

.collapse-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.collapse-trigger {
  width: 100%;
  text-align: left;
}

.collapse-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
  flex-wrap: wrap;
}

.collapse-headline {
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.collapse-caret {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2);
  flex-shrink: 0;
}

.collapse-body {
  padding: 20px 24px;
}

.advice-summary {
  margin: 0 0 14px;
  font-size: 14px;
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.suggestion-list,
.refs-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.suggestion-item {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.suggestion-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.suggestion-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--aj-ink);
}

.suggestion-detail {
  margin: 0;
  font-size: 13px;
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.ref-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  font-size: 13px;
}

.ref-row.is-highlighted {
  border-color: var(--aj-cobalt);
  background-color: var(--aj-cobalt-tint);
}

.ref-code {
  font-weight: 600;
  color: var(--aj-cobalt-ink);
}

.ref-summary {
  flex: 1;
  color: var(--aj-ink);
}

.manual-row-card {
  padding: 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  margin-bottom: 14px;
}

.manual-row-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 12px;
}

.manual-row-title {
  font-size: 14px;
  font-weight: 500;
  color: var(--aj-ink);
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
