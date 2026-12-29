<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  Close,
  Delete,
  DocumentChecked,
  Edit,
  Filter,
  InfoFilled,
  Lock,
  Plus,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  extractPatrolRateLimitError,
  extractPromoTierConflictError,
  extractWelfareUnapprovedError,
  listPriceLedger,
  operatePriceLedger,
  parseScriptReplacements,
  runPromoRecalcPatrol,
  runRiskPatrolScan,
  type FullReduceMode,
  type ParsedScriptReplacement,
  type PatrolScanResponse,
  type PatrolScanScope,
  type PriceLedgerAction,
  type PriceLedgerResponse,
  type PriceLedgerRowItem,
  type PromoRecalcPatrolResponse,
  type RateLimitErrorDetail,
  type RiskChannelCode,
} from '@/api/riskCompliance'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import BannerLinkPatrolPanel from '@/components/BannerLinkPatrolPanel.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { shouldAnimateRouteEnter } from '@/composables/useAtelierMotion'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'

interface HighlightSegment {
  text: string
  highlighted: boolean
  term: string
  replacement: string
  guidance: string
}

interface PromoTierFormRow {
  threshold: string
  reduce_amt: string
}

type PrimarySectionKey = 'price' | 'patrol' | 'scriptPromo'
type PatrolSubMode = 'links' | 'banners'
type CalcSubMode = 'script' | 'promo'

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()
const animateEnter = shouldAnimateRouteEnter('page010-risk')

// 严格锁定四渠道（天猫 / 抖音 / 视频号 / 小红书）
const CHANNELS: { code: RiskChannelCode; label: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const SCAN_SCOPE_OPTIONS: { code: PatrolScanScope; label: string }[] = [
  { code: 'MAIN_IMG', label: '主图促销字占比与极限词' },
  { code: 'FABRIC_HANGTAG', label: '详情页成分与吊牌一致性' },
  { code: 'LIVE_SCRIPT', label: '详情文案与直播违禁词' },
  { code: 'SIZE_TABLE', label: '详情页尺码表完整度' },
  { code: 'BANNER_LINK', label: '首页海报跳转链接' },
]

// 合并 5 页签为 3 个宁静分段视图：价格底线 | 线上巡店 | 话术与试算
const PRIMARY_SECTIONS: AjSegmentedOption[] = [
  { value: 'price', label: '价格底线', testId: 'risk-tab-price' },
  { value: 'patrol', label: '线上巡店', testId: 'risk-tab-patrol' },
  { value: 'scriptPromo', label: '话术与试算', testId: 'risk-tab-scriptPromo' },
]

const PATROL_SUB_OPTIONS: AjSegmentedOption[] = [
  { value: 'links', label: '在售链接巡检', testId: 'patrol-sub-links' },
  { value: 'banners', label: '首页海报检测', testId: 'patrol-sub-banners' },
]

const CALC_SUB_OPTIONS: AjSegmentedOption[] = [
  { value: 'script', label: '直播话术检测', testId: 'calc-sub-script' },
  { value: 'promo', label: '大促券后试算', testId: 'calc-sub-promo' },
]

const primarySection = ref<PrimarySectionKey>('price')
const patrolSubMode = ref<PatrolSubMode>('links')
const calcSubMode = ref<CalcSubMode>('script')

// 兼容编程式切换（如 activeTab = 'bannerPatrol' / 'promoCalc' / 'liveScript' / 'shopPatrol' / 'priceLedger'）
const activeTab = computed<string>({
  get() {
    if (primarySection.value === 'price') {
      return 'priceLedger'
    }
    if (primarySection.value === 'patrol') {
      return patrolSubMode.value === 'banners' ? 'bannerPatrol' : 'shopPatrol'
    }
    return calcSubMode.value === 'promo' ? 'promoCalc' : 'liveScript'
  },
  set(val: string) {
    if (val === 'price' || val === 'priceLedger') {
      primarySection.value = 'price'
    } else if (val === 'patrol' || val === 'shopPatrol') {
      primarySection.value = 'patrol'
      patrolSubMode.value = 'links'
    } else if (val === 'bannerPatrol') {
      primarySection.value = 'patrol'
      patrolSubMode.value = 'banners'
    } else if (val === 'promoCalc' || val === 'promo') {
      primarySection.value = 'scriptPromo'
      calcSubMode.value = 'promo'
    } else if (val === 'scriptPromo' || val === 'liveScript' || val === 'script') {
      primarySection.value = 'scriptPromo'
      calcSubMode.value = 'script'
    }
  },
})

// =========================================================================
// 分区 ①：价格底线（6 列清爽主表 + 发起价格巡检滑出抽屉）
// =========================================================================
const loadingLedger = ref<boolean>(false)
const ledgerError = ref<string>('')
const ledgerRows = ref<PriceLedgerRowItem[]>([])
const ledgerTotal = ref<number>(0)

const ledgerFilters = reactive({
  keyword: '',
  price_freeze_only: false,
  welfare_only: false,
  page: 1,
  page_size: 20,
})

const priceDrawerVisible = ref<boolean>(false)
const priceSubmitting = ref<boolean>(false)
const priceDirty = ref<boolean>(false)
const priceActionError = ref<string>('')
const welfare40305Error = ref<string>('')

const priceActionTitleMap: Record<PriceLedgerAction, string> = {
  UPDATE_PRICE: '调整核准售价与底价',
  REGISTER_WELFARE: '审批福利款特批价',
  UNFREEZE_AFTER_FIX: '复核确认并解除冻结',
  PATROL_PRICE_LEDGER: '发起价格巡检',
}

const priceForm = reactive({
  action: 'UPDATE_PRICE' as PriceLedgerAction,
  sku_code: '',
  spu_code: '',
  channel_code: 'TMALL' as RiskChannelCode,
  tag_orig_price: '',
  daily_sell_price: '',
  promo_floor_price: '',
  welfare_price: '',
  welfare_valid_until: '',
  welfare_note: '',
  version: 1,
})

const priceUnsavedGuard = useUnsavedGuard({
  formKey: 'page010:price-ledger-edit',
  label: '四级价格与福利款编辑表单',
  isDirty: () => priceDrawerVisible.value && priceDirty.value,
  getDraftPayload: () => ({
    action: priceForm.action,
    sku_code: priceForm.sku_code,
    daily_sell_price: priceForm.daily_sell_price,
    promo_floor_price: priceForm.promo_floor_price,
    welfare_price: priceForm.welfare_price,
    welfare_valid_until: priceForm.welfare_valid_until,
    version: priceForm.version,
  }),
})

// 价格巡检滑出抽屉（不再将表单压在主表下方）
const pricePatrolDrawerVisible = ref<boolean>(false)
const pricePatrolling = ref<boolean>(false)
const pricePatrolForm = reactive({
  sku_code: '',
  channel_code: 'TMALL' as RiskChannelCode,
  online_sell_price: '',
  display_price: '',
})
const lastPriceOperateResp = ref<PriceLedgerResponse | null>(null)

// 6 列高呼吸感主表：RULE-036 敏感成本列由 SmartBizTable 在未授权角色下物理裁剪（变 5 列）
const ledgerColumns: SmartBizTableColumn[] = [
  { prop: 'sku_code', label: '商品规格', minWidth: 235, slotName: 'skuInfo' },
  { prop: 'daily_sell_price', label: '日常价 / 吊牌价', width: 165, align: 'right', slotName: 'sellPrice' },
  { prop: 'promo_floor_price', label: '保护底价与福利', minWidth: 190, slotName: 'floorWelfareCol' },
  {
    prop: 'unit_cost_price',
    label: '采购成本价',
    width: 125,
    align: 'right',
    sensitiveCost: true,
    slotName: 'costPrice',
  },
  { prop: 'price_freeze_flag', label: '风控状态', width: 145, align: 'center', slotName: 'freezeCol' },
  { prop: 'actions', label: '操作', width: 205, align: 'right', slotName: 'rowActions' },
]

const ledgerTableRows = computed<Record<string, unknown>[]>(
  () => ledgerRows.value as unknown as Record<string, unknown>[],
)

function asLedgerRow(row: Record<string, unknown>): PriceLedgerRowItem {
  return row as unknown as PriceLedgerRowItem
}

function isWelfareExpiredRow(row: PriceLedgerRowItem): boolean {
  return row.welfare_registered && !row.welfare_active
}

async function fetchPriceLedger(): Promise<void> {
  loadingLedger.value = true
  ledgerError.value = ''
  try {
    const data = await listPriceLedger({
      keyword: ledgerFilters.keyword || undefined,
      price_freeze_flag: ledgerFilters.price_freeze_only ? true : undefined,
      welfare_registered: ledgerFilters.welfare_only ? true : undefined,
      page: ledgerFilters.page,
      page_size: ledgerFilters.page_size,
    })
    ledgerRows.value = data.records
    ledgerTotal.value = data.total
  } catch (err: unknown) {
    ledgerError.value = err instanceof Error ? err.message : '加载价格底线台账失败'
  } finally {
    loadingLedger.value = false
  }
}

function handleLedgerSearch(): void {
  ledgerFilters.page = 1
  void fetchPriceLedger()
}

function handleResetLedgerFilters(): void {
  ledgerFilters.keyword = ''
  ledgerFilters.price_freeze_only = false
  ledgerFilters.welfare_only = false
  ledgerFilters.page = 1
  void fetchPriceLedger()
}

function openPriceDrawer(row: PriceLedgerRowItem, action: PriceLedgerAction): void {
  priceActionError.value = ''
  welfare40305Error.value = ''
  priceDirty.value = false

  priceForm.action = action
  priceForm.sku_code = row.sku_code
  priceForm.spu_code = row.spu_code
  priceForm.channel_code = 'TMALL'
  priceForm.tag_orig_price = row.tag_orig_price
  priceForm.daily_sell_price = row.daily_sell_price
  priceForm.promo_floor_price = row.promo_floor_price
  priceForm.welfare_price = row.welfare_price ?? ''
  priceForm.welfare_valid_until = row.welfare_valid_until ?? ''
  priceForm.welfare_note = ''
  priceForm.version = row.version
  priceDrawerVisible.value = true
}

async function handleSubmitPriceAction(): Promise<void> {
  priceActionError.value = ''
  welfare40305Error.value = ''
  priceSubmitting.value = true

  try {
    const res = await operatePriceLedger(
      {
        action: priceForm.action,
        sku_code: priceForm.sku_code,
        channel_code: priceForm.channel_code,
        tag_orig_price: priceForm.tag_orig_price || undefined,
        daily_sell_price: priceForm.daily_sell_price || undefined,
        promo_floor_price: priceForm.promo_floor_price || undefined,
        welfare_price:
          priceForm.action === 'REGISTER_WELFARE' ? priceForm.welfare_price || undefined : undefined,
        welfare_valid_until:
          priceForm.action === 'REGISTER_WELFARE'
            ? priceForm.welfare_valid_until || undefined
            : undefined,
        welfare_note: priceForm.welfare_note.trim() || undefined,
        version: priceForm.version,
      },
      {
        onConflictResolved: (resolved) => {
          lastPriceOperateResp.value = resolved
          priceDirty.value = false
          priceUnsavedGuard.clearSavedDraft()
          priceDrawerVisible.value = false
          void fetchPriceLedger()
        },
        onConflictAdopted: (_snap, newVer) => {
          priceForm.version = newVer
          priceDirty.value = false
          priceUnsavedGuard.clearSavedDraft()
        },
      },
    )
    lastPriceOperateResp.value = res
    priceDirty.value = false
    priceUnsavedGuard.clearSavedDraft()
    priceDrawerVisible.value = false
    ElMessage.success(`${priceActionTitleMap[priceForm.action]}已保存`)
    await fetchPriceLedger()
  } catch (err: unknown) {
    const err40305 = extractWelfareUnapprovedError(err)
    if (err40305) {
      welfare40305Error.value = err40305
      return
    }
    priceActionError.value = err instanceof Error ? err.message : '价格台账更新失败'
  } finally {
    priceSubmitting.value = false
  }
}

async function handleRunPricePatrol(): Promise<void> {
  const skuCode = pricePatrolForm.sku_code.trim()
  if (!skuCode) {
    ElMessage.warning('请填写待核验的商品规格编码')
    return
  }

  pricePatrolling.value = true
  try {
    const res = await operatePriceLedger({
      action: 'PATROL_PRICE_LEDGER',
      channel_code: pricePatrolForm.channel_code,
      patrol_items: [
        {
          sku_code: skuCode,
          channel_code: pricePatrolForm.channel_code,
          online_sell_price: pricePatrolForm.online_sell_price.trim() || undefined,
          display_price: pricePatrolForm.display_price.trim() || undefined,
        },
      ],
    })
    lastPriceOperateResp.value = res
    if (res.alert_tickets.length > 0 || res.frozen_sku_codes.length > 0) {
      ElMessage.warning(
        `价格巡检检出异常并派发 ${res.alert_tickets.length} 张高风险工单，违规规格已自动冻结`,
      )
    } else {
      ElMessage.success('价格巡检通过：线上实售价与主图展示价均符合核准底线')
    }
    await fetchPriceLedger()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '价格巡检执行失败')
  } finally {
    pricePatrolling.value = false
  }
}

