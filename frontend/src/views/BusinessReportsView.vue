<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  Check,
  Close,
  Delete,
  Download,
  Edit,
  Lock,
  Plus,
  Refresh,
  Upload,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { ECBasicOption } from 'echarts/types/dist/shared'
import { triggerBrowserBlobDownload } from '@/api/products'
import {
  AD_PLATFORMS,
  SALES_CHANNELS,
  analyzeOrConfirmAdRoi,
  downloadAdRoiReportTemplate,
  downloadSalesReportTemplate,
  extractGmOnlyRoiLockError,
  extractInvalidAdMetricError,
  extractReportExcelErrors,
  getAdRoiReportSummary,
  getSalesReportSummary,
  importAdRoiExcel,
  importSalesReportExcel,
  lockAdRoiTargets,
  uploadSummarizeSalesReport,
  type AdPlatformCode,
  type AdRoiReportResponse,
  type AdRoiRowInput,
  type ReportPeriodType,
  type SalesChannelCode,
  type SalesReportResponse,
  type SalesRowInput,
} from '@/api/reports'
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'

type ReportsTabKey = 'sales' | 'competitor' | 'ad-roi'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

function parseTabQuery(raw: unknown): ReportsTabKey {
  if (raw === 'competitor') {
    return 'competitor'
  }
  if (raw === 'ad-roi' || raw === 'roi') {
    return 'ad-roi'
  }
  return 'sales'
}

const activeTab = ref<ReportsTabKey>(parseTabQuery(route.query.tab))

watch(
  () => route.query.tab,
  (nextTab) => {
    if (nextTab) {
      activeTab.value = parseTabQuery(nextTab)
    }
  },
)

const canLockRoiTarget = computed<boolean>(() => authStore.hasPerm('reports:ad_roi:lock_target'))
const canReadSales = computed<boolean>(() =>
  authStore.hasPerm(['reports:sales:read', 'reports:sales:upload']),
)
const canAnalyzeAdRoi = computed<boolean>(() =>
  authStore.hasPerm(['reports:ad_roi:analyze', 'reports:ad_roi:lock_target']),
)

// =========================================================================
// Tab 1: 渠道销售日报/周报/月报与业绩缺口 (API-005)
// =========================================================================
const loadingSales = ref<boolean>(false)
const salesError = ref<string>('')
const salesReport = ref<SalesReportResponse | null>(null)
const salesImportVisible = ref<boolean>(false)
const salesManualDrawerVisible = ref<boolean>(false)
const salesManualSubmitting = ref<boolean>(false)
const salesManualDirty = ref<boolean>(false)
const salesManualError = ref<string>('')

const salesFilters = reactive({
  period_type: 'DAILY' as ReportPeriodType,
  period_code: '2026-12-25',
  channel_code: '' as SalesChannelCode | '',
})

const salesManualForm = reactive({
  period_type: 'DAILY' as ReportPeriodType,
  period_code: '2026-12-25',
  publish: false,
  rows: [
    {
      stat_date: '2026-12-25',
      channel_code: 'TMALL' as SalesChannelCode,
      target_sales_amt: '100000.00',
      gross_gmv_amt: '95000.00',
      refund_amt: '15000.00',
    },
    {
      stat_date: '2026-12-25',
      channel_code: 'DOUYIN' as SalesChannelCode,
      target_sales_amt: '120000.00',
      gross_gmv_amt: '132000.00',
      refund_amt: '12000.00',
    },
  ] as SalesRowInput[],
})

const salesUnsavedGuard = useUnsavedGuard({
  formKey: 'page002:sales-manual-draft',
  label: '渠道销售报表手工录入草稿',
  isDirty: () => salesManualDrawerVisible.value && salesManualDirty.value,
  getDraftPayload: () => ({
    period_type: salesManualForm.period_type,
    period_code: salesManualForm.period_code,
    rows: salesManualForm.rows,
  }),
})

function defaultPeriodCodeForType(periodType: ReportPeriodType): string {
  if (periodType === 'WEEKLY') {
    return '2026-W52'
  }
  if (periodType === 'MONTHLY') {
    return '2026-12'
  }
  return '2026-12-25'
}

async function fetchSalesSummary(): Promise<void> {
  if (!canReadSales.value) {
    return
  }
  loadingSales.value = true
  salesError.value = ''
  try {
    const data = await getSalesReportSummary({
      period_type: salesFilters.period_type,
      period_code: salesFilters.period_code || undefined,
      channel_code: salesFilters.channel_code || undefined,
    })
    salesReport.value = data
    if (data.period_code) {
      salesFilters.period_code = data.period_code
    }
  } catch (err: unknown) {
    salesError.value = err instanceof Error ? err.message : '加载渠道销售汇总报表失败'
  } finally {
    loadingSales.value = false
  }
}

function handlePeriodTypeChange(): void {
  salesFilters.period_code = defaultPeriodCodeForType(salesFilters.period_type)
  void fetchSalesSummary()
}

async function handleDownloadSalesTemplate(): Promise<void> {
  try {
    const blob = await downloadSalesReportTemplate()
    triggerBrowserBlobDownload(blob, 'sales_report_template.xlsx')
    ElMessage.success('已下载渠道销售标准 Excel 模板')
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载销售模板失败')
  }
}

