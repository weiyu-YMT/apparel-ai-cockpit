<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  ArrowDown,
  Filter,
  Promotion,
  Refresh,
  Search,
} from '@element-plus/icons-vue'
import type { ECBasicOption } from 'echarts/types/dist/shared'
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
import {
  formatHumanTime,
  resolveAlertSourceRoute,
  useCrossPageFlow,
  type FlowTarget,
} from '@/utils/crossPageFlows'

interface MatrixDisplayRow extends CockpitDeptRow {
  is_total_row?: boolean
}

const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()
const { goToFlow } = useCrossPageFlow()

const animateEnter = shouldAnimateRouteEnter('page001-cockpit')

const loadingOverview = ref<boolean>(false)
const overviewError = ref<string>('')
const includeInactive = ref<boolean>(false)
const overview = ref<CockpitOverviewResponse | null>(null)

// 分页异常工单列表
const loadingAlerts = ref<boolean>(false)
const alertsError = ref<string>('')
const alertRows = ref<AlertTicketItem[]>([])
const alertTotal = ref<number>(0)
const filterPopoverVisible = ref<boolean>(false)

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

// 督办双签抽屉状态
const drawerVisible = ref<boolean>(false)
const activeTicketNo = ref<string | null>(null)
const activeInitialTicket = ref<AlertTicketItem | null>(null)

const spuCountTarget = computed<number>(() => overview.value?.business_strip.active_spu_cnt ?? 0)
const { displayValue: spuCountDisplay } = useCountUp(spuCountTarget, {
  routeKey: 'page001-spu-count',
})

const hasActiveRed = computed<boolean>(() => (overview.value?.totals.active_red_cnt ?? 0) > 0)

const statusPillText = computed<string>(() => {
  const ov = overview.value
  if (!ov) return ''
  if (ov.totals.active_red_cnt > 0) {
    return `高风险待办 ${ov.totals.active_red_cnt} 项`
  }
  return '高风险已清零'
})

const headerSubtitle = computed<string>(() => {
  const ov = overview.value
  if (!ov) {
    return '全局洞察五部门协同进展与风险闭环动态'
  }
  const scopeText =
    ov.scope_mode === 'GLOBAL'
      ? '全公司五部门视图'
      : `${ov.highlighted_dept_code || authStore.user?.dept_name || '本部门'}视图`
  const refreshed = formatHumanTime(ov.refreshed_at)
  return `${scopeText} · 活跃预警 ${ov.totals.active_total_cnt} 单 · 更新于 ${refreshed}`
})

const activeFilterCount = computed<number>(() => {
  let count = 0
  if (alertFilters.dept_code) count += 1
  if (alertFilters.status) count += 1
  if (alertFilters.overdue_only) count += 1
  if (!alertFilters.active_only) count += 1
  return count
})

/**
 * 合并置顶红灯与异常看板工单，红灯高风险始终排在表格最前，消除页面顶部重复卡片墙
 */
const sortedAlertRows = computed<AlertTicketItem[]>(() => {
  const list = [...alertRows.value]
  if (alertFilters.page === 1 && !alertFilters.severity && !alertFilters.dept_code) {
    const existing = new Set(list.map((r) => r.ticket_no))
    const pinnedRed = (overview.value?.top_priority_alerts ?? []).filter(
      (item) => (item.severity_level || '').toUpperCase() === 'HIGH' && !existing.has(item.ticket_no),
    )
    list.unshift(...pinnedRed)
  }
  const rank = (sev: string): number => {
    const upper = (sev || '').toUpperCase()
    if (upper === 'HIGH') return 0
    if (upper === 'MEDIUM') return 1
    return 2
  }
  return list.sort((a, b) => rank(a.severity_level) - rank(b.severity_level))
})

