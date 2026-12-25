<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import {
  Check,
  Close,
  DocumentChecked,
  Download,
  Edit,
  Promotion,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  batchGenerateDrafts,
  batchPublishOrPatrol,
  downloadListingExportPackage,
  extractAiTimeoutError,
  extractInterceptedBatchError,
  extractPreconditionError,
  getChannelListingDetail,
  listChannelListings,
  patchChannelListing,
  runListingPrecheck,
  triggerExportBlobDownload,
  type BypassPatrolFinding,
  type InterceptedListingItem,
  type ListingBatchPublishResponse,
  type ListingChannelCode,
  type ListingDetailItem,
  type ListingDraftGenerateResponse,
  type ListingPrecheckItemResult,
  type ListingPrecheckResponse,
  type ListingSummaryItem,
  type ListingTabCounts,
  type SkippedSpuItem,
  type VisualCheckKey,
} from '@/api/listings'
import SmartBizTable from '@/components/SmartBizTable.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

interface AttrGridCell {
  key: string
  label: string
  status: 'PASS' | 'FAIL' | 'EXEMPT_DOMESTIC' | 'PENDING'
  detail: string
}

interface VisualCardCell {
  key: VisualCheckKey
  label: string
  status: 'PASS' | 'FAIL' | 'PENDING_MANUAL' | 'EXEMPTED' | 'PENDING'
  detail: string
  ticketNo: string | null
}

const route = useRoute()
const authStore = useAuthStore()

