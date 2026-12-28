<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Monitor, Refresh, Search } from '@element-plus/icons-vue'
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

const router = useRouter()
const authStore = useAuthStore()

const loading = ref<boolean>(false)
const errorMsg = ref<string>('')
const rows = ref<AlertTicketItem[]>([])
const total = ref<number>(0)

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
    errorMsg.value = err instanceof Error ? err.message : '加载异常告警中心失败'
  } finally {
    loading.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchAlerts()
}

function openDrawer(item: AlertTicketItem): void {
  activeInitialTicket.value = item
  activeTicketNo.value = item.ticket_no
  drawerVisible.value = true
}

onMounted(() => {
  void fetchAlerts()
})
</script>

<template>
  <div class="aj-page alert-center-page" data-testid="alert-center-page">
    <AjPageHeader
      title="红黄蓝异常督办与双签中心"
      :subtitle="`当前账号（${authStore.user?.name || '-'} · ${authStore.user?.dept_name || '-'}）按数据隔离域实时跟进名下异常工单，红灯高风险须当日完成双签消警。`"
      page-id="PAGE-003"
    >
      <template #meta>
        <span class="aj-pill aj-pill--danger">
          <span class="aj-pill__dot" aria-hidden="true" />
          RULE-001 防自审 · CHK-021/011 合规双签
        </span>
      </template>
      <template #actions>
        <el-button plain :icon="Monitor" @click="router.push('/h5/alert-supervise')">
          企微 H5 移动督办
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
        <div class="filter-controls">
          <el-select
            v-model="filters.status"
            placeholder="全部工单状态"
            clearable
            style="width: 160px"
            @change="handleSearch"
          >
            <el-option label="已触发待派发" value="DETECTED" />
            <el-option label="已派发待整改" value="DISPATCHED" />
            <el-option label="待主管/合规复核" value="PENDING_REVIEW" />
            <el-option label="驳回重改" value="REJECTED_REOPEN" />
            <el-option label="已复核闭环" value="CLOSED" />
          </el-select>
          <el-input
            v-model="filters.target_entity_key"
            placeholder="按款号 / SKU / 单号检索"
            clearable
            style="width: 220px"
            @keyup.enter="handleSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-checkbox v-model="filters.active_only" @change="handleSearch">仅看未闭环</el-checkbox>
          <el-checkbox v-model="filters.overdue_only" @change="handleSearch">仅看已超期</el-checkbox>
        </div>
      </div>

      <el-alert v-if="errorMsg" :title="errorMsg" type="error" show-icon style="margin-bottom: 12px" />

      <el-table
        v-loading="loading"
        :data="rows"
        size="small"
        row-key="ticket_no"
        data-testid="alert-center-table"
      >
        <el-table-column label="风险等级与 SLA" width="240">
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
        <el-table-column label="工单 / 规则" width="210">
          <template #default="{ row }">
            <div class="cell-stack">
              <strong class="aj-mono">{{ row.ticket_no }}</strong>
              <span class="aj-section-sub">{{ row.rule_code }} · {{ row.dept_name }}</span>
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
        <el-table-column label="状态" width="140" align="center">
          <template #default="{ row }">
            <StatusBadge
              :status="statusToBadge(row.ticket_status)"
              :label="formatAlertStatusLabel(row.ticket_status)"
            />
          </template>
        </el-table-column>
        <el-table-column label="操作" width="136" fixed="right" align="right">
          <template #default="{ row }">
            <el-button
              type="primary"
              size="small"
              :data-testid="`alert-center-open-${row.ticket_no}`"
              @click="openDrawer(row)"
            >
              督办 / 双签
            </el-button>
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
.filter-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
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

.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