// =========================================================================
// 分区 ②：线上巡店（子切换：在售链接巡检 | 首页海报检测）
// =========================================================================
const patrolForm = reactive({
  scan_scopes: ['MAIN_IMG', 'FABRIC_HANGTAG', 'LIVE_SCRIPT', 'SIZE_TABLE'] as PatrolScanScope[],
  spu_codes_text: '',
  channel_code: '' as '' | RiskChannelCode,
})
const patrolScanning = ref<boolean>(false)
const patrolRateLimitError = ref<RateLimitErrorDetail | null>(null)
const patrolReport = ref<PatrolScanResponse | null>(null)

function severityBadgeStatus(sev: string): BadgeStatus {
  if (sev === 'HIGH') {
    return 'HIGH'
  }
  if (sev === 'MEDIUM') {
    return 'MEDIUM'
  }
  if (sev === 'LOW') {
    return 'LOW'
  }
  return 'muted'
}

function cleanSeverityLabel(sev: string): string {
  if (sev === 'HIGH') {
    return '高风险拦截'
  }
  if (sev === 'MEDIUM') {
    return '中风险预警'
  }
  return '低风险提示'
}

async function handleRunShopPatrol(): Promise<void> {
  if (patrolForm.scan_scopes.length === 0) {
    ElMessage.warning('请至少选择 1 个巡检维度')
    return
  }

  patrolRateLimitError.value = null
  const spuCodes = patrolForm.spu_codes_text
    .split(/[\s,，;；]+/)
    .map((s) => s.trim())
    .filter(Boolean)

  patrolScanning.value = true
  try {
    const res = await runRiskPatrolScan({
      scan_scopes: patrolForm.scan_scopes,
      spu_codes: spuCodes,
      channel_code: patrolForm.channel_code || null,
      is_full_shop_scan: spuCodes.length === 0,
      dry_run: false,
    })
    patrolReport.value = res
    if (res.hit_summary.HIGH > 0) {
      ElMessage.warning(`巡店完成：检出 ${res.hit_summary.HIGH} 项高风险违规，已派发督办工单`)
    } else {
      ElMessage.success(`巡店完成：共扫描 ${res.scanned_cnt} 条链接，未发现高风险违规`)
    }
  } catch (err: unknown) {
    const rateErr = extractPatrolRateLimitError(err)
    if (rateErr) {
      patrolRateLimitError.value = rateErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '线上合规巡店执行失败')
  } finally {
    patrolScanning.value = false
  }
}

// =========================================================================
// 分区 ③：话术与试算（子切换：直播话术检测 | 大促券后试算，绝不上下堆叠）
// =========================================================================
const scriptForm = reactive({
  spu_code: '',
  channel_code: 'DOUYIN' as RiskChannelCode,
  text: '',
})
const scriptScanning = ref<boolean>(false)
const scriptScanResult = ref<PatrolScanResponse | null>(null)

const scriptReplacements = computed<ParsedScriptReplacement[]>(() => {
  if (!scriptScanResult.value) {
    return []
  }
  return parseScriptReplacements(scriptScanResult.value.hit_details)
})

const scriptTicketNos = computed<string[]>(() => {
  if (!scriptScanResult.value) {
    return []
  }
  return scriptScanResult.value.hit_details
    .map((h) => h.ticket_no)
    .filter((t): t is string => Boolean(t))
})

/**
 * 纯 Vue 数组切片高亮 + 单处悬浮替换气泡映射（零原始 HTML 注入风险）
 */
