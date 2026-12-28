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

// 严格锁定四渠道（天猫 / 抖音 / 视频号 / 小红书）
const ALL_CHANNELS: { code: ListingChannelCode; label: string; shortLabel: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店', shortLabel: '天猫' },
  { code: 'DOUYIN', label: '抖音旗舰店', shortLabel: '抖音' },
  { code: 'WECHAT_VIDEO', label: '微信视频号', shortLabel: '视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店', shortLabel: '小红书' },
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
const showDraftGenerator = ref<boolean>(true)
const appealExpanded = ref<boolean>(false)

const filters = reactive({
  keyword: '',
  channel_code: '',
  page: 1,
  page_size: 20,
})

// 四渠道草稿生成栏 (API-020)
const generateForm = reactive({
  spu_codes_text: typeof route.query.spu_code === 'string' ? route.query.spu_code : '',
  target_channels: ['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'] as ListingChannelCode[],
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

// 严格 8 列以内白名单列（0 采购成本 / 0 结算条款）
const tableColumns: SmartBizTableColumn[] = [
  { prop: 'select', label: '选', width: 48, align: 'center', fixed: 'left', slotName: 'selectCol' },
  { prop: 'spu_code', label: '商品', minWidth: 210, fixed: 'left', slotName: 'spuChannel' },
  { prop: 'channel_code', label: '目标渠道', width: 96, align: 'center', slotName: 'channelCol' },
  { prop: 'attr_check_status', label: '12项属性核对', width: 140, align: 'center', slotName: 'attrStatus' },
  { prop: 'visual_precheck_status', label: '4项AI视觉', width: 140, align: 'center', slotName: 'visualStatus' },
  { prop: 'listing_status', label: '草稿状态', width: 138, align: 'center', slotName: 'listingStatus' },
  { prop: 'actions', label: '操作', width: 175, fixed: 'right', slotName: 'rowActions' },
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

const headerSubtitle = computed<string>(() => {
  const c = tabCounts.value
  return `待发布 ${c.all} 条草稿，${c.intercepted} 条被 12 项属性 (CHK-003) 或 4 项 AI 视觉预检 (CHK-025) 硬拦截`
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

const failedVisualSummary = computed<string>(() => {
  const fails = selectedVisualCards.value.filter((c) => c.status === 'FAIL')
  if (fails.length === 0) {
    return ''
  }
  return fails.map((f) => `${f.label}：${f.detail}`).join('；')
})

function channelLabel(code: string): string {
  const found = ALL_CHANNELS.find((item) => item.code === code)
  return found ? found.label : code
}

function checkBadgeStatus(status: string): BadgeStatus {
  if (status === 'PASS') {
    return 'success'
  }
  if (status === 'INTERCEPTED') {
    return 'danger'
  }
  return 'muted'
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

function listingBadgeStatus(status: string): BadgeStatus {
  if (status === 'PUBLISHED' || status === 'READY_TO_PUBLISH') {
    return 'success'
  }
  if (status === 'INTERCEPTED' || status === 'OFFLINE_RECTIFYING') {
    return 'danger'
  }
  if (status === 'AI_CHECKING') {
    return 'violet'
  }
  return 'muted'
}

function listingStatusLabel(status: string): string {
  const map: Record<string, string> = {
    DRAFT: '待质检草稿',
    AI_CHECKING: 'AI 预检中',
    INTERCEPTED: '硬拦截(禁发)',
    READY_TO_PUBLISH: '可发布就绪',
    PUBLISHED: '已上架完成',
    OFFLINE_RECTIFYING: '下架整改中',
  }
  return map[status] ?? status
}

function visualCardBadgeStatus(status: VisualCardCell['status']): BadgeStatus {
  if (status === 'PASS' || status === 'EXEMPTED') {
    return 'success'
  }
  if (status === 'FAIL') {
    return 'danger'
  }
  if (status === 'PENDING_MANUAL') {
    return 'warning'
  }
  return 'muted'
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

function handleAppealClick(): void {
  if (canVisualOverride.value) {
    appealExpanded.value = true
    return
  }
  ElMessage.info('已记录 AI 误报复核申诉指引，请联系视觉主管或总经理在留痕通道复核放行')
}

onMounted(() => {
  void fetchListings()
})
</script>

<template>
  <div class="aj-page listing-page" data-testid="channel-listing-page">
    <!-- 顶部非 KPI 工作台页头 -->
    <AjPageHeader
      title="四渠道上架前置双检流水线"
      :subtitle="headerSubtitle"
      page-id="PAGE-009"
      badge="12+4 双检硬拦截"
    >
      <template #actions>
        <el-button
          v-perm="'ops:listing:publish'"
          plain
          data-testid="open-patrol-bypass-btn"
          @click="patrolDrawerVisible = true"
        >
          绕过上架巡检 (CHK-027)
        </el-button>
        <el-button
          v-perm="'ops:listing:precheck'"
          plain
          :icon="DocumentChecked"
          :loading="prechecking"
          data-testid="run-precheck-btn"
          @click="handleRunPrecheck()"
        >
          执行 12+4 前置双检 ({{ selectedListingIds.length }})
        </el-button>
        <el-button
          v-perm="'ops:listing:publish'"
          type="primary"
          :icon="Promotion"
          :loading="publishing"
          data-testid="batch-publish-btn"
          @click="handleBatchPublish()"
        >
          批量发布合规草稿 ({{ selectedListingIds.length }})
        </el-button>
      </template>
    </AjPageHeader>

    <!-- 四渠道芯片筛选条（严格 天猫 / 抖音 / 视频号 / 小红书）+ 状态分段与检索 -->
    <section class="listing-filter-strip">
      <div class="channel-chip-filters" role="group" aria-label="目标渠道筛选">
        <button
          type="button"
          class="ch-filter-btn"
          :class="{ 'is-active': filters.channel_code === '' }"
          @click="selectChannelFilter('')"
        >
          全部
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
          <label
            class="aj-seg-inline__item"
            :class="{ 'is-active': activeTab === 'ALL' }"
          >
            <input
              type="radio"
              name="listing-tab"
              value="ALL"
              :checked="activeTab === 'ALL'"
              class="sr-only-radio"
              @change="selectStatusTab('ALL')"
            />
            <span>全部草稿</span>
            <span class="seg-count aj-num">{{ tabCounts.all }}</span>
          </label>
          <label
            class="aj-seg-inline__item"
            :class="{ 'is-active': activeTab === 'DRAFT' }"
          >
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
            <span>《异常拦截清单》</span>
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
            <span>《上架完成清单》</span>
            <span class="seg-count aj-num">{{ tabCounts.published }}</span>
          </label>
        </div>

        <el-input
          v-model="filters.keyword"
          placeholder="搜索 SPU 货号或标题"
          clearable
          style="width: 210px"
          @keyup.enter="handleFilterSearch"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <el-button plain :icon="Refresh" @click="fetchListings">刷新</el-button>
      </div>
    </section>

    <!-- 四渠道草稿生成栏 (API-020) -->
    <section
      v-perm="'ops:listing:draft'"
      class="aj-panel draft-generator-panel"
      data-testid="draft-generator-bar"
    >
      <div class="aj-section-head">
        <div class="gen-head-left">
          <h3 class="aj-section-title">一键生成四渠道上架草稿 (API-020)</h3>
          <span class="aj-section-sub">
            仅允许主数据已生效、未暂停推广且五槽位齐套 (COMPLETE) 的 SPU 进入四渠道草稿队列
          </span>
        </div>
        <button
          type="button"
          class="aj-btn aj-btn--ghost aj-btn--sm"
          @click="showDraftGenerator = !showDraftGenerator"
        >
          {{ showDraftGenerator ? '收起' : '展开' }}
        </button>
      </div>

      <div v-show="showDraftGenerator" class="gen-controls">
        <el-input
          v-model="generateForm.spu_codes_text"
          placeholder="输入已齐套 SPU 货号（多个以逗号分隔，如 SPU-2026AW-088）"
          style="width: 320px"
          data-testid="gen-spu-codes-input"
        />
        <el-checkbox-group v-model="generateForm.target_channels" class="gen-channel-checks">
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

      <div
        v-if="preconditionError"
        class="aj-callout aj-callout--danger"
        data-testid="precondition-42215-banner"
      >
        <strong>42215 前置准入拦截：{{ preconditionError.message }}</strong>
        <ul v-if="preconditionError.skipped_spus.length > 0" class="skipped-list">
          <li v-for="item in preconditionError.skipped_spus" :key="item.spu_code">
            <strong>{{ item.spu_code }}</strong>：{{ item.reason }}
          </li>
        </ul>
      </div>

      <div
        v-if="generateResult && generateResult.skipped_spus.length > 0"
        class="aj-callout aj-callout--warning"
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
      class="aj-panel degraded-panel"
      data-testid="ai-timeout-degraded-banner"
    >
      <div class="degraded-header">
        <StatusBadge status="warning" label="50301 超时降级" />
        <strong>AI 视觉服务 10s 超时安全降级：已切换 4 项人工逐项核对清单（严禁假绿灯放行）</strong>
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

    <el-alert v-if="listError" :title="listError" type="error" show-icon closable />

    <!-- 主工作区：左侧四渠道草稿列表 + 右侧 AI 预检 · 12+4 前置双检详情 -->
    <div class="aj-grid-main-aside listing-workspace">
      <section class="aj-panel listing-table-panel">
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
            <div class="garment-col-wrap">
              <AjGarmentCell
                :title="asListingRow(row).spu_name || asListingRow(row).channel_title"
                :code="asListingRow(row).spu_code"
                :subtitle="`${asListingRow(row).shop_code} · v${asListingRow(row).version}`"
                compact
              />
              <div
                v-if="asListingRow(row).ticket_nos && asListingRow(row).ticket_nos.length > 0"
                class="ticket-chips"
              >
                <span
                  v-for="tno in asListingRow(row).ticket_nos"
                  :key="tno"
                  class="aj-pill aj-pill--warning"
                >
                  <span class="aj-pill__dot" />
                  <span class="aj-num">{{ tno }}</span>
                </span>
              </div>
            </div>
          </template>

          <template #channelCol="{ row }">
            <AjChannelChip :channel="asListingRow(row).channel_code" />
          </template>

          <template #attrStatus="{ row }">
            <StatusBadge
              :status="checkBadgeStatus(asListingRow(row).attr_check_status)"
              :label="checkStatusLabel(asListingRow(row).attr_check_status)"
              :data-testid="`attr-status-${asListingRow(row).id}`"
            />
          </template>

          <template #visualStatus="{ row }">
            <StatusBadge
              :status="checkBadgeStatus(asListingRow(row).visual_precheck_status)"
              :label="checkStatusLabel(asListingRow(row).visual_precheck_status)"
              :data-testid="`visual-status-${asListingRow(row).id}`"
            />
          </template>

          <template #listingStatus="{ row }">
            <StatusBadge
              :status="listingBadgeStatus(asListingRow(row).listing_status)"
              :label="listingStatusLabel(asListingRow(row).listing_status)"
              :pulse="asListingRow(row).listing_status === 'INTERCEPTED'"
              :data-testid="`listing-status-${asListingRow(row).id}`"
            />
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

      <!-- 右侧：AI 预检 · 12+4 前置双检详情 -->
      <aside
        v-if="selectedDetail"
        class="aj-panel precheck-detail-panel"
        data-testid="listing-precheck-detail-panel"
      >
        <div class="detail-top">
          <div class="detail-top__info">
            <div class="detail-title-row">
              <h3 class="aj-section-title">
                AI 预检 · 12+4 前置双检详情
              </h3>
              <AjChannelChip :channel="selectedDetail.channel_code" size="sm" />
            </div>
            <div class="detail-meta-line">
              <strong class="aj-num">{{ selectedDetail.spu_code }}</strong>
              <span>· {{ selectedDetail.channel_title }}</span>
              <span class="aj-num">· v{{ selectedDetail.version }}</span>
            </div>
          </div>
          <StatusBadge
            :status="listingBadgeStatus(selectedDetail.listing_status)"
            :label="listingStatusLabel(selectedDetail.listing_status)"
            :pulse="selectedDetail.listing_status === 'INTERCEPTED'"
          />
        </div>

        <!-- 拦截摘要横幅 + AI 误报人工复核入口 -->
        <div
          v-if="selectedDetail.listing_status === 'INTERCEPTED'"
          class="aj-callout aj-callout--danger"
        >
          <div class="intercept-callout-head">
            <span class="aj-pill__dot aj-breathe-dot intercept-dot" />
            <strong>已硬拦截：须修正或复核后方可解锁发布</strong>
          </div>
          <p v-if="failedVisualSummary" class="intercept-callout-detail">
            {{ failedVisualSummary }}
          </p>
        </div>

        <div class="ai-precheck-card">
          <div class="ai-precheck-card__head">
            <StatusBadge status="violet" label="AI 预检" />
            <span class="aj-section-sub">
              {{ selectedDetail.platform_item_id ? `平台 ID: ${selectedDetail.platform_item_id}` : '草稿待发布' }}
            </span>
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
              plain
              size="small"
              :loading="prechecking"
              @click="handleRunPrecheck([selectedDetail.id])"
            >
              重新执行双检
            </el-button>
            <button
              v-if="selectedDetail.visual_precheck_status === 'INTERCEPTED'"
              type="button"
              class="appeal-link"
              data-testid="ai-appeal-link"
              @click="handleAppealClick"
            >
              认为是 AI 误报 · 申请视觉主管人工复核
            </button>
          </div>
        </div>

        <el-skeleton v-if="loadingDetail" :rows="4" animated />
        <template v-else>
          <!-- 12 项属性核对 (CHK-003) -->
          <div class="section-block">
            <div class="section-title-row">
              <strong>12 项属性核对 (CHK-003)</strong>
              <StatusBadge
                :status="checkBadgeStatus(selectedDetail.attr_check_status)"
                :label="checkStatusLabel(selectedDetail.attr_check_status)"
              />
              <span
                v-if="attrTicketNo"
                class="aj-pill aj-pill--warning"
                data-testid="chk003-ticket-badge"
              >
                <span class="aj-pill__dot" />
                <span>CHK-003 · {{ attrTicketNo }}</span>
              </span>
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
                  <el-icon v-if="cell.status === 'PASS'" class="icon-pass"><Check /></el-icon>
                  <el-icon v-else-if="cell.status === 'FAIL'" class="icon-fail"><Close /></el-icon>
                </div>
                <div class="attr-cell-reason">
                  {{ cell.detail || (cell.status === 'PASS' ? '一致' : '待核对') }}
                </div>
              </div>
            </div>
          </div>

          <!-- 4 项视觉 AI 前置质检 (CHK-025) -->
          <div class="section-block">
            <div class="section-title-row">
              <strong>4 项 AI 视觉预检 (CHK-025)</strong>
              <StatusBadge
                :status="checkBadgeStatus(selectedDetail.visual_precheck_status)"
                :label="checkStatusLabel(selectedDetail.visual_precheck_status)"
              />
              <span
                v-if="visualTicketNo"
                class="aj-pill aj-pill--warning"
                data-testid="chk025-ticket-badge"
              >
                <span class="aj-pill__dot" />
                <span>CHK-025 · {{ visualTicketNo }}</span>
              </span>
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
                  <StatusBadge :status="visualCardBadgeStatus(card.status)" :label="card.status" />
                </div>
                <p class="visual-card-reason">{{ card.detail || '待视觉引擎检测' }}</p>
                <span v-if="card.ticketNo" class="aj-pill aj-pill--warning">
                  <span class="aj-pill__dot" />
                  <span>CHK-025 · {{ card.ticketNo }}</span>
                </span>
              </div>
            </div>

            <!-- 视觉主管 / 总经理 OCR 误报留痕豁免 -->
            <div
              v-if="canVisualOverride && selectedDetail.visual_precheck_status === 'INTERCEPTED'"
              class="override-box"
              :class="{ 'is-highlighted': appealExpanded }"
              data-testid="visual-override-box"
            >
              <div class="override-title">视觉主管 / 总经理 AI 误报留痕豁免通道 (REQ-024)</div>
              <div class="override-row">
                <el-select v-model="overrideCheckKey" style="width: 195px">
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
                  type="primary"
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
      </aside>

      <aside v-else class="aj-panel precheck-empty-panel">
        <div class="empty-panel-title">选择左侧草稿查看 AI 预检 · 12+4 双检详情</div>
        <p class="aj-section-sub">
          点击任意草稿的「12+4 明细」即可核查 12 项主数据属性与 4 项 AI 视觉预检结果。
        </p>
      </aside>
    </div>

    <!-- 浮动批量操作条 -->
    <AjBulkActionBar :count="selectedListingIds.length" label="条草稿" @clear="clearSelection">
      <button
        v-perm="'ops:listing:precheck'"
        type="button"
        @click="handleRunPrecheck()"
      >
        执行 12+4 双检
      </button>
      <button
        v-perm="'ops:listing:publish'"
        type="button"
        @click="handleBatchPublish()"
      >
        批量发布合规草稿
      </button>
    </AjBulkActionBar>

    <!-- 批量上架进度与结果抽屉 (API-022) -->
    <el-drawer
      v-model="publishDrawerVisible"
      title="批量上架进度与坑位回填清单 (API-022)"
      size="660px"
      data-testid="batch-publish-drawer"
    >
      <el-skeleton v-if="publishing" :rows="5" animated />

      <div
        v-else-if="interceptedBatchError"
        class="aj-callout aj-callout--danger"
        data-testid="publish-42216-banner"
      >
        <strong>42216 批量上架硬拦截：{{ interceptedBatchError.message }}</strong>
        <p class="callout-desc">所选草稿全部未通过 12+4 前置双检，严禁导出平台上传包！</p>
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
          <StatusBadge
            status="success"
            :label="`《上架完成清单》 ${lastPublishResponse.published_list.length} 条`"
          />
          <StatusBadge
            status="danger"
            :label="`《异常拦截清单》 ${lastPublishResponse.intercepted_list.length} 条`"
          />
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
            <div class="item-head-inline">
              <strong class="aj-num">{{ item.spu_code }}</strong>
              <AjChannelChip :channel="item.channel_code" size="sm" />
            </div>
            <div class="item-meta aj-num">平台商品 ID：{{ item.platform_item_id || '坑位包回填' }}</div>
          </div>
          <StatusBadge status="success" label="坑位回填 OK" />
        </div>

        <h4 class="drawer-sub-title drawer-sub-title--mt">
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
            <div class="item-head-inline">
              <strong class="aj-num">{{ item.spu_code }}</strong>
              <AjChannelChip :channel="item.channel_code" size="sm" />
            </div>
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
          type="primary"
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
        <h4 class="drawer-sub-title">捕获的绕过发布违规链接 (CHK-027)</h4>
        <div
          v-for="finding in patrolFindings"
          :key="`${finding.ticket_no}-${finding.spu_code}`"
          class="patrol-ticket-card"
        >
          <div class="patrol-ticket-head">
            <div class="item-head-inline">
              <strong class="aj-num">{{ finding.spu_code }}</strong>
              <AjChannelChip :channel="finding.channel_code" size="sm" />
            </div>
            <StatusBadge status="warning" :label="`CHK-027 · ${finding.ticket_no}`" />
          </div>
          <p class="patrol-ticket-reason">{{ finding.reason }}</p>
        </div>
        <div v-if="patrolFindings.length === 0 && patrolTicketNos.length > 0" class="ticket-chips">
          <StatusBadge
            v-for="tno in patrolTicketNos"
            :key="tno"
            status="warning"
            :label="`CHK-027 · ${tno}`"
          />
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
.listing-filter-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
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
  height: 30px;
  padding: 0 12px;
  border-radius: var(--aj-r-sm);
  border: 1px solid var(--aj-line-strong);
  background-color: var(--aj-surface);
  color: var(--aj-ink-2);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    transform var(--aj-dur-press) var(--aj-ease-standard);
}

.ch-filter-btn--chip {
  padding: 3px;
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
  background-color: var(--aj-surface-sunken);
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
  gap: 5px;
  height: 28px;
  padding: 0 12px;
  border-radius: var(--aj-r-full);
  font-size: 12.5px;
  font-weight: 500;
  color: var(--aj-ink-2);
  cursor: pointer;
  white-space: nowrap;
  transition:
    background-color var(--aj-dur-state) var(--aj-ease-standard),
    color var(--aj-dur-state) var(--aj-ease-standard),
    box-shadow var(--aj-dur-state) var(--aj-ease-standard);
}

.aj-seg-inline__item.is-active {
  background-color: var(--aj-surface);
  color: var(--aj-ink);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(31, 31, 31, 0.1);
}

.sr-only-radio {
  position: absolute;
  opacity: 0;
  width: 1px;
  height: 1px;
  pointer-events: none;
}

.seg-count {
  font-size: 11.5px;
  color: var(--aj-ink-3);
}

.draft-generator-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.gen-head-left {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px;
}

.gen-controls {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}

.gen-channel-checks {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.aj-callout {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  font-size: 13px;
  display: flex;
  flex-direction: column;
  gap: 6px;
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

.callout-desc {
  margin: 0;
  font-size: 12.5px;
}

.skipped-list {
  margin: 2px 0 0 18px;
  padding: 0;
}

.degraded-panel {
  border: 1px solid rgba(255, 184, 0, 0.45);
  background-color: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.degraded-header {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 14px;
}

.degraded-desc {
  margin: 0;
  font-size: 13px;
  color: var(--aj-ink-2);
}

.manual-checklist-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.manual-checklist-card {
  padding: 10px 12px;
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
}

.checklist-guidance {
  margin-top: 4px;
  font-size: 12px;
  color: var(--aj-ink-2);
}

.listing-workspace {
  align-items: start;
}

.listing-table-panel {
  min-width: 0;
}

.garment-col-wrap {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ticket-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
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

.precheck-detail-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.precheck-empty-panel {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  min-height: 240px;
  gap: 6px;
}

.empty-panel-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--aj-ink);
}

.detail-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.detail-top__info {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.detail-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.detail-meta-line {
  font-size: 12.5px;
  color: var(--aj-ink-2);
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.intercept-callout-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.intercept-dot {
  background-color: var(--aj-risk-high);
}

.intercept-callout-detail {
  margin: 0;
  font-size: 12.5px;
  color: var(--aj-risk-high-ink);
}

.ai-precheck-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ai-precheck-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.detail-top-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.appeal-link {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--aj-cobalt-ink);
  font-size: 12.5px;
  font-weight: 500;
  text-decoration: underline;
  cursor: pointer;
}

.section-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.section-title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13.5px;
  color: var(--aj-ink);
}

.attr-12-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.attr-cell {
  padding: 9px 11px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  font-size: 12px;
}

.attr-cell--pass {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.25);
  color: var(--aj-emerald-ink);
}

.attr-cell--fail {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.35);
  color: var(--aj-risk-high-ink);
}

.attr-cell--exempt_domestic,
.attr-cell--pending {
  color: var(--aj-ink-2);
}

.attr-cell-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 600;
}

.icon-pass {
  color: var(--aj-emerald);
}

.icon-fail {
  color: var(--aj-risk-high);
}

.attr-cell-reason {
  margin-top: 3px;
  font-size: 11.5px;
  line-height: 1.4;
}

.visual-4-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 8px;
}

.visual-card {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
}

.visual-card--pass,
.visual-card--exempted {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.25);
}

.visual-card--fail {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.35);
}

.visual-card--pending_manual {
  background-color: var(--aj-sun-tint);
  border-color: rgba(255, 184, 0, 0.35);
}

.visual-card-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--aj-ink);
}

.visual-card-reason {
  margin: 6px 0;
  font-size: 12px;
  color: var(--aj-ink-2);
}

.override-box {
  padding: 12px 14px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.45);
  border-radius: var(--aj-r-md);
}

