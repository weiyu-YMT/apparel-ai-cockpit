<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  CopyDocument,
  Delete,
  Edit,
  Plus,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { ECBasicOption } from 'echarts/types/dist/shared'
import { COMPETITOR_WHITELIST } from '@/api/reports'
import {
  clusterAndBenchmarkReviews,
  listKnowledgeBase,
  listReviewInsights,
  operateTeamProgressOrKnowledge,
  patrolKnowledgeSopGap,
  reuseKnowledgeEntry,
  type KnowledgeBaseSummary,
  type KnowledgeCategory,
  type KnowledgeEntryItem,
  type ReviewBenchmarkDiffItem,
  type ReviewChannelCode,
  type ReviewClusterResponse,
  type SopGapItem,
} from '@/api/opsInsightProgress'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { buildAjBarGradient, buildAjTooltip } from '@/utils/ajCharts'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime } from '@/utils/crossPageFlows'

const props = withDefaults(
  defineProps<{
    initialKeyword?: string
  }>(),
  {
    initialKeyword: '',
  },
)

interface ReviewDraftRow {
  channel_code: ReviewChannelCode
  buyer_nick: string
  rating: number
  content: string
}

const COMMON_RULE_CODES = [
  'CHK-005',
  'CHK-009',
  'CHK-010',
  'CHK-011',
  'CHK-013',
  'CHK-014',
  'CHK-017',
  'CHK-018',
  'CHK-021',
  'CHK-022',
  'CHK-032',
  'CHK-036',
  'CHK-044',
  'CHK-048',
]

