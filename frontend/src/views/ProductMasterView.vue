<script setup lang="ts">
import { computed, getCurrentInstance, onMounted, reactive, ref } from 'vue'
import { Delete, Edit, Plus, Refresh, Search, Upload } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  batchImportSpusExcel,
  getSpuDetail,
  listSpus,
  saveValidateSpu,
  type ComplianceValidateResponse,
  type CraftComplexityTag,
  type ErpSyncAndCheckResponse,
  type OriginType,
  type SafetyCategory,
  type ShipWindow,
  type SkinContactType,
  type SkuInputPayload,
  type SpuDetailItem,
  type SpuSaveValidateRequest,
  type SpuSummaryItem,
} from '@/api/products'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import ComplianceOcrPanel from '@/components/ComplianceOcrPanel.vue'
import ErpSyncDrawer from '@/components/ErpSyncDrawer.vue'
import ExcelImportDrawer, {
  type ExcelImportOutcome,
} from '@/components/ExcelImportDrawer.vue'
import FabricCompositionEditor from '@/components/FabricCompositionEditor.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import {
  isCsOnlyRoles,
  type FabricPartComposition,
} from '@/utils/apparelStandards'
import type { SmartBizTableColumn } from '@/utils/costMasking'

interface EditableSkuRow {
  sku_code: string
  skc_color_code: string
  color_name: string
  size_code: string
  tag_orig_price: string
  daily_sell_price: string
  promo_floor_price: string
  welfare_price: string
  unit_cost_price: string
  safety_stock_threshold: number
}

interface EditableSpuForm {
  spu_id: number | null
  version: number | null
  spu_code: string
  spu_name: string
  standard_title: string
  category_path: string
  skin_contact_type: SkinContactType
  origin_type: OriginType
  craft_complexity_tag: CraftComplexityTag
  exec_standard: string
  safety_category: SafetyCategory
  qc_report_url: string
  customs_decl_url: string
  hangtag_img_url: string
  fabric_composition_json: FabricPartComposition[]
  size_table_text: string
  primary_supplier_id: number | null
  default_ship_window: ShipWindow
  master_status: string
  erp_spu_code: string | null
  erp_sync_status: string
  promotion_paused: boolean
  skus: EditableSkuRow[]
}

const authStore = useAuthStore()
const currentInstance = getCurrentInstance()

const isCsOnly = computed<boolean>(() => isCsOnlyRoles(authStore.roles))
const canWriteSpu = computed<boolean>(() => authStore.hasPerm('product:spu:write'))
const canRunCompliance = computed<boolean>(() => authStore.hasPerm('product:spu:compliance'))
const canSyncErp = computed<boolean>(() => authStore.hasPerm('product:erp:sync'))
const canCollaborateCsQa = computed<boolean>(() =>
  authStore.hasPerm(['cs:assistant:use', 'cs:script:approve']),
)

function goToCsQaCollaboration(spuCode?: string): void {
  const globalProps = currentInstance?.appContext.config.globalProperties as
    | {
        $router?: {
          push: (loc: { path: string; query?: Record<string, string> }) => Promise<unknown>
        }
      }
    | undefined
  const query: Record<string, string> = { mode: 'qa' }
  if (spuCode && spuCode.trim()) {
    query.spu_code = spuCode.trim()
  }
  if (globalProps?.$router) {
    void globalProps.$router.push({ path: '/cs/assistant', query })
    return
  }
  if (typeof window !== 'undefined') {
    const qs = new URLSearchParams(query).toString()
    window.location.assign(`/cs/assistant?${qs}`)
  }
}

// 列表查询状态
const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const spuRows = ref<SpuSummaryItem[]>([])
const total = ref<number>(0)
const selectedRowCode = ref<string>('')

const filters = reactive({
  keyword: '',
  master_status: '',
  erp_sync_status: '',
  promotion_paused: '' as '' | 'true' | 'false',
  page: 1,
  page_size: 20,
})

const hasActiveFilters = computed<boolean>(() =>
  Boolean(
    filters.keyword.trim() ||
      filters.master_status ||
      filters.erp_sync_status ||
      filters.promotion_paused !== '',
  ),
)

const activeCount = computed<number>(
  () => spuRows.value.filter((r) => r.master_status === 'VALIDATED_ACTIVE').length,
)
const draftCount = computed<number>(
  () => spuRows.value.filter((r) => r.master_status === 'DRAFT').length,
)
const pausedCount = computed<number>(
  () => spuRows.value.filter((r) => r.promotion_paused).length,
)
const pendingCompCount = computed<number>(
  () => spuRows.value.filter((r) => r.comp_check_status !== 'PASS').length,
)

const headerSubtitle = computed<string>(() => {
  if (total.value === 0) {
    return '统一管控标准货号、四级售价台账、GB/T 29862 洗唛 100.0% 成分核验与 ERP 双通道同步'
  }
  return `${total.value} 款主数据台账，本页 ${pendingCompCount.value} 款待完成洗唛 OCR 核对，${pausedCount.value} 款因 ERP 异常已暂停推广 (CHK-055)`
})

const statusSegmentValue = computed<string>(() => {
  if (filters.promotion_paused === 'true') {
    return 'PAUSED'
  }
  return filters.master_status || 'ALL'
})

const statusSegmentOptions = computed<AjSegmentedOption[]>(() => [
  { value: 'ALL', label: '全部', count: total.value || spuRows.value.length },
  { value: 'VALIDATED_ACTIVE', label: '已生效', count: activeCount.value },
  { value: 'DRAFT', label: '待校验', count: draftCount.value },
  { value: 'PAUSED', label: '暂停推广', count: pausedCount.value },
])

function handleStatusSegmentChange(val: string | number): void {
  const next = String(val)
  if (next === 'PAUSED') {
    filters.master_status = ''
    filters.promotion_paused = 'true'
  } else if (next === 'ALL') {
    filters.master_status = ''
    filters.promotion_paused = ''
  } else {
    filters.master_status = next
    filters.promotion_paused = ''
  }
  handleSearch()
}

