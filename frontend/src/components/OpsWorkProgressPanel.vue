<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  Close,
  Delete,
  Edit,
  Plus,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  extractProgressReasonTooShortError,
  listWorkProgress,
  operateTeamProgressOrKnowledge,
  type ProgressChannelCode,
  type ProgressPeriodType,
  type TaskCompletionStatus,
  type WorkProgressListSummary,
  type WorkProgressRecordItem,
  type WorkProgressStatus,
  type WorkProgressTaskInput,
} from '@/api/opsInsightProgress'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const CHANNELS: { code: ProgressChannelCode; label: string }[] = [
  { code: 'ALL_CHANNELS', label: '全渠道汇总' },
  { code: 'DOUYIN', label: '抖音渠道' },
  { code: 'TMALL', label: '天猫渠道' },
  { code: 'WECHAT_VIDEO', label: '视频号渠道' },
  { code: 'XIAOHONGSHU', label: '小红书渠道' },
]

const PERIOD_SEG_OPTIONS: AjSegmentedOption[] = [
  { value: 'WEEKLY', label: '周报 (WEEKLY)' },
  { value: 'MONTHLY', label: '月报 (MONTHLY)' },
  { value: '', label: '全部' },
]

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const records = ref<WorkProgressRecordItem[]>([])
const total = ref<number>(0)
const minReasonLen = ref<number>(10)
const summary = ref<WorkProgressListSummary>({
  total_reports: 0,
  submitted_cnt: 0,
  abnormal_unexplained_cnt: 0,
  draft_cnt: 0,
  avg_completion_rate: '0.00',
})

const filters = reactive({
  period_type: 'WEEKLY' as '' | ProgressPeriodType,
  channel_code: '' as '' | ProgressChannelCode,
  status: '' as '' | WorkProgressStatus,
  keyword: '',
  page: 1,
  page_size: 20,
})

const patrolling = ref<boolean>(false)
const lastChk013Tickets = ref<string[]>([])
const lastPatrolMsg = ref<string>('')

// 进度汇报编辑抽屉
const drawerVisible = ref<boolean>(false)
const submitting = ref<boolean>(false)
const editorDirty = ref<boolean>(false)
const err42219 = ref<string>('')
const generalError = ref<string>('')

interface TaskRowDraft {
  task_id: string | null
  task_title: string
  completion_status: TaskCompletionStatus
  result_summary: string
  unfinished_reason: string
  expected_finish_date: string
  next_action_plan: string
}

const editorForm = reactive({
  record_id: null as number | null,
  period_type: 'WEEKLY' as ProgressPeriodType,
  period_code: '2026-W52',
  channel_code: 'DOUYIN' as ProgressChannelCode,
  title: '',
  content_markdown: '',
  strict_validate_reason: false,
  version: null as number | null,
  tasks: [
    {
      task_id: null,
      task_title: '',
      completion_status: 'COMPLETED' as TaskCompletionStatus,
      result_summary: '',
      unfinished_reason: '',
      expected_finish_date: '',
      next_action_plan: '',
    },
  ] as TaskRowDraft[],
})

const progressUnsavedGuard = useUnsavedGuard({
  formKey: 'page012:work-progress-editor',
  label: '渠道周/月工作进度结果汇报草稿',
  isDirty: () => drawerVisible.value && editorDirty.value,
  getDraftPayload: () => ({
    record_id: editorForm.record_id,
    period_type: editorForm.period_type,
    period_code: editorForm.period_code,
    title: editorForm.title,
    tasks: editorForm.tasks,
  }),
})

// 0 成本字段台账列
const tableColumns: SmartBizTableColumn[] = [
  { prop: 'period_code', label: '周期 / 渠道', width: 175, fixed: 'left', slotName: 'periodCol' },
  { prop: 'title', label: '汇报标题与责任人', minWidth: 225, slotName: 'titleCol' },
  { prop: 'completion_rate', label: '完成率', width: 120, align: 'right', slotName: 'rateCol' },
  { prop: 'status', label: '汇报状态 / CHK-013', width: 220, align: 'center', slotName: 'statusCol' },
  { prop: 'updated_at', label: '更新时间', width: 165 },
  { prop: 'actions', label: '操作', width: 115, fixed: 'right', slotName: 'rowActions' },
]

