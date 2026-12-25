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
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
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

const activeSourceRef = computed(
  () => report.value?.data_source_refs.find((r) => r.record_id === highlightedRefId.value) ?? null,
)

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

function priorityTagType(priority: string): 'danger' | 'warning' | 'info' {
  if (priority === 'HIGH') {
    return 'danger'
  }
  if (priority === 'MEDIUM') {
    return 'warning'
  }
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
          下载竞品模板 (.xlsx)
        </el-button>
        <el-button
          v-if="canGenerateCompetitor"
          size="small"
          type="primary"
          plain
          :icon="Upload"
          data-testid="open-competitor-import-btn"
          @click="importVisible = true"
        >
          导入竞品数据 (.xlsx)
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

    <!-- 覆盖度与防幻觉规则摘要条 -->
    <div class="coverage-strip" data-testid="competitor-coverage-strip">
      <div class="coverage-tags">
        <el-tag type="primary" effect="dark" size="small">
          白名单固定 5 家（JNBY / AP / 致知 / 麦檬 / moco）
        </el-tag>
        <el-tag type="success" size="small" data-testid="competitor-covered-tag">
          当期已采集 {{ coveredCount }} / 5 家
        </el-tag>
        <el-tag
          :type="missingCount > 0 ? 'warning' : 'info'"
          size="small"
          data-testid="competitor-missing-tag"
        >
          未采集禁幻觉留白 {{ missingCount }} 家
        </el-tag>
        <el-tag v-if="report" size="small" effect="plain">
          状态：{{ report.publish_status }} · V{{ report.version }}
        </el-tag>
        <el-tag
          v-if="report?.degraded_to_manual"
          type="warning"
          effect="dark"
          size="small"
          data-testid="competitor-degraded-badge"
        >
          AI 10s 超时降级 · 已展示原始实采结构化摘要
        </el-tag>
      </div>

      <div v-if="report && report.history_periods.length > 0" class="history-pills">
        <span class="history-label">历史期次：</span>
        <button
          v-for="p in report.history_periods.slice(0, 6)"
          :key="p"
          type="button"
          class="history-pill"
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
        class="shop-card"
        :class="shop.collection_status === 'COLLECTED' ? 'shop-card--collected' : 'shop-card--missing'"
        :data-testid="`competitor-card-${shop.brand_code}`"
      >
        <header class="shop-card__head">
          <div>
            <div class="shop-brand-row">
              <strong class="shop-brand">{{ shop.brand_code }}</strong>
              <span class="shop-name">{{ shop.shop_name }}</span>
            </div>
            <div v-if="shop.collected_at" class="shop-time">采集时间：{{ shop.collected_at }}</div>
          </div>
          <el-tag
            :type="shop.collection_status === 'COLLECTED' ? 'success' : 'warning'"
            effect="dark"
            size="small"
          >
            {{ shop.collection_status === 'COLLECTED' ? '已实采' : '未采集 · 禁幻觉留白' }}
          </el-tag>
        </header>

        <!-- 未采集空态（绝不捏造任何销量/价格） -->
        <div
          v-if="shop.collection_status !== 'COLLECTED'"
          class="shop-missing-body"
          :data-testid="`competitor-not-collected-${shop.brand_code}`"
        >
          <el-icon><WarningFilled /></el-icon>
          <div>
            <strong>当期未采集（NOT_COLLECTED）</strong>
            <p>{{ shop.status_label || '本周期暂未导入该旗舰店原始监测数据，严禁 AI 虚构销量或价格。' }}</p>
          </div>
        </div>

        <!-- 已实采结构化指标 + 绑定原文证据 ID 的洞察 -->
        <div v-else class="shop-collected-body">
          <div class="shop-kpi-row">
            <div class="shop-kpi">
              <span>上新款数</span>
              <strong>{{ shop.new_spu_cnt ?? '未采' }}</strong>
            </div>
            <div class="shop-kpi">
              <span>公开均价</span>
              <strong>{{ shop.avg_price ? `¥${shop.avg_price}` : '未采' }}</strong>
            </div>
            <div class="shop-kpi">
              <span>头部爆款销量</span>
              <strong>{{ shop.top_hot_sales_qty ?? '未采' }}</strong>
            </div>
          </div>

          <div v-if="shop.price_band || shop.promo_mechanism" class="shop-meta-lines">
            <div v-if="shop.price_band"><strong>价格带：</strong>{{ shop.price_band }}</div>
            <div v-if="shop.promo_mechanism"><strong>促销机制：</strong>{{ shop.promo_mechanism }}</div>
          </div>

          <div v-if="shop.negative_keywords.length > 0" class="shop-neg-tags">
            <span class="mini-label">高频槽点：</span>
            <el-tag
              v-for="kw in shop.negative_keywords"
              :key="kw"
              type="danger"
              size="small"
              effect="plain"
            >
              {{ kw }}
            </el-tag>
          </div>

          <div v-if="shop.insights.length > 0" class="shop-insights">
            <div v-for="(ins, idx) in shop.insights" :key="idx" class="insight-line">
              <div class="insight-title">{{ ins.title }}</div>
              <p class="insight-detail">{{ ins.detail }}</p>
              <div class="source-ref-row">
                <span class="mini-label">原文证据 ID：</span>
                <button
                  v-for="rid in ins.source_record_ids"
                  :key="rid"
                  type="button"
                  class="ref-chip"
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
            <span class="mini-label">绑定采数记录：</span>
            <button
              v-for="rid in shop.source_record_ids"
              :key="rid"
              type="button"
              class="ref-chip"
              :class="{ 'is-selected': highlightedRefId === rid }"
              @click="handleTraceSourceRecord(rid)"
            >
              {{ rid }}
            </button>
          </div>
        </div>
      </article>
    </div>

    <!-- AI 应对建议（每条强制绑定原文证据 ID）与可追溯数据源引用区 -->
    <div
      v-if="report && (report.ai_response_suggestions.length > 0 || report.ai_action_advice)"
      class="suggestions-card"
      data-testid="competitor-suggestions-card"
    >
      <div class="section-head">
        <h4>基于实采数据的应对策略建议（每条结论强制绑定原文证据 ID）</h4>
        <el-tag size="small" type="info" effect="plain">RULE-005 AI 建议 · 仅作运营复核参考</el-tag>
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
            <el-tag :type="priorityTagType(sug.priority)" size="small" effect="dark">
              {{ sug.priority }}
            </el-tag>
            <strong>{{ sug.title }}</strong>
            <span class="suggestion-shops">{{ sug.target_shop_names.join('、') }}</span>
          </div>
          <p class="suggestion-detail">{{ sug.action_detail }}</p>
          <div class="source-ref-row">
            <span class="mini-label">引用原文证据：</span>
            <button
              v-for="rid in sug.source_record_ids"
              :key="rid"
              type="button"
              class="ref-chip"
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
      class="refs-card"
      data-testid="competitor-source-refs-card"
    >
      <div class="section-head">
        <h4>可核验原文采集记录台账 ({{ report.data_source_refs.length }} 条)</h4>
        <span v-if="activeSourceRef" class="trace-active-pill" data-testid="traced-source-ref-banner">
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
          <code class="ref-code">{{ refItem.record_id }}</code>
          <el-tag size="small" effect="plain">{{ refItem.shop_name }}</el-tag>
          <span class="ref-summary">{{ refItem.summary }}</span>
          <span v-if="refItem.collected_at" class="ref-time">{{ refItem.collected_at }}</span>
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

        <div
          v-for="(row, idx) in manualForm.rows"
          :key="idx"
          class="manual-row-card"
        >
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
  gap: 14px;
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
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
}

