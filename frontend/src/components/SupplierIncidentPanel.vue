<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  ArrowDown,
  Check,
  Close,
  Filter,
  Lock,
  Plus,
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
import { formatHumanSettlement, formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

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
    initialKeyword?: string
  }>(),
  {
    suppliers: () => [],
    prefill: null,
    initialKeyword: '',
  },
)

const emit = defineEmits<{
  (e: 'supplier-updated'): void
}>()

const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const maskCostPrice = computed<boolean>(() => authStore.maskCostPrice)
const canDeptApprove = computed<boolean>(() => authStore.hasPerm('supplier:incident:dept_approve'))
const canGmApprove = computed<boolean>(() => authStore.hasPerm('supplier:incident:gm_approve'))

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const incidentRows = ref<SupplierIncidentItem[]>([])
const incidentTotal = ref<number>(0)

const filters = reactive({
  keyword: props.initialKeyword || '',
  incident_type: '' as SupplierIncidentType | '',
  major_change_type: '' as MajorChangeType | '',
  incident_status: '' as SupplierIncidentStatus | '',
  overdue_only: false,
  page: 1,
  page_size: 20,
})

const activeFilterCount = computed<number>(
  () =>
    (filters.incident_type ? 1 : 0) +
    (filters.major_change_type ? 1 : 0) +
    (filters.incident_status ? 1 : 0) +
    (filters.overdue_only ? 1 : 0),
)

const patrolRunning = ref<boolean>(false)
const lastPatrolNotice = ref<string>('')

// 5~6 列舒展主表：调整单价与扣款列标记 sensitiveCost: true，未授权角色由 SmartBizTable 物理裁剪
const incidentColumns: SmartBizTableColumn[] = [
  { prop: 'incident_no', label: '供应商与单号', minWidth: 215, slotName: 'incNoCol' },
  { prop: 'major_change_label', label: '变更事项', minWidth: 185, slotName: 'majorCol' },
  {
    prop: 'proposed_unit_cost_price',
    label: '调整单价与扣款',
    minWidth: 170,
    align: 'right',
    sensitiveCost: true,
    slotName: 'costChangeCol',
  },
  { prop: 'is_overdue_48h', label: '闭环时效', width: 132, align: 'center', slotName: 'overdueCol' },
  { prop: 'incident_status', label: '当前节点', width: 165, align: 'center', slotName: 'statusCol' },
  { prop: 'actions', label: '流转与操作', width: 195, align: 'right', slotName: 'rowActions' },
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
    return 'warning'
  }
  if (status === 'PENDING_DEPT_HEAD' || status === 'RECTIFYING') {
    return 'violet'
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
    OPEN: '待整改',
    RECTIFYING: '整改处理中',
    PENDING_DEPT_HEAD: '待商品主管初审',
    PENDING_GM: '待总经理终审',
    CLOSED_EXECUTED: '已生效',
    REJECTED: '已驳回',
  }
  return map[status] ?? status
}

function formatProfileStatusHuman(status?: string | null): string {
  const map: Record<string, string> = {
    ACTIVE: '在合作',
    PAUSED: '暂停合作',
    ELIMINATED: '已淘汰',
    INCOMPLETE_WARNING: '资料待补齐',
    DRAFT: '草稿',
  }
  return status ? (map[status] ?? status) : '—'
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

function handleResetFilters(): void {
  filters.keyword = ''
  filters.incident_type = ''
  filters.major_change_type = ''
  filters.incident_status = ''
  filters.overdue_only = false
  filters.page = 1
  void fetchIncidents()
}

async function handleRunOverduePatrol(): Promise<void> {
  patrolRunning.value = true
  lastPatrolNotice.value = ''
  try {
    const res = await runSupplierIncidentWorkflow({ action: 'OVERDUE_PATROL' })
    if (res.overdue_incident_nos.length > 0 || res.ticket_nos.length > 0) {
      lastPatrolNotice.value = `48 小时超期巡检发现 ${res.overdue_incident_nos.length} 单未闭环异常（${res.overdue_incident_nos.join('、')}），已派发督办单：${res.ticket_nos.join('、')}`
      ElMessage.warning(lastPatrolNotice.value)
    } else {
      lastPatrolNotice.value = `48 小时超期巡检通过：已核查 ${res.checked_count} 单，无超期未闭环异常`
      ElMessage.success(lastPatrolNotice.value)
    }
    await fetchIncidents()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行超期巡检失败')
  } finally {
    patrolRunning.value = false
  }
}

// =========================================================================
// 发起重大变更 / 履约异常抽屉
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

function parseProposedSettlementInput(rawInput: string): Record<string, unknown> {
  const trimmed = rawInput.trim()
  if (trimmed.startsWith('{')) {
    const obj: unknown = JSON.parse(trimmed)
    if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
      return obj as Record<string, unknown>
    }
    throw new Error('Invalid terms object')
  }
  return { cycle: trimmed }
}

