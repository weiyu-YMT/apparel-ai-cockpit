<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  ArrowDown,
  Check,
  Close,
  Delete,
  Download,
  Filter,
  Lock,
  Plus,
  Refresh,
  Search,
  Upload,
} from '@element-plus/icons-vue'
import type { ECBasicOption } from 'echarts/types/dist/shared'
import { ElMessage } from 'element-plus'
import {
  clusterAndBenchmarkReviews,
  downloadReviewsTemplate,
  extractReviewChannelMismatchError,
  importReviewsExcel,
  listReviewInsights,
  type MaskedReviewSample,
  type ReviewChannelCode,
  type ReviewClusterResponse,
  type ReviewInputItem,
} from '@/api/opsInsightProgress'
import { extractExcelErrorsFromError } from '@/api/products'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { shouldAnimateRouteEnter } from '@/composables/useAtelierMotion'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { buildAjBarGradient, buildAjTooltip } from '@/utils/ajCharts'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { useCrossPageFlow } from '@/utils/crossPageFlows'

const props = withDefaults(
  defineProps<{
    initialKeyword?: string
  }>(),
  {
    initialKeyword: '',
  },
)

const { goToFlow } = useCrossPageFlow()
const animateEnter = shouldAnimateRouteEnter('page012-reviews')

