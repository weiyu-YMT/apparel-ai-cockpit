<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Filter, Monitor, Refresh, Search } from '@element-plus/icons-vue'
import {
  formatAlertStatusLabel,
  listAlerts,
  type AlertSeverity,
  type AlertTicketItem,
  type AlertTicketStatus,
} from '@/api/alerts'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import AlertSuperviseDrawer from '@/components/AlertSuperviseDrawer.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import {
  formatHumanTime,
  resolveAlertSourceRoute,
  useCrossPageFlow,
  type FlowTarget,
} from '@/utils/crossPageFlows'

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const loading = ref<boolean>(false)
const errorMsg = ref<string>('')
const rows = ref<AlertTicketItem[]>([])
const total = ref<number>(0)
const filterPopoverVisible = ref<boolean>(false)

const filters = reactive({
  dept_code: '',
  severity: '' as AlertSeverity | '',
  status: '' as AlertTicketStatus | '',
  overdue_only: false,
  active_only: true,
  target_entity_key: '',
  page: 1,
  page_size: 20,
})

const drawerVisible = ref<boolean>(false)
const activeTicketNo = ref<string | null>(null)
const activeInitialTicket = ref<AlertTicketItem | null>(null)

const severityCounts = computed(() => {
  let high = 0
  let medium = 0
  let low = 0
  for (const r of rows.value) {
    const s = (r.severity_level || '').toUpperCase()
    if (s === 'HIGH') high += 1
    else if (s === 'MEDIUM') medium += 1
    else low += 1
  }
  return { high, medium, low }
})

const activeFilterCount = computed<number>(() => {
  let count = 0
  if (filters.dept_code) count += 1
  if (filters.status) count += 1
  if (filters.overdue_only) count += 1
  if (!filters.active_only) count += 1
  return count
})

const headerSubtitle = computed<string>(
  () => `${authStore.user?.name || '当前岗位'} · ${authStore.user?.dept_name || '全渠道'}，高风险工单须当日闭环消警`,
)

const severityOptions = computed<AjSegmentedOption[]>(() => [
  { value: '', label: '全部', count: total.value, testId: 'alert-seg-all' },
  { value: 'HIGH', label: '高风险', count: severityCounts.value.high, testId: 'alert-seg-high' },
  {
    value: 'MEDIUM',
    label: '中风险',
    count: severityCounts.value.medium,
    testId: 'alert-seg-medium',
  },
  { value: 'LOW', label: '低风险', count: severityCounts.value.low, testId: 'alert-seg-low' },
])

const activeSeveritySeg = computed<string>({
  get: () => filters.severity,
  set: (val) => {
    filters.severity = (val as AlertSeverity | '') ?? ''
    handleSearch()
  },
})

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

