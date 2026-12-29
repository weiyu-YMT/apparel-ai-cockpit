<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Delete, Filter, FolderOpened, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  collectVisualPackages,
  extractSpuNotActiveError,
  getVisualPackageDetail,
  isNonRegularCraftTag,
  listManualDesignerQueue,
  listVisualPackages,
  runWhiteBgBatch,
  type ManualDesignerQueueRecord,
  type ManualDesignerQueueResponse,
  type SpuNotActiveBlockError,
  type VisualAssetMeta,
  type VisualPackageCollectRequest,
  type VisualPackageCollectResponse,
  type VisualPackageDetail,
  type VisualPackageSummary,
  type WhiteBgBatchRunResponse,
} from '@/api/visualPackages'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import VisualColorFidelityPane from '@/components/VisualColorFidelityPane.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

type VisualWorkspaceView = 'studio' | 'overview' | 'manual_queue'

interface SkcColorInputRow {
  color_name: string
  url: string
  extraMeta?: Partial<VisualAssetMeta>
}

const CLEAN_CRAFT_LABELS: Record<string, string> = {
  REGULAR: '常规面料',
  HOLLOW_LACE: '镂空蕾丝',
  SHEER: '透明薄纱',
  SHEER_MESH: '透明薄纱',
  SEQUIN: '珠片反光',
  SEQUIN_REFLECT: '珠片反光',
  FUR: '复杂皮草',
  FUR_COMPLEX: '复杂皮草',
}

function formatCleanCraft(tag?: string | null): string {
  const upper = (tag || 'REGULAR').trim().toUpperCase()
  return CLEAN_CRAFT_LABELS[upper] ?? '特殊工艺'
}

function parseAssetMeta(entry: unknown): VisualAssetMeta | null {
  if (typeof entry === 'string' && entry.trim()) {
    return { url: entry.trim() }
  }
  if (entry && typeof entry === 'object') {
    const obj = entry as Record<string, unknown>
    const url = typeof obj.url === 'string' ? obj.url.trim() : ''
    if (!url) {
      return null
    }
    return {
      url,
      width: typeof obj.width === 'number' ? obj.width : null,
      height: typeof obj.height === 'number' ? obj.height : null,
      size_kb: typeof obj.size_kb === 'number' ? obj.size_kb : null,
      is_size_chart: Boolean(obj.is_size_chart),
      detected_color: typeof obj.detected_color === 'string' ? obj.detected_color : null,
      dominant_hue: typeof obj.dominant_hue === 'number' ? obj.dominant_hue : null,
      ocr_text: typeof obj.ocr_text === 'string' ? obj.ocr_text : null,
      bg_white_ok: typeof obj.bg_white_ok === 'boolean' ? obj.bg_white_ok : null,
    }
  }
  return null
}

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const canRunWhiteBg = computed<boolean>(() =>
  authStore.hasPerm(['visual:white_bg:run', 'visual:package:write']),
)
const canReadListings = computed<boolean>(() => authStore.hasPerm('ops:listing:read'))

// 顶部三视图单屏切换：保真工作室 | 齐套总览 | 人工精修（严禁上下堆叠大表）
const activeWorkspaceTab = ref<VisualWorkspaceView>('studio')

// 列表状态
const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const packages = ref<VisualPackageSummary[]>([])
const total = ref<number>(0)

const filters = reactive({
  keyword: '',
  package_complete_status: '',
  page: 1,
  page_size: 20,
})

// 详情状态
const selectedSpuCode = ref<string>('')
const loadingDetail = ref<boolean>(false)
const detail = ref<VisualPackageDetail | null>(null)
const detailError = ref<string>('')

// 归集抽屉状态
const collectDrawerVisible = ref<boolean>(false)
const collecting = ref<boolean>(false)
const collectDirty = ref<boolean>(false)
const collectError = ref<string>('')
const notActiveBlockError = ref<SpuNotActiveBlockError | null>(null)
const lastCollectResult = ref<VisualPackageCollectResponse | null>(null)

const collectForm = reactive({
  mode: 'STRUCTURED' as 'STRUCTURED' | 'PREFIX_SCAN',
  batch_no: '',
  spu_code: '',
  storage_prefix: '',
  main_1x1_url: '',
  main_1x1_width: 1000,
  main_1x1_height: 1000,
  extra_main_1x1_assets: [] as Array<VisualAssetMeta | string>,
  main_3x4_url: '',
  main_3x4_width: 900,
  main_3x4_height: 1200,
  extra_main_3x4_assets: [] as Array<VisualAssetMeta | string>,
  white_bg_primary_key: 'main',
  white_bg_url: '',
  extra_white_bg_assets: {} as Record<string, VisualAssetMeta | string>,
  skc_rows: [{ color_name: '', url: '' }] as SkcColorInputRow[],
  detail_slices_text: '',
  has_size_chart_slice: true,
  create_new_version: false,
  version: null as number | null,
})

const unsavedGuard = useUnsavedGuard({
  formKey: 'page008:visual-package-collect',
  label: '五槽位视觉素材归集表单',
  isDirty: () => collectDrawerVisible.value && collectDirty.value,
  getDraftPayload: () => ({
    mode: collectForm.mode,
    batch_no: collectForm.batch_no,
    spu_code: collectForm.spu_code,
    storage_prefix: collectForm.storage_prefix,
    main_1x1_url: collectForm.main_1x1_url,
    main_3x4_url: collectForm.main_3x4_url,
    white_bg_url: collectForm.white_bg_url,
    skc_rows: collectForm.skc_rows,
    detail_slices_text: collectForm.detail_slices_text,
  }),
})

// 齐套总览 5 列清爽主表（严格 0 采购成本 / 0 结算条款）
const overviewColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品款式', minWidth: 240, slotName: 'spuCol' },
  { prop: 'five_slots', label: '五槽位状态', minWidth: 260, slotName: 'fiveSlotsCol' },
  { prop: 'white_bg_route_mode', label: '工艺分流', width: 150, align: 'center', slotName: 'craftRouteCol' },
  { prop: 'package_complete_status', label: '保真结论', width: 168, align: 'center', slotName: 'fidelityCol' },
  { prop: 'actions', label: '流转操作', width: 220, align: 'right', slotName: 'rowActions' },
]

const packageTableRows = computed<Record<string, unknown>[]>(
  () => packages.value as unknown as Record<string, unknown>[],
)

function asVisualRow(row: Record<string, unknown>): VisualPackageSummary {
  return row as unknown as VisualPackageSummary
}

function isRowComplete(row: VisualPackageSummary): boolean {
  return row.is_complete || row.package_complete_status === 'COMPLETE'
}

function countOkSlots(row: VisualPackageSummary): number {
  let ok = 0
  const missingColors = row.missing_skc_colors ?? []
  if (row.main_1x1_ok) ok += 1
  if (row.main_3x4_ok) ok += 1
  if (row.white_bg_ok) ok += 1
  if (row.skc_colors_ok && missingColors.length === 0) ok += 1
  if (row.detail_slices_ok) ok += 1
  return ok
}

const completeCount = computed<number>(
  () => packages.value.filter((item) => isRowComplete(item)).length,
)
const incompleteCount = computed<number>(() => packages.value.length - completeCount.value)
const blockedSlotCount = computed<number>(
  () =>
    packages.value.filter(
      (item) => !item.main_3x4_ok || (item.missing_skc_colors ?? []).length > 0,
    ).length,
)
const manualRoutedCount = computed<number>(
  () =>
    packages.value.filter(
      (item) =>
        item.white_bg_route_mode === 'MANUAL_DESIGNER' ||
        isNonRegularCraftTag(item.craft_complexity_tag),
    ).length,
)

