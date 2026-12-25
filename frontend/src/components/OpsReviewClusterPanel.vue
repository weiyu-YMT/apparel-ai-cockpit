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
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const CHANNELS: { code: ReviewChannelCode; label: string }[] = [
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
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
  { prop: 'channel_code', label: '来源渠道', width: 112, align: 'center', slotName: 'channelCol' },
  { prop: 'buyer_nick_masked', label: '脱敏买家昵称', width: 135, slotName: 'nickCol' },
  { prop: 'sentiment', label: '情感倾向 / 评分', width: 128, align: 'center', slotName: 'sentCol' },
  { prop: 'content_masked', label: '脱敏评价原文 (0 明文手机号/地址)', minWidth: 280, slotName: 'contentCol' },
  { prop: 'pii_redacted_types', label: 'PII 脱敏标记', width: 165, slotName: 'piiCol' },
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
    tooltip: { trigger: 'axis' },
    legend: { data: ['正向提及', '负向吐槽'], top: 4 },
    grid: { left: 40, right: 20, top: 36, bottom: 28 },
    xAxis: { type: 'category', data: labels },
    yAxis: { type: 'value', minInterval: 1 },
    series: [
      { name: '正向提及', type: 'bar', data: posSeries, itemStyle: { color: '#16a34a' } },
      { name: '负向吐槽', type: 'bar', data: negSeries, itemStyle: { color: '#dc2626' } },
    ],
  }
})

function channelLabel(code: string): string {
  return CHANNELS.find((c) => c.code === code)?.label ?? code
}

