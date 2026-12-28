<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, Delete, Plus, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  extractItemCheckReasons,
  extractPausedSpuBlockError,
  getLiveScheduleDetail,
  listLiveSchedules,
  submitOrAuditLiveSchedule,
  type LiveChannelCode,
  type LiveScheduleItemDetail,
  type LiveScheduleItemInput,
  type LiveScheduleSessionDetail,
  type LiveScheduleSessionSummary,
  type LiveScheduleSubmitAuditResponse,
  type PausedSpuBlockDetail,
} from '@/api/liveSchedules'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

interface EditableScheduleRow {
  spu_code: string
  live_planned_price: string
  planned_stock_qty: number | null
  handcard_selling_points: string
  supplier_weekly_capacity: number | null
  version: number | null
}

const authStore = useAuthStore()
const canSubmitLive = computed<boolean>(() => authStore.hasPerm('product:live:submit'))
const canAuditLive = computed<boolean>(() => authStore.hasPerm('product:live:audit'))

// 场次列表状态
const loadingSessions = ref<boolean>(false)
const listError = ref<string>('')
const sessions = ref<LiveScheduleSessionSummary[]>([])
const total = ref<number>(0)

const filters = reactive({
  keyword: '',
  channel_code: '',
  page: 1,
  page_size: 20,
})

const channelSegOptions: AjSegmentedOption[] = [
  { value: '', label: '全部渠道' },
  { value: 'DOUYIN', label: '抖音直播' },
  { value: 'WECHAT_VIDEO', label: '视频号直播' },
  { value: 'TMALL', label: '天猫直播' },
  { value: 'XIAOHONGSHU', label: '小红书直播' },
]

// 当前选中场次详情矩阵
const selectedScheduleCode = ref<string>('')
const loadingDetail = ref<boolean>(false)
const detail = ref<LiveScheduleSessionDetail | null>(null)
const detailError = ref<string>('')

// 审核/巡检结果
const auditing = ref<boolean>(false)
const patrolling = ref<boolean>(false)
const allowLateOverride = ref<boolean>(false)
const lastAuditResponse = ref<LiveScheduleSubmitAuditResponse | null>(null)

// 提报/补齐抽屉 (SUBMIT_CHECK)
const submitDrawerVisible = ref<boolean>(false)
const submitting = ref<boolean>(false)
const submitDirty = ref<boolean>(false)
const submitError = ref<string>('')
const pausedBlockError = ref<PausedSpuBlockDetail | null>(null)

const submitForm = reactive({
  schedule_code: '',
  channel_code: 'DOUYIN' as LiveChannelCode,
  live_start_at: '',
  submit_deadline: '',
  operator_note: '',
  items: [] as EditableScheduleRow[],
})

const unsavedGuard = useUnsavedGuard({
  formKey: 'page005:live-schedule-submit',
  label: '直播排期商品资料草稿',
  isDirty: () => submitDrawerVisible.value && submitDirty.value,
  getDraftPayload: () => ({
    schedule_code: submitForm.schedule_code,
    channel_code: submitForm.channel_code,
    live_start_at: submitForm.live_start_at,
    submit_deadline: submitForm.submit_deadline,
    operator_note: submitForm.operator_note,
    items: submitForm.items,
  }),
})

// 严格白名单列（<=8列；0 采购成本、0 结算条款）
const matrixColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品', minWidth: 210, fixed: 'left', slotName: 'spuInfo' },
  { prop: 'channel_code', label: '渠道', width: 92, align: 'center', slotName: 'channelCol' },
  { prop: 'live_planned_price', label: '直播价 vs 底价', minWidth: 168, slotName: 'priceCheck' },
  { prop: 'field_completion_rate', label: '资料完整度', width: 138, slotName: 'completion' },
  { prop: 'planned_stock_qty', label: '计划库存 / 可售', minWidth: 132, slotName: 'stockCheck' },
  { prop: 'supplier_weekly_capacity', label: '供应商周产能', minWidth: 158, slotName: 'capacity' },
  { prop: 'audit_status', label: '准入状态', width: 118, align: 'center', slotName: 'auditStatus' },
  {
    prop: 'consistency_check_json',
    label: 'AI 预检与 CHK-054 退回项',
    minWidth: 225,
    slotName: 'checkDetails',
  },
]

const headerSubtitle = computed<string>(() => {
  if (detail.value) {
    const startText = detail.value.live_start_at.slice(5, 16).replace('T', ' ')
    return `${startText} ${channelLabel(detail.value.channel_code)} (${detail.value.schedule_code})：${detail.value.approved_count} 款已准入，${detail.value.returned_count} 款缺项退回补齐，${detail.value.filling_count} 款填报中`
  }
  return '逐款核对必填完整度、价格台账底线、可售库存与供应商周产能同步；暂停推广款 42211 硬拦截'
})

