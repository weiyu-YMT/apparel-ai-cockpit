<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft, Check, Close, Plus, Promotion, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  extractDualLoopCloseError,
  extractDualSignRequiredError,
  extractMissingEvidenceError,
  extractRedSlaWindowError,
  extractSelfReviewError,
  formatAlertStatusLabel,
  getAlertDetail,
  listAlerts,
  rectifyOrReviewAlert,
  superviseAlert,
  type AlertSeverity,
  type AlertTicketItem,
} from '@/api/alerts'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

type H5ActionKey = 'supervise' | 'rectify' | 'review'

const route = useRoute()
const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const severityTab = ref<'' | AlertSeverity>('')
const loadingQueue = ref<boolean>(false)
const queueRows = ref<AlertTicketItem[]>([])
const queueError = ref<string>('')

const loadingTicket = ref<boolean>(false)
const activeTicket = ref<AlertTicketItem | null>(null)
const detailError = ref<string>('')
const activeH5Action = ref<H5ActionKey>('supervise')

const submitting = ref<boolean>(false)
const actionError = ref<string>('')
const actionSuccess = ref<string>('')

const superviseComment = ref<string>('')
const rectifyForm = reactive({
  comment: '',
  attachment_urls: ['', ''] as string[],
})
const reviewComment = ref<string>('')

const sevOptions: AjSegmentedOption[] = [
  { value: '', label: '全部' },
  { value: 'HIGH', label: '高风险' },
  { value: 'MEDIUM', label: '中风险' },
  { value: 'LOW', label: '低风险' },
]

const activeRedCount = computed<number>(
  () => queueRows.value.filter((item) => (item.severity_level || '').toUpperCase() === 'HIGH').length,
)

const isTerminal = computed<boolean>(() => {
  const st = activeTicket.value?.ticket_status ?? ''
  return st === 'CLOSED' || st === 'FALSE_POSITIVE_ARCHIVED'
})

const canSupervise = computed<boolean>(
  () => !isTerminal.value && authStore.hasPerm('cockpit:alerts:supervise'),
)

const canRectify = computed<boolean>(() => {
  const st = activeTicket.value?.ticket_status ?? ''
  return ['DETECTED', 'DISPATCHED', 'RECTIFYING', 'REJECTED_REOPEN'].includes(st)
})

const isSelfAssignee = computed<boolean>(() => {
  const uid = authStore.user?.user_id
  const assigneeId = activeTicket.value?.assignee_user_id
  return typeof uid === 'number' && typeof assigneeId === 'number' && uid === assigneeId
})

const hasReviewPerm = computed<boolean>(() =>
  authStore.hasPerm([
    'cockpit:alerts:review',
    'cockpit:alerts:compliance_review',
    'cockpit:alerts:supervise',
  ]),
)

const canReview = computed<boolean>(() => !isTerminal.value && hasReviewPerm.value)

const availableH5Actions = computed<AjSegmentedOption[]>(() => {
  const list: AjSegmentedOption[] = []
  if (canSupervise.value) list.push({ value: 'supervise', label: '督办' })
  if (canRectify.value) list.push({ value: 'rectify', label: '提交整改' })
  if (canReview.value) list.push({ value: 'review', label: '复核' })
  return list
})

function pickDefaultAction(t: AlertTicketItem): H5ActionKey {
  if (t.ticket_status === 'PENDING_REVIEW' && canReview.value) return 'review'
  if (canSupervise.value) return 'supervise'
  if (canRectify.value) return 'rectify'
  return 'review'
}

const isDualSignRule = computed<boolean>(() => {
  const t = activeTicket.value
  return Boolean(
    t && (t.requires_compliance_dual_sign || t.rule_code === 'CHK-021' || t.rule_code === 'CHK-011'),
  )
})

function severityLabel(level: string): string {
  const upper = (level || '').toUpperCase()
  if (upper === 'HIGH') return '高风险'
  if (upper === 'MEDIUM') return '中风险'
  return '低风险'
}

function severityPillClass(level: string): string {
  const upper = (level || '').toUpperCase()
  if (upper === 'HIGH') return 'aj-pill--danger'
  if (upper === 'MEDIUM') return 'aj-pill--warning'
  return 'aj-pill--info'
}

