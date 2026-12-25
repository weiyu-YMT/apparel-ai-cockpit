<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Bell, Monitor, Promotion, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import {
  alertStatusTagType,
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
import AlertSuperviseDrawer from '@/components/AlertSuperviseDrawer.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'

interface MatrixDisplayRow extends CockpitDeptRow {
  is_total_row?: boolean
}

const router = useRouter()
const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()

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
  <div class="gm-cockpit-page" data-testid="gm-cockpit-page">
    <!-- 顶部标题栏 -->
    <section class="cockpit-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-001</span>
          <span class="scope-badge" data-testid="cockpit-scope-badge">{{ scopeBadgeLabel }}</span>
          <span v-if="overview?.refreshed_at" class="sub-line">
            最近聚合：{{ overview.refreshed_at }}
          </span>
        </div>
        <h2 class="page-title">总经理驾驶舱 · 五部门动态职责矩阵与红黄蓝风控看板</h2>
        <p class="page-subtitle">
          10 秒全局洞察五部门 27 员工执行 / 30 管理检查 / 3 总经理汇总（合计 60 项 · 7 项红色高风险），高风险红灯置顶当日督办双签消警。
        </p>
      </div>
      <div class="hero-actions">
        <el-button
          plain
          type="primary"
          :icon="Monitor"
          data-testid="open-h5-supervise-btn"
          @click="navigateTo('/h5/alert-supervise')"
        >
          企微移动端 H5 督办
        </el-button>
        <el-button
          plain
          :icon="Bell"
          data-testid="open-alert-center-btn"
          @click="navigateTo('/alerts')"
        >
          全量告警工单中心
        </el-button>
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="loadingOverview || loadingAlerts"
          data-testid="cockpit-refresh-btn"
          @click="handleRefreshAll"
        >
          实时刷新
        </el-button>
      </div>
    </section>

    <el-alert v-if="overviewError" :title="overviewError" type="error" show-icon />

    <!-- ==================== Zone 1: 顶部红灯高风险置顶督办条 ==================== -->
    <section
      v-if="redPriorityAlerts.length > 0"
      class="zone-red-banner"
      data-testid="zone-1-red-banner"
    >
      <div class="zone-red-header">
        <div class="red-title-group">
          <el-icon class="red-icon"><WarningFilled /></el-icon>
          <strong>
            Zone 1 · 红色高风险置顶督办（当前活跃红灯 {{ overview?.totals.active_red_cnt ?? redPriorityAlerts.length }} 单，须当日 22:00 / 次日 12:00 双签清零）
          </strong>
        </div>
        <el-tag type="danger" effect="dark" size="small">
          超期未闭环 {{ overview?.totals.overdue_cnt ?? 0 }} 单
        </el-tag>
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
              <strong class="mono">{{ item.ticket_no }}</strong>
              <el-tag size="small" type="danger" effect="plain">{{ item.rule_code }}</el-tag>
              <el-tag size="small" effect="plain">{{ item.dept_name }}</el-tag>
              <el-tag v-if="item.hit_count > 1" size="small" type="warning" effect="dark">
                ×{{ item.hit_count }}
              </el-tag>
              <el-tag v-if="item.gm_supervised_flag" size="small" type="danger" effect="dark">
                已督办
              </el-tag>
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
            <span class="sub-line">
              责任人：{{ item.resp_user_name || `UID#${item.assignee_user_id}` }} · 状态：{{
                formatAlertStatusLabel(item.ticket_status)
              }}
            </span>
            <el-button
              type="danger"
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

    <section v-else-if="overview" class="zone-green-clear" data-testid="zone-1-red-clear">
      <strong>Zone 1 · 当日红灯高风险项已清零</strong>
      <span class="sub-line">
        活跃黄灯 {{ overview.totals.active_yellow_cnt }} 单 · 活跃蓝灯 {{ overview.totals.active_blue_cnt }} 单 · 待复核
        {{ overview.totals.pending_review_cnt }} 单
      </span>
    </section>

    <!-- ==================== Zone 2: 五部门动态职责与风险盘点矩阵 (27+30+3=60, 7红) ==================== -->
    <el-card shadow="never" class="panel-card" data-testid="zone-2-dept-matrix">
      <template #header>
        <div class="panel-header">
          <div>
            <strong>Zone 2 · 五部门职责盘点与实时异常矩阵（111.xlsx 基准：27 员工 / 30 检查 / 3 汇总 = 60 项 · 7 高风险）</strong>
            <span class="sub-line"> — 点击任意部门行即可联动筛选下方错误提示清单</span>
          </div>
          <div class="panel-controls">
            <el-checkbox
              v-model="includeInactive"
              data-testid="toggle-include-inactive"
              @change="fetchOverview"
            >
              包含已停用规则
            </el-checkbox>
          </div>
        </div>
      </template>

      <el-table
        v-loading="loadingOverview"
        :data="matrixRowsWithTotal"
        border
        size="small"
        style="width: 100%"
        :row-class-name="deptRowClassName"
        data-testid="dept-matrix-table"
        @row-click="handleSelectDeptRow"
      >
        <el-table-column prop="dept_name" label="业务部门" width="165">
          <template #default="{ row }">
            <div class="dept-cell" :data-testid="`matrix-dept-${row.dept_code}`">
              <strong>{{ row.dept_name }}</strong>
              <el-tag v-if="row.is_highlighted" size="small" type="primary" effect="plain">
                本部门
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column prop="emp_cnt" label="员工执行(27)" width="110" align="right" />
        <el-table-column prop="chk_cnt" label="管理检查(30)" width="110" align="right" />
        <el-table-column prop="gm_sum_cnt" label="总经理汇总(3)" width="115" align="right" />
        <el-table-column prop="total_cnt" label="合计(60)" width="95" align="right">
          <template #default="{ row }">
            <strong :data-testid="`matrix-total-${row.dept_code}`">{{ row.total_cnt }}</strong>
          </template>
        </el-table-column>
        <el-table-column prop="high_risk_rule_cnt" label="高风险规则(7)" width="115" align="right">
          <template #default="{ row }">
            <el-tag
              v-if="row.high_risk_rule_cnt > 0"
              type="danger"
              effect="plain"
              size="small"
              :data-testid="`matrix-highrisk-${row.dept_code}`"
            >
              {{ row.high_risk_rule_cnt }} 项
            </el-tag>
            <span v-else class="sub-line">0</span>
          </template>
        </el-table-column>
        <el-table-column prop="active_red_cnt" label="活跃红灯" width="95" align="center">
          <template #default="{ row }">
            <el-tag
              :type="row.active_red_cnt > 0 ? 'danger' : 'info'"
              :effect="row.active_red_cnt > 0 ? 'dark' : 'plain'"
              size="small"
              :data-testid="`matrix-red-${row.dept_code}`"
            >
              红 {{ row.active_red_cnt }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="active_yellow_cnt" label="活跃黄灯" width="95" align="center">
          <template #default="{ row }">
            <el-tag
              :type="row.active_yellow_cnt > 0 ? 'warning' : 'info'"
              size="small"
              effect="plain"
            >
              黄 {{ row.active_yellow_cnt }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="active_blue_cnt" label="活跃蓝灯" width="95" align="center">
          <template #default="{ row }">
            <el-tag :type="row.active_blue_cnt > 0 ? 'primary' : 'info'" size="small" effect="plain">
              蓝 {{ row.active_blue_cnt }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="overdue_cnt" label="已超期" width="85" align="right">
          <template #default="{ row }">
            <span :class="{ 'text-danger': row.overdue_cnt > 0 }">{{ row.overdue_cnt }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="pending_review_cnt" label="待复核" width="85" align="right" />
      </el-table>
    </el-card>

    <!-- ==================== Zone 3: 经营实时遥测条 & 总经理汇总速览卡 ==================== -->
    <section v-if="overview" class="zone-business" data-testid="zone-3-business-strip">
      <div class="kpi-strip">
        <div
          class="kpi-tile"
          data-testid="kpi-active-spu"
          @click="navigateTo('/products/master')"
        >
          <span class="kpi-label">生效标准商品 SPU</span>
          <strong class="kpi-val">{{ overview.business_strip.active_spu_cnt }}</strong>
        </div>
        <div
          class="kpi-tile"
          :class="{ 'is-danger': overview.business_strip.risk_intercepted_po_cnt > 0 }"
          data-testid="kpi-intercepted-po"
          @click="navigateTo('/procurement/workbench')"
        >
          <span class="kpi-label">虚高硬拦截采购单 (RISK_INTERCEPTED)</span>
          <strong class="kpi-val">{{ overview.business_strip.risk_intercepted_po_cnt }}</strong>
        </div>
        <div
          class="kpi-tile"
          :class="{ 'is-warn': overview.business_strip.low_stock_sku_cnt > 0 }"
          data-testid="kpi-low-stock"
          @click="navigateTo('/ops/inventory-orders')"
        >
          <span class="kpi-label">低库存预警 SKU (CHK-006)</span>
          <strong class="kpi-val">{{ overview.business_strip.low_stock_sku_cnt }}</strong>
        </div>
        <div
          class="kpi-tile"
          :class="{ 'is-danger': overview.business_strip.negative_pool_sku_cnt > 0 }"
          data-testid="kpi-negative-pool"
          @click="navigateTo('/ops/inventory-orders')"
        >
          <span class="kpi-label">账面负库存强归零 SKU</span>
          <strong class="kpi-val">{{ overview.business_strip.negative_pool_sku_cnt }}</strong>
        </div>
        <div
          class="kpi-tile"
          :class="{ 'is-warn': overview.business_strip.near_or_overdue_order_cnt > 0 }"
          data-testid="kpi-overdue-orders"
          @click="navigateTo('/ops/inventory-orders')"
        >
          <span class="kpi-label">临期/超期未发订单 (CHK-007)</span>
          <strong class="kpi-val">{{ overview.business_strip.near_or_overdue_order_cnt }}</strong>
        </div>
      </div>

      <div
        v-if="overview.business_strip.gm_summary_cards.length > 0"
        class="summary-cards-row"
        data-testid="gm-summary-cards"
      >
        <div
          v-for="card in overview.business_strip.gm_summary_cards"
          :key="card.card_key"
          class="summary-card"
          :data-testid="`summary-card-${card.rule_code}`"
          @click="navigateToSummaryCard(card.rule_code, card.target_route)"
        >
          <div class="summary-card-head">
            <el-tag size="small" type="primary" effect="plain">{{ card.rule_code }}</el-tag>
            <el-tag size="small" type="info">{{ card.status_label }}</el-tag>
          </div>
          <div class="summary-card-title">{{ card.title }}</div>
          <div class="sub-line">{{ card.badge_text }}</div>
        </div>
      </div>
    </section>

    <!-- ==================== Zone 4: 红黄蓝分级错误提示与督办闭环队列 (API-003) ==================== -->
    <el-card shadow="never" class="panel-card" data-testid="zone-4-alert-feed">
      <template #header>
        <div class="panel-header">
          <strong>Zone 4 · 红黄蓝异常工单队列 (API-003 · 红灯置顶 · 点击打开 PAGE-003 督办/双签抽屉)</strong>
          <div class="panel-controls">
            <el-tag v-if="alertFilters.dept_code" size="small" closable @close="alertFilters.dept_code = ''; handleAlertSearch()">
              部门：{{ alertFilters.dept_code }}
            </el-tag>
          </div>
        </div>
      </template>

      <div class="filter-bar">
        <el-select
          v-model="alertFilters.dept_code"
          placeholder="全部部门"
          clearable
          style="width: 130px"
          @change="handleAlertSearch"
        >
          <el-option label="商品组 (PROD)" value="PROD" />
          <el-option label="视觉组 (VISUAL)" value="VISUAL" />
          <el-option label="运营组 (OPS)" value="OPS" />
          <el-option label="采购组 (PROC)" value="PROC" />
          <el-option label="客服组 (CS)" value="CS" />
        </el-select>
        <el-select
          v-model="alertFilters.severity"
          placeholder="全部红黄蓝"
          clearable
          style="width: 130px"
          @change="handleAlertSearch"
        >
          <el-option label="红灯 (HIGH)" value="HIGH" />
          <el-option label="黄灯 (MEDIUM)" value="MEDIUM" />
          <el-option label="蓝灯 (LOW)" value="LOW" />
        </el-select>
        <el-select
          v-model="alertFilters.status"
          placeholder="全部工单状态"
          clearable
          style="width: 155px"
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
          style="width: 210px"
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

      <el-alert v-if="alertsError" :title="alertsError" type="error" show-icon style="margin-bottom: 10px" />

      <el-table
        v-loading="loadingAlerts"
        :data="alertRows"
        border
        stripe
        size="small"
        row-key="ticket_no"
        data-testid="cockpit-alerts-table"
      >
        <el-table-column label="级别与 SLA 倒计时" width="245">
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
        <el-table-column label="工单 / 规则 / 部门" width="215">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong class="mono">{{ row.ticket_no }}</strong>
              <span class="sub-line">
                {{ row.rule_code }} · {{ row.dept_name }}
                <template v-if="row.hit_count > 1"> · 聚合×{{ row.hit_count }}</template>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="异常摘要与对象" min-width="260">
          <template #default="{ row }">
            <div class="cell-stack">
              <span>{{ row.error_summary }}</span>
              <span class="sub-line">
                对象：<code>{{ row.target_entity_key }}</code> · 责任人：{{
                  row.resp_user_name || `UID#${row.assignee_user_id}`
                }}
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="状态与督办" width="155" align="center">
          <template #default="{ row }">
            <div class="cell-stack" style="align-items: center">
              <el-tag :type="alertStatusTagType(row.ticket_status)" effect="dark" size="small">
                {{ formatAlertStatusLabel(row.ticket_status) }}
              </el-tag>
              <el-tag v-if="row.gm_supervised_flag" type="danger" effect="plain" size="small">
                总经理已督办
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="145" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              size="small"
              :data-testid="`open-drawer-btn-${row.ticket_no}`"
              @click="openSuperviseDrawer(row)"
            >
              督办 / 整改双签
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
    </el-card>

    <!-- AI 辅助免责声明 -->
    <footer v-if="overview?.ai_disclaimer" class="disclaimer-footer" data-testid="ai-disclaimer">
      {{ overview.ai_disclaimer }}
    </footer>

    <!-- PAGE-003 复用督办与双签抽屉 -->
    <AlertSuperviseDrawer
      v-model="drawerVisible"
      :ticket-no="activeTicketNo"
      :initial-ticket="activeInitialTicket"
      @updated="handleDrawerUpdated"
    />
  </div>
</template>

<style scoped>
.gm-cockpit-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.cockpit-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 14px;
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

.scope-badge {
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

.hero-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.zone-red-banner {
  padding: 14px 16px;
  border-radius: 12px;
  background: #fef2f2;
  border: 1px solid #f87171;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.zone-red-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: #991b1b;
}

.red-title-group {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}

.red-icon {
  color: #dc2626;
  font-size: 18px;
}

.red-alert-cards {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(360px, 1fr));
  gap: 10px;
}

.red-alert-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #fca5a5;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.red-card-top,
.red-card-footer {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.red-card-summary {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
}

.zone-green-clear {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 16px;
  border-radius: 10px;
  background: #f0fdf4;
  border: 1px solid #86efac;
  color: #166534;
  font-size: 13px;
}

.panel-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.panel-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 14px;
  color: #0f172a;
}

.panel-controls {
  display: flex;
  align-items: center;
  gap: 10px;
}

.dept-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
}

.zone-business {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.kpi-strip {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

.kpi-tile {
  padding: 12px 14px;
  border-radius: 10px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kpi-tile.is-danger {
  border-color: #fca5a5;
  background: #fef2f2;
}

.kpi-tile.is-warn {
  border-color: #fcd34d;
  background: #fffbeb;
}

.kpi-label {
  font-size: 12px;
  color: #64748b;
}

.kpi-val {
  font-size: 22px;
  font-weight: 800;
  color: #0f172a;
}

.summary-cards-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.summary-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.summary-card:hover {
  border-color: #60a5fa;
  background: #ffffff;
}

.summary-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.summary-card-title {
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.code-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sub-line {
  font-size: 12px;
  color: #64748b;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.text-danger {
  color: #dc2626;
  font-weight: 700;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}

.disclaimer-footer {
  padding: 10px 14px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  color: #64748b;
  font-size: 12px;
}

:deep(.matrix-total-row) {
  background-color: #f1f5f9 !important;
  font-weight: 700;
}

:deep(.matrix-highlighted-row) {
  background-color: #eff6ff !important;
}

:deep(.matrix-selected-row) {
  background-color: #dbeafe !important;
}

@media (max-width: 1024px) {
  .kpi-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .summary-cards-row {
    grid-template-columns: 1fr;
  }
}
</style>