// 单行白色就绪度汇总条数据
const readinessCompletionRate = computed<number>(() => detail.value?.completion_rate ?? 0)
const readinessCapacitySyncedRatio = computed<number>(() => {
  const items = detail.value?.items ?? []
  if (items.length === 0) {
    return 0
  }
  const synced = items.filter((it) => isCapacitySyncedForItem(it)).length
  return Math.round((synced / items.length) * 100)
})
const readinessCapacityTotal = computed<number>(() => {
  const items = detail.value?.items ?? []
  return items.reduce((acc, it) => acc + (Number(it.supplier_weekly_capacity ?? 0) || 0), 0)
})
const readinessDeadlineLabel = computed<string>(() => {
  if (!detail.value?.submit_deadline) {
    return '待选场次'
  }
  return detail.value.submit_deadline.slice(5, 16).replace('T', ' ')
})

function createDefaultItemRow(): EditableScheduleRow {
  return {
    spu_code: '',
    live_planned_price: '',
    planned_stock_qty: null,
    handcard_selling_points: '',
    supplier_weekly_capacity: null,
    version: null,
  }
}

function markDirty(): void {
  submitDirty.value = true
}

function channelLabel(code: string): string {
  const map: Record<string, string> = {
    DOUYIN: '抖音直播',
    TMALL: '天猫直播',
    WECHAT_VIDEO: '视频号直播',
    XIAOHONGSHU: '小红书直播',
  }
  return map[code] ?? code
}

function auditBadgeStatus(status: string): BadgeStatus {
  if (status === 'APPROVED_FOR_LIVE') {
    return 'success'
  }
  if (status === 'RETURNED_FIX') {
    return 'danger'
  }
  if (status === 'FILLING') {
    return 'warning'
  }
  return 'muted'
}

function auditStatusLabel(status: string): string {
  if (status === 'APPROVED_FOR_LIVE') {
    return '准入通过'
  }
  if (status === 'RETURNED_FIX') {
    return '退回补齐'
  }
  if (status === 'FILLING') {
    return '填报中'
  }
  return status
}

function getEffectiveFloorPrice(item: LiveScheduleItemDetail): string | null {
  if (item.welfare_active && item.welfare_price_min) {
    return item.welfare_price_min
  }
  return item.promo_floor_price_min ?? item.daily_sell_price_min ?? null
}

function isBelowFloorPrice(item: LiveScheduleItemDetail): boolean {
  const floor = getEffectiveFloorPrice(item)
  if (!floor || !item.live_planned_price) {
    return false
  }
  const planned = Number(item.live_planned_price)
  const floorNum = Number(floor)
  return Number.isFinite(planned) && Number.isFinite(floorNum) && planned < floorNum
}

function completionBarTone(rate: number): string {
  if (rate >= 100) {
    return 'is-emerald'
  }
  if (rate >= 60) {
    return 'is-sun'
  }
  return 'is-danger'
}

function isCapacitySyncedForItem(item: LiveScheduleItemDetail): boolean {
  if (
    lastAuditResponse.value?.synced_supplier_capacities.some(
      (syncItem) => syncItem.spu_code === item.spu_code,
    )
  ) {
    return true
  }
  const check = item.consistency_check_json
  if (check && typeof check === 'object' && check.supplier_capacity_synced === true) {
    return true
  }
  return Boolean(
    item.supplier_code &&
      item.supplier_weekly_capacity !== null &&
      item.supplier_weekly_capacity >= 0,
  )
}

function handleChannelFilterChange(val: string | number): void {
  filters.channel_code = String(val)
  filters.page = 1
  void fetchSessions()
}

