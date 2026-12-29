<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  DocumentChecked,
  Download,
  Edit,
  Filter,
  Plus,
  Promotion,
  Refresh,
  Search,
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
import AjBulkActionBar from '@/components/AjBulkActionBar.vue'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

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

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

// 严格锁定四渠道（天猫 / 抖音 / 视频号 / 小红书）
const ALL_CHANNELS: { code: ListingChannelCode; label: string; shortLabel: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店', shortLabel: '天猫' },
  { code: 'DOUYIN', label: '抖音旗舰店', shortLabel: '抖音' },
  { code: 'WECHAT_VIDEO', label: '微信视频号', shortLabel: '视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店', shortLabel: '小红书' },
]

const ATTR_12_DEFS: { key: string; label: string }[] = [
  { key: 'category', label: '类目匹配' },
  { key: 'sku_skc', label: '颜色尺码关联' },
  { key: 'color', label: '颜色规格' },
  { key: 'size', label: '尺码规格' },
  { key: 'code', label: '标准货号' },
  { key: 'price', label: '核准售价' },
  { key: 'composition', label: '面料成分' },
  { key: 'size_recommendation', label: '尺码推荐表' },
  { key: 'qc_report', label: '质检报告' },
  { key: 'customs_declaration', label: '进口报关单' },
  { key: 'ship_window', label: '发货时效' },
  { key: 'ship_template', label: '运费模板' },
]

const VISUAL_4_DEFS: { key: VisualCheckKey; label: string }[] = [
  { key: 'color_hue_consistency', label: '色号色调一致性' },
  { key: 'image_ocr_forbidden_words', label: '主图与详情极限词检测' },
  { key: 'sku_color_image_match', label: '颜色与规格图匹配' },
  { key: 'dimension_and_margin_compliance', label: '尺寸与留白裁剪规范' },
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
const appealExpanded = ref<boolean>(false)

const filters = reactive({
  keyword: '',
  channel_code: '',
  attr_check_status: '',
  visual_precheck_status: '',
  page: 1,
  page_size: 20,
})

// 新建草稿滑出抽屉（替代占屏内联表单；从 PAGE-008 携带 ?spu= 跳转时自动预填唤起）
const draftDrawerVisible = ref<boolean>(false)
const generateForm = reactive({
  spu_codes_text: '',
  target_channels: ['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'] as ListingChannelCode[],
  shop_code: 'MAIN_FLAGSHIP',
})
const generating = ref<boolean>(false)
const generateResult = ref<ListingDraftGenerateResponse | null>(null)
const preconditionError = ref<{ message: string; skipped_spus: SkippedSpuItem[] } | null>(null)

// 前置质检与异常优先折叠质检抽屉
const prechecking = ref<boolean>(false)
const lastPrecheckResponse = ref<ListingPrecheckResponse | null>(null)
const degradedBanner = ref<{
  message: string
  checklist: string[]
  checkedIndices: number[]
} | null>(null)
const overrideCheckKey = ref<VisualCheckKey>('image_ocr_forbidden_words')
const overrideReason = ref<string>('')

const precheckDrawerVisible = ref<boolean>(false)
const passedChecksExpanded = ref<boolean>(false)
const selectedDetail = ref<ListingDetailItem | null>(null)
const loadingDetail = ref<boolean>(false)

// 补正编辑抽屉
const patchDrawerVisible = ref<boolean>(false)
const patching = ref<boolean>(false)
const patchDirty = ref<boolean>(false)
const patchError = ref<string>('')
const SHIP_WINDOW_OPTIONS = [
  { value: '24H', label: '24 小时内发货' },
  { value: '48H', label: '48 小时内发货' },
  { value: '3D', label: '3 天内发货' },
  { value: '7D', label: '7 天内预售发货' },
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

// 批量上架进度抽屉与线上绕过巡检抽屉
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

// 清爽 5 列主表：商品款式 | 目标渠道 | 前置质检 | 状态 | 流转操作（0 成本 / 0 结算字段）
const tableColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品款式', minWidth: 260, slotName: 'spuChannel' },
  { prop: 'channel_code', label: '目标渠道', width: 120, align: 'center', slotName: 'channelCol' },
  { prop: 'precheck_summary', label: '前置质检', width: 175, align: 'center', slotName: 'precheckCol' },
  { prop: 'listing_status', label: '状态', width: 140, align: 'center', slotName: 'listingStatus' },
  { prop: 'actions', label: '流转操作', width: 220, align: 'right', slotName: 'rowActions' },
]

function asListingRow(row: Record<string, unknown>): ListingSummaryItem {
  return row as unknown as ListingSummaryItem
}

function isRowBlocked(row: ListingSummaryItem): boolean {
  return (
    row.listing_status === 'INTERCEPTED' ||
    row.listing_status === 'OFFLINE_RECTIFYING' ||
    row.attr_check_status === 'INTERCEPTED' ||
    row.visual_precheck_status === 'INTERCEPTED' ||
    (row.failed_attr_count || 0) + (row.failed_visual_count || 0) > 0
  )
}

function isRowVisualBlocked(row: ListingSummaryItem): boolean {
  return row.visual_precheck_status === 'INTERCEPTED' || (row.failed_visual_count || 0) > 0
}

function countRowFailedItems(row: ListingSummaryItem): number {
  const sum = (row.failed_attr_count || 0) + (row.failed_visual_count || 0)
  return sum > 0 ? sum : 1
}

const tabCounts = computed<ListingTabCounts>(() => {
  if (serverTabCounts.value.all > 0 || listings.value.length === 0) {
    return serverTabCounts.value
  }
  return {
    all: listings.value.length,
    pending_check: listings.value.filter((item) => item.listing_status === 'DRAFT').length,
    intercepted: listings.value.filter((item) => isRowBlocked(item)).length,
    ready_to_publish: listings.value.filter(
      (item) => item.listing_status === 'READY_TO_PUBLISH' && !isRowBlocked(item),
    ).length,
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
      detail: '待执行质检',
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
        detail: '视觉质检通过',
        ticketNo: null,
      }
    }
    return {
      key: def.key,
      label: def.label,
      status: 'PENDING',
      detail: '待视觉质检',
      ticketNo: null,
    }
  })
})

const failedVisualCards = computed<VisualCardCell[]>(() =>
  selectedVisualCards.value.filter((c) => c.status === 'FAIL' || c.status === 'PENDING_MANUAL'),
)

