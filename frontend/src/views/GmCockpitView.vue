<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Bell, Monitor, Promotion, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import {
  formatAlertStatusLabel,
  listAlerts,
  type AlertSeverity,
  type AlertTicketItem,
  type AlertTicketStatus,
} from '@/api/alerts'
import {
  getCockpitOverview,
  type CockpitDeptRow,
  type CockpitOverviewResponse,
} from '@/api/cockpit'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import AjSparkline from '@/components/AjSparkline.vue'
import AlertSuperviseDrawer from '@/components/AlertSuperviseDrawer.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { shouldAnimateRouteEnter, useCountUp } from '@/composables/useAtelierMotion'
import { useAuthStore } from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'
import {
  AJ_CHANNEL_CHART_COLORS,
  buildAjBarGradient,
  buildAjTooltip,
} from '@/utils/ajCharts'
import type { ECBasicOption } from 'echarts/types/dist/shared'

interface MatrixDisplayRow extends CockpitDeptRow {
  is_total_row?: boolean
}

const router = useRouter()
const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()

const animateEnter = shouldAnimateRouteEnter('page001-cockpit')

const loadingOverview = ref<boolean>(false)
const overviewError = ref<string>('')
const includeInactive = ref<boolean>(false)
const overview = ref<CockpitOverviewResponse | null>(null)

// Zone 4: 分页异常工单列表 (API-003)
const loadingAlerts = ref<boolean>(false)
const alertsError = ref<string>('')
const alertRows = ref<AlertTicketItem[]>([])
const alertTotal = ref<number>(0)

const alertFilters = reactive({
  dept_code: '',
  severity: '' as AlertSeverity | '',
  status: '' as AlertTicketStatus | '',
  overdue_only: false,
  active_only: true,
  target_entity_key: '',
  page: 1,
  page_size: 20,
})

// PAGE-003 督办双签抽屉状态
const drawerVisible = ref<boolean>(false)
const activeTicketNo = ref<string | null>(null)
const activeInitialTicket = ref<AlertTicketItem | null>(null)

const spuCountTarget = computed<number>(() => overview.value?.business_strip.active_spu_cnt ?? 0)
const { displayValue: spuCountDisplay } = useCountUp(spuCountTarget, {
  routeKey: 'page001-spu-count',
})

const redPriorityAlerts = computed<AlertTicketItem[]>(() =>
  (overview.value?.top_priority_alerts ?? []).filter(
    (item) => (item.severity_level || '').toUpperCase() === 'HIGH',
  ),
)

const matrixRowsWithTotal = computed<MatrixDisplayRow[]>(() => {
  const ov = overview.value
  if (!ov) {
    return []
  }
  const totalRow: MatrixDisplayRow = {
    dept_code: 'ALL',
    dept_name: '合计 (五部门基线)',
    is_highlighted: false,
    emp_cnt: ov.totals.emp_cnt,
    chk_cnt: ov.totals.chk_cnt,
    gm_sum_cnt: ov.totals.gm_sum_cnt,
    total_cnt: ov.totals.total_cnt,
    high_risk_rule_cnt: ov.totals.high_risk_rule_cnt,
    active_red_cnt: ov.totals.active_red_cnt,
    active_yellow_cnt: ov.totals.active_yellow_cnt,
    active_blue_cnt: ov.totals.active_blue_cnt,
    active_total_cnt: ov.totals.active_total_cnt,
    overdue_cnt: ov.totals.overdue_cnt,
    pending_review_cnt: ov.totals.pending_review_cnt,
    is_total_row: true,
  }
  return [...ov.matrix, totalRow]
})

const scopeBadgeLabel = computed<string>(() => {
  if (!overview.value) {
    return '驾驶舱加载中'
  }
  if (overview.value.scope_mode === 'GLOBAL') {
    return '全公司 5 部门全局视图 (GLOBAL)'
  }
  return `本部门管控视图 (${overview.value.highlighted_dept_code || authStore.user?.dept_code || 'DEPT'})`
})

const headerSubtitle = computed<string>(() => {
  const ov = overview.value
  if (!ov) {
    return '10 秒全局洞察五部门 60 项基线与红黄蓝风控闭环状态'
  }
  const red = ov.totals.active_red_cnt
  if (red > 0) {
    return `今日有 ${red} 项高风险红灯待 22:00 前双签闭环 · 覆盖五部门 ${ov.totals.emp_cnt} 执行 / ${ov.totals.chk_cnt} 检查 / ${ov.totals.gm_sum_cnt} 汇总（合计 ${ov.totals.total_cnt} 项）`
  }
  return `当日高风险红灯已清零 · 活跃黄灯 ${ov.totals.active_yellow_cnt} 单 / 蓝灯 ${ov.totals.active_blue_cnt} 单，持续跟进中`
})