const tableRows = computed<Record<string, unknown>[]>(
  () => records.value as unknown as Record<string, unknown>[],
)

function asRecordRow(row: Record<string, unknown>): WorkProgressRecordItem {
  return row as unknown as WorkProgressRecordItem
}

/** 严格匹配后端非空白字符计数规则 (CHK-013) */
function countNonWhitespaceChars(text: string): number {
  return text.replace(/\s+/g, '').length
}

function isTaskReasonInvalid(task: TaskRowDraft): boolean {
  if (task.completion_status === 'COMPLETED') {
    return false
  }
  return countNonWhitespaceChars(task.unfinished_reason) < minReasonLen.value
}

const hasShortUnfinishedReason = computed<boolean>(() =>
  editorForm.tasks.some((t) => isTaskReasonInvalid(t)),
)

function statusBadgeType(s: WorkProgressStatus): BadgeStatus {
  if (s === 'ABNORMAL_UNEXPLAINED') {
    return 'danger'
  }
  if (s === 'SUBMITTED' || s === 'PUBLISHED') {
    return 'success'
  }
  return 'muted'
}

function statusLabel(s: WorkProgressStatus): string {
  if (s === 'ABNORMAL_UNEXPLAINED') {
    return '未完成缺原因(CHK-013)'
  }
  if (s === 'SUBMITTED') {
    return '已按期合规提交'
  }
  if (s === 'PUBLISHED') {
    return '已发布'
  }
  return '草稿'
}

