<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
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
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const severityTab = ref<'' | AlertSeverity>('')
const loadingQueue = ref<boolean>(false)
const queueRows = ref<AlertTicketItem[]>([])
const queueError = ref<string>('')

const loadingTicket = ref<boolean>(false)
const activeTicket = ref<AlertTicketItem | null>(null)
const detailError = ref<string>('')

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
  { value: 'HIGH', label: '红灯' },
  { value: 'MEDIUM', label: '黄灯' },
  { value: 'LOW', label: '蓝灯' },
]

const activeRedCount = computed<number>(
  () => queueRows.value.filter((item) => (item.severity_level || '').toUpperCase() === 'HIGH').length,
)

const isTerminal = computed<boolean>(() => {
  const st = activeTicket.value?.ticket_status ?? ''
  return st === 'CLOSED' || st === 'FALSE_POSITIVE_ARCHIVED'
})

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

const isDualSignRule = computed<boolean>(() => {
  const t = activeTicket.value
  return Boolean(
    t && (t.requires_compliance_dual_sign || t.rule_code === 'CHK-021' || t.rule_code === 'CHK-011'),
  )
})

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
    actionSuccess.value = `已下发督办并推企微 (${res.im_push_status}) · 责任人 ${res.assignee_name}`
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
    actionError.value = '职责分离 (40303)：提交整改人禁止本人自审复核'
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
      ? res.note || '第 1 棒初审已签章，待合规专员完成第 2 棒双签消警'
      : `复核成功 -> ${res.current_status}`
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
    void router.push('/cockpit')
  } else {
    void router.push('/alerts')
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
        <strong>红黄蓝督办</strong>
        <span class="h5-sub">{{ authStore.user?.name || '管理层' }} · {{ authStore.user?.dept_name || '' }}</span>
      </div>
      <el-button circle size="small" :icon="Refresh" :loading="loadingQueue" @click="loadQueue" />
    </header>

    <main class="h5-main">
      <!-- 顶部炭黑红灯计数条 -->
      <div class="h5-hero-pill aj-num">
        <span class="h5-hero-dot" :class="{ 'aj-breathe-dot': activeRedCount > 0 }" />
        <span>活跃红灯 {{ activeRedCount }} 单 · 队列共 {{ queueRows.length }} 单</span>
      </div>

      <!-- 企微卡片直达工单详情与一键操作 -->
      <section v-if="activeTicket" class="aj-card h5-detail-card" data-testid="h5-active-ticket-card">
        <div class="h5-row-between">
          <strong class="aj-mono" data-testid="h5-ticket-no">{{ activeTicket.ticket_no }}</strong>
          <StatusBadge
            :status="statusToBadge(activeTicket.ticket_status)"
            :label="formatAlertStatusLabel(activeTicket.ticket_status)"
          />
        </div>

        <div class="h5-badges-line">
          <SlaCountdownBadge
            :severity-level="activeTicket.severity_level"
            :sla-deadline="activeTicket.sla_deadline"
            :is-overdue="activeTicket.is_overdue"
            :ticket-status="activeTicket.ticket_status"
            compact
          />
          <AjChannelChip v-if="extractChannel(activeTicket)" :channel="extractChannel(activeTicket)" size="sm" />
        </div>

        <p class="h5-summary">{{ activeTicket.error_summary }}</p>
        <div class="h5-meta">
          {{ activeTicket.rule_code }} · {{ activeTicket.dept_name }} · 对象 {{ activeTicket.target_entity_key }}
        </div>

        <div v-if="isDualSignRule" class="h5-dual-strip" data-testid="h5-dual-sign-strip">
          <span>第 1 棒主管：{{ activeTicket.reviewer_user_id ? '已签' : '待签' }}</span>
          <span>第 2 棒合规：{{ activeTicket.compliance_reviewer_id ? '已签' : '待签' }}</span>
        </div>

        <div v-if="actionError" class="h5-error-box" data-testid="h5-action-error">
          {{ actionError }}
        </div>
        <div v-if="actionSuccess" class="h5-success-box" data-testid="h5-action-success">
          {{ actionSuccess }}
        </div>

        <!-- 移动端一键督办 (API-004) -->
        <div
          v-if="!isTerminal"
          v-perm="'cockpit:alerts:supervise'"
          class="h5-action-block"
          data-testid="h5-supervise-block"
        >
          <div class="h5-block-title">一键督办 (API-004)</div>
          <el-input
            v-model="superviseComment"
            type="textarea"
            :rows="2"
            placeholder="输入督办指令（企微直推责任人）"
            data-testid="h5-supervise-input"
          />
          <el-button
            type="primary"
            :icon="Promotion"
            :loading="submitting"
            style="width: 100%"
            data-testid="h5-supervise-submit-btn"
            @click="handleH5Supervise"
          >
            一键督办
          </el-button>
        </div>

        <!-- 移动端整改留痕提交 -->
        <div v-if="canRectify" class="h5-action-block" data-testid="h5-rectify-block">
          <div class="h5-block-title">
            责任人提交整改{{ activeTicket.rule_code === 'CHK-021' ? ' (CHK-021 必传改前+改后 2 图)' : '' }}
          </div>
          <el-input
            v-model="rectifyForm.comment"
            type="textarea"
            :rows="2"
            placeholder="整改说明（不少于 10 字）"
            data-testid="h5-rectify-comment"
          />
          <el-input
            v-for="(_, idx) in rectifyForm.attachment_urls"
            :key="idx"
            v-model="rectifyForm.attachment_urls[idx]"
            size="small"
            :placeholder="`截图凭证 ${idx + 1} URL`"
          />
          <div class="h5-btn-row">
            <el-button size="small" plain :icon="Plus" @click="rectifyForm.attachment_urls.push('')">
              加图
            </el-button>
            <el-button
              type="primary"
              size="small"
              :icon="Check"
              :loading="submitting"
              data-testid="h5-rectify-submit-btn"
              @click="handleH5Rectify"
            >
              提交整改
            </el-button>
          </div>
        </div>

        <!-- 移动端双签复核 -->
        <div v-if="!isTerminal && hasReviewPerm" class="h5-action-block" data-testid="h5-review-block">
          <div class="h5-block-title">主管 / 合规双签复核</div>
          <div v-if="isSelfAssignee" class="h5-error-box">
            职责分离 (40303)：责任人本人禁止自审复核
          </div>
          <el-input v-model="reviewComment" size="small" placeholder="复核或驳回说明" />
          <div class="h5-btn-row">
            <el-button
              type="primary"
              size="small"
              :icon="Check"
              :disabled="isSelfAssignee"
              :loading="submitting"
              data-testid="h5-approve-btn"
              @click="handleH5Review('APPROVE_CLOSE')"
            >
              通过 / 双签
            </el-button>
            <el-button
              size="small"
              plain
              :icon="Close"
              :disabled="isSelfAssignee"
              :loading="submitting"
              data-testid="h5-reject-btn"
              @click="handleH5Review('REJECT_REOPEN')"
            >
              驳回重改
            </el-button>
          </div>
        </div>
      </section>

      <el-alert v-if="detailError" :title="detailError" type="error" show-icon />
      <div v-if="loadingTicket" class="h5-meta">正在加载工单详情...</div>

      <!-- 移动端红黄蓝筛选与活跃工单列表 -->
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
            <strong class="aj-mono">{{ item.ticket_no }}</strong>
            <SlaCountdownBadge
              :severity-level="item.severity_level"
              :sla-deadline="item.sla_deadline"
              :is-overdue="item.is_overdue"
              :ticket-status="item.ticket_status"
              compact
            />
          </div>
          <div class="h5-summary">{{ item.error_summary }}</div>
          <div class="h5-row-between">
            <span class="h5-meta">
              {{ item.rule_code }} · {{ item.dept_name }} · {{ formatAlertStatusLabel(item.ticket_status) }}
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
  font-size: 15px;
  color: var(--aj-ink, #1f1f1f);
}

.h5-sub {
  font-size: 11px;
  color: var(--aj-ink-3, #78736b);
}

.h5-main {
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.h5-hero-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  align-self: flex-start;
  height: 30px;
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
  padding: 16px;
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 10px;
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
  font-size: 13.5px;
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.5;
}

.h5-meta {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.h5-dual-strip {
  display: flex;
  justify-content: space-between;
  padding: 8px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-cobalt-tint, #e8eeff);
  font-size: 12px;
  color: var(--aj-cobalt-ink, #1f45d6);
  font-weight: 600;
}

.h5-action-block {
  padding-top: 10px;
  border-top: 1px solid var(--aj-grid, #efede9);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.h5-block-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.h5-btn-row {
  display: flex;
  gap: 8px;
}

.h5-error-box {
  padding: 9px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: 12.5px;
}

.h5-success-box {
  padding: 9px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  color: var(--aj-emerald-ink, #00785b);
  font-size: 12.5px;
}

.h5-queue-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.h5-seg-wrap {
  display: flex;
  justify-content: center;
}
</style>
