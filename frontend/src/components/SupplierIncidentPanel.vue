<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  Check,
  Close,
  Lock,
  Plus,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  MAJOR_CHANGE_TYPES,
  SUPPLIER_INCIDENT_TYPES,
  approveSupplierIncident,
  extractIncidentDualSignError,
  extractIncidentGmOnlyError,
  extractIncidentSelfReviewError,
  getSupplierIncidentDetail,
  listSupplierIncidents,
  runSupplierIncidentWorkflow,
  type MajorChangeType,
  type SupplierIncidentItem,
  type SupplierIncidentStatus,
  type SupplierIncidentType,
  type SupplierIncidentWorkflowRequest,
  type SupplierProfileItem,
} from '@/api/suppliers'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

export interface IncidentPrefillParams {
  supplier_id?: number | null
  supplier_code?: string
  spu_code?: string
  po_no?: string
  incident_type?: SupplierIncidentType
}

const props = withDefaults(
  defineProps<{
    suppliers?: SupplierProfileItem[]
    prefill?: IncidentPrefillParams | null
  }>(),
  {
    suppliers: () => [],
    prefill: null,
  },
)

const emit = defineEmits<{
  (e: 'supplier-updated'): void
}>()

const authStore = useAuthStore()
const maskCostPrice = computed<boolean>(() => authStore.maskCostPrice)
const canDeptApprove = computed<boolean>(() => authStore.hasPerm('supplier:incident:dept_approve'))
const canGmApprove = computed<boolean>(() => authStore.hasPerm('supplier:incident:gm_approve'))
const proposedTermsPlaceholder = '{"cycle": "月结45天", "deposit_pct": 20}'

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const incidentRows = ref<SupplierIncidentItem[]>([])
const incidentTotal = ref<number>(0)

const filters = reactive({
  keyword: '',
  incident_type: '' as SupplierIncidentType | '',
  major_change_type: '' as MajorChangeType | '',
  incident_status: '' as SupplierIncidentStatus | '',
  overdue_only: false,
  page: 1,
  page_size: 20,
})

const patrolRunning = ref<boolean>(false)
const lastPatrolNotice = ref<string>('')

// RULE-036 敏感列严格标记 sensitiveCost: true，未授权角色物理裁剪
const incidentColumns: SmartBizTableColumn[] = [
  { prop: 'incident_no', label: '异常单号 / 供应商', width: 225, fixed: 'left', slotName: 'incNoCol' },
  { prop: 'incident_type_label', label: '7类履约异常', width: 120, slotName: 'incTypeCol' },
  { prop: 'major_change_label', label: '五大重大事项', width: 162, slotName: 'majorCol' },
  {
    prop: 'deduction_amount',
    label: '违约扣款',
    width: 108,
    align: 'right',
    sensitiveCost: true,
    slotName: 'deductionCol',
  },
  {
    prop: 'proposed_unit_cost_price',
    label: '拟调采购单价',
    width: 118,
    align: 'right',
    sensitiveCost: true,
    slotName: 'proposedPriceCol',
  },
  { prop: 'is_overdue_48h', label: '48h 闭环耗时', width: 132, align: 'center', slotName: 'overdueCol' },
  { prop: 'incident_status', label: '双签状态', width: 175, align: 'center', slotName: 'statusCol' },
  { prop: 'actions', label: '操作', width: 135, fixed: 'right', slotName: 'rowActions' },
]

const incidentTableRows = computed<Record<string, unknown>[]>(
  () => incidentRows.value as unknown as Record<string, unknown>[],
)

function asIncidentRow(row: Record<string, unknown>): SupplierIncidentItem {
  return row as unknown as SupplierIncidentItem
}

function statusBadgeTone(status: string): BadgeStatus {
  if (status === 'CLOSED_EXECUTED') {
    return 'success'
  }
  if (status === 'PENDING_GM') {
    return 'violet'
  }
  if (status === 'PENDING_DEPT_HEAD' || status === 'RECTIFYING') {
    return 'warning'
  }
  if (status === 'OPEN') {
    return 'info'
  }
  return 'muted'
}

function majorBadgeTone(code: string): BadgeStatus {
  if (code === 'ELIMINATE') {
    return 'danger'
  }
  return 'violet'
}

function statusLabel(status: string): string {
  const map: Record<string, string> = {
    OPEN: '已提报待整改',
    RECTIFYING: '整改处理中',
    PENDING_DEPT_HEAD: '待商品主管初审',
    PENDING_GM: '待总经理终审(主档锁定)',
    CLOSED_EXECUTED: '已双签生效/结案',
    REJECTED: '已驳回',
  }
  return map[status] ?? status
}

