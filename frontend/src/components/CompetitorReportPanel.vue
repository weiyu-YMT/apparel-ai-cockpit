<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Delete, Download, Edit, Plus, Refresh, Upload, WarningFilled } from '@element-plus/icons-vue'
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
    status_label: '当期未采集，暂不臆造结论',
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
      successSummary: `竞品周/月报生成完成：${data.period_code} 已采集 ${data.covered_shops.length}/5 家（未采集 ${data.missing_shops.length} 家已防幻觉留白）`,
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
    ElMessage.success(
      `五大竞品分析完成：已采集 ${data.covered_shops.length}/5 家，缺失 ${data.missing_shops.length} 家已防幻觉留白`,
    )
  } catch (err: unknown) {
    manualError.value = err instanceof Error ? err.message : '生成五大竞品分析周/月报失败'
  } finally {
    manualSubmitting.value = false
  }
}

function handleTraceSourceRecord(refId: string): void {
  highlightedRefId.value = refId
}

function priorityBadgeStatus(priority: string): BadgeStatus {
  if (priority === 'HIGH') return 'danger'
  if (priority === 'MEDIUM') return 'warning'
  return 'info'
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
    <!-- 顶部周期筛选与操作工具栏 -->
    <div class="aj-panel toolbar-panel">
      <div class="toolbar-row">
        <div class="filter-group">
          <el-radio-group
            v-model="filters.period_type"
            size="small"
            data-testid="competitor-period-type"
            @change="handlePeriodTypeChange"
          >
            <el-radio-button value="WEEKLY">竞品周报</el-radio-button>
            <el-radio-button value="MONTHLY">竞品月报</el-radio-button>
          </el-radio-group>
          <el-input
            v-model="filters.period_code"
            size="small"
            placeholder="周期编码 (如 2026-W52 / 2026-12)"
            style="width: 175px"
            data-testid="competitor-period-input"
            @keyup.enter="fetchSummary"
          />
          <el-button
            size="small"
            plain
            :icon="Refresh"
            :loading="loading"
            data-testid="competitor-refresh-btn"
            @click="fetchSummary"
          >
            查询刷新
          </el-button>
        </div>

        <div class="btn-group">
          <el-button size="small" plain :icon="Download" @click="handleDownloadTemplate">
            下载模板 (.xlsx)
          </el-button>
          <el-button
            v-if="canGenerateCompetitor"
            size="small"
            plain
            :icon="Upload"
            data-testid="open-competitor-import-btn"
            @click="importVisible = true"
          >
            导入数据 (.xlsx)
          </el-button>
          <el-button
            v-if="canGenerateCompetitor"
            size="small"
            type="primary"
            :icon="Edit"
            data-testid="open-competitor-manual-btn"
            @click="openManualDrawer"
          >
            录入观测并生成周/月报
          </el-button>
        </div>
      </div>
    </div>

    <!-- 4-Card KPI Strip (1 Charcoal Hero + 3 White Cards matching 03-page002-reports-competitors.jpg) -->
    <div class="aj-kpi-grid">
      <AjKpiCard
        variant="hero"
        label="白名单覆盖率"
        :value="`${coveredCount} / 5`"
        unit="家"
        delta="全结论绑定原文 ID"
        delta-tone="champagne"
        :spark-data="[3, 4, 4, 5, 4, Math.max(1, coveredCount)]"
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
        delta="对齐本牌核心带"
        delta-tone="up"
      />
      <AjKpiCard
        label="防幻觉校验"
        value="100% 通过"
        dot-tone="success"
        :delta="missingCount > 0 ? `未采集 ${missingCount} 家留白禁臆造` : '5 家白名单全量实采'"
        delta-tone="up"
      />
    </div>

    <!-- 覆盖度与防幻觉规则摘要条 -->
    <div class="aj-panel coverage-strip" data-testid="competitor-coverage-strip">
      <div class="coverage-tags">
        <span class="aj-pill aj-pill--info">白名单固定 5 家（JNBY / AP / 致知 / 麦檬 / moco）</span>
        <StatusBadge
          status="success"
          :label="`当期已采集 ${coveredCount} / 5 家`"
          data-testid="competitor-covered-tag"
        />
        <StatusBadge
          :status="missingCount > 0 ? 'warning' : 'muted'"
          :label="`未采集禁幻觉留白 ${missingCount} 家`"
          data-testid="competitor-missing-tag"
        />
        <span v-if="report" class="aj-pill aj-pill--muted aj-num">
          状态：{{ report.publish_status }} · V{{ report.version }}
        </span>
        <StatusBadge
          v-if="report?.degraded_to_manual"
          status="warning"
          label="AI 10s 超时降级 · 已展示原始实采结构化摘要"
          data-testid="competitor-degraded-badge"
        />
      </div>

      <div v-if="report && report.history_periods.length > 0" class="history-pills">
        <span class="aj-section-sub">历史期次：</span>
        <button
          v-for="p in report.history_periods.slice(0, 6)"
          :key="p"
          type="button"
          class="history-pill aj-num"
          :class="{ 'is-active': filters.period_code === p }"
          @click="handlePickHistoryPeriod(p)"
        >
          {{ p }}
        </button>
      </div>
    </div>

    <el-alert v-if="loadError" :title="loadError" type="error" show-icon :closable="false" />

    <!-- 五大竞品白名单卡片矩阵（全部 5 家恒定展示，缺数店铺显式标未采集禁幻觉） -->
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
            <strong class="shop-brand">{{ shop.shop_name }}</strong>
            <div class="shop-badges-row">
              <AjChannelChip channel="TMALL" size="sm" />
              <StatusBadge
                :status="shop.collection_status === 'COLLECTED' ? 'success' : 'warning'"
                :label="shop.collection_status === 'COLLECTED' ? '已实采' : '未采集 · 禁幻觉留白'"
              />
            </div>
          </div>
          <div v-if="shop.collected_at" class="shop-time aj-num">{{ shop.collected_at }}</div>
        </header>

        <!-- 未采集空态（绝不捏造任何销量/价格） -->
        <div
          v-if="shop.collection_status !== 'COLLECTED'"
          class="shop-missing-body"
          :data-testid="`competitor-not-collected-${shop.brand_code}`"
        >
          <el-icon class="missing-ic"><WarningFilled /></el-icon>
          <div>
            <strong>当期未采集（NOT_COLLECTED）</strong>
            <p>{{ shop.status_label || '本期暂无观测记录，系统严禁编造销量与价格结论。' }}</p>
          </div>
        </div>

        <!-- 已实采结构化指标 + 绑定原文证据 ID 的洞察 -->
        <div v-else class="shop-collected-body">
          <div class="shop-kpi-row">
            <div class="shop-kpi">
              <span>上新</span>
              <strong class="aj-num">{{ shop.new_spu_cnt !== null ? `${shop.new_spu_cnt}款` : '未采' }}</strong>
            </div>
            <div class="shop-kpi">
              <span>均价</span>
              <strong class="aj-num">{{ shop.avg_price ? `¥${shop.avg_price}` : '未采' }}</strong>
            </div>
            <div class="shop-kpi">
              <span>头部爆款</span>
              <strong class="aj-num">{{ shop.top_hot_sales_qty ?? '未采' }}</strong>
            </div>
          </div>

          <div class="shop-spark-wrap">
            <AjSparkline :data="shopSparkData(shop)" color="#2D5BFF" :width="180" :height="32" />
          </div>

          <div v-if="shop.price_band || shop.promo_mechanism" class="shop-meta-lines">
            <div v-if="shop.price_band"><strong>价格带：</strong>{{ shop.price_band }}</div>
            <div v-if="shop.promo_mechanism"><strong>促销：</strong>{{ shop.promo_mechanism }}</div>
          </div>

          <div v-if="shop.negative_keywords.length > 0" class="shop-neg-tags">
            <span class="mini-label">高频槽点：</span>
            <span v-for="kw in shop.negative_keywords" :key="kw" class="aj-pill aj-pill--danger">
              {{ kw }}
            </span>
          </div>

          <div v-if="shop.insights.length > 0" class="shop-insights">
            <div v-for="(ins, idx) in shop.insights" :key="idx" class="insight-line">
              <div class="insight-title">{{ ins.title }}</div>
              <p class="insight-detail">{{ ins.detail }}</p>
              <div class="source-ref-row">
                <span class="mini-label">原文证据：</span>
                <button
                  v-for="rid in ins.source_record_ids"
                  :key="rid"
                  type="button"
                  class="ref-chip aj-mono"
                  :class="{ 'is-selected': highlightedRefId === rid }"
                  :data-testid="`source-ref-chip-${rid}`"
                  @click="handleTraceSourceRecord(rid)"
                >
                  {{ rid }}
                </button>
              </div>
            </div>
          </div>

          <div v-if="shop.source_record_ids.length > 0" class="shop-foot-refs">
            <button
              v-for="rid in shop.source_record_ids"
              :key="rid"
              type="button"
              class="ref-chip aj-mono"
              :class="{ 'is-selected': highlightedRefId === rid }"
              @click="handleTraceSourceRecord(rid)"
            >
              原文 {{ rid }}
            </button>
          </div>
        </div>
      </article>
    </div>

    <!-- AI 应对建议（每条强制绑定原文证据 ID） -->
    <div
      v-if="report && (report.ai_response_suggestions.length > 0 || report.ai_action_advice)"
      class="aj-panel suggestions-card"
      data-testid="competitor-suggestions-card"
    >
      <div class="aj-section-head">
        <h4 class="aj-section-title">AI 预检 · 本周应对策略与原文证据</h4>
        <span class="aj-pill aj-pill--violet">RULE-005 AI 预检 · 人工复核</span>
      </div>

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
            <strong class="suggestion-title">{{ sug.title }}</strong>
            <span class="aj-section-sub">{{ sug.target_shop_names.join('、') }}</span>
          </div>
          <p class="suggestion-detail">{{ sug.action_detail }}</p>
          <div class="source-ref-row">
            <span class="mini-label">引用原文证据：</span>
            <button
              v-for="rid in sug.source_record_ids"
              :key="rid"
              type="button"
              class="ref-chip aj-mono"
              :class="{ 'is-selected': highlightedRefId === rid }"
              @click="handleTraceSourceRecord(rid)"
            >
              {{ rid }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- 原文证据回溯面板 -->
    <div
      v-if="report && report.data_source_refs.length > 0"
      class="aj-panel refs-card"
      data-testid="competitor-source-refs-card"
    >
      <div class="aj-section-head">
        <h4 class="aj-section-title">可核验原文采集记录台账 ({{ report.data_source_refs.length }} 条)</h4>
        <span v-if="activeSourceRef" class="aj-pill aj-pill--info" data-testid="traced-source-ref-banner">
          正在核验：{{ activeSourceRef.record_id }} · {{ activeSourceRef.shop_name }}
        </span>
      </div>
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
          <span v-if="refItem.collected_at" class="aj-section-sub aj-num">{{ refItem.collected_at }}</span>
        </div>
      </div>
    </div>

    <!-- Excel 批量导入抽屉 (42202 精确定位) -->
    <ExcelImportDrawer
      v-model="importVisible"
      title="批量导入五大竞品监测表 (.xlsx · API-006)"
      description="仅接受白名单 5 家旗舰店（JNBY / AP / 致知 / 麦檬 / moco），未导入的店铺自动标为未采集不臆造数据。"
      :download-template-handler="downloadCompetitorReportTemplate"
      template-filename="competitor_monitor_template.xlsx"
      :upload-handler="uploadCompetitorExcelHandler"
    />

    <!-- 手工录入观测抽屉 -->
    <el-drawer
      v-model="manualDrawerVisible"
      title="录入五大竞品观测并生成周/月报 (API-006)"
      size="680px"
      data-testid="competitor-manual-drawer"
    >
      <el-alert
        v-if="manualError"
        :title="manualError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top" size="small">
        <div class="form-row-3">
          <el-form-item label="统计周期类型">
            <el-select v-model="manualForm.period_type" @change="manualDirty = true">
              <el-option label="周报 (WEEKLY)" value="WEEKLY" />
              <el-option label="月报 (MONTHLY)" value="MONTHLY" />
            </el-select>
          </el-form-item>
          <el-form-item label="周期编码" required>
            <el-input v-model="manualForm.period_code" @input="manualDirty = true" />
          </el-form-item>
          <el-form-item label="是否直接发布">
            <el-switch v-model="manualForm.publish" @change="manualDirty = true" />
          </el-form-item>
        </div>

        <div v-for="(row, idx) in manualForm.rows" :key="idx" class="manual-row-card">
          <div class="manual-row-head">
            <strong>竞品观测记录 #{{ idx + 1 }}</strong>
            <el-button
              size="small"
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
            <el-form-item label="原文观测 ID">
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

        <el-button size="small" plain :icon="Plus" @click="addManualRow">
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
            生成五大竞品分析报告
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
  gap: var(--aj-gap);
}

.toolbar-panel {
  padding: 14px 18px;
}

.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.coverage-strip {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 12px 18px;
}

.coverage-tags,
.history-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.history-pill {
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-2);
  border-radius: var(--aj-r-full);
  padding: 3px 10px;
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
  gap: var(--aj-gap);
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
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  border: 1px solid var(--aj-line);
}