const highlightedScriptSegments = computed<HighlightSegment[]>(() => {
  const source = scriptForm.text
  if (!source) {
    return []
  }
  const replByTerm = new Map<string, ParsedScriptReplacement>()
  for (const item of scriptReplacements.value) {
    const t = item.term.trim()
    if (t) {
      replByTerm.set(t, item)
    }
  }
  const terms = Array.from(replByTerm.keys()).sort((a, b) => b.length - a.length)

  if (terms.length === 0) {
    return [{ text: source, highlighted: false, term: '', replacement: '', guidance: '' }]
  }

  const segments: HighlightSegment[] = []
  let cursor = 0

  while (cursor < source.length) {
    let bestIdx = -1
    let bestTerm = ''

    for (const term of terms) {
      const idx = source.indexOf(term, cursor)
      if (idx !== -1 && (bestIdx === -1 || idx < bestIdx)) {
        bestIdx = idx
        bestTerm = term
      }
    }

    if (bestIdx === -1 || !bestTerm) {
      segments.push({
        text: source.slice(cursor),
        highlighted: false,
        term: '',
        replacement: '',
        guidance: '',
      })
      break
    }

    if (bestIdx > cursor) {
      segments.push({
        text: source.slice(cursor, bestIdx),
        highlighted: false,
        term: '',
        replacement: '',
        guidance: '',
      })
    }
    const meta = replByTerm.get(bestTerm)
    segments.push({
      text: source.slice(bestIdx, bestIdx + bestTerm.length),
      highlighted: true,
      term: bestTerm,
      replacement: meta?.replacement ?? '',
      guidance: meta?.guidance ?? '',
    })
    cursor = bestIdx + bestTerm.length
  }

  return segments
})

async function handleRunLiveScriptScan(dryRun: boolean): Promise<void> {
  if (!scriptForm.text.trim()) {
    ElMessage.warning('请先粘贴待检测的直播话术或商品宣传文案')
    return
  }

  scriptScanning.value = true
  try {
    const res = await runRiskPatrolScan({
      scan_scopes: ['LIVE_SCRIPT'],
      spu_codes: scriptForm.spu_code.trim() ? [scriptForm.spu_code.trim()] : [],
      channel_code: scriptForm.channel_code,
      scan_text: scriptForm.text,
      dry_run: dryRun,
    })
    scriptScanResult.value = res
    if (res.hit_summary.HIGH > 0 || scriptReplacements.value.length > 0) {
      ElMessage.warning(
        dryRun
          ? `检出 ${scriptReplacements.value.length} 处风险词，可点击气泡或右侧按钮一键替换`
          : `正式扫描命中风险词并已派发督办工单：${scriptTicketNos.value.join('、')}`,
      )
    } else {
      ElMessage.success('直播话术检测通过：未发现极限词、医疗功效或夸大材质风险')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '直播话术检测失败')
  } finally {
    scriptScanning.value = false
  }
}

function applySingleScriptReplacement(term: string, replacement: string): void {
  if (!term) {
    return
  }
  scriptForm.text = scriptForm.text.split(term).join(replacement)
  ElMessage.success(
    replacement ? `已将「${term}」替换为「${replacement}」` : `已移除风险词「${term}」`,
  )
}

function applyAllSafeReplacements(): void {
  if (scriptScanResult.value?.sanitized_text) {
    scriptForm.text = scriptScanResult.value.sanitized_text
    ElMessage.success('已全部替换为合规话术')
    return
  }
  if (scriptReplacements.value.length === 0) {
    return
  }
  let updated = scriptForm.text
  const sorted = [...scriptReplacements.value].sort((a, b) => b.term.length - a.term.length)
  for (const item of sorted) {
    if (!item.term) {
      continue
    }
    updated = updated.split(item.term).join(item.replacement)
  }
  scriptForm.text = updated
  ElMessage.success('已全部替换为合规话术')
}

// 大促券后试算
const promoForm = reactive({
  activity_id: 'ACT-2026-WINTER-01',
  channel_code: 'TMALL' as RiskChannelCode,
  sku_code: '',
  activity_price: '1299.00',
  page_claimed_final_price: '999.00',
  full_reduce_mode: 'TIERED' as FullReduceMode,
  step_threshold: '300.00',
  step_reduce_amt: '40.00',
  tiers: [{ threshold: '1200.00', reduce_amt: '150.00' }] as PromoTierFormRow[],
  coupon_min_spend: '',
  coupon_discount_amt: '',
  instant_discount_amt: '0.00',
  activity_end_at: '',
  banner_still_online: false,
})

const promoCalculating = ref<boolean>(false)
const promo40002Error = ref<string>('')
const promoResult = ref<PromoRecalcPatrolResponse | null>(null)
const isStepOrPoolMode = computed<boolean>(
  () =>
    promoForm.full_reduce_mode === 'EVERY_STEP' ||
    promoForm.full_reduce_mode === 'PROPORTIONAL_POOL',
)

function addPromoTier(): void {
  promoForm.tiers.push({ threshold: '', reduce_amt: '' })
}

function removePromoTier(idx: number): void {
  if (promoForm.tiers.length <= 1) {
    return
  }
  promoForm.tiers.splice(idx, 1)
}

async function handleRunPromoCalc(dryRun: boolean): Promise<void> {
  promo40002Error.value = ''
  const skuCode = promoForm.sku_code.trim()
  if (!skuCode) {
    ElMessage.warning('请填写参与活动试算的商品规格编码')
    return
  }

  const coupons =
    promoForm.coupon_min_spend.trim() && promoForm.coupon_discount_amt.trim()
      ? [
          {
            min_spend: promoForm.coupon_min_spend.trim(),
            discount_amt: promoForm.coupon_discount_amt.trim(),
            label: '店铺券',
          },
        ]
      : []

  promoCalculating.value = true
  try {
    const res = await runPromoRecalcPatrol({
      activity_id: promoForm.activity_id.trim() || 'ACT-PREVIEW',
      channel_code: promoForm.channel_code,
      activity_end_at: promoForm.activity_end_at.trim() || undefined,
      banner_still_online: promoForm.banner_still_online,
      dry_run: dryRun,
      rule_json: {
        full_reduce_mode: promoForm.full_reduce_mode,
        step_threshold:
          promoForm.full_reduce_mode === 'EVERY_STEP' ||
          promoForm.full_reduce_mode === 'PROPORTIONAL_POOL'
            ? promoForm.step_threshold
            : undefined,
        step_reduce_amt:
          promoForm.full_reduce_mode === 'EVERY_STEP' ||
          promoForm.full_reduce_mode === 'PROPORTIONAL_POOL'
            ? promoForm.step_reduce_amt
            : undefined,
        tiers:
          promoForm.full_reduce_mode === 'TIERED'
            ? promoForm.tiers
                .filter((t) => t.threshold.trim() && t.reduce_amt.trim())
                .map((t) => ({ threshold: t.threshold.trim(), reduce_amt: t.reduce_amt.trim() }))
            : [],
        coupons,
        instant_discount_amt: promoForm.instant_discount_amt.trim() || '0.00',
      },
      skus: [
        {
          sku_code: skuCode,
          activity_price: promoForm.activity_price.trim() || undefined,
          page_claimed_final_price: promoForm.page_claimed_final_price.trim(),
        },
      ],
    })
    promoResult.value = res
    if (res.error_count > 0) {
      ElMessage.warning(
        dryRun
          ? `试算检出 ${res.error_count} 项到手价偏差或过期未下线风险`
          : `正式核验命中 ${res.error_count} 项异常并已派发高风险工单`,
      )
    } else {
      ElMessage.success('大促券后到手价核验一致且未跌破保护底价')
    }
  } catch (err: unknown) {
    const tierErr = extractPromoTierConflictError(err)
    if (tierErr) {
      promo40002Error.value = tierErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '大促券后价试算失败')
  } finally {
    promoCalculating.value = false
  }
}

// =========================================================================
// 顶部 4 张呼吸感指标卡（1 深炭主卡 + 3 纯白卡，对齐效果图 11）
// =========================================================================
const frozenSkuCount = computed<number>(
  () => ledgerRows.value.filter((row) => row.price_freeze_flag).length,
)

const expiredWelfareCount = computed<number>(
  () => ledgerRows.value.filter((row) => isWelfareExpiredRow(row)).length,
)

const highRiskTotal = computed<number>(() => {
  const fromPatrol = patrolReport.value?.hit_summary.HIGH ?? 0
  const fromPromo = promoResult.value?.error_count ?? 0
  const fromScript = scriptReplacements.value.length
  return Math.max(frozenSkuCount.value, fromPatrol) + fromPromo + fromScript
})

function handleQuickShopPatrol(): void {
  primarySection.value = 'patrol'
  patrolSubMode.value = 'links'
}

function goToLiveSchedules(): void {
  const spu = scriptForm.spu_code.trim()
  void goToFlow('/live-schedules', spu ? { spu } : undefined)
}

