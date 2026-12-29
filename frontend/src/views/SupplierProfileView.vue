<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowDown, Filter, Plus, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  SUPPLIER_SEVEN_REQUIRED_ITEMS,
  getSupplierDetail,
  listSuppliers,
  saveOrPatrolSupplier,
  type SupplierIncidentType,
  type SupplierProfileItem,
  type SupplierSaveAndPatrolRequest,
  type SupplierSaveAndPatrolResponse,
  type SupplierType,
} from '@/api/suppliers'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import SupplierIncidentPanel, {
  type IncidentPrefillParams,
} from '@/components/SupplierIncidentPanel.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanSettlement, useCrossPageFlow } from '@/utils/crossPageFlows'

interface EditableSupplierForm {
  supplier_id: number | null
  version: number | null
  supplier_code: string
  supplier_name: string
  supplier_type: SupplierType
  credit_code: string
  license_urls_text: string
  license_expire_date: string
  main_category: string
  weekly_capacity_qty: number
  standard_lead_days: number
  settlement_cycle: string
  settlement_deposit_pct: number | null
  settlement_terms_text: string
  qc_contact_info: string
  completeness_rate: number
  missing_fields: string[]
  status: string
  license_expired: boolean
}

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const canReadProfile = computed<boolean>(() => authStore.hasPerm('supplier:profile:read'))
const canWriteSupplier = computed<boolean>(() => authStore.hasPerm('supplier:profile:write'))
const canAccessIncidents = computed<boolean>(() =>
  authStore.hasPerm([
    'supplier:profile:read',
    'supplier:incident:create',
    'supplier:incident:dept_approve',
    'supplier:incident:gm_approve',
  ]),
)
const activeTab = ref<'profiles' | 'incidents'>(canReadProfile.value ? 'profiles' : 'incidents')
const incidentPrefill = ref<IncidentPrefillParams | null>(null)
const incidentInitialKeyword = ref<string>('')

const VALID_INCIDENT_TYPES = new Set<string>([
  'DELIVERY_DELAY',
  'DOC_ERROR',
  'PRICE_MISMATCH',
  'STOCK_MISMATCH',
  'SHORT_OR_WRONG_SHIP',
  'QUALITY_DEFECT',
  'AFTERSALE_TIMEOUT',
])

function readCombinedQueryParam(flowQuery: Record<string, string>, key: string): string {
  if (flowQuery[key]) {
    return flowQuery[key]
  }
  if (typeof window !== 'undefined' && window.location.search) {
    return new URLSearchParams(window.location.search).get(key)?.trim() ?? ''
  }
  return ''
}

function handleSupplierUpdatedFromIncident(): void {
  if (canReadProfile.value) {
    void fetchSupplierList()
  }
}

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const supplierRows = ref<SupplierProfileItem[]>([])
const total = ref<number>(0)

const filters = reactive({
  keyword: '',
  profile_status: '',
  supplier_type: '',
  page: 1,
  page_size: 20,
})

const activeExtraFilterCount = computed<number>(
  () => (filters.profile_status ? 1 : 0) + (filters.supplier_type ? 1 : 0),
)

const hasActiveFilters = computed<boolean>(() =>
  Boolean(filters.keyword.trim() || filters.profile_status || filters.supplier_type),
)

const tabSegmentOptions = computed<AjSegmentedOption[]>(() => {
  const opts: AjSegmentedOption[] = []
  if (canReadProfile.value) {
    opts.push({
      value: 'profiles',
      label: '供应商档案',
      count: total.value || supplierRows.value.length || undefined,
      testId: 'page006-tab-profiles',
    })
  }
  if (canAccessIncidents.value) {
    opts.push({
      value: 'incidents',
      label: '重大事项双签',
      testId: 'page006-tab-incidents',
    })
  }
  return opts
})

const warningSupplierCount = computed<number>(
  () =>
    supplierRows.value.filter(
      (s) => s.license_expired || (s.missing_fields && s.missing_fields.length > 0),
    ).length,
)

const headerSubtitle = computed<string>(() => {
  if (activeTab.value === 'incidents') {
    return '履约异常闭环与重大事项串行双签（商品主管初审 → 总经理终审），终审前主档原价与状态保持锁定'
  }
  return `7 项准入资料核验 · 本页 ${warningSupplierCount.value} 家存在资质缺项或到期预警`
})

// 5~6 列高呼吸感供应商主表（settlement_terms_json 按 RULE-036 自动物理裁剪）
const tableColumns = computed<SmartBizTableColumn[]>(() => [
  { prop: 'supplier_code', label: '供应商', minWidth: 220, slotName: 'supplierInfo' },
  {
    prop: 'completeness_rate',
    label: '资质核验',
    minWidth: 225,
    slotName: 'completeness',
  },
  {
    prop: 'weekly_capacity_qty',
    label: '产能与交期',
    width: 155,
    align: 'right',
    slotName: 'capacityLead',
  },
  {
    prop: 'settlement_terms_json',
    label: '结算方式与条款',
    minWidth: 185,
    sensitiveCost: true,
    slotName: 'settlementTerms',
  },
  { prop: 'profile_status', label: '合作状态', width: 138, align: 'center', slotName: 'profileStatus' },
])

