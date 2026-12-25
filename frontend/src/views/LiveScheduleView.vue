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
import SmartBizTable from '@/components/SmartBizTable.vue'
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

// 严格白名单列（0 采购成本、0 结算条款）
const matrixColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '货号 (SPU)', width: 165, fixed: 'left', slotName: 'spuInfo' },
  { prop: 'field_completion_rate', label: '必填完整度', width: 130, slotName: 'completion' },
  { prop: 'live_planned_price', label: '直播机制价 / 核准底线', minWidth: 175, slotName: 'priceCheck' },
  { prop: 'planned_stock_qty', label: '计划库存 / 可售池', minWidth: 150, slotName: 'stockCheck' },
  { prop: 'supplier_weekly_capacity', label: '供应商周产能同步', minWidth: 175, slotName: 'capacity' },
  { prop: 'audit_status', label: '准入状态', width: 118, align: 'center', slotName: 'auditStatus' },
  { prop: 'consistency_check_json', label: 'AI 一致性比对与 CHK-054 退回原因', minWidth: 250, slotName: 'checkDetails' },
]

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

function auditStatusTagType(status: string): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'APPROVED_FOR_LIVE') {
    return 'success'
  }
  if (status === 'RETURNED_FIX') {
    return 'danger'
  }
  if (status === 'FILLING') {
    return 'warning'
  }
  return 'info'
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
  return Boolean(item.supplier_code && item.supplier_weekly_capacity !== null && item.supplier_weekly_capacity >= 0)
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
  <section class="live-schedule-page" data-testid="live-schedule-view">
    <div class="ls-hero">
      <div>
        <div class="ls-hero__title-row">
          <h1 class="ls-hero__title">直播排期商品资料提报与准入审核台</h1>
          <el-tag size="small" type="primary" effect="plain">PAGE-005 · API-012</el-tag>
        </div>
        <p class="ls-hero__subtitle">
          逐款核对必填完整度、价格台账底线/福利备案、实时可售库存、手卡防打假卖点与供应商周产能同步；暂停推广款 42211 硬拦截，异常款退回并派发 CHK-054
        </p>
      </div>

      <div class="ls-hero__actions">
        <el-button
          v-perm="'product:live:submit'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="open-submit-drawer-btn"
          @click="openSubmitDrawer(false)"
        >
          提报直播排期
        </el-button>
        <el-button
          v-perm="'product:live:audit'"
          type="warning"
          plain
          size="small"
          :icon="Refresh"
          :loading="patrolling"
          data-testid="run-deadline-patrol-btn"
          @click="handleDeadlinePatrol"
        >
          执行排期截止巡检 (CHK-054)
        </el-button>
      </div>
    </div>

    <!-- 审核 / 巡检结果反馈横幅 -->
    <el-card
      v-if="lastAuditResponse"
      shadow="never"
      class="audit-result-card"
      data-testid="live-audit-result"
    >
      <div class="audit-result-card__head">
        <strong>
          {{ lastAuditResponse.action }} 执行结果 · 完整率 {{ lastAuditResponse.completion_rate }}%
        </strong>
        <el-button size="small" text @click="lastAuditResponse = null">收起</el-button>
      </div>
      <div class="audit-result-card__pills">
        <el-tag size="small" type="success">
          通过 / 准入：{{ lastAuditResponse.passed_spus.length }} 款
        </el-tag>
        <el-tag
          size="small"
          :type="lastAuditResponse.rejected_spus.length > 0 ? 'danger' : 'info'"
        >
          退回补齐 (RETURNED_FIX)：{{ lastAuditResponse.rejected_spus.length }} 款
        </el-tag>
        <el-tag
          v-if="lastAuditResponse.synced_supplier_capacities.length > 0"
          size="small"
          type="primary"
          effect="plain"
          data-testid="audit-capacity-sync-tag"
        >
          已同步供应商周产能：{{ lastAuditResponse.synced_supplier_capacities.length }} 款
        </el-tag>
      </div>

      <div
        v-if="lastAuditResponse.synced_supplier_capacities.length > 0"
        class="synced-cap-list"
      >
        <span
          v-for="cap in lastAuditResponse.synced_supplier_capacities"
          :key="`${cap.spu_code}-${cap.supplier_code}`"
          class="synced-cap-chip"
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
          <span class="mono fw-bold">{{ rej.spu_code }}</span>
          <el-tag v-if="rej.ticket_no" size="small" type="primary" effect="dark">
            CHK-054 · {{ rej.ticket_no }}
          </el-tag>
          <span class="rejected-reasons">{{ rej.reject_reasons.join('；') }}</span>
        </div>
      </div>
    </el-card>

    <el-alert
      v-if="listError"
      type="error"
      show-icon
      :closable="false"
      :title="listError"
    />

    <!-- 场次列表与筛选 -->
    <el-card shadow="never" class="ls-card">
      <div class="ls-filters">
        <el-input
          v-model="filters.keyword"
          clearable
          size="small"
          placeholder="搜索场次编码 (schedule_code)"
          :prefix-icon="Search"
          style="width: 240px"
          @keyup.enter="fetchSessions"
        />
        <el-select
          v-model="filters.channel_code"
          clearable
          size="small"
          placeholder="直播渠道"
          style="width: 140px"
        >
          <el-option label="抖音直播" value="DOUYIN" />
          <el-option label="天猫直播" value="TMALL" />
          <el-option label="视频号直播" value="WECHAT_VIDEO" />
          <el-option label="小红书直播" value="XIAOHONGSHU" />
        </el-select>
        <el-button size="small" type="primary" @click="fetchSessions">查询场次</el-button>
      </div>

      <div v-if="sessions.length === 0 && !loadingSessions" class="empty-sessions">
        暂无直播排期场次，请点击右上角【提报直播排期】创建场次。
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
            <span class="mono fw-bold">{{ sess.schedule_code }}</span>
            <el-tag size="small" effect="plain">{{ channelLabel(sess.channel_code) }}</el-tag>
          </div>
          <div class="session-card__times">
            <span>开播：{{ sess.live_start_at.slice(0, 16).replace('T', ' ') }}</span>
            <span>截止：{{ sess.submit_deadline.slice(0, 16).replace('T', ' ') }}</span>
          </div>
          <el-progress
            :percentage="sess.completion_rate"
            :stroke-width="6"
            :status="sess.returned_count > 0 ? 'warning' : sess.completion_rate >= 100 ? 'success' : undefined"
          />
          <div class="session-card__counts">
            <span class="cnt-ok">准入 {{ sess.approved_count }}</span>
            <span class="cnt-warn">填报 {{ sess.filling_count }}</span>
            <span class="cnt-err">退回 {{ sess.returned_count }}</span>
            <el-tag v-if="sess.is_past_deadline" size="small" type="danger" effect="plain">
              已超截止
            </el-tag>
          </div>
        </button>
      </div>
    </el-card>

    <!-- 选中场次的逐款审核矩阵 -->
    <el-card v-if="detail || loadingDetail" shadow="never" class="ls-card" data-testid="live-detail-matrix">
      <template #header>
        <div class="matrix-header">
          <div class="matrix-header__info">
            <strong class="mono">{{ detail?.schedule_code || selectedScheduleCode }}</strong>
            <el-tag v-if="detail" size="small" effect="plain">
              {{ channelLabel(detail.channel_code) }}
            </el-tag>
            <span v-if="detail" class="matrix-header__meta">
              开播：{{ detail.live_start_at.slice(0, 16).replace('T', ' ') }} ·
              截止：{{ detail.submit_deadline.slice(0, 16).replace('T', ' ') }} ·
              场次完整度 {{ detail.completion_rate }}%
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
              type="success"
              :icon="Check"
              :loading="auditing"
              data-testid="head-audit-btn"
              @click="handleHeadAudit"
            >
              主管准入终审 (HEAD_AUDIT)
            </el-button>
          </div>
        </div>
      </template>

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
            <div class="mono fw-bold">{{ row.spu_code }}</div>
            <div class="spu-cell__name">{{ row.spu_name }}</div>
            <el-tag v-if="row.promotion_paused === true" size="small" type="danger" effect="dark">
              暂停推广 (42211)
            </el-tag>
          </div>
        </template>

        <template #completion="{ row }">
          <el-progress
            :percentage="Number(row.field_completion_rate ?? 0)"
            :stroke-width="6"
            :status="Number(row.field_completion_rate ?? 0) >= 100 ? 'success' : 'exception'"
          />
        </template>

        <template #priceCheck="{ row }">
          <div class="metric-cell">
            <strong>¥{{ row.live_planned_price ?? '未填' }}</strong>
            <span v-if="getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail)" class="sub-hint">
              核准底线 ¥{{ getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail) }}
            </span>
            <el-tag
              v-if="row.welfare_active"
              size="small"
              type="success"
              effect="plain"
            >
              福利价备案有效 (¥{{ row.welfare_price_min }})
            </el-tag>
            <el-tag v-if="row.price_freeze_flag" size="small" type="danger" effect="dark">
              价格已冻结
            </el-tag>
          </div>
        </template>

        <template #stockCheck="{ row }">
          <div class="metric-cell">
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
          <div class="metric-cell">
            <span>
              {{
                row.supplier_weekly_capacity !== null && row.supplier_weekly_capacity !== undefined
                  ? `${row.supplier_weekly_capacity} 件/周`
                  : '未申报'
              }}
            </span>
            <span v-if="row.supplier_name" class="sub-hint">{{ row.supplier_name }}</span>
            <el-tag
              v-if="isCapacitySyncedForItem(row as unknown as LiveScheduleItemDetail)"
              size="small"
              type="success"
              effect="light"
              :data-testid="`capacity-synced-${row.spu_code}`"
            >
              已同步供应商产能
            </el-tag>
          </div>
        </template>

        <template #auditStatus="{ row }">
          <el-tag
            size="small"
            :type="auditStatusTagType(String(row.audit_status ?? ''))"
            :data-testid="`audit-status-${row.spu_code}`"
          >
            {{ auditStatusLabel(String(row.audit_status ?? '')) }}
          </el-tag>
        </template>

        <template #checkDetails="{ row }">
          <div class="check-cell">
            <el-tag
              v-if="row.ticket_no"
              size="small"
              type="primary"
              effect="dark"
              :data-testid="`chk054-ticket-${row.spu_code}`"
            >
              CHK-054 · {{ row.ticket_no }}
            </el-tag>
            <template v-if="extractItemCheckReasons(row as unknown as LiveScheduleItemDetail).length > 0">
              <el-tag
                v-for="reason in extractItemCheckReasons(row as unknown as LiveScheduleItemDetail)"
                :key="reason"
                size="small"
                type="danger"
                effect="light"
              >
                {{ reason }}
              </el-tag>
            </template>
            <el-tag v-else size="small" type="success" effect="plain">全部 6 项核对通过</el-tag>
          </div>
        </template>
      </SmartBizTable>
    </el-card>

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
              <el-tag
                v-for="code in pausedBlockError.paused_spu_codes"
                :key="code"
                size="small"
                type="danger"
                effect="dark"
              >
                {{ code }}
              </el-tag>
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
          <el-button size="small" type="primary" plain :icon="Plus" @click="addSubmitRow">
            新增商品行
          </el-button>
        </div>

        <div
          v-for="(row, idx) in submitForm.items"
          :key="idx"
          class="submit-item-card"
        >
          <div class="submit-item-card__top">
            <span class="fw-bold">商品 #{{ idx + 1 }}</span>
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
                <el-input v-model="row.spu_code" size="small" placeholder="SPU-2026AW-088" @input="markDirty" />
              </div>
            </el-col>
            <el-col :span="5">
              <div class="form-field">
                <label class="form-label">直播机制价 (元)</label>
                <el-input v-model="row.live_planned_price" size="small" placeholder="999.00" @input="markDirty" />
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
            <label class="form-label">直播手卡卖点文案（AI 自动扫描广告法极限词与无依据材质词）</label>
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
            提交 AI 完整度核对 (SUBMIT_CHECK)
          </el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