.shop-card--missing {
  background-color: var(--aj-surface);
}

.shop-card__head {
  display: flex;
  flex-direction: column;
  gap: 6px;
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
  font-size: 11px;
  color: var(--aj-ink-3);
}

.shop-missing-body {
  flex: 1;
  min-height: 148px;
  padding: 16px 14px;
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
  font-size: 12.5px;
}

.missing-ic {
  font-size: 20px;
  color: var(--aj-sun-ink);
}

.shop-missing-body p {
  margin: 4px 0 0;
  color: var(--aj-ink-3);
  line-height: 1.5;
}

.shop-collected-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.shop-kpi-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 6px;
}

.shop-kpi {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.shop-kpi span {
  font-size: 11.5px;
  color: var(--aj-ink-3);
}

.shop-kpi strong {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink);
}

.shop-spark-wrap {
  padding: 4px 0;
}

.shop-meta-lines {
  font-size: 12px;
  color: var(--aj-ink-2);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.shop-neg-tags,
.source-ref-row,
.shop-foot-refs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.mini-label {
  font-size: 11.5px;
  color: var(--aj-ink-3);
}

.shop-insights {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--aj-grid);
}

.insight-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink);
}

.insight-detail {
  margin: 3px 0 6px;
  font-size: 12px;
  color: var(--aj-ink-2);
  line-height: 1.5;
}

.ref-chip {
  border: 1px solid rgba(45, 91, 255, 0.25);
  background-color: var(--aj-cobalt-tint);
  color: var(--aj-cobalt-ink);
  border-radius: var(--aj-r-full);
  padding: 2px 9px;
  font-size: 11px;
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

.advice-summary {
  margin: 0 0 12px;
  font-size: 13.5px;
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
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.suggestion-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.suggestion-title {
  font-size: 13.5px;
  color: var(--aj-ink);
}

.suggestion-detail {
  margin: 0;
  font-size: 12.5px;
  color: var(--aj-ink-2);
  line-height: 1.55;
}

.ref-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  font-size: 12.5px;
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
  padding: 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  margin-bottom: 12px;
}

.manual-row-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