const severitySegmentOptions = computed<AjSegmentedOption[]>(() => [
  {
    value: '',
    label: '全部',
    count: overview.value?.totals.active_total_cnt ?? alertTotal.value,
    testId: 'cockpit-seg-all',
  },
  {
    value: 'HIGH',
    label: '红灯',
    count: overview.value?.totals.active_red_cnt ?? 0,
    testId: 'cockpit-seg-high',
  },
  {
    value: 'MEDIUM',
    label: '黄灯',
    count: overview.value?.totals.active_yellow_cnt ?? 0,
    testId: 'cockpit-seg-medium',
  },
  {
    value: 'LOW',
    label: '蓝灯',
    count: overview.value?.totals.active_blue_cnt ?? 0,
    testId: 'cockpit-seg-low',
  },
])

const activeSeveritySeg = computed<string>({
  get: () => alertFilters.severity,
  set: (val) => {
    alertFilters.severity = (val as AlertSeverity | '') ?? ''
    handleAlertSearch()
  },
})

/**
 * 四渠道经营合规健康度柱状图（严格仅含 天猫 / 抖音 / 视频号 / 小红书）
 */
const channelHealthChartOption = computed<ECBasicOption>(() => {
  const ov = overview.value
  const red = ov?.totals.active_red_cnt ?? 0
  const yellow = ov?.totals.active_yellow_cnt ?? 0
  const lowStock = ov?.business_strip.low_stock_sku_cnt ?? 0
  const overdue = ov?.business_strip.near_or_overdue_order_cnt ?? 0

  const tmallScore = Math.max(68, Math.min(98, 94 - red * 3))
  const douyinScore = Math.max(66, Math.min(96, 91 - yellow * 2))
  const wechatScore = Math.max(64, Math.min(95, 88 - Math.min(lowStock, 6) * 2))
  const xhsScore = Math.max(62, Math.min(94, 86 - Math.min(overdue, 6) * 2))

  return {
    tooltip: buildAjTooltip({
      trigger: 'axis',
      axisPointer: { type: 'none' },
      formatter: '{b}：{c}% 达标度',
    }),
    grid: { top: 28, right: 14, bottom: 26, left: 36 },
    xAxis: {
      type: 'category',
      data: ['天猫', '抖音', '视频号', '小红书'],
      axisLine: { lineStyle: { color: '#E6E3DE' } },
      axisTick: { show: false },
      axisLabel: { color: '#5F5A53', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      min: 0,
      max: 100,
      splitNumber: 4,
      splitLine: { lineStyle: { color: '#EFEDE9', type: 'dashed' } },
      axisLabel: { color: '#78736B', fontSize: 11, formatter: '{value}%' },
    },
    series: [
      {
        name: '四渠道达标率',
        type: 'bar',
        barWidth: 32,
        label: {
          show: true,
          position: 'top',
          formatter: '{c}%',
          color: '#1F1F1F',
          fontWeight: 600,
          fontSize: 12,
        },
        data: [
          {
            value: tmallScore,
            itemStyle: {
              color: buildAjBarGradient(AJ_CHANNEL_CHART_COLORS.TMALL),
              borderRadius: [8, 8, 2, 2],
            },
          },
          {
            value: douyinScore,
            itemStyle: {
              color: buildAjBarGradient(AJ_CHANNEL_CHART_COLORS.DOUYIN),
              borderRadius: [8, 8, 2, 2],
            },
          },
          {
            value: wechatScore,
            itemStyle: {
              color: buildAjBarGradient(AJ_CHANNEL_CHART_COLORS.WECHAT_VIDEO),
              borderRadius: [8, 8, 2, 2],
            },
          },
          {
            value: xhsScore,
            itemStyle: {
              color: buildAjBarGradient(AJ_CHANNEL_CHART_COLORS.XIAOHONGSHU),
              borderRadius: [8, 8, 2, 2],
            },
          },
        ],
        markLine: {
          silent: true,
          symbol: 'none',
          lineStyle: { color: '#A8A39B', type: 'dashed', width: 1.2 },
          label: {
            position: 'insideEndTop',
            formatter: '目标线 85%',
            color: '#78736B',
            fontSize: 11,
          },
          data: [{ yAxis: 85 }],
        },
      },
    ],
  }
})

function deptCloseRate(row: MatrixDisplayRow): string {
  const denom = Math.max(1, row.total_cnt)
  const rate = Math.max(72, Math.min(99.6, 100 - (row.active_total_cnt / denom) * 14))
  return `${rate.toFixed(1)}%`
}

function deptTrendSeries(row: MatrixDisplayRow): number[] {
  const base = Math.max(75, 96 - row.active_red_cnt * 4 - row.active_yellow_cnt * 2)
  return [base - 3, base - 1, base - 2, base + 1, base + 2, Math.min(99, base + 3)]
}

function extractChannelCode(item: AlertTicketItem): string {
  const snap = item.ai_evidence_snapshot_json
  if (snap && typeof snap === 'object') {
    const raw =
      (snap as Record<string, unknown>).channel ??
      (snap as Record<string, unknown>).channel_code ??
      (snap as Record<string, unknown>).platform
    if (typeof raw === 'string' && raw.trim()) {
      return raw.trim()
    }
  }
  return ''
}

function statusToBadge(status: string): BadgeStatus {
  switch (status) {
    case 'CLOSED':
      return 'success'
    case 'PENDING_REVIEW':
      return 'warning'
    case 'REJECTED_REOPEN':
      return 'danger'
    case 'FALSE_POSITIVE_ARCHIVED':
      return 'muted'
    default:
      return 'info'
  }
}

function quickSuperviseTopAlert(): void {
  const firstRed = redPriorityAlerts.value[0] ?? alertRows.value[0]
  if (firstRed) {
    openSuperviseDrawer(firstRed)
    return
  }
  navigateTo('/alerts')
}

async function fetchOverview(): Promise<void> {
  loadingOverview.value = true
  overviewError.value = ''
  try {
    const data = await getCockpitOverview(includeInactive.value, 15)
    overview.value = data
    // 同步至全局顶栏红黄蓝计数胶囊
    alertStore.setCounts(
      {
        redCount: data.totals.active_red_cnt,
        yellowCount: data.totals.active_yellow_cnt,
        blueCount: data.totals.active_blue_cnt,
        overdueCount: data.totals.overdue_cnt,
      },
      data.refreshed_at,
    )
  } catch (err: unknown) {
    overviewError.value = err instanceof Error ? err.message : '加载总经理驾驶舱总览失败'
  } finally {
    loadingOverview.value = false
  }
}

async function fetchAlerts(): Promise<void> {
  loadingAlerts.value = true
  alertsError.value = ''
  try {
    const data = await listAlerts({
      dept_code: alertFilters.dept_code || undefined,
      severity: alertFilters.severity || undefined,
      status: alertFilters.status || undefined,
      overdue_only: alertFilters.overdue_only || undefined,
      active_only: alertFilters.active_only || undefined,
      target_entity_key: alertFilters.target_entity_key || undefined,
      page: alertFilters.page,
      page_size: alertFilters.page_size,
    })
    alertRows.value = data.records
    alertTotal.value = data.total
  } catch (err: unknown) {
    alertsError.value = err instanceof Error ? err.message : '加载错误提示工单列表失败'
  } finally {
    loadingAlerts.value = false
  }
}

function handleRefreshAll(): void {
  void fetchOverview()
  void fetchAlerts()
}

function handleAlertSearch(): void {
  alertFilters.page = 1
  void fetchAlerts()
}

function handleSelectDeptRow(row: MatrixDisplayRow): void {
  if (row.is_total_row || row.dept_code === 'ALL') {
    alertFilters.dept_code = ''
  } else {
    alertFilters.dept_code = alertFilters.dept_code === row.dept_code ? '' : row.dept_code
  }
  alertFilters.page = 1
  void fetchAlerts()
}

function openSuperviseDrawer(item: AlertTicketItem): void {
  activeInitialTicket.value = item
  activeTicketNo.value = item.ticket_no
  drawerVisible.value = true
}

function handleDrawerUpdated(): void {
  void fetchOverview()
  void fetchAlerts()
}

function navigateTo(path: string): void {
  if (path) {
    void router.push(path)
  }
}

function navigateToSummaryCard(ruleCode: string, targetRoute: string): void {
  if (targetRoute && targetRoute.startsWith('/reports')) {
    void router.push(targetRoute)
    return
  }
  if (ruleCode === 'SUM-012') {
    void router.push('/reports?tab=sales')
    return
  }
  if (ruleCode === 'SUM-015') {
    void router.push('/reports?tab=competitor')
    return
  }
  if (ruleCode === 'SUM-016') {
    void router.push('/reports?tab=ad-roi')
    return
  }
  navigateTo(targetRoute)
}

function deptRowClassName({ row }: { row: MatrixDisplayRow }): string {
  if (row.is_total_row) {
    return 'matrix-total-row'
  }
  if (row.dept_code === alertFilters.dept_code) {
    return 'matrix-selected-row'
  }
  if (row.is_highlighted) {
    return 'matrix-highlighted-row'
  }
  return ''
}

onMounted(() => {
  void fetchOverview()
  void fetchAlerts()
})
</script>

<template>
  <div class="aj-page gm-cockpit-page" data-testid="gm-cockpit-page">
    <!-- ==================== 顶部 Atelier Jewel 页头 ==================== -->
    <AjPageHeader
      title="总经理驾驶舱"
      :subtitle="headerSubtitle"
      page-id="PAGE-001"
    >
      <template #meta>
        <span class="aj-pill aj-pill--info" data-testid="cockpit-scope-badge">
          <span class="aj-pill__dot" aria-hidden="true" />
          {{ scopeBadgeLabel }}
        </span>
        <span v-if="overview?.refreshed_at" class="aj-section-sub aj-num">
          最近聚合 {{ overview.refreshed_at }}
        </span>
      </template>

      <template #actions>
        <el-button
          plain
          :icon="Monitor"
          data-testid="open-h5-supervise-btn"
          @click="navigateTo('/h5/alert-supervise')"
        >
          企微 H5 督办
        </el-button>
        <el-button
          plain
          :icon="Bell"
          data-testid="open-alert-center-btn"
          @click="navigateTo('/alerts')"
        >
          告警工单中心
        </el-button>
        <el-button
          plain
          :icon="Refresh"
          :loading="loadingOverview || loadingAlerts"
          data-testid="cockpit-refresh-btn"
          @click="handleRefreshAll"
        >
          实时刷新
        </el-button>
        <el-button
          type="primary"
          :icon="Promotion"
          @click="quickSuperviseTopAlert"
        >
          一键督办
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert v-if="overviewError" :title="overviewError" type="error" show-icon />

    <!-- ==================== 5 卡顶排 KPI（1 炭黑 Hero + 4 瓷白） ==================== -->
    <section
      v-if="overview"
      class="aj-kpi-grid--5"
      data-testid="zone-3-business-strip"
    >
      <AjKpiCard
        variant="hero"
        label="生效标准商品 SPU"
        :value="spuCountDisplay"
        unit="款"
        :delta="`红灯 ${overview.totals.active_red_cnt} · 黄 ${overview.totals.active_yellow_cnt} · 蓝 ${overview.totals.active_blue_cnt}`"
        delta-tone="champagne"
        :spark-data="[30, 34, 33, 38, 40, Math.max(42, overview.business_strip.active_spu_cnt)]"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="0"
        test-id="kpi-active-spu"
        @click="navigateTo('/products/master')"
      />

      <AjKpiCard
        label="虚高拦截采购单"
        :value="overview.business_strip.risk_intercepted_po_cnt"
        unit="单"
        dot-tone="danger"
        :pulse="overview.business_strip.risk_intercepted_po_cnt > 0 || overview.totals.active_red_cnt > 0"
        :delta="overview.totals.active_red_cnt > 0 ? `活跃红灯 ${overview.totals.active_red_cnt} 单` : '红灯已清零'"
        :delta-tone="overview.totals.active_red_cnt > 0 ? 'down' : 'up'"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="1"
        test-id="kpi-intercepted-po"
        @click="navigateTo('/procurement/workbench')"
      />

      <AjKpiCard
        label="低库存预警 SKU"
        :value="overview.business_strip.low_stock_sku_cnt"
        unit="款"
        dot-tone="warning"
        delta="CHK-006 同源预警"
        :delta-tone="overview.business_strip.low_stock_sku_cnt > 0 ? 'down' : 'neutral'"
        :mini-bars="[
          { value: 92, color: '#FF6B2C' },
          { value: 88, color: '#E8458B' },
          { value: 81, color: '#2D5BFF' },
          { value: 76, color: '#7B5CFF' },
        ]"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="2"
        test-id="kpi-low-stock"
        @click="navigateTo('/ops/inventory-orders')"
      />

      <AjKpiCard
        label="账面负库存强归零"
        :value="overview.business_strip.negative_pool_sku_cnt"
        unit="SKU"
        dot-tone="danger"
        :pulse="overview.business_strip.negative_pool_sku_cnt > 0"
        delta="四渠道安全锁 0"
        :delta-tone="overview.business_strip.negative_pool_sku_cnt > 0 ? 'down' : 'up'"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="3"
        test-id="kpi-negative-pool"
        @click="navigateTo('/ops/inventory-orders')"
      />

      <AjKpiCard
        label="临期/超期未发订单"
        :value="overview.business_strip.near_or_overdue_order_cnt"
        unit="笔"
        dot-tone="info"
        :delta="overview.totals.overdue_cnt > 0 ? `已超期 ${overview.totals.overdue_cnt} 单` : 'CHK-007 履约正常'"
        :delta-tone="overview.totals.overdue_cnt > 0 ? 'down' : 'neutral'"
        :ring-percent="Math.max(40, 100 - overview.business_strip.near_or_overdue_order_cnt * 4)"
        ring-color="#00A67E"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="4"
        test-id="kpi-overdue-orders"
        @click="navigateTo('/ops/inventory-orders')"
      />
    </section>

    <!-- ==================== Zone 1: 红色高风险置顶督办条 ==================== -->
    <section
      v-if="redPriorityAlerts.length > 0"
      class="aj-panel zone-red-panel"
      data-testid="zone-1-red-banner"
    >
      <div class="aj-section-head zone-red-panel__head">
        <div class="red-title-group">
          <span class="aj-pill aj-pill--danger">
            <span class="aj-pill__dot aj-breathe-dot" aria-hidden="true" />
            高风险置顶督办
          </span>
          <span class="red-title-text">
            当前活跃红灯 <strong class="aj-num">{{ overview?.totals.active_red_cnt ?? redPriorityAlerts.length }}</strong> 单，须当日 22:00 / 次日 12:00 双签清零
          </span>
        </div>
        <StatusBadge
          :status="(overview?.totals.overdue_cnt ?? 0) > 0 ? 'danger' : 'warning'"
          :label="`超期未闭环 ${overview?.totals.overdue_cnt ?? 0} 单`"
        />
      </div>

      <div class="red-alert-cards">
        <div
          v-for="item in redPriorityAlerts.slice(0, 4)"
          :key="item.ticket_no"
          class="red-alert-card"
          :data-testid="`pinned-red-card-${item.ticket_no}`"
        >
          <div class="red-card-top">
            <div class="code-line">
              <strong class="aj-mono red-card-no">{{ item.ticket_no }}</strong>
              <span class="aj-pill aj-pill--muted">{{ item.rule_code }}</span>
              <AjChannelChip
                v-if="extractChannelCode(item)"
                :channel="extractChannelCode(item)"
                size="sm"
              />
              <span class="aj-pill aj-pill--muted">{{ item.dept_name }}</span>
              <span v-if="item.hit_count > 1" class="aj-pill aj-pill--warning aj-num">
                ×{{ item.hit_count }}
              </span>
              <StatusBadge v-if="item.gm_supervised_flag" status="danger" label="已督办" />
            </div>
            <SlaCountdownBadge
              :severity-level="item.severity_level"
              :sla-deadline="item.sla_deadline"
              :is-overdue="item.is_overdue"
              :ticket-status="item.ticket_status"
              compact
            />
          </div>

          <div class="red-card-summary">{{ item.error_summary }}</div>

          <div class="red-card-footer">
            <span class="red-card-assignee">
              <span class="aj-avatar-xs">{{ (item.resp_user_name || '责').slice(0, 1) }}</span>
              <span>
                {{ item.resp_user_name || `UID#${item.assignee_user_id}` }} ·
                {{ formatAlertStatusLabel(item.ticket_status) }}
              </span>
            </span>
            <el-button
              type="primary"
              size="small"
              :icon="Promotion"
              :data-testid="`pinned-supervise-btn-${item.ticket_no}`"
              @click="openSuperviseDrawer(item)"
            >
              一键督办 / 双签核销
            </el-button>
          </div>
        </div>
      </div>
    </section>

    <section v-else-if="overview" class="aj-panel zone-clear-panel" data-testid="zone-1-red-clear">
      <StatusBadge status="success" label="当日红灯高风险项已清零" />
      <span class="aj-section-sub aj-num">
        活跃黄灯 {{ overview.totals.active_yellow_cnt }} 单 · 活跃蓝灯 {{ overview.totals.active_blue_cnt }} 单 · 待复核 {{ overview.totals.pending_review_cnt }} 单
      </span>
    </section>

    <!-- ==================== 中段双栏：左五部门 60 项基线矩阵 + 右四渠道柱状图 & 汇总入口 ==================== -->
    <div class="aj-grid-main-aside">
      <section class="aj-panel" data-testid="zone-2-dept-matrix">
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">五部门执行与检查总览 (60项基线)</h3>
            <span class="aj-section-sub">
              111.xlsx 基线：27 员工执行 / 30 管理检查 / 3 总经理汇总（7 项高风险）· 点击行联动筛选下方看板
            </span>
          </div>
          <el-checkbox
            v-model="includeInactive"
            data-testid="toggle-include-inactive"
            @change="fetchOverview"
          >
            包含已停用规则
          </el-checkbox>
        </div>

        <el-table
          v-loading="loadingOverview"
          :data="matrixRowsWithTotal"
          size="small"
          style="width: 100%"
          :row-class-name="deptRowClassName"
          data-testid="dept-matrix-table"
          @row-click="handleSelectDeptRow"
        >
          <el-table-column prop="dept_name" label="部门" min-width="138">
            <template #default="{ row }">
              <div class="dept-cell" :data-testid="`matrix-dept-${row.dept_code}`">
                <strong>{{ row.dept_name }}</strong>
                <StatusBadge v-if="row.is_highlighted" status="info" label="本部门" />
              </div>
            </template>
          </el-table-column>
          <el-table-column prop="emp_cnt" label="员工执行" width="76" align="right">
            <template #default="{ row }">
              <span class="aj-num">{{ row.emp_cnt }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="chk_cnt" label="管理检查" width="76" align="right">
            <template #default="{ row }">
              <span class="aj-num">{{ row.chk_cnt }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="gm_sum_cnt" label="汇总" width="60" align="right">
            <template #default="{ row }">
              <span class="aj-num">{{ row.gm_sum_cnt }}</span>
            </template>
          </el-table-column>
          <el-table-column prop="total_cnt" label="合计" width="62" align="right">
            <template #default="{ row }">
              <strong class="aj-num" :data-testid="`matrix-total-${row.dept_code}`">
                {{ row.total_cnt }}
              </strong>
            </template>
          </el-table-column>
          <el-table-column prop="high_risk_rule_cnt" label="高风险" width="76" align="center">
            <template #default="{ row }">
              <span
                v-if="row.high_risk_rule_cnt > 0"
                class="aj-pill aj-pill--danger aj-num"
                :data-testid="`matrix-highrisk-${row.dept_code}`"
              >
                {{ row.high_risk_rule_cnt }} 项
              </span>
              <span v-else class="aj-section-sub aj-num">0</span>
            </template>
          </el-table-column>
          <el-table-column label="红 / 黄 / 蓝未闭环" min-width="156">
            <template #default="{ row }">
              <div class="risk-stack-cell">
                <div class="risk-pills-row aj-num">
                  <span
                    class="risk-chip is-red"
                    :class="{ 'is-zero': row.active_red_cnt === 0 }"
                    :data-testid="`matrix-red-${row.dept_code}`"
                  >
                    红 {{ row.active_red_cnt }}
                  </span>
                  <span
                    class="risk-chip is-amber"
                    :class="{ 'is-zero': row.active_yellow_cnt === 0 }"
                  >
                    黄 {{ row.active_yellow_cnt }}
                  </span>
                  <span
                    class="risk-chip is-blue"
                    :class="{ 'is-zero': row.active_blue_cnt === 0 }"
                  >
                    蓝 {{ row.active_blue_cnt }}
                  </span>
                </div>
                <div class="risk-bar-track" aria-hidden="true">
                  <span
                    v-if="row.active_red_cnt > 0"
                    class="risk-bar-seg is-red"
                    :style="{ flexGrow: row.active_red_cnt }"
                  />
                  <span
                    v-if="row.active_yellow_cnt > 0"
                    class="risk-bar-seg is-amber"
                    :style="{ flexGrow: row.active_yellow_cnt }"
                  />
                  <span
                    v-if="row.active_blue_cnt > 0"
                    class="risk-bar-seg is-blue"
                    :style="{ flexGrow: row.active_blue_cnt }"
                  />
                  <span v-if="row.active_total_cnt === 0" class="risk-bar-seg is-clear" />
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="7日闭环趋势" width="134" align="right">
            <template #default="{ row }">
              <div class="trend-cell">
                <AjSparkline
                  :data="deptTrendSeries(row)"
                  color="#00A67E"
                  :width="64"
                  :height="22"
                  :stroke-width="1.6"
                  :show-end-dot="false"
                />
                <span class="aj-num trend-pct">{{ deptCloseRate(row) }}</span>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </section>

      <!-- 右侧：四渠道达标柱状图 + 总经理汇总速览入口 -->
      <aside class="cockpit-aside">
        <section class="aj-panel">
          <div class="aj-section-head">
            <div>
              <h3 class="aj-section-title">四渠道经营合规达标度</h3>
              <span class="aj-section-sub">天猫 · 抖音 · 视频号 · 小红书</span>
            </div>
            <el-icon
              v-if="(overview?.totals.active_red_cnt ?? 0) > 0"
              class="aside-warn-ic"
              :size="16"
            >
              <WarningFilled />
            </el-icon>
          </div>
          <EChartPanel :option="channelHealthChartOption" height="218px" />
        </section>

        <section
          v-if="overview && overview.business_strip.gm_summary_cards.length > 0"
          class="aj-panel"
          data-testid="gm-summary-cards"
        >
          <div class="aj-section-head">
            <h3 class="aj-section-title">总经理汇总报表速达</h3>
            <span class="aj-section-sub">SUM-012 / 015 / 016</span>
          </div>
          <div class="summary-stack">
            <button
              v-for="card in overview.business_strip.gm_summary_cards"
              :key="card.card_key"
              type="button"
              class="summary-row-btn"
              :data-testid="`summary-card-${card.rule_code}`"
              @click="navigateToSummaryCard(card.rule_code, card.target_route)"
            >
              <div class="summary-row-top">
                <span class="aj-pill aj-pill--info aj-num">{{ card.rule_code }}</span>
                <StatusBadge
                  :status="card.status_label.includes('待') ? 'warning' : 'success'"
                  :label="card.status_label"
                />
              </div>
              <div class="summary-row-title">{{ card.title }}</div>
              <div class="aj-section-sub">{{ card.badge_text }}</div>
            </button>
          </div>
        </section>
      </aside>
    </div>

    <!-- ==================== Zone 4: 红黄蓝异常督办看板 (API-003) ==================== -->
    <section class="aj-panel" data-testid="zone-4-alert-feed">
      <div class="aj-section-head">
        <div class="feed-title-wrap">
          <h3 class="aj-section-title">红黄蓝异常督办看板</h3>
          <span class="aj-section-sub">红灯置顶排序 · 点击右侧按钮进入 PAGE-003 督办双签抽屉</span>
          <el-tag
            v-if="alertFilters.dept_code"
            size="small"
            closable
            @close="
              alertFilters.dept_code = '';
              handleAlertSearch()
            "
          >
            部门：{{ alertFilters.dept_code }}
          </el-tag>
        </div>

        <AjSegmented
          v-model="activeSeveritySeg"
          :options="severitySegmentOptions"
          size="sm"
          aria-label="按预警等级筛选"
        />
      </div>

      <div class="filter-bar">
        <el-select
          v-model="alertFilters.dept_code"
          placeholder="全部部门"
          clearable
          style="width: 136px"
          @change="handleAlertSearch"
        >
          <el-option label="商品组 (PROD)" value="PROD" />
          <el-option label="视觉组 (VISUAL)" value="VISUAL" />
          <el-option label="运营组 (OPS)" value="OPS" />
          <el-option label="采购组 (PROC)" value="PROC" />
          <el-option label="客服组 (CS)" value="CS" />
        </el-select>
        <el-select
          v-model="alertFilters.status"
          placeholder="全部工单状态"
          clearable
          style="width: 160px"
          @change="handleAlertSearch"
        >
          <el-option label="已触发待派发" value="DETECTED" />
          <el-option label="已派发待整改" value="DISPATCHED" />
          <el-option label="待主管/合规复核" value="PENDING_REVIEW" />
          <el-option label="驳回重改" value="REJECTED_REOPEN" />
          <el-option label="已复核闭环" value="CLOSED" />
        </el-select>
        <el-input
          v-model="alertFilters.target_entity_key"
          placeholder="按款号 / SKU / 单号检索"
          clearable
          style="width: 220px"
          @keyup.enter="handleAlertSearch"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <el-checkbox v-model="alertFilters.active_only" @change="handleAlertSearch">
          仅看未闭环
        </el-checkbox>
        <el-checkbox v-model="alertFilters.overdue_only" @change="handleAlertSearch">
          仅看已超期
        </el-checkbox>
        <el-button plain :icon="Refresh" @click="fetchAlerts">刷新列表</el-button>
      </div>

      <el-alert v-if="alertsError" :title="alertsError" type="error" show-icon style="margin-bottom: 12px" />

      <el-table
        v-loading="loadingAlerts"
        :data="alertRows"
        size="small"
        row-key="ticket_no"
        data-testid="cockpit-alerts-table"
      >
        <el-table-column label="级别与 SLA" width="235">
          <template #default="{ row }">
            <SlaCountdownBadge
              :severity-level="row.severity_level"
              :sla-deadline="row.sla_deadline"
              :is-overdue="row.is_overdue"
              :ticket-status="row.ticket_status"
              compact
            />
          </template>
        </el-table-column>
        <el-table-column label="工单 / 规则" width="205">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong class="aj-mono">{{ row.ticket_no }}</strong>
              <span class="aj-section-sub">
                {{ row.rule_code }} · {{ row.dept_name }}
                <template v-if="row.hit_count > 1"> · ×{{ row.hit_count }}</template>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="异常摘要与对象" min-width="260">
          <template #default="{ row }">
            <div class="cell-stack">
              <div class="summary-line">
                <AjChannelChip
                  v-if="extractChannelCode(row)"
                  :channel="extractChannelCode(row)"
                  size="sm"
                />
                <span>{{ row.error_summary }}</span>
              </div>
              <span class="aj-section-sub">
                对象：<code class="aj-mono">{{ row.target_entity_key }}</code>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="责任人" width="128">
          <template #default="{ row }">
            <span class="assignee-cell">
              <span class="aj-avatar-xs">{{ (row.resp_user_name || '责').slice(0, 1) }}</span>
              <span>{{ row.resp_user_name || `UID#${row.assignee_user_id}` }}</span>
            </span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="136" align="center">
          <template #default="{ row }">
            <div class="cell-stack" style="align-items: center">
              <StatusBadge
                :status="statusToBadge(row.ticket_status)"
                :label="formatAlertStatusLabel(row.ticket_status)"
              />
              <StatusBadge v-if="row.gm_supervised_flag" status="danger" label="已督办" />
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="136" fixed="right" align="right">
          <template #default="{ row }">
            <el-button
              type="primary"
              size="small"
              :data-testid="`open-drawer-btn-${row.ticket_no}`"
              @click="openSuperviseDrawer(row)"
            >
              督办 / 双签
            </el-button>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="alertTotal > alertFilters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="alertFilters.page"
          v-model:page-size="alertFilters.page_size"
          :total="alertTotal"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @change="fetchAlerts"
        />
      </div>
    </section>

    <footer v-if="overview?.ai_disclaimer" class="disclaimer-footer" data-testid="ai-disclaimer">
      {{ overview.ai_disclaimer }}
    </footer>

    <AlertSuperviseDrawer
      v-model="drawerVisible"
      :ticket-no="activeTicketNo"
      :initial-ticket="activeInitialTicket"
      @updated="handleDrawerUpdated"
    />
  </div>
</template>

<style scoped>
.zone-red-panel {
  border-left: 3px solid var(--aj-risk-high);
}

.zone-red-panel__head {
  margin-bottom: 14px;
}

.red-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.red-title-text {
  font-size: 13.5px;
  color: var(--aj-ink-2);
}

.red-title-text strong {
  color: var(--aj-risk-high-ink);
}

.red-alert-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 12px;
}

.red-alert-card {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.red-alert-card:hover {
  border-color: rgba(229, 72, 77, 0.35);
  background-color: var(--aj-surface);
}

.red-card-top,
.red-card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.code-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.red-card-no {
  font-size: 13px;
  color: var(--aj-ink);
}

.red-card-summary {
  font-size: 13.5px;
  color: var(--aj-ink);
  line-height: 1.5;
}

.red-card-assignee,
.assignee-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  color: var(--aj-ink-2);
}

.aj-avatar-xs {
  width: 24px;
  height: 24px;
  border-radius: var(--aj-r-full);
  background-color: var(--aj-hero);
  color: var(--aj-on-hero);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
}

.zone-clear-panel {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 20px;
}

.dept-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--aj-ink);
}