async function fetchProgressList(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await listWorkProgress({
      period_type: filters.period_type || undefined,
      channel_code: filters.channel_code || undefined,
      status: filters.status || undefined,
      keyword: filters.keyword || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    records.value = res.records
    total.value = res.total
    minReasonLen.value = res.min_reason_len || 10
    summary.value = res.summary
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载周/月工作进度汇报列表失败'
  } finally {
    loadingList.value = false
  }
}

function openCreateDrawer(): void {
  err42219.value = ''
  generalError.value = ''
  editorDirty.value = false
  editorForm.record_id = null
  editorForm.period_type = (filters.period_type || 'WEEKLY') as ProgressPeriodType
  editorForm.period_code = editorForm.period_type === 'MONTHLY' ? '2026-12' : '2026-W52'
  editorForm.channel_code = (filters.channel_code || 'DOUYIN') as ProgressChannelCode
  editorForm.title = ''
  editorForm.content_markdown = ''
  editorForm.strict_validate_reason = false
  editorForm.version = null
  editorForm.tasks = [
    {
      task_id: null,
      task_title: '',
      completion_status: 'UNFINISHED',
      result_summary: '',
      unfinished_reason: '',
      expected_finish_date: '',
      next_action_plan: '',
    },
  ]
  drawerVisible.value = true
}

function openEditDrawer(row: WorkProgressRecordItem): void {
  err42219.value = ''
  generalError.value = ''
  editorDirty.value = false
  editorForm.record_id = row.record_id
  editorForm.period_type = row.period_type
  editorForm.period_code = row.period_code
  editorForm.channel_code = row.channel_code
  editorForm.title = row.title
  editorForm.content_markdown = row.content_markdown
  editorForm.strict_validate_reason = false
  editorForm.version = row.version
  editorForm.tasks =
    row.tasks.length > 0
      ? row.tasks.map((t) => ({
          task_id: t.task_id,
          task_title: t.task_title,
          completion_status: t.completion_status,
          result_summary: t.result_summary,
          unfinished_reason: t.unfinished_reason,
          expected_finish_date: t.expected_finish_date ?? '',
          next_action_plan: t.next_action_plan,
        }))
      : [
          {
            task_id: null,
            task_title: '',
            completion_status: 'COMPLETED',
            result_summary: '',
            unfinished_reason: '',
            expected_finish_date: '',
            next_action_plan: '',
          },
        ]
  drawerVisible.value = true
}

function addTaskRow(): void {
  editorForm.tasks.push({
    task_id: null,
    task_title: '',
    completion_status: 'IN_PROGRESS',
    result_summary: '',
    unfinished_reason: '',
    expected_finish_date: '',
    next_action_plan: '',
  })
  editorDirty.value = true
}

function removeTaskRow(idx: number): void {
  if (editorForm.tasks.length <= 1) {
    return
  }
  editorForm.tasks.splice(idx, 1)
  editorDirty.value = true
}

async function handleSubmitProgress(action: 'SAVE_DRAFT' | 'SUBMIT'): Promise<void> {
  err42219.value = ''
  generalError.value = ''
  const validTasks: WorkProgressTaskInput[] = editorForm.tasks
    .filter((t) => t.task_title.trim())
    .map((t) => ({
      task_id: t.task_id || undefined,
      task_title: t.task_title.trim(),
      completion_status: t.completion_status,
      result_summary: t.result_summary.trim(),
      unfinished_reason: t.unfinished_reason.trim(),
      expected_finish_date: t.expected_finish_date.trim() || null,
      next_action_plan: t.next_action_plan.trim(),
    }))

  if (!editorForm.title.trim() || validTasks.length === 0) {
    generalError.value = '请填写汇报标题并至少录入 1 条工作计划项'
    return
  }

  submitting.value = true
  try {
    const res = await operateTeamProgressOrKnowledge(
      {
        domain: 'WORK_PROGRESS',
        action,
        record_id: editorForm.record_id,
        period_type: editorForm.period_type,
        period_code: editorForm.period_code.trim(),
        channel_code: editorForm.channel_code,
        title: editorForm.title.trim(),
        tasks: validTasks,
        content_markdown: editorForm.content_markdown.trim(),
        strict_validate_reason: editorForm.strict_validate_reason,
        version: editorForm.version,
      },
      {
        onConflictResolved: (resolved) => {
          lastChk013Tickets.value = resolved.generated_tickets ?? []
          editorDirty.value = false
          progressUnsavedGuard.clearSavedDraft()
          drawerVisible.value = false
          void fetchProgressList()
        },
        onConflictAdopted: (_snap, newVer) => {
          editorForm.version = newVer
          editorDirty.value = false
          progressUnsavedGuard.clearSavedDraft()
        },
      },
    )
    editorDirty.value = false
    progressUnsavedGuard.clearSavedDraft()
    drawerVisible.value = false
    if (res.generated_tickets.length > 0) {
      lastChk013Tickets.value = res.generated_tickets
      lastPatrolMsg.value = `提交完成但存在 ${res.unexplained_unfinished_cnt} 项未完成计划说明不足 ${res.min_reason_len} 字，已生成 CHK-013 黄灯推运营主管+总经理`
      ElMessage.warning(lastPatrolMsg.value)
    } else {
      ElMessage.success(action === 'SAVE_DRAFT' ? '进度汇报草稿已保存' : '工作进度结果汇报已合规提交')
    }
    await fetchProgressList()
  } catch (err: unknown) {
    const errShort = extractProgressReasonTooShortError(err)
    if (errShort) {
      err42219.value = errShort
      return
    }
    generalError.value = err instanceof Error ? err.message : '提交工作进度汇报失败'
  } finally {
    submitting.value = false
  }
}

async function handleRunChk013Patrol(): Promise<void> {
  patrolling.value = true
  lastChk013Tickets.value = []
  lastPatrolMsg.value = ''
  try {
    const res = await operateTeamProgressOrKnowledge({
      domain: 'WORK_PROGRESS',
      action: 'PATROL_CHECK',
      period_type: (filters.period_type || 'WEEKLY') as ProgressPeriodType,
      channel_code: filters.channel_code || undefined,
    })
    lastChk013Tickets.value = res.generated_tickets ?? []
    if (lastChk013Tickets.value.length > 0) {
      lastPatrolMsg.value = `截止点巡检捕获 ${lastChk013Tickets.value.length} 条未完成缺原因记录，已派发 CHK-013 黄灯工单至运营主管+总经理`
      ElMessage.warning(lastPatrolMsg.value)
    } else {
      lastPatrolMsg.value = `截止点巡检通过：全部未完成项原因说明均不少于 ${res.min_reason_len} 字`
      ElMessage.success(lastPatrolMsg.value)
    }
    await fetchProgressList()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行 CHK-013 未说明巡检失败')
  } finally {
    patrolling.value = false
  }
}

onMounted(() => {
  void fetchProgressList()
})

defineExpose({
  editorForm,
  records,
  minReasonLen,
  fetchProgressList,
  openCreateDrawer,
  openEditDrawer,
  handleSubmitProgress,
  handleRunChk013Patrol,
})
</script>

<template>
  <div class="work-progress-panel" data-testid="ops-work-progress-panel">
    <!-- 4-Card KPI 概览 -->
    <section class="aj-kpi-grid" aria-label="周月工作进度汇报指标">
      <AjKpiCard
        variant="hero"
        label="累计进度汇报"
        :value="summary.total_reports"
        unit="份"
        :delta="`草稿 ${summary.draft_cnt} 份 · CHK-013 自动督办`"
        delta-tone="champagne"
        :spark-data="[4, 6, 5, 8, 7, Math.max(1, summary.total_reports)]"
      />
      <AjKpiCard
        label="平均任务完成率"
        :value="`${summary.avg_completion_rate}%`"
        :ring-percent="Number(summary.avg_completion_rate) || 0"
        ring-color="#00A67E"
        :delta="`合规提交 ${summary.submitted_cnt} 份`"
        delta-tone="up"
      />
      <AjKpiCard
        label="未说明异常 (CHK-013)"
        :value="summary.abnormal_unexplained_cnt"
        unit="份"
        dot-tone="danger"
        :pulse="summary.abnormal_unexplained_cnt > 0"
        delta="推送运营主管 + 总经理"
        :delta-tone="summary.abnormal_unexplained_cnt > 0 ? 'down' : 'up'"
      />
      <AjKpiCard
        label="未完成原因门槛"
        :value="`≥ ${minReasonLen}`"
        unit="字"
        dot-tone="warning"
        delta="少于门槛自动标红警告"
        delta-tone="neutral"
        test-id="min-reason-len-tag"
      />
    </section>

    <section class="aj-panel table-wrap-stack">
      <div class="toolbar-row">
        <div class="filter-group">
          <AjSegmented
            v-model="filters.period_type"
            :options="PERIOD_SEG_OPTIONS"
            size="sm"
            aria-label="汇报周期切换"
            data-testid="progress-period-switcher"
            @change="fetchProgressList"
          />

          <el-select
            v-model="filters.channel_code"
            size="small"
            clearable
            placeholder="全部渠道"
            style="width: 135px"
            @change="fetchProgressList"
          >
            <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
          </el-select>

          <el-input
            v-model="filters.keyword"
            size="small"
            clearable
            placeholder="搜索标题或周期编号"
            style="width: 185px"
            @keyup.enter="fetchProgressList"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-button size="small" plain :icon="Refresh" :loading="loadingList" @click="fetchProgressList">
            刷新
          </el-button>
        </div>

        <div class="btn-group">
          <el-button
            v-perm="'ops:knowledge:write'"
            size="small"
            plain
            :icon="WarningFilled"
            :loading="patrolling"
            data-testid="run-chk013-patrol-btn"
            @click="handleRunChk013Patrol"
          >
            执行截止点未说明巡检 (CHK-013)
          </el-button>
          <el-button
            v-perm="'ops:knowledge:write'"
            size="small"
            type="primary"
            :icon="Plus"
            data-testid="open-progress-create-btn"
            @click="openCreateDrawer"
          >
            填报周/月工作进度
          </el-button>
        </div>
      </div>

      <div v-if="lastPatrolMsg" class="patrol-banner" data-testid="chk013-patrol-banner">
        <strong>{{ lastPatrolMsg }}</strong>
        <StatusBadge
          v-for="tno in lastChk013Tickets"
          :key="tno"
          status="warning"
          :label="`CHK-013 · ${tno}`"
          data-testid="chk013-ticket-badge"
        />
      </div>

      <el-alert v-if="listError" :title="listError" type="error" show-icon />

      <!-- 工作进度汇报台账表 -->
      <SmartBizTable
        :data="tableRows"
        :columns="tableColumns"
        :loading="loadingList"
        density="compact"
        row-key="record_id"
        data-testid="work-progress-table"
      >
        <template #periodCol="{ row }">
          <div class="cell-stack">
            <strong class="aj-num">{{ asRecordRow(row).period_code }}</strong>
            <div class="period-meta">
              <AjChannelChip :channel="asRecordRow(row).channel_code" size="sm" />
              <span class="sub-line">{{ asRecordRow(row).period_type }}</span>
            </div>
          </div>
        </template>

        <template #titleCol="{ row }">
          <div class="cell-stack">
            <strong>{{ asRecordRow(row).title }}</strong>
            <span class="sub-line">
              填报人：{{ asRecordRow(row).owner_name }} · {{ asRecordRow(row).record_code }} · v{{ asRecordRow(row).version }}
            </span>
          </div>
        </template>

        <template #rateCol="{ row }">
          <div class="cell-stack align-right">
            <strong class="aj-num">{{ asRecordRow(row).completion_rate }}%</strong>
            <span class="sub-line aj-num">
              {{ asRecordRow(row).completed_tasks_cnt }} / {{ asRecordRow(row).total_tasks_cnt }} 项
            </span>
          </div>
        </template>

        <template #statusCol="{ row }">
          <div class="status-cell">
            <StatusBadge
              :status="statusBadgeType(asRecordRow(row).status)"
              :label="statusLabel(asRecordRow(row).status)"
              :pulse="asRecordRow(row).status === 'ABNORMAL_UNEXPLAINED'"
              :data-testid="`progress-status-${asRecordRow(row).record_id}`"
            />
            <StatusBadge
              v-if="asRecordRow(row).chk013_ticket_no"
              status="warning"
              :label="asRecordRow(row).chk013_ticket_no || ''"
              :data-testid="`row-chk013-ticket-${asRecordRow(row).record_id}`"
            />
          </div>
        </template>

        <template #rowActions="{ row }">
          <el-button
            v-perm="'ops:knowledge:write'"
            link
            type="primary"
            size="small"
            :icon="Edit"
            :data-testid="`edit-progress-btn-${asRecordRow(row).record_id}`"
            @click="openEditDrawer(asRecordRow(row))"
          >
            编辑 / 补说明
          </el-button>
        </template>
      </SmartBizTable>

      <div v-if="total > filters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.page_size"
          :total="total"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @change="fetchProgressList"
        />
      </div>
    </section>

    <!-- 周/月工作进度填报抽屉 -->
    <el-drawer
      v-model="drawerVisible"
      :title="editorForm.record_id ? `编辑工作进度汇报 #${editorForm.record_id} (v${editorForm.version})` : '新建渠道周/月工作进度结果汇报 (API-029)'"
      size="620px"
      data-testid="work-progress-drawer"
    >
      <div v-if="err42219" class="error-banner-red" data-testid="progress-42219-banner">
        <strong>42219 未完成原因说明不足 {{ minReasonLen }} 字：</strong>{{ err42219 }}
      </div>
      <el-alert
        v-if="generalError"
        :title="generalError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />

      <el-form label-position="top" size="small">
        <div class="three-col">
          <el-form-item label="汇报周期类型" required>
            <el-select v-model="editorForm.period_type" style="width: 100%" @change="editorDirty = true">
              <el-option label="周报 (WEEKLY)" value="WEEKLY" />
              <el-option label="月报 (MONTHLY)" value="MONTHLY" />
            </el-select>
          </el-form-item>
          <el-form-item label="周期编号" required>
            <el-input v-model="editorForm.period_code" placeholder="2026-W52" @input="editorDirty = true" />
          </el-form-item>
          <el-form-item label="归属渠道" required>
            <el-select v-model="editorForm.channel_code" style="width: 100%" @change="editorDirty = true">
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="汇报标题" required>
          <el-input
            v-model="editorForm.title"
            placeholder="例如：2026-W52 抖音渠道冬季大衣测款与上新进度汇报"
            data-testid="progress-title-input"
            @input="editorDirty = true"
          />
        </el-form-item>

        <div v-if="hasShortUnfinishedReason" class="warn-banner" data-testid="short-reason-live-warning">
          检测到存在未完成计划项的原因说明少于 {{ minReasonLen }} 个有效字：直接提交将触发 <strong>CHK-013 黄灯预警</strong> 推送至运营主管与总经理！
        </div>

        <div v-for="(task, idx) in editorForm.tasks" :key="idx" class="task-card">
          <div class="task-card-head">
            <strong>计划项 #{{ idx + 1 }}</strong>
            <el-button
              v-if="editorForm.tasks.length > 1"
              :icon="Delete"
              circle
              plain
              type="danger"
              size="small"
              @click="removeTaskRow(idx)"
            />
          </div>

          <div class="two-col">
            <el-input
              v-model="task.task_title"
              size="small"
              placeholder="工作计划项标题"
              :data-testid="`task-title-input-${idx}`"
              @input="editorDirty = true"
            />
            <el-select
              v-model="task.completion_status"
              size="small"
              :data-testid="`task-status-select-${idx}`"
              @change="editorDirty = true"
            >
              <el-option label="已完成 (COMPLETED)" value="COMPLETED" />
              <el-option label="进行中 (IN_PROGRESS)" value="IN_PROGRESS" />
              <el-option label="未完成 (UNFINISHED)" value="UNFINISHED" />
              <el-option label="延期 (DELAYED)" value="DELAYED" />
            </el-select>
          </div>

          <el-input
            v-model="task.result_summary"
            size="small"
            placeholder="结果交付摘要"
            @input="editorDirty = true"
          />

          <div v-if="task.completion_status !== 'COMPLETED'" class="reason-box">
            <div class="reason-head">
              <span>未完成 / 延期原因说明（须 ≥ {{ minReasonLen }} 个有效字）</span>
              <span
                class="char-counter aj-num"
                :class="isTaskReasonInvalid(task) ? 'is-short' : 'is-valid'"
                :data-testid="`task-reason-counter-${idx}`"
              >
                当前 {{ countNonWhitespaceChars(task.unfinished_reason) }}/{{ minReasonLen }} 字
                {{ isTaskReasonInvalid(task) ? '（未达标·触CHK-013）' : '（已达标）' }}
              </span>
            </div>
            <el-input
              v-model="task.unfinished_reason"
              type="textarea"
              :rows="2"
              size="small"
              placeholder="请如实填写阻塞原因、责任上游与预计补完时间（≥10字）"
              :data-testid="`task-reason-input-${idx}`"
              @input="editorDirty = true"
            />
            <div class="two-col">
              <el-input
                v-model="task.expected_finish_date"
                size="small"
                placeholder="预计补完日期 (如 2026-12-28)"
                @input="editorDirty = true"
              />
              <el-input
                v-model="task.next_action_plan"
                size="small"
                placeholder="下一步补救动作"
                @input="editorDirty = true"
              />
            </div>
          </div>
        </div>

        <el-button size="small" plain :icon="Plus" @click="addTaskRow">新增工作计划项</el-button>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="drawerVisible = false">取消</el-button>
          <el-button
            plain
            :loading="submitting"
            data-testid="save-progress-draft-btn"
            @click="handleSubmitProgress('SAVE_DRAFT')"
          >
            暂存草稿
          </el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="submitting"
            data-testid="submit-progress-btn"
            @click="handleSubmitProgress('SUBMIT')"
          >
            正式提交汇报
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.work-progress-panel,
.table-wrap-stack {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}

.toolbar-row,
.task-card-head,
.reason-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-group,
.btn-group,
.period-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.patrol-banner,
.warn-banner {
  padding: 10px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  color: var(--aj-sun-ink);
  font-size: 12.5px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.error-banner-red {
  padding: 10px 14px;
  margin-bottom: 10px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink);
  font-size: 12.5px;
}

.cell-stack,
.status-cell,
.reason-box {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.status-cell {
  align-items: center;
}

.align-right {
  align-items: flex-end;
}

.task-card {
  padding: 12px 14px;
  margin-bottom: 10px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.reason-head {
  font-size: 12px;
  color: var(--aj-ink-2);
}

.char-counter.is-short {
  color: var(--aj-risk-high-ink);
  font-weight: 700;
}

.char-counter.is-valid {
  color: var(--aj-emerald-ink);
  font-weight: 700;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.three-col {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