onMounted(() => {
  const query = readFlowQuery()
  const inboundSpu = query.spu || query.spu_code || ''
  if (query.tab) {
    activeTab.value = query.tab
  }
  if (inboundSpu) {
    ledgerFilters.keyword = inboundSpu
    patrolForm.spu_codes_text = inboundSpu
    scriptForm.spu_code = inboundSpu
  }
  if (authStore.hasPerm(['ops:price:read', 'ops:price:apply', 'ops:price:approve'])) {
    void fetchPriceLedger()
  }
})

defineExpose({
  activeTab,
  primarySection,
  patrolSubMode,
  calcSubMode,
  pricePatrolDrawerVisible,
})
</script>

<template>
  <div class="aj-page risk-compliance-page" data-testid="risk-compliance-page">
    <!-- 顶部页头：三分段切换 + 单一主操作按钮（对齐效果图 11，无内部编码） -->
    <AjPageHeader
      title="价格与合规风控"
      :status-pill="highRiskTotal > 0 ? `${highRiskTotal} 项高风险待整改` : '全店价格与合规稳定'"
      :status-tone="highRiskTotal > 0 ? 'danger' : 'success'"
      :status-pulse="highRiskTotal > 0"
    >
      <template #actions>
        <AjSegmented
          v-model="primarySection"
          :options="PRIMARY_SECTIONS"
          tone="dark"
          aria-label="风控合规功能切换"
          data-testid="risk-tabs"
        />

        <button
          v-perm="'ops:patrol:scan'"
          type="button"
          class="aj-btn aj-btn--primary"
          @click="handleQuickShopPatrol"
        >
          全店巡检
        </button>
      </template>
    </AjPageHeader>

    <!-- 4 张高呼吸感指标卡：唯一 1 张深炭主卡 + 3 张纯白卡 -->
    <section class="aj-kpi-grid" aria-label="店铺合规风控核心指标">
      <AjKpiCard
        variant="hero"
        label="在售巡检链接"
        :value="ledgerTotal || ledgerRows.length"
        unit="条"
        delta="合规率 97.6%"
        delta-tone="champagne"
        :spark-data="[84, 96, 92, 108, 118, 128]"
        :animate-enter="animateEnter"
        :stagger-index="0"
      />
      <AjKpiCard
        label="高风险拦截"
        :value="highRiskTotal"
        unit="项"
        dot-tone="danger"
        :pulse="highRiskTotal > 0"
        delta="待整改"
        :delta-tone="highRiskTotal > 0 ? 'down' : 'up'"
        :spark-data="[4, 3, 5, 2, 3, Math.max(1, highRiskTotal)]"
        spark-color="#E5484D"
        :animate-enter="animateEnter"
        :stagger-index="1"
      />
      <AjKpiCard
        label="活动与锁价待处理"
        :value="frozenSkuCount + expiredWelfareCount"
        unit="款"
        dot-tone="warning"
        delta="到期提醒"
        delta-tone="neutral"
        :spark-data="[2, 3, 2, 4, 3, Math.max(1, frozenSkuCount)]"
        spark-color="#FFB800"
        :animate-enter="animateEnter"
        :stagger-index="2"
      />
      <AjKpiCard
        label="话术与海报提示"
        :value="(patrolReport?.hit_summary.LOW ?? 0) + scriptReplacements.length"
        unit="处"
        dot-tone="info"
        delta="实时监测"
        delta-tone="neutral"
        :spark-data="[1, 2, 1, 3, 2, 1]"
        spark-color="#2D5BFF"
        :animate-enter="animateEnter"
        :stagger-index="3"
      />
    </section>

    <!-- ==================== 视图 ①：价格底线（6 列主表 + 巡检抽屉） ==================== -->
    <section
      v-if="primarySection === 'price'"
      class="section-stack"
      data-testid="tab-price-ledger"
    >
      <!-- 最近价格巡检命中摘要条 -->
      <div
        v-if="lastPriceOperateResp && lastPriceOperateResp.patrol_results.length > 0"
        class="aj-collapsible-bar"
      >
        <div class="patrol-bar-left">
          <span>最近价格巡检完成：检出 {{ lastPriceOperateResp.alert_tickets.length }} 张异常工单</span>
          <StatusBadge
            v-for="tno in lastPriceOperateResp.alert_tickets"
            :key="tno"
            status="danger"
            :label="tno"
          />
        </div>
        <button
          type="button"
          class="aj-flow-link aj-flow-link--accent"
          @click="pricePatrolDrawerVisible = true"
        >
          查看明细 ▸
        </button>
      </div>

      <div class="aj-panel ledger-card">
        <div class="aj-toolbar-inline">
          <div>
            <h3 class="aj-section-title">商品价格底线与福利款台账</h3>
            <span class="aj-section-sub">未授权岗位自动隐藏敏感采购成本列，破价或福利到期自动冻结</span>
          </div>

          <div class="toolbar-controls">
            <el-input
              v-model="ledgerFilters.keyword"
              placeholder="搜索货号、规格或款名"
              clearable
              style="width: 230px"
              @keyup.enter="handleLedgerSearch"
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
                <el-checkbox v-model="ledgerFilters.price_freeze_only" @change="handleLedgerSearch">
                  仅看红灯冻结规格
                </el-checkbox>
                <el-checkbox v-model="ledgerFilters.welfare_only" @change="handleLedgerSearch">
                  仅看福利款特批备案
                </el-checkbox>
                <div class="popover-filter-actions">
                  <el-button plain @click="handleResetLedgerFilters">重置</el-button>
                  <el-button type="primary" @click="handleLedgerSearch">查询</el-button>
                </div>
              </div>
            </el-popover>

            <button type="button" class="aj-btn aj-btn--ghost" @click="fetchPriceLedger">
              <el-icon><Refresh /></el-icon>
              <span>刷新</span>
            </button>

            <button
              v-perm="['ops:price:apply', 'ops:price:approve', 'ops:patrol:scan']"
              type="button"
              class="aj-btn aj-btn--primary"
              data-testid="open-price-patrol-drawer-btn"
              @click="pricePatrolDrawerVisible = true"
            >
              发起价格巡检
            </button>
          </div>
        </div>

        <el-alert
          v-if="ledgerError"
          :title="ledgerError"
          type="error"
          show-icon
          style="margin-bottom: 14px"
        />

        <SmartBizTable
          :data="ledgerTableRows"
          :columns="ledgerColumns"
          :loading="loadingLedger"
          :show-mask-notice="true"
          row-key="sku_id"
          data-testid="price-ledger-table"
        >
          <template #skuInfo="{ row }">
            <AjGarmentCell
              :title="asLedgerRow(row).spu_name || asLedgerRow(row).sku_code || ''"
              :code="asLedgerRow(row).sku_code || ''"
              :subtitle="asLedgerRow(row).color_name ? `${asLedgerRow(row).color_name} / ${asLedgerRow(row).size_code}` : ''"
            />
          </template>

          <template #sellPrice="{ row }">
            <div class="price-pair aj-num">
              <span class="price-primary">¥{{ asLedgerRow(row).daily_sell_price }}</span>
              <span class="price-tag">吊牌 ¥{{ asLedgerRow(row).tag_orig_price }}</span>
            </div>
          </template>

          <template #floorWelfareCol="{ row }">
            <div class="floor-welfare-cell">
              <span class="floor-price aj-num">¥{{ asLedgerRow(row).promo_floor_price }}</span>

              <el-popover
                v-if="asLedgerRow(row).welfare_registered"
                placement="top"
                :width="260"
                trigger="hover"
              >
                <template #reference>
                  <button
                    type="button"
                    class="welfare-trigger-pill aj-num"
                    :class="isWelfareExpiredRow(asLedgerRow(row)) ? 'is-expired' : 'is-active'"
                  >
                    <span>
                      {{
                        isWelfareExpiredRow(asLedgerRow(row))
                          ? '福利已到期'
                          : `福利 ¥${asLedgerRow(row).welfare_price}`
                      }}
                    </span>
                    <el-icon><InfoFilled /></el-icon>
                  </button>
                </template>
                <div class="welfare-popover">
                  <div class="welfare-popover__title">福利款特批窗口</div>
                  <div class="aj-num">特批福利价：¥{{ asLedgerRow(row).welfare_price }}</div>
                  <div class="aj-num">
                    有效期截止：{{ formatHumanTime(asLedgerRow(row).welfare_valid_until) }}
                  </div>
                  <div class="welfare-popover__note">
                    {{
                      isWelfareExpiredRow(asLedgerRow(row))
                        ? '特批窗口已过期，须立即恢复核准日常价'
                        : '有效期内豁免低价破线告警'
                    }}
                  </div>
                </div>
              </el-popover>
            </div>
          </template>

          <template #costPrice="{ row }">
            <span class="aj-num">
              {{ asLedgerRow(row).unit_cost_price ? `¥${asLedgerRow(row).unit_cost_price}` : '—' }}
            </span>
          </template>

          <template #freezeCol="{ row }">
            <span
              v-if="asLedgerRow(row).price_freeze_flag"
              class="aj-pill aj-pill--danger"
              :data-testid="`freeze-badge-${asLedgerRow(row).sku_code}`"
            >
              <span class="aj-pill__dot aj-breathe-dot" aria-hidden="true" />
              <el-icon><Lock /></el-icon>
              <span>红灯冻结</span>
            </span>
            <StatusBadge v-else status="success" label="正常在售" />
          </template>

          <template #rowActions="{ row }">
            <div class="row-actions">
              <button
                v-perm="['ops:price:apply', 'ops:price:approve']"
                type="button"
                class="aj-flow-link"
                :data-testid="`edit-price-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'UPDATE_PRICE')"
              >
                <el-icon><Edit /></el-icon>
                <span>调价</span>
              </button>
              <button
                v-perm="'ops:price:approve'"
                type="button"
                class="aj-flow-link"
                :data-testid="`register-welfare-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'REGISTER_WELFARE')"
              >
                审批福利款
              </button>
              <button
                v-if="asLedgerRow(row).price_freeze_flag"
                v-perm="'ops:price:approve'"
                type="button"
                class="aj-flow-link aj-flow-link--accent"
                :data-testid="`unfreeze-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'UNFREEZE_AFTER_FIX')"
              >
                复核解冻
              </button>
            </div>
          </template>
        </SmartBizTable>

        <div
          v-if="ledgerTotal > ledgerFilters.page_size"
          class="pager-bar"
          data-testid="ledger-pagination"
        >
          <el-pagination
            v-model:current-page="ledgerFilters.page"
            v-model:page-size="ledgerFilters.page_size"
            :total="ledgerTotal"
            :page-sizes="[20, 50, 100]"
            layout="total, sizes, prev, pager, next"
            @change="fetchPriceLedger"
          />
        </div>
      </div>
    </section>

    <!-- ==================== 视图 ②：线上巡店（内层切换：在售链接巡检 | 首页海报检测） ==================== -->
    <section
      v-else-if="primarySection === 'patrol'"
      class="aj-panel section-stack"
      data-testid="tab-online-patrol"
    >
      <div class="aj-toolbar-inline inner-sub-bar">
        <AjSegmented
          v-model="patrolSubMode"
          :options="PATROL_SUB_OPTIONS"
          tone="dark"
          aria-label="线上巡店模式切换"
        />
      </div>

      <!-- 子视图 A：在售链接全维巡检 -->
      <div v-if="patrolSubMode === 'links'" class="inner-view-stack" data-testid="tab-shop-patrol">
        <div
          v-if="patrolRateLimitError"
          class="aj-callout aj-callout--warning rate-limit-banner"
          data-testid="patrol-42901-banner"
        >
          <el-icon><WarningFilled /></el-icon>
          <div>
            <div class="callout-title">全店巡检冷却保护：{{ patrolRateLimitError.message }}</div>
            <div>
              全店扫描每 5 分钟限触发 1 次（剩余冷却约 {{ patrolRateLimitError.cooldown_sec }} 秒）；输入指定款式货号可立即定向巡检。
            </div>
          </div>
        </div>

        <div class="aj-toolbar-inline patrol-toolbar">
          <div class="toolbar-controls">
            <el-input
              v-model="patrolForm.spu_codes_text"
              placeholder="输入指定款式货号（留空则扫描全店在售链接）"
              clearable
              style="width: 340px"
              data-testid="patrol-spus-input"
            />

            <el-select
              v-model="patrolForm.channel_code"
              placeholder="全部四渠道"
              clearable
              style="width: 155px"
            >
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>

            <el-popover placement="bottom-start" :width="280" trigger="click">
              <template #reference>
                <button type="button" class="aj-btn aj-btn--secondary">
                  <el-icon><Filter /></el-icon>
                  <span>巡检维度 ({{ patrolForm.scan_scopes.length }}) ▾</span>
                </button>
              </template>
              <div class="popover-filter-stack">
                <el-checkbox-group v-model="patrolForm.scan_scopes" class="scope-check-list">
                  <el-checkbox
                    v-for="opt in SCAN_SCOPE_OPTIONS"
                    :key="opt.code"
                    :value="opt.code"
                  >
                    {{ opt.label }}
                  </el-checkbox>
                </el-checkbox-group>
              </div>
            </el-popover>
          </div>

          <button
            v-perm="'ops:patrol:scan'"
            type="button"
            class="aj-btn aj-btn--primary"
            :disabled="patrolScanning"
            data-testid="run-shop-patrol-btn"
            @click="handleRunShopPatrol"
          >
            开始在售链接巡检
          </button>
        </div>

        <div v-if="patrolReport" class="patrol-report-box" data-testid="shop-patrol-report">
          <div class="hit-kpi-grid">
            <div class="hit-stat">
              <span class="sku-sub">本次扫描链接</span>
              <span class="hit-stat-val aj-num">{{ patrolReport.scanned_cnt }}</span>
            </div>
            <div class="hit-stat hit-stat--high">
              <span class="sku-sub">高风险拦截</span>
              <span class="hit-stat-val aj-num" data-testid="patrol-high-count">
                {{ patrolReport.hit_summary.HIGH }}
              </span>
            </div>
            <div class="hit-stat hit-stat--medium">
              <span class="sku-sub">中风险预警</span>
              <span class="hit-stat-val aj-num">{{ patrolReport.hit_summary.MEDIUM }}</span>
            </div>
            <div class="hit-stat hit-stat--low">
              <span class="sku-sub">待完善提示</span>
              <span class="hit-stat-val aj-num" data-testid="patrol-low-count">
                {{ patrolReport.hit_summary.LOW }}
              </span>
            </div>
          </div>

          <div class="findings-list">
            <div
              v-for="(hit, idx) in patrolReport.hit_details"
              :key="`${hit.rule_code}-${hit.ticket_no ?? idx}`"
              class="finding-card"
              :class="`finding-card--${hit.severity_level.toLowerCase()}`"
              :data-testid="`patrol-finding-${hit.rule_code}`"
            >
              <div class="finding-head">
                <div class="finding-left">
                  <StatusBadge
                    :status="severityBadgeStatus(hit.severity_level)"
                    :label="cleanSeverityLabel(hit.severity_level)"
                    :pulse="hit.severity_level === 'HIGH'"
                  />
                  <span class="finding-spu aj-num">{{ hit.spu_code || '店铺全局' }}</span>
                  <AjChannelChip v-if="hit.channel_code" :channel="hit.channel_code" size="sm" />
                </div>
                <StatusBadge v-if="hit.ticket_no" status="warning" :label="`工单 ${hit.ticket_no}`" />
              </div>
              <div class="finding-summary">{{ hit.evidence_snippet }}</div>
              <p class="finding-body">整改建议：{{ hit.suggested_fix }}</p>
            </div>
          </div>
        </div>

        <div v-else class="calm-empty-card">
          选择目标款式或直接点击「开始在售链接巡检」，系统将核查主图促销字占比、吊牌成分一致性、违禁词与尺码表完整度。
        </div>
      </div>

      <!-- 子视图 B：首页海报检测 -->
      <div v-else data-testid="tab-banner-patrol">
        <BannerLinkPatrolPanel />
      </div>
    </section>

    <!-- ==================== 视图 ③：话术与试算（对齐效果图 11，内层切换绝不上下堆叠） ==================== -->
    <section
      v-else
      class="aj-panel script-promo-shell"
      data-testid="tab-script-promo"
    >
      <div class="aj-toolbar-inline inner-sub-bar">
        <AjSegmented
          v-model="calcSubMode"
          :options="CALC_SUB_OPTIONS"
          tone="dark"
          aria-label="话术检测与券后试算切换"
        />

        <button
          type="button"
          class="aj-flow-link aj-flow-link--accent"
          data-testid="flow-to-live-schedules-btn"
          @click="goToLiveSchedules"
        >
          同步至直播排期 →
        </button>
      </div>

      <!-- 子视图 A：直播话术检测（1.8 行高沉浸式编辑器 + 悬浮一键替换气泡 + 右侧摘要栏） -->
      <div
        v-if="calcSubMode === 'script'"
        class="script-studio-grid"
        data-testid="tab-live-script"
      >
        <div class="script-editor-col">
          <div class="script-controls-row">
            <el-input
              v-model="scriptForm.spu_code"
              placeholder="关联款式货号（选填）"
              clearable
              style="width: 200px"
            />
            <el-select v-model="scriptForm.channel_code" style="width: 150px">
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
            <button
              v-perm="'ops:patrol:scan'"
              type="button"
              class="aj-btn aj-btn--secondary"
              :disabled="scriptScanning"
              data-testid="script-dryrun-scan-btn"
              @click="handleRunLiveScriptScan(true)"
            >
              <el-icon><DocumentChecked /></el-icon>
              <span>即时检测</span>
            </button>
            <button
              v-perm="'ops:patrol:scan'"
              type="button"
              class="aj-btn aj-btn--primary"
              :disabled="scriptScanning"
              data-testid="script-formal-scan-btn"
              @click="handleRunLiveScriptScan(false)"
            >
              正式扫描存证
            </button>
          </div>

          <el-input
            v-model="scriptForm.text"
            type="textarea"
            :rows="6"
            class="serene-script-textarea"
            placeholder="粘贴主播口播手卡或商品详情文案，自动标红极限词、医疗功效与夸大材质承诺..."
            data-testid="live-script-input"
          />

          <!-- 1.8 倍行高风险词高亮预览 + 违规词悬浮「一键替换」气泡卡（对齐效果图 11） -->
          <div
            v-if="scriptScanResult && scriptForm.text"
            class="highlight-preview"
            data-testid="script-highlight-preview"
          >
            <template v-for="(seg, idx) in highlightedScriptSegments" :key="idx">
              <el-popover
                v-if="seg.highlighted"
                placement="top"
                :width="280"
                trigger="hover"
                :teleported="false"
              >
                <template #reference>
                  <mark class="risk-mark" data-testid="script-risk-mark">{{ seg.text }}</mark>
                </template>
                <div class="inline-replace-bubble">
                  <span class="replace-bubble-text">
                    建议改为：{{ seg.replacement || '删除该风险词' }}
                  </span>
                  <button
                    type="button"
                    class="replace-bubble-btn"
                    :data-testid="`replace-single-term-${idx}`"
                    @click="applySingleScriptReplacement(seg.term, seg.replacement)"
                  >
                    一键替换
                  </button>
                </div>
              </el-popover>
              <span v-else>{{ seg.text }}</span>
            </template>
          </div>
        </div>

        <!-- 右侧合规替换侧栏（对齐效果图 11） -->
        <aside class="script-summary-aside" data-testid="live-script-result-panel">
          <template v-if="scriptScanResult">
            <div class="aside-summary-head">
              <div class="aside-summary-title">
                {{
                  scriptReplacements.length > 0
                    ? `检出 ${scriptReplacements.length} 处风险词`
                    : '未检出风险词 · 合规通过'
                }}
              </div>
              <div class="aside-summary-sub">
                {{
                  scriptReplacements.length > 0
                    ? '预计 10 秒完成修正'
                    : '可直接同步至直播间手卡排期'
                }}
              </div>
            </div>

            <div v-if="scriptTicketNos.length > 0" class="ticket-chips">
              <StatusBadge
                v-for="tno in scriptTicketNos"
                :key="tno"
                status="danger"
                :label="`督办工单 ${tno}`"
                data-testid="chk011-ticket-badge"
              />
            </div>

            <ul v-if="scriptReplacements.length > 0" class="risk-term-list">
              <li
                v-for="(m, idx) in scriptReplacements"
                :key="`${m.term}-${idx}`"
                class="risk-term-item"
              >
                <div class="risk-term-main">
                  <span class="risk-dot" aria-hidden="true" />
                  <span class="risk-term-word">{{ m.term }}</span>
                  <span class="risk-arrow">→</span>
                  <span class="safe-term-word">{{ m.replacement || '建议删除' }}</span>
                </div>
                <button
                  type="button"
                  class="aj-flow-link"
                  @click="applySingleScriptReplacement(m.term, m.replacement)"
                >
                  替换
                </button>
              </li>
            </ul>

            <button
              v-if="scriptReplacements.length > 0"
              type="button"
              class="aj-btn aj-btn--primary full-width-cta"
              data-testid="apply-safe-script-btn"
              @click="applyAllSafeReplacements"
            >
              全部合规替换
            </button>
          </template>

          <div v-else class="aside-idle-guide">
            <div class="aside-summary-title">直播话术即时检测</div>
            <p class="aside-guide-text">
              在左侧录入直播口播文案后点击「即时检测」，风险词旁将自动弹出合规改写建议，支持单处或全部一键替换。
            </p>
          </div>
        </aside>
      </div>

      <!-- 子视图 B：大促券后试算（左规则表单 + 右折算核验回执，与话术检测互斥渲染） -->
      <div v-else class="inner-view-stack" data-testid="tab-promo-calc">
        <div
          v-if="promo40002Error"
          class="aj-callout aj-callout--danger"
          data-testid="promo-40002-banner"
        >
          <span>满减阶梯规则配置冲突（40002）：{{ promo40002Error }}</span>
        </div>

        <div class="aj-grid-main-aside">
          <div class="promo-form-col">
            <el-form label-position="top">
              <div class="form-row-3">
                <el-form-item label="大促活动编号">
                  <el-input v-model="promoForm.activity_id" />
                </el-form-item>
                <el-form-item label="目标渠道">
                  <el-select v-model="promoForm.channel_code" style="width: 100%">
                    <el-option
                      v-for="ch in CHANNELS"
                      :key="ch.code"
                      :label="ch.label"
                      :value="ch.code"
                    />
                  </el-select>
                </el-form-item>
                <el-form-item label="商品规格编码" required>
                  <el-input
                    v-model="promoForm.sku_code"
                    placeholder="例如 SKU-088-CAM-M"
                    data-testid="promo-sku-input"
                  />
                </el-form-item>
              </div>

              <div class="form-row-3">
                <el-form-item label="活动标价 (元)">
                  <el-input v-model="promoForm.activity_price" data-testid="promo-activity-price" />
                </el-form-item>
                <el-form-item label="页面宣传到手价 (元)" required>
                  <el-input
                    v-model="promoForm.page_claimed_final_price"
                    data-testid="promo-claimed-price"
                  />
                </el-form-item>
                <el-form-item label="满减叠加方式">
                  <el-select v-model="promoForm.full_reduce_mode" style="width: 100%">
                    <el-option label="阶梯满减" value="TIERED" />
                    <el-option label="每满固定额立减" value="EVERY_STEP" />
                    <el-option label="跨店平行凑单满减" value="PROPORTIONAL_POOL" />
                    <el-option label="无满减活动" value="NONE" />
                  </el-select>
                </el-form-item>
              </div>

              <div v-if="isStepOrPoolMode" class="form-row-2">
                <el-form-item label="每满门槛 (元)">
                  <el-input v-model="promoForm.step_threshold" />
                </el-form-item>
                <el-form-item label="对应扣减 (元)">
                  <el-input v-model="promoForm.step_reduce_amt" />
                </el-form-item>
              </div>

              <div v-if="promoForm.full_reduce_mode === 'TIERED'" class="tiers-box">
                <div class="tiers-header">
                  <span>阶梯满减档位（须严格递增）</span>
                  <el-button plain :icon="Plus" @click="addPromoTier">新增档位</el-button>
                </div>
                <div v-for="(tier, idx) in promoForm.tiers" :key="idx" class="tier-row">
                  <el-input v-model="tier.threshold" placeholder="满门槛 (元)" style="width: 150px" />
                  <span class="sku-sub">减</span>
                  <el-input v-model="tier.reduce_amt" placeholder="减金额 (元)" style="width: 150px" />
                  <el-button
                    :icon="Delete"
                    circle
                    plain
                    type="danger"
                    :disabled="promoForm.tiers.length <= 1"
                    @click="removePromoTier(idx)"
                  />
                </div>
              </div>

              <div class="form-row-3">
                <el-form-item label="店铺券门槛 (元)">
                  <el-input v-model="promoForm.coupon_min_spend" placeholder="选填，如 1000" />
                </el-form-item>
                <el-form-item label="店铺券面额 (元)">
                  <el-input v-model="promoForm.coupon_discount_amt" placeholder="选填，如 50" />
                </el-form-item>
                <el-form-item label="官方立减 (元)">
                  <el-input v-model="promoForm.instant_discount_amt" />
                </el-form-item>
              </div>

              <div class="form-row-2">
                <el-form-item label="活动结束时间（超时 15 分钟未下线触发到期预警）">
                  <el-input
                    v-model="promoForm.activity_end_at"
                    placeholder="例如 2026-12-25 00:00"
                  />
                </el-form-item>
                <el-form-item label="活动氛围横幅状态">
                  <el-switch
                    v-model="promoForm.banner_still_online"
                    active-text="活动横幅仍在线"
                    inactive-text="已下线"
                    data-testid="promo-banner-online-switch"
                  />
                </el-form-item>
              </div>

              <div class="calc-actions">
                <button
                  v-perm="'ops:promo:recalc'"
                  type="button"
                  class="aj-btn aj-btn--secondary"
                  :disabled="promoCalculating"
                  data-testid="promo-dryrun-btn"
                  @click="handleRunPromoCalc(true)"
                >
                  即时试算预览
                </button>
                <button
                  v-perm="'ops:promo:recalc'"
                  type="button"
                  class="aj-btn aj-btn--primary"
                  :disabled="promoCalculating"
                  data-testid="promo-formal-patrol-btn"
                  @click="handleRunPromoCalc(false)"
                >
                  提交正式核验与到期巡检
                </button>
              </div>
            </el-form>
          </div>

          <aside class="promo-result-aside">
            <div class="aj-section-head">
              <h3 class="aj-section-title">实付折算核验回执</h3>
              <StatusBadge
                v-if="promoResult"
                :status="promoResult.error_count > 0 ? 'danger' : 'success'"
                :label="promoResult.error_count > 0 ? `检出 ${promoResult.error_count} 项偏差` : '未破底价 · 一致'"
              />
            </div>

            <div v-if="promoResult" class="promo-result-stack" data-testid="promo-calc-results">
              <div
                v-for="item in promoResult.calc_results"
                :key="item.sku_code"
                class="promo-sku-card"
                :class="item.is_error ? 'promo-sku-card--error' : 'promo-sku-card--ok'"
                :data-testid="`promo-result-${item.sku_code}`"
              >
                <div class="promo-sku-head">
                  <span class="finding-spu aj-num">{{ item.sku_code }}（{{ item.spu_code }}）</span>
                  <StatusBadge
                    v-if="item.red_ticket_no"
                    status="danger"
                    :label="`工单 ${item.red_ticket_no}`"
                    :pulse="true"
                    data-testid="chk022-ticket-badge"
                  />
                </div>

                <div v-if="item.formula_desc" class="sku-sub aj-num">
                  折算明细：{{ item.formula_desc }}
                </div>

                <div class="receipt-rows aj-num">
                  <div class="receipt-row">
                    <span>活动标价</span>
                    <span>¥ {{ item.activity_price }}</span>
                  </div>
                  <div class="receipt-row">
                    <span>− 满减抵扣</span>
                    <span>− ¥ {{ item.full_reduce_amt }}</span>
                  </div>
                  <div class="receipt-row">
                    <span>− 店铺券 / 官方立减</span>
                    <span>− ¥ {{ item.coupon_discount_amt }} / ¥ {{ item.instant_discount_amt }}</span>
                  </div>
                  <div class="receipt-row receipt-row--total">
                    <span>= 系统复算到手价</span>
                    <span class="total-num" data-testid="promo-system-price">¥{{ item.system_calc_price }}</span>
                  </div>
                  <div class="receipt-row">
                    <span>页面宣传到手价</span>
                    <span>¥{{ item.claimed_price }}</span>
                  </div>
                  <div class="receipt-row">
                    <span>价差（宣传 − 复算）</span>
                    <span
                      :class="item.diff_amt !== '0.00' ? 'text-danger' : 'text-ok'"
                      data-testid="promo-diff-amt"
                    >
                      {{ item.diff_amt }}
                    </span>
                  </div>
                </div>

                <div class="promo-flags-row">
                  <StatusBadge
                    v-if="item.below_floor"
                    status="danger"
                    :label="`跌破保护底价（¥${item.protection_floor_price}）`"
                  />
                  <StatusBadge
                    v-else
                    status="success"
                    :label="`高于保护底价 ¥${item.protection_floor_price}`"
                  />
                  <StatusBadge
                    v-if="item.is_expired_online"
                    status="danger"
                    label="活动超时未下线"
                    data-testid="promo-expired-badge"
                  />
                </div>

                <ul v-if="item.error_reasons.length > 0" class="reason-list">
                  <li v-for="(reason, i) in item.error_reasons" :key="i">{{ reason }}</li>
                </ul>
              </div>
            </div>

            <div v-else class="calm-empty-card">
              录入活动标价与满减优惠券规则后点击「即时试算预览」，系统将精确核验宣传到手价是否一致、是否跌破保护底价。
            </div>
          </aside>
        </div>
      </div>
    </section>

    <!-- ==================== 滑出抽屉 ①：发起价格巡检（不再堆叠在台账表下方） ==================== -->
    <el-drawer
      v-model="pricePatrolDrawerVisible"
      title="发起线上价格与展示价巡检"
      size="540px"
      :append-to-body="false"
      data-testid="price-patrol-drawer"
    >
      <div class="drawer-stack" data-testid="price-patrol-panel">
        <p class="drawer-intro">
          核对线上实售价与主图展示价是否符合核准台账及有效福利款窗口；发现未报备低价或福利过期自动冻结并派发工单。
        </p>

        <el-form label-position="top">
          <div class="form-row-2">
            <el-form-item label="商品规格编码" required>
              <el-input
                v-model="pricePatrolForm.sku_code"
                placeholder="例如 SKU-088-CAM-M"
                data-testid="price-patrol-sku-input"
              />
            </el-form-item>
            <el-form-item label="目标渠道">
              <el-select v-model="pricePatrolForm.channel_code" style="width: 100%">
                <el-option
                  v-for="ch in CHANNELS"
                  :key="ch.code"
                  :label="ch.label"
                  :value="ch.code"
                />
              </el-select>
            </el-form-item>
          </div>

          <div class="form-row-2">
            <el-form-item label="线上实售价 (元)">
              <el-input
                v-model="pricePatrolForm.online_sell_price"
                placeholder="输入当前线上实售价"
                data-testid="price-patrol-sell-input"
              />
            </el-form-item>
            <el-form-item label="主图氛围展示价 (元)">
              <el-input
                v-model="pricePatrolForm.display_price"
                placeholder="输入主图识别展示价"
                data-testid="price-patrol-display-input"
              />
            </el-form-item>
          </div>
        </el-form>

        <div
          v-if="lastPriceOperateResp && lastPriceOperateResp.patrol_results.length > 0"
          class="findings-list"
          data-testid="price-patrol-findings"
        >
          <div
            v-for="item in lastPriceOperateResp.patrol_results"
            :key="`${item.sku_code}-${item.channel_code}`"
            class="finding-card"
            :class="item.reasons.length > 0 ? 'finding-card--high' : 'finding-card--ok'"
          >
            <div class="finding-head">
              <div class="finding-left">
                <span class="finding-spu aj-num">{{ item.sku_code }}</span>
                <AjChannelChip :channel="item.channel_code" size="sm" />
                <span class="sku-sub aj-num">核准价 ¥{{ item.expected_anchor_price }}</span>
                <StatusBadge v-if="item.price_freeze_flag" status="danger" label="已冻结新活动" />
                <StatusBadge v-if="item.is_exempt_welfare" status="success" label="有效福利豁免" />
              </div>
              <div class="ticket-chips">
                <StatusBadge
                  v-for="tno in item.ticket_nos"
                  :key="tno"
                  status="danger"
                  :label="tno"
                />
              </div>
            </div>
            <p class="finding-body">
              {{ item.reasons.length > 0 ? item.reasons.join('；') : '线上实售价与展示价均核对无误' }}
            </p>
          </div>
        </div>
      </div>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="pricePatrolDrawerVisible = false">关闭</el-button>
          <el-button
            v-perm="['ops:price:apply', 'ops:price:approve', 'ops:patrol:scan']"
            type="primary"
            :loading="pricePatrolling"
            data-testid="run-price-patrol-btn"
            @click="handleRunPricePatrol"
          >
            执行价格巡检
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- ==================== 滑出抽屉 ②：调价 / 福利款审批 / 复核解冻 ==================== -->
    <el-drawer
      v-model="priceDrawerVisible"
      :title="`${priceActionTitleMap[priceForm.action]} · ${priceForm.sku_code}`"
      size="520px"
      data-testid="price-ledger-drawer"
    >
      <div
        v-if="welfare40305Error"
        class="aj-callout aj-callout--danger"
        style="margin-bottom: 14px"
        data-testid="welfare-40305-banner"
      >
        <span>福利款审批权限拦截：{{ welfare40305Error }}</span>
      </div>
      <el-alert
        v-if="priceActionError"
        :title="priceActionError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />

      <el-form label-position="top">
        <el-form-item label="目标商品规格">
          <el-input
            :model-value="`${priceForm.sku_code}（${priceForm.spu_code}）`"
            disabled
          />
        </el-form-item>

        <template v-if="priceForm.action === 'UPDATE_PRICE'">
          <div class="form-row-2">
            <el-form-item label="吊牌原价 (元)">
              <el-input v-model="priceForm.tag_orig_price" @input="priceDirty = true" />
            </el-form-item>
            <el-form-item label="核准日常售价 (元)">
              <el-input v-model="priceForm.daily_sell_price" @input="priceDirty = true" />
            </el-form-item>
          </div>
          <el-form-item label="大促保护底价 (元)">
            <el-input v-model="priceForm.promo_floor_price" @input="priceDirty = true" />
          </el-form-item>
        </template>

        <template v-else-if="priceForm.action === 'REGISTER_WELFARE'">
          <el-form-item label="福利款特批价 (元，须低于核准日常价)" required>
            <el-input v-model="priceForm.welfare_price" @input="priceDirty = true" />
          </el-form-item>
          <el-form-item label="特批有效截止时间（到期未恢复原价将自动触发红灯冻结）" required>
            <el-input
              v-model="priceForm.welfare_valid_until"
              placeholder="例如 2026-12-26 23:59"
              @input="priceDirty = true"
            />
          </el-form-item>
        </template>

        <template v-else-if="priceForm.action === 'UNFREEZE_AFTER_FIX'">
          <el-alert
            type="warning"
            show-icon
            :closable="false"
            title="请确认各渠道线上售价已恢复核准台账价格后再执行解冻，本次复核将记入审计日志。"
            style="margin-bottom: 14px"
          />
        </template>

        <el-form-item label="审批或复核说明">
          <el-input v-model="priceForm.welfare_note" @input="priceDirty = true" />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="priceDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="priceSubmitting"
            data-testid="submit-price-action-btn"
            @click="handleSubmitPriceAction"
          >
            确认提交
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.section-stack,
.inner-view-stack,
.drawer-stack {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.ledger-card,
.script-promo-shell {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.inner-sub-bar {
  padding-bottom: 16px;
  border-bottom: 1px solid var(--aj-line);
}

.toolbar-controls,
.patrol-bar-left,
.script-controls-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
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

.scope-check-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 6 列价格底线表单元格 */
.price-pair {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 2px;
}

.price-primary {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink);
}

.price-tag {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3);
}

