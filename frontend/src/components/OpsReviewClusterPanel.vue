<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  Check,
  Close,
  Delete,
  Download,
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

const animateEnter = shouldAnimateRouteEnter('page012-reviews')

const CHANNELS: { code: ReviewChannelCode; label: string }[] = [
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const CHANNEL_SEG_OPTIONS: AjSegmentedOption[] = [
  { value: '', label: '全三渠道' },
  { value: 'DOUYIN', label: '抖音' },
  { value: 'TMALL', label: '天猫' },
  { value: 'WECHAT_VIDEO', label: '视频号' },
]

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const insights = ref<ReviewClusterResponse[]>([])
const activeInsight = ref<ReviewClusterResponse | null>(null)
const importDrawerVisible = ref<boolean>(false)

const filters = reactive({
  channel_code: '' as '' | ReviewChannelCode,
  keyword: '',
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
  label: '三渠道爆款评价聚类录入表单',
  isDirty: () => submitDrawerVisible.value && submitDirty.value,
  getDraftPayload: () => ({
    spu_code: clusterForm.spu_code,
    period_code: clusterForm.period_code,
    rows_cnt: clusterForm.rows.length,
  }),
})

// 脱敏评价抽样列定义 (0 成本字段)
const sampleColumns: SmartBizTableColumn[] = [
  { prop: 'channel_code', label: '渠道', width: 96, align: 'center', slotName: 'channelCol' },
  { prop: 'buyer_nick_masked', label: '脱敏买家', width: 145, slotName: 'nickCol' },
  { prop: 'content_masked', label: '脱敏评价正文 (0 明文手机号/地址)', minWidth: 280, slotName: 'contentCol' },
  { prop: 'pii_redacted_types', label: 'PII 脱敏标记', width: 165, slotName: 'piiCol' },
  { prop: 'sentiment', label: '情感状态', width: 138, align: 'center', slotName: 'sentCol' },
]

function asSampleRow(row: Record<string, unknown>): MaskedReviewSample {
  return row as unknown as MaskedReviewSample
}

const sampleTableRows = computed<Record<string, unknown>[]>(
  () => (activeInsight.value?.masked_review_samples ?? []) as unknown as Record<string, unknown>[],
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
    grid: { left: 40, right: 16, top: 34, bottom: 26 },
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
    listError.value = err instanceof Error ? err.message : '加载爆款评价洞察列表失败'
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
      `评价聚类完成：共分析 ${res.total_reviews_cnt} 条评价（已完成 100% 买家 PII 脱敏入库）`,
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
      successSummary: `成功导入并聚类 ${res.total_reviews_cnt} 条脱敏评价（SPU ${res.spu_code}）`,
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
    ElMessage.error('下载三渠道评价导入模板失败')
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
  fetchInsights,
  openSubmitDrawer,
  handleSubmitCluster,
  uploadReviewsExcel,
})
</script>

