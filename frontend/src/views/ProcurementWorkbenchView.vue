<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  Close,
  Delete,
  Download,
  Edit,
  Lock,
  Plus,
  Refresh,
  Search,
  Upload,
  WarningFilled,
} from '@element-plus/icons-vue'
import type { ECBasicOption } from 'echarts/types/dist/shared'
import { ElMessage } from 'element-plus'
import {
  buildInboundDiscrepancyCsv,
  calcOrSubmitPurchaseOrder,
  extractCapacityNotVerifiedError,
  extractMissingNewEtaError,
  extractSodSelfReviewError,
  extractSupplierNotActiveError,
  getPriceCompareSummary,
  getPurchaseOrderDetail,
  getSupplierCapacitySummary,
  importWmsInboundExcel,
  listInboundDiffs,
  listPurchaseOrders,
  runFulfillmentOrReconcile,
  type DelayDisposalDecision,
  type InboundDiffItem,
  type PriceCompareSummary,
  type PurchaseOrderDetailResponse,
  type PurchaseOrderItem,
  type PurchaseOrderType,
  type ReviewDecision,
  type SupplierCapacitySummary,
} from '@/api/procurement'
import { triggerBrowserBlobDownload } from '@/api/products'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import LiveTierForecastPanel, {
  type ApplyForecastPayload,
} from '@/components/LiveTierForecastPanel.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { shouldAnimateRouteEnter } from '@/composables/useAtelierMotion'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { buildAjBarGradient, buildAjTooltip } from '@/utils/ajCharts'
import type { SmartBizTableColumn } from '@/utils/costMasking'

interface PoSkuEditableRow {
  sku_code: string
  ai_suggest_qty: number
  hist_size_ratio: number
  manual_qty: number
}

const authStore = useAuthStore()
const maskCostPrice = computed<boolean>(() => authStore.maskCostPrice)
const animateEnter = shouldAnimateRouteEnter('page013-proc')

const activeTab = ref<'liveTier' | 'poCalc' | 'delivery' | 'reconcile'>('poCalc')
const canAccessLiveTier = computed<boolean>(() =>
  authStore.hasPerm(['proc:live_tier:collab', 'proc:po:read']),
)

// =========================================================================
// Tab 1: 三要素测算与虚高拦截下单 (API-030)
// =========================================================================
const loadingOrders = ref<boolean>(false)
const ordersError = ref<string>('')
const poRows = ref<PurchaseOrderItem[]>([])
const poTotal = ref<number>(0)

const poFilters = reactive({
  keyword: '',
  po_status: '',
  intercepted_only: false,
  overdue_only: false,
  page: 1,
  page_size: 20,
})

const calcForm = reactive({
  order_type: 'REORDER_CHASE' as PurchaseOrderType,
  spu_code: '',
  supplier_id: 1,
  promised_delivery_date: '',
  first_day_net_sales: 80,
  first_day_weight: '1.00',
  daily_avg_net_sales: '35.00',
  supplier_lead_days: 7,
  safety_stock_days: 5,
  growth_rate_pct: '10.00',
  current_good_stock: 142,
  in_transit_po_qty: 100,
  expected_return_qty: 0,
  unit_cost_price: '',
  coop_mode_snapshot: '月结30天',
  capacity_verified_flag: false,
  capacity_verify_note: '',
  sku_items: [
    { sku_code: 'SKU-088-BLK-S', ai_suggest_qty: 60, hist_size_ratio: 20, manual_qty: 60 },
    { sku_code: 'SKU-088-BLK-M', ai_suggest_qty: 135, hist_size_ratio: 45, manual_qty: 135 },
    { sku_code: 'SKU-088-BLK-L', ai_suggest_qty: 75, hist_size_ratio: 25, manual_qty: 75 },
    { sku_code: 'SKU-088-BLK-XL', ai_suggest_qty: 30, hist_size_ratio: 10, manual_qty: 30 },
  ] as PoSkuEditableRow[],
})

const calcDirty = ref<boolean>(false)
const calcSubmitting = ref<boolean>(false)
const capacity42220Error = ref<string>('')
const supplier42221Error = ref<string>('')
const calcGeneralError = ref<string>('')
const lastFormulaDesc = ref<string>('')
const lastSupplierCapacity = ref<SupplierCapacitySummary | null>(null)
const lastSubmitTickets = ref<string[]>([])
const loadingCapacity = ref<boolean>(false)
const capacityFetchError = ref<string>('')
const loadingPriceCompare = ref<boolean>(false)
const priceCompareError = ref<string>('')
const lastPriceCompare = ref<PriceCompareSummary | null>(null)

const COOP_MODE_OPTIONS = ['现结', '月结30天', '货到15天结清', '寄售可退换'] as const

function capacitySourceText(label?: string): string {
  const map: Record<string, string> = {
    SUPPLIER_PROFILE: '源自供应商档案',
    LIVE_SCHEDULE: '源自直播排期表',
    BOTH: '供应商档案 + 直播排期双源',
    MISSING: '缺少产能记录 (请补录)',
  }
  return (label && map[label]) || '源自供应商档案'
}

function clampUtilizationPct(raw?: string | null): number {
  if (!raw) {
    return 0
  }
  const n = Number(raw)
  if (Number.isNaN(n) || n < 0) {
    return 0
  }
  return Math.min(100, Number(n.toFixed(1)))
}

async function handleFetchSupplierCapacity(): Promise<void> {
  if (!calcForm.supplier_id) {
    capacityFetchError.value = '请先填写有效供应商 ID'
    return
  }
  loadingCapacity.value = true
  capacityFetchError.value = ''
  try {
    lastSupplierCapacity.value = await getSupplierCapacitySummary(calcForm.supplier_id, {
      spu_code: calcForm.spu_code.trim() || undefined,
      projected_add_qty: manualTotalOrder.value,
    })
  } catch (err: unknown) {
    capacityFetchError.value = err instanceof Error ? err.message : '拉取供应商产能摘要失败'
  } finally {
    loadingCapacity.value = false
  }
}

async function handleFetchPriceCompare(): Promise<void> {
  // RULE-036: 非成本授权岗位绝不请求或渲染比价数据
  if (maskCostPrice.value) {
    lastPriceCompare.value = null
    return
  }
  if (!calcForm.spu_code.trim()) {
    priceCompareError.value = '请先填写 SPU 货号再进行历史/180天P50比价'
    return
  }
  loadingPriceCompare.value = true
  priceCompareError.value = ''
  try {
    lastPriceCompare.value = await getPriceCompareSummary({
      spu_code: calcForm.spu_code.trim(),
      supplier_id: calcForm.supplier_id || undefined,
      unit_cost_price: calcForm.unit_cost_price || undefined,
      coop_mode_snapshot: calcForm.coop_mode_snapshot || undefined,
    })
  } catch (err: unknown) {
    priceCompareError.value = err instanceof Error ? err.message : '历史/180天P50比价失败'
  } finally {
    loadingPriceCompare.value = false
  }
}

function handleApplyForecast(payload: ApplyForecastPayload): void {
  calcForm.spu_code = payload.spu_code
  calcForm.supplier_id = payload.supplier_id || calcForm.supplier_id
  if (payload.three_factors.first_day_net_sales !== undefined) {
    calcForm.first_day_net_sales = payload.three_factors.first_day_net_sales
  }
  if (payload.three_factors.daily_avg_net_sales !== undefined) {
    calcForm.daily_avg_net_sales = String(payload.three_factors.daily_avg_net_sales)
  }
  if (payload.three_factors.supplier_lead_days !== undefined && payload.three_factors.supplier_lead_days !== null) {
    calcForm.supplier_lead_days = payload.three_factors.supplier_lead_days
  }
  if (payload.three_factors.safety_stock_days !== undefined) {
    calcForm.safety_stock_days = payload.three_factors.safety_stock_days
  }
  if (payload.three_factors.growth_rate_pct !== undefined) {
    calcForm.growth_rate_pct = String(payload.three_factors.growth_rate_pct)
  }
  if (payload.sku_order_lines && payload.sku_order_lines.length > 0) {
    calcForm.sku_items = payload.sku_order_lines.map((line) => ({
      sku_code: line.sku_code,
      ai_suggest_qty: line.ai_suggest_qty,
      hist_size_ratio: Number(line.hist_size_ratio ?? 0),
      manual_qty: line.manual_qty || line.ai_suggest_qty,
    }))
  }
  calcDirty.value = true
  activeTab.value = 'poCalc'
  ElMessage.success(`已将 ${payload.spu_code} 追单预估基准带入三要素下单测算器`)
}

const calcUnsavedGuard = useUnsavedGuard({
  formKey: 'page013:po-calc-submit',
  label: '三要素采购单测算与提交草稿',
  isDirty: () => calcDirty.value,
  getDraftPayload: () => ({
    order_type: calcForm.order_type,
    spu_code: calcForm.spu_code,
    supplier_id: calcForm.supplier_id,
    promised_delivery_date: calcForm.promised_delivery_date,
    capacity_verified_flag: calcForm.capacity_verified_flag,
    sku_items: calcForm.sku_items,
  }),
})

// 实时 AI 建议总量 vs 人工填报总量 & 虚高率 / 尺码比例偏差预览
const aiTotalSuggest = computed<number>(() =>
  calcForm.sku_items.reduce((acc, item) => acc + Math.max(0, Number(item.ai_suggest_qty || 0)), 0),
)
const manualTotalOrder = computed<number>(() =>
  calcForm.sku_items.reduce((acc, item) => acc + Math.max(0, Number(item.manual_qty || 0)), 0),
)
const liveInflationPct = computed<number>(() => {
  const ai = aiTotalSuggest.value
  const manual = manualTotalOrder.value
  if (ai <= 0) {
    return manual > 0 ? 100 : 0
  }
  return Number((((manual - ai) / ai) * 100).toFixed(2))
})
const isLiveInflated = computed<boolean>(() => liveInflationPct.value > 20)

const liveMaxSizeRatioDevPct = computed<number>(() => {
  const total = manualTotalOrder.value
  if (total <= 0 || calcForm.sku_items.length < 2) {
    return 0
  }
  const weightSum = calcForm.sku_items.reduce(
    (acc, row) => acc + Math.max(0, Number(row.hist_size_ratio || 0)),
    0,
  )
  if (weightSum <= 0) {
    return 0
  }
  let maxDev = 0
  for (const row of calcForm.sku_items) {
    const actualPct = (Number(row.manual_qty || 0) / total) * 100
    const expectedPct = (Math.max(0, Number(row.hist_size_ratio || 0)) / weightSum) * 100
    const dev = Math.abs(actualPct - expectedPct)
    if (dev > maxDev) {
      maxDev = dev
    }
  }
  return Number(maxDev.toFixed(2))
})
const isSizeRatioDeviated = computed<boolean>(() => liveMaxSizeRatioDevPct.value > 10)