const passedOrPendingVisualCards = computed<VisualCardCell[]>(() =>
  selectedVisualCards.value.filter((c) => c.status !== 'FAIL' && c.status !== 'PENDING_MANUAL'),
)

const failedAttrCells = computed<AttrGridCell[]>(() =>
  selectedAttrGrid.value.filter((c) => c.status === 'FAIL'),
)

const passedOrPendingAttrCells = computed<AttrGridCell[]>(() =>
  selectedAttrGrid.value.filter((c) => c.status !== 'FAIL'),
)

const failedTotalCount = computed<number>(
  () => failedVisualCards.value.length + failedAttrCells.value.length,
)

const nonFailedChecksCount = computed<number>(
  () => passedOrPendingVisualCards.value.length + passedOrPendingAttrCells.value.length,
)

const hasPendingOnlyChecks = computed<boolean>(() => {
  if (!selectedDetail.value) {
    return true
  }
  return (
    selectedDetail.value.attr_check_status === 'PENDING' &&
    selectedDetail.value.visual_precheck_status === 'PENDING' &&
    failedTotalCount.value === 0
  )
})

function channelLabel(code: string): string {
  const found = ALL_CHANNELS.find((item) => item.code === code)
  return found ? found.label : code
}

function rowListingBadgeTone(row: ListingSummaryItem): BadgeStatus {
  if (isRowBlocked(row)) {
    return 'danger'
  }
  if (row.listing_status === 'PUBLISHED' || row.listing_status === 'READY_TO_PUBLISH') {
    return 'success'
  }
  if (row.listing_status === 'AI_CHECKING') {
    return 'violet'
  }
  return 'muted'
}

function rowListingStatusText(row: ListingSummaryItem): string {
  if (row.listing_status === 'OFFLINE_RECTIFYING') {
    return '下架整改'
  }
  if (isRowBlocked(row)) {
    return '已拦截'
  }
  const map: Record<string, string> = {
    DRAFT: '待质检',
    AI_CHECKING: '质检中',
    INTERCEPTED: '已拦截',
    READY_TO_PUBLISH: '可发布',
    PUBLISHED: '已上架',
    OFFLINE_RECTIFYING: '下架整改',
  }
  return map[row.listing_status] ?? '待质检'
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

function clearSelection(): void {
  selectedListingIds.value = []
}

function selectChannelFilter(code: '' | ListingChannelCode): void {
  filters.channel_code = filters.channel_code === code ? '' : code
  filters.page = 1
  void fetchListings()
}

function selectStatusTab(tabValue: string): void {
  activeTab.value = tabValue
  handleTabChange()
}

function resetPopoverFilters(): void {
  filters.keyword = ''
  filters.attr_check_status = ''
  filters.visual_precheck_status = ''
  filters.page = 1
  void fetchListings()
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
      attr_check_status: filters.attr_check_status || undefined,
      visual_precheck_status: filters.visual_precheck_status || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    listings.value = data.records
    total.value = data.total
    serverTabCounts.value = data.tab_counts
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

async function inspectListing(listingId: number, openDrawer = true): Promise<void> {
  if (openDrawer) {
    precheckDrawerVisible.value = true
    passedChecksExpanded.value = false
  }
  loadingDetail.value = true
  try {
    const detailData = await getChannelListingDetail(listingId)
    selectedDetail.value = detailData
    const visJson = detailData.visual_4_precheck_json || {}
    if (visJson.degraded_to_manual === true && Array.isArray(visJson.manual_checklist)) {
      degradedBanner.value = {
        message: String(
          visJson.degraded_reason ??
            '视觉质检服务超过 10 秒保护时限，已切换为 4 项人工逐项核对清单',
        ),
        checklist: visJson.manual_checklist.map(String),
        checkedIndices: [],
      }
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '加载质检详情失败')
  } finally {
    loadingDetail.value = false
  }
}

function openDraftDrawer(prefillSpu?: string): void {
  preconditionError.value = null
  generateResult.value = null
  if (prefillSpu) {
    generateForm.spu_codes_text = prefillSpu
  }
  draftDrawerVisible.value = true
}

async function handleGenerateDrafts(): Promise<void> {
  preconditionError.value = null
  generateResult.value = null

  const spuCodes = generateForm.spu_codes_text
    .split(/[\s,，;；]+/)
    .map((item) => item.trim())
    .filter(Boolean)

  if (spuCodes.length === 0) {
    ElMessage.warning('请输入至少 1 个已齐套的款式货号')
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
      ElMessage.success(`成功生成 ${res.created_drafts.length} 条四渠道上架草稿`)
      draftDrawerVisible.value = false
    }
    await fetchListings()
  } catch (err: unknown) {
    const preErr = extractPreconditionError(err)
    if (preErr) {
      preconditionError.value = preErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '生成四渠道草稿失败')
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
        '视觉质检服务超过 10 秒保护时限，已自动切换为 4 项人工逐项核对清单，严禁默认绿灯放行。',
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
    ElMessage.warning('请先勾选至少 1 条渠道草稿再执行前置质检')
    return
  }
  if (withVisualOverride && overrideReason.value.trim().length < 4) {
    ElMessage.warning('人工复核豁免必须填写不少于 4 个字的复核依据')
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
      ElMessage.warning(`质检完成：${res.degraded_count} 条触发超时降级，请完成人工核对清单`)
    } else if (res.intercepted_count > 0) {
      ElMessage.warning(`质检完成：${res.ready_count} 条可发布，${res.intercepted_count} 条已拦截待修`)
    } else {
      ElMessage.success(`质检全部通过：${res.ready_count} 条已进入可发布队列`)
    }

    await fetchListings()
    if (selectedDetail.value && ids.includes(selectedDetail.value.id)) {
      await inspectListing(selectedDetail.value.id, precheckDrawerVisible.value)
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
    ElMessage.error(err instanceof Error ? err.message : '前置质检执行失败')
  } finally {
    prechecking.value = false
  }
}

async function handleBatchPublish(targetIds?: number[]): Promise<void> {
  const ids = targetIds && targetIds.length > 0 ? targetIds : selectedListingIds.value
  if (ids.length === 0) {
    ElMessage.warning('请先勾选需要发布的渠道草稿')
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
        `已发布 ${res.published_list.length} 条合规草稿；${res.intercepted_list.length} 条未过检草稿已留在拦截清单，未进入导出包`,
      )
    } else {
      ElMessage.success(`批量发布完成：共上架 ${res.published_list.length} 条合规草稿`)
    }
    await fetchListings()
  } catch (err: unknown) {
    const batchErr = extractInterceptedBatchError(err)
    if (batchErr) {
      interceptedBatchError.value = batchErr
      lastPublishResponse.value = null
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '批量发布执行失败')
  } finally {
    publishing.value = false
  }
}

