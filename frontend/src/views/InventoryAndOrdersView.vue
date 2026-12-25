<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  Close,
  DocumentChecked,
  Edit,
  Refresh,
  Search,
  Upload,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  extractAbnormalReportError,
  getSkuFormulaCard,
  importInventorySnapshotExcel,
  importPendingOrdersExcel,
  listInventorySnapshots,
  listPendingOrders,
  recalculateOrReportInventory,
  runOrderOverdueMonitor,
  type InventoryChannelCode,
  type InventoryFormulaInspectCard,
  type InventorySnapshotItem,
  type OrderBucketSummary,
  type PendingOrderItem,
  type ShopHealthMonitorResponse,
  type SlaBucketCode,
} from '@/api/inventoryOrders'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import TrafficReturnMonitorPanel from '@/components/TrafficReturnMonitorPanel.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const authStore = useAuthStore()

const canReadInventory = computed<boolean>(() => authStore.hasPerm('ops:inventory:read'))
const canReadOrders = computed<boolean>(() => authStore.hasPerm('ops:orders:read'))

const activeTab = ref<'inventory' | 'pendingOrders' | 'trafficReturn'>(
  !canReadInventory.value && canReadOrders.value ? 'pendingOrders' : 'inventory',
)

// =========================================================================
// Tab 1: 同源四渠道可售库存与单款公式抽算 (API-026)
// =========================================================================
const loadingInv = ref<boolean>(false)
const invError = ref<string>('')
const invRows = ref<InventorySnapshotItem[]>([])
const invTotal = ref<number>(0)
const recalculating = ref<boolean>(false)
const patrolling1800 = ref<boolean>(false)
const lastPatrol1800Notice = ref<string>('')
const lastPatrol1800Tickets = ref<string[]>([])
const invImportVisible = ref<boolean>(false)

const invFilters = reactive({
  keyword: '',
  stock_stage_type: '',
  abnormal_status: '',
  low_stock_only: false,
  negative_pool_only: false,
  page: 1,
  page_size: 20,
})

// 单款公式抽算抽屉
const formulaDrawerVisible = ref<boolean>(false)
const loadingFormula = ref<boolean>(false)
const formulaCard = ref<InventoryFormulaInspectCard | null>(null)
const formulaError = ref<string>('')

// 异常库存报备抽屉 (SUBMIT_ABNORMAL_REPORT -> 42217)
const reportDrawerVisible = ref<boolean>(false)
const reportSubmitting = ref<boolean>(false)
const reportDirty = ref<boolean>(false)
const report42217Error = ref<string>('')
const reportGeneralError = ref<string>('')
const reportForm = reactive({
  sku_code: '',
  spu_code: '',
  raw_pool: 0,
  abnormal_reason: '',
  disposal_plan: '',
  version: 1,
})

const reportUnsavedGuard = useUnsavedGuard({
  formKey: 'page011:abnormal-stock-report',
  label: '异常库存总经理报备单',
  isDirty: () => reportDrawerVisible.value && reportDirty.value,
  getDraftPayload: () => ({
    sku_code: reportForm.sku_code,
    abnormal_reason: reportForm.abnormal_reason,
    disposal_plan: reportForm.disposal_plan,
  }),
})

// 严格白名单列（0 采购成本 / 0 结算条款）
const invColumns: SmartBizTableColumn[] = [
  { prop: 'sku_code', label: 'SKU / 货品阶段', width: 220, fixed: 'left', slotName: 'skuCol' },
  { prop: 'oversell_factor_k', label: '系数 k', width: 82, align: 'center', slotName: 'factorCol' },
  { prop: 'raw_sellable_pool_qty', label: '账面净池 (可负)', width: 132, align: 'center', slotName: 'rawPoolCol' },
  { prop: 'channel_douyin', label: '抖音可售', width: 96, align: 'right', slotName: 'chDouyin' },
  { prop: 'channel_tmall', label: '天猫可售', width: 96, align: 'right', slotName: 'chTmall' },
  { prop: 'channel_wechat', label: '视频号', width: 88, align: 'right', slotName: 'chWechat' },
  { prop: 'channel_xhs', label: '小红书', width: 88, align: 'right', slotName: 'chXhs' },
  { prop: 'is_low_stock', label: '安全库存 / 报备态', minWidth: 195, slotName: 'statusCol' },
  { prop: 'actions', label: '操作', width: 175, fixed: 'right', slotName: 'rowActions' },
]

const invTableRows = computed<Record<string, unknown>[]>(
  () => invRows.value as unknown as Record<string, unknown>[],
)

function asInvRow(row: Record<string, unknown>): InventorySnapshotItem {
  return row as unknown as InventorySnapshotItem
}

function stageLabel(stage: string): string {
  const map: Record<string, string> = {
    PURCHASE_UNARRIVED: '采购款/在途款',
    NEW_INBOUND: '新品入库款',
    OLD_RETURN_STOCK: '老品销退现货',
  }
  return map[stage] ?? stage
}

function abnormalStatusLabel(status: string): string {
  const map: Record<string, string> = {
    NORMAL: '正常',
    NEED_REPORT: '待主动报备',
    REPORTED: '已报备总经理',
    UNREPORTED_ALERT: '逾期未报备(黄灯)',
  }
  return map[status] ?? status
}

function clampedChannelVal(row: InventorySnapshotItem, channel: string): number {
  const raw = Number(row.channel_sellable_json?.[channel] ?? 0)
  return raw < 0 ? 0 : raw
}

async function fetchInventory(): Promise<void> {
  loadingInv.value = true
  invError.value = ''
  try {
    const data = await listInventorySnapshots({
      keyword: invFilters.keyword || undefined,
      stock_stage_type: invFilters.stock_stage_type || undefined,
      abnormal_status: invFilters.abnormal_status || undefined,
      low_stock_only: invFilters.low_stock_only || undefined,
      negative_pool_only: invFilters.negative_pool_only || undefined,
      page: invFilters.page,
      page_size: invFilters.page_size,
    })
    invRows.value = data.records
    invTotal.value = data.total
  } catch (err: unknown) {
    invError.value = err instanceof Error ? err.message : '加载四渠道可售库存快照失败'
  } finally {
    loadingInv.value = false
  }
}