<template>
  <div class="review-cluster-panel" data-testid="ops-review-cluster-panel">
    <!-- 顶部渠道切换与操作栏 -->
    <section class="aj-panel toolbar-row">
      <div class="filter-group">
        <AjSegmented
          v-model="filters.channel_code"
          :options="CHANNEL_SEG_OPTIONS"
          size="sm"
          aria-label="三渠道筛选"
          data-testid="review-channel-switcher"
          @change="fetchInsights"
        />

        <el-input
          v-model="filters.keyword"
          size="small"
          clearable
          placeholder="按 SPU 货号或款名筛选"
          style="width: 200px"
          @keyup.enter="fetchInsights"
        >
          <template #prefix>
            <el-icon><Search /></el-icon>
          </template>
        </el-input>

        <el-button size="small" plain :icon="Refresh" :loading="loadingList" @click="fetchInsights">
          刷新
        </el-button>
      </div>

      <div class="btn-group">
        <el-button size="small" plain :icon="Download" @click="handleDownloadTemplate">
          下载模板 (.xlsx)
        </el-button>
        <el-button
          v-perm="'ops:reviews:analyze'"
          size="small"
          plain
          :icon="Upload"
          data-testid="open-review-import-btn"
          @click="importDrawerVisible = true"
        >
          导入评价 (.xlsx)
        </el-button>
        <el-button
          v-perm="'ops:reviews:analyze'"
          size="small"
          type="primary"
          :icon="Plus"
          data-testid="open-review-submit-btn"
          @click="openSubmitDrawer"
        >
          运行情感聚类
        </el-button>
      </div>
    </section>

    <el-alert v-if="listError" :title="listError" type="error" show-icon />

    <!-- 洞察报告切换条 -->
    <div v-if="insights.length > 0" class="insight-pills" data-testid="review-insight-list">
      <button
        v-for="item in insights"
        :key="item.insight_id"
        type="button"
        class="insight-pill"
        :class="{ 'is-active': activeInsight?.insight_id === item.insight_id }"
        :data-testid="`select-insight-${item.spu_code}`"
        @click="activeInsight = item"
      >
        <strong class="aj-num">{{ item.spu_code }}</strong>
        <span>{{ item.spu_name }} ({{ item.period_code }})</span>
        <StatusBadge status="success" :label="`好评 ${item.positive_rate_pct}%`" />
      </button>
    </div>

    <!-- 选中报告详情仪表盘 -->
    <template v-if="activeInsight">
      <!-- 4-Card KPI 行：唯一 1 张深炭主卡 + 3 张白卡 -->
      <section class="aj-kpi-grid" aria-label="三渠道评价聚类核心指标">
        <AjKpiCard
          variant="hero"
          label="本期分析评价"
          :value="activeInsight.total_reviews_cnt"
          unit="条"
          :delta="`覆盖：${activeInsight.channels_covered.join(' / ')}`"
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
          label="入库前 PII 脱敏"
          :value="`昵称 ${activeInsight.pii_redaction_summary.masked_nick_cnt} / 手机 ${activeInsight.pii_redaction_summary.masked_phone_cnt}`"
          dot-tone="info"
          :delta="`地址 ${activeInsight.pii_redaction_summary.masked_address_cnt} · 微信 ${activeInsight.pii_redaction_summary.masked_wechat_cnt} · 100% 掩码`"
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

      <!-- 七维情感聚类图表 + 卖点与脱敏买家秀 -->
      <div class="aj-grid-main-aside">
        <div class="aj-panel sub-card">
          <div class="aj-section-head">
            <div>
              <h3 class="aj-section-title">七维度服装评价情感聚类</h3>
              <span class="aj-section-sub">自动归纳面料、版型、尺码、色差与做工维度的正负向原声</span>
            </div>
            <StatusBadge
              v-if="activeInsight.degraded_to_manual"
              status="warning"
              label="AI 10s 超时安全降级（词典规则聚类）"
              data-testid="review-degraded-badge"
            />
          </div>
          <EChartPanel
            :option="clusterChartOption"
            height="250px"
            test-id="review-cluster-chart"
          />
          <p v-if="activeInsight.ai_action_advice" class="advice-text">
            <strong>AI 预检运营建议：</strong>{{ activeInsight.ai_action_advice }}
          </p>
        </div>

        <!-- 《卖点-买家需求清单》 -->
        <div class="aj-panel sub-card" data-testid="selling-pain-list-card">
          <div class="aj-section-head">
            <h3 class="aj-section-title">AI 预检 · 卖点-买家需求清单 (REQ-032)</h3>
            <StatusBadge status="violet" label="AI 预检" />
          </div>

          <div class="two-col">
            <div class="points-col">
              <div class="points-title text-ok">核心卖点</div>
              <div
                v-for="(sp, idx) in activeInsight.selling_points"
                :key="idx"
                class="point-item point-item--ok"
              >
                <div class="point-head">
                  <strong>{{ sp.tag }}</strong>
                  <span class="aj-pill aj-pill--success aj-num">{{ sp.mention_cnt }}次</span>
                </div>
                <div class="sub-line">{{ sp.sample_quotes[0] || sp.theme_label }}</div>
              </div>
              <div v-if="activeInsight.selling_points.length === 0" class="sub-line">暂无正向卖点</div>
            </div>

            <div class="points-col">
              <div class="points-title text-danger">买家痛点与需求</div>
              <div
                v-for="(pp, idx) in activeInsight.buyer_pain_points"
                :key="idx"
                class="point-item point-item--danger"
              >
                <div class="point-head">
                  <strong>{{ pp.tag }}</strong>
                  <span class="aj-pill aj-pill--danger aj-num">{{ pp.mention_cnt }}次</span>
                </div>
                <div class="sub-line">{{ pp.sample_quotes[0] || pp.theme_label }}</div>
              </div>
              <div v-if="activeInsight.buyer_pain_points.length === 0" class="sub-line">暂无集中痛点</div>
            </div>
          </div>
        </div>
      </div>

      <!-- 脱敏买家秀穿搭墙 -->
      <section
        v-if="activeInsight.masked_look_imgs.length > 0"
        class="aj-panel sub-card"
        data-testid="masked-look-gallery"
      >
        <div class="aj-section-head">
          <div>
            <h3 class="aj-section-title">三渠道脱敏买家秀穿搭墙</h3>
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
                <span>{{ img.is_face_privacy_masked ? '面部隐私已打码 · 人脸隐私已打码' : '待复核打码' }}</span>
              </span>
            </div>
            <div class="look-uri aj-mono">{{ img.img_url }}</div>
            <div class="sub-line">
              买家：<strong>{{ img.buyer_nick_masked }}</strong> · 点赞 <span class="aj-num">{{ img.likes_cnt }}</span>
            </div>
            <div v-if="img.caption_masked" class="look-caption">{{ img.caption_masked }}</div>
          </div>
        </div>
      </section>

      <!-- 脱敏评价抽样明细表 -->
      <section class="aj-panel sub-card">
        <div class="aj-section-head">
          <h3 class="aj-section-title">脱敏评价抽样明细</h3>
          <span class="aj-section-sub">全部买家昵称、手机号、收货地址入库前已 100% 掩码</span>
        </div>
        <SmartBizTable
          :data="sampleTableRows"
          :columns="sampleColumns"
          density="compact"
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
                {{ pt }}
              </span>
              <span v-if="asSampleRow(row).pii_redacted_types.length === 0" class="sub-line">无敏感词</span>
            </div>
          </template>
          <template #sentCol="{ row }">
            <StatusBadge
              :status="sentimentBadgeStatus(asSampleRow(row).sentiment)"
              :label="`${asSampleRow(row).sentiment} · ${asSampleRow(row).rating}★`"
            />
          </template>
        </SmartBizTable>
      </section>
    </template>
    <div v-else class="aj-panel empty-hint">
      暂无爆款评价洞察报告，请点击「导入评价 (.xlsx)」或「运行情感聚类」。
    </div>

    <!-- 录入评价聚类抽屉 -->
    <el-drawer
      v-model="submitDrawerVisible"
      title="录入三渠道爆款评价并执行 AI 脱敏聚类 (API-028 SELF_CLUSTER)"
      size="580px"
      data-testid="review-cluster-drawer"
    >
      <div v-if="submit42218Error" class="error-banner-red" data-testid="review-42218-banner">
        <strong>42218 评价渠道/货号映射不一致：</strong>{{ submit42218Error }}
      </div>
      <el-alert
        v-if="submitGeneralError"
        :title="submitGeneralError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />

      <el-form label-position="top" size="small">
        <div class="two-col">
          <el-form-item label="标准货号 SPU" required>
            <el-input
              v-model="clusterForm.spu_code"
              placeholder="如 SPU-2026AW-088"
              data-testid="cluster-spu-input"
              @input="submitDirty = true"
            />
          </el-form-item>
          <el-form-item label="归集周期 (如 2026-W52)">
            <el-input v-model="clusterForm.period_code" @input="submitDirty = true" />
          </el-form-item>
        </div>

        <div v-for="(row, idx) in clusterForm.rows" :key="idx" class="draft-review-card">
          <div class="draft-review-head">
            <strong>评价 #{{ idx + 1 }}</strong>
            <el-button
              v-if="clusterForm.rows.length > 1"
              :icon="Delete"
              circle
              plain
              type="danger"
              size="small"
              @click="removeReviewRow(idx)"
            />
          </div>
          <div class="two-col">
            <el-select v-model="row.channel_code" size="small" @change="submitDirty = true">
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
            <el-input
              v-model="row.buyer_nick"
              size="small"
              placeholder="买家昵称（入库前自动脱敏）"
              @input="submitDirty = true"
            />
          </div>
          <el-input
            v-model="row.content"
            type="textarea"
            :rows="2"
            size="small"
            placeholder="评价内容（系统入库前自动抹除手机号/地址/微信号）"
            :data-testid="`cluster-review-content-${idx}`"
            @input="submitDirty = true"
          />
          <div class="two-col">
            <el-input
              v-model="row.buyer_show_url"
              size="small"
              placeholder="可选：脱敏买家秀图片 URL"
              @input="submitDirty = true"
            />
            <el-checkbox v-model="row.is_face_privacy_masked" size="small">
              人脸/隐私已打码确认
            </el-checkbox>
          </div>
        </div>

        <el-button size="small" plain :icon="Plus" @click="addReviewRow">新增评价行</el-button>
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
            脱敏入库并执行聚类
          </el-button>
        </div>
      </template>
    </el-drawer>

    <ExcelImportDrawer
      v-model="importDrawerVisible"
      title="批量导入三渠道爆款评价 (.xlsx / .csv)"
      description="所有买家昵称、手机号、收货地址将在写入数据库前自动 100% 脱敏；格式异常或缺失必填列返回 42202 逐行定位。"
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
  gap: var(--aj-gap);
}