async function handleDownloadExportPack(packageNameOrUrl: string): Promise<void> {
  downloadingPack.value = true
  try {
    const { blob, filename } = await downloadListingExportPackage(packageNameOrUrl)
    triggerExportBlobDownload(blob, filename)
    ElMessage.success(`已导出坑位回填包：${filename}`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载坑位回填包失败')
  } finally {
    downloadingPack.value = false
  }
}

async function handleRunBypassPatrol(): Promise<void> {
  const spuCode = patrolSnapshotForm.spu_code.trim()
  if (!spuCode) {
    ElMessage.warning('请填写待核验的线上在售款式货号')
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
        `巡检捕获 ${Math.max(res.bypass_findings.length, res.bypass_alert_tickets.length)} 条未过检私自上架链接，已生成督办工单`,
      )
    } else {
      ElMessage.success('巡检通过：未发现绕过前置质检私自上架的链接')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '线上绕过巡检执行失败')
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
    ElMessage.success('草稿字段已补正，请点击「重新检测」更新质检结论')
    await fetchListings()
  } catch (err: unknown) {
    patchError.value = err instanceof Error ? err.message : '保存草稿补正失败'
  } finally {
    patching.value = false
  }
}

function handleAppealClick(): void {
  if (canVisualOverride.value) {
    appealExpanded.value = true
    return
  }
  ElMessage.info('已记录人工复核申请，请联系视觉主管或总经理在复核通道确认放行')
}

function goBackToVisualStudio(spuCode?: string): void {
  const code = (spuCode || '').trim()
  void goToFlow('/visual/packages', code ? { spu: code } : undefined)
}

function goToRiskPatrol(spuCode?: string): void {
  const code = (spuCode || '').trim()
  void goToFlow('/risk/compliance', code ? { spu: code } : undefined)
}

onMounted(() => {
  const query = readFlowQuery()
  const inboundSpu = query.spu || query.spu_code || ''
  if (query.keyword) {
    filters.keyword = query.keyword
  }
  if (inboundSpu) {
    generateForm.spu_codes_text = inboundSpu
    if (authStore.hasPerm('ops:listing:draft')) {
      draftDrawerVisible.value = true
    }
  }
  void fetchListings()
})

defineExpose({
  draftDrawerVisible,
  precheckDrawerVisible,
  passedChecksExpanded,
  openDraftDrawer,
  inspectListing,
})
</script>

