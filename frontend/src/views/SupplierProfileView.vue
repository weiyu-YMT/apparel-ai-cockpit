<script setup lang="ts">
import { computed, getCurrentInstance, onMounted, reactive, ref } from 'vue'
import { Edit, Plus, Refresh, Search, WarningFilled } from '@element-plus/icons-vue'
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
import SmartBizTable from '@/components/SmartBizTable.vue'
import SupplierIncidentPanel, {
  type IncidentPrefillParams,
} from '@/components/SupplierIncidentPanel.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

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
  settlement_terms_text: string
  qc_contact_info: string
  completeness_rate: number
  missing_fields: string[]
  status: string
  license_expired: boolean
}

const authStore = useAuthStore()
const currentInstance = getCurrentInstance()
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
const settlementTermsPlaceholder = '{"cycle": "月结30天", "deposit_pct": 30}'

const VALID_INCIDENT_TYPES = new Set<string>([
  'DELIVERY_DELAY',
  'DOC_ERROR',
  'PRICE_MISMATCH',
  'STOCK_MISMATCH',
  'SHORT_OR_WRONG_SHIP',
  'QUALITY_DEFECT',
  'AFTERSALE_TIMEOUT',
])

function readUrlQueryParam(key: string): string {
  const globalProps = currentInstance?.appContext.config.globalProperties as
    | { $route?: { query?: Record<string, unknown> } }
    | undefined
  const routeVal = globalProps?.$route?.query?.[key]
  if (typeof routeVal === 'string' && routeVal.trim()) {
    return routeVal.trim()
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

const hasActiveFilters = computed<boolean>(() =>
  Boolean(filters.keyword.trim() || filters.profile_status || filters.supplier_type),
)

// 主表列定义：settlement_terms_json 命中 RULE-036，SmartBizTable 在 maskCostPrice=true 时自动物理移除
const tableColumns = computed<SmartBizTableColumn[]>(() => [
  { prop: 'supplier_code', label: '供应商编码', width: 145, fixed: 'left' },
  { prop: 'supplier_name', label: '供应商名称', minWidth: 170 },
  { prop: 'supplier_type', label: '类型', width: 88, align: 'center', slotName: 'supplierType' },
  { prop: 'completeness_rate', label: '7项完整率', width: 112, align: 'center', slotName: 'completeness' },
  { prop: 'missing_fields', label: '缺失资质 / 到期预警', minWidth: 220, slotName: 'missingFields' },
  { prop: 'main_category', label: '主营品类', width: 120 },
  { prop: 'weekly_capacity_qty', label: '周产能 (件)', width: 105, align: 'right' },
  { prop: 'standard_lead_days', label: '标准交期 (天)', width: 112, align: 'right' },
  {
    prop: 'settlement_terms_json',
    label: '结算方式与条款',
    minWidth: 185,
    sensitiveCost: true,
    slotName: 'settlementTerms',
  },
  { prop: 'qc_contact_info', label: '质检联系人', minWidth: 140 },
  { prop: 'profile_status', label: '合作状态', width: 128, align: 'center', slotName: 'profileStatus' },
])

// 周一巡检结果面板
const runningPatrol = ref<boolean>(false)
const patrolResult = ref<SupplierSaveAndPatrolResponse | null>(null)

// 编辑抽屉状态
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

function applyProfileToForm(profile: SupplierProfileItem): void {
  editForm.supplier_id = profile.id
  editForm.version = profile.version
  editForm.supplier_code = profile.supplier_code
  editForm.supplier_name = profile.supplier_name
  editForm.supplier_type = (profile.supplier_type === 'EXISTING' ? 'EXISTING' : 'NEW')
  editForm.credit_code = profile.credit_code ?? ''
  editForm.license_urls_text = (profile.license_url ?? []).join('\n')
  editForm.license_expire_date = profile.license_expire_date ?? ''
  editForm.main_category = profile.main_category ?? ''
  editForm.weekly_capacity_qty = profile.weekly_capacity_qty ?? 0
  editForm.standard_lead_days = profile.standard_lead_days ?? 7
  editForm.settlement_terms_text =
    !authStore.maskCostPrice && profile.settlement_terms_json
      ? JSON.stringify(profile.settlement_terms_json, null, 2)
      : ''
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
  if (!authStore.maskCostPrice && editForm.settlement_terms_text.trim()) {
    try {
      const parsed: unknown = JSON.parse(editForm.settlement_terms_text)
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        parsedSettlementTerms = parsed as Record<string, unknown>
      } else {
        throw new Error('结算条款必须为 JSON 对象')
      }
    } catch {
      editFormError.value = '结算方式与条款 JSON 格式不合法，例如：{"cycle":"月结30天","deposit_pct":30}'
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

  // RULE-036：仅当授权查看成本时提交 settlement_terms_json；非授权角色不传该键以完整保留原条款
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
        ElMessage.success(`并发冲突已合并保存（当前版本 v${resolved.version ?? ''}）`)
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
        `供应商档案已保存（完整率 ${res.completeness_rate ?? 0}%），因缺项/过期已派发 CHK-NEW1 工单 ${res.alert_ticket_no}`,
      )
    } else {
      ElMessage.success(
        `供应商档案 ${res.supplier_code ?? editForm.supplier_code} 已保存（完整率 ${res.completeness_rate ?? 0}% · ${res.status ?? ''}）`,
      )
    }
    void fetchSupplierList()
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      editFormError.value = `[${err.code}] ${err.message}`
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
        `巡检完成：核查 ${res.checked_count} 家供应商，发现 ${res.warning_items.length} 家资料缺失/过期并派发 CHK-NEW1`,
      )
    } else {
      ElMessage.success(`巡检完成：全部 ${res.checked_count} 家供应商资质齐全有效`)
    }
    void fetchSupplierList()
  } catch (err: unknown) {
    listError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '执行供应商资料完整性巡检失败'
  } finally {
    runningPatrol.value = false
  }
}

