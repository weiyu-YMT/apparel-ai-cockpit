<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { Check, Close, Delete, FolderOpened, Plus, Refresh, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  collectVisualPackages,
  extractSpuNotActiveError,
  formatCraftTagLabel,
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
import SmartBizTable from '@/components/SmartBizTable.vue'
import VisualColorFidelityPane from '@/components/VisualColorFidelityPane.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

interface SkcColorInputRow {
  color_name: string
  url: string
  extraMeta?: Partial<VisualAssetMeta>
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

const router = useRouter()
const authStore = useAuthStore()

const canWritePackage = computed<boolean>(() => authStore.hasPerm('visual:package:write'))
const canRunWhiteBg = computed<boolean>(() =>
  authStore.hasPerm(['visual:white_bg:run', 'visual:package:write']),
)
const canReadListings = computed<boolean>(() => authStore.hasPerm('ops:listing:read'))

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

// 归集抽屉状态 (API-017)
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

// 严格白名单列（0 采购成本 / 0 结算条款）
const tableColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '货号与素材版本', width: 190, fixed: 'left', slotName: 'spuCol' },
  { prop: 'main_1x1_ok', label: '① 1:1 主图', width: 118, align: 'center', slotName: 'slot1x1' },
  { prop: 'main_3x4_ok', label: '② 3:4 竖版主图', width: 138, align: 'center', slotName: 'slot3x4' },
  { prop: 'white_bg_ok', label: '③ 纯白底图', width: 112, align: 'center', slotName: 'slotWhiteBg' },
  { prop: 'skc_colors_ok', label: '④ 全 SKC 颜色图', minWidth: 190, slotName: 'slotSkc' },
  { prop: 'detail_slices_ok', label: '⑤ 详情页切片', width: 128, align: 'center', slotName: 'slotDetail' },
  { prop: 'package_complete_status', label: '齐套准入结论', minWidth: 180, slotName: 'completeStatus' },
  { prop: 'actions', label: '操作', width: 185, fixed: 'right', slotName: 'rowActions' },
]

const packageTableRows = computed<Record<string, unknown>[]>(
  () => packages.value as unknown as Record<string, unknown>[],
)

function asVisualRow(row: Record<string, unknown>): VisualPackageSummary {
  return row as unknown as VisualPackageSummary
}

const completeCount = computed<number>(
  () => packages.value.filter((item) => isRowComplete(item)).length,
)
const incompleteCount = computed<number>(() => packages.value.length - completeCount.value)
const blockedSlotCount = computed<number>(
  () =>
    packages.value.filter(
      (item) => !item.main_3x4_ok || item.missing_skc_colors.length > 0,
    ).length,
)

function markDirty(): void {
  collectDirty.value = true
}

function isRowComplete(row: VisualPackageSummary): boolean {
  return row.is_complete || row.package_complete_status === 'COMPLETE'
}

function formatSlotName(code: string): string {
  const map: Record<string, string> = {
    MAIN_1X1: '缺 1:1 主图',
    MAIN_3X4: '缺 3:4 竖版主图',
    WHITE_BG: '缺纯白底图',
    SKC_COLOR_IMGS: '缺 SKC 颜色图',
    DETAIL_SLICES: '缺详情页切片',
  }
  return map[code] ?? code
}

async function fetchPackages(): Promise<void> {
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
    if (data.records.length > 0 && !selectedSpuCode.value) {
      const firstSpu = data.records[0]?.spu_code
      if (firstSpu) {
        await selectSpu(firstSpu)
      }
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载五槽位素材齐套库失败'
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

      // 1. 回填 1:1 主图（保留首张元数据与其余附加图）
      const parsed1x1 = (fullDetail.main_1x1_urls_json || [])
        .map(parseAssetMeta)
        .filter((item): item is VisualAssetMeta => item !== null)
      if (parsed1x1.length > 0 && parsed1x1[0]) {
        collectForm.main_1x1_url = parsed1x1[0].url
        collectForm.main_1x1_width = parsed1x1[0].width ?? 1000
        collectForm.main_1x1_height = parsed1x1[0].height ?? 1000
        collectForm.extra_main_1x1_assets = parsed1x1.slice(1)
      }

      // 2. 回填 3:4 竖版主图
      const parsed3x4 = (fullDetail.main_3x4_urls_json || [])
        .map(parseAssetMeta)
        .filter((item): item is VisualAssetMeta => item !== null)
      if (parsed3x4.length > 0 && parsed3x4[0]) {
        collectForm.main_3x4_url = parsed3x4[0].url
        collectForm.main_3x4_width = parsed3x4[0].width ?? 900
        collectForm.main_3x4_height = parsed3x4[0].height ?? 1200
        collectForm.extra_main_3x4_assets = parsed3x4.slice(1)
      }

      // 3. 回填纯白底图（保留额外白底图键）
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

      // 4. 回填已有 SKC 颜色图，并追加缺失颜色空行供补齐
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

      // 5. 回填已有详情页切片 URL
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
    collectError.value = '请填写目标 SPU 货号'
    return
  }

  let payload: VisualPackageCollectRequest
  if (collectForm.mode === 'PREFIX_SCAN') {
    const prefix = collectForm.storage_prefix.trim()
    if (!prefix) {
      collectError.value = 'MinIO 目录前缀模式须填写目录路径（例如 visual/SPU-2026AW-088/）'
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
        `归集完成：${result.complete_count} 款齐套，${result.incomplete_count} 款未齐套（禁上架，已标红缺项）`,
      )
    } else {
      ElMessage.success(`归集完成：${result.complete_count} 款五槽位全部齐套，可流转生成四渠道草稿`)
    }

    await fetchPackages()
    await selectSpu(spuCode)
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
  void router.push({
    path: '/listings/pipeline',
    query: spuCode ? { spu_code: spuCode } : undefined,
  })
}

