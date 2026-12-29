<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  ArrowDown,
  Check,
  Close,
  Download,
  Filter,
  Plus,
  Refresh,
  Search,
  Upload,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  calcOrSubmitPurchaseOrder,
  downloadLiveTierTemplate,
  extractLiveTierExcelErrors,
  importLiveTierExcel,
  listLiveSalesTiers,
  type ForecastBasisItem,
  type ForecastRangeDto,
  type LiveSalesTierItem,
  type PoSkuLineItem,
  type SalesTierLabel,
  type ThreeFactorInputs,
} from '@/api/procurement'
import { triggerBrowserBlobDownload } from '@/api/products'
import AjChannelChip from '@/components/AjChannelChip.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'

export interface ApplyForecastPayload {
  spu_code: string
  supplier_id: number
  three_factors: ThreeFactorInputs
  sku_order_lines: PoSkuLineItem[]
  ai_total_suggest_qty: number
}

const props = withDefaults(
  defineProps<{
    initialSpuCode?: string
  }>(),
  {
    initialSpuCode: '',
  },
)

const emit = defineEmits<{
  (e: 'apply-forecast', payload: ApplyForecastPayload): void
}>()

const authStore = useAuthStore()

// 仅渠道运营、运营主管或总经理可点击“确认销量数据一致”
const canConfirmOpsTier = computed<boolean>(() => {
  const user = authStore.user
  if (!user) {
    return false
  }
  const roles = new Set(user.roles)
  if (roles.has('ROLE_GM') || roles.has('ROLE_OPS_CHANNEL')) {
    return true
  }
  return roles.has('ROLE_DEPT_HEAD') && user.dept_code === 'OPS'
})

// =========================================================================
// 直播播后销量分层与采销线上对齐
// =========================================================================
const loadingTiers = ref<boolean>(false)
const tiersError = ref<string>('')
const tierRows = ref<LiveSalesTierItem[]>([])
const tierTotal = ref<number>(0)
const tierImportVisible = ref<boolean>(false)
const manualTierDrawerVisible = ref<boolean>(false)
const confirmingScheduleId = ref<number | null>(null)

const tierFilters = reactive({
  schedule_code: '',
  spu_code: props.initialSpuCode || '',
  tier_label: '' as SalesTierLabel | '',
  confirmed_only: false,
  page: 1,
  page_size: 20,
})

const activeFilterCount = computed<number>(() => {
  let cnt = 0
  if (tierFilters.schedule_code) cnt += 1
  if (tierFilters.tier_label) cnt += 1
  if (tierFilters.confirmed_only) cnt += 1
  return cnt
})

const inlineTierSubmitting = ref<boolean>(false)
const inlineTierError = ref<string>('')
const inlineTierForm = reactive({
  schedule_code: '',
  spu_code: '',
  post_live_net_sold_qty: 120,
  gross_sold_qty: 135,
  refund_qty: 15,
  gmv_amt: '96000.00',
  impressions_cnt: 80000,
  clicks_cnt: 3200,
  manual_override_tier: '' as SalesTierLabel | '',
  override_reason: '',
})

async function fetchLiveTiers(): Promise<void> {
  loadingTiers.value = true
  tiersError.value = ''
  try {
    const data = await listLiveSalesTiers({
      schedule_code: tierFilters.schedule_code || undefined,
      spu_code: tierFilters.spu_code || undefined,
      tier_label: tierFilters.tier_label || undefined,
      confirmed_only: tierFilters.confirmed_only || undefined,
      page: tierFilters.page,
      page_size: tierFilters.page_size,
    })
    tierRows.value = data.records
    tierTotal.value = data.total
  } catch (err: unknown) {
    tiersError.value = err instanceof Error ? err.message : '加载播后销量分层清单失败'
  } finally {
    loadingTiers.value = false
  }
}

function handleTierSearch(): void {
  tierFilters.page = 1
  void fetchLiveTiers()
}

