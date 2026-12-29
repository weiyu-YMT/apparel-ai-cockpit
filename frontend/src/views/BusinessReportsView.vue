<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  ArrowDown,
  Check,
  Close,
  Delete,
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
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import CompetitorReportPanel from '@/components/CompetitorReportPanel.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { shouldAnimateRouteEnter } from '@/composables/useAtelierMotion'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import {
  AJ_CHANNEL_CHART_COLORS,
  AJ_JEWEL_PALETTE,
  buildAjBarGradient,
  buildAjSmoothLineSeries,
  buildAjTooltip,
} from '@/utils/ajCharts'
import { useCrossPageFlow } from '@/utils/crossPageFlows'

type ReportsTabKey = 'sales' | 'competitor' | 'ad-roi'

const route = useRoute()
const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const animateEnter = shouldAnimateRouteEnter('page002-reports')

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

const reportTabOptions: AjSegmentedOption[] = [
  { value: 'sales', label: '渠道销售缺口', testId: 'reports-tab-sales' },
  { value: 'competitor', label: '五大竞品周报', testId: 'reports-tab-competitor' },
  { value: 'ad-roi', label: '四渠道投放 ROI', testId: 'reports-tab-ad-roi' },
]

const canLockRoiTarget = computed<boolean>(() => authStore.hasPerm('reports:ad_roi:lock_target'))
const canReadSales = computed<boolean>(() =>
  authStore.hasPerm(['reports:sales:read', 'reports:sales:upload']),
)
const canAnalyzeAdRoi = computed<boolean>(() =>
  authStore.hasPerm(['reports:ad_roi:analyze', 'reports:ad_roi:lock_target']),
)

// =========================================================================
// Tab 1: 渠道销售日报/周报/月报与业绩缺口
// =========================================================================
const loadingSales = ref<boolean>(false)
const salesError = ref<string>('')
const salesReport = ref<SalesReportResponse | null>(null)
const salesImportVisible = ref<boolean>(false)
const salesManualDrawerVisible = ref<boolean>(false)
const salesManualSubmitting = ref<boolean>(false)
const salesManualDirty = ref<boolean>(false)
const salesManualError = ref<string>('')
const salesAiExpanded = ref<boolean>(false)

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
      successSummary: `销售报表导入成功：${data.period_code} 共 ${data.summary_table.length} 个渠道，合计净销 ¥${data.total_net_sales_amt}`,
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

function salesProgressColor(rate: string | null): string {
  if (rate === null) return '#A8A39B'
  const val = Number(rate)
  if (val >= 80) return '#00A67E'
  if (val >= 60) return '#FFB800'
  return '#E5484D'
}

function salesStatusBadge(tag: string): BadgeStatus {
  if (tag === 'EXCEEDED' || tag === 'NORMAL') return 'success'
  if (tag === 'WARNING') return 'warning'
  if (tag === 'CRITICAL') return 'danger'
  return 'muted'
}

function salesStatusLabel(tag: string): string {
  const map: Record<string, string> = {
    EXCEEDED: '超额达成',
    NORMAL: '正常达标',
    WARNING: '低于80%预警',
    CRITICAL: '严重滞后',
    NO_TARGET: '未设目标',
  }
  return map[tag] ?? tag
}

function channelHexColor(code: string): string {
  if (code === 'TMALL') return AJ_CHANNEL_CHART_COLORS.TMALL
  if (code === 'DOUYIN') return AJ_CHANNEL_CHART_COLORS.DOUYIN
  if (code === 'WECHAT_VIDEO') return AJ_CHANNEL_CHART_COLORS.WECHAT_VIDEO
  if (code === 'XIAOHONGSHU') return AJ_CHANNEL_CHART_COLORS.XIAOHONGSHU
  return AJ_JEWEL_PALETTE[0]
}