// AI 建议 vs 人工填报尺码对比图（Atelier Jewel 钴蓝 + 玫红渐变柱）
const sizeCompareChartOption = computed<ECBasicOption | null>(() => {
  const rows = calcForm.sku_items.filter((r) => r.sku_code.trim())
  if (rows.length === 0) {
    return null
  }
  const labels = rows.map((r) => {
    const parts = r.sku_code.trim().split('-')
    return parts[parts.length - 1] || r.sku_code
  })
  return {
    tooltip: buildAjTooltip(),
    legend: {
      data: ['AI 建议', '人工填报'],
      top: 0,
      right: 4,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 38, right: 14, top: 32, bottom: 24 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', width: 1 } },
    },
    series: [
      {
        name: 'AI 建议',
        type: 'bar',
        barMaxWidth: 26,
        data: rows.map((r) => Number(r.ai_suggest_qty || 0)),
        itemStyle: {
          color: buildAjBarGradient('#2D5BFF'),
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: '人工填报',
        type: 'bar',
        barMaxWidth: 26,
        data: rows.map((r) => Number(r.manual_qty || 0)),
        itemStyle: {
          color: buildAjBarGradient('#E8458B'),
          borderRadius: [6, 6, 0, 0],
        },
      },
    ],
  }
})

// 采购单详情抽屉
const detailDrawerVisible = ref<boolean>(false)
const detailLoading = ref<boolean>(false)
const activePoDetail = ref<PurchaseOrderDetailResponse | null>(null)

// 审批 / 特批抽屉 (GM 特批 RISK_INTERCEPTED vs 采购主管常规审批, 40303 + 40901)
const reviewDrawerVisible = ref<boolean>(false)
const reviewSubmitting = ref<boolean>(false)
const review40303Error = ref<string>('')
const reviewGeneralError = ref<string>('')
const reviewTargetPo = ref<PurchaseOrderItem | null>(null)
const reviewForm = reactive({
  decision: 'FORCE_APPROVE' as ReviewDecision,
  issue_immediately: true,
  review_comment: '',
})

// RULE-036 成本列严格标记 sensitiveCost=true，未授权角色物理裁剪
const poColumns: SmartBizTableColumn[] = [
  { prop: 'po_no', label: '采购单号 / 款号', width: 205, fixed: 'left', slotName: 'poNoCol' },
  { prop: 'supplier_name', label: '供应商', width: 145, slotName: 'supplierCol' },
  { prop: 'ai_total_suggest_qty', label: 'AI 建议 vs 人工量', width: 155, slotName: 'qtyCol' },
  { prop: 'over_order_rate', label: '虚高率 / 码比异常', width: 165, slotName: 'riskRateCol' },
  {
    prop: 'unit_cost_price',
    label: '采购单价',
    width: 100,
    align: 'right',
    sensitiveCost: true,
    slotName: 'unitCostCol',
  },
  {
    prop: 'total_order_amount',
    label: '采购总额',
    width: 115,
    align: 'right',
    sensitiveCost: true,
    slotName: 'totalAmtCol',
  },
  {
    prop: 'hist_price_diff_rate',
    label: '历史价差',
    width: 95,
    align: 'right',
    sensitiveCost: true,
    slotName: 'histPriceDiffCol',
  },
  {
    prop: 'coop_mode_snapshot',
    label: '结算方式',
    width: 105,
    sensitiveCost: true,
    slotName: 'coopCol',
  },
  { prop: 'po_status', label: '采购单状态', width: 175, align: 'center', slotName: 'poStatusCol' },
  { prop: 'actions', label: '复核与操作', width: 195, fixed: 'right', slotName: 'rowActions' },
]

const poTableRows = computed<Record<string, unknown>[]>(
  () => poRows.value as unknown as Record<string, unknown>[],
)

function asPoRow(row: Record<string, unknown>): PurchaseOrderItem {
  return row as unknown as PurchaseOrderItem
}

function isPoInflatedRow(row: PurchaseOrderItem): boolean {
  return Number(row.over_order_rate || 0) > 20 || row.po_status === 'RISK_INTERCEPTED'
}

function poBadgeStatus(status: string): BadgeStatus {
  if (status === 'RISK_INTERCEPTED' || status === 'DIFF_LOCKED') {
    return 'danger'
  }
  if (status === 'PENDING_REVIEW') {
    return 'warning'
  }
  if (status === 'APPROVED' || status === 'ORDERED' || status === 'COMPLETED') {
    return 'success'
  }
  return 'muted'
}

function poStatusLabel(status: string): string {
  const map: Record<string, string> = {
    CALC_DRAFT: '测算草稿',
    PENDING_REVIEW: '待主管审批',
    RISK_INTERCEPTED: '虚高硬拦截(禁入库存)',
    APPROVED: '已审批待发单',
    ORDERED: '已下发供应商',
    PARTIAL_INBOUND: '部分入库',
    DIFF_LOCKED: '入库超差锁定',
    COMPLETED: '已完结',
    CANCELLED: '已取消',
  }
  return map[status] ?? status
}

function addSkuRow(): void {
  calcForm.sku_items.push({
    sku_code: '',
    ai_suggest_qty: 0,
    hist_size_ratio: 0,
    manual_qty: 0,
  })
  calcDirty.value = true
}

function removeSkuRow(idx: number): void {
  if (calcForm.sku_items.length <= 1) {
    return
  }
  calcForm.sku_items.splice(idx, 1)
  calcDirty.value = true
}

async function fetchPurchaseOrders(): Promise<void> {
  loadingOrders.value = true
  ordersError.value = ''
  try {
    const data = await listPurchaseOrders({
      keyword: poFilters.keyword || undefined,
      po_status: poFilters.po_status || undefined,
      intercepted_only: poFilters.intercepted_only || undefined,
      overdue_only: poFilters.overdue_only || undefined,
      page: poFilters.page,
      page_size: poFilters.page_size,
    })
    poRows.value = data.records
    poTotal.value = data.total
  } catch (err: unknown) {
    ordersError.value = err instanceof Error ? err.message : '加载采购单列表失败'
  } finally {
    loadingOrders.value = false
  }
}

function handlePoSearch(): void {
  poFilters.page = 1
  void fetchPurchaseOrders()
}

async function openPoDetailDrawer(poNo: string): Promise<void> {
  detailDrawerVisible.value = true
  detailLoading.value = true
  activePoDetail.value = null
  try {
    activePoDetail.value = await getPurchaseOrderDetail(poNo)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '加载采购单详情失败')
  } finally {
    detailLoading.value = false
  }
}

async function handleCalcOrSubmit(step: 'CALC_PREVIEW' | 'CREATE_SUBMIT_PO'): Promise<void> {
  capacity42220Error.value = ''
  supplier42221Error.value = ''
  calcGeneralError.value = ''
  lastSubmitTickets.value = []

  if (!calcForm.spu_code.trim() || !calcForm.supplier_id) {
    calcGeneralError.value = '请填写 SPU 货号与有效供应商 ID'
    return
  }

  calcSubmitting.value = true
  try {
    const res = await calcOrSubmitPurchaseOrder({
      step,
      order_type: calcForm.order_type,
      spu_code: calcForm.spu_code.trim(),
      supplier_id: calcForm.supplier_id,
      three_factors: {
        first_day_net_sales: calcForm.first_day_net_sales,
        first_day_weight: calcForm.first_day_weight,
        daily_avg_net_sales: calcForm.daily_avg_net_sales,
        supplier_lead_days: calcForm.supplier_lead_days,
        safety_stock_days: calcForm.safety_stock_days,
        growth_rate_pct: calcForm.growth_rate_pct,
        current_good_stock: calcForm.current_good_stock,
        in_transit_po_qty: calcForm.in_transit_po_qty,
        expected_return_qty: calcForm.expected_return_qty,
      },
      ai_suggest_override:
        step === 'CALC_PREVIEW'
          ? undefined
          : aiTotalSuggest.value > 0
            ? aiTotalSuggest.value
            : undefined,
      sku_items: calcForm.sku_items
        .filter((item) => item.sku_code.trim().length > 0)
        .map((item) => ({
          sku_code: item.sku_code.trim(),
          manual_qty: item.manual_qty,
          hist_size_ratio: item.hist_size_ratio,
        })),
      unit_cost_price:
        !maskCostPrice.value && calcForm.unit_cost_price ? calcForm.unit_cost_price : undefined,
      coop_mode_snapshot: !maskCostPrice.value ? calcForm.coop_mode_snapshot : '',
      promised_delivery_date: calcForm.promised_delivery_date || undefined,
      capacity_verified_flag: calcForm.capacity_verified_flag,
      capacity_verify_note: calcForm.capacity_verify_note.trim(),
    })

    lastFormulaDesc.value = res.formula_desc || ''
    lastSupplierCapacity.value = res.supplier_capacity ?? null
    lastSubmitTickets.value = res.ticket_nos || []
    if (!maskCostPrice.value && res.price_compare) {
      lastPriceCompare.value = res.price_compare
    }

    if (step === 'CALC_PREVIEW') {
      if (res.sku_order_lines && res.sku_order_lines.length > 0) {
        const suggestBySku = new Map(
          res.sku_order_lines.map((line) => [line.sku_code.toUpperCase(), line.ai_suggest_qty]),
        )
        for (const row of calcForm.sku_items) {
          const matched = suggestBySku.get(row.sku_code.trim().toUpperCase())
          if (matched !== undefined) {
            row.ai_suggest_qty = matched
          }
        }
      }
      ElMessage.success(`三要素测算完成：AI 建议总采购量 ${res.ai_total_suggest_qty} 件`)
    } else {
      calcDirty.value = false
      calcUnsavedGuard.clearSavedDraft()
      if (res.po_status === 'RISK_INTERCEPTED') {
        ElMessage.warning(
          `采购单 ${res.po_no} 触发虚高硬拦截 (RISK_INTERCEPTED · CHK-045)，已禁止计入在途可售库存，待总经理人工特批`,
        )
      } else {
        ElMessage.success(`采购单 ${res.po_no} 已提交 (${res.po_status})`)
      }
      await fetchPurchaseOrders()
    }
  } catch (err: unknown) {
    const capErr = extractCapacityNotVerifiedError(err)
    if (capErr) {
      capacity42220Error.value = capErr
      return
    }
    const supErr = extractSupplierNotActiveError(err)
    if (supErr) {
      supplier42221Error.value = supErr
      return
    }
    calcGeneralError.value = err instanceof Error ? err.message : '采购单测算/提交失败'
  } finally {
    calcSubmitting.value = false
  }
}