<template>
  <div class="aj-page listing-page" data-testid="channel-listing-page">
    <!-- 顶部清爽页头（对齐效果图 10，无内部编码） -->
    <AjPageHeader
      title="四渠道上架"
      :status-pill="tabCounts.intercepted > 0 ? `${tabCounts.intercepted} 条已拦截` : `可发布 ${tabCounts.ready_to_publish} 条`"
      :status-tone="tabCounts.intercepted > 0 ? 'danger' : 'success'"
      :status-pulse="tabCounts.intercepted > 0"
    >
      <template #actions>
        <button
          v-perm="'ops:listing:publish'"
          type="button"
          class="aj-btn aj-btn--ghost"
          data-testid="open-patrol-bypass-btn"
          @click="patrolDrawerVisible = true"
        >
          线上绕过巡检
        </button>

        <button
          v-perm="'ops:listing:precheck'"
          type="button"
          class="aj-btn aj-btn--secondary"
          :disabled="prechecking"
          data-testid="run-precheck-btn"
          @click="handleRunPrecheck()"
        >
          <el-icon><DocumentChecked /></el-icon>
          <span>前置质检 ({{ selectedListingIds.length }})</span>
        </button>

        <button
          v-perm="'ops:listing:publish'"
          type="button"
          class="aj-btn aj-btn--secondary"
          :disabled="publishing"
          data-testid="batch-publish-btn"
          @click="handleBatchPublish()"
        >
          <el-icon><Promotion /></el-icon>
          <span>批量发布 ({{ selectedListingIds.length }})</span>
        </button>

        <button
          v-perm="'ops:listing:draft'"
          type="button"
          class="aj-btn aj-btn--primary"
          data-testid="open-draft-drawer-btn"
          @click="openDraftDrawer()"
        >
          <el-icon><Plus /></el-icon>
          <span>新建草稿</span>
        </button>
      </template>
    </AjPageHeader>

    <!-- 四渠道实心标签筛选条 + 状态分段 + 筛选气泡 -->
    <section class="aj-toolbar-inline listing-filter-strip">
      <div class="channel-chip-filters" role="group" aria-label="目标渠道筛选">
        <button
          type="button"
          class="ch-filter-btn"
          :class="{ 'is-active': filters.channel_code === '' }"
          @click="selectChannelFilter('')"
        >
          全部渠道
        </button>
        <button
          v-for="ch in ALL_CHANNELS"
          :key="ch.code"
          type="button"
          class="ch-filter-btn ch-filter-btn--chip"
          :class="{ 'is-active': filters.channel_code === ch.code }"
          :data-testid="`channel-filter-${ch.code}`"
          @click="selectChannelFilter(ch.code)"
        >
          <AjChannelChip :channel="ch.code" :label="ch.shortLabel" />
        </button>
      </div>

      <div class="filter-right">
        <div class="aj-seg-inline" role="radiogroup" aria-label="草稿状态视图">
          <label class="aj-seg-inline__item" :class="{ 'is-active': activeTab === 'ALL' }">
            <input
              type="radio"
              name="listing-tab"
              value="ALL"
              :checked="activeTab === 'ALL'"
              class="sr-only-radio"
              @change="selectStatusTab('ALL')"
            />
            <span>全部</span>
            <span class="seg-count aj-num">{{ tabCounts.all }}</span>
          </label>
          <label class="aj-seg-inline__item" :class="{ 'is-active': activeTab === 'DRAFT' }">
            <input
              type="radio"
              name="listing-tab"
              value="DRAFT"
              :checked="activeTab === 'DRAFT'"
              class="sr-only-radio"
              @change="selectStatusTab('DRAFT')"
            />
            <span>待质检</span>
            <span class="seg-count aj-num">{{ tabCounts.pending_check }}</span>
          </label>
          <label
            class="aj-seg-inline__item"
            :class="{ 'is-active': activeTab === 'INTERCEPTED' }"
            data-testid="tab-intercepted"
          >
            <input
              type="radio"
              name="listing-tab"
              value="INTERCEPTED"
              :checked="activeTab === 'INTERCEPTED'"
              class="sr-only-radio"
              @change="selectStatusTab('INTERCEPTED')"
            />
            <span>已拦截</span>
            <span class="seg-count aj-num">{{ tabCounts.intercepted }}</span>
          </label>
          <label
            class="aj-seg-inline__item"
            :class="{ 'is-active': activeTab === 'READY_TO_PUBLISH' }"
          >
            <input
              type="radio"
              name="listing-tab"
              value="READY_TO_PUBLISH"
              :checked="activeTab === 'READY_TO_PUBLISH'"
              class="sr-only-radio"
              @change="selectStatusTab('READY_TO_PUBLISH')"
            />
            <span>可发布</span>
            <span class="seg-count aj-num">{{ tabCounts.ready_to_publish }}</span>
          </label>
          <label
            class="aj-seg-inline__item"
            :class="{ 'is-active': activeTab === 'PUBLISHED' }"
            data-testid="tab-published"
          >
            <input
              type="radio"
              name="listing-tab"
              value="PUBLISHED"
              :checked="activeTab === 'PUBLISHED'"
              class="sr-only-radio"
              @change="selectStatusTab('PUBLISHED')"
            />
            <span>已上架</span>
            <span class="seg-count aj-num">{{ tabCounts.published }}</span>
          </label>
        </div>

        <el-popover placement="bottom-end" :width="280" trigger="click">
          <template #reference>
            <button type="button" class="aj-btn aj-btn--secondary" data-testid="listing-filter-popover-btn">
              <el-icon><Filter /></el-icon>
              <span>筛选 ▾</span>
            </button>
          </template>
          <div class="popover-filter-stack">
            <el-input
              v-model="filters.keyword"
              placeholder="输入货号或上架标题"
              clearable
              @keyup.enter="handleFilterSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-select
              v-model="filters.attr_check_status"
              placeholder="属性核对结论"
              clearable
              style="width: 100%"
            >
              <el-option label="属性核对通过" value="PASS" />
              <el-option label="属性未通过" value="INTERCEPTED" />
              <el-option label="属性待核对" value="PENDING" />
            </el-select>
            <el-select
              v-model="filters.visual_precheck_status"
              placeholder="视觉质检结论"
              clearable
              style="width: 100%"
            >
              <el-option label="视觉质检通过" value="PASS" />
              <el-option label="视觉未通过" value="INTERCEPTED" />
              <el-option label="视觉待质检" value="PENDING" />
            </el-select>
            <div class="popover-filter-actions">
              <el-button plain @click="resetPopoverFilters">重置</el-button>
              <el-button type="primary" @click="handleFilterSearch">应用</el-button>
            </div>
          </div>
        </el-popover>

        <button type="button" class="aj-btn aj-btn--ghost" @click="fetchListings">
          <el-icon><Refresh /></el-icon>
          <span>刷新</span>
        </button>
      </div>
    </section>

    <!-- 10 秒超时安全降级人工核对清单横幅 -->
    <section
      v-if="degradedBanner"
      class="aj-panel degraded-panel"
      data-testid="ai-timeout-degraded-banner"
    >
      <div class="degraded-header">
        <StatusBadge status="warning" label="质检超时降级" />
        <span class="degraded-title">视觉服务响应超时：已切换为 4 项人工逐项核对清单，绝不默认绿灯放行</span>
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
            <span>人工核对项 #{{ idx + 1 }}</span>
          </el-checkbox>
          <div class="checklist-guidance">{{ itemText }}</div>
        </div>
      </div>
    </section>

    <el-alert v-if="listError" :title="listError" type="error" show-icon closable />

    <!-- 主画布：高留白全宽 5 列上架流水表（点击行或「查看质检」滑出异常优先质检抽屉） -->
    <section class="aj-panel listing-table-panel">
      <SmartBizTable
        :data="listingTableRows"
        :columns="tableColumns"
        :loading="loadingList"
        row-key="id"
        data-testid="channel-listing-table"
        @row-click="(row) => inspectListing(asListingRow(row).id)"
      >
        <template #spuChannel="{ row }">
          <div class="garment-select-cell" @click.stop>
            <el-checkbox
              :model-value="isSelected(asListingRow(row).id)"
              :data-testid="`select-listing-${asListingRow(row).id}`"
              @change="(val: unknown) => toggleSelect(asListingRow(row).id, Boolean(val))"
            />
            <div class="garment-clickable" @click="inspectListing(asListingRow(row).id)">
              <AjGarmentCell
                :title="asListingRow(row).spu_name || asListingRow(row).channel_title || ''"
                :code="asListingRow(row).spu_code || ''"
                :subtitle="formatHumanTime(asListingRow(row).updated_at)"
              />
            </div>
          </div>
        </template>

        <template #channelCol="{ row }">
          <AjChannelChip :channel="asListingRow(row).channel_code" />
        </template>

        <template #precheckCol="{ row }">
          <span
            v-if="isRowBlocked(asListingRow(row))"
            class="aj-pill aj-pill--danger aj-num"
            :data-testid="`precheck-summary-${asListingRow(row).id}`"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            <span>{{ countRowFailedItems(asListingRow(row)) }} 项待修</span>
          </span>
          <span
            v-else-if="
              asListingRow(row).attr_check_status === 'PASS' &&
                asListingRow(row).visual_precheck_status === 'PASS'
            "
            class="aj-pill aj-pill--success aj-num"
            :data-testid="`precheck-summary-${asListingRow(row).id}`"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            <span>16/16 通过</span>
          </span>
          <span
            v-else
            class="aj-pill aj-pill--muted"
            :data-testid="`precheck-summary-${asListingRow(row).id}`"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            <span>待质检</span>
          </span>
        </template>

        <template #listingStatus="{ row }">
          <StatusBadge
            :status="rowListingBadgeTone(asListingRow(row))"
            :label="rowListingStatusText(asListingRow(row))"
            :pulse="isRowBlocked(asListingRow(row))"
            :data-testid="`listing-status-${asListingRow(row).id}`"
          />
        </template>

        <template #rowActions="{ row }">
          <div class="row-actions" @click.stop>
            <button
              type="button"
              class="aj-flow-link"
              :data-testid="`inspect-listing-btn-${asListingRow(row).id}`"
              @click="inspectListing(asListingRow(row).id)"
            >
              查看质检
            </button>

            <button
              v-if="isRowVisualBlocked(asListingRow(row))"
              type="button"
              class="aj-flow-link"
              :data-testid="`flow-back-visual-${asListingRow(row).id}`"
              @click="goBackToVisualStudio(asListingRow(row).spu_code)"
            >
              回视觉台 ↗
            </button>
            <button
              v-else-if="asListingRow(row).listing_status === 'PUBLISHED'"
              type="button"
              class="aj-flow-link aj-flow-link--accent"
              :data-testid="`flow-to-risk-${asListingRow(row).id}`"
              @click="goToRiskPatrol(asListingRow(row).spu_code)"
            >
              去巡检 →
            </button>
            <button
              v-else-if="!isRowBlocked(asListingRow(row)) && asListingRow(row).listing_status === 'READY_TO_PUBLISH'"
              v-perm="'ops:listing:publish'"
              type="button"
              class="aj-flow-link aj-flow-link--accent"
              @click="handleBatchPublish([asListingRow(row).id])"
            >
              立即发布
            </button>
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

    <!-- 浮动底部批量操作胶囊条 -->
    <AjBulkActionBar :count="selectedListingIds.length" label="条草稿" @clear="clearSelection">
      <button v-perm="'ops:listing:precheck'" type="button" @click="handleRunPrecheck()">
        执行前置质检
      </button>
      <button v-perm="'ops:listing:publish'" type="button" @click="handleBatchPublish()">
        批量发布合规草稿
      </button>
    </AjBulkActionBar>

    <!-- ==================== 滑出抽屉 ①：新建草稿（按需滑出，告别主屏表单堆砌） ==================== -->
    <el-drawer
      v-model="draftDrawerVisible"
      title="新建四渠道上架草稿"
      size="520px"
      :append-to-body="false"
      data-testid="draft-generator-drawer"
    >
      <div class="drawer-stack" data-testid="draft-generator-bar">
        <p class="drawer-intro">
          输入已完成商品主档核准且五槽位素材齐套的款式货号，一键同步生成四渠道待质检草稿。
        </p>

        <el-form label-position="top">
          <el-form-item label="款式货号（多个货号用逗号或换行分隔）" required>
            <el-input
              v-model="generateForm.spu_codes_text"
              type="textarea"
              :rows="3"
              placeholder="例如 SPU-2026AW-088"
              data-testid="gen-spu-codes-input"
            />
          </el-form-item>

          <el-form-item label="目标上架渠道" required>
            <el-checkbox-group v-model="generateForm.target_channels" class="gen-channel-checks">
              <el-checkbox v-for="ch in ALL_CHANNELS" :key="ch.code" :value="ch.code">
                {{ ch.label }}
              </el-checkbox>
            </el-checkbox-group>
          </el-form-item>
        </el-form>

        <div
          v-if="preconditionError"
          class="aj-callout aj-callout--danger"
          data-testid="precondition-42215-banner"
        >
          <div class="callout-head-row">
            <span>前置条件未满足，无法生成草稿：{{ preconditionError.message }}</span>
            <button
              type="button"
              class="aj-flow-link"
              @click="goBackToVisualStudio(generateForm.spu_codes_text.split(/[\s,，;；]+/)[0])"
            >
              回视觉台补齐 ↗
            </button>
          </div>
          <ul v-if="preconditionError.skipped_spus.length > 0" class="skipped-list">
            <li v-for="item in preconditionError.skipped_spus" :key="item.spu_code">
              <span class="aj-num">{{ item.spu_code }}</span>：{{ item.reason }}
            </li>
          </ul>
        </div>

        <div
          v-if="generateResult && generateResult.skipped_spus.length > 0"
          class="aj-callout aj-callout--warning"
        >
          <span>
            已生成 {{ generateResult.created_drafts.length }} 条草稿，以下货号未满足准入被跳过：
          </span>
          <ul class="skipped-list">
            <li v-for="item in generateResult.skipped_spus" :key="item.spu_code">
              <span class="aj-num">{{ item.spu_code }}</span>：{{ item.reason }}
            </li>
          </ul>
        </div>
      </div>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="draftDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="generating"
            data-testid="batch-generate-drafts-btn"
            @click="handleGenerateDrafts"
          >
            生成四渠道草稿
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- ==================== 滑出抽屉 ②：上架质检详情（异常优先展开 + 已通过单行折叠，对齐效果图 10） ==================== -->
    <el-drawer
      v-model="precheckDrawerVisible"
      size="520px"
      :append-to-body="false"
      data-testid="listing-precheck-detail-panel"
    >
      <template #header>
        <div class="precheck-drawer-head">
          <div class="precheck-drawer-head__left">
            <h3 class="precheck-drawer-title">上架质检详情</h3>
            <span v-if="failedTotalCount > 0" class="aj-pill aj-pill--danger aj-num">
              <span class="aj-pill__dot aj-breathe-dot" aria-hidden="true" />
              <span>{{ failedTotalCount }} 项未通过</span>
            </span>
            <span v-else-if="!hasPendingOnlyChecks" class="aj-pill aj-pill--success aj-num">
              <span class="aj-pill__dot" aria-hidden="true" />
              <span>16/16 已通过</span>
            </span>
            <span v-else class="aj-pill aj-pill--muted">
              <span class="aj-pill__dot" aria-hidden="true" />
              <span>待执行质检</span>
            </span>
          </div>

          <button
            v-if="selectedDetail && selectedDetail.listing_status === 'PUBLISHED'"
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            data-testid="drawer-to-risk-btn"
            @click="goToRiskPatrol(selectedDetail.spu_code)"
          >
            去巡检 →
          </button>
          <button
            v-else-if="selectedDetail"
            type="button"
            class="aj-flow-link"
            data-testid="drawer-back-visual-btn"
            @click="goBackToVisualStudio(selectedDetail.spu_code)"
          >
            回视觉台 ↗
          </button>
        </div>
      </template>

      <el-skeleton v-if="loadingDetail && !selectedDetail" :rows="5" animated />

      <div v-else-if="selectedDetail" class="drawer-stack">
        <!-- 款式与渠道摘要条 -->
        <div class="detail-garment-bar">
          <AjGarmentCell
            :title="selectedDetail.spu_name || selectedDetail.channel_title"
            :code="selectedDetail.spu_code"
            :subtitle="selectedDetail.channel_title"
          />
          <div class="detail-garment-badges">
            <AjChannelChip :channel="selectedDetail.channel_code" />
            <StatusBadge
              :status="rowListingBadgeTone(selectedDetail)"
              :label="rowListingStatusText(selectedDetail)"
              :pulse="isRowBlocked(selectedDetail)"
            />
          </div>
        </div>

        <div v-if="attrTicketNo || visualTicketNo" class="ticket-chips">
          <span
            v-if="attrTicketNo"
            class="aj-pill aj-pill--warning aj-num"
            data-testid="chk003-ticket-badge"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            <span>属性待修工单 {{ attrTicketNo }}</span>
          </span>
          <span
            v-if="visualTicketNo"
            class="aj-pill aj-pill--warning aj-num"
            data-testid="chk025-ticket-badge"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            <span>视觉待修工单 {{ visualTicketNo }}</span>
          </span>
        </div>

        <!-- 1. 异常优先：默认置顶展开全部「未通过项」 -->
        <section
          v-if="failedTotalCount > 0"
          class="failed-section"
          data-testid="failed-checks-section"
        >
          <div class="failed-section__title aj-num">未通过项 ({{ failedTotalCount }})</div>

          <div
            v-for="card in failedVisualCards"
            :key="card.key"
            class="failed-visual-card"
            :data-testid="`visual-card-${card.key}`"
          >
            <div class="failed-visual-thumb">
              <svg width="34" height="44" viewBox="0 0 32 42" fill="none" aria-hidden="true">
                <path
                  d="M12.5 8.5L9.5 11L6.5 22L10 23L11.2 16.5L10.5 34.5H21.5L20.8 16.5L22 23L25.5 22L22.5 11L19.5 8.5L16 12L12.5 8.5Z"
                  stroke="#B42318"
                  stroke-width="1.3"
                  stroke-linejoin="round"
                />
              </svg>
              <span class="ocr-highlight-tag">异常定位</span>
            </div>
            <div class="failed-visual-body">
              <div class="failed-visual-head">
                <span class="failed-item-label">{{ card.label }}</span>
                <span class="aj-pill aj-pill--danger">
                  <span class="aj-pill__dot" aria-hidden="true" />
                  <span>未通过</span>
                </span>
              </div>
              <p class="failed-item-detail">{{ card.detail || '视觉检测未通过，请更换合规素材' }}</p>
            </div>
          </div>

          <div
            v-for="cell in failedAttrCells"
            :key="cell.key"
            class="failed-attr-card"
            :data-testid="`attr-cell-${cell.key}`"
          >
            <div class="failed-visual-head">
              <span class="failed-item-label">{{ cell.label }}</span>
              <span class="aj-pill aj-pill--danger">
                <span class="aj-pill__dot" aria-hidden="true" />
                <span>缺漏待补</span>
              </span>
            </div>
            <p class="failed-item-detail">{{ cell.detail || '主档或坑位属性缺失，请点击补正字段修复' }}</p>
          </div>

          <!-- 视觉误报申诉与主管留痕复核豁免 -->
          <div
            v-if="canVisualOverride && selectedDetail.visual_precheck_status === 'INTERCEPTED'"
            class="override-box"
            :class="{ 'is-highlighted': appealExpanded }"
            data-testid="visual-override-box"
          >
            <div class="override-title">视觉误报人工复核豁免</div>
            <div class="override-row">
              <el-select v-model="overrideCheckKey" style="width: 100%">
                <el-option
                  v-for="def in VISUAL_4_DEFS"
                  :key="def.key"
                  :label="def.label"
                  :value="def.key"
                />
              </el-select>
              <el-input
                v-model="overrideReason"
                placeholder="填写人工复核确认依据（至少 4 个字，写入审计记录）"
                data-testid="visual-override-reason-input"
              />
              <el-button
                type="primary"
                :loading="prechecking"
                data-testid="visual-override-submit-btn"
                @click="handleRunPrecheck([selectedDetail.id], true)"
              >
                确认豁免并重检
              </el-button>
            </div>
          </div>
        </section>

        <!-- 2. 已通过 / 待检项：收纳为单行翡翠绿折叠条（点击按需展开） -->
        <section class="passed-accordion">
          <button
            type="button"
            class="aj-collapsible-bar passed-summary-bar"
            :class="{ 'is-emerald': !hasPendingOnlyChecks }"
            data-testid="passed-checks-collapsible"
            @click="passedChecksExpanded = !passedChecksExpanded"
          >
            <span class="passed-summary-bar__left aj-num">
              <el-icon v-if="!hasPendingOnlyChecks"><Check /></el-icon>
              <span>
                {{
                  hasPendingOnlyChecks
                    ? `待执行质检 ${nonFailedChecksCount} 项`
                    : `已通过 ${nonFailedChecksCount} 项校验`
                }}
              </span>
            </span>
            <span class="passed-summary-bar__toggle">
              {{ passedChecksExpanded ? '收起 ▾' : '展开 ▸' }}
            </span>
          </button>

          <div
            v-show="passedChecksExpanded"
            class="passed-expanded-grid"
            data-testid="passed-checks-body"
          >
            <div
              v-for="cell in passedOrPendingAttrCells"
              :key="cell.key"
              class="passed-mini-cell"
              :data-testid="`attr-cell-${cell.key}`"
            >
              <span class="passed-mini-label">{{ cell.label }}</span>
              <span class="passed-mini-status">
                {{ cell.status === 'EXEMPT_DOMESTIC' ? '免检' : cell.status === 'PASS' ? '通过' : '待检' }}
              </span>
            </div>

            <div
              v-for="card in passedOrPendingVisualCards"
              :key="card.key"
              class="passed-mini-cell"
              :data-testid="`visual-card-${card.key}`"
            >
              <span class="passed-mini-label">{{ card.label }}</span>
              <span class="passed-mini-status">
                {{ card.status === 'EXEMPTED' ? '已复核豁免' : card.status === 'PASS' ? '通过' : '待检' }}
              </span>
            </div>
          </div>
        </section>
      </div>

      <template #footer>
        <div v-if="selectedDetail" class="drawer-footer">
          <button
            v-perm="'ops:listing:draft'"
            type="button"
            class="aj-btn aj-btn--secondary"
            data-testid="open-patch-drawer-btn"
            @click="openPatchDrawer(selectedDetail)"
          >
            <el-icon><Edit /></el-icon>
            <span>补正字段</span>
          </button>

          <button
            v-if="selectedDetail.visual_precheck_status === 'INTERCEPTED'"
            type="button"
            class="aj-btn aj-btn--secondary"
            data-testid="ai-appeal-link"
            @click="handleAppealClick"
          >
            人工复核
          </button>

          <button
            v-perm="'ops:listing:precheck'"
            type="button"
            class="aj-btn aj-btn--primary"
            :disabled="prechecking"
            data-testid="drawer-recheck-btn"
            @click="handleRunPrecheck([selectedDetail.id])"
          >
            重新检测
          </button>
        </div>
      </template>
    </el-drawer>

    <!-- 批量上架进度与坑位回填清单抽屉 -->
    <el-drawer
      v-model="publishDrawerVisible"
      title="批量发布与坑位回填清单"
      size="640px"
      data-testid="batch-publish-drawer"
    >
      <el-skeleton v-if="publishing" :rows="5" animated />

      <div
        v-else-if="interceptedBatchError"
        class="aj-callout aj-callout--danger"
        data-testid="publish-42216-banner"
      >
        <span>批量发布已拦截：{{ interceptedBatchError.message }}</span>
        <p class="callout-desc">所选草稿均未通过前置质检，系统已阻止导出上传包。</p>
        <div
          v-for="item in interceptedBatchError.intercepted_list"
          :key="item.listing_id"
          class="intercepted-item-card"
        >
          <div class="aj-num">{{ item.spu_code }}（{{ channelLabel(item.channel_code) }}）</div>
          <div>{{ item.block_reasons.join('；') }}</div>
        </div>
      </div>

      <template v-else-if="lastPublishResponse">
        <div class="publish-summary-row">
          <StatusBadge
            status="success"
            :label="`已上架 ${lastPublishResponse.published_list.length} 条`"
          />
          <StatusBadge
            status="danger"
            :label="`已拦截 ${lastPublishResponse.intercepted_list.length} 条`"
          />
          <el-button
            v-if="lastPublishResponse.export_file_url || lastPublishResponse.export_package_name"
            type="primary"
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
            下载坑位回填包 (.xlsx)
          </el-button>
        </div>

        <h4 class="drawer-sub-title">已上架清单</h4>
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
            <div class="item-head-inline">
              <span class="item-spu aj-num">{{ item.spu_code }}</span>
              <AjChannelChip :channel="item.channel_code" size="sm" />
            </div>
            <div class="item-meta aj-num">平台商品编号：{{ item.platform_item_id || '已写入回填包' }}</div>
          </div>
          <button
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            @click="goToRiskPatrol(item.spu_code)"
          >
            去巡检 →
          </button>
        </div>

        <h4 class="drawer-sub-title drawer-sub-title--mt">异常拦截清单（未进入导出包）</h4>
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
            <div class="item-head-inline">
              <span class="item-spu aj-num">{{ item.spu_code }}</span>
              <AjChannelChip :channel="item.channel_code" size="sm" />
            </div>
            <button
              type="button"
              class="aj-flow-link"
              @click="
                () => {
                  publishDrawerVisible = false
                  void inspectListing(item.listing_id)
                }
              "
            >
              定位补正 →
            </button>
          </div>
          <div class="intercepted-reasons">{{ item.block_reasons.join('；') }}</div>
        </div>
      </template>
    </el-drawer>

    <!-- 线上绕过发布巡检抽屉 -->
    <el-drawer
      v-model="patrolDrawerVisible"
      title="线上绕过质检上架巡检"
      size="540px"
      data-testid="patrol-bypass-drawer"
    >
      <p class="drawer-intro">
        将店铺线上在售链接与前置质检记录交叉比对，自动捕获未经质检私自手工上架的商品并派发督办工单。
      </p>
      <el-form label-position="top">
        <el-form-item label="待核验线上在售款式货号">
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
        <el-form-item label="线上商品编号">
          <el-input
            v-model="patrolSnapshotForm.platform_item_id"
            placeholder="例如 XHS-ITEM-95001"
            data-testid="patrol-item-id-input"
          />
        </el-form-item>
        <el-button
          type="primary"
          :loading="patrolling"
          data-testid="run-patrol-bypass-btn"
          @click="handleRunBypassPatrol"
        >
          立即核验线上链接
        </el-button>
      </el-form>

      <div
        v-if="patrolFindings.length > 0 || patrolTicketNos.length > 0"
        class="patrol-ticket-list"
        data-testid="patrol-bypass-results"
      >
        <h4 class="drawer-sub-title">已捕获绕过质检链接</h4>
        <div
          v-for="finding in patrolFindings"
          :key="`${finding.ticket_no}-${finding.spu_code}`"
          class="patrol-ticket-card"
        >
          <div class="patrol-ticket-head">
            <div class="item-head-inline">
              <span class="item-spu aj-num">{{ finding.spu_code }}</span>
              <AjChannelChip :channel="finding.channel_code" size="sm" />
            </div>
            <StatusBadge status="warning" :label="`督办工单 ${finding.ticket_no}`" />
          </div>
          <p class="patrol-ticket-reason">{{ finding.reason }}</p>
        </div>
        <div v-if="patrolFindings.length === 0 && patrolTicketNos.length > 0" class="ticket-chips">
          <StatusBadge
            v-for="tno in patrolTicketNos"
            :key="tno"
            status="warning"
            :label="`督办工单 ${tno}`"
          />
        </div>
      </div>
    </el-drawer>

    <!-- 草稿补正抽屉 -->
    <el-drawer
      v-model="patchDrawerVisible"
      title="补正上架草稿属性"
      size="520px"
      data-testid="listing-patch-drawer"
    >
      <el-alert
        v-if="patchError"
        :title="patchError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <el-form-item label="款式与目标渠道">
          <el-input
            :model-value="`${patchForm.spu_code} · ${channelLabel(patchForm.channel_code)}`"
            disabled
          />
        </el-form-item>
        <el-form-item label="渠道上架标题">
          <el-input v-model="patchForm.channel_title" @input="patchDirty = true" />
        </el-form-item>
        <el-form-item label="质检报告地址">
          <el-input
            v-model="patchForm.qc_report_url"
            placeholder="填写有效质检报告文件地址"
            data-testid="patch-qc-report-input"
            @input="patchDirty = true"
          />
        </el-form-item>
        <el-form-item label="承诺发货时效">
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
        <el-form-item label="运费模板编号">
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
            保存补正
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.listing-filter-strip {
  gap: 16px;
}