const selectedSummary = computed<SpuSummaryItem | null>(() => {
  if (spuRows.value.length === 0) {
    return null
  }
  return (
    spuRows.value.find((item) => item.spu_code === selectedRowCode.value) ??
    spuRows.value[0] ??
    null
  )
})

function handleTableRowClick(row: Record<string, unknown>): void {
  const code = typeof row.spu_code === 'string' ? row.spu_code : ''
  if (code) {
    selectedRowCode.value = code
  }
}

// 模板列（严格遵守 RULE-036：非成本岗模板不包含成本列）
const importTemplateColumns = computed<string[]>(() => {
  const base = [
    'spu_code(货号)',
    'spu_name(款名)',
    'category_path(类目)',
    'skc_color_code(SKC编码)',
    'color_name(颜色)',
    'size_code(尺码)',
    'sku_code(SKU编码)',
    'tag_orig_price(吊牌原价)',
    'daily_sell_price(日常售卖价)',
  ]
  if (!isCsOnly.value) {
    base.push('promo_floor_price(大促底价)')
  }
  if (!authStore.maskCostPrice) {
    base.push('unit_cost_price(采购成本价)')
  }
  return base
})

// 主表格列定义（<=8列；unit_cost_price 会被 SmartBizTable 按 RULE-036 自动物理裁剪）
const tableColumns = computed<SmartBizTableColumn[]>(() => [
  { prop: 'spu_code', label: '商品', minWidth: 215, fixed: 'left', slotName: 'spuGarment' },
  { prop: 'exec_standard', label: '执行标准', width: 165, slotName: 'execStandard' },
  { prop: 'comp_check_status', label: '洗唛核验', width: 126, align: 'center', slotName: 'compCheck' },
  { prop: 'sku_count', label: 'SKU 数', width: 78, align: 'right' },
  {
    prop: 'unit_cost_price',
    label: '采购成本价 (元)',
    width: 126,
    align: 'right',
    sensitiveCost: true,
    slotName: 'costPrice',
  },
  { prop: 'erp_sync_status', label: 'ERP 状态', width: 138, align: 'center', slotName: 'erpStatus' },
  { prop: 'master_status', label: '主档状态', width: 112, align: 'center', slotName: 'masterStatus' },
])

// 编辑抽屉状态
const editDrawerVisible = ref<boolean>(false)
const editActiveTab = ref<'basic' | 'compliance' | 'erp'>('basic')
const loadingDetail = ref<boolean>(false)
const savingSpu = ref<boolean>(false)
const editDirty = ref<boolean>(false)
const editFormError = ref<string>('')

function createDefaultSku(spuCode = ''): EditableSkuRow {
  const prefix = spuCode ? spuCode.toUpperCase() : 'SPU-NEW'
  return {
    sku_code: `${prefix}-C01-M`,
    skc_color_code: `${prefix}-C01`,
    color_name: '米白色',
    size_code: 'M',
    tag_orig_price: '899.00',
    daily_sell_price: '599.00',
    promo_floor_price: '499.00',
    welfare_price: '',
    unit_cost_price: '',
    safety_stock_threshold: 15,
  }
}

function createEmptyForm(): EditableSpuForm {
  return {
    spu_id: null,
    version: null,
    spu_code: '',
    spu_name: '',
    standard_title: '',
    category_path: '女装/外套',
    skin_contact_type: 'NON_DIRECT',
    origin_type: 'DOMESTIC',
    craft_complexity_tag: 'REGULAR',
    exec_standard: 'GB/T 2665-2017',
    safety_category: 'B',
    qc_report_url: '',
    customs_decl_url: '',
    hangtag_img_url: '',
    fabric_composition_json: [
      {
        part: '面料',
        fibers: [{ name: '绵羊毛', pct: 100 }],
      },
    ],
    size_table_text: JSON.stringify(
      { S: { bust: 96, length: 106 }, M: { bust: 100, length: 108 } },
      null,
      2,
    ),
    primary_supplier_id: null,
    default_ship_window: '48H',
    master_status: 'DRAFT',
    erp_spu_code: null,
    erp_sync_status: 'UNSYNCED',
    promotion_paused: false,
    skus: [createDefaultSku()],
  }
}

const editForm = reactive<EditableSpuForm>(createEmptyForm())

const unsavedGuard = useUnsavedGuard({
  formKey: 'page004:spu-master-editor',
  label: '商品主数据编辑草稿',
  isDirty: () => editDrawerVisible.value && editDirty.value,
  getDraftPayload: () => ({
    spu_code: editForm.spu_code,
    spu_name: editForm.spu_name,
    standard_title: editForm.standard_title,
    exec_standard: editForm.exec_standard,
    safety_category: editForm.safety_category,
    fabric_composition_json: editForm.fabric_composition_json,
    skus: editForm.skus,
  }),
})

// 批量导入与 ERP 同步抽屉状态
const importDrawerVisible = ref<boolean>(false)
const erpDrawerVisible = ref<boolean>(false)
const erpDrawerInitialTab = ref<'single' | 'patrol'>('single')
const erpTarget = reactive({
  spuCode: '',
  spuName: '',
  masterStatus: 'DRAFT',
  erpSpuCode: null as string | null,
  erpSyncStatus: 'UNSYNCED',
  promotionPaused: false,
})

function markDirty(): void {
  editDirty.value = true
}