function openReviewDrawer(row: PurchaseOrderItem): void {
  reviewTargetPo.value = row
  review40303Error.value = ''
  reviewGeneralError.value = ''
  reviewForm.decision = row.po_status === 'RISK_INTERCEPTED' ? 'FORCE_APPROVE' : 'APPROVE'
  reviewForm.issue_immediately = true
  reviewForm.review_comment = ''
  reviewDrawerVisible.value = true
}

async function handleSubmitReview(): Promise<void> {
  if (!reviewTargetPo.value) {
    return
  }
  review40303Error.value = ''
  reviewGeneralError.value = ''
  reviewSubmitting.value = true
  const target = reviewTargetPo.value
  const step = target.po_status === 'RISK_INTERCEPTED' ? 'REVIEW_INTERCEPTED_PO' : 'APPROVE_PO'

  try {
    await calcOrSubmitPurchaseOrder(
      {
        step,
        po_no: target.po_no,
        decision: reviewForm.decision,
        issue_immediately: reviewForm.issue_immediately,
        review_comment: reviewForm.review_comment.trim(),
        version: target.version,
      },
      {
        onConflictResolved: () => {
          reviewDrawerVisible.value = false
          void fetchPurchaseOrders()
        },
      },
    )
    reviewDrawerVisible.value = false
    ElMessage.success(`采购单 ${target.po_no} 复核已生效`)
    await fetchPurchaseOrders()
  } catch (err: unknown) {
    const sodErr = extractSodSelfReviewError(err)
    if (sodErr) {
      review40303Error.value = sodErr
      return
    }
    reviewGeneralError.value = err instanceof Error ? err.message : '采购单审批失败'
  } finally {
    reviewSubmitting.value = false
  }
}

async function handleIssueApprovedOrder(row: PurchaseOrderItem): Promise<void> {
  try {
    await calcOrSubmitPurchaseOrder({
      step: 'ISSUE_ORDER',
      po_no: row.po_no,
      version: row.version,
    })
    ElMessage.success(`采购单 ${row.po_no} 已正式下发供应商 (ORDERED)`)
    await fetchPurchaseOrders()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下发采购单失败')
  }
}

// =========================================================================
// Tab 2: 在途交期跟进 (API-031 FOLLOW_DELIVERY / DAILY_DELIVERY_PATROL)
// =========================================================================
const deliveryPatrolling = ref<boolean>(false)
const delayDrawerVisible = ref<boolean>(false)
const delaySubmitting = ref<boolean>(false)
const delayDirty = ref<boolean>(false)
const delay42222Error = ref<string>('')
const delayGeneralError = ref<string>('')
const lastFollowNotice = ref<string>('')

const delayForm = reactive({
  po_no: '',
  promised_delivery_date: '',
  is_delayed: true,
  disposal_decision: 'DELAY_CONFIRM' as DelayDisposalDecision,
  latest_eta_date: '',
  linked_live_date: '',
  shipped_qty: null as number | null,
  remark: '',
  version: 1,
})

const delayUnsavedGuard = useUnsavedGuard({
  formKey: 'page013:po-delay-disposal',
  label: '采购单在途交期延期处置表单',
  isDirty: () => delayDrawerVisible.value && delayDirty.value,
  getDraftPayload: () => ({
    po_no: delayForm.po_no,
    latest_eta_date: delayForm.latest_eta_date,
    disposal_decision: delayForm.disposal_decision,
    remark: delayForm.remark,
  }),
})

const deliveryColumns: SmartBizTableColumn[] = [
  { prop: 'po_no', label: '采购单号 / 款号', width: 205, fixed: 'left', slotName: 'delivPoCol' },
  { prop: 'promised_delivery_date', label: '原约定交期 (不可篡改)', width: 175, slotName: 'promisedCol' },
  { prop: 'latest_eta_date', label: '最新回写 ETA', width: 145, slotName: 'etaCol' },
  { prop: 'manual_total_order_qty', label: '核准总量', width: 110, align: 'right', slotName: 'delivQtyCol' },
  { prop: 'is_delivery_overdue', label: '交期预警 (CHK-056)', width: 175, align: 'center', slotName: 'overdueCol' },
  { prop: 'po_status', label: '当前状态', width: 155, align: 'center', slotName: 'delivStatusCol' },
  { prop: 'actions', label: '交期跟进', width: 145, fixed: 'right', slotName: 'rowActions' },
]

function openDelayDrawer(row: PurchaseOrderItem): void {
  delay42222Error.value = ''
  delayGeneralError.value = ''
  delayDirty.value = false
  delayForm.po_no = row.po_no
  delayForm.promised_delivery_date = row.promised_delivery_date
  delayForm.is_delayed = true
  delayForm.disposal_decision = 'DELAY_CONFIRM'
  delayForm.latest_eta_date = row.latest_eta_date !== row.promised_delivery_date ? row.latest_eta_date : ''
  delayForm.linked_live_date = ''
  delayForm.shipped_qty = null
  delayForm.remark = ''
  delayForm.version = row.version
  delayDrawerVisible.value = true
}

async function handleSubmitDelay(): Promise<void> {
  delay42222Error.value = ''
  delayGeneralError.value = ''
  delaySubmitting.value = true
  try {
    const res = await runFulfillmentOrReconcile(
      {
        mode: 'FOLLOW_DELIVERY',
        po_no: delayForm.po_no,
        is_delayed: delayForm.is_delayed,
        disposal_decision: delayForm.disposal_decision,
        latest_eta_date: delayForm.latest_eta_date.trim() || null,
        linked_live_date: delayForm.linked_live_date.trim() || null,
        shipped_qty: delayForm.shipped_qty !== null ? delayForm.shipped_qty : null,
        remark: delayForm.remark.trim(),
        version: delayForm.version,
      },
      {
        onConflictResolved: () => {
          delayDrawerVisible.value = false
          void fetchPurchaseOrders()
        },
      },
    )
    delayDirty.value = false
    delayUnsavedGuard.clearSavedDraft()
    delayDrawerVisible.value = false
    const ticketsDesc = res.ticket_nos.length > 0 ? `；触发工单 ${res.ticket_nos.join(', ')}` : ''
    const shipDesc =
      Math.abs(Number(res.shipment_diff_rate || 0)) > 5
        ? `；出货偏差 ${res.shipment_diff_rate}% (CHK-046)`
        : ''
    lastFollowNotice.value = `已回写 ${delayForm.po_no} 最新 ETA=${res.latest_eta_date ?? '-'}（原约定交期 ${res.promised_delivery_date ?? delayForm.promised_delivery_date} 保持不可篡改）${shipDesc}${ticketsDesc}`
    ElMessage.success(lastFollowNotice.value)
    await fetchPurchaseOrders()
  } catch (err: unknown) {
    const etaErr = extractMissingNewEtaError(err)
    if (etaErr) {
      delay42222Error.value = etaErr
      return
    }
    delayGeneralError.value = err instanceof Error ? err.message : '回写交期延期处置失败'
  } finally {
    delaySubmitting.value = false
  }
}

async function handleDailyDeliveryPatrol(): Promise<void> {
  deliveryPatrolling.value = true
  try {
    const res = await runFulfillmentOrReconcile({ mode: 'DAILY_DELIVERY_PATROL' })
    if (res.overdue_po_nos.length > 0 || res.ticket_nos.length > 0) {
      ElMessage.warning(
        `每日货期巡检捕获 ${res.overdue_po_nos.length} 单超期未到货，已生成 CHK-056 工单推采购主管+总经理`,
      )
    } else {
      ElMessage.success('每日货期巡检通过：无超期未报备采购单')
    }
    await fetchPurchaseOrders()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行每日货期巡检失败')
  } finally {
    deliveryPatrolling.value = false
  }
}

// =========================================================================
// Tab 3: 仓库净入库容差对账与 24h 超时入库清单 (API-031 RECONCILE_INBOUND)
// =========================================================================
const loadingDiffs = ref<boolean>(false)
const diffsError = ref<string>('')
const diffRows = ref<InboundDiffItem[]>([])
const diffTotal = ref<number>(0)
const wmsImportVisible = ref<boolean>(false)

const diffFilters = reactive({
  keyword: '',
  reconcile_status: '',
  timeout_only: false,
  over_tolerance_only: false,
  page: 1,
  page_size: 20,
})

const reconcileDrawerVisible = ref<boolean>(false)
const reconcileSubmitting = ref<boolean>(false)
const reconcileError = ref<string>('')
const reconcileForm = reactive({
  po_no: '',
  sku_code: '',
  ordered_qty: 0,
  supplier_shipped_qty: 0,
  warehouse_inbound_good_qty: 0,
  purchase_return_out_qty: 0,
  logistics_signed_at: null as string | null,
  first_inbound_at: null as string | null,
  remark: '',
})

const previewNetInboundQty = computed<number>(
  () =>
    Math.max(0, Number(reconcileForm.warehouse_inbound_good_qty || 0)) -
    Math.max(0, Number(reconcileForm.purchase_return_out_qty || 0)),
)

const diffColumns: SmartBizTableColumn[] = [
  { prop: 'po_no', label: '采购单 / SKU', width: 205, fixed: 'left', slotName: 'diffPoCol' },
  { prop: 'ordered_qty', label: '核准 / 发货 / 出货偏差', width: 185, slotName: 'ordShipCol' },
  { prop: 'net_inbound_qty', label: '净入库 (良品-采退)', width: 175, slotName: 'netInboundCol' },
  { prop: 'tolerance_diff_rate', label: '±3% 容差偏差', width: 135, align: 'center', slotName: 'tolCol' },
  { prop: 'inbound_timeout_24h', label: '24h 入库及时性', width: 165, align: 'center', slotName: 'timeoutCol' },
  {
    prop: 'deduction_amount',
    label: '异常扣款',
    width: 105,
    align: 'right',
    sensitiveCost: true,
    slotName: 'deductCol',
  },
  { prop: 'reconcile_status', label: '对账结论 (CHK-047)', width: 185, align: 'center', slotName: 'recStatusCol' },
  { prop: 'actions', label: '操作', width: 115, fixed: 'right', slotName: 'rowActions' },
]

