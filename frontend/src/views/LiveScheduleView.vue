<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowDown, Check, Delete, Filter, Plus, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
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
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

interface EditableScheduleRow {
  spu_code: string
  live_planned_price: string
  planned_stock_qty: number | null
  handcard_selling_points: string
  supplier_weekly_capacity: number | null
  version: number | null
}

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const canSubmitLive = computed<boolean>(() => authStore.hasPerm('product:live:submit'))
const canAuditLive = computed<boolean>(() => authStore.hasPerm('product:live:audit'))

const loadingSessions = ref<boolean>(false)
const listError = ref<string>('')
const sessions = ref<LiveScheduleSessionSummary[]>([])
const total = ref<number>(0)
const inboundSpuFilter = ref<string>('')

const filters = reactive({
  keyword: '',
  channel_code: '',
  page: 1,
  page_size: 20,
})

const hasExtraFilters = computed<boolean>(() =>
  Boolean(filters.keyword.trim() || inboundSpuFilter.value.trim() || allowLateOverride.value),
)

// 全站锁定四渠道：天猫 / 抖音 / 视频号 / 小红书
const channelSegOptions: AjSegmentedOption[] = [
  { value: '', label: '全部' },
  { value: 'DOUYIN', label: '抖音' },
  { value: 'WECHAT_VIDEO', label: '视频号' },
  { value: 'TMALL', label: '天猫' },
  { value: 'XIAOHONGSHU', label: '小红书' },
]

const selectedScheduleCode = ref<string>('')
const loadingDetail = ref<boolean>(false)
const detail = ref<LiveScheduleSessionDetail | null>(null)
const detailError = ref<string>('')

const auditing = ref<boolean>(false)
const patrolling = ref<boolean>(false)
const allowLateOverride = ref<boolean>(false)
const lastAuditResponse = ref<LiveScheduleSubmitAuditResponse | null>(null)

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

// 5 数据列 + 1 流转列 = 6 列舒展排期准入表（0 采购成本、0 结算条款）
const matrixColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '款式', minWidth: 215, slotName: 'spuInfo' },
  { prop: 'live_planned_price', label: '直播价 / 底价', minWidth: 155, slotName: 'priceCheck' },
  { prop: 'field_completion_rate', label: '资料齐套', width: 140, slotName: 'completion' },
  { prop: 'supplier_weekly_capacity', label: '库存与工厂周产能', minWidth: 168, slotName: 'capacity' },
  { prop: 'audit_status', label: '状态与核验', minWidth: 190, slotName: 'auditStatus' },
]

const displayedItems = computed<LiveScheduleItemDetail[]>(() => {
  const list = detail.value?.items ?? []
  const spuKey = inboundSpuFilter.value.trim().toUpperCase()
  if (!spuKey) {
    return list
  }
  const matched = list.filter((it) => it.spu_code.toUpperCase().includes(spuKey))
  return matched.length > 0 ? matched : list
})

const headerSubtitle = computed<string>(() => {
  if (detail.value) {
    const startText = formatHumanTime(detail.value.live_start_at)
    return `${startText} ${channelLabel(detail.value.channel_code)} · 已准入 ${detail.value.approved_count} 款 · 待补齐 ${detail.value.returned_count} 款`
  }
  return '逐款核对资料齐套度、价格底线、可售库存与工厂周产能协同'
})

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
const readinessDeadlineLabel = computed<string>(() =>
  formatHumanTime(detail.value?.submit_deadline),
)