function applyDetailToForm(detail: SpuDetailItem): void {
  editForm.spu_id = detail.id
  editForm.version = detail.version
  editForm.spu_code = detail.spu_code
  editForm.spu_name = detail.spu_name
  editForm.standard_title = detail.standard_title
  editForm.category_path = detail.category_path
  editForm.skin_contact_type = detail.skin_contact_type
  editForm.origin_type = detail.origin_type
  editForm.craft_complexity_tag = detail.craft_complexity_tag
  editForm.exec_standard = detail.exec_standard
  editForm.safety_category = detail.safety_category
  editForm.qc_report_url = detail.qc_report_url ?? ''
  editForm.customs_decl_url = detail.customs_decl_url ?? ''
  editForm.hangtag_img_url = detail.hangtag_img_url ?? ''
  editForm.fabric_composition_json =
    detail.fabric_composition_json.length > 0
      ? detail.fabric_composition_json
      : [{ part: '面料', fibers: [{ name: '', pct: 100 }] }]
  editForm.size_table_text = JSON.stringify(detail.size_table_json ?? {}, null, 2)
  editForm.primary_supplier_id = detail.primary_supplier_id
  editForm.default_ship_window = detail.default_ship_window
  editForm.master_status = detail.master_status
  editForm.erp_spu_code = detail.erp_spu_code
  editForm.erp_sync_status = detail.erp_sync_status
  editForm.promotion_paused = detail.promotion_paused
  editForm.skus =
    detail.skus.length > 0
      ? detail.skus.map((sku) => ({
          sku_code: sku.sku_code,
          skc_color_code: sku.skc_color_code,
          color_name: sku.color_name,
          size_code: sku.size_code,
          tag_orig_price: sku.tag_orig_price,
          daily_sell_price: sku.daily_sell_price,
          promo_floor_price: sku.promo_floor_price ?? '',
          welfare_price: sku.welfare_price ?? '',
          unit_cost_price: sku.unit_cost_price ?? '',
          safety_stock_threshold: sku.safety_stock_threshold,
        }))
      : [createDefaultSku(detail.spu_code)]
  editDirty.value = false
}

async function fetchSpuList(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await listSpus({
      keyword: filters.keyword,
      master_status: filters.master_status || undefined,
      erp_sync_status: filters.erp_sync_status || undefined,
      promotion_paused:
        filters.promotion_paused === '' ? null : filters.promotion_paused === 'true',
      page: filters.page,
      page_size: filters.page_size,
    })
    spuRows.value = res.records
    total.value = res.total
    if (res.records.length > 0 && !res.records.some((r) => r.spu_code === selectedRowCode.value)) {
      selectedRowCode.value = res.records[0]?.spu_code ?? ''
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载商品主数据列表失败'
  } finally {
    loadingList.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchSpuList()
}

function handleResetFilters(): void {
  filters.keyword = ''
  filters.master_status = ''
  filters.erp_sync_status = ''
  filters.promotion_paused = ''
  filters.page = 1
  void fetchSpuList()
}

function openCreateDrawer(): void {
  Object.assign(editForm, createEmptyForm())
  editActiveTab.value = 'basic'
  editFormError.value = ''
  editDirty.value = false
  editDrawerVisible.value = true
}

async function openEditDrawer(
  row: SpuSummaryItem,
  initialTab: 'basic' | 'compliance' = 'basic',
): Promise<void> {
  selectedRowCode.value = row.spu_code
  editActiveTab.value = initialTab
  editFormError.value = ''
  editDrawerVisible.value = true
  loadingDetail.value = true
  try {
    const detail = await getSpuDetail(row.spu_code)
    applyDetailToForm(detail)
  } catch (err: unknown) {
    editFormError.value = err instanceof Error ? err.message : '读取商品主数据详情失败'
  } finally {
    loadingDetail.value = false
  }
}

function addSkuRow(): void {
  editForm.skus.push(createDefaultSku(editForm.spu_code))
  markDirty()
}

function removeSkuRow(index: number): void {
  if (editForm.skus.length > 1) {
    editForm.skus.splice(index, 1)
    markDirty()
  }
}

async function handleSaveSpu(): Promise<void> {
  editFormError.value = ''
  let parsedSizeTable: Record<string, unknown> = {}
  try {
    const parsed: unknown = JSON.parse(editForm.size_table_text || '{}')
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      parsedSizeTable = parsed as Record<string, unknown>
    } else {
      throw new Error('尺码表必须为 JSON 对象')
    }
  } catch {
    editFormError.value = '尺码表 JSON 格式不合法，请修正后重试'
    return
  }

  const skuPayloads: SkuInputPayload[] = editForm.skus.map((sku) => {
    const item: SkuInputPayload = {
      sku_code: sku.sku_code.trim(),
      skc_color_code: sku.skc_color_code.trim(),
      color_name: sku.color_name.trim(),
      size_code: sku.size_code.trim(),
      tag_orig_price: sku.tag_orig_price,
      daily_sell_price: sku.daily_sell_price,
      promo_floor_price: sku.promo_floor_price || sku.daily_sell_price,
      safety_stock_threshold: sku.safety_stock_threshold,
      welfare_registered: Boolean(sku.welfare_price),
      welfare_price: sku.welfare_price ? sku.welfare_price : null,
    }
    // 严格遵守 RULE-036：仅当授权查看成本时提交 unit_cost_price
    if (!authStore.maskCostPrice && sku.unit_cost_price !== '') {
      item.unit_cost_price = sku.unit_cost_price
    }
    return item
  })

  const payload: SpuSaveValidateRequest = {
    spu_id: editForm.spu_id,
    version: editForm.version,
    spu_code: editForm.spu_code.trim(),
    spu_name: editForm.spu_name.trim(),
    standard_title: editForm.standard_title.trim(),
    category_path: editForm.category_path.trim(),
    skin_contact_type: editForm.skin_contact_type,
    origin_type: editForm.origin_type,
    craft_complexity_tag: editForm.craft_complexity_tag,
    exec_standard: editForm.exec_standard.trim(),
    safety_category: editForm.safety_category,
    qc_report_url: editForm.qc_report_url.trim() || null,
    customs_decl_url: editForm.customs_decl_url.trim() || null,
    hangtag_img_url: editForm.hangtag_img_url.trim() || null,
    fabric_composition_json: editForm.fabric_composition_json,
    size_table_json: parsedSizeTable,
    primary_supplier_id: isCsOnly.value ? null : editForm.primary_supplier_id,
    default_ship_window: editForm.default_ship_window,
    skus: skuPayloads,
  }

  savingSpu.value = true
  try {
    const res = await saveValidateSpu(payload, {
      onConflictResolved: (resolved) => {
        editForm.version = resolved.version
        editForm.master_status = resolved.master_status
        editDirty.value = false
        unsavedGuard.clearSavedDraft()
        ElMessage.success(`并发冲突已合并保存（当前版本 v${resolved.version}）`)
        void fetchSpuList()
      },
      onConflictAdopted: (snapshot) => {
        if (snapshot && typeof snapshot.spu_code === 'string') {
          void openEditDrawer({ spu_code: snapshot.spu_code } as SpuSummaryItem)
        }
      },
    })
    editForm.spu_id = res.spu_id
    editForm.version = res.version
    editForm.master_status = res.master_status
    editDirty.value = false
    unsavedGuard.clearSavedDraft()

    if (res.downstream_recheck_triggered) {
      ElMessage.warning(
        `主数据保存成功 (v${res.version})，已自动标记 ${res.affected_listing_count} 条下游四渠道草稿为 NEED_RECHECK`,
      )
    } else {
      ElMessage.success(`商品主数据 ${res.spu_code} 保存成功 (v${res.version})`)
    }
    void fetchSpuList()
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      editFormError.value = `[${err.code}] ${err.message}`
    } else if (err instanceof Error) {
      editFormError.value = err.message
    } else {
      editFormError.value = '保存商品主数据失败'
    }
  } finally {
    savingSpu.value = false
  }
}

