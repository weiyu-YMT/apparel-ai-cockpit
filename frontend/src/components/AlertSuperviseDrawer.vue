<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { Check, Close, Delete, Plus, Promotion } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  extractDualLoopCloseError,
  extractDualSignRequiredError,
  extractMissingEvidenceError,
  extractRedSlaWindowError,
  extractSelfReviewError,
  formatAlertStatusLabel,
  getAlertDetail,
  rectifyOrReviewAlert,
  superviseAlert,
  type AlertTicketItem,
  type AlertWorkflowAction,
} from '@/api/alerts'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { isSensitiveCostProp } from '@/utils/costMasking'
import {
  formatHumanTime,
  resolveAlertSourceRoute,
  useCrossPageFlow,
} from '@/utils/crossPageFlows'

type ActionStageKey = 'supervise' | 'rectify' | 'review'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    ticketNo: string | null
    initialTicket?: AlertTicketItem | null
  }>(),
  {
    initialTicket: null,
  },
)

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'updated', ticket: AlertTicketItem): void
}>()

const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const drawerVisible = computed<boolean>({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val),
})

const loading = ref<boolean>(false)
const loadError = ref<string>('')
const ticket = ref<AlertTicketItem | null>(null)
const historyExpanded = ref<boolean>(false)
const activeActionStage = ref<ActionStageKey>('supervise')

// 1. 督办表单
const superviseSubmitting = ref<boolean>(false)
const supervise42201Error = ref<string>('')
const superviseError = ref<string>('')
const superviseSuccessMsg = ref<string>('')
const superviseForm = reactive({
  supervise_comment: '',
  assignee_user_id: null as number | null,
  sla_deadline: '',
})

// 2. 整改提交表单
const rectifySubmitting = ref<boolean>(false)
const rectifyDirty = ref<boolean>(false)
const rectify42206Error = ref<string>('')
const rectify42207Error = ref<string>('')
const rectifyError = ref<string>('')
const rectifyForm = reactive({
  comment: '',
  attachment_urls: [''] as string[],
  linked_script_id: null as number | null,
})

// 3. 复核与双签闭环表单
const reviewSubmitting = ref<boolean>(false)
const review40303Error = ref<string>('')
const review40304Error = ref<string>('')
const review42206Error = ref<string>('')
const review42207Error = ref<string>('')
const reviewError = ref<string>('')
const dualSignPendingNotice = ref<string>('')
const reviewForm = reactive({
  comment: '',
  linked_script_id: null as number | null,
})

const rectifyUnsavedGuard = useUnsavedGuard({
  formKey: 'page003:alert-rectify-draft',
  label: '异常工单整改提交草稿',
  isDirty: () => drawerVisible.value && rectifyDirty.value,
  getDraftPayload: () => ({
    ticket_no: ticket.value?.ticket_no ?? props.ticketNo ?? '',
    comment: rectifyForm.comment,
    attachment_urls: rectifyForm.attachment_urls,
  }),
})

const isTerminalTicket = computed<boolean>(() => {
  const st = ticket.value?.ticket_status ?? ''
  return st === 'CLOSED' || st === 'FALSE_POSITIVE_ARCHIVED'
})

const canSupervise = computed<boolean>(
  () => !isTerminalTicket.value && authStore.hasPerm('cockpit:alerts:supervise'),
)

const canSubmitRectify = computed<boolean>(() => {
  const st = ticket.value?.ticket_status ?? ''
  return ['DETECTED', 'DISPATCHED', 'RECTIFYING', 'REJECTED_REOPEN'].includes(st)
})

const requiresDualSign = computed<boolean>(() => {
  const t = ticket.value
  if (!t) {
    return false
  }
  return (
    t.requires_compliance_dual_sign ||
    t.rule_code === 'CHK-021' ||
    t.rule_code === 'CHK-011'
  )
})

const isChk021 = computed<boolean>(() => ticket.value?.rule_code === 'CHK-021')
const isChk036 = computed<boolean>(() => ticket.value?.rule_code === 'CHK-036')

const minRequiredScreenshots = computed<number>(() => {
  if (!ticket.value) {
    return 0
  }
  if (ticket.value.rule_code === 'CHK-021') {
    return 2
  }
  if (ticket.value.severity_level === 'HIGH') {
    return 1
  }
  return 0
})

/**
 * 防自审职责分离：提交整改责任人本人禁用复核闭环按钮
 */
const isSelfAssignee = computed<boolean>(() => {
  const uid = authStore.user?.user_id
  const assigneeId = ticket.value?.assignee_user_id
  return typeof uid === 'number' && typeof assigneeId === 'number' && uid === assigneeId
})

const hasAnyReviewPerm = computed<boolean>(() =>
  authStore.hasPerm([
    'cockpit:alerts:review',
    'cockpit:alerts:compliance_review',
    'cockpit:alerts:supervise',
  ]),
)