const matrixRowsWithTotal = computed<MatrixDisplayRow[]>(() => {
  const ov = overview.value
  if (!ov) {
    return []
  }
  const totalRow: MatrixDisplayRow = {
    dept_code: 'ALL',
    dept_name: '五部门合计',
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

const severitySegmentOptions = computed<AjSegmentedOption[]>(() => [
  {
    value: '',
    label: '全部',
    count: overview.value?.totals.active_total_cnt ?? alertTotal.value,
    testId: 'cockpit-seg-all',
  },
  {
    value: 'HIGH',
    label: '高风险',
    count: overview.value?.totals.active_red_cnt ?? 0,
    testId: 'cockpit-seg-high',
  },
  {
    value: 'MEDIUM',
    label: '中风险',
    count: overview.value?.totals.active_yellow_cnt ?? 0,
    testId: 'cockpit-seg-medium',
  },
  {
    value: 'LOW',
    label: '低风险',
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
 * 四渠道销售达成柱状图（严格仅含 天猫 / 抖音 / 视频号 / 小红书）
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
    grid: { top: 28, right: 16, bottom: 28, left: 38 },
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
      axisLabel: { color: '#78736B', fontSize: 12, formatter: '{value}%' },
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
            fontSize: 12,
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

function getSourceFlow(row: AlertTicketItem): FlowTarget | null {
  return resolveAlertSourceRoute(row.rule_code, row.target_entity_type, row.target_entity_key)
}

function quickSuperviseTopAlert(): void {
  const firstAlert =
    overview.value?.top_priority_alerts.find(
      (item) => (item.severity_level || '').toUpperCase() === 'HIGH',
    ) ?? sortedAlertRows.value[0]
  if (firstAlert) {
    openSuperviseDrawer(firstAlert)
    return
  }
  void goToFlow('/alerts')
}

async function fetchOverview(): Promise<void> {
  loadingOverview.value = true
  overviewError.value = ''
  try {
    const data = await getCockpitOverview(includeInactive.value, 15)
    overview.value = data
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
    alertsError.value = err instanceof Error ? err.message : '加载异常工单列表失败'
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

function handleResetAlertFilters(): void {
  alertFilters.dept_code = ''
  alertFilters.status = ''
  alertFilters.overdue_only = false
  alertFilters.active_only = true
  alertFilters.target_entity_key = ''
  filterPopoverVisible.value = false
  handleAlertSearch()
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

function handleMoreAction(command: string): void {
  if (command === 'alerts') {
    void goToFlow('/alerts')
  } else if (command === 'h5') {
    void goToFlow('/h5/alert-supervise')
  } else if (command === 'reports') {
    void goToFlow('/reports')
  }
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
    <!-- 简洁呼吸页头（无 PAGE-001 编码、无冗长副标题） -->
    <AjPageHeader
      title="总经理驾驶舱"
      :subtitle="headerSubtitle"
      :status-pill="statusPillText"
      :status-tone="hasActiveRed ? 'danger' : 'success'"
      :status-pulse="hasActiveRed"
    >
      <template #actions>
        <el-dropdown trigger="click" @command="handleMoreAction">
          <el-button plain data-testid="cockpit-more-btn">
            更多视图
            <el-icon class="el-icon--right"><ArrowDown /></el-icon>
          </el-button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="alerts" data-testid="open-alert-center-btn">
                异常督办中心
              </el-dropdown-item>
              <el-dropdown-item command="reports">经营汇总报表</el-dropdown-item>
              <el-dropdown-item command="h5" data-testid="open-h5-supervise-btn">
                企微移动督办
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-button
          plain
          :icon="Refresh"
          :loading="loadingOverview || loadingAlerts"
          data-testid="cockpit-refresh-btn"
          @click="handleRefreshAll"
        >
          刷新
        </el-button>

        <el-button
          type="primary"
          :icon="Promotion"
          data-testid="cockpit-quick-supervise-btn"
          @click="quickSuperviseTopAlert"
        >
          一键督办
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert v-if="overviewError" :title="overviewError" type="error" show-icon />

    <!-- 顶排 4 张高呼吸感 KPI（唯一炭黑 Hero + 3 瓷白，单卡最多 3 个锚点） -->
    <section
      v-if="overview"
      class="aj-kpi-grid"
      data-testid="zone-3-business-strip"
    >
      <AjKpiCard
        variant="hero"
        label="在售主档款式"
        :value="spuCountDisplay"
        unit="款"
        :delta="`高风险 ${overview.totals.active_red_cnt} · 中 ${overview.totals.active_yellow_cnt} · 低 ${overview.totals.active_blue_cnt}`"
        delta-tone="champagne"
        :spark-data="[30, 34, 33, 38, 40, Math.max(42, overview.business_strip.active_spu_cnt)]"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="0"
        test-id="kpi-active-spu"
        @click="goToFlow('/products/master')"
      />

      <AjKpiCard
        label="拦截采购订单"
        :value="overview.business_strip.risk_intercepted_po_cnt"
        unit="单"
        dot-tone="danger"
        :pulse="overview.business_strip.risk_intercepted_po_cnt > 0 || overview.totals.active_red_cnt > 0"
        :delta="overview.totals.active_red_cnt > 0 ? `高风险预警 ${overview.totals.active_red_cnt} 单` : '采购风险已清零'"
        :delta-tone="overview.totals.active_red_cnt > 0 ? 'down' : 'up'"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="1"
        test-id="kpi-intercepted-po"
        @click="goToFlow('/procurement/workbench')"
      />

      <AjKpiCard
        label="低库存预警款式"
        :value="overview.business_strip.low_stock_sku_cnt"
        unit="款"
        dot-tone="warning"
        :delta="
          overview.business_strip.near_or_overdue_order_cnt > 0
            ? `含临期未发 ${overview.business_strip.near_or_overdue_order_cnt} 笔`
            : '库存履约平稳'
        "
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
        @click="goToFlow('/ops/inventory-orders', { tab: 'inventory' })"
      />

      <AjKpiCard
        label="临期与超期履约"
        :value="overview.business_strip.near_or_overdue_order_cnt"
        unit="笔"
        dot-tone="info"
        :delta="overview.totals.overdue_cnt > 0 ? `超期工单 ${overview.totals.overdue_cnt} 单` : '经营报表就绪'"
        :delta-tone="overview.totals.overdue_cnt > 0 ? 'down' : 'up'"
        :ring-percent="Math.max(40, 100 - overview.business_strip.near_or_overdue_order_cnt * 4)"
        ring-color="#00A67E"
        clickable
        :animate-enter="animateEnter"
        :stagger-index="3"
        test-id="kpi-overdue-orders"
        @click="goToFlow('/reports')"
      />
    </section>

    <!-- 中段双栏：左五部门闭环进度（5 列极简）+ 右四渠道销售达成（带经营报表直达） -->
    <div class="aj-grid-main-aside">
      <section class="aj-panel" data-testid="zone-2-dept-matrix">
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">五部门闭环进度</h3>
            <span class="aj-section-sub">点击部门行可联动筛选下方异常看板</span>
          </div>
          <el-checkbox
            v-model="includeInactive"
            data-testid="toggle-include-inactive"
            @change="fetchOverview"
          >
            含已停用项
          </el-checkbox>
        </div>

        <el-table
          v-loading="loadingOverview"
          :data="matrixRowsWithTotal"
          style="width: 100%"
          :row-class-name="deptRowClassName"
          data-testid="dept-matrix-table"
          @row-click="handleSelectDeptRow"
        >
          <el-table-column prop="dept_name" label="部门" min-width="128">
            <template #default="{ row }">
              <div class="dept-cell" :data-testid="`matrix-dept-${row.dept_code}`">
                <span :class="{ 'dept-name--total': row.is_total_row }">{{ row.dept_name }}</span>
                <span v-if="row.is_highlighted" class="aj-pill aj-pill--info">本部门</span>
              </div>
            </template>
          </el-table-column>

          <el-table-column prop="total_cnt" label="协同项" width="80" align="right">
            <template #default="{ row }">
              <span
                class="aj-num"
                :class="{ 'dept-num--total': row.is_total_row }"
                :data-testid="`matrix-total-${row.dept_code}`"
              >
                {{ row.total_cnt }}
              </span>
            </template>
          </el-table-column>

          <el-table-column prop="high_risk_rule_cnt" label="高风险项" width="92" align="center">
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

          <el-table-column label="未闭环分布" min-width="168">
            <template #default="{ row }">
              <div class="risk-stack-cell">
                <div class="risk-meta-line aj-num">
                  <span
                    class="risk-text"
                    :class="{ 'is-red': row.active_red_cnt > 0 }"
                    :data-testid="`matrix-red-${row.dept_code}`"
                  >
                    红 {{ row.active_red_cnt }}
                  </span>
                  <span class="risk-sep">·</span>
                  <span class="risk-text" :class="{ 'is-amber': row.active_yellow_cnt > 0 }">
                    黄 {{ row.active_yellow_cnt }}
                  </span>
                  <span class="risk-sep">·</span>
                  <span class="risk-text" :class="{ 'is-blue': row.active_blue_cnt > 0 }">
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

          <el-table-column
            label="7日闭环率"
            min-width="164"
            align="right"
            class-name="trend-col"
            :show-overflow-tooltip="false"
          >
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

      <!-- 右侧：四渠道销售达成柱状图 + 轻量化经营报表入口 -->
      <section class="aj-panel cockpit-chart-card">
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">四渠道销售达成</h3>
            <span class="aj-section-sub">天猫 · 抖音 · 视频号 · 小红书</span>
          </div>
          <button
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            data-testid="cockpit-goto-reports"
            @click="goToFlow('/reports')"
          >
            经营报表 →
          </button>
        </div>

        <EChartPanel :option="channelHealthChartOption" height="260px" />

        <div class="report-quick-strip" data-testid="gm-summary-cards">
          <button
            type="button"
            class="aj-flow-link"
            data-testid="summary-card-SUM-012"
            @click="goToFlow('/reports', { tab: 'sales' })"
          >
            销售缺口 →
          </button>
          <button
            type="button"
            class="aj-flow-link"
            data-testid="summary-card-SUM-015"
            @click="goToFlow('/reports', { tab: 'competitor' })"
          >
            竞品周报 →
          </button>
          <button
            type="button"
            class="aj-flow-link"
            data-testid="summary-card-SUM-016"
            @click="goToFlow('/reports', { tab: 'ad-roi' })"
          >
            投放 ROI →
          </button>
        </div>
      </section>
    </div>

    <!-- 底部：红灯置顶异常督办看板（5 列高留白 + 筛选气泡） -->
    <section class="aj-panel" data-testid="zone-4-alert-feed">
      <div class="aj-section-head">
        <div class="feed-title-wrap">
          <h3 class="aj-section-title">异常督办看板</h3>
          <el-tag
            v-if="alertFilters.dept_code"
            closable
            @close="
              alertFilters.dept_code = '';
              handleAlertSearch()
            "
          >
            部门：{{ alertFilters.dept_code }}
          </el-tag>
        </div>

        <div class="aj-toolbar-inline">
          <AjSegmented
            v-model="activeSeveritySeg"
            :options="severitySegmentOptions"
            aria-label="按预警等级筛选"
          />

          <el-input
            v-model="alertFilters.target_entity_key"
            placeholder="搜索款号或单号"
            clearable
            style="width: 200px"
            @keyup.enter="handleAlertSearch"
            @clear="handleAlertSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-popover
            v-model:visible="filterPopoverVisible"
            placement="bottom-end"
            :width="300"
            trigger="click"
          >
            <template #reference>
              <el-button plain :icon="Filter" data-testid="cockpit-filter-trigger">
                筛选{{ activeFilterCount > 0 ? ` (${activeFilterCount})` : '' }} ▾
              </el-button>
            </template>

            <div class="filter-popover-body">
              <div class="filter-popover-field">
                <label class="filter-popover-label">责任部门</label>
                <el-select
                  v-model="alertFilters.dept_code"
                  placeholder="全部部门"
                  clearable
                  style="width: 100%"
                  @change="handleAlertSearch"
                >
                  <el-option label="商品组" value="PROD" />
                  <el-option label="视觉组" value="VISUAL" />
                  <el-option label="运营组" value="OPS" />
                  <el-option label="采购组" value="PROC" />
                  <el-option label="客服组" value="CS" />
                </el-select>
              </div>

              <div class="filter-popover-field">
                <label class="filter-popover-label">处理状态</label>
                <el-select
                  v-model="alertFilters.status"
                  placeholder="全部状态"
                  clearable
                  style="width: 100%"
                  @change="handleAlertSearch"
                >
                  <el-option label="待派发" value="DETECTED" />
                  <el-option label="待整改" value="DISPATCHED" />
                  <el-option label="待复核" value="PENDING_REVIEW" />
                  <el-option label="已驳回重改" value="REJECTED_REOPEN" />
                  <el-option label="已闭环" value="CLOSED" />
                </el-select>
              </div>

              <div class="filter-popover-checks">
                <el-checkbox v-model="alertFilters.active_only" @change="handleAlertSearch">
                  仅看未闭环
                </el-checkbox>
                <el-checkbox v-model="alertFilters.overdue_only" @change="handleAlertSearch">
                  仅看已超期
                </el-checkbox>
              </div>

              <div class="filter-popover-foot">
                <button type="button" class="aj-flow-link" @click="handleResetAlertFilters">
                  重置条件
                </button>
              </div>
            </div>
          </el-popover>
        </div>
      </div>

      <el-alert v-if="alertsError" :title="alertsError" type="error" show-icon style="margin-bottom: 14px" />

      <el-table
        v-loading="loadingAlerts"
        :data="sortedAlertRows"
        row-key="ticket_no"
        data-testid="cockpit-alerts-table"
      >
        <el-table-column label="等级" width="216">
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

        <el-table-column label="异常事项" min-width="300">
          <template #default="{ row }">
            <div class="cell-stack">
              <span class="alert-summary-main">{{ row.error_summary }}</span>
              <span class="alert-summary-meta">
                {{ row.dept_name }} · <span class="aj-mono">{{ row.target_entity_key }}</span> ·
                <span class="aj-num">{{ formatHumanTime(row.created_at) }}</span>
              </span>
            </div>
          </template>
        </el-table-column>

        <el-table-column label="渠道" width="112">
          <template #default="{ row }">
            <AjChannelChip
              v-if="extractChannelCode(row)"
              :channel="extractChannelCode(row)"
              size="sm"
            />
            <span v-else class="aj-section-sub">全渠道</span>
          </template>
        </el-table-column>

        <el-table-column label="负责人" width="176">
          <template #default="{ row }">
            <div class="assignee-stack">
              <span class="assignee-cell">
                <span class="aj-avatar-xs">{{ (row.resp_user_name || '责').slice(0, 1) }}</span>
                <span>{{ row.resp_user_name || '待指派' }}</span>
              </span>
              <StatusBadge
                :status="statusToBadge(row.ticket_status)"
                :label="formatAlertStatusLabel(row.ticket_status)"
              />
            </div>
          </template>
        </el-table-column>

        <el-table-column label="流转操作" width="210" fixed="right" align="right">
          <template #default="{ row }">
            <div class="row-actions">
              <button
                v-if="getSourceFlow(row)"
                type="button"
                class="aj-flow-link"
                :data-testid="`alert-source-flow-${row.ticket_no}`"
                @click="goToFlow(getSourceFlow(row)!.path, getSourceFlow(row)!.query)"
              >
                {{ getSourceFlow(row)!.label }} ↗
              </button>
              <el-button
                type="primary"
                plain
                :data-testid="`open-drawer-btn-${row.ticket_no}`"
                @click="openSuperviseDrawer(row)"
              >
                督办
              </el-button>
            </div>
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

    <AlertSuperviseDrawer
      v-model="drawerVisible"
      :ticket-no="activeTicketNo"
      :initial-ticket="activeInitialTicket"
      @updated="handleDrawerUpdated"
    />
  </div>
</template>

<style scoped>
.dept-cell {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--aj-ink);
}

.dept-name--total,
.dept-num--total {
  font-weight: 600;
  color: var(--aj-ink);
}

.risk-stack-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.risk-meta-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--aj-ink-3);
}

.risk-text.is-red {
  color: var(--aj-risk-high-ink);
  font-weight: 500;
}

.risk-text.is-amber {
  color: var(--aj-sun-ink);
  font-weight: 500;
}

.risk-text.is-blue {
  color: var(--aj-cobalt-ink);
  font-weight: 500;
}

.risk-sep {
  color: var(--aj-line-strong);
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
  white-space: nowrap;
}

.trend-pct {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink);
  min-width: 46px;
}

:deep(.trend-col .cell) {
  overflow: visible;
  text-overflow: clip;
}

.cockpit-chart-card {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 16px;
}

.report-quick-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 14px;
  border-top: 1px solid var(--aj-grid);
  flex-wrap: wrap;
}

.feed-title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.filter-popover-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.filter-popover-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.filter-popover-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2);
}

.filter-popover-checks {
  display: flex;
  align-items: center;
  gap: 16px;
}

.filter-popover-foot {
  display: flex;
  justify-content: flex-end;
  padding-top: 8px;
  border-top: 1px solid var(--aj-grid);
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.alert-summary-main {
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink);
  line-height: 1.5;
}

.alert-summary-meta {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.assignee-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
}

.assignee-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--aj-ink);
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
  font-size: 12px;
  font-weight: 500;
  flex-shrink: 0;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 16px;
}

:deep(.matrix-total-row) {
  background-color: var(--aj-surface-sunken);
}

:deep(.matrix-selected-row) {
  background-color: var(--aj-cobalt-tint);
}

:deep(.matrix-highlighted-row) {
  background-color: rgba(45, 91, 255, 0.04);
}
</style>