function handleInvSearch(): void {
  invFilters.page = 1
  void fetchInventory()
}

function handleInvReset(): void {
  invFilters.keyword = ''
  invFilters.stock_stage_type = ''
  invFilters.abnormal_status = ''
  invFilters.low_stock_only = false
  invFilters.negative_pool_only = false
  invFilters.page = 1
  void fetchInventory()
}

async function handleRecalcAll(): Promise<void> {
  recalculating.value = true
  try {
    const res = await recalculateOrReportInventory({ action: 'RECALC_ALL' })
    if (res.debounced) {
      ElMessage.info('30 秒内已触发过全量重算，已自动合并返回最新有效快照')
    } else {
      ElMessage.success(
        `重算完成：更新 ${res.updated_sku_cnt} 个 SKU，低库存预警 ${res.low_stock_alert_cnt} 个，负库存池归零 ${res.negative_pool_cnt} 个`,
      )
    }
    await fetchInventory()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '重算四渠道可售库存失败')
  } finally {
    recalculating.value = false
  }
}

async function handleRunPatrol1800(): Promise<void> {
  patrolling1800.value = true
  lastPatrol1800Notice.value = ''
  lastPatrol1800Tickets.value = []
  try {
    const res = await recalculateOrReportInventory({
      action: 'PATROL_UNREPORTED_1800',
      force_after_cutoff: true,
    })
    const tickets = res.chk048_tickets ?? []
    lastPatrol1800Tickets.value = tickets
    const alertCnt = res.unreported_alert_cnt ?? tickets.length
    if (alertCnt > 0) {
      lastPatrol1800Notice.value = `18:00 异常库存未报备巡检捕获 ${alertCnt} 个逾期未报备 SKU，已直推总经理生成 CHK-048 黄灯工单`
      ElMessage.warning(lastPatrol1800Notice.value)
    } else {
      lastPatrol1800Notice.value = `18:00 未报备巡检通过（截止线 ${res.cutoff_hhmm ?? '18:00'}）：无逾期未报备异常库存`
      ElMessage.success(lastPatrol1800Notice.value)
    }
    await fetchInventory()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行 18:00 异常库存未报备巡检失败')
  } finally {
    patrolling1800.value = false
  }
}

async function openFormulaDrawer(skuCode: string): Promise<void> {
  formulaDrawerVisible.value = true
  loadingFormula.value = true
  formulaError.value = ''
  formulaCard.value = null
  try {
    formulaCard.value = await getSkuFormulaCard(skuCode)
  } catch (err: unknown) {
    formulaError.value = err instanceof Error ? err.message : '加载单款库存公式抽算卡失败'
  } finally {
    loadingFormula.value = false
  }
}

function openAbnormalReportDrawer(row: InventorySnapshotItem): void {
  report42217Error.value = ''
  reportGeneralError.value = ''
  reportDirty.value = false
  reportForm.sku_code = row.sku_code
  reportForm.spu_code = row.spu_code
  reportForm.raw_pool = row.raw_sellable_pool_qty
  reportForm.abnormal_reason = ''
  reportForm.disposal_plan = ''
  reportForm.version = row.version
  reportDrawerVisible.value = true
}

async function handleSubmitAbnormalReport(): Promise<void> {
  report42217Error.value = ''
  reportGeneralError.value = ''
  reportSubmitting.value = true
  try {
    await recalculateOrReportInventory(
      {
        action: 'SUBMIT_ABNORMAL_REPORT',
        sku_codes: [reportForm.sku_code],
        abnormal_reason: reportForm.abnormal_reason.trim(),
        disposal_plan: reportForm.disposal_plan.trim(),
        version: reportForm.version,
      },
      {
        onConflictResolved: () => {
          reportDirty.value = false
          reportUnsavedGuard.clearSavedDraft()
          reportDrawerVisible.value = false
          void fetchInventory()
        },
        onConflictAdopted: (_snap, newVer) => {
          reportForm.version = newVer
          reportDirty.value = false
          reportUnsavedGuard.clearSavedDraft()
        },
      },
    )
    reportDirty.value = false
    reportUnsavedGuard.clearSavedDraft()
    reportDrawerVisible.value = false
    ElMessage.success(`已向总经理提交 ${reportForm.sku_code} 异常库存报备单`)
    await fetchInventory()
  } catch (err: unknown) {
    const err42217 = extractAbnormalReportError(err)
    if (err42217) {
      report42217Error.value = err42217
      return
    }
    reportGeneralError.value = err instanceof Error ? err.message : '提交异常库存报备失败'
  } finally {
    reportSubmitting.value = false
  }
}

async function uploadInventoryExcel(file: File): Promise<ExcelImportOutcome> {
  const res = await importInventorySnapshotExcel(file)
  if (!res.errors || res.errors.length === 0) {
    await fetchInventory()
  }
  return {
    successSummary: `成功导入并重算 ${res.imported_sku_cnt} 个 SKU 库存因子（批次 ${res.calc_batch_no}）`,
    errors: res.errors || [],
  }
}