.override-box.is-highlighted {
  box-shadow: 0 0 0 2px var(--aj-sun);
}

.override-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-sun-ink);
  margin-bottom: 8px;
}

.override-row {
  display: flex;
  flex-direction: column;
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
  font-weight: 600;
  color: var(--aj-ink);
}

.drawer-sub-title--mt {
  margin-top: 16px;
}

.empty-hint {
  font-size: 12.5px;
  color: var(--aj-ink-3);
  margin-bottom: 10px;
}

.item-head-inline {
  display: flex;
  align-items: center;
  gap: 8px;
}

.published-item-card {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 12px;
  background-color: var(--aj-emerald-tint);
  border: 1px solid rgba(0, 166, 126, 0.25);
  border-radius: var(--aj-r-md);
  margin-bottom: 8px;
}

.item-meta {
  margin-top: 3px;
  font-size: 12px;
  color: var(--aj-ink-2);
}

.intercepted-item-card {
  padding: 10px 12px;
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  border-radius: var(--aj-r-md);
  margin-bottom: 8px;
  color: var(--aj-risk-high-ink);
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

.patrol-intro {
  margin: 0 0 14px;
  font-size: 13px;
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.patrol-ticket-list {
  margin-top: 18px;
}

.patrol-ticket-card {
  padding: 10px 12px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  border-radius: var(--aj-r-md);
  margin-bottom: 8px;
}

.patrol-ticket-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.patrol-ticket-reason {
  margin: 6px 0 0;
  font-size: 12px;
  color: var(--aj-sun-ink);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