// 设计师人工精修队列
const manualQueueLoading = ref<boolean>(false)
const manualQueueError = ref<string>('')
const manualQueueData = ref<ManualDesignerQueueResponse | null>(null)
const manualQueueFilters = reactive({
  keyword: '',
  craft_tag: '',
  only_circuit_broken: false,
  page: 1,
  page_size: 20,
})

const workspaceTabOptions = computed<AjSegmentedOption[]>(() => [
  { value: 'studio', label: '保真工作室', testId: 'visual-tab-studio' },
  {
    value: 'overview',
    label: '齐套总览',
    count: total.value || packages.value.length || undefined,
    testId: 'visual-tab-overview',
  },
  {
    value: 'manual_queue',
    label: '人工精修',
    count: manualQueueData.value?.manual_designer_count ?? (manualRoutedCount.value || undefined),
    testId: 'open-manual-queue-btn',
  },
])

function handleWorkspaceTabChange(val: string | number): void {
  const next = String(val) as VisualWorkspaceView
  activeWorkspaceTab.value = next
  if (next === 'manual_queue') {
    manualQueueFilters.page = 1
    void fetchManualDesignerQueue()
  }
}

function markDirty(): void {
  collectDirty.value = true
}

function craftQueuePillText(item: VisualPackageSummary): string {
  if (item.ssim_circuit_broken) {
    return '纹理熔断精修'
  }
  if (
    isNonRegularCraftTag(item.craft_complexity_tag) ||
    item.white_bg_route_mode === 'MANUAL_DESIGNER'
  ) {
    return '分流人工精修'
  }
  if (!isRowComplete(item)) {
    return '待补齐槽位'
  }
  return '常规AI通道'
}

function craftQueueBadgeTone(item: VisualPackageSummary): BadgeStatus {
  if (item.ssim_circuit_broken) {
    return 'danger'
  }
  if (
    isNonRegularCraftTag(item.craft_complexity_tag) ||
    item.white_bg_route_mode === 'MANUAL_DESIGNER'
  ) {
    return 'violet'
  }
  if (!isRowComplete(item)) {
    return 'warning'
  }
  return 'success'
}

function fidelityConclusionLabel(row: VisualPackageSummary): string {
  if (!isRowComplete(row)) {
    return '未齐套禁上架'
  }
  if (row.color_audit_status === 'APPROVED') {
    return '已齐套 · 保真通过'
  }
  if (row.color_audit_status === 'REJECTED_RED_ALERT') {
    return '色差退回重修'
  }
  return '已齐套 · 待审保真'
}

function fidelityConclusionTone(row: VisualPackageSummary): BadgeStatus {
  if (!isRowComplete(row) || row.color_audit_status === 'REJECTED_RED_ALERT') {
    return 'danger'
  }
  return 'success'
}