// =========================================================================
// Tab 2: 待发订单四档超时催发台 (API-027 ORDER_OVERDUE / URGE_FEEDBACK)
// =========================================================================
const loadingOrders = ref<boolean>(false)
const ordersError = ref<string>('')
const orderRows = ref<PendingOrderItem[]>([])
const ordersTotal = ref<number>(0)
const bucketStats = ref<OrderBucketSummary[]>([
  {
    bucket_code: '24H',
    warn_lead_hours: 4,
    total_cnt: 0,
    normal_cnt: 0,
    near_overdue_cnt: 0,
    overdue_cnt: 0,
    urged_shipped_cnt: 0,
    reported_delay_cnt: 0,
  },
  {
    bucket_code: '48H',
    warn_lead_hours: 8,
    total_cnt: 0,
    normal_cnt: 0,
    near_overdue_cnt: 0,
    overdue_cnt: 0,
    urged_shipped_cnt: 0,
    reported_delay_cnt: 0,
  },
  {
    bucket_code: '3D',
    warn_lead_hours: 18,
    total_cnt: 0,
    normal_cnt: 0,
    near_overdue_cnt: 0,
    overdue_cnt: 0,
    urged_shipped_cnt: 0,
    reported_delay_cnt: 0,
  },
  {
    bucket_code: '7D',
    warn_lead_hours: 24,
    total_cnt: 0,
    normal_cnt: 0,
    near_overdue_cnt: 0,
    overdue_cnt: 0,
    urged_shipped_cnt: 0,
    reported_delay_cnt: 0,
  },
])
const patrollingOrders = ref<boolean>(false)
const lastOrderPatrolResp = ref<ShopHealthMonitorResponse | null>(null)
const orderImportVisible = ref<boolean>(false)

const orderFilters = reactive({
  keyword: '',
  channel_code: '' as '' | InventoryChannelCode,
  sla_bucket: '' as '' | SlaBucketCode,
  urge_status: '',
  page: 1,
  page_size: 20,
})

// 催发与物流回执抽屉 (URGE_FEEDBACK, 40901)
const urgeDrawerVisible = ref<boolean>(false)
const urgeSubmitting = ref<boolean>(false)
const urgeDirty = ref<boolean>(false)
const urgeError = ref<string>('')
const urgeForm = reactive({
  order_id: 0,
  platform_order_no: '',
  channel_code: 'DOUYIN' as InventoryChannelCode,
  sla_bucket: '24H' as SlaBucketCode,
  urge_status: 'URGED_SHIPPED' as 'URGED_SHIPPED' | 'REPORTED_DELAY',
  tracking_no_feedback: '',
  version: 1,
})

const urgeUnsavedGuard = useUnsavedGuard({
  formKey: 'page011:order-urge-feedback',
  label: '待发订单催发物流回执表单',
  isDirty: () => urgeDrawerVisible.value && urgeDirty.value,
  getDraftPayload: () => ({
    order_id: urgeForm.order_id,
    urge_status: urgeForm.urge_status,
    tracking_no_feedback: urgeForm.tracking_no_feedback,
    version: urgeForm.version,
  }),
})

const orderColumns: SmartBizTableColumn[] = [
  { prop: 'platform_order_no', label: '订单号 / 渠道', width: 215, fixed: 'left', slotName: 'orderCol' },
  { prop: 'sku_code', label: 'SKU 与件数', width: 165, slotName: 'orderSkuCol' },
  { prop: 'sla_bucket', label: '承诺时效桶', width: 105, align: 'center', slotName: 'bucketCol' },
  { prop: 'promise_latest_ship_at', label: '最晚发货截止与倒计时', minWidth: 205, slotName: 'deadlineCol' },
  { prop: 'urge_status', label: '催发预警状态 (CHK-007)', width: 175, align: 'center', slotName: 'urgeStatusCol' },
  { prop: 'tracking_no_feedback', label: '催发物流 / 报备回执', minWidth: 185, slotName: 'feedbackCol' },
  { prop: 'actions', label: '操作', width: 120, fixed: 'right', slotName: 'rowActions' },
]

const orderTableRows = computed<Record<string, unknown>[]>(
  () => orderRows.value as unknown as Record<string, unknown>[],
)

function asOrderRow(row: Record<string, unknown>): PendingOrderItem {
  return row as unknown as PendingOrderItem
}

function bucketTitle(code: SlaBucketCode): string {
  const map: Record<SlaBucketCode, string> = {
    '24H': '24 小时极速发',
    '48H': '48 小时标准发',
    '3D': '3 天内发货',
    '7D': '7 天预售发货',
  }
  return map[code]
}

function urgeStatusTagType(status: string): 'danger' | 'warning' | 'success' | 'info' {
  if (status === 'OVERDUE') {
    return 'danger'
  }
  if (status === 'NEAR_OVERDUE') {
    return 'warning'
  }
  if (status === 'URGED_SHIPPED' || status === 'REPORTED_DELAY') {
    return 'success'
  }
  return 'info'
}

function urgeStatusLabel(status: string): string {
  const map: Record<string, string> = {
    NORMAL: '正常待发',
    NEAR_OVERDUE: '临期预警 (CHK-007)',
    OVERDUE: '已超时 (CHK-007)',
    URGED_SHIPPED: '已催发录单号',
    REPORTED_DELAY: '已报备延迟',
  }
  return map[status] ?? status
}

async function fetchPendingOrders(): Promise<void> {
  loadingOrders.value = true
  ordersError.value = ''
  try {
    const data = await listPendingOrders({
      keyword: orderFilters.keyword || undefined,
      channel_code: orderFilters.channel_code || undefined,
      sla_bucket: orderFilters.sla_bucket || undefined,
      urge_status: orderFilters.urge_status || undefined,
      page: orderFilters.page,
      page_size: orderFilters.page_size,
    })
    orderRows.value = data.records
    ordersTotal.value = data.total
    if (data.overdue_buckets) {
      bucketStats.value = [
        data.overdue_buckets.H24,
        data.overdue_buckets.H48,
        data.overdue_buckets.D3,
        data.overdue_buckets.D7,
      ]
    }
  } catch (err: unknown) {
    ordersError.value = err instanceof Error ? err.message : '加载四档待发订单台账失败'
  } finally {
    loadingOrders.value = false
  }
}

function selectBucketCard(code: SlaBucketCode): void {
  orderFilters.sla_bucket = orderFilters.sla_bucket === code ? '' : code
  orderFilters.page = 1
  void fetchPendingOrders()
}

function handleOrdersSearch(): void {
  orderFilters.page = 1
  void fetchPendingOrders()
}

