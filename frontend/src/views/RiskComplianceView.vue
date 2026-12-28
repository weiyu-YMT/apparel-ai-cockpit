<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  CircleCheck,
  Close,
  Delete,
  DocumentChecked,
  Edit,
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

interface HighlightSegment {
  text: string
  highlighted: boolean
}

interface PromoTierFormRow {
  threshold: string
  reduce_amt: string
}

type RiskTabKey = 'priceLedger' | 'promoCalc' | 'liveScript' | 'shopPatrol' | 'bannerPatrol'

const authStore = useAuthStore()
const animateEnter = shouldAnimateRouteEnter('page010-risk')

const CHANNELS: { code: RiskChannelCode; label: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const SCAN_SCOPE_OPTIONS: { code: PatrolScanScope; label: string; badge: string }[] = [
  { code: 'MAIN_IMG', label: '主图牛皮癣与极限词', badge: 'CHK-018 红' },
  { code: 'FABRIC_HANGTAG', label: '详情成分 vs 吊牌防打假', badge: 'CHK-021 红' },
  { code: 'LIVE_SCRIPT', label: '详情与直播话术违禁词', badge: 'CHK-011 红' },
  { code: 'SIZE_TABLE', label: '详情尺码表完整度', badge: 'CHK-019 蓝' },
  { code: 'BANNER_LINK', label: '首页海报死链与货号匹配', badge: 'CHK-017 黄' },
]

const TAB_OPTIONS: AjSegmentedOption[] = [
  { value: 'priceLedger', label: '四级价格台账', testId: 'risk-tab-priceLedger' },
  { value: 'promoCalc', label: '满减券后价复算', testId: 'risk-tab-promoCalc' },
  { value: 'liveScript', label: '直播话术预检', testId: 'risk-tab-liveScript' },
  { value: 'shopPatrol', label: '全维防打假巡店', testId: 'risk-tab-shopPatrol' },
  { value: 'bannerPatrol', label: '海报死链巡检', testId: 'risk-tab-bannerPatrol' },
]

const activeTab = ref<RiskTabKey>('priceLedger')

// =========================================================================
// Tab 1: 四级价格台账与福利款报备 (API-023)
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

// 价格巡检 (PATROL_PRICE_LEDGER -> CHK-008 / CHK-020)
const pricePatrolling = ref<boolean>(false)
const pricePatrolForm = reactive({
  sku_code: '',
  channel_code: 'TMALL' as RiskChannelCode,
  online_sell_price: '',
  display_price: '',
})
const lastPriceOperateResp = ref<PriceLedgerResponse | null>(null)

// SmartBizTable 列定义：显式标记 unit_cost_price sensitiveCost=true，未授权角色物理裁剪
const ledgerColumns: SmartBizTableColumn[] = [
  { prop: 'sku_code', label: 'SKU / 货号与规格', minWidth: 215, fixed: 'left', slotName: 'skuInfo' },
  { prop: 'tag_orig_price', label: '① 吊牌原价', width: 112, align: 'right', slotName: 'tagPrice' },
  { prop: 'daily_sell_price', label: '② 核准日常价', width: 120, align: 'right', slotName: 'sellPrice' },
  { prop: 'promo_floor_price', label: '③ 保护底价', width: 115, align: 'right', slotName: 'floorPrice' },
  { prop: 'welfare_price', label: '④ 福利款特批与效期', minWidth: 185, slotName: 'welfareCol' },
  {
    prop: 'unit_cost_price',
    label: '采购成本价',
    width: 115,
    align: 'right',
    sensitiveCost: true,
    slotName: 'costPrice',
  },
  { prop: 'price_freeze_flag', label: '风控冻结态', width: 150, align: 'center', slotName: 'freezeCol' },
  { prop: 'actions', label: '台账操作', width: 220, fixed: 'right', slotName: 'rowActions' },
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
    ledgerError.value = err instanceof Error ? err.message : '加载四级价格台账失败'
  } finally {
    loadingLedger.value = false
  }
}

function handleLedgerSearch(): void {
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
    ElMessage.success(`价格台账操作成功（${priceForm.action}）`)
    await fetchPriceLedger()
  } catch (err: unknown) {
    const err40305 = extractWelfareUnapprovedError(err)
    if (err40305) {
      welfare40305Error.value = err40305
      return
    }
    priceActionError.value = err instanceof Error ? err.message : '价格台账操作失败'
  } finally {
    priceSubmitting.value = false
  }
}

async function handleRunPricePatrol(): Promise<void> {
  const skuCode = pricePatrolForm.sku_code.trim()
  if (!skuCode) {
    ElMessage.warning('请填写待巡检的 SKU 编码')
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
        `价格巡检捕获异常并生成 ${res.alert_tickets.length} 张红灯工单（CHK-008/CHK-020），异常 SKU 已自动冻结`,
      )
    } else {
      ElMessage.success('价格巡检通过：线上售卖价与展示价均与核准台账/有效福利款一致')
    }
    await fetchPriceLedger()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '价格台账巡检失败')
  } finally {
    pricePatrolling.value = false
  }
}