function sentimentTagType(s: string): 'success' | 'danger' | 'info' {
  if (s === 'POSITIVE') {
    return 'success'
  }
  if (s === 'NEGATIVE') {
    return 'danger'
  }
  return 'info'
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
    <div class="toolbar-row">
      <div class="filter-group">
        <el-radio-group
          v-model="filters.channel_code"
          size="small"
          data-testid="review-channel-switcher"
          @change="fetchInsights"
        >
          <el-radio-button value="">全三渠道</el-radio-button>
          <el-radio-button value="DOUYIN">抖音</el-radio-button>
          <el-radio-button value="TMALL">天猫</el-radio-button>
          <el-radio-button value="WECHAT_VIDEO">视频号</el-radio-button>
        </el-radio-group>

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
          type="primary"
          :icon="Upload"
          data-testid="open-review-import-btn"
          @click="importDrawerVisible = true"
        >
          批量导入评价 (.xlsx)
        </el-button>
        <el-button
          v-perm="'ops:reviews:analyze'"
          size="small"
          type="primary"
          :icon="Plus"
          data-testid="open-review-submit-btn"
          @click="openSubmitDrawer"
        >
          录入并 AI 聚类分析
        </el-button>
      </div>
    </div>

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
        <strong class="mono">{{ item.spu_code }}</strong>
        <span>{{ item.spu_name }} ({{ item.period_code }})</span>
        <el-tag size="small" type="success" effect="plain">好评 {{ item.positive_rate_pct }}%</el-tag>
      </button>
    </div>

    <!-- 选中报告详情仪表盘 -->
    <template v-if="activeInsight">
      <div class="kpi-grid">
        <div class="kpi-card">
          <span class="kpi-label">分析评价总数</span>
          <strong class="kpi-val mono">{{ activeInsight.total_reviews_cnt }}</strong>
          <span class="sub-line">覆盖：{{ activeInsight.channels_covered.join(' / ') }}</span>
        </div>
        <div class="kpi-card kpi-card--ok">
          <span class="kpi-label">正向好评率</span>
          <strong class="kpi-val mono">{{ activeInsight.positive_rate_pct }}%</strong>
          <span class="sub-line">好评 {{ activeInsight.positive_cnt }} · 中评 {{ activeInsight.neutral_cnt }}</span>
        </div>
        <div class="kpi-card kpi-card--danger">
          <span class="kpi-label">负向差评率</span>
          <strong class="kpi-val mono">{{ activeInsight.negative_rate_pct }}%</strong>
          <span class="sub-line">差评 {{ activeInsight.negative_cnt }} 条</span>
        </div>
        <div class="kpi-card kpi-card--shield" data-testid="pii-redaction-summary-card">
          <span class="kpi-label">买家隐私 100% 脱敏入库 (红线 #1)</span>
          <strong class="kpi-val mono">
            昵称 {{ activeInsight.pii_redaction_summary.masked_nick_cnt }} / 手机
            {{ activeInsight.pii_redaction_summary.masked_phone_cnt }}
          </strong>
          <span class="sub-line">
            地址 {{ activeInsight.pii_redaction_summary.masked_address_cnt }} · 微信
            {{ activeInsight.pii_redaction_summary.masked_wechat_cnt }}
          </span>
        </div>
      </div>

      <!-- 主题聚类 ECharts 柱状图 + AI 动作建议 -->
      <div class="chart-and-advice">
        <div class="sub-card">
          <div class="sub-head">
            <strong>七大服装维度情感聚类分布</strong>
            <el-tag
              v-if="activeInsight.degraded_to_manual"
              type="warning"
              effect="dark"
              size="small"
              data-testid="review-degraded-badge"
            >
              AI 10s 超时安全降级（词典规则聚类）
            </el-tag>
          </div>
          <EChartPanel
            :option="clusterChartOption"
            height="240px"
            test-id="review-cluster-chart"
          />
          <p v-if="activeInsight.ai_action_advice" class="advice-text">
            <strong>运营提炼建议：</strong>{{ activeInsight.ai_action_advice }}
          </p>
        </div>

        <!-- 《卖点-买家需求清单》 -->
        <div class="sub-card" data-testid="selling-pain-list-card">
          <div class="sub-head">
            <strong>《卖点-买家需求清单》(REQ-032)</strong>
          </div>
          <div class="two-col">
            <div class="points-col">
              <div class="points-title text-ok">核心卖点 (Top Selling Points)</div>
              <div
                v-for="(sp, idx) in activeInsight.selling_points"
                :key="idx"
                class="point-item point-item--ok"
              >
                <div class="point-head">
                  <strong>{{ sp.tag }}</strong>
                  <el-tag size="small" type="success" effect="plain">{{ sp.mention_cnt }}次</el-tag>
                </div>
                <div class="sub-line">{{ sp.sample_quotes[0] || sp.theme_label }}</div>
              </div>
              <div v-if="activeInsight.selling_points.length === 0" class="sub-line">暂无正向卖点</div>
            </div>

            <div class="points-col">
              <div class="points-title text-danger">买家痛点与需求 (Buyer Pain Points)</div>
              <div
                v-for="(pp, idx) in activeInsight.buyer_pain_points"
                :key="idx"
                class="point-item point-item--danger"
              >
                <div class="point-head">
                  <strong>{{ pp.tag }}</strong>
                  <el-tag size="small" type="danger" effect="plain">{{ pp.mention_cnt }}次</el-tag>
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
        class="sub-card"
        data-testid="masked-look-gallery"
      >
        <div class="sub-head">
          <strong>三渠道脱敏买家秀穿搭墙 (共 {{ activeInsight.masked_look_imgs.length }} 张 · 隐私打码保护)</strong>
        </div>
        <div class="look-grid">
          <div
            v-for="(img, idx) in activeInsight.masked_look_imgs"
            :key="`${img.img_url}-${idx}`"
            class="look-card"
          >
            <div class="look-head">
              <el-tag size="small" effect="plain">{{ channelLabel(img.channel_code) }}</el-tag>
              <el-tag
                :type="img.is_face_privacy_masked ? 'success' : 'warning'"
                effect="dark"
                size="small"
                data-testid="look-privacy-badge"
              >
                <el-icon><Lock /></el-icon>
                {{ img.is_face_privacy_masked ? '人脸隐私已打码' : '待复核打码' }}
              </el-tag>
            </div>
            <div class="look-uri mono">{{ img.img_url }}</div>
            <div class="sub-line">
              买家：<strong>{{ img.buyer_nick_masked }}</strong> · 点赞 {{ img.likes_cnt }}
            </div>
            <div v-if="img.caption_masked" class="look-caption">{{ img.caption_masked }}</div>
          </div>
        </div>
      </section>

      <!-- 脱敏评价抽样明细表 -->
      <section class="sub-card">
        <div class="sub-head">
          <strong>脱敏评价原文抽样明细（全部昵称/手机号/收货地址入库前已脱敏）</strong>
        </div>
        <SmartBizTable
          :data="sampleTableRows"
          :columns="sampleColumns"
          row-key="review_id"
          data-testid="masked-reviews-table"
        >
          <template #channelCol="{ row }">
            <el-tag size="small" effect="plain">{{ channelLabel(asSampleRow(row).channel_code) }}</el-tag>
          </template>
          <template #nickCol="{ row }">
            <span class="mono">{{ asSampleRow(row).buyer_nick_masked }}</span>
          </template>
          <template #sentCol="{ row }">
            <el-tag :type="sentimentTagType(asSampleRow(row).sentiment)" size="small" effect="dark">
              {{ asSampleRow(row).sentiment }} · {{ asSampleRow(row).rating }}★
            </el-tag>
          </template>
          <template #contentCol="{ row }">
            <span>{{ asSampleRow(row).content_masked }}</span>
          </template>
          <template #piiCol="{ row }">
            <div class="pii-tags">
              <el-tag
                v-for="pt in asSampleRow(row).pii_redacted_types"
                :key="pt"
                size="small"
                type="success"
                effect="plain"
              >
                {{ pt }}
              </el-tag>
              <span v-if="asSampleRow(row).pii_redacted_types.length === 0" class="sub-line">无敏感词</span>
            </div>
          </template>
        </SmartBizTable>
      </section>
    </template>
    <div v-else class="empty-hint">暂无爆款评价洞察报告，请点击【批量导入评价】或【录入并 AI 聚类分析】。</div>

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
      :upload-handler="uploadReviewsExcel"
    />
  </div>
</template>

<style scoped>
.review-cluster-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.toolbar-row,
.sub-head,
.point-head,
.look-head,
.draft-review-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.filter-group,
.btn-group,
.insight-pills,
.pii-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.insight-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  font-size: 12px;
  cursor: pointer;
}

.insight-pill.is-active {
  border-color: #2563eb;
  background: #eff6ff;
}

.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}