function createDefaultItemRow(spuCode = ''): EditableScheduleRow {
  return {
    spu_code: spuCode,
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

function formatAuditActionLabel(action: string): string {
  if (action === 'HEAD_AUDIT') {
    return '主管准入终审'
  }
  if (action === 'DEADLINE_PATROL') {
    return '截止齐套巡检'
  }
  return '排期提报预检'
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
  return '待审核'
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

function handleResetExtraFilters(): void {
  filters.keyword = ''
  inboundSpuFilter.value = ''
  allowLateOverride.value = false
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
    if (res.records.length > 0) {
      const targetExists = res.records.some((r) => r.schedule_code === selectedScheduleCode.value)
      const targetCode = targetExists
        ? selectedScheduleCode.value
        : (res.records[0]?.schedule_code ?? '')
      if (targetCode) {
        await selectSession(targetCode)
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
        : [createDefaultItemRow(inboundSpuFilter.value)]
  } else {
    submitForm.schedule_code = ''
    submitForm.channel_code = 'DOUYIN'
    submitForm.live_start_at = ''
    submitForm.submit_deadline = ''
    submitForm.operator_note = ''
    submitForm.items = [createDefaultItemRow(inboundSpuFilter.value)]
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
    submitError.value = '请填写直播场次编码'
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
    submitError.value = '请至少填写 1 条有效商品货号'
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
        `排期提报完成：通过 ${res.passed_spus.length} 款，待补齐 ${res.rejected_spus.length} 款`,
      )
    } else {
      ElMessage.success(`排期提报完成：${res.passed_spus.length} 款全部通过完整度核对`)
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
      submitError.value = err.message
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
        `主管终审完成：${res.passed_spus.length} 款准入通过，${res.rejected_spus.length} 款退回补齐`,
      )
    } else {
      ElMessage.success(`主管终审完成：本场 ${res.passed_spus.length} 款全部准入通过`)
    }
    await fetchSessions()
    await selectSession(detail.value.schedule_code)
  } catch (err: unknown) {
    detailError.value = err instanceof ApiBizError ? err.message : '执行主管准入终审失败'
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
      ElMessage.warning(`截止巡检完成：检出 ${res.rejected_spus.length} 款超期未齐套商品`)
    } else {
      ElMessage.success('截止巡检完成：暂无超期未齐套排期商品')
    }
    await fetchSessions()
    if (selectedScheduleCode.value) {
      await selectSession(selectedScheduleCode.value)
    }
  } catch (err: unknown) {
    listError.value = err instanceof ApiBizError ? err.message : '执行排期截止巡检失败'
  } finally {
    patrolling.value = false
  }
}

onMounted(async () => {
  const query = readFlowQuery()
  if (query.schedule) {
    selectedScheduleCode.value = query.schedule
    filters.keyword = query.schedule
  }
  if (query.spu || query.spu_code) {
    inboundSpuFilter.value = query.spu || query.spu_code || ''
  }
  await fetchSessions()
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
  inboundSpuFilter,
})
</script>