function handleComplianceValidated(result: ComplianceValidateResponse): void {
  editForm.version = result.new_version
  editForm.master_status = result.master_status
  ElMessage.success(
    result.degraded_to_manual
      ? 'AI 预检 OCR 已降级为人工核对清单，请逐项勾选确认'
      : `合规校验完成：主数据状态 ${result.master_status}`,
  )
  void fetchSpuList()
}

function handleApplySuggestedTitle(title: string): void {
  editForm.standard_title = title
  markDirty()
  ElMessage.success('已一键替换为合规推荐标题，请保存主数据')
}

async function handleExcelImportUpload(file: File): Promise<ExcelImportOutcome> {
  const res = await batchImportSpusExcel(file)
  if (res.errors.length === 0) {
    void fetchSpuList()
  }
  return {
    successSummary: `成功导入 ${res.imported_spu_count} 款 SPU、${res.imported_sku_count} 条 SKU（${res.spu_codes.join(', ')}）`,
    errors: res.errors,
  }
}

function openErpDrawerForRow(row?: SpuSummaryItem, tab: 'single' | 'patrol' = 'single'): void {
  erpDrawerInitialTab.value = tab
  erpTarget.spuCode = row?.spu_code ?? ''
  erpTarget.spuName = row?.spu_name ?? ''
  erpTarget.masterStatus = row?.master_status ?? 'DRAFT'
  erpTarget.erpSpuCode = row?.erp_spu_code ?? null
  erpTarget.erpSyncStatus = row?.erp_sync_status ?? 'UNSYNCED'
  erpTarget.promotionPaused = row?.promotion_paused ?? false
  erpDrawerVisible.value = true
}

function handleErpSynced(result: ErpSyncAndCheckResponse): void {
  if (result.mode === 'PUSH_SINGLE' && editForm.spu_code === erpTarget.spuCode) {
    if (result.synced_count > 0 && !result.degraded_to_excel && !result.erp_export_file_url) {
      editForm.erp_sync_status = 'SYNCED'
      editForm.promotion_paused = false
    } else if (result.erp_export_file_url) {
      editForm.erp_sync_status = 'PENDING_CONFIRM'
    }
  }
  void fetchSpuList()
}

function erpBadgeStatus(status: string): BadgeStatus {
  switch (status) {
    case 'SYNCED':
      return 'success'
    case 'PENDING_CONFIRM':
      return 'warning'
    case 'DIFF_ABNORMAL':
      return 'danger'
    default:
      return 'muted'
  }
}

function erpStatusLabel(status: string): string {
  switch (status) {
    case 'SYNCED':
      return '已同步'
    case 'PENDING_CONFIRM':
      return '待确认回执'
    case 'DIFF_ABNORMAL':
      return '差异异常'
    default:
      return '未同步'
  }
}

function compBadgeStatus(status: string): BadgeStatus {
  if (status === 'PASS') {
    return 'success'
  }
  if (status === 'FAIL') {
    return 'danger'
  }
  return 'violet'
}

function compStatusLabel(status: string): string {
  if (status === 'PASS') {
    return '100.0% 合规'
  }
  if (status === 'FAIL') {
    return '成分超差 42210'
  }
  return '待确认 AI 预检'
}

function masterBadgeStatus(status: string): BadgeStatus {
  if (status === 'VALIDATED_ACTIVE') {
    return 'success'
  }
  if (status === 'DRAFT') {
    return 'warning'
  }
  return 'muted'
}

function masterStatusLabel(status: string): string {
  if (status === 'VALIDATED_ACTIVE') {
    return '已生效'
  }
  if (status === 'DRAFT') {
    return '待校验'
  }
  return status || '已归档'
}

onMounted(() => {
  void fetchSpuList()
})

defineExpose({
  openCreateDrawer,
  openEditDrawer,
  openErpDrawerForRow,
  editForm,
  editDrawerVisible,
  erpDrawerVisible,
  importDrawerVisible,
  isCsOnly,
})
</script>