async function fetchPackages(preferSpuCode?: string): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const data = await listVisualPackages({
      keyword: filters.keyword || undefined,
      package_complete_status: filters.package_complete_status || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    packages.value = data.records
    total.value = data.total

    const targetSpu = (preferSpuCode || '').trim()
    if (targetSpu) {
      await selectSpu(targetSpu)
      return
    }
    if (data.records.length > 0 && !selectedSpuCode.value) {
      const firstSpu = data.records[0]?.spu_code
      if (firstSpu) {
        await selectSpu(firstSpu)
      }
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载视觉素材库失败'
  } finally {
    loadingList.value = false
  }
}

async function selectSpu(spuCode: string): Promise<void> {
  selectedSpuCode.value = spuCode
  loadingDetail.value = true
  detailError.value = ''
  try {
    detail.value = await getVisualPackageDetail(spuCode)
  } catch (err: unknown) {
    detail.value = null
    detailError.value = err instanceof Error ? err.message : '加载素材包详情失败'
  } finally {
    loadingDetail.value = false
  }
}

async function openStudioForSpu(spuCode: string): Promise<void> {
  activeWorkspaceTab.value = 'studio'
  await selectSpu(spuCode)
}

function handleSearch(): void {
  filters.page = 1
  void fetchPackages()
}

function handleResetFilters(): void {
  filters.keyword = ''
  filters.package_complete_status = ''
  filters.page = 1
  void fetchPackages()
}

async function openCollectDrawer(prefillSpu?: VisualPackageSummary): Promise<void> {
  collectError.value = ''
  notActiveBlockError.value = null
  collectDirty.value = false

  collectForm.mode = 'STRUCTURED'
  collectForm.batch_no = `BATCH-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}`
  collectForm.spu_code = prefillSpu?.spu_code ?? ''
  collectForm.storage_prefix = prefillSpu?.spu_code ? `visual/${prefillSpu.spu_code}/` : ''
  collectForm.main_1x1_url = ''
  collectForm.main_1x1_width = 1000
  collectForm.main_1x1_height = 1000
  collectForm.extra_main_1x1_assets = []
  collectForm.main_3x4_url = ''
  collectForm.main_3x4_width = 900
  collectForm.main_3x4_height = 1200
  collectForm.extra_main_3x4_assets = []
  collectForm.white_bg_primary_key = 'main'
  collectForm.white_bg_url = ''
  collectForm.extra_white_bg_assets = {}
  collectForm.detail_slices_text = ''
  collectForm.has_size_chart_slice = true
  collectForm.create_new_version = false
  collectForm.version = prefillSpu?.version ?? null

  if (prefillSpu) {
    let fullDetail: VisualPackageDetail | null =
      detail.value && detail.value.spu_code === prefillSpu.spu_code ? detail.value : null
    if (!fullDetail) {
      try {
        fullDetail = await getVisualPackageDetail(prefillSpu.spu_code)
        detail.value = fullDetail
        selectedSpuCode.value = prefillSpu.spu_code
      } catch {
        fullDetail = null
      }
    }

    if (fullDetail) {
      collectForm.version = fullDetail.version
      collectForm.has_size_chart_slice = fullDetail.has_size_chart_slice

      const parsed1x1 = (fullDetail.main_1x1_urls_json || [])
        .map(parseAssetMeta)
        .filter((item): item is VisualAssetMeta => item !== null)
      if (parsed1x1.length > 0 && parsed1x1[0]) {
        collectForm.main_1x1_url = parsed1x1[0].url
        collectForm.main_1x1_width = parsed1x1[0].width ?? 1000
        collectForm.main_1x1_height = parsed1x1[0].height ?? 1000
        collectForm.extra_main_1x1_assets = parsed1x1.slice(1)
      }

      const parsed3x4 = (fullDetail.main_3x4_urls_json || [])
        .map(parseAssetMeta)
        .filter((item): item is VisualAssetMeta => item !== null)
      if (parsed3x4.length > 0 && parsed3x4[0]) {
        collectForm.main_3x4_url = parsed3x4[0].url
        collectForm.main_3x4_width = parsed3x4[0].width ?? 900
        collectForm.main_3x4_height = parsed3x4[0].height ?? 1200
        collectForm.extra_main_3x4_assets = parsed3x4.slice(1)
      }

      const wbEntries = Object.entries(fullDetail.white_bg_urls_json || {})
      if (wbEntries.length > 0) {
        const primaryEntry = wbEntries.find(([k]) => k === 'main') ?? wbEntries[0]
        if (primaryEntry) {
          const [primaryKey, primaryVal] = primaryEntry
          const parsedWb = parseAssetMeta(primaryVal)
          collectForm.white_bg_primary_key = primaryKey
          collectForm.white_bg_url = parsedWb?.url ?? ''
          const extras: Record<string, VisualAssetMeta | string> = {}
          for (const [k, v] of wbEntries) {
            if (k !== primaryKey) {
              const parsed = parseAssetMeta(v)
              if (parsed) {
                extras[k] = parsed
              }
            }
          }
          collectForm.extra_white_bg_assets = extras
        }
      }

      const existingSkcRows: SkcColorInputRow[] = []
      const existingColorKeys = new Set<string>()
      for (const [colorKey, val] of Object.entries(fullDetail.skc_color_imgs_json || {})) {
        const parsed = parseAssetMeta(val)
        existingColorKeys.add(colorKey)
        existingSkcRows.push({
          color_name: colorKey,
          url: parsed?.url ?? '',
          extraMeta: parsed ?? undefined,
        })
      }
      const missingColors = Array.from(
        new Set([
          ...(fullDetail.missing_skc_colors || []),
          ...Object.values(fullDetail.required_skc_map || {}),
        ]),
      ).filter((c) => c && !existingColorKeys.has(c))
      for (const color of missingColors) {
        existingSkcRows.push({ color_name: color, url: '' })
      }
      collectForm.skc_rows =
        existingSkcRows.length > 0 ? existingSkcRows : [{ color_name: '', url: '' }]

      const parsedDetails = (fullDetail.detail_slices_json || [])
        .map(parseAssetMeta)
        .filter((item): item is VisualAssetMeta => item !== null)
      collectForm.detail_slices_text = parsedDetails.map((d) => d.url).join('\n')
    } else {
      const missingColors = prefillSpu.missing_skc_colors ?? []
      collectForm.skc_rows =
        missingColors.length > 0
          ? missingColors.map((color) => ({ color_name: color, url: '' }))
          : [{ color_name: '', url: '' }]
    }
  } else {
    collectForm.skc_rows = [{ color_name: '', url: '' }]
  }

  collectDrawerVisible.value = true
}

function addSkcRow(): void {
  collectForm.skc_rows.push({ color_name: '', url: '' })
  markDirty()
}

function removeSkcRow(idx: number): void {
  if (collectForm.skc_rows.length <= 1) {
    return
  }
  collectForm.skc_rows.splice(idx, 1)
  markDirty()
}

async function handleSubmitCollect(): Promise<void> {
  collectError.value = ''
  notActiveBlockError.value = null

  const spuCode = collectForm.spu_code.trim()
  if (!spuCode) {
    collectError.value = '请填写目标款式货号'
    return
  }

  let payload: VisualPackageCollectRequest
  if (collectForm.mode === 'PREFIX_SCAN') {
    const prefix = collectForm.storage_prefix.trim()
    if (!prefix) {
      collectError.value = '对象存储目录扫描模式须填写目录前缀（例如 visual/SPU-2026AW-088/）'
      return
    }
    payload = {
      batch_no: collectForm.batch_no.trim() || undefined,
      spu_codes: [spuCode],
      storage_prefix: prefix,
    }
  } else {
    const skcColorImgs: Record<string, VisualAssetMeta> = {}
    for (const row of collectForm.skc_rows) {
      const color = row.color_name.trim()
      const url = row.url.trim()
      if (color && url) {
        skcColorImgs[color] = {
          ...(row.extraMeta ?? {}),
          url,
        }
      }
    }

    const detailSliceUrls = collectForm.detail_slices_text
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)

    const main1x1Assets: Array<VisualAssetMeta | string> = collectForm.main_1x1_url.trim()
      ? [
          {
            url: collectForm.main_1x1_url.trim(),
            width: collectForm.main_1x1_width,
            height: collectForm.main_1x1_height,
          },
          ...collectForm.extra_main_1x1_assets,
        ]
      : [...collectForm.extra_main_1x1_assets]

    const main3x4Assets: Array<VisualAssetMeta | string> = collectForm.main_3x4_url.trim()
      ? [
          {
            url: collectForm.main_3x4_url.trim(),
            width: collectForm.main_3x4_width,
            height: collectForm.main_3x4_height,
          },
          ...collectForm.extra_main_3x4_assets,
        ]
      : [...collectForm.extra_main_3x4_assets]

    const whiteBgAssets: Record<string, VisualAssetMeta | string> = {
      ...collectForm.extra_white_bg_assets,
    }
    if (collectForm.white_bg_url.trim()) {
      whiteBgAssets[collectForm.white_bg_primary_key || 'main'] = {
        url: collectForm.white_bg_url.trim(),
      }
    }

    payload = {
      batch_no: collectForm.batch_no.trim() || undefined,
      spu_codes: [spuCode],
      items: [
        {
          spu_code: spuCode,
          main_1x1_assets: main1x1Assets,
          main_3x4_assets: main3x4Assets,
          white_bg_assets: whiteBgAssets,
          skc_color_imgs: skcColorImgs,
          detail_slices: detailSliceUrls.map((url, idx) => ({
            url,
            is_size_chart: idx === 0 && collectForm.has_size_chart_slice,
          })),
          create_new_version: collectForm.create_new_version,
          version: collectForm.create_new_version ? undefined : (collectForm.version ?? undefined),
        },
      ],
    }
  }

  collecting.value = true
  try {
    const result = await collectVisualPackages(payload)
    lastCollectResult.value = result
    collectDirty.value = false
    unsavedGuard.clearSavedDraft()
    collectDrawerVisible.value = false

    if (result.incomplete_count > 0) {
      ElMessage.warning(
        `归集完成：${result.complete_count} 款齐套，${result.incomplete_count} 款仍有缺项禁上架`,
      )
    } else {
      ElMessage.success(`归集完成：${result.complete_count} 款五槽位全部齐套，可流转去上架`)
    }

    await fetchPackages(spuCode)
  } catch (err: unknown) {
    const block = extractSpuNotActiveError(err)
    if (block) {
      notActiveBlockError.value = block
      return
    }
    collectError.value = err instanceof Error ? err.message : '素材归集校验失败'
  } finally {
    collecting.value = false
  }
}

function goToListingsPipeline(spuCode?: string): void {
  const code = (spuCode || '').trim()
  void goToFlow('/listings/pipeline', code ? { spu: code } : undefined)
}

function goToProductMaster(spuCode?: string): void {
  const code = (spuCode || '').trim()
  void goToFlow('/products/master', code ? { spu: code } : undefined)
}

// 人工精修队列 5 列主表
const manualQueueColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品款式', minWidth: 230, slotName: 'mqSpuCol' },
  { prop: 'craft_complexity_tag', label: '面料工艺', width: 145, align: 'center', slotName: 'mqCraftCol' },
  { prop: 'routing_reason', label: '转人工原因', minWidth: 220, slotName: 'mqReasonCol' },
  { prop: 'texture_ssim_score', label: '色差 / 纹理', width: 160, slotName: 'mqMetricCol' },
  { prop: 'actions', label: '操作', width: 140, align: 'right', slotName: 'mqActionsCol' },
]

const manualQueueTableRows = computed<Record<string, unknown>[]>(
  () => (manualQueueData.value?.records ?? []) as unknown as Record<string, unknown>[],
)

function asManualQueueRow(row: Record<string, unknown>): ManualDesignerQueueRecord {
  return row as unknown as ManualDesignerQueueRecord
}