const CHANNEL_OPTIONS: { code: ReviewChannelCode; label: string }[] = [
  { code: 'TMALL', label: '天猫' },
  { code: 'DOUYIN', label: '抖音' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书' },
]

const KB_CAT_SEG_OPTIONS: AjSegmentedOption[] = [
  { value: '', label: '全部' },
  { value: 'SOP_REVIEW', label: '复盘 SOP' },
  { value: 'WEEKLY_SELLING_POINT', label: '每周新品卖点' },
  { value: 'AI_PROMPT_TEMPLATE', label: '提示词库' },
]

const CATEGORY_LABELS: Record<string, string> = {
  SOP_REVIEW: '复盘 SOP',
  KNOWLEDGE_SOP: '复盘 SOP',
  WEEKLY_SELLING_POINT: '每周新品卖点',
  WEEKLY_NEW_SELLING_PT: '每周新品卖点',
  AI_PROMPT_TEMPLATE: '提示词库',
}

const authStore = useAuthStore()
const canReadReviews = computed<boolean>(() =>
  authStore.hasPerm(['ops:reviews:analyze', 'ops:reviews:read']),
)
const canAnalyzeReviews = computed<boolean>(() => authStore.hasPerm('ops:reviews:analyze'))
const canWriteKnowledge = computed<boolean>(() => authStore.hasPerm('ops:knowledge:write'))
const canReadKnowledge = computed<boolean>(() =>
  authStore.hasPerm(['ops:knowledge:write', 'ops:reviews:read', 'ops:reviews:analyze']),
)

// =========================================================================
// Section A: 竞品评价差评对标
// =========================================================================
const benchLoading = ref<boolean>(false)
const benchError = ref<string>('')
const benchHistory = ref<ReviewClusterResponse[]>([])
const activeBench = ref<ReviewClusterResponse | null>(null)
const benchCollapsed = ref<boolean>(false)

const benchDrawerVisible = ref<boolean>(false)
const benchSubmitting = ref<boolean>(false)
const benchDirty = ref<boolean>(false)
const benchFormError = ref<string>('')

const benchForm = reactive({
  spu_code: 'SPU-2026AW-088',
  competitor_brand: 'JNBY',
  period_code: '2026-W52',
  publish_now: true,
  self_reviews: [
    {
      channel_code: 'TMALL' as ReviewChannelCode,
      buyer_nick: '买家小陈',
      rating: 2,
      content: '拉链卡顿拉不上，线头也比较多',
    },
  ] as ReviewDraftRow[],
  competitor_reviews: [
    {
      channel_code: 'TMALL' as ReviewChannelCode,
      buyer_nick: '竞品买家A',
      rating: 5,
      content: '版型很正，面料顺滑做工精致',
    },
  ] as ReviewDraftRow[],
})

const benchUnsavedGuard = useUnsavedGuard({
  formKey: 'page012:competitor-benchmark-draft',
  label: '竞品评价差评对标草稿',
  isDirty: () => benchDrawerVisible.value && benchDirty.value,
  getDraftPayload: () => ({
    spu_code: benchForm.spu_code,
    competitor_brand: benchForm.competitor_brand,
    period_code: benchForm.period_code,
    self_reviews: benchForm.self_reviews,
    competitor_reviews: benchForm.competitor_reviews,
  }),
})

const diffTableColumns: SmartBizTableColumn[] = [
  { prop: 'theme_label', label: '体验维度', width: 155, slotName: 'dimLabel' },
  { prop: 'self_neg_rate_pct', label: '我方差评率', width: 125, align: 'right', slotName: 'selfNeg' },
  { prop: 'comp_neg_rate_pct', label: '竞品差评率', width: 125, align: 'right', slotName: 'compNeg' },
  { prop: 'diff_pp', label: '差值', width: 110, align: 'right', slotName: 'diffPp' },
  { prop: 'diagnosis', label: '对标诊断结论', minWidth: 155, slotName: 'diagTag' },
  { prop: 'quotes', label: '脱敏原声证据', minWidth: 225, slotName: 'quotesCol' },
]

const benchDiffRows = computed<Record<string, unknown>[]>(
  () => (activeBench.value?.benchmark_diffs ?? []) as unknown as Record<string, unknown>[],
)

function asDiffRow(row: Record<string, unknown>): ReviewBenchmarkDiffItem {
  return row as unknown as ReviewBenchmarkDiffItem
}

const benchChartOption = computed<ECBasicOption | null>(() => {
  const diffs = activeBench.value?.benchmark_diffs ?? []
  if (diffs.length === 0) {
    return null
  }
  return {
    tooltip: buildAjTooltip(),
    legend: {
      data: ['我方差评率 (%)', '竞品差评率 (%)'],
      top: 0,
      right: 4,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 48, right: 16, top: 36, bottom: 28 },
    xAxis: {
      type: 'category',
      data: diffs.map((d) => d.theme_label),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      name: '差评率 %',
      nameTextStyle: { color: '#78736B', fontSize: 12 },
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', width: 1 } },
    },
    series: [
      {
        name: '我方差评率 (%)',
        type: 'bar',
        barMaxWidth: 24,
        data: diffs.map((d) => Number(d.self_neg_rate_pct || 0)),
        itemStyle: {
          color: buildAjBarGradient('#E8458B'),
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: '竞品差评率 (%)',
        type: 'bar',
        barMaxWidth: 24,
        data: diffs.map((d) => Number(d.comp_neg_rate_pct || 0)),
        itemStyle: {
          color: buildAjBarGradient('#2D5BFF', 0.6, 0.45),
          borderRadius: [6, 6, 0, 0],
        },
      },
    ],
  }
})

async function fetchBenchHistory(): Promise<void> {
  benchLoading.value = true
  benchError.value = ''
  try {
    const res = await listReviewInsights({
      insight_type: 'COMPETITOR_EVAL_BENCH',
      page: 1,
      page_size: 20,
    })
    benchHistory.value = res.records
    if (!activeBench.value && res.records.length > 0) {
      activeBench.value = res.records[0] ?? null
    }
  } catch (err: unknown) {
    benchError.value = err instanceof Error ? err.message : '加载竞品评价对标历史失败'
  } finally {
    benchLoading.value = false
  }
}

function openBenchDrawer(): void {
  benchFormError.value = ''
  benchDirty.value = false
  benchDrawerVisible.value = true
}

function addBenchReviewRow(target: 'self' | 'comp'): void {
  const row: ReviewDraftRow = {
    channel_code: 'TMALL',
    buyer_nick: target === 'self' ? '我方买家' : '竞品买家',
    rating: target === 'self' ? 2 : 5,
    content: '',
  }
  if (target === 'self') {
    benchForm.self_reviews.push(row)
  } else {
    benchForm.competitor_reviews.push(row)
  }
  benchDirty.value = true
}

function removeBenchReviewRow(target: 'self' | 'comp', idx: number): void {
  const list = target === 'self' ? benchForm.self_reviews : benchForm.competitor_reviews
  if (list.length <= 1) {
    return
  }
  list.splice(idx, 1)
  benchDirty.value = true
}

async function handleSubmitBenchmark(): Promise<void> {
  benchFormError.value = ''
  const spu = benchForm.spu_code.trim()
  if (!spu) {
    benchFormError.value = '请填写对标 SPU 货号'
    return
  }
  const compReviews = benchForm.competitor_reviews
    .filter((r) => r.content.trim())
    .map((r) => ({
      channel_code: r.channel_code,
      buyer_nick: r.buyer_nick.trim() || '匿名买家',
      rating: r.rating,
      content: r.content.trim(),
    }))
  const selfReviews = benchForm.self_reviews
    .filter((r) => r.content.trim())
    .map((r) => ({
      channel_code: r.channel_code,
      buyer_nick: r.buyer_nick.trim() || '匿名买家',
      rating: r.rating,
      content: r.content.trim(),
    }))
  if (compReviews.length === 0) {
    benchFormError.value = '请至少填写 1 条竞品评价样本'
    return
  }

  const matchedBenchVersion =
    activeBench.value &&
    activeBench.value.spu_code === spu &&
    activeBench.value.competitor_brand === benchForm.competitor_brand &&
    activeBench.value.period_code === benchForm.period_code.trim()
      ? activeBench.value.version
      : undefined

  benchSubmitting.value = true
  try {
    const res = await clusterAndBenchmarkReviews(
      {
        mode: 'COMPETITOR_BENCHMARK',
        spu_code: spu,
        period_code: benchForm.period_code.trim() || undefined,
        competitor_brand: benchForm.competitor_brand,
        self_reviews_payload: selfReviews,
        competitor_reviews_payload: compReviews,
        publish_now: benchForm.publish_now,
        version: matchedBenchVersion,
      },
      {
        onConflictResolved: (resolved) => {
          activeBench.value = resolved
          benchCollapsed.value = false
          benchDirty.value = false
          benchDrawerVisible.value = false
          void fetchBenchHistory()
        },
        onConflictAdopted: () => {
          benchDrawerVisible.value = false
          void fetchBenchHistory()
        },
      },
    )
    activeBench.value = res
    benchCollapsed.value = false
    benchDirty.value = false
    benchUnsavedGuard.clearSavedDraft()
    benchDrawerVisible.value = false
    if (res.chk005_ticket_no) {
      ElMessage.warning(
        `检出我方独有集中差评，已派发联席复盘工单：${res.chk005_ticket_no}`,
      )
    } else {
      ElMessage.success('竞品评价差评对标分析完成（买家隐私已入库前脱敏）')
    }
    await fetchBenchHistory()
  } catch (err: unknown) {
    benchFormError.value = err instanceof Error ? err.message : '执行竞品评价对标失败'
  } finally {
    benchSubmitting.value = false
  }
}

// =========================================================================
// Section B: 运营知识库与 30 天 SOP 缺口巡检
// =========================================================================
const kbLoading = ref<boolean>(false)
const kbError = ref<string>('')
const kbEntries = ref<KnowledgeEntryItem[]>([])
const kbTotal = ref<number>(0)
const kbSummary = ref<KnowledgeBaseSummary>({
  total_cnt: 0,
  sop_review_cnt: 0,
  weekly_selling_point_cnt: 0,
  ai_prompt_cnt: 0,
  total_reuse_cnt: 0,
})

const kbFilters = reactive({
  category: '' as KnowledgeCategory | '',
  keyword: props.initialKeyword || '',
  page: 1,
  page_size: 20,
})

const patrolLoading = ref<boolean>(false)
const patrolSopGaps = ref<SopGapItem[]>([])
const patrolTickets = ref<string[]>([])
const hasPatrolledSop = ref<boolean>(false)
const sopGapCollapsed = ref<boolean>(false)

const kbDrawerVisible = ref<boolean>(false)
const kbSubmitting = ref<boolean>(false)
const kbDirty = ref<boolean>(false)
const kbFormError = ref<string>('')

const kbForm = reactive({
  record_id: null as number | null,
  version: null as number | null,
  knowledge_category: 'SOP_REVIEW' as KnowledgeCategory,
  title: '',
  tags_text: '',
  linked_rule_codes: [] as string[],
  applicable_channels: ['TMALL', 'DOUYIN'] as ReviewChannelCode[],
  spu_code: '',
  content_markdown: '',
})

const kbUnsavedGuard = useUnsavedGuard({
  formKey: 'page012:knowledge-base-editor',
  label: '运营知识库条目编辑草稿',
  isDirty: () => kbDrawerVisible.value && kbDirty.value,
  getDraftPayload: () => ({
    record_id: kbForm.record_id,
    knowledge_category: kbForm.knowledge_category,
    title: kbForm.title,
    linked_rule_codes: kbForm.linked_rule_codes,
    content_markdown: kbForm.content_markdown,
  }),
})

function categoryLabel(cat: string): string {
  return CATEGORY_LABELS[cat] ?? cat
}

function categoryBadgeStatus(cat: string): BadgeStatus {
  if (cat === 'SOP_REVIEW' || cat === 'KNOWLEDGE_SOP') {
    return 'info'
  }
  if (cat === 'WEEKLY_SELLING_POINT' || cat === 'WEEKLY_NEW_SELLING_PT') {
    return 'success'
  }
  return 'violet'
}

async function fetchKnowledgeBase(): Promise<void> {
  kbLoading.value = true
  kbError.value = ''
  try {
    const res = await listKnowledgeBase({
      category: kbFilters.category || undefined,
      keyword: kbFilters.keyword || undefined,
      page: kbFilters.page,
      page_size: kbFilters.page_size,
    })
    kbEntries.value = res.records
    kbTotal.value = res.total
    kbSummary.value = res.summary
  } catch (err: unknown) {
    kbError.value = err instanceof Error ? err.message : '加载运营知识库失败'
  } finally {
    kbLoading.value = false
  }
}

function handleSearchKnowledge(): void {
  kbFilters.page = 1
  void fetchKnowledgeBase()
}

function openCreateKnowledgeDrawer(prefill?: {
  category?: KnowledgeCategory
  title?: string
  linked_rule_codes?: string[]
  content_markdown?: string
}): void {
  kbFormError.value = ''
  kbDirty.value = false
  kbForm.record_id = null
  kbForm.version = null
  kbForm.knowledge_category = prefill?.category ?? 'SOP_REVIEW'
  kbForm.title = prefill?.title ?? ''
  kbForm.tags_text = prefill?.linked_rule_codes?.join(', ') ?? ''
  kbForm.linked_rule_codes = prefill?.linked_rule_codes ? [...prefill.linked_rule_codes] : []
  kbForm.applicable_channels = ['TMALL', 'DOUYIN']
  kbForm.spu_code = ''
  kbForm.content_markdown = prefill?.content_markdown ?? ''
  kbDrawerVisible.value = true
}

function openEditKnowledgeDrawer(item: KnowledgeEntryItem): void {
  kbFormError.value = ''
  kbDirty.value = false
  kbForm.record_id = item.record_id
  kbForm.version = item.version
  kbForm.knowledge_category =
    item.knowledge_category === 'WEEKLY_SELLING_POINT' ||
    item.knowledge_category === 'WEEKLY_NEW_SELLING_PT'
      ? 'WEEKLY_SELLING_POINT'
      : item.knowledge_category === 'AI_PROMPT_TEMPLATE'
        ? 'AI_PROMPT_TEMPLATE'
        : 'SOP_REVIEW'
  kbForm.title = item.title
  kbForm.tags_text = item.tags.join(', ')
  kbForm.linked_rule_codes = [...item.linked_rule_codes]
  kbForm.applicable_channels = item.applicable_channels.filter((c): c is ReviewChannelCode =>
    ['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'].includes(c),
  )
  kbForm.spu_code = item.spu_code ?? ''
  kbForm.content_markdown = item.content_markdown
  kbDrawerVisible.value = true
}

function handlePrefillSopFromGap(gap: SopGapItem): void {
  openCreateKnowledgeDrawer({
    category: 'SOP_REVIEW',
    title: `${gap.rule_code} 高频异常复盘与防再发标准 SOP（近 ${gap.window_days} 天触发 ${gap.repeat_cnt} 次）`,
    linked_rule_codes: [gap.rule_code],
    content_markdown: `1. 触发背景：${gap.rule_code}（${gap.rule_desc}）近 ${gap.window_days} 天在 ${gap.dept_name} 重复发生 ${gap.repeat_cnt} 次。\n2. 根因排查清单：\n3. 标准化防呆动作与执行人：`,
  })
}

async function handleSaveKnowledge(action: 'SAVE_DRAFT' | 'PUBLISH'): Promise<void> {
  kbFormError.value = ''
  if (!kbForm.title.trim()) {
    kbFormError.value = '请填写知识条目标题'
    return
  }
  if (!kbForm.content_markdown.trim()) {
    kbFormError.value = '请填写知识沉淀正文内容'
    return
  }
  const tags = kbForm.tags_text
    .split(/[,，、;\s]+/)
    .map((t) => t.trim())
    .filter(Boolean)

  kbSubmitting.value = true
  try {
    await operateTeamProgressOrKnowledge(
      {
        domain: 'KNOWLEDGE_BASE',
        action,
        record_id: kbForm.record_id,
        knowledge_category: kbForm.knowledge_category,
        title: kbForm.title.trim(),
        content_markdown: kbForm.content_markdown.trim(),
        tags,
        linked_rule_codes: kbForm.linked_rule_codes,
        applicable_channels: kbForm.applicable_channels,
        spu_code: kbForm.spu_code.trim() || null,
        version: kbForm.record_id ? kbForm.version : undefined,
      },
      {
        onConflictResolved: () => {
          kbDirty.value = false
          kbDrawerVisible.value = false
          void fetchKnowledgeBase()
        },
        onConflictAdopted: () => {
          kbDrawerVisible.value = false
          void fetchKnowledgeBase()
        },
      },
    )
    kbDirty.value = false
    kbUnsavedGuard.clearSavedDraft()
    kbDrawerVisible.value = false
    ElMessage.success(action === 'PUBLISH' ? '运营知识条目已发布入库' : '知识草稿已暂存')
    await fetchKnowledgeBase()
  } catch (err: unknown) {
    kbFormError.value = err instanceof Error ? err.message : '保存知识条目失败'
  } finally {
    kbSubmitting.value = false
  }
}

async function copyText(text: string): Promise<void> {
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text)
    return
  }
  if (typeof document !== 'undefined') {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    if (typeof document.execCommand === 'function') {
      document.execCommand('copy')
    }
    document.body.removeChild(ta)
  }
}