const canReview = computed<boolean>(() => !isTerminalTicket.value && hasAnyReviewPerm.value)

const availableStageOptions = computed<AjSegmentedOption[]>(() => {
  const list: AjSegmentedOption[] = []
  if (canSupervise.value) {
    list.push({ value: 'supervise', label: '下发督办', testId: 'stage-tab-supervise' })
  }
  if (canSubmitRectify.value) {
    list.push({ value: 'rectify', label: '提交整改', testId: 'stage-tab-rectify' })
  }
  if (canReview.value) {
    list.push({ value: 'review', label: '复核消警', testId: 'stage-tab-review' })
  }
  return list
})

function resolveDefaultActionStage(t: AlertTicketItem | null): ActionStageKey {
  const st = t?.ticket_status ?? ''
  if (st === 'PENDING_REVIEW' && canReview.value) {
    return 'review'
  }
  if (canSupervise.value) {
    return 'supervise'
  }
  if (canSubmitRectify.value) {
    return 'rectify'
  }
  if (canReview.value) {
    return 'review'
  }
  return 'supervise'
}

const sourceFlowTarget = computed(() => {
  const t = ticket.value
  if (!t) return null
  return resolveAlertSourceRoute(t.rule_code, t.target_entity_type, t.target_entity_key)
})

const EVIDENCE_KEY_LABELS: Record<string, string> = {
  channel: '所属渠道',
  channel_code: '所属渠道',
  platform: '投放渠道',
  tag_composition: '吊牌标准成分',
  claimed: '线上页面文案',
  standard: '基线标准',
  expected: '基线标准',
  actual: '线上实采快照',
  online: '线上页面快照',
  price: '当前标价',
  floor_price: '控价底线',
  spu_code: '款号',
}

interface VisualDiffPair {
  baselineLabel: string
  baselineValue: string
  onlineLabel: string
  onlineValue: string
}

const visualDiffPair = computed<VisualDiffPair | null>(() => {
  const snap = ticket.value?.ai_evidence_snapshot_json
  if (!snap || typeof snap !== 'object') {
    return null
  }
  const obj = snap as Record<string, unknown>
  const baselineKey = ['tag_composition', 'standard', 'expected', 'floor_price'].find(
    (k) => k in obj && !(authStore.maskCostPrice && isSensitiveCostProp(k)),
  )
  const onlineKey = ['claimed', 'actual', 'online', 'price'].find(
    (k) => k in obj && !(authStore.maskCostPrice && isSensitiveCostProp(k)),
  )
  if (!baselineKey || !onlineKey) {
    return null
  }
  return {
    baselineLabel: EVIDENCE_KEY_LABELS[baselineKey] ?? '基线标准',
    baselineValue: String(obj[baselineKey] ?? '—'),
    onlineLabel: EVIDENCE_KEY_LABELS[onlineKey] ?? '线上快照',
    onlineValue: String(obj[onlineKey] ?? '—'),
  }
})

const safeEvidenceEntries = computed<Array<{ key: string; label: string; value: string }>>(() => {
  const snap = ticket.value?.ai_evidence_snapshot_json
  if (!snap || typeof snap !== 'object') {
    return []
  }
  const hiddenPairKeys = visualDiffPair.value
    ? new Set(['tag_composition', 'standard', 'expected', 'floor_price', 'claimed', 'actual', 'online', 'price', 'channel', 'channel_code'])
    : new Set(['channel', 'channel_code'])

  const out: Array<{ key: string; label: string; value: string }> = []
  for (const [key, val] of Object.entries(snap)) {
    if (hiddenPairKeys.has(key)) {
      continue
    }
    if (authStore.maskCostPrice && isSensitiveCostProp(key)) {
      continue
    }
    const text =
      val === null || val === undefined
        ? '—'
        : typeof val === 'object'
          ? JSON.stringify(val)
          : String(val)
    out.push({ key, label: EVIDENCE_KEY_LABELS[key] ?? key, value: text })
  }
  return out
})

const evidenceChannel = computed<string>(() => {
  const snap = ticket.value?.ai_evidence_snapshot_json
  if (!snap || typeof snap !== 'object') {
    return ''
  }
  const raw =
    (snap as Record<string, unknown>).channel ??
    (snap as Record<string, unknown>).channel_code ??
    (snap as Record<string, unknown>).platform
  return typeof raw === 'string' ? raw.trim() : ''
})

const dualSignStep1Done = computed<boolean>(() => Boolean(ticket.value?.reviewer_user_id))
const dualSignStep2Done = computed<boolean>(() => Boolean(ticket.value?.compliance_reviewer_id))