async function fetchIncidents(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const data = await listSupplierIncidents({
      keyword: filters.keyword || undefined,
      incident_type: filters.incident_type || undefined,
      major_change_type: filters.major_change_type || undefined,
      incident_status: filters.incident_status || undefined,
      overdue_only: filters.overdue_only || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    incidentRows.value = data.records
    incidentTotal.value = data.total
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载供应商履约异常列表失败'
  } finally {
    loadingList.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchIncidents()
}

async function handleRunOverduePatrol(): Promise<void> {
  patrolRunning.value = true
  lastPatrolNotice.value = ''
  try {
    const res = await runSupplierIncidentWorkflow({ action: 'OVERDUE_PATROL' })
    if (res.overdue_incident_nos.length > 0 || res.ticket_nos.length > 0) {
      lastPatrolNotice.value = `48h 超期巡检捕获 ${res.overdue_incident_nos.length} 单未闭环异常（${res.overdue_incident_nos.join('、')}），已生成 CHK-NEW1 工单：${res.ticket_nos.join('、')}`
      ElMessage.warning(lastPatrolNotice.value)
    } else {
      lastPatrolNotice.value = `48h 超期巡检通过：已核查 ${res.checked_count} 单，无超期未闭环异常`
      ElMessage.success(lastPatrolNotice.value)
    }
    await fetchIncidents()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行 48h 超期巡检失败')
  } finally {
    patrolRunning.value = false
  }
}

// =========================================================================
// 提报履约异常 / 五大重大事项变更抽屉 (useUnsavedGuard)
// =========================================================================
const createDrawerVisible = ref<boolean>(false)
const createSubmitting = ref<boolean>(false)
const createDirty = ref<boolean>(false)
const createError = ref<string>('')

const createForm = reactive({
  supplier_id: 1 as number | null,
  related_spu_code: '',
  related_po_no: '',
  incident_type: 'QUALITY_DEFECT' as SupplierIncidentType,
  incident_desc: '',
  major_change_type: 'NONE' as MajorChangeType,
  target_profile_status: 'PAUSED' as 'ACTIVE' | 'PAUSED' | 'ELIMINATED',
  deduction_amount: '',
  proposed_unit_cost_price: '',
  proposed_settlement_terms_text: '',
})

const createUnsavedGuard = useUnsavedGuard({
  formKey: 'page006:supplier-incident-create',
  label: '供应商履约异常与重大变更提报草稿',
  isDirty: () => createDrawerVisible.value && createDirty.value,
  getDraftPayload: () => ({
    supplier_id: createForm.supplier_id,
    related_spu_code: createForm.related_spu_code,
    related_po_no: createForm.related_po_no,
    incident_type: createForm.incident_type,
    incident_desc: createForm.incident_desc,
    major_change_type: createForm.major_change_type,
  }),
})

const isCreatingMajor = computed<boolean>(() => createForm.major_change_type !== 'NONE')
const showTargetStatusField = computed<boolean>(
  () =>
    createForm.major_change_type === 'COOP_STATUS' ||
    createForm.major_change_type === 'ELIMINATE',
)
const showDeductionField = computed<boolean>(
  () =>
    !maskCostPrice.value &&
    (createForm.major_change_type === 'DEDUCTION' ||
      createForm.major_change_type === 'PRICE_CHANGE'),
)
const showProposedPriceField = computed<boolean>(
  () => !maskCostPrice.value && createForm.major_change_type === 'PRICE_CHANGE',
)
const showProposedTermsField = computed<boolean>(
  () => !maskCostPrice.value && createForm.major_change_type === 'TERMS_CHANGE',
)

function openCreateDrawer(prefill?: IncidentPrefillParams | null): void {
  createError.value = ''
  createDirty.value = false
  createForm.supplier_id = prefill?.supplier_id ?? props.suppliers[0]?.id ?? 1
  createForm.related_spu_code = prefill?.spu_code ?? ''
  createForm.related_po_no = prefill?.po_no ?? ''
  createForm.incident_type = prefill?.incident_type ?? 'QUALITY_DEFECT'
  createForm.incident_desc = ''
  createForm.major_change_type = 'NONE'
  createForm.target_profile_status = 'PAUSED'
  createForm.deduction_amount = ''
  createForm.proposed_unit_cost_price = ''
  createForm.proposed_settlement_terms_text = ''
  createDrawerVisible.value = true
}

watch(
  () => props.prefill,
  (val) => {
    if (val && (val.supplier_id || val.spu_code || val.po_no || val.incident_type)) {
      openCreateDrawer(val)
    }
  },
  { immediate: true },
)

async function handleSubmitCreate(): Promise<void> {
  createError.value = ''
  if (!createForm.supplier_id || !createForm.incident_desc.trim()) {
    createError.value = '请选择供应商并填写履约异常详情说明'
    return
  }

  let parsedTerms: Record<string, unknown> | undefined
  if (showProposedTermsField.value && createForm.proposed_settlement_terms_text.trim()) {
    try {
      const obj: unknown = JSON.parse(createForm.proposed_settlement_terms_text)
      if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
        parsedTerms = obj as Record<string, unknown>
      } else {
        throw new Error('JSON must be object')
      }
    } catch {
      createError.value = '拟变更结算条款必须为合法 JSON 对象'
      return
    }
  }

  const payload: SupplierIncidentWorkflowRequest = {
    action: 'CREATE',
    supplier_id: createForm.supplier_id,
    related_spu_code: createForm.related_spu_code.trim() || null,
    related_po_no: createForm.related_po_no.trim() || null,
    incident_type: createForm.incident_type,
    incident_desc: createForm.incident_desc.trim(),
    major_change_type: createForm.major_change_type,
  }
  if (showTargetStatusField.value) {
    payload.target_profile_status =
      createForm.major_change_type === 'ELIMINATE' ? 'ELIMINATED' : createForm.target_profile_status
  }
  // RULE-036: 仅当非脱敏授权角色时提交扣款、采购单价与结算条款
  if (showDeductionField.value && createForm.deduction_amount.trim()) {
    payload.deduction_amount = createForm.deduction_amount.trim()
  }
  if (showProposedPriceField.value && createForm.proposed_unit_cost_price.trim()) {
    payload.proposed_unit_cost_price = createForm.proposed_unit_cost_price.trim()
  }
  if (showProposedTermsField.value && parsedTerms) {
    payload.proposed_settlement_terms = parsedTerms
  }

  createSubmitting.value = true
  try {
    const res = await runSupplierIncidentWorkflow(payload)
    createDirty.value = false
    createUnsavedGuard.clearSavedDraft()
    createDrawerVisible.value = false
    if (isCreatingMajor.value) {
      ElMessage.warning(
        `重大事项单 ${res.incident_no ?? ''} 已创建并进入商品主管初审 (PENDING_DEPT_HEAD)，双签完成前供应商主档保持锁定原值`,
      )
    } else {
      ElMessage.success(`供应商履约异常单 ${res.incident_no ?? ''} 已提报`)
    }
    await fetchIncidents()
  } catch (err: unknown) {
    createError.value = err instanceof Error ? err.message : '提报供应商履约异常失败'
  } finally {
    createSubmitting.value = false
  }
}

// =========================================================================
// 串行双签审批与整改闭环抽屉 (PENDING_DEPT_HEAD -> PENDING_GM -> CLOSED_EXECUTED)
// =========================================================================
const workflowDrawerVisible = ref<boolean>(false)
const workflowLoading = ref<boolean>(false)
const workflowSubmitting = ref<boolean>(false)
const activeIncident = ref<SupplierIncidentItem | null>(null)
const workflow40302Error = ref<string>('')
const workflow40303Error = ref<string>('')
const workflow40304Error = ref<string>('')
const workflowGeneralError = ref<string>('')
const workflowSuccessMsg = ref<string>('')

const workflowForm = reactive({
  rectify_result: '',
  approval_comment: '',
})

const isSelfSubmitter = computed<boolean>(() => {
  const uid = authStore.user?.user_id
  const creator = activeIncident.value?.created_by
  return typeof uid === 'number' && typeof creator === 'number' && uid === creator
})

const isSameAsDeptApprover = computed<boolean>(() => {
  const uid = authStore.user?.user_id
  const deptApprover = activeIncident.value?.dept_head_approver_id
  return (
    activeIncident.value?.incident_status === 'PENDING_GM' &&
    typeof uid === 'number' &&
    typeof deptApprover === 'number' &&
    uid === deptApprover
  )
})

const isSelfReviewBlocked = computed<boolean>(
  () => isSelfSubmitter.value || isSameAsDeptApprover.value,
)

const isOrdinaryActive = computed<boolean>(() => {
  const inc = activeIncident.value
  return Boolean(
    inc &&
      !inc.is_major_change &&
      (inc.incident_status === 'OPEN' || inc.incident_status === 'RECTIFYING'),
  )
})

const isPendingDeptHead = computed<boolean>(
  () => activeIncident.value?.incident_status === 'PENDING_DEPT_HEAD',
)

const isPendingGm = computed<boolean>(() => activeIncident.value?.incident_status === 'PENDING_GM')

function clearWorkflowErrors(): void {
  workflow40302Error.value = ''
  workflow40303Error.value = ''
  workflow40304Error.value = ''
  workflowGeneralError.value = ''
  workflowSuccessMsg.value = ''
}

async function openWorkflowDrawer(row: SupplierIncidentItem): Promise<void> {
  clearWorkflowErrors()
  activeIncident.value = row
  workflowForm.rectify_result = row.rectify_result ?? ''
  workflowForm.approval_comment = ''
  workflowDrawerVisible.value = true
  workflowLoading.value = true
  try {
    activeIncident.value = await getSupplierIncidentDetail(row.id)
    workflowForm.rectify_result = activeIncident.value.rectify_result ?? ''
  } catch {
    // 保留列表快照作为降级展示
  } finally {
    workflowLoading.value = false
  }
}

async function handleOrdinaryAction(action: 'RECTIFY' | 'CLOSE_NORMAL'): Promise<void> {
  if (!activeIncident.value) {
    return
  }
  clearWorkflowErrors()
  workflowSubmitting.value = true
  const incId = activeIncident.value.id
  try {
    const res = await runSupplierIncidentWorkflow(
      {
        action,
        incident_id: incId,
        rectify_result: workflowForm.rectify_result.trim(),
        approval_comment: workflowForm.approval_comment.trim(),
        version: activeIncident.value.version,
      },
      {
        onConflictResolved: async () => {
          activeIncident.value = await getSupplierIncidentDetail(incId)
          await fetchIncidents()
        },
      },
    )
    if (res.incident) {
      activeIncident.value = res.incident
    }
    workflowSuccessMsg.value =
      action === 'CLOSE_NORMAL' ? '普通履约异常已结案闭环' : '整改结果已回写'
    ElMessage.success(workflowSuccessMsg.value)
    await fetchIncidents()
  } catch (err: unknown) {
    const dualErr = extractIncidentDualSignError(err)
    if (dualErr) {
      workflow40304Error.value = dualErr
      return
    }
    workflowGeneralError.value = err instanceof Error ? err.message : '操作失败'
  } finally {
    workflowSubmitting.value = false
  }
}

async function handleApprovalAction(
  action: 'DEPT_HEAD_APPROVE' | 'GM_APPROVE' | 'REJECT',
): Promise<void> {
  if (!activeIncident.value) {
    return
  }
  clearWorkflowErrors()
  workflowSubmitting.value = true
  const incId = activeIncident.value.id
  try {
    const res = await approveSupplierIncident(
      incId,
      {
        action,
        approval_comment: workflowForm.approval_comment.trim(),
        version: activeIncident.value.version,
      },
      {
        onConflictResolved: async (resolved) => {
          if (resolved.incident) {
            activeIncident.value = resolved.incident
          } else {
            activeIncident.value = await getSupplierIncidentDetail(incId)
          }
          if (resolved.supplier_updated) {
            emit('supplier-updated')
          }
          await fetchIncidents()
        },
      },
    )
    if (res.incident) {
      activeIncident.value = res.incident
    }
    if (action === 'DEPT_HEAD_APPROVE') {
      workflowSuccessMsg.value =
        '第 1 棒商品/采购主管初审已签批，流转至总经理终审 (PENDING_GM)；主档当前仍锁定原值！'
      ElMessage.warning(workflowSuccessMsg.value)
    } else if (action === 'GM_APPROVE') {
      workflowSuccessMsg.value = res.supplier_updated
        ? '第 2 棒总经理终审签批完成，重大变更已正式生效并更新供应商主档 (CLOSED_EXECUTED)！'
        : '总经理终审签批完成 (CLOSED_EXECUTED)'
      ElMessage.success(workflowSuccessMsg.value)
      if (res.supplier_updated) {
        emit('supplier-updated')
      }
    } else {
      workflowSuccessMsg.value = '已驳回该重大事项变更申请'
      ElMessage.info(workflowSuccessMsg.value)
    }
    workflowForm.approval_comment = ''
    await fetchIncidents()
  } catch (err: unknown) {
    const gmErr = extractIncidentGmOnlyError(err)
    if (gmErr) {
      workflow40302Error.value = gmErr
      return
    }
    const sodErr = extractIncidentSelfReviewError(err)
    if (sodErr) {
      workflow40303Error.value = sodErr
      return
    }
    const dualErr = extractIncidentDualSignError(err)
    if (dualErr) {
      workflow40304Error.value = dualErr
      return
    }
    workflowGeneralError.value = err instanceof Error ? err.message : '双签审批操作失败'
  } finally {
    workflowSubmitting.value = false
  }
}

onMounted(() => {
  void fetchIncidents()
})

defineExpose({
  openCreateDrawer,
  openWorkflowDrawer,
  handleSubmitCreate,
  handleOrdinaryAction,
  handleApprovalAction,
  handleRunOverduePatrol,
  fetchIncidents,
  createForm,
  workflowForm,
  activeIncident,
})
</script>

<template>
  <div class="aj-panel incident-panel" data-testid="supplier-incident-panel">
    <div class="toolbar-row">
      <div class="filter-group">
        <el-input
          v-model="filters.keyword"
          size="small"
          clearable
          placeholder="按异常单号 / 供应商 / 款号检索"
          style="width: 220px"
          @keyup.enter="handleSearch"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <el-select
          v-model="filters.incident_type"
          size="small"
          clearable
          placeholder="全部 7 类履约异常"
          style="width: 150px"
          @change="handleSearch"
        >
          <el-option
            v-for="item in SUPPLIER_INCIDENT_TYPES"
            :key="item.code"
            :label="item.label"
            :value="item.code"
          />
        </el-select>

        <el-select
          v-model="filters.major_change_type"
          size="small"
          clearable
          placeholder="重大变更项"
          style="width: 160px"
          @change="handleSearch"
        >
          <el-option
            v-for="m in MAJOR_CHANGE_TYPES"
            :key="m.code"
            :label="m.label"
            :value="m.code"
          />
        </el-select>

        <el-select
          v-model="filters.incident_status"
          size="small"
          clearable
          placeholder="双签审批阶段"
          style="width: 155px"
          @change="handleSearch"
        >
          <el-option label="待商品主管初审" value="PENDING_DEPT_HEAD" />
          <el-option label="待总经理终审" value="PENDING_GM" />
          <el-option label="已双签生效/结案" value="CLOSED_EXECUTED" />
          <el-option label="已提报待整改" value="OPEN" />
          <el-option label="整改处理中" value="RECTIFYING" />
          <el-option label="已驳回" value="REJECTED" />
        </el-select>

        <el-checkbox v-model="filters.overdue_only" size="small" @change="handleSearch">
          仅看超 48h 未闭环
        </el-checkbox>

        <el-button size="small" plain :icon="Refresh" :loading="loadingList" @click="fetchIncidents">
          刷新
        </el-button>
      </div>

      <div class="btn-group">
        <el-button
          size="small"
          plain
          :icon="WarningFilled"
          :loading="patrolRunning"
          data-testid="run-overdue-patrol-btn"
          @click="handleRunOverduePatrol"
        >
          48h 超期巡检 (CHK-NEW1)
        </el-button>
        <el-button
          v-perm="'supplier:incident:create'"
          size="small"
          type="primary"
          :icon="Plus"
          data-testid="open-create-incident-btn"
          @click="openCreateDrawer(null)"
        >
          提报履约异常
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="lastPatrolNotice"
      :title="lastPatrolNotice"
      type="warning"
      show-icon
      data-testid="overdue-patrol-notice"
    />
    <el-alert v-if="listError" :title="listError" type="error" show-icon />

    <SmartBizTable
      :data="incidentTableRows"
      :columns="incidentColumns"
      :loading="loadingList"
      :show-mask-notice="true"
      row-key="id"
      data-testid="supplier-incidents-table"
    >
      <template #incNoCol="{ row }">
        <div class="cell-stack">
          <strong class="aj-num inc-no">{{ asIncidentRow(row).incident_no }}</strong>
          <span class="sub-line">
            {{ asIncidentRow(row).supplier_name }} ({{ asIncidentRow(row).supplier_code }})
          </span>
          <span
            v-if="asIncidentRow(row).related_spu_code || asIncidentRow(row).related_po_no"
            class="sub-line aj-num"
          >
            {{ asIncidentRow(row).related_spu_code || '' }}
            {{ asIncidentRow(row).related_po_no || '' }}
          </span>
        </div>
      </template>

      <template #incTypeCol="{ row }">
        <span class="inc-type-text">{{ asIncidentRow(row).incident_type_label }}</span>
      </template>

      <template #majorCol="{ row }">
        <StatusBadge
          v-if="asIncidentRow(row).is_major_change"
          :status="majorBadgeTone(asIncidentRow(row).major_change_type)"
          :label="asIncidentRow(row).major_change_label"
          :data-testid="`major-badge-${asIncidentRow(row).incident_no}`"
        />
        <StatusBadge v-else status="muted" label="普通履约异常" />
      </template>

      <template #deductionCol="{ row }">
        <span class="aj-num">
          {{
            asIncidentRow(row).deduction_amount ? `¥ ${asIncidentRow(row).deduction_amount}` : '—'
          }}
        </span>
      </template>

      <template #proposedPriceCol="{ row }">
        <span class="aj-num">
          {{
            asIncidentRow(row).proposed_unit_cost_price
              ? `¥ ${asIncidentRow(row).proposed_unit_cost_price}`
              : '—'
          }}
        </span>
      </template>

      <template #overdueCol="{ row }">
        <StatusBadge
          v-if="asIncidentRow(row).is_overdue_48h"
          status="danger"
          pulse
          :label="`超 48h (${asIncidentRow(row).elapsed_hours}h)`"
          :data-testid="`overdue-48h-${asIncidentRow(row).incident_no}`"
        />
        <span v-else class="sub-line aj-num">{{ asIncidentRow(row).elapsed_hours }}h</span>
      </template>

      <template #statusCol="{ row }">
        <StatusBadge
          :status="statusBadgeTone(asIncidentRow(row).incident_status)"
          :label="statusLabel(asIncidentRow(row).incident_status)"
          :data-testid="`incident-status-${asIncidentRow(row).incident_no}`"
        />
      </template>

      <template #rowActions="{ row }">
        <el-button
          link
          size="small"
          class="action-link"
          :data-testid="`open-incident-workflow-${asIncidentRow(row).incident_no}`"
          @click="openWorkflowDrawer(asIncidentRow(row))"
        >
          {{ asIncidentRow(row).is_major_change ? '双签审批 / 详情' : '整改 / 结案' }}
        </el-button>
      </template>
    </SmartBizTable>

    <div v-if="incidentTotal > filters.page_size" class="pager-bar">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="incidentTotal"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        @change="fetchIncidents"
      />
    </div>

    <!-- ==================== 提报履约异常 / 五大重大事项变更抽屉 ==================== -->
    <el-drawer
      v-model="createDrawerVisible"
      title="提报供应商履约异常与五大重大事项双签 (API-014)"
      size="560px"
      data-testid="create-incident-drawer"
    >
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-form label-position="top" size="small">
        <el-form-item label="目标供应商" required>
          <el-select
            v-if="suppliers.length > 0"
            v-model="createForm.supplier_id"
            style="width: 100%"
            @change="createDirty = true"
          >
            <el-option
              v-for="s in suppliers"
              :key="s.id"
              :label="`${s.supplier_name} (${s.supplier_code})`"
              :value="s.id"
            />
          </el-select>
          <el-input-number
            v-else
            v-model="createForm.supplier_id"
            :min="1"
            :controls="false"
            style="width: 100%"
            data-testid="create-incident-supplier-id"
            @change="createDirty = true"
          />
        </el-form-item>

        <div class="two-col">
          <el-form-item label="履约异常类别（7 类必选其一）" required>
            <el-select
              v-model="createForm.incident_type"
              style="width: 100%"
              data-testid="create-incident-type-select"
              @change="createDirty = true"
            >
              <el-option
                v-for="item in SUPPLIER_INCIDENT_TYPES"
                :key="item.code"
                :label="item.label"
                :value="item.code"
              />
            </el-select>
          </el-form-item>

          <el-form-item label="五大重大事项变更（触发串行双签）">
            <el-select
              v-model="createForm.major_change_type"
              style="width: 100%"
              data-testid="create-major-change-select"
              @change="createDirty = true"
            >
              <el-option
                v-for="m in MAJOR_CHANGE_TYPES"
                :key="m.code"
                :label="m.label"
                :value="m.code"
              />
            </el-select>
          </el-form-item>
        </div>

        <div v-if="isCreatingMajor" class="amber-lock-callout" data-testid="major-lock-notice">
          <el-icon><Lock /></el-icon>
          <div>
            <strong>主档锁定保护 (RULE-016 / TC-016)：</strong>
            提交后将进入【商品主管初审 → 总经理终审签批】串行双签；终审前主档保持原值锁定！
          </div>
        </div>

        <div class="two-col">
          <el-form-item label="关联商品 SPU 货号 (可选)">
            <el-input
              v-model="createForm.related_spu_code"
              placeholder="如 SPU-2026AW-088"
              @input="createDirty = true"
            />
          </el-form-item>
          <el-form-item label="关联采购单号 PO (可选)">
            <el-input
              v-model="createForm.related_po_no"
              placeholder="如 PO-20261225-001"
              @input="createDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item v-if="showTargetStatusField" label="拟变更供应商合作状态">
          <el-select
            v-model="createForm.target_profile_status"
            style="width: 100%"
            @change="createDirty = true"
          >
            <el-option label="ACTIVE (合作生效)" value="ACTIVE" />
            <el-option label="PAUSED (暂停合作)" value="PAUSED" />
            <el-option label="ELIMINATED (淘汰拉黑)" value="ELIMINATED" />
          </el-select>
        </el-form-item>

        <!-- RULE-036: 扣款金额、拟调采购单价与结算条款仅成本授权岗位可见可填 -->
        <el-form-item v-if="showDeductionField" label="拟执行违约扣款金额 (元，仅总经理与采购可见)">
          <el-input
            v-model="createForm.deduction_amount"
            placeholder="如 1500.00"
            data-testid="create-deduction-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item
          v-if="showProposedPriceField"
          label="拟变更供货采购单价 (元，仅总经理与采购可见)"
        >
          <el-input
            v-model="createForm.proposed_unit_cost_price"
            placeholder="如 305.00"
            data-testid="create-proposed-price-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item
          v-if="showProposedTermsField"
          label="拟变更结算条款 JSON (仅总经理与采购可见)"
        >
          <el-input
            v-model="createForm.proposed_settlement_terms_text"
            type="textarea"
            :rows="2"
            :placeholder="proposedTermsPlaceholder"
            data-testid="create-proposed-terms-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item label="履约异常详情与取证说明" required>
          <el-input
            v-model="createForm.incident_desc"
            type="textarea"
            :rows="3"
            placeholder="请详述异常事实、涉及批次/数量与初步处置诉求"
            data-testid="create-incident-desc-input"
            @input="createDirty = true"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="createDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="createSubmitting"
            data-testid="submit-create-incident-btn"
            @click="handleSubmitCreate"
          >
            提交异常单
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- ==================== 串行双签审批与整改闭环抽屉 ==================== -->
    <el-drawer
      v-model="workflowDrawerVisible"
      :title="`${activeIncident?.incident_no || ''} 串行双签审核`"
      size="580px"
      data-testid="incident-workflow-drawer"
    >
      <div v-if="workflowLoading && !activeIncident" class="sub-line">正在加载异常单详情...</div>
      <div v-if="activeIncident" class="workflow-body">
        <!-- 串行双签 2 步深炭进度轴 (商品主管初审 → 总经理终审签批) -->
        <section
          v-if="activeIncident.is_major_change"
          class="charcoal-stepper-card"
          data-testid="dual-sign-stepper"
        >
          <div class="charcoal-stepper__head">
            <span class="charcoal-stepper__title">串行双签进度（商品主管初审 → 总经理终审签批）</span>
            <StatusBadge
              :status="statusBadgeTone(activeIncident.incident_status)"
              :label="statusLabel(activeIncident.incident_status)"
            />
          </div>

          <div class="charcoal-steps">
            <div
              class="charcoal-step"
              :class="{
                'is-done': Boolean(activeIncident.dept_head_approver_id),
                'is-current': isPendingDeptHead,
              }"
              data-testid="step-dept-head"
            >
              <span class="charcoal-step__marker" aria-hidden="true">
                <el-icon v-if="activeIncident.dept_head_approver_id"><Check /></el-icon>
                <span v-else class="charcoal-step__dot" />
              </span>
              <div class="charcoal-step__content">
                <strong class="charcoal-step__label">第一签：商品主管初审</strong>
                <span class="charcoal-step__meta aj-num">
                  {{
                    activeIncident.dept_head_approver_id
                      ? `${activeIncident.dept_head_approver_name || `UID#${activeIncident.dept_head_approver_id}`} · 已同意${activeIncident.dept_head_approved_at ? ` (${activeIncident.dept_head_approved_at.slice(0, 16).replace('T', ' ')})` : ''}`
                      : '当前待商品/采购主管初审'
                  }}
                </span>
              </div>
            </div>

            <div
              class="charcoal-step__line"
              :class="{ 'is-filled': Boolean(activeIncident.dept_head_approver_id) }"
              aria-hidden="true"
            />

            <div
              class="charcoal-step"
              :class="{
                'is-done': Boolean(activeIncident.gm_approver_id),
                'is-current': isPendingGm,
              }"
              data-testid="step-gm-final"
            >
              <span class="charcoal-step__marker" aria-hidden="true">
                <el-icon v-if="activeIncident.gm_approver_id"><Check /></el-icon>
                <span v-else class="charcoal-step__dot" />
              </span>
              <div class="charcoal-step__content">
                <strong class="charcoal-step__label">第二签：总经理终审签批</strong>
                <span class="charcoal-step__meta aj-num">
                  {{
                    activeIncident.gm_approver_id
                      ? `${activeIncident.gm_approver_name || `UID#${activeIncident.gm_approver_id}`} · 已终审生效${activeIncident.gm_approved_at ? ` (${activeIncident.gm_approved_at.slice(0, 16).replace('T', ' ')})` : ''}`
                      : isPendingGm
                        ? '当前待签 · 仅总经理有权终审生效'
                        : '待第一签通过后流转'
                  }}
                </span>
              </div>
            </div>
          </div>

          <div v-if="isPendingGm" class="amber-lock-callout" data-testid="master-locked-callout">
            <el-icon><Lock /></el-icon>
            <div>
              <strong>主档锁定保护：终审前主档保持原值锁定！</strong>
              仅总经理终审签批通过后原子生效（部门主管初审绝不改写合作状态、单价或条款 — TC-016）。
            </div>
          </div>
        </section>

        <!-- 异常摘要卡片（严格受 RULE-036 保护） -->
        <div class="inc-summary-card">
          <div class="inc-head-row">
            <strong class="aj-num">{{ activeIncident.incident_no }}</strong>
            <StatusBadge
              :status="statusBadgeTone(activeIncident.incident_status)"
              :label="statusLabel(activeIncident.incident_status)"
            />
          </div>
          <div class="sub-line">
            合作方：<strong>{{ activeIncident.supplier_name }}</strong>
            ({{ activeIncident.supplier_code }}) · 主档现状：
            <code class="aj-mono">{{ activeIncident.supplier_profile_status }}</code> · v{{
              activeIncident.version
            }}
          </div>
          <div class="sub-line">
            异常类型：{{ activeIncident.incident_type_label }} · 重大事项：{{
              activeIncident.major_change_label
            }}
            · 发起人：{{ activeIncident.created_by_name }}
          </div>
          <p class="inc-desc">{{ activeIncident.incident_desc }}</p>

          <div v-if="activeIncident.is_major_change" class="change-summary-box">
            <div v-if="activeIncident.target_profile_status">
              拟变更合作状态：<strong>{{ activeIncident.target_profile_status }}</strong>
            </div>
            <div v-if="!maskCostPrice && activeIncident.proposed_unit_cost_price">
              拟调整单价：
              <strong class="aj-num">
                {{
                  activeIncident.current_unit_cost_price
                    ? `¥ ${activeIncident.current_unit_cost_price} → `
                    : ''
                }}
                ¥ {{ activeIncident.proposed_unit_cost_price }}
              </strong>
            </div>
            <div
              v-if="
                !maskCostPrice &&
                  activeIncident.deduction_amount &&
                  Number(activeIncident.deduction_amount) > 0
              "
            >
              拟执行违约扣款：
              <strong class="aj-num">¥ {{ activeIncident.deduction_amount }}</strong>
            </div>
            <div v-if="!maskCostPrice && activeIncident.proposed_settlement_terms">
              拟变更结算条款：
              <code class="aj-mono">{{ JSON.stringify(activeIncident.proposed_settlement_terms) }}</code>
            </div>
            <div
              v-if="
                !maskCostPrice &&
                  (activeIncident.proposed_unit_cost_price ||
                    activeIncident.deduction_amount ||
                    activeIncident.proposed_settlement_terms)
              "
              class="cost-audience-note"
            >
              仅总经理与采购负责人可见
            </div>
          </div>
        </div>

        <!-- 错误与反馈横幅 -->
        <div
          v-if="isSelfReviewBlocked && (isPendingDeptHead || isPendingGm)"
          class="error-banner-red"
          data-testid="incident-self-review-banner"
        >
          <strong>职责分离 (40303)：</strong>提报发起人或前序初审人禁止同人自审/双签，审批按钮已禁用！
        </div>
        <div v-if="workflow40302Error" class="error-banner-red" data-testid="incident-40302-banner">
          <strong>40302 仅总经理终审拦截：</strong>{{ workflow40302Error }}
        </div>
        <div v-if="workflow40303Error" class="error-banner-red" data-testid="incident-40303-banner">
          <strong>40303 防自审拦截：</strong>{{ workflow40303Error }}
        </div>
        <div v-if="workflow40304Error" class="error-banner-red" data-testid="incident-40304-banner">
          <strong>40304 串行双签拦截：</strong>{{ workflow40304Error }}
        </div>
        <el-alert v-if="workflowGeneralError" :title="workflowGeneralError" type="error" show-icon />
        <div v-if="workflowSuccessMsg" class="success-banner" data-testid="incident-workflow-success">
          {{ workflowSuccessMsg }}
        </div>

        <!-- 普通履约异常整改与结案 -->
        <el-form v-if="isOrdinaryActive" label-position="top" size="small">
          <el-form-item label="整改回写结果">
            <el-input v-model="workflowForm.rectify_result" type="textarea" :rows="2" />
          </el-form-item>
          <div class="btn-group">
            <el-button
              plain
              :loading="workflowSubmitting"
              data-testid="ordinary-rectify-btn"
              @click="handleOrdinaryAction('RECTIFY')"
            >
              回写整改记录
            </el-button>
            <el-button
              type="primary"
              :loading="workflowSubmitting"
              data-testid="ordinary-close-btn"
              @click="handleOrdinaryAction('CLOSE_NORMAL')"
            >
              整改合格结案
            </el-button>
          </div>
        </el-form>

        <!-- 重大事项双签审批操作区 -->
        <el-form v-if="isPendingDeptHead || isPendingGm" label-position="top" size="small">
          <el-form-item label="审批签批意见（写入防篡改审计日志）">
            <el-input
              v-model="workflowForm.approval_comment"
              type="textarea"
              :rows="2"
              placeholder="请填写初审/终审意见或驳回原因"
              data-testid="approval-comment-input"
            />
          </el-form-item>

          <div v-if="isPendingDeptHead" class="btn-group">
            <el-button
              v-perm="'supplier:incident:dept_approve'"
              plain
              :icon="Close"
              :loading="workflowSubmitting"
              data-testid="dept-head-reject-btn"
              @click="handleApprovalAction('REJECT')"
            >
              初审驳回
            </el-button>
            <el-button
              v-perm="'supplier:incident:dept_approve'"
              type="primary"
              :icon="Check"
              :disabled="isSelfSubmitter"
              :loading="workflowSubmitting"
              data-testid="dept-head-approve-btn"
              @click="handleApprovalAction('DEPT_HEAD_APPROVE')"
            >
              商品主管初审通过
            </el-button>
            <StatusBadge v-if="!canDeptApprove" status="muted" label="待商品/采购主管初审" />
          </div>

          <div v-if="isPendingGm" class="btn-group">
            <el-button
              v-perm="'supplier:incident:gm_approve'"
              plain
              :icon="Close"
              :loading="workflowSubmitting"
              data-testid="gm-final-reject-btn"
              @click="handleApprovalAction('REJECT')"
            >
              驳回
            </el-button>
            <el-button
              v-perm="'supplier:incident:gm_approve'"
              type="primary"
              :icon="Lock"
              :disabled="isSelfReviewBlocked"
              :loading="workflowSubmitting"
              data-testid="gm-final-approve-btn"
              @click="handleApprovalAction('GM_APPROVE')"
            >
              总经理终审签批生效
            </el-button>
            <StatusBadge
              v-if="!canGmApprove"
              status="warning"
              label="仅总经理(ROLE_GM)有权终审签批生效"
              data-testid="gm-only-final-hint"
            />
          </div>
        </el-form>
      </div>
    </el-drawer>
  </div>
