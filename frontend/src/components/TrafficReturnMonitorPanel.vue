<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Download, Refresh, Search, Upload, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  downloadReturnTemplate,
  downloadTrafficTemplate,
  getShopHealthSummary,
  importReturnMetricsExcel,
  importTrafficMetricsExcel,
  runOrderOverdueMonitor,
  type InventoryChannelCode,
  type RelatedPoBatchItem,
  type ReturnBatchTraceItem,
  type ShopHealthSummaryResponse,
  type TrafficAttributionItem,
  type TrafficClueType,
} from '@/api/inventoryOrders'
import { extractExcelErrorsFromError } from '@/api/products'
import AjChannelChip from '@/components/AjChannelChip.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const CHANNELS: { code: InventoryChannelCode; label: string }[] = [
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const loadingSummary = ref<boolean>(false)
const summaryError = ref<string>('')
const summaryData = ref<ShopHealthSummaryResponse | null>(null)

const filters = reactive({
  channel_code: '' as '' | InventoryChannelCode,
  keyword: '',
})

// Section A: 流量转化 48h 归因 (CHK-009)
const trafficAlerts = ref<TrafficAttributionItem[]>([])
const trafficLoading = ref<boolean>(false)
const trafficImportVisible = ref<boolean>(false)
const trafficForm = reactive({
  spu_code: '',
  channel_code: 'DOUYIN' as InventoryChannelCode,
  current_uv: 600,
  baseline_7d_uv: 1500,
  current_cvr_pct: '1.20',
  baseline_7d_cvr_pct: '2.80',
  ad_spend_change_pct: '',
  is_promo_calendar_day: false,
})

// Section B: 7 日高退货率与近 15 天关联采购批次 (CHK-010)
const returnAlerts = ref<ReturnBatchTraceItem[]>([])
const returnLoading = ref<boolean>(false)
const returnImportVisible = ref<boolean>(false)
const returnForm = reactive({
  spu_code: '',
  channel_code: 'TMALL' as InventoryChannelCode,
  paid_orders_7d: 100,
  refund_orders_7d: 0,
  shipped_orders_7d: 100,
  return_orders_7d: 0,
  quality_return_orders_7d: 0,
})

// 近 15 天关联采购批次列定义：严格 ZERO 采购金额/单价/结算字段
const poBatchColumns: SmartBizTableColumn[] = [
  { prop: 'po_no', label: '采购批次号 (PO)', width: 175, fixed: 'left' },
  { prop: 'supplier_name', label: '供应商名称 / 编码', minWidth: 195, slotName: 'supplierCol' },
  { prop: 'order_type', label: '订单类型 / 状态', width: 155, slotName: 'statusCol' },
  { prop: 'ordered_qty', label: '下单件数', width: 92, align: 'right' },
  { prop: 'net_inbound_qty', label: '净入库件数', width: 98, align: 'right' },
  { prop: 'promised_delivery_date', label: '承诺交期', width: 112 },
  { prop: 'first_inbound_at', label: '首次到货入库', minWidth: 150, slotName: 'inboundCol' },
]

function asPoBatch(row: Record<string, unknown>): RelatedPoBatchItem {
  return row as unknown as RelatedPoBatchItem
}

const abnormalStockSummary = computed(
  () =>
    summaryData.value?.abnormal_stock_summary ?? {
      need_report_cnt: 0,
      reported_cnt: 0,
      unreported_alert_cnt: 0,
    },
)

const chk010ReturnThresholdLabel = computed<string>(() => {
  const cfg = summaryData.value?.thresholds?.chk010
  if (cfg && typeof cfg === 'object') {
    const rec = cfg as Record<string, unknown>
    const val = rec.max_return_rate_pct ?? rec.return_rate_pct
    if (val !== null && val !== undefined && String(val).trim() !== '') {
      return `${val}%`
    }
  }
  return '55%'
})

function clueLabel(type: TrafficClueType): string {
  const map: Record<TrafficClueType, string> = {
    PRICE_CHANGE: '48h 调价/促销变更',
    STOCK_SIZE_BREAK: '48h 尺码断码/零库存',
    NEGATIVE_REVIEW: '48h 差评激增',
    COMPLIANCE_ALERT: '48h 合规巡店工单',
    AD_SPEND_DROP: '48h 投放预算断崖',
  }
  return map[type] ?? type
}