async function handleSubmitCreate(): Promise<void> {
  createError.value = ''
  if (!createForm.supplier_id || !createForm.incident_desc.trim()) {
    createError.value = '请选择供应商并填写异常与变更说明'
    return
  }

  let parsedTerms: Record<string, unknown> | undefined
  if (showProposedTermsField.value && createForm.proposed_settlement_terms_text.trim()) {
    try {
      parsedTerms = parseProposedSettlementInput(createForm.proposed_settlement_terms_text)
    } catch {
      createError.value = '拟变更结算条款格式不合法，请输入如「月结45天」'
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
        `重大事项单 ${res.incident_no ?? ''} 已发起商品主管初审，终审完成前供应商主档保持锁定`,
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
// 串行双签审批抽屉（✓ 商品主管初审 → ● 总经理终审）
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
    // 保留列表快照展示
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
        '商品主管初审已同意，已流转至总经理终审；终审完成前主档原合作单价与状态保持锁定'
      ElMessage.warning(workflowSuccessMsg.value)
    } else if (action === 'GM_APPROVE') {
      workflowSuccessMsg.value = res.supplier_updated
        ? '总经理终审签批完成，重大变更已正式生效并更新供应商主档'
        : '总经理终审签批完成'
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
    <div class="aj-toolbar-inline">
      <div class="filter-group">
        <el-input
          v-model="filters.keyword"
          clearable
          placeholder="搜索异常单号 / 供应商 / 款号"
          :prefix-icon="Search"
          style="width: 260px"
          @keyup.enter="handleSearch"
          @clear="handleSearch"
        />

        <el-popover placement="bottom-start" :width="300" trigger="click" :teleported="false">
          <template #reference>
            <el-button plain data-testid="incident-filter-popover-btn">
              <el-icon><Filter /></el-icon>
              <span>筛选{{ activeFilterCount > 0 ? ` · ${activeFilterCount}` : '' }}</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="filter-popover">
            <div class="form-field">
              <label class="form-label">履约异常类别</label>
              <el-select
                v-model="filters.incident_type"
                clearable
                placeholder="全部 7 类履约异常"
                style="width: 100%"
                @change="handleSearch"
              >
                <el-option
                  v-for="item in SUPPLIER_INCIDENT_TYPES"
                  :key="item.code"
                  :label="item.label"
                  :value="item.code"
                />
              </el-select>
            </div>

            <div class="form-field">
              <label class="form-label">重大变更项</label>
              <el-select
                v-model="filters.major_change_type"
                clearable
                placeholder="全部重大变更"
                style="width: 100%"
                @change="handleSearch"
              >
                <el-option
                  v-for="m in MAJOR_CHANGE_TYPES"
                  :key="m.code"
                  :label="m.label"
                  :value="m.code"
                />
              </el-select>
            </div>

            <div class="form-field">
              <label class="form-label">双签审批阶段</label>
              <el-select
                v-model="filters.incident_status"
                clearable
                placeholder="全部审批阶段"
                style="width: 100%"
                @change="handleSearch"
              >
                <el-option label="待商品主管初审" value="PENDING_DEPT_HEAD" />
                <el-option label="待总经理终审" value="PENDING_GM" />
                <el-option label="已生效" value="CLOSED_EXECUTED" />
                <el-option label="待整改" value="OPEN" />
                <el-option label="整改处理中" value="RECTIFYING" />
                <el-option label="已驳回" value="REJECTED" />
              </el-select>
            </div>

            <el-checkbox v-model="filters.overdue_only" @change="handleSearch">
              仅看超 48 小时未闭环
            </el-checkbox>

            <div class="filter-popover__foot">
              <el-button text @click="handleResetFilters">清空筛选</el-button>
              <el-button type="primary" @click="handleSearch">应用</el-button>
            </div>
          </div>
        </el-popover>
      </div>

      <div class="btn-group">
        <el-button
          plain
          :icon="WarningFilled"
          :loading="patrolRunning"
          data-testid="run-overdue-patrol-btn"
          @click="handleRunOverduePatrol"
        >
          48h 超期巡检
        </el-button>
        <el-button
          v-perm="'supplier:incident:create'"
          type="primary"
          :icon="Plus"
          data-testid="open-create-incident-btn"
          @click="openCreateDrawer(null)"
        >
          发起变更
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
          <span class="sup-main">{{ asIncidentRow(row).supplier_name }}</span>
          <span class="sub-line aj-num">
            {{ asIncidentRow(row).incident_no }}
            <template v-if="asIncidentRow(row).related_spu_code">
              · {{ asIncidentRow(row).related_spu_code }}
            </template>
          </span>
        </div>
      </template>

      <template #majorCol="{ row }">
        <div class="cell-stack">
          <StatusBadge
            v-if="asIncidentRow(row).is_major_change"
            :status="majorBadgeTone(asIncidentRow(row).major_change_type)"
            :label="asIncidentRow(row).major_change_label"
            :data-testid="`major-badge-${asIncidentRow(row).incident_no}`"
          />
          <StatusBadge v-else status="muted" label="履约异常整改" />
          <span class="sub-line">{{ asIncidentRow(row).incident_type_label }}</span>
        </div>
      </template>

      <template #costChangeCol="{ row }">
        <div class="cost-change-cell aj-num">
          <span v-if="asIncidentRow(row).proposed_unit_cost_price" class="cost-main">
            单价 ¥ {{ asIncidentRow(row).proposed_unit_cost_price }}
          </span>
          <span
            v-if="
              asIncidentRow(row).deduction_amount &&
                Number(asIncidentRow(row).deduction_amount) > 0
            "
            class="cost-sub"
          >
            扣款 ¥ {{ asIncidentRow(row).deduction_amount }}
          </span>
          <span v-if="asIncidentRow(row).proposed_settlement_terms" class="cost-sub">
            {{ formatHumanSettlement(asIncidentRow(row).proposed_settlement_terms) }}
          </span>
          <span
            v-if="
              !asIncidentRow(row).proposed_unit_cost_price &&
                (!asIncidentRow(row).deduction_amount ||
                  Number(asIncidentRow(row).deduction_amount) <= 0) &&
                !asIncidentRow(row).proposed_settlement_terms
            "
            class="sub-line"
          >
            —
          </span>
        </div>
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
        <div class="row-actions">
          <button
            type="button"
            class="aj-flow-link"
            :data-testid="`flow-po-${asIncidentRow(row).incident_no}`"
            @click.stop="
              goToFlow('/procurement/workbench', {
                po: asIncidentRow(row).related_po_no || undefined,
                supplier: asIncidentRow(row).supplier_code,
              })
            "
          >
            关联采购单 ↗
          </button>
          <el-button
            text
            class="action-link"
            :data-testid="`open-incident-workflow-${asIncidentRow(row).incident_no}`"
            @click="openWorkflowDrawer(asIncidentRow(row))"
          >
            {{ asIncidentRow(row).is_major_change ? '审核' : '处理' }}
          </el-button>
        </div>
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

    <!-- ==================== 发起重大变更 / 提报异常抽屉 ==================== -->
    <el-drawer
      v-model="createDrawerVisible"
      title="发起重大事项变更与履约异常"
      size="560px"
      data-testid="create-incident-drawer"
    >
      <el-alert
        v-if="createError"
        :title="createError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />

      <el-form label-position="top">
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
          <el-form-item label="履约异常类别" required>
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

          <el-form-item label="重大事项变更（触发两步双签）">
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

        <div v-if="isCreatingMajor" class="calm-lock-callout" data-testid="major-lock-notice">
          <el-icon><Lock /></el-icon>
          <span>提交后进入「商品主管初审 → 总经理终审」，终审完成前，主档原合作单价与状态保持锁定。</span>
        </div>

        <div class="two-col">
          <el-form-item label="关联商品货号（可选）">
            <el-input
              v-model="createForm.related_spu_code"
              placeholder="如 SPU-2026AW-088"
              @input="createDirty = true"
            />
          </el-form-item>
          <el-form-item label="关联采购单号（可选）">
            <el-input
              v-model="createForm.related_po_no"
              placeholder="如 PO-20261225-001"
              @input="createDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item v-if="showTargetStatusField" label="拟变更合作状态">
          <el-select
            v-model="createForm.target_profile_status"
            style="width: 100%"
            @change="createDirty = true"
          >
            <el-option label="恢复在合作" value="ACTIVE" />
            <el-option label="暂停合作" value="PAUSED" />
            <el-option label="淘汰终止合作" value="ELIMINATED" />
          </el-select>
        </el-form-item>

        <!-- RULE-036: 扣款金额、拟调采购单价与结算条款仅成本授权岗位可见 -->
        <el-form-item v-if="showDeductionField" label="拟执行违约扣款金额（元）">
          <el-input
            v-model="createForm.deduction_amount"
            placeholder="如 1500.00"
            data-testid="create-deduction-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item v-if="showProposedPriceField" label="调整后供货采购单价（元）">
          <el-input
            v-model="createForm.proposed_unit_cost_price"
            placeholder="如 305.00"
            data-testid="create-proposed-price-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item v-if="showProposedTermsField" label="拟变更结算方式">
          <el-input
            v-model="createForm.proposed_settlement_terms_text"
            placeholder="如 月结 45 天"
            data-testid="create-proposed-terms-input"
            @input="createDirty = true"
          />
        </el-form-item>

        <el-form-item label="异常事实与变更说明" required>
          <el-input
            v-model="createForm.incident_desc"
            type="textarea"
            :rows="3"
            placeholder="请详述异常事实、涉及批次/数量与变更依据"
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
            提交申请
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- ==================== 串行双签审批抽屉 ==================== -->
    <el-drawer
      v-model="workflowDrawerVisible"
      :title="
        activeIncident
          ? `${activeIncident.supplier_name} · ${activeIncident.is_major_change ? activeIncident.major_change_label : activeIncident.incident_type_label}`
          : '重大事项串行双签审核'
      "
      size="580px"
      data-testid="incident-workflow-drawer"
    >
      <div v-if="workflowLoading && !activeIncident" class="sub-line">正在加载详情...</div>
      <div v-if="activeIncident" class="workflow-body">
        <div class="workflow-top-bar">
          <span class="aj-num inc-no">{{ activeIncident.incident_no }}</span>
          <button
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            data-testid="drawer-flow-po"
            @click="
              goToFlow('/procurement/workbench', {
                po: activeIncident.related_po_no || undefined,
                supplier: activeIncident.supplier_code,
              })
            "
          >
            关联采购单 ↗
          </button>
        </div>

        <!-- 两步串行双签进度轴：✓ 商品主管初审 → ● 总经理终审 -->
        <section
          v-if="activeIncident.is_major_change"
          class="dual-sign-card"
          data-testid="dual-sign-stepper"
        >
          <div class="dual-sign-rail">
            <div
              class="dual-step"
              :class="{
                'is-done': Boolean(activeIncident.dept_head_approver_id),
                'is-current': isPendingDeptHead,
              }"
              data-testid="step-dept-head"
            >
              <span class="dual-step__icon" aria-hidden="true">
                <el-icon v-if="activeIncident.dept_head_approver_id"><Check /></el-icon>
                <span v-else class="dual-step__dot" />
              </span>
              <div class="dual-step__info">
                <span class="dual-step__title">
                  商品主管初审{{ activeIncident.dept_head_approver_id ? '（已同意）' : '' }}
                </span>
                <span class="dual-step__meta aj-num">
                  {{
                    activeIncident.dept_head_approver_id
                      ? `${activeIncident.dept_head_approver_name || '商品主管'} · ${formatHumanTime(activeIncident.dept_head_approved_at)}`
                      : '当前待审'
                  }}
                </span>
              </div>
            </div>

            <div
              class="dual-step__connector"
              :class="{ 'is-filled': Boolean(activeIncident.dept_head_approver_id) }"
              aria-hidden="true"
            />

            <div
              class="dual-step"
              :class="{
                'is-done': Boolean(activeIncident.gm_approver_id),
                'is-current': isPendingGm,
              }"
              data-testid="step-gm-final"
            >
              <span class="dual-step__icon" aria-hidden="true">
                <el-icon v-if="activeIncident.gm_approver_id"><Check /></el-icon>
                <span v-else class="dual-step__dot" />
              </span>
              <div class="dual-step__info">
                <span class="dual-step__title">
                  总经理终审{{ isPendingGm ? '（当前）' : activeIncident.gm_approver_id ? '（已生效）' : '' }}
                </span>
                <span class="dual-step__meta aj-num">
                  {{
                    activeIncident.gm_approver_id
                      ? `${activeIncident.gm_approver_name || '总经理'} · ${formatHumanTime(activeIncident.gm_approved_at)}`
                      : isPendingGm
                        ? '待总经理终审生效'
                        : '待初审通过后流转'
                  }}
                </span>
              </div>
            </div>
          </div>

          <div
            v-if="isPendingGm"
            class="calm-lock-callout"
            data-testid="master-locked-callout"
          >
            <el-icon><Lock /></el-icon>
            <span>
              终审完成前，主档原合作单价<template
                v-if="!maskCostPrice && activeIncident.current_unit_cost_price"
              >
                ¥{{ activeIncident.current_unit_cost_price }}
              </template>与状态保持锁定
            </span>
          </div>
        </section>

        <!-- 单据关键信息键值表（严格遵守 RULE-036） -->
        <div class="inc-kv-card">
          <div class="inc-kv-row">
            <span>当前状态</span>
            <StatusBadge
              :status="statusBadgeTone(activeIncident.incident_status)"
              :label="statusLabel(activeIncident.incident_status)"
            />
          </div>
          <div class="inc-kv-row">
            <span>供应商现状</span>
            <span>{{ formatProfileStatusHuman(activeIncident.supplier_profile_status) }}</span>
          </div>
          <div v-if="activeIncident.target_profile_status" class="inc-kv-row">
            <span>拟变更合作状态</span>
            <span class="kv-strong">
              {{ formatProfileStatusHuman(activeIncident.target_profile_status) }}
            </span>
          </div>
          <div
            v-if="!maskCostPrice && activeIncident.proposed_unit_cost_price"
            class="inc-kv-row"
          >
            <span>调整后单价</span>
            <span class="kv-strong aj-num">¥ {{ activeIncident.proposed_unit_cost_price }}</span>
          </div>
          <div
            v-if="
              !maskCostPrice &&
                activeIncident.deduction_amount &&
                Number(activeIncident.deduction_amount) > 0
            "
            class="inc-kv-row"
          >
            <span>质量 / 违约扣款</span>
            <span class="kv-strong aj-num">¥ {{ activeIncident.deduction_amount }}</span>
          </div>
          <div
            v-if="!maskCostPrice && activeIncident.proposed_settlement_terms"
            class="inc-kv-row"
          >
            <span>拟变更结算方式</span>
            <span class="kv-strong">
              {{ formatHumanSettlement(activeIncident.proposed_settlement_terms) }}
            </span>
          </div>
          <div v-if="activeIncident.related_spu_code" class="inc-kv-row">
            <span>关联款式</span>
            <span class="aj-num">{{ activeIncident.related_spu_code }}</span>
          </div>
          <div v-if="activeIncident.related_po_no" class="inc-kv-row">
            <span>关联采购单</span>
            <span class="aj-num">{{ activeIncident.related_po_no }}</span>
          </div>
          <div class="inc-desc-block">{{ activeIncident.incident_desc }}</div>
        </div>

        <!-- 权限与职责分离告警 -->
        <div
          v-if="isSelfReviewBlocked && (isPendingDeptHead || isPendingGm)"
          class="error-banner-red"
          data-testid="incident-self-review-banner"
        >
          职责分离保护 (40303)：提报发起人或前序初审人禁止同人自审签批，审批按钮已锁定。
        </div>
        <div v-if="workflow40302Error" class="error-banner-red" data-testid="incident-40302-banner">
          40302 仅总经理终审拦截：{{ workflow40302Error }}
        </div>
        <div v-if="workflow40303Error" class="error-banner-red" data-testid="incident-40303-banner">
          40303 防自审拦截：{{ workflow40303Error }}
        </div>
        <div v-if="workflow40304Error" class="error-banner-red" data-testid="incident-40304-banner">
          40304 串行双签拦截：{{ workflow40304Error }}
        </div>
        <el-alert v-if="workflowGeneralError" :title="workflowGeneralError" type="error" show-icon />
        <div v-if="workflowSuccessMsg" class="success-banner" data-testid="incident-workflow-success">
          {{ workflowSuccessMsg }}
        </div>

        <!-- 单步聚焦审批框：仅渲染当前待办节点的唯一输入框 -->
        <el-form v-if="isOrdinaryActive" label-position="top">
          <el-form-item label="整改回写结果">
            <el-input v-model="workflowForm.rectify_result" type="textarea" :rows="2" />
          </el-form-item>
          <div class="btn-group btn-group--end">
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

        <el-form v-else-if="isPendingDeptHead || isPendingGm" label-position="top">
          <el-form-item label="当前节点审批意见">
            <el-input
              v-model="workflowForm.approval_comment"
              type="textarea"
              :rows="2"
              placeholder="请填写签批意见或驳回原因"
              data-testid="approval-comment-input"
            />
          </el-form-item>

          <div v-if="isPendingDeptHead" class="btn-group btn-group--end">
            <el-button
              v-perm="'supplier:incident:dept_approve'"
              plain
              :icon="Close"
              :loading="workflowSubmitting"
              data-testid="dept-head-reject-btn"
              @click="handleApprovalAction('REJECT')"
            >
              驳回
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
            <StatusBadge v-if="!canDeptApprove" status="muted" label="待商品主管初审" />
          </div>

          <div v-if="isPendingGm" class="btn-group btn-group--end">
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
              总经理终审通过
            </el-button>
            <StatusBadge
              v-if="!canGmApprove"
              status="warning"
              label="仅总经理有权终审签批生效"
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
  gap: 20px;
}