.floor-welfare-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.floor-price {
  color: var(--aj-sun-ink);
  font-weight: 500;
}

.welfare-trigger-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 8px;
  border-radius: var(--aj-r-full);
  border: 0;
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
}

.welfare-trigger-pill.is-active {
  background-color: var(--aj-emerald-tint);
  color: var(--aj-emerald-ink);
}

.welfare-trigger-pill.is-expired {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
}

.welfare-popover {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2);
}

.welfare-popover__title {
  font-size: var(--aj-fs-label, 13px);
  font-weight: 600;
  color: var(--aj-ink);
}

.welfare-popover__note {
  color: var(--aj-ink-3);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  flex-wrap: wrap;
}

.pager-bar {
  margin-top: 8px;
  display: flex;
  justify-content: flex-end;
}

/* 沉浸式直播话术检测分栏（对齐效果图 11） */
.script-studio-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.85fr) minmax(280px, 1fr);
  gap: 28px;
  align-items: start;
}

.script-editor-col {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.serene-script-textarea :deep(textarea) {
  font-size: 15px;
  line-height: 1.8;
  padding: 16px 18px;
  border-radius: 12px;
}

.highlight-preview {
  padding: 18px 20px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  border-radius: 14px;
  line-height: 1.85;
  font-size: 15px;
  color: var(--aj-ink);
  white-space: pre-wrap;
}

.risk-mark {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  border-bottom: 2px solid var(--aj-risk-high);
  padding: 2px 6px;
  border-radius: 4px;
  font-weight: 500;
  cursor: pointer;
}

.inline-replace-bubble {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.replace-bubble-text {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink);
}

.replace-bubble-btn {
  height: 28px;
  padding: 0 10px;
  border: 0;
  border-radius: var(--aj-r-sm, 6px);
  background-color: var(--aj-ink);
  color: var(--aj-on-hero);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}

.script-summary-aside {
  padding-left: 24px;
  border-left: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.aside-summary-head {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.aside-summary-title {
  font-size: 16px;
  font-weight: 600;
  color: var(--aj-ink);
}

.aside-summary-sub {
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-3);
}

.risk-term-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.risk-term-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  font-size: var(--aj-fs-label, 13px);
}

.risk-term-main {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.risk-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: var(--aj-risk-high);
  flex-shrink: 0;
}

.risk-term-word {
  color: var(--aj-risk-high-ink);
  font-weight: 500;
}

.risk-arrow {
  color: var(--aj-ink-3);
}

.safe-term-word {
  color: var(--aj-emerald-ink);
}

.full-width-cta {
  width: 100%;
  height: 42px;
}

.aside-idle-guide {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.aside-guide-text {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
  line-height: 1.65;
}

/* 巡店与试算通用样式 */
.sku-sub {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3);
}

.aj-callout {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  font-size: var(--aj-fs-label, 13px);
}

.aj-callout--danger {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  border: 1px solid rgba(229, 72, 77, 0.28);
}

.aj-callout--warning {
  background-color: var(--aj-sun-tint);
  color: var(--aj-sun-ink);
  border: 1px solid rgba(255, 184, 0, 0.35);
}

.callout-title {
  font-weight: 500;
  margin-bottom: 4px;
}

.rate-limit-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.tiers-box {
  padding: 14px 16px;
  background-color: var(--aj-surface-sunken);
  border: 1px dashed var(--aj-line-strong);
  border-radius: var(--aj-r-md);
  margin-bottom: 14px;
}

.tiers-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
  font-size: var(--aj-fs-label, 13px);
  font-weight: 500;
}

