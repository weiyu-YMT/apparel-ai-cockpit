<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { ArrowDown, Delete, Filter, Plus, Refresh, Search, Upload } from '@element-plus/icons-vue'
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
  normalizeFabricParts,
  type FabricPartComposition,
} from '@/utils/apparelStandards'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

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
  updated_at: string
  skus: EditableSkuRow[]
}

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const isCsOnly = computed<boolean>(() => isCsOnlyRoles(authStore.roles))
const canWriteSpu = computed<boolean>(() => authStore.hasPerm('product:spu:write'))
const canRunCompliance = computed<boolean>(() => authStore.hasPerm('product:spu:compliance'))
const canSyncErp = computed<boolean>(() => authStore.hasPerm('product:erp:sync'))
const canCollaborateCsQa = computed<boolean>(() =>
  authStore.hasPerm(['cs:assistant:use', 'cs:script:approve']),
)
const hasBatchActions = computed<boolean>(
  () => canWriteSpu.value || canSyncErp.value || canCollaborateCsQa.value,
)

function goToCsQaCollaboration(spuCode?: string): void {
  void goToFlow('/cs/assistant', {
    mode: 'qa',
    spu_code: spuCode?.trim() || undefined,
  })
}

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
    return '统一管理款式尺码、价格台账、分部位洗唛 100.0% 成分核验与 ERP 同步'
  }
  return `共 ${total.value} 款主档 · ${pendingCompCount.value} 款待核验洗唛 · ${pausedCount.value} 款暂停推广`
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
  { value: 'DRAFT', label: '待核验', count: draftCount.value },
  { value: 'PAUSED', label: '暂停推广', count: pausedCount.value },
])

const drawerTabOptions: AjSegmentedOption[] = [
  { value: 'basic', label: '基础尺码', testId: 'drawer-tab-basic' },
  { value: 'compliance', label: '洗唛 OCR', testId: 'drawer-tab-compliance' },
  { value: 'erp', label: 'ERP 同步', testId: 'drawer-tab-erp' },
]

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

function handleTableRowClick(row: Record<string, unknown>): void {
  const code = typeof row.spu_code === 'string' ? row.spu_code : ''
  if (code) {
    selectedRowCode.value = code
    void openEditDrawer(row as unknown as SpuSummaryItem, 'basic')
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

// 全宽 5~6 列舒展主表（总宽 <= 930px，1440px 视口零横向裁切；unit_cost_price 按 RULE-036 物理裁剪）
const tableColumns = computed<SmartBizTableColumn[]>(() => [
  { prop: 'spu_code', label: '款式', minWidth: 184, slotName: 'spuGarment' },
  { prop: 'exec_standard', label: '执行标准与规格', minWidth: 152, slotName: 'execStandard' },
  {
    prop: 'unit_cost_price',
    label: '采购成本价',
    width: 104,
    align: 'right',
    sensitiveCost: true,
    slotName: 'costPrice',
  },
  {
    prop: 'comp_check_status',
    label: '洗唛成分',
    width: 112,
    align: 'center',
    slotName: 'compCheck',
  },
  {
    prop: 'erp_sync_status',
    label: 'ERP 状态',
    width: 110,
    align: 'center',
    slotName: 'erpStatus',
  },
])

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
    updated_at: '',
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
  const normalizedParts = normalizeFabricParts(detail.fabric_composition_json)
  editForm.fabric_composition_json =
    normalizedParts.length > 0
      ? normalizedParts
      : [{ part: '面料', fibers: [{ name: '', pct: 100 }] }]
  editForm.size_table_text = JSON.stringify(detail.size_table_json ?? {}, null, 2)
  editForm.primary_supplier_id = detail.primary_supplier_id
  editForm.default_ship_window = detail.default_ship_window
  editForm.master_status = detail.master_status
  editForm.erp_spu_code = detail.erp_spu_code
  editForm.erp_sync_status = detail.erp_sync_status
  editForm.promotion_paused = detail.promotion_paused
  editForm.updated_at = detail.updated_at ?? ''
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
    listError.value = err instanceof Error ? err.message : '加载商品主档列表失败'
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
  initialTab: 'basic' | 'compliance' | 'erp' = 'basic',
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
    editFormError.value = err instanceof Error ? err.message : '读取商品主档详情失败'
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

async function handleSaveSpu(goVisualAfterSave = false): Promise<void> {
  editFormError.value = ''
  let parsedSizeTable: Record<string, unknown> = {}
  try {
    const parsed: unknown = JSON.parse(editForm.size_table_text || '{}')
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      parsedSizeTable = parsed as Record<string, unknown>
    } else {
      throw new Error('尺码表必须为对象结构')
    }
  } catch {
    editFormError.value = '尺码表格式不正确，请检查后重试'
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
        ElMessage.success(`并发冲突已合并保存（v${resolved.version}）`)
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
        `主档保存成功，已同步通知 ${res.affected_listing_count} 条下游渠道上架草稿重新质检`,
      )
    } else {
      ElMessage.success(`商品主档 ${res.spu_code} 保存成功`)
    }
    void fetchSpuList()

    if (goVisualAfterSave && res.spu_code) {
      editDrawerVisible.value = false
      await goToFlow('/visual/packages', { spu: res.spu_code })
    }
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      editFormError.value = err.message
    } else if (err instanceof Error) {
      editFormError.value = err.message
    } else {
      editFormError.value = '保存商品主档失败'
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
      ? '吊牌识别已切换为人工核对清单，请逐项勾选确认'
      : `洗唛合规核验完成：${masterStatusLabel(result.master_status)}`,
  )
  void fetchSpuList()
}

