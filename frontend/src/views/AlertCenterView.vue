<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Monitor, Refresh, Search } from '@element-plus/icons-vue'
import {
  alertStatusTagType,
  formatAlertStatusLabel,
  listAlerts,
  type AlertSeverity,
  type AlertTicketItem,
  type AlertTicketStatus,
} from '@/api/alerts'
import AlertSuperviseDrawer from '@/components/AlertSuperviseDrawer.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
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
  <div class="alert-center-page" data-testid="alert-center-page">
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-003</span>
          <span class="rule-badge">红灯当日闭环 · RULE-001 防自审 · CHK-021/011 合规双签</span>
        </div>
        <h2 class="page-title">红黄蓝异常工单督办与整改双签中心</h2>
        <p class="page-subtitle">
          当前账号（{{ authStore.user?.name }} · {{ authStore.user?.dept_name }}）按数据隔离域实时查看与闭环名下异常工单。
        </p>
      </div>
      <div class="hero-actions">
        <el-button
          plain
          type="primary"
          :icon="Monitor"
          @click="router.push('/h5/alert-supervise')"
        >
          企微 H5 移动督办
        </el-button>
        <el-button type="primary" :icon="Refresh" :loading="loading" @click="fetchAlerts">
          刷新
        </el-button>
      </div>
    </section>

    <el-card shadow="never" class="panel-card">
      <div class="filter-bar">
        <el-select
          v-model="filters.severity"
          placeholder="全部红黄蓝"
          clearable
          style="width: 135px"
          @change="handleSearch"
        >
          <el-option label="红灯 (HIGH)" value="HIGH" />
          <el-option label="黄灯 (MEDIUM)" value="MEDIUM" />
          <el-option label="蓝灯 (LOW)" value="LOW" />
        </el-select>
        <el-select
          v-model="filters.status"
          placeholder="全部工单状态"
          clearable
          style="width: 155px"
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

      <el-alert v-if="errorMsg" :title="errorMsg" type="error" show-icon style="margin-bottom: 10px" />

      <el-table
        v-loading="loading"
        :data="rows"
        border
        stripe
        size="small"
        row-key="ticket_no"
        data-testid="alert-center-table"
      >
        <el-table-column label="级别与 SLA" width="240">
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
              <strong class="mono">{{ row.ticket_no }}</strong>
              <span class="sub-line">{{ row.rule_code }} · {{ row.dept_name }}</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="异常摘要" min-width="260">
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
        <el-table-column label="状态" width="145" align="center">
          <template #default="{ row }">
            <el-tag :type="alertStatusTagType(row.ticket_status)" effect="dark" size="small">
              {{ formatAlertStatusLabel(row.ticket_status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button
              link
              type="primary"
              size="small"
              :data-testid="`alert-center-open-${row.ticket_no}`"
              @click="openDrawer(row)"
            >
              督办 / 整改双签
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
    </el-card>

    <AlertSuperviseDrawer
      v-model="drawerVisible"
      :ticket-no="activeTicketNo"
      :initial-ticket="activeInitialTicket"
      @updated="fetchAlerts"
    />
  </div>
</template>

<style scoped>
.alert-center-page {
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
  background: linear-gradient(135deg, #ffffff 0%, #fef2f2 100%);
  border: 1px solid #fecaca;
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
  color: #b91c1c;
  background: #fee2e2;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  font-weight: 600;
  color: #991b1b;
  background: #fff1f2;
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
  gap: 8px;
}

.panel-card {
  border-radius: 10px;
  border-color: #e2e8f0;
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

.sub-line {
  font-size: 12px;
  color: #64748b;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
  margin-top: 12px;
}
</style>