async function fetchSessions(): Promise<void> {
  loadingSessions.value = true
  listError.value = ''
  try {
    const res = await listLiveSchedules({
      keyword: filters.keyword || undefined,
      channel_code: filters.channel_code || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    sessions.value = res.records
    total.value = res.total
    if (res.records.length > 0 && !selectedScheduleCode.value) {
      const firstCode = res.records[0]?.schedule_code
      if (firstCode) {
        await selectSession(firstCode)
      }
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载直播排期场次失败'
  } finally {
    loadingSessions.value = false
  }
}

async function selectSession(scheduleCode: string): Promise<void> {
  selectedScheduleCode.value = scheduleCode
  loadingDetail.value = true
  detailError.value = ''
  try {
    detail.value = await getLiveScheduleDetail(scheduleCode)
  } catch (err: unknown) {
    detail.value = null
    detailError.value = err instanceof Error ? err.message : '加载排期明细失败'
  } finally {
    loadingDetail.value = false
  }
}

function openSubmitDrawer(prefillFromDetail = false): void {
  submitError.value = ''
  pausedBlockError.value = null
  submitDirty.value = false

  if (prefillFromDetail && detail.value) {
    submitForm.schedule_code = detail.value.schedule_code
    submitForm.channel_code = (detail.value.channel_code as LiveChannelCode) || 'DOUYIN'
    submitForm.live_start_at = detail.value.live_start_at
    submitForm.submit_deadline = detail.value.submit_deadline
    submitForm.operator_note = ''
    submitForm.items =
      detail.value.items.length > 0
        ? detail.value.items.map((item) => ({
            spu_code: item.spu_code,
            live_planned_price: item.live_planned_price ?? '',
            planned_stock_qty: item.planned_stock_qty,
            handcard_selling_points: item.handcard_selling_points ?? '',
            supplier_weekly_capacity: item.supplier_weekly_capacity,
            version: item.version,
          }))
        : [createDefaultItemRow()]
  } else {
    submitForm.schedule_code = ''
    submitForm.channel_code = 'DOUYIN'
    submitForm.live_start_at = ''
    submitForm.submit_deadline = ''
    submitForm.operator_note = ''
    submitForm.items = [createDefaultItemRow()]
  }

  submitDrawerVisible.value = true
}

function addSubmitRow(): void {
  submitForm.items.push(createDefaultItemRow())
  markDirty()
}

function removeSubmitRow(idx: number): void {
  if (submitForm.items.length > 1) {
    submitForm.items.splice(idx, 1)
    markDirty()
  }
}

async function handleSubmitCheck(): Promise<void> {
  submitError.value = ''
  pausedBlockError.value = null

  if (!submitForm.schedule_code.trim()) {
    submitError.value = '请填写直播场次编码 (schedule_code)'
    return
  }

  const validItems: LiveScheduleItemInput[] = submitForm.items
    .filter((row) => row.spu_code.trim())
    .map((row) => ({
      spu_code: row.spu_code.trim().toUpperCase(),
      live_planned_price: row.live_planned_price !== '' ? row.live_planned_price : null,
      planned_stock_qty: row.planned_stock_qty,
      handcard_selling_points: row.handcard_selling_points.trim() || null,
      supplier_weekly_capacity: row.supplier_weekly_capacity,
      version: row.version,
    }))

  if (validItems.length === 0) {
    submitError.value = '请至少填写 1 条有效货号 (SPU)'
    return
  }

  submitting.value = true
  try {
    const res = await submitOrAuditLiveSchedule(
      {
        action: 'SUBMIT_CHECK',
        schedule_code: submitForm.schedule_code.trim().toUpperCase(),
        channel_code: submitForm.channel_code,
        live_start_at: submitForm.live_start_at.trim() || null,
        submit_deadline: submitForm.submit_deadline.trim() || null,
        operator_note: submitForm.operator_note.trim() || null,
        items: validItems,
      },
      {
        onConflictResolved: (resolved) => {
          lastAuditResponse.value = resolved
          submitDirty.value = false
          unsavedGuard.clearSavedDraft()
          submitDrawerVisible.value = false
          void fetchSessions()
          if (resolved.schedule_code) {
            void selectSession(resolved.schedule_code)
          }
        },
      },
    )
    lastAuditResponse.value = res
    submitDirty.value = false
    unsavedGuard.clearSavedDraft()
    submitDrawerVisible.value = false

    if (res.rejected_spus.length > 0) {
      ElMessage.warning(
        `排期提报完成：通过 ${res.passed_spus.length} 款，退回补齐 ${res.rejected_spus.length} 款并派发 CHK-054`,
      )
    } else {
      ElMessage.success(`排期提报完成：${res.passed_spus.length} 款全部通过完整度预检`)
    }
    await fetchSessions()
    if (res.schedule_code) {
      await selectSession(res.schedule_code)
    }
  } catch (err: unknown) {
    const paused = extractPausedSpuBlockError(err)
    if (paused) {
      pausedBlockError.value = paused
    } else if (err instanceof ApiBizError) {
      submitError.value = `[${err.code}] ${err.message}`
    } else if (err instanceof Error) {
      submitError.value = err.message
    } else {
      submitError.value = '提报直播排期失败'
    }
  } finally {
    submitting.value = false
  }
}

async function handleHeadAudit(): Promise<void> {
  if (!detail.value) {
    return
  }
  auditing.value = true
  detailError.value = ''
  try {
    const res = await submitOrAuditLiveSchedule({
      action: 'HEAD_AUDIT',
      schedule_code: detail.value.schedule_code,
      allow_late_override: allowLateOverride.value,
    })
    lastAuditResponse.value = res
    if (res.rejected_spus.length > 0) {
      ElMessage.warning(
        `主管终审完成：${res.passed_spus.length} 款准入通过，${res.rejected_spus.length} 款退回补齐并触发 CHK-054`,
      )
    } else {
      ElMessage.success(`主管终审完成：本场 ${res.passed_spus.length} 款全部准入通过`)
    }
    await fetchSessions()
    await selectSession(detail.value.schedule_code)
  } catch (err: unknown) {
    detailError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '执行主管准入终审失败'
  } finally {
    auditing.value = false
  }
}

async function handleDeadlinePatrol(): Promise<void> {
  patrolling.value = true
  listError.value = ''
  try {
    const res = await submitOrAuditLiveSchedule({
      action: 'DEADLINE_PATROL',
      schedule_code: selectedScheduleCode.value || null,
    })
    lastAuditResponse.value = res
    if (res.rejected_spus.length > 0) {
      ElMessage.warning(`截止巡检完成：检出 ${res.rejected_spus.length} 款超期未齐套并生成 CHK-054`)
    } else {
      ElMessage.success('截止巡检完成：暂无超期未齐套排期商品')
    }
    await fetchSessions()
    if (selectedScheduleCode.value) {
      await selectSession(selectedScheduleCode.value)
    }
  } catch (err: unknown) {
    listError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '执行排期截止巡检失败'
  } finally {
    patrolling.value = false
  }
}

onMounted(() => {
  void fetchSessions()
})

defineExpose({
  openSubmitDrawer,
  handleSubmitCheck,
  handleHeadAudit,
  handleDeadlinePatrol,
  selectSession,
  submitForm,
  submitDrawerVisible,
  pausedBlockError,
  lastAuditResponse,
  detail,
})
</script>

<template>
  <section class="aj-page live-schedule-page" data-testid="live-schedule-view">
    <AjPageHeader
      title="直播排期资料提报与准入审核"
      page-id="PAGE-005"
      :subtitle="headerSubtitle"
    >
      <template #actions>
        <AjSegmented
          :model-value="filters.channel_code"
          :options="channelSegOptions"
          aria-label="直播渠道筛选"
          @update:model-value="handleChannelFilterChange"
        />
        <el-button
          v-perm="'product:live:audit'"
          plain
          size="small"
          :icon="Refresh"
          :loading="patrolling"
          data-testid="run-deadline-patrol-btn"
          @click="handleDeadlinePatrol"
        >
          截止巡检 (CHK-054)
        </el-button>
        <el-button
          v-perm="'product:live:submit'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="open-submit-drawer-btn"
          @click="openSubmitDrawer(false)"
        >
          提报排期商品
        </el-button>
      </template>
    </AjPageHeader>

    <!-- 紧凑单行白色就绪度汇总条（无深炭 KPI 行） -->
    <div v-if="detail" class="aj-panel readiness-strip" data-testid="live-readiness-strip">
      <div class="readiness-col">
        <span class="readiness-col__label">资料完整度</span>
        <div class="readiness-col__metric">
          <strong class="readiness-col__value aj-num">{{ readinessCompletionRate }}%</strong>
          <div class="aj-bar-track">
            <div
              class="aj-bar-fill"
              :class="completionBarTone(readinessCompletionRate)"
              :style="{ width: `${Math.min(100, Math.max(0, readinessCompletionRate))}%` }"
            />
          </div>
        </div>
      </div>

      <div class="readiness-col">
        <span class="readiness-col__label">供应商周产能总负荷（已回写）</span>
        <div class="readiness-col__metric">
          <strong class="readiness-col__value aj-num">{{ readinessCapacitySyncedRatio }}%</strong>
          <div class="aj-bar-track">
            <div
              class="aj-bar-fill is-cobalt"
              :style="{ width: `${Math.min(100, Math.max(0, readinessCapacitySyncedRatio))}%` }"
            />
          </div>
          <span class="readiness-col__hint aj-num">{{ readinessCapacityTotal }} 件/周</span>
        </div>
      </div>

      <div class="readiness-col">
        <span class="readiness-col__label">开播审核截止时间</span>
        <div class="readiness-col__metric">
          <strong class="readiness-col__value aj-num">{{ readinessDeadlineLabel }}</strong>
          <StatusBadge
            :status="detail.is_past_deadline ? 'danger' : 'warning'"
            :pulse="detail.is_past_deadline"
            :label="detail.is_past_deadline ? '已超截止' : '临近截止'"
          />
        </div>
      </div>
    </div>

    <!-- 审核 / 巡检结果反馈横幅 -->
    <div
      v-if="lastAuditResponse"
      class="aj-panel audit-result-panel"
      data-testid="live-audit-result"
    >
      <div class="audit-result-panel__head">
        <strong class="aj-num">
          {{ lastAuditResponse.action }} 执行结果 · 完整率 {{ lastAuditResponse.completion_rate }}%
        </strong>
        <el-button size="small" text @click="lastAuditResponse = null">收起</el-button>
      </div>
      <div class="audit-result-panel__pills">
        <StatusBadge
          status="success"
          :label="`通过 / 准入：${lastAuditResponse.passed_spus.length} 款`"
        />
        <StatusBadge
          :status="lastAuditResponse.rejected_spus.length > 0 ? 'danger' : 'muted'"
          :label="`退回补齐 (RETURNED_FIX)：${lastAuditResponse.rejected_spus.length} 款`"
        />
        <StatusBadge
          v-if="lastAuditResponse.synced_supplier_capacities.length > 0"
          status="info"
          :label="`已同步供应商周产能：${lastAuditResponse.synced_supplier_capacities.length} 款`"
          data-testid="audit-capacity-sync-tag"
        />
      </div>

      <div
        v-if="lastAuditResponse.synced_supplier_capacities.length > 0"
        class="synced-cap-list"
      >
        <span
          v-for="cap in lastAuditResponse.synced_supplier_capacities"
          :key="`${cap.spu_code}-${cap.supplier_code}`"
          class="synced-cap-chip aj-num"
        >
          {{ cap.spu_code }} → {{ cap.supplier_name }}({{ cap.supplier_code }}) 周产能
          {{ cap.previous_weekly_capacity }} → <strong>{{ cap.new_weekly_capacity }}</strong> 件/周
        </span>
      </div>

      <div v-if="lastAuditResponse.rejected_spus.length > 0" class="rejected-list">
        <div
          v-for="rej in lastAuditResponse.rejected_spus"
          :key="rej.spu_code"
          class="rejected-row"
          :data-testid="`rejected-spu-${rej.spu_code}`"
        >
          <span class="aj-num fw-bold">{{ rej.spu_code }}</span>
          <StatusBadge
            v-if="rej.ticket_no"
            status="info"
            :label="`CHK-054 · ${rej.ticket_no}`"
          />
          <span class="rejected-reasons">{{ rej.reject_reasons.join('；') }}</span>
        </div>
      </div>
    </div>

    <el-alert v-if="listError" type="error" show-icon :closable="false" :title="listError" />

    <!-- 场次切换条与检索 -->
    <div class="aj-panel ls-sessions-panel">
      <div class="aj-section-head">
        <div class="ls-sessions-title">
          <h2 class="aj-section-title">直播排期场次</h2>
          <span class="aj-section-sub aj-num">共 {{ total || sessions.length }} 场</span>
        </div>
        <div class="ls-filters">
          <el-input
            v-model="filters.keyword"
            clearable
            size="small"
            placeholder="搜索场次编码 (schedule_code)"
            :prefix-icon="Search"
            style="width: 230px"
            @keyup.enter="fetchSessions"
          />
          <el-button size="small" type="primary" @click="fetchSessions">查询场次</el-button>
        </div>
      </div>

      <div v-if="sessions.length === 0 && !loadingSessions" class="empty-sessions">
        暂无直播排期场次，请点击右上角【提报排期商品】创建场次。
      </div>
      <div v-else class="session-grid" data-testid="live-session-list">
        <button
          v-for="sess in sessions"
          :key="sess.schedule_code"
          type="button"
          class="session-card"
          :class="{ 'is-active': selectedScheduleCode === sess.schedule_code }"
          :data-testid="`session-card-${sess.schedule_code}`"
          @click="selectSession(sess.schedule_code)"
        >
          <div class="session-card__top">
            <span class="aj-num fw-bold">{{ sess.schedule_code }}</span>
            <AjChannelChip :channel="sess.channel_code" size="sm" />
          </div>
          <div class="session-card__times aj-num">
            <span>开播：{{ sess.live_start_at.slice(0, 16).replace('T', ' ') }}</span>
            <span>截止：{{ sess.submit_deadline.slice(0, 16).replace('T', ' ') }}</span>
          </div>
          <div class="aj-bar-track">
            <div
              class="aj-bar-fill"
              :class="completionBarTone(sess.completion_rate)"
              :style="{ width: `${Math.min(100, Math.max(0, sess.completion_rate))}%` }"
            />
          </div>
          <div class="session-card__counts aj-num">
            <span class="cnt-ok">准入 {{ sess.approved_count }}</span>
            <span class="cnt-warn">填报 {{ sess.filling_count }}</span>
            <span class="cnt-err">退回 {{ sess.returned_count }}</span>
            <StatusBadge
              v-if="sess.is_past_deadline"
              status="danger"
              pulse
              label="已超截止"
            />
          </div>
        </button>
      </div>
    </div>

    <!-- 选中场次的逐款审核矩阵 -->
    <div
      v-if="detail || loadingDetail"
      class="aj-panel ls-matrix-panel"
      data-testid="live-detail-matrix"
    >
      <div class="matrix-header">
        <div class="matrix-header__info">
          <strong class="aj-num matrix-header__code">
            {{ detail?.schedule_code || selectedScheduleCode }}
          </strong>
          <AjChannelChip v-if="detail" :channel="detail.channel_code" />
          <span v-if="detail" class="matrix-header__meta aj-num">
            开播 {{ detail.live_start_at.slice(0, 16).replace('T', ' ') }} · 截止
            {{ detail.submit_deadline.slice(0, 16).replace('T', ' ') }} · 完整度
            {{ detail.completion_rate }}%
          </span>
        </div>

        <div class="matrix-header__actions">
          <el-checkbox
            v-if="canAuditLive"
            v-model="allowLateOverride"
            size="small"
            data-testid="allow-late-override-checkbox"
          >
            允许超期特批通过
          </el-checkbox>
          <el-button
            v-perm="'product:live:submit'"
            size="small"
            plain
            data-testid="edit-session-items-btn"
            @click="openSubmitDrawer(true)"
          >
            补齐 / 新增本场商品
          </el-button>
          <el-button
            v-perm="'product:live:audit'"
            size="small"
            type="primary"
            :icon="Check"
            :loading="auditing"
            data-testid="head-audit-btn"
            @click="handleHeadAudit"
          >
            主管准入终审 (HEAD_AUDIT)
          </el-button>
        </div>
      </div>

      <el-alert
        v-if="detailError"
        type="error"
        show-icon
        :closable="false"
        :title="detailError"
      />

      <SmartBizTable
        :columns="matrixColumns"
        :data="(detail?.items ?? []) as unknown as Record<string, unknown>[]"
        row-key="spu_code"
        :loading="loadingDetail"
        empty-text="该直播场次尚未添加商品"
      >
        <template #spuInfo="{ row }">
          <div class="spu-cell">
            <AjGarmentCell
              :title="String(row.spu_name || row.standard_title || row.spu_code)"
              :code="String(row.spu_code)"
              compact
            />
            <StatusBadge
              v-if="row.promotion_paused === true"
              status="danger"
              pulse
              label="暂停推广禁排 42211"
            />
          </div>
        </template>

        <template #channelCol="{ row }">
          <AjChannelChip :channel="String(row.channel_code || detail?.channel_code || 'DOUYIN')" />
        </template>

        <template #priceCheck="{ row }">
          <div class="metric-cell aj-num">
            <strong
              :class="{
                'is-price-break': isBelowFloorPrice(row as unknown as LiveScheduleItemDetail),
              }"
            >
              ¥ {{ row.live_planned_price ?? '未填' }}
              <template v-if="isBelowFloorPrice(row as unknown as LiveScheduleItemDetail)">
                破底价
              </template>
            </strong>
            <span
              v-if="getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail)"
              class="sub-hint"
            >
              底 ¥ {{ getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail) }}
            </span>
            <StatusBadge
              v-if="row.welfare_active"
              status="success"
              :label="`福利备案 ¥ ${row.welfare_price_min}`"
            />
            <StatusBadge v-if="row.price_freeze_flag" status="danger" label="价格已冻结" />
          </div>
        </template>

        <template #completion="{ row }">
          <div class="completion-inline">
            <div class="aj-bar-track">
              <div
                class="aj-bar-fill"
                :class="completionBarTone(Number(row.field_completion_rate ?? 0))"
                :style="{
                  width: `${Math.min(100, Math.max(0, Number(row.field_completion_rate ?? 0)))}%`,
                }"
              />
            </div>
            <span class="aj-num completion-pct">{{ Number(row.field_completion_rate ?? 0) }}%</span>
          </div>
        </template>

        <template #stockCheck="{ row }">
          <div class="metric-cell aj-num">
            <strong>计划 {{ row.planned_stock_qty ?? '未填' }} 件</strong>
            <span class="sub-hint">
              {{
                row.inventory_snapshot_available
                  ? `可售池 ${Math.max(0, Number(row.available_sellable_qty ?? 0))} 件`
                  : '暂无库存快照'
              }}
            </span>
          </div>
        </template>

        <template #capacity="{ row }">
          <div class="metric-cell aj-num">
            <span>
              {{
                row.supplier_weekly_capacity !== null && row.supplier_weekly_capacity !== undefined
                  ? `${row.supplier_weekly_capacity} 件/周`
                  : '未申报'
              }}
            </span>
            <span v-if="row.supplier_name" class="sub-hint">{{ row.supplier_name }}</span>
            <StatusBadge
              v-if="isCapacitySyncedForItem(row as unknown as LiveScheduleItemDetail)"
              status="success"
              label="已同步供应商产能"
              :data-testid="`capacity-synced-${row.spu_code}`"
            />
          </div>
        </template>

        <template #auditStatus="{ row }">
          <StatusBadge
            :status="auditBadgeStatus(String(row.audit_status ?? ''))"
            :label="auditStatusLabel(String(row.audit_status ?? ''))"
            :pulse="row.audit_status === 'RETURNED_FIX'"
            :data-testid="`audit-status-${row.spu_code}`"
          />
        </template>

        <template #checkDetails="{ row }">
          <div class="check-cell">
            <StatusBadge
              v-if="row.ticket_no"
              status="info"
              :label="`CHK-054 · ${row.ticket_no}`"
              :data-testid="`chk054-ticket-${row.spu_code}`"
            />
            <template
              v-if="extractItemCheckReasons(row as unknown as LiveScheduleItemDetail).length > 0"
            >
              <span
                v-for="reason in extractItemCheckReasons(row as unknown as LiveScheduleItemDetail)"
                :key="reason"
                class="aj-pill aj-pill--danger reason-pill"
              >
                <span class="aj-pill__dot" aria-hidden="true" />
                {{ reason }}
              </span>
            </template>
            <StatusBadge v-else status="success" label="全部 6 项核对通过" />
          </div>
        </template>
      </SmartBizTable>

      <!-- 部分通过模式底部规则说明条 -->
      <div v-if="detail" class="partial-pass-callout" data-testid="partial-pass-callout">
        <span class="partial-pass-callout__icon" aria-hidden="true">i</span>
        <span class="aj-num">
          部分通过模式：合规 {{ detail.approved_count }} 款直接进入直播坑位，不合规
          {{ detail.returned_count }} 款退回补齐并生成 <strong>CHK-054</strong> 推送商品主管与总经理
        </span>
      </div>
    </div>

    <!-- 提报 / 补齐排期抽屉 (SUBMIT_CHECK) -->
    <el-drawer
      v-model="submitDrawerVisible"
      title="提报 / 补齐直播排期商品资料 (API-012 SUBMIT_CHECK)"
      size="780px"
      data-testid="live-submit-drawer"
    >
      <div class="submit-body">
        <!-- 42211 暂停推广款硬拦截红色告警 -->
        <div
          v-if="pausedBlockError"
          class="paused-block-banner"
          role="alert"
          data-testid="paused-spu-42211-alert"
        >
          <div class="paused-block-banner__head">
            <el-icon><WarningFilled /></el-icon>
            <strong>暂停推广款硬拦截 (HTTP 422 / 42211)</strong>
          </div>
          <div class="paused-block-banner__body">
            {{ pausedBlockError.message }}
            <div v-if="pausedBlockError.paused_spu_codes.length > 0" class="paused-codes">
              被拦截暂停推广款号：
              <StatusBadge
                v-for="code in pausedBlockError.paused_spu_codes"
                :key="code"
                status="danger"
                pulse
                :label="code"
              />
            </div>
          </div>
        </div>

        <el-alert
          v-if="submitError"
          type="error"
          show-icon
          :closable="false"
          :title="submitError"
        />

        <el-row :gutter="12">
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label is-required">直播场次编码 (schedule_code)</label>
              <el-input
                v-model="submitForm.schedule_code"
                size="small"
                placeholder="如 LIVE-DY-20261226"
                data-testid="submit-schedule-code"
                @input="markDirty"
              />
            </div>
          </el-col>
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">直播渠道</label>
              <el-select v-model="submitForm.channel_code" size="small" @change="markDirty">
                <el-option label="抖音直播 (DOUYIN)" value="DOUYIN" />
                <el-option label="天猫直播 (TMALL)" value="TMALL" />
                <el-option label="视频号直播 (WECHAT_VIDEO)" value="WECHAT_VIDEO" />
                <el-option label="小红书直播 (XIAOHONGSHU)" value="XIAOHONGSHU" />
              </el-select>
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">预计开播时间 (ISO-8601)</label>
              <el-input
                v-model="submitForm.live_start_at"
                size="small"
                placeholder="2026-12-26T19:00:00+08:00"
                @input="markDirty"
              />
            </div>
          </el-col>
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">资料提报截止时间（留空默认开播前 24h）</label>
              <el-input
                v-model="submitForm.submit_deadline"
                size="small"
                placeholder="2026-12-25T19:00:00+08:00"
                @input="markDirty"
              />
            </div>
          </el-col>
        </el-row>

        <div class="items-head">
          <strong>上播商品明细与供应商产能申报</strong>
          <el-button size="small" plain :icon="Plus" @click="addSubmitRow"> 新增商品行 </el-button>
        </div>

        <div v-for="(row, idx) in submitForm.items" :key="idx" class="submit-item-card">
          <div class="submit-item-card__top">
            <span class="fw-bold aj-num">商品 #{{ idx + 1 }}</span>
            <el-button
              size="small"
              type="danger"
              text
              :icon="Delete"
              :disabled="submitForm.items.length <= 1"
              @click="removeSubmitRow(idx)"
            >
              移除
            </el-button>
          </div>
          <el-row :gutter="10">
            <el-col :span="8">
              <div class="form-field">
                <label class="form-label is-required">标准货号 (SPU)</label>
                <el-input
                  v-model="row.spu_code"
                  size="small"
                  placeholder="SPU-2026AW-088"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :span="5">
              <div class="form-field">
                <label class="form-label">直播机制价 (元)</label>
                <el-input
                  v-model="row.live_planned_price"
                  size="small"
                  placeholder="999.00"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :span="5">
              <div class="form-field">
                <label class="form-label">计划上播库存</label>
                <el-input-number
                  v-model="row.planned_stock_qty"
                  size="small"
                  :min="0"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
            <el-col :span="6">
              <div class="form-field">
                <label class="form-label">供应商周产能 (件/周)</label>
                <el-input-number
                  v-model="row.supplier_weekly_capacity"
                  size="small"
                  :min="0"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
          </el-row>
          <div class="form-field mt-8">
            <label class="form-label">
              直播手卡卖点文案（AI 预检自动扫描广告法极限词与无依据材质词）
            </label>
            <el-input
              v-model="row.handcard_selling_points"
              type="textarea"
              :rows="2"
              size="small"
              placeholder="如：绵羊毛85%+桑蚕丝15%，手工双面呢工艺，垂顺挺括"
              @input="markDirty"
            />
          </div>
        </div>
      </div>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="submitDrawerVisible = false">关闭</el-button>
          <el-button
            v-if="canSubmitLive"
            type="primary"
            :loading="submitting"
            data-testid="submit-live-schedule-btn"
            @click="handleSubmitCheck"
          >
            提交 AI 预检完整度核对 (SUBMIT_CHECK)
          </el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