function clueBadgeStatus(type: TrafficClueType): BadgeStatus {
  if (type === 'COMPLIANCE_ALERT' || type === 'NEGATIVE_REVIEW') {
    return 'danger'
  }
  if (type === 'STOCK_SIZE_BREAK' || type === 'PRICE_CHANGE') {
    return 'warning'
  }
  return 'info'
}

async function fetchSummary(): Promise<void> {
  loadingSummary.value = true
  summaryError.value = ''
  try {
    const res = await getShopHealthSummary({
      channel_code: filters.channel_code || undefined,
      keyword: filters.keyword || undefined,
    })
    summaryData.value = res
    trafficAlerts.value = res.traffic_snapshots
    returnAlerts.value = res.return_snapshots
  } catch (err: unknown) {
    summaryError.value = err instanceof Error ? err.message : '加载流量转化与退货健康摘要失败'
  } finally {
    loadingSummary.value = false
  }
}

async function handleRunTrafficAttribution(): Promise<void> {
  const spu = trafficForm.spu_code.trim()
  if (!spu) {
    ElMessage.warning('请填写待归因分析的标准货号 SPU')
    return
  }
  trafficLoading.value = true
  try {
    const res = await runOrderOverdueMonitor({
      monitor_type: 'TRAFFIC_ATTRIBUTION',
      channel_code: trafficForm.channel_code,
      traffic_items: [
        {
          spu_code: spu,
          channel_code: trafficForm.channel_code,
          current_uv: Number(trafficForm.current_uv) || 0,
          baseline_7d_uv: Number(trafficForm.baseline_7d_uv) || 0,
          current_cvr_pct: trafficForm.current_cvr_pct,
          baseline_7d_cvr_pct: trafficForm.baseline_7d_cvr_pct,
          ad_spend_change_pct: trafficForm.ad_spend_change_pct.trim() || null,
          is_promo_calendar_day: trafficForm.is_promo_calendar_day,
        },
      ],
    })
    trafficAlerts.value = res.traffic_alerts ?? []
    const ticketCnt = res.chk009_tickets?.length ?? 0
    if (ticketCnt > 0) {
      ElMessage.warning(`检出流量/转化异动并生成 ${ticketCnt} 张 CHK-009 工单，已关联近 48h 变更线索`)
    } else {
      ElMessage.success('流量与转化率检测完成，暂未命中 CHK-009 异常阈值')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行 48h 流量归因检测失败')
  } finally {
    trafficLoading.value = false
  }
}

async function handleRunReturnTrace(): Promise<void> {
  const spu = returnForm.spu_code.trim()
  if (!spu) {
    ElMessage.warning('请填写待检测 7 日退货率的标准货号 SPU')
    return
  }
  returnLoading.value = true
  try {
    const res = await runOrderOverdueMonitor({
      monitor_type: 'RETURN_BATCH_TRACE',
      channel_code: returnForm.channel_code,
      return_items: [
        {
          spu_code: spu,
          channel_code: returnForm.channel_code,
          stat_window_days: 7,
          paid_orders_7d: Number(returnForm.paid_orders_7d) || 0,
          refund_orders_7d: Number(returnForm.refund_orders_7d) || 0,
          shipped_orders_7d: Number(returnForm.shipped_orders_7d) || 0,
          return_orders_7d: Number(returnForm.return_orders_7d) || 0,
          quality_return_orders_7d: Number(returnForm.quality_return_orders_7d) || 0,
        },
      ],
    })
    returnAlerts.value = res.return_alerts ?? []
    const ticketCnt = res.chk010_tickets?.length ?? 0
    if (ticketCnt > 0) {
      ElMessage.warning(
        `检出 7 日高退货率异动并派发 ${ticketCnt} 张 CHK-010 工单（推送运营主管 + 客服主管 + 总经理），已穿透定位近 15 天关联采购批次`,
      )
    } else {
      ElMessage.success('7 日退货率检测完成，未超阈值')
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '执行 7 日高退货批次定位失败')
  } finally {
    returnLoading.value = false
  }
}

async function uploadTrafficExcel(file: File): Promise<ExcelImportOutcome> {
  try {
    const res = await importTrafficMetricsExcel(file)
    trafficAlerts.value = res.traffic_alerts ?? []
    return {
      successSummary: `已导入并归因 ${res.processed_cnt} 条流量转化记录（触发 CHK-009: ${res.chk009_tickets?.length ?? 0} 张）`,
      errors: [],
    }
  } catch (err: unknown) {
    const rowErrors = extractExcelErrorsFromError(err)
    if (rowErrors.length > 0) {
      return { successSummary: '', errors: rowErrors }
    }
    throw err
  }
}

async function uploadReturnExcel(file: File): Promise<ExcelImportOutcome> {
  try {
    const res = await importReturnMetricsExcel(file)
    returnAlerts.value = res.return_alerts ?? []
    return {
      successSummary: `已导入并定位 ${res.processed_cnt} 条 7 日退货记录（触发 CHK-010: ${res.chk010_tickets?.length ?? 0} 张）`,
      errors: [],
    }
  } catch (err: unknown) {
    const rowErrors = extractExcelErrorsFromError(err)
    if (rowErrors.length > 0) {
      return { successSummary: '', errors: rowErrors }
    }
    throw err
  }
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return
  }
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(url)
}