.toolbar-row,
.point-head,
.look-head,
.draft-review-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group,
.insight-pills,
.pii-tags,
.buyer-cell {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.insight-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 12px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  color: var(--aj-ink);
  font-size: 12.5px;
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    box-shadow var(--aj-dur-hover) var(--aj-ease-standard);
}

.insight-pill.is-active {
  border-color: var(--aj-ink);
  box-shadow: var(--aj-e1);
}

.sub-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.advice-text {
  margin: 0;
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  font-size: 12.5px;
  color: var(--aj-ink-2);
  line-height: 1.55;
}

.points-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.points-title {
  font-size: 12.5px;
  font-weight: 600;
}

.point-item {
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  font-size: 12.5px;
  border: 1px solid var(--aj-line);
}

.point-item--ok {
  background-color: var(--aj-emerald-tint);
  border-color: rgba(0, 166, 126, 0.22);
}

.point-item--danger {
  background-color: var(--aj-fuchsia-tint);
  border-color: rgba(232, 69, 139, 0.22);
}

.look-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.look-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.look-uri {
  font-size: 11.5px;
  color: var(--aj-ink-2);
  word-break: break-all;
}

.look-caption {
  color: var(--aj-ink);
  line-height: 1.5;
}

.buyer-avatar {
  width: 24px;
  height: 24px;
  border-radius: var(--aj-r-full);
  background-color: #e9e5de;
  color: var(--aj-ink-2);
  font-size: 11.5px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.draft-review-card {
  padding: 10px 12px;
  margin-bottom: 10px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.error-banner-red {
  padding: 10px 12px;
  margin-bottom: 10px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink);
  font-size: 12.5px;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.empty-hint {
  font-size: 13px;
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
  gap: 8px;
}

@media (max-width: 960px) {
  .look-grid,
  .two-col {
    grid-template-columns: 1fr;
  }
}
</style>