.channel-chip-filters {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ch-filter-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 34px;
  padding: 0 14px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line-strong);
  background-color: var(--aj-surface);
  color: var(--aj-ink-2);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-label, 13px);
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    transform var(--aj-dur-press) var(--aj-ease-standard);
}

.ch-filter-btn--chip {
  padding: 4px;
  border-color: transparent;
  background-color: transparent;
}

.ch-filter-btn.is-active {
  border-color: var(--aj-ink);
  background-color: var(--aj-ink);
  color: var(--aj-on-hero);
}

.ch-filter-btn--chip.is-active {
  background-color: var(--aj-surface);
  border-color: var(--aj-ink);
  box-shadow: var(--aj-e1);
}

.ch-filter-btn:active {
  transform: scale(0.97);
}

.filter-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.aj-seg-inline {
  display: inline-flex;
  align-items: center;
  background-color: var(--aj-surface);
  border-radius: var(--aj-r-full);
  padding: 3px;
  box-shadow: inset 0 0 0 1px var(--aj-line);
  gap: 2px;
  flex-wrap: wrap;
}

.aj-seg-inline__item {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 14px;
  border-radius: var(--aj-r-full);
  font-size: var(--aj-fs-label, 13px);
  font-weight: 500;
  color: var(--aj-ink-2);
  cursor: pointer;
  white-space: nowrap;
  transition:
    background-color var(--aj-dur-state) var(--aj-ease-standard),
    color var(--aj-dur-state) var(--aj-ease-standard);
}