<template>
  <section class="aj-page live-schedule-page" data-testid="live-schedule-view">
    <AjPageHeader title="直播排期" :subtitle="headerSubtitle">
      <template #actions>
        <!-- 审核 / 巡检结果收纳气泡（替代原先占屏的堆叠横幅） -->
        <el-popover
          v-if="lastAuditResponse"
          placement="bottom-end"
          :width="420"
          trigger="click"
          :teleported="false"
        >
          <template #reference>
            <el-button plain data-testid="live-audit-log-trigger">
              <span>
                {{ formatAuditActionLabel(lastAuditResponse.action) }} ·
                {{ lastAuditResponse.passed_spus.length }} 准入 /
                {{ lastAuditResponse.rejected_spus.length }} 退回
              </span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="audit-popover" data-testid="live-audit-result">
            <div class="audit-popover__head">
              <span class="audit-popover__title aj-num">
                {{ formatAuditActionLabel(lastAuditResponse.action) }} · 齐套率
                {{ lastAuditResponse.completion_rate }}%
              </span>
              <el-button text @click="lastAuditResponse = null">清除</el-button>
            </div>
            <div class="audit-popover__pills">
              <StatusBadge
                status="success"
                :label="`已准入：${lastAuditResponse.passed_spus.length} 款`"
              />
              <StatusBadge
                :status="lastAuditResponse.rejected_spus.length > 0 ? 'danger' : 'muted'"
                :label="`退回补齐：${lastAuditResponse.rejected_spus.length} 款`"
              />
              <StatusBadge
                v-if="lastAuditResponse.synced_supplier_capacities.length > 0"
                status="info"
                :label="`已同步周产能：${lastAuditResponse.synced_supplier_capacities.length} 款`"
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
                {{ cap.spu_code }} · {{ cap.supplier_name }} 周产能
                {{ cap.previous_weekly_capacity }} → {{ cap.new_weekly_capacity }} 件/周
              </span>
            </div>

            <div v-if="lastAuditResponse.rejected_spus.length > 0" class="rejected-list">
              <div
                v-for="rej in lastAuditResponse.rejected_spus"
                :key="rej.spu_code"
                class="rejected-row"
                :data-testid="`rejected-spu-${rej.spu_code}`"
              >
                <span class="aj-num rejected-spu-code">{{ rej.spu_code }}</span>
                <StatusBadge
                  v-if="rej.ticket_no"
                  status="info"
                  :label="`督办 ${rej.ticket_no}`"
                />
                <span class="rejected-reasons">{{ rej.reject_reasons.join('；') }}</span>
              </div>
            </div>
          </div>
        </el-popover>

        <!-- 次级筛选与巡检收纳气泡 -->
        <el-popover placement="bottom-end" :width="300" trigger="click" :teleported="false">
          <template #reference>
            <el-button plain data-testid="ls-filter-popover-btn">
              <el-icon><Filter /></el-icon>
              <span>筛选{{ hasExtraFilters ? ' · 已启用' : '' }}</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="filter-popover">
            <div class="form-field">
              <label class="form-label">场次编码检索</label>
              <el-input
                v-model="filters.keyword"
                clearable
                placeholder="搜索场次编码"
                :prefix-icon="Search"
                @keyup.enter="fetchSessions"
              />
            </div>
            <div class="form-field">
              <label class="form-label">按款号定位</label>
              <el-input
                v-model="inboundSpuFilter"
                clearable
                placeholder="输入商品款号筛选本场明细"
              />
            </div>
            <el-checkbox
              v-if="canAuditLive"
              v-model="allowLateOverride"
              data-testid="allow-late-override-checkbox"
            >
              允许超期特批准入
            </el-checkbox>
            <div class="filter-popover__actions">
              <el-button
                v-perm="'product:live:audit'"
                plain
                :icon="Refresh"
                :loading="patrolling"
                data-testid="run-deadline-patrol-btn"
                @click="handleDeadlinePatrol"
              >
                执行截止巡检
              </el-button>
              <el-button v-if="hasExtraFilters" text @click="handleResetExtraFilters">
                重置
              </el-button>
              <el-button type="primary" @click="fetchSessions">查询</el-button>
            </div>
          </div>
        </el-popover>

        <el-button
          v-perm="'product:live:submit'"
          type="primary"
          :icon="Plus"
          data-testid="open-submit-drawer-btn"
          @click="openSubmitDrawer(false)"
        >
          提报商品
        </el-button>
      </template>
    </AjPageHeader>

    <div class="aj-toolbar-inline">
      <AjSegmented
        :model-value="filters.channel_code"
        :options="channelSegOptions"
        aria-label="直播渠道筛选"
        @update:model-value="handleChannelFilterChange"
      />
      <StatusBadge
        v-if="inboundSpuFilter"
        status="info"
        :label="`定位款号：${inboundSpuFilter}`"
      />
    </div>

    <el-alert v-if="listError" type="error" show-icon :closable="false" :title="listError" />

    <!-- 左右主从分栏：左侧 260px 场次轨道 + 右侧单场就绪条与商品准入表 -->
    <div class="aj-master-detail">
      <aside class="ls-session-rail" data-testid="live-session-list">
        <div v-if="sessions.length === 0 && !loadingSessions" class="aj-panel empty-sessions">
          暂无直播场次，请点击右上角「提报商品」创建排期。
        </div>

        <button
          v-for="sess in sessions"
          :key="sess.schedule_code"
          type="button"
          class="session-rail-card"
          :class="{ 'is-active': selectedScheduleCode === sess.schedule_code }"
          :data-testid="`session-card-${sess.schedule_code}`"
          @click="selectSession(sess.schedule_code)"
        >
          <div class="session-rail-card__top">
            <AjChannelChip :channel="sess.channel_code" size="sm" />
            <span class="session-rail-card__date aj-num">
              {{ formatHumanTime(sess.live_start_at) }}
            </span>
          </div>
          <div class="session-rail-card__title aj-num">{{ sess.schedule_code }}</div>
          <div class="aj-bar-track">
            <div
              class="aj-bar-fill"
              :class="completionBarTone(sess.completion_rate)"
              :style="{ width: `${Math.min(100, Math.max(0, sess.completion_rate))}%` }"
            />
          </div>
          <div class="session-rail-card__foot aj-num">
            <span>{{ sess.approved_count }} / {{ sess.total_items }} 款已准入</span>
            <StatusBadge
              v-if="sess.is_past_deadline"
              status="danger"
              pulse
              label="已超截止"
            />
            <span v-else-if="sess.returned_count > 0" class="returned-hint">
              {{ sess.returned_count }} 款待补齐
            </span>
          </div>
        </button>
      </aside>

      <div class="aj-panel ls-detail-panel" data-testid="live-detail-matrix">
        <template v-if="detail || loadingDetail">
          <div class="detail-head">
            <div class="detail-head__left">
              <div class="detail-head__title-row">
                <h2 class="aj-section-title aj-num">
                  {{ detail ? formatHumanTime(detail.live_start_at) : '' }}
                  {{ detail ? channelLabel(detail.channel_code) : selectedScheduleCode }}
                </h2>
                <span v-if="detail" class="detail-head__code aj-num">
                  {{ detail.schedule_code }}
                </span>
              </div>

              <!-- 单行紧凑就绪度摘要条 -->
              <div v-if="detail" class="readiness-inline" data-testid="live-readiness-strip">
                <StatusBadge
                  :status="readinessCompletionRate >= 100 ? 'success' : 'warning'"
                  :label="`资料齐套 ${readinessCompletionRate}%`"
                />
                <span class="readiness-dot" aria-hidden="true">·</span>
                <span class="readiness-item aj-num">
                  工厂产能负荷 {{ readinessCapacityTotal }} 件/周（同步
                  {{ readinessCapacitySyncedRatio }}%）
                </span>
                <span class="readiness-dot" aria-hidden="true">·</span>
                <span class="readiness-item aj-num">
                  距截止 {{ readinessDeadlineLabel }}
                </span>
                <StatusBadge
                  v-if="detail.is_past_deadline"
                  status="danger"
                  pulse
                  label="已超截止"
                />
              </div>
            </div>

            <div class="detail-head__actions">
              <el-button
                v-perm="'product:live:submit'"
                plain
                data-testid="edit-session-items-btn"
                @click="openSubmitDrawer(true)"
              >
                补齐本场商品
              </el-button>
              <el-button
                v-perm="'product:live:audit'"
                type="primary"
                :icon="Check"
                :loading="auditing"
                data-testid="head-audit-btn"
                @click="handleHeadAudit"
              >
                批量准入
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
            :data="displayedItems as unknown as Record<string, unknown>[]"
            row-key="spu_code"
            :loading="loadingDetail"
            empty-text="该直播场次尚未添加商品"
          >
            <template #spuInfo="{ row }">
              <div class="spu-cell">
                <AjGarmentCell
                  :title="String(row.spu_name || row.standard_title || row.spu_code)"
                  :code="String(row.spu_code)"
                />
                <StatusBadge
                  v-if="row.promotion_paused === true"
                  status="danger"
                  pulse
                  label="已暂停推广"
                />
              </div>
            </template>

            <template #priceCheck="{ row }">
              <div class="metric-cell aj-num">
                <span
                  class="price-main"
                  :class="{
                    'is-price-break': isBelowFloorPrice(row as unknown as LiveScheduleItemDetail),
                  }"
                >
                  ¥ {{ row.live_planned_price ?? '未填' }}
                  <span
                    v-if="getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail)"
                    class="price-floor"
                  >
                    / ¥ {{ getEffectiveFloorPrice(row as unknown as LiveScheduleItemDetail) }}
                  </span>
                </span>
                <span
                  v-if="isBelowFloorPrice(row as unknown as LiveScheduleItemDetail)"
                  class="price-break-hint"
                >
                  低于大促底价
                </span>
                <StatusBadge
                  v-else-if="row.welfare_active"
                  status="success"
                  :label="`福利备案 ¥ ${row.welfare_price_min}`"
                />
                <StatusBadge
                  v-else-if="row.price_freeze_flag"
                  status="danger"
                  label="价格已冻结"
                />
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
                <span class="aj-num completion-pct">
                  {{ Number(row.field_completion_rate ?? 0) }}%
                </span>
              </div>
            </template>

            <template #capacity="{ row }">
              <div class="metric-cell aj-num">
                <span class="cap-main">
                  {{
                    row.supplier_weekly_capacity !== null &&
                      row.supplier_weekly_capacity !== undefined
                      ? `${row.supplier_weekly_capacity} 件/周`
                      : '未申报产能'
                  }}
                </span>
                <span class="sub-hint">
                  计划 {{ row.planned_stock_qty ?? '未填' }} / 可售
                  {{
                    row.inventory_snapshot_available
                      ? Math.max(0, Number(row.available_sellable_qty ?? 0))
                      : '—'
                  }}
                </span>
                <StatusBadge
                  v-if="isCapacitySyncedForItem(row as unknown as LiveScheduleItemDetail)"
                  status="success"
                  label="产能已同步"
                  :data-testid="`capacity-synced-${row.spu_code}`"
                />
              </div>
            </template>

            <template #auditStatus="{ row }">
              <div class="status-cell">
                <StatusBadge
                  :status="auditBadgeStatus(String(row.audit_status ?? ''))"
                  :label="auditStatusLabel(String(row.audit_status ?? ''))"
                  :pulse="row.audit_status === 'RETURNED_FIX'"
                  :data-testid="`audit-status-${row.spu_code}`"
                />
                <span
                  v-if="row.ticket_no"
                  class="sub-hint aj-num"
                  :data-testid="`chk054-ticket-${row.spu_code}`"
                >
                  督办 {{ row.ticket_no }}
                </span>
                <el-popover
                  v-if="extractItemCheckReasons(row as unknown as LiveScheduleItemDetail).length > 0"
                  placement="top"
                  :width="280"
                  trigger="hover"
                >
                  <template #reference>
                    <span class="reason-summary">
                      {{ extractItemCheckReasons(row as unknown as LiveScheduleItemDetail)[0] }}
                    </span>
                  </template>
                  <ul class="reason-popover-list">
                    <li
                      v-for="reason in extractItemCheckReasons(row as unknown as LiveScheduleItemDetail)"
                      :key="reason"
                    >
                      {{ reason }}
                    </li>
                  </ul>
                </el-popover>
              </div>
            </template>

            <template #actions>
              <el-table-column label="流转" width="138" align="right">
                <template #default="{ row }">
                  <button
                    v-if="row.audit_status === 'APPROVED_FOR_LIVE'"
                    type="button"
                    class="aj-flow-link aj-flow-link--accent"
                    :data-testid="`flow-reorder-${row.spu_code}`"
                    @click.stop="
                      goToFlow('/procurement/workbench', {
                        tab: 'liveTier',
                        spu: String(row.spu_code),
                      })
                    "
                  >
                    播后追单 →
                  </button>
                  <button
                    v-else
                    type="button"
                    class="aj-flow-link"
                    :data-testid="`flow-fix-spu-${row.spu_code}`"
                    @click.stop="goToFlow('/products/master', { spu: String(row.spu_code) })"
                  >
                    去主档补齐 ↗
                  </button>
                </template>
              </el-table-column>
            </template>
          </SmartBizTable>
        </template>

        <div v-else class="empty-detail">
          请从左侧选择一场直播排期，查看本场商品准入状态与工厂周产能协同。
        </div>
      </div>
    </div>

    <!-- 提报 / 补齐排期抽屉 -->
    <el-drawer
      v-model="submitDrawerVisible"
      title="提报与补齐直播排期商品"
      size="780px"
      data-testid="live-submit-drawer"
    >
      <div class="submit-body">
        <div
          v-if="pausedBlockError"
          class="paused-block-banner"
          role="alert"
          data-testid="paused-spu-42211-alert"
        >
          <div class="paused-block-banner__head">
            <el-icon><WarningFilled /></el-icon>
            <span class="paused-block-banner__title">暂停推广款硬拦截 (42211)</span>
          </div>
          <div class="paused-block-banner__body">
            {{ pausedBlockError.message }}
            <div v-if="pausedBlockError.paused_spu_codes.length > 0" class="paused-codes">
              被拦截款号：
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

        <el-row :gutter="16">
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label is-required">直播场次编码</label>
              <el-input
                v-model="submitForm.schedule_code"
                placeholder="如 LIVE-DY-20261226"
                data-testid="submit-schedule-code"
                @input="markDirty"
              />
            </div>
          </el-col>
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">直播渠道</label>
              <el-select v-model="submitForm.channel_code" @change="markDirty">
                <el-option label="抖音直播" value="DOUYIN" />
                <el-option label="天猫直播" value="TMALL" />
                <el-option label="视频号直播" value="WECHAT_VIDEO" />
                <el-option label="小红书直播" value="XIAOHONGSHU" />
              </el-select>
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="16">
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">预计开播时间</label>
              <el-input
                v-model="submitForm.live_start_at"
                placeholder="如 2026-12-26 19:00"
                @input="markDirty"
              />
            </div>
          </el-col>
          <el-col :xs="24" :sm="12">
            <div class="form-field">
              <label class="form-label">资料提报截止时间（留空默认开播前 24 小时）</label>
              <el-input
                v-model="submitForm.submit_deadline"
                placeholder="如 2026-12-25 19:00"
                @input="markDirty"
              />
            </div>
          </el-col>
        </el-row>

        <div class="items-head">
          <span class="items-head__title">上播商品明细与工厂周产能申报</span>
          <el-button plain :icon="Plus" @click="addSubmitRow"> 新增商品行 </el-button>
        </div>

        <div v-for="(row, idx) in submitForm.items" :key="idx" class="submit-item-card">
          <div class="submit-item-card__top">
            <span class="item-card-index aj-num">商品 #{{ idx + 1 }}</span>
            <el-button
              type="danger"
              text
              :icon="Delete"
              :disabled="submitForm.items.length <= 1"
              @click="removeSubmitRow(idx)"
            >
              移除
            </el-button>
          </div>
          <el-row :gutter="12">
            <el-col :span="8">
              <div class="form-field">
                <label class="form-label is-required">商品货号</label>
                <el-input
                  v-model="row.spu_code"
                  placeholder="SPU-2026AW-088"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :span="5">
              <div class="form-field">
                <label class="form-label">直播价 (元)</label>
                <el-input
                  v-model="row.live_planned_price"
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
                  :min="0"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
            <el-col :span="6">
              <div class="form-field">
                <label class="form-label">工厂周产能 (件/周)</label>
                <el-input-number
                  v-model="row.supplier_weekly_capacity"
                  :min="0"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
          </el-row>
          <div class="form-field mt-10">
            <label class="form-label">直播手卡卖点文案（自动核验极限词与材质依据）</label>
            <el-input
              v-model="row.handcard_selling_points"
              type="textarea"
              :rows="2"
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
            提交排期完整度核对
          </el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