// DEV-030 设计师人工精修队列抽屉 (GET /v1/visual/white-bg/manual-queue)
const manualQueueVisible = ref<boolean>(false)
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

const manualQueueColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '货号与款名', width: 175, slotName: 'mqSpuCol' },
  { prop: 'craft_complexity_tag', label: '工艺分类', width: 165, slotName: 'mqCraftCol' },
  { prop: 'routing_reason', label: '分流/熔断依据', minWidth: 200, slotName: 'mqReasonCol' },
  { prop: 'texture_ssim_score', label: 'ΔE / SSIM', width: 135, slotName: 'mqMetricCol' },
  { prop: 'actions', label: '操作', width: 115, fixed: 'right', slotName: 'mqActionsCol' },
]

const manualQueueTableRows = computed<Record<string, unknown>[]>(
  () => (manualQueueData.value?.records ?? []) as unknown as Record<string, unknown>[],
)

function asManualQueueRow(row: Record<string, unknown>): ManualDesignerQueueRecord {
  return row as unknown as ManualDesignerQueueRecord
}

// DEV-030 批量白底图生成抽屉 (POST /v1/visual/white-bg/batch-run)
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
    manualQueueError.value = err instanceof Error ? err.message : '加载设计师人工精修队列失败'
  } finally {
    manualQueueLoading.value = false
  }
}

function openManualQueueDrawer(): void {
  manualQueueVisible.value = true
  manualQueueFilters.page = 1
  void fetchManualDesignerQueue()
}

function handleSearchManualQueue(): void {
  manualQueueFilters.page = 1
  void fetchManualDesignerQueue()
}

async function handleInspectManualQueueSpu(spuCode: string): Promise<void> {
  manualQueueVisible.value = false
  await selectSpu(spuCode)
}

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
    batchWhiteBgError.value = '请至少选择或输入 1 个 SPU 货号'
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
      `批量白底图完成：AI完成 ${res.ai_completed_count} 款，转人工 ${res.routed_manual_count + res.degraded_manual_count} 款，拦截 ${res.blocked_count} 款`,
    )
    await fetchPackages()
    if (selectedSpuCode.value && spuCodes.includes(selectedSpuCode.value)) {
      await selectSpu(selectedSpuCode.value)
    }
  } catch (err: unknown) {
    batchWhiteBgError.value = err instanceof Error ? err.message : '批量白底图流水线执行失败'
  } finally {
    batchWhiteBgRunning.value = false
  }
}

async function handleColorFidelityUpdated(spuCode: string): Promise<void> {
  await fetchPackages()
  await selectSpu(spuCode)
}

onMounted(() => {
  void fetchPackages()
})
</script>