async function fetchManualDesignerQueue(): Promise<void> {
  manualQueueLoading.value = true
  manualQueueError.value = ''
  try {
    manualQueueData.value = await listManualDesignerQueue({
      keyword: manualQueueFilters.keyword || undefined,
      craft_tag: manualQueueFilters.craft_tag || undefined,
      only_circuit_broken: manualQueueFilters.only_circuit_broken,
      page: manualQueueFilters.page,
      page_size: manualQueueFilters.page_size,
    })
  } catch (err: unknown) {
    manualQueueError.value = err instanceof Error ? err.message : '加载人工精修队列失败'
  } finally {
    manualQueueLoading.value = false
  }
}

function handleSearchManualQueue(): void {
  manualQueueFilters.page = 1
  void fetchManualDesignerQueue()
}

async function handleInspectManualQueueSpu(spuCode: string): Promise<void> {
  activeWorkspaceTab.value = 'studio'
  await selectSpu(spuCode)
}

// 批量白底图生成抽屉
const batchWhiteBgVisible = ref<boolean>(false)
const batchWhiteBgRunning = ref<boolean>(false)
const batchWhiteBgError = ref<string>('')
const batchWhiteBgResult = ref<WhiteBgBatchRunResponse | null>(null)
const batchWhiteBgForm = reactive({
  selected_spus: [] as string[],
  extra_spus_text: '',
  exposure_ev: '',
  async_mode: false,
})

function openBatchWhiteBgDrawer(): void {
  batchWhiteBgError.value = ''
  batchWhiteBgResult.value = null
  batchWhiteBgForm.selected_spus = packages.value.map((p) => p.spu_code)
  batchWhiteBgForm.extra_spus_text = ''
  batchWhiteBgForm.exposure_ev = ''
  batchWhiteBgForm.async_mode = false
  batchWhiteBgVisible.value = true
}