async function handleReuseKnowledge(item: KnowledgeEntryItem): Promise<void> {
  try {
    await copyText(item.content_markdown)
  } catch {
    // 忽略无剪贴板权限环境，继续记录复用次数
  }
  try {
    const updated = await reuseKnowledgeEntry(item.record_id)
    kbEntries.value = kbEntries.value.map((row) =>
      row.record_id === updated.record_id ? updated : row,
    )
    kbSummary.value = {
      ...kbSummary.value,
      total_reuse_cnt: kbSummary.value.total_reuse_cnt + 1,
    }
    ElMessage.success(`已复制并记录复用（累计 ${updated.reuse_count} 次）`)
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '记录知识复用次数失败')
  }
}

async function handlePatrolSopGap(): Promise<void> {
  patrolLoading.value = true
  kbError.value = ''
  try {
    const res = await patrolKnowledgeSopGap({})
    patrolSopGaps.value = res.sop_gaps ?? []
    patrolTickets.value = res.generated_tickets ?? []
    hasPatrolledSop.value = true
    sopGapCollapsed.value = false
    const uncovered = patrolSopGaps.value.filter((g) => !g.covered_by_sop)
    if (uncovered.length > 0) {
      ElMessage.warning(
        `巡检检出 ${uncovered.length} 项近 30 天重复 ≥3 次未沉淀标准流程规则，已派发督办提醒`,
      )
    } else {
      ElMessage.success('近 30 天高频异常已全部覆盖标准复盘流程')
    }
  } catch (err: unknown) {
    kbError.value = err instanceof Error ? err.message : '执行 30 天缺口巡检失败'
  } finally {
    patrolLoading.value = false
  }
}