const diffTableRows = computed<Record<string, unknown>[]>(
  () => diffRows.value as unknown as Record<string, unknown>[],
)

function asDiffRow(row: Record<string, unknown>): InboundDiffItem {
  return row as unknown as InboundDiffItem
}

function isShipDiffAbnormal(row: InboundDiffItem): boolean {
  return Math.abs(Number(row.shipment_diff_rate || 0)) > 5
}

function reconcileBadgeStatus(status: string): BadgeStatus {
  if (status === 'MATCHED' || status === 'RESOLVED') {
    return 'success'
  }
  if (status === 'OVER_TOLERANCE') {
    return 'danger'
  }
  if (status === 'SHIP_RECV_DIFF') {
    return 'warning'
  }
  return 'muted'
}

function reconcileLabel(status: string): string {
  const map: Record<string, string> = {
    PENDING: '待对账',
    MATCHED: 'MATCHED 合规',
    OVER_TOLERANCE: '超 ±3% 容差',
    SHIP_RECV_DIFF: '发收数不符',
    RESOLVED: '已差异结案',
  }
  return map[status] ?? status
}

async function fetchInboundDiffs(): Promise<void> {
  loadingDiffs.value = true
  diffsError.value = ''
  try {
    const data = await listInboundDiffs({
      keyword: diffFilters.keyword || undefined,
      reconcile_status: diffFilters.reconcile_status || undefined,
      timeout_only: diffFilters.timeout_only || undefined,
      over_tolerance_only: diffFilters.over_tolerance_only || undefined,
      page: diffFilters.page,
      page_size: diffFilters.page_size,
    })
    diffRows.value = data.records
    diffTotal.value = data.total
  } catch (err: unknown) {
    diffsError.value = err instanceof Error ? err.message : '加载仓库净入库容差对账列表失败'
  } finally {
    loadingDiffs.value = false
  }
}

function handleDiffSearch(): void {
  diffFilters.page = 1
  void fetchInboundDiffs()
}

function openReconcileDrawer(row: InboundDiffItem): void {
  reconcileError.value = ''
  reconcileForm.po_no = row.po_no
  reconcileForm.sku_code = row.sku_code
  reconcileForm.ordered_qty = row.ordered_qty
  reconcileForm.supplier_shipped_qty = row.supplier_shipped_qty
  reconcileForm.warehouse_inbound_good_qty = row.warehouse_inbound_good_qty
  reconcileForm.purchase_return_out_qty = row.purchase_return_out_qty
  reconcileForm.logistics_signed_at = row.logistics_signed_at
  reconcileForm.first_inbound_at = row.first_inbound_at
  reconcileForm.remark = ''
  reconcileDrawerVisible.value = true
}

async function handleSubmitReconcile(): Promise<void> {
  reconcileError.value = ''
  reconcileSubmitting.value = true
  try {
    const res = await runFulfillmentOrReconcile({
      mode: 'RECONCILE_INBOUND',
      po_no: reconcileForm.po_no,
      inbound_items: [
        {
          po_no: reconcileForm.po_no,
          sku_code: reconcileForm.sku_code,
          ordered_qty: reconcileForm.ordered_qty,
          supplier_shipped_qty: reconcileForm.supplier_shipped_qty,
          warehouse_inbound_good_qty: reconcileForm.warehouse_inbound_good_qty,
          purchase_return_out_qty: reconcileForm.purchase_return_out_qty,
          logistics_signed_at: reconcileForm.logistics_signed_at,
          first_inbound_at: reconcileForm.first_inbound_at,
          remark: reconcileForm.remark.trim(),
        },
      ],
    })
    reconcileDrawerVisible.value = false
    const primary = res.all_reconciled_rows[0]
    ElMessage.success(
      `对账完成：${reconcileForm.po_no} 净入库 ${primary?.net_inbound_qty ?? res.net_inbound_qty} 件 (${primary?.reconcile_status ?? '-'})`,
    )
    await fetchInboundDiffs()
    if (authStore.hasPerm('proc:po:read')) {
      await fetchPurchaseOrders()
    }
  } catch (err: unknown) {
    reconcileError.value = err instanceof Error ? err.message : '净入库容差重算失败'
  } finally {
    reconcileSubmitting.value = false
  }
}

async function uploadWmsExcel(file: File): Promise<ExcelImportOutcome> {
  const res = await importWmsInboundExcel(file)
  if (!res.errors || res.errors.length === 0) {
    await fetchInboundDiffs()
    if (authStore.hasPerm('proc:po:read')) {
      await fetchPurchaseOrders()
    }
  }
  return {
    successSummary: `WMS 入库流水导入成功：共处理 ${res.imported_row_cnt} 条（超容差 ${res.over_tolerance_cnt}，24h超时 ${res.timeout_24h_cnt}）`,
    errors: res.errors || [],
  }
}

function exportDiscrepancyCsv(): void {
  const csv = buildInboundDiscrepancyCsv(diffRows.value, maskCostPrice.value)
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' })
  triggerBrowserBlobDownload(blob, 'inbound-discrepancy-and-24h-timeout.csv')
  ElMessage.success('已导出净入库容差与 24h 超时清单 (UTF-8 BOM CSV)')
}

// =========================================================================
// 顶部 4-KPI（唯一 1 张深炭主卡“在途有效采购” + 3 张白卡，严格 ZERO 成本泄漏）
// =========================================================================
const activeInTransitQty = computed<number>(() =>
  poRows.value
    .filter((po) => po.po_status !== 'RISK_INTERCEPTED' && po.po_status !== 'CANCELLED')
    .reduce((acc, po) => acc + Math.max(0, Number(po.manual_total_order_qty || 0)), 0),
)

const interceptedPoCount = computed<number>(
  () => poRows.value.filter((po) => po.po_status === 'RISK_INTERCEPTED').length,
)

const interceptedQty = computed<number>(() =>
  poRows.value
    .filter((po) => po.po_status === 'RISK_INTERCEPTED')
    .reduce((acc, po) => acc + Math.max(0, Number(po.manual_total_order_qty || 0)), 0),
)

const overduePoCount = computed<number>(
  () => poRows.value.filter((po) => po.is_delivery_overdue).length,
)

const overToleranceCount = computed<number>(
  () =>
    diffRows.value.filter(
      (d) => d.is_over_tolerance || d.inbound_timeout_24h || d.is_inbound_timeout,
    ).length,
)

const tabOptions = computed<AjSegmentedOption[]>(() => {
  const opts: AjSegmentedOption[] = []
  if (canAccessLiveTier.value) {
    opts.push({ value: 'liveTier', label: '播后分层与追单预估', testId: 'page013-tab-liveTier' })
  }
  opts.push(
    { value: 'poCalc', label: '三要素测算与虚高拦截', testId: 'page013-tab-poCalc' },
    { value: 'delivery', label: '在途交期跟进', testId: 'page013-tab-delivery' },
    { value: 'reconcile', label: '仓库净入库 ±3% 对账', testId: 'page013-tab-reconcile' },
  )
  return opts
})

const headerSubtitle = computed<string>(
  () =>
    `${interceptedPoCount.value} 张追单触发虚高硬拦截 (CHK-045) 且不计入在途可售库存，${overToleranceCount.value} 项净入库偏差或 24h 超时待核账`,
)

onMounted(() => {
  if (!authStore.hasPerm('proc:po:read') && authStore.hasPerm('proc:live_tier:collab')) {
    activeTab.value = 'liveTier'
  }
  if (authStore.hasPerm('proc:po:read')) {
    void fetchPurchaseOrders()
  }
  if (authStore.hasPerm(['proc:inbound:reconcile', 'proc:po:read'])) {
    void fetchInboundDiffs()
  }
})
</script>