<template>
  <section class="aj-page product-master-page" data-testid="product-master-view">
    <AjPageHeader
      title="商品主数据与标准规范中心"
      page-id="PAGE-004"
      :subtitle="headerSubtitle"
    >
      <template #meta>
        <StatusBadge
          v-if="authStore.maskCostPrice"
          status="warning"
          label="RULE-036：成本字段已物理脱敏"
          data-testid="pm-cost-masked-tag"
        />
      </template>

      <template #actions>
        <el-button
          v-perm="'product:spu:write'"
          size="small"
          plain
          :icon="Upload"
          data-testid="open-excel-import-btn"
          @click="importDrawerVisible = true"
        >
          批量导入 (.xlsx)
        </el-button>
        <el-button
          v-perm="'product:erp:sync'"
          size="small"
          plain
          :icon="Refresh"
          data-testid="open-erp-patrol-btn"
          @click="openErpDrawerForRow(undefined, 'patrol')"
        >
          ERP 双通道同步
        </el-button>
        <el-button
          v-if="canCollaborateCsQa"
          size="small"
          plain
          data-testid="goto-cs-qa-btn"
          @click="goToCsQaCollaboration()"
        >
          客服专业问答协同
        </el-button>
        <el-button
          v-perm="'product:spu:write'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="create-spu-btn"
          @click="openCreateDrawer"
        >
          新建商品 SPU
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert
      v-if="listError"
      type="error"
      show-icon
      :closable="false"
      :title="listError"
    />

    <!-- 非 KPI 工作台双栏布局：左侧主数据表 + 右侧选定款洗唛/OCR 速览 -->
    <div class="aj-grid-main-aside">
      <div class="aj-panel pm-main-panel">
        <div class="pm-toolbar">
          <AjSegmented
            :model-value="statusSegmentValue"
            :options="statusSegmentOptions"
            aria-label="商品主数据状态筛选"
            @update:model-value="handleStatusSegmentChange"
          />

          <div class="pm-filters">
            <el-input
              v-model="filters.keyword"
              clearable
              size="small"
              placeholder="搜索货号 (SPU) / 款名 / 标题"
              :prefix-icon="Search"
              style="width: 225px"
              data-testid="pm-keyword-input"
              @keyup.enter="handleSearch"
            />
            <el-select
              v-model="filters.erp_sync_status"
              clearable
              size="small"
              placeholder="ERP 状态"
              style="width: 124px"
              @change="handleSearch"
            >
              <el-option label="未同步" value="UNSYNCED" />
              <el-option label="待回执确认" value="PENDING_CONFIRM" />
              <el-option label="已同步" value="SYNCED" />
              <el-option label="差异异常" value="DIFF_ABNORMAL" />
            </el-select>
            <el-button size="small" type="primary" @click="handleSearch">查询</el-button>
            <el-button v-if="hasActiveFilters" size="small" plain @click="handleResetFilters">
              清空
            </el-button>
          </div>
        </div>

        <SmartBizTable
          :columns="tableColumns"
          :data="spuRows as unknown as Record<string, unknown>[]"
          row-key="spu_code"
          :loading="loadingList"
          :show-mask-notice="true"
          :has-active-filters="hasActiveFilters"
          empty-text="暂无商品主数据，请点击右上角【新建商品 SPU】或【批量导入 (.xlsx)】"
          @reset-filters="handleResetFilters"
          @row-click="handleTableRowClick"
        >
          <template #spuGarment="{ row }">
            <AjGarmentCell
              :title="String(row.spu_name || row.standard_title || row.spu_code)"
              :code="String(row.spu_code)"
              :subtitle="String(row.category_path || '')"
            />
          </template>

          <template #execStandard="{ row }">
            <div class="pm-std-cell">
              <span class="pm-std-code aj-num">{{ row.exec_standard || '-' }}</span>
              <span class="pm-std-sub">GB 18401 {{ row.safety_category }}类</span>
            </div>
          </template>

          <template #compCheck="{ value }">
            <StatusBadge
              :status="compBadgeStatus(String(value ?? ''))"
              :label="compStatusLabel(String(value ?? ''))"
            />
          </template>

          <template #costPrice="{ value }">
            <span class="aj-num pm-cost-val">
              {{ value !== null && value !== undefined && value !== '' ? `¥ ${value}` : '—' }}
            </span>
          </template>

          <template #erpStatus="{ row }">
            <div class="pm-erp-cell">
              <StatusBadge
                v-if="row.promotion_paused === true"
                status="danger"
                pulse
                label="已暂停推广 · CHK-055"
                data-testid="promotion-paused-tag"
              />
              <StatusBadge
                v-else
                :status="erpBadgeStatus(String(row.erp_sync_status ?? ''))"
                :label="erpStatusLabel(String(row.erp_sync_status ?? ''))"
              />
            </div>
          </template>

          <template #masterStatus="{ value }">
            <StatusBadge
              :status="masterBadgeStatus(String(value ?? ''))"
              :label="masterStatusLabel(String(value ?? ''))"
            />
          </template>

          <template #actions>
            <el-table-column label="操作" width="164" fixed="right">
              <template #default="{ row }">
                <div class="row-actions">
                  <el-button
                    size="small"
                    text
                    :icon="Edit"
                    :data-testid="`edit-spu-${row.spu_code}`"
                    @click.stop="openEditDrawer(row as SpuSummaryItem, 'basic')"
                  >
                    {{ canWriteSpu ? '编辑/校验' : '详情' }}
                  </el-button>
                  <el-button
                    v-perm="'product:erp:sync'"
                    size="small"
                    text
                    :data-testid="`erp-sync-${row.spu_code}`"
                    @click.stop="openErpDrawerForRow(row as SpuSummaryItem, 'single')"
                  >
                    ERP
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </template>
        </SmartBizTable>

        <div v-if="total > 0" class="pm-pagination">
          <el-pagination
            v-model:current-page="filters.page"
            v-model:page-size="filters.page_size"
            :page-sizes="[20, 50, 100]"
            :total="total"
            layout="total, sizes, prev, pager, next"
            @current-change="fetchSpuList"
            @size-change="handleSearch"
          />
        </div>
      </div>

      <!-- 右侧规范与洗唛 OCR 快捷检查面板（严格零成本字段泄漏） -->
      <aside class="aj-panel pm-aside-panel" data-testid="pm-compliance-inspector">
        <template v-if="selectedSummary">
          <div class="pm-aside__head">
            <h2 class="aj-section-title aj-num">
              {{ selectedSummary.spu_code }} 洗唛与吊牌 OCR 核验
            </h2>
            <span class="aj-section-sub">{{ selectedSummary.spu_name }}</span>
          </div>

          <div class="pm-aside__section">
            <div class="pm-aside__section-head">
              <span class="pm-aside__label">执行标准与洗唛合规</span>
              <StatusBadge
                :status="compBadgeStatus(selectedSummary.comp_check_status)"
                :label="compStatusLabel(selectedSummary.comp_check_status)"
              />
            </div>
            <div class="pm-aside__kv-list">
              <div class="pm-aside__kv">
                <span>执行标准</span>
                <strong class="aj-num">{{ selectedSummary.exec_standard || '-' }}</strong>
              </div>
              <div class="pm-aside__kv">
                <span>GB 18401 安全类别</span>
                <strong>{{ selectedSummary.safety_category }}类</strong>
              </div>
              <div class="pm-aside__kv">
                <span>品类路径</span>
                <strong>{{ selectedSummary.category_path || '-' }}</strong>
              </div>
              <div class="pm-aside__kv">
                <span>已建档 SKU 数</span>
                <strong class="aj-num">{{ selectedSummary.sku_count }} 个</strong>
              </div>
            </div>
          </div>

          <div class="pm-aside__ocr-box">
            <div class="pm-aside__ocr-head">
              <span class="pm-aside__label">AI 预检 · 实拍吊牌 OCR 比对</span>
              <StatusBadge status="violet" label="AI 预检" />
            </div>
            <p class="pm-aside__ocr-title">{{ selectedSummary.standard_title || selectedSummary.spu_name }}</p>
            <div class="pm-aside__ocr-pills">
              <StatusBadge
                :status="selectedSummary.std_check_status === 'PASS' ? 'success' : 'warning'"
                :label="
                  selectedSummary.std_check_status === 'PASS'
                    ? '标准号校验通过'
                    : '待完成标准号核验'
                "
              />
              <StatusBadge
                :status="selectedSummary.promotion_paused ? 'danger' : 'success'"
                :pulse="selectedSummary.promotion_paused"
                :label="
                  selectedSummary.promotion_paused
                    ? 'ERP 未对齐暂停推广 · CHK-055'
                    : '可正常推广上架'
                "
              />
            </div>
          </div>

          <div class="pm-aside__actions">
            <el-button
              v-perm="'product:erp:sync'"
              size="small"
              plain
              @click="openErpDrawerForRow(selectedSummary, 'single')"
            >
              同步至 ERP
            </el-button>
            <el-button
              size="small"
              type="primary"
              @click="openEditDrawer(selectedSummary, 'compliance')"
            >
              打开洗唛与 OCR 校验
            </el-button>
          </div>
        </template>
        <div v-else class="pm-aside__empty">
          选择左侧任意商品 SPU，可快速查看洗唛 100.0% 成分校验与实拍吊牌 OCR 比对摘要。
        </div>
      </aside>
    </div>

    <!-- SPU + SKU 创建/编辑 + 洗唛 OCR 校验抽屉 -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="
        editForm.spu_id
          ? `编辑商品主数据 · ${editForm.spu_code}`
          : '新建标准商品主数据 (API-009)'
      "
      size="860px"
      data-testid="spu-edit-drawer"
    >
      <el-skeleton :loading="loadingDetail" animated :rows="8">
        <div class="edit-drawer">
          <el-alert
            v-if="editFormError"
            type="error"
            show-icon
            :closable="false"
            :title="editFormError"
          />

          <el-alert
            v-if="editForm.promotion_paused"
            type="error"
            show-icon
            :closable="false"
            title="该款已因 ERP 未同步或信息不一致被自动置为【异常暂停推广/直播 (CHK-055)】"
            description="请完成 ERP 补录并在【ERP 同步】抽屉核对对齐，系统将自动解除暂停标记。"
          />

          <el-tabs v-model="editActiveTab">
            <!-- Step 1: 货号 SKU 与四级价格台账 -->
            <el-tab-pane label="① 货号 SKU 与四级价格台账" name="basic">
              <div class="tab-pane-body">
                <el-row :gutter="12">
                  <el-col :xs="24" :sm="8">
                    <div class="form-field">
                      <label class="form-label is-required">标准货号 (SPU)</label>
                      <el-input
                        v-model="editForm.spu_code"
                        size="small"
                        :disabled="
                          !canWriteSpu ||
                            editForm.spu_id !== null ||
                            editForm.master_status === 'VALIDATED_ACTIVE'
                        "
                        placeholder="如 SPU-2026AW-088"
                        data-testid="form-spu-code"
                        @input="markDirty"
                      />
                    </div>
                  </el-col>
                  <el-col :xs="24" :sm="8">
                    <div class="form-field">
                      <label class="form-label is-required">内部款名</label>
                      <el-input
                        v-model="editForm.spu_name"
                        size="small"
                        :disabled="!canWriteSpu"
                        placeholder="如 双面呢羊毛大衣"
                        @input="markDirty"
                      />
                    </div>
                  </el-col>
                  <el-col :xs="24" :sm="8">
                    <div class="form-field">
                      <label class="form-label is-required">品类路径</label>
                      <el-input
                        v-model="editForm.category_path"
                        size="small"
                        :disabled="!canWriteSpu"
                        placeholder="女装/大衣"
                        @input="markDirty"
                      />
                    </div>
                  </el-col>
                </el-row>

                <div class="form-field">
                  <label class="form-label">
                    标准商品标题（受控材质词与广告法防打假校验对象）
                  </label>
                  <el-input
                    v-model="editForm.standard_title"
                    size="small"
                    :disabled="!canWriteSpu"
                    placeholder="如 2026秋冬双面绵羊毛桑蚕丝长款大衣"
                    data-testid="form-standard-title"
                    @input="markDirty"
                  />
                </div>

                <el-row :gutter="12">
                  <el-col :xs="24" :sm="6">
                    <div class="form-field">
                      <label class="form-label">贴身属性 (GB 18401)</label>
                      <el-select
                        v-model="editForm.skin_contact_type"
                        size="small"
                        :disabled="!canWriteSpu"
                        @change="markDirty"
                      >
                        <el-option label="婴幼儿 (INFANT)" value="INFANT" />
                        <el-option label="直接接触皮肤 (DIRECT_SKIN)" value="DIRECT_SKIN" />
                        <el-option label="非直接接触 (NON_DIRECT)" value="NON_DIRECT" />
                      </el-select>
                    </div>
                  </el-col>
                  <el-col :xs="24" :sm="6">
                    <div class="form-field">
                      <label class="form-label">产地类型</label>
                      <el-select
                        v-model="editForm.origin_type"
                        size="small"
                        :disabled="!canWriteSpu"
                        @change="markDirty"
                      >
                        <el-option label="国产 (DOMESTIC)" value="DOMESTIC" />
                        <el-option label="进口 (IMPORTED)" value="IMPORTED" />
                      </el-select>
                    </div>
                  </el-col>
                  <el-col :xs="24" :sm="6">
                    <div class="form-field">
                      <label class="form-label">工艺复杂度</label>
                      <el-select
                        v-model="editForm.craft_complexity_tag"
                        size="small"
                        :disabled="!canWriteSpu"
                        @change="markDirty"
                      >
                        <el-option label="常规款 (REGULAR)" value="REGULAR" />
                        <el-option label="镂空蕾丝 (HOLLOW_LACE)" value="HOLLOW_LACE" />
                        <el-option label="透明薄纱 (SHEER_MESH)" value="SHEER_MESH" />
                        <el-option label="亮片反光 (SEQUIN_REFLECT)" value="SEQUIN_REFLECT" />
                        <el-option label="复杂毛领 (FUR_COMPLEX)" value="FUR_COMPLEX" />
                      </el-select>
                    </div>
                  </el-col>
                  <el-col :xs="24" :sm="6">
                    <div class="form-field">
                      <label class="form-label">默认承诺发货时效</label>
                      <el-select
                        v-model="editForm.default_ship_window"
                        size="small"
                        :disabled="!canWriteSpu"
                        @change="markDirty"
                      >
                        <el-option label="24小时" value="24H" />
                        <el-option label="48小时" value="48H" />
                        <el-option label="3天" value="3D" />
                        <el-option label="7天" value="7D" />
                      </el-select>
                    </div>
                  </el-col>
                </el-row>

                <!-- 一线纯客服角色隐藏主供应商 ID -->
                <el-row v-if="!isCsOnly" :gutter="12" data-testid="supplier-id-field">
                  <el-col :xs="24" :sm="8">
                    <div class="form-field">
                      <label class="form-label">主供应商 ID (primary_supplier_id)</label>
                      <el-input-number
                        v-model="editForm.primary_supplier_id"
                        size="small"
                        :min="1"
                        :disabled="!canWriteSpu"
                        controls-position="right"
                        style="width: 100%"
                        @change="markDirty"
                      />
                    </div>
                  </el-col>
                </el-row>

                <!-- SKU 明细与四级价格台账 -->
                <div class="sku-section">
                  <div class="sku-section__head">
                    <span class="sku-section__title">SKU 规格与四级价格台账</span>
                    <el-button
                      v-if="canWriteSpu"
                      size="small"
                      plain
                      :icon="Plus"
                      @click="addSkuRow"
                    >
                      新增 SKU
                    </el-button>
                  </div>

                  <div class="sku-table-wrap">
                    <table class="sku-table" data-testid="sku-price-table">
                      <thead>
                        <tr>
                          <th>SKU 编码</th>
                          <th>颜色 / SKC</th>
                          <th style="width: 66px">尺码</th>
                          <th>吊牌原价</th>
                          <th>日常售卖价</th>
                          <th v-if="!isCsOnly" data-testid="sku-promo-floor-col">大促底价</th>
                          <th>福利/直播特批价</th>
                          <th v-if="!authStore.maskCostPrice" data-testid="sku-cost-price-col">
                            采购成本价
                          </th>
                          <th v-if="canWriteSpu" style="width: 50px">删</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr v-for="(sku, idx) in editForm.skus" :key="idx">
                          <td>
                            <el-input
                              v-model="sku.sku_code"
                              size="small"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td>
                            <div class="color-skc-cell">
                              <el-input
                                v-model="sku.color_name"
                                size="small"
                                placeholder="颜色"
                                :disabled="!canWriteSpu"
                                @input="markDirty"
                              />
                              <el-input
                                v-model="sku.skc_color_code"
                                size="small"
                                placeholder="SKC"
                                :disabled="!canWriteSpu"
                                @input="markDirty"
                              />
                            </div>
                          </td>
                          <td>
                            <el-input
                              v-model="sku.size_code"
                              size="small"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td>
                            <el-input
                              v-model="sku.tag_orig_price"
                              size="small"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td>
                            <el-input
                              v-model="sku.daily_sell_price"
                              size="small"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td v-if="!isCsOnly">
                            <el-input
                              v-model="sku.promo_floor_price"
                              size="small"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td>
                            <el-input
                              v-model="sku.welfare_price"
                              size="small"
                              placeholder="可选"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td v-if="!authStore.maskCostPrice">
                            <el-input
                              v-model="sku.unit_cost_price"
                              size="small"
                              placeholder="仅授权可见"
                              data-testid="sku-cost-price-input"
                              :disabled="!canWriteSpu"
                              @input="markDirty"
                            />
                          </td>
                          <td v-if="canWriteSpu">
                            <el-button
                              size="small"
                              type="danger"
                              text
                              :icon="Delete"
                              :disabled="editForm.skus.length <= 1"
                              @click="removeSkuRow(idx)"
                            />
                          </td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <div class="form-field">
                  <label class="form-label is-required">标准尺码表 JSON (size_table_json)</label>
                  <el-input
                    v-model="editForm.size_table_text"
                    type="textarea"
                    :rows="3"
                    size="small"
                    :disabled="!canWriteSpu"
                    @input="markDirty"
                  />
                </div>
              </div>
            </el-tab-pane>

            <!-- Step 2: 分部位洗唛编辑器 + 吊牌 OCR 合规校验 -->
            <el-tab-pane label="② 洗唛成分与执行标准 OCR 校验" name="compliance">
              <div class="tab-pane-body">
                <FabricCompositionEditor
                  v-model="editForm.fabric_composition_json"
                  :readonly="!canWriteSpu && !canRunCompliance"
                  @update:model-value="markDirty"
                />

                <ComplianceOcrPanel
                  :spu-code="editForm.spu_code"
                  :exec-standard="editForm.exec_standard"
                  :safety-category="editForm.safety_category"
                  :skin-contact-type="editForm.skin_contact_type"
                  :origin-type="editForm.origin_type"
                  :qc-report-url="editForm.qc_report_url"
                  :customs-decl-url="editForm.customs_decl_url"
                  :hangtag-img-url="editForm.hangtag_img_url"
                  :standard-title="editForm.standard_title"
                  :fabric-composition="editForm.fabric_composition_json"
                  :version="editForm.version"
                  :readonly="!canWriteSpu && !canRunCompliance"
                  :can-run-compliance="canRunCompliance"
                  @update:exec-standard="
                    (val: string) => {
                      editForm.exec_standard = val
                      markDirty()
                    }
                  "
                  @update:safety-category="
                    (val: SafetyCategory) => {
                      editForm.safety_category = val
                      markDirty()
                    }
                  "
                  @update:qc-report-url="
                    (val: string) => {
                      editForm.qc_report_url = val
                      markDirty()
                    }
                  "
                  @update:customs-decl-url="
                    (val: string) => {
                      editForm.customs_decl_url = val
                      markDirty()
                    }
                  "
                  @update:hangtag-img-url="
                    (val: string) => {
                      editForm.hangtag_img_url = val
                      markDirty()
                    }
                  "
                  @apply-title-suggestion="handleApplySuggestedTitle"
                  @validated="handleComplianceValidated"
                />
              </div>
            </el-tab-pane>

            <!-- Step 3: ERP 同步状态快捷入口 -->
            <el-tab-pane label="③ ERP 同步与暂停推广状态" name="erp">
              <div class="tab-pane-body">
                <div class="erp-quick-card">
                  <div class="erp-quick-row">
                    <span>当前主数据状态</span>
                    <StatusBadge
                      :status="masterBadgeStatus(editForm.master_status)"
                      :label="editForm.master_status"
                    />
                  </div>
                  <div class="erp-quick-row">
                    <span>ERP 同步状态</span>
                    <StatusBadge
                      :status="erpBadgeStatus(editForm.erp_sync_status)"
                      :label="erpStatusLabel(editForm.erp_sync_status)"
                    />
                  </div>
                  <div class="erp-quick-row">
                    <span>ERP 商品编码</span>
                    <code class="aj-mono">{{ editForm.erp_spu_code || '尚未同步' }}</code>
                  </div>
                  <div class="erp-quick-row">
                    <span>推广准入标记</span>
                    <StatusBadge
                      :status="editForm.promotion_paused ? 'danger' : 'success'"
                      :pulse="editForm.promotion_paused"
                      :label="
                        editForm.promotion_paused ? '异常暂停推广/直播 (CHK-055)' : '正常可推广'
                      "
                    />
                  </div>
                  <div v-if="canSyncErp" class="erp-quick-card__btn">
                    <el-button
                      type="primary"
                      size="small"
                      :disabled="!editForm.spu_code"
                      @click="
                        openErpDrawerForRow(
                          {
                            spu_code: editForm.spu_code,
                            spu_name: editForm.spu_name,
                            master_status: editForm.master_status,
                            erp_spu_code: editForm.erp_spu_code,
                            erp_sync_status: editForm.erp_sync_status,
                            promotion_paused: editForm.promotion_paused,
                          } as SpuSummaryItem,
                          'single',
                        )
                      "
                    >
                      打开 ERP 双通道同步与回执抽屉
                    </el-button>
                  </div>
                </div>
              </div>
            </el-tab-pane>
          </el-tabs>
        </div>
      </el-skeleton>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="editDrawerVisible = false">关闭</el-button>
          <el-button
            v-if="canWriteSpu"
            type="primary"
            :loading="savingSpu"
            data-testid="save-spu-btn"
            @click="handleSaveSpu"
          >
            保存并校验商品主数据 (API-009)
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- Excel 批量导入错误行精确定位抽屉（内置标准模板下载） -->
    <ExcelImportDrawer
      v-model="importDrawerVisible"
      title="商品主数据 Excel 批量导入（API-009）"
      :template-columns="importTemplateColumns"
      template-filename="spu-master-import-template.csv"
      :upload-handler="handleExcelImportUpload"
    />

    <!-- ERP 双通道同步与巡检抽屉 -->
    <ErpSyncDrawer
      v-model="erpDrawerVisible"
      :spu-code="erpTarget.spuCode"
      :spu-name="erpTarget.spuName"
      :master-status="erpTarget.masterStatus"
      :erp-spu-code="erpTarget.erpSpuCode"
      :erp-sync-status="erpTarget.erpSyncStatus"
      :promotion-paused="erpTarget.promotionPaused"
      :initial-tab="erpDrawerInitialTab"
      @synced="handleErpSynced"
    />
  </section>