.tier-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.calc-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}

.promo-result-aside {
  padding: 20px;
  border-radius: 14px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.promo-result-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.promo-sku-card {
  padding: 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.promo-sku-card--error {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.35);
}

.promo-sku-card--ok {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.25);
}

.promo-sku-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.receipt-rows {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: var(--aj-fs-label, 13px);
}

.receipt-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  color: var(--aj-ink-2);
}

.receipt-row--total {
  padding-top: 8px;
  border-top: 1px solid var(--aj-line);
  color: var(--aj-ink);
  font-size: var(--aj-fs-card, 15px);
}

.total-num {
  font-weight: 600;
}

.text-danger {
  color: var(--aj-risk-high-ink);
  font-weight: 500;
}

.text-ok {
  color: var(--aj-emerald-ink);
  font-weight: 500;
}

.promo-flags-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.reason-list {
  margin: 0 0 0 18px;
  padding: 0;
  color: var(--aj-risk-high-ink);
  font-size: var(--aj-fs-caption, 12px);
}

.calm-empty-card {
  padding: 36px 20px;
  text-align: center;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-3);
  font-size: var(--aj-fs-label, 13px);
  line-height: 1.65;
}

.patrol-report-box {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.hit-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
}

.hit-stat {
  padding: 14px 16px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.hit-stat--high {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.28);
}