function handleApplySuggestedTitle(title: string): void {
  editForm.standard_title = title
  markDirty()
  ElMessage.success('已替换为合规推荐标题，请保存主档')
}

async function handleExcelImportUpload(file: File): Promise<ExcelImportOutcome> {
  const res = await batchImportSpusExcel(file)
  if (res.errors.length === 0) {
    void fetchSpuList()
  }
  return {
    successSummary: `成功导入 ${res.imported_spu_count} 款商品、${res.imported_sku_count} 条规格（${res.spu_codes.join(', ')}）`,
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
    return '成分待修正'
  }
  return '待核验'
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
    return '待核验'
  }
  return '已归档'
}

onMounted(async () => {
  const query = readFlowQuery()
  const inboundSpu = query.spu || query.spu_code || query.keyword || ''
  if (inboundSpu) {
    filters.keyword = inboundSpu
  }
  await fetchSpuList()
  if (inboundSpu) {
    const matched = spuRows.value.find(
      (r) => r.spu_code.toUpperCase() === inboundSpu.toUpperCase(),
    )
    if (matched) {
      const targetTab =
        query.tab === 'compliance' || matched.comp_check_status !== 'PASS'
          ? 'compliance'
          : 'basic'
      await openEditDrawer(matched, targetTab)
    }
  }
})

defineExpose({
  openCreateDrawer,
  openEditDrawer,
  openErpDrawerForRow,
  editForm,
  editDrawerVisible,
  editActiveTab,
  erpDrawerVisible,
  importDrawerVisible,
  isCsOnly,
})
</script>