function handleResetTierFilters(): void {
  tierFilters.schedule_code = ''
  tierFilters.spu_code = ''
  tierFilters.tier_label = ''
  tierFilters.confirmed_only = false
  tierFilters.page = 1
  void fetchLiveTiers()
}

async function handleDownloadTierTemplate(): Promise<void> {
  try {
    const blob = await downloadLiveTierTemplate()
    triggerBrowserBlobDownload(blob, 'live_post_show_tier_template.xlsx')
    ElMessage.success('已下载直播播后销量分层模板 (.xlsx)')
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '下载播后分层模板失败')
  }
}

async function uploadLiveTierExcelHandler(file: File): Promise<ExcelImportOutcome> {
  try {
    const res = await importLiveTierExcel(file, tierFilters.schedule_code || undefined)
    await fetchLiveTiers()
    return {
      successSummary: `播后销量导入分层完成：共处理 ${res.imported_count} 条，其中运营已确认 ${res.confirmed_count} 条`,
      errors: [],
    }
  } catch (err: unknown) {
    const rowErrors = extractLiveTierExcelErrors(err)
    if (rowErrors.length > 0) {
      return { successSummary: '', errors: rowErrors }
    }
    throw err
  }
}

async function handleSubmitInlineTier(): Promise<void> {
  inlineTierError.value = ''
  if (!inlineTierForm.schedule_code.trim() || !inlineTierForm.spu_code.trim()) {
    inlineTierError.value = '请填写场次编号与 SPU 货号'
    return
  }
  inlineTierSubmitting.value = true
  try {
    await calcOrSubmitPurchaseOrder({
      step: 'LIVE_TIER',
      schedule_code: inlineTierForm.schedule_code.trim(),
      spu_code: inlineTierForm.spu_code.trim(),
      live_tier_items: [
        {
          schedule_code: inlineTierForm.schedule_code.trim(),
          spu_code: inlineTierForm.spu_code.trim(),
          post_live_net_sold_qty: inlineTierForm.post_live_net_sold_qty,
          gross_sold_qty: inlineTierForm.gross_sold_qty,
          refund_qty: inlineTierForm.refund_qty,
          gmv_amt: inlineTierForm.gmv_amt,
          impressions_cnt: inlineTierForm.impressions_cnt,
          clicks_cnt: inlineTierForm.clicks_cnt,
          manual_override_tier: inlineTierForm.manual_override_tier || null,
          override_reason: inlineTierForm.override_reason.trim(),
        },
      ],
    })
    manualTierDrawerVisible.value = false
    ElMessage.success(`已完成 ${inlineTierForm.spu_code} 播后销量自动打标分层`)
    await fetchLiveTiers()
  } catch (err: unknown) {
    inlineTierError.value = err instanceof Error ? err.message : '登记播后销量分层失败'
  } finally {
    inlineTierSubmitting.value = false
  }
}

async function handleConfirmOpsTier(row: LiveSalesTierItem): Promise<void> {
  confirmingScheduleId.value = row.schedule_id
  try {
    await calcOrSubmitPurchaseOrder(
      {
        step: 'LIVE_TIER',
        schedule_code: row.schedule_code,
        spu_code: row.spu_code,
        confirm_ops_tier: true,
        version: row.version,
        live_tier_items: [
          {
            schedule_id: row.schedule_id,
            schedule_code: row.schedule_code,
            spu_code: row.spu_code,
            post_live_net_sold_qty: row.post_live_net_sold_qty ?? 0,
            gross_sold_qty: row.gross_sold_qty,
            refund_qty: row.refund_qty,
            gmv_amt: row.gmv_amt,
            impressions_cnt: row.impressions_cnt,
            clicks_cnt: row.clicks_cnt,
            manual_override_tier: row.sales_tier_label,
            override_reason: row.override_reason,
          },
        ],
      },
      {
        onConflictResolved: () => {
          void fetchLiveTiers()
        },
      },
    )
    ElMessage.success(`已完成 ${row.spu_code} 采销双方销量数据对齐确认`)
    await fetchLiveTiers()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '运营确认销量分层失败')
  } finally {
    confirmingScheduleId.value = null
  }
}