<template>
  <div class="aj-page procurement-workbench-page" data-testid="procurement-workbench-page">
    <!-- 顶部页头 + 分段切换 -->
    <AjPageHeader
      title="采购追单测算与出入库对账台"
      :subtitle="headerSubtitle"
      page-id="PAGE-013"
      badge="CHK-045 / 047 / 056"
    >
      <template #actions>
        <AjSegmented
          v-model="activeTab"
          :options="tabOptions"
          tone="dark"
          aria-label="采购协同模块切换"
          data-testid="page013-tabs"
        />
      </template>
    </AjPageHeader>

    <!-- 4-Card KPI 行：唯一 1 张深炭主卡（在途有效采购） + 3 张白卡 -->
    <section class="aj-kpi-grid" aria-label="采购追单与对账核心指标">
      <AjKpiCard
        variant="hero"
        label="在途有效采购"
        :value="activeInTransitQty.toLocaleString('zh-CN')"
        unit="件"
        :delta="`已剔除虚高拦截 ${interceptedQty} 件`"
        delta-tone="champagne"
        :spark-data="[280, 340, 310, 410, 460, Math.max(100, activeInTransitQty)]"
        :animate-enter="animateEnter"
        :stagger-index="0"
      />
      <AjKpiCard
        label="虚高硬拦截"
        :value="interceptedPoCount"
        unit="单"
        dot-tone="danger"
        :pulse="interceptedPoCount > 0"
        delta="CHK-045 待总经理特批"
        :delta-tone="interceptedPoCount > 0 ? 'down' : 'up'"
        :spark-data="[2, 1, 2, 1, 1, Math.max(1, interceptedPoCount)]"
        spark-color="#E5484D"
        :animate-enter="animateEnter"
        :stagger-index="1"
      />
      <AjKpiCard
        label="在途交期超期"
        :value="overduePoCount"
        unit="单"
        dot-tone="warning"
        delta="CHK-056 原交期锁死"
        delta-tone="neutral"
        :spark-data="[1, 2, 1, 2, 1, Math.max(1, overduePoCount)]"
        spark-color="#FFB800"
        :animate-enter="animateEnter"
        :stagger-index="2"
      />
      <AjKpiCard
        label="净入库超 ±3% 容差"
        :value="overToleranceCount"
        unit="单"
        dot-tone="violet"
        delta="CHK-047 核账 · 24h 超时"
        delta-tone="neutral"
        :spark-data="[1, 1, 2, 1, 2, Math.max(1, overToleranceCount)]"
        spark-color="#7B5CFF"
        :animate-enter="animateEnter"
        :stagger-index="3"
      />
    </section>

    <!-- ==================== Tab 0: 播后销量分层与追单区间预估 (REQ-045 / REQ-046) ==================== -->
    <LiveTierForecastPanel
      v-if="canAccessLiveTier && activeTab === 'liveTier'"
      @apply-forecast="handleApplyForecast"
    />

    <!-- ==================== Tab 1: 三要素测算与虚高拦截下单 ==================== -->
    <section v-show="activeTab === 'poCalc'" class="tab-content" data-testid="tab-po-calc">
      <!-- 三要素双栏实时测算卡 + 右侧供应商产能摘要侧栏 (REQ-048) -->
      <div v-perm="'proc:po:write'" class="aj-grid-main-aside calc-workspace-grid">
        <section class="aj-panel calc-card" data-testid="po-calc-card">
          <div class="calc-card-header">
            <div>
              <h3 class="aj-section-title">三要素下单测算器：AI 建议量 vs 人工填报采购量</h3>
              <span class="aj-section-sub">虚高 &gt;20% 或码比偏差 &gt;10% 强制锁定 RISK_INTERCEPTED 并剔除在途库存</span>
            </div>
            <div class="live-kpis">
              <span class="aj-pill aj-pill--info aj-num">AI 建议总量：{{ aiTotalSuggest }} 件</span>
              <span class="aj-pill aj-pill--muted aj-num">人工填报总量：{{ manualTotalOrder }} 件</span>
              <StatusBadge
                :status="isLiveInflated ? 'danger' : 'success'"
                :label="`虚高率：${liveInflationPct > 0 ? `+${liveInflationPct}` : liveInflationPct}%`"
                :pulse="isLiveInflated"
                data-testid="live-inflation-badge"
              />
              <StatusBadge
                :status="isSizeRatioDeviated ? 'danger' : 'success'"
                :label="`最大码比偏差：${liveMaxSizeRatioDevPct}%`"
                data-testid="live-size-dev-badge"
              />
            </div>
          </div>

          <!-- 实时虚高/尺码比例红灯预警条 -->
          <div v-if="isLiveInflated" class="error-banner-red" data-testid="live-inflation-alert">
            <strong>
              RISK_INTERCEPTED 虚高硬拦截预警 (CHK-045)：当前填报超出 AI 建议量 {{ liveInflationPct }}%（&gt; 20% 阈值）！
            </strong>
            提交后采购单将被强制锁定为 <code>RISK_INTERCEPTED</code>，严禁下发 ERP 且严禁计入在途可售库存，须经非自审总经理特批后方可放行！
          </div>
          <div v-if="isSizeRatioDeviated" class="warn-banner" data-testid="live-ratio-alert">
            <strong>尺码配比偏差预警 (CHK-045)：</strong>当前最大单码占比偏离历史实销比例 {{ liveMaxSizeRatioDevPct }}%（&gt; 10% 阈值）！
          </div>

          <div v-if="capacity42220Error" class="error-banner-red" data-testid="po-42220-banner">
            <strong>42220 产能核实拦截：</strong>{{ capacity42220Error }}
          </div>
          <div v-if="supplier42221Error" class="error-banner-red" data-testid="po-42221-banner">
            <strong>42221 供应商准入拦截：</strong>{{ supplier42221Error }}
          </div>
          <el-alert
            v-if="calcGeneralError"
            :title="calcGeneralError"
            type="error"
            show-icon
          />
          <el-alert
            v-if="lastFormulaDesc"
            :title="`三要素公式明细：${lastFormulaDesc}`"
            type="info"
            show-icon
            :closable="false"
          />

          <!-- ECharts AI 建议 vs 人工填报尺码对比柱状图 -->
          <div v-if="sizeCompareChartOption" class="chart-wrap">
            <EChartPanel
              :option="sizeCompareChartOption"
              height="185px"
              test-id="po-size-compare-chart"
            />
          </div>

          <div
            v-if="lastSupplierCapacity"
            class="capacity-summary-strip"
            data-testid="supplier-capacity-strip"
          >
            <span>
              供应商 <strong>{{ lastSupplierCapacity.supplier_name }}</strong>
              （周产能 <span class="aj-num">{{ lastSupplierCapacity.weekly_capacity_qty }}</span> 件 · 当前在途
              <span class="aj-num">{{ lastSupplierCapacity.active_in_transit_qty }}</span> 件 · 叠加负荷
              <span class="aj-num">{{ lastSupplierCapacity.projected_load_qty }}</span> 件）
            </span>
            <StatusBadge
              :status="lastSupplierCapacity.capacity_overload_warning ? 'danger' : 'success'"
              :label="lastSupplierCapacity.capacity_overload_warning ? '周产能超载预警' : '产能负荷可控'"
            />
          </div>
          <div v-if="lastSubmitTickets.length > 0" class="warn-banner" data-testid="po-tickets-banner">
            已生成红灯/黄灯预警工单：<strong>{{ lastSubmitTickets.join('、') }}</strong>
          </div>

          <div class="form-row-4">
            <el-input
              v-model="calcForm.spu_code"
              placeholder="SPU 货号 (如 SPU-2026AW-088)"
              data-testid="calc-spu-input"
              @input="calcDirty = true"
            />
            <el-input-number
              v-model="calcForm.supplier_id"
              :min="1"
              :controls="false"
              placeholder="供应商 ID (如 1)"
              data-testid="calc-supplier-id-input"
              style="width: 100%"
              @change="calcDirty = true"
            />
            <el-input
              v-model="calcForm.promised_delivery_date"
              placeholder="约定交期 YYYY-MM-DD"
              data-testid="calc-promised-date-input"
              @input="calcDirty = true"
            />
            <el-input
              v-if="!maskCostPrice"
              v-model="calcForm.unit_cost_price"
              placeholder="含税采购单价 (元，仅授权岗可见)"
              data-testid="calc-unit-cost-input"
              @input="calcDirty = true"
            />
          </div>

          <!-- 双栏 SKU AI建议 vs 人工填报矩阵 -->
          <div class="sku-matrix">
            <div class="sku-matrix-head">
              <span>SKU 编码</span>
              <span>历史码比(%)</span>
              <span>AI 建议量</span>
              <span>人工填报量</span>
              <span />
            </div>
            <div
              v-for="(row, idx) in calcForm.sku_items"
              :key="idx"
              class="sku-matrix-row"
            >
              <el-input v-model="row.sku_code" size="small" @input="calcDirty = true" />
              <el-input-number
                v-model="row.hist_size_ratio"
                size="small"
                :min="0"
                :max="100"
                :controls="false"
                @change="calcDirty = true"
              />
              <el-input-number
                v-model="row.ai_suggest_qty"
                size="small"
                :min="0"
                :controls="false"
                :data-testid="`ai-qty-${idx}`"
                @change="calcDirty = true"
              />
              <el-input-number
                v-model="row.manual_qty"
                size="small"
                :min="0"
                :controls="false"
                :data-testid="`manual-qty-${idx}`"
                @change="calcDirty = true"
              />
              <el-button
                :icon="Delete"
                size="small"
                circle
                plain
                type="danger"
                :disabled="calcForm.sku_items.length <= 1"
                @click="removeSkuRow(idx)"
              />
            </div>
            <el-button size="small" plain :icon="Plus" @click="addSkuRow">新增 SKU 尺码行</el-button>
          </div>

          <!-- REQ-049: 历史单价 & 近180天同品类 P50 比价与 CHK-044 议价复核区（RULE-036 严格仅授权角色可见） -->
          <div v-if="!maskCostPrice" class="price-compare-card" data-testid="price-compare-card">
            <div class="price-compare-head">
              <strong>REQ-049 · 历史单价 / 近 180 天品类 P50 比价与合作结算核验 (CHK-044)</strong>
              <div class="btn-group">
                <el-select
                  v-model="calcForm.coop_mode_snapshot"
                  size="small"
                  style="width: 145px"
                  data-testid="calc-coop-mode-select"
                  @change="calcDirty = true"
                >
                  <el-option v-for="m in COOP_MODE_OPTIONS" :key="m" :label="m" :value="m" />
                </el-select>
                <el-button
                  size="small"
                  plain
                  :loading="loadingPriceCompare"
                  data-testid="run-price-compare-btn"
                  @click="handleFetchPriceCompare"
                >
                  实时历史/P50 比价
                </el-button>
              </div>
            </div>

            <el-alert v-if="priceCompareError" :title="priceCompareError" type="error" show-icon />

            <div v-if="lastPriceCompare" class="price-compare-body">
              <div
                v-if="lastPriceCompare.triggers_chk044 || lastPriceCompare.is_price_high"
                class="warn-banner"
                data-testid="chk044-price-banner"
              >
                <strong>CHK-044 价格上浮议价复核预警：</strong>
                {{ (lastPriceCompare.price_reasons ?? []).join('；') || '当前报价高于同款历史或品类 180 天 P50 基准，须经采购主管议价复核留痕！' }}
                <div v-if="(lastPriceCompare.negotiation_hints ?? []).length > 0" class="sub-line">
                  议价建议：{{ (lastPriceCompare.negotiation_hints ?? []).join(' · ') }}
                </div>
              </div>

              <div class="price-metrics-grid">
                <div class="price-metric-item">
                  <span class="sub-line">同款历史最近价 / 最低价</span>
                  <strong class="aj-num" data-testid="price-hist-latest">
                    {{ lastPriceCompare.hist_latest_unit_cost_price ? `¥${lastPriceCompare.hist_latest_unit_cost_price}` : '无历史记录' }}
                    / {{ lastPriceCompare.hist_min_unit_cost_price ? `¥${lastPriceCompare.hist_min_unit_cost_price}` : '—' }}
                  </strong>
                  <span class="sub-line aj-num">
                    历史价差：{{ lastPriceCompare.hist_price_diff_rate ? `${lastPriceCompare.hist_price_diff_rate}%` : '—' }}
                  </span>
                </div>
                <div class="price-metric-item">
                  <span class="sub-line">近180天同品类 P50 中位价 (样本 {{ lastPriceCompare.category_p50_sample_count }})</span>
                  <strong class="aj-num" data-testid="price-cat-p50">
                    {{ lastPriceCompare.category_p50_unit_cost_price ? `¥${lastPriceCompare.category_p50_unit_cost_price}` : '样本不足' }}
                  </strong>
                  <span class="sub-line aj-num">
                    P50 偏差：{{ lastPriceCompare.category_p50_diff_rate ? `${lastPriceCompare.category_p50_diff_rate}%` : '—' }}
                  </span>
                </div>
                <div class="price-metric-item">
                  <span class="sub-line">合作结算方式一致性</span>
                  <strong :class="{ 'text-danger': !lastPriceCompare.coop_mode_matches_profile }">
                    {{ lastPriceCompare.coop_mode_matches_profile ? '与供应商主档一致' : '与主档结算方式不一致' }}
                  </strong>
                  <span v-if="lastPriceCompare.suggest_major_change_dual_sign" class="sub-line text-danger">
                    建议同步发起供应商重大事项双签流 (REQ-017)
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div class="capacity-submit-bar">
            <div class="capacity-check-col">
              <div class="capacity-check-box">
                <el-checkbox
                  v-model="calcForm.capacity_verified_flag"
                  data-testid="capacity-verified-checkbox"
                  @change="calcDirty = true"
                >
                  <strong>已完成供应商产能人工核实 (必填 · 未勾选将触发 42220 拦截)</strong>
                </el-checkbox>
              </div>
              <el-input
                v-model="calcForm.capacity_verify_note"
                size="small"
                placeholder="产能核实备注（如已电话工厂确认下周可排产 500 件）"
                data-testid="capacity-verify-note-input"
                @input="calcDirty = true"
              />
            </div>
            <div class="btn-group">
              <el-button
                plain
                :loading="calcSubmitting"
                data-testid="calc-preview-btn"
                @click="handleCalcOrSubmit('CALC_PREVIEW')"
              >
                三要素公式试算
              </el-button>
              <el-button
                type="primary"
                :loading="calcSubmitting"
                data-testid="create-submit-po-btn"
                @click="handleCalcOrSubmit('CREATE_SUBMIT_PO')"
              >
                提交采购单
              </el-button>
            </div>
          </div>
        </section>

        <!-- REQ-048 右侧供应商产能摘要与负荷侧边栏 -->
        <aside class="aj-panel capacity-sidebar-card" data-testid="capacity-sidebar-card">
          <div class="sidebar-head">
            <h3 class="aj-section-title">供应商产能与负荷摘要</h3>
            <el-button
              size="small"
              plain
              :loading="loadingCapacity"
              data-testid="fetch-capacity-btn"
              @click="handleFetchSupplierCapacity"
            >
              拉取产能
            </el-button>
          </div>
          <el-alert v-if="capacityFetchError" :title="capacityFetchError" type="error" show-icon />

          <div v-if="lastSupplierCapacity" class="sidebar-body">
            <div class="sidebar-supplier-title">
              <strong>{{ lastSupplierCapacity.supplier_name }}</strong>
              <StatusBadge
                :status="lastSupplierCapacity.missing_capacity_warning ? 'warning' : 'info'"
                :label="capacitySourceText(lastSupplierCapacity.capacity_source_label)"
                data-testid="capacity-source-tag"
              />
            </div>

            <div
              v-if="lastSupplierCapacity.missing_capacity_warning"
              class="warn-banner"
              data-testid="capacity-missing-warning"
            >
              缺少产能记录，请核实后补录同步至供应商档案！
            </div>
            <div
              v-if="lastSupplierCapacity.capacity_overload_warning"
              class="error-banner-red"
              data-testid="capacity-overload-warning"
            >
              疑似超周产能负荷（叠加负荷 {{ lastSupplierCapacity.projected_load_qty }} &gt; 周产能
              {{ lastSupplierCapacity.effective_weekly_capacity_qty ?? lastSupplierCapacity.weekly_capacity_qty }} 件）！
            </div>

            <div v-if="lastSupplierCapacity.utilization_rate_pct" class="cap-util-block">
              <div class="cap-kv">
                <span>周产能利用率</span>
                <strong class="aj-num" data-testid="capacity-utilization-pct">
                  {{ lastSupplierCapacity.utilization_rate_pct }}%
                </strong>
              </div>
              <el-progress
                :percentage="clampUtilizationPct(lastSupplierCapacity.utilization_rate_pct)"
                :status="lastSupplierCapacity.capacity_overload_warning ? 'exception' : 'success'"
                :stroke-width="8"
                :show-text="false"
              />
            </div>

            <div class="on-time-highlight">
              <span class="sub-line">近 90 天准时交货率</span>
              <div class="on-time-row">
                <strong class="on-time-val aj-num">
                  {{ lastSupplierCapacity.recent_90d_on_time_rate_pct ?? '—' }}%
                </strong>
                <StatusBadge status="success" label="履约监控" />
              </div>
            </div>

            <div class="cap-kv-list">
              <div class="cap-kv">
                <span>有效周产能</span>
                <strong class="aj-num">
                  {{ lastSupplierCapacity.effective_weekly_capacity_qty ?? lastSupplierCapacity.weekly_capacity_qty }} 件
                </strong>
              </div>
              <div class="cap-kv">
                <span>直播排期计划需求</span>
                <strong class="aj-num">{{ lastSupplierCapacity.active_live_planned_qty ?? 0 }} 件</strong>
              </div>
              <div class="cap-kv">
                <span>在途有效 PO 负荷 (剔除拦截单)</span>
                <strong class="aj-num">{{ lastSupplierCapacity.active_in_transit_qty }} 件</strong>
              </div>
              <div class="cap-kv">
                <span>本次叠加总负荷</span>
                <strong class="aj-num">{{ lastSupplierCapacity.projected_load_qty }} 件</strong>
              </div>
              <div class="cap-kv">
                <span>近 90 天质量异常次数</span>
                <strong class="aj-num">{{ lastSupplierCapacity.recent_90d_quality_incident_cnt ?? 0 }} 次</strong>
              </div>
            </div>
          </div>
          <p v-else class="sub-line">
            输入供应商 ID 后点击「拉取产能」或执行「三要素公式试算」，实时聚合供应商档案周产能、直播排期需求与在途 PO 负荷（严格剔除虚高拦截单）。
          </p>
        </aside>
      </div>

      <!-- 采购单台账列表 (SmartBizTable RULE-036 物理裁剪成本列) -->
      <div class="aj-panel tab-content">
        <div class="toolbar-row">
          <div class="filter-group">
            <el-input
              v-model="poFilters.keyword"
              placeholder="按采购单号 / SPU / 供应商检索"
              clearable
              style="width: 240px"
              @keyup.enter="handlePoSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-select
              v-model="poFilters.po_status"
              placeholder="全部采购单状态"
              clearable
              style="width: 185px"
              @change="handlePoSearch"
            >
              <el-option label="虚高硬拦截 (RISK_INTERCEPTED)" value="RISK_INTERCEPTED" />
              <el-option label="待主管审批 (PENDING_REVIEW)" value="PENDING_REVIEW" />
              <el-option label="已审批待发单 (APPROVED)" value="APPROVED" />
              <el-option label="已下发供应商 (ORDERED)" value="ORDERED" />
              <el-option label="入库超差锁定 (DIFF_LOCKED)" value="DIFF_LOCKED" />
            </el-select>
            <el-checkbox v-model="poFilters.intercepted_only" @change="handlePoSearch">
              仅看虚高拦截单
            </el-checkbox>
            <el-button plain :icon="Refresh" @click="fetchPurchaseOrders">刷新</el-button>
          </div>
        </div>

        <el-alert v-if="ordersError" :title="ordersError" type="error" show-icon />

        <SmartBizTable
          :data="poTableRows"
          :columns="poColumns"
          :loading="loadingOrders"
          :show-mask-notice="true"
          density="compact"
          row-key="po_id"
          data-testid="po-list-table"
        >
          <template #poNoCol="{ row }">
            <div class="cell-stack">
              <strong class="aj-num">{{ asPoRow(row).po_no }}</strong>
              <span class="sub-line aj-num">
                {{ asPoRow(row).spu_code }} · v{{ asPoRow(row).version }}
              </span>
            </div>
          </template>

          <template #supplierCol="{ row }">
            <div class="cell-stack">
              <span>{{ asPoRow(row).supplier_name }}</span>
              <span class="sub-line aj-num">{{ asPoRow(row).supplier_code }}</span>
            </div>
          </template>

          <template #qtyCol="{ row }">
            <span class="aj-num">
              AI {{ asPoRow(row).ai_total_suggest_qty }} / 报 {{ asPoRow(row).manual_total_order_qty }}
            </span>
          </template>

          <template #riskRateCol="{ row }">
            <div class="cell-stack">
              <StatusBadge
                :status="isPoInflatedRow(asPoRow(row)) ? 'danger' : 'success'"
                :label="`虚高 ${asPoRow(row).over_order_rate}%`"
              />
              <span v-if="asPoRow(row).is_ratio_abnormal" class="sub-line text-danger">
                CHK-045 尺码比例异常
              </span>
            </div>
          </template>

          <template #unitCostCol="{ row }">
            <span class="aj-num">
              {{ asPoRow(row).unit_cost_price ? `¥${asPoRow(row).unit_cost_price}` : '—' }}
            </span>
          </template>

          <template #totalAmtCol="{ row }">
            <span class="aj-num">
              {{ asPoRow(row).total_order_amount ? `¥${asPoRow(row).total_order_amount}` : '—' }}
            </span>
          </template>

          <template #histPriceDiffCol="{ row }">
            <span class="aj-num">
              {{ asPoRow(row).hist_price_diff_rate ? `${asPoRow(row).hist_price_diff_rate}%` : '—' }}
            </span>
          </template>

          <template #coopCol="{ row }">
            <span>{{ asPoRow(row).coop_mode_snapshot || '—' }}</span>
          </template>

          <template #poStatusCol="{ row }">
            <span
              class="aj-pill"
              :class="asPoRow(row).po_status === 'RISK_INTERCEPTED' ? 'aj-pill--danger' : `aj-pill--${poBadgeStatus(asPoRow(row).po_status)}`"
              :data-testid="`po-status-${asPoRow(row).po_no}`"
            >
              <span
                class="aj-pill__dot"
                :class="{ 'aj-breathe-dot': asPoRow(row).po_status === 'RISK_INTERCEPTED' }"
              />
              <el-icon v-if="asPoRow(row).po_status === 'RISK_INTERCEPTED'"><Lock /></el-icon>
              <span>{{ poStatusLabel(asPoRow(row).po_status) }}</span>
            </span>
          </template>

          <template #rowActions="{ row }">
            <div class="row-actions">
              <el-button
                link
                size="small"
                :data-testid="`po-detail-btn-${asPoRow(row).po_no}`"
                @click="openPoDetailDrawer(asPoRow(row).po_no)"
              >
                详情
              </el-button>
              <el-button
                v-if="asPoRow(row).po_status === 'RISK_INTERCEPTED'"
                v-perm="'proc:po:gm_approve'"
                link
                type="danger"
                size="small"
                :data-testid="`gm-approve-btn-${asPoRow(row).po_no}`"
                @click="openReviewDrawer(asPoRow(row))"
              >
                总经理特批
              </el-button>
              <el-button
                v-if="asPoRow(row).po_status === 'PENDING_REVIEW'"
                v-perm="['proc:po:dept_approve', 'proc:po:gm_approve']"
                link
                type="primary"
                size="small"
                :data-testid="`dept-approve-btn-${asPoRow(row).po_no}`"
                @click="openReviewDrawer(asPoRow(row))"
              >
                审批放行
              </el-button>
              <el-button
                v-if="asPoRow(row).po_status === 'APPROVED'"
                v-perm="['proc:po:write', 'proc:po:dept_approve', 'proc:po:gm_approve']"
                link
                type="success"
                size="small"
                :data-testid="`issue-order-btn-${asPoRow(row).po_no}`"
                @click="handleIssueApprovedOrder(asPoRow(row))"
              >
                正式下发
              </el-button>
            </div>
          </template>
        </SmartBizTable>

        <div v-if="poTotal > poFilters.page_size" class="pager-bar">
          <el-pagination
            v-model:current-page="poFilters.page"
            v-model:page-size="poFilters.page_size"
            :total="poTotal"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            @change="fetchPurchaseOrders"
          />
        </div>
      </div>
    </section>

    <!-- ==================== Tab 2: 在途交期跟进 (CHK-056 / CHK-046) ==================== -->
    <section v-show="activeTab === 'delivery'" class="aj-panel tab-content" data-testid="tab-po-delivery">
      <div class="toolbar-row">
        <div class="filter-group">
          <span class="sub-line">
            原约定交期 (promised_delivery_date) 永久锁死不可覆盖，延期仅更新 latest_eta_date 以便考核准时率 (TC-014)
          </span>
          <el-checkbox v-model="poFilters.overdue_only" @change="handlePoSearch">
            仅看超期未到货单
          </el-checkbox>
        </div>
        <el-button
          v-perm="['proc:po:write', 'proc:po:dept_approve', 'proc:po:gm_approve']"
          type="primary"
          :icon="WarningFilled"
          :loading="deliveryPatrolling"
          data-testid="daily-delivery-patrol-btn"
          @click="handleDailyDeliveryPatrol"
        >
          运行每日交期超期巡检 (CHK-056)
        </el-button>
      </div>

      <el-alert
        v-if="lastFollowNotice"
        :title="lastFollowNotice"
        type="success"
        show-icon
        data-testid="follow-delivery-notice"
      />

      <SmartBizTable
        :data="poTableRows"
        :columns="deliveryColumns"
        :loading="loadingOrders"
        density="compact"
        row-key="po_id"
        data-testid="po-delivery-table"
      >
        <template #delivPoCol="{ row }">
          <div class="cell-stack">
            <strong class="aj-num">{{ asPoRow(row).po_no }}</strong>
            <span class="sub-line">{{ asPoRow(row).spu_code }} · {{ asPoRow(row).supplier_name }}</span>
          </div>
        </template>

        <template #promisedCol="{ row }">
          <div class="cell-stack" :data-testid="`promised-date-${asPoRow(row).po_no}`">
            <strong class="aj-num">{{ asPoRow(row).promised_delivery_date }}</strong>
            <span class="aj-pill aj-pill--muted">原交期不可覆盖</span>
          </div>
        </template>

        <template #etaCol="{ row }">
          <span class="aj-num" :data-testid="`eta-date-${asPoRow(row).po_no}`">
            {{ asPoRow(row).latest_eta_date || '—' }}
          </span>
        </template>

        <template #delivQtyCol="{ row }">
          <span class="aj-num">{{ asPoRow(row).manual_total_order_qty }} 件</span>
        </template>

        <template #overdueCol="{ row }">
          <StatusBadge
            v-if="asPoRow(row).is_delivery_overdue"
            status="danger"
            label="CHK-056 交期超期"
            :pulse="true"
            :data-testid="`chk056-badge-${asPoRow(row).po_no}`"
          />
          <StatusBadge v-else status="success" label="交期正常" />
        </template>

        <template #delivStatusCol="{ row }">
          <StatusBadge
            :status="poBadgeStatus(asPoRow(row).po_status)"
            :label="poStatusLabel(asPoRow(row).po_status)"
          />
        </template>

        <template #rowActions="{ row }">
          <el-button
            v-perm="['proc:po:write', 'proc:po:dept_approve', 'proc:po:gm_approve']"
            link
            type="primary"
            size="small"
            :icon="Edit"
            :data-testid="`delay-disposal-btn-${asPoRow(row).po_no}`"
            @click="openDelayDrawer(asPoRow(row))"
          >
            延期/出货回写
          </el-button>
        </template>
      </SmartBizTable>

      <div v-if="poTotal > poFilters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="poFilters.page"
          v-model:page-size="poFilters.page_size"
          :total="poTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @change="fetchPurchaseOrders"
        />
      </div>
    </section>

    <!-- ==================== Tab 3: 仓库净入库容差对账与 24h 超时入库清单 ==================== -->
    <section
      v-show="activeTab === 'reconcile'"
      class="aj-panel tab-content"
      data-testid="tab-inbound-reconcile"
    >
      <div class="toolbar-row">
        <div class="filter-group">
          <el-input
            v-model="diffFilters.keyword"
            placeholder="按采购单号 / SKU / SPU 检索"
            clearable
            style="width: 220px"
            @keyup.enter="handleDiffSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-checkbox
            v-model="diffFilters.timeout_only"
            data-testid="filter-timeout-24h"
            @change="handleDiffSearch"
          >
            仅看 24h 签收未入库超时清单
          </el-checkbox>
          <el-checkbox
            v-model="diffFilters.over_tolerance_only"
            data-testid="filter-over-tolerance"
            @change="handleDiffSearch"
          >
            仅看超 ±3% 净入库容差 (CHK-047)
          </el-checkbox>
          <el-button plain :icon="Refresh" @click="fetchInboundDiffs">刷新</el-button>
        </div>

        <div class="btn-group">
          <el-button
            v-perm="'proc:inbound:reconcile'"
            plain
            :icon="Upload"
            data-testid="open-wms-import-btn"
            @click="wmsImportVisible = true"
          >
            导入 WMS 入库流水
          </el-button>
          <el-button
            plain
            :icon="Download"
            data-testid="export-discrepancy-csv-btn"
            @click="exportDiscrepancyCsv"
          >
            导出超差与 24h 超时清单 (CSV)
          </el-button>
        </div>
      </div>

      <el-alert v-if="diffsError" :title="diffsError" type="error" show-icon />

      <SmartBizTable
        :data="diffTableRows"
        :columns="diffColumns"
        :loading="loadingDiffs"
        :show-mask-notice="true"
        density="compact"
        row-key="diff_id"
        data-testid="inbound-diffs-table"
      >
        <template #diffPoCol="{ row }">
          <div class="cell-stack">
            <strong class="aj-num">{{ asDiffRow(row).po_no }}</strong>
            <span class="sub-line aj-num">
              {{ asDiffRow(row).sku_code }} · {{ asDiffRow(row).spu_code }}
            </span>
          </div>
        </template>

        <template #ordShipCol="{ row }">
          <div class="cell-stack">
            <span class="aj-num">
              核准 {{ asDiffRow(row).ordered_qty }} / 发 {{ asDiffRow(row).supplier_shipped_qty }}
            </span>
            <StatusBadge
              v-if="isShipDiffAbnormal(asDiffRow(row))"
              status="warning"
              :label="`CHK-046 出货偏差 ${asDiffRow(row).shipment_diff_rate}%`"
              :data-testid="`chk046-badge-${asDiffRow(row).po_no}`"
            />
          </div>
        </template>

        <template #netInboundCol="{ row }">
          <div class="cell-stack" :data-testid="`net-inbound-${asDiffRow(row).po_no}`">
            <strong class="aj-num">净入库 {{ asDiffRow(row).net_inbound_qty }} 件</strong>
            <span class="sub-line aj-num">
              良品 {{ asDiffRow(row).warehouse_inbound_good_qty }} - 采退 {{ asDiffRow(row).purchase_return_out_qty }}
            </span>
          </div>
        </template>

        <template #tolCol="{ row }">
          <StatusBadge
            :status="asDiffRow(row).is_over_tolerance ? 'danger' : 'success'"
            :label="`${asDiffRow(row).tolerance_diff_rate}%`"
            :data-testid="`tolerance-rate-${asDiffRow(row).po_no}`"
          />
        </template>

        <template #timeoutCol="{ row }">
          <StatusBadge
            v-if="asDiffRow(row).inbound_timeout_24h || asDiffRow(row).is_inbound_timeout"
            status="danger"
            label="签收超 24h 未入库 (CHK-047)"
            :pulse="true"
            :data-testid="`timeout-24h-${asDiffRow(row).po_no}`"
          />
          <StatusBadge v-else status="success" label="24h 内及时入库" />
        </template>

        <template #deductCol="{ row }">
          <span class="aj-num">
            {{ asDiffRow(row).deduction_amount ? `¥${asDiffRow(row).deduction_amount}` : '—' }}
          </span>
        </template>

        <template #recStatusCol="{ row }">
          <div class="cell-stack">
            <StatusBadge
              :status="reconcileBadgeStatus(asDiffRow(row).reconcile_status)"
              :label="reconcileLabel(asDiffRow(row).reconcile_status)"
              :data-testid="`reconcile-status-${asDiffRow(row).po_no}`"
            />
            <span v-if="asDiffRow(row).follow_and_diff_remark" class="sub-line">
              {{ asDiffRow(row).follow_and_diff_remark }}
            </span>
          </div>
        </template>

        <template #rowActions="{ row }">
          <el-button
            v-perm="[
              'proc:inbound:reconcile',
              'proc:po:write',
              'proc:po:dept_approve',
              'proc:po:gm_approve',
            ]"
            link
            type="primary"
            size="small"
            :data-testid="`manual-reconcile-btn-${asDiffRow(row).po_no}`"
            @click="openReconcileDrawer(asDiffRow(row))"
          >
            采退重算
          </el-button>
        </template>
      </SmartBizTable>

      <div v-if="diffTotal > diffFilters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="diffFilters.page"
          v-model:page-size="diffFilters.page_size"
          :total="diffTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @change="fetchInboundDiffs"
        />
      </div>
    </section>

    <!-- 采购单详情抽屉（RULE-036 成本与结算条款物理屏蔽） -->
    <el-drawer
      v-model="detailDrawerVisible"
      :title="`采购单全链路详情：${activePoDetail?.order.po_no || ''}`"
      size="540px"
      data-testid="po-detail-drawer"
    >
      <div v-if="detailLoading" class="sub-line">正在加载采购单详情...</div>
      <div v-else-if="activePoDetail" class="detail-stack">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="采购单号">{{ activePoDetail.order.po_no }}</el-descriptions-item>
          <el-descriptions-item label="状态">{{ poStatusLabel(activePoDetail.order.po_status) }}</el-descriptions-item>
          <el-descriptions-item label="SPU">{{ activePoDetail.order.spu_code }} {{ activePoDetail.order.spu_name }}</el-descriptions-item>
          <el-descriptions-item label="供应商">{{ activePoDetail.order.supplier_name }}</el-descriptions-item>
          <el-descriptions-item label="AI 建议量">{{ activePoDetail.order.ai_total_suggest_qty }}</el-descriptions-item>
          <el-descriptions-item label="人工填报量">{{ activePoDetail.order.manual_total_order_qty }}</el-descriptions-item>
          <el-descriptions-item label="原约定交期">{{ activePoDetail.order.promised_delivery_date }}</el-descriptions-item>
          <el-descriptions-item label="最新 ETA">{{ activePoDetail.order.latest_eta_date }}</el-descriptions-item>
          <el-descriptions-item v-if="!maskCostPrice" label="采购单价">
            ¥{{ activePoDetail.order.unit_cost_price ?? '—' }}
          </el-descriptions-item>
          <el-descriptions-item v-if="!maskCostPrice" label="采购总额">
            ¥{{ activePoDetail.order.total_order_amount ?? '—' }}
          </el-descriptions-item>
        </el-descriptions>
        <div class="capacity-summary-strip">
          <span>
            供应商周产能 {{ activePoDetail.supplier_capacity.weekly_capacity_qty }} 件 · 在途
            {{ activePoDetail.supplier_capacity.active_in_transit_qty }} 件
          </span>
        </div>
      </div>
    </el-drawer>

    <!-- 采购单审批 / 总经理特批抽屉 (40303 + 40901) -->
    <el-drawer
      v-model="reviewDrawerVisible"
      :title="`采购单复核审批：${reviewTargetPo?.po_no || ''}`"
      size="480px"
      data-testid="po-review-drawer"
    >
      <div v-if="review40303Error" class="error-banner-red" data-testid="po-40303-banner">
        <strong>40303 防自审/权限硬拦截：</strong>{{ review40303Error }}
      </div>
      <el-alert
        v-if="reviewGeneralError"
        :title="reviewGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form v-if="reviewTargetPo" label-position="top">
        <el-form-item label="采购单与状态">
          <el-input
            :model-value="`${reviewTargetPo.po_no} · ${poStatusLabel(reviewTargetPo.po_status)} · v${reviewTargetPo.version}`"
            disabled
          />
        </el-form-item>
        <el-form-item label="审批决定">
          <el-radio-group v-model="reviewForm.decision">
            <el-radio-button
              v-if="reviewTargetPo.po_status === 'RISK_INTERCEPTED'"
              value="FORCE_APPROVE"
            >
              总经理人工特批放行
            </el-radio-button>
            <el-radio-button v-else value="APPROVE">常规审批通过</el-radio-button>
            <el-radio-button value="REJECT">驳回退草稿</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="reviewForm.decision !== 'REJECT'">
          <el-checkbox v-model="reviewForm.issue_immediately">
            审批通过后立即下发供应商 (ORDERED，正式计入在途可售库存)
          </el-checkbox>
        </el-form-item>
        <el-form-item label="审批意见（写入防篡改审计日志）">
          <el-input v-model="reviewForm.review_comment" type="textarea" :rows="3" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="reviewDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="reviewSubmitting"
            data-testid="submit-po-review-btn"
            @click="handleSubmitReview"
          >
            确认审批
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 交期延期与出货回写抽屉 (42222) -->
    <el-drawer
      v-model="delayDrawerVisible"
      title="在途交期延期处置与出货回写 (API-031 FOLLOW_DELIVERY)"
      size="480px"
      data-testid="po-delay-drawer"
    >
      <div v-if="delay42222Error" class="error-banner-red" data-testid="po-42222-banner">
        <strong>42222 延期必填校验拦截：</strong>{{ delay42222Error }}
      </div>
      <el-alert
        v-if="delayGeneralError"
        :title="delayGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="原约定交期 (永久锁定不可覆盖)">
          <el-input :model-value="delayForm.promised_delivery_date" disabled />
        </el-form-item>
        <el-form-item label="延期处置决策">
          <el-radio-group v-model="delayForm.disposal_decision" @change="delayDirty = true">
            <el-radio-button value="DELAY_CONFIRM">确认延期</el-radio-button>
            <el-radio-button value="URGE_SPLIT">催货分批出货</el-radio-button>
            <el-radio-button value="ADJUST_LIVE">调整直播排期</el-radio-button>
            <el-radio-button value="CANCEL_PO">取消采购单</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="新预计到货日期 latest_eta_date (延期必填 · 42222)" required>
          <el-input
            v-model="delayForm.latest_eta_date"
            placeholder="YYYY-MM-DD (如 2026-12-25)"
            data-testid="delay-new-eta-input"
            @input="delayDirty = true"
          />
        </el-form-item>
        <el-form-item label="供应商申报出货数 (偏差 >5% 自动触发 CHK-046)">
          <el-input-number v-model="delayForm.shipped_qty" :min="0" @change="delayDirty = true" />
        </el-form-item>
        <el-form-item label="延期应急处置说明">
          <el-input v-model="delayForm.remark" type="textarea" :rows="3" @input="delayDirty = true" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="delayDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="delaySubmitting"
            data-testid="submit-delay-btn"
            @click="handleSubmitDelay"
          >
            保存延期回写
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 仓库净入库采退重算抽屉 -->
    <el-drawer
      v-model="reconcileDrawerVisible"
      title="仓库净入库容差对账重算 (净入库 = 良品 - 采退)"
      size="460px"
      data-testid="inbound-reconcile-drawer"
    >
      <el-alert v-if="reconcileError" :title="reconcileError" type="error" show-icon style="margin-bottom: 12px" />
      <el-form label-position="top">
        <el-form-item label="采购单与 SKU">
          <el-input :model-value="`${reconcileForm.po_no} · ${reconcileForm.sku_code}`" disabled />
        </el-form-item>
        <el-form-item label="供应商申报发货数">
          <el-input-number v-model="reconcileForm.supplier_shipped_qty" :min="0" />
        </el-form-item>
        <el-form-item label="仓库良品入库数">
          <el-input-number v-model="reconcileForm.warehouse_inbound_good_qty" :min="0" />
        </el-form-item>
        <el-form-item label="采购退货出库数 (扣减后净入库重算容差)">
          <el-input-number
            v-model="reconcileForm.purchase_return_out_qty"
            :min="0"
            data-testid="reconcile-return-out-input"
          />
        </el-form-item>
        <div class="capacity-summary-strip">
          <span>实时预览净入库：<strong class="aj-num">{{ previewNetInboundQty }} 件</strong>（核准量 {{ reconcileForm.ordered_qty }} 件）</span>
        </div>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="reconcileDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="reconcileSubmitting"
            data-testid="submit-reconcile-btn"
            @click="handleSubmitReconcile"
          >
            执行净入库重算
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 复用 ExcelImportDrawer 导入 WMS 出入库流水 -->
    <ExcelImportDrawer
      v-model="wmsImportVisible"
      title="导入 WMS 仓库签收与出入库流水 (.xlsx / .csv)"
      description="自动按 净入库 = 良品入库 - 采退出库 核对 ±3% 容差与签收超 24h 入库及时性，异常行精确定位报错。"
      accept=".xlsx,.csv"
      :template-columns="[
        'po_no',
        'sku_code',
        'ordered_qty',
        'supplier_shipped_qty',
        'warehouse_inbound_good_qty',
        'purchase_return_out_qty',
        'logistics_signed_at',
        'first_inbound_at',
        'remark',
      ]"
      :upload-handler="uploadWmsExcel"
    />
  </div>