.live-schedule-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.ls-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.ls-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.ls-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.ls-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.ls-hero__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.ls-card,
.audit-result-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.audit-result-card {
  border-color: #bfdbfe;
  background-color: #eff6ff;
}

.audit-result-card__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 13px;
  color: #1e3a8a;
}

.audit-result-card__pills {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.synced-cap-list {
  margin-top: 8px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.synced-cap-chip {
  font-size: 12px;
  color: #166534;
  background-color: #f0fdf4;
  border: 1px solid #bbf7d0;
  border-radius: 6px;
  padding: 3px 8px;
}

.rejected-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rejected-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 6px;
  background-color: #ffffff;
  border: 1px solid #fecaca;
  font-size: 12px;
}

.rejected-reasons {
  color: #b91c1c;
}

.ls-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.empty-sessions {
  padding: 20px;
  text-align: center;
  font-size: 13px;
  color: #64748b;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
}

.session-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px;
}

.session-card {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background-color: #f8fafc;
  padding: 12px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 0.15s ease;
}

.session-card:hover,
.session-card.is-active {
  border-color: #2563eb;
  background-color: #eff6ff;
}

.session-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 13px;
}

.session-card__times {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11px;
  color: #64748b;
}

.session-card__counts {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12px;
  font-weight: 600;
  flex-wrap: wrap;
}

.cnt-ok {
  color: #15803d;
}

.cnt-warn {
  color: #d97706;
}

.cnt-err {
  color: #dc2626;
}

.matrix-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.matrix-header__info {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.matrix-header__meta {
  font-size: 12px;
  color: #64748b;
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

.spu-cell__name,
.sub-hint {
  font-size: 11px;
  color: #64748b;
}

.submit-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.paused-block-banner {
  padding: 12px 14px;
  border-radius: 8px;
  background-color: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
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
  color: #0f172a;
}

.submit-item-card {
  padding: 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
}

.submit-item-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 8px;
  font-size: 12px;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.form-label {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.form-label.is-required::before {
  content: '* ';
  color: #dc2626;
}

.mt-8 {
  margin-top: 8px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.fw-bold {
  font-weight: 700;
}
</style>