/* 左侧 260px 场次轨道 */
.ls-session-rail {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.empty-sessions {
  padding: 24px 18px;
  text-align: center;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-3, #78736b);
}

.session-rail-card {
  width: 100%;
  border: 1.5px solid var(--aj-line, #e6e3de);
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface, #ffffff);
  padding: 16px 18px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 10px;
  box-shadow: var(--aj-e1);
  transition:
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    transform var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.session-rail-card:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
  transform: translateY(-1px);
}

.session-rail-card.is-active {
  border-color: var(--aj-cobalt, #2d5bff);
}

.session-rail-card__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.session-rail-card__date {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.session-rail-card__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.4;
}

.session-rail-card__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
  flex-wrap: wrap;
}

.returned-hint {
  color: var(--aj-risk-high-ink, #b42318);
  font-weight: 500;
}

/* 右侧单场详情主卡 */
.ls-detail-panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.detail-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  flex-wrap: wrap;
}

.detail-head__left {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.detail-head__title-row {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.detail-head__code {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.readiness-inline {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.readiness-item {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

.readiness-dot {
  color: var(--aj-line-strong, #d6d2cb);
}

.detail-head__actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.empty-detail {
  padding: 48px 24px;
  text-align: center;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-3, #78736b);
}

/* 进度条与表格单元格 */
.aj-bar-track {
  flex: 1;
  min-width: 64px;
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

.aj-bar-fill.is-sun {
  background-color: var(--aj-sun, #ffb800);
}

.aj-bar-fill.is-danger {
  background-color: var(--aj-risk-high, #e5484d);
}

.spu-cell,
.metric-cell,
.status-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.price-main,
.cap-main {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.price-floor {
  font-weight: 400;
  color: var(--aj-ink-3, #78736b);
}

.is-price-break,
.price-break-hint {
  color: var(--aj-risk-high-ink, #b42318);
}

.price-break-hint {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
}

.sub-hint {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.completion-inline {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
}

.completion-pct {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
  min-width: 36px;
  text-align: right;
}

.reason-summary {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-risk-high-ink, #b42318);
  cursor: pointer;
  max-width: 170px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.reason-popover-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.6;
}

/* 气泡面板 */
.filter-popover,
.audit-popover {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 4px;
}

.filter-popover__actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.audit-popover__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.audit-popover__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.audit-popover__pills,
.synced-cap-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.synced-cap-chip {
  font-size: var(--aj-fs-caption, 12px);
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
  padding: 8px 10px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  font-size: var(--aj-fs-caption, 12px);
}

.rejected-spu-code {
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.rejected-reasons {
  color: var(--aj-risk-high-ink, #b42318);
}

/* 提报抽屉 */
.submit-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.paused-block-banner {
  padding: 14px 16px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.32);
  color: var(--aj-risk-high-ink, #b42318);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.paused-block-banner__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
}

.paused-block-banner__title {
  font-weight: 600;
}

.paused-block-banner__body {
  font-size: var(--aj-fs-body, 14px);
  line-height: 1.6;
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
}

.items-head__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.submit-item-card {
  padding: 16px 18px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
}

.submit-item-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.item-card-index {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-label {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.form-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.mt-10 {
  margin-top: 10px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