async function handleSubmitBatchWhiteBg(): Promise<void> {
  batchWhiteBgError.value = ''
  const extraCodes = batchWhiteBgForm.extra_spus_text
    .split(/[\s,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean)
  const spuCodes = Array.from(new Set([...batchWhiteBgForm.selected_spus, ...extraCodes]))
  if (spuCodes.length === 0) {
    batchWhiteBgError.value = '请至少选择或输入 1 个款式货号'
    return
  }

  batchWhiteBgRunning.value = true
  try {
    const payload: Parameters<typeof runWhiteBgBatch>[0] = {
      spu_codes: spuCodes,
      async_mode: batchWhiteBgForm.async_mode,
    }
    if (batchWhiteBgForm.exposure_ev.trim()) {
      payload.exposure_ev = batchWhiteBgForm.exposure_ev.trim()
    }
    const res = await runWhiteBgBatch(payload)
    batchWhiteBgResult.value = res
    ElMessage.success(
      `批量白底图完成：AI 完成 ${res.ai_completed_count} 款，转人工 ${res.routed_manual_count + res.degraded_manual_count} 款`,
    )
    await fetchPackages(selectedSpuCode.value || undefined)
  } catch (err: unknown) {
    batchWhiteBgError.value = err instanceof Error ? err.message : '批量白底图生成失败'
  } finally {
    batchWhiteBgRunning.value = false
  }
}

async function handleColorFidelityUpdated(spuCode: string): Promise<void> {
  await fetchPackages(spuCode)
}

const isSelectedSpuReadyForListing = computed<boolean>(() => {
  if (!detail.value || !canReadListings.value) {
    return false
  }
  return isRowComplete(detail.value) && detail.value.color_audit_status === 'APPROVED'
})

onMounted(() => {
  const query = readFlowQuery()
  const inboundSpu = query.spu || query.spu_code || ''
  if (query.tab === 'overview') {
    activeWorkspaceTab.value = 'overview'
  } else if (query.tab === 'manual_queue') {
    activeWorkspaceTab.value = 'manual_queue'
    void fetchManualDesignerQueue()
  }
  void fetchPackages(inboundSpu || undefined)
})

defineExpose({
  activeWorkspaceTab,
  selectedSpuCode,
})
</script>

<template>
  <div class="aj-page visual-package-page" data-testid="visual-package-page">
    <!-- 清爽顶栏：无内部编码，仅保留标题 + 三分段切换 + 核心操作 -->
    <AjPageHeader
      title="视觉与白底保真"
      :status-pill="incompleteCount > 0 ? `${incompleteCount} 款待补齐` : `已齐套 ${completeCount} 款`"
      :status-tone="incompleteCount > 0 ? 'warning' : 'success'"
    >
      <template #actions>
        <AjSegmented
          :model-value="activeWorkspaceTab"
          :options="workspaceTabOptions"
          tone="dark"
          aria-label="视觉工作台视图切换"
          @update:model-value="handleWorkspaceTabChange"
        />

        <button
          v-if="canRunWhiteBg"
          type="button"
          class="aj-btn aj-btn--secondary"
          data-testid="open-batch-white-bg-btn"
          @click="openBatchWhiteBgDrawer"
        >
          批量白底图
        </button>

        <button
          v-perm="'visual:package:write'"
          type="button"
          class="aj-btn aj-btn--secondary"
          data-testid="open-collect-drawer-btn"
          @click="openCollectDrawer()"
        >
          <el-icon><FolderOpened /></el-icon>
          <span>归集素材</span>
        </button>

        <button
          v-if="isSelectedSpuReadyForListing"
          type="button"
          class="aj-btn aj-btn--primary"
          data-testid="header-go-listing-btn"
          @click="goToListingsPipeline(selectedSpuCode)"
        >
          <span>通过 · 去上架 →</span>
        </button>
        <button
          v-else-if="canReadListings"
          type="button"
          class="aj-flow-link aj-flow-link--accent"
          data-testid="goto-listings-pipeline-btn"
          @click="goToListingsPipeline()"
        >
          上架流水线 →
        </button>
      </template>
    </AjPageHeader>

    <el-alert v-if="listError" :title="listError" type="error" show-icon closable />

    <!-- ==================== 单屏视图 ①：保真工作室（对齐效果图 09，绝不堆叠下方大表） ==================== -->
    <section
      v-if="activeWorkspaceTab === 'studio'"
      class="studio-split-grid"
      data-testid="visual-studio-workspace"
    >
      <!-- 左侧 250px 款式队列（纯中文，3:4 缩略图 + 短款名 + 五圆点 + 工艺胶囊） -->
      <aside class="aj-panel spu-queue-panel" data-testid="visual-spu-queue">
        <div class="spu-queue-head">
          <h2 class="aj-section-title">款式队列</h2>
          <el-popover placement="bottom-start" :width="260" trigger="click">
            <template #reference>
              <button type="button" class="queue-filter-trigger" data-testid="studio-filter-popover-btn">
                <el-icon><Filter /></el-icon>
                <span>筛选</span>
              </button>
            </template>
            <div class="popover-filter-stack">
              <el-input
                v-model="filters.keyword"
                placeholder="输入货号或款名搜索"
                clearable
                data-testid="visual-search-input"
                @keyup.enter="handleSearch"
              >
                <template #prefix>
                  <el-icon><Search /></el-icon>
                </template>
              </el-input>
              <el-select
                v-model="filters.package_complete_status"
                placeholder="全部齐套状态"
                clearable
                style="width: 100%"
                data-testid="visual-status-filter"
                @change="handleSearch"
              >
                <el-option label="五槽位已齐套" value="COMPLETE" />
                <el-option label="有缺项待补齐" value="INCOMPLETE" />
              </el-select>
              <div class="popover-filter-actions">
                <el-button plain @click="handleResetFilters">重置</el-button>
                <el-button type="primary" @click="handleSearch">查询</el-button>
              </div>
            </div>
          </el-popover>
        </div>

        <div v-if="packages.length === 0 && !loadingList" class="spu-queue-empty">
          暂无款式素材包，点击右上角「归集素材」新建。
        </div>

        <div v-else class="spu-queue-list">
          <button
            v-for="pkg in packages"
            :key="pkg.package_id"
            type="button"
            class="spu-queue-card"
            :class="{ 'is-selected': selectedSpuCode === pkg.spu_code }"
            :data-testid="`queue-item-${pkg.spu_code}`"
            @click="selectSpu(pkg.spu_code)"
          >
            <AjGarmentCell
              :title="pkg.spu_name || '标准商品款式'"
              :code="pkg.spu_code"
            />

            <div class="queue-card-bottom">
              <div
                class="five-tiny-dots"
                :aria-label="`五槽位齐套 ${countOkSlots(pkg)}/5`"
                :title="`1:1主图 ${pkg.main_1x1_ok ? '✓' : '缺'} · 3:4竖图 ${pkg.main_3x4_ok ? '✓' : '缺'} · 白底图 ${pkg.white_bg_ok ? '✓' : '缺'} · 色系图 ${pkg.skc_colors_ok && pkg.missing_skc_colors.length === 0 ? '✓' : '缺'} · 详情切片 ${pkg.detail_slices_ok ? '✓' : '缺'}`"
              >
                <span class="tiny-dot" :class="pkg.main_1x1_ok ? 'is-ok' : 'is-err'" />
                <span class="tiny-dot" :class="pkg.main_3x4_ok ? 'is-ok' : 'is-err'" />
                <span class="tiny-dot" :class="pkg.white_bg_ok ? 'is-ok' : 'is-err'" />
                <span
                  class="tiny-dot"
                  :class="pkg.skc_colors_ok && pkg.missing_skc_colors.length === 0 ? 'is-ok' : 'is-err'"
                />
                <span class="tiny-dot" :class="pkg.detail_slices_ok ? 'is-ok' : 'is-err'" />
              </div>

              <StatusBadge
                :status="craftQueueBadgeTone(pkg)"
                :label="craftQueuePillText(pkg)"
              />
            </div>
          </button>
        </div>
      </aside>

      <!-- 右侧英雄画布：CompareSlider + 原图锁定气泡 + 底部单行决策条 -->
      <section class="aj-panel detail-panel" data-testid="visual-package-detail-panel">
        <el-alert v-if="detailError" :title="detailError" type="error" show-icon />
        <el-skeleton v-else-if="loadingDetail && !detail" :rows="6" animated />
        <VisualColorFidelityPane
          v-else-if="detail"
          :detail="detail"
          :is-complete="isRowComplete(detail)"
          :can-go-listing="canReadListings"
          @updated="handleColorFidelityUpdated"
          @go-listing="goToListingsPipeline"
          @open-collect="openCollectDrawer(detail)"
        />
        <div v-else class="studio-empty-state">
          请从左侧「款式队列」选择一款商品查看白底图色差与纹理保真比对。
        </div>
      </section>
    </section>

    <!-- ==================== 单屏视图 ②：齐套总览（清爽 5 列主表） ==================== -->
    <section
      v-else-if="activeWorkspaceTab === 'overview'"
      class="overview-workspace"
      data-testid="visual-overview-workspace"
    >
      <!-- 4 张呼吸感指标卡 -->
      <div class="aj-kpi-grid">
        <AjKpiCard
          variant="hero"
          label="在库视觉素材包"
          :value="total || packages.length"
          unit="款"
          delta="五槽位齐套实时校验"
          delta-tone="champagne"
        />
        <div data-testid="kpi-complete-card">
          <AjKpiCard
            label="五槽位已齐套"
            :value="completeCount"
            unit="款"
            dot-tone="success"
            delta="可进入上架流水线"
            delta-tone="up"
          />
          <span class="sr-only" data-testid="kpi-complete-count">{{ completeCount }}</span>
        </div>
        <div data-testid="kpi-incomplete-card">
          <AjKpiCard
            label="待补齐禁上架"
            :value="incompleteCount"
            unit="款"
            dot-tone="danger"
            :pulse="incompleteCount > 0"
            delta="硬性拦截未齐套款"
            :delta-tone="incompleteCount > 0 ? 'down' : 'neutral'"
          />
          <span class="sr-only" data-testid="kpi-incomplete-count">{{ incompleteCount }}</span>
        </div>
        <div data-testid="kpi-critical-card">
          <AjKpiCard
            label="缺竖图或色系图"
            :value="blockedSlotCount"
            unit="款"
            dot-tone="warning"
            delta="优先安排摄影补拍"
            delta-tone="neutral"
          />
          <span class="sr-only" data-testid="kpi-critical-missing-count">{{ blockedSlotCount }}</span>
        </div>
      </div>

      <!-- 最近归集结果摘要条 -->
      <div
        v-if="lastCollectResult"
        class="aj-collapsible-bar"
        data-testid="last-collect-result-banner"
      >
        <div class="collect-bar-left">
          <span>最近归集批次 {{ lastCollectResult.batch_no || '实时归集' }}</span>
          <StatusBadge status="success" :label="`齐套 ${lastCollectResult.complete_count} 款`" />
          <StatusBadge
            v-if="lastCollectResult.incomplete_count > 0"
            status="danger"
            pulse
            :label="`待补齐 ${lastCollectResult.incomplete_count} 款`"
          />
        </div>
        <button type="button" class="aj-flow-link" @click="lastCollectResult = null">
          收起
        </button>
      </div>

      <!-- 5 列清爽齐套主表 -->
      <div class="aj-panel overview-table-card">
        <div class="aj-toolbar-inline overview-toolbar">
          <div>
            <h2 class="aj-section-title">五槽位素材齐套总览</h2>
            <span class="aj-section-sub">缺 3:4 竖版主图或任一在售颜色规格图将自动拦截上架</span>
          </div>

          <div class="overview-filters">
            <el-input
              v-model="filters.keyword"
              placeholder="搜索货号或款名"
              clearable
              style="width: 220px"
              data-testid="overview-search-input"
              @keyup.enter="handleSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>

            <el-popover placement="bottom-end" :width="240" trigger="click">
              <template #reference>
                <button type="button" class="aj-btn aj-btn--secondary">
                  <el-icon><Filter /></el-icon>
                  <span>筛选 ▾</span>
                </button>
              </template>
              <div class="popover-filter-stack">
                <el-select
                  v-model="filters.package_complete_status"
                  placeholder="全部齐套状态"
                  clearable
                  style="width: 100%"
                  @change="handleSearch"
                >
                  <el-option label="五槽位已齐套" value="COMPLETE" />
                  <el-option label="待补齐禁上架" value="INCOMPLETE" />
                </el-select>
                <div class="popover-filter-actions">
                  <el-button plain @click="handleResetFilters">重置</el-button>
                  <el-button type="primary" @click="handleSearch">应用</el-button>
                </div>
              </div>
            </el-popover>

            <button type="button" class="aj-btn aj-btn--ghost" @click="fetchPackages()">
              <el-icon><Refresh /></el-icon>
              <span>刷新</span>
            </button>
          </div>
        </div>

        <SmartBizTable
          :data="packageTableRows"
          :columns="overviewColumns"
          :loading="loadingList"
          row-key="package_id"
          data-testid="visual-package-table"
        >
          <template #spuCol="{ row }">
            <AjGarmentCell
              :title="asVisualRow(row).spu_name || '标准商品款式'"
              :code="asVisualRow(row).spu_code"
              :subtitle="`V${asVisualRow(row).package_version} · ${formatHumanTime(asVisualRow(row).updated_at)}`"
            />
          </template>

          <template #fiveSlotsCol="{ row }">
            <div v-if="asVisualRow(row).spu_code" class="slots-summary-cell">
              <el-popover placement="top" :width="280" trigger="hover">
                <template #reference>
                  <span
                    class="aj-pill aj-num"
                    :class="isRowComplete(asVisualRow(row)) ? 'aj-pill--success' : 'aj-pill--warning'"
                  >
                    <span class="aj-pill__dot" aria-hidden="true" />
                    <span>{{ countOkSlots(asVisualRow(row)) }}/5 槽位齐套</span>
                  </span>
                </template>
                <div class="slots-popover-list">
                  <div>1:1 方形主图：{{ asVisualRow(row).main_1x1_ok ? `${asVisualRow(row).main_1x1_cnt} 张` : '缺失' }}</div>
                  <div>3:4 竖版主图：{{ asVisualRow(row).main_3x4_ok ? `${asVisualRow(row).main_3x4_cnt} 张` : '缺失' }}</div>
                  <div>纯白底主图：{{ asVisualRow(row).white_bg_ok ? `${asVisualRow(row).white_bg_cnt} 张` : '缺失' }}</div>
                  <div>
                    全色系规格图：{{
                      asVisualRow(row).skc_colors_ok && (asVisualRow(row).missing_skc_colors ?? []).length === 0
                        ? `${asVisualRow(row).skc_color_cnt}/${asVisualRow(row).required_skc_cnt} 色`
                        : `缺 ${(asVisualRow(row).missing_skc_colors ?? []).join('、')}`
                    }}
                  </div>
                  <div>详情页切片：{{ asVisualRow(row).detail_slices_ok ? `${asVisualRow(row).detail_slices_cnt} 张` : '缺失' }}</div>
                </div>
              </el-popover>

              <!-- 仅当缺失关键槽位时呈现精简红标 -->
              <span
                v-if="!asVisualRow(row).main_3x4_ok"
                class="aj-pill aj-pill--danger"
                :data-testid="`slot-3x4-${asVisualRow(row).spu_code}`"
              >
                <span class="aj-pill__dot" aria-hidden="true" />
                <span>缺 3:4 竖版主图</span>
              </span>

              <span
                v-for="color in asVisualRow(row).missing_skc_colors ?? []"
                :key="color"
                class="aj-pill aj-pill--danger"
                :data-testid="`missing-skc-tag-${asVisualRow(row).spu_code}-${color}`"
              >
                <span class="aj-pill__dot" aria-hidden="true" />
                <span>缺 {{ color }} SKC 图</span>
              </span>
            </div>
          </template>

          <template #craftRouteCol="{ row }">
            <StatusBadge
              :status="craftQueueBadgeTone(asVisualRow(row))"
              :label="craftQueuePillText(asVisualRow(row))"
            />
          </template>

          <template #fidelityCol="{ row }">
            <div :data-testid="`package-status-${asVisualRow(row).spu_code}`">
              <StatusBadge
                :status="fidelityConclusionTone(asVisualRow(row))"
                :pulse="!isRowComplete(asVisualRow(row))"
                :label="fidelityConclusionLabel(asVisualRow(row))"
              />
            </div>
          </template>

          <template #rowActions="{ row }">
            <div class="row-actions">
              <button
                type="button"
                class="aj-flow-link"
                @click="openStudioForSpu(asVisualRow(row).spu_code)"
              >
                保真审核
              </button>
              <button
                v-perm="'visual:package:write'"
                type="button"
                class="aj-flow-link"
                :data-testid="`rescan-btn-${asVisualRow(row).spu_code}`"
                @click="openCollectDrawer(asVisualRow(row))"
              >
                补齐重扫
              </button>
              <button
                v-if="isRowComplete(asVisualRow(row)) && canReadListings"
                type="button"
                class="aj-flow-link aj-flow-link--accent"
                :data-testid="`go-draft-btn-${asVisualRow(row).spu_code}`"
                @click="goToListingsPipeline(asVisualRow(row).spu_code)"
              >
                通过 · 去上架 →
              </button>
            </div>
          </template>
        </SmartBizTable>

        <div v-if="total > filters.page_size" class="pager-bar">
          <el-pagination
            v-model:current-page="filters.page"
            v-model:page-size="filters.page_size"
            :total="total"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            @change="() => fetchPackages()"
          />
        </div>
      </div>
    </section>

    <!-- ==================== 单屏视图 ③：人工精修队列（4 指标卡 + 5 列清爽表） ==================== -->
    <section
      v-else
      class="manual-queue-workspace"
      data-testid="manual-designer-queue-drawer"
    >
      <div v-if="manualQueueData" class="aj-kpi-grid" data-testid="manual-queue-kpis">
        <AjKpiCard
          variant="hero"
          label="人工精修待办"
          :value="manualQueueData.manual_designer_count"
          unit="款"
          delta="特殊工艺与纹理保护专席"
          delta-tone="champagne"
        />
        <AjKpiCard
          label="特殊工艺分流"
          :value="manualQueueData.non_regular_craft_count"
          unit="款"
          dot-tone="info"
          delta="镂空 / 薄纱 / 珠片 / 皮草"
          delta-tone="neutral"
        />
        <AjKpiCard
          label="纹理熔断转入"
          :value="manualQueueData.ssim_circuit_broken_count"
          unit="款"
          dot-tone="danger"
          :pulse="manualQueueData.ssim_circuit_broken_count > 0"
          delta="零重绘红线自动拦截"
          :delta-tone="manualQueueData.ssim_circuit_broken_count > 0 ? 'down' : 'neutral'"
        />
        <AjKpiCard
          label="常规AI通道已完成"
          :value="manualQueueData.ai_batch_count"
          unit="款"
          dot-tone="success"
          delta="锁纹理纯白底自动产出"
          delta-tone="up"
        />
      </div>

      <div class="aj-panel overview-table-card">
        <div class="aj-toolbar-inline overview-toolbar">
          <div>
            <h2 class="aj-section-title">设计师人工精修队列</h2>
            <span class="aj-section-sub">非常规面料工艺与高频纹理熔断款式统一由设计师人工抠图精修</span>
          </div>

          <div class="overview-filters">
            <el-input
              v-model="manualQueueFilters.keyword"
              clearable
              placeholder="按货号或款名搜索"
              style="width: 210px"
              data-testid="manual-queue-keyword-input"
              @keyup.enter="handleSearchManualQueue"
            />
            <el-select
              v-model="manualQueueFilters.craft_tag"
              clearable
              placeholder="全部面料工艺"
              style="width: 165px"
              data-testid="manual-queue-craft-filter"
              @change="handleSearchManualQueue"
            >
              <el-option label="镂空蕾丝" value="HOLLOW_LACE" />
              <el-option label="透明薄纱" value="SHEER_MESH" />
              <el-option label="珠片反光" value="SEQUIN_REFLECT" />
              <el-option label="复杂皮草" value="FUR_COMPLEX" />
              <el-option label="常规款熔断" value="REGULAR" />
            </el-select>
            <el-checkbox
              v-model="manualQueueFilters.only_circuit_broken"
              data-testid="manual-queue-ssim-only-switch"
              @change="handleSearchManualQueue"
            >
              仅看纹理熔断
            </el-checkbox>
            <button
              type="button"
              class="aj-btn aj-btn--ghost"
              data-testid="manual-queue-refresh-btn"
              @click="fetchManualDesignerQueue"
            >
              <el-icon><Refresh /></el-icon>
              <span>刷新</span>
            </button>
          </div>
        </div>

        <el-alert
          v-if="manualQueueError"
          :title="manualQueueError"
          type="error"
          show-icon
          style="margin-bottom: 16px"
        />

        <SmartBizTable
          :data="manualQueueTableRows"
          :columns="manualQueueColumns"
          :loading="manualQueueLoading"
          row-key="package_id"
          data-testid="manual-designer-queue-table"
        >
          <template #mqSpuCol="{ row }">
            <AjGarmentCell
              :title="asManualQueueRow(row).spu_name || '标准商品款式'"
              :code="asManualQueueRow(row).spu_code"
              :subtitle="formatHumanTime(asManualQueueRow(row).updated_at)"
            />
          </template>

          <template #mqCraftCol="{ row }">
            <StatusBadge
              :status="
                isNonRegularCraftTag(asManualQueueRow(row).craft_complexity_tag) ? 'violet' : 'muted'
              "
              :label="formatCleanCraft(asManualQueueRow(row).craft_complexity_tag)"
            />
          </template>

          <template #mqReasonCol="{ row }">
            <div class="mq-reason-cell">
              <StatusBadge
                v-if="asManualQueueRow(row).ssim_circuit_broken"
                status="danger"
                pulse
                label="纹理熔断"
              />
              <StatusBadge
                v-else-if="asManualQueueRow(row).degraded_to_manual"
                status="warning"
                label="超时转人工"
              />
              <span class="mq-reason-text">
                {{ asManualQueueRow(row).routing_reason || '特殊工艺或纹理保护转人工精修' }}
              </span>
            </div>
          </template>

          <template #mqMetricCol="{ row }">
            <div class="mq-metric-cell aj-num">
              <span>色差 {{ asManualQueueRow(row).measured_delta_e ?? '—' }}</span>
              <span>纹理 {{ asManualQueueRow(row).texture_ssim_score ?? '—' }}</span>
            </div>
          </template>

          <template #mqActionsCol="{ row }">
            <button
              type="button"
              class="aj-flow-link aj-flow-link--accent"
              :data-testid="`inspect-manual-queue-btn-${asManualQueueRow(row).spu_code}`"
              @click="handleInspectManualQueueSpu(asManualQueueRow(row).spu_code)"
            >
              进入工作室 →
            </button>
          </template>
        </SmartBizTable>

        <div
          v-if="manualQueueData && manualQueueData.total > manualQueueFilters.page_size"
          class="pager-bar"
        >
          <el-pagination
            v-model:current-page="manualQueueFilters.page"
            v-model:page-size="manualQueueFilters.page_size"
            :total="manualQueueData.total"
            :page-sizes="[20, 50]"
            layout="total, prev, pager, next"
            @change="fetchManualDesignerQueue"
          />
        </div>
      </div>
    </section>

    <!-- 按货号归集五槽位素材抽屉 -->
    <el-drawer
      v-model="collectDrawerVisible"
      title="归集五槽位视觉素材包"
      size="620px"
      destroy-on-close
      data-testid="visual-collect-drawer"
    >
      <div v-if="notActiveBlockError" class="not-active-banner" data-testid="spu-not-active-banner">
        <div class="not-active-head">
          <span>关联商品主档尚未激活生效，无法归集素材</span>
          <button
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            @click="goToProductMaster(collectForm.spu_code)"
          >
            去商品主档激活 ↗
          </button>
        </div>
        <p>{{ notActiveBlockError.message }}</p>
        <div v-if="notActiveBlockError.inactive_spu_codes.length > 0" class="blocked-spu-chips">
          <StatusBadge
            v-for="code in notActiveBlockError.inactive_spu_codes"
            :key="code"
            status="danger"
            pulse
            :label="code"
          />
        </div>
      </div>

      <el-alert
        v-if="collectError"
        :title="collectError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />

      <el-form label-position="top">
        <el-form-item label="归集方式">
          <el-radio-group v-model="collectForm.mode" @change="markDirty">
            <el-radio-button value="STRUCTURED">按五槽位结构化录入</el-radio-button>
            <el-radio-button value="PREFIX_SCAN">对象存储目录自动扫描</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <div class="form-row-2">
          <el-form-item label="款式货号" required>
            <el-input
              v-model="collectForm.spu_code"
              placeholder="例如 SPU-2026AW-088"
              data-testid="collect-spu-input"
              @input="markDirty"
            />
          </el-form-item>
          <el-form-item label="归集批次号">
            <el-input
              v-model="collectForm.batch_no"
              placeholder="例如 BATCH-20261225"
              @input="markDirty"
            />
          </el-form-item>
        </div>

        <template v-if="collectForm.mode === 'PREFIX_SCAN'">
          <el-form-item label="对象存储目录前缀" required>
            <el-input
              v-model="collectForm.storage_prefix"
              placeholder="例如 visual/SPU-2026AW-088/"
              data-testid="collect-prefix-input"
              @input="markDirty"
            />
          </el-form-item>
        </template>

        <template v-else>
          <el-divider content-position="left">① 1:1 方形主图（≥ 800×800）</el-divider>
          <el-form-item label="1:1 主图地址">
            <el-input
              v-model="collectForm.main_1x1_url"
              placeholder="输入 1:1 方形主图地址"
              @input="markDirty"
            />
          </el-form-item>
          <div class="form-row-2">
            <el-form-item label="宽度 (px)">
              <el-input-number v-model="collectForm.main_1x1_width" :min="100" @change="markDirty" />
            </el-form-item>
            <el-form-item label="高度 (px)">
              <el-input-number v-model="collectForm.main_1x1_height" :min="100" @change="markDirty" />
            </el-form-item>
          </div>

          <el-divider content-position="left">② 3:4 竖版主图（≥ 750×1000，缺项禁上架）</el-divider>
          <el-form-item label="3:4 竖版主图地址">
            <el-input
              v-model="collectForm.main_3x4_url"
              placeholder="输入 3:4 竖版主图地址"
              data-testid="collect-3x4-url-input"
              @input="markDirty"
            />
          </el-form-item>
          <div class="form-row-2">
            <el-form-item label="宽度 (px)">
              <el-input-number v-model="collectForm.main_3x4_width" :min="100" @change="markDirty" />
            </el-form-item>
            <el-form-item label="高度 (px)">
              <el-input-number v-model="collectForm.main_3x4_height" :min="100" @change="markDirty" />
            </el-form-item>
          </div>

          <el-divider content-position="left">③ 纯白底主图</el-divider>
          <el-form-item label="纯白底主图地址">
            <el-input
              v-model="collectForm.white_bg_url"
              placeholder="输入纯白底主图地址"
              @input="markDirty"
            />
          </el-form-item>

          <el-divider content-position="left">④ 全色系规格图（须覆盖全部在售颜色）</el-divider>
          <div v-for="(skc, idx) in collectForm.skc_rows" :key="idx" class="skc-input-row">
            <el-input
              v-model="skc.color_name"
              placeholder="颜色（如 藏青色）"
              style="width: 150px"
              :data-testid="`collect-skc-color-${idx}`"
              @input="markDirty"
            />
            <el-input
              v-model="skc.url"
              placeholder="对应颜色规格图地址"
              style="flex: 1"
              :data-testid="`collect-skc-url-${idx}`"
              @input="markDirty"
            />
            <el-button
              :icon="Delete"
              circle
              plain
              type="danger"
              :disabled="collectForm.skc_rows.length <= 1"
              @click="removeSkcRow(idx)"
            />
          </div>
          <el-button plain :icon="Plus" style="margin-bottom: 14px" @click="addSkcRow">
            新增颜色规格图
          </el-button>

          <el-divider content-position="left">⑤ 详情页切片</el-divider>
          <el-form-item label="详情切片地址（每行 1 张）">
            <el-input
              v-model="collectForm.detail_slices_text"
              type="textarea"
              :rows="3"
              placeholder="每行粘贴一张详情页切片地址"
              @input="markDirty"
            />
          </el-form-item>
          <div class="checkbox-row">
            <el-checkbox v-model="collectForm.has_size_chart_slice" @change="markDirty">
              详情切片包含标准尺码表
            </el-checkbox>
            <el-checkbox v-model="collectForm.create_new_version" @change="markDirty">
              升版生成新素材包版本
            </el-checkbox>
          </div>
        </template>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="collectDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="collecting"
            data-testid="submit-collect-btn"
            @click="handleSubmitCollect"
          >
            保存并校验五槽位齐套
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 批量生成锁纹理白底图抽屉 -->
    <el-drawer
      v-model="batchWhiteBgVisible"
      title="批量生成锁纹理白底图"
      size="560px"
      data-testid="batch-white-bg-drawer"
    >
      <el-alert
        v-if="batchWhiteBgError"
        :title="batchWhiteBgError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <el-form-item label="选择待处理款式（常规款自动生成纯白底，特殊工艺自动分流人工精修）">
          <el-checkbox-group v-model="batchWhiteBgForm.selected_spus">
            <div class="batch-spu-list">
              <el-checkbox v-for="item in packages" :key="item.spu_code" :value="item.spu_code">
                {{ item.spu_code }} · {{ item.spu_name }}
              </el-checkbox>
            </div>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="追加其他款式货号（选填，逗号或换行分隔）">
          <el-input
            v-model="batchWhiteBgForm.extra_spus_text"
            type="textarea"
            :rows="2"
            placeholder="例如 SPU-2026AW-088, SPU-2026AW-099"
          />
        </el-form-item>
        <div class="form-row-2">
          <el-form-item label="全局曝光微调 EV（选填，-1.50 ~ 1.50）">
            <el-input v-model="batchWhiteBgForm.exposure_ev" placeholder="留空沿用光影基准" />
          </el-form-item>
          <el-form-item label="执行方式">
            <el-switch
              v-model="batchWhiteBgForm.async_mode"
              active-text="后台异步队列"
              inactive-text="即时同步返回"
              data-testid="batch-white-bg-async-switch"
            />
          </el-form-item>
        </div>
      </el-form>

      <div
        v-if="batchWhiteBgResult"
        class="batch-result-box"
        data-testid="batch-white-bg-result-summary"
      >
        <div class="batch-result-tags">
          <StatusBadge
            status="success"
            :label="`AI 完成 ${batchWhiteBgResult.ai_completed_count}`"
          />
          <StatusBadge
            status="violet"
            :label="`转人工 ${batchWhiteBgResult.routed_manual_count + batchWhiteBgResult.degraded_manual_count}`"
          />
          <StatusBadge
            v-if="batchWhiteBgResult.queued_async_count > 0"
            status="info"
            :label="`后台入队 ${batchWhiteBgResult.queued_async_count}`"
          />
          <StatusBadge
            v-if="batchWhiteBgResult.blocked_count > 0"
            status="danger"
            :label="`拦截 ${batchWhiteBgResult.blocked_count}`"
          />
        </div>
        <div
          v-for="item in batchWhiteBgResult.results"
          :key="item.spu_code"
          class="batch-result-row"
        >
          <span class="batch-spu-code aj-num">{{ item.spu_code }}</span>
          <span v-if="!item.ok" class="batch-err-text">{{ item.error_msg }}</span>
          <span v-else>
            {{ item.white_bg_route_mode === 'MANUAL_DESIGNER' ? '已转人工精修' : '常规AI通道已完成' }}
            <template v-if="item.routing_reason"> · {{ item.routing_reason }}</template>
          </span>
        </div>
      </div>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="batchWhiteBgVisible = false">关闭</el-button>
          <el-button
            type="primary"
            :loading="batchWhiteBgRunning"
            data-testid="submit-batch-white-bg-btn"
            @click="handleSubmitBatchWhiteBg"
          >
            开始批量生成
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
/* 保真工作室左 250px 款式队列 + 右英雄画布 */
.studio-split-grid {
  display: grid;
  grid-template-columns: 250px minmax(0, 1fr);
  gap: var(--aj-section-gap, 24px);
  align-items: start;
}

.spu-queue-panel {
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.spu-queue-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.queue-filter-trigger {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 28px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.queue-filter-trigger:hover {
  background-color: var(--aj-surface-hover, #faf9f7);
  color: var(--aj-ink, #1f1f1f);
}

.popover-filter-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.popover-filter-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.spu-queue-empty {
  padding: 28px 12px;
  text-align: center;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-3, #78736b);
}

.spu-queue-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  max-height: 640px;
  overflow-y: auto;
}

.spu-queue-card {
  width: 100%;
  text-align: left;
  padding: 12px;
  border-radius: 12px;
  border: 1px solid var(--aj-line-subtle, #ece9e4);
  background-color: var(--aj-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 10px;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    box-shadow var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.spu-queue-card:hover {
  background-color: var(--aj-surface-hover, #faf9f7);
  border-color: var(--aj-line-strong, #d6d2cb);
}

.spu-queue-card.is-selected {
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border-color: var(--aj-line-strong, #d6d2cb);
  box-shadow: var(--aj-e1);
}

.queue-card-bottom {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.five-tiny-dots {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.tiny-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.tiny-dot.is-ok {
  background-color: var(--aj-emerald, #00a67e);
}

.tiny-dot.is-err {
  background-color: var(--aj-risk-high, #e5484d);
}

.detail-panel {
  min-width: 0;
}

.studio-empty-state {
  padding: 80px 24px;
  text-align: center;
  color: var(--aj-ink-3, #78736b);
  font-size: var(--aj-fs-body, 14px);
}

/* 齐套总览与人工精修单视图容器 */
.overview-workspace,
.manual-queue-workspace {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap, 24px);
}

.collect-bar-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.overview-table-card {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.overview-toolbar {
  padding-bottom: 4px;
}

.overview-filters {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.slots-summary-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.slots-popover-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  flex-wrap: wrap;
}

.pager-bar {
  margin-top: 8px;
  display: flex;
  justify-content: flex-end;
}

.mq-reason-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mq-reason-text {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2, #5f5a53);
}

.mq-metric-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
}

/* 抽屉内样式 */
.not-active-banner {
  padding: 14px 16px;
  margin-bottom: 14px;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.3);
  border-radius: var(--aj-r-md, 10px);
  color: var(--aj-risk-high-ink, #b42318);
  font-size: var(--aj-fs-label, 13px);
}

.not-active-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-weight: 500;
}

.not-active-banner p {
  margin: 6px 0 0;
}

.blocked-spu-chips {
  margin-top: 8px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.skc-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
}

.checkbox-row {
  display: flex;
  gap: 16px;
  margin-top: 8px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

.batch-spu-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.batch-result-box {
  margin-top: 16px;
  padding: 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.batch-result-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.batch-result-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2, #5f5a53);
}

.batch-spu-code {
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.batch-err-text {
  color: var(--aj-risk-high-ink, #b42318);
}

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

@media (max-width: 1080px) {
  .studio-split-grid {
    grid-template-columns: 1fr;
  }
}
</style>