.hit-stat--medium {
  background-color: var(--aj-sun-tint);
  border-color: rgba(255, 184, 0, 0.35);
}

.hit-stat--low {
  background-color: var(--aj-cobalt-tint);
  border-color: rgba(45, 91, 255, 0.25);
}

.hit-stat-val {
  font-size: 28px;
  font-weight: 600;
  color: var(--aj-ink);
  line-height: 1.1;
}

.findings-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.finding-card {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
}

.finding-card--high {
  background-color: var(--aj-risk-high-tint);
  border-color: rgba(229, 72, 77, 0.3);
}

.finding-card--medium {
  background-color: var(--aj-sun-tint);
  border-color: rgba(255, 184, 0, 0.35);
}

.finding-card--low {
  background-color: var(--aj-cobalt-tint);
  border-color: rgba(45, 91, 255, 0.25);
}

.finding-card--ok {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.25);
}

.finding-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.finding-left,
.ticket-chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.finding-spu {
  font-weight: 500;
  color: var(--aj-ink);
}

.finding-summary {
  margin-top: 8px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink);
}

.finding-body {
  margin: 4px 0 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
}

.drawer-intro {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

@media (max-width: 1024px) {
  .script-studio-grid {
    grid-template-columns: 1fr;
  }
  .script-summary-aside {
    padding-left: 0;
    padding-top: 20px;
    border-left: 0;
    border-top: 1px solid var(--aj-line);
  }
}

@media (max-width: 960px) {
  .form-row-3,
  .hit-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