<template>
  <div class="visual-package-page" data-testid="visual-package-page">
    <!-- 顶部标题与核心操作 -->
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-008</span>
          <span class="rule-badge">RULE-018 五槽位硬性齐套 · 缺 3:4 或任一 SKC 图禁上架</span>
        </div>
        <h2 class="page-title">五槽位视觉素材齐套库</h2>
        <p class="page-subtitle">
          自动校验单款 1:1 主图（≥800×800）、3:4 竖版主图（≥750×1000）、纯白底图、全部在售 SKC 颜色图与详情页切片；未齐套素材包硬性拦截流入多渠道上架草稿。
        </p>
      </div>
      <div class="hero-actions">
        <el-button
          v-perm="'visual:package:write'"
          type="primary"
          :icon="FolderOpened"
          data-testid="open-collect-drawer-btn"
          @click="openCollectDrawer()"
        >
          按货号归集五槽位素材
        </el-button>
        <el-button
          v-if="canRunWhiteBg"
          type="success"
          plain
          data-testid="open-batch-white-bg-btn"
          @click="openBatchWhiteBgDrawer"
        >
          批量锁纹理白底图 (API-018)
        </el-button>
        <el-button
          type="warning"
          plain
          data-testid="open-manual-queue-btn"
          @click="openManualQueueDrawer"
        >
          人工精修队列 (20%非常规/熔断)
        </el-button>
        <el-button
          v-if="canReadListings"
          plain
          data-testid="goto-listings-pipeline-btn"
          @click="goToListingsPipeline()"
        >
          前往四渠道上架流水线
        </el-button>
      </div>
    </section>

    <!-- 关键齐套统计卡 -->
    <section class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-label">当前页素材包总数</div>
        <div class="kpi-value">{{ packages.length }}</div>
        <div class="kpi-desc">数据库累计 {{ total }} 款</div>
      </div>
      <div class="kpi-card kpi-card--success">
        <div class="kpi-label">五槽位已齐套 (COMPLETE)</div>
        <div class="kpi-value" data-testid="kpi-complete-count">{{ completeCount }}</div>
        <div class="kpi-desc">允许流转至 PAGE-009 生成四渠道草稿</div>
      </div>
      <div class="kpi-card kpi-card--danger">
        <div class="kpi-label">未齐套禁上架 (INCOMPLETE)</div>
        <div class="kpi-value" data-testid="kpi-incomplete-count">{{ incompleteCount }}</div>
        <div class="kpi-desc">缺项未补齐前系统强制阻止上架</div>
      </div>
      <div class="kpi-card kpi-card--warn">
        <div class="kpi-label">缺 3:4 主图或 SKC 颜色图</div>
        <div class="kpi-value" data-testid="kpi-critical-missing-count">{{ blockedSlotCount }}</div>
        <div class="kpi-desc">TC-018 重点拦截槽位</div>
      </div>
    </section>

    <!-- 最近一次归集结果速报 -->
    <section
      v-if="lastCollectResult"
      class="collect-result-banner"
      data-testid="last-collect-result-banner"
    >
      <div class="banner-header">
        <strong>最近归集批次：{{ lastCollectResult.batch_no || '实时归集' }}</strong>
        <el-tag type="success" size="small">齐套 {{ lastCollectResult.complete_count }}</el-tag>
        <el-tag v-if="lastCollectResult.incomplete_count > 0" type="danger" size="small">
          未齐套禁上架 {{ lastCollectResult.incomplete_count }}
        </el-tag>
      </div>
      <div class="banner-items">
        <div
          v-for="item in lastCollectResult.results"
          :key="`${item.spu_code}-${item.package_version}`"
          class="banner-item-chip"
          :class="item.is_complete ? 'chip-ok' : 'chip-missing'"
        >
          <span class="chip-spu">{{ item.spu_code }} (V{{ item.package_version }})</span>
          <span v-if="item.is_complete">五槽位全部齐套</span>
          <span v-else>
            未齐套：
            {{ item.missing_slots.map(formatSlotName).join('、') }}
            <template v-if="item.missing_skc_colors.length > 0">
              （缺 {{ item.missing_skc_colors.join('、') }} SKC 图）
            </template>
          </span>
        </div>
      </div>
    </section>

    <!-- 筛选栏 -->
    <section class="filter-bar">
      <el-input
        v-model="filters.keyword"
        placeholder="按标准货号 SPU 或款名检索"
        clearable
        style="width: 260px"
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
        style="width: 170px"
        data-testid="visual-status-filter"
        @change="handleSearch"
      >
        <el-option label="已齐套 (COMPLETE)" value="COMPLETE" />
        <el-option label="未齐套禁上架 (INCOMPLETE)" value="INCOMPLETE" />
      </el-select>
      <el-button type="primary" plain :icon="Search" @click="handleSearch">查询</el-button>
      <el-button plain :icon="Refresh" @click="handleResetFilters">一键清空筛选</el-button>
    </section>

    <el-alert
      v-if="listError"
      :title="listError"
      type="error"
      show-icon
      closable
      style="margin-bottom: 12px"
    />

    <!-- 五槽位齐套矩阵表 (SmartBizTable 0 成本字段) -->
    <section class="matrix-card">
      <SmartBizTable
        :data="packageTableRows"
        :columns="tableColumns"
        :loading="loadingList"
        row-key="package_id"
        data-testid="visual-package-table"
      >
        <template #spuCol="{ row }">
          <div class="spu-cell">
            <div class="spu-code-line">
              <strong class="spu-code">{{ asVisualRow(row).spu_code }}</strong>
              <el-tag size="small" effect="plain">V{{ asVisualRow(row).package_version }}</el-tag>
            </div>
            <div class="spu-name">{{ asVisualRow(row).spu_name || '标准款号' }}</div>
          </div>
        </template>

        <template #slot1x1="{ row }">
          <span
            class="slot-pill"
            :class="asVisualRow(row).main_1x1_ok ? 'slot-pill--ok' : 'slot-pill--missing'"
            :data-testid="`slot-1x1-${asVisualRow(row).spu_code}`"
          >
            <el-icon><Check v-if="asVisualRow(row).main_1x1_ok" /><Close v-else /></el-icon>
            {{ asVisualRow(row).main_1x1_ok ? `OK (${asVisualRow(row).main_1x1_cnt})` : 'MISSING' }}
          </span>
        </template>

        <template #slot3x4="{ row }">
          <span
            class="slot-pill"
            :class="asVisualRow(row).main_3x4_ok ? 'slot-pill--ok' : 'slot-pill--missing'"
            :data-testid="`slot-3x4-${asVisualRow(row).spu_code}`"
          >
            <el-icon><Check v-if="asVisualRow(row).main_3x4_ok" /><Close v-else /></el-icon>
            {{ asVisualRow(row).main_3x4_ok ? `OK (${asVisualRow(row).main_3x4_cnt})` : '缺 3:4 竖版主图' }}
          </span>
        </template>

        <template #slotWhiteBg="{ row }">
          <div class="whitebg-slot-cell">
            <span
              class="slot-pill"
              :class="asVisualRow(row).white_bg_ok ? 'slot-pill--ok' : 'slot-pill--missing'"
              :data-testid="`slot-whitebg-${asVisualRow(row).spu_code}`"
            >
              <el-icon><Check v-if="asVisualRow(row).white_bg_ok" /><Close v-else /></el-icon>
              {{ asVisualRow(row).white_bg_ok ? `OK (${asVisualRow(row).white_bg_cnt})` : 'MISSING' }}
            </span>
            <el-tag
              v-if="asVisualRow(row).ssim_circuit_broken"
              type="danger"
              size="small"
              effect="plain"
            >
              SSIM熔断
            </el-tag>
            <el-tag
              v-else-if="asVisualRow(row).white_bg_route_mode === 'MANUAL_DESIGNER'"
              type="warning"
              size="small"
              effect="plain"
            >
              人工精修
            </el-tag>
          </div>
        </template>

        <template #slotSkc="{ row }">
          <div class="skc-slot-cell" :data-testid="`slot-skc-${asVisualRow(row).spu_code}`">
            <span
              class="slot-pill"
              :class="asVisualRow(row).skc_colors_ok && asVisualRow(row).missing_skc_colors.length === 0 ? 'slot-pill--ok' : 'slot-pill--missing'"
            >
              <el-icon>
                <Check v-if="asVisualRow(row).skc_colors_ok && asVisualRow(row).missing_skc_colors.length === 0" />
                <Close v-else />
              </el-icon>
              {{
                asVisualRow(row).skc_colors_ok && asVisualRow(row).missing_skc_colors.length === 0
                  ? `全 SKC 已齐套 (${asVisualRow(row).skc_color_cnt}/${asVisualRow(row).required_skc_cnt})`
                  : `缺 ${asVisualRow(row).missing_skc_colors.join('、')} SKC 图`
              }}
            </span>
            <div v-if="asVisualRow(row).missing_skc_colors.length > 0" class="missing-skc-tags">
              <el-tag
                v-for="color in asVisualRow(row).missing_skc_colors"
                :key="color"
                type="danger"
                size="small"
                effect="plain"
                :data-testid="`missing-skc-tag-${asVisualRow(row).spu_code}-${color}`"
              >
                缺 {{ color }} SKC 图
              </el-tag>
            </div>
          </div>
        </template>

        <template #slotDetail="{ row }">
          <span
            class="slot-pill"
            :class="asVisualRow(row).detail_slices_ok ? 'slot-pill--ok' : 'slot-pill--missing'"
            :data-testid="`slot-detail-${asVisualRow(row).spu_code}`"
          >
            <el-icon><Check v-if="asVisualRow(row).detail_slices_ok" /><Close v-else /></el-icon>
            {{ asVisualRow(row).detail_slices_ok ? `OK (${asVisualRow(row).detail_slices_cnt}张)` : 'MISSING' }}
          </span>
        </template>

        <template #completeStatus="{ row }">
          <div class="complete-status-cell" :data-testid="`package-status-${asVisualRow(row).spu_code}`">
            <el-tag
              :type="isRowComplete(asVisualRow(row)) ? 'success' : 'danger'"
              effect="dark"
              size="small"
            >
              {{ isRowComplete(asVisualRow(row)) ? 'COMPLETE · 已齐套' : 'INCOMPLETE · 未齐套禁上架' }}
            </el-tag>
            <div v-if="!isRowComplete(asVisualRow(row))" class="incomplete-hint">
              {{
                asVisualRow(row).slot_issues.length > 0
                  ? asVisualRow(row).slot_issues.join('；')
                  : asVisualRow(row).missing_slots.map(formatSlotName).join('；')
              }}
            </div>
          </div>
        </template>

        <template #rowActions="{ row }">
          <div class="row-actions">
            <el-button link type="primary" size="small" @click="selectSpu(asVisualRow(row).spu_code)">
              查看明细
            </el-button>
            <el-button
              v-perm="'visual:package:write'"
              link
              type="warning"
              size="small"
              :data-testid="`rescan-btn-${asVisualRow(row).spu_code}`"
              @click="openCollectDrawer(asVisualRow(row))"
            >
              补齐重扫
            </el-button>
            <el-button
              v-if="isRowComplete(asVisualRow(row)) && canReadListings"
              link
              type="success"
              size="small"
              :data-testid="`go-draft-btn-${asVisualRow(row).spu_code}`"
              @click="goToListingsPipeline(asVisualRow(row).spu_code)"
            >
              去建草稿
            </el-button>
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
          @change="fetchPackages"
        />
      </div>
    </section>

    <!-- 选中 SPU 五槽位详情卡 -->
    <section
      v-if="selectedSpuCode"
      class="detail-panel"
      data-testid="visual-package-detail-panel"
    >
      <div class="detail-header">
        <div>
          <h3>
            单款五槽位素材明细：{{ selectedSpuCode }}
            <el-tag
              v-if="detail"
              :type="isRowComplete(detail) ? 'success' : 'danger'"
              size="small"
              effect="dark"
              style="margin-left: 8px"
            >
              {{ isRowComplete(detail) ? 'COMPLETE 已齐套' : 'INCOMPLETE 未齐套禁上架' }}
            </el-tag>
          </h3>
          <p v-if="detail" class="detail-meta">
            {{ detail.spu_name }} · 版本 V{{ detail.package_version }} · 尺码表切片：
            {{ detail.has_size_chart_slice ? '已包含' : '未标记' }} · 色差状态：{{ detail.color_audit_status }}
          </p>
        </div>
        <el-button
          v-if="detail && canWritePackage"
          type="primary"
          plain
          size="small"
          @click="openCollectDrawer(detail)"
        >
          追加/补齐此款素材
        </el-button>
      </div>

      <el-alert v-if="detailError" :title="detailError" type="error" show-icon />
      <el-skeleton v-else-if="loadingDetail" :rows="3" animated />
      <div v-else-if="detail" class="five-slots-grid">
        <div class="slot-detail-card" :class="detail.main_1x1_ok ? 'card-ok' : 'card-missing'">
          <div class="slot-card-title">① 1:1 方形主图</div>
          <div class="slot-card-status">{{ detail.main_1x1_ok ? '校验通过 (≥800×800)' : '缺失或不合规' }}</div>
          <div class="slot-card-count">已归集 {{ detail.main_1x1_cnt }} 张</div>
        </div>
        <div class="slot-detail-card" :class="detail.main_3x4_ok ? 'card-ok' : 'card-missing'">
          <div class="slot-card-title">② 3:4 竖版主图</div>
          <div class="slot-card-status">
            {{ detail.main_3x4_ok ? '校验通过 (≥750×1000)' : '缺 3:4 竖版主图（禁上架）' }}
          </div>
          <div class="slot-card-count">已归集 {{ detail.main_3x4_cnt }} 张</div>
        </div>
        <div class="slot-detail-card" :class="detail.white_bg_ok ? 'card-ok' : 'card-missing'">
          <div class="slot-card-title">③ 纯白底图</div>
          <div class="slot-card-status">{{ detail.white_bg_ok ? '校验通过' : '缺失纯白底图' }}</div>
          <div class="slot-card-count">
            路由：{{ detail.white_bg_route_mode }} · 已归集 {{ detail.white_bg_cnt }} 张
          </div>
        </div>
        <div
          class="slot-detail-card"
          :class="detail.skc_colors_ok && detail.missing_skc_colors.length === 0 ? 'card-ok' : 'card-missing'"
        >
          <div class="slot-card-title">④ 全 SKC 颜色图</div>
          <div class="slot-card-status">
            {{
              detail.missing_skc_colors.length === 0 && detail.skc_colors_ok
                ? '全部在售颜色齐套'
                : `缺 ${detail.missing_skc_colors.join('、')} SKC 图（禁上架）`
            }}
          </div>
          <div class="slot-card-count">
            应配颜色：{{ Object.values(detail.required_skc_map || {}).join('、') || `${detail.required_skc_cnt} 色` }}
          </div>
        </div>
        <div class="slot-detail-card" :class="detail.detail_slices_ok ? 'card-ok' : 'card-missing'">
          <div class="slot-card-title">⑤ 详情页切片</div>
          <div class="slot-card-status">{{ detail.detail_slices_ok ? '校验通过' : '缺失详情切片' }}</div>
          <div class="slot-card-count">已归集 {{ detail.detail_slices_cnt }} 张</div>
        </div>
      </div>

      <!-- DEV-026 右栏：实拍原图 WORM 保险库、叠影比对与 CIELAB ΔE2000 / SSIM 保真审核工作台 -->
      <div v-if="detail" class="fidelity-workspace-wrap">
        <VisualColorFidelityPane
          :detail="detail"
          @updated="handleColorFidelityUpdated"
        />
      </div>
    </section>

    <!-- 归集五槽位素材抽屉 (API-017) -->
    <el-drawer
      v-model="collectDrawerVisible"
      title="按货号归集五槽位视觉素材包 (API-017)"
      size="640px"
      destroy-on-close
      data-testid="visual-collect-drawer"
    >
      <div v-if="notActiveBlockError" class="not-active-banner" data-testid="spu-not-active-banner">
        <strong>42212 硬拦截：关联商品主数据尚未生效</strong>
        <p>{{ notActiveBlockError.message }}</p>
        <div v-if="notActiveBlockError.inactive_spu_codes.length > 0" class="blocked-spu-chips">
          <el-tag
            v-for="code in notActiveBlockError.inactive_spu_codes"
            :key="code"
            type="danger"
            effect="dark"
            size="small"
          >
            {{ code }}
          </el-tag>
        </div>
      </div>

      <el-alert
        v-if="collectError"
        :title="collectError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-form label-position="top">
        <el-form-item label="归集模式">
          <el-radio-group v-model="collectForm.mode" @change="markDirty">
            <el-radio-button value="STRUCTURED">按五槽位结构化录入</el-radio-button>
            <el-radio-button value="PREFIX_SCAN">MinIO 目录前缀自动扫描</el-radio-button>
          </el-radio-group>
        </el-form-item>

        <div class="form-row-2">
          <el-form-item label="标准货号 (SPU)" required>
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
          <el-form-item label="MinIO biz-assets 目录前缀" required>
            <el-input
              v-model="collectForm.storage_prefix"
              placeholder="例如 visual/SPU-2026AW-088/"
              data-testid="collect-prefix-input"
              @input="markDirty"
            />
          </el-form-item>
        </template>

        <template v-else>
          <el-divider content-position="left">① 1:1 方形主图 (≥800×800)</el-divider>
          <el-form-item label="1:1 主图 URL">
            <el-input
              v-model="collectForm.main_1x1_url"
              placeholder="minio://biz-assets/visual/SPU-088/main_1x1.jpg"
              @input="markDirty"
            />
          </el-form-item>
          <div class="form-row-2">
            <el-form-item label="宽 (px)">
              <el-input-number v-model="collectForm.main_1x1_width" :min="100" @change="markDirty" />
            </el-form-item>
            <el-form-item label="高 (px)">
              <el-input-number v-model="collectForm.main_1x1_height" :min="100" @change="markDirty" />
            </el-form-item>
          </div>

          <el-divider content-position="left">② 3:4 竖版主图 (≥750×1000，缺项禁上架)</el-divider>
          <el-form-item label="3:4 竖版主图 URL">
            <el-input
              v-model="collectForm.main_3x4_url"
              placeholder="minio://biz-assets/visual/SPU-088/main_3x4.jpg"
              data-testid="collect-3x4-url-input"
              @input="markDirty"
            />
          </el-form-item>
          <div class="form-row-2">
            <el-form-item label="宽 (px)">
              <el-input-number v-model="collectForm.main_3x4_width" :min="100" @change="markDirty" />
            </el-form-item>
            <el-form-item label="高 (px)">
              <el-input-number v-model="collectForm.main_3x4_height" :min="100" @change="markDirty" />
            </el-form-item>
          </div>

          <el-divider content-position="left">③ 纯白底图</el-divider>
          <el-form-item label="纯白底图 URL">
            <el-input
              v-model="collectForm.white_bg_url"
              placeholder="minio://biz-assets/visual/SPU-088/white_bg.png"
              @input="markDirty"
            />
          </el-form-item>

          <el-divider content-position="left">④ 全 SKC 颜色图（必须覆盖全部在售颜色）</el-divider>
          <div v-for="(skc, idx) in collectForm.skc_rows" :key="idx" class="skc-input-row">
            <el-input
              v-model="skc.color_name"
              placeholder="颜色名(如 藏青色)"
              style="width: 150px"
              :data-testid="`collect-skc-color-${idx}`"
              @input="markDirty"
            />
            <el-input
              v-model="skc.url"
              placeholder="颜色图 URL"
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
          <el-button
            size="small"
            plain
            :icon="Plus"
            style="margin-bottom: 12px"
            @click="addSkcRow"
          >
            新增 SKC 颜色图
          </el-button>

          <el-divider content-position="left">⑤ 详情页切片</el-divider>
          <el-form-item label="详情切片 URL（每行 1 张）">
            <el-input
              v-model="collectForm.detail_slices_text"
              type="textarea"
              :rows="3"
              placeholder="每行输入一张详情切片 URL"
              @input="markDirty"
            />
          </el-form-item>
          <div class="checkbox-row">
            <el-checkbox v-model="collectForm.has_size_chart_slice" @change="markDirty">
              详情切片包含标准尺码表图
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
            执行五槽位归集校验
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- DEV-030 设计师人工精修队列抽屉 (GET /v1/visual/white-bg/manual-queue) -->
    <el-drawer
      v-model="manualQueueVisible"
      title="设计师人工精修队列（20% 非常规工艺 + SSIM 熔断转人工 · REQ-022）"
      size="860px"
      data-testid="manual-designer-queue-drawer"
    >
      <div v-if="manualQueueData" class="mq-kpi-grid" data-testid="manual-queue-kpis">
        <div class="mq-kpi-card">
          <span class="mq-kpi-label">人工精修队列总数</span>
          <strong class="mq-kpi-val">{{ manualQueueData.manual_designer_count }}</strong>
        </div>
        <div class="mq-kpi-card mq-kpi-card--warn">
          <span class="mq-kpi-label">非常规工艺款 (20%)</span>
          <strong class="mq-kpi-val">{{ manualQueueData.non_regular_craft_count }}</strong>
        </div>
        <div class="mq-kpi-card mq-kpi-card--danger">
          <span class="mq-kpi-label">SSIM 熔断转人工</span>
          <strong class="mq-kpi-val">{{ manualQueueData.ssim_circuit_broken_count }}</strong>
        </div>
        <div class="mq-kpi-card mq-kpi-card--ok">
          <span class="mq-kpi-label">常规款 AI 通道 (80%)</span>
          <strong class="mq-kpi-val">{{ manualQueueData.ai_batch_count }}</strong>
        </div>
      </div>

      <div class="mq-filter-row">
        <el-input
          v-model="manualQueueFilters.keyword"
          size="small"
          clearable
          placeholder="按 SPU 货号/款名筛选"
          style="width: 190px"
          data-testid="manual-queue-keyword-input"
          @keyup.enter="handleSearchManualQueue"
        />
        <el-select
          v-model="manualQueueFilters.craft_tag"
          size="small"
          clearable
          placeholder="全部工艺分类"
          style="width: 175px"
          data-testid="manual-queue-craft-filter"
          @change="handleSearchManualQueue"
        >
          <el-option label="镂空蕾丝 (HOLLOW_LACE)" value="HOLLOW_LACE" />
          <el-option label="透明薄纱 (SHEER_MESH)" value="SHEER_MESH" />
          <el-option label="强反光珠片 (SEQUIN_REFLECT)" value="SEQUIN_REFLECT" />
          <el-option label="复杂毛领/皮草 (FUR_COMPLEX)" value="FUR_COMPLEX" />
          <el-option label="常规款熔断 (REGULAR)" value="REGULAR" />
        </el-select>
        <el-checkbox
          v-model="manualQueueFilters.only_circuit_broken"
          size="small"
          data-testid="manual-queue-ssim-only-switch"
          @change="handleSearchManualQueue"
        >
          仅看 SSIM 熔断
        </el-checkbox>
        <el-button
          size="small"
          plain
          :icon="Refresh"
          :loading="manualQueueLoading"
          data-testid="manual-queue-refresh-btn"
          @click="fetchManualDesignerQueue"
        >
          刷新队列
        </el-button>
      </div>

      <el-alert
        v-if="manualQueueError"
        :title="manualQueueError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />

      <SmartBizTable
        :data="manualQueueTableRows"
        :columns="manualQueueColumns"
        :loading="manualQueueLoading"
        row-key="package_id"
        data-testid="manual-designer-queue-table"
      >
        <template #mqSpuCol="{ row }">
          <div class="spu-cell">
            <strong>{{ asManualQueueRow(row).spu_code }}</strong>
            <span class="spu-name">{{ asManualQueueRow(row).spu_name || '标准款号' }}</span>
          </div>
        </template>

        <template #mqCraftCol="{ row }">
          <el-tag
            :type="isNonRegularCraftTag(asManualQueueRow(row).craft_complexity_tag) ? 'warning' : 'info'"
            size="small"
            effect="plain"
          >
            {{ formatCraftTagLabel(asManualQueueRow(row).craft_complexity_tag) }}
          </el-tag>
        </template>

        <template #mqReasonCol="{ row }">
          <div class="mq-reason-cell">
            <div class="mq-reason-tags">
              <el-tag
                v-if="asManualQueueRow(row).ssim_circuit_broken"
                type="danger"
                effect="dark"
                size="small"
              >
                SSIM 熔断
              </el-tag>
              <el-tag
                v-if="asManualQueueRow(row).degraded_to_manual"
                type="warning"
                effect="plain"
                size="small"
              >
                10s 超时降级
              </el-tag>
            </div>
            <span class="mq-reason-text">
              {{ asManualQueueRow(row).routing_reason || '非标准工艺或质量保护转人工精修' }}
            </span>
          </div>
        </template>

        <template #mqMetricCol="{ row }">
          <div class="mq-metric-cell">
            <span>ΔE: {{ asManualQueueRow(row).measured_delta_e ?? '—' }}</span>
            <span>SSIM: {{ asManualQueueRow(row).texture_ssim_score ?? '—' }}</span>
          </div>
        </template>

        <template #mqActionsCol="{ row }">
          <el-button
            type="primary"
            link
            size="small"
            :data-testid="`inspect-manual-queue-btn-${asManualQueueRow(row).spu_code}`"
            @click="handleInspectManualQueueSpu(asManualQueueRow(row).spu_code)"
          >
            立即检视审核
          </el-button>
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
    </el-drawer>

    <!-- DEV-030 批量白底图生成抽屉 (POST /v1/visual/white-bg/batch-run) -->
    <el-drawer
      v-model="batchWhiteBgVisible"
      title="批量生成锁纹理白底图与四平台裁切 (API-018)"
      size="560px"
      data-testid="batch-white-bg-drawer"
    >
      <el-alert
        v-if="batchWhiteBgError"
        :title="batchWhiteBgError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top" size="small">
        <el-form-item label="选择当前页待处理货号（80% 常规款走 AI 锁纹理，20% 非常规款自动分流人工队列）">
          <el-checkbox-group v-model="batchWhiteBgForm.selected_spus">
            <div class="batch-spu-list">
              <el-checkbox
                v-for="item in packages"
                :key="item.spu_code"
                :value="item.spu_code"
              >
                {{ item.spu_code }} · {{ item.spu_name }}
              </el-checkbox>
            </div>
          </el-checkbox-group>
        </el-form-item>
        <el-form-item label="追加 SPU 货号（可选，逗号或换行分隔）">
          <el-input
            v-model="batchWhiteBgForm.extra_spus_text"
            type="textarea"
            :rows="2"
            placeholder="例如 SPU-2026AW-088, SPU-2026AW-099"
          />
        </el-form-item>
        <div class="form-row-2">
          <el-form-item label="全局线性曝光补偿 EV（可选，-1.50 ~ 1.50）">
            <el-input v-model="batchWhiteBgForm.exposure_ev" placeholder="留空则沿用光影基准" />
          </el-form-item>
          <el-form-item label="执行模式">
            <el-switch
              v-model="batchWhiteBgForm.async_mode"
              active-text="Celery 异步队列"
              inactive-text="同步即时返回"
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
          <el-tag type="success" size="small">AI 完成 {{ batchWhiteBgResult.ai_completed_count }}</el-tag>
          <el-tag type="warning" size="small">
            转人工 {{ batchWhiteBgResult.routed_manual_count + batchWhiteBgResult.degraded_manual_count }}
          </el-tag>
          <el-tag v-if="batchWhiteBgResult.queued_async_count > 0" type="primary" size="small">
            异步入队 {{ batchWhiteBgResult.queued_async_count }}
          </el-tag>
          <el-tag v-if="batchWhiteBgResult.blocked_count > 0" type="danger" size="small">
            拦截 {{ batchWhiteBgResult.blocked_count }}
          </el-tag>
        </div>
        <div
          v-for="item in batchWhiteBgResult.results"
          :key="item.spu_code"
          class="batch-result-row"
        >
          <strong>{{ item.spu_code }}</strong>
          <span v-if="!item.ok" class="batch-err-text">
            [{{ item.error_code ?? 'ERR' }}] {{ item.error_msg }}
          </span>
          <span v-else>
            {{ item.pipeline_status }} · {{ item.white_bg_route_mode }}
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
            执行批量锁纹理白底图
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.visual-package-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  padding: 20px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #f0f9ff 100%);
  border: 1px solid #dbeafe;
  border-radius: 12px;
}