const runningPatrol = ref<boolean>(false)
const patrolResult = ref<SupplierSaveAndPatrolResponse | null>(null)

const editDrawerVisible = ref<boolean>(false)
const loadingDetail = ref<boolean>(false)
const savingSupplier = ref<boolean>(false)
const editDirty = ref<boolean>(false)
const editFormError = ref<string>('')

function createEmptySupplierForm(): EditableSupplierForm {
  return {
    supplier_id: null,
    version: null,
    supplier_code: '',
    supplier_name: '',
    supplier_type: 'NEW',
    credit_code: '',
    license_urls_text: '',
    license_expire_date: '',
    main_category: '',
    weekly_capacity_qty: 0,
    standard_lead_days: 7,
    settlement_cycle: '',
    settlement_deposit_pct: null,
    settlement_terms_text: '',
    qc_contact_info: '',
    completeness_rate: 0,
    missing_fields: [],
    status: 'DRAFT',
    license_expired: false,
  }
}

const editForm = reactive<EditableSupplierForm>(createEmptySupplierForm())

const unsavedGuard = useUnsavedGuard({
  formKey: 'page006:supplier-profile-editor',
  label: '供应商档案编辑草稿',
  isDirty: () => editDrawerVisible.value && editDirty.value,
  getDraftPayload: () => ({
    supplier_code: editForm.supplier_code,
    supplier_name: editForm.supplier_name,
    supplier_type: editForm.supplier_type,
    credit_code: editForm.credit_code,
    license_expire_date: editForm.license_expire_date,
    main_category: editForm.main_category,
    weekly_capacity_qty: editForm.weekly_capacity_qty,
    standard_lead_days: editForm.standard_lead_days,
    qc_contact_info: editForm.qc_contact_info,
  }),
})

function markDirty(): void {
  editDirty.value = true
}

function extractSettlementFields(raw: Record<string, unknown> | null | undefined): {
  cycle: string
  depositPct: number | null
  humanText: string
} {
  if (!raw || typeof raw !== 'object') {
    return { cycle: '', depositPct: null, humanText: '' }
  }
  const cycleRaw = raw.cycle ?? raw.settlement_cycle ?? raw.pay_cycle ?? raw.mode
  const cycle = typeof cycleRaw === 'string' ? cycleRaw.trim() : ''
  const depRaw = raw.deposit_pct ?? raw.deposit_rate ?? raw.prepay_rate
  let depositPct: number | null = null
  if (typeof depRaw === 'number' && Number.isFinite(depRaw)) {
    depositPct = depRaw > 0 && depRaw <= 1 ? Math.round(depRaw * 100) : Math.round(depRaw)
  } else if (typeof depRaw === 'string' && depRaw.trim()) {
    const parsedNum = Number(depRaw.trim().replace('%', ''))
    if (Number.isFinite(parsedNum)) {
      depositPct = parsedNum > 0 && parsedNum <= 1 ? Math.round(parsedNum * 100) : Math.round(parsedNum)
    }
  }
  return {
    cycle,
    depositPct,
    humanText: formatHumanSettlement(raw),
  }
}

function buildSettlementPayload(): Record<string, unknown> | undefined {
  const rawText = editForm.settlement_terms_text.trim()
  if (rawText.startsWith('{')) {
    const parsed: unknown = JSON.parse(rawText)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>
    }
    throw new Error('invalid settlement object')
  }
  const cycle = editForm.settlement_cycle.trim() || rawText
  if (!cycle && editForm.settlement_deposit_pct === null) {
    return undefined
  }
  const payload: Record<string, unknown> = {}
  if (cycle) {
    payload.cycle = cycle
  }
  if (
    typeof editForm.settlement_deposit_pct === 'number' &&
    Number.isFinite(editForm.settlement_deposit_pct)
  ) {
    payload.deposit_pct = editForm.settlement_deposit_pct
  }
  return payload
}

function applyProfileToForm(profile: SupplierProfileItem): void {
  editForm.supplier_id = profile.id
  editForm.version = profile.version
  editForm.supplier_code = profile.supplier_code
  editForm.supplier_name = profile.supplier_name
  editForm.supplier_type = profile.supplier_type === 'EXISTING' ? 'EXISTING' : 'NEW'
  editForm.credit_code = profile.credit_code ?? ''
  editForm.license_urls_text = (profile.license_url ?? []).join('\n')
  editForm.license_expire_date = profile.license_expire_date ?? ''
  editForm.main_category = profile.main_category ?? ''
  editForm.weekly_capacity_qty = profile.weekly_capacity_qty ?? 0
  editForm.standard_lead_days = profile.standard_lead_days ?? 7
  if (!authStore.maskCostPrice && profile.settlement_terms_json) {
    const extracted = extractSettlementFields(profile.settlement_terms_json)
    editForm.settlement_cycle = extracted.cycle
    editForm.settlement_deposit_pct = extracted.depositPct
    editForm.settlement_terms_text = ''
  } else {
    editForm.settlement_cycle = ''
    editForm.settlement_deposit_pct = null
    editForm.settlement_terms_text = ''
  }
  editForm.qc_contact_info = profile.qc_contact_info ?? ''
  editForm.completeness_rate = profile.completeness_rate
  editForm.missing_fields = [...(profile.missing_fields ?? [])]
  editForm.status = profile.profile_status || profile.status
  editForm.license_expired = Boolean(profile.license_expired)
  editDirty.value = false
}