</template>

<style scoped>
.tab-content {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}

.calc-workspace-grid {
  align-items: start;
}

.calc-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.calc-card-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 10px;
}

.live-kpis {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.chart-wrap {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
}

.form-row-4 {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.sku-matrix {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
}

.sku-matrix-head,
.sku-matrix-row {
  display: grid;
  grid-template-columns: 1.5fr 0.9fr 1fr 1fr 40px;
  gap: 8px;
  align-items: center;
}

.sku-matrix-head {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-ink-2);
}

.capacity-summary-strip {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  background-color: var(--aj-cobalt-tint);
  border: 1px solid rgba(45, 91, 255, 0.22);
  border-radius: var(--aj-r-md);
  font-size: 13px;
  color: var(--aj-cobalt-ink);
}

.capacity-submit-bar {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  flex-wrap: wrap;
  gap: 12px;
}

.capacity-check-box {
  padding: 8px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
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
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.cell-stack,
.detail-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.text-danger {
  color: var(--aj-risk-high-ink);
  font-weight: 600;
}

.row-actions {
  display: flex;
  gap: 6px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.error-banner-red {
  padding: 10px 14px;
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.32);
  border-radius: var(--aj-r-md);
  color: var(--aj-risk-high-ink);
  font-size: 13px;
}

.warn-banner {
  padding: 10px 14px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  border-radius: var(--aj-r-md);
  color: var(--aj-sun-ink);
  font-size: 13px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.capacity-sidebar-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sidebar-head,
.sidebar-supplier-title,
.price-compare-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.sidebar-body,
.price-compare-body,
.capacity-check-col {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.capacity-check-col {
  flex: 1;
  min-width: 260px;
}

.on-time-highlight {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.on-time-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.on-time-val {
  font-size: 28px;
  font-weight: 600;
  color: var(--aj-ink);
  line-height: 1.1;
}

.cap-kv-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: 12.5px;
}

.cap-kv {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  color: var(--aj-ink-2);
}

.cap-kv strong {
  color: var(--aj-ink);
}

.cap-util-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.price-compare-card {
  padding: 12px 14px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.price-metrics-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.price-metric-item {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

@media (max-width: 960px) {
  .form-row-4 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .price-metrics-grid {
    grid-template-columns: 1fr;
  }
}
</style>