.hero-tags {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.page-id-badge {
  font-size: 12px;
  font-weight: 700;
  color: #1d4ed8;
  background: #dbeafe;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  color: #b45309;
  background: #fef3c7;
  padding: 2px 10px;
  border-radius: 999px;
  font-weight: 600;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.page-subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #475569;
  max-width: 760px;
}

.hero-actions {
  display: flex;
  gap: 10px;
  flex-shrink: 0;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.kpi-card {
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}

.kpi-card--success {
  border-left: 4px solid #16a34a;
}

.kpi-card--danger {
  border-left: 4px solid #dc2626;
}

.kpi-card--warn {
  border-left: 4px solid #d97706;
}

.kpi-label {
  font-size: 12px;
  color: #64748b;
}

.kpi-value {
  font-size: 26px;
  font-weight: 700;
  color: #0f172a;
  margin: 4px 0;
}

.kpi-desc {
  font-size: 12px;
  color: #64748b;
}

.collect-result-banner {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.banner-header {
  display: flex;
  align-items: center;
  gap: 8px;
}

.banner-items {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.banner-item-chip {
  padding: 6px 10px;
  border-radius: 8px;
  font-size: 12px;
  display: flex;
  gap: 8px;
}

.chip-ok {
  background: #dcfce7;
  color: #166534;
}

.chip-missing {
  background: #fee2e2;
  color: #991b1b;
}

.chip-spu {
  font-weight: 700;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
}

.matrix-card {
  padding: 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.spu-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.spu-code-line {
  display: flex;
  align-items: center;
  gap: 6px;
}

.spu-code {
  color: #0f172a;
}

.spu-name {
  font-size: 12px;
  color: #475569;
}

.slot-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}

.slot-pill--ok {
  background: #dcfce7;
  color: #15803d;
}

.slot-pill--missing {
  background: #fee2e2;
  color: #b91c1c;
}

.skc-slot-cell {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.missing-skc-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.complete-status-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.incomplete-hint {
  font-size: 12px;
  color: #b91c1c;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pager-bar {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.detail-panel {
  padding: 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.detail-header {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 14px;
}

.detail-header h3 {
  margin: 0;
  font-size: 16px;
  color: #0f172a;
}

.detail-meta {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.five-slots-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

.fidelity-workspace-wrap {
  margin-top: 14px;
}

.slot-detail-card {
  padding: 12px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
}

.card-ok {
  background: #f0fdf4;
  border-color: #86efac;
}

.card-missing {
  background: #fef2f2;
  border-color: #fca5a5;
}

.slot-card-title {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
}

.slot-card-status {
  margin-top: 6px;
  font-size: 12px;
  font-weight: 600;
}

.card-ok .slot-card-status {
  color: #15803d;
}

.card-missing .slot-card-status {
  color: #b91c1c;
}

.slot-card-count {
  margin-top: 4px;
  font-size: 12px;
  color: #475569;
}

.not-active-banner {
  padding: 12px 14px;
  margin-bottom: 12px;
  background: #fef2f2;
  border: 1px solid #f87171;
  border-radius: 8px;
  color: #991b1b;
  font-size: 13px;
}

.not-active-banner p {
  margin: 4px 0 0;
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
  margin-bottom: 8px;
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

.whitebg-slot-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.mq-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}

.mq-kpi-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mq-kpi-card--warn {
  border-color: #fcd34d;
  background: #fffbeb;
}

.mq-kpi-card--danger {
  border-color: #fca5a5;
  background: #fef2f2;
}

.mq-kpi-card--ok {
  border-color: #86efac;
  background: #f0fdf4;
}

.mq-kpi-label {
  font-size: 11px;
  color: #475569;
}

.mq-kpi-val {
  font-size: 20px;
  color: #0f172a;
}

.mq-filter-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}

.mq-reason-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.mq-reason-tags {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
}

.mq-reason-text {
  font-size: 12px;
  color: #334155;
}

.mq-metric-cell {
  display: flex;
  flex-direction: column;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: #334155;
}

.batch-spu-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.batch-result-box {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.batch-result-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.batch-result-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: #334155;
}

.batch-err-text {
  color: #b91c1c;
}
</style>
