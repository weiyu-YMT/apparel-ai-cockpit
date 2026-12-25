<script setup lang="ts">
import { computed, getCurrentInstance, onMounted, reactive, ref } from 'vue'
import {
  Delete,
  Edit,
  Plus,
  Refresh,
  Search,
  Upload,
} from '@element-plus/icons-vue'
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
import ComplianceOcrPanel from '@/components/ComplianceOcrPanel.vue'
import ErpSyncDrawer from '@/components/ErpSyncDrawer.vue'
import ExcelImportDrawer, {
  type ExcelImportOutcome,
} from '@/components/ExcelImportDrawer.vue'
import FabricCompositionEditor from '@/components/FabricCompositionEditor.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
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
    | { $router?: { push: (loc: { path: string; query?: Record<string, string> }) => Promise<unknown> } }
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

// 主表格列定义（unit_cost_price 会被 SmartBizTable 按 RULE-036 自动物理裁剪）
const tableColumns = computed<SmartBizTableColumn[]>(() => [
  { prop: 'spu_code', label: '标准货号 (SPU)', width: 155, fixed: 'left' },
  { prop: 'spu_name', label: '内部款名', minWidth: 140 },
  { prop: 'standard_title', label: '标准商品标题', minWidth: 200 },
  { prop: 'category_path', label: '品类路径', width: 140 },
  { prop: 'exec_standard', label: '执行标准', width: 145 },
  { prop: 'safety_category', label: '安全类别', width: 88, align: 'center' },
  { prop: 'comp_check_status', label: '洗唛合规', width: 98, align: 'center', slotName: 'compCheck' },
  { prop: 'sku_count', label: 'SKU 数', width: 82, align: 'right' },
  { prop: 'unit_cost_price', label: '采购成本价 (元)', width: 130, align: 'right', sensitiveCost: true },
  { prop: 'erp_sync_status', label: 'ERP 状态', width: 118, align: 'center', slotName: 'erpStatus' },
  { prop: 'promotion_paused', label: '推广准入', width: 136, align: 'center', slotName: 'promoPaused' },
  { prop: 'master_status', label: '主数据状态', width: 118, align: 'center', slotName: 'masterStatus' },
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
    size_table_text: JSON.stringify({ S: { bust: 96, length: 106 }, M: { bust: 100, length: 108 } }, null, 2),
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

async function openEditDrawer(row: SpuSummaryItem, initialTab: 'basic' | 'compliance' = 'basic'): Promise<void> {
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
      ? 'AI OCR 已降级为人工核对清单，请逐项勾选确认'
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

function erpStatusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' {
  switch (status) {
    case 'SYNCED':
      return 'success'
    case 'PENDING_CONFIRM':
      return 'warning'
    case 'DIFF_ABNORMAL':
      return 'danger'
    default:
      return 'info'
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
  <section class="product-master-page" data-testid="product-master-view">
    <div class="pm-hero">
      <div>
        <div class="pm-hero__title-row">
          <h1 class="pm-hero__title">商品主数据与标准规范中心</h1>
          <el-tag size="small" type="primary" effect="plain">PAGE-004 · SSOT 源头</el-tag>
          <el-tag
            v-if="authStore.maskCostPrice"
            size="small"
            type="warning"
            effect="light"
            data-testid="pm-cost-masked-tag"
          >
            RULE-036：成本字段已物理脱敏
          </el-tag>
        </div>
        <p class="pm-hero__subtitle">
          统一管控标准货号/SKU、四级价格台账、GB 18401 执行标准、GB/T 29862 洗唛 100.0% 成分校验与 ERP 双通道同步
        </p>
      </div>

      <div class="pm-hero__actions">
        <el-button
          v-perm="'product:spu:write'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="create-spu-btn"
          @click="openCreateDrawer"
        >
          新建标准商品
        </el-button>
        <el-button
          v-perm="'product:spu:write'"
          size="small"
          plain
          :icon="Upload"
          data-testid="open-excel-import-btn"
          @click="importDrawerVisible = true"
        >
          批量导入主数据 (.xlsx)
        </el-button>
        <el-button
          v-perm="'product:erp:sync'"
          size="small"
          type="warning"
          plain
          :icon="Refresh"
          data-testid="open-erp-patrol-btn"
          @click="openErpDrawerForRow(undefined, 'patrol')"
        >
          批量比对 ERP 进度
        </el-button>
        <el-button
          v-if="canCollaborateCsQa"
          size="small"
          plain
          data-testid="goto-cs-qa-btn"
          @click="goToCsQaCollaboration()"
        >
          客服专业问答协同 (REQ-014)
        </el-button>
      </div>
    </div>

    <!-- 筛选栏 -->
    <el-card shadow="never" class="pm-filter-card">
      <div class="pm-filters">
        <el-input
          v-model="filters.keyword"
          clearable
          size="small"
          placeholder="搜索货号 (SPU) / 内部款名 / 标准标题"
          :prefix-icon="Search"
          style="width: 260px"
          data-testid="pm-keyword-input"
          @keyup.enter="handleSearch"
        />

        <el-select
          v-model="filters.master_status"
          clearable
          size="small"
          placeholder="主数据状态"
          style="width: 145px"
        >
          <el-option label="草稿待校验 (DRAFT)" value="DRAFT" />
          <el-option label="已生效 (VALIDATED_ACTIVE)" value="VALIDATED_ACTIVE" />
          <el-option label="已归档 (ARCHIVED)" value="ARCHIVED" />
        </el-select>

        <el-select
          v-model="filters.erp_sync_status"
          clearable
          size="small"
          placeholder="ERP 同步状态"
          style="width: 145px"
        >
          <el-option label="未同步 (UNSYNCED)" value="UNSYNCED" />
          <el-option label="待回执确认 (PENDING_CONFIRM)" value="PENDING_CONFIRM" />
          <el-option label="已同步 (SYNCED)" value="SYNCED" />
          <el-option label="差异异常 (DIFF_ABNORMAL)" value="DIFF_ABNORMAL" />
        </el-select>

        <el-select
          v-model="filters.promotion_paused"
          clearable
          size="small"
          placeholder="推广准入状态"
          style="width: 145px"
        >
          <el-option label="正常推广" value="false" />
          <el-option label="异常暂停推广 (CHK-055)" value="true" />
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

    <!-- 主数据列表（复用 SmartBizTable 执行 RULE-036 列级裁剪） -->
    <el-card shadow="never" class="pm-table-card">
      <SmartBizTable
        :columns="tableColumns"
        :data="spuRows as unknown as Record<string, unknown>[]"
        row-key="spu_code"
        :loading="loadingList"
        :show-mask-notice="true"
        :has-active-filters="hasActiveFilters"
        empty-text="暂无商品主数据，请点击右上角【新建标准商品】或【批量导入主数据】"
        @reset-filters="handleResetFilters"
      >
        <template #compCheck="{ value }">
          <el-tag
            size="small"
            :type="value === 'PASS' ? 'success' : value === 'FAIL' ? 'danger' : 'info'"
          >
            {{ value === 'PASS' ? '已通过' : value === 'FAIL' ? '不合规' : '待校验' }}
          </el-tag>
        </template>

        <template #erpStatus="{ value }">
          <el-tag size="small" :type="erpStatusTagType(String(value ?? ''))">
            {{ erpStatusLabel(String(value ?? '')) }}
          </el-tag>
        </template>

        <template #promoPaused="{ value }">
          <el-tag
            v-if="value === true"
            size="small"
            type="danger"
            effect="dark"
            data-testid="promotion-paused-tag"
          >
            已暂停推广 · CHK-055
          </el-tag>
          <el-tag v-else size="small" type="success" effect="plain">可正常推广</el-tag>
        </template>

        <template #masterStatus="{ value }">
          <el-tag
            size="small"
            :type="value === 'VALIDATED_ACTIVE' ? 'success' : value === 'DRAFT' ? 'warning' : 'info'"
          >
            {{ value === 'VALIDATED_ACTIVE' ? '已生效' : value === 'DRAFT' ? '待校验' : String(value) }}
          </el-tag>
        </template>

        <template #actions>
          <el-table-column label="操作" width="210" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button
                  size="small"
                  type="primary"
                  text
                  :icon="Edit"
                  :data-testid="`edit-spu-${row.spu_code}`"
                  @click="openEditDrawer(row as SpuSummaryItem, 'basic')"
                >
                  {{ canWriteSpu ? '编辑/校验' : '查看详情' }}
                </el-button>
                <el-button
                  v-perm="'product:erp:sync'"
                  size="small"
                  type="warning"
                  text
                  :data-testid="`erp-sync-${row.spu_code}`"
                  @click="openErpDrawerForRow(row as SpuSummaryItem, 'single')"
                >
                  ERP 同步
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
    </el-card>

    <!-- SPU + SKU 创建/编辑 + 洗唛 OCR 校验抽屉 -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="editForm.spu_id ? `编辑商品主数据 · ${editForm.spu_code}` : '新建标准商品主数据 (API-009)'"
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
                        :disabled="!canWriteSpu || editForm.spu_id !== null || editForm.master_status === 'VALIDATED_ACTIVE'"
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
                  <label class="form-label">标准商品标题（受控材质词与广告法防打假校验对象）</label>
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
                      type="primary"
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
                          <th
                            v-if="!authStore.maskCostPrice"
                            data-testid="sku-cost-price-col"
                          >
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
                  @update:exec-standard="(val: string) => { editForm.exec_standard = val; markDirty() }"
                  @update:safety-category="(val: SafetyCategory) => { editForm.safety_category = val; markDirty() }"
                  @update:qc-report-url="(val: string) => { editForm.qc_report_url = val; markDirty() }"
                  @update:customs-decl-url="(val: string) => { editForm.customs_decl_url = val; markDirty() }"
                  @update:hangtag-img-url="(val: string) => { editForm.hangtag_img_url = val; markDirty() }"
                  @apply-title-suggestion="handleApplySuggestedTitle"
                  @validated="handleComplianceValidated"
                />
              </div>
            </el-tab-pane>

            <!-- Step 3: ERP 同步状态快捷入口 -->
            <el-tab-pane label="③ ERP 同步与暂停推广状态" name="erp">
              <div class="tab-pane-body">
                <div class="erp-quick-card">
                  <div>当前主数据状态：<strong>{{ editForm.master_status }}</strong></div>
                  <div>ERP 同步状态：<strong>{{ erpStatusLabel(editForm.erp_sync_status) }}</strong></div>
                  <div>ERP 商品编码：<code>{{ editForm.erp_spu_code || '尚未同步' }}</code></div>
                  <div>
                    推广准入标记：
                    <el-tag
                      size="small"
                      :type="editForm.promotion_paused ? 'danger' : 'success'"
                    >
                      {{ editForm.promotion_paused ? '异常暂停推广/直播 (CHK-055)' : '正常可推广' }}
                    </el-tag>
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

    <!-- Excel 批量导入错误行精确定位抽屉 -->
    <ExcelImportDrawer
      v-model="importDrawerVisible"
      title="商品主数据 Excel 批量导入（API-009）"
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
.product-master-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.pm-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.pm-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.pm-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.pm-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.pm-hero__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.pm-filter-card,
.pm-table-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.pm-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}

.pm-pagination {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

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
  font-weight: 700;
  color: #0f172a;
}

.sku-table-wrap {
  overflow-x: auto;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
}

.sku-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.sku-table th {
  background-color: #f8fafc;
  color: #334155;
  padding: 8px 6px;
  text-align: left;
  border-bottom: 1px solid #e2e8f0;
  white-space: nowrap;
}

.sku-table td {
  padding: 6px;
  border-bottom: 1px solid #f1f5f9;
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
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  font-size: 13px;
  color: #334155;
}

.erp-quick-card__btn {
  margin-top: 6px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