.aj-seg-inline__item.is-active {
  background-color: var(--aj-ink);
  color: var(--aj-on-hero);
}

.sr-only-radio {
  position: absolute;
  opacity: 0;
  width: 1px;
  height: 1px;
  pointer-events: none;
}

.seg-count {
  font-size: var(--aj-fs-caption, 12px);
  opacity: 0.75;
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

.listing-table-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.garment-select-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.garment-clickable {
  flex: 1;
  min-width: 0;
  cursor: pointer;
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

/* 10s 超时降级横幅 */
.degraded-panel {
  border: 1px solid rgba(255, 184, 0, 0.45);
  background-color: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.degraded-header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.degraded-title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
}

.degraded-desc {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
}

.manual-checklist-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.manual-checklist-card {
  padding: 12px 14px;
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
}

.checklist-guidance {
  margin-top: 6px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2);
}

/* 质检详情抽屉（异常优先 + 已通过单行折叠） */
.precheck-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  width: 100%;
  padding-right: 8px;
}

.precheck-drawer-head__left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.precheck-drawer-title {
  margin: 0;
  font-size: 18px;
  font-weight: 600;
  color: var(--aj-ink);
}

.drawer-stack {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.drawer-intro {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.detail-garment-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 16px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  flex-wrap: wrap;
}

.detail-garment-badges {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ticket-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.failed-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.failed-section__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink);
}