onMounted(() => {
  if (canReadReviews.value) {
    void fetchBenchHistory()
  }
  if (canReadKnowledge.value) {
    void fetchKnowledgeBase()
  }
})

defineExpose({
  benchForm,
  kbForm,
  activeBench,
  kbEntries,
  patrolSopGaps,
  openBenchDrawer,
  handleSubmitBenchmark,
  openCreateKnowledgeDrawer,
  handleSaveKnowledge,
  handleReuseKnowledge,
  handlePatrolSopGap,
  handlePrefillSopFromGap,
})
</script>

<template>
  <div class="kb-bench-wrap" data-testid="ops-knowledge-benchmark-panel">
    <!-- 知识中台 4-Card KPI 概览（封顶 4 张卡，修复原先 5 卡溢出） -->
    <div class="aj-kpi-grid" data-testid="kb-summary-kpis">
      <AjKpiCard
        variant="hero"
        label="知识条目总数"
        :value="kbSummary.total_cnt"
        unit="篇"
        delta="团队可复用经验资产"
        delta-tone="champagne"
      />
      <AjKpiCard
        label="复盘标准 SOP"
        :value="kbSummary.sop_review_cnt"
        unit="篇"
        dot-tone="info"
        delta="高频异常防呆规范"
        delta-tone="neutral"
      />
      <AjKpiCard
        label="卖点与提示词库"
        :value="kbSummary.weekly_selling_point_cnt + kbSummary.ai_prompt_cnt"
        unit="篇"
        dot-tone="violet"
        :delta="`新品卖点 ${kbSummary.weekly_selling_point_cnt} · 提示词 ${kbSummary.ai_prompt_cnt}`"
        delta-tone="neutral"
      />
      <AjKpiCard
        label="累计一键复用"
        :value="kbSummary.total_reuse_cnt"
        unit="次"
        dot-tone="success"
        delta="复制自动累计"
        delta-tone="up"
      />
    </div>

    <!-- ==================== Section A: 竞品评价差评对标（空态单行折叠条，有对标结果自动展开） ==================== -->
    <section class="bench-section-shell" data-testid="competitor-benchmark-section">
      <div class="aj-collapsible-bar">
        <div class="bar-left">
          <span class="bar-title">竞品七维差评对标</span>
          <span class="mini-label">
            {{
              activeBench
                ? `${activeBench.spu_code} 对标 ${activeBench.competitor_shop_name || activeBench.competitor_brand} (${activeBench.period_code})`
                : '对比五大白名单竞品在 7 大服饰体验维度的差评率，检出我方独有集中差评自动联动复盘'
            }}
          </span>
        </div>
        <div class="btn-group">
          <button
            v-if="activeBench"
            type="button"
            class="aj-flow-link"
            @click="benchCollapsed = !benchCollapsed"
          >
            {{ benchCollapsed ? '展开对标明细 ▾' : '收起对标明细 ▴' }}
          </button>
          <el-button plain :icon="Refresh" :loading="benchLoading" @click="fetchBenchHistory">
            刷新
          </el-button>
          <el-button
            v-if="canAnalyzeReviews"
            type="primary"
            :icon="Plus"
            data-testid="open-benchmark-drawer-btn"
            @click="openBenchDrawer"
          >
            发起竞品评价对标
          </el-button>
        </div>
      </div>

      <el-alert v-if="benchError" :title="benchError" type="error" show-icon :closable="false" />

      <div
        v-if="activeBench && !benchCollapsed"
        class="aj-panel bench-body"
        data-testid="active-benchmark-result"
      >
        <div v-if="benchHistory.length > 1" class="history-pills">
          <span class="mini-label">历史对标单：</span>
          <button
            v-for="item in benchHistory"
            :key="item.insight_id"
            type="button"
            class="history-pill"
            :class="{ 'is-active': activeBench?.insight_id === item.insight_id }"
            @click="activeBench = item"
          >
            {{ item.spu_code }} vs {{ item.competitor_brand || '竞品' }} ({{ item.period_code }})
          </button>
        </div>

        <div class="bench-meta-strip">
          <StatusBadge
            status="info"
            :label="`${activeBench.spu_code} · ${activeBench.spu_name}`"
          />
          <span class="aj-pill aj-pill--muted aj-num">
            对标竞品：{{ activeBench.competitor_shop_name || activeBench.competitor_brand }}（竞品
            {{ activeBench.competitor_reviews_cnt ?? 0 }} 条 / 我方 {{ activeBench.total_reviews_cnt }} 条）
          </span>
          <StatusBadge
            v-if="activeBench.chk005_ticket_no"
            status="danger"
            :label="`CHK-005 复盘工单：${activeBench.chk005_ticket_no}`"
            :pulse="true"
            data-testid="chk005-ticket-badge"
          />
          <StatusBadge
            v-if="activeBench.sample_size_insufficient"
            status="warning"
            :label="`样本量偏低（不足 ${activeBench.min_sample_size ?? 20} 条，供趋势参考）`"
          />
          <StatusBadge
            v-if="activeBench.degraded_to_manual"
            status="warning"
            label="已展示纯数值对标表"
          />
        </div>

        <div
          v-if="(activeBench.self_only_pain_points?.length ?? 0) > 0"
          class="pain-alert-box"
          data-testid="self-only-pain-points-box"
        >
          <el-icon><WarningFilled /></el-icon>
          <div>
            <span>检出我方独有集中差评：</span>
            <div class="pain-chips">
              <span
                v-for="pp in activeBench.self_only_pain_points"
                :key="pp.theme_code"
                class="aj-pill aj-pill--danger aj-num"
              >
                <span class="aj-pill__dot" />
                <span>
                  {{ pp.theme_label }}：我方 {{ pp.self_neg_rate_pct }}% vs 竞品 {{ pp.comp_neg_rate_pct }}%（+{{ pp.diff_pp }}pp）
                </span>
              </span>
            </div>
          </div>
        </div>

        <div
          v-if="(activeBench.differentiated_advantages?.length ?? 0) > 0"
          class="adv-chips"
          data-testid="differentiated-advantages-box"
        >
          <span class="mini-label">我方差异化优势维度：</span>
          <span
            v-for="adv in activeBench.differentiated_advantages"
            :key="adv.theme_code"
            class="aj-pill aj-pill--success aj-num"
          >
            <span class="aj-pill__dot" />
            <span>
              {{ adv.theme_label }}（我方好评 {{ adv.self_pos_rate_pct }}% vs 竞品 {{ adv.comp_pos_rate_pct }}%）
            </span>
          </span>
        </div>

        <EChartPanel
          v-if="benchChartOption"
          :option="benchChartOption"
          height="240px"
          test-id="competitor-benchmark-chart"
        />

        <SmartBizTable
          :data="benchDiffRows"
          :columns="diffTableColumns"
          row-key="theme_code"
          data-testid="competitor-benchmark-diff-table"
        >
          <template #dimLabel="{ row }">
            <span class="cell-title">{{ asDiffRow(row).theme_label }}</span>
          </template>
          <template #selfNeg="{ row }">
            <span class="aj-num">{{ asDiffRow(row).self_neg_rate_pct }}% ({{ asDiffRow(row).self_neg_cnt }})</span>
          </template>
          <template #compNeg="{ row }">
            <span class="aj-num">{{ asDiffRow(row).comp_neg_rate_pct }}% ({{ asDiffRow(row).comp_neg_cnt }})</span>
          </template>
          <template #diffPp="{ row }">
            <span
              class="aj-num"
              :class="Number(asDiffRow(row).diff_pp) > 0 ? 'text-danger' : 'text-ok'"
            >
              {{ Number(asDiffRow(row).diff_pp) > 0 ? '+' : '' }}{{ asDiffRow(row).diff_pp }}pp
            </span>
          </template>
          <template #diagTag="{ row }">
            <StatusBadge
              v-if="asDiffRow(row).is_self_only_pain_point"
              status="danger"
              label="我方独有集中差评"
            />
            <StatusBadge
              v-else-if="asDiffRow(row).is_differentiated_advantage"
              status="success"
              label="我方差异优势"
            />
            <StatusBadge v-else status="muted" label="基本持平" />
          </template>
          <template #quotesCol="{ row }">
            <div class="quotes-cell">
              <div v-if="asDiffRow(row).self_evidence_quotes.length > 0">
                我方：{{ asDiffRow(row).self_evidence_quotes.slice(0, 2).join('；') }}
              </div>
              <div v-if="asDiffRow(row).competitor_evidence_quotes.length > 0" class="comp-quote">
                竞品：{{ asDiffRow(row).competitor_evidence_quotes.slice(0, 2).join('；') }}
              </div>
            </div>
          </template>
        </SmartBizTable>

        <div v-if="activeBench.ai_action_advice" class="advice-box">
          <span>对标复盘建议：{{ activeBench.ai_action_advice }}</span>
        </div>
      </div>
    </section>

    <!-- ==================== Section B: 运营知识库与 30 天 SOP 缺口巡检 ==================== -->
    <section class="aj-panel panel-card" data-testid="ops-knowledge-base-section">
      <div class="aj-section-head">
        <div>
          <h3 class="aj-section-title">运营知识沉淀库</h3>
          <span class="aj-section-sub">
            沉淀复盘 SOP、每周新品卖点与提示词模板，支持一键复制并统计团队复用频次
          </span>
        </div>
        <div class="btn-group">
          <el-button
            v-if="canWriteKnowledge"
            plain
            :loading="patrolLoading"
            data-testid="patrol-sop-gap-btn"
            @click="handlePatrolSopGap"
          >
            30天 SOP 缺口巡检
          </el-button>
          <el-button
            v-if="canWriteKnowledge"
            type="primary"
            :icon="Plus"
            data-testid="open-kb-create-btn"
            @click="openCreateKnowledgeDrawer()"
          >
            新增知识沉淀
          </el-button>
        </div>
      </div>

      <!-- 30 天未沉淀 SOP 缺口折叠区 -->
      <div v-if="hasPatrolledSop" class="patrol-panel" data-testid="sop-gap-patrol-panel">
        <div class="patrol-head">
          <div class="btn-group">
            <span>30 天高频异常未沉淀 SOP 巡检结果</span>
            <StatusBadge
              v-if="patrolTickets.length > 0"
              status="warning"
              :label="`待补缺口工单 ${patrolTickets.length} 张`"
            />
            <StatusBadge v-else status="success" label="高频异常均已覆盖 SOP" />
          </div>
          <button
            v-if="patrolSopGaps.length > 0"
            type="button"
            class="aj-flow-link"
            @click="sopGapCollapsed = !sopGapCollapsed"
          >
            {{ sopGapCollapsed ? '展开缺口清单 ▾' : '收起缺口清单 ▴' }}
          </button>
        </div>

        <div v-if="patrolSopGaps.length > 0 && !sopGapCollapsed" class="gap-list">
          <div
            v-for="gap in patrolSopGaps"
            :key="`${gap.rule_code}-${gap.dept_name}`"
            class="gap-row"
            :data-testid="`sop-gap-row-${gap.rule_code}`"
          >
            <div class="gap-info">
              <div class="gap-title-line">
                <StatusBadge status="danger" :label="gap.rule_code" />
                <span class="cell-title">{{ gap.rule_desc }}</span>
                <span class="mini-label aj-num">
                  {{ gap.dept_name }} · 近 {{ gap.window_days }} 天重复 {{ gap.repeat_cnt }} 次
                </span>
              </div>
              <div class="gap-badges">
                <StatusBadge
                  :status="gap.covered_by_sop ? 'success' : 'warning'"
                  :label="gap.covered_by_sop ? '已沉淀复盘 SOP' : '缺少复盘 SOP'"
                />
                <StatusBadge
                  v-if="gap.chk014_ticket_no"
                  status="info"
                  :label="`CHK-014: ${gap.chk014_ticket_no}`"
                  :data-testid="`chk014-ticket-badge-${gap.rule_code}`"
                />
              </div>
            </div>
            <el-button
              v-if="canWriteKnowledge && !gap.covered_by_sop"
              type="primary"
              plain
              :data-testid="`prefill-sop-btn-${gap.rule_code}`"
              @click="handlePrefillSopFromGap(gap)"
            >
              立即沉淀该规则 SOP
            </el-button>
          </div>
        </div>
      </div>

      <!-- 分类与关键词检索栏 -->
      <div class="aj-toolbar-inline">
        <div class="filter-group">
          <AjSegmented
            v-model="kbFilters.category"
            :options="KB_CAT_SEG_OPTIONS"
            aria-label="知识库分类筛选"
            data-testid="kb-category-filter"
            @change="handleSearchKnowledge"
          />
          <el-input
            v-model="kbFilters.keyword"
            clearable
            placeholder="检索标题、正文或关联规则"
            style="width: 260px"
            data-testid="kb-search-input"
            @keyup.enter="handleSearchKnowledge"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-button plain :icon="Refresh" :loading="kbLoading" @click="fetchKnowledgeBase">
            刷新
          </el-button>
        </div>
      </div>

      <el-alert v-if="kbError" :title="kbError" type="error" show-icon :closable="false" />

      <!-- 知识条目卡片列表 -->
      <div v-if="kbEntries.length > 0" class="kb-list" data-testid="kb-entry-list">
        <article
          v-for="item in kbEntries"
          :key="item.record_id"
          class="kb-card"
          :data-testid="`kb-card-${item.record_id}`"
        >
          <div class="kb-card__head">
            <div class="kb-card__title-group">
              <StatusBadge
                :status="categoryBadgeStatus(item.knowledge_category)"
                :label="categoryLabel(item.knowledge_category)"
              />
              <span class="kb-card__title">{{ item.title }}</span>
              <span class="aj-num mini-label">{{ item.record_code }}</span>
            </div>
            <div class="kb-card__actions">
              <StatusBadge
                status="success"
                :label="`复用 ${item.reuse_count} 次`"
                :data-testid="`kb-reuse-count-${item.record_id}`"
              />
              <el-button
                type="primary"
                plain
                :icon="CopyDocument"
                :data-testid="`kb-reuse-btn-${item.record_id}`"
                @click="handleReuseKnowledge(item)"
              >
                复制复用
              </el-button>
              <el-button
                v-if="canWriteKnowledge"
                plain
                :icon="Edit"
                :data-testid="`kb-edit-btn-${item.record_id}`"
                @click="openEditKnowledgeDrawer(item)"
              >
                编辑
              </el-button>
            </div>
          </div>

          <div class="kb-card__tags">
            <span
              v-for="rc in item.linked_rule_codes"
              :key="rc"
              class="aj-pill aj-pill--danger"
            >
              <span class="aj-pill__dot" />
              <span>关联 {{ rc }}</span>
            </span>
            <span v-for="t in item.tags" :key="t" class="aj-pill aj-pill--muted">
              #{{ t }}
            </span>
            <span class="mini-label">
              {{ item.owner_name }} · 更新于 {{ formatHumanTime(item.updated_at) }}
            </span>
          </div>

          <pre class="kb-card__content">{{ item.content_markdown }}</pre>
        </article>
      </div>

      <div v-else class="empty-hint">
        暂无匹配的运营知识条目，可点击右上角「新增知识沉淀」或执行缺口巡检后一键生成。
      </div>

      <div v-if="kbTotal > kbFilters.page_size" class="pager-bar">
        <el-pagination
          v-model:current-page="kbFilters.page"
          v-model:page-size="kbFilters.page_size"
          :total="kbTotal"
          layout="total, prev, pager, next"
          @change="fetchKnowledgeBase"
        />
      </div>
    </section>

    <!-- 竞品评价对标抽屉 -->
    <el-drawer
      v-model="benchDrawerVisible"
      title="发起竞品七维评价差评对标"
      size="640px"
      data-testid="competitor-benchmark-drawer"
    >
      <el-alert
        v-if="benchFormError"
        :title="benchFormError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <div class="form-row-3">
          <el-form-item label="我方 SPU 货号" required>
            <el-input v-model="benchForm.spu_code" @input="benchDirty = true" />
          </el-form-item>
          <el-form-item label="对标白名单竞品" required>
            <el-select v-model="benchForm.competitor_brand" @change="benchDirty = true">
              <el-option
                v-for="w in COMPETITOR_WHITELIST"
                :key="w.brand_code"
                :label="`${w.brand_code} (${w.shop_name})`"
                :value="w.brand_code"
              />
            </el-select>
          </el-form-item>
          <el-form-item label="统计周期编码">
            <el-input v-model="benchForm.period_code" @input="benchDirty = true" />
          </el-form-item>
        </div>

        <el-divider content-position="left">我方评价样本（可留空自动读取已入库评价，入库前自动脱敏）</el-divider>
        <div v-for="(r, idx) in benchForm.self_reviews" :key="`self-${idx}`" class="review-draft-row">
          <el-select v-model="r.channel_code" style="width: 115px" @change="benchDirty = true">
            <el-option v-for="c in CHANNEL_OPTIONS" :key="c.code" :label="c.label" :value="c.code" />
          </el-select>
          <el-input-number v-model="r.rating" :min="1" :max="5" style="width: 100px" @change="benchDirty = true" />
          <el-input v-model="r.content" placeholder="输入我方评价内容" style="flex: 1" @input="benchDirty = true" />
          <el-button link type="danger" :icon="Delete" :disabled="benchForm.self_reviews.length <= 1" @click="removeBenchReviewRow('self', idx)" />
        </div>
        <el-button plain :icon="Plus" style="margin-bottom: 12px" @click="addBenchReviewRow('self')">
          新增我方评价
        </el-button>

        <el-divider content-position="left">竞品旗舰店评价样本（入库前自动脱敏）</el-divider>
        <div v-for="(r, idx) in benchForm.competitor_reviews" :key="`comp-${idx}`" class="review-draft-row">
          <el-select v-model="r.channel_code" style="width: 115px" @change="benchDirty = true">
            <el-option v-for="c in CHANNEL_OPTIONS" :key="c.code" :label="c.label" :value="c.code" />
          </el-select>
          <el-input-number v-model="r.rating" :min="1" :max="5" style="width: 100px" @change="benchDirty = true" />
          <el-input v-model="r.content" placeholder="输入竞品评价内容" style="flex: 1" @input="benchDirty = true" />
          <el-button link type="danger" :icon="Delete" :disabled="benchForm.competitor_reviews.length <= 1" @click="removeBenchReviewRow('comp', idx)" />
        </div>
        <el-button plain :icon="Plus" @click="addBenchReviewRow('comp')">
          新增竞品评价
        </el-button>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="benchDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="benchSubmitting"
            data-testid="submit-benchmark-btn"
            @click="handleSubmitBenchmark"
          >
            执行七维差评对标
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 新增/编辑知识沉淀抽屉 -->
    <el-drawer
      v-model="kbDrawerVisible"
      :title="kbForm.record_id ? `编辑知识条目 #${kbForm.record_id}` : '新增运营知识沉淀'"
      size="600px"
      data-testid="kb-editor-drawer"
    >
      <el-alert
        v-if="kbFormError"
        :title="kbFormError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />
      <el-form label-position="top">
        <div class="form-row-2">
          <el-form-item label="知识分类" required>
            <el-select v-model="kbForm.knowledge_category" data-testid="kb-category-select" @change="kbDirty = true">
              <el-option label="复盘 SOP" value="SOP_REVIEW" />
              <el-option label="每周新品卖点" value="WEEKLY_SELLING_POINT" />
              <el-option label="提示词模板" value="AI_PROMPT_TEMPLATE" />
            </el-select>
          </el-form-item>
          <el-form-item label="关联治理规则码">
            <el-select
              v-model="kbForm.linked_rule_codes"
              multiple
              filterable
              allow-create
              default-first-option
              placeholder="如 CHK-009 / CHK-021"
              data-testid="kb-linked-rules-select"
              @change="kbDirty = true"
            >
              <el-option v-for="rc in COMMON_RULE_CODES" :key="rc" :label="rc" :value="rc" />
            </el-select>
          </el-form-item>
        </div>

        <el-form-item label="知识标题" required>
          <el-input
            v-model="kbForm.title"
            placeholder="例如：流量转化异动 48h 排查与防再发标准 SOP"
            data-testid="kb-title-input"
            @input="kbDirty = true"
          />
        </el-form-item>

        <div class="form-row-2">
          <el-form-item label="标签（逗号分隔）">
            <el-input v-model="kbForm.tags_text" placeholder="大促复盘, 流量诊断, 拉链工艺" @input="kbDirty = true" />
          </el-form-item>
          <el-form-item label="关联 SPU（可选）">
            <el-input v-model="kbForm.spu_code" placeholder="SPU-2026AW-088" @input="kbDirty = true" />
          </el-form-item>
        </div>

        <el-form-item label="知识沉淀正文（支持一键复制复用）" required>
          <el-input
            v-model="kbForm.content_markdown"
            type="textarea"
            :rows="7"
            data-testid="kb-content-input"
            @input="kbDirty = true"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button @click="kbDrawerVisible = false">取消</el-button>
          <el-button
            plain
            :loading="kbSubmitting"
            @click="handleSaveKnowledge('SAVE_DRAFT')"
          >
            暂存草稿
          </el-button>
          <el-button
            type="primary"
            :loading="kbSubmitting"
            data-testid="kb-publish-btn"
            @click="handleSaveKnowledge('PUBLISH')"
          >
            正式发布入库
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.kb-bench-wrap,
.bench-section-shell {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap);
}