const CHANNELS: { code: ReviewChannelCode; label: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const CHANNEL_LABELS: Record<string, string> = {
  TMALL: '天猫',
  DOUYIN: '抖音',
  WECHAT_VIDEO: '视频号',
  XIAOHONGSHU: '小红书',
}

const CHANNEL_SEG_OPTIONS: AjSegmentedOption[] = [
  { value: '', label: '全部渠道' },
  { value: 'TMALL', label: '天猫' },
  { value: 'DOUYIN', label: '抖音' },
  { value: 'WECHAT_VIDEO', label: '视频号' },
  { value: 'XIAOHONGSHU', label: '小红书' },
]

const DETAIL_SUBTAB_OPTIONS: AjSegmentedOption[] = [
  { value: 'sentiment', label: '七维情感与卖点', testId: 'review-subtab-sentiment' },
  { value: 'samples', label: '脱敏买家秀与原评', testId: 'review-subtab-samples' },
]

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const insights = ref<ReviewClusterResponse[]>([])
const activeInsight = ref<ReviewClusterResponse | null>(null)
const detailSubTab = ref<'sentiment' | 'samples'>('sentiment')
const importDrawerVisible = ref<boolean>(false)

const filters = reactive({
  channel_code: '' as '' | ReviewChannelCode,
  keyword: props.initialKeyword || '',
  period_code: '',
  page: 1,
  page_size: 20,
})

// 录入评价聚类抽屉
const submitDrawerVisible = ref<boolean>(false)
const submitting = ref<boolean>(false)
const submitDirty = ref<boolean>(false)
const submit42218Error = ref<string>('')
const submitGeneralError = ref<string>('')

interface ReviewRowDraft {
  channel_code: ReviewChannelCode
  buyer_nick: string
  content: string
  rating: number
  buyer_show_url: string
  is_face_privacy_masked: boolean
}

const clusterForm = reactive({
  spu_code: '',
  period_code: '2026-W52',
  source_spu_code: '',
  source_period_code: '',
  publish_now: true,
  version: null as number | null,
  rows: [
    {
      channel_code: 'DOUYIN' as ReviewChannelCode,
      buyer_nick: '',
      content: '',
      rating: 5,
      buyer_show_url: '',
      is_face_privacy_masked: true,
    },
  ] as ReviewRowDraft[],
})

const clusterUnsavedGuard = useUnsavedGuard({
  formKey: 'page012:review-cluster-submit',
  label: '评价聚类录入表单',
  isDirty: () => submitDrawerVisible.value && submitDirty.value,
  getDraftPayload: () => ({
    spu_code: clusterForm.spu_code,
    period_code: clusterForm.period_code,
    rows_cnt: clusterForm.rows.length,
  }),
})

// 脱敏评价抽样列定义 (5 列呼吸版，0 成本字段)
const sampleColumns: SmartBizTableColumn[] = [
  { prop: 'channel_code', label: '渠道', width: 105, align: 'center', slotName: 'channelCol' },
  { prop: 'buyer_nick_masked', label: '脱敏买家', width: 150, slotName: 'nickCol' },
  { prop: 'content_masked', label: '脱敏评价正文', minWidth: 280, slotName: 'contentCol' },
  { prop: 'pii_redacted_types', label: '隐私掩码项', width: 170, slotName: 'piiCol' },
  { prop: 'sentiment', label: '体验倾向', width: 140, align: 'center', slotName: 'sentCol' },
]

const PII_LABELS: Record<string, string> = {
  NICK: '昵称',
  PHONE: '手机号',
  ADDRESS: '收货地址',
  WECHAT: '微信号',
  ID_CARD: '证件号',
}

function piiTypeLabel(raw: string): string {
  return PII_LABELS[raw] ?? raw
}

function sentimentLabel(raw: string): string {
  if (raw === 'POSITIVE') return '好评'
  if (raw === 'NEGATIVE') return '差评'
  return '中评'
}

function coveredChannelText(codes: string[]): string {
  if (!codes || codes.length === 0) {
    return '多渠道覆盖'
  }
  return codes.map((c) => CHANNEL_LABELS[c] ?? c).join(' · ')
}

function asSampleRow(row: Record<string, unknown>): MaskedReviewSample {
  return row as unknown as MaskedReviewSample
}

const sampleTableRows = computed<Record<string, unknown>[]>(
  () => (activeInsight.value?.masked_review_samples ?? []) as unknown as Record<string, unknown>[],
)

const representativeSample = computed<MaskedReviewSample | null>(
  () => activeInsight.value?.masked_review_samples?.[0] ?? null,
)

const clusterChartOption = computed<ECBasicOption | null>(() => {
  const ins = activeInsight.value
  if (!ins || ins.theme_clusters.length === 0) {
    return null
  }
  const labels = ins.theme_clusters.map((c) => c.theme_label)
  const posSeries = ins.theme_clusters.map((c) => c.positive_mentions)
  const negSeries = ins.theme_clusters.map((c) => c.negative_mentions)
  return {
    tooltip: buildAjTooltip(),
    legend: {
      data: ['正向评价', '负向痛点'],
      top: 0,
      right: 4,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 40, right: 16, top: 36, bottom: 28 },
    xAxis: {
      type: 'category',
      data: labels,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', width: 1 } },
    },
    series: [
      {
        name: '正向评价',
        type: 'bar',
        barMaxWidth: 24,
        data: posSeries,
        itemStyle: {
          color: buildAjBarGradient('#00A67E'),
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: '负向痛点',
        type: 'bar',
        barMaxWidth: 24,
        data: negSeries,
        itemStyle: {
          color: buildAjBarGradient('#E8458B'),
          borderRadius: [6, 6, 0, 0],
        },
      },
    ],
  }
})

function sentimentBadgeStatus(s: string): BadgeStatus {
  if (s === 'POSITIVE') {
    return 'success'
  }
  if (s === 'NEGATIVE') {
    return 'danger'
  }
  return 'muted'
}

function surnameChar(nick: string): string {
  const trimmed = (nick || '').trim()
  return trimmed ? trimmed.charAt(0) : '买'
}

async function fetchInsights(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await listReviewInsights({
      channel_code: filters.channel_code || undefined,
      keyword: filters.keyword || undefined,
      period_code: filters.period_code || undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    insights.value = res.records
    if (res.records.length > 0) {
      const currentId = activeInsight.value?.insight_id
      activeInsight.value =
        res.records.find((r) => r.insight_id === currentId) ?? res.records[0] ?? null
    } else {
      activeInsight.value = null
    }
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载评价洞察列表失败'
  } finally {
    loadingList.value = false
  }
}

function openSubmitDrawer(): void {
  submit42218Error.value = ''
  submitGeneralError.value = ''
  submitDirty.value = false
  clusterForm.spu_code = activeInsight.value?.spu_code ?? ''
  clusterForm.period_code = activeInsight.value?.period_code ?? '2026-W52'
  clusterForm.source_spu_code = activeInsight.value?.spu_code ?? ''
  clusterForm.source_period_code = activeInsight.value?.period_code ?? ''
  clusterForm.version = activeInsight.value?.version ?? null
  clusterForm.rows = [
    {
      channel_code: 'DOUYIN',
      buyer_nick: '',
      content: '',
      rating: 5,
      buyer_show_url: '',
      is_face_privacy_masked: true,
    },
  ]
  submitDrawerVisible.value = true
}

function addReviewRow(): void {
  clusterForm.rows.push({
    channel_code: 'TMALL',
    buyer_nick: '',
    content: '',
    rating: 5,
    buyer_show_url: '',
    is_face_privacy_masked: true,
  })
  submitDirty.value = true
}

function removeReviewRow(idx: number): void {
  if (clusterForm.rows.length <= 1) {
    return
  }
  clusterForm.rows.splice(idx, 1)
  submitDirty.value = true
}

async function handleSubmitCluster(): Promise<void> {
  submit42218Error.value = ''
  submitGeneralError.value = ''
  const spu = clusterForm.spu_code.trim()
  if (!spu) {
    submitGeneralError.value = '请填写目标标准货号 SPU'
    return
  }
  const validRows: ReviewInputItem[] = clusterForm.rows
    .filter((r) => r.content.trim())
    .map((r) => ({
      channel_code: r.channel_code,
      buyer_nick: r.buyer_nick.trim() || '匿名买家',
      content: r.content.trim(),
      rating: r.rating,
      buyer_show_urls: r.buyer_show_url.trim()
        ? [
            {
              img_url: r.buyer_show_url.trim(),
              is_face_privacy_masked: r.is_face_privacy_masked,
            },
          ]
        : [],
    }))

  if (validRows.length === 0) {
    submitGeneralError.value = '请至少填写 1 条有效买家评价内容'
    return
  }

  const period = clusterForm.period_code.trim()
  const isSameSource =
    Boolean(clusterForm.source_spu_code) &&
    spu === clusterForm.source_spu_code &&
    period === clusterForm.source_period_code

  submitting.value = true
  try {
    const res = await clusterAndBenchmarkReviews(
      {
        mode: 'SELF_CLUSTER',
        spu_code: spu,
        period_code: period || undefined,
        channel_codes: Array.from(new Set(validRows.map((r) => r.channel_code))),
        reviews_payload: validRows,
        publish_now: clusterForm.publish_now,
        version: isSameSource ? clusterForm.version : undefined,
      },
      {
        onConflictResolved: (resolved) => {
          activeInsight.value = resolved
          submitDirty.value = false
          clusterUnsavedGuard.clearSavedDraft()
          submitDrawerVisible.value = false
          void fetchInsights()
        },
      },
    )
    activeInsight.value = res
    submitDirty.value = false
    clusterUnsavedGuard.clearSavedDraft()
    submitDrawerVisible.value = false
    ElMessage.success(
      `评价聚类完成：共分析 ${res.total_reviews_cnt} 条评价（已完成买家隐私脱敏入库）`,
    )
    await fetchInsights()
  } catch (err: unknown) {
    const err42218 = extractReviewChannelMismatchError(err)
    if (err42218) {
      submit42218Error.value = err42218
      return
    }
    submitGeneralError.value = err instanceof Error ? err.message : '提交评价聚类分析失败'
  } finally {
    submitting.value = false
  }
}

async function uploadReviewsExcel(file: File): Promise<ExcelImportOutcome> {
  try {
    const res = await importReviewsExcel(file, {
      period_code: filters.period_code.trim() || undefined,
    })
    activeInsight.value = res
    await fetchInsights()
    return {
      successSummary: `成功导入并聚类 ${res.total_reviews_cnt} 条脱敏评价（${res.spu_code}）`,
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

async function handleDownloadTemplate(): Promise<void> {
  try {
    const blob = await downloadReviewsTemplate()
    if (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = 'ops_reviews_cluster_template.xlsx'
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
    }
  } catch {
    ElMessage.error('下载评价导入模板失败')
  }
}

onMounted(() => {
  void fetchInsights()
})

defineExpose({
  filters,
  clusterForm,
  insights,
  activeInsight,
  detailSubTab,
  fetchInsights,
  openSubmitDrawer,
  handleSubmitCluster,
  uploadReviewsExcel,
})
</script>

<template>
  <div class="review-cluster-panel" data-testid="ops-review-cluster-panel">
    <!-- 顶部 4-Card KPI 行（封顶 4 张卡） -->
    <section v-if="activeInsight" class="aj-kpi-grid" aria-label="评价聚类核心指标">
      <AjKpiCard
        variant="hero"
        label="本期分析评价"
        :value="activeInsight.total_reviews_cnt"
        unit="条"
        :delta="coveredChannelText(activeInsight.channels_covered)"
        delta-tone="champagne"
        :spark-data="[18, 24, 21, 31, 29, Math.max(3, activeInsight.total_reviews_cnt)]"
        :animate-enter="animateEnter"
        :stagger-index="0"
      />
      <AjKpiCard
        label="综合好评率"
        :value="`${activeInsight.positive_rate_pct}%`"
        :delta="`好评 ${activeInsight.positive_cnt} · 中评 ${activeInsight.neutral_cnt}`"
        delta-tone="up"
        :ring-percent="Number(activeInsight.positive_rate_pct) || 0"
        ring-color="#00A67E"
        :animate-enter="animateEnter"
        :stagger-index="1"
      />
      <AjKpiCard
        label="隐私自动脱敏"
        :value="`昵称 ${activeInsight.pii_redaction_summary.masked_nick_cnt} / 手机 ${activeInsight.pii_redaction_summary.masked_phone_cnt}`"
        dot-tone="info"
        :delta="`地址 ${activeInsight.pii_redaction_summary.masked_address_cnt} · 微信 ${activeInsight.pii_redaction_summary.masked_wechat_cnt} · 已掩码`"
        delta-tone="neutral"
        test-id="pii-redaction-summary-card"
        :animate-enter="animateEnter"
        :stagger-index="2"
      />
      <AjKpiCard
        label="负向差评预警"
        :value="`${activeInsight.negative_rate_pct}%`"
        dot-tone="danger"
        :pulse="activeInsight.negative_cnt > 0"
        :delta="`差评 ${activeInsight.negative_cnt} 条`"
        :delta-tone="activeInsight.negative_cnt > 0 ? 'down' : 'up'"
        :spark-data="[4, 3, 5, 2, 3, Math.max(1, activeInsight.negative_cnt)]"
        spark-color="#FFB800"
        :animate-enter="animateEnter"
        :stagger-index="3"
      />
    </section>

    <!-- 顶部清爽工具栏 -->
    <section class="aj-panel aj-toolbar-inline">
      <div class="filter-group">
        <AjSegmented
          v-model="filters.channel_code"
          :options="CHANNEL_SEG_OPTIONS"
          aria-label="渠道筛选"
          data-testid="review-channel-switcher"
          @change="fetchInsights"
        />

        <el-popover placement="bottom-start" :width="280" trigger="click">
          <template #reference>
            <el-button plain :icon="Filter">
              <span>筛选{{ filters.keyword || filters.period_code ? ' (已启用)' : '' }}</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="popover-filter-box">
            <span class="sub-line">按款号或款名筛选</span>
            <el-input
              v-model="filters.keyword"
              clearable
              placeholder="输入 SPU 或商品名称"
              @keyup.enter="fetchInsights"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <span class="sub-line">归集周期</span>
            <el-input
              v-model="filters.period_code"
              clearable
              placeholder="如 2026-W52"
              @keyup.enter="fetchInsights"
            />
          </div>
        </el-popover>

        <el-button plain :icon="Refresh" :loading="loadingList" @click="fetchInsights">
          刷新
        </el-button>
      </div>

      <div class="btn-group">
        <el-button plain :icon="Download" @click="handleDownloadTemplate">
          下载模板
        </el-button>
        <el-button
          v-perm="'ops:reviews:analyze'"
          plain
          :icon="Upload"
          data-testid="open-review-import-btn"
          @click="importDrawerVisible = true"
        >
          导入评价
        </el-button>
        <el-button
          v-perm="'ops:reviews:analyze'"
          type="primary"
          :icon="Plus"
          data-testid="open-review-submit-btn"
          @click="openSubmitDrawer"
        >
          更新聚类
        </el-button>
      </div>
    </section>

    <el-alert v-if="listError" :title="listError" type="error" show-icon />

    <!-- 左 260px 款号评价选择栏 + 右 双子页签分流详情卡 -->
    <div v-if="activeInsight" class="aj-master-detail">
      <!-- 左侧：款号评价列表 -->
      <aside class="aj-panel style-selector-card" data-testid="review-insight-list">
        <div class="selector-head">
          <h3 class="aj-section-title">款号评价</h3>
          <span class="aj-section-sub">{{ insights.length }} 款</span>
        </div>
        <div class="style-list">
          <button
            v-for="item in insights"
            :key="item.insight_id"
            type="button"
            class="style-item"
            :class="{ 'is-active': activeInsight?.insight_id === item.insight_id }"
            :data-testid="`select-insight-${item.spu_code}`"
            @click="activeInsight = item"
          >
            <div class="style-item__top">
              <span class="style-item__name">{{ item.spu_name || item.spu_code }}</span>
            </div>
            <div class="style-item__meta">
              <span class="sub-line aj-num">{{ item.spu_code }}</span>
              <StatusBadge status="success" :label="`好评 ${item.positive_rate_pct}%`" />
            </div>
          </button>
        </div>
      </aside>

      <!-- 右侧：双子页签详情面板 ([七维情感与卖点 | 脱敏买家秀与原评]) -->
      <div class="aj-panel detail-main-card">
        <div class="detail-top-bar">
          <AjSegmented
            v-model="detailSubTab"
            :options="DETAIL_SUBTAB_OPTIONS"
            aria-label="评价详情子页签"
            data-testid="review-detail-subtabs"
          />

          <div class="covered-chips">
            <StatusBadge
              v-if="activeInsight.degraded_to_manual"
              status="warning"
              label="词典规则聚类降级"
              data-testid="review-degraded-badge"
            />
            <AjChannelChip
              v-for="ch in activeInsight.channels_covered"
              :key="ch"
              :channel="ch"
              size="sm"
            />
          </div>
        </div>

        <!-- 子页签 1：七维情感与卖点 -->
        <div v-show="detailSubTab === 'sentiment'" class="sentiment-split">
          <div class="chart-col">
            <div class="aj-section-head">
              <div>
                <h3 class="aj-section-title">七维情感分布</h3>
                <span class="aj-section-sub">归纳版型、面料、尺码、色差、做工与包装体验</span>
              </div>
            </div>
            <EChartPanel
              :option="clusterChartOption"
              height="270px"
              test-id="review-cluster-chart"
            />
            <div v-if="activeInsight.ai_action_advice" class="aj-collapsible-bar aj-collapsible-bar--sunken">
              <span>运营调优建议：{{ activeInsight.ai_action_advice }}</span>
            </div>
          </div>

          <div class="points-side" data-testid="selling-pain-list-card">
            <div class="points-group">
              <div class="points-title text-ok">核心正向卖点</div>
              <div class="pill-cloud">
                <div
                  v-for="(sp, idx) in activeInsight.selling_points"
                  :key="idx"
                  class="point-item point-item--ok"
                >
                  <div class="point-head">
                    <span class="point-tag">{{ sp.tag }}</span>
                    <span class="aj-pill aj-pill--success aj-num">{{ sp.mention_cnt }}次</span>
                  </div>
                  <div class="sub-line">{{ sp.sample_quotes[0] || sp.theme_label }}</div>
                </div>
                <span v-if="activeInsight.selling_points.length === 0" class="sub-line">暂无正向卖点</span>
              </div>
            </div>

            <div class="points-group">
              <div class="points-title text-danger">主要负向痛点</div>
              <div class="pill-cloud">
                <div
                  v-for="(pp, idx) in activeInsight.buyer_pain_points"
                  :key="idx"
                  class="point-item point-item--danger"
                >
                  <div class="point-head">
                    <span class="point-tag">{{ pp.tag }}</span>
                    <span class="aj-pill aj-pill--danger aj-num">{{ pp.mention_cnt }}次</span>
                  </div>
                  <div class="sub-line">{{ pp.sample_quotes[0] || pp.theme_label }}</div>
                </div>
                <span v-if="activeInsight.buyer_pain_points.length === 0" class="sub-line">暂无集中痛点</span>
              </div>
            </div>

            <div v-if="representativeSample" class="rep-quote-block">
              <div class="points-title">脱敏代表原评</div>
              <div class="rep-quote-box">
                <span class="aj-num">{{ representativeSample.buyer_nick_masked }}</span>：{{ representativeSample.content_masked }}
              </div>
            </div>

            <div class="flow-actions-row">
              <button
                type="button"
                class="aj-flow-link aj-flow-link--accent"
                data-testid="flow-to-product-size"
                @click="goToFlow('/products/master', { spu: activeInsight.spu_code })"
              >
                去优化主档尺码 ↗
              </button>
              <button
                type="button"
                class="aj-flow-link aj-flow-link--accent"
                data-testid="flow-to-cs-script"
                @click="goToFlow('/cs/assistant', { mode: 'modeB', spu: activeInsight.spu_code })"
              >
                沉淀客服话术 →
              </button>
            </div>
          </div>
        </div>

        <!-- 子页签 2：脱敏买家秀与原评 -->
        <div v-show="detailSubTab === 'samples'" class="samples-stack">
          <section
            v-if="activeInsight.masked_look_imgs.length > 0"
            class="look-section"
            data-testid="masked-look-gallery"
          >
            <div class="aj-section-head">
              <div>
                <h3 class="aj-section-title">脱敏买家秀穿搭墙</h3>
                <span class="aj-section-sub">共 {{ activeInsight.masked_look_imgs.length }} 张 · 面部隐私已打码保护</span>
              </div>
            </div>
            <div class="look-grid">
              <div
                v-for="(img, idx) in activeInsight.masked_look_imgs"
                :key="`${img.img_url}-${idx}`"
                class="look-card"
              >
                <div class="look-head">
                  <AjChannelChip :channel="img.channel_code" size="sm" />
                  <span
                    class="aj-pill"
                    :class="img.is_face_privacy_masked ? 'aj-pill--info' : 'aj-pill--warning'"
                    data-testid="look-privacy-badge"
                  >
                    <el-icon><Lock /></el-icon>
                    <span>{{ img.is_face_privacy_masked ? '人脸隐私已打码' : '待复核打码' }}</span>
                  </span>
                </div>
                <div class="look-uri aj-mono">{{ img.img_url }}</div>
                <div class="sub-line">
                  买家：<span>{{ img.buyer_nick_masked }}</span> · 点赞 <span class="aj-num">{{ img.likes_cnt }}</span>
                </div>
                <div v-if="img.caption_masked" class="look-caption">{{ img.caption_masked }}</div>
              </div>
            </div>
          </section>

          <section class="samples-table-section">
            <div class="aj-section-head">
              <h3 class="aj-section-title">脱敏评价原声抽样</h3>
              <span class="aj-section-sub">全部买家昵称、手机号与收货地址入库前已完成掩码</span>
            </div>
            <SmartBizTable
              :data="sampleTableRows"
              :columns="sampleColumns"
              row-key="review_id"
              data-testid="masked-reviews-table"
            >
              <template #channelCol="{ row }">
                <AjChannelChip :channel="asSampleRow(row).channel_code" size="sm" />
              </template>
              <template #nickCol="{ row }">
                <div class="buyer-cell">
                  <span class="buyer-avatar">{{ surnameChar(asSampleRow(row).buyer_nick_masked) }}</span>
                  <span class="aj-num">{{ asSampleRow(row).buyer_nick_masked }}</span>
                </div>
              </template>
              <template #contentCol="{ row }">
                <span>{{ asSampleRow(row).content_masked }}</span>
              </template>
              <template #piiCol="{ row }">
                <div class="pii-tags">
                  <span
                    v-for="pt in asSampleRow(row).pii_redacted_types"
                    :key="pt"
                    class="aj-pill aj-pill--info"
                  >
                    {{ piiTypeLabel(pt) }}
                  </span>
                  <span v-if="asSampleRow(row).pii_redacted_types.length === 0" class="sub-line">无敏感项</span>
                </div>
              </template>
              <template #sentCol="{ row }">
                <StatusBadge
                  :status="sentimentBadgeStatus(asSampleRow(row).sentiment)"
                  :label="`${sentimentLabel(asSampleRow(row).sentiment)} · ${asSampleRow(row).rating}★`"
                />
              </template>
            </SmartBizTable>
          </section>
        </div>
      </div>
    </div>

    <div v-else class="aj-panel empty-hint">
      暂无爆款评价洞察报告，请点击右上角「导入评价」或「更新聚类」。
    </div>

    <!-- 录入评价聚类抽屉 -->
    <el-drawer
      v-model="submitDrawerVisible"
      title="录入多渠道评价并执行脱敏聚类"
      size="580px"
      data-testid="review-cluster-drawer"
    >
      <div v-if="submit42218Error" class="error-banner-red" data-testid="review-42218-banner">
        <span>42218 评价渠道或货号映射不一致：{{ submit42218Error }}</span>
      </div>
      <el-alert
        v-if="submitGeneralError"
        :title="submitGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />

      <el-form label-position="top">
        <div class="two-col">
          <el-form-item label="标准货号 SPU" required>
            <el-input
              v-model="clusterForm.spu_code"
              placeholder="如 SPU-2026AW-088"
              data-testid="cluster-spu-input"
              @input="submitDirty = true"
            />
          </el-form-item>
          <el-form-item label="归集周期（如 2026-W52）">
            <el-input v-model="clusterForm.period_code" @input="submitDirty = true" />
          </el-form-item>
        </div>

        <div v-for="(row, idx) in clusterForm.rows" :key="idx" class="draft-review-card">
          <div class="draft-review-head">
            <span class="point-tag">评价 #{{ idx + 1 }}</span>
            <el-button
              v-if="clusterForm.rows.length > 1"
              :icon="Delete"
              circle
              plain
              type="danger"
              @click="removeReviewRow(idx)"
            />
          </div>
          <div class="two-col">
            <el-select v-model="row.channel_code" @change="submitDirty = true">
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
            <el-input
              v-model="row.buyer_nick"
              placeholder="买家昵称（入库前自动脱敏）"
              @input="submitDirty = true"
            />
          </div>
          <el-input
            v-model="row.content"
            type="textarea"
            :rows="2"
            placeholder="评价内容（入库前自动抹除手机号、地址与微信号）"
            :data-testid="`cluster-review-content-${idx}`"
            @input="submitDirty = true"
          />
          <div class="two-col">
            <el-input
              v-model="row.buyer_show_url"
              placeholder="可选：脱敏买家秀图片链接"
              @input="submitDirty = true"
            />
            <el-checkbox v-model="row.is_face_privacy_masked">
              人脸与隐私已打码确认
            </el-checkbox>
          </div>
        </div>

        <el-button plain :icon="Plus" @click="addReviewRow">新增评价行</el-button>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="submitDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="submitting"
            data-testid="submit-review-cluster-btn"
            @click="handleSubmitCluster"
          >
            脱敏入库并更新聚类
          </el-button>
        </div>
      </template>
    </el-drawer>

    <ExcelImportDrawer
      v-model="importDrawerVisible"
      title="批量导入多渠道评价 (.xlsx / .csv)"
      description="所有买家昵称、手机号、收货地址将在写入数据库前自动脱敏；格式异常或缺失必填列返回逐行报错。"
      accept=".xlsx,.csv"
      :template-columns="['spu_code', 'channel_code', 'buyer_nick', 'rating', 'content', 'buyer_show_urls']"
      :download-template-handler="downloadReviewsTemplate"
      template-filename="ops_reviews_cluster_template.xlsx"
      :upload-handler="uploadReviewsExcel"
    />
  </div>
</template>

<style scoped>
.review-cluster-panel {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap);
}

.filter-group,
.btn-group,
.covered-chips,
.pii-tags,
.buyer-cell,
.flow-actions-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.popover-filter-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 4px;
}

.style-selector-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.selector-head {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
}

.style-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.style-item {
  width: 100%;
  text-align: left;
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    box-shadow var(--aj-dur-hover) var(--aj-ease-standard);
}

.style-item:hover {
  background-color: var(--aj-surface-hover);
  border-color: var(--aj-line-strong);
}

.style-item.is-active {
  background-color: var(--aj-surface);
  border-color: var(--aj-ink);
  box-shadow: var(--aj-e1);
}

.style-item__name {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.style-item__meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.detail-main-card {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.detail-top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--aj-line);
}

.sentiment-split {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: var(--aj-section-gap);
  align-items: start;
}

.chart-col,
.points-side,
.samples-stack {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.points-group,
.rep-quote-block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pill-cloud {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.points-title {
  font-size: var(--aj-fs-label);
  font-weight: 600;
  color: var(--aj-ink);
}

.point-head,
.look-head,
.draft-review-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.point-tag {
  font-weight: 500;
  color: var(--aj-ink);
}

.point-item {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  font-size: var(--aj-fs-label);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.point-item--ok {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.22);
}

.point-item--danger {
  background-color: var(--aj-fuchsia-tint);
  border-color: rgba(232, 69, 139, 0.22);
}

.rep-quote-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  font-size: var(--aj-fs-label);
  color: var(--aj-ink);
  line-height: 1.6;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.look-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.look-card {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: var(--aj-fs-label);
}

.look-uri {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-2);
  word-break: break-all;
}

.look-caption {
  color: var(--aj-ink);
  line-height: 1.6;
}

.buyer-avatar {
  width: 26px;
  height: 26px;
  border-radius: var(--aj-r-full);
  background-color: #e9e5de;
  color: var(--aj-ink-2);
  font-size: var(--aj-fs-caption);
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.draft-review-card {
  padding: 14px 16px;
  margin-bottom: 12px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.error-banner-red {
  padding: 12px 14px;
  margin-bottom: 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink);
  font-size: var(--aj-fs-label);
}

.sub-line {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

.empty-hint {
  font-size: var(--aj-fs-body);
  color: var(--aj-ink-3);
  text-align: center;
}

.text-ok {
  color: var(--aj-emerald-ink);
}

.text-danger {
  color: var(--aj-fuchsia-ink);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
}

@media (max-width: 1120px) {
  .sentiment-split {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 960px) {
  .look-grid,
  .two-col {
    grid-template-columns: 1fr;
  }
}
</style>