.failed-visual-card {
  display: flex;
  align-items: flex-start;
  gap: 14px;
  padding: 16px;
  border-radius: 14px;
  border: 1px solid rgba(229, 72, 77, 0.28);
  background-color: var(--aj-surface);
  box-shadow: var(--aj-e1);
}

.failed-visual-thumb {
  width: 64px;
  height: 78px;
  border-radius: 10px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 4px;
  flex-shrink: 0;
}

.ocr-highlight-tag {
  padding: 1px 6px;
  border-radius: 4px;
  border: 1px solid var(--aj-risk-high);
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  line-height: 1.2;
}

.failed-visual-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.failed-attr-card {
  padding: 14px 16px;
  border-radius: 14px;
  border: 1px solid rgba(229, 72, 77, 0.28);
  background-color: var(--aj-risk-high-tint);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.failed-visual-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.failed-item-label {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink);
}

.failed-item-detail {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
  line-height: 1.5;
}

.override-box {
  padding: 14px 16px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.45);
  border-radius: 12px;
}

.override-box.is-highlighted {
  box-shadow: 0 0 0 2px var(--aj-sun);
}

.override-title {
  font-size: var(--aj-fs-label, 13px);
  font-weight: 600;
  color: var(--aj-sun-ink);
  margin-bottom: 10px;
}