.coverage-tags,
.history-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.history-label {
  font-size: 12px;
  color: #64748b;
}

.history-pill {
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #334155;
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 11px;
  cursor: pointer;
}

.history-pill.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  color: #1d4ed8;
  font-weight: 700;
}

.competitor-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
  gap: 12px;
}

.shop-card {
  border-radius: 10px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.shop-card--collected {
  border-color: #93c5fd;
}

.shop-card--missing {
  background: #f8fafc;
  border-style: dashed;
  border-color: #cbd5e1;
}

.shop-card__head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}

.shop-brand-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
}

.shop-brand {
  font-size: 15px;
  color: #0f172a;
}

.shop-name {
  font-size: 12px;
  color: #64748b;
}

.shop-time {
  margin-top: 2px;
  font-size: 11px;
  color: #94a3b8;
}

.shop-missing-body {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fde68a;
  color: #92400e;
  font-size: 12px;
}

.shop-missing-body p {
  margin: 4px 0 0;
  line-height: 1.5;
}

.shop-collected-body {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.shop-kpi-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.shop-kpi {
  padding: 6px 8px;
  border-radius: 6px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.shop-kpi span {
  font-size: 11px;
  color: #64748b;
}

.shop-kpi strong {
  font-size: 14px;
  color: #0f172a;
}

.shop-meta-lines {
  font-size: 12px;
  color: #334155;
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
  font-size: 11px;
  color: #64748b;
}

.shop-insights {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.insight-line {
  padding: 8px 10px;
  border-radius: 6px;
  background: #f8fbff;
  border: 1px solid #dbeafe;
  font-size: 12px;
}

.insight-title {
  font-weight: 700;
  color: #1e3a8a;
}

.insight-detail {
  margin: 3px 0 5px;
  color: #334155;
  line-height: 1.45;
}

.ref-chip {
  border: 1px solid #93c5fd;
  background: #eff6ff;
  color: #1d4ed8;
  border-radius: 4px;
  padding: 1px 6px;
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  cursor: pointer;
}

.ref-chip.is-selected {
  background: #1d4ed8;
  color: #ffffff;
}

.suggestions-card,
.refs-card {
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.section-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.section-head h4 {
  margin: 0;
  font-size: 14px;
  color: #0f172a;
}

.advice-summary {
  margin: 0;
  font-size: 13px;
  color: #334155;
  line-height: 1.55;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
}

.suggestion-list,
.refs-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.suggestion-item {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.suggestion-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.suggestion-shops {
  font-size: 12px;
  color: #64748b;
}

.suggestion-detail {
  margin: 0;
  font-size: 12px;
  color: #334155;
  line-height: 1.5;
}

.trace-active-pill {
  font-size: 12px;
  font-weight: 700;
  color: #1d4ed8;
  background: #dbeafe;
  padding: 2px 10px;
  border-radius: 999px;
}

.ref-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid #e2e8f0;
  font-size: 12px;
}

.ref-row.is-highlighted {
  border-color: #2563eb;
  background: #eff6ff;
}

.ref-code {
  font-weight: 700;
  color: #1e3a8a;
}

.ref-summary {
  flex: 1;
  color: #334155;
}

.ref-time {
  font-size: 11px;
  color: #94a3b8;
}

.manual-row-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  margin-bottom: 10px;
}

.manual-row-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 13px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