function tierBadgeStatus(tier: SalesTierLabel | null): BadgeStatus {
  if (tier === 'HOT_EXPLOSIVE') {
    return 'fuchsia'
  }
  if (tier === 'FAST_MOVING') {
    return 'tangerine'
  }
  if (tier === 'NORMAL') {
    return 'info'
  }
  return 'muted'
}

function tierDisplayText(row: LiveSalesTierItem): string {
  if (row.tier_short_tag && row.tier_display_label) {
    return `${row.tier_short_tag} · ${row.tier_display_label}`
  }
  const map: Record<SalesTierLabel, string> = {
    HOT_EXPLOSIVE: '爆 · 爆款',
    FAST_MOVING: '热 · 热销款',
    NORMAL: '平 · 平销观察款',
    SLOW_MOVING: '滞 · 滞销款',
  }
  return row.sales_tier_label ? map[row.sales_tier_label] : '待分层'
}

function tierCodeLabel(tier: SalesTierLabel | null): string {
  const map: Record<SalesTierLabel, string> = {
    HOT_EXPLOSIVE: '爆款',
    FAST_MOVING: '热销款',
    NORMAL: '平销款',
    SLOW_MOVING: '滞销款',
  }
  return tier ? map[tier] : '未分层'
}

// =========================================================================
// 追单销量区间预估与 4 项推导依据卡
// =========================================================================
const forecastLoading = ref<boolean>(false)
const forecastError = ref<string>('')
const forecastRange = ref<ForecastRangeDto | null>(null)
const forecastBasisItems = ref<ForecastBasisItem[]>([])
const forecastRationale = ref<string>('')
const forecastDegraded = ref<boolean>(false)
const forecastSkuLines = ref<PoSkuLineItem[]>([])
const forecastAiSuggestTotal = ref<number>(0)

const forecastForm = reactive({
  spu_code: props.initialSpuCode || '',
  supplier_id: 1,
  first_day_net_sales: 80,
  daily_avg_net_sales: '35.00',
  supplier_lead_days: 7,
  safety_stock_days: 5,
  growth_rate_pct: '10.00',
  current_good_stock: 142,
  in_transit_po_qty: 100,
  return_rate_pct: '12.00',
  planned_live_sessions_7d: 2,
  is_new_style_under_24h: false,
})

function loadTierIntoForecast(row: LiveSalesTierItem): void {
  forecastForm.spu_code = row.spu_code
  forecastForm.first_day_net_sales = row.post_live_net_sold_qty ?? 0
  if (row.return_rate_pct) {
    forecastForm.return_rate_pct = row.return_rate_pct
  }
  void handleRunForecast()
}

async function handleRunForecast(): Promise<void> {
  forecastError.value = ''
  if (!forecastForm.spu_code.trim()) {
    forecastError.value = '请先填写待预估的 SPU 货号'
    return
  }
  forecastLoading.value = true
  try {
    const res = await calcOrSubmitPurchaseOrder({
      step: 'FORECAST',
      spu_code: forecastForm.spu_code.trim(),
      supplier_id: forecastForm.supplier_id || undefined,
      three_factors: {
        first_day_net_sales: forecastForm.first_day_net_sales,
        daily_avg_net_sales: forecastForm.daily_avg_net_sales,
        supplier_lead_days: forecastForm.supplier_lead_days,
        safety_stock_days: forecastForm.safety_stock_days,
        growth_rate_pct: forecastForm.growth_rate_pct,
        current_good_stock: forecastForm.current_good_stock,
        in_transit_po_qty: forecastForm.in_transit_po_qty,
      },
      is_new_style_under_24h: forecastForm.is_new_style_under_24h,
      planned_live_sessions_7d: forecastForm.planned_live_sessions_7d,
      return_rate_pct: forecastForm.return_rate_pct,
    })
    forecastRange.value = res.forecast_range ?? null
    forecastBasisItems.value = res.forecast_basis_items ?? []
    forecastRationale.value = res.ai_forecast_rationale || ''
    forecastDegraded.value = Boolean(res.degraded_to_manual)
    forecastSkuLines.value = res.sku_order_lines ?? []
    forecastAiSuggestTotal.value = res.ai_total_suggest_qty
    ElMessage.success(
      `追单销量区间预估完成（基准建议 ${res.forecast_range?.baseline_qty ?? res.ai_total_suggest_qty} 件）`,
    )
  } catch (err: unknown) {
    forecastError.value = err instanceof Error ? err.message : '生成追单区间预估失败'
  } finally {
    forecastLoading.value = false
  }
}