// =========================================================================
// Tab 2: 满减叠加券后价实时复算器与到期下线巡检 (API-024)
// =========================================================================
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
    ElMessage.warning('请填写参与活动复算的 SKU 编码')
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
          ? `试算检出 ${res.error_count} 项券后价偏差或过期未下线风险（未落库）`
          : `正式巡检命中 ${res.error_count} 项红灯并已派发 CHK-022 工单直报总经理`,
      )
    } else {
      ElMessage.success('满减叠加券后价复算完全一致且未跌破底价')
    }
  } catch (err: unknown) {
    const tierErr = extractPromoTierConflictError(err)
    if (tierErr) {
      promo40002Error.value = tierErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '促销券后价复算失败')
  } finally {
    promoCalculating.value = false
  }
}

// =========================================================================
// Tab 3: 直播话术手卡即时预检高亮替换器 (API-025 LIVE_SCRIPT)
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
 * 安全分段高亮：纯 Vue 数组切片渲染，零原始 HTML 注入风险
 */
const highlightedScriptSegments = computed<HighlightSegment[]>(() => {
  const source = scriptForm.text
  if (!source) {
    return []
  }
  const terms = scriptReplacements.value
    .map((item) => item.term.trim())
    .filter((t) => t.length > 0)
    .sort((a, b) => b.length - a.length)

  if (terms.length === 0) {
    return [{ text: source, highlighted: false }]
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
      segments.push({ text: source.slice(cursor), highlighted: false })
      break
    }

    if (bestIdx > cursor) {
      segments.push({ text: source.slice(cursor, bestIdx), highlighted: false })
    }
    segments.push({
      text: source.slice(bestIdx, bestIdx + bestTerm.length),
      highlighted: true,
    })
    cursor = bestIdx + bestTerm.length
  }

  return segments
})

async function handleRunLiveScriptScan(dryRun: boolean): Promise<void> {
  if (!scriptForm.text.trim()) {
    ElMessage.warning('请先粘贴待预检的直播话术手卡或详情文案')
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
          ? `预检命中 ${scriptReplacements.value.length} 处违禁/夸大词，请一键替换为合规话术`
          : `正式扫描命中红灯并生成 CHK-011 工单：${scriptTicketNos.value.join('、')}`,
      )
    } else {
      ElMessage.success('直播话术预检通过：未发现广告法极限词、医疗功效或虚假材质风险词')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '直播话术预检失败')
  } finally {
    scriptScanning.value = false
  }
}

function applyAllSafeReplacements(): void {
  if (scriptScanResult.value?.sanitized_text) {
    scriptForm.text = scriptScanResult.value.sanitized_text
    ElMessage.success('已一键替换为后端生成的合规安全话术，建议再次点击预检确认 0 命中')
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
  ElMessage.success('已一键替换为合规安全话术，建议再次点击预检确认 0 命中')
}

// =========================================================================
// Tab 4: 在售链接全维防打假巡店报告 (API-025)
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
      ElMessage.warning(
        `巡店完成：命中 ${res.hit_summary.HIGH} 项红色高压线异常，已直推总经理与合规专员！`,
      )
    } else {
      ElMessage.success(`巡店完成：共扫描 ${res.scanned_cnt} 条，未发现红色高风险异常`)
    }
  } catch (err: unknown) {
    const rateErr = extractPatrolRateLimitError(err)
    if (rateErr) {
      patrolRateLimitError.value = rateErr
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '全维合规巡店执行失败')
  } finally {
    patrolScanning.value = false
  }
}

// =========================================================================
// 顶部 4-KPI 概览数据（1 深炭主卡 + 3 白卡）
// =========================================================================
const frozenSkuCount = computed<number>(
  () => ledgerRows.value.filter((row) => row.price_freeze_flag).length,
)

const highRiskTotal = computed<number>(() => {
  const fromPatrol = patrolReport.value?.hit_summary.HIGH ?? 0
  const fromPromo = promoResult.value?.error_count ?? 0
  const fromScript = scriptReplacements.value.length
  return Math.max(frozenSkuCount.value, fromPatrol) + fromPromo + fromScript
})

const headerSubtitle = computed<string>(
  () =>
    `当前监管 ${ledgerTotal.value || ledgerRows.value.length} 条 SKU 台账，${highRiskTotal.value} 项高风险待处置，直播手卡实时扫描 ${scriptReplacements.value.length} 处违禁词`,
)

function handleQuickShopPatrol(): void {
  activeTab.value = 'shopPatrol'
}

onMounted(() => {
  if (authStore.hasPerm(['ops:price:read', 'ops:price:apply', 'ops:price:approve'])) {
    void fetchPriceLedger()
  }
})

defineExpose({
  activeTab,
})
</script>