const activeFlowStep = computed<number>(() => {
  const t = ticket.value
  if (!t) return 1
  if (t.ticket_status === 'CLOSED' || t.ticket_status === 'FALSE_POSITIVE_ARCHIVED') {
    return 5
  }
  if (t.ticket_status === 'PENDING_REVIEW') {
    if (requiresDualSign.value && dualSignStep1Done.value) {
      return 4
    }
    return 3
  }
  return 2
})

interface TimelineRow {
  avatar: string
  time: string
  actor: string
  action: string
  tone: 'neutral' | 'success' | 'danger'
}

const timelineRows = computed<TimelineRow[]>(() => {
  const t = ticket.value
  if (!t) return []
  const list: TimelineRow[] = [
    {
      avatar: '系',
      time: formatHumanTime(t.created_at),
      actor: '风控巡检',
      action: `触发异常预警${t.hit_count > 1 ? `（累计命中 ${t.hit_count} 次）` : ''}`,
      tone: t.severity_level === 'HIGH' ? 'danger' : 'neutral',
    },
  ]
  if (t.gm_supervised_flag) {
    list.push({
      avatar: '督',
      time: formatHumanTime(t.updated_at),
      actor: '管理层督办',
      action: t.supervise_instruction || '已下发企微督办指令',
      tone: 'danger',
    })
  }
  if (t.rectify_summary) {
    list.push({
      avatar: (t.resp_user_name || '责').slice(0, 1),
      time: formatHumanTime(t.updated_at),
      actor: t.resp_user_name || '责任人',
      action: `已提交整改（凭证 ${t.rectify_attachments_json.length} 张）`,
      tone: 'success',
    })
  }
  if (t.reviewer_user_id) {
    list.push({
      avatar: '审',
      time: formatHumanTime(t.updated_at),
      actor: '部门主管',
      action: '第 1 棒初审已签章',
      tone: 'success',
    })
  }
  if (t.compliance_reviewer_id || t.closed_at) {
    list.push({
      avatar: '合',
      time: formatHumanTime(t.closed_at || t.updated_at),
      actor: t.compliance_reviewer_id ? '合规专员' : '复核人',
      action: '复核通过并完成消警闭环',
      tone: 'success',
    })
  }
  return list
})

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

function resetErrorsAndForms(): void {
  loadError.value = ''
  supervise42201Error.value = ''
  superviseError.value = ''
  superviseSuccessMsg.value = ''
  rectify42206Error.value = ''
  rectify42207Error.value = ''
  rectifyError.value = ''
  review40303Error.value = ''
  review40304Error.value = ''
  review42206Error.value = ''
  review42207Error.value = ''
  reviewError.value = ''
  dualSignPendingNotice.value = ''
  historyExpanded.value = false
  superviseForm.supervise_comment = ''
  superviseForm.assignee_user_id = null
  superviseForm.sla_deadline = ''
  rectifyForm.comment = ''
  rectifyForm.attachment_urls = isChk021.value ? ['', ''] : ['']
  rectifyForm.linked_script_id = null
  rectifyDirty.value = false
  reviewForm.comment = ''
  reviewForm.linked_script_id = null
  activeActionStage.value = resolveDefaultActionStage(ticket.value)
}

