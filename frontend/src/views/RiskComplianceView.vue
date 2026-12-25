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
import BannerLinkPatrolPanel from '@/components/BannerLinkPatrolPanel.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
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

const authStore = useAuthStore()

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

const activeTab = ref<'priceLedger' | 'promoCalc' | 'liveScript' | 'shopPatrol' | 'bannerPatrol'>(
  'priceLedger',
)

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
  { prop: 'sku_code', label: 'SKU / 货号与规格', width: 210, fixed: 'left', slotName: 'skuInfo' },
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
  { prop: 'price_freeze_flag', label: '风控冻结态', width: 145, align: 'center', slotName: 'freezeCol' },
  { prop: 'actions', label: '台账操作', width: 235, fixed: 'right', slotName: 'rowActions' },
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
 * 安全分段高亮：纯 Vue 数组切片渲染，0 v-html XSS 风险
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

function severityTagType(sev: string): 'danger' | 'warning' | 'primary' | 'info' {
  if (sev === 'HIGH') {
    return 'danger'
  }
  if (sev === 'MEDIUM') {
    return 'warning'
  }
  if (sev === 'LOW') {
    return 'primary'
  }
  return 'info'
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
  <div class="risk-compliance-page" data-testid="risk-compliance-page">
    <!-- 顶部横幅 -->
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-010</span>
          <span class="redline-badge">
            6 大红色高压线 (CHK-008/011/018/020/021/022) + 尺码表蓝灯 (CHK-019)
          </span>
        </div>
        <h2 class="page-title">店铺合规巡检与价格 / 促销 / 直播话术风控中心</h2>
        <p class="page-subtitle">
          一站式管控四级价格台账与福利款特批冻结、跨店满减叠加券后价实时纯 Decimal 复算与过期巡检、直播话术手卡违禁词高亮替换及全店防打假巡检。
        </p>
      </div>
    </section>

    <!-- 四大功能分区 Tab -->
    <el-tabs v-model="activeTab" type="border-card" class="risk-tabs" data-testid="risk-tabs">
      <!-- ==================== Tab 1: 四级价格台账与福利款报备 ==================== -->
      <el-tab-pane label="1. 四级价格台账与福利款报备 (CHK-008/020)" name="priceLedger">
        <div class="tab-content" data-testid="tab-price-ledger">
          <div class="filter-bar">
            <el-input
              v-model="ledgerFilters.keyword"
              placeholder="按 SPU/SKU 货号或款名检索"
              clearable
              style="width: 240px"
              @keyup.enter="handleLedgerSearch"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-checkbox v-model="ledgerFilters.price_freeze_only" @change="handleLedgerSearch">
              仅看红灯冻结 SKU
            </el-checkbox>
            <el-checkbox v-model="ledgerFilters.welfare_only" @change="handleLedgerSearch">
              仅看福利款备案
            </el-checkbox>
            <el-button type="primary" plain :icon="Search" @click="handleLedgerSearch">
              查询
            </el-button>
            <el-button plain :icon="Refresh" @click="fetchPriceLedger">刷新</el-button>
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
            row-key="sku_id"
            data-testid="price-ledger-table"
          >
            <template #skuInfo="{ row }">
              <div class="sku-cell">
                <strong>{{ asLedgerRow(row).sku_code }}</strong>
                <div class="sku-sub">
                  {{ asLedgerRow(row).spu_code }} · {{ asLedgerRow(row).color_name }} /
                  {{ asLedgerRow(row).size_code }} · v{{ asLedgerRow(row).version }}
                </div>
              </div>
            </template>

            <template #tagPrice="{ row }">
              <span class="mono-num">¥{{ asLedgerRow(row).tag_orig_price }}</span>
            </template>

            <template #sellPrice="{ row }">
              <strong class="mono-num">¥{{ asLedgerRow(row).daily_sell_price }}</strong>
            </template>

            <template #floorPrice="{ row }">
              <span class="mono-num floor-price">¥{{ asLedgerRow(row).promo_floor_price }}</span>
            </template>

            <template #welfareCol="{ row }">
              <div v-if="asLedgerRow(row).welfare_registered" class="welfare-cell">
                <el-tag
                  :type="isWelfareExpiredRow(asLedgerRow(row)) ? 'danger' : 'success'"
                  size="small"
                  effect="dark"
                >
                  福利价 ¥{{ asLedgerRow(row).welfare_price }} ·
                  {{ isWelfareExpiredRow(asLedgerRow(row)) ? '已过期(须恢复原价)' : '有效期内豁免' }}
                </el-tag>
                <div v-if="asLedgerRow(row).welfare_valid_until" class="sku-sub">
                  截止：{{ asLedgerRow(row).welfare_valid_until }}
                </div>
              </div>
              <span v-else class="muted">未备案福利款</span>
            </template>

            <template #costPrice="{ row }">
              <span class="mono-num">
                {{ asLedgerRow(row).unit_cost_price ? `¥${asLedgerRow(row).unit_cost_price}` : '—' }}
              </span>
            </template>

            <template #freezeCol="{ row }">
              <el-tag
                v-if="asLedgerRow(row).price_freeze_flag"
                type="danger"
                effect="dark"
                size="small"
                :data-testid="`freeze-badge-${asLedgerRow(row).sku_code}`"
              >
                <el-icon><Lock /></el-icon> 红灯冻结 (CHK-008)
              </el-tag>
              <el-tag v-else type="success" size="small" effect="plain">正常在售</el-tag>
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
                  type="warning"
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

          <!-- 价格与主图展示价巡检区 (PATROL_PRICE_LEDGER -> CHK-008 / CHK-020) -->
          <div class="sub-panel" data-testid="price-patrol-panel">
            <div class="sub-panel-header">
              <strong>线上售卖价 & 主图展示价即时巡检 (CHK-008 / CHK-020)</strong>
              <span class="sub-hint">
                未备案低价或过期福利款自动置 price_freeze_flag=TRUE 并触发 CHK-008；氛围图展示价不符触发 CHK-020
              </span>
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
                type="danger"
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
                    <strong>{{ item.sku_code }} ({{ item.channel_code }})</strong>
                    <span class="sku-sub">锚定价 ¥{{ item.expected_anchor_price }}</span>
                    <el-tag v-if="item.price_freeze_flag" type="danger" effect="dark" size="small">
                      已冻结新活动
                    </el-tag>
                    <el-tag v-if="item.is_exempt_welfare" type="success" size="small">
                      有效福利款豁免
                    </el-tag>
                  </div>
                  <div class="ticket-chips">
                    <el-tag
                      v-for="tno in item.ticket_nos"
                      :key="tno"
                      type="danger"
                      effect="dark"
                      size="small"
                    >
                      {{ tno }}
                    </el-tag>
                  </div>
                </div>
                <p class="finding-body">
                  {{ item.reasons.length > 0 ? item.reasons.join('；') : '价格与展示价均核对无误' }}
                </p>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 2: 满减叠加券后价实时复算器 ==================== -->
      <el-tab-pane label="2. 满减券后价实时复算与到期巡检 (CHK-022)" name="promoCalc">
        <div class="tab-content" data-testid="tab-promo-calc">
          <div v-if="promo40002Error" class="error-banner-red" data-testid="promo-40002-banner">
            <strong>40002 满减阶梯规则自相矛盾：</strong>{{ promo40002Error }}
          </div>

          <div class="calc-grid">
            <el-form label-position="top" class="calc-form-card">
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
                  <el-input v-model="tier.threshold" placeholder="满门槛 (元)" style="width: 160px" />
                  <span>减</span>
                  <el-input v-model="tier.reduce_amt" placeholder="减金额 (元)" style="width: 160px" />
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
                  type="primary"
                  :loading="promoCalculating"
                  data-testid="promo-dryrun-btn"
                  @click="handleRunPromoCalc(true)"
                >
                  实时试算预览 (dry_run)
                </el-button>
                <el-button
                  v-perm="'ops:promo:recalc'"
                  type="danger"
                  :loading="promoCalculating"
                  data-testid="promo-formal-patrol-btn"
                  @click="handleRunPromoCalc(false)"
                >
                  提交正式复算与到期巡检 (CHK-022)
                </el-button>
              </div>
            </el-form>

            <!-- 复算结果卡片 -->
            <div v-if="promoResult" class="promo-result-panel" data-testid="promo-calc-results">
              <div class="result-top">
                <strong>复算结果 ({{ promoResult.dry_run ? '预览模式' : '正式巡检落库' }})</strong>
                <el-tag :type="promoResult.error_count > 0 ? 'danger' : 'success'" effect="dark">
                  {{ promoResult.error_count > 0 ? `命中 ${promoResult.error_count} 项异常` : '全部合规' }}
                </el-tag>
              </div>

              <div
                v-for="item in promoResult.calc_results"
                :key="item.sku_code"
                class="promo-sku-card"
                :class="item.is_error ? 'promo-sku-card--error' : 'promo-sku-card--ok'"
                :data-testid="`promo-result-${item.sku_code}`"
              >
                <div class="promo-sku-head">
                  <strong>{{ item.sku_code }} ({{ item.spu_code }})</strong>
                  <el-tag
                    v-if="item.red_ticket_no"
                    type="danger"
                    effect="dark"
                    size="small"
                    data-testid="chk022-ticket-badge"
                  >
                    CHK-022 · {{ item.red_ticket_no }}
                  </el-tag>
                </div>

                <div v-if="item.formula_desc" class="sku-sub" style="margin-top: 4px">
                  复算公式：{{ item.formula_desc }}
                </div>

                <div class="promo-metrics-row">
                  <div class="metric-box">
                    <span class="metric-label">系统复算券后价</span>
                    <strong class="metric-val" data-testid="promo-system-price">
                      ¥{{ item.system_calc_price }}
                    </strong>
                  </div>
                  <div class="metric-box">
                    <span class="metric-label">页面宣传到手价</span>
                    <strong class="metric-val">¥{{ item.claimed_price }}</strong>
                  </div>
                  <div class="metric-box">
                    <span class="metric-label">价差 (宣传 - 复算)</span>
                    <strong
                      class="metric-val"
                      :class="item.diff_amt !== '0.00' ? 'text-danger' : 'text-ok'"
                      data-testid="promo-diff-amt"
                    >
                      {{ item.diff_amt }}
                    </strong>
                  </div>
                </div>

                <div class="promo-flags-row">
                  <el-tag v-if="item.below_floor" type="danger" size="small">
                    跌破保护底价 (¥{{ item.protection_floor_price }})
                  </el-tag>
                  <el-tag
                    v-if="item.is_expired_online"
                    type="danger"
                    effect="dark"
                    size="small"
                    data-testid="promo-expired-badge"
                  >
                    活动结束超 15min 仍在线
                  </el-tag>
                </div>

                <ul v-if="item.error_reasons.length > 0" class="reason-list">
                  <li v-for="(reason, i) in item.error_reasons" :key="i">{{ reason }}</li>
                </ul>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 3: 直播话术手卡即时预检高亮替换器 ==================== -->
      <el-tab-pane label="3. 直播话术手卡预检高亮替换 (CHK-011)" name="liveScript">
        <div class="tab-content" data-testid="tab-live-script">
          <div class="script-toolbar">
            <el-input
              v-model="scriptForm.spu_code"
              placeholder="关联 SPU 货号（选填，如 SPU-2026AW-088）"
              style="width: 240px"
            />
            <el-select v-model="scriptForm.channel_code" style="width: 150px">
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
            <el-button
              v-perm="'ops:patrol:scan'"
              type="primary"
              :icon="DocumentChecked"
              :loading="scriptScanning"
              data-testid="script-dryrun-scan-btn"
              @click="handleRunLiveScriptScan(true)"
            >
              即时 AI 预检高亮 (dry_run)
            </el-button>
            <el-button
              v-perm="'ops:patrol:scan'"
              type="danger"
              :loading="scriptScanning"
              data-testid="script-formal-scan-btn"
              @click="handleRunLiveScriptScan(false)"
            >
              正式扫描入库 (CHK-011)
            </el-button>
          </div>

          <el-input
            v-model="scriptForm.text"
            type="textarea"
            :rows="5"
            placeholder="粘贴晚场直播主播手卡话术或详情页宣传文案，系统自动标红广告法极限词、医疗功效诱导词与虚假材质表述..."
            data-testid="live-script-input"
          />

          <div
            v-if="scriptScanResult"
            class="script-result-box"
            data-testid="live-script-result-panel"
          >
            <div class="result-top">
              <div class="result-title-group">
                <strong>AI 话术风险高亮预览</strong>
                <el-tag
                  :type="scriptReplacements.length > 0 ? 'danger' : 'success'"
                  effect="dark"
                  size="small"
                >
                  {{
                    scriptReplacements.length > 0
                      ? `命中 ${scriptReplacements.length} 处高风险违禁词`
                      : '0 违禁词 · 通过'
                  }}
                </el-tag>
                <el-tag
                  v-for="tno in scriptTicketNos"
                  :key="tno"
                  type="danger"
                  effect="dark"
                  size="small"
                  data-testid="chk011-ticket-badge"
                >
                  CHK-011 · {{ tno }}
                </el-tag>
              </div>
              <el-button
                v-if="scriptReplacements.length > 0"
                type="success"
                size="small"
                :icon="CircleCheck"
                data-testid="apply-safe-script-btn"
                @click="applyAllSafeReplacements"
              >
                一键替换为合规话术
              </el-button>
            </div>

            <div class="highlight-preview" data-testid="script-highlight-preview">
              <template v-for="(seg, idx) in highlightedScriptSegments" :key="idx">
                <mark v-if="seg.highlighted" class="risk-mark" data-testid="script-risk-mark">
                  {{ seg.text }}
                </mark>
                <span v-else>{{ seg.text }}</span>
              </template>
            </div>

            <div v-if="scriptReplacements.length > 0" class="matches-table">
              <div
                v-for="(m, idx) in scriptReplacements"
                :key="`${m.term}-${idx}`"
                class="match-row"
              >
                <el-tag type="danger" effect="dark" size="small">{{ m.term }}</el-tag>
                <span class="match-arrow">→</span>
                <el-tag type="success" size="small">
                  {{ m.replacement || '删除该违禁词' }}
                </el-tag>
                <span class="match-cat">{{ m.guidance }}</span>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>

      <!-- ==================== Tab 4: 在售链接全维防打假巡店报告 ==================== -->
      <el-tab-pane label="4. 在售链接全维防打假巡店报告 (CHK-018/019/021/011)" name="shopPatrol">
        <div class="tab-content" data-testid="tab-shop-patrol">
          <div
            v-if="patrolRateLimitError"
            class="rate-limit-banner"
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

          <div class="patrol-controls-card">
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
                type="danger"
                :loading="patrolScanning"
                data-testid="run-shop-patrol-btn"
                @click="handleRunShopPatrol"
              >
                立即执行全维防打假巡店
              </el-button>
            </div>
          </div>

          <div v-if="patrolReport" class="patrol-report-box" data-testid="shop-patrol-report">
            <div class="hit-kpi-grid">
              <div class="hit-kpi-card">
                <span class="kpi-label">本次扫描条目</span>
                <strong class="kpi-num">{{ patrolReport.scanned_cnt }}</strong>
              </div>
              <div class="hit-kpi-card hit-kpi-card--high">
                <span class="kpi-label">红灯高风险 (HIGH)</span>
                <strong class="kpi-num" data-testid="patrol-high-count">
                  {{ patrolReport.hit_summary.HIGH }}
                </strong>
              </div>
              <div class="hit-kpi-card hit-kpi-card--medium">
                <span class="kpi-label">黄灯中风险 (MEDIUM)</span>
                <strong class="kpi-num">{{ patrolReport.hit_summary.MEDIUM }}</strong>
              </div>
              <div class="hit-kpi-card hit-kpi-card--low">
                <span class="kpi-label">蓝灯提示 (LOW · CHK-019)</span>
                <strong class="kpi-num" data-testid="patrol-low-count">
                  {{ patrolReport.hit_summary.LOW }}
                </strong>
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
                    <el-tag :type="severityTagType(hit.severity_level)" effect="dark" size="small">
                      {{ hit.severity_level }} · {{ hit.rule_code }}
                    </el-tag>
                    <strong>{{ hit.spu_code || '直播间/店铺全局' }}</strong>
                    <span v-if="hit.channel_code" class="sku-sub">{{ hit.channel_code }}</span>
                  </div>
                  <el-tag v-if="hit.ticket_no" type="warning" effect="dark" size="small">
                    工单 {{ hit.ticket_no }}
                  </el-tag>
                </div>
                <div class="finding-summary">{{ hit.evidence_snippet }}</div>
                <p class="finding-body">整改建议：{{ hit.suggested_fix }}</p>
              </div>
            </div>
          </div>
        </div>
      </el-tab-pane>
      <!-- ==================== Tab 5: 首页海报死链与货号匹配巡检 (REQ-026 / CHK-017) ==================== -->
      <el-tab-pane
        label="5. 首页海报死链与货号匹配巡检 (CHK-017)"
        name="bannerPatrol"
        lazy
      >
        <div class="tab-content" data-testid="tab-banner-patrol">
          <BannerLinkPatrolPanel />
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 四级价格编辑 / 福利款审批 / 复核解冻抽屉 -->
    <el-drawer
      v-model="priceDrawerVisible"
      :title="`价格台账维护：${priceForm.sku_code} (${priceForm.action})`"
      size="520px"
      data-testid="price-ledger-drawer"
    >
      <div v-if="welfare40305Error" class="error-banner-red" data-testid="welfare-40305-banner">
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
.risk-compliance-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #fef2f2 100%);
  border: 1px solid #fecaca;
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
  color: #991b1b;
  background: #fee2e2;
  padding: 2px 8px;
  border-radius: 999px;
}