<template>
  <div class="aj-page risk-compliance-page" data-testid="risk-compliance-page">
    <!-- 顶部页头 + 分段控件 -->
    <AjPageHeader
      title="店铺合规与风控巡检中心"
      :subtitle="headerSubtitle"
      page-id="PAGE-010"
      badge="6 大红灯高压线"
    >
      <template #actions>
        <AjSegmented
          v-model="activeTab"
          :options="TAB_OPTIONS"
          tone="dark"
          aria-label="风控巡检功能分区"
          data-testid="risk-tabs"
        />
        <el-button
          v-perm="'ops:patrol:scan'"
          type="primary"
          @click="handleQuickShopPatrol"
        >
          全店合规巡检
        </el-button>
      </template>
    </AjPageHeader>

    <!-- 4 卡指标行：唯一 1 张深炭主卡 + 3 张白卡 -->
    <section class="aj-kpi-grid" aria-label="店铺合规风控核心指标">
      <AjKpiCard
        variant="hero"
        label="今日巡检在管 SKU"
        :value="ledgerTotal || ledgerRows.length"
        unit="条"
        delta="6 大红灯防线实时守卫"
        delta-tone="champagne"
        :spark-data="[84, 96, 92, 108, 118, 128]"
        :animate-enter="animateEnter"
        :stagger-index="0"
      />
      <AjKpiCard
        label="6 大红灯拦截"
        :value="highRiskTotal"
        unit="项"
        dot-tone="danger"
        :pulse="highRiskTotal > 0"
        delta="CHK-008 / 011 / 021 / 022"
        :delta-tone="highRiskTotal > 0 ? 'down' : 'up'"
        :spark-data="[4, 3, 5, 2, 3, Math.max(1, highRiskTotal)]"
        spark-color="#E5484D"
        :animate-enter="animateEnter"
        :stagger-index="1"
      />
      <AjKpiCard
        label="红灯冻结 SKU"
        :value="frozenSkuCount"
        unit="款"
        dot-tone="warning"
        delta="含过期福利款自动锁价"
        delta-tone="neutral"
        :spark-data="[2, 3, 2, 4, 3, Math.max(1, frozenSkuCount)]"
        spark-color="#FFB800"
        :animate-enter="animateEnter"
        :stagger-index="2"
      />
      <AjKpiCard
        label="话术预检与巡店提示"
        :value="(patrolReport?.hit_summary.LOW ?? 0) + scriptReplacements.length"
        unit="处"
        dot-tone="info"
        delta="CHK-017 / CHK-019"
        delta-tone="neutral"
        :spark-data="[1, 2, 1, 3, 2, 1]"
        spark-color="#2D5BFF"
        :animate-enter="animateEnter"
        :stagger-index="3"
      />
    </section>

    <!-- ==================== Tab 1: 四级价格台账与福利款报备 ==================== -->
    <section
      v-show="activeTab === 'priceLedger'"
      class="tab-stack"
      data-testid="tab-price-ledger"
    >
      <div class="aj-panel">
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">四级价格台账与福利款特批冻结 (CHK-008 / CHK-020)</h3>
            <span class="aj-section-sub">未授权角色由后端及前端双重物理裁剪敏感成本列</span>
          </div>
          <div class="filter-bar">
            <el-input
              v-model="ledgerFilters.keyword"
              placeholder="按 SPU/SKU 货号或款名检索"
              clearable
              style="width: 230px"
              @keyup.enter="handleLedgerSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-checkbox v-model="ledgerFilters.price_freeze_only" @change="handleLedgerSearch">
              仅看红灯冻结
            </el-checkbox>
            <el-checkbox v-model="ledgerFilters.welfare_only" @change="handleLedgerSearch">
              仅看福利款备案
            </el-checkbox>
            <el-button plain :icon="Search" @click="handleLedgerSearch">查询</el-button>
            <el-button plain :icon="Refresh" @click="fetchPriceLedger">刷新</el-button>
          </div>
        </div>

        <el-alert
          v-if="ledgerError"
          :title="ledgerError"
          type="error"
          show-icon
          style="margin-bottom: 12px"
        />

        <SmartBizTable
          :data="ledgerTableRows"
          :columns="ledgerColumns"
          :loading="loadingLedger"
          :show-mask-notice="true"
          density="compact"
          row-key="sku_id"
          data-testid="price-ledger-table"
        >
          <template #skuInfo="{ row }">
            <AjGarmentCell
              :title="asLedgerRow(row).sku_code"
              :code="asLedgerRow(row).spu_code"
              :subtitle="`${asLedgerRow(row).color_name} / ${asLedgerRow(row).size_code} · v${asLedgerRow(row).version}`"
              compact
            />
          </template>

          <template #tagPrice="{ row }">
            <span class="aj-num">¥{{ asLedgerRow(row).tag_orig_price }}</span>
          </template>

          <template #sellPrice="{ row }">
            <strong class="aj-num">¥{{ asLedgerRow(row).daily_sell_price }}</strong>
          </template>

          <template #floorPrice="{ row }">
            <span class="aj-num floor-price">¥{{ asLedgerRow(row).promo_floor_price }}</span>
          </template>

          <template #welfareCol="{ row }">
            <div v-if="asLedgerRow(row).welfare_registered" class="welfare-cell">
              <StatusBadge
                :status="isWelfareExpiredRow(asLedgerRow(row)) ? 'danger' : 'success'"
                :label="`福利价 ¥${asLedgerRow(row).welfare_price} · ${isWelfareExpiredRow(asLedgerRow(row)) ? '已过期(须恢复原价)' : '有效期内豁免'}`"
              />
              <div v-if="asLedgerRow(row).welfare_valid_until" class="sku-sub aj-num">
                截止：{{ asLedgerRow(row).welfare_valid_until }}
              </div>
            </div>
            <span v-else class="muted">未备案福利款</span>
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
              <span class="aj-pill__dot aj-breathe-dot" />
              <el-icon><Lock /></el-icon>
              <span>红灯冻结 (CHK-008)</span>
            </span>
            <StatusBadge v-else status="success" label="正常在售" />
          </template>

          <template #rowActions="{ row }">
            <div class="row-actions">
              <el-button
                v-perm="['ops:price:apply', 'ops:price:approve']"
                link
                type="primary"
                size="small"
                :icon="Edit"
                :data-testid="`edit-price-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'UPDATE_PRICE')"
              >
                调价
              </el-button>
              <el-button
                v-perm="'ops:price:approve'"
                link
                size="small"
                :data-testid="`register-welfare-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'REGISTER_WELFARE')"
              >
                审批福利款
              </el-button>
              <el-button
                v-if="asLedgerRow(row).price_freeze_flag"
                v-perm="'ops:price:approve'"
                link
                type="success"
                size="small"
                :data-testid="`unfreeze-btn-${asLedgerRow(row).sku_code}`"
                @click="openPriceDrawer(asLedgerRow(row), 'UNFREEZE_AFTER_FIX')"
              >
                复核解冻
              </el-button>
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

      <!-- 价格与主图展示价巡检区 (PATROL_PRICE_LEDGER -> CHK-008 / CHK-020) -->
      <div class="aj-panel" data-testid="price-patrol-panel">
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">线上售卖价 & 主图展示价即时巡检 (CHK-008 / CHK-020)</h3>
            <span class="aj-section-sub">
              未备案低价或过期福利款自动置冻结并派发 CHK-008；氛围图展示价不符触发 CHK-020
            </span>
          </div>
        </div>
        <div class="patrol-inline-form">
          <el-input
            v-model="pricePatrolForm.sku_code"
            placeholder="SKU 编码 (如 SKU-088-CAM-M)"
            style="width: 210px"
            data-testid="price-patrol-sku-input"
          />
          <el-select v-model="pricePatrolForm.channel_code" style="width: 145px">
            <el-option
              v-for="ch in CHANNELS"
              :key="ch.code"
              :label="ch.label"
              :value="ch.code"
            />
          </el-select>
          <el-input
            v-model="pricePatrolForm.online_sell_price"
            placeholder="线上实售价 (元)"
            style="width: 145px"
            data-testid="price-patrol-sell-input"
          />
          <el-input
            v-model="pricePatrolForm.display_price"
            placeholder="主图展示价 OCR (元)"
            style="width: 165px"
            data-testid="price-patrol-display-input"
          />
          <el-button
            v-perm="['ops:price:apply', 'ops:price:approve', 'ops:patrol:scan']"
            type="primary"
            :loading="pricePatrolling"
            data-testid="run-price-patrol-btn"
            @click="handleRunPricePatrol"
          >
            执行价格红灯巡检
          </el-button>
        </div>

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
                <strong class="aj-num">{{ item.sku_code }}</strong>
                <AjChannelChip :channel="item.channel_code" size="sm" />
                <span class="sku-sub aj-num">锚定价 ¥{{ item.expected_anchor_price }}</span>
                <StatusBadge v-if="item.price_freeze_flag" status="danger" label="已冻结新活动" />
                <StatusBadge v-if="item.is_exempt_welfare" status="success" label="有效福利款豁免" />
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
              {{ item.reasons.length > 0 ? item.reasons.join('；') : '价格与展示价均核对无误' }}
            </p>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== Tab 2: 满减叠加券后价实时复算器 ==================== -->
    <section
      v-show="activeTab === 'promoCalc'"
      class="tab-stack"
      data-testid="tab-promo-calc"
    >
      <div v-if="promo40002Error" class="aj-callout aj-callout--danger" data-testid="promo-40002-banner">
        <strong>40002 满减阶梯规则自相矛盾：</strong>{{ promo40002Error }}
      </div>

      <div class="aj-grid-main-aside">
        <div class="aj-panel">
          <div class="aj-section-head">
            <div>
              <h3 class="aj-section-title">大促满减叠加券后价实时 Decimal 复算器 (CHK-022)</h3>
              <span class="aj-section-sub">纯高精度 Decimal 扣减校验，支持阶梯/每满减/平行凑单及活动结束 +15min 到期巡检</span>
            </div>
            <AjChannelChip :channel="promoForm.channel_code" />
          </div>

          <el-form label-position="top">
            <div class="form-row-3">
              <el-form-item label="活动编号">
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
              <el-form-item label="参与活动 SKU 编码" required>
                <el-input
                  v-model="promoForm.sku_code"
                  placeholder="如 SKU-088-CAM-M"
                  data-testid="promo-sku-input"
                />
              </el-form-item>
            </div>

            <div class="form-row-3">
              <el-form-item label="活动标价 (元)">
                <el-input v-model="promoForm.activity_price" data-testid="promo-activity-price" />
              </el-form-item>
              <el-form-item label="页面宣传券后到手价 (元)" required>
                <el-input
                  v-model="promoForm.page_claimed_final_price"
                  data-testid="promo-claimed-price"
                />
              </el-form-item>
              <el-form-item label="满减计算模式">
                <el-select v-model="promoForm.full_reduce_mode" style="width: 100%">
                  <el-option label="阶梯满减 (TIERED)" value="TIERED" />
                  <el-option label="每满 X 减 Y (EVERY_STEP)" value="EVERY_STEP" />
                  <el-option label="凑单平行满减 (PROPORTIONAL_POOL)" value="PROPORTIONAL_POOL" />
                  <el-option label="无满减 (NONE)" value="NONE" />
                </el-select>
              </el-form-item>
            </div>

            <div v-if="isStepOrPoolMode" class="form-row-2">
              <el-form-item label="满减门槛 X (元)">
                <el-input v-model="promoForm.step_threshold" />
              </el-form-item>
              <el-form-item label="满减扣减 Y (元)">
                <el-input v-model="promoForm.step_reduce_amt" />
              </el-form-item>
            </div>

            <div v-if="promoForm.full_reduce_mode === 'TIERED'" class="tiers-box">
              <div class="tiers-header">
                <strong>阶梯满减档位配置（严格递增，防矛盾 40002）</strong>
                <el-button size="small" plain :icon="Plus" @click="addPromoTier">
                  新增阶梯档位
                </el-button>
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
              <el-form-item label="店铺优惠券门槛 (元)">
                <el-input v-model="promoForm.coupon_min_spend" placeholder="可选，如 1000" />
              </el-form-item>
              <el-form-item label="优惠券面额 (元)">
                <el-input v-model="promoForm.coupon_discount_amt" placeholder="可选，如 50" />
              </el-form-item>
              <el-form-item label="官方立减金额 (元)">
                <el-input v-model="promoForm.instant_discount_amt" />
              </el-form-item>
            </div>

            <div class="form-row-2">
              <el-form-item label="活动结束时间 (ISO-8601 +08:00，超时+15min 仍在线触发 CHK-022)">
                <el-input
                  v-model="promoForm.activity_end_at"
                  placeholder="如 2026-12-25T00:00:00+08:00"
                />
              </el-form-item>
              <el-form-item label="线上活动氛围横幅状态">
                <el-switch
                  v-model="promoForm.banner_still_online"
                  active-text="活动横幅仍在线"
                  inactive-text="已下线"
                  data-testid="promo-banner-online-switch"
                />
              </el-form-item>
            </div>

            <div class="calc-actions">
              <el-button
                v-perm="'ops:promo:recalc'"
                plain
                :loading="promoCalculating"
                data-testid="promo-dryrun-btn"
                @click="handleRunPromoCalc(true)"
              >
                实时试算预览 (dry_run)
              </el-button>
              <el-button
                v-perm="'ops:promo:recalc'"
                type="primary"
                :loading="promoCalculating"
                data-testid="promo-formal-patrol-btn"
                @click="handleRunPromoCalc(false)"
              >
                提交正式复算与到期巡检 (CHK-022)
              </el-button>
            </div>
          </el-form>
        </div>

        <!-- 右侧复算账单结果面板 -->
        <aside class="aj-panel promo-result-aside">
          <div class="aj-section-head">
            <h3 class="aj-section-title">实付折算核验回执</h3>
            <StatusBadge
              v-if="promoResult"
              :status="promoResult.error_count > 0 ? 'danger' : 'success'"
              :label="promoResult.error_count > 0 ? `命中 ${promoResult.error_count} 项异常` : '未破底价 · 一致'"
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
                <strong class="aj-num">{{ item.sku_code }} ({{ item.spu_code }})</strong>
                <StatusBadge
                  v-if="item.red_ticket_no"
                  status="danger"
                  :label="`CHK-022 · ${item.red_ticket_no}`"
                  :pulse="true"
                  data-testid="chk022-ticket-badge"
                />
              </div>

              <div v-if="item.formula_desc" class="sku-sub aj-num">
                复算公式：{{ item.formula_desc }}
              </div>

              <div class="receipt-rows aj-num">
                <div class="receipt-row">
                  <span>活动标价</span>
                  <span>¥ {{ item.activity_price }}</span>
                </div>
                <div class="receipt-row">
                  <span>− 跨店/阶梯满减</span>
                  <span>− ¥ {{ item.full_reduce_amt }}</span>
                </div>
                <div class="receipt-row">
                  <span>− 店铺券 & 立减</span>
                  <span>− ¥ {{ item.coupon_discount_amt }} / ¥ {{ item.instant_discount_amt }}</span>
                </div>
                <div class="receipt-row receipt-row--total">
                  <span>= 系统复算券后价</span>
                  <strong data-testid="promo-system-price">¥{{ item.system_calc_price }}</strong>
                </div>
                <div class="receipt-row">
                  <span>页面宣传到手价</span>
                  <strong>¥{{ item.claimed_price }}</strong>
                </div>
                <div class="receipt-row">
                  <span>价差 (宣传 − 复算)</span>
                  <strong
                    :class="item.diff_amt !== '0.00' ? 'text-danger' : 'text-ok'"
                    data-testid="promo-diff-amt"
                  >
                    {{ item.diff_amt }}
                  </strong>
                </div>
              </div>

              <div class="promo-flags-row">
                <StatusBadge
                  v-if="item.below_floor"
                  status="danger"
                  :label="`跌破保护底价 (¥${item.protection_floor_price})`"
                />
                <StatusBadge
                  v-else
                  status="success"
                  :label="`≥ 大促底价 ¥${item.protection_floor_price} · 未破价`"
                />
                <StatusBadge
                  v-if="item.is_expired_online"
                  status="danger"
                  label="活动结束超 15min 仍在线"
                  data-testid="promo-expired-badge"
                />
              </div>

              <ul v-if="item.error_reasons.length > 0" class="reason-list">
                <li v-for="(reason, i) in item.error_reasons" :key="i">{{ reason }}</li>
              </ul>
            </div>
          </div>
          <div v-else class="empty-receipt">
            输入 SKU 与活动规则后点击「实时试算预览」或「提交正式复算」，系统将按纯 Decimal 展示券后价明细与底价比对结论。
          </div>
        </aside>
      </div>
    </section>

    <!-- ==================== Tab 3: 直播话术手卡即时预检高亮替换器 ==================== -->
    <section
      v-show="activeTab === 'liveScript'"
      class="aj-panel tab-stack"
      data-testid="tab-live-script"
    >
      <div class="aj-section-head">
        <div class="script-title-group">
          <h3 class="aj-section-title">AI 预检 · 直播间话术手卡实时扫描 (CHK-011)</h3>
          <StatusBadge
            status="violet"
            :label="scriptReplacements.length > 0 ? `AI 预检 · ${scriptReplacements.length} 处违禁词` : 'AI 预检'"
          />
          <AjChannelChip :channel="scriptForm.channel_code" size="sm" />
        </div>

        <div class="script-toolbar">
          <el-input
            v-model="scriptForm.spu_code"
            placeholder="关联 SPU 货号（选填）"
            style="width: 210px"
          />
          <el-select v-model="scriptForm.channel_code" style="width: 145px">
            <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
          </el-select>
          <el-button
            v-perm="'ops:patrol:scan'"
            plain
            :icon="DocumentChecked"
            :loading="scriptScanning"
            data-testid="script-dryrun-scan-btn"
            @click="handleRunLiveScriptScan(true)"
          >
            即时 AI 预检高亮 (dry_run)
          </el-button>
          <el-button
            v-perm="'ops:patrol:scan'"
            type="primary"
            :loading="scriptScanning"
            data-testid="script-formal-scan-btn"
            @click="handleRunLiveScriptScan(false)"
          >
            正式扫描入库 (CHK-011)
          </el-button>
        </div>
      </div>

      <el-input
        v-model="scriptForm.text"
        type="textarea"
        :rows="5"
        placeholder="粘贴晚场直播主播手卡话术或详情页宣传文案，系统自动标红广告法极限词、医疗功效诱导词与虚假材质表述..."
        data-testid="live-script-input"
      />

      <div class="script-foot-meta">
        <span class="sku-sub aj-num">
          已录入 {{ scriptForm.text.length }} 字 · 命中 {{ scriptReplacements.length }} 处红线词
        </span>
      </div>

      <div
        v-if="scriptScanResult"
        class="script-result-box"
        data-testid="live-script-result-panel"
      >
        <div class="result-top">
          <div class="result-title-group">
            <strong>AI 预检风险高亮预览</strong>
            <StatusBadge
              :status="scriptReplacements.length > 0 ? 'danger' : 'success'"
              :label="scriptReplacements.length > 0 ? `命中 ${scriptReplacements.length} 处高风险违禁词` : '0 违禁词 · 通过'"
              :pulse="scriptReplacements.length > 0"
            />
            <StatusBadge
              v-for="tno in scriptTicketNos"
              :key="tno"
              status="danger"
              :label="`CHK-011 · ${tno}`"
              data-testid="chk011-ticket-badge"
            />
          </div>
          <el-button
            v-if="scriptReplacements.length > 0"
            type="primary"
            size="small"
            :icon="CircleCheck"
            data-testid="apply-safe-script-btn"
            @click="applyAllSafeReplacements"
          >
            一键替换为合规话术
          </el-button>
        </div>

        <!-- 纯 Vue Token 数组切片高亮，零原始 HTML 拼接 -->
        <div class="highlight-preview" data-testid="script-highlight-preview">
          <template v-for="(seg, idx) in highlightedScriptSegments" :key="idx">
            <mark v-if="seg.highlighted" class="risk-mark" data-testid="script-risk-mark">{{ seg.text }}</mark>
            <span v-else>{{ seg.text }}</span>
          </template>
        </div>

        <div v-if="scriptReplacements.length > 0" class="matches-table">
          <div
            v-for="(m, idx) in scriptReplacements"
            :key="`${m.term}-${idx}`"
            class="match-row"
          >
            <span class="aj-pill aj-pill--danger">
              <span class="aj-pill__dot" />
              <span>{{ m.term }}</span>
            </span>
            <span class="match-arrow">→</span>
            <span class="aj-pill aj-pill--success">
              <span class="aj-pill__dot" />
              <span>{{ m.replacement || '删除该违禁词' }}</span>
            </span>
            <span class="match-cat">{{ m.guidance }}</span>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== Tab 4: 在售链接全维防打假巡店报告 ==================== -->
    <section
      v-show="activeTab === 'shopPatrol'"
      class="tab-stack"
      data-testid="tab-shop-patrol"
    >
      <div
        v-if="patrolRateLimitError"
        class="aj-callout aj-callout--warning rate-limit-banner"
        data-testid="patrol-42901-banner"
      >
        <el-icon><WarningFilled /></el-icon>
        <div>
          <strong>42901 全店巡检冷却保护：{{ patrolRateLimitError.message }}</strong>
          <div>
            全店无范围扫描每 5 分钟限触发 1 次（剩余冷却约 {{ patrolRateLimitError.cooldown_sec }} 秒）；输入指定 SPU 货号可立即定向扫描不受限！
          </div>
        </div>
      </div>

      <div class="aj-panel patrol-controls-card">
        <div class="aj-section-head">
          <h3 class="aj-section-title">在售链接全维防打假巡店扫描 (CHK-018 / 019 / 021 / 011)</h3>
          <StatusBadge status="violet" label="AI 预检 + 人工复核" />
        </div>

        <div class="scope-row">
          <span class="scope-label">巡检维度：</span>
          <el-checkbox-group v-model="patrolForm.scan_scopes">
            <el-checkbox
              v-for="opt in SCAN_SCOPE_OPTIONS"
              :key="opt.code"
              :value="opt.code"
            >
              {{ opt.label }} ({{ opt.badge }})
            </el-checkbox>
          </el-checkbox-group>
        </div>

        <div class="patrol-inline-form">
          <el-input
            v-model="patrolForm.spu_codes_text"
            placeholder="指定 SPU 货号（留空则全店巡检，受 5 分钟 42901 频控保护）"
            style="width: 380px"
            data-testid="patrol-spus-input"
          />
          <el-select
            v-model="patrolForm.channel_code"
            placeholder="全部渠道"
            clearable
            style="width: 150px"
          >
            <el-option
              v-for="ch in CHANNELS"
              :key="ch.code"
              :label="ch.label"
              :value="ch.code"
            />
          </el-select>
          <el-button
            v-perm="'ops:patrol:scan'"
            type="primary"
            :loading="patrolScanning"
            data-testid="run-shop-patrol-btn"
            @click="handleRunShopPatrol"
          >
            立即执行全维防打假巡店
          </el-button>
        </div>
      </div>

      <div v-if="patrolReport" class="aj-panel patrol-report-box" data-testid="shop-patrol-report">
        <div class="hit-kpi-grid">
          <div class="hit-stat">
            <span class="sku-sub">本次扫描条目</span>
            <strong class="hit-stat-val aj-num">{{ patrolReport.scanned_cnt }}</strong>
          </div>
          <div class="hit-stat hit-stat--high">
            <span class="sku-sub">红灯高风险 (HIGH)</span>
            <strong class="hit-stat-val aj-num" data-testid="patrol-high-count">{{ patrolReport.hit_summary.HIGH }}</strong>
          </div>
          <div class="hit-stat hit-stat--medium">
            <span class="sku-sub">黄灯中风险 (MEDIUM)</span>
            <strong class="hit-stat-val aj-num">{{ patrolReport.hit_summary.MEDIUM }}</strong>
          </div>
          <div class="hit-stat hit-stat--low">
            <span class="sku-sub">蓝灯提示 (LOW · CHK-019)</span>
            <strong class="hit-stat-val aj-num" data-testid="patrol-low-count">{{ patrolReport.hit_summary.LOW }}</strong>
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
                  :label="`${hit.severity_level} · ${hit.rule_code}`"
                  :pulse="hit.severity_level === 'HIGH'"
                />
                <strong class="aj-num">{{ hit.spu_code || '直播间/店铺全局' }}</strong>
                <AjChannelChip v-if="hit.channel_code" :channel="hit.channel_code" size="sm" />
              </div>
              <StatusBadge v-if="hit.ticket_no" status="warning" :label="`工单 ${hit.ticket_no}`" />
            </div>
            <div class="finding-summary">{{ hit.evidence_snippet }}</div>
            <p class="finding-body">整改建议：{{ hit.suggested_fix }}</p>
          </div>
        </div>
      </div>
    </section>

    <!-- ==================== Tab 5: 首页海报死链与货号匹配巡检 (REQ-026 / CHK-017) ==================== -->
    <section
      v-if="activeTab === 'bannerPatrol'"
      class="aj-panel"
      data-testid="tab-banner-patrol"
    >
      <BannerLinkPatrolPanel />
    </section>

    <!-- 四级价格编辑 / 福利款审批 / 复核解冻抽屉 -->
    <el-drawer
      v-model="priceDrawerVisible"
      :title="`价格台账维护：${priceForm.sku_code} (${priceForm.action})`"
      size="520px"
      data-testid="price-ledger-drawer"
    >
      <div
        v-if="welfare40305Error"
        class="aj-callout aj-callout--danger"
        style="margin-bottom: 12px"
        data-testid="welfare-40305-banner"
      >
        <strong>40305 福利款审批拦截：</strong>{{ welfare40305Error }}
      </div>
      <el-alert
        v-if="priceActionError"
        :title="priceActionError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-form label-position="top">
        <el-form-item label="目标 SKU 与版本">
          <el-input
            :model-value="`${priceForm.sku_code} (${priceForm.spu_code}) · v${priceForm.version}`"
            disabled
          />
        </el-form-item>

        <template v-if="priceForm.action === 'UPDATE_PRICE'">
          <div class="form-row-2">
            <el-form-item label="吊牌原价 (元)">
              <el-input v-model="priceForm.tag_orig_price" @input="priceDirty = true" />
            </el-form-item>
            <el-form-item label="核准日常售卖价 (元)">
              <el-input v-model="priceForm.daily_sell_price" @input="priceDirty = true" />
            </el-form-item>
          </div>
          <el-form-item label="大促保护底价 (元)">
            <el-input v-model="priceForm.promo_floor_price" @input="priceDirty = true" />
          </el-form-item>
        </template>

        <template v-else-if="priceForm.action === 'REGISTER_WELFARE'">
          <el-form-item label="福利款特批价 (元，须低于日常售卖价)" required>
            <el-input v-model="priceForm.welfare_price" @input="priceDirty = true" />
          </el-form-item>
          <el-form-item label="有效截止时间 (到期 1 分钟未恢复即触 CHK-008 红灯)" required>
            <el-input
              v-model="priceForm.welfare_valid_until"
              placeholder="2026-12-26T23:59:59+08:00"
              @input="priceDirty = true"
            />
          </el-form-item>
        </template>

        <template v-else-if="priceForm.action === 'UNFREEZE_AFTER_FIX'">
          <el-alert
            type="warning"
            show-icon
            :closable="false"
            title="仅运营主管 / 总经理复核确认线上价格已恢复核准台账后可执行解冻，操作永久记入防篡改审计日志。"
            style="margin-bottom: 12px"
          />
        </template>

        <el-form-item label="复核 / 福利款审批说明">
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
.tab-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.filter-bar,
.patrol-inline-form,
.script-toolbar,
.script-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.sku-sub {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.floor-price {
  color: var(--aj-sun-ink);
  font-weight: 600;
}

.welfare-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.muted {
  color: var(--aj-ink-3);
  font-size: 12.5px;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pager-bar {
  margin-top: 12px;
  display: flex;
  justify-content: flex-end;
}

.aj-callout {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  font-size: 13px;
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

.rate-limit-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.tiers-box {
  padding: 12px 14px;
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
  font-size: 13px;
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
  gap: 10px;
}

.promo-result-aside {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.promo-result-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.promo-sku-card {
  padding: 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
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
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 13px;
}

.receipt-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  color: var(--aj-ink-2);
}

.receipt-row--total {
  padding-top: 6px;
  border-top: 1px solid var(--aj-line);
  color: var(--aj-ink);
  font-size: 15px;
}

.text-danger {
  color: var(--aj-risk-high-ink);
}

.text-ok {
  color: var(--aj-emerald-ink);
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
  font-size: 12.5px;
}

.empty-receipt {
  padding: 28px 16px;
  text-align: center;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-3);
  font-size: 13px;
  line-height: 1.6;
}

.script-foot-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.script-result-box {
  padding: 16px;
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.result-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.highlight-preview {
  padding: 14px 16px;
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  border-radius: var(--aj-r-md);
  line-height: 1.9;
  font-size: 14px;
  color: var(--aj-ink);
  white-space: pre-wrap;
}

.risk-mark {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
  border: 1px solid rgba(229, 72, 77, 0.35);
  padding: 1px 6px;
  border-radius: var(--aj-r-sm);
  font-weight: 600;
}

.matches-table {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.match-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.match-arrow {
  color: var(--aj-ink-3);
}

.match-cat {
  color: var(--aj-ink-2);
  font-size: 12.5px;
}

.patrol-controls-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.scope-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.scope-label {
  font-weight: 600;
  font-size: 13px;
  color: var(--aj-ink);
}

.patrol-report-box {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hit-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.hit-stat {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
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
  font-size: 26px;
  font-weight: 600;
  color: var(--aj-ink);
  line-height: 1.1;
}

.findings-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.finding-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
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

.finding-summary {
  margin-top: 6px;
  font-weight: 600;
  font-size: 13px;
  color: var(--aj-ink);
}

.finding-body {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: var(--aj-ink-2);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}

@media (max-width: 960px) {
  .form-row-3,
  .hit-kpi-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