async function refreshTicketDetail(targetNo: string): Promise<void> {
  loading.value = true
  loadError.value = ''
  try {
    const latest = await getAlertDetail(targetNo)
    ticket.value = latest
    if (latest.rule_code === 'CHK-021' && rectifyForm.attachment_urls.length < 2) {
      rectifyForm.attachment_urls = ['', '']
    }
    const availableKeys = availableStageOptions.value.map((o) => o.value)
    if (availableKeys.length > 0 && !availableKeys.includes(activeActionStage.value)) {
      activeActionStage.value = resolveDefaultActionStage(latest)
    }
  } catch (err: unknown) {
    loadError.value = err instanceof Error ? err.message : '加载工单详情失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.modelValue, props.ticketNo] as const,
  ([visible, no]) => {
    if (!visible) {
      return
    }
    ticket.value = props.initialTicket ?? null
    resetErrorsAndForms()
    if (no && no.trim()) {
      void refreshTicketDetail(no)
    }
  },
  { immediate: true },
)

function addAttachmentSlot(): void {
  rectifyForm.attachment_urls.push('')
  rectifyDirty.value = true
}

function removeAttachmentSlot(idx: number): void {
  if (rectifyForm.attachment_urls.length <= 1) {
    return
  }
  rectifyForm.attachment_urls.splice(idx, 1)
  rectifyDirty.value = true
}

function handleJumpSource(): void {
  if (!sourceFlowTarget.value) {
    return
  }
  drawerVisible.value = false
  void goToFlow(sourceFlowTarget.value.path, sourceFlowTarget.value.query)
}

async function handleSuperviseSubmit(): Promise<void> {
  if (!ticket.value) {
    return
  }
  supervise42201Error.value = ''
  superviseError.value = ''
  superviseSuccessMsg.value = ''

  const comment = superviseForm.supervise_comment.trim()
  if (comment.length < 2) {
    superviseError.value = '请填写不少于 2 个字的督办说明'
    return
  }

  superviseSubmitting.value = true
  const currentNo = ticket.value.ticket_no
  try {
    const res = await superviseAlert(
      currentNo,
      {
        supervise_comment: comment,
        assignee_user_id: superviseForm.assignee_user_id ?? undefined,
        sla_deadline: superviseForm.sla_deadline.trim() || undefined,
        version: ticket.value.version,
      },
      {
        onConflictResolved: async () => {
          await refreshTicketDetail(currentNo)
          if (ticket.value) {
            emit('updated', ticket.value)
          }
        },
      },
    )
    superviseSuccessMsg.value = `督办已下发给 ${res.assignee_name}（企微通知：${res.im_push_status} · 截止 ${formatHumanTime(res.sla_deadline)}）`
    superviseForm.supervise_comment = ''
    ElMessage.success('督办指令已下发并同步企微通知')
    await refreshTicketDetail(currentNo)
    if (ticket.value) {
      emit('updated', ticket.value)
    }
  } catch (err: unknown) {
    const slaErr = extractRedSlaWindowError(err)
    if (slaErr) {
      supervise42201Error.value = slaErr
      return
    }
    superviseError.value = err instanceof Error ? err.message : '发起督办失败'
  } finally {
    superviseSubmitting.value = false
  }
}

async function handleSubmitRectify(): Promise<void> {
  if (!ticket.value) {
    return
  }
  rectify42206Error.value = ''
  rectify42207Error.value = ''
  rectifyError.value = ''

  const cleanedUrls = rectifyForm.attachment_urls.map((u) => u.trim()).filter((u) => u.length > 0)
  rectifySubmitting.value = true
  const currentNo = ticket.value.ticket_no

  try {
    await rectifyOrReviewAlert(
      currentNo,
      {
        action: 'SUBMIT_RECTIFY',
        comment: rectifyForm.comment.trim(),
        attachment_urls: cleanedUrls,
        linked_script_id: isChk036.value ? rectifyForm.linked_script_id ?? undefined : undefined,
        version: ticket.value.version,
      },
      {
        onConflictResolved: async () => {
          await refreshTicketDetail(currentNo)
          if (ticket.value) {
            emit('updated', ticket.value)
          }
        },
      },
    )
    rectifyDirty.value = false
    rectifyUnsavedGuard.clearSavedDraft()
    ElMessage.success('整改凭证已提交，进入待复核队列')
    await refreshTicketDetail(currentNo)
    if (ticket.value) {
      emit('updated', ticket.value)
    }
  } catch (err: unknown) {
    const evErr = extractMissingEvidenceError(err)
    if (evErr) {
      rectify42206Error.value = evErr
      return
    }
    const dualLoopErr = extractDualLoopCloseError(err)
    if (dualLoopErr) {
      rectify42207Error.value = dualLoopErr
      return
    }
    rectifyError.value = err instanceof Error ? err.message : '提交整改失败'
  } finally {
    rectifySubmitting.value = false
  }
}

async function handleReviewAction(
  action: Exclude<AlertWorkflowAction, 'SUBMIT_RECTIFY'>,
): Promise<void> {
  if (!ticket.value) {
    return
  }
  review40303Error.value = ''
  review40304Error.value = ''
  review42206Error.value = ''
  review42207Error.value = ''
  reviewError.value = ''
  dualSignPendingNotice.value = ''

  if (isSelfAssignee.value) {
    review40303Error.value = '职责分离要求：整改提交人不可自审复核或归档'
    return
  }

  reviewSubmitting.value = true
  const currentNo = ticket.value.ticket_no

  try {
    const res = await rectifyOrReviewAlert(
      currentNo,
      {
        action,
        comment: reviewForm.comment.trim(),
        linked_script_id: isChk036.value ? reviewForm.linked_script_id ?? undefined : undefined,
        version: ticket.value.version,
      },
      {
        onConflictResolved: async () => {
          await refreshTicketDetail(currentNo)
          if (ticket.value) {
            emit('updated', ticket.value)
          }
        },
      },
    )
    if (res.dual_sign_pending) {
      dualSignPendingNotice.value =
        res.note || '第 1 棒部门主管初审已签章，待合规专员完成第 2 棒复核消警。'
      ElMessage.warning(dualSignPendingNotice.value)
    } else {
      ElMessage.success('工单复核已生效')
    }
    reviewForm.comment = ''
    await refreshTicketDetail(currentNo)
    if (ticket.value) {
      emit('updated', ticket.value)
    }
  } catch (err: unknown) {
    const sodErr = extractSelfReviewError(err)
    if (sodErr) {
      review40303Error.value = sodErr
      return
    }
    const dualErr = extractDualSignRequiredError(err)
    if (dualErr) {
      review40304Error.value = dualErr
      return
    }
    const evErr = extractMissingEvidenceError(err)
    if (evErr) {
      review42206Error.value = evErr
      return
    }
    const loopErr = extractDualLoopCloseError(err)
    if (loopErr) {
      review42207Error.value = loopErr
      return
    }
    reviewError.value = err instanceof Error ? err.message : '执行复核操作失败'
  } finally {
    reviewSubmitting.value = false
  }
}
</script>

<template>
  <el-drawer
    v-model="drawerVisible"
    :title="ticket?.check_title || '异常工单处理'"
    size="680px"
    data-testid="alert-supervise-drawer"
  >
    <div v-if="loading && !ticket" class="loading-tip">正在加载异常工单详情...</div>
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon style="margin-bottom: 14px" />

    <div v-if="ticket" class="drawer-body" data-testid="alert-drawer-content">
      <!-- 顶部简洁摘要卡：风险胶囊 + SLA + 源单据跨页直达 + 4 步进度条（合一吸收双签状态） -->
      <section class="ticket-header-card">
        <div class="header-top-row">
          <div class="code-line">
            <SlaCountdownBadge
              :severity-level="ticket.severity_level"
              :sla-deadline="ticket.sla_deadline"
              :is-overdue="ticket.is_overdue"
              :ticket-status="ticket.ticket_status"
              compact
            />
            <AjChannelChip v-if="evidenceChannel" :channel="evidenceChannel" size="sm" />
            <StatusBadge
              :status="statusToBadge(ticket.ticket_status)"
              :label="formatAlertStatusLabel(ticket.ticket_status)"
              data-testid="drawer-ticket-status"
            />
          </div>

          <button
            v-if="sourceFlowTarget"
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            data-testid="drawer-source-flow-btn"
            @click="handleJumpSource"
          >
            {{ sourceFlowTarget.label }} ↗
          </button>
        </div>

        <p class="error-summary-text">{{ ticket.error_summary }}</p>

        <div class="meta-line">
          <span class="aj-mono" data-testid="drawer-ticket-no">{{ ticket.ticket_no }}</span>
          <span>·</span>
          <span>{{ ticket.dept_name }}</span>
          <span>·</span>
          <span>责任人 {{ ticket.resp_user_name || '待指派' }}</span>
          <span>·</span>
          <span class="aj-mono">{{ ticket.target_entity_key }}</span>
        </div>

        <!-- 4 步水平进度条（双签规则时直接承载第 1 棒初审与第 2 棒合规二签进度） -->
        <div
          class="aj-flow-stepper"
          :data-testid="requiresDualSign ? 'dual-sign-progress' : 'ticket-flow-stepper'"
          aria-label="工单闭环进度"
        >
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 1, 'is-active': activeFlowStep === 1 }"
          >
            <span class="step-mark">{{ activeFlowStep > 1 ? '✓' : '1' }}</span>
            <span>触发</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 2, 'is-active': activeFlowStep === 2 }"
          >
            <span class="step-mark">{{ activeFlowStep > 2 ? '✓' : '2' }}</span>
            <span>整改</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': dualSignStep1Done || activeFlowStep > 3, 'is-active': activeFlowStep === 3 }"
            data-testid="dual-step-1"
          >
            <span class="step-mark">{{ dualSignStep1Done || activeFlowStep > 3 ? '✓' : '3' }}</span>
            <span>主管初审</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': dualSignStep2Done || activeFlowStep > 4, 'is-active': activeFlowStep === 4 }"
            data-testid="dual-step-2"
          >
            <span class="step-mark">{{ dualSignStep2Done || activeFlowStep > 4 ? '✓' : '4' }}</span>
            <span>{{ requiresDualSign ? '合规二签消警' : '复核闭环' }}</span>
          </div>
        </div>

        <div v-if="dualSignPendingNotice" class="warn-banner" data-testid="dual-sign-pending-banner">
          {{ dualSignPendingNotice }}
        </div>

        <div
          v-if="ticket.gm_supervised_flag && ticket.supervise_instruction"
          class="gm-directive-box"
          data-testid="drawer-gm-instruction"
        >
          <span>督办指令：{{ ticket.supervise_instruction }}</span>
        </div>
      </section>

      <!-- 双卡直观对比（吊牌/基线标准 vs 线上当前快照） -->
      <section v-if="visualDiffPair || safeEvidenceEntries.length > 0" class="section-card">
        <div class="section-head-row">
          <span class="section-title-text">异常比对核验</span>
          <span class="aj-pill aj-pill--violet">AI 预检对照</span>
        </div>

        <div v-if="visualDiffPair" class="diff-pair-grid">
          <div class="diff-tile diff-tile--baseline">
            <span class="diff-tile__label">{{ visualDiffPair.baselineLabel }}</span>
            <span class="diff-tile__val">{{ visualDiffPair.baselineValue }}</span>
          </div>
          <div class="diff-tile diff-tile--online">
            <span class="diff-tile__label">{{ visualDiffPair.onlineLabel }}</span>
            <span class="diff-tile__val">{{ visualDiffPair.onlineValue }}</span>
          </div>
        </div>

        <div v-if="safeEvidenceEntries.length > 0" class="evidence-grid">
          <div v-for="entry in safeEvidenceEntries" :key="entry.key" class="evidence-item">
            <span class="evidence-key">{{ entry.label }}</span>
            <span class="evidence-val">{{ entry.value }}</span>
          </div>
        </div>
      </section>

      <!-- 已提交的改前/改后整改留痕凭证 -->
      <section
        v-if="ticket.rectify_summary || ticket.rectify_attachments_json.length > 0"
        class="section-card"
      >
        <div class="section-head-row">
          <span class="section-title-text">整改前后凭证</span>
          <StatusBadge
            status="success"
            :label="`已上传 ${ticket.rectify_attachments_json.length} 张`"
          />
        </div>
        <p v-if="ticket.rectify_summary" class="rectify-summary-text">
          {{ ticket.rectify_summary }}
        </p>
        <div v-if="ticket.rectify_attachments_json.length > 0" class="evidence-cards-grid">
          <div
            v-for="(url, idx) in ticket.rectify_attachments_json"
            :key="`${url}-${idx}`"
            class="evidence-shot-card"
          >
            <span class="aj-pill aj-pill--muted">
              {{ idx === 0 ? '整改前' : idx === 1 ? '整改后' : `补充 #${idx + 1}` }}
            </span>
            <span class="evidence-shot-url aj-mono">{{ url }}</span>
          </div>
        </div>
      </section>

      <!-- 单行可折叠流转记录（默认收起，保持抽屉清爽） -->
      <section v-if="timelineRows.length > 0" class="history-collapse-wrap">
        <button
          type="button"
          class="aj-collapsible-bar aj-collapsible-bar--sunken history-toggle-btn"
          data-testid="drawer-history-toggle"
          @click="historyExpanded = !historyExpanded"
        >
          <span class="history-toggle-label">流转记录 ({{ timelineRows.length }})</span>
          <span class="history-toggle-caret">{{ historyExpanded ? '收起 ▾' : '展开 ▸' }}</span>
        </button>

        <div v-if="historyExpanded" class="history-list" data-testid="drawer-history-list">
          <div v-for="(item, idx) in timelineRows" :key="idx" class="aj-timeline-row">
            <span class="aj-timeline-avatar" :class="`is-${item.tone}`">{{ item.avatar }}</span>
            <span class="aj-timeline-time aj-num">{{ item.time }}</span>
            <span class="aj-timeline-actor">{{ item.actor }}</span>
            <span class="aj-timeline-action">{{ item.action }}</span>
          </div>
        </div>
      </section>

      <!-- 单步聚焦审批区：每次仅渲染当前选中的唯一操作表单 -->
      <section
        v-if="!isTerminalTicket && availableStageOptions.length > 0"
        class="section-card action-focus-card"
        data-testid="drawer-focused-action-card"
      >
        <div class="section-head-row">
          <span class="section-title-text">当前处理节点</span>
          <AjSegmented
            v-if="availableStageOptions.length > 1"
            v-model="activeActionStage"
            :options="availableStageOptions"
            size="sm"
            aria-label="切换工单处理阶段"
            data-testid="drawer-stage-tabs"
          />
        </div>

        <!-- Stage A: 督办表单 -->
        <div
          v-if="activeActionStage === 'supervise' && canSupervise"
          class="stage-form-body"
          data-testid="drawer-supervise-section"
        >
          <div v-if="supervise42201Error" class="error-banner-red" data-testid="alert-42201-banner">
            {{ supervise42201Error }}
          </div>
          <el-alert v-if="superviseError" :title="superviseError" type="error" show-icon />
          <div v-if="superviseSuccessMsg" class="success-banner" data-testid="supervise-success-banner">
            {{ superviseSuccessMsg }}
          </div>

          <el-form label-position="top">
            <el-form-item label="督办指令（必填，将同步推送企微提醒）" required>
              <el-input
                v-model="superviseForm.supervise_comment"
                type="textarea"
                :rows="3"
                placeholder="请输入具体整改要求与完成时限..."
                data-testid="supervise-comment-input"
              />
            </el-form-item>
            <div class="two-col">
              <el-form-item label="转派责任人编号（可选）">
                <el-input-number
                  v-model="superviseForm.assignee_user_id"
                  :min="1"
                  :controls="false"
                  placeholder="留空沿用当前责任人"
                  style="width: 100%"
                />
              </el-form-item>
              <el-form-item label="调整截止时限（可选）">
                <el-input
                  v-model="superviseForm.sla_deadline"
                  placeholder="如 2026-12-25T21:00:00+08:00"
                  data-testid="supervise-sla-input"
                />
              </el-form-item>
            </div>
            <el-button
              type="primary"
              :icon="Promotion"
              :loading="superviseSubmitting"
              data-testid="submit-supervise-btn"
              @click="handleSuperviseSubmit"
            >
              下发督办并通知企微
            </el-button>
          </el-form>
        </div>

        <!-- Stage B: 责任人提交整改 -->
        <div
          v-else-if="activeActionStage === 'rectify' && canSubmitRectify"
          class="stage-form-body"
          data-testid="drawer-rectify-section"
        >
          <div v-if="minRequiredScreenshots > 0" class="warn-banner" data-testid="rectify-evidence-hint">
            <span v-if="isChk021">
              高风险成分核对项需上传改前与改后至少 2 张截图凭证，缺图将无法提交。
            </span>
            <span v-else>
              高风险预警项需上传至少 1 张整改留痕截图凭证。
            </span>
          </div>
          <div v-if="rectify42206Error" class="error-banner-red" data-testid="alert-42206-banner">
            {{ rectify42206Error }}
          </div>
          <div v-if="rectify42207Error" class="error-banner-red" data-testid="alert-42207-rectify-banner">
            {{ rectify42207Error }}
          </div>
          <el-alert v-if="rectifyError" :title="rectifyError" type="error" show-icon />

          <el-form label-position="top">
            <el-form-item label="整改说明（简述改前问题与修改结果）" required>
              <el-input
                v-model="rectifyForm.comment"
                type="textarea"
                :rows="3"
                placeholder="请填写整改动作与核验结果（建议不少于 10 字）"
                data-testid="rectify-comment-input"
                @input="rectifyDirty = true"
              />
            </el-form-item>

            <el-form-item label="整改留痕截图链接">
              <div class="attachment-list">
                <div
                  v-for="(_, idx) in rectifyForm.attachment_urls"
                  :key="idx"
                  class="attachment-row"
                >
                  <el-input
                    v-model="rectifyForm.attachment_urls[idx]"
                    :placeholder="idx === 0 ? '整改前截图链接' : '整改后截图链接'"
                    :data-testid="`rectify-attachment-${idx}`"
                    @input="rectifyDirty = true"
                  />
                  <el-button
                    :icon="Delete"
                    circle
                    plain
                    type="danger"
                    :disabled="rectifyForm.attachment_urls.length <= 1"
                    @click="removeAttachmentSlot(idx)"
                  />
                </div>
                <el-button plain :icon="Plus" @click="addAttachmentSlot">
                  追加凭证
                </el-button>
              </div>
            </el-form-item>

            <el-form-item v-if="isChk036" label="关联客服标准话术编号（可选）">
              <el-input-number
                v-model="rectifyForm.linked_script_id"
                :min="1"
                :controls="false"
                data-testid="chk036-rectify-script-input"
                @change="rectifyDirty = true"
              />
            </el-form-item>

            <el-button
              type="primary"
              :icon="Check"
              :loading="rectifySubmitting"
              data-testid="submit-rectify-btn"
              @click="handleSubmitRectify"
            >
              提交整改送审
            </el-button>
          </el-form>
        </div>

        <!-- Stage C: 主管 / 合规复核消警 -->
        <div
          v-else-if="activeActionStage === 'review' && canReview"
          class="stage-form-body"
          data-testid="drawer-review-section"
        >
          <div v-if="isSelfAssignee" class="error-banner-red" data-testid="self-review-block-banner">
            职责分离保护：提交整改人不可本人自审，请由部门主管或合规专员复核消警。
          </div>
          <div v-if="review40303Error" class="error-banner-red" data-testid="alert-40303-banner">
            {{ review40303Error }}
          </div>
          <div v-if="review40304Error" class="error-banner-red" data-testid="alert-40304-banner">
            {{ review40304Error }}
          </div>
          <div v-if="review42206Error" class="error-banner-red" data-testid="alert-42206-review-banner">
            {{ review42206Error }}
          </div>
          <div v-if="review42207Error" class="error-banner-red" data-testid="alert-42207-banner">
            {{ review42207Error }}
          </div>
          <el-alert v-if="reviewError" :title="reviewError" type="error" show-icon />

          <el-form label-position="top">
            <el-form-item v-if="isChk036" label="关联客服标准话术编号（次品闭环必填）">
              <el-input-number
                v-model="reviewForm.linked_script_id"
                :min="1"
                :controls="false"
                data-testid="chk036-review-script-input"
              />
            </el-form-item>

            <el-form-item label="复核意见">
              <el-input
                v-model="reviewForm.comment"
                type="textarea"
                :rows="3"
                placeholder="填写复核通过意见、驳回重改原因或误报说明..."
                data-testid="review-comment-input"
              />
            </el-form-item>

            <div class="review-btn-row">
              <el-button
                plain
                :icon="Close"
                :disabled="isSelfAssignee"
                :loading="reviewSubmitting"
                data-testid="reject-reopen-btn"
                @click="handleReviewAction('REJECT_REOPEN')"
              >
                驳回重改
              </el-button>
              <el-button
                plain
                :disabled="isSelfAssignee"
                :loading="reviewSubmitting"
                data-testid="archive-fp-btn"
                @click="handleReviewAction('ARCHIVE_FALSE_POSITIVE')"
              >
                误报归档
              </el-button>
              <el-button
                type="primary"
                :icon="Check"
                :disabled="isSelfAssignee"
                :loading="reviewSubmitting"
                data-testid="approve-close-btn"
                @click="handleReviewAction('APPROVE_CLOSE')"
              >
                {{ requiresDualSign ? '签章通过并消警' : '复核通过闭环' }}
              </el-button>
            </div>
          </el-form>
        </div>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.loading-tip {
  color: var(--aj-ink-3);
  font-size: 14px;
  padding: 16px 0;
}