const salesChartOption = computed<ECBasicOption | null>(() => {
  const rpt = salesReport.value
  if (!rpt || rpt.summary_table.length === 0) {
    return null
  }
  const channels = rpt.summary_table.map((row) => row.channel_label || row.channel_code)
  const targets = rpt.summary_table.map((row) => Number(row.target_amt || 0))
  const netSales = rpt.summary_table.map((row) => ({
    value: Number(row.net_sales_amt || 0),
    itemStyle: {
      color: buildAjBarGradient(channelHexColor(row.channel_code)),
      borderRadius: [8, 8, 2, 2],
    },
  }))
  const gaps = rpt.summary_table.map((row) => Number(row.gap_amount || 0))

  return {
    tooltip: buildAjTooltip({ trigger: 'axis' }),
    legend: {
      data: ['目标销售额', '净销售额', '业绩缺口'],
      right: 6,
      top: 0,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 56, right: 20, top: 38, bottom: 28 },
    xAxis: {
      type: 'category',
      data: channels,
      axisLine: { lineStyle: { color: '#E6E3DE' } },
      axisTick: { show: false },
      axisLabel: { color: '#5F5A53', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      name: '金额(元)',
      nameTextStyle: { color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', type: 'dashed' } },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    series: [
      {
        name: '目标销售额',
        type: 'bar',
        barMaxWidth: 28,
        data: targets,
        itemStyle: { color: '#D6D2CB', borderRadius: [6, 6, 2, 2] },
      },
      {
        name: '净销售额',
        type: 'bar',
        barMaxWidth: 28,
        data: netSales,
      },
      buildAjSmoothLineSeries({
        name: '业绩缺口',
        data: gaps,
        color: '#E5484D',
        areaOpacity: 0.12,
        showSymbol: true,
      }),
    ],
  }
})

// =========================================================================
// Tab 3: 四渠道投放效果 ROI 与转化漏斗周报
// =========================================================================
const loadingRoi = ref<boolean>(false)
const roiError = ref<string>('')
const roiReport = ref<AdRoiReportResponse | null>(null)
const roiImportVisible = ref<boolean>(false)
const roiAiExpanded = ref<boolean>(false)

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
    ElMessage.success(`投放 ROI 周报 ${data.period_code} 已正式发布`)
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
    ElMessage.success('已签章锁定四渠道 ROI 目标基准')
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

function funnelBadgeStatus(tag: string): BadgeStatus {
  if (tag === 'HEALTHY') return 'success'
  if (tag === 'ZERO_CONVERSION') return 'danger'
  if (tag === 'LOW_CTR_CREATIVE' || tag === 'LOW_CVR_LANDING' || tag === 'BELOW_ROI_TARGET') {
    return 'warning'
  }
  return 'muted'
}

function funnelTagLabel(tag: string): string {
  const map: Record<string, string> = {
    HEALTHY: '漏斗健康达标',
    ZERO_CONVERSION: '花钱零成交 (置顶预警)',
    LOW_CTR_CREATIVE: '点击偏低 · 调优素材',
    LOW_CVR_LANDING: '转化偏低 · 优化详情',
    BELOW_ROI_TARGET: 'ROI 低于目标',
    NO_SPEND: '本期无投放',
  }
  return map[tag] ?? tag
}

function adPlatformHex(code: string): string {
  if (code === 'QIANCHUAN_CARD') return AJ_CHANNEL_CHART_COLORS.DOUYIN
  if (code === 'ZHITONGCHE') return AJ_CHANNEL_CHART_COLORS.TMALL
  if (code === 'YINLI_MOFANG') return AJ_CHANNEL_CHART_COLORS.XIAOHONGSHU
  return AJ_CHANNEL_CHART_COLORS.WECHAT_VIDEO
}

function mapPlatformToChannel(code: string): string {
  if (code === 'QIANCHUAN_CARD') return 'DOUYIN'
  if (code === 'WECHAT_HEAT') return 'WECHAT_VIDEO'
  return 'TMALL'
}

const roiBenchmarkChartOption = computed<ECBasicOption | null>(() => {
  const rpt = roiReport.value
  if (!rpt || rpt.channel_metrics.length === 0) {
    return null
  }
  const labels = rpt.channel_metrics.map((m) => m.platform_label || m.platform_code)
  const actuals = rpt.channel_metrics.map((m) => ({
    value: Number(m.actual_roi ?? 0),
    itemStyle: {
      color: buildAjBarGradient(adPlatformHex(m.platform_code)),
      borderRadius: [8, 8, 2, 2],
    },
  }))
  const targets = rpt.channel_metrics.map((m) => Number(m.target_roi ?? 0))

  return {
    tooltip: buildAjTooltip({ trigger: 'axis' }),
    legend: {
      data: ['实际 ROI', '目标 ROI'],
      right: 6,
      top: 0,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 44, right: 16, top: 38, bottom: 28 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLine: { lineStyle: { color: '#E6E3DE' } },
      axisTick: { show: false },
      axisLabel: { color: '#5F5A53', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      name: 'ROI(倍)',
      nameTextStyle: { color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', type: 'dashed' } },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    series: [
      {
        name: '实际 ROI',
        type: 'bar',
        barMaxWidth: 32,
        data: actuals,
      },
      buildAjSmoothLineSeries({
        name: '目标 ROI',
        data: targets,
        color: '#2D5BFF',
        areaOpacity: 0.1,
        showSymbol: true,
      }),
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
    tooltip: buildAjTooltip({ trigger: 'item' }),
    color: ['#2D5BFF', '#7B5CFF', '#00A67E'],
    series: [
      {
        name: '四渠道投放转化漏斗',
        type: 'funnel',
        left: '10%',
        width: '80%',
        top: 16,
        bottom: 16,
        gap: 4,
        itemStyle: { borderWidth: 0, borderRadius: 6 },
        label: { show: true, position: 'inside', color: '#FFFFFF', fontWeight: 500, fontSize: 12 },
        data: [
          { value: totalImp, name: `曝光量 (${totalImp.toLocaleString('zh-CN')})` },
          { value: totalClk, name: `点击量 (${totalClk.toLocaleString('zh-CN')})` },
          { value: totalOrd, name: `成交笔数 (${totalOrd.toLocaleString('zh-CN')})` },
        ],
      },
    ],
  }
})

interface InlineTextSegment {
  text: string
  kind: 'text' | 'bold' | 'code'
}

function parseRichTextParagraphs(raw: string): InlineTextSegment[][] {
  return raw
    .split(/\r?\n+/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
    .map((line) => {
      const cleaned = line.replace(/^#{1,4}\s+/, '')
      const segments: InlineTextSegment[] = []
      const regex = /\*\*([^*]+)\*\*|`([^`]+)`/g
      let lastIdx = 0
      let match = regex.exec(cleaned)
      while (match !== null) {
        if (match.index > lastIdx) {
          segments.push({ text: cleaned.slice(lastIdx, match.index), kind: 'text' })
        }
        if (match[1] !== undefined) {
          segments.push({ text: match[1], kind: 'bold' })
        } else if (match[2] !== undefined) {
          segments.push({ text: match[2], kind: 'code' })
        }
        lastIdx = regex.lastIndex
        match = regex.exec(cleaned)
      }
      if (lastIdx < cleaned.length) {
        segments.push({
          text: cleaned.slice(lastIdx).replace(/\*\*|`/g, ''),
          kind: 'text',
        })
      }
      return segments.length > 0
        ? segments
        : [{ text: cleaned.replace(/\*\*|`/g, ''), kind: 'text' }]
    })
}

const salesDiagnosisRaw = computed<string>(
  () =>
    salesReport.value?.ai_diagnosis_draft ||
    '上传各渠道销售数据后，系统将按净销售额（GMV 减当期审结退款）自动汇总并生成缺口归因建议。',
)

const salesDiagnosisParagraphs = computed<InlineTextSegment[][]>(() =>
  parseRichTextParagraphs(salesDiagnosisRaw.value),
)

const salesDiagnosisHeadline = computed<string>(() => {
  const firstLine = salesDiagnosisRaw.value.replace(/\*\*|`/g, '').split(/\r?\n+/)[0] ?? ''
  return firstLine.length > 84 ? `${firstLine.slice(0, 84)}…` : firstLine
})

const roiAdviceRaw = computed<string>(
  () =>
    roiReport.value?.ai_opt_advice ||
    '导入千川商品卡、直通车、引力魔方与视频号加热数据后，系统自动诊断漏斗短板与止损项。',
)

const roiAdviceParagraphs = computed<InlineTextSegment[][]>(() =>
  parseRichTextParagraphs(roiAdviceRaw.value),
)

const roiAdviceHeadline = computed<string>(() => {
  const firstLine = roiAdviceRaw.value.replace(/\*\*|`/g, '').split(/\r?\n+/)[0] ?? ''
  return firstLine.length > 84 ? `${firstLine.slice(0, 84)}…` : firstLine
})

const provisionalTargetsText = computed<string>(() => {
  const targets = roiReport.value?.roi_targets
  return AD_PLATFORMS.map((p) => `${p.label} ${targets?.[p.code] ?? p.defaultTarget}`).join(' / ')
})

const pageSubtitle = computed<string>(() => {
  if (activeTab.value === 'competitor') {
    return '五大白名单竞品实采动态与原文追溯'
  }
  if (activeTab.value === 'ad-roi') {
    return '四渠道投放花费、成交额与转化漏斗诊断'
  }
  return '全渠道净销售额核算与业绩缺口追踪'
})

function handleSalesMoreCmd(cmd: string): void {
  if (cmd === 'template') {
    void handleDownloadSalesTemplate()
  }
}

function handleRoiMoreCmd(cmd: string): void {
  if (cmd === 'template') {
    void handleDownloadRoiTemplate()
  } else if (cmd === 'publish') {
    void handlePublishRoiReport()
  }
}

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
  <div class="aj-page business-reports-page" data-testid="business-reports-page">
    <AjPageHeader
      title="经营汇总报表"
      :subtitle="pageSubtitle"
    >
      <template #actions>
        <button
          type="button"
          class="aj-flow-link"
          @click="goToFlow('/cockpit')"
        >
          返回驾驶舱 →
        </button>
      </template>
    </AjPageHeader>

    <!-- 一体化顶栏：报表切换 + 当前报表周期与导入操作（无多余工具白卡） -->
    <div class="reports-inline-bar" data-testid="page002-tabs">
      <AjSegmented
        v-model="activeTab"
        :options="reportTabOptions"
        tone="dark"
        aria-label="经营报表模块切换"
      />

      <!-- Tab 1 控件 -->
      <div v-if="activeTab === 'sales'" class="aj-toolbar-inline">
        <el-radio-group
          v-model="salesFilters.period_type"
          data-testid="sales-period-switcher"
          @change="handlePeriodTypeChange"
        >
          <el-radio-button value="DAILY" data-testid="period-btn-DAILY">日报</el-radio-button>
          <el-radio-button value="WEEKLY" data-testid="period-btn-WEEKLY">周报</el-radio-button>
          <el-radio-button value="MONTHLY" data-testid="period-btn-MONTHLY">月报</el-radio-button>
        </el-radio-group>

        <el-input
          v-model="salesFilters.period_code"
          placeholder="周期 2026-12-25"
          style="width: 152px"
          data-testid="sales-period-code-input"
          @keyup.enter="fetchSalesSummary"
        />

        <el-select
          v-model="salesFilters.channel_code"
          placeholder="全部渠道"
          clearable
          style="width: 120px"
          @change="fetchSalesSummary"
        >
          <el-option
            v-for="ch in SALES_CHANNELS"
            :key="ch.code"
            :label="ch.label"
            :value="ch.code"
          />
        </el-select>

        <el-button plain :icon="Refresh" :loading="loadingSales" @click="fetchSalesSummary">
          刷新
        </el-button>

        <el-button
          v-perm="'reports:sales:upload'"
          plain
          :icon="Upload"
          data-testid="open-sales-import-btn"
          @click="salesImportVisible = true"
        >
          导入
        </el-button>

        <el-button
          v-perm="'reports:sales:upload'"
          type="primary"
          :icon="Edit"
          data-testid="open-sales-manual-btn"
          @click="openSalesManualDrawer"
        >
          录入修订
        </el-button>

        <el-dropdown trigger="click" @command="handleSalesMoreCmd">
          <el-button plain>
            更多 <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="template" data-testid="download-sales-template-btn">
                下载销售模板 (.xlsx)
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <!-- Tab 3 控件 -->
      <div v-else-if="activeTab === 'ad-roi'" class="aj-toolbar-inline">
        <el-input
          v-model="roiFilters.period_code"
          placeholder="周次 2026-W52"
          style="width: 142px"
          data-testid="roi-period-code-input"
          @keyup.enter="fetchAdRoiSummary"
        />

        <el-select
          v-model="roiFilters.platform_code"
          placeholder="全部渠道"
          clearable
          style="width: 136px"
          @change="fetchAdRoiSummary"
        >
          <el-option
            v-for="p in AD_PLATFORMS"
            :key="p.code"
            :label="p.label"
            :value="p.code"
          />
        </el-select>

        <el-button plain :icon="Refresh" :loading="loadingRoi" @click="fetchAdRoiSummary">
          刷新
        </el-button>

        <el-button
          v-perm="'reports:ad_roi:analyze'"
          plain
          :icon="Upload"
          data-testid="open-roi-import-btn"
          @click="roiImportVisible = true"
        >
          导入
        </el-button>

        <el-button
          v-perm="'reports:ad_roi:analyze'"
          plain
          :icon="Edit"
          data-testid="open-roi-manual-btn"
          @click="openRoiManualDrawer"
        >
          录入
        </el-button>

        <el-button
          v-perm="'reports:ad_roi:lock_target'"
          type="primary"
          :icon="Lock"
          data-testid="gm-lock-roi-btn"
          @click="openLockTargetsModal"
        >
          锁定 ROI 目标
        </el-button>

        <span
          v-if="!canLockRoiTarget"
          class="aj-pill aj-pill--violet"
          data-testid="roi-gm-only-hint"
        >
          <span class="aj-pill__dot" aria-hidden="true" />
          仅总经理可锁定目标
        </span>

        <el-dropdown trigger="click" @command="handleRoiMoreCmd">
          <el-button plain>
            更多 <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="template" data-testid="download-roi-template-btn">
                下载投放模板 (.xlsx)
              </el-dropdown-item>
              <el-dropdown-item
                v-if="roiReport && roiReport.status !== 'PUBLISHED'"
                command="publish"
                data-testid="publish-roi-btn"
              >
                正式发布周报
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </div>

    <!-- ==================== Tab 1: 各渠道销售完成度与缺口 ==================== -->
    <div v-if="activeTab === 'sales'" class="tab-body" data-testid="tab-sales-report">
      <el-alert v-if="salesError" :title="salesError" type="error" show-icon />

      <!-- 4 张高呼吸感 KPI -->
      <section v-if="salesReport" class="aj-kpi-grid" data-testid="sales-kpi-strip">
        <AjKpiCard
          variant="hero"
          label="合计净销售额"
          prefix="¥"
          :value="salesReport.total_net_sales_amt"
          :delta="`周期 ${salesReport.period_code}`"
          delta-tone="champagne"
          :spark-data="[62, 74, 71, 82, 85, 92]"
          :animate-enter="animateEnter"
          :stagger-index="0"
          test-id="sales-total-net"
        />
        <AjKpiCard
          label="合计目标销售额"
          prefix="¥"
          :value="salesReport.total_target_amt"
          delta="四渠道全口径"
          delta-tone="neutral"
          :animate-enter="animateEnter"
          :stagger-index="1"
        />
        <AjKpiCard
          label="综合目标完成率"
          :value="salesReport.total_completion_rate !== null ? `${salesReport.total_completion_rate}%` : '未设目标'"
          delta="GMV 扣除当期退款"
          :delta-tone="salesReport.total_completion_rate !== null && Number(salesReport.total_completion_rate) >= 80 ? 'up' : 'neutral'"
          :ring-percent="salesReport.total_completion_rate !== null ? clampProgressPct(salesReport.total_completion_rate) : null"
          ring-color="#00A67E"
          :animate-enter="animateEnter"
          :stagger-index="2"
          test-id="sales-total-rate"
        />
        <AjKpiCard
          label="合计业绩缺口"
          prefix="¥"
          :value="salesReport.total_gap_amount"
          dot-tone="danger"
          :pulse="Number(salesReport.total_gap_amount) > 0"
          :delta="Number(salesReport.total_gap_amount) > 0 ? '需重点追赶缺口' : '目标已达成'"
          :delta-tone="Number(salesReport.total_gap_amount) > 0 ? 'down' : 'up'"
          :animate-enter="animateEnter"
          :stagger-index="3"
          test-id="sales-total-gap"
        />
      </section>

      <!-- 单行可折叠 AI 诊断摘要条（替代大段文字块） -->
      <section class="ai-collapse-section" data-testid="sales-ai-diagnosis">
        <button
          type="button"
          class="aj-collapsible-bar ai-collapse-trigger"
          data-testid="sales-ai-toggle"
          @click="salesAiExpanded = !salesAiExpanded"
        >
          <div class="ai-collapse-left">
            <span class="aj-pill aj-pill--violet">AI 诊断摘要</span>
            <StatusBadge
              v-if="salesReport?.degraded_to_manual"
              status="warning"
              label="规则草稿"
              data-testid="sales-degraded-badge"
            />
            <span class="ai-collapse-headline">{{ salesDiagnosisHeadline }}</span>
          </div>
          <span class="ai-collapse-caret">{{ salesAiExpanded ? '收起 ▾' : '展开详情 ▸' }}</span>
        </button>

        <div v-if="salesAiExpanded" class="aj-panel ai-expanded-panel">
          <div class="ai-draft-body">
            <p v-for="(para, pIdx) in salesDiagnosisParagraphs" :key="pIdx" class="ai-draft-text">
              <template v-for="(seg, sIdx) in para" :key="sIdx">
                <span v-if="seg.kind === 'bold'" class="ai-draft-strong">{{ seg.text }}</span>
                <code v-else-if="seg.kind === 'code'" class="ai-draft-code aj-mono">{{ seg.text }}</code>
                <span v-else>{{ seg.text }}</span>
              </template>
            </p>
          </div>
        </div>
      </section>

      <!-- 全宽渠道销售对比柱线图 -->
      <section class="aj-panel">
        <div class="aj-section-head">
          <h3 class="aj-section-title">各渠道目标与净销售额对比</h3>
          <span class="aj-section-sub">天猫 · 抖音 · 视频号 · 小红书</span>
        </div>
        <EChartPanel
          :option="salesChartOption"
          :loading="loadingSales"
          height="280px"
          test-id="sales-trend-chart"
          empty-text="上传或录入当期销售数据后自动渲染渠道对比图表"
        />
      </section>

      <!-- 渠道销售完成度明细表 -->
      <section class="aj-panel">
        <div class="aj-section-head">
          <h3 class="aj-section-title">渠道销售完成度明细</h3>
          <span class="aj-section-sub">共 {{ salesReport?.summary_table.length ?? 0 }} 个渠道</span>
        </div>
        <el-table
          v-loading="loadingSales"
          :data="salesReport?.summary_table ?? []"
          data-testid="sales-summary-table"
        >
          <el-table-column prop="channel_label" label="渠道" width="132">
            <template #default="{ row }">
              <AjChannelChip :channel="row.channel_code" :label="row.channel_label || row.channel_code" />
            </template>
          </el-table-column>
          <el-table-column prop="target_amt" label="目标销售额" width="136" align="right">
            <template #default="{ row }">
              <span class="aj-num">¥{{ row.target_amt }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="net_sales_amt" label="净销售额" width="136" align="right">
            <template #default="{ row }">
              <span class="aj-num num-emphasis" :data-testid="`sales-net-${row.channel_code}`">
                ¥{{ row.net_sales_amt }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="完成进度" min-width="200">
            <template #default="{ row }">
              <div :data-testid="`sales-rate-${row.channel_code}`">
                <StatusBadge v-if="row.completion_rate === null" status="muted" label="未设目标" />
                <div v-else class="progress-cell">
                  <div class="aj-bar-track">
                    <span
                      class="aj-bar-fill"
                      :style="{
                        width: `${clampProgressPct(row.completion_rate)}%`,
                        backgroundColor: salesProgressColor(row.completion_rate),
                      }"
                    />
                  </div>
                  <span class="aj-num progress-pct">{{ row.completion_rate }}%</span>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="缺口 / 超额" width="152" align="right">
            <template #default="{ row }">
              <span
                v-if="Number(row.gap_amount) > 0"
                class="aj-num text-danger"
                :data-testid="`sales-gap-${row.channel_code}`"
              >
                缺口 ¥{{ row.gap_amount }}
              </span>
              <span
                v-else-if="Number(row.excess_amount) > 0"
                class="aj-num text-success"
                :data-testid="`sales-gap-${row.channel_code}`"
              >
                超额 +¥{{ row.excess_amount }}
              </span>
              <span v-else class="aj-num" :data-testid="`sales-gap-${row.channel_code}`">¥0.00</span>
            </template>
          </el-table-column>
          <el-table-column label="状态与流转" width="210" align="right">
            <template #default="{ row }">
              <div class="status-flow-cell">
                <StatusBadge
                  :status="salesStatusBadge(row.status_tag)"
                  :label="salesStatusLabel(row.status_tag)"
                />
                <button
                  v-if="row.status_tag === 'WARNING' || row.status_tag === 'CRITICAL' || Number(row.gap_amount) > 0"
                  type="button"
                  class="aj-flow-link aj-flow-link--accent"
                  :data-testid="`sales-tune-listing-${row.channel_code}`"
                  @click="goToFlow('/listings/pipeline', { channel: row.channel_code })"
                >
                  调优上架 →
                </button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </div>

    <!-- ==================== Tab 2: 五大竞品分析周/月报 ==================== -->
    <div v-if="activeTab === 'competitor'" class="tab-body" data-testid="tab-competitor-slot">
      <CompetitorReportPanel />
    </div>

    <!-- ==================== Tab 3: 四渠道投放效果 ROI 与转化漏斗周报 ==================== -->
    <div v-if="activeTab === 'ad-roi'" class="tab-body" data-testid="tab-ad-roi-report">
      <!-- ROI 目标状态条 -->
      <div
        v-if="roiReport && !roiReport.target_confirmed_by_gm"
        class="warn-banner"
        data-testid="roi-provisional-banner"
      >
        <div class="banner-inline">
          <el-icon><WarningFilled /></el-icon>
          <span>
            待总经理确认 ROI 基准目标：当前暂按组长填报值（{{ provisionalTargetsText }}），确认锁定后生效。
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
          已正式锁定四渠道 ROI 基准目标：{{ provisionalTargetsText }}
        </span>
      </div>

      <el-alert v-if="roiError" :title="roiError" type="error" show-icon />

      <!-- 4 张 ROI KPI -->
      <section v-if="roiReport" class="aj-kpi-grid" data-testid="roi-kpi-strip">
        <AjKpiCard
          variant="hero"
          label="本周四渠道投放花费"
          prefix="¥"
          :value="roiReport.total_cost"
          :delta="`周期 ${roiReport.period_code}`"
          delta-tone="champagne"
          :spark-data="[12, 14, 15, 16, 15.5, 17]"
          :animate-enter="animateEnter"
          :stagger-index="0"
        />
        <AjKpiCard
          label="四渠道综合 ROI"
          :value="roiReport.blended_roi ?? '—'"
          delta="全渠道归因核算"
          delta-tone="up"
          :spark-data="[14.2, 15.6, 16.1, 17.0, 17.5, 17.9]"
          spark-color="#00A67E"
          :animate-enter="animateEnter"
          :stagger-index="1"
          test-id="roi-blended-val"
        />
        <AjKpiCard
          label="目标基准状态"
          :value="roiReport.target_confirmed_by_gm ? '已签章锁定' : '待确认 35/15/15/15'"
          dot-tone="violet"
          :delta="roiReport.target_confirmed_by_gm ? '目标基准生效中' : '仅总经理可锁定'"
          :delta-tone="roiReport.target_confirmed_by_gm ? 'up' : 'neutral'"
          :animate-enter="animateEnter"
          :stagger-index="2"
        />
        <AjKpiCard
          label="投放成交额贡献"
          prefix="¥"
          :value="roiReport.total_gmv"
          delta="四渠道归因汇总"
          delta-tone="up"
          :spark-data="[180, 210, 240, 268, 290, 305]"
          spark-color="#00A67E"
          :animate-enter="animateEnter"
          :stagger-index="3"
        />
      </section>

      <!-- 单行可折叠 AI 投放诊断条 -->
      <section class="ai-collapse-section" data-testid="ad-roi-ai-advice">
        <button
          type="button"
          class="aj-collapsible-bar ai-collapse-trigger"
          data-testid="roi-ai-toggle"
          @click="roiAiExpanded = !roiAiExpanded"
        >
          <div class="ai-collapse-left">
            <span class="aj-pill aj-pill--violet">AI 诊断摘要</span>
            <StatusBadge
              v-if="roiReport?.degraded_to_manual"
              status="warning"
              label="规则草稿"
              data-testid="roi-degraded-badge"
            />
            <span class="ai-collapse-headline">{{ roiAdviceHeadline }}</span>
          </div>
          <span class="ai-collapse-caret">{{ roiAiExpanded ? '收起 ▾' : '展开详情 ▸' }}</span>
        </button>

        <div v-if="roiAiExpanded" class="aj-panel ai-expanded-panel">
          <div class="ai-draft-body">
            <p v-for="(para, pIdx) in roiAdviceParagraphs" :key="pIdx" class="ai-draft-text">
              <template v-for="(seg, sIdx) in para" :key="sIdx">
                <span v-if="seg.kind === 'bold'" class="ai-draft-strong">{{ seg.text }}</span>
                <code v-else-if="seg.kind === 'code'" class="ai-draft-code aj-mono">{{ seg.text }}</code>
                <span v-else>{{ seg.text }}</span>
              </template>
            </p>
          </div>
        </div>
      </section>

      <!-- 双 ECharts 图：ROI 对标柱线图 + 转化漏斗 -->
      <div class="aj-grid-main-aside">
        <section class="aj-panel">
          <div class="aj-section-head">
            <h3 class="aj-section-title">四渠道实际 ROI 与目标对标</h3>
            <span class="aj-section-sub">千川商品卡 · 直通车 · 引力魔方 · 视频号加热</span>
          </div>
          <EChartPanel
            :option="roiBenchmarkChartOption"
            :loading="loadingRoi"
            height="280px"
            test-id="ad-roi-benchmark-chart"
            empty-text="导入或录入四渠道投放数据后渲染 ROI 对标图表"
          />
        </section>

        <section class="aj-panel">
          <div class="aj-section-head">
            <h3 class="aj-section-title">曝光到成交转化漏斗</h3>
            <span class="aj-section-sub">点击率与转化率短板定位</span>
          </div>
          <EChartPanel
            :option="adFunnelChartOption"
            :loading="loadingRoi"
            height="280px"
            test-id="ad-funnel-chart"
            empty-text="暂无曝光/点击/成交数据"
          />
        </section>
      </div>

      <!-- 四渠道投放计划明细表（精简至 6 列 + 跨页调优上架直达） -->
      <section class="aj-panel">
        <div class="aj-section-head">
          <h3 class="aj-section-title">四渠道投放计划明细</h3>
          <span class="aj-section-sub">零成交与未达标计划可一键跳转优化上架素材</span>
        </div>
        <el-table
          v-loading="loadingRoi"
          :data="roiReport?.channel_metrics ?? []"
          data-testid="ad-roi-metrics-table"
        >
          <el-table-column prop="platform_label" label="投放渠道" width="144">
            <template #default="{ row }">
              <AjChannelChip :channel="row.platform_code" :label="row.platform_label || row.platform_code" />
            </template>
          </el-table-column>
          <el-table-column label="消耗 / 成交额" width="180" align="right">
            <template #default="{ row }">
              <div class="dual-metric-cell aj-num">
                <span>¥{{ row.gmv }}</span>
                <span class="aj-section-sub">花费 ¥{{ row.cost }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="实际 / 目标 ROI" width="150" align="right">
            <template #default="{ row }">
              <div class="roi-pair-cell aj-num">
                <span
                  class="num-emphasis"
                  :class="{
                    'text-danger': row.is_zero_conversion,
                    'text-warn': !row.is_zero_conversion && row.is_below_target,
                    'text-success': !row.is_below_target && row.actual_roi !== null,
                  }"
                  :data-testid="`roi-actual-${row.platform_code}`"
                >
                  {{ row.actual_roi ?? '—' }}
                </span>
                <span class="aj-section-sub" :data-testid="`roi-target-${row.platform_code}`">
                  / 目标 {{ row.target_roi }}
                </span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="达标差值" width="110" align="right">
            <template #default="{ row }">
              <span
                class="aj-num"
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
          <el-table-column label="CTR / CVR" width="144" align="center">
            <template #default="{ row }">
              <span class="aj-num">
                {{ row.ctr !== null ? `${row.ctr}%` : '—' }} /
                {{ row.cvr !== null ? `${row.cvr}%` : '—' }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="漏斗诊断与操作" min-width="240" align="right">
            <template #default="{ row }">
              <div class="status-flow-cell">
                <StatusBadge
                  :status="funnelBadgeStatus(row.funnel_issue_tag)"
                  :label="funnelTagLabel(row.funnel_issue_tag)"
                  :pulse="row.is_zero_conversion"
                  :data-testid="`roi-funnel-tag-${row.platform_code}`"
                />
                <button
                  v-if="row.is_below_target || row.is_zero_conversion"
                  type="button"
                  class="aj-flow-link aj-flow-link--accent"
                  :data-testid="`roi-tune-listing-${row.platform_code}`"
                  @click="goToFlow('/listings/pipeline', { channel: mapPlatformToChannel(row.platform_code) })"
                >
                  调优上架 →
                </button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </section>
    </div>

    <!-- 销售 Excel 上传抽屉 -->
    <ExcelImportDrawer
      v-model="salesImportVisible"
      title="导入各渠道销售报表"
      description="支持 .xlsx / .csv，按净销售额 = 支付 GMV 减审结退款自动汇总；缺列或异常值将精确定位行号与列名。"
      accept=".xlsx,.csv"
      :download-template-handler="downloadSalesReportTemplate"
      template-filename="sales_report_template.xlsx"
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
      title="导入四渠道投放周报明细"
      description="支持 .xlsx / .csv，自动复算实际 ROI、CTR 与 CVR 并对标渠道基准，花钱零成交计划自动置顶提醒。"
      accept=".xlsx,.csv"
      :download-template-handler="downloadAdRoiReportTemplate"
      template-filename="ad_roi_weekly_template.xlsx"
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
      title="手工录入与修订销售数据"
      size="660px"
      data-testid="sales-manual-drawer"
    >
      <el-alert v-if="salesManualError" :title="salesManualError" type="error" show-icon style="margin-bottom: 14px" />
      <el-form label-position="top">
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
              同步发布至总经理驾驶舱
            </el-checkbox>
          </el-form-item>
        </div>
        <div v-for="(row, idx) in salesManualForm.rows" :key="idx" class="manual-row-grid">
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
        <el-button plain :icon="Plus" @click="addSalesManualRow">增加渠道行</el-button>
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
            保存并汇总
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 投放 ROI 手工录入抽屉 -->
    <el-drawer
      v-model="roiManualDrawerVisible"
      title="手工录入与修订投放明细"
      size="720px"
      data-testid="roi-manual-drawer"
    >
      <el-alert v-if="roiManualError" :title="roiManualError" type="error" show-icon style="margin-bottom: 14px" />
      <el-form label-position="top">
        <el-form-item label="统计周次">
          <el-input v-model="roiManualForm.period_code" @input="roiManualDirty = true" />
        </el-form-item>
        <div v-for="(row, idx) in roiManualForm.ad_rows" :key="idx" class="roi-row-grid">
          <el-select v-model="row.platform_code" @change="roiManualDirty = true">
            <el-option v-for="p in AD_PLATFORMS" :key="p.code" :label="p.label" :value="p.code" />
          </el-select>
          <el-input v-model="row.ad_cost_amt" placeholder="花费" @input="roiManualDirty = true" />
          <el-input v-model="row.gross_gmv_amt" placeholder="成交额" @input="roiManualDirty = true" />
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
        <el-button plain :icon="Plus" @click="addRoiManualRow">增加投放行</el-button>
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

    <!-- 总经理正式锁定四渠道 ROI 目标弹窗 -->
    <el-dialog
      v-model="lockModalVisible"
      title="确认并锁定四渠道 ROI 目标基准"
      width="500px"
      data-testid="gm-lock-roi-dialog"
    >
      <div v-if="lock40302Error" class="error-banner-red" data-testid="roi-40302-banner">
        {{ lock40302Error }}
      </div>
      <el-alert
        v-if="lockGeneralError"
        :title="lockGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <p class="aj-section-sub" style="margin: 0 0 16px">
        确认锁定后将正式生效为四渠道考核基线，自动重算本周达标状态并移除待确认提示。
      </p>
      <el-form label-width="120px">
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
          type="primary"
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
.reports-inline-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 14px;
}

.tab-body {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap, 24px);
}

.ai-collapse-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.ai-collapse-trigger {
  width: 100%;
  text-align: left;
}

.ai-collapse-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.ai-collapse-headline {
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ai-collapse-caret {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2);
  flex-shrink: 0;
}

.ai-expanded-panel {
  padding: 20px 24px;
}

.ai-draft-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ai-draft-text {
  margin: 0;
  line-height: 1.65;
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink-2);
}

.ai-draft-strong {
  color: var(--aj-ink);
  font-weight: 500;
}

.ai-draft-code {
  padding: 1px 6px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  color: var(--aj-ink);
  font-size: 12px;
}

.progress-cell {
  display: flex;
  align-items: center;
  gap: 10px;
}

.aj-bar-track {
  flex: 1;
  height: 7px;
  border-radius: var(--aj-r-full);
  background-color: var(--aj-surface-sunken);
  overflow: hidden;
}

.aj-bar-fill {
  display: block;
  height: 100%;
  border-radius: var(--aj-r-full);
}

.progress-pct {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink);
  min-width: 52px;
  text-align: right;
}

.num-emphasis {
  font-weight: 600;
  color: var(--aj-ink);
}

.dual-metric-cell,
.roi-pair-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}

.status-flow-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex-wrap: wrap;
}

.warn-banner {
  padding: 12px 18px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.3);
  color: var(--aj-sun-ink);
  font-size: 13px;
}

.confirmed-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 18px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-emerald-tint);
  border: 1px solid rgba(0, 166, 126, 0.26);
  color: var(--aj-emerald-ink);
  font-size: 13px;
}

.banner-inline {
  display: flex;
  align-items: center;
  gap: 8px;
}

.error-banner-red {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  font-size: 13px;
  margin-bottom: 12px;
}

.text-danger {
  color: var(--aj-risk-high-ink);
  font-weight: 500;
}

.text-warn {
  color: var(--aj-sun-ink);
  font-weight: 500;
}

.text-success {
  color: var(--aj-emerald-ink);
  font-weight: 500;
}

.drawer-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.manual-row-grid {
  display: grid;
  grid-template-columns: 112px 112px 1fr 1fr 1fr 36px;
  gap: 8px;
  margin-bottom: 10px;
  align-items: center;
}

.roi-row-grid {
  display: grid;
  grid-template-columns: 120px 1fr 1fr 84px 84px 84px 36px;
  gap: 8px;
  margin-bottom: 10px;
  align-items: center;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