<template>
  <section class="aj-page product-master-page" data-testid="product-master-view">
    <AjPageHeader title="商品主档" :subtitle="headerSubtitle">
      <template #meta>
        <StatusBadge
          v-if="authStore.maskCostPrice"
          status="warning"
          label="成本字段已按权限隐藏"
          data-testid="pm-cost-masked-tag"
        />
      </template>

      <template #actions>
        <el-popover
          v-if="hasBatchActions"
          placement="bottom-end"
          :width="220"
          trigger="click"
          :teleported="false"
        >
          <template #reference>
            <el-button plain data-testid="pm-batch-sync-btn">
              批量与同步
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="batch-menu">
            <button
              v-perm="'product:spu:write'"
              type="button"
              class="batch-menu__item"
              data-testid="open-excel-import-btn"
              @click="importDrawerVisible = true"
            >
              <el-icon><Upload /></el-icon>
              <span>批量导入 (.xlsx)</span>
            </button>
            <button
              v-perm="'product:erp:sync'"
              type="button"
              class="batch-menu__item"
              data-testid="open-erp-patrol-btn"
              @click="openErpDrawerForRow(undefined, 'patrol')"
            >
              <el-icon><Refresh /></el-icon>
              <span>ERP 双通道同步</span>
            </button>
            <button
              v-if="canCollaborateCsQa"
              type="button"
              class="batch-menu__item"
              data-testid="goto-cs-qa-btn"
              @click="goToCsQaCollaboration()"
            >
              <span>客服问答协同 →</span>
            </button>
          </div>
        </el-popover>

        <el-button
          v-perm="'product:spu:write'"
          type="primary"
          :icon="Plus"
          data-testid="create-spu-btn"
          @click="openCreateDrawer"
        >
          新建商品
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

    <!-- 100% 全宽商品主档画布（移除常驻右侧 35% 洗唛栏，按需滑出三页签抽屉） -->
    <div class="aj-panel pm-main-panel">
      <div class="aj-toolbar-inline">
        <AjSegmented
          :model-value="statusSegmentValue"
          :options="statusSegmentOptions"
          aria-label="商品主档状态筛选"
          @update:model-value="handleStatusSegmentChange"
        />

        <div class="pm-filters">
          <el-input
            v-model="filters.keyword"
            clearable
            placeholder="搜索款号 / 款名 / 标题"
            :prefix-icon="Search"
            style="width: 240px"
            data-testid="pm-keyword-input"
            @keyup.enter="handleSearch"
            @clear="handleSearch"
          />

          <el-popover
            placement="bottom-end"
            :width="280"
            trigger="click"
            :teleported="false"
          >
            <template #reference>
              <el-button plain data-testid="pm-filter-popover-btn">
                <el-icon><Filter /></el-icon>
                <span>筛选{{ filters.erp_sync_status ? ' · 1' : '' }}</span>
                <el-icon class="el-icon--right"><ArrowDown /></el-icon>
              </el-button>
            </template>
            <div class="filter-popover">
              <div class="form-field">
                <label class="form-label">ERP 同步状态</label>
                <el-select
                  v-model="filters.erp_sync_status"
                  clearable
                  placeholder="全部 ERP 状态"
                  style="width: 100%"
                  @change="handleSearch"
                >
                  <el-option label="未同步" value="UNSYNCED" />
                  <el-option label="待确认回执" value="PENDING_CONFIRM" />
                  <el-option label="已同步" value="SYNCED" />
                  <el-option label="差异异常" value="DIFF_ABNORMAL" />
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
        :data="spuRows as unknown as Record<string, unknown>[]"
        row-key="spu_code"
        :loading="loadingList"
        :show-mask-notice="true"
        :has-active-filters="hasActiveFilters"
        empty-text="暂无商品主档，请点击右上角「新建商品」或通过「批量与同步」导入"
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
            <span class="pm-std-code aj-num">{{ row.exec_standard || '—' }}</span>
            <span class="pm-std-sub aj-num">
              GB 18401 {{ row.safety_category }}类 · {{ row.sku_count }} 个规格
            </span>
          </div>
        </template>

        <template #costPrice="{ value }">
          <span class="aj-num pm-cost-val">
            {{ value !== null && value !== undefined && value !== '' ? `¥ ${value}` : '—' }}
          </span>
        </template>

        <template #compCheck="{ row, value }">
          <button
            type="button"
            class="pill-trigger"
            :data-testid="`verify-washcare-${row.spu_code}`"
            @click.stop="openEditDrawer(row as unknown as SpuSummaryItem, 'compliance')"
          >
            <StatusBadge
              :status="compBadgeStatus(String(value ?? ''))"
              :label="compStatusLabel(String(value ?? ''))"
            />
          </button>
        </template>

        <template #erpStatus="{ row }">
          <div class="pm-erp-cell">
            <StatusBadge
              v-if="row.promotion_paused === true"
              status="danger"
              pulse
              label="已暂停推广"
              data-testid="promotion-paused-tag"
            />
            <StatusBadge
              v-else-if="row.master_status === 'DRAFT'"
              status="warning"
              label="待核验生效"
            />
            <StatusBadge
              v-else
              :status="erpBadgeStatus(String(row.erp_sync_status ?? ''))"
              :label="erpStatusLabel(String(row.erp_sync_status ?? ''))"
            />
          </div>
        </template>

        <template #actions>
          <el-table-column
            label="流转与操作"
            width="268"
            fixed="right"
            align="right"
            class-name="pm-actions-col"
            :show-overflow-tooltip="false"
          >
            <template #default="{ row }">
              <div class="row-actions">
                <button
                  type="button"
                  class="aj-flow-link aj-flow-link--accent"
                  :data-testid="`flow-to-visual-${row.spu_code}`"
                  @click.stop="goToFlow('/visual/packages', { spu: String(row.spu_code) })"
                >
                  去配视觉 →
                </button>
                <button
                  type="button"
                  class="aj-flow-link"
                  :data-testid="`flow-to-live-${row.spu_code}`"
                  @click.stop="goToFlow('/live-schedules', { spu: String(row.spu_code) })"
                >
                  排直播 →
                </button>
                <el-button
                  text
                  :data-testid="`edit-spu-${row.spu_code}`"
                  @click.stop="
                    openEditDrawer(
                      row as SpuSummaryItem,
                      row.comp_check_status !== 'PASS' ? 'compliance' : 'basic',
                    )
                  "
                >
                  {{ row.comp_check_status !== 'PASS' ? '核验洗唛' : canWriteSpu ? '编辑' : '详情' }}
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

    <!-- 三页签轻抽屉：[基础尺码 | 洗唛 OCR | ERP 同步] -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="
        editForm.spu_id
          ? `${editForm.spu_name || '编辑商品'} · ${editForm.spu_code}`
          : '新建商品主档'
      "
      size="840px"
      data-testid="spu-edit-drawer"
    >
      <el-skeleton :loading="loadingDetail" animated :rows="8">
        <div class="edit-drawer">
          <div class="edit-drawer__nav">
            <AjSegmented
              :model-value="editActiveTab"
              :options="drawerTabOptions"
              tone="dark"
              aria-label="商品主档编辑页签"
              @update:model-value="(val) => (editActiveTab = val as 'basic' | 'compliance' | 'erp')"
            />
            <span v-if="editForm.updated_at" class="edit-drawer__time aj-num">
              最近更新 {{ formatHumanTime(editForm.updated_at) }}
            </span>
          </div>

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
            title="该款式因 ERP 资料尚未对齐，当前已暂停推广与直播排期"
            description="请切换至「ERP 同步」页签核对并同步一致后自动解除限制。"
          />

          <!-- 页签 1：基础尺码与四级价格台账 -->
          <div v-if="editActiveTab === 'basic'" class="tab-pane-body">
            <el-row :gutter="16">
              <el-col :xs="24" :sm="8">
                <div class="form-field">
                  <label class="form-label is-required">标准货号</label>
                  <el-input
                    v-model="editForm.spu_code"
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
                  <label class="form-label is-required">款式名称</label>
                  <el-input
                    v-model="editForm.spu_name"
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
                    :disabled="!canWriteSpu"
                    placeholder="女装/大衣"
                    @input="markDirty"
                  />
                </div>
              </el-col>
            </el-row>

            <div class="form-field">
              <label class="form-label">标准商品标题（自动核验材质词与合规用语）</label>
              <el-input
                v-model="editForm.standard_title"
                :disabled="!canWriteSpu"
                placeholder="如 2026秋冬双面绵羊毛桑蚕丝长款大衣"
                data-testid="form-standard-title"
                @input="markDirty"
              />
            </div>

            <el-row :gutter="16">
              <el-col :xs="24" :sm="6">
                <div class="form-field">
                  <label class="form-label">贴身属性</label>
                  <el-select
                    v-model="editForm.skin_contact_type"
                    :disabled="!canWriteSpu"
                    @change="markDirty"
                  >
                    <el-option label="婴幼儿服饰" value="INFANT" />
                    <el-option label="直接接触皮肤" value="DIRECT_SKIN" />
                    <el-option label="非直接接触皮肤" value="NON_DIRECT" />
                  </el-select>
                </div>
              </el-col>
              <el-col :xs="24" :sm="6">
                <div class="form-field">
                  <label class="form-label">产地类型</label>
                  <el-select
                    v-model="editForm.origin_type"
                    :disabled="!canWriteSpu"
                    @change="markDirty"
                  >
                    <el-option label="国产" value="DOMESTIC" />
                    <el-option label="进口" value="IMPORTED" />
                  </el-select>
                </div>
              </el-col>
              <el-col :xs="24" :sm="6">
                <div class="form-field">
                  <label class="form-label">工艺特征</label>
                  <el-select
                    v-model="editForm.craft_complexity_tag"
                    :disabled="!canWriteSpu"
                    @change="markDirty"
                  >
                    <el-option label="常规面料" value="REGULAR" />
                    <el-option label="镂空蕾丝" value="HOLLOW_LACE" />
                    <el-option label="透明薄纱" value="SHEER_MESH" />
                    <el-option label="亮片反光" value="SEQUIN_REFLECT" />
                    <el-option label="复杂毛领" value="FUR_COMPLEX" />
                  </el-select>
                </div>
              </el-col>
              <el-col :xs="24" :sm="6">
                <div class="form-field">
                  <label class="form-label">承诺发货时效</label>
                  <el-select
                    v-model="editForm.default_ship_window"
                    :disabled="!canWriteSpu"
                    @change="markDirty"
                  >
                    <el-option label="24 小时" value="24H" />
                    <el-option label="48 小时" value="48H" />
                    <el-option label="3 天" value="3D" />
                    <el-option label="7 天" value="7D" />
                  </el-select>
                </div>
              </el-col>
            </el-row>

            <el-row v-if="!isCsOnly" :gutter="16" data-testid="supplier-id-field">
              <el-col :xs="24" :sm="8">
                <div class="form-field">
                  <label class="form-label">主合作供应商编号</label>
                  <el-input-number
                    v-model="editForm.primary_supplier_id"
                    :min="1"
                    :disabled="!canWriteSpu"
                    controls-position="right"
                    style="width: 100%"
                    @change="markDirty"
                  />
                </div>
              </el-col>
            </el-row>

            <div class="sku-section">
              <div class="sku-section__head">
                <span class="sku-section__title">规格明细与四级价格台账</span>
                <el-button v-if="canWriteSpu" plain :icon="Plus" @click="addSkuRow">
                  新增规格
                </el-button>
              </div>

              <div class="sku-table-wrap">
                <table class="sku-table" data-testid="sku-price-table">
                  <thead>
                    <tr>
                      <th>SKU 编码</th>
                      <th>颜色 / 色号</th>
                      <th style="width: 72px">尺码</th>
                      <th>吊牌原价</th>
                      <th>日常售价</th>
                      <th v-if="!isCsOnly" data-testid="sku-promo-floor-col">大促底价</th>
                      <th>福利特批价</th>
                      <th v-if="!authStore.maskCostPrice" data-testid="sku-cost-price-col">
                        采购成本价
                      </th>
                      <th v-if="canWriteSpu" style="width: 52px">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="(sku, idx) in editForm.skus" :key="idx">
                      <td>
                        <el-input
                          v-model="sku.sku_code"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td>
                        <div class="color-skc-cell">
                          <el-input
                            v-model="sku.color_name"
                            placeholder="颜色"
                            :disabled="!canWriteSpu"
                            @input="markDirty"
                          />
                          <el-input
                            v-model="sku.skc_color_code"
                            placeholder="色号"
                            :disabled="!canWriteSpu"
                            @input="markDirty"
                          />
                        </div>
                      </td>
                      <td>
                        <el-input
                          v-model="sku.size_code"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td>
                        <el-input
                          v-model="sku.tag_orig_price"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td>
                        <el-input
                          v-model="sku.daily_sell_price"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td v-if="!isCsOnly">
                        <el-input
                          v-model="sku.promo_floor_price"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td>
                        <el-input
                          v-model="sku.welfare_price"
                          placeholder="可选"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td v-if="!authStore.maskCostPrice">
                        <el-input
                          v-model="sku.unit_cost_price"
                          placeholder="仅授权可见"
                          data-testid="sku-cost-price-input"
                          :disabled="!canWriteSpu"
                          @input="markDirty"
                        />
                      </td>
                      <td v-if="canWriteSpu">
                        <el-button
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
              <label class="form-label is-required">标准尺码部位测量表</label>
              <el-input
                v-model="editForm.size_table_text"
                type="textarea"
                :rows="3"
                :disabled="!canWriteSpu"
                @input="markDirty"
              />
            </div>
          </div>

          <!-- 页签 2：洗唛 OCR 与执行标准核验 -->
          <div v-else-if="editActiveTab === 'compliance'" class="tab-pane-body">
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

          <!-- 页签 3：ERP 同步 -->
          <div v-else class="tab-pane-body">
            <div class="erp-quick-card">
              <div class="erp-quick-row">
                <span>当前主档状态</span>
                <StatusBadge
                  :status="masterBadgeStatus(editForm.master_status)"
                  :label="masterStatusLabel(editForm.master_status)"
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
                <span>推广与排期准入</span>
                <StatusBadge
                  :status="editForm.promotion_paused ? 'danger' : 'success'"
                  :pulse="editForm.promotion_paused"
                  :label="editForm.promotion_paused ? '已暂停推广' : '正常可推广'"
                />
              </div>
              <div v-if="canSyncErp" class="erp-quick-card__btn">
                <el-button
                  type="primary"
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
                  打开 ERP 同步与回执面板
                </el-button>
              </div>
            </div>
          </div>
        </div>
      </el-skeleton>

      <template #footer>
        <div class="drawer-footer">
          <div class="drawer-footer__flows">
            <button
              v-if="editForm.spu_code"
              type="button"
              class="aj-flow-link"
              data-testid="drawer-flow-live"
              @click="goToFlow('/live-schedules', { spu: editForm.spu_code })"
            >
              排直播 →
            </button>
          </div>
          <div class="drawer-footer__btns">
            <el-button @click="editDrawerVisible = false">关闭</el-button>
            <el-button
              v-if="canWriteSpu"
              plain
              :loading="savingSpu"
              data-testid="save-spu-btn"
              @click="handleSaveSpu(false)"
            >
              保存主档
            </el-button>
            <el-button
              v-if="canWriteSpu"
              type="primary"
              :loading="savingSpu"
              data-testid="save-and-go-visual-btn"
              @click="handleSaveSpu(true)"
            >
              保存并去配视觉 →
            </el-button>
          </div>
        </div>
      </template>
    </el-drawer>

    <ExcelImportDrawer
      v-model="importDrawerVisible"
      title="商品主档 Excel 批量导入"
      :template-columns="importTemplateColumns"
      template-filename="spu-master-import-template.csv"
      :upload-handler="handleExcelImportUpload"
    />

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
  gap: 20px;
}