.kpi-card {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
}

.kpi-card--ok {
  border-left: 4px solid #16a34a;
}

.kpi-card--danger {
  border-left: 4px solid #dc2626;
}

.kpi-card--shield {
  border-left: 4px solid #2563eb;
  background: #f0f9ff;
}

.kpi-label {
  font-size: 12px;
  color: #64748b;
}

.kpi-val {
  font-size: 18px;
  font-weight: 700;
  color: #0f172a;
}

.chart-and-advice,
.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.sub-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
}

.advice-text {
  margin: 0;
  font-size: 12px;
  color: #1e293b;
}

.points-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.points-title {
  font-size: 12px;
  font-weight: 700;
}

.point-item {
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 12px;
  border: 1px solid #e2e8f0;
}

.point-item--ok {
  background: #f0fdf4;
  border-color: #bbf7d0;
}

.point-item--danger {
  background: #fef2f2;
  border-color: #fecaca;
}

.look-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.look-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}

.look-uri {
  font-size: 11px;
  color: #334155;
  word-break: break-all;
}

.look-caption {
  color: #0f172a;
}

.draft-review-card {
  padding: 10px;
  margin-bottom: 10px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.error-banner-red {
  padding: 9px 12px;
  margin-bottom: 10px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #f87171;
  color: #991b1b;
  font-size: 12px;
}

.sub-line {
  font-size: 12px;
  color: #64748b;
}

.empty-hint {
  font-size: 13px;
  color: #64748b;
  padding: 14px 0;
}

.text-ok {
  color: #15803d;
}

.text-danger {
  color: #dc2626;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