async function handleRunOverduePatrol(): Promise<void> {
  patrollingOrders.value = true
  try {
    const res = await runOrderOverdueMonitor({
      monitor_type: 'ORDER_OVERDUE',
      channel_code: orderFilters.channel_code || null,
    })
    lastOrderPatrolResp.value = res
    if (res.alert_triggered_cnt > 0 || res.chk007_tickets.length > 0) {
      ElMessage.warning(
        `四档巡检命中 ${res.alert_triggered_cnt} 笔临期/超时单，已派发 ${res.chk007_tickets.length} 张 CHK-007 工单推运营主管+总经理`,
      )
    } else {
      ElMessage.success('四档待发订单巡检通过：暂无临期或超时单')
    }
    await fetchPendingOrders()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行待发订单超时巡检失败')
  } finally {
    patrollingOrders.value = false
  }
}

function openUrgeDrawer(row: PendingOrderItem): void {
  urgeError.value = ''
  urgeDirty.value = false
  urgeForm.order_id = row.order_id
  urgeForm.platform_order_no = row.platform_order_no
  urgeForm.channel_code = row.channel_code
  urgeForm.sla_bucket = row.sla_bucket
  urgeForm.urge_status = row.urge_status === 'REPORTED_DELAY' ? 'REPORTED_DELAY' : 'URGED_SHIPPED'
  urgeForm.tracking_no_feedback = row.tracking_no_feedback || ''
  urgeForm.version = row.version
  urgeDrawerVisible.value = true
}

async function handleSubmitUrgeFeedback(): Promise<void> {
  urgeError.value = ''
  if (urgeForm.tracking_no_feedback.trim().length < 2) {
    urgeError.value = '请填写不少于 2 字的物流单号或延迟报备说明'
    return
  }
  urgeSubmitting.value = true
  try {
    await runOrderOverdueMonitor(
      {
        monitor_type: 'URGE_FEEDBACK',
        feedback_items: [
          {
            order_id: urgeForm.order_id,
            channel_code: urgeForm.channel_code,
            platform_order_no: urgeForm.platform_order_no,
            urge_status: urgeForm.urge_status,
            tracking_no_feedback: urgeForm.tracking_no_feedback.trim(),
            version: urgeForm.version,
          },
        ],
      },
      {
        onConflictResolved: () => {
          urgeDirty.value = false
          urgeUnsavedGuard.clearSavedDraft()
          urgeDrawerVisible.value = false
          void fetchPendingOrders()
        },
        onConflictAdopted: (_snap, newVer) => {
          urgeForm.version = newVer
          urgeDirty.value = false
          urgeUnsavedGuard.clearSavedDraft()
        },
      },
    )
    urgeDirty.value = false
    urgeUnsavedGuard.clearSavedDraft()
    urgeDrawerVisible.value = false
    ElMessage.success(`订单 ${urgeForm.platform_order_no} 催发回执已更新`)
    await fetchPendingOrders()
  } catch (err: unknown) {
    urgeError.value = err instanceof Error ? err.message : '提交订单催发回执失败'
  } finally {
    urgeSubmitting.value = false
  }
}

async function uploadPendingOrdersExcel(file: File): Promise<ExcelImportOutcome> {
  const res = await importPendingOrdersExcel(file)
  if (!res.errors || res.errors.length === 0) {
    await fetchPendingOrders()
  }
  return {
    successSummary: `成功导入 ${res.imported_cnt} 条待发订单明细（命中预警 ${res.alert_triggered_cnt} 条）`,
    errors: res.errors || [],
  }
}

onMounted(() => {
  if (canReadInventory.value) {
    void fetchInventory()
  }
  if (canReadOrders.value) {
    void fetchPendingOrders()
  }
})

defineExpose({
  activeTab,
  handleRunPatrol1800,
  reportForm,
})
</script>