.filter-group,
.btn-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.btn-group--end {
  justify-content: flex-end;
}

.filter-popover {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 4px;
}

.filter-popover__foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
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

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
  align-items: flex-start;
}

.sup-main {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 400;
  color: var(--aj-ink, #1f1f1f);
}

.inc-no {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

.sub-line {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.cost-change-cell {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}

.cost-main {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.cost-sub {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.action-link {
  color: var(--aj-cobalt-ink, #1f45d6);
  font-weight: 500;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

/* 抽屉内容与两步双签条 */
.workflow-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.workflow-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.dual-sign-card {
  padding: 18px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dual-sign-rail {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.dual-step {
  display: flex;
  align-items: center;
  gap: 10px;
}

.dual-step__icon {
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

.dual-step.is-done .dual-step__icon {
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border-color: var(--aj-emerald, #00a67e);
  color: var(--aj-emerald-ink, #00785b);
}

.dual-step.is-current .dual-step__icon {
  border-color: var(--aj-ink, #1f1f1f);
  box-shadow: 0 0 0 3px rgba(31, 31, 31, 0.1);
}

.dual-step__dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--aj-line-strong, #d6d2cb);
}

.dual-step.is-current .dual-step__dot {
  background-color: var(--aj-ink, #1f1f1f);
}

.dual-step__connector {
  flex: 1;
  min-width: 28px;
  height: 1.5px;
  background-color: var(--aj-line, #e6e3de);
}

.dual-step__connector.is-filled {
  background-color: var(--aj-emerald, #00a67e);
}

.dual-step__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.dual-step__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.dual-step.is-done .dual-step__title {
  color: var(--aj-emerald-ink, #00785b);
}

.dual-step__meta {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.calm-lock-callout {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
  font-size: var(--aj-fs-label, 13px);
  line-height: 1.5;
  margin-bottom: 4px;
}

.inc-kv-card {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.inc-kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--aj-grid, #efede9);
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-2, #5f5a53);
}

.kv-strong {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.inc-desc-block {
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.6;
}

.error-banner-red {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: var(--aj-fs-label, 13px);
  line-height: 1.5;
}

.success-banner {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink, #00785b);
  font-size: var(--aj-fs-label, 13px);
  line-height: 1.5;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