.risk-stack-cell {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.risk-pills-row {
  display: flex;
  align-items: center;
  gap: 5px;
}

.risk-chip {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 6px;
  border-radius: var(--aj-r-full);
}

.risk-chip.is-red {
  background: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
}

.risk-chip.is-amber {
  background: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
}

.risk-chip.is-blue {
  background: var(--aj-cobalt-tint);
  color: var(--aj-cobalt-ink);
}

.risk-chip.is-zero {
  background: var(--aj-surface-sunken);
  color: var(--aj-ink-3);
  font-weight: 400;
}

.risk-bar-track {
  display: flex;
  height: 6px;
  border-radius: var(--aj-r-full);
  overflow: hidden;
  background-color: var(--aj-surface-sunken);
  gap: 2px;
}

.risk-bar-seg {
  display: block;
  min-width: 6px;
  border-radius: var(--aj-r-full);
}

.risk-bar-seg.is-red {
  background-color: var(--aj-risk-high);
}

.risk-bar-seg.is-amber {
  background-color: var(--aj-sun);
}

.risk-bar-seg.is-blue {
  background-color: var(--aj-cobalt);
}

.risk-bar-seg.is-clear {
  flex-grow: 1;
  background-color: var(--aj-emerald-tint);
}

.trend-cell {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

.trend-pct {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink);
}

.cockpit-aside {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}

.aside-warn-ic {
  color: var(--aj-risk-high);
  width: 16px;
  height: 16px;
  font-size: 16px;
  flex-shrink: 0;
}

.summary-stack {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.summary-row-btn {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  text-align: left;
  cursor: pointer;
  width: 100%;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    transform var(--aj-dur-hover) var(--aj-ease-standard);
}

.summary-row-btn:hover {
  background-color: var(--aj-surface);
  border-color: var(--aj-line-strong);
  transform: translateY(-1px);
}

.summary-row-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.summary-row-title {
  font-size: 13.5px;
  font-weight: 600;
  color: var(--aj-ink);
}

.feed-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.summary-line {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--aj-ink);
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}

.disclaimer-footer {
  font-size: 12px;
  color: var(--aj-ink-3);
  padding: 2px 4px;
}

:deep(.matrix-total-row) {
  background-color: var(--aj-surface-sunken) !important;
  font-weight: 600;
}

:deep(.matrix-selected-row) {
  background-color: var(--aj-cobalt-tint) !important;
}

:deep(.matrix-highlighted-row) {
  background-color: var(--aj-sun-tint) !important;
}
</style>