<template>
  <div class="inventory-orders-page" data-testid="inventory-orders-page">
    <!-- 顶部横幅 -->
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-011</span>
          <span class="rule-badge">
            运营 &amp; 采购同源可售库存 · 负库存对外强归零 · 红线 #4 严禁计入虚高拦截 PO
          </span>
        </div>
        <h2 class="page-title">四渠道可售库存计算与待发订单四档超时催发台</h2>
        <p class="page-subtitle">
          三类货态（采购在途 / 新品入库 / 老品销退）纯 Decimal 公式抽算与安全库存预警（CHK-006），联动 24H / 48H / 3 天 / 7 天四档待发订单临期催发闭环（CHK-007）。
        </p>
      </div>
    </section>

    <el-tabs v-model="activeTab" type="border-card" data-testid="page011-tabs">
      <!-- ==================== Tab 1: 同源四渠道可售库存 ==================== -->
      <el-tab-pane label="1. 同源四渠道可售库存与公式抽算 (CHK-006)" name="inventory">
        <div class="tab-content" data-testid="tab-inventory-panel">
          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="invFilters.keyword"
                placeholder="按 SPU/SKU 货号或款名检索"
                clearable
                style="width: 230px"
                @keyup.enter="handleInvSearch"
              >
                <template #prefix>
                  <el-icon><Search /></el-icon>
                </template>
              </el-input>
              <el-select
                v-model="invFilters.stock_stage_type"
                placeholder="全部货品阶段"
                clearable
                style="width: 165px"
                @change="handleInvSearch"
              >
                <el-option label="采购款/在途款" value="PURCHASE_UNARRIVED" />
                <el-option label="新品入库款" value="NEW_INBOUND" />
                <el-option label="老品销退现货" value="OLD_RETURN_STOCK" />
              </el-select>
              <el-select
                v-model="invFilters.abnormal_status"
                placeholder="全部报备状态"
                clearable
                style="width: 155px"
                @change="handleInvSearch"
              >
                <el-option label="待主动报备" value="NEED_REPORT" />
                <el-option label="已报备总经理" value="REPORTED" />
                <el-option label="逾期未报备" value="UNREPORTED_ALERT" />
              </el-select>
              <el-checkbox v-model="invFilters.low_stock_only" @change="handleInvSearch">
                仅看低库存 (CHK-006)
              </el-checkbox>
              <el-checkbox v-model="invFilters.negative_pool_only" @change="handleInvSearch">
                仅看负库存池
              </el-checkbox>
              <el-button plain :icon="Refresh" @click="handleInvReset">清空筛选</el-button>
            </div>

            <div class="action-group">
              <el-button
                v-perm="'ops:inventory:recalc'"
                type="primary"
                :icon="Refresh"
                :loading="recalculating"
                data-testid="recalc-all-btn"
                @click="handleRecalcAll"
              >
                立即重算四渠道库存
              </el-button>
              <el-button
                v-perm="['ops:inventory:recalc', 'ops:inventory:report_abnormal']"
                type="warning"
                plain
                :icon="WarningFilled"
                :loading="patrolling1800"
                data-testid="run-patrol-1800-btn"
                @click="handleRunPatrol1800"
              >
                执行 18:00 未报备巡检 (CHK-048)
              </el-button>
              <el-button
                v-perm="'ops:inventory:recalc'"
                plain
                :icon="Upload"
                data-testid="open-inv-import-btn"
                @click="invImportVisible = true"
              >
                导入库存因子快照
              </el-button>
            </div>
          </div>

          <div
            v-if="lastPatrol1800Notice"
            class="patrol-alert-banner"
            data-testid="patrol-1800-result-banner"
          >
            <strong>{{ lastPatrol1800Notice }}</strong>
            <el-tag
              v-for="tno in lastPatrol1800Tickets"
              :key="tno"
              type="warning"
              effect="dark"
              size="small"
              data-testid="chk048-ticket-badge"
            >
              CHK-048 · {{ tno }}
            </el-tag>
          </div>

          <el-alert
            v-if="invError"
            :title="invError"
            type="error"
            show-icon
            style="margin-bottom: 10px"
          />

          <SmartBizTable
            :data="invTableRows"
            :columns="invColumns"
            :loading="loadingInv"
            row-key="sku_id"
            data-testid="inventory-snapshot-table"
          >
            <template #skuCol="{ row }">
              <div class="sku-cell">
                <strong>{{ asInvRow(row).sku_code }}</strong>
                <div class="sub-line">
                  {{ asInvRow(row).spu_code }} · {{ asInvRow(row).color_name }}/{{ asInvRow(row).size_code }}
                </div>
                <el-tag size="small" effect="plain">
                  {{ stageLabel(asInvRow(row).stock_stage_type) }}
                </el-tag>
              </div>
            </template>

            <template #factorCol="{ row }">
              <span class="mono">×{{ asInvRow(row).oversell_factor_k }}</span>
            </template>

            <template #rawPoolCol="{ row }">
              <el-tag
                v-if="asInvRow(row).raw_sellable_pool_qty < 0 || asInvRow(row).is_negative_pool"
                type="danger"
                effect="dark"
                size="small"
                :data-testid="`negative-pool-badge-${asInvRow(row).sku_code}`"
              >
                亏空 {{ asInvRow(row).raw_sellable_pool_qty }}
              </el-tag>
              <strong v-else class="mono">{{ asInvRow(row).raw_sellable_pool_qty }}</strong>
            </template>

            <template #chDouyin="{ row }">
              <span class="mono" :data-testid="`ch-douyin-${asInvRow(row).sku_code}`">
                {{ clampedChannelVal(asInvRow(row), 'DOUYIN') }}
              </span>
            </template>

            <template #chTmall="{ row }">
              <span class="mono" :data-testid="`ch-tmall-${asInvRow(row).sku_code}`">
                {{ clampedChannelVal(asInvRow(row), 'TMALL') }}
              </span>
            </template>

            <template #chWechat="{ row }">
              <span class="mono" :data-testid="`ch-wechat-${asInvRow(row).sku_code}`">
                {{ clampedChannelVal(asInvRow(row), 'WECHAT_VIDEO') }}
              </span>
            </template>

            <template #chXhs="{ row }">
              <span class="mono" :data-testid="`ch-xhs-${asInvRow(row).sku_code}`">
                {{ clampedChannelVal(asInvRow(row), 'XIAOHONGSHU') }}
              </span>
            </template>

            <template #statusCol="{ row }">
              <div class="status-stack">
                <el-tag
                  v-if="asInvRow(row).is_low_stock"
                  type="warning"
                  effect="dark"
                  size="small"
                  :data-testid="`low-stock-badge-${asInvRow(row).sku_code}`"
                >
                  CHK-006 低库存 (&lt;{{ asInvRow(row).safety_stock_threshold }})
                </el-tag>
                <el-tag v-else type="success" size="small" effect="plain">
                  安全线正常 (≥{{ asInvRow(row).safety_stock_threshold }})
                </el-tag>
                <el-tag
                  v-if="asInvRow(row).abnormal_stock_report_status === 'REPORTED'"
                  type="success"
                  effect="light"
                  size="small"
                  :data-testid="`gm-reported-badge-${asInvRow(row).sku_code}`"
                >
                  已主动报备总经理
                  {{ asInvRow(row).reported_by_name ? `(${asInvRow(row).reported_by_name})` : '' }}
                </el-tag>
                <el-tag
                  v-else-if="asInvRow(row).abnormal_stock_report_status === 'UNREPORTED_ALERT'"
                  type="danger"
                  effect="dark"
                  size="small"
                  :data-testid="`chk048-unreported-badge-${asInvRow(row).sku_code}`"
                >
                  18:00 未报备预警 (CHK-048)
                  {{ asInvRow(row).chk048_ticket_no ? `· ${asInvRow(row).chk048_ticket_no}` : '' }}
                </el-tag>
                <span v-else class="sub-line">
                  报备态：{{ abnormalStatusLabel(asInvRow(row).abnormal_stock_report_status) }}
                </span>
              </div>
            </template>

            <template #rowActions="{ row }">
              <div class="row-actions">
                <el-button
                  link
                  type="primary"
                  size="small"
                  :icon="DocumentChecked"
                  :data-testid="`formula-btn-${asInvRow(row).sku_code}`"
                  @click="openFormulaDrawer(asInvRow(row).sku_code)"
                >
                  公式抽算
                </el-button>
                <el-button
                  v-perm="'ops:inventory:report_abnormal'"
                  link
                  type="danger"
                  size="small"
                  :data-testid="`abnormal-report-btn-${asInvRow(row).sku_code}`"
                  @click="openAbnormalReportDrawer(asInvRow(row))"
                >
                  异常报备
                </el-button>
              </div>
            </template>
          </SmartBizTable>

          <div v-if="invTotal > invFilters.page_size" class="pager-bar">
            <el-pagination
              v-model:current-page="invFilters.page"
              v-model:page-size="invFilters.page_size"
              :total="invTotal"
              :page-sizes="[20, 50, 100]"
              layout="total, sizes, prev, pager, next"
              @change="fetchInventory"
            />
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 2: 四档待发订单超时催发台 ==================== -->
      <el-tab-pane label="2. 待发订单四档超时催发台 (24H/48H/3天/7天 · CHK-007)" name="pendingOrders">
        <div class="tab-content" data-testid="tab-pending-orders-panel">
          <!-- 四档时效统计卡 -->
          <div class="bucket-cards-grid" data-testid="sla-bucket-cards">
            <div
              v-for="stat in bucketStats"
              :key="stat.bucket_code"
              class="bucket-card"
              :class="{
                'bucket-card--active': orderFilters.sla_bucket === stat.bucket_code,
                'bucket-card--alert': stat.overdue_cnt + stat.near_overdue_cnt > 0,
              }"
              :data-testid="`bucket-card-${stat.bucket_code}`"
              @click="selectBucketCard(stat.bucket_code)"
            >
              <div class="bucket-head">
                <strong>{{ bucketTitle(stat.bucket_code) }}</strong>
                <el-tag size="small" effect="plain">
                  {{ stat.bucket_code }} (提前{{ stat.warn_lead_hours }}h预警)
                </el-tag>
              </div>
              <div class="bucket-total">待发 {{ stat.total_cnt }} 单</div>
              <div class="bucket-badges">
                <el-tag v-if="stat.overdue_cnt > 0" type="danger" effect="dark" size="small">
                  已超时 {{ stat.overdue_cnt }}
                </el-tag>
                <el-tag v-if="stat.near_overdue_cnt > 0" type="warning" effect="dark" size="small">
                  临期 {{ stat.near_overdue_cnt }}
                </el-tag>
                <el-tag
                  v-if="stat.overdue_cnt === 0 && stat.near_overdue_cnt === 0"
                  type="success"
                  size="small"
                >
                  0 风险
                </el-tag>
              </div>
            </div>
          </div>

          <!-- 筛选与巡检操作条 -->
          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="orderFilters.keyword"
                placeholder="按平台订单号或 SKU 检索"
                clearable
                style="width: 220px"
                @keyup.enter="handleOrdersSearch"
              >
                <template #prefix>
                  <el-icon><Search /></el-icon>
                </template>
              </el-input>
              <el-select
                v-model="orderFilters.urge_status"
                placeholder="全部催发状态"
                clearable
                style="width: 165px"
                @change="handleOrdersSearch"
              >
                <el-option label="已超时 (OVERDUE)" value="OVERDUE" />
                <el-option label="临期预警 (NEAR_OVERDUE)" value="NEAR_OVERDUE" />
                <el-option label="正常待发 (NORMAL)" value="NORMAL" />
                <el-option label="已催发录单号" value="URGED_SHIPPED" />
                <el-option label="已报备延迟" value="REPORTED_DELAY" />
              </el-select>
              <el-button plain :icon="Refresh" @click="fetchPendingOrders">刷新</el-button>
            </div>

            <div class="action-group">
              <el-button
                v-perm="['ops:orders:urge', 'ops:orders:read']"
                type="danger"
                :icon="WarningFilled"
                :loading="patrollingOrders"
                data-testid="run-order-patrol-btn"
                @click="handleRunOverduePatrol"
              >
                执行四档超时催发巡检 (CHK-007)
              </el-button>
              <el-button
                v-perm="'ops:orders:urge'"
                plain
                :icon="Upload"
                data-testid="open-order-import-btn"
                @click="orderImportVisible = true"
              >
                导入待发订单明细
              </el-button>
            </div>
          </div>

          <div
            v-if="lastOrderPatrolResp && lastOrderPatrolResp.chk007_tickets.length > 0"
            class="patrol-alert-banner"
            data-testid="order-patrol-tickets-banner"
          >
            <strong>
              CHK-007 催发巡检已派发 {{ lastOrderPatrolResp.chk007_tickets.length }} 张工单（推运营主管+总经理）：
            </strong>
            <el-tag
              v-for="tno in lastOrderPatrolResp.chk007_tickets"
              :key="tno"
              type="warning"
              effect="dark"
              size="small"
            >
              {{ tno }}
            </el-tag>
          </div>

          <el-alert
            v-if="ordersError"
            :title="ordersError"
            type="error"
            show-icon
            style="margin-bottom: 10px"
          />

          <SmartBizTable
            :data="orderTableRows"
            :columns="orderColumns"
            :loading="loadingOrders"
            row-key="order_id"
            data-testid="pending-orders-table"
          >
            <template #orderCol="{ row }">
              <div class="sku-cell">
                <strong>{{ asOrderRow(row).platform_order_no }}</strong>
                <span class="sub-line">
                  {{ asOrderRow(row).channel_code }} · v{{ asOrderRow(row).version }}
                </span>
              </div>
            </template>

            <template #orderSkuCol="{ row }">
              <div class="sku-cell">
                <span>{{ asOrderRow(row).sku_code }}</span>
                <span class="sub-line">
                  {{ asOrderRow(row).spu_name }} · {{ asOrderRow(row).order_qty }} 件
                </span>
              </div>
            </template>

            <template #bucketCol="{ row }">
              <el-tag size="small" effect="plain">{{ asOrderRow(row).sla_bucket }}</el-tag>
            </template>

            <template #deadlineCol="{ row }">
              <div class="sku-cell">
                <span class="mono">{{ asOrderRow(row).promise_latest_ship_at }}</span>
                <span
                  class="sub-line"
                  :class="
                    Number(asOrderRow(row).remaining_hours) <= 0
                      ? 'text-danger'
                      : asOrderRow(row).urge_status === 'NEAR_OVERDUE'
                        ? 'text-warn'
                        : ''
                  "
                >
                  剩余：{{ asOrderRow(row).remaining_hours }} 小时
                </span>
              </div>
            </template>

            <template #urgeStatusCol="{ row }">
              <el-tag
                :type="urgeStatusTagType(asOrderRow(row).urge_status)"
                effect="dark"
                size="small"
                :data-testid="`order-status-${asOrderRow(row).platform_order_no}`"
              >
                {{ urgeStatusLabel(asOrderRow(row).urge_status) }}
              </el-tag>
            </template>

            <template #feedbackCol="{ row }">
              <span>{{ asOrderRow(row).tracking_no_feedback || '—' }}</span>
            </template>

            <template #rowActions="{ row }">
              <el-button
                v-perm="'ops:orders:urge'"
                link
                type="primary"
                size="small"
                :icon="Edit"
                :data-testid="`urge-feedback-btn-${asOrderRow(row).platform_order_no}`"
                @click="openUrgeDrawer(asOrderRow(row))"
              >
                催发回执
              </el-button>
            </template>
          </SmartBizTable>

          <div v-if="ordersTotal > orderFilters.page_size" class="pager-bar">
            <el-pagination
              v-model:current-page="orderFilters.page"
              v-model:page-size="orderFilters.page_size"
              :total="ordersTotal"
              :page-sizes="[20, 50, 100]"
              layout="total, sizes, prev, pager, next"
              @change="fetchPendingOrders"
            />
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 3: 流量转化 48h 归因与 7 日高退货批次定位 ==================== -->
      <el-tab-pane
        label="3. 流量转化 48h 归因与 7 日高退货批次定位 (CHK-009/010)"
        name="trafficReturn"
        lazy
      >
        <div class="tab-content" data-testid="tab-traffic-return-panel">
          <TrafficReturnMonitorPanel />
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 单款库存公式抽算卡抽屉 (FORMULA_INSPECT) -->
    <el-drawer
      v-model="formulaDrawerVisible"
      title="单款四渠道可售库存公式抽算卡 (API-026 FORMULA_INSPECT)"
      size="580px"
      data-testid="formula-inspect-drawer"
    >
      <el-alert v-if="formulaError" :title="formulaError" type="error" show-icon />
      <el-skeleton v-else-if="loadingFormula" :rows="5" animated />
      <div v-else-if="formulaCard" class="formula-card-body" data-testid="formula-card-content">
        <div class="formula-header-box">
          <strong>{{ formulaCard.sku_code }} · {{ formulaCard.spu_name }}</strong>
          <div class="sub-line">
            货态：{{ stageLabel(formulaCard.stock_stage_type) }} · 分配模式：{{ formulaCard.alloc_mode }}
          </div>
        </div>

        <div class="formula-equation-box" data-testid="formula-equation-text">
          {{ formulaCard.applied_formula_desc }}
        </div>

        <div class="redline-note-box">
          <strong>红线 #4 硬约束：</strong>
          <code>po_unarrived_qty</code> 仅计入已审核/已下单/部分入库在途采购单，严禁计入 <code>RISK_INTERCEPTED</code> 虚高拦截单
          <span v-if="formulaCard.excluded_intercepted_po_qty > 0">
            （已自动剔除 {{ formulaCard.excluded_intercepted_po_qty }} 件拦截单！）
          </span>
        </div>

        <div class="factor-grid">
          <div class="factor-item">
            <span class="sub-line">在途采购数 (po_unarrived_qty)</span>
            <strong class="mono">{{ formulaCard.po_unarrived_qty }}</strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">新品总入库 (new_inbound_total_qty)</span>
            <strong class="mono">{{ formulaCard.new_inbound_total_qty }}</strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">放大系数 k</span>
            <strong class="mono">×{{ formulaCard.oversell_factor_k }}</strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">已发订单 (shipped_order_qty)</span>
            <strong class="mono">{{ formulaCard.shipped_order_qty }}</strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">未发有效单 (unshipped_valid_order_qty)</span>
            <strong class="mono">{{ formulaCard.unshipped_valid_order_qty }}</strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">在途/在库销退</span>
            <strong class="mono">
              {{ formulaCard.return_in_transit_qty }} + {{ formulaCard.return_in_warehouse_qty }}
            </strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">账面净池 (内部允许负数告警)</span>
            <strong
              class="mono"
              :class="formulaCard.raw_sellable_pool_qty < 0 ? 'text-danger' : ''"
            >
              {{ formulaCard.raw_sellable_pool_qty }}
            </strong>
          </div>
          <div class="factor-item">
            <span class="sub-line">对外强归零可售总量 (≥0)</span>
            <strong class="mono">{{ formulaCard.sellable_total_qty }}</strong>
          </div>
        </div>
      </div>
    </el-drawer>

    <!-- 异常库存报备抽屉 (SUBMIT_ABNORMAL_REPORT -> 42217) -->
    <el-drawer
      v-model="reportDrawerVisible"
      title="异常库存总经理报备单 (API-026 SUBMIT_ABNORMAL_REPORT)"
      size="500px"
      data-testid="abnormal-report-drawer"
    >
      <div v-if="report42217Error" class="error-banner-red" data-testid="abnormal-42217-banner">
        <strong>42217 报备必填校验拦截：</strong>{{ report42217Error }}
      </div>
      <el-alert
        v-if="reportGeneralError"
        :title="reportGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-form label-position="top">
        <el-form-item label="报备 SKU 与当前账面净池">
          <el-input
            :model-value="`${reportForm.sku_code} (${reportForm.spu_code}) · 账面净池 ${reportForm.raw_pool}`"
            disabled
          />
        </el-form-item>
        <el-form-item label="异常库存原因说明 (盘亏 / 负库存 / 次品暴增 / 滞销积压)" required>
          <el-input
            v-model="reportForm.abnormal_reason"
            type="textarea"
            :rows="3"
            placeholder="请如实填写异常原因（留空将被 42217 拦截）"
            data-testid="abnormal-reason-input"
            @input="reportDirty = true"
          />
        </el-form-item>
        <el-form-item label="整改与止损处置方案 (disposal_plan)" required>
          <el-input
            v-model="reportForm.disposal_plan"
            type="textarea"
            :rows="3"
            placeholder="填写调拨、追单或限流处置方案及完成时限"
            data-testid="abnormal-plan-input"
            @input="reportDirty = true"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="reportDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="reportSubmitting"
            data-testid="submit-abnormal-report-btn"
            @click="handleSubmitAbnormalReport"
          >
            提交总经理报备单
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 订单催发与物流单号回执抽屉 (URGE_FEEDBACK, 40901) -->
    <el-drawer
      v-model="urgeDrawerVisible"
      title="待发订单催发回执登记 (API-027 URGE_FEEDBACK · 40901)"
      size="480px"
      data-testid="order-urge-drawer"
    >
      <el-alert
        v-if="urgeError"
        :title="urgeError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="平台订单号与版本">
          <el-input
            :model-value="`${urgeForm.platform_order_no} (${urgeForm.channel_code} · ${urgeForm.sla_bucket}) · v${urgeForm.version}`"
            disabled
          />
        </el-form-item>
        <el-form-item label="回执处置状态">
          <el-radio-group v-model="urgeForm.urge_status" @change="urgeDirty = true">
            <el-radio-button value="URGED_SHIPPED">已催发并录入物流单号</el-radio-button>
            <el-radio-button value="REPORTED_DELAY">已向客户/主管报备延迟</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="物流单号或延迟报备说明" required>
          <el-input
            v-model="urgeForm.tracking_no_feedback"
            placeholder="例如 SF14285799001（已揽收）"
            data-testid="urge-tracking-input"
            @input="urgeDirty = true"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="urgeDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="urgeSubmitting"
            data-testid="submit-urge-feedback-btn"
            @click="handleSubmitUrgeFeedback"
          >
            保存催发回执
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 复用 ExcelImportDrawer 导入库存因子快照 -->
    <ExcelImportDrawer
      v-model="invImportVisible"
      title="导入库存因子快照 (.xlsx / .csv)"
      description="支持批量导入 SKU 采购在途、新品入库、已发/未发有效单及在途/在库销退基数，导入后自动重算四渠道可售库存。"
      accept=".xlsx,.csv"
      :template-columns="[
        'sku_code',
        'po_unarrived_qty',
        'new_inbound_total_qty',
        'shipped_order_qty',
        'unshipped_valid_order_qty',
        'return_in_transit_qty',
        'return_in_warehouse_qty',
        'defect_frozen_qty',
      ]"
      :upload-handler="uploadInventoryExcel"
    />

    <!-- 复用 ExcelImportDrawer 导入待发订单明细 (40003 行级报错定位) -->
    <ExcelImportDrawer
      v-model="orderImportVisible"
      title="导入各渠道待发货订单明细 (.xlsx / .csv)"
      description="自动校验必填字段 promise_latest_ship_at（缺失定位 40003 错误行）并归入 24H/48H/3D/7D 四档时效桶。"
      accept=".xlsx,.csv"
      :template-columns="[
        'channel_code',
        'platform_order_no',
        'sku_code',
        'order_qty',
        'paid_at',
        'promise_latest_ship_at',
        'sla_bucket',
      ]"
      :upload-handler="uploadPendingOrdersExcel"
    />
  </div>