.redline-badge {
  font-size: 12px;
  font-weight: 600;
  color: #b91c1c;
  background: #ffffff;
  border: 1px solid #fca5a5;
  padding: 2px 10px;
  border-radius: 999px;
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
}

.tab-content {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.filter-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
}

.sku-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.sku-sub {
  font-size: 12px;
  color: #64748b;
}

.mono-num {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.floor-price {
  color: #b45309;
  font-weight: 600;
}

.welfare-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.muted {
  color: #94a3b8;
  font-size: 12px;
}

.row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.sub-panel {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sub-panel-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.sub-hint {
  font-size: 12px;
  color: #64748b;
}

.patrol-inline-form {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.error-banner-red {
  padding: 12px 14px;
  background: #fef2f2;
  border: 1px solid #f87171;
  border-radius: 8px;
  color: #991b1b;
  font-size: 13px;
}

.rate-limit-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  background: #fffbeb;
  border: 1px solid #f59e0b;
  border-radius: 8px;
  color: #92400e;
  font-size: 13px;
}

.calc-grid {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.calc-form-card {
  padding: 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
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
  padding: 12px;
  background: #ffffff;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
  margin-bottom: 14px;
}

.tiers-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.tier-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.calc-actions {
  display: flex;
  gap: 10px;
}

.promo-result-panel {
  padding: 16px;
  background: #ffffff;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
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

.promo-sku-card {
  padding: 14px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
}

.promo-sku-card--error {
  background: #fef2f2;
  border-color: #f87171;
}

.promo-sku-card--ok {
  background: #f0fdf4;
  border-color: #86efac;
}

.promo-sku-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.promo-metrics-row {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 10px;
}

.metric-box {
  padding: 10px 12px;
  background: #ffffff;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
}

.metric-label {
  font-size: 12px;
  color: #64748b;
}

.metric-val {
  font-size: 18px;
  margin-top: 4px;
}

.text-danger {
  color: #dc2626;
}

.text-ok {
  color: #15803d;
}

.promo-flags-row {
  margin-top: 10px;
  display: flex;
  gap: 8px;
}

.reason-list {
  margin: 8px 0 0 18px;
  color: #991b1b;
  font-size: 13px;
}

.script-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.script-result-box {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.highlight-preview {
  padding: 12px 14px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  line-height: 1.8;
  font-size: 14px;
  white-space: pre-wrap;
}

.risk-mark {
  background: #fecaca;
  color: #991b1b;
  padding: 1px 4px;
  border-radius: 4px;
  font-weight: 700;
}

.matches-table {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.match-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
}

.match-cat {
  color: #64748b;
}

.match-arrow {
  color: #334155;
}

.patrol-controls-card {
  padding: 14px 16px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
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
}

.patrol-report-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.hit-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.hit-kpi-card {
  padding: 12px 14px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  display: flex;
  flex-direction: column;
}

.hit-kpi-card--high {
  border-left: 4px solid #dc2626;
}

.hit-kpi-card--medium {
  border-left: 4px solid #d97706;
}

.hit-kpi-card--low {
  border-left: 4px solid #2563eb;
}

.kpi-label {
  font-size: 12px;
  color: #64748b;
}

.kpi-num {
  font-size: 24px;
  margin-top: 4px;
  color: #0f172a;
}

.findings-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.finding-card {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
}

.finding-card--high {
  background: #fef2f2;
  border-color: #fca5a5;
}

.finding-card--medium {
  background: #fffbeb;
  border-color: #fcd34d;
}

.finding-card--low {
  background: #eff6ff;
  border-color: #93c5fd;
}

.finding-card--ok {
  background: #f0fdf4;
  border-color: #86efac;
}

.finding-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.finding-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ticket-chips {
  display: flex;
  gap: 6px;
}

.finding-summary {
  margin-top: 6px;
  font-weight: 600;
  font-size: 13px;
  color: #0f172a;
}

.finding-body {
  margin: 4px 0 0;
  font-size: 12px;
  color: #475569;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