function extractChannel(item: AlertTicketItem): string {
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

async function loadQueue(): Promise<void> {
  loadingQueue.value = true
  queueError.value = ''
  try {
    const data = await listAlerts({
      severity: severityTab.value || undefined,
      active_only: true,
      page: 1,
      page_size: 20,
    })
    queueRows.value = data.records
  } catch (err: unknown) {
    queueError.value = err instanceof Error ? err.message : '加载移动端异常队列失败'
  } finally {
    loadingQueue.value = false
  }
}

function handleSeverityChange(val: string | number): void {
  severityTab.value = (val as '' | AlertSeverity) ?? ''
  void loadQueue()
}

async function selectTicket(ticketNo: string, preserveNotice = false): Promise<void> {
  loadingTicket.value = true
  detailError.value = ''
  if (!preserveNotice) {
    actionError.value = ''
    actionSuccess.value = ''
  }
  try {
    const detail = await getAlertDetail(ticketNo)
    activeTicket.value = detail
    superviseComment.value = ''
    reviewComment.value = ''
    rectifyForm.comment = ''
    rectifyForm.attachment_urls = detail.rule_code === 'CHK-021' ? ['', ''] : ['']
    activeH5Action.value = pickDefaultAction(detail)
  } catch (err: unknown) {
    detailError.value = err instanceof Error ? err.message : '加载工单详情失败'
  } finally {
    loadingTicket.value = false
  }
}

async function handleH5Supervise(): Promise<void> {
  if (!activeTicket.value) {
    return
  }
  actionError.value = ''
  actionSuccess.value = ''
  const comment = superviseComment.value.trim()
  if (comment.length < 2) {
    actionError.value = '请填写不少于 2 个字的督办指令'
    return
  }
  submitting.value = true
  const no = activeTicket.value.ticket_no
  try {
    const res = await superviseAlert(no, {
      supervise_comment: comment,
      version: activeTicket.value.version,
    })
    actionSuccess.value = `督办已通知 ${res.assignee_name}（企微推送：${res.im_push_status}）`
    superviseComment.value = ''
    ElMessage.success('移动端督办已生效')
    await selectTicket(no, true)
    await loadQueue()
  } catch (err: unknown) {
    actionError.value =
      extractRedSlaWindowError(err) || (err instanceof Error ? err.message : '移动端督办失败')
  } finally {
    submitting.value = false
  }
}

async function handleH5Rectify(): Promise<void> {
  if (!activeTicket.value) {
    return
  }
  actionError.value = ''
  actionSuccess.value = ''
  submitting.value = true
  const no = activeTicket.value.ticket_no
  try {
    await rectifyOrReviewAlert(no, {
      action: 'SUBMIT_RECTIFY',
      comment: rectifyForm.comment.trim(),
      attachment_urls: rectifyForm.attachment_urls.map((u) => u.trim()).filter((u) => u.length > 0),
      version: activeTicket.value.version,
    })
    actionSuccess.value = '整改留痕已提交，待部门主管复核'
    await selectTicket(no, true)
    await loadQueue()
  } catch (err: unknown) {
    actionError.value =
      extractMissingEvidenceError(err) ||
      extractDualLoopCloseError(err) ||
      (err instanceof Error ? err.message : '提交整改失败')
  } finally {
    submitting.value = false
  }
}

async function handleH5Review(action: 'APPROVE_CLOSE' | 'REJECT_REOPEN'): Promise<void> {
  if (!activeTicket.value) {
    return
  }
  actionError.value = ''
  actionSuccess.value = ''
  if (isSelfAssignee.value) {
    actionError.value = '职责分离保护：责任人本人不可自审复核'
    return
  }
  submitting.value = true
  const no = activeTicket.value.ticket_no
  try {
    const res = await rectifyOrReviewAlert(no, {
      action,
      comment: reviewComment.value.trim(),
      version: activeTicket.value.version,
    })
    actionSuccess.value = res.dual_sign_pending
      ? res.note || '第 1 棒初审已签章，待合规专员完成复核消警'
      : '复核处理已生效'
    await selectTicket(no, true)
    await loadQueue()
  } catch (err: unknown) {
    actionError.value =
      extractSelfReviewError(err) ||
      extractDualSignRequiredError(err) ||
      extractMissingEvidenceError(err) ||
      extractDualLoopCloseError(err) ||
      (err instanceof Error ? err.message : '移动端复核失败')
  } finally {
    submitting.value = false
  }
}

function goDesktop(): void {
  if (authStore.hasPerm('cockpit:overview:read')) {
    void goToFlow('/cockpit')
  } else {
    void goToFlow('/alerts')
  }
}

onMounted(() => {
  const qTicket = typeof route.query.ticket_no === 'string' ? route.query.ticket_no.trim() : ''
  if (qTicket) {
    void selectTicket(qTicket)
  }
  void loadQueue()
})
</script>

<template>
  <div class="h5-shell" data-testid="wecom-alert-supervise-h5">
    <header class="h5-header">
      <button type="button" class="h5-back-btn" @click="goDesktop">
        <el-icon><ArrowLeft /></el-icon>
        <span>桌面端</span>
      </button>
      <div class="h5-title-block">
        <span class="h5-title">异常督办</span>
        <span class="h5-sub">{{ authStore.user?.name || '管理层' }} · {{ authStore.user?.dept_name || '' }}</span>
      </div>
      <el-button circle :icon="Refresh" :loading="loadingQueue" @click="loadQueue" />
    </header>

    <main class="h5-main">
      <!-- 顶部炭黑计数条 -->
      <div class="h5-hero-pill aj-num">
        <span class="h5-hero-dot" :class="{ 'aj-breathe-dot': activeRedCount > 0 }" />
        <span>高风险 {{ activeRedCount }} 单 · 待处理 {{ queueRows.length }} 单</span>
      </div>

      <!-- 企微卡片聚焦处理区（单次仅展示一个焦点操作） -->
      <section v-if="activeTicket" class="aj-card h5-detail-card" data-testid="h5-active-ticket-card">
        <div class="h5-row-between">
          <div class="h5-badges-line">
            <span class="aj-pill" :class="severityPillClass(activeTicket.severity_level)">
              <span
                class="aj-pill__dot"
                :class="{ 'aj-breathe-dot': activeTicket.severity_level === 'HIGH' && !isTerminal }"
                aria-hidden="true"
              />
              {{ severityLabel(activeTicket.severity_level) }}
            </span>
            <AjChannelChip v-if="extractChannel(activeTicket)" :channel="extractChannel(activeTicket)" size="sm" />
          </div>
          <StatusBadge
            :status="statusToBadge(activeTicket.ticket_status)"
            :label="formatAlertStatusLabel(activeTicket.ticket_status)"
          />
        </div>

        <p class="h5-summary">{{ activeTicket.error_summary }}</p>

        <div class="h5-meta">
          <span class="aj-mono" data-testid="h5-ticket-no">{{ activeTicket.ticket_no }}</span>
          <span>· {{ activeTicket.dept_name }} · 截止 {{ formatHumanTime(activeTicket.sla_deadline) }}</span>
        </div>

        <div v-if="isDualSignRule" class="h5-dual-strip" data-testid="h5-dual-sign-strip">
          <span>主管初审：{{ activeTicket.reviewer_user_id ? '已签章' : '待初审' }}</span>
          <span>合规二签：{{ activeTicket.compliance_reviewer_id ? '已消警' : '待二签' }}</span>
        </div>

        <div v-if="actionError" class="h5-error-box" data-testid="h5-action-error">
          {{ actionError }}
        </div>
        <div v-if="actionSuccess" class="h5-success-box" data-testid="h5-action-success">
          {{ actionSuccess }}
        </div>

        <!-- 单步聚焦切换器 -->
        <div v-if="!isTerminal && availableH5Actions.length > 1" class="h5-action-switch">
          <AjSegmented
            v-model="activeH5Action"
            :options="availableH5Actions"
            size="sm"
            aria-label="选择处理操作"
          />
        </div>

        <!-- 焦点动作 1: 一键督办 -->
        <div
          v-if="activeH5Action === 'supervise' && canSupervise"
          class="h5-action-block"
          data-testid="h5-supervise-block"
        >
          <el-input
            v-model="superviseComment"
            type="textarea"
            :rows="2"
            placeholder="输入督办要求，将同步推送企微提醒"
            data-testid="h5-supervise-input"
          />
          <el-button
            type="primary"
            size="large"
            :icon="Promotion"
            :loading="submitting"
            style="width: 100%"
            data-testid="h5-supervise-submit-btn"
            @click="handleH5Supervise"
          >
            一键督办
          </el-button>
        </div>

        <!-- 焦点动作 2: 责任人提交整改 -->
        <div
          v-else-if="activeH5Action === 'rectify' && canRectify"
          class="h5-action-block"
          data-testid="h5-rectify-block"
        >
          <div v-if="activeTicket.rule_code === 'CHK-021'" class="h5-meta">
            成分核对高风险项需上传改前与改后至少 2 张凭证
          </div>
          <el-input
            v-model="rectifyForm.comment"
            type="textarea"
            :rows="2"
            placeholder="填写整改动作与复核结果"
            data-testid="h5-rectify-comment"
          />
          <el-input
            v-for="(_, idx) in rectifyForm.attachment_urls"
            :key="idx"
            v-model="rectifyForm.attachment_urls[idx]"
            :placeholder="`截图凭证 ${idx + 1} 链接`"
          />
          <div class="h5-btn-row">
            <el-button plain :icon="Plus" @click="rectifyForm.attachment_urls.push('')">
              加图
            </el-button>
            <el-button
              type="primary"
              :icon="Check"
              :loading="submitting"
              style="flex: 1"
              data-testid="h5-rectify-submit-btn"
              @click="handleH5Rectify"
            >
              提交整改
            </el-button>
          </div>
        </div>

        <!-- 焦点动作 3: 双签复核 -->
        <div
          v-else-if="activeH5Action === 'review' && canReview"
          class="h5-action-block"
          data-testid="h5-review-block"
        >
          <div v-if="isSelfAssignee" class="h5-error-box">
            职责分离保护：责任人本人不可自审复核
          </div>
          <el-input v-model="reviewComment" placeholder="填写复核通过或驳回说明" />
          <div class="h5-btn-row">
            <el-button
              plain
              :icon="Close"
              :disabled="isSelfAssignee"
              :loading="submitting"
              data-testid="h5-reject-btn"
              @click="handleH5Review('REJECT_REOPEN')"
            >
              驳回重改
            </el-button>
            <el-button
              type="primary"
              :icon="Check"
              :disabled="isSelfAssignee"
              :loading="submitting"
              style="flex: 1"
              data-testid="h5-approve-btn"
              @click="handleH5Review('APPROVE_CLOSE')"
            >
              {{ isDualSignRule ? '签章通过' : '复核闭环' }}
            </el-button>
          </div>
        </div>
      </section>

      <el-alert v-if="detailError" :title="detailError" type="error" show-icon />
      <div v-if="loadingTicket" class="h5-meta">正在加载工单详情...</div>

      <!-- 移动端待处理工单队列 -->
      <section class="h5-queue-section">
        <div class="h5-seg-wrap">
          <AjSegmented
            :model-value="severityTab"
            :options="sevOptions"
            tone="dark"
            size="sm"
            aria-label="移动端预警筛选"
            @change="handleSeverityChange"
          />
        </div>

        <el-alert v-if="queueError" :title="queueError" type="error" show-icon />

        <div
          v-for="item in queueRows"
          :key="item.ticket_no"
          class="aj-card h5-queue-card"
          :class="{ 'is-selected': activeTicket?.ticket_no === item.ticket_no }"
          :data-testid="`h5-queue-card-${item.ticket_no}`"
          @click="selectTicket(item.ticket_no)"
        >
          <div class="h5-row-between">
            <span class="aj-pill" :class="severityPillClass(item.severity_level)">
              <span
                class="aj-pill__dot"
                :class="{ 'aj-breathe-dot': item.severity_level === 'HIGH' }"
                aria-hidden="true"
              />
              {{ severityLabel(item.severity_level) }}
            </span>
            <span class="h5-meta aj-num">截止 {{ formatHumanTime(item.sla_deadline) }}</span>
          </div>
          <div class="h5-summary">{{ item.error_summary }}</div>
          <div class="h5-row-between">
            <span class="h5-meta">
              {{ item.dept_name }} · {{ formatAlertStatusLabel(item.ticket_status) }}
            </span>
            <AjChannelChip v-if="extractChannel(item)" :channel="extractChannel(item)" size="sm" />
          </div>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
.h5-shell {
  max-width: 520px;
  min-height: 100vh;
  margin: 0 auto;
  background-color: var(--aj-canvas, #eceae6);
  display: flex;
  flex-direction: column;
}

.h5-header {
  position: sticky;
  top: 0;
  z-index: 10;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 16px;
  background-color: var(--aj-surface, #ffffff);
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.h5-back-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 0;
  background: transparent;
  color: var(--aj-ink-2, #5f5a53);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
}

.h5-title-block {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}

.h5-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.h5-sub {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.h5-main {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.h5-hero-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  align-self: flex-start;
  height: 32px;
  padding: 0 14px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-hero, #1c1d1f);
  color: var(--aj-on-hero, #ffffff);
  font-size: 12px;
  font-weight: 500;
}

.h5-hero-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: var(--aj-risk-high, #e5484d);
}

.h5-detail-card,
.h5-queue-card {
  padding: 18px;
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.h5-queue-card {
  cursor: pointer;
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.h5-queue-card.is-selected {
  border-color: var(--aj-ink, #1f1f1f);
  box-shadow: var(--aj-e2);
}

.h5-row-between,
.h5-badges-line {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.h5-summary {
  margin: 0;
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.55;
}

.h5-meta {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.h5-dual-strip {
  display: flex;
  justify-content: space-between;
  padding: 10px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-cobalt-tint, #e8eeff);
  font-size: 12px;
  color: var(--aj-cobalt-ink, #1f45d6);
  font-weight: 500;
}

.h5-action-switch {
  padding-top: 8px;
  border-top: 1px solid var(--aj-grid, #efede9);
}

.h5-action-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.h5-btn-row {
  display: flex;
  gap: 10px;
}

.h5-error-box {
  padding: 10px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: 13px;
}

.h5-success-box {
  padding: 10px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  color: var(--aj-emerald-ink, #00785b);
  font-size: 13px;
}

.h5-queue-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.h5-seg-wrap {
  display: flex;
  justify-content: center;
}
</style>