async function handleDownloadTrafficTemplate(): Promise<void> {
  try {
    const blob = await downloadTrafficTemplate()
    triggerBlobDownload(blob, 'traffic_attribution_template.xlsx')
  } catch {
    ElMessage.error('下载流量转化明细模板失败')
  }
}

async function handleDownloadReturnTemplate(): Promise<void> {
  try {
    const blob = await downloadReturnTemplate()
    triggerBlobDownload(blob, 'return_rate_batch_template.xlsx')
  } catch {
    ElMessage.error('下载 7 日退货率明细模板失败')
  }
}

onMounted(() => {
  void fetchSummary()
})

defineExpose({
  trafficForm,
  returnForm,
  trafficAlerts,
  returnAlerts,
  fetchSummary,
  handleRunTrafficAttribution,
  handleRunReturnTrace,
})
</script>

<template>
  <div class="health-monitor-panel" data-testid="traffic-return-monitor-panel">
    <!-- 顶部筛选与异常库存报备概览 -->
    <div class="aj-panel summary-bar">
      <div class="filter-group">
        <el-input
          v-model="filters.keyword"
          size="small"
          clearable
          placeholder="按 SPU 货号或款名筛选"
          style="width: 210px"
          @keyup.enter="fetchSummary"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>
        <el-select
          v-model="filters.channel_code"
          size="small"
          clearable
          placeholder="全部四渠道"
          style="width: 140px"
          @change="fetchSummary"
        >
          <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
        </el-select>
        <el-button size="small" plain :icon="Refresh" :loading="loadingSummary" @click="fetchSummary">
          刷新健康看板
        </el-button>
      </div>

      <div class="summary-pills">
        <StatusBadge
          status="warning"
          :label="`待 18:00 报备：${abnormalStockSummary.need_report_cnt}`"
        />
        <StatusBadge
          status="success"
          :label="`已报备 GM：${abnormalStockSummary.reported_cnt}`"
        />
        <StatusBadge
          :status="abnormalStockSummary.unreported_alert_cnt > 0 ? 'danger' : 'muted'"
          :label="`CHK-048 逾期未报备：${abnormalStockSummary.unreported_alert_cnt}`"
          :pulse="abnormalStockSummary.unreported_alert_cnt > 0"
        />
      </div>
    </div>

    <el-alert v-if="summaryError" :title="summaryError" type="error" show-icon />

    <!-- ==================== Section A: 流量转化 48h 归因 (CHK-009 / REQ-040) ==================== -->
    <section class="aj-panel section-card" data-testid="traffic-attribution-section">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">A. 流量 / 转化率波动检测与 48h 自动归因线索 (REQ-040 · CHK-009)</h3>
          <span class="aj-section-sub">
            纯 Decimal 对比近 7 日基线 UV / CVR，自动拉取近 48h 调价、断码、差评与合规线索；AI 超时 10s 自动降级
          </span>
        </div>
        <div class="btn-group">
          <el-button size="small" plain :icon="Download" @click="handleDownloadTrafficTemplate">
            下载模板
          </el-button>
          <el-button
            v-perm="['ops:orders:read', 'ops:orders:urge', 'ops:inventory:recalc']"
            size="small"
            plain
            :icon="Upload"
            data-testid="open-traffic-import-btn"
            @click="trafficImportVisible = true"
          >
            导入流量明细 (.xlsx)
          </el-button>
        </div>
      </div>

      <div class="inline-eval-form">
        <el-input
          v-model="trafficForm.spu_code"
          size="small"
          placeholder="SPU 货号 (如 SPU-2026AW-088)"
          style="width: 185px"
          data-testid="traffic-spu-input"
        />
        <el-select v-model="trafficForm.channel_code" size="small" style="width: 130px">
          <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
        </el-select>
        <el-input-number
          v-model="trafficForm.current_uv"
          size="small"
          :min="0"
          :controls="false"
          style="width: 92px"
          placeholder="当日UV"
        />
        <span class="sub-line">/ 基线UV</span>
        <el-input-number
          v-model="trafficForm.baseline_7d_uv"
          size="small"
          :min="0"
          :controls="false"
          style="width: 92px"
        />
        <el-input
          v-model="trafficForm.current_cvr_pct"
          size="small"
          placeholder="当日CVR%"
          style="width: 86px"
        />
        <span class="sub-line">/ 基线CVR%</span>
        <el-input
          v-model="trafficForm.baseline_7d_cvr_pct"
          size="small"
          placeholder="基线CVR%"
          style="width: 86px"
        />
        <el-input
          v-model="trafficForm.ad_spend_change_pct"
          size="small"
          clearable
          placeholder="投放变动%(可选)"
          style="width: 120px"
          data-testid="traffic-ad-spend-input"
        />
        <el-button
          v-perm="['ops:orders:read', 'ops:orders:urge', 'ops:inventory:recalc']"
          size="small"
          type="primary"
          :icon="WarningFilled"
          :loading="trafficLoading"
          data-testid="run-traffic-attribution-btn"
          @click="handleRunTrafficAttribution"
        >
          执行 48h 流量归因检测 (CHK-009)
        </el-button>
      </div>

      <div v-if="trafficAlerts.length > 0" class="cards-stack" data-testid="traffic-alerts-list">
        <article
          v-for="item in trafficAlerts"
          :key="`${item.spu_code}-${item.channel_code}-${item.stat_date}`"
          class="alert-card"
          :class="item.is_anomalous ? 'alert-card--warn' : 'alert-card--ok'"
          :data-testid="`traffic-card-${item.spu_code}`"
        >
          <div class="alert-card__top">
            <div class="title-cluster">
              <strong class="aj-num">{{ item.spu_code }}</strong>
              <span>{{ item.spu_name }}</span>
              <AjChannelChip :channel="item.channel_code" size="sm" />
              <StatusBadge v-if="item.sample_skipped" status="muted" label="小样本豁免" />
              <StatusBadge
                v-if="item.chk009_ticket_no"
                status="warning"
                :label="`CHK-009 · ${item.chk009_ticket_no}`"
                data-testid="chk009-ticket-badge"
              />
              <StatusBadge
                v-if="item.degraded_to_manual"
                status="danger"
                label="AI 超时降级人工复核"
                data-testid="traffic-degraded-badge"
              />
            </div>
            <div class="metric-cluster aj-num">
              <span>UV: {{ item.current_uv }} / {{ item.baseline_7d_uv }} ({{ item.uv_7d_change_pct }}%)</span>
              <span>CVR: {{ item.current_cvr_pct }}% / {{ item.baseline_7d_cvr_pct }}% ({{ item.cvr_7d_change_pct }}%)</span>
            </div>
          </div>

          <div v-if="item.anomaly_reasons.length > 0" class="reasons-row">
            <span v-for="(r, i) in item.anomaly_reasons" :key="i" class="aj-pill aj-pill--warning">
              <span class="aj-pill__dot" />
              <span>{{ r }}</span>
            </span>
          </div>

          <!-- 48h 关联线索筹码 -->
          <div v-if="item.clues_48h.length > 0" class="clues-grid">
            <div
              v-for="(clue, cIdx) in item.clues_48h"
              :key="`${clue.clue_type}-${cIdx}`"
              class="clue-chip"
              :data-testid="`traffic-clue-chip-${clue.clue_type}`"
            >
              <StatusBadge :status="clueBadgeStatus(clue.clue_type)" :label="clueLabel(clue.clue_type)" />
              <span>{{ clue.summary }}</span>
              <span v-if="clue.ref_key" class="aj-num sub-line">[{{ clue.ref_key }}]</span>
            </div>
          </div>

          <p v-if="item.ai_attribution_summary" class="ai-summary-line">
            <strong>AI 预检归因摘要：</strong>{{ item.ai_attribution_summary }}
          </p>
        </article>
      </div>
      <div v-else class="empty-hint">暂无流量/转化异动告警记录，可填写货号或导入 Excel 执行检测。</div>
    </section>

    <!-- ==================== Section B: 7 日高退货率与近 15 天采购批次定位 (CHK-010 / REQ-041) ==================== -->
    <section class="aj-panel section-card" data-testid="return-batch-trace-section">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">B. 7 日高退货率监控与近 15 天关联采购批次定位 (REQ-041 · CHK-010)</h3>
          <span class="aj-section-sub">
            阈值 {{ chk010ReturnThresholdLabel }}（读取自 cfg_check_rule_dict），超标自动推送运营主管 + 客服主管 + 总经理，穿透展示近 15 天关联批次
          </span>
        </div>
        <div class="btn-group">
          <el-button size="small" plain :icon="Download" @click="handleDownloadReturnTemplate">
            下载模板
          </el-button>
          <el-button
            v-perm="['ops:orders:read', 'ops:orders:urge', 'ops:inventory:recalc']"
            size="small"
            plain
            :icon="Upload"
            data-testid="open-return-import-btn"
            @click="returnImportVisible = true"
          >
            导入 7 日退货明细 (.xlsx)
          </el-button>
        </div>
      </div>

      <div class="inline-eval-form">
        <el-input
          v-model="returnForm.spu_code"
          size="small"
          placeholder="SPU 货号 (如 SPU-2026AW-088)"
          style="width: 175px"
          data-testid="return-spu-input"
        />
        <el-select v-model="returnForm.channel_code" size="small" style="width: 125px">
          <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
        </el-select>
        <span class="sub-line">支付单</span>
        <el-input-number
          v-model="returnForm.paid_orders_7d"
          size="small"
          :min="0"
          :controls="false"
          style="width: 72px"
          data-testid="return-paid-orders-input"
        />
        <span class="sub-line">退款单</span>
        <el-input-number
          v-model="returnForm.refund_orders_7d"
          size="small"
          :min="0"
          :controls="false"
          style="width: 72px"
          data-testid="return-refund-orders-input"
        />
        <span class="sub-line">已发</span>
        <el-input-number v-model="returnForm.shipped_orders_7d" size="small" :min="0" :controls="false" style="width: 72px" />
        <span class="sub-line">退货</span>
        <el-input-number v-model="returnForm.return_orders_7d" size="small" :min="0" :controls="false" style="width: 72px" />
        <span class="sub-line">品质退</span>
        <el-input-number v-model="returnForm.quality_return_orders_7d" size="small" :min="0" :controls="false" style="width: 72px" />
        <el-button
          v-perm="['ops:orders:read', 'ops:orders:urge', 'ops:inventory:recalc']"
          size="small"
          type="primary"
          :icon="WarningFilled"
          :loading="returnLoading"
          data-testid="run-return-trace-btn"
          @click="handleRunReturnTrace"
        >
          扫描 7 日高退货并定位批次 (CHK-010)
        </el-button>
      </div>

      <div v-if="returnAlerts.length > 0" class="cards-stack" data-testid="return-alerts-list">
        <article
          v-for="item in returnAlerts"
          :key="`${item.spu_code}-${item.channel_code}`"
          class="alert-card"
          :class="item.is_anomalous ? 'alert-card--danger' : 'alert-card--ok'"
          :data-testid="`return-card-${item.spu_code}`"
        >
          <div class="alert-card__top">
            <div class="title-cluster">
              <strong class="aj-num">{{ item.spu_code }}</strong>
              <span>{{ item.spu_name }}</span>
              <AjChannelChip :channel="item.channel_code" size="sm" />
              <StatusBadge
                v-if="item.chk010_ticket_no"
                status="danger"
                :label="`CHK-010 (推运营+客服主管+GM) · ${item.chk010_ticket_no}`"
                :pulse="true"
                data-testid="chk010-ticket-badge"
              />
              <StatusBadge
                v-if="item.degraded_to_manual"
                status="warning"
                label="AI 降级人工联合复盘"
                data-testid="return-degraded-badge"
              />
            </div>
            <div class="metric-cluster aj-num">
              <strong :class="item.is_anomalous ? 'text-danger' : ''">
                7日退货率 {{ item.return_rate_7d }}%
              </strong>
              <span>仅退款率 {{ item.refund_rate_7d }}%</span>
              <span>品质退货率 {{ item.quality_return_rate_7d }}%</span>
            </div>
          </div>

          <div v-if="item.top_return_reasons.length > 0" class="reasons-row">
            <span
              v-for="(rr, idx) in item.top_return_reasons"
              :key="idx"
              class="aj-pill aj-pill--warning"
            >
              <span class="aj-pill__dot" />
              <span>{{ rr.reason_label }}: {{ rr.count }}单 ({{ rr.ratio_pct }}%)</span>
            </span>
          </div>

          <p v-if="item.ai_joint_review_advice" class="ai-summary-line">
            <strong>运营/客服/品控联合复盘建议：</strong>{{ item.ai_joint_review_advice }}
          </p>

          <!-- 近 15 天关联采购批次列表（物理 0 成本脱敏） -->
          <div class="batches-wrap">
            <div class="batches-title">
              <strong>近 15 天到货 / 在途关联采购批次（共 {{ item.related_po_batches.length }} 批 · 脱敏视图）</strong>
            </div>
            <SmartBizTable
              v-if="item.related_po_batches.length > 0"
              :data="item.related_po_batches as unknown as Record<string, unknown>[]"
              :columns="poBatchColumns"
              density="compact"
              row-key="po_id"
              data-testid="related-po-batches-table"
            >
              <template #supplierCol="{ row }">
                <span>{{ asPoBatch(row).supplier_name }}</span>
                <span class="sub-line aj-num"> ({{ asPoBatch(row).supplier_code }})</span>
              </template>
              <template #statusCol="{ row }">
                <span class="aj-pill aj-pill--muted">
                  {{ asPoBatch(row).order_type }} · {{ asPoBatch(row).po_status }}
                </span>
              </template>
              <template #inboundCol="{ row }">
                <span class="aj-num">{{ asPoBatch(row).first_inbound_at || '在途未到货' }}</span>
              </template>
            </SmartBizTable>
            <div v-else class="empty-hint">近 15 天无关联到货/在途采购单记录。</div>
          </div>
        </article>
      </div>
      <div v-else class="empty-hint">暂无 7 日高退货率异动记录，可填写货号或导入 Excel 执行扫描定位。</div>
    </section>

    <ExcelImportDrawer
      v-model="trafficImportVisible"
      title="导入流量与转化率明细 (.xlsx / .csv)"
      description="校验渠道、货号与基线 UV/CVR（缺列或非法行返回 42202 逐行报错），导入后自动执行 48h 归因与 CHK-009 派单。"
      accept=".xlsx,.csv"
      :template-columns="[
        'spu_code',
        'channel_code',
        'current_uv',
        'baseline_7d_uv',
        'current_cvr_pct',
        'baseline_7d_cvr_pct',
      ]"
      :download-template-handler="downloadTrafficTemplate"
      template-filename="traffic_attribution_template.xlsx"
      :upload-handler="uploadTrafficExcel"
    />

    <ExcelImportDrawer
      v-model="returnImportVisible"
      title="导入 7 日退货与品质退款明细 (.xlsx / .csv)"
      description="按 SPU 与渠道自动计算 7 日退货率/品质退货率，超阈值触发 CHK-010 并定位近 15 天关联采购批次。"
      accept=".xlsx,.csv"
      :template-columns="[
        'spu_code',
        'channel_code',
        'paid_orders_7d',
        'refund_orders_7d',
        'shipped_orders_7d',
        'return_orders_7d',
        'quality_return_orders_7d',
      ]"
      :download-template-handler="downloadReturnTemplate"
      template-filename="return_rate_batch_template.xlsx"
      :upload-handler="uploadReturnExcel"
    />
  </div>
</template>

<style scoped>
.health-monitor-panel {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}

.summary-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group,
.summary-pills,
.inline-eval-form,
.title-cluster,
.metric-cluster,
.reasons-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.section-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.cards-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.alert-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
}

.alert-card--warn {
  border-left: 3px solid var(--aj-sun);
  background-color: var(--aj-sun-tint);
}

.alert-card--danger {
  border-left: 3px solid var(--aj-risk-high);
  background-color: var(--aj-risk-high-tint);
}

.alert-card--ok {
  border-left: 3px solid var(--aj-emerald);
}

.alert-card__top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.clues-grid {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.clue-chip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 6px 10px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-size: 12.5px;
  color: var(--aj-ink);
}

.ai-summary-line {
  margin: 0;
  font-size: 12.5px;
  color: var(--aj-ink-2);
  line-height: 1.55;
}

.batches-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
}

.batches-title {
  font-size: 13px;
  color: var(--aj-ink);
}

.text-danger {
  color: var(--aj-risk-high-ink);
}

.empty-hint {
  font-size: 12.5px;
  color: var(--aj-ink-3);
  padding: 12px 0;
}
</style>
