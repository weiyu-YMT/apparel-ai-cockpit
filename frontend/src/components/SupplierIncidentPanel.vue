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
  { prop: 'major_change_label', label: '重大变更双签项', width: 165, slotName: 'majorCol' },
  {
    prop: 'deduction_amount',
    label: '违约扣款',
    width: 105,
    align: 'right',
    sensitiveCost: true,
    slotName: 'deductionCol',
  },
  {
    prop: 'proposed_unit_cost_price',
    label: '拟调采购单价',
    width: 115,
    align: 'right',
    sensitiveCost: true,
    slotName: 'proposedPriceCol',
  },
  { prop: 'is_overdue_48h', label: '48h 闭环时效', width: 140, align: 'center', slotName: 'overdueCol' },
  { prop: 'incident_status', label: '审批阶段与状态', width: 170, align: 'center', slotName: 'statusCol' },
  { prop: 'actions', label: '操作', width: 145, fixed: 'right', slotName: 'rowActions' },
]

const incidentTableRows = computed<Record<string, unknown>[]>(
  () => incidentRows.value as unknown as Record<string, unknown>[],
)

function asIncidentRow(row: Record<string, unknown>): SupplierIncidentItem {
  return row as unknown as SupplierIncidentItem
}

function statusTagType(status: string): 'danger' | 'warning' | 'success' | 'info' | 'primary' {
  if (status === 'CLOSED_EXECUTED') {
    return 'success'
  }
  if (status === 'PENDING_GM') {
    return 'danger'
  }
  if (status === 'PENDING_DEPT_HEAD' || status === 'RECTIFYING') {
    return 'warning'
  }
  if (status === 'OPEN') {
    return 'primary'
  }
  return 'info'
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
  () => createForm.major_change_type === 'COOP_STATUS' || createForm.major_change_type === 'ELIMINATE',
)
const showDeductionField = computed<boolean>(
  () =>
    !maskCostPrice.value &&
    (createForm.major_change_type === 'DEDUCTION' || createForm.major_change_type === 'PRICE_CHANGE'),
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
    inc && !inc.is_major_change && (inc.incident_status === 'OPEN' || inc.incident_status === 'RECTIFYING'),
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
  <div class="incident-panel" data-testid="supplier-incident-panel">
    <div class="toolbar-row">
      <div class="filter-group">
        <el-input
          v-model="filters.keyword"
          size="small"
          clearable
          placeholder="按异常单号 / 供应商 / 款号检索"
          style="width: 225px"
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
          style="width: 155px"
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
          style="width: 165px"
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
          placeholder="审批与流转状态"
          style="width: 160px"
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
          仅看超 48h 未闭环 (CHK-NEW1)
        </el-checkbox>

        <el-button size="small" plain :icon="Refresh" :loading="loadingList" @click="fetchIncidents">
          刷新
        </el-button>
      </div>

      <div class="btn-group">
        <el-button
          size="small"
          type="warning"
          plain
          :icon="WarningFilled"
          :loading="patrolRunning"
          data-testid="run-overdue-patrol-btn"
          @click="handleRunOverduePatrol"
        >
          触发 48h 超期巡检 (CHK-NEW1)
        </el-button>
        <el-button
          v-perm="'supplier:incident:create'"
          size="small"
          type="primary"
          :icon="Plus"
          data-testid="open-create-incident-btn"
          @click="openCreateDrawer(null)"
        >
          提报履约异常 / 重大事项双签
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
          <strong class="mono">{{ asIncidentRow(row).incident_no }}</strong>
          <span class="sub-line">
            {{ asIncidentRow(row).supplier_name }} ({{ asIncidentRow(row).supplier_code }})
          </span>
          <span v-if="asIncidentRow(row).related_spu_code || asIncidentRow(row).related_po_no" class="sub-line">
            {{ asIncidentRow(row).related_spu_code || '' }} {{ asIncidentRow(row).related_po_no || '' }}
          </span>
        </div>
      </template>

      <template #incTypeCol="{ row }">
        <el-tag size="small" effect="plain">{{ asIncidentRow(row).incident_type_label }}</el-tag>
      </template>

      <template #majorCol="{ row }">
        <el-tag
          v-if="asIncidentRow(row).is_major_change"
          type="danger"
          effect="dark"
          size="small"
          :data-testid="`major-badge-${asIncidentRow(row).incident_no}`"
        >
          <el-icon><Lock /></el-icon>
          {{ asIncidentRow(row).major_change_label }}
        </el-tag>
        <el-tag v-else size="small" type="info" effect="plain">普通履约异常</el-tag>
      </template>

      <template #deductionCol="{ row }">
        <span class="mono">
          {{ asIncidentRow(row).deduction_amount ? `¥${asIncidentRow(row).deduction_amount}` : '—' }}
        </span>
      </template>

      <template #proposedPriceCol="{ row }">
        <span class="mono">
          {{
            asIncidentRow(row).proposed_unit_cost_price
              ? `¥${asIncidentRow(row).proposed_unit_cost_price}`
              : '—'
          }}
        </span>
      </template>

      <template #overdueCol="{ row }">
        <el-tag
          v-if="asIncidentRow(row).is_overdue_48h"
          type="danger"
          effect="dark"
          size="small"
          :data-testid="`overdue-48h-${asIncidentRow(row).incident_no}`"
        >
          超 48h ({{ asIncidentRow(row).elapsed_hours }}h)
        </el-tag>
        <span v-else class="sub-line mono">{{ asIncidentRow(row).elapsed_hours }}h</span>
      </template>

      <template #statusCol="{ row }">
        <el-tag
          :type="statusTagType(asIncidentRow(row).incident_status)"
          effect="dark"
          size="small"
          :data-testid="`incident-status-${asIncidentRow(row).incident_no}`"
        >
          {{ statusLabel(asIncidentRow(row).incident_status) }}
        </el-tag>
      </template>

      <template #rowActions="{ row }">
        <el-button
          link
          type="primary"
          size="small"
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

    <!-- ==================== 提报履约异常 / 重大事项变更抽屉 ==================== -->
    <el-drawer
      v-model="createDrawerVisible"
      title="提报供应商履约异常与五大重大事项双签 (API-014)"
      size="540px"
      data-testid="create-incident-drawer"
    >
      <el-alert v-if="createError" :title="createError" type="error" show-icon style="margin-bottom: 10px" />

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

          <el-form-item label="五大重大事项变更（勾选触发串行双签）">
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

        <div v-if="isCreatingMajor" class="warn-banner" data-testid="major-lock-notice">
          <strong>重大事项串行双签内控 (RULE-016 / TC-016)：</strong>
          提交后将直接进入【第 1 棒：商品/采购主管初审 → 第 2 棒：总经理终审】串行双签流；在总经理完成终审前，供应商主档状态、采购单价与结算条款保持绝对锁定原值！
        </div>

        <div class="two-col">
          <el-form-item label="关联商品 SPU 货号 (可选)">
            <el-input v-model="createForm.related_spu_code" placeholder="如 SPU-2026AW-088" @input="createDirty = true" />
          </el-form-item>
          <el-form-item label="关联采购单号 PO (可选)">
            <el-input v-model="createForm.related_po_no" placeholder="如 PO-20261225-001" @input="createDirty = true" />
          </el-form-item>
        </div>

        <el-form-item v-if="showTargetStatusField" label="拟变更供应商合作状态">
          <el-select v-model="createForm.target_profile_status" style="width: 100%" @change="createDirty = true">
            <el-option label="ACTIVE (合作生效)" value="ACTIVE" />
            <el-option label="PAUSED (暂停合作)" value="PAUSED" />
            <el-option label="ELIMINATED (淘汰拉黑)" value="ELIMINATED" />
          </el-select>
        </el-form-item>

        <!-- RULE-036: 扣款金额、拟调采购单价与结算条款仅成本授权岗位可见可填 -->
        <el-form-item v-if="showDeductionField" label="拟执行违约扣款金额 (元，仅授权岗可见)">
          <el-input
            v-model="createForm.deduction_amount"
            placeholder="如 1500.00"
            data-testid="create-deduction-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item v-if="showProposedPriceField" label="拟变更供货采购单价 (元，仅授权岗可见)">
          <el-input
            v-model="createForm.proposed_unit_cost_price"
            placeholder="如 305.00"
            data-testid="create-proposed-price-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item v-if="showProposedTermsField" label="拟变更结算条款 JSON (仅授权岗可见)">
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
      :title="`供应商履约闭环与串行双签：${activeIncident?.incident_no || ''}`"
      size="560px"
      data-testid="incident-workflow-drawer"
    >
      <div v-if="workflowLoading && !activeIncident" class="sub-line">正在加载异常单详情...</div>
      <div v-if="activeIncident" class="workflow-body">
        <div class="inc-summary-card">
          <div class="inc-head-row">
            <strong class="mono">{{ activeIncident.incident_no }}</strong>
            <el-tag :type="statusTagType(activeIncident.incident_status)" effect="dark" size="small">
              {{ statusLabel(activeIncident.incident_status) }}
            </el-tag>
          </div>
          <div class="sub-line">
            供应商：<strong>{{ activeIncident.supplier_name }}</strong> ({{ activeIncident.supplier_code }}) · 主档现状：<code>{{ activeIncident.supplier_profile_status }}</code> · v{{ activeIncident.version }}
          </div>
          <div class="sub-line">
            异常类型：{{ activeIncident.incident_type_label }} · 重大事项：{{ activeIncident.major_change_label }} · 发起人：{{ activeIncident.created_by_name }}
          </div>
          <p class="inc-desc">{{ activeIncident.incident_desc }}</p>

          <!-- 变更明细摘要（成本字段严格受 RULE-036 保护） -->
          <div v-if="activeIncident.is_major_change" class="change-summary-box">
            <div v-if="activeIncident.target_profile_status">
              拟变更合作状态：<strong>{{ activeIncident.target_profile_status }}</strong>
            </div>
            <div v-if="!maskCostPrice && activeIncident.proposed_unit_cost_price">
              拟调整单价：
              <strong class="mono">
                {{ activeIncident.current_unit_cost_price ? `¥${activeIncident.current_unit_cost_price} → ` : '' }}
                ¥{{ activeIncident.proposed_unit_cost_price }}
              </strong>
            </div>
            <div v-if="!maskCostPrice && activeIncident.deduction_amount && Number(activeIncident.deduction_amount) > 0">
              拟执行违约扣款：<strong class="mono">¥{{ activeIncident.deduction_amount }}</strong>
            </div>
            <div v-if="!maskCostPrice && activeIncident.proposed_settlement_terms">
              拟变更结算条款：<code class="mono">{{ JSON.stringify(activeIncident.proposed_settlement_terms) }}</code>
            </div>
          </div>
        </div>

        <!-- 串行双签两步进度轴 (PENDING_DEPT_HEAD -> PENDING_GM -> CLOSED_EXECUTED) -->
        <section v-if="activeIncident.is_major_change" class="stepper-card" data-testid="dual-sign-stepper">
          <div class="stepper-title">重大事项串行双签审批轴 (商品主管初审 → 总经理终审)</div>
          <div class="stepper-row">
            <div
              class="step-box"
              :class="{ 'is-done': Boolean(activeIncident.dept_head_approver_id) }"
              data-testid="step-dept-head"
            >
              <span class="step-idx">第 1 棒</span>
              <strong>商品 / 采购主管初审</strong>
              <span class="sub-line">
                {{
                  activeIncident.dept_head_approver_id
                    ? `已通过 (${activeIncident.dept_head_approver_name || `UID#${activeIncident.dept_head_approver_id}`})`
                    : '待初审签批'
                }}
              </span>
            </div>
            <span class="step-arrow">→</span>
            <div
              class="step-box"
              :class="{ 'is-done': Boolean(activeIncident.gm_approver_id) }"
              data-testid="step-gm-final"
            >
              <span class="step-idx">第 2 棒</span>
              <strong>总经理终审生效</strong>
              <span class="sub-line">
                {{
                  activeIncident.gm_approver_id
                    ? `已终审生效 (${activeIncident.gm_approver_name || `UID#${activeIncident.gm_approver_id}`})`
                    : '待总经理终审'
                }}
              </span>
            </div>
          </div>

          <div v-if="isPendingGm" class="warn-banner" data-testid="master-locked-callout">
            <strong>主档当前锁定原值，待总经理终审后生效！</strong>
            （部门主管初审通过绝不改写供应商合作状态、结算单价或条款 — TC-016）
          </div>
        </section>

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
              type="primary"
              plain
              :loading="workflowSubmitting"
              data-testid="ordinary-rectify-btn"
              @click="handleOrdinaryAction('RECTIFY')"
            >
              回写整改记录
            </el-button>
            <el-button
              type="success"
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
              type="primary"
              :icon="Check"
              :disabled="isSelfSubmitter"
              :loading="workflowSubmitting"
              data-testid="dept-head-approve-btn"
              @click="handleApprovalAction('DEPT_HEAD_APPROVE')"
            >
              商品主管初审通过
            </el-button>
            <el-button
              v-perm="'supplier:incident:dept_approve'"
              type="warning"
              plain
              :icon="Close"
              :loading="workflowSubmitting"
              data-testid="dept-head-reject-btn"
              @click="handleApprovalAction('REJECT')"
            >
              初审驳回
            </el-button>
            <el-tag v-if="!canDeptApprove" type="info" effect="plain" size="small">
              待商品/采购主管初审
            </el-tag>
          </div>

          <div v-if="isPendingGm" class="btn-group">
            <el-button
              v-perm="'supplier:incident:gm_approve'"
              type="danger"
              :icon="Lock"
              :disabled="isSelfReviewBlocked"
              :loading="workflowSubmitting"
              data-testid="gm-final-approve-btn"
              @click="handleApprovalAction('GM_APPROVE')"
            >
              总经理终审签批生效
            </el-button>
            <el-button
              v-perm="'supplier:incident:gm_approve'"
              type="warning"
              plain
              :icon="Close"
              :loading="workflowSubmitting"
              data-testid="gm-final-reject-btn"
              @click="handleApprovalAction('REJECT')"
            >
              总经理驳回
            </el-button>
            <el-tag v-if="!canGmApprove" type="warning" effect="plain" size="small" data-testid="gm-only-final-hint">
              仅总经理(ROLE_GM)有权终审签批生效
            </el-tag>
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
  gap: 12px;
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
  gap: 4px;
}

.workflow-body {
  gap: 12px;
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
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.inc-summary-card,
.stepper-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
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
  color: #0f172a;
}

.change-summary-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.stepper-title {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
}

.stepper-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.step-box {
  flex: 1;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px dashed #cbd5e1;
  background: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
}

.step-box.is-done {
  border-style: solid;
  border-color: #4ade80;
  background: #f0fdf4;
}

.step-idx {
  font-weight: 700;
  color: #2563eb;
}

.step-box.is-done .step-idx {
  color: #15803d;
}

.step-arrow {
  font-weight: 700;
  color: #94a3b8;
}

.warn-banner {
  padding: 9px 12px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  color: #92400e;
  font-size: 12px;
}

.error-banner-red {
  padding: 9px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #f87171;
  color: #991b1b;
  font-size: 12px;
}

.success-banner {
  padding: 9px 12px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #4ade80;
  color: #166534;
  font-size: 12px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