.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.ticket-header-card,
.section-card {
  padding: 20px 24px;
  border-radius: var(--aj-r-lg);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ticket-header-card {
  background-color: var(--aj-surface-sunken);
}

.header-top-row,
.section-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.code-line {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.error-summary-text {
  margin: 0;
  font-size: 15px;
  font-weight: 500;
  color: var(--aj-ink);
  line-height: 1.55;
}

.meta-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--aj-ink-3);
}

.section-title-text {
  font-size: 15px;
  font-weight: 600;
  color: var(--aj-ink);
}

.aj-flow-stepper {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
}

.aj-flow-step {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: var(--aj-r-full);
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2);
}

.aj-flow-step.is-done {
  color: var(--aj-emerald-ink);
}

.aj-flow-step.is-active {
  background-color: var(--aj-hero);
  color: var(--aj-on-hero);
  font-weight: 600;
}

.step-mark {
  font-size: 12px;
  font-weight: 600;
}

.step-arrow {
  color: var(--aj-ink-3);
  font-size: 12px;
}

.gm-directive-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.24);
  color: var(--aj-risk-high-ink);
  font-size: 13px;
  line-height: 1.55;
}

.diff-pair-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.diff-tile {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.diff-tile--baseline {
  background-color: var(--aj-surface-sunken);
}

.diff-tile--online {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.24);
}