/* 单行白色就绪度汇总条（非深炭 KPI 行） */
.readiness-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0;
  padding: 18px 22px;
}

.readiness-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0 20px;
  border-right: 1px solid var(--aj-line, #e6e3de);
}

.readiness-col:first-child {
  padding-left: 0;
}

.readiness-col:last-child {
  border-right: none;
  padding-right: 0;
}

.readiness-col__label {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2, #5f5a53);
}

.readiness-col__metric {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.readiness-col__value {
  font-size: 26px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.1;
  letter-spacing: -0.02em;
}

.readiness-col__hint {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.aj-bar-track {
  flex: 1;
  min-width: 72px;
  height: 6px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  overflow: hidden;
}

.aj-bar-fill {
  height: 100%;
  border-radius: var(--aj-r-full, 9999px);
  transition: width var(--aj-dur-data-update, 450ms) var(--aj-ease-data, cubic-bezier(0.33, 1, 0.68, 1));
}

.aj-bar-fill.is-emerald {
  background-color: var(--aj-emerald, #00a67e);
}

.aj-bar-fill.is-cobalt {
  background-color: var(--aj-cobalt, #2d5bff);
}

.aj-bar-fill.is-sun {
  background-color: var(--aj-sun, #ffb800);
}

.aj-bar-fill.is-danger {
  background-color: var(--aj-risk-high, #e5484d);
}

/* 审核反馈条 */
.audit-result-panel {
  border: 1px solid rgba(45, 91, 255, 0.22);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.audit-result-panel__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 14px;
  color: var(--aj-ink, #1f1f1f);
}

.audit-result-panel__pills {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.synced-cap-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.synced-cap-chip {
  font-size: 12px;
  color: var(--aj-emerald-ink, #00785b);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border-radius: var(--aj-r-sm, 6px);
  padding: 4px 10px;
}

.rejected-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rejected-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  font-size: 12px;
}

.rejected-reasons {
  color: var(--aj-risk-high-ink, #b42318);
}

/* 场次区 */
.ls-sessions-panel,
.ls-matrix-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ls-sessions-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.ls-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.empty-sessions {
  padding: 24px;
  text-align: center;
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
  border: 1px dashed var(--aj-line-strong, #d6d2cb);
  border-radius: 12px;
}

.session-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(256px, 1fr));
  gap: 12px;
}

.session-card {
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  padding: 13px 14px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition:
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    transform var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.session-card:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface-hover, #faf9f7);
  transform: translateY(-1px);
}

.session-card.is-active {
  border-color: var(--aj-ink, #1f1f1f);
  background-color: var(--aj-surface, #ffffff);
  box-shadow: var(--aj-e1);
}

.session-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.session-card__times {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.session-card__counts {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  font-weight: 500;
  flex-wrap: wrap;
}

.cnt-ok {
  color: var(--aj-emerald-ink, #00785b);
}

.cnt-warn {
  color: var(--aj-sun-ink, #8a6100);
}

.cnt-err {
  color: var(--aj-risk-high-ink, #b42318);
}

/* 矩阵头 */
.matrix-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.matrix-header__info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.matrix-header__code {
  font-size: 15px;
  color: var(--aj-ink, #1f1f1f);
}

.matrix-header__meta {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.matrix-header__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.spu-cell,
.metric-cell,
.check-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.is-price-break {
  color: var(--aj-risk-high-ink, #b42318);
}

.sub-hint {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.completion-inline {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.completion-pct {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
  min-width: 34px;
  text-align: right;
}

.reason-pill {
  height: auto;
  min-height: 22px;
  padding: 3px 9px;
  white-space: normal;
  line-height: 1.35;
}

.partial-pass-callout {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 14px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
}

.partial-pass-callout__icon {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 1.5px solid var(--aj-ink-3, #78736b);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

/* 提报抽屉 */
.submit-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.paused-block-banner {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.32);
  color: var(--aj-risk-high-ink, #b42318);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.paused-block-banner__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}

.paused-block-banner__body {
  font-size: 13px;
  line-height: 1.5;
}

.paused-codes {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.items-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.submit-item-card {
  padding: 14px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
}

.submit-item-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 12px;
  color: var(--aj-ink, #1f1f1f);
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.form-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.mt-8 {
  margin-top: 8px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.fw-bold {
  font-weight: 600;
}

@media (max-width: 960px) {
  .readiness-strip {
    grid-template-columns: 1fr;
    gap: 14px;
  }
  .readiness-col {
    padding: 0;
    border-right: none;
    border-bottom: 1px solid var(--aj-line, #e6e3de);
    padding-bottom: 12px;
  }
  .readiness-col:last-child {
    border-bottom: none;
    padding-bottom: 0;
  }
}
</style>
