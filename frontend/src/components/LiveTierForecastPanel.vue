<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, Download, Edit, Refresh, Upload } from '@element-plus/icons-vue'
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

const emit = defineEmits<{
  (e: 'apply-forecast', payload: ApplyForecastPayload): void
}>()

const authStore = useAuthStore()

// 仅渠道运营、运营主管或总经理可点击“确认销量数据一致” (与后端 #244 一致)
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
// REQ-045: 直播播后销量分层与采销线上对齐
// =========================================================================
const loadingTiers = ref<boolean>(false)
const tiersError = ref<string>('')
const tierRows = ref<LiveSalesTierItem[]>([])
const tierTotal = ref<number>(0)
const tierImportVisible = ref<boolean>(false)
const confirmingScheduleId = ref<number | null>(null)

const tierFilters = reactive({
  schedule_code: '',
  spu_code: '',
  tier_label: '' as SalesTierLabel | '',
  confirmed_only: false,
  page: 1,
  page_size: 20,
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

// =========================================================================
// REQ-046: 追单销量区间预估与 4 项推导依据卡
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
  spu_code: '',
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
    ElMessage.success(`追单销量区间预估完成（基准建议 ${res.forecast_range?.baseline_qty ?? res.ai_total_suggest_qty} 件）`)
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
</script>

<template>
  <div class="live-tier-panel" data-testid="live-tier-forecast-panel">
    <!-- ==================== REQ-045: 直播播后销量分层与线上对齐 ==================== -->
    <section class="aj-panel panel-block" data-testid="live-tier-section">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">REQ-045 · 直播播后销量自动分层（爆 / 热 / 平 / 滞）与采销线上对齐</h3>
          <span class="aj-section-sub">下播导入单场销量明细自动打标，经运营确认一致后一键流转追单区间预估</span>
        </div>
        <div class="btn-group">
          <el-button
            size="small"
            plain
            :icon="Download"
            data-testid="download-live-tier-template-btn"
            @click="handleDownloadTierTemplate"
          >
            下载播后模板
          </el-button>
          <el-button
            size="small"
            plain
            :icon="Upload"
            data-testid="open-live-tier-import-btn"
            @click="tierImportVisible = true"
          >
            导入播后销量 Excel
          </el-button>
        </div>
      </div>

      <!-- 快捷手工登记播后单场销量 -->
      <div class="inline-form-strip">
        <el-input
          v-model="inlineTierForm.schedule_code"
          size="small"
          placeholder="场次编号 (如 LIVE-20261225-01)"
          data-testid="inline-tier-schedule-input"
        />
        <el-input
          v-model="inlineTierForm.spu_code"
          size="small"
          placeholder="SPU 货号"
          data-testid="inline-tier-spu-input"
        />
        <el-input-number
          v-model="inlineTierForm.post_live_net_sold_qty"
          size="small"
          :min="0"
          :controls="false"
          placeholder="净销件数"
          data-testid="inline-tier-netsold-input"
        />
        <el-select
          v-model="inlineTierForm.manual_override_tier"
          size="small"
          clearable
          placeholder="人工微调分层(可选)"
        >
          <el-option label="爆 · 爆款" value="HOT_EXPLOSIVE" />
          <el-option label="热 · 热销款" value="FAST_MOVING" />
          <el-option label="平 · 平销款" value="NORMAL" />
          <el-option label="滞 · 滞销款" value="SLOW_MOVING" />
        </el-select>
        <el-input
          v-model="inlineTierForm.override_reason"
          size="small"
          placeholder="分歧调标备注(可选)"
        />
        <el-button
          size="small"
          type="primary"
          :icon="Edit"
          :loading="inlineTierSubmitting"
          data-testid="submit-inline-tier-btn"
          @click="handleSubmitInlineTier"
        >
          自动分层打标
        </el-button>
      </div>
      <el-alert v-if="inlineTierError" :title="inlineTierError" type="error" show-icon />

      <!-- 筛选条 -->
      <div class="filter-bar">
        <el-input
          v-model="tierFilters.schedule_code"
          size="small"
          clearable
          placeholder="按场次编号筛选"
          style="width: 170px"
          @keyup.enter="handleTierSearch"
        />
        <el-input
          v-model="tierFilters.spu_code"
          size="small"
          clearable
          placeholder="按 SPU 货号筛选"
          style="width: 170px"
          @keyup.enter="handleTierSearch"
        />
        <el-select
          v-model="tierFilters.tier_label"
          size="small"
          clearable
          placeholder="全部爆/热/平/滞"
          style="width: 145px"
          @change="handleTierSearch"
        >
          <el-option label="爆款 (HOT_EXPLOSIVE)" value="HOT_EXPLOSIVE" />
          <el-option label="热销款 (FAST_MOVING)" value="FAST_MOVING" />
          <el-option label="平销款 (NORMAL)" value="NORMAL" />
          <el-option label="滞销款 (SLOW_MOVING)" value="SLOW_MOVING" />
        </el-select>
        <el-checkbox v-model="tierFilters.confirmed_only" @change="handleTierSearch">
          仅看采销已对齐
        </el-checkbox>
        <el-button size="small" plain :icon="Refresh" :loading="loadingTiers" @click="fetchLiveTiers">
          刷新
        </el-button>
      </div>

      <el-alert v-if="tiersError" :title="tiersError" type="error" show-icon />

      <div class="aj-table aj-table--compact">
        <el-table
          v-loading="loadingTiers"
          :data="tierRows"
          row-key="schedule_id"
          data-testid="live-tiers-table"
        >
          <el-table-column label="场次 / 款号" width="220">
            <template #default="{ row }">
              <div class="cell-stack">
                <strong>{{ row.spu_code }} · {{ row.spu_name }}</strong>
                <div class="badge-line">
                  <AjChannelChip :channel="row.channel_code" size="sm" />
                  <span class="sub-line aj-num">{{ row.schedule_code }}</span>
                </div>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="播后净销 / 售罄率 / 退货率" width="205">
            <template #default="{ row }">
              <div class="cell-stack">
                <strong class="aj-num">净销 {{ row.post_live_net_sold_qty ?? 0 }} 件 (GMV ¥{{ row.gmv_amt }})</strong>
                <span class="sub-line aj-num">
                  售罄 {{ row.sell_through_rate_pct ?? '—' }}% · 退货 {{ row.return_rate_pct ?? '—' }}%
                </span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="爆/热/平/滞分层与分歧" min-width="215">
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
                    :label="`采销分歧调标 (AI原判: ${row.ai_suggested_tier})`"
                    :data-testid="`tier-discrepancy-${row.spu_code}`"
                  />
                </div>
                <span v-if="row.override_reason" class="sub-line">备注：{{ row.override_reason }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="采销对齐状态" width="145" align="center">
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
          <el-table-column label="操作" width="215" fixed="right">
            <template #default="{ row }">
              <div class="btn-group">
                <el-button
                  v-if="!row.ops_tier_confirmed && canConfirmOpsTier"
                  link
                  type="success"
                  size="small"
                  :icon="Check"
                  :loading="confirmingScheduleId === row.schedule_id"
                  :data-testid="`confirm-ops-tier-btn-${row.spu_code}`"
                  @click="handleConfirmOpsTier(row)"
                >
                  确认销量数据一致
                </el-button>
                <el-button
                  link
                  type="primary"
                  size="small"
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

    <!-- ==================== REQ-046: 追单销量区间预估与 4 项推导依据卡 ==================== -->
    <section class="aj-panel panel-block" data-testid="forecast-range-card">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">REQ-046 · 追单销量区间预估（保守 / 基准 / 乐观）与 4 项推导依据</h3>
          <span class="aj-section-sub">拒绝拍脑袋追单，锁定依据后一键带入三要素下单测算</span>
        </div>
        <div class="btn-group">
          <el-button
            size="small"
            type="primary"
            :loading="forecastLoading"
            data-testid="run-forecast-btn"
            @click="handleRunForecast"
          >
            生成追单预估区间
          </el-button>
          <el-button
            v-if="forecastRange"
            size="small"
            plain
            data-testid="apply-forecast-to-calc-btn"
            @click="handleApplyForecastToCalc"
          >
            一键带入三要素下单测算
          </el-button>
        </div>
      </div>

      <div class="forecast-inputs-grid">
        <el-input v-model="forecastForm.spu_code" size="small" placeholder="SPU 货号" data-testid="forecast-spu-input" />
        <el-input-number v-model="forecastForm.first_day_net_sales" size="small" :min="0" :controls="false" placeholder="首日净销" />
        <el-input v-model="forecastForm.daily_avg_net_sales" size="small" placeholder="日常日均出单" />
        <el-input-number v-model="forecastForm.supplier_lead_days" size="small" :min="0" :controls="false" placeholder="交期天数" />
        <el-input v-model="forecastForm.return_rate_pct" size="small" placeholder="预计退货率(%)" />
        <el-checkbox v-model="forecastForm.is_new_style_under_24h" size="small">
          上新不足24h (类比估算)
        </el-checkbox>
      </div>

      <el-alert v-if="forecastError" :title="forecastError" type="error" show-icon />

      <div v-if="forecastRange" class="forecast-output" data-testid="forecast-output">
        <!-- 保守 / 基准 / 乐观 三档区间条 -->
        <div class="range-strip" data-testid="forecast-range-strip">
          <div class="range-tile">
            <span class="sub-line">保守预估 (Low)</span>
            <strong class="range-val aj-num" data-testid="forecast-low-qty">{{ forecastRange.conservative_qty }} 件</strong>
          </div>
          <div class="range-tile is-base">
            <span class="sub-line">基准推荐 (Base)</span>
            <strong class="range-val aj-num" data-testid="forecast-base-qty">{{ forecastRange.baseline_qty }} 件</strong>
          </div>
          <div class="range-tile">
            <span class="sub-line">乐观预估 (High)</span>
            <strong class="range-val aj-num" data-testid="forecast-high-qty">{{ forecastRange.optimistic_qty }} 件</strong>
          </div>
        </div>

        <el-alert
          v-if="forecastRange.is_new_style_analogy"
          type="warning"
          show-icon
          :closable="false"
          :title="`首日新款类比估算：${forecastRange.analogy_note}`"
        />

        <!-- 4 项结构化推导依据 -->
        <div v-if="forecastBasisItems.length > 0" class="basis-grid" data-testid="forecast-basis-list">
          <div
            v-for="item in forecastBasisItems"
            :key="item.factor_key"
            class="basis-card"
            :data-testid="`basis-item-${item.factor_key}`"
          >
            <span class="sub-line">{{ item.label }}</span>
            <strong class="aj-num">{{ item.value_display }}</strong>
            <span class="sub-line">{{ item.detail }}</span>
          </div>
        </div>

        <!-- AI 追单依据解释（含降级标识） -->
        <div class="rationale-box">
          <div class="rationale-head">
            <strong>AI 预检 · 追单区间推导说明</strong>
            <StatusBadge
              v-if="forecastDegraded"
              status="warning"
              label="AI 超时已降级为规则推导"
              data-testid="forecast-degraded-badge"
            />
          </div>
          <p class="rationale-text">{{ forecastRationale || '已按三要素与退货回流因子完成结构化区间推导。' }}</p>
        </div>
      </div>
    </section>

    <ExcelImportDrawer
      v-model="tierImportVisible"
      title="导入单场直播播后销量明细并自动分层 (.xlsx / .csv)"
      description="支持自动按净销与售罄率输出爆/热/平/滞分层标签，错误行精确定位行号与列名。"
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
  gap: var(--aj-gap);
}

.panel-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.btn-group,
.filter-bar,
.badge-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.inline-form-strip,
.forecast-inputs-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 8px;
  align-items: center;
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.forecast-output {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.range-strip {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.range-tile {
  padding: 12px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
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
  gap: 10px;
}

.basis-card {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.rationale-box {
  padding: 12px 14px;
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
  font-size: 13px;
  color: var(--aj-ink);
}

.rationale-text {
  margin: 0;
  font-size: 12.5px;
  color: var(--aj-ink-2);
  line-height: 1.6;
}

@media (max-width: 1120px) {
  .inline-form-strip,
  .forecast-inputs-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
  .basis-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