</template>

<style scoped>
.incident-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.cell-stack,
.workflow-body {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.workflow-body {
  gap: 14px;
}

.inc-no {
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.inc-type-text {
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.action-link {
  color: var(--aj-ink, #1f1f1f);
  font-weight: 500;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

/* 2 步深炭串行双签进度轴 */
.charcoal-stepper-card {
  padding: 16px;
  border-radius: 14px;
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.charcoal-stepper__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.charcoal-stepper__title {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.charcoal-steps {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.charcoal-step {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.charcoal-step__marker {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  border: 1.5px solid var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink-3, #78736b);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 13px;
}

.charcoal-step.is-done .charcoal-step__marker {
  background-color: var(--aj-ink, #1f1f1f);
  border-color: var(--aj-ink, #1f1f1f);
  color: #ffffff;
}

.charcoal-step.is-current .charcoal-step__marker {
  border-color: var(--aj-ink, #1f1f1f);
  box-shadow: 0 0 0 3px rgba(31, 31, 31, 0.12);
}

.charcoal-step__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--aj-line-strong, #d6d2cb);
}

.charcoal-step.is-current .charcoal-step__dot {
  background-color: var(--aj-ink, #1f1f1f);
}

.charcoal-step__line {
  width: 1.5px;
  height: 20px;
  margin-left: 11px;
  background-color: var(--aj-line, #e6e3de);
}

.charcoal-step__line.is-filled {
  background-color: var(--aj-ink, #1f1f1f);
}

.charcoal-step__content {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.charcoal-step__label {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.charcoal-step__meta {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.amber-lock-callout {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 11px 14px;
  border-radius: 12px;
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
  font-size: 12.5px;
  line-height: 1.5;
}

.inc-summary-card {
  padding: 14px 16px;
  border-radius: 14px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.inc-head-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.inc-desc {
  margin: 4px 0 0;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.55;
}

.change-summary-box {
  padding: 10px 12px;
  border-radius: 10px;
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  font-size: 12.5px;
  color: var(--aj-ink, #1f1f1f);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cost-audience-note {
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--aj-ink-3, #78736b);
}

.error-banner-red {
  padding: 10px 12px;
  border-radius: 10px;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: 12.5px;
}

.success-banner {
  padding: 10px 12px;
  border-radius: 10px;
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink, #00785b);
  font-size: 12.5px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