async function uploadSalesExcelHandler(file: File): Promise<ExcelImportOutcome> {
  try {
    const data = await importSalesReportExcel(
      file,
      salesFilters.period_type,
      salesFilters.period_code || defaultPeriodCodeForType(salesFilters.period_type),
    )
    salesReport.value = data
    return {
      successSummary: `销售报表导入并汇总成功：${data.period_code} 共 ${data.summary_table.length} 个渠道，合计净销 ¥${data.total_net_sales_amt}`,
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

function openSalesManualDrawer(): void {
  salesManualError.value = ''
  salesManualDirty.value = false
  salesManualForm.period_type = salesFilters.period_type
  salesManualForm.period_code =
    salesFilters.period_code || defaultPeriodCodeForType(salesFilters.period_type)
  salesManualDrawerVisible.value = true
}

function addSalesManualRow(): void {
  salesManualForm.rows.push({
    stat_date: '2026-12-25',
    channel_code: 'XIAOHONGSHU',
    target_sales_amt: '0.00',
    gross_gmv_amt: '0.00',
    refund_amt: '0.00',
  })
  salesManualDirty.value = true
}

function removeSalesManualRow(idx: number): void {
  if (salesManualForm.rows.length <= 1) {
    return
  }
  salesManualForm.rows.splice(idx, 1)
  salesManualDirty.value = true
}

async function handleSubmitSalesManual(): Promise<void> {
  salesManualError.value = ''
  salesManualSubmitting.value = true
  const targetPeriod = salesManualForm.period_code.trim()
  const matchedSalesVersion =
    salesReport.value &&
    salesReport.value.report_id !== null &&
    salesReport.value.period_type === salesManualForm.period_type &&
    salesReport.value.period_code === targetPeriod
      ? salesReport.value.version
      : undefined
  try {
    const data = await uploadSummarizeSalesReport(
      {
        period_type: salesManualForm.period_type,
        period_code: targetPeriod,
        rows: salesManualForm.rows,
        publish: salesManualForm.publish,
        version: matchedSalesVersion,
      },
      {
        onConflictResolved: (resolved) => {
          salesReport.value = resolved
          salesManualDrawerVisible.value = false
        },
      },
    )
    salesReport.value = data
    salesManualDirty.value = false
    salesUnsavedGuard.clearSavedDraft()
    salesManualDrawerVisible.value = false
    ElMessage.success(`渠道销售汇总已更新（${data.period_code}）`)
  } catch (err: unknown) {
    salesManualError.value = err instanceof Error ? err.message : '提交销售汇总失败'
  } finally {
    salesManualSubmitting.value = false
  }
}

function completionProgressStatus(rate: string | null): 'success' | 'warning' | 'exception' {
  if (rate === null) {
    return 'warning'
  }
  const val = Number(rate)
  if (val >= 80) {
    return 'success'
  }
  if (val >= 60) {
    return 'warning'
  }
  return 'exception'
}

function clampProgressPct(rate: string | null): number {
  if (rate === null) {
    return 0
  }
  const val = Number(rate)
  if (Number.isNaN(val) || val < 0) {
    return 0
  }
  return Math.min(100, Number(val.toFixed(2)))
}

function salesStatusTagType(tag: string): 'success' | 'warning' | 'danger' | 'info' {
  if (tag === 'EXCEEDED' || tag === 'NORMAL') {
    return 'success'
  }
  if (tag === 'WARNING') {
    return 'warning'
  }
  if (tag === 'CRITICAL') {
    return 'danger'
  }
  return 'info'
}

function salesStatusLabel(tag: string): string {
  const map: Record<string, string> = {
    EXCEEDED: '超额完成',
    NORMAL: '正常达标',
    WARNING: '低于80%预警',
    CRITICAL: '低于60%严重滞后',
    NO_TARGET: '未设目标',
  }
  return map[tag] ?? tag
}

const salesChartOption = computed<ECBasicOption | null>(() => {
  const rpt = salesReport.value
  if (!rpt || rpt.summary_table.length === 0) {
    return null
  }
  const channels = rpt.summary_table.map((row) => row.channel_label || row.channel_code)
  const targets = rpt.summary_table.map((row) => Number(row.target_amt || 0))
  const netSales = rpt.summary_table.map((row) => Number(row.net_sales_amt || 0))
  const gaps = rpt.summary_table.map((row) => Number(row.gap_amount || 0))

  return {
    tooltip: { trigger: 'axis' },
    legend: { data: ['目标销售额', '净销售额', '业绩缺口'], top: 4 },
    grid: { left: 56, right: 24, top: 42, bottom: 32 },
    xAxis: { type: 'category', data: channels },
    yAxis: { type: 'value', name: '金额(元)' },
    series: [
      { name: '目标销售额', type: 'bar', data: targets, itemStyle: { color: '#94a3b8' } },
      { name: '净销售额', type: 'bar', data: netSales, itemStyle: { color: '#2563eb' } },
      { name: '业绩缺口', type: 'line', data: gaps, itemStyle: { color: '#dc2626' } },
    ],
  }
})

// =========================================================================
// Tab 3: 四渠道投放效果 ROI 与转化漏斗周报 (API-007)
// =========================================================================
const loadingRoi = ref<boolean>(false)
const roiError = ref<string>('')
const roiReport = ref<AdRoiReportResponse | null>(null)
const roiImportVisible = ref<boolean>(false)

const roiManualDrawerVisible = ref<boolean>(false)
const roiManualSubmitting = ref<boolean>(false)
const roiManualDirty = ref<boolean>(false)
const roiManualError = ref<string>('')

const lockModalVisible = ref<boolean>(false)
const lockSubmitting = ref<boolean>(false)
const lock40302Error = ref<string>('')
const lockGeneralError = ref<string>('')

const roiFilters = reactive({
  period_code: '2026-W52',
  platform_code: '' as AdPlatformCode | '',
})

const roiManualForm = reactive({
  period_code: '2026-W52',
  ad_rows: [
    {
      stat_date: '2026-12-25',
      platform_code: 'QIANCHUAN_CARD' as AdPlatformCode,
      ad_cost_amt: '5000.00',
      gross_gmv_amt: '185000.00',
      impressions_cnt: 420000,
      clicks_cnt: 16800,
      paid_orders_cnt: 310,
    },
    {
      stat_date: '2026-12-25',
      platform_code: 'ZHITONGCHE' as AdPlatformCode,
      ad_cost_amt: '10000.00',
      gross_gmv_amt: '120000.00',
      impressions_cnt: 280000,
      clicks_cnt: 10640,
      paid_orders_cnt: 120,
    },
  ] as AdRoiRowInput[],
})

const lockTargetsForm = reactive<Record<AdPlatformCode, number>>({
  QIANCHUAN_CARD: 35,
  ZHITONGCHE: 15,
  YINLI_MOFANG: 15,
  WECHAT_HEAT: 15,
})

const roiUnsavedGuard = useUnsavedGuard({
  formKey: 'page002:ad-roi-manual-draft',
  label: '四渠道投放ROI手工录入草稿',
  isDirty: () => roiManualDrawerVisible.value && roiManualDirty.value,
  getDraftPayload: () => ({
    period_code: roiManualForm.period_code,
    ad_rows: roiManualForm.ad_rows,
  }),
})

async function fetchAdRoiSummary(): Promise<void> {
  if (!canAnalyzeAdRoi.value) {
    return
  }
  loadingRoi.value = true
  roiError.value = ''
  try {
    const data = await getAdRoiReportSummary({
      period_code: roiFilters.period_code || undefined,
      platform_code: roiFilters.platform_code || undefined,
    })
    roiReport.value = data
    if (data.period_code) {
      roiFilters.period_code = data.period_code
    }
    syncLockTargetsFromReport(data)
  } catch (err: unknown) {
    roiError.value = err instanceof Error ? err.message : '加载四渠道投放 ROI 周报失败'
  } finally {
    loadingRoi.value = false
  }
}

function syncLockTargetsFromReport(data: AdRoiReportResponse): void {
  for (const plat of AD_PLATFORMS) {
    const raw = data.roi_targets?.[plat.code]
    const parsed = raw !== undefined ? Number(raw) : Number(plat.defaultTarget)
    lockTargetsForm[plat.code] = Number.isNaN(parsed) ? Number(plat.defaultTarget) : parsed
  }
}

async function handleDownloadRoiTemplate(): Promise<void> {
  try {
    const blob = await downloadAdRoiReportTemplate()
    triggerBrowserBlobDownload(blob, 'ad_roi_weekly_template.xlsx')
    ElMessage.success('已下载四渠道投放 ROI 标准 Excel 模板')
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载投放模板失败')
  }
}

async function uploadAdRoiExcelHandler(file: File): Promise<ExcelImportOutcome> {
  try {
    const data = await importAdRoiExcel(file, roiFilters.period_code || '2026-W52')
    roiReport.value = data
    syncLockTargetsFromReport(data)
    return {
      successSummary: `四渠道投放明细导入成功：${data.period_code} 共 ${data.channel_metrics.length} 个渠道，综合 ROI ${data.blended_roi ?? '—'}`,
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

function openRoiManualDrawer(): void {
  roiManualError.value = ''
  roiManualDirty.value = false
  roiManualForm.period_code = roiFilters.period_code || '2026-W52'
  roiManualDrawerVisible.value = true
}

function addRoiManualRow(): void {
  roiManualForm.ad_rows.push({
    stat_date: '2026-12-25',
    platform_code: 'WECHAT_HEAT',
    ad_cost_amt: '0.00',
    gross_gmv_amt: '0.00',
    impressions_cnt: 0,
    clicks_cnt: 0,
    paid_orders_cnt: 0,
  })
  roiManualDirty.value = true
}

function removeRoiManualRow(idx: number): void {
  if (roiManualForm.ad_rows.length <= 1) {
    return
  }
  roiManualForm.ad_rows.splice(idx, 1)
  roiManualDirty.value = true
}

async function handleSubmitRoiManual(): Promise<void> {
  roiManualError.value = ''
  roiManualSubmitting.value = true
  const targetPeriod = roiManualForm.period_code.trim()
  const matchedRoiVersion =
    roiReport.value &&
    roiReport.value.report_id !== null &&
    roiReport.value.period_code === targetPeriod
      ? roiReport.value.version
      : undefined
  try {
    const data = await analyzeOrConfirmAdRoi(
      {
        action: 'IMPORT_ANALYZE',
        period_code: targetPeriod,
        ad_rows: roiManualForm.ad_rows,
        version: matchedRoiVersion,
      },
      {
        onConflictResolved: (resolved) => {
          roiReport.value = resolved
          roiManualDrawerVisible.value = false
        },
      },
    )
    roiReport.value = data
    syncLockTargetsFromReport(data)
    roiManualDirty.value = false
    roiUnsavedGuard.clearSavedDraft()
    roiManualDrawerVisible.value = false
    ElMessage.success(`四渠道投放 ROI 复算完成（${data.period_code}）`)
  } catch (err: unknown) {
    roiManualError.value =
      extractInvalidAdMetricError(err) || (err instanceof Error ? err.message : '提交投放数据失败')
  } finally {
    roiManualSubmitting.value = false
  }
}

async function handlePublishRoiReport(): Promise<void> {
  if (!roiReport.value) {
    return
  }
  try {
    const data = await analyzeOrConfirmAdRoi({
      action: 'PUBLISH_REPORT',
      period_code: roiReport.value.period_code,
      version: roiReport.value.version,
    })
    roiReport.value = data
    ElMessage.success(`投放 ROI 周报 ${data.period_code} 已正式发布给总经理驾驶舱`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '发布投放周报失败')
  }
}

function openLockTargetsModal(): void {
  lock40302Error.value = ''
  lockGeneralError.value = ''
  if (roiReport.value) {
    syncLockTargetsFromReport(roiReport.value)
  }
  lockModalVisible.value = true
}

async function handleConfirmLockRoiTargets(): Promise<void> {
  lock40302Error.value = ''
  lockGeneralError.value = ''
  lockSubmitting.value = true
  try {
    const targetsPayload: Record<string, string> = {
      QIANCHUAN_CARD: Number(lockTargetsForm.QIANCHUAN_CARD).toFixed(2),
      ZHITONGCHE: Number(lockTargetsForm.ZHITONGCHE).toFixed(2),
      YINLI_MOFANG: Number(lockTargetsForm.YINLI_MOFANG).toFixed(2),
      WECHAT_HEAT: Number(lockTargetsForm.WECHAT_HEAT).toFixed(2),
    }
    const data = await lockAdRoiTargets(
      {
        roi_targets: targetsPayload,
        period_code: roiFilters.period_code || roiReport.value?.period_code,
        rule_version: roiReport.value?.rule_version || undefined,
      },
      {
        onConflictResolved: (resolved) => {
          roiReport.value = resolved
          lockModalVisible.value = false
        },
      },
    )
    roiReport.value = data
    syncLockTargetsFromReport(data)
    lockModalVisible.value = false
    ElMessage.success('总经理已正式签章锁定四渠道 ROI 目标基准，已写入防篡改审计日志')
  } catch (err: unknown) {
    const gmErr = extractGmOnlyRoiLockError(err)
    if (gmErr) {
      lock40302Error.value = gmErr
      return
    }
    lockGeneralError.value = err instanceof Error ? err.message : '确认锁定 ROI 目标失败'
  } finally {
    lockSubmitting.value = false
  }
}

function funnelTagType(tag: string): 'success' | 'warning' | 'danger' | 'info' {
  if (tag === 'HEALTHY') {
    return 'success'
  }
  if (tag === 'ZERO_CONVERSION') {
    return 'danger'
  }
  if (tag === 'LOW_CTR_CREATIVE' || tag === 'LOW_CVR_LANDING' || tag === 'BELOW_ROI_TARGET') {
    return 'warning'
  }
  return 'info'
}

function funnelTagLabel(tag: string): string {
  const map: Record<string, string> = {
    HEALTHY: '漏斗健康达标',
    ZERO_CONVERSION: '花钱零成交 (置顶预警)',
    LOW_CTR_CREATIVE: 'CTR偏低 · 优化创意素材',
    LOW_CVR_LANDING: 'CVR偏低 · 优化详情/尺码库存',
    BELOW_ROI_TARGET: 'ROI低于目标 · 调优出价',
    NO_SPEND: '本期无投放消耗',
  }
  return map[tag] ?? tag
}

const roiBenchmarkChartOption = computed<ECBasicOption | null>(() => {
  const rpt = roiReport.value
  if (!rpt || rpt.channel_metrics.length === 0) {
    return null
  }
  const labels = rpt.channel_metrics.map((m) => m.platform_label || m.platform_code)
  const actuals = rpt.channel_metrics.map((m) => Number(m.actual_roi ?? 0))
  const targets = rpt.channel_metrics.map((m) => Number(m.target_roi ?? 0))

  return {
    tooltip: { trigger: 'axis' },
    legend: { data: ['实际 ROI', '目标 ROI'], top: 4 },
    grid: { left: 48, right: 20, top: 42, bottom: 32 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', name: 'ROI(倍)' },
    series: [
      { name: '实际 ROI', type: 'bar', data: actuals, itemStyle: { color: '#2563eb' } },
      { name: '目标 ROI', type: 'bar', data: targets, itemStyle: { color: '#f59e0b' } },
    ],
  }
})

const adFunnelChartOption = computed<ECBasicOption | null>(() => {
  const rpt = roiReport.value
  if (!rpt || rpt.channel_metrics.length === 0) {
    return null
  }
  const totalImp = rpt.channel_metrics.reduce((acc, m) => acc + (m.impressions || 0), 0)
  const totalClk = rpt.channel_metrics.reduce((acc, m) => acc + (m.clicks || 0), 0)
  const totalOrd = rpt.channel_metrics.reduce((acc, m) => acc + (m.paid_orders || 0), 0)
  if (totalImp === 0 && totalClk === 0 && totalOrd === 0) {
    return null
  }
  return {
    tooltip: { trigger: 'item' },
    series: [
      {
        name: '四渠道投放转化漏斗',
        type: 'funnel',
        left: '12%',
        width: '76%',
        top: 18,
        bottom: 18,
        label: { show: true, position: 'inside' },
        data: [
          { value: totalImp, name: `曝光量 (${totalImp})` },
          { value: totalClk, name: `点击量 (${totalClk})` },
          { value: totalOrd, name: `成交笔数 (${totalOrd})` },
        ],
      },
    ],
  }
})

const provisionalTargetsText = computed<string>(() => {
  const targets = roiReport.value?.roi_targets
  return AD_PLATFORMS.map((p) => `${p.label} ${targets?.[p.code] ?? p.defaultTarget}`).join(' / ')
})

onMounted(() => {
  if (canReadSales.value) {
    void fetchSalesSummary()
  }
  if (canAnalyzeAdRoi.value) {
    void fetchAdRoiSummary()
  }
})
</script>

<template>
  <div class="business-reports-page" data-testid="business-reports-page">
    <!-- 顶部横幅 -->
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-002</span>
          <span class="rule-badge">
            RULE-006 零目标防除零 · RULE-008 四渠道 ROI 漏斗 · 仅总经理可锁定 ROI 目标 (40302) · RULE-036 零成本泄漏
          </span>
        </div>
        <h2 class="page-title">经营汇总报表中心（渠道销售 / 五大竞品 / 四渠道投放 ROI）</h2>
        <p class="page-subtitle">
          统一口径核算多渠道净销售额与业绩缺口、监控五大竞品旗舰店动态、实时复算四渠道投放 ROI 与转化漏斗并输出 AI 归因优化建议。
        </p>
      </div>
      <div class="hero-actions">
        <el-button plain @click="router.push('/cockpit')">返回总经理驾驶舱</el-button>
      </div>
    </section>

    <el-tabs v-model="activeTab" type="border-card" data-testid="page002-tabs">
      <!-- ==================== Tab 1: 各渠道销售完成度与缺口 (API-005) ==================== -->
      <el-tab-pane label="1. 各渠道销售完成度与缺口 (日/周/月 · API-005)" name="sales">
        <div class="tab-body" data-testid="tab-sales-report">
          <div class="toolbar-row">
            <div class="filter-group">
              <el-radio-group
                v-model="salesFilters.period_type"
                size="small"
                data-testid="sales-period-switcher"
                @change="handlePeriodTypeChange"
              >
                <el-radio-button value="DAILY" data-testid="period-btn-DAILY">日报</el-radio-button>
                <el-radio-button value="WEEKLY" data-testid="period-btn-WEEKLY">周报</el-radio-button>
                <el-radio-button value="MONTHLY" data-testid="period-btn-MONTHLY">月报</el-radio-button>
              </el-radio-group>

              <el-input
                v-model="salesFilters.period_code"
                size="small"
                placeholder="周期编码 (如 2026-12-25)"
                style="width: 155px"
                data-testid="sales-period-code-input"
                @keyup.enter="fetchSalesSummary"
              />

              <el-select
                v-model="salesFilters.channel_code"
                size="small"
                placeholder="全部渠道"
                clearable
                style="width: 125px"
                @change="fetchSalesSummary"
              >
                <el-option
                  v-for="ch in SALES_CHANNELS"
                  :key="ch.code"
                  :label="ch.label"
                  :value="ch.code"
                />
              </el-select>

              <el-button size="small" plain :icon="Refresh" :loading="loadingSales" @click="fetchSalesSummary">
                查询汇总
              </el-button>
            </div>

            <div class="btn-group">
              <el-button
                size="small"
                plain
                :icon="Download"
                data-testid="download-sales-template-btn"
                @click="handleDownloadSalesTemplate"
              >
                下载销售模板
              </el-button>
              <el-button
                v-perm="'reports:sales:upload'"
                size="small"
                type="primary"
                plain
                :icon="Upload"
                data-testid="open-sales-import-btn"
                @click="salesImportVisible = true"
              >
                上传 Excel 并 AI 汇总
              </el-button>
              <el-button
                v-perm="'reports:sales:upload'"
                size="small"
                type="primary"
                :icon="Edit"
                data-testid="open-sales-manual-btn"
                @click="openSalesManualDrawer"
              >
                手工录入 / 修订
              </el-button>
            </div>
          </div>

          <el-alert v-if="salesError" :title="salesError" type="error" show-icon />

          <!-- 合计 KPI 卡 -->
          <div v-if="salesReport" class="kpi-row-4" data-testid="sales-kpi-strip">
            <div class="kpi-box">
              <span class="kpi-label">合计目标销售额</span>
              <strong class="kpi-val mono">¥{{ salesReport.total_target_amt }}</strong>
            </div>
            <div class="kpi-box">
              <span class="kpi-label">合计净销售额 (GMV - 退款)</span>
              <strong class="kpi-val mono text-primary" data-testid="sales-total-net">
                ¥{{ salesReport.total_net_sales_amt }}
              </strong>
            </div>
            <div class="kpi-box">
              <span class="kpi-label">综合目标完成率</span>
              <strong class="kpi-val mono" data-testid="sales-total-rate">
                {{
                  salesReport.total_completion_rate !== null
                    ? `${salesReport.total_completion_rate}%`
                    : '未设目标'
                }}
              </strong>
            </div>
            <div class="kpi-box is-warn">
              <span class="kpi-label">合计业绩缺口</span>
              <strong class="kpi-val mono text-danger" data-testid="sales-total-gap">
                ¥{{ salesReport.total_gap_amount }}
              </strong>
            </div>
          </div>

          <!-- 渠道销售完成度与缺口表 -->
          <el-table
            v-loading="loadingSales"
            :data="salesReport?.summary_table ?? []"
            border
            stripe
            size="small"
            data-testid="sales-summary-table"
          >
            <el-table-column prop="channel_label" label="渠道" width="120">
              <template #default="{ row }">
                <strong>{{ row.channel_label || row.channel_code }}</strong>
              </template>
            </el-table-column>
            <el-table-column prop="target_amt" label="目标销售额(元)" width="135" align="right">
              <template #default="{ row }">
                <span class="mono">¥{{ row.target_amt }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="gross_gmv_amt" label="支付GMV(元)" width="130" align="right">
              <template #default="{ row }">
                <span class="mono">¥{{ row.gross_gmv_amt }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="refund_amt" label="审结退款(元)" width="125" align="right">
              <template #default="{ row }">
                <span class="mono">¥{{ row.refund_amt }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="net_sales_amt" label="净销售额(元)" width="135" align="right">
              <template #default="{ row }">
                <strong class="mono" :data-testid="`sales-net-${row.channel_code}`">
                  ¥{{ row.net_sales_amt }}
                </strong>
              </template>
            </el-table-column>
            <el-table-column label="业绩完成度" min-width="210">
              <template #default="{ row }">
                <div :data-testid="`sales-rate-${row.channel_code}`">
                  <el-tag v-if="row.completion_rate === null" type="info" effect="plain" size="small">
                    未设目标
                  </el-tag>
                  <div v-else class="progress-cell">
                    <el-progress
                      :percentage="clampProgressPct(row.completion_rate)"
                      :status="completionProgressStatus(row.completion_rate)"
                      :stroke-width="10"
                      :show-text="false"
                      style="flex: 1"
                    />
                    <span class="mono">{{ row.completion_rate }}%</span>
                  </div>
                </div>
              </template>
            </el-table-column>
            <el-table-column label="业绩缺口 / 超额" width="150" align="right">
              <template #default="{ row }">
                <span
                  v-if="Number(row.gap_amount) > 0"
                  class="mono text-danger"
                  :data-testid="`sales-gap-${row.channel_code}`"
                >
                  缺口 ¥{{ row.gap_amount }}
                </span>
                <span
                  v-else-if="Number(row.excess_amount) > 0"
                  class="mono text-success"
                  :data-testid="`sales-gap-${row.channel_code}`"
                >
                  超额 +¥{{ row.excess_amount }}
                </span>
                <span v-else class="mono" :data-testid="`sales-gap-${row.channel_code}`">¥0.00</span>
              </template>
            </el-table-column>
            <el-table-column label="达标状态" width="135" align="center">
              <template #default="{ row }">
                <el-tag :type="salesStatusTagType(row.status_tag)" size="small">
                  {{ salesStatusLabel(row.status_tag) }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>

          <!-- ECharts 目标 vs 净销 vs 缺口图 + AI 归因草稿区 -->
          <div class="viz-and-ai-grid">
            <el-card shadow="never" class="sub-card">
              <template #header>
                <strong>各渠道目标 vs 净销售额与业绩缺口对比图</strong>
              </template>
              <EChartPanel
                :option="salesChartOption"
                :loading="loadingSales"
                height="280px"
                test-id="sales-trend-chart"
                empty-text="上传或录入当期销售数据后自动渲染渠道对比图表"
              />
            </el-card>

            <el-card shadow="never" class="sub-card" data-testid="sales-ai-diagnosis">
              <template #header>
                <div class="sub-card-head">
                  <strong>AI 业绩缺口归因与应对草稿</strong>
                  <el-tag
                    v-if="salesReport?.degraded_to_manual"
                    type="warning"
                    effect="dark"
                    size="small"
                    data-testid="sales-degraded-badge"
                  >
                    已降级为结构化规则草稿
                  </el-tag>
                  <el-tag v-else type="info" effect="plain" size="small">AI 辅助草稿 · 人工复核</el-tag>
                </div>
              </template>
              <p class="ai-draft-text">
                {{
                  salesReport?.ai_diagnosis_draft ||
                    '请上传各渠道销售日报/周报/月报模板，系统将按净销售额 = 支付 GMV - 当期审结退款自动汇总并生成业绩缺口归因建议。'
                }}
              </p>
            </el-card>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 2: 五大竞品分析周/月报 (DEV-032 扩展槽位) ==================== -->
      <el-tab-pane label="2. 五大竞品分析周/月报 (API-006)" name="competitor">
        <div class="tab-body" data-testid="tab-competitor-slot">
          <el-alert
            type="info"
            show-icon
            :closable="false"
            title="五大核心女装旗舰店监测对标（JNBY / AP / 致知 / 麦檬 / moco）"
            description="本页签已预留标准化竞品白名单与周/月报分析插槽，将在 DEV-032（API-006）中接入价格/销量/活动/评价多维对标与 AI 应对方案。"
          />
          <div class="competitor-chips">
            <el-tag v-for="brand in ['JNBY', 'AP', '致知', '麦檬', 'moco']" :key="brand" size="large">
              {{ brand }} 旗舰店
            </el-tag>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 3: 四渠道投放效果 ROI 与转化漏斗周报 (API-007) ==================== -->
      <el-tab-pane label="3. 四渠道投放效果与 ROI 漏斗周报 (API-007)" name="ad-roi">
        <div class="tab-body" data-testid="tab-ad-roi-report">
          <!-- ROI 目标状态条 (暂定 vs 总经理已确认锁定) -->
          <div
            v-if="roiReport && !roiReport.target_confirmed_by_gm"
            class="warn-banner"
            data-testid="roi-provisional-banner"
          >
            <div class="banner-inline">
              <el-icon><WarningFilled /></el-icon>
              <span>
                <strong>待总经理确认 ROI 基准目标：</strong>当前暂按组长填报值（{{
                  provisionalTargetsText
                }}），须由总经理签章确认锁定！
              </span>
            </div>
          </div>
          <div
            v-else-if="roiReport && roiReport.target_confirmed_by_gm"
            class="confirmed-banner"
            data-testid="roi-confirmed-badge"
          >
            <el-icon><Lock /></el-icon>
            <span>
              <strong>总经理已正式锁定四渠道 ROI 目标基准：</strong>{{ provisionalTargetsText }}
            </span>
          </div>

          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="roiFilters.period_code"
                size="small"
                placeholder="统计周次 (如 2026-W52)"
                style="width: 150px"
                data-testid="roi-period-code-input"
                @keyup.enter="fetchAdRoiSummary"
              />
              <el-select
                v-model="roiFilters.platform_code"
                size="small"
                placeholder="全部四渠道"
                clearable
                style="width: 145px"
                @change="fetchAdRoiSummary"
              >
                <el-option
                  v-for="p in AD_PLATFORMS"
                  :key="p.code"
                  :label="p.label"
                  :value="p.code"
                />
              </el-select>
              <el-button size="small" plain :icon="Refresh" :loading="loadingRoi" @click="fetchAdRoiSummary">
                刷新周报
              </el-button>
            </div>

            <div class="btn-group">
              <!-- 总经理专属锁定按钮 (v-perm 物理隔离非总经理角色) -->
              <el-button
                v-perm="'reports:ad_roi:lock_target'"
                size="small"
                type="danger"
                :icon="Lock"
                data-testid="gm-lock-roi-btn"
                @click="openLockTargetsModal"
              >
                确认锁定 ROI 目标
              </el-button>
              <el-tag
                v-if="!canLockRoiTarget"
                size="small"
                type="info"
                effect="plain"
                data-testid="roi-gm-only-hint"
              >
                需总经理权限确认锁定 ROI 目标
              </el-tag>
              <el-button
                size="small"
                plain
                :icon="Download"
                data-testid="download-roi-template-btn"
                @click="handleDownloadRoiTemplate"
              >
                下载投放模板
              </el-button>
              <el-button
                v-perm="'reports:ad_roi:analyze'"
                size="small"
                type="primary"
                plain
                :icon="Upload"
                data-testid="open-roi-import-btn"
                @click="roiImportVisible = true"
              >
                导入四渠道投放明细
              </el-button>
              <el-button
                v-perm="'reports:ad_roi:analyze'"
                size="small"
                type="primary"
                :icon="Edit"
                data-testid="open-roi-manual-btn"
                @click="openRoiManualDrawer"
              >
                手工录入 / 修订
              </el-button>
              <el-button
                v-if="roiReport && roiReport.status !== 'PUBLISHED'"
                v-perm="['reports:ad_roi:analyze', 'reports:ad_roi:lock_target']"
                size="small"
                type="success"
                plain
                :icon="Check"
                data-testid="publish-roi-btn"
                @click="handlePublishRoiReport"
              >
                发布周报
              </el-button>
            </div>
          </div>

          <el-alert v-if="roiError" :title="roiError" type="error" show-icon />

          <!-- 四渠道投放 KPI 汇总条 -->
          <div v-if="roiReport" class="kpi-row-3" data-testid="roi-kpi-strip">
            <div class="kpi-box">
              <span class="kpi-label">四渠道总广告消耗</span>
              <strong class="kpi-val mono">¥{{ roiReport.total_cost }}</strong>
            </div>
            <div class="kpi-box">
              <span class="kpi-label">四渠道总投放成交额</span>
              <strong class="kpi-val mono text-primary">¥{{ roiReport.total_gmv }}</strong>
            </div>
            <div class="kpi-box">
              <span class="kpi-label">四渠道综合投放 ROI</span>
              <strong class="kpi-val mono" data-testid="roi-blended-val">
                {{ roiReport.blended_roi ?? '—' }}
              </strong>
            </div>
          </div>

          <!-- 四渠道 ROI 与转化漏斗对比表 -->
          <el-table
            v-loading="loadingRoi"
            :data="roiReport?.channel_metrics ?? []"
            border
            stripe
            size="small"
            data-testid="ad-roi-metrics-table"
          >
            <el-table-column prop="platform_label" label="投放渠道" width="125">
              <template #default="{ row }">
                <strong>{{ row.platform_label || row.platform_code }}</strong>
              </template>
            </el-table-column>
            <el-table-column prop="cost" label="消耗(元)" width="110" align="right">
              <template #default="{ row }">
                <span class="mono">¥{{ row.cost }}</span>
              </template>
            </el-table-column>
            <el-table-column prop="gmv" label="成交额(元)" width="120" align="right">
              <template #default="{ row }">
                <span class="mono">¥{{ row.gmv }}</span>
              </template>
            </el-table-column>
            <el-table-column label="实际 ROI" width="105" align="right">
              <template #default="{ row }">
                <strong
                  class="mono"
                  :class="{
                    'text-danger': row.is_zero_conversion,
                    'text-warn': !row.is_zero_conversion && row.is_below_target,
                    'text-success': !row.is_below_target && row.actual_roi !== null,
                  }"
                  :data-testid="`roi-actual-${row.platform_code}`"
                >
                  {{ row.actual_roi ?? '—' }}
                </strong>
              </template>
            </el-table-column>
            <el-table-column label="目标 ROI" width="95" align="right">
              <template #default="{ row }">
                <span class="mono" :data-testid="`roi-target-${row.platform_code}`">
                  {{ row.target_roi }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="达标差值" width="100" align="right">
              <template #default="{ row }">
                <span
                  class="mono"
                  :class="{
                    'text-danger': row.roi_diff !== null && Number(row.roi_diff) < 0,
                    'text-success': row.roi_diff !== null && Number(row.roi_diff) >= 0,
                  }"
                  :data-testid="`roi-diff-${row.platform_code}`"
                >
                  {{
                    row.roi_diff !== null
                      ? `${Number(row.roi_diff) > 0 ? '+' : ''}${row.roi_diff}`
                      : '—'
                  }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="CTR / CVR" width="135" align="center">
              <template #default="{ row }">
                <span class="mono">
                  {{ row.ctr !== null ? `${row.ctr}%` : '—' }} /
                  {{ row.cvr !== null ? `${row.cvr}%` : '—' }}
                </span>
              </template>
            </el-table-column>
            <el-table-column label="漏斗诊断标签" min-width="185" align="center">
              <template #default="{ row }">
                <el-tag
                  :type="funnelTagType(row.funnel_issue_tag)"
                  :effect="row.is_zero_conversion ? 'dark' : 'light'"
                  size="small"
                  :data-testid="`roi-funnel-tag-${row.platform_code}`"
                >
                  {{ funnelTagLabel(row.funnel_issue_tag) }}
                </el-tag>
              </template>
            </el-table-column>
          </el-table>

          <!-- 双 ECharts 图：ROI 对标柱状图 + 转化漏斗图 -->
          <div class="charts-two-col">
            <el-card shadow="never" class="sub-card">
              <template #header>
                <strong>四渠道实际 ROI vs 目标 ROI 对标图</strong>
              </template>
              <EChartPanel
                :option="roiBenchmarkChartOption"
                :loading="loadingRoi"
                height="280px"
                test-id="ad-roi-benchmark-chart"
                empty-text="导入或录入四渠道投放数据后渲染 ROI 对标柱状图"
              />
            </el-card>
            <el-card shadow="never" class="sub-card">
              <template #header>
                <strong>四渠道曝光 → 点击 → 成交转化漏斗</strong>
              </template>
              <EChartPanel
                :option="adFunnelChartOption"
                :loading="loadingRoi"
                height="280px"
                test-id="ad-funnel-chart"
                empty-text="暂无曝光/点击/成交数据"
              />
            </el-card>
          </div>

          <!-- AI 投放漏斗优化建议区 -->
          <el-card shadow="never" class="sub-card" data-testid="ad-roi-ai-advice">
            <template #header>
              <div class="sub-card-head">
                <strong>AI 投放漏斗优化建议草稿（经投放负责人复核发布）</strong>
                <el-tag
                  v-if="roiReport?.degraded_to_manual"
                  type="warning"
                  effect="dark"
                  size="small"
                  data-testid="roi-degraded-badge"
                >
                  已降级为结构化规则草稿
                </el-tag>
                <el-tag v-else type="info" effect="plain" size="small">AI 辅助草稿</el-tag>
              </div>
            </template>
            <p class="ai-draft-text">
              {{
                roiReport?.ai_opt_advice ||
                  '请导入千川商品卡 / 直通车 / 引力魔方 / 视频号加热周度明细，系统将自动定位 CTR/CVR 漏斗短板并生成优化建议。'
              }}
            </p>
          </el-card>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 销售 Excel 上传抽屉 -->
    <ExcelImportDrawer
      v-model="salesImportVisible"
      title="上传各渠道销售标准报表并 AI 汇总 (API-005)"
      description="支持 .xlsx / .csv，字段口径统一按 净销售额 = 支付GMV - 当期审结退款；缺列或负值将精确定位行号与列名报错。"
      accept=".xlsx,.csv"
      :template-columns="[
        'stat_date',
        'channel_code',
        'target_sales_amt',
        'gross_gmv_amt',
        'refund_amt',
      ]"
      :upload-handler="uploadSalesExcelHandler"
    />

    <!-- 投放 ROI Excel 上传抽屉 -->
    <ExcelImportDrawer
      v-model="roiImportVisible"
      title="上传四渠道投放效果明细周报 (API-007)"
      description="支持 .xlsx / .csv，自动按纯 Decimal 复算实际 ROI / CTR / CVR 并对标四渠道 ROI 目标，花钱零成交计划自动置顶预警。"
      accept=".xlsx,.csv"
      :template-columns="[
        'stat_date',
        'platform_code',
        'ad_cost_amt',
        'gross_gmv_amt',
        'impressions_cnt',
        'clicks_cnt',
        'paid_orders_cnt',
      ]"
      :upload-handler="uploadAdRoiExcelHandler"
    />

    <!-- 销售手工录入抽屉 -->
    <el-drawer
      v-model="salesManualDrawerVisible"
      title="手工录入 / 修订渠道销售数据 (API-005)"
      size="640px"
      data-testid="sales-manual-drawer"
    >
      <el-alert v-if="salesManualError" :title="salesManualError" type="error" show-icon style="margin-bottom: 10px" />
      <el-form label-position="top" size="small">
        <div class="drawer-two-col">
          <el-form-item label="统计周期编码">
            <el-input
              v-model="salesManualForm.period_code"
              data-testid="sales-manual-period-input"
              @input="salesManualDirty = true"
            />
          </el-form-item>
          <el-form-item label="保存并发布">
            <el-checkbox v-model="salesManualForm.publish" @change="salesManualDirty = true">
              直接发布至总经理驾驶舱
            </el-checkbox>
          </el-form-item>
        </div>
        <div
          v-for="(row, idx) in salesManualForm.rows"
          :key="idx"
          class="manual-row-grid"
        >
          <el-input v-model="row.stat_date" placeholder="日期" @input="salesManualDirty = true" />
          <el-select v-model="row.channel_code" @change="salesManualDirty = true">
            <el-option v-for="ch in SALES_CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
          </el-select>
          <el-input v-model="row.target_sales_amt" placeholder="目标额" @input="salesManualDirty = true" />
          <el-input v-model="row.gross_gmv_amt" placeholder="GMV" @input="salesManualDirty = true" />
          <el-input v-model="row.refund_amt" placeholder="退款额" @input="salesManualDirty = true" />
          <el-button
            :icon="Delete"
            circle
            plain
            type="danger"
            :disabled="salesManualForm.rows.length <= 1"
            @click="removeSalesManualRow(idx)"
          />
        </div>
        <el-button size="small" plain :icon="Plus" @click="addSalesManualRow">增加渠道行</el-button>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="salesManualDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="salesManualSubmitting"
            data-testid="submit-sales-manual-btn"
            @click="handleSubmitSalesManual"
          >
            保存并 AI 汇总
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 投放 ROI 手工录入抽屉 -->
    <el-drawer
      v-model="roiManualDrawerVisible"
      title="手工录入 / 修订四渠道投放明细 (API-007)"
      size="720px"
      data-testid="roi-manual-drawer"
    >
      <el-alert v-if="roiManualError" :title="roiManualError" type="error" show-icon style="margin-bottom: 10px" />
      <el-form label-position="top" size="small">
        <el-form-item label="统计周次 (如 2026-W52)">
          <el-input v-model="roiManualForm.period_code" @input="roiManualDirty = true" />
        </el-form-item>
        <div v-for="(row, idx) in roiManualForm.ad_rows" :key="idx" class="roi-row-grid">
          <el-select v-model="row.platform_code" @change="roiManualDirty = true">
            <el-option v-for="p in AD_PLATFORMS" :key="p.code" :label="p.label" :value="p.code" />
          </el-select>
          <el-input v-model="row.ad_cost_amt" placeholder="消耗(元)" @input="roiManualDirty = true" />
          <el-input v-model="row.gross_gmv_amt" placeholder="成交额(元)" @input="roiManualDirty = true" />
          <el-input-number v-model="row.impressions_cnt" :min="0" :controls="false" @change="roiManualDirty = true" />
          <el-input-number v-model="row.clicks_cnt" :min="0" :controls="false" @change="roiManualDirty = true" />
          <el-input-number v-model="row.paid_orders_cnt" :min="0" :controls="false" @change="roiManualDirty = true" />
          <el-button
            :icon="Delete"
            circle
            plain
            type="danger"
            :disabled="roiManualForm.ad_rows.length <= 1"
            @click="removeRoiManualRow(idx)"
          />
        </div>
        <el-button size="small" plain :icon="Plus" @click="addRoiManualRow">增加投放行</el-button>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="roiManualDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="roiManualSubmitting"
            data-testid="submit-roi-manual-btn"
            @click="handleSubmitRoiManual"
          >
            复算 ROI 漏斗
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 总经理正式锁定四渠道 ROI 目标弹窗 (API-007 PUT /targets, 40302 + 40901) -->
    <el-dialog
      v-model="lockModalVisible"
      title="总经理正式确认并锁定四渠道 ROI 目标基准 (SUM-016)"
      width="500px"
      data-testid="gm-lock-roi-dialog"
    >
      <div v-if="lock40302Error" class="error-banner-red" data-testid="roi-40302-banner">
        <strong>40302 仅总经理授权拦截：</strong>{{ lock40302Error }}
      </div>
      <el-alert
        v-if="lockGeneralError"
        :title="lockGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />
      <p class="sub-line" style="margin-bottom: 12px">
        确认锁定四渠道 ROI 目标基准后，系统将更新 <code>SUM-016</code> 参数并写入防篡改审计日志，同时重算本周达标状态并移除“待总经理确认”角标。
      </p>
      <el-form label-width="120px" size="small">
        <el-form-item
          v-for="plat in AD_PLATFORMS"
          :key="plat.code"
          :label="`${plat.label} ROI`"
        >
          <el-input-number
            v-model="lockTargetsForm[plat.code]"
            :min="0.1"
            :max="200"
            :step="0.5"
            :precision="2"
            :data-testid="`lock-target-${plat.code}`"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button :icon="Close" @click="lockModalVisible = false">取消</el-button>
        <el-button
          type="danger"
          :icon="Lock"
          :loading="lockSubmitting"
          data-testid="confirm-lock-roi-btn"
          @click="handleConfirmLockRoiTargets"
        >
          确认锁定并签章
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.business-reports-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #eff6ff 100%);
  border: 1px solid #bfdbfe;
  border-radius: 12px;
}

.hero-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.page-id-badge {
  font-size: 12px;
  font-weight: 700;
  color: #1d4ed8;
  background: #dbeafe;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  font-weight: 600;
  color: #1e40af;
  background: #e0e7ff;
  padding: 2px 10px;
  border-radius: 999px;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.page-subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #475569;
}

.tab-body {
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

.kpi-row-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.kpi-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.kpi-box {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kpi-box.is-warn {
  background: #fef2f2;
  border-color: #fecaca;
}

.kpi-label {
  font-size: 12px;
  color: #64748b;
}

.kpi-val {
  font-size: 20px;
  font-weight: 800;
  color: #0f172a;
}

.progress-cell {
  display: flex;
  align-items: center;
  gap: 8px;
}

.viz-and-ai-grid,
.charts-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.sub-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.sub-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ai-draft-text {
  margin: 0;
  white-space: pre-wrap;
  line-height: 1.65;
  font-size: 13px;
  color: #1e293b;
}

.competitor-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.warn-banner {
  padding: 10px 14px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  font-size: 13px;
}

.confirmed-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #4ade80;
  color: #166534;
  font-size: 13px;
}

.banner-inline {
  display: flex;
  align-items: center;
  gap: 6px;
}

.error-banner-red {
  padding: 10px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #f87171;
  color: #991b1b;
  font-size: 13px;
  margin-bottom: 10px;
}

.drawer-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.manual-row-grid {
  display: grid;
  grid-template-columns: 1.1fr 1fr 1fr 1fr 1fr 36px;
  gap: 6px;
  align-items: center;
  margin-bottom: 8px;
}

.roi-row-grid {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr 1fr 0.9fr 0.9fr 36px;
  gap: 6px;
  align-items: center;
  margin-bottom: 8px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.sub-line {
  font-size: 12px;
  color: #64748b;
}

.text-primary {
  color: #1d4ed8;
}

.text-danger {
  color: #dc2626;
}

.text-warn {
  color: #d97706;
}

.text-success {
  color: #15803d;
}

@media (max-width: 1024px) {
  .kpi-row-4,
  .kpi-row-3,
  .viz-and-ai-grid,
  .charts-two-col {
    grid-template-columns: 1fr;
  }
}
</style>