function handleApplyForecastToCalc(): void {
  emit('apply-forecast', {
    spu_code: forecastForm.spu_code.trim(),
    supplier_id: forecastForm.supplier_id,
    three_factors: {
      first_day_net_sales: forecastForm.first_day_net_sales,
      daily_avg_net_sales: forecastForm.daily_avg_net_sales,
      supplier_lead_days: forecastForm.supplier_lead_days,
      safety_stock_days: forecastForm.safety_stock_days,
      growth_rate_pct: forecastForm.growth_rate_pct,
      current_good_stock: forecastForm.current_good_stock,
      in_transit_po_qty: forecastForm.in_transit_po_qty,
    },
    sku_order_lines: forecastSkuLines.value,
    ai_total_suggest_qty: forecastAiSuggestTotal.value,
  })
}

onMounted(() => {
  void fetchLiveTiers()
})

defineExpose({
  manualTierDrawerVisible,
  inlineTierForm,
  forecastForm,
  handleSubmitInlineTier,
  handleRunForecast,
})
</script>

<template>
  <div class="live-tier-panel" data-testid="live-tier-forecast-panel">
    <!-- ==================== 直播播后销量分层与采销线上对齐 ==================== -->
    <section class="aj-panel panel-block" data-testid="live-tier-section">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">直播播后销量分层与采销对齐</h3>
          <span class="aj-section-sub">下播导入或录入单场销量自动打标爆 / 热 / 平 / 滞，运营确认一致后直转追单区间预估</span>
        </div>
        <div class="btn-group">
          <el-button
            plain
            :icon="Download"
            data-testid="download-live-tier-template-btn"
            @click="handleDownloadTierTemplate"
          >
            下载模板
          </el-button>
          <el-button
            plain
            :icon="Upload"
            data-testid="open-live-tier-import-btn"
            @click="tierImportVisible = true"
          >
            导入播后销量
          </el-button>
          <el-button
            type="primary"
            :icon="Plus"
            data-testid="open-live-tier-manual-btn"
            @click="manualTierDrawerVisible = true"
          >
            录入播后销量
          </el-button>
        </div>
      </div>

      <!-- 清爽筛选栏 -->
      <div class="aj-toolbar-inline">
        <div class="filter-bar">
          <el-input
            v-model="tierFilters.spu_code"
            clearable
            placeholder="搜索 SPU 货号"
            style="width: 220px"
            @keyup.enter="handleTierSearch"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-popover placement="bottom-start" :width="280" trigger="click">
            <template #reference>
              <el-button plain :icon="Filter">
                <span>筛选{{ activeFilterCount > 0 ? ` (${activeFilterCount})` : '' }}</span>
                <el-icon class="el-icon--right"><ArrowDown /></el-icon>
              </el-button>
            </template>
            <div class="popover-filter-box">
              <span class="sub-line">场次编号</span>
              <el-input
                v-model="tierFilters.schedule_code"
                clearable
                placeholder="如 LIVE-20261225-01"
                @keyup.enter="handleTierSearch"
              />
              <span class="sub-line">分层标签</span>
              <el-select
                v-model="tierFilters.tier_label"
                clearable
                placeholder="全部分层"
                :teleported="false"
                @change="handleTierSearch"
              >
                <el-option label="爆款" value="HOT_EXPLOSIVE" />
                <el-option label="热销款" value="FAST_MOVING" />
                <el-option label="平销款" value="NORMAL" />
                <el-option label="滞销款" value="SLOW_MOVING" />
              </el-select>
              <el-checkbox v-model="tierFilters.confirmed_only" @change="handleTierSearch">
                仅看采销已对齐
              </el-checkbox>
              <div class="popover-actions">
                <el-button link @click="handleResetTierFilters">清空全部筛选</el-button>
              </div>
            </div>
          </el-popover>

          <el-button plain :icon="Refresh" :loading="loadingTiers" @click="fetchLiveTiers">
            刷新
          </el-button>
        </div>
      </div>

      <el-alert v-if="tiersError" :title="tiersError" type="error" show-icon />

      <div class="aj-table">
        <el-table
          v-loading="loadingTiers"
          :data="tierRows"
          row-key="schedule_id"
          data-testid="live-tiers-table"
        >
          <el-table-column label="场次与款式" min-width="225">
            <template #default="{ row }">
              <div class="cell-stack">
                <span class="cell-title">{{ row.spu_code }} · {{ row.spu_name }}</span>
                <div class="badge-line">
                  <AjChannelChip :channel="row.channel_code" size="sm" />
                  <span class="sub-line aj-num">{{ row.schedule_code }}</span>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="播后净销与售罄" min-width="210">
            <template #default="{ row }">
              <div class="cell-stack">
                <span class="cell-code aj-num">净销 {{ row.post_live_net_sold_qty ?? 0 }} 件 (¥{{ row.gmv_amt }})</span>
                <span class="sub-line aj-num">
                  售罄 {{ row.sell_through_rate_pct ?? '—' }}% · 退货 {{ row.return_rate_pct ?? '—' }}%
                </span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="分层标签与调标记录" min-width="220">
            <template #default="{ row }">
              <div class="cell-stack">
                <div class="badge-line">
                  <StatusBadge
                    :status="tierBadgeStatus(row.sales_tier_label)"
                    :label="tierDisplayText(row)"
                    :data-testid="`tier-badge-${row.spu_code}`"
                  />
                  <StatusBadge
                    v-if="row.has_tier_discrepancy"
                    status="warning"
                    :label="`采销调标（原判 ${tierCodeLabel(row.ai_suggested_tier)}）`"
                    :data-testid="`tier-discrepancy-${row.spu_code}`"
                  />
                </div>
                <span v-if="row.override_reason" class="sub-line">备注：{{ row.override_reason }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="对齐状态" width="150" align="center">
            <template #default="{ row }">
              <StatusBadge
                v-if="row.ops_tier_confirmed"
                status="success"
                label="双方已对齐"
                :data-testid="`tier-confirmed-${row.spu_code}`"
              />
              <StatusBadge v-else status="muted" label="待运营确认" />
            </template>
          </el-table-column>
          <el-table-column label="操作" width="220" fixed="right">
            <template #default="{ row }">
              <div class="btn-group">
                <el-button
                  v-if="!row.ops_tier_confirmed && canConfirmOpsTier"
                  link
                  type="success"
                  :icon="Check"
                  :loading="confirmingScheduleId === row.schedule_id"
                  :data-testid="`confirm-ops-tier-btn-${row.spu_code}`"
                  @click="handleConfirmOpsTier(row)"
                >
                  确认销量一致
                </el-button>
                <el-button
                  link
                  type="primary"
                  :data-testid="`open-forecast-btn-${row.spu_code}`"
                  @click="loadTierIntoForecast(row)"
                >
                  追单区间预估
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div v-if="tierTotal > tierFilters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="tierFilters.page"
          v-model:page-size="tierFilters.page_size"
          :total="tierTotal"
          :page-sizes="[20, 50]"
          layout="total, sizes, prev, pager, next"
          @change="fetchLiveTiers"
        />
      </div>
    </section>

    <!-- ==================== 追单销量区间预估与 4 项推导依据卡 ==================== -->
    <section class="aj-panel panel-block" data-testid="forecast-range-card">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">追单销量三档区间预估</h3>
          <span class="aj-section-sub">输出保守、基准、乐观三档建议与 4 项推导依据，一键带入追单测算向导</span>
        </div>
        <div class="btn-group">
          <el-button
            type="primary"
            :loading="forecastLoading"
            data-testid="run-forecast-btn"
            @click="handleRunForecast"
          >
            生成追单预估区间
          </el-button>
          <el-button
            v-if="forecastRange"
            plain
            data-testid="apply-forecast-to-calc-btn"
            @click="handleApplyForecastToCalc"
          >
            带入追单测算向导 →
          </el-button>
        </div>
      </div>

      <div class="forecast-inputs-grid">
        <el-input v-model="forecastForm.spu_code" placeholder="SPU 货号" data-testid="forecast-spu-input" />
        <el-input-number v-model="forecastForm.first_day_net_sales" :min="0" :controls="false" placeholder="首日净销" style="width: 100%" />
        <el-input v-model="forecastForm.daily_avg_net_sales" placeholder="日常日均出单" />
        <el-input-number v-model="forecastForm.supplier_lead_days" :min="0" :controls="false" placeholder="交期天数" style="width: 100%" />
        <el-input v-model="forecastForm.return_rate_pct" placeholder="预计退货率 (%)" />
        <el-checkbox v-model="forecastForm.is_new_style_under_24h">
          上新不足 24h 类比估算
        </el-checkbox>
      </div>

      <el-alert v-if="forecastError" :title="forecastError" type="error" show-icon />

      <div v-if="forecastRange" class="forecast-output" data-testid="forecast-output">
        <div class="range-strip" data-testid="forecast-range-strip">
          <div class="range-tile">
            <span class="sub-line">保守预估</span>
            <span class="range-val aj-num" data-testid="forecast-low-qty">{{ forecastRange.conservative_qty }} 件</span>
          </div>
          <div class="range-tile is-base">
            <span class="sub-line">基准推荐</span>
            <span class="range-val aj-num" data-testid="forecast-base-qty">{{ forecastRange.baseline_qty }} 件</span>
          </div>
          <div class="range-tile">
            <span class="sub-line">乐观预估</span>
            <span class="range-val aj-num" data-testid="forecast-high-qty">{{ forecastRange.optimistic_qty }} 件</span>
          </div>
        </div>

        <el-alert
          v-if="forecastRange.is_new_style_analogy"
          type="warning"
          show-icon
          :closable="false"
          :title="`首日新款类比估算：${forecastRange.analogy_note}`"
        />

        <div v-if="forecastBasisItems.length > 0" class="basis-grid" data-testid="forecast-basis-list">
          <div
            v-for="item in forecastBasisItems"
            :key="item.factor_key"
            class="basis-card"
            :data-testid="`basis-item-${item.factor_key}`"
          >
            <span class="sub-line">{{ item.label }}</span>
            <span class="cell-code aj-num">{{ item.value_display }}</span>
            <span class="sub-line">{{ item.detail }}</span>
          </div>
        </div>

        <div class="rationale-box">
          <div class="rationale-head">
            <span class="cell-title">追单区间推导说明</span>
            <StatusBadge
              v-if="forecastDegraded"
              status="warning"
              label="已降级为规则推导"
              data-testid="forecast-degraded-badge"
            />
          </div>
          <p class="rationale-text">{{ forecastRationale || '已按三要素与退货回流因子完成结构化区间推导。' }}</p>
        </div>
      </div>
    </section>

    <!-- Slide-Over Drawer: 录入播后销量 -->
    <el-drawer
      v-model="manualTierDrawerVisible"
      title="录入播后单场销量并自动分层"
      size="480px"
      :teleported="false"
      data-testid="live-tier-manual-drawer"
    >
      <el-alert
        v-if="inlineTierError"
        :title="inlineTierError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <div class="drawer-two-col">
          <el-form-item label="直播场次编号" required>
            <el-input
              v-model="inlineTierForm.schedule_code"
              placeholder="如 LIVE-20261225-01"
              data-testid="inline-tier-schedule-input"
            />
          </el-form-item>
          <el-form-item label="标准货号 SPU" required>
            <el-input
              v-model="inlineTierForm.spu_code"
              placeholder="如 SPU-2026AW-088"
              data-testid="inline-tier-spu-input"
            />
          </el-form-item>
        </div>

        <div class="drawer-two-col">
          <el-form-item label="播后净销件数">
            <el-input-number
              v-model="inlineTierForm.post_live_net_sold_qty"
              :min="0"
              :controls="false"
              style="width: 100%"
              data-testid="inline-tier-netsold-input"
            />
          </el-form-item>
          <el-form-item label="成交金额（元）">
            <el-input v-model="inlineTierForm.gmv_amt" />
          </el-form-item>
        </div>

        <el-form-item label="人工微调分层（可选）">
          <el-select
            v-model="inlineTierForm.manual_override_tier"
            clearable
            placeholder="留空按销量与售罄率自动分层"
            :teleported="false"
            style="width: 100%"
          >
            <el-option label="爆 · 爆款" value="HOT_EXPLOSIVE" />
            <el-option label="热 · 热销款" value="FAST_MOVING" />
            <el-option label="平 · 平销款" value="NORMAL" />
            <el-option label="滞 · 滞销款" value="SLOW_MOVING" />
          </el-select>
        </el-form-item>

        <el-form-item label="调标原因备注（可选）">
          <el-input
            v-model="inlineTierForm.override_reason"
            type="textarea"
            :rows="2"
            placeholder="例如：主推引流款提前升爆追单"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="manualTierDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="inlineTierSubmitting"
            data-testid="submit-inline-tier-btn"
            @click="handleSubmitInlineTier"
          >
            保存并自动打标
          </el-button>
        </div>
      </template>
    </el-drawer>

    <ExcelImportDrawer
      v-model="tierImportVisible"
      title="导入单场直播播后销量明细 (.xlsx / .csv)"
      description="支持自动按净销与售罄率输出爆 / 热 / 平 / 滞分层标签，异常行精确定位行号与列名。"
      accept=".xlsx,.csv"
      :template-columns="[
        'schedule_code',
        'spu_code',
        'post_live_net_sold_qty',
        'gross_sold_qty',
        'refund_qty',
        'gmv_amt',
        'impressions_cnt',
        'clicks_cnt',
      ]"
      :download-template-handler="downloadLiveTierTemplate"
      template-filename="live_post_show_tier_template.xlsx"
      :upload-handler="uploadLiveTierExcelHandler"
    />
  </div>
</template>

<style scoped>
.live-tier-panel {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap);
}

.panel-block {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.btn-group,
.filter-bar,
.badge-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.popover-filter-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px;
}

.popover-actions {
  display: flex;
  justify-content: flex-end;
  border-top: 1px solid var(--aj-line);
  padding-top: 6px;
}

.forecast-inputs-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
  align-items: center;
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.cell-title {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.cell-code {
  font-size: var(--aj-fs-body);
  font-weight: 600;
  color: var(--aj-ink);
}

.sub-line {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.forecast-output {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.range-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.range-tile {
  padding: 16px 18px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.range-tile.is-base {
  background-color: var(--aj-cobalt-tint);
  border-color: rgba(45, 91, 255, 0.3);
}

.range-val {
  font-size: 24px;
  font-weight: 600;
  color: var(--aj-ink);
}

.basis-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.basis-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.rationale-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.rationale-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.rationale-text {
  margin: 0;
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.drawer-two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
}

@media (max-width: 1120px) {
  .forecast-inputs-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .basis-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