async function fetchSupplierList(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await listSuppliers({
      keyword: filters.keyword,
      profile_status: filters.profile_status || undefined,
      supplier_type: filters.supplier_type || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    supplierRows.value = res.records
    total.value = res.total
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载供应商档案列表失败'
  } finally {
    loadingList.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchSupplierList()
}

function handleResetFilters(): void {
  filters.keyword = ''
  filters.profile_status = ''
  filters.supplier_type = ''
  filters.page = 1
  void fetchSupplierList()
}

function openCreateDrawer(): void {
  Object.assign(editForm, createEmptySupplierForm())
  editFormError.value = ''
  editDirty.value = false
  editDrawerVisible.value = true
}

async function openEditDrawer(row: SupplierProfileItem): Promise<void> {
  editFormError.value = ''
  editDrawerVisible.value = true
  loadingDetail.value = true
  try {
    const detail = await getSupplierDetail(row.supplier_code)
    applyProfileToForm(detail)
  } catch (err: unknown) {
    editFormError.value = err instanceof Error ? err.message : '读取供应商档案详情失败'
  } finally {
    loadingDetail.value = false
  }
}

async function handleSaveSupplier(): Promise<void> {
  editFormError.value = ''
  if (!editForm.supplier_code.trim() || !editForm.supplier_name.trim()) {
    editFormError.value = '请填写供应商编码与供应商名称'
    return
  }

  let parsedSettlementTerms: Record<string, unknown> | undefined
  if (!authStore.maskCostPrice) {
    try {
      parsedSettlementTerms = buildSettlementPayload()
    } catch {
      editFormError.value = '结算方式与条款格式不合法，请检查后重试'
      return
    }
  }

  const licenseUrls = editForm.license_urls_text
    .split(/[\r\n,]+/)
    .map((u) => u.trim())
    .filter(Boolean)

  const payload: SupplierSaveAndPatrolRequest = {
    mode: 'SAVE_ONE',
    supplier_id: editForm.supplier_id,
    version: editForm.version,
    supplier_code: editForm.supplier_code.trim().toUpperCase(),
    supplier_name: editForm.supplier_name.trim(),
    supplier_type: editForm.supplier_type,
    credit_code: editForm.credit_code.trim() || null,
    license_url: licenseUrls,
    license_expire_date: editForm.license_expire_date.trim() || null,
    main_category: editForm.main_category.trim(),
    weekly_capacity_qty: Number(editForm.weekly_capacity_qty) || 0,
    standard_lead_days: Math.max(1, Number(editForm.standard_lead_days) || 7),
    qc_contact_info: editForm.qc_contact_info.trim(),
  }

  // RULE-036：仅成本授权角色提交 settlement_terms_json；非授权角色不传该键以完整保留原条款
  if (!authStore.maskCostPrice && parsedSettlementTerms !== undefined) {
    payload.settlement_terms_json = parsedSettlementTerms
  }

  savingSupplier.value = true
  try {
    const res = await saveOrPatrolSupplier(payload, {
      onConflictResolved: (resolved) => {
        if (resolved.profile) {
          applyProfileToForm(resolved.profile)
        }
        unsavedGuard.clearSavedDraft()
        ElMessage.success(`并发冲突已合并保存（v${resolved.version ?? ''}）`)
        void fetchSupplierList()
      },
      onConflictAdopted: (snapshot) => {
        if (snapshot && typeof snapshot.supplier_code === 'string') {
          void openEditDrawer({ supplier_code: snapshot.supplier_code } as SupplierProfileItem)
        }
      },
    })
    if (res.profile) {
      applyProfileToForm(res.profile)
    } else {
      editForm.version = res.version
      editForm.completeness_rate = res.completeness_rate ?? editForm.completeness_rate
      editForm.missing_fields = [...res.missing_fields]
      editForm.status = res.status ?? editForm.status
      editDirty.value = false
    }
    unsavedGuard.clearSavedDraft()

    if (res.alert_ticket_no) {
      ElMessage.warning(
        `供应商档案已保存（完整率 ${res.completeness_rate ?? 0}%），已生成资料补齐督办单 ${res.alert_ticket_no}`,
      )
    } else {
      ElMessage.success(
        `供应商档案 ${res.supplier_code ?? editForm.supplier_code} 已保存（完整率 ${res.completeness_rate ?? 0}%）`,
      )
    }
    void fetchSupplierList()
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      editFormError.value = err.message
    } else if (err instanceof Error) {
      editFormError.value = err.message
    } else {
      editFormError.value = '保存供应商档案失败'
    }
  } finally {
    savingSupplier.value = false
  }
}

async function handleRunWeeklyPatrol(): Promise<void> {
  runningPatrol.value = true
  listError.value = ''
  try {
    const res = await saveOrPatrolSupplier({
      mode: 'WEEKLY_PATROL',
    })
    patrolResult.value = res
    if (res.warning_items.length > 0) {
      ElMessage.warning(
        `巡检完成：核查 ${res.checked_count} 家供应商，发现 ${res.warning_items.length} 家资料缺失或到期预警`,
      )
    } else {
      ElMessage.success(`巡检完成：全部 ${res.checked_count} 家供应商资质齐全有效`)
    }
    void fetchSupplierList()
  } catch (err: unknown) {
    listError.value = err instanceof ApiBizError ? err.message : '执行供应商资料完整性巡检失败'
  } finally {
    runningPatrol.value = false
  }
}

function progressColor(rate: number): string {
  if (rate >= 100) {
    return '#00A67E'
  }
  if (rate >= 70) {
    return '#FFB800'
  }
  return '#E5484D'
}

function ringDashOffset(rate: number): number {
  const clamped = Math.max(0, Math.min(100, rate))
  const circumference = 2 * Math.PI * 13
  return circumference * (1 - clamped / 100)
}

function profileBadgeStatus(status: string): BadgeStatus {
  switch (status) {
    case 'ACTIVE':
      return 'success'
    case 'INCOMPLETE_WARNING':
      return 'warning'
    case 'ELIMINATED':
      return 'danger'
    default:
      return 'muted'
  }
}

function profileStatusLabel(status: string): string {
  switch (status) {
    case 'ACTIVE':
      return '在合作'
    case 'INCOMPLETE_WARNING':
      return '资料缺失预警'
    case 'PAUSED':
      return '暂停合作'
    case 'ELIMINATED':
      return '已淘汰'
    default:
      return '草稿'
  }
}

function cleanMissingFieldLabel(raw: string): string {
  return raw.replace(/\([a-z_]+\)/gi, '').trim()
}

function isMissingChecklistItem(matchToken: string): boolean {
  return editForm.missing_fields.some((msg) => msg.includes(matchToken))
}

onMounted(async () => {
  const flowQuery = readFlowQuery()
  const tabParam = readCombinedQueryParam(flowQuery, 'tab')
  const keywordParam =
    readCombinedQueryParam(flowQuery, 'keyword') ||
    readCombinedQueryParam(flowQuery, 'supplier') ||
    readCombinedQueryParam(flowQuery, 'supplier_code')
  const supIdRaw = readCombinedQueryParam(flowQuery, 'supplier_id')
  const supIdNum = supIdRaw ? Number(supIdRaw) : NaN

  if (keywordParam) {
    filters.keyword = keywordParam
    incidentInitialKeyword.value = keywordParam
  }

  if (tabParam === 'incidents' || !canReadProfile.value) {
    activeTab.value = 'incidents'
    const supCode = readCombinedQueryParam(flowQuery, 'supplier_code')
    const spuCode = readCombinedQueryParam(flowQuery, 'spu_code')
    const poNo = readCombinedQueryParam(flowQuery, 'po_no')
    const incTypeRaw = readCombinedQueryParam(flowQuery, 'incident_type')
    const incType = VALID_INCIDENT_TYPES.has(incTypeRaw)
      ? (incTypeRaw as SupplierIncidentType)
      : undefined
    if (Number.isFinite(supIdNum) || supCode || spuCode || poNo || incType) {
      incidentPrefill.value = {
        supplier_id: Number.isFinite(supIdNum) && supIdNum > 0 ? supIdNum : null,
        supplier_code: supCode || undefined,
        spu_code: spuCode || undefined,
        po_no: poNo || undefined,
        incident_type: incType,
      }
    }
  }

  if (canReadProfile.value) {
    await fetchSupplierList()
    if (Number.isFinite(supIdNum) && supIdNum > 0 && activeTab.value === 'profiles') {
      const matched = supplierRows.value.find((s) => s.id === supIdNum)
      if (matched) {
        filters.keyword = matched.supplier_code
        await openEditDrawer(matched)
      }
    }
  }
})

defineExpose({
  activeTab,
  openCreateDrawer,
  openEditDrawer,
  handleRunWeeklyPatrol,
  handleSaveSupplier,
  editForm,
  editDrawerVisible,
  patrolResult,
  filters,
})
</script>

<template>
  <section class="aj-page supplier-page" data-testid="supplier-profile-view">
    <AjPageHeader title="供应商管理" :subtitle="headerSubtitle">
      <template #meta>
        <StatusBadge
          v-if="authStore.maskCostPrice"
          status="warning"
          label="成本与结算条款已按权限隐藏"
          data-testid="supplier-cost-masked-tag"
        />
      </template>

      <template #actions>
        <template v-if="activeTab === 'profiles'">
          <el-button
            v-perm="'supplier:profile:write'"
            plain
            :icon="Refresh"
            :loading="runningPatrol"
            data-testid="run-supplier-patrol-btn"
            @click="handleRunWeeklyPatrol"
          >
            资质完整性巡检
          </el-button>
          <el-button
            v-perm="'supplier:profile:write'"
            type="primary"
            :icon="Plus"
            data-testid="create-supplier-btn"
            @click="openCreateDrawer"
          >
            新增供应商
          </el-button>
        </template>
      </template>
    </AjPageHeader>

    <div class="sp-tab-bar" data-testid="page006-tabs">
      <AjSegmented
        :model-value="activeTab"
        :options="tabSegmentOptions"
        tone="dark"
        aria-label="供应商档案与重大事项双签切换"
        @update:model-value="(val) => (activeTab = val as 'profiles' | 'incidents')"
      />
    </div>

    <!-- Tab 1: 供应商档案准入 -->
    <div v-if="canReadProfile && activeTab === 'profiles'" class="tab-stack">
      <div
        v-if="patrolResult"
        class="aj-panel patrol-panel"
        data-testid="supplier-patrol-result"
      >
        <div class="patrol-panel__head">
          <div class="patrol-panel__title">
            <el-icon class="patrol-panel__icon"><WarningFilled /></el-icon>
            <span class="aj-num">
              资质巡检结果：核查 {{ patrolResult.checked_count }} 家 · 正常合作
              {{ patrolResult.active_count }} 家 · 缺失/过期预警
              {{ patrolResult.warning_items.length }} 家
            </span>
          </div>
          <el-button text @click="patrolResult = null">收起</el-button>
        </div>

        <div v-if="patrolResult.warning_items.length > 0" class="patrol-warning-list">
          <div
            v-for="item in patrolResult.warning_items"
            :key="item.supplier_code"
            class="patrol-warning-item"
            :data-testid="`patrol-warning-${item.supplier_code}`"
          >
            <div class="patrol-warning-item__top">
              <span class="aj-num supplier-warn-code">{{ item.supplier_code }}</span>
              <span>{{ item.supplier_name }}</span>
              <StatusBadge status="warning" :label="`完整率 ${item.completeness_rate}%`" />
              <StatusBadge
                status="danger"
                pulse
                :label="`督办 ${item.alert_ticket_no}`"
              />
            </div>
            <div class="patrol-warning-item__missing">
              <span
                v-for="miss in item.missing_fields"
                :key="miss"
                class="aj-pill aj-pill--danger"
              >
                <span class="aj-pill__dot" aria-hidden="true" />
                {{ cleanMissingFieldLabel(miss) }}
              </span>
            </div>
          </div>
        </div>
        <el-alert
          v-else
          type="success"
          show-icon
          :closable="false"
          title="全部在合作供应商 7 项必填资料齐全且营业执照均在有效期内。"
        />
      </div>

      <el-alert v-if="listError" type="error" show-icon :closable="false" :title="listError" />

      <div class="aj-panel sp-main-panel">
        <div class="aj-toolbar-inline">
          <div class="sp-search-group">
            <el-input
              v-model="filters.keyword"
              clearable
              placeholder="搜索供应商编码 / 名称 / 信用代码"
              :prefix-icon="Search"
              style="width: 280px"
              data-testid="sp-keyword-input"
              @keyup.enter="handleSearch"
              @clear="handleSearch"
            />

            <el-popover placement="bottom-start" :width="280" trigger="click" :teleported="false">
              <template #reference>
                <el-button plain data-testid="sp-filter-popover-btn">
                  <el-icon><Filter /></el-icon>
                  <span>
                    筛选{{ activeExtraFilterCount > 0 ? ` · ${activeExtraFilterCount}` : '' }}
                  </span>
                  <el-icon class="el-icon--right"><ArrowDown /></el-icon>
                </el-button>
              </template>
              <div class="filter-popover">
                <div class="form-field">
                  <label class="form-label">合作状态</label>
                  <el-select
                    v-model="filters.profile_status"
                    clearable
                    placeholder="全部合作状态"
                    style="width: 100%"
                    @change="handleSearch"
                  >
                    <el-option label="在合作" value="ACTIVE" />
                    <el-option label="资料缺失预警" value="INCOMPLETE_WARNING" />
                    <el-option label="草稿" value="DRAFT" />
                    <el-option label="暂停合作" value="PAUSED" />
                    <el-option label="已淘汰" value="ELIMINATED" />
                  </el-select>
                </div>

                <div class="form-field">
                  <label class="form-label">供应商类型</label>
                  <el-select
                    v-model="filters.supplier_type"
                    clearable
                    placeholder="全部类型"
                    style="width: 100%"
                    @change="handleSearch"
                  >
                    <el-option label="新供应商" value="NEW" />
                    <el-option label="老供应商" value="EXISTING" />
                  </el-select>
                </div>

                <div class="filter-popover__foot">
                  <el-button v-if="hasActiveFilters" text @click="handleResetFilters">
                    清空筛选
                  </el-button>
                  <el-button type="primary" @click="handleSearch">应用</el-button>
                </div>
              </div>
            </el-popover>
          </div>
        </div>

        <SmartBizTable
          :columns="tableColumns"
          :data="supplierRows as unknown as Record<string, unknown>[]"
          row-key="supplier_code"
          :loading="loadingList"
          :show-mask-notice="true"
          :has-active-filters="hasActiveFilters"
          empty-text="暂无供应商档案，请点击右上角「新增供应商」建档"
          @reset-filters="handleResetFilters"
        >
          <template #supplierInfo="{ row }">
            <div class="supplier-cell">
              <div class="supplier-cell__name">{{ row.supplier_name }}</div>
              <div class="supplier-cell__sub">
                <span class="aj-num">{{ row.supplier_code }}</span>
                <span class="supplier-type-dot">·</span>
                <span>{{ row.supplier_type === 'NEW' ? '新供应商' : '老供应商' }}</span>
                <template v-if="row.main_category">
                  <span class="supplier-type-dot">·</span>
                  <span>{{ row.main_category }}</span>
                </template>
              </div>
            </div>
          </template>

          <template #completeness="{ row }">
            <div class="completeness-cell">
              <div
                class="completeness-ring-cell"
                :data-testid="`completeness-ring-${row.supplier_code}`"
              >
                <svg class="ring-svg" viewBox="0 0 32 32" aria-hidden="true">
                  <circle cx="16" cy="16" r="13" class="ring-track" />
                  <circle
                    cx="16"
                    cy="16"
                    r="13"
                    class="ring-arc"
                    :stroke="progressColor(Number(row.completeness_rate ?? 0))"
                    :stroke-dasharray="2 * Math.PI * 13"
                    :stroke-dashoffset="ringDashOffset(Number(row.completeness_rate ?? 0))"
                  />
                </svg>
                <span class="aj-num ring-pct">{{ Number(row.completeness_rate ?? 0) }}%</span>
              </div>

              <StatusBadge
                v-if="row.license_expired === true"
                status="danger"
                pulse
                label="营业执照已过期"
                data-testid="license-expired-tag"
              />
              <el-popover
                v-else-if="Array.isArray(row.missing_fields) && row.missing_fields.length > 0"
                placement="top"
                :width="240"
                trigger="hover"
              >
                <template #reference>
                  <span>
                    <StatusBadge
                      status="warning"
                      :label="`待补齐 ${row.missing_fields.length} 项`"
                    />
                  </span>
                </template>
                <ul class="missing-popover-list">
                  <li v-for="field in row.missing_fields" :key="String(field)">
                    {{ cleanMissingFieldLabel(String(field)) }}
                  </li>
                </ul>
              </el-popover>
              <StatusBadge v-else status="success" label="7项资料齐全" />
            </div>
          </template>

          <template #capacityLead="{ row }">
            <div class="cap-lead-cell aj-num">
              <span class="cap-lead-main">{{ row.weekly_capacity_qty ?? 0 }} 件/周</span>
              <span class="cap-lead-sub">交期 {{ row.standard_lead_days ?? 7 }} 天</span>
            </div>
          </template>

          <template #settlementTerms="{ value }">
            <span class="settlement-val">{{ formatHumanSettlement(value) }}</span>
          </template>

          <template #profileStatus="{ value }">
            <StatusBadge
              :status="profileBadgeStatus(String(value ?? ''))"
              :label="profileStatusLabel(String(value ?? ''))"
            />
          </template>

          <template #actions>
            <el-table-column label="流转与操作" width="205" align="right">
              <template #default="{ row }">
                <div class="row-actions">
                  <button
                    type="button"
                    class="aj-flow-link"
                    :data-testid="`flow-po-sup-${row.supplier_code}`"
                    @click.stop="
                      goToFlow('/procurement/workbench', { supplier: String(row.supplier_code) })
                    "
                  >
                    关联采购单 ↗
                  </button>
                  <el-button
                    text
                    :data-testid="`edit-supplier-${row.supplier_code}`"
                    @click="openEditDrawer(row as SupplierProfileItem)"
                  >
                    {{ canWriteSupplier ? '维护档案' : '查看' }}
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </template>
        </SmartBizTable>

        <div v-if="total > 0" class="sp-pagination">
          <el-pagination
            v-model:current-page="filters.page"
            v-model:page-size="filters.page_size"
            :page-sizes="[20, 50, 100]"
            :total="total"
            layout="total, sizes, prev, pager, next"
            @current-change="fetchSupplierList"
            @size-change="handleSearch"
          />
        </div>
      </div>
    </div>

    <!-- Tab 2: 重大事项双签与履约异常 -->
    <SupplierIncidentPanel
      v-if="canAccessIncidents && activeTab === 'incidents'"
      :suppliers="supplierRows"
      :prefill="incidentPrefill"
      :initial-keyword="incidentInitialKeyword"
      @supplier-updated="handleSupplierUpdatedFromIncident"
    />

    <!-- 供应商档案维护抽屉 -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="
        editForm.supplier_id
          ? `${editForm.supplier_name || '维护供应商'} · ${editForm.supplier_code}`
          : '新增供应商档案'
      "
      size="680px"
      data-testid="supplier-edit-drawer"
    >
      <el-skeleton :loading="loadingDetail" animated :rows="8">
        <div class="edit-body">
          <el-alert
            v-if="editFormError"
            type="error"
            show-icon
            :closable="false"
            :title="editFormError"
          />

          <div class="seven-item-card">
            <div class="seven-ring-box">
              <svg class="ring-svg ring-svg--lg" viewBox="0 0 32 32" aria-hidden="true">
                <circle cx="16" cy="16" r="13" class="ring-track" />
                <circle
                  cx="16"
                  cy="16"
                  r="13"
                  class="ring-arc"
                  :stroke="progressColor(editForm.completeness_rate)"
                  :stroke-dasharray="2 * Math.PI * 13"
                  :stroke-dashoffset="ringDashOffset(editForm.completeness_rate)"
                />
              </svg>
              <span class="seven-ring-val aj-num">{{ editForm.completeness_rate }}%</span>
            </div>
            <div class="seven-item-card__info">
              <div class="seven-item-card__head">
                <span class="seven-item-card__title">7 项必填准入资料核查</span>
                <StatusBadge
                  :status="profileBadgeStatus(editForm.status)"
                  :label="profileStatusLabel(editForm.status)"
                />
              </div>
              <div class="seven-item-tags">
                <span
                  v-for="item in SUPPLIER_SEVEN_REQUIRED_ITEMS"
                  :key="item.key"
                  class="aj-pill"
                  :class="
                    isMissingChecklistItem(item.matchToken)
                      ? 'aj-pill--danger'
                      : 'aj-pill--success'
                  "
                >
                  <span class="aj-pill__dot" aria-hidden="true" />
                  {{ item.label }}
                </span>
              </div>
            </div>
          </div>

          <el-row :gutter="16">
            <el-col :xs="24" :sm="12">
              <div class="form-field">
                <label class="form-label is-required">供应商编码</label>
                <el-input
                  v-model="editForm.supplier_code"
                  :disabled="!canWriteSupplier || editForm.supplier_id !== null"
                  placeholder="如 SUP-HZ-019"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :xs="24" :sm="12">
              <div class="form-field">
                <label class="form-label is-required">供应商名称</label>
                <el-input
                  v-model="editForm.supplier_name"
                  :disabled="!canWriteSupplier"
                  placeholder="如 杭州锦绣服饰有限公司"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="16">
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">供应商类型</label>
                <el-select
                  v-model="editForm.supplier_type"
                  :disabled="!canWriteSupplier"
                  @change="markDirty"
                >
                  <el-option label="新供应商" value="NEW" />
                  <el-option label="老供应商" value="EXISTING" />
                </el-select>
              </div>
            </el-col>
            <el-col :xs="24" :sm="16">
              <div class="form-field">
                <label class="form-label">18 位统一社会信用代码</label>
                <el-input
                  v-model="editForm.credit_code"
                  :disabled="!canWriteSupplier"
                  placeholder="18位大写字母或数字，全库自动查重"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="16">
            <el-col :xs="24" :sm="14">
              <div class="form-field">
                <label class="form-label">营业执照附件链接（每行一个）</label>
                <el-input
                  v-model="editForm.license_urls_text"
                  type="textarea"
                  :rows="2"
                  :disabled="!canWriteSupplier"
                  placeholder="https://oss.local/biz-assets/license-019.pdf"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :xs="24" :sm="10">
              <div class="form-field">
                <label class="form-label">营业执照到期日</label>
                <el-input
                  v-model="editForm.license_expire_date"
                  type="date"
                  :disabled="!canWriteSupplier"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="16">
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">主营品类</label>
                <el-input
                  v-model="editForm.main_category"
                  :disabled="!canWriteSupplier"
                  placeholder="如 女装双面呢大衣"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">周标准产能 (件)</label>
                <el-input-number
                  v-model="editForm.weekly_capacity_qty"
                  :min="0"
                  :disabled="!canWriteSupplier"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">标准交期 (天)</label>
                <el-input-number
                  v-model="editForm.standard_lead_days"
                  :min="1"
                  :disabled="!canWriteSupplier"
                  controls-position="right"
                  style="width: 100%"
                  @change="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <div class="form-field">
            <label class="form-label">质检联系人与联系方式</label>
            <el-input
              v-model="editForm.qc_contact_info"
              :disabled="!canWriteSupplier"
              placeholder="如 张质检 / 企微号"
              @input="markDirty"
            />
          </div>

          <!-- 仅成本授权角色可见并编辑结算条款 -->
          <div
            v-if="!authStore.maskCostPrice"
            class="settlement-edit-box"
            data-testid="supplier-settlement-terms-section"
          >
            <div class="settlement-edit-box__title">
              结算方式与商业条款（仅总经理与采购负责人可见）
            </div>
            <el-row :gutter="16">
              <el-col :xs="24" :sm="14">
                <div class="form-field">
                  <label class="form-label">结算周期</label>
                  <el-select
                    v-model="editForm.settlement_cycle"
                    filterable
                    allow-create
                    default-first-option
                    :disabled="!canWriteSupplier"
                    placeholder="如 月结 30 天"
                    style="width: 100%"
                    data-testid="supplier-settlement-terms-input"
                    @change="markDirty"
                  >
                    <el-option label="月结 30 天" value="月结30天" />
                    <el-option label="月结 45 天" value="月结45天" />
                    <el-option label="月结 60 天" value="月结60天" />
                    <el-option label="货到 15 天结" value="货到15天结" />
                    <el-option label="款到发货" value="款到发货" />
                  </el-select>
                </div>
              </el-col>
              <el-col :xs="24" :sm="10">
                <div class="form-field">
                  <label class="form-label">定金比例 (%)</label>
                  <el-input-number
                    v-model="editForm.settlement_deposit_pct"
                    :min="0"
                    :max="100"
                    :disabled="!canWriteSupplier"
                    controls-position="right"
                    style="width: 100%"
                    @change="markDirty"
                  />
                </div>
              </el-col>
            </el-row>
          </div>
          <el-alert
            v-else
            type="info"
            show-icon
            :closable="false"
            data-testid="supplier-settlement-masked-notice"
            title="结算方式与商业条款已按岗位权限隐藏；保存其他资料时系统自动保留原条款。"
          />
        </div>
      </el-skeleton>

      <template #footer>
        <div class="drawer-footer">
          <div>
            <button
              v-if="editForm.supplier_code"
              type="button"
              class="aj-flow-link"
              data-testid="supplier-drawer-flow-po"
              @click="goToFlow('/procurement/workbench', { supplier: editForm.supplier_code })"
            >
              关联采购单 ↗
            </button>
          </div>
          <div class="drawer-footer__btns">
            <el-button @click="editDrawerVisible = false">关闭</el-button>
            <el-button
              v-if="canWriteSupplier"
              type="primary"
              :loading="savingSupplier"
              data-testid="save-supplier-btn"
              @click="handleSaveSupplier"
            >
              保存并核验资质完整率
            </el-button>
          </div>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
.sp-tab-bar {
  display: flex;
  align-items: center;
}

.tab-stack {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.patrol-panel {
  border: 1px solid rgba(255, 184, 0, 0.36);
  background-color: var(--aj-sun-tint, #fff6db);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.patrol-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.patrol-panel__title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-sun-ink, #8a6100);
}

.patrol-panel__icon {
  color: var(--aj-sun-ink, #8a6100);
  font-size: 16px;
}

.patrol-warning-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.patrol-warning-item {
  padding: 12px 16px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.patrol-warning-item__top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--aj-fs-body, 14px);
}

.supplier-warn-code {
  font-weight: 600;
}

.patrol-warning-item__missing {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.sp-main-panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.sp-search-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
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

.supplier-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.supplier-cell__name {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 400;
  color: var(--aj-ink, #1f1f1f);
}

.supplier-cell__sub {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.supplier-type-dot {
  color: var(--aj-line-strong, #d6d2cb);
}

.completeness-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.completeness-ring-cell {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.ring-svg {
  width: 28px;
  height: 28px;
  transform: rotate(-90deg);
  flex-shrink: 0;
}

.ring-svg--lg {
  width: 60px;
  height: 60px;
}

.ring-track {
  fill: none;
  stroke: var(--aj-surface-sunken, #f6f5f2);
  stroke-width: 3.5;
}

.ring-arc {
  fill: none;
  stroke-width: 3.5;
  stroke-linecap: round;
  transition: stroke-dashoffset var(--aj-dur-data-update, 450ms) var(--aj-ease-data, cubic-bezier(0.33, 1, 0.68, 1));
}

.ring-pct {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.missing-popover-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.6;
}

.cap-lead-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.cap-lead-main {
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
}

.cap-lead-sub {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.settlement-val {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 400;
  color: var(--aj-ink, #1f1f1f);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.sp-pagination {
  margin-top: 4px;
  display: flex;
  justify-content: flex-end;
}

.edit-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.seven-item-card {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
}

.seven-ring-box {
  position: relative;
  width: 60px;
  height: 60px;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.seven-ring-val {
  position: absolute;
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.seven-item-card__info {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.seven-item-card__head {
  display: flex;
  align-items: center;
  gap: 10px;
}

.seven-item-card__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.seven-item-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.settlement-edit-box {
  padding: 16px 18px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.settlement-edit-box__title {
  font-size: var(--aj-fs-body, 14px);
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

.drawer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.drawer-footer__btns {
  display: flex;
  align-items: center;
  gap: 10px;
}
</style>