function progressColor(rate: number): string {
  if (rate >= 100) {
    return '#16a34a'
  }
  if (rate >= 70) {
    return '#d97706'
  }
  return '#dc2626'
}

function profileStatusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (status) {
    case 'ACTIVE':
      return 'success'
    case 'INCOMPLETE_WARNING':
      return 'warning'
    case 'ELIMINATED':
      return 'danger'
    default:
      return 'info'
  }
}

function profileStatusLabel(status: string): string {
  switch (status) {
    case 'ACTIVE':
      return '在合作 (ACTIVE)'
    case 'INCOMPLETE_WARNING':
      return '资料缺失预警'
    case 'PAUSED':
      return '暂停合作'
    case 'ELIMINATED':
      return '已淘汰 (ELIMINATED)'
    default:
      return '草稿 (DRAFT)'
  }
}

function isMissingChecklistItem(matchToken: string): boolean {
  return editForm.missing_fields.some((msg) => msg.includes(matchToken))
}

onMounted(() => {
  const tabParam = readUrlQueryParam('tab')
  if (tabParam === 'incidents' || !canReadProfile.value) {
    activeTab.value = 'incidents'
    const supIdRaw = readUrlQueryParam('supplier_id')
    const supIdNum = supIdRaw ? Number(supIdRaw) : NaN
    const supCode = readUrlQueryParam('supplier_code')
    const spuCode = readUrlQueryParam('spu_code')
    const poNo = readUrlQueryParam('po_no')
    const incTypeRaw = readUrlQueryParam('incident_type')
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
    void fetchSupplierList()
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
})
</script>

<template>
  <section class="supplier-page" data-testid="supplier-profile-view">
    <div class="sp-hero">
      <div>
        <div class="sp-hero__title-row">
          <h1 class="sp-hero__title">供应商档案管理、准入巡检与履约异常双签台账</h1>
          <el-tag size="small" type="primary" effect="plain">PAGE-006 · RULE-015 / RULE-016</el-tag>
          <el-tag
            v-if="authStore.maskCostPrice"
            size="small"
            type="warning"
            effect="light"
            data-testid="supplier-cost-masked-tag"
          >
            RULE-036：成本与结算条款已物理脱敏
          </el-tag>
        </div>
        <p class="sp-hero__subtitle">
          Tab 1 核验 7 项必填准入资料（未达 ACTIVE 禁下单）；Tab 2 统筹 7 类履约异常与 5 大重大事项（商品/采购主管初审 → 总经理终审串行双签）
        </p>
      </div>

      <div v-if="activeTab === 'profiles'" class="sp-hero__actions">
        <el-button
          v-perm="'supplier:profile:write'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="create-supplier-btn"
          @click="openCreateDrawer"
        >
          新增供应商档案
        </el-button>
        <el-button
          v-perm="'supplier:profile:write'"
          type="warning"
          plain
          size="small"
          :icon="Refresh"
          :loading="runningPatrol"
          data-testid="run-supplier-patrol-btn"
          @click="handleRunWeeklyPatrol"
        >
          执行周一资料完整性巡检 (CHK-NEW1)
        </el-button>
      </div>
    </div>

    <el-tabs v-model="activeTab" type="border-card" class="page006-tabs" data-testid="page006-tabs">
      <el-tab-pane
        v-if="canReadProfile"
        label="供应商 7 项准入档案与巡检 (API-013)"
        name="profiles"
      >
        <div class="tab-stack">
          <!-- 周一巡检结果预警卡片 (CHK-NEW1) -->
          <el-card
            v-if="patrolResult"
            shadow="never"
            class="patrol-card"
            data-testid="supplier-patrol-result"
          >
            <div class="patrol-card__head">
              <div class="patrol-card__title">
                <el-icon class="patrol-card__icon"><WarningFilled /></el-icon>
                <span>
                  供应商准入巡检结果：核查 {{ patrolResult.checked_count }} 家 · 正常合作
                  {{ patrolResult.active_count }} 家 · 缺失/过期预警
                  {{ patrolResult.warning_items.length }} 家
                </span>
              </div>
              <el-button size="small" text @click="patrolResult = null">收起</el-button>
            </div>

            <div v-if="patrolResult.warning_items.length > 0" class="patrol-warning-list">
              <div
                v-for="item in patrolResult.warning_items"
                :key="item.supplier_code"
                class="patrol-warning-item"
                :data-testid="`patrol-warning-${item.supplier_code}`"
              >
                <div class="patrol-warning-item__top">
                  <span class="mono fw-bold">{{ item.supplier_code }}</span>
                  <span>{{ item.supplier_name }}</span>
                  <el-tag size="small" type="warning" effect="dark">
                    完整率 {{ item.completeness_rate }}%
                  </el-tag>
                  <el-tag size="small" type="danger" effect="plain">
                    CHK-NEW1 · {{ item.alert_ticket_no }}
                  </el-tag>
                </div>
                <div class="patrol-warning-item__missing">
                  <el-tag
                    v-for="miss in item.missing_fields"
                    :key="miss"
                    size="small"
                    type="danger"
                    effect="light"
                  >
                    {{ miss }}
                  </el-tag>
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
          </el-card>

          <!-- 筛选栏 -->
          <el-card shadow="never" class="sp-card">
            <div class="sp-filters">
              <el-input
                v-model="filters.keyword"
                clearable
                size="small"
                placeholder="搜索供应商编码 / 名称 / 信用代码"
                :prefix-icon="Search"
                style="width: 260px"
                @keyup.enter="handleSearch"
              />

              <el-select
                v-model="filters.profile_status"
                clearable
                size="small"
                placeholder="合作状态"
                style="width: 170px"
              >
                <el-option label="在合作 (ACTIVE)" value="ACTIVE" />
                <el-option label="资料缺失预警 (INCOMPLETE_WARNING)" value="INCOMPLETE_WARNING" />
                <el-option label="草稿 (DRAFT)" value="DRAFT" />
                <el-option label="暂停合作 (PAUSED)" value="PAUSED" />
                <el-option label="已淘汰 (ELIMINATED)" value="ELIMINATED" />
              </el-select>

              <el-select
                v-model="filters.supplier_type"
                clearable
                size="small"
                placeholder="新/老供应商"
                style="width: 140px"
              >
                <el-option label="新供应商 (NEW)" value="NEW" />
                <el-option label="老供应商 (EXISTING)" value="EXISTING" />
              </el-select>

              <el-button size="small" type="primary" @click="handleSearch">查询</el-button>
              <el-button v-if="hasActiveFilters" size="small" plain @click="handleResetFilters">
                一键清空筛选
              </el-button>
            </div>
          </el-card>

          <el-alert
            v-if="listError"
            type="error"
            show-icon
            :closable="false"
            :title="listError"
          />

          <!-- 供应商台账表（复用 SmartBizTable 自动按 RULE-036 物理移除 settlement_terms_json 列） -->
          <el-card shadow="never" class="sp-card">
            <SmartBizTable
              :columns="tableColumns"
              :data="supplierRows as unknown as Record<string, unknown>[]"
              row-key="supplier_code"
              :loading="loadingList"
              :show-mask-notice="true"
              :has-active-filters="hasActiveFilters"
              empty-text="暂无供应商档案，请点击【新增供应商档案】建档"
              @reset-filters="handleResetFilters"
            >
              <template #supplierType="{ value }">
                <el-tag size="small" :type="value === 'NEW' ? 'primary' : 'info'" effect="plain">
                  {{ value === 'NEW' ? '新供应商' : '老供应商' }}
                </el-tag>
              </template>

              <template #completeness="{ row }">
                <div class="completeness-cell" :data-testid="`completeness-ring-${row.supplier_code}`">
                  <el-progress
                    type="circle"
                    :percentage="Number(row.completeness_rate ?? 0)"
                    :width="44"
                    :stroke-width="5"
                    :color="progressColor(Number(row.completeness_rate ?? 0))"
                  />
                </div>
              </template>

              <template #missingFields="{ row }">
                <div class="missing-tags-cell">
                  <el-tag
                    v-if="row.license_expired === true"
                    size="small"
                    type="danger"
                    effect="dark"
                    data-testid="license-expired-tag"
                  >
                    营业执照已过期
                  </el-tag>
                  <template v-if="Array.isArray(row.missing_fields) && row.missing_fields.length > 0">
                    <el-tag
                      v-for="field in row.missing_fields"
                      :key="String(field)"
                      size="small"
                      type="warning"
                      effect="light"
                    >
                      {{ field }}
                    </el-tag>
                  </template>
                  <el-tag v-else size="small" type="success" effect="plain">7项准入资料齐全</el-tag>
                </div>
              </template>

              <template #settlementTerms="{ value }">
                <span class="mono">{{ value ? JSON.stringify(value) : '-' }}</span>
              </template>

              <template #profileStatus="{ value }">
                <el-tag size="small" :type="profileStatusTagType(String(value ?? ''))">
                  {{ profileStatusLabel(String(value ?? '')) }}
                </el-tag>
              </template>

              <template #actions>
                <el-table-column label="操作" width="120" fixed="right">
                  <template #default="{ row }">
                    <el-button
                      size="small"
                      type="primary"
                      text
                      :icon="Edit"
                      :data-testid="`edit-supplier-${row.supplier_code}`"
                      @click="openEditDrawer(row as SupplierProfileItem)"
                    >
                      {{ canWriteSupplier ? '维护档案' : '查看' }}
                    </el-button>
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
          </el-card>
        </div>
      </el-tab-pane>

      <el-tab-pane
        v-if="canAccessIncidents"
        label="7 类履约异常与 5 大重大事项双签 (API-014)"
        name="incidents"
        lazy
      >
        <SupplierIncidentPanel
          :suppliers="supplierRows"
          :prefill="incidentPrefill"
          @supplier-updated="handleSupplierUpdatedFromIncident"
        />
      </el-tab-pane>
    </el-tabs>

    <!-- 供应商档案维护抽屉 (SAVE_ONE) -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="editForm.supplier_id ? `维护供应商档案 · ${editForm.supplier_code}` : '新增供应商档案 (API-013)'"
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

          <!-- 7 项准入完整度进度环与清单 -->
          <div class="seven-item-card">
            <el-progress
              type="circle"
              :percentage="editForm.completeness_rate"
              :width="68"
              :stroke-width="6"
              :color="progressColor(editForm.completeness_rate)"
            />
            <div class="seven-item-card__info">
              <div class="seven-item-card__head">
                <strong>7 项必填准入资料核查</strong>
                <el-tag size="small" :type="profileStatusTagType(editForm.status)">
                  {{ profileStatusLabel(editForm.status) }}
                </el-tag>
              </div>
              <div class="seven-item-tags">
                <el-tag
                  v-for="item in SUPPLIER_SEVEN_REQUIRED_ITEMS"
                  :key="item.key"
                  size="small"
                  :type="isMissingChecklistItem(item.matchToken) ? 'danger' : 'success'"
                  effect="plain"
                >
                  {{ item.label }}
                </el-tag>
              </div>
            </div>
          </div>

          <el-row :gutter="12">
            <el-col :xs="24" :sm="12">
              <div class="form-field">
                <label class="form-label is-required">供应商编码 (supplier_code)</label>
                <el-input
                  v-model="editForm.supplier_code"
                  size="small"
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
                  size="small"
                  :disabled="!canWriteSupplier"
                  placeholder="如 杭州锦绣服饰有限公司"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">供应商类型</label>
                <el-select
                  v-model="editForm.supplier_type"
                  size="small"
                  :disabled="!canWriteSupplier"
                  @change="markDirty"
                >
                  <el-option label="新供应商 (NEW)" value="NEW" />
                  <el-option label="老供应商 (EXISTING)" value="EXISTING" />
                </el-select>
              </div>
            </el-col>
            <el-col :xs="24" :sm="16">
              <div class="form-field">
                <label class="form-label">18 位统一社会信用代码 (credit_code)</label>
                <el-input
                  v-model="editForm.credit_code"
                  size="small"
                  :disabled="!canWriteSupplier"
                  placeholder="18位大写字母/数字，全库查重 (40903)"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :xs="24" :sm="14">
              <div class="form-field">
                <label class="form-label">营业执照附件 URL（每行一个）</label>
                <el-input
                  v-model="editForm.license_urls_text"
                  type="textarea"
                  :rows="2"
                  size="small"
                  :disabled="!canWriteSupplier"
                  placeholder="https://oss.local/biz-assets/license-019.pdf"
                  @input="markDirty"
                />
              </div>
            </el-col>
            <el-col :xs="24" :sm="10">
              <div class="form-field">
                <label class="form-label">营业执照到期日 (YYYY-MM-DD)</label>
                <el-input
                  v-model="editForm.license_expire_date"
                  type="date"
                  size="small"
                  :disabled="!canWriteSupplier"
                  @input="markDirty"
                />
              </div>
            </el-col>
          </el-row>

          <el-row :gutter="12">
            <el-col :xs="24" :sm="8">
              <div class="form-field">
                <label class="form-label">主营品类</label>
                <el-input
                  v-model="editForm.main_category"
                  size="small"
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
                  size="small"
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
                  size="small"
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
            <label class="form-label">质检联系人与联系方式 (qc_contact_info)</label>
            <el-input
              v-model="editForm.qc_contact_info"
              size="small"
              :disabled="!canWriteSupplier"
              placeholder="如 张质检 / 企微号"
              @input="markDirty"
            />
          </div>

          <!-- RULE-036：仅成本授权角色可见并编辑 settlement_terms_json -->
          <div
            v-if="!authStore.maskCostPrice"
            class="form-field"
            data-testid="supplier-settlement-terms-section"
          >
            <label class="form-label">结算方式与商业条款 JSON (settlement_terms_json · 仅授权可见)</label>
            <el-input
              v-model="editForm.settlement_terms_text"
              type="textarea"
              :rows="3"
              size="small"
              :disabled="!canWriteSupplier"
              :placeholder="settlementTermsPlaceholder"
              data-testid="supplier-settlement-terms-input"
              @input="markDirty"
            />
          </div>
          <el-alert
            v-else
            type="info"
            show-icon
            :closable="false"
            data-testid="supplier-settlement-masked-notice"
            title="结算方式与条款 (settlement_terms_json) 受 RULE-036 权限保护已隐藏；保存其他资料时系统将自动保留库中原条款不被清空。"
          />
        </div>
      </el-skeleton>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="editDrawerVisible = false">关闭</el-button>
          <el-button
            v-if="canWriteSupplier"
            type="primary"
            :loading="savingSupplier"
            data-testid="save-supplier-btn"
            @click="handleSaveSupplier"
          >
            保存并计算 7 项完整率 (API-013)
          </el-button>
        </div>
      </template>
    </el-drawer>
  </section>
</template>

<style scoped>
.supplier-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page006-tabs {
  border-radius: 10px;
}

.tab-stack {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.sp-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.sp-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.sp-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.sp-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.sp-hero__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.sp-card,
.patrol-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.patrol-card {
  border-color: #fde68a;
  background-color: #fffbeb;
}

.patrol-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.patrol-card__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  color: #92400e;
}

.patrol-card__icon {
  color: #d97706;
  font-size: 16px;
}

.patrol-warning-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.patrol-warning-item {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #ffffff;
  border: 1px solid #fde68a;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.patrol-warning-item__top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
}

.patrol-warning-item__missing {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.sp-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.completeness-cell {
  display: flex;
  justify-content: center;
}

.missing-tags-cell {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.sp-pagination {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.edit-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.seven-item-card {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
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
  gap: 8px;
  font-size: 13px;
}

.seven-item-tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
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