.pm-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.batch-menu {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.batch-menu__item {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border: none;
  border-radius: var(--aj-r-md, 10px);
  background: transparent;
  color: var(--aj-ink, #1f1f1f);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-body, 14px);
  font-weight: 400;
  text-align: left;
  cursor: pointer;
  transition: background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.batch-menu__item:hover {
  background-color: var(--aj-surface-sunken, #f6f5f2);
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

.pm-std-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.pm-std-code {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 400;
  color: var(--aj-ink, #1f1f1f);
}

.pm-std-sub {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.pm-cost-val {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.pill-trigger {
  padding: 0;
  border: none;
  background: transparent;
  cursor: pointer;
}

.pm-erp-cell {
  display: flex;
  justify-content: center;
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  white-space: nowrap;
}

.row-actions :deep(.el-button.is-text) {
  padding: 4px 8px;
  min-height: 28px;
}

:deep(.pm-actions-col .cell) {
  overflow: visible;
  text-overflow: clip;
}

.pm-pagination {
  margin-top: 4px;
  display: flex;
  justify-content: flex-end;
}

/* 三页签抽屉 */
.edit-drawer {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.edit-drawer__nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.edit-drawer__time {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.tab-pane-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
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

.sku-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sku-section__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.sku-section__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.sku-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: var(--aj-r-md, 10px);
}

.sku-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--aj-fs-caption, 12px);
}

.sku-table th {
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  padding: 10px 8px;
  text-align: left;
  font-weight: 500;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  white-space: nowrap;
}

.sku-table td {
  padding: 8px;
  border-bottom: 1px solid var(--aj-grid, #efede9);
  vertical-align: top;
}

.color-skc-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 118px;
}

.erp-quick-card {
  padding: 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 14px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-2, #5f5a53);
}

.erp-quick-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.erp-quick-card__btn {
  margin-top: 6px;
}

.drawer-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.drawer-footer__flows,
.drawer-footer__btns {
  display: flex;
  align-items: center;
  gap: 10px;
}
</style>