async function fetchAlerts(): Promise<void> {
  loading.value = true
  errorMsg.value = ''
  try {
    const data = await listAlerts({
      dept_code: filters.dept_code || undefined,
      severity: filters.severity || undefined,
      status: filters.status || undefined,
      overdue_only: filters.overdue_only || undefined,
      active_only: filters.active_only || undefined,
      target_entity_key: filters.target_entity_key || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    rows.value = data.records
    total.value = data.total
  } catch (err: unknown) {
    errorMsg.value = err instanceof Error ? err.message : '加载异常督办列表失败'
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchAlerts()
}

function handleResetFilters(): void {
  filters.dept_code = ''
  filters.status = ''
  filters.overdue_only = false
  filters.active_only = true
  filters.target_entity_key = ''
  filterPopoverVisible.value = false
  handleSearch()
}

function openDrawer(item: AlertTicketItem): void {
  activeInitialTicket.value = item
  activeTicketNo.value = item.ticket_no
  drawerVisible.value = true
}

onMounted(() => {
  const q = readFlowQuery()
  if (q.severity === 'HIGH' || q.severity === 'MEDIUM' || q.severity === 'LOW') {
    filters.severity = q.severity
  }
  if (q.dept) {
    filters.dept_code = q.dept
  }
  if (q.spu || q.keyword || q.rule) {
    filters.target_entity_key = q.spu || q.keyword || q.rule || ''
  }
  if (q.ticket) {
    activeInitialTicket.value = null
    activeTicketNo.value = q.ticket
    drawerVisible.value = true
  }
  void fetchAlerts()
})
</script>

<template>
  <div class="aj-page alert-center-page" data-testid="alert-center-page">
    <AjPageHeader
      title="异常督办中心"
      :subtitle="headerSubtitle"
      :status-pill="severityCounts.high > 0 ? `高风险 ${severityCounts.high} 项` : '暂无高风险'"
      :status-tone="severityCounts.high > 0 ? 'danger' : 'success'"
      :status-pulse="severityCounts.high > 0"
    >
      <template #actions>
        <el-button plain :icon="Monitor" @click="goToFlow('/h5/alert-supervise')">
          企微移动督办
        </el-button>
        <el-button type="primary" :icon="Refresh" :loading="loading" @click="fetchAlerts">
          刷新工单
        </el-button>
      </template>
    </AjPageHeader>

    <section class="aj-panel">
      <div class="aj-section-head">
        <AjSegmented
          v-model="activeSeveritySeg"
          :options="severityOptions"
          aria-label="按预警风险等级筛选"
        />

        <div class="aj-toolbar-inline">
          <el-input
            v-model="filters.target_entity_key"
            placeholder="搜索款号、SKU 或单号"
            clearable
            style="width: 220px"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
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
              <el-button plain :icon="Filter" data-testid="alert-center-filter-trigger">
                筛选{{ activeFilterCount > 0 ? ` (${activeFilterCount})` : '' }} ▾
              </el-button>
            </template>

            <div class="filter-popover-body">
              <div class="filter-popover-field">
                <label class="filter-popover-label">责任部门</label>
                <el-select
                  v-model="filters.dept_code"
                  placeholder="全部部门"
                  clearable
                  style="width: 100%"
                  @change="handleSearch"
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
                  v-model="filters.status"
                  placeholder="全部状态"
                  clearable
                  style="width: 100%"
                  @change="handleSearch"
                >
                  <el-option label="待派发" value="DETECTED" />
                  <el-option label="待整改" value="DISPATCHED" />
                  <el-option label="待复核" value="PENDING_REVIEW" />
                  <el-option label="已驳回重改" value="REJECTED_REOPEN" />
                  <el-option label="已闭环" value="CLOSED" />
                </el-select>
              </div>

              <div class="filter-popover-checks">
                <el-checkbox v-model="filters.active_only" @change="handleSearch">
                  仅看未闭环
                </el-checkbox>
                <el-checkbox v-model="filters.overdue_only" @change="handleSearch">
                  仅看已超期
                </el-checkbox>
              </div>

              <div class="filter-popover-foot">
                <button type="button" class="aj-flow-link" @click="handleResetFilters">
                  重置条件
                </button>
              </div>
            </div>
          </el-popover>
        </div>
      </div>

      <el-alert v-if="errorMsg" :title="errorMsg" type="error" show-icon style="margin-bottom: 14px" />

      <el-table
        v-loading="loading"
        :data="rows"
        row-key="ticket_no"
        data-testid="alert-center-table"
      >
        <el-table-column label="等级与时限" width="224">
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
              <span class="summary-main">{{ row.error_summary }}</span>
              <span class="summary-meta">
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

        <el-table-column label="负责人与状态" width="180">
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

        <el-table-column label="流转操作" width="212" fixed="right" align="right">
          <template #default="{ row }">
            <div class="row-actions">
              <button
                v-if="getSourceFlow(row)"
                type="button"
                class="aj-flow-link"
                :data-testid="`alert-center-flow-${row.ticket_no}`"
                @click="goToFlow(getSourceFlow(row)!.path, getSourceFlow(row)!.query)"
              >
                {{ getSourceFlow(row)!.label }} ↗
              </button>
              <el-button
                type="primary"
                plain
                :data-testid="`alert-center-open-${row.ticket_no}`"
                @click="openDrawer(row)"
              >
                处理
              </el-button>
            </div>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="total > filters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.page_size"
          :total="total"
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
      @updated="fetchAlerts"
    />
  </div>
</template>

<style scoped>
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

.summary-main {
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink);
  line-height: 1.5;
}

.summary-meta {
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
</style>
