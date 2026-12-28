<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { Check, Close, Delete, Plus, Promotion, WarningFilled } from '@element-plus/icons-vue'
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
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { isSensitiveCostProp } from '@/utils/costMasking'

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

const drawerVisible = computed<boolean>({
  get: () => props.modelValue,
  set: (val) => emit('update:modelValue', val),
})

const loading = ref<boolean>(false)
const loadError = ref<string>('')
const ticket = ref<AlertTicketItem | null>(null)

// 1. 督办表单 (API-004)
const superviseSubmitting = ref<boolean>(false)
const supervise42201Error = ref<string>('')
const superviseError = ref<string>('')
const superviseSuccessMsg = ref<string>('')
const superviseForm = reactive({
  supervise_comment: '',
  assignee_user_id: null as number | null,
  sla_deadline: '',
})

// 2. 整改提交表单 (API-008 SUBMIT_RECTIFY)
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

// 3. 复核与双签闭环表单 (API-008 APPROVE_CLOSE / REJECT_REOPEN / ARCHIVE_FALSE_POSITIVE)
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
 * RULE-001 / TC-004 前端严格防自审拦截：当前登录人 == 工单整改责任人时禁用复核按钮并亮红提示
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

const safeEvidenceEntries = computed<Array<{ key: string; value: string }>>(() => {
  const snap = ticket.value?.ai_evidence_snapshot_json
  if (!snap || typeof snap !== 'object') {
    return []
  }
  const out: Array<{ key: string; value: string }> = []
  for (const [key, val] of Object.entries(snap)) {
    if (authStore.maskCostPrice && isSensitiveCostProp(key)) {
      continue
    }
    const text =
      val === null || val === undefined
        ? '—'
        : typeof val === 'object'
          ? JSON.stringify(val)
          : String(val)
    out.push({ key, value: text })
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
      time: (t.created_at || '').slice(5, 16).replace('T', ' ') || '已触发',
      actor: '风控巡检',
      action: `${t.rule_code} 触发异常告警（聚合 ×${t.hit_count}）`,
      tone: t.severity_level === 'HIGH' ? 'danger' : 'neutral',
    },
  ]
  if (t.gm_supervised_flag) {
    list.push({
      avatar: '督',
      time: (t.updated_at || '').slice(5, 16).replace('T', ' ') || '已督办',
      actor: '总经理/主管',
      action: t.supervise_instruction || '已下发企微督办指令',
      tone: 'danger',
    })
  }
  if (t.rectify_summary) {
    list.push({
      avatar: (t.resp_user_name || '责').slice(0, 1),
      time: (t.updated_at || '').slice(5, 16).replace('T', ' ') || '已整改',
      actor: t.resp_user_name || `UID#${t.assignee_user_id}`,
      action: `已提交整改（凭证 ${t.rectify_attachments_json.length} 张）`,
      tone: 'success',
    })
  }
  if (t.reviewer_user_id) {
    list.push({
      avatar: '审',
      time: (t.updated_at || '').slice(5, 16).replace('T', ' ') || '已初审',
      actor: `主管 UID#${t.reviewer_user_id}`,
      action: '第 1 棒部门主管初审已签章',
      tone: 'success',
    })
  }
  if (t.compliance_reviewer_id || t.closed_at) {
    list.push({
      avatar: '合',
      time: (t.closed_at || t.updated_at || '').slice(5, 16).replace('T', ' ') || '已闭环',
      actor: t.compliance_reviewer_id ? `合规 UID#${t.compliance_reviewer_id}` : '复核人',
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
  superviseForm.supervise_comment = ''
  superviseForm.assignee_user_id = null
  superviseForm.sla_deadline = ''
  rectifyForm.comment = ''
  rectifyForm.attachment_urls = isChk021.value ? ['', ''] : ['']
  rectifyForm.linked_script_id = null
  rectifyDirty.value = false
  reviewForm.comment = ''
  reviewForm.linked_script_id = null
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

async function handleSuperviseSubmit(): Promise<void> {
  if (!ticket.value) {
    return
  }
  supervise42201Error.value = ''
  superviseError.value = ''
  superviseSuccessMsg.value = ''

  const comment = superviseForm.supervise_comment.trim()
  if (comment.length < 2) {
    superviseError.value = '请填写不少于 2 个字的督办指令说明'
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
    superviseSuccessMsg.value = `督办指令已生效（责任人：${res.assignee_name} · 企微推送：${res.im_push_status} · 截止：${res.sla_deadline}）`
    superviseForm.supervise_comment = ''
    ElMessage.success(`工单 ${currentNo} 督办成功，企微实时卡片已触发`)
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
    ElMessage.success(`工单 ${currentNo} 已提交整改留痕，进入待复核队列`)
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
    rectifyError.value = err instanceof Error ? err.message : '提交整改复核失败'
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
    review40303Error.value = '职责分离 (RULE-001 / 40303)：提交整改人禁止本人自审复核或归档'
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
        res.note ||
        `第 1 棒部门主管初审已签章，待合规专员 (${res.pending_role || 'ROLE_COMPLIANCE'}) 完成第 2 棒双签消警！`
      ElMessage.warning(dualSignPendingNotice.value)
    } else {
      ElMessage.success(`工单 ${currentNo} 复核动作 (${action}) 已生效 -> ${res.current_status}`)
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
    :title="`${ticket?.ticket_no || ticketNo || ''} · ${ticket?.rule_code || 'PAGE-003'} 督办双签`"
    size="720px"
    data-testid="alert-supervise-drawer"
  >
    <div v-if="loading && !ticket" class="loading-tip">正在加载异常工单详情...</div>
    <el-alert v-if="loadError" :title="loadError" type="error" show-icon style="margin-bottom: 12px" />

    <div v-if="ticket" class="drawer-body" data-testid="alert-drawer-content">
      <!-- 顶部工单抬头与 4 步炭黑闭环步进条 -->
      <section class="ticket-header-card">
        <div class="header-top-row">
          <div class="code-line">
            <strong class="aj-mono drawer-ticket-no" data-testid="drawer-ticket-no">
              {{ ticket.ticket_no }}
            </strong>
            <span class="aj-pill aj-pill--muted aj-num">
              {{ ticket.rule_code }}<template v-if="ticket.orig_no"> / {{ ticket.orig_no }}</template>
            </span>
            <AjChannelChip v-if="evidenceChannel" :channel="evidenceChannel" size="sm" />
            <span class="aj-pill aj-pill--muted">{{ ticket.dept_name }}</span>
            <span
              v-if="ticket.hit_count > 1"
              class="aj-pill aj-pill--warning aj-num"
              data-testid="drawer-hit-count-badge"
            >
              防风暴聚合 ×{{ ticket.hit_count }}
            </span>
          </div>
          <StatusBadge
            :status="statusToBadge(ticket.ticket_status)"
            :label="formatAlertStatusLabel(ticket.ticket_status)"
            data-testid="drawer-ticket-status"
          />
        </div>

        <div class="sla-row">
          <SlaCountdownBadge
            :severity-level="ticket.severity_level"
            :sla-deadline="ticket.sla_deadline"
            :is-overdue="ticket.is_overdue"
            :ticket-status="ticket.ticket_status"
          />
          <span class="aj-section-sub">
            责任人：<strong>{{ ticket.resp_user_name || `UID#${ticket.assignee_user_id}` }}</strong>
            · 对象：<code class="aj-mono">{{ ticket.target_entity_key }}</code> · v{{ ticket.version }}
          </span>
        </div>

        <!-- 4-Step Horizontal Charcoal Stepper -->
        <div class="aj-flow-stepper" aria-label="工单闭环进度">
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 1, 'is-active': activeFlowStep === 1 }"
          >
            <span class="step-mark">{{ activeFlowStep > 1 ? '✓' : '1' }}</span>
            <span>1. 红灯触发</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 2, 'is-active': activeFlowStep === 2 }"
          >
            <span class="step-mark">{{ activeFlowStep > 2 ? '✓' : '2' }}</span>
            <span>2. 责任人整改</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 3, 'is-active': activeFlowStep === 3 }"
          >
            <span class="step-mark">{{ activeFlowStep > 3 ? '✓' : '3' }}</span>
            <span>3. 主管初审</span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div
            class="aj-flow-step"
            :class="{ 'is-done': activeFlowStep > 4, 'is-active': activeFlowStep === 4 }"
          >
            <span class="step-mark">{{ activeFlowStep > 4 ? '✓' : '4' }}</span>
            <span>{{ requiresDualSign ? '4. 合规二签消警' : '4. 复核闭环' }}</span>
          </div>
        </div>

        <p class="error-summary-text">{{ ticket.error_summary }}</p>
        <p v-if="ticket.error_detail" class="aj-section-sub">{{ ticket.error_detail }}</p>

        <div
          v-if="ticket.gm_supervised_flag && ticket.supervise_instruction"
          class="gm-directive-box"
          data-testid="drawer-gm-instruction"
        >
          <strong>总经理/主管督办指令：</strong>{{ ticket.supervise_instruction }}
        </div>
      </section>

      <!-- AI 预检证据快照（纯文本安全渲染，0 成本字段） -->
      <section v-if="safeEvidenceEntries.length > 0" class="section-card">
        <div class="section-head-row">
          <strong class="section-title-text">AI 预检证据快照</strong>
          <span class="aj-pill aj-pill--violet">AI 预检</span>
        </div>
        <div class="evidence-grid">
          <div v-for="entry in safeEvidenceEntries" :key="entry.key" class="evidence-item">
            <span class="evidence-key aj-mono">{{ entry.key }}</span>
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
          <strong class="section-title-text">整改前后凭证留痕</strong>
          <StatusBadge
            status="success"
            :label="`已校验 ${ticket.rectify_attachments_json.length} 张凭证`"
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
              {{ idx === 0 ? '整改前凭证' : idx === 1 ? '整改后凭证' : `补充凭证 #${idx + 1}` }}
            </span>
            <span class="evidence-shot-url aj-mono">{{ url }}</span>
          </div>
        </div>
      </section>

      <!-- CHK-021 / CHK-011 两步双签进度卡 -->
      <section v-if="requiresDualSign" class="section-card" data-testid="dual-sign-progress">
        <div class="section-head-row">
          <span class="section-title-with-ic">
            <el-icon class="warn-ic"><WarningFilled /></el-icon>
            <strong class="section-title-text">
              高风险双签消警进度 ({{ ticket.rule_code }} · 主管初审 + 合规专员双签缺一不可)
            </strong>
          </span>
        </div>
        <div class="dual-sign-steps">
          <div class="dual-step" :class="{ 'is-done': dualSignStep1Done }" data-testid="dual-step-1">
            <span class="step-num">第 1 棒</span>
            <strong>部门主管初审</strong>
            <span class="step-state">
              {{ dualSignStep1Done ? `已签章 (UID#${ticket.reviewer_user_id})` : '待部门主管初审' }}
            </span>
          </div>
          <span class="step-arrow" aria-hidden="true">→</span>
          <div class="dual-step" :class="{ 'is-done': dualSignStep2Done }" data-testid="dual-step-2">
            <span class="step-num">第 2 棒</span>
            <strong>合规专员复核消警</strong>
            <span class="step-state">
              {{ dualSignStep2Done ? `已双签 (UID#${ticket.compliance_reviewer_id})` : '待合规专员双签' }}
            </span>
          </div>
        </div>
        <div v-if="dualSignPendingNotice" class="warn-banner" data-testid="dual-sign-pending-banner">
          {{ dualSignPendingNotice }}
        </div>
      </section>

      <!-- 过程与双签时间线 -->
      <section v-if="timelineRows.length > 0" class="section-card">
        <strong class="section-title-text">过程与双签时间线</strong>
        <div class="aj-timeline">
          <div v-for="(item, idx) in timelineRows" :key="idx" class="aj-timeline-row">
            <span class="aj-timeline-avatar" :class="`is-${item.tone}`">{{ item.avatar }}</span>
            <span class="aj-timeline-time aj-num">{{ item.time }}</span>
            <strong class="aj-timeline-actor">{{ item.actor }}</strong>
            <span class="aj-timeline-action">{{ item.action }}</span>
          </div>
        </div>
      </section>

      <!-- Section 1: 总经理 / 部门主管一键督办 (API-004) -->
      <section
        v-if="!isTerminalTicket"
        v-perm="'cockpit:alerts:supervise'"
        class="section-card"
        data-testid="drawer-supervise-section"
      >
        <div class="section-head-row">
          <span class="section-title-with-ic">
            <el-icon><Promotion /></el-icon>
            <strong class="section-title-text">总经理 / 部门主管一键督办 (API-004 · 同步推企微)</strong>
          </span>
        </div>
        <div v-if="supervise42201Error" class="error-banner-red" data-testid="alert-42201-banner">
          <strong>42201 红灯当日窗口拦截：</strong>{{ supervise42201Error }}
        </div>
        <el-alert v-if="superviseError" :title="superviseError" type="error" show-icon />
        <div v-if="superviseSuccessMsg" class="success-banner" data-testid="supervise-success-banner">
          {{ superviseSuccessMsg }}
        </div>

        <el-form label-position="top" size="small">
          <el-form-item label="督办指令说明（2~500 字，必填）" required>
            <el-input
              v-model="superviseForm.supervise_comment"
              type="textarea"
              :rows="2"
              placeholder="例如：请视觉组今日 18:00 前完成详情页吊牌成分整改并提交双图，合规专员复核消警"
              data-testid="supervise-comment-input"
            />
          </el-form-item>
          <div class="two-col">
            <el-form-item label="转派责任人 ID (可选)">
              <el-input-number
                v-model="superviseForm.assignee_user_id"
                :min="1"
                :controls="false"
                placeholder="留空沿用当前责任人"
                style="width: 100%"
              />
            </el-form-item>
            <el-form-item label="调整 SLA 截止时间 ISO (红灯严禁跨当日窗口)">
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
            下发督办指令并推送企微
          </el-button>
        </el-form>
      </section>

      <!-- Section 2: 责任人整改留痕提交 (API-008 SUBMIT_RECTIFY) -->
      <section v-if="canSubmitRectify" class="section-card" data-testid="drawer-rectify-section">
        <strong class="section-title-text">责任人提交整改凭证 (API-008 SUBMIT_RECTIFY)</strong>
        <div v-if="minRequiredScreenshots > 0" class="warn-banner" data-testid="rectify-evidence-hint">
          <strong v-if="isChk021">
            防打假高风险项 (CHK-021)：必须上传改前 + 改后至少 2 张截图凭证，缺图将被 42206 硬拦截！
          </strong>
          <strong v-else>
            红灯高风险项：必须上传至少 1 张整改留痕截图凭证 (42206)！
          </strong>
        </div>
        <div v-if="rectify42206Error" class="error-banner-red" data-testid="alert-42206-banner">
          <strong>42206 整改凭证缺失拦截：</strong>{{ rectify42206Error }}
        </div>
        <div v-if="rectify42207Error" class="error-banner-red" data-testid="alert-42207-rectify-banner">
          <strong>42207 CHK-036 双闭环前置校验：</strong>{{ rectify42207Error }}
        </div>
        <el-alert v-if="rectifyError" :title="rectifyError" type="error" show-icon />

        <el-form label-position="top" size="small">
          <el-form-item label="整改说明（须详述改前/改后动作，建议 >= 10 字）" required>
            <el-input
              v-model="rectifyForm.comment"
              type="textarea"
              :rows="2"
              placeholder="请填写整改动作与复检结果（不少于 10 字）"
              data-testid="rectify-comment-input"
              @input="rectifyDirty = true"
            />
          </el-form-item>

          <el-form-item label="整改留痕截图 URL（改前 / 改后凭证）">
            <div class="attachment-list">
              <div
                v-for="(_, idx) in rectifyForm.attachment_urls"
                :key="idx"
                class="attachment-row"
              >
                <el-input
                  v-model="rectifyForm.attachment_urls[idx]"
                  :placeholder="idx === 0 ? '改前截图 URL (https://...)' : '改后截图 URL (https://...)'"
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
              <el-button size="small" plain :icon="Plus" @click="addAttachmentSlot">
                追加截图凭证
              </el-button>
            </div>
          </el-form-item>

          <el-form-item v-if="isChk036" label="CHK-036 关联已审核标准话术 ID (可选)">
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
            提交整改并送主管复核
          </el-button>
        </el-form>
      </section>

      <!-- Section 3: 主管 / 合规专员 / 总经理复核与双签闭环 (API-008) -->
      <section
        v-if="!isTerminalTicket && hasAnyReviewPerm"
        class="section-card"
        data-testid="drawer-review-section"
      >
        <strong class="section-title-text">主管 / 合规专员复核与闭环销号 (RULE-001 防自审)</strong>

        <div v-if="isSelfAssignee" class="error-banner-red" data-testid="self-review-block-banner">
          <strong>职责分离 (RULE-001 / 40303)：</strong>
          提交整改人禁止本人自审复核或误报归档，已自动禁用复核按钮！请由部门主管或合规专员登录复核。
        </div>

        <div v-if="review40303Error" class="error-banner-red" data-testid="alert-40303-banner">
          <strong>40303 防自审拦截：</strong>{{ review40303Error }}
        </div>
        <div v-if="review40304Error" class="error-banner-red" data-testid="alert-40304-banner">
          <strong>40304 合规双签拦截：</strong>{{ review40304Error }}
        </div>
        <div v-if="review42206Error" class="error-banner-red" data-testid="alert-42206-review-banner">
          <strong>42206 整改凭证校验失败：</strong>{{ review42206Error }}
        </div>
        <div v-if="review42207Error" class="error-banner-red" data-testid="alert-42207-banner">
          <strong>42207 CHK-036 双闭环未满足（须生效标准话术 + 后道仓管已签收）：</strong>
          {{ review42207Error }}
        </div>
        <el-alert v-if="reviewError" :title="reviewError" type="error" show-icon />

        <el-form label-position="top" size="small">
          <el-form-item v-if="isChk036" label="CHK-036 关联已审核标准话术 ID (双闭环必填)">
            <el-input-number
              v-model="reviewForm.linked_script_id"
              :min="1"
              :controls="false"
              data-testid="chk036-review-script-input"
            />
          </el-form-item>
          <el-form-item label="复核意见 / 驳回原因 / 误报归档说明">
            <el-input
              v-model="reviewForm.comment"
              type="textarea"
              :rows="2"
              placeholder="复核通过意见；驳回或误报归档时请填写具体原因"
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
              {{ requiresDualSign ? '合规二签通过并消警' : '复核通过闭环' }}
            </el-button>
          </div>
        </el-form>
      </section>
    </div>
  </el-drawer>
</template>

<style scoped>
.loading-tip {
  color: var(--aj-ink-3);
  font-size: 13px;
  padding: 12px 0;
}

.drawer-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ticket-header-card,
.section-card {
  padding: 16px 18px;
  border-radius: var(--aj-r-lg);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.ticket-header-card {
  background-color: var(--aj-surface-sunken);
}

.header-top-row,
.section-head-row,
.sla-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.code-line,
.section-title-with-ic {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.drawer-ticket-no {
  font-size: 14px;
  color: var(--aj-ink);
}

.section-title-text {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink);
}

.warn-ic {
  color: var(--aj-sun-ink);
}

.aj-flow-stepper {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
}

.aj-flow-step {
  display: inline-flex;
  align-items: center;
  gap: 5px;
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
  font-size: 11px;
  font-weight: 700;
}

.step-arrow {
  color: var(--aj-ink-3);
  font-size: 12px;
}

.error-summary-text {
  margin: 0;
  font-size: 14px;
  font-weight: 500;
  color: var(--aj-ink);
  line-height: 1.55;
}

.gm-directive-box {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.24);
  color: var(--aj-risk-high-ink);
  font-size: 13px;
}

.evidence-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 8px;
}

.evidence-item {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.evidence-key {
  font-size: 11px;
  color: var(--aj-ink-3);
}

.evidence-val {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink);
  word-break: break-word;
}

.rectify-summary-text {
  margin: 0;
  font-size: 13px;
  color: var(--aj-ink-2);
  line-height: 1.5;
}

.evidence-cards-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}

.evidence-shot-card {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
}

.evidence-shot-url {
  font-size: 11.5px;
  color: var(--aj-ink-2);
  word-break: break-all;
}

.dual-sign-steps {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.dual-step {
  flex: 1;
  min-width: 180px;
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
  color: var(--aj-ink);
}

.dual-step.is-done {
  border-color: rgba(0, 166, 126, 0.32);
  background-color: var(--aj-emerald-tint);
  color: var(--aj-emerald-ink);
}

.step-num {
  font-size: 11px;
  font-weight: 600;
  color: var(--aj-ink-3);
}

.dual-step.is-done .step-num {
  color: var(--aj-emerald-ink);
}

.step-state {
  font-size: 12px;
  color: var(--aj-ink-2);
}

.aj-timeline {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.aj-timeline-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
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
  font-size: 11px;
  font-weight: 600;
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
  color: var(--aj-ink-3);
  font-size: 12px;
  white-space: nowrap;
}

.aj-timeline-actor {
  color: var(--aj-ink);
  white-space: nowrap;
}

.aj-timeline-action {
  color: var(--aj-ink-2);
}

.warn-banner {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
  font-size: 12.5px;
  line-height: 1.5;
}

.error-banner-red {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  font-size: 12.5px;
  line-height: 1.5;
}

.success-banner {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-emerald-tint);
  color: var(--aj-emerald-ink);
  font-size: 12.5px;
  line-height: 1.5;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.attachment-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.attachment-row {
  display: flex;
  gap: 8px;
  width: 100%;
}

.review-btn-row {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}
</style>