const ALL_CHANNELS: { code: ListingChannelCode; label: string }[] = [
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const ATTR_12_DEFS: { key: string; label: string }[] = [
  { key: 'category', label: '1. 类目匹配' },
  { key: 'sku_skc', label: '2. SKU-SKC 关联' },
  { key: 'color', label: '3. 颜色规格' },
  { key: 'size', label: '4. 尺码规格' },
  { key: 'code', label: '5. 货号编码' },
  { key: 'price', label: '6. 核准价格' },
  { key: 'composition', label: '7. 面料成分' },
  { key: 'size_recommendation', label: '8. 尺码推荐表' },
  { key: 'qc_report', label: '9. 质检报告' },
  { key: 'customs_declaration', label: '10. 报关单(进口)' },
  { key: 'ship_window', label: '11. 发货时效' },
  { key: 'ship_template', label: '12. 运费/发货模板' },
]

const VISUAL_4_DEFS: { key: VisualCheckKey; label: string }[] = [
  { key: 'color_hue_consistency', label: '1. 色号色调一致性' },
  { key: 'image_ocr_forbidden_words', label: '2. 主图/详情违禁词 OCR' },
  { key: 'sku_color_image_match', label: '3. SKU 颜色与规格图匹配' },
  { key: 'dimension_and_margin_compliance', label: '4. 尺寸与留白裁剪规范' },
]

const canVisualOverride = computed<boolean>(() => {
  const user = authStore.user
  if (!user) {
    return false
  }
  const isGm = user.roles.includes('ROLE_GM')
  const isVisualHead = user.roles.includes('ROLE_DEPT_HEAD') && user.dept_code === 'VISUAL'
  return isGm || isVisualHead
})

// 列表与页签状态
const activeTab = ref<string>('ALL')
const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const listings = ref<ListingSummaryItem[]>([])
const total = ref<number>(0)
const serverTabCounts = ref<ListingTabCounts>({
  all: 0,
  pending_check: 0,
  intercepted: 0,
  ready_to_publish: 0,
  published: 0,
})
const selectedListingIds = ref<number[]>([])

const filters = reactive({
  keyword: '',
  channel_code: '',
  page: 1,
  page_size: 20,
})

// 四渠道草稿生成栏 (API-020)
const generateForm = reactive({
  spu_codes_text: typeof route.query.spu_code === 'string' ? route.query.spu_code : '',
  target_channels: ['DOUYIN', 'TMALL', 'WECHAT_VIDEO', 'XIAOHONGSHU'] as ListingChannelCode[],
  shop_code: 'MAIN_FLAGSHIP',
})
const generating = ref<boolean>(false)
const generateResult = ref<ListingDraftGenerateResponse | null>(null)
const preconditionError = ref<{ message: string; skipped_spus: SkippedSpuItem[] } | null>(null)

// 前置 12+4 双检状态 (API-021)
const prechecking = ref<boolean>(false)
const lastPrecheckResponse = ref<ListingPrecheckResponse | null>(null)
const degradedBanner = ref<{
  message: string
  checklist: string[]
  checkedIndices: number[]
} | null>(null)
const overrideCheckKey = ref<VisualCheckKey>('image_ocr_forbidden_words')
const overrideReason = ref<string>('')

// 选中草稿详情 (12宫格 + 4项视觉)
const selectedDetail = ref<ListingDetailItem | null>(null)
const loadingDetail = ref<boolean>(false)

// 补正编辑抽屉 (PATCH /v1/listings/{id}, 40901)
const patchDrawerVisible = ref<boolean>(false)
const patching = ref<boolean>(false)
const patchDirty = ref<boolean>(false)
const patchError = ref<string>('')
const SHIP_WINDOW_OPTIONS = [
  { value: '24H', label: '24H（24 小时内发货）' },
  { value: '48H', label: '48H（48 小时内发货）' },
  { value: '3D', label: '3D（3 天内发货）' },
  { value: '7D', label: '7D（7 天内预售发货）' },
] as const

const patchForm = reactive({
  listing_id: 0,
  spu_code: '',
  channel_code: '',
  channel_title: '',
  qc_report_url: '',
  default_ship_window: '48H',
  ship_template_id: '',
  version: 1,
})

const unsavedGuard = useUnsavedGuard({
  formKey: 'page009:listing-patch-draft',
  label: '上架草稿异常补正表单',
  isDirty: () => patchDrawerVisible.value && patchDirty.value,
  getDraftPayload: () => ({
    listing_id: patchForm.listing_id,
    channel_title: patchForm.channel_title,
    qc_report_url: patchForm.qc_report_url,
    default_ship_window: patchForm.default_ship_window,
    ship_template_id: patchForm.ship_template_id,
    version: patchForm.version,
  }),
})

// 批量上架进度抽屉与绕过巡检 (API-022)
const publishDrawerVisible = ref<boolean>(false)
const publishing = ref<boolean>(false)
const downloadingPack = ref<boolean>(false)
const lastPublishResponse = ref<ListingBatchPublishResponse | null>(null)
const interceptedBatchError = ref<{
  message: string
  intercepted_list: InterceptedListingItem[]
} | null>(null)

const patrolDrawerVisible = ref<boolean>(false)
const patrolling = ref<boolean>(false)
const patrolSnapshotForm = reactive({
  spu_code: '',
  channel_code: 'XIAOHONGSHU' as ListingChannelCode,
  shop_code: 'MAIN_FLAGSHIP',
  platform_item_id: '',
  platform_item_url: '',
})
const patrolFindings = ref<BypassPatrolFinding[]>([])
const patrolTicketNos = ref<string[]>([])

// 严格白名单列（0 采购成本 / 0 结算条款）
const tableColumns: SmartBizTableColumn[] = [
  { prop: 'select', label: '勾选', width: 58, align: 'center', fixed: 'left', slotName: 'selectCol' },
  { prop: 'spu_code', label: '货号与渠道', width: 205, fixed: 'left', slotName: 'spuChannel' },
  { prop: 'channel_title', label: '渠道上架标题', minWidth: 210, slotName: 'titleCol' },
  { prop: 'attr_check_status', label: '12 项属性核对 (CHK-003)', width: 170, align: 'center', slotName: 'attrStatus' },
  { prop: 'visual_precheck_status', label: '4 项视觉质检 (CHK-025)', width: 170, align: 'center', slotName: 'visualStatus' },
  { prop: 'listing_status', label: '流水线状态', width: 145, align: 'center', slotName: 'listingStatus' },
  { prop: 'platform_item_id', label: '平台商品 ID', width: 145, slotName: 'platformId' },
  { prop: 'actions', label: '操作', width: 210, fixed: 'right', slotName: 'rowActions' },
]

function asListingRow(row: Record<string, unknown>): ListingSummaryItem {
  return row as unknown as ListingSummaryItem
}

const tabCounts = computed<ListingTabCounts>(() => {
  if (serverTabCounts.value.all > 0 || listings.value.length === 0) {
    return serverTabCounts.value
  }
  return {
    all: listings.value.length,
    pending_check: listings.value.filter((item) => item.listing_status === 'DRAFT').length,
    intercepted: listings.value.filter((item) => item.listing_status === 'INTERCEPTED').length,
    ready_to_publish: listings.value.filter((item) => item.listing_status === 'READY_TO_PUBLISH')
      .length,
    published: listings.value.filter((item) => item.listing_status === 'PUBLISHED').length,
  }
})

const listingTableRows = computed<Record<string, unknown>[]>(
  () => listings.value as unknown as Record<string, unknown>[],
)

const attrTicketNo = computed<string | null>(() => {
  const raw = selectedDetail.value?.attr_12_check_json
  if (raw && typeof raw.ticket_no === 'string' && raw.ticket_no) {
    return raw.ticket_no
  }
  return null
})

const visualTicketNo = computed<string | null>(() => {
  const raw = selectedDetail.value?.visual_4_precheck_json
  if (raw && typeof raw.ticket_no === 'string' && raw.ticket_no) {
    return raw.ticket_no
  }
  return null
})

const selectedAttrGrid = computed<AttrGridCell[]>(() => {
  if (!selectedDetail.value) {
    return []
  }
  const raw = selectedDetail.value.attr_12_check_json || {}
  const itemsArr = Array.isArray(raw.items) ? raw.items : []
  const byKey = new Map<string, Record<string, unknown>>()
  for (const entry of itemsArr) {
    if (entry && typeof entry === 'object') {
      const obj = entry as Record<string, unknown>
      if (typeof obj.key === 'string') {
        byKey.set(obj.key, obj)
      }
    }
  }
  const failedList = Array.isArray(raw.failed_attrs) ? raw.failed_attrs.map(String) : []

  return ATTR_12_DEFS.map((def) => {
    const obj = byKey.get(def.key)
    if (obj) {
      const rawStatus = String(obj.status ?? '').toUpperCase()
      const status: AttrGridCell['status'] =
        rawStatus === 'EXEMPT_DOMESTIC'
          ? 'EXEMPT_DOMESTIC'
          : rawStatus === 'PASS' || obj.passed === true
            ? 'PASS'
            : rawStatus === 'FAIL' || obj.passed === false
              ? 'FAIL'
              : 'PENDING'
      return {
        key: def.key,
        label: typeof obj.label === 'string' && obj.label ? obj.label : def.label,
        status,
        detail: String(obj.detail ?? ''),
      }
    }
    const matchedFail = failedList.find((item) => item.includes(def.key))
    if (matchedFail) {
      return {
        key: def.key,
        label: def.label,
        status: 'FAIL',
        detail: matchedFail,
      }
    }
    if (selectedDetail.value?.attr_check_status === 'PASS') {
      return {
        key: def.key,
        label: def.label,
        status: 'PASS',
        detail: '核对一致',
      }
    }
    return {
      key: def.key,
      label: def.label,
      status: 'PENDING',
      detail: '待执行双检',
    }
  })
})

const selectedVisualCards = computed<VisualCardCell[]>(() => {
  if (!selectedDetail.value) {
    return []
  }
  const raw = selectedDetail.value.visual_4_precheck_json || {}
  const itemsArr = Array.isArray(raw.items) ? raw.items : []
  const byKey = new Map<string, Record<string, unknown>>()
  for (const entry of itemsArr) {
    if (entry && typeof entry === 'object') {
      const obj = entry as Record<string, unknown>
      if (typeof obj.key === 'string') {
        byKey.set(obj.key, obj)
      }
    }
  }
  const failedList = Array.isArray(raw.failed_visual_items)
    ? raw.failed_visual_items.map(String)
    : []
  const ticketNo = typeof raw.ticket_no === 'string' ? raw.ticket_no : null

  return VISUAL_4_DEFS.map((def) => {
    const obj = byKey.get(def.key)
    if (obj) {
      const rawStatus = String(obj.status ?? '').toUpperCase()
      const status: VisualCardCell['status'] =
        rawStatus === 'EXEMPTED'
          ? 'EXEMPTED'
          : rawStatus === 'PENDING_MANUAL'
            ? 'PENDING_MANUAL'
            : rawStatus === 'PASS' || obj.passed === true
              ? 'PASS'
              : rawStatus === 'FAIL' || obj.passed === false
                ? 'FAIL'
                : 'PENDING'
      return {
        key: def.key,
        label: typeof obj.label === 'string' && obj.label ? obj.label : def.label,
        status,
        detail: String(obj.detail ?? ''),
        ticketNo: status === 'FAIL' ? ticketNo : null,
      }
    }
    const matchedFail = failedList.find((item) => item.includes(def.key))
    if (matchedFail) {
      return {
        key: def.key,
        label: def.label,
        status: 'FAIL',
        detail: matchedFail,
        ticketNo,
      }
    }
    if (selectedDetail.value?.visual_precheck_status === 'PASS') {
      return {
        key: def.key,
        label: def.label,
        status: 'PASS',
        detail: '视觉预检通过',
        ticketNo: null,
      }
    }
    return {
      key: def.key,
      label: def.label,
      status: 'PENDING',
      detail: '待视觉预检',
      ticketNo: null,
    }
  })
})

function channelLabel(code: string): string {
  const found = ALL_CHANNELS.find((item) => item.code === code)
  return found ? found.label : code
}

function checkStatusTagType(status: string): 'success' | 'danger' | 'info' {
  if (status === 'PASS') {
    return 'success'
  }
  if (status === 'INTERCEPTED') {
    return 'danger'
  }
  return 'info'
}

function checkStatusLabel(status: string): string {
  if (status === 'PASS') {
    return 'PASS 通过'
  }
  if (status === 'INTERCEPTED') {
    return 'INTERCEPTED 拦截'
  }
  return 'PENDING 待检'
}

function listingStatusTagType(status: string): 'success' | 'danger' | 'warning' | 'info' {
  if (status === 'PUBLISHED' || status === 'READY_TO_PUBLISH') {
    return 'success'
  }
  if (status === 'INTERCEPTED' || status === 'OFFLINE_RECTIFYING') {
    return 'danger'
  }
  if (status === 'AI_CHECKING') {
    return 'warning'
  }
  return 'info'
}

function listingStatusLabel(status: string): string {
  const map: Record<string, string> = {
    DRAFT: '待质检草稿',
    AI_CHECKING: 'AI 质检中',
    INTERCEPTED: '硬拦截(禁发)',
    READY_TO_PUBLISH: '可发布就绪',
    PUBLISHED: '已上架完成',
    OFFLINE_RECTIFYING: '下架整改中',
  }
  return map[status] ?? status
}

function isSelected(listingId: number): boolean {
  return selectedListingIds.value.includes(listingId)
}

function toggleSelect(listingId: number, checked: boolean): void {
  if (checked) {
    if (!selectedListingIds.value.includes(listingId)) {
      selectedListingIds.value = [...selectedListingIds.value, listingId]
    }
  } else {
    selectedListingIds.value = selectedListingIds.value.filter((id) => id !== listingId)
  }
}

function toggleChecklistIdx(idx: number, checked: boolean): void {
  if (!degradedBanner.value) {
    return
  }
  if (checked) {
    if (!degradedBanner.value.checkedIndices.includes(idx)) {
      degradedBanner.value.checkedIndices.push(idx)
    }
  } else {
    degradedBanner.value.checkedIndices = degradedBanner.value.checkedIndices.filter(
      (item) => item !== idx,
    )
  }
}

async function fetchListings(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const data = await listChannelListings({
      keyword: filters.keyword || undefined,
      channel_code: filters.channel_code || undefined,
      listing_status: activeTab.value === 'ALL' ? undefined : activeTab.value,
      page: filters.page,
      page_size: filters.page_size,
    })
    listings.value = data.records
    total.value = data.total
    serverTabCounts.value = data.tab_counts
    if (data.records.length > 0 && !selectedDetail.value) {
      const firstId = data.records[0]?.id
      if (firstId) {
        await inspectListing(firstId)
      }
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载多渠道上架草稿失败'
  } finally {
    loadingList.value = false
  }
}

function handleTabChange(): void {
  filters.page = 1
  void fetchListings()
}

function handleFilterSearch(): void {
  filters.page = 1
  void fetchListings()
}

async function inspectListing(listingId: number): Promise<void> {
  loadingDetail.value = true
  try {
    const detailData = await getChannelListingDetail(listingId)
    selectedDetail.value = detailData
    const visJson = detailData.visual_4_precheck_json || {}
    if (visJson.degraded_to_manual === true && Array.isArray(visJson.manual_checklist)) {
      degradedBanner.value = {
        message: String(
          visJson.degraded_reason ??
            `AI 视觉前置质检超过 10s 超时阈值（降级码 ${String(visJson.fallback_error_code ?? 50301)}），已切换为 4 项人工逐项核对清单`,
        ),
        checklist: visJson.manual_checklist.map(String),
        checkedIndices: [],
      }
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '加载草稿双检明细失败')
  } finally {
    loadingDetail.value = false
  }
}

async function handleGenerateDrafts(): Promise<void> {
  preconditionError.value = null
  generateResult.value = null

  const spuCodes = generateForm.spu_codes_text
    .split(/[\s,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean)

  if (spuCodes.length === 0) {
    ElMessage.warning('请输入至少 1 个已齐套的 SPU 货号')
    return
  }
  if (generateForm.target_channels.length === 0) {
    ElMessage.warning('请至少勾选 1 个目标渠道')
    return
  }

  generating.value = true
  try {
    const res = await batchGenerateDrafts({
      spu_codes: spuCodes,
      target_channels: generateForm.target_channels,
      shop_code: generateForm.shop_code || 'MAIN_FLAGSHIP',
    })
    generateResult.value = res
    if (res.skipped_spus.length > 0) {
      ElMessage.warning(
        `已生成 ${res.created_drafts.length} 条渠道草稿，${res.skipped_spus.length} 个货号因前置条件未满足被跳过`,
      )
    } else {
      ElMessage.success(`成功生成 ${res.created_drafts.length} 条渠道上架草稿`)
    }
    await fetchListings()
  } catch (err: unknown) {
    const preErr = extractPreconditionError(err)
    if (preErr) {
      preconditionError.value = preErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '批量生成四渠道草稿失败')
  } finally {
    generating.value = false
  }
}

function syncDegradedChecklist(results: ListingPrecheckItemResult[]): void {
  const degradedItem = results.find((item) => item.degraded_to_manual)
  if (degradedItem) {
    degradedBanner.value = {
      message:
        degradedItem.degraded_reason ||
        `AI 视觉前置质检超过 10s 超时阈值（降级码 ${degradedItem.fallback_error_code ?? 50301}），已自动切换为 4 项人工逐项核对清单，严禁假绿灯放行！`,
      checklist: degradedItem.manual_checklist,
      checkedIndices: [],
    }
  } else {
    degradedBanner.value = null
  }
}

async function handleRunPrecheck(
  targetIds?: number[],
  withVisualOverride = false,
): Promise<void> {
  const ids = targetIds && targetIds.length > 0 ? targetIds : selectedListingIds.value
  if (ids.length === 0) {
    ElMessage.warning('请先勾选至少 1 条渠道草稿再执行 12+4 前置双检')
    return
  }
  if (withVisualOverride && overrideReason.value.trim().length < 4) {
    ElMessage.warning('视觉主管/总经理留痕复核豁免必须填写不少于 4 个字的复核理由')
    return
  }

  prechecking.value = true
  try {
    const res = await runListingPrecheck({
      listing_ids: ids,
      manual_overrides: withVisualOverride
        ? ids.map((id) => ({
            listing_id: id,
            check_key: overrideCheckKey.value,
            override_reason: overrideReason.value.trim(),
          }))
        : undefined,
    })
    lastPrecheckResponse.value = res
    syncDegradedChecklist(res.results)

    if (res.degraded_count > 0) {
      ElMessage.warning(`双检完成：${res.degraded_count} 条触发 AI 超时降级，请完成人工核对清单`)
    } else if (res.intercepted_count > 0) {
      ElMessage.warning(
        `双检完成：${res.ready_count} 条可发布就绪，${res.intercepted_count} 条硬拦截并派发 CHK-003/CHK-025 工单`,
      )
    } else {
      ElMessage.success(`双检全部通过：${res.ready_count} 条已进入可发布就绪队列`)
    }

    await fetchListings()
    if (ids[0]) {
      await inspectListing(ids[0])
    }
  } catch (err: unknown) {
    const timeoutErr = extractAiTimeoutError(err)
    if (timeoutErr) {
      degradedBanner.value = {
        message: timeoutErr.message,
        checklist: timeoutErr.manual_checklist,
        checkedIndices: [],
      }
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '前置双检执行失败')
  } finally {
    prechecking.value = false
  }
}

async function handleBatchPublish(targetIds?: number[]): Promise<void> {
  const ids = targetIds && targetIds.length > 0 ? targetIds : selectedListingIds.value
  if (ids.length === 0) {
    ElMessage.warning('请先勾选需要批量上架的渠道草稿')
    return
  }

  publishing.value = true
  interceptedBatchError.value = null
  publishDrawerVisible.value = true
  try {
    const res = await batchPublishOrPatrol({
      mode: 'PUBLISH_READY',
      listing_ids: ids,
    })
    lastPublishResponse.value = res
    if (res.intercepted_list.length > 0) {
      ElMessage.warning(
        `合规款已发布 ${res.published_list.length} 条；${res.intercepted_list.length} 条未过检草稿已强行留在《异常拦截清单》，绝未导出`,
      )
    } else {
      ElMessage.success(`批量上架完成：共发布 ${res.published_list.length} 条合规草稿`)
    }
    await fetchListings()
  } catch (err: unknown) {
    const batchErr = extractInterceptedBatchError(err)
    if (batchErr) {
      interceptedBatchError.value = batchErr
      lastPublishResponse.value = null
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '批量上架执行失败')
  } finally {
    publishing.value = false
  }
}

async function handleDownloadExportPack(packageNameOrUrl: string): Promise<void> {
  downloadingPack.value = true
  try {
    const { blob, filename } = await downloadListingExportPackage(packageNameOrUrl)
    triggerExportBlobDownload(blob, filename)
    ElMessage.success(`已导出精准坑位回填包：${filename}（0 成本字段）`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载坑位回填包失败')
  } finally {
    downloadingPack.value = false
  }
}

async function handleRunBypassPatrol(): Promise<void> {
  const spuCode = patrolSnapshotForm.spu_code.trim()
  if (!spuCode) {
    ElMessage.warning('请填写待核验的线上在售 SPU 货号')
    return
  }

  patrolling.value = true
  try {
    const onlineListings = [
      {
        spu_code: spuCode,
        channel_code: patrolSnapshotForm.channel_code,
        shop_code: patrolSnapshotForm.shop_code || 'MAIN_FLAGSHIP',
        platform_item_id: patrolSnapshotForm.platform_item_id.trim() || `LIVE-${spuCode}`,
        platform_item_url: patrolSnapshotForm.platform_item_url.trim() || undefined,
      },
    ]

    const res = await batchPublishOrPatrol({
      mode: 'PATROL_BYPASS',
      online_listings: onlineListings,
    })
    patrolFindings.value = res.bypass_findings
    patrolTicketNos.value = res.bypass_alert_tickets
    if (res.bypass_findings.length > 0 || res.bypass_alert_tickets.length > 0) {
      ElMessage.warning(
        `绕过发布巡检捕获 ${Math.max(res.bypass_findings.length, res.bypass_alert_tickets.length)} 条未过检私自上架链接，已生成 CHK-027 工单推视觉主管`,
      )
    } else {
      ElMessage.success('绕过发布巡检通过：未发现绕过双检私自上架的链接')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '绕过发布巡检执行失败')
  } finally {
    patrolling.value = false
  }
}

function openPatchDrawer(detailRow: ListingDetailItem): void {
  patchError.value = ''
  patchDirty.value = false
  const pit = detailRow.pit_mapping_payload_json || {}
  patchForm.listing_id = detailRow.id
  patchForm.spu_code = detailRow.spu_code
  patchForm.channel_code = detailRow.channel_code
  patchForm.channel_title = detailRow.channel_title
  patchForm.qc_report_url = String(pit.qc_report_url ?? '')
  const rawShipWindow = String(pit.default_ship_window ?? '48H').toUpperCase()
  patchForm.default_ship_window = ['24H', '48H', '3D', '7D'].includes(rawShipWindow)
    ? rawShipWindow
    : '48H'
  patchForm.ship_template_id = String(pit.ship_template_id ?? '')
  patchForm.version = detailRow.version
  patchDrawerVisible.value = true
}

async function handleSubmitPatch(): Promise<void> {
  patchError.value = ''
  patching.value = true
  try {
    const updated = await patchChannelListing(
      patchForm.listing_id,
      {
        version: patchForm.version,
        channel_title: patchForm.channel_title.trim(),
        pit_mapping_payload_json: {
          qc_report_url: patchForm.qc_report_url.trim(),
          default_ship_window: patchForm.default_ship_window,
          ship_template_id: patchForm.ship_template_id.trim(),
        },
      },
      {
        onConflictResolved: (latest) => {
          selectedDetail.value = latest
          patchForm.version = latest.version
          patchDirty.value = false
          unsavedGuard.clearSavedDraft()
          patchDrawerVisible.value = false
          void fetchListings()
        },
        onConflictAdopted: (_snap, newVer) => {
          patchForm.version = newVer
          patchDirty.value = false
          unsavedGuard.clearSavedDraft()
        },
      },
    )
    selectedDetail.value = updated
    patchDirty.value = false
    unsavedGuard.clearSavedDraft()
    patchDrawerVisible.value = false
    ElMessage.success('草稿补正已保存，请重新触发 12+4 前置双检')
    await fetchListings()
  } catch (err: unknown) {
    patchError.value = err instanceof Error ? err.message : '保存草稿补正失败'
  } finally {
    patching.value = false
  }
}

onMounted(() => {
  void fetchListings()
})
</script>

<template>
  <div class="channel-listing-page" data-testid="channel-listing-page">
    <!-- 顶部流水线步骤条 -->
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-009</span>
          <span class="rule-badge">12 项属性 (CHK-003) + 4 项视觉 (CHK-025) 任一不过 100% 硬拦截</span>
        </div>
        <h2 class="page-title">四渠道上架与前置双检拦截流水线</h2>
        <div class="pipeline-steps">
          <span class="step-pill">1. 选齐套主数据生成四渠道草稿 (API-020)</span>
          <span class="step-arrow">→</span>
          <span class="step-pill">2. 12 项属性 + 4 项视觉 AI 前置双检 (API-021)</span>
          <span class="step-arrow">→</span>
          <span class="step-pill">3. 合规款批量上架坑位回填 / 异常硬拦截 + CHK-027 巡检 (API-022)</span>
        </div>
      </div>
    </section>

    <!-- 四渠道草稿生成栏 (API-020) -->
    <section
      v-perm="'ops:listing:draft'"
      class="draft-generator-card"
      data-testid="draft-generator-bar"
    >
      <div class="gen-header">
        <strong>一键生成四渠道上架草稿 (API-020)</strong>
        <span class="gen-hint">仅允许主数据已生效、未暂停推广且五槽位已齐套 (COMPLETE) 的 SPU 进入草稿</span>
      </div>
      <div class="gen-controls">
        <el-input
          v-model="generateForm.spu_codes_text"
          placeholder="输入已齐套 SPU 货号（多个以逗号分隔，如 SPU-2026AW-088）"
          style="width: 340px"
          data-testid="gen-spu-codes-input"
        />
        <el-checkbox-group v-model="generateForm.target_channels">
          <el-checkbox v-for="ch in ALL_CHANNELS" :key="ch.code" :value="ch.code">
            {{ ch.label }}
          </el-checkbox>
        </el-checkbox-group>
        <el-button
          type="primary"
          :loading="generating"
          data-testid="batch-generate-drafts-btn"
          @click="handleGenerateDrafts"
        >
          一键生成四渠道草稿
        </el-button>
      </div>

      <!-- 42215 前置条件拦截提示 -->
      <div
        v-if="preconditionError"
        class="precondition-error-banner"
        data-testid="precondition-42215-banner"
      >
        <strong>42215 前置准入拦截：{{ preconditionError.message }}</strong>
        <ul v-if="preconditionError.skipped_spus.length > 0" class="skipped-list">
          <li v-for="item in preconditionError.skipped_spus" :key="item.spu_code">
            <strong>{{ item.spu_code }}</strong>：{{ item.reason }}
          </li>
        </ul>
      </div>

      <!-- 部分跳过提示 -->
      <div
        v-if="generateResult && generateResult.skipped_spus.length > 0"
        class="precondition-warn-banner"
      >
        <strong>
          已生成 {{ generateResult.created_drafts.length }} 条草稿，以下货号因未满足前置条件被跳过：
        </strong>
        <ul class="skipped-list">
          <li v-for="item in generateResult.skipped_spus" :key="item.spu_code">
            <strong>{{ item.spu_code }}</strong>：{{ item.reason }}
          </li>
        </ul>
      </div>
    </section>

    <!-- 10s AI 超时降级人工核对清单横幅 (50301) -->
    <section
      v-if="degradedBanner"
      class="ai-degraded-banner"
      data-testid="ai-timeout-degraded-banner"
    >
      <div class="degraded-header">
        <el-icon><WarningFilled /></el-icon>
        <strong>AI 视觉服务 10s 超时安全降级（50301）：已切换 4 项人工逐项核对清单</strong>
      </div>
      <p class="degraded-desc">{{ degradedBanner.message }}</p>
      <div class="manual-checklist-grid" data-testid="manual-checklist-items">
        <div
          v-for="(itemText, idx) in degradedBanner.checklist"
          :key="idx"
          class="manual-checklist-card"
        >
          <el-checkbox
            :model-value="degradedBanner.checkedIndices.includes(idx)"
            @change="(checked: unknown) => toggleChecklistIdx(idx, Boolean(checked))"
          >
            <strong>人工核对项 #{{ idx + 1 }}</strong>
          </el-checkbox>
          <div class="checklist-guidance">{{ itemText }}</div>
        </div>
      </div>
    </section>

    <!-- 工作视图页签 + 批量双检/批量发布/绕过巡检工具栏 -->
    <section class="toolbar-card">
      <div class="tab-bar">
        <el-radio-group v-model="activeTab" size="small" @change="handleTabChange">
          <el-radio-button value="ALL">全部草稿 ({{ tabCounts.all }})</el-radio-button>
          <el-radio-button value="DRAFT">待质检 ({{ tabCounts.pending_check }})</el-radio-button>
          <el-radio-button value="INTERCEPTED" data-testid="tab-intercepted">
            《异常拦截清单》 ({{ tabCounts.intercepted }})
          </el-radio-button>
          <el-radio-button value="READY_TO_PUBLISH">
            可发布就绪 ({{ tabCounts.ready_to_publish }})
          </el-radio-button>
          <el-radio-button value="PUBLISHED" data-testid="tab-published">
            《上架完成清单》 ({{ tabCounts.published }})
          </el-radio-button>
        </el-radio-group>

        <div class="batch-actions">
          <el-button
            v-perm="'ops:listing:precheck'"
            type="warning"
            :icon="DocumentChecked"
            :loading="prechecking"
            data-testid="run-precheck-btn"
            @click="handleRunPrecheck()"
          >
            执行 12+4 前置双检 ({{ selectedListingIds.length }})
          </el-button>
          <el-button
            v-perm="'ops:listing:publish'"
            type="success"
            :icon="Promotion"
            :loading="publishing"
            data-testid="batch-publish-btn"
            @click="handleBatchPublish()"
          >
            批量上架与坑位回填 ({{ selectedListingIds.length }})
          </el-button>
          <el-button
            v-perm="'ops:listing:publish'"
            plain
            type="danger"
            data-testid="open-patrol-bypass-btn"
            @click="patrolDrawerVisible = true"
          >
            绕过发布巡检 (CHK-027)
          </el-button>
        </div>
      </div>

      <div class="filter-row">
        <el-input
          v-model="filters.keyword"
          placeholder="按 SPU 货号或标题检索"
          clearable
          style="width: 240px"
          @keyup.enter="handleFilterSearch"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <el-select
          v-model="filters.channel_code"
          placeholder="全部渠道"
          clearable
          style="width: 150px"
          @change="handleFilterSearch"
        >
          <el-option
            v-for="ch in ALL_CHANNELS"
            :key="ch.code"
            :label="ch.label"
            :value="ch.code"
          />
        </el-select>
        <el-button plain :icon="Refresh" @click="fetchListings">刷新</el-button>
      </div>
    </section>

    <el-alert
      v-if="listError"
      :title="listError"
      type="error"
      show-icon
      closable
      style="margin-bottom: 12px"
    />

    <!-- 主草稿列表 (SmartBizTable 0 成本字段) -->
    <section class="table-card">
      <SmartBizTable
        :data="listingTableRows"
        :columns="tableColumns"
        :loading="loadingList"
        row-key="id"
        data-testid="channel-listing-table"
      >
        <template #selectCol="{ row }">
          <el-checkbox
            :model-value="isSelected(asListingRow(row).id)"
            :data-testid="`select-listing-${asListingRow(row).id}`"
            @change="(val: unknown) => toggleSelect(asListingRow(row).id, Boolean(val))"
          />
        </template>

        <template #spuChannel="{ row }">
          <div class="spu-channel-cell">
            <strong>{{ asListingRow(row).spu_code }}</strong>
            <el-tag size="small" effect="plain">
              {{ channelLabel(asListingRow(row).channel_code) }}
            </el-tag>
          </div>
          <div class="shop-sub">
            {{ asListingRow(row).shop_code }} · v{{ asListingRow(row).version }}
          </div>
        </template>

        <template #titleCol="{ row }">
          <div class="listing-title">{{ asListingRow(row).channel_title }}</div>
          <div
            v-if="asListingRow(row).ticket_nos && asListingRow(row).ticket_nos.length > 0"
            class="ticket-chips"
          >
            <el-tag
              v-for="tno in asListingRow(row).ticket_nos"
              :key="tno"
              size="small"
              type="warning"
              effect="dark"
            >
              {{ tno }}
            </el-tag>
          </div>
        </template>

        <template #attrStatus="{ row }">
          <el-tag
            :type="checkStatusTagType(asListingRow(row).attr_check_status)"
            size="small"
            :data-testid="`attr-status-${asListingRow(row).id}`"
          >
            {{ checkStatusLabel(asListingRow(row).attr_check_status) }}
          </el-tag>
        </template>

        <template #visualStatus="{ row }">
          <el-tag
            :type="checkStatusTagType(asListingRow(row).visual_precheck_status)"
            size="small"
            :data-testid="`visual-status-${asListingRow(row).id}`"
          >
            {{ checkStatusLabel(asListingRow(row).visual_precheck_status) }}
          </el-tag>
        </template>

        <template #listingStatus="{ row }">
          <el-tag
            :type="listingStatusTagType(asListingRow(row).listing_status)"
            effect="dark"
            size="small"
            :data-testid="`listing-status-${asListingRow(row).id}`"
          >
            {{ listingStatusLabel(asListingRow(row).listing_status) }}
          </el-tag>
        </template>

        <template #platformId="{ row }">
          <span v-if="asListingRow(row).platform_item_id" class="platform-id">
            {{ asListingRow(row).platform_item_id }}
          </span>
          <span v-else class="muted">—</span>
        </template>

        <template #rowActions="{ row }">
          <div class="row-actions">
            <el-button
              link
              type="primary"
              size="small"
              :data-testid="`inspect-listing-btn-${asListingRow(row).id}`"
              @click="inspectListing(asListingRow(row).id)"
            >
              12+4 明细
            </el-button>
            <el-button
              v-perm="'ops:listing:precheck'"
              link
              type="warning"
              size="small"
              @click="handleRunPrecheck([asListingRow(row).id])"
            >
              重检
            </el-button>
            <el-button
              v-perm="'ops:listing:publish'"
              link
              type="success"
              size="small"
              :disabled="asListingRow(row).listing_status !== 'READY_TO_PUBLISH'"
              @click="handleBatchPublish([asListingRow(row).id])"
            >
              单条上架
            </el-button>
          </div>
        </template>
      </SmartBizTable>

      <div v-if="total > filters.page_size" class="pager-bar" data-testid="listings-pagination">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.page_size"
          :total="total"
          :page-sizes="[20, 50, 100]"
          layout="total, sizes, prev, pager, next"
          @change="fetchListings"
        />
      </div>
    </section>

    <!-- 12 项属性宫格 + 4 项视觉 AI 前置质检详情面板 -->
    <section
      v-if="selectedDetail"
      class="precheck-detail-card"
      data-testid="listing-precheck-detail-panel"
    >
      <div class="detail-top">
        <div>
          <h3>
            前置双检报告：{{ selectedDetail.spu_code }} · {{ channelLabel(selectedDetail.channel_code) }}
            <el-tag
              :type="listingStatusTagType(selectedDetail.listing_status)"
              effect="dark"
              size="small"
              style="margin-left: 8px"
            >
              {{ listingStatusLabel(selectedDetail.listing_status) }}
            </el-tag>
          </h3>
          <p class="detail-sub">
            草稿 #{{ selectedDetail.id }} · 版本 v{{ selectedDetail.version }} ·
            {{ selectedDetail.channel_title }}
          </p>
        </div>
        <div class="detail-top-actions">
          <el-button
            v-perm="'ops:listing:draft'"
            plain
            size="small"
            :icon="Edit"
            data-testid="open-patch-drawer-btn"
            @click="openPatchDrawer(selectedDetail)"
          >
            补正属性/字段 (40901)
          </el-button>
          <el-button
            v-perm="'ops:listing:precheck'"
            type="warning"
            size="small"
            :loading="prechecking"
            @click="handleRunPrecheck([selectedDetail.id])"
          >
            重新执行双检
          </el-button>
        </div>
      </div>

      <el-skeleton v-if="loadingDetail" :rows="4" animated />
      <template v-else>
        <!-- 12 项属性宫格 (CHK-003) -->
        <div class="section-block">
          <div class="section-title-row">
            <strong>一、整链接 12 项属性核对宫格 (CHK-003)</strong>
            <el-tag :type="checkStatusTagType(selectedDetail.attr_check_status)" size="small">
              {{ checkStatusLabel(selectedDetail.attr_check_status) }}
            </el-tag>
            <el-tag
              v-if="attrTicketNo"
              type="warning"
              effect="dark"
              size="small"
              data-testid="chk003-ticket-badge"
            >
              CHK-003 · {{ attrTicketNo }}
            </el-tag>
          </div>
          <div class="attr-12-grid" data-testid="attr-12-grid">
            <div
              v-for="cell in selectedAttrGrid"
              :key="cell.key"
              class="attr-cell"
              :class="`attr-cell--${cell.status.toLowerCase()}`"
              :data-testid="`attr-cell-${cell.key}`"
            >
              <div class="attr-cell-head">
                <span>{{ cell.label }}</span>
                <el-icon v-if="cell.status === 'PASS'"><Check /></el-icon>
                <el-icon v-else-if="cell.status === 'FAIL'"><Close /></el-icon>
              </div>
              <div class="attr-cell-reason">
                {{ cell.detail || (cell.status === 'PASS' ? '一致' : '待核对') }}
              </div>
            </div>
          </div>
        </div>

        <!-- 4 项视觉 AI 前置质检卡片 (CHK-025) -->
        <div class="section-block">
          <div class="section-title-row">
            <strong>二、上架前置 4 项视觉 AI 质检面板 (CHK-025)</strong>
            <el-tag :type="checkStatusTagType(selectedDetail.visual_precheck_status)" size="small">
              {{ checkStatusLabel(selectedDetail.visual_precheck_status) }}
            </el-tag>
            <el-tag
              v-if="visualTicketNo"
              type="warning"
              effect="dark"
              size="small"
              data-testid="chk025-ticket-badge"
            >
              CHK-025 · {{ visualTicketNo }}
            </el-tag>
          </div>
          <div class="visual-4-grid" data-testid="visual-4-grid">
            <div
              v-for="card in selectedVisualCards"
              :key="card.key"
              class="visual-card"
              :class="`visual-card--${card.status.toLowerCase()}`"
              :data-testid="`visual-card-${card.key}`"
            >
              <div class="visual-card-head">
                <strong>{{ card.label }}</strong>
                <el-tag
                  size="small"
                  :type="card.status === 'PASS' || card.status === 'EXEMPTED' ? 'success' : card.status === 'FAIL' ? 'danger' : 'warning'"
                >
                  {{ card.status }}
                </el-tag>
              </div>
              <p class="visual-card-reason">{{ card.detail || '待视觉引擎检测' }}</p>
              <el-tag v-if="card.ticketNo" size="small" type="warning" effect="dark">
                CHK-025 · {{ card.ticketNo }}
              </el-tag>
            </div>
          </div>

          <!-- 视觉主管 / 总经理 OCR 误报留痕豁免 -->
          <div
            v-if="canVisualOverride && selectedDetail.visual_precheck_status === 'INTERCEPTED'"
            class="override-box"
            data-testid="visual-override-box"
          >
            <div class="override-title">视觉主管 / 总经理 OCR 误报留痕豁免通道 (REQ-024)</div>
            <div class="override-row">
              <el-select v-model="overrideCheckKey" style="width: 220px">
                <el-option
                  v-for="def in VISUAL_4_DEFS"
                  :key="def.key"
                  :label="def.label"
                  :value="def.key"
                />
              </el-select>
              <el-input
                v-model="overrideReason"
                placeholder="填写人工复核确认依据（≥4 字，写入不可篡改审计日志）"
                data-testid="visual-override-reason-input"
              />
              <el-button
                type="warning"
                :loading="prechecking"
                data-testid="visual-override-submit-btn"
                @click="handleRunPrecheck([selectedDetail.id], true)"
              >
                留痕复核豁免重检
              </el-button>
            </div>
          </div>
        </div>
      </template>
    </section>

    <!-- 批量上架进度与结果抽屉 (API-022) -->
    <el-drawer
      v-model="publishDrawerVisible"
      title="批量上架进度与坑位回填清单 (API-022)"
      size="660px"
      data-testid="batch-publish-drawer"
    >
      <el-skeleton v-if="publishing" :rows="5" animated />

      <!-- 42216 全部拦截硬拒绝横幅 -->
      <div
        v-else-if="interceptedBatchError"
        class="batch-42216-banner"
        data-testid="publish-42216-banner"
      >
        <strong>42216 批量上架硬拦截：{{ interceptedBatchError.message }}</strong>
        <p>所选草稿全部未通过 12+4 前置双检，严禁导出平台上传包！</p>
        <div
          v-for="item in interceptedBatchError.intercepted_list"
          :key="item.listing_id"
          class="intercepted-item-card"
        >
          <strong>#{{ item.listing_id }} {{ item.spu_code }} ({{ channelLabel(item.channel_code) }})</strong>
          <div>{{ item.block_reasons.join('；') }}</div>
        </div>
      </div>

      <template v-else-if="lastPublishResponse">
        <div class="publish-summary-row">
          <el-tag type="success" effect="dark">
            《上架完成清单》 {{ lastPublishResponse.published_list.length }} 条
          </el-tag>
          <el-tag type="danger" effect="dark">
            《异常拦截清单》 {{ lastPublishResponse.intercepted_list.length }} 条
          </el-tag>
          <el-button
            v-if="lastPublishResponse.export_file_url || lastPublishResponse.export_package_name"
            type="primary"
            size="small"
            :icon="Download"
            :loading="downloadingPack"
            data-testid="download-export-pack-btn"
            @click="
              handleDownloadExportPack(
                lastPublishResponse.export_file_url ||
                  lastPublishResponse.export_package_name ||
                  '',
              )
            "
          >
            下载精准坑位回填包 (.xlsx)
          </el-button>
        </div>

        <h4 class="drawer-sub-title">《上架完成清单》（已通过双检并进入导出包）</h4>
        <div v-if="lastPublishResponse.published_list.length === 0" class="empty-hint">
          本批次暂无合规上架条目
        </div>
        <div
          v-for="item in lastPublishResponse.published_list"
          :key="item.listing_id"
          class="published-item-card"
          :data-testid="`published-item-${item.listing_id}`"
        >
          <div>
            <strong>{{ item.spu_code }} · {{ channelLabel(item.channel_code) }}</strong>
            <div class="item-meta">平台商品 ID：{{ item.platform_item_id || '坑位包回填' }}</div>
          </div>
          <el-tag type="success" size="small">坑位回填 OK</el-tag>
        </div>

        <h4 class="drawer-sub-title" style="margin-top: 16px">
          《异常拦截清单》（绝对禁止导出平台上传包）
        </h4>
        <div v-if="lastPublishResponse.intercepted_list.length === 0" class="empty-hint">
          本批次无拦截条目
        </div>
        <div
          v-for="item in lastPublishResponse.intercepted_list"
          :key="item.listing_id"
          class="intercepted-item-card"
          :data-testid="`intercepted-item-${item.listing_id}`"
        >
          <div class="intercepted-head">
            <strong>{{ item.spu_code }} · {{ channelLabel(item.channel_code) }}</strong>
            <el-button
              link
              type="primary"
              size="small"
              @click="
                () => {
                  publishDrawerVisible = false
                  void inspectListing(item.listing_id)
                }
              "
            >
              定位补正
            </el-button>
          </div>
          <div class="intercepted-reasons">{{ item.block_reasons.join('；') }}</div>
        </div>
      </template>
    </el-drawer>

    <!-- 绕过发布巡检抽屉 (API-022 PATROL_BYPASS -> CHK-027) -->
    <el-drawer
      v-model="patrolDrawerVisible"
      title="私自绕过质检上架巡检 (API-022 PATROL_BYPASS · CHK-027)"
      size="560px"
      data-testid="patrol-bypass-drawer"
    >
      <p class="patrol-intro">
        将线上店铺在售链接与系统双检通过记录交叉核对，凡未经过 12+4 前置双检即私自手工上架的链接，自动捕获并生成 <strong>CHK-027</strong> 黄色预警工单派发视觉主管！
      </p>
      <el-form label-position="top">
        <el-form-item label="待核验线上在售 SPU 货号">
          <el-input
            v-model="patrolSnapshotForm.spu_code"
            placeholder="例如 SPU-2026AW-095"
            data-testid="patrol-spu-input"
          />
        </el-form-item>
        <el-form-item label="线上渠道">
          <el-select v-model="patrolSnapshotForm.channel_code" style="width: 100%">
            <el-option
              v-for="ch in ALL_CHANNELS"
              :key="ch.code"
              :label="ch.label"
              :value="ch.code"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="线上商品 ID">
          <el-input
            v-model="patrolSnapshotForm.platform_item_id"
            placeholder="例如 XHS-ITEM-95001"
            data-testid="patrol-item-id-input"
          />
        </el-form-item>
        <el-button
          type="danger"
          :loading="patrolling"
          data-testid="run-patrol-bypass-btn"
          @click="handleRunBypassPatrol"
        >
          立即运行绕过发布巡检
        </el-button>
      </el-form>

      <div
        v-if="patrolFindings.length > 0 || patrolTicketNos.length > 0"
        class="patrol-ticket-list"
        data-testid="patrol-bypass-results"
      >
        <h4>捕获的绕过发布违规链接 (CHK-027)</h4>
        <div
          v-for="finding in patrolFindings"
          :key="`${finding.ticket_no}-${finding.spu_code}`"
          class="patrol-ticket-card"
        >
          <div class="patrol-ticket-head">
            <strong>{{ finding.spu_code }} · {{ channelLabel(finding.channel_code) }}</strong>
            <el-tag type="warning" effect="dark" size="small">
              CHK-027 · {{ finding.ticket_no }}
            </el-tag>
          </div>
          <p class="patrol-ticket-reason">{{ finding.reason }}</p>
        </div>
        <div v-if="patrolFindings.length === 0 && patrolTicketNos.length > 0" class="ticket-chips">
          <el-tag
            v-for="tno in patrolTicketNos"
            :key="tno"
            type="warning"
            effect="dark"
            size="small"
          >
            CHK-027 · {{ tno }}
          </el-tag>
        </div>
      </div>
    </el-drawer>

    <!-- 草稿补正抽屉 (PATCH /v1/listings/{id}, 40901) -->
    <el-drawer
      v-model="patchDrawerVisible"
      title="草稿异常补正编辑 (乐观锁 40901 保护)"
      size="520px"
      data-testid="listing-patch-drawer"
    >
      <el-alert
        v-if="patchError"
        :title="patchError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="货号与渠道">
          <el-input
            :model-value="`${patchForm.spu_code} · ${channelLabel(patchForm.channel_code)} (v${patchForm.version})`"
            disabled
          />
        </el-form-item>
        <el-form-item label="渠道上架标题">
          <el-input v-model="patchForm.channel_title" @input="patchDirty = true" />
        </el-form-item>
        <el-form-item label="质检报告 URL (修复第 9 项属性缺漏)">
          <el-input
            v-model="patchForm.qc_report_url"
            placeholder="minio://biz-assets/qc/SPU-088-qc.pdf"
            data-testid="patch-qc-report-input"
            @input="patchDirty = true"
          />
        </el-form-item>
        <el-form-item label="承诺发货时效 (第 11 项属性 default_ship_window)">
          <el-select
            v-model="patchForm.default_ship_window"
            style="width: 100%"
            data-testid="patch-ship-window-select"
            @change="patchDirty = true"
          >
            <el-option
              v-for="opt in SHIP_WINDOW_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="运费/发货模板 ID (第 12 项属性 ship_template_id)">
          <el-input
            v-model="patchForm.ship_template_id"
            placeholder="例如 TPL-DY-STD-48H"
            data-testid="patch-ship-template-input"
            @input="patchDirty = true"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="patchDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="patching"
            data-testid="submit-patch-btn"
            @click="handleSubmitPatch"
          >
            保存草稿补正
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.channel-listing-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #f5f3ff 100%);
  border: 1px solid #ddd6fe;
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
  color: #6d28d9;
  background: #ede9fe;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  font-weight: 600;
  color: #b91c1c;
  background: #fee2e2;
  padding: 2px 10px;
  border-radius: 999px;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.pipeline-steps {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.step-pill {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  padding: 4px 10px;
  border-radius: 999px;
}

.step-arrow {
  color: #64748b;
  font-weight: 700;
}

.draft-generator-card {
  padding: 16px 18px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.gen-header {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.gen-hint {
  font-size: 12px;
  color: #64748b;
}

.gen-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.precondition-error-banner {
  padding: 10px 14px;
  background: #fef2f2;
  border: 1px solid #f87171;
  border-radius: 8px;
  color: #991b1b;
  font-size: 13px;
}

.precondition-warn-banner {
  padding: 10px 14px;
  background: #fffbeb;
  border: 1px solid #fbbf24;
  border-radius: 8px;
  color: #92400e;
  font-size: 13px;
}

.skipped-list {
  margin: 6px 0 0 18px;
  padding: 0;
}

.ai-degraded-banner {
  padding: 16px 18px;
  background: #fffbeb;
  border: 2px solid #f59e0b;
  border-radius: 12px;
  color: #92400e;
}

.degraded-header {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
}

.degraded-desc {
  margin: 6px 0 12px;
  font-size: 13px;
}

.manual-checklist-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.manual-checklist-card {
  padding: 10px 12px;
  background: #ffffff;
  border: 1px solid #fcd34d;
  border-radius: 8px;
}

.checklist-guidance {
  margin-top: 4px;
  font-size: 12px;
  color: #475569;
}

.toolbar-card {
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.tab-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.batch-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.table-card {
  padding: 16px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
}

.pager-bar {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.spu-channel-cell {
  display: flex;
  align-items: center;
  gap: 6px;
}

.shop-sub {
  margin-top: 3px;
  font-size: 12px;
  color: #64748b;
}

.listing-title {
  font-size: 13px;
  color: #0f172a;
}

.ticket-chips {
  margin-top: 4px;
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.platform-id {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  color: #0f766e;
}

.muted {
  color: #94a3b8;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.precheck-detail-card {
  padding: 18px 20px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.detail-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
}

.detail-top h3 {
  margin: 0;
  font-size: 16px;
  color: #0f172a;
}

.detail-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.detail-top-actions {
  display: flex;
  gap: 8px;
}

.section-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.section-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.attr-12-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.attr-cell {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  font-size: 12px;
}

.attr-cell--pass {
  background: #f0fdf4;
  border-color: #86efac;
  color: #166534;
}

.attr-cell--fail {
  background: #fef2f2;
  border-color: #f87171;
  color: #991b1b;
}

.attr-cell--exempt_domestic {
  background: #f8fafc;
  border-color: #cbd5e1;
  color: #475569;
}

.attr-cell--pending {
  background: #f8fafc;
  color: #64748b;
}

.attr-cell-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 700;
}

.attr-cell-reason {
  margin-top: 4px;
  font-size: 11px;
}

.visual-4-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.visual-card {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
}

.visual-card--pass,
.visual-card--exempted {
  background: #f0fdf4;
  border-color: #86efac;
}

.visual-card--fail {
  background: #fef2f2;
  border-color: #f87171;
}

.visual-card--pending,
.visual-card--pending_manual {
  background: #fffbeb;
  border-color: #fcd34d;
}

.visual-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.visual-card-reason {
  margin: 6px 0;
  font-size: 12px;
  color: #334155;
}

.override-box {
  padding: 12px 14px;
  background: #fffbeb;
  border: 1px solid #fcd34d;
  border-radius: 8px;
}

.override-title {
  font-size: 13px;
  font-weight: 700;
  color: #92400e;
  margin-bottom: 8px;
}

.override-row {
  display: flex;
  gap: 8px;
}

.publish-summary-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 14px;
}

.drawer-sub-title {
  margin: 0 0 8px;
  font-size: 14px;
  color: #0f172a;
}

.empty-hint {
  font-size: 12px;
  color: #94a3b8;
  margin-bottom: 10px;
}

.published-item-card {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  background: #f0fdf4;
  border: 1px solid #86efac;
  border-radius: 8px;
  margin-bottom: 8px;
}

.item-meta {
  margin-top: 3px;
  font-size: 12px;
  color: #475569;
}

.intercepted-item-card {
  padding: 10px 12px;
  background: #fef2f2;
  border: 1px solid #fca5a5;
  border-radius: 8px;
  margin-bottom: 8px;
  color: #991b1b;
}

.intercepted-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.intercepted-reasons {
  margin-top: 4px;
  font-size: 12px;
}

.batch-42216-banner {
  padding: 14px;
  background: #fef2f2;
  border: 1px solid #f87171;
  border-radius: 10px;
  color: #991b1b;
}

.patrol-intro {
  margin: 0 0 14px;
  font-size: 13px;
  color: #475569;
  line-height: 1.6;
}

.patrol-ticket-list {
  margin-top: 18px;
}

.patrol-ticket-card {
  padding: 10px 12px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  border-radius: 8px;
  margin-bottom: 8px;
}

.patrol-ticket-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.patrol-ticket-reason {
  margin: 6px 0 0;
  font-size: 12px;
  color: #78350f;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