</template>

<style scoped>
.inventory-orders-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #ecfeff 100%);
  border: 1px solid #a5f3fc;
  border-radius: 12px;
}

.hero-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.page-id-badge {
  font-size: 12px;
  font-weight: 700;
  color: #0e7490;
  background: #cffafe;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  font-weight: 600;
  color: #b45309;
  background: #fef3c7;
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

.tab-content {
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
.action-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.sku-cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.sub-line {
  font-size: 12px;
  color: #64748b;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.status-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.row-actions {
  display: flex;
  gap: 6px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.bucket-cards-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.bucket-card {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  cursor: pointer;
  transition: all 0.15s ease;
}

.bucket-card--active {
  border-color: #2563eb;
  background: #eff6ff;
}

.bucket-card--alert {
  border-left: 4px solid #dc2626;
}

.bucket-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
}

.bucket-total {
  margin: 6px 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.bucket-badges {
  display: flex;
  gap: 6px;
}

.patrol-alert-banner {
  padding: 10px 14px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  border-radius: 8px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #92400e;
}

.text-danger {
  color: #dc2626;
  font-weight: 600;
}

.text-warn {
  color: #d97706;
  font-weight: 600;
}

.formula-card-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.formula-header-box {
  padding: 12px 14px;
  background: #f8fafc;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
}

.formula-equation-box {
  padding: 14px;
  background: #0f172a;
  color: #f8fafc;
  border-radius: 8px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 13px;
  line-height: 1.6;
}

.redline-note-box {
  padding: 10px 12px;
  background: #fef2f2;
  border: 1px solid #fca5a5;
  border-radius: 8px;
  color: #991b1b;
  font-size: 12px;
}

.factor-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.factor-item {
  padding: 10px 12px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.error-banner-red {
  padding: 10px 14px;
  margin-bottom: 12px;
  background: #fef2f2;
  border: 1px solid #f87171;
  border-radius: 8px;
  color: #991b1b;
  font-size: 13px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