.diff-tile__label {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-3);
}

.diff-tile--online .diff-tile__label {
  color: var(--aj-risk-high-ink);
}

.diff-tile__val {
  font-size: 14px;
  font-weight: 500;
  color: var(--aj-ink);
  line-height: 1.5;
}

.evidence-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 10px;
}

.evidence-item {
  padding: 10px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.evidence-key {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.evidence-val {
  font-size: 14px;
  font-weight: 400;
  color: var(--aj-ink);
  word-break: break-word;
}

.rectify-summary-text {
  margin: 0;
  font-size: 14px;
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.evidence-cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}

.evidence-shot-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.evidence-shot-url {
  font-size: 12px;
  color: var(--aj-ink-2);
  word-break: break-all;
}

.history-collapse-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.history-toggle-btn {
  width: 100%;
  text-align: left;
}

.history-toggle-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink);
}

.history-toggle-caret {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2);
}

.history-list {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.aj-timeline-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  color: var(--aj-ink-2);
}

.aj-timeline-avatar {
  width: 24px;
  height: 24px;
  border-radius: var(--aj-r-full);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  color: var(--aj-ink);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 500;
  flex-shrink: 0;
}

.aj-timeline-avatar.is-danger {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  border-color: transparent;
}

.aj-timeline-avatar.is-success {
  background-color: var(--aj-emerald-tint);
  color: var(--aj-emerald-ink);
  border-color: transparent;
}

.aj-timeline-time {
  font-size: 12px;
  color: var(--aj-ink-3);
  min-width: 82px;
}

.aj-timeline-actor {
  font-weight: 500;
  color: var(--aj-ink);
}

.aj-timeline-action {
  color: var(--aj-ink-2);
}

.stage-form-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.attachment-list {
  width: 100%;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.attachment-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.review-btn-row {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  flex-wrap: wrap;
}

.warn-banner {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.3);
  color: var(--aj-sun-ink);
  font-size: 13px;
  line-height: 1.5;
}

.error-banner-red {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.24);
  color: var(--aj-risk-high-ink);
  font-size: 13px;
  line-height: 1.5;
}

.success-banner {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-emerald-tint);
  border: 1px solid rgba(0, 166, 126, 0.26);
  color: var(--aj-emerald-ink);
  font-size: 13px;
  line-height: 1.5;
}
</style>