.override-row {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.passed-accordion {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.passed-summary-bar {
  width: 100%;
  cursor: pointer;
  font-family: var(--aj-font-sans);
  text-align: left;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    border-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.passed-summary-bar.is-emerald {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink);
  box-shadow: none;
}

.passed-summary-bar__left {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
}

.passed-summary-bar__toggle {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
}

.passed-expanded-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.passed-mini-cell {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-caption, 12px);
}

.passed-mini-label {
  color: var(--aj-ink);
}

.passed-mini-status {
  color: var(--aj-emerald-ink);
  font-weight: 500;
}

.gen-channel-checks {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.aj-callout {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  font-size: var(--aj-fs-label, 13px);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.aj-callout--danger {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  border: 1px solid rgba(229, 72, 77, 0.25);
}

.aj-callout--warning {
  background-color: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
  border: 1px solid rgba(255, 184, 0, 0.35);
}

.callout-head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.callout-desc {
  margin: 0;
  font-size: var(--aj-fs-caption, 12px);
}

.skipped-list {
  margin: 0 0 0 18px;
  padding: 0;
}

.publish-summary-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 16px;
}

.drawer-sub-title {
  margin: 0 0 10px;
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink);
}

.drawer-sub-title--mt {
  margin-top: 20px;
}

.empty-hint {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-3);
  margin-bottom: 12px;
}

.item-head-inline {
  display: flex;
  align-items: center;
  gap: 8px;
}

.item-spu {
  font-weight: 500;
  color: var(--aj-ink);
}

.published-item-card {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 14px;
  background-color: var(--aj-emerald-tint);
  border: 1px solid rgba(0, 166, 126, 0.25);
  border-radius: var(--aj-r-md);
  margin-bottom: 10px;
}

.item-meta {
  margin-top: 4px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2);
}

.intercepted-item-card {
  padding: 12px 14px;
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  border-radius: var(--aj-r-md);
  margin-bottom: 10px;
  color: var(--aj-risk-high-ink);
}

.intercepted-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.intercepted-reasons {
  margin-top: 4px;
  font-size: var(--aj-fs-caption, 12px);
}

.patrol-ticket-list {
  margin-top: 20px;
}

.patrol-ticket-card {
  padding: 12px 14px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  border-radius: var(--aj-r-md);
  margin-bottom: 10px;
}

.patrol-ticket-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.patrol-ticket-reason {
  margin: 6px 0 0;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-sun-ink);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