.panel-card {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.bar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.bar-title {
  font-size: var(--aj-fs-card);
  font-weight: 600;
  color: var(--aj-ink);
}

.filter-group,
.btn-group,
.history-pills,
.bench-meta-strip,
.pain-chips,
.adv-chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.history-pill {
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface);
  color: var(--aj-ink-2);
  border-radius: var(--aj-r-full);
  padding: 5px 14px;
  font-size: var(--aj-fs-caption);
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard);
}

.history-pill.is-active {
  border-color: var(--aj-ink);
  background-color: var(--aj-ink);
  color: var(--aj-on-hero);
  font-weight: 500;
}

.bench-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.pain-alert-box {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.28);
  color: var(--aj-risk-high-ink);
  font-size: var(--aj-fs-label);
}

.pain-chips {
  margin-top: 6px;
}

.quotes-cell {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.comp-quote {
  color: var(--aj-ink-3);
}

.advice-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-2);
  line-height: 1.6;
}

.patrol-panel {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.patrol-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--aj-fs-label);
  font-weight: 500;
  color: var(--aj-sun-ink);
}

.gap-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.gap-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  padding: 12px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
}

.gap-info {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.gap-title-line,
.gap-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--aj-fs-label);
}

.cell-title {
  font-weight: 500;
  color: var(--aj-ink);
}

.kb-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.kb-card {
  padding: 18px 20px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.kb-card__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.kb-card__title-group,
.kb-card__actions,
.kb-card__tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.kb-card__title {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.kb-card__content {
  margin: 0;
  padding: 12px 14px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-family: inherit;
  font-size: var(--aj-fs-label);
  color: var(--aj-ink);
  white-space: pre-wrap;
  line-height: 1.6;
}

.review-draft-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 10px;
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

.empty-hint {
  padding: 24px;
  text-align: center;
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-3);
  background-color: var(--aj-surface-sunken);
  border-radius: var(--aj-r-md);
}

.mini-label {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

.text-danger {
  color: var(--aj-risk-high-ink);
  font-weight: 600;
}

.text-ok {
  color: var(--aj-emerald-ink);
  font-weight: 600;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
}
</style>