</template>

<style scoped>
.pm-main-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.pm-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.pm-filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pm-std-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pm-std-code {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.pm-std-sub {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.pm-cost-val {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.pm-erp-cell {
  display: flex;
  justify-content: center;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 2px;
}

.pm-pagination {
  margin-top: 6px;
  display: flex;
  justify-content: flex-end;
}

/* 右侧洗唛与 OCR 速览面板 */
.pm-aside-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
  align-self: start;
}

.pm-aside__head {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.pm-aside__section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pm-aside__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.pm-aside__label {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.pm-aside__kv-list {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: 12px;
  overflow: hidden;
}

.pm-aside__kv {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
  background-color: var(--aj-surface, #ffffff);
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.pm-aside__kv:last-child {
  border-bottom: none;
}

.pm-aside__kv strong {
  color: var(--aj-ink, #1f1f1f);
  font-weight: 500;
}

.pm-aside__ocr-box {
  padding: 14px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.pm-aside__ocr-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.pm-aside__ocr-title {
  margin: 0;
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
  line-height: 1.5;
}

.pm-aside__ocr-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pm-aside__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid var(--aj-line, #e6e3de);
}

.pm-aside__empty {
  padding: 28px 14px;
  text-align: center;
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
}

/* 抽屉表单 */
.edit-drawer {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.tab-pane-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-top: 4px;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.form-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.sku-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.sku-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sku-section__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.sku-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: 10px;
}

.sku-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.sku-table th {
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  padding: 9px 8px;
  text-align: left;
  font-weight: 500;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  white-space: nowrap;
}

.sku-table td {
  padding: 7px 6px;
  border-bottom: 1px solid var(--aj-grid, #efede9);
  vertical-align: top;
}

.color-skc-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 110px;
}

.erp-quick-card {
  padding: 16px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
}

.erp-quick-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.erp-quick-card__btn {
  margin-top: 4px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
