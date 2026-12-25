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
import EChartPanel from '@/components/EChartPanel.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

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

const CATEGORY_LABELS: Record<string, string> = {
  SOP_REVIEW: '复盘 SOP',
  KNOWLEDGE_SOP: '复盘 SOP',
  WEEKLY_SELLING_POINT: '每周新品卖点',
  WEEKLY_NEW_SELLING_PT: '每周新品卖点',
  AI_PROMPT_TEMPLATE: 'AI 提示词库',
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
// Section A: 竞品评价差评对标 (API-028 COMPETITOR_BENCHMARK · CHK-005)
// =========================================================================
const benchLoading = ref<boolean>(false)
const benchError = ref<string>('')
const benchHistory = ref<ReviewClusterResponse[]>([])
const activeBench = ref<ReviewClusterResponse | null>(null)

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
  { prop: 'theme_label', label: '服饰体验维度', width: 145, slotName: 'dimLabel' },
  { prop: 'self_neg_rate_pct', label: '我方差评率', width: 120, align: 'right', slotName: 'selfNeg' },
  { prop: 'comp_neg_rate_pct', label: '竞品差评率', width: 120, align: 'right', slotName: 'compNeg' },
  { prop: 'diff_pp', label: '差值 (pp)', width: 110, align: 'right', slotName: 'diffPp' },
  { prop: 'diagnosis', label: '对标诊断结论', minWidth: 160, slotName: 'diagTag' },
  { prop: 'quotes', label: '脱敏原声证据', minWidth: 220, slotName: 'quotesCol' },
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
    tooltip: { trigger: 'axis' },
    legend: { data: ['我方差评率 (%)', '竞品差评率 (%)'], top: 4 },
    grid: { left: 48, right: 20, top: 40, bottom: 32 },
    xAxis: { type: 'category', data: diffs.map((d) => d.theme_label) },
    yAxis: { type: 'value', name: '差评率 %' },
    series: [
      {
        name: '我方差评率 (%)',
        type: 'bar',
        data: diffs.map((d) => Number(d.self_neg_rate_pct || 0)),
        itemStyle: { color: '#dc2626' },
      },
      {
        name: '竞品差评率 (%)',
        type: 'bar',
        data: diffs.map((d) => Number(d.comp_neg_rate_pct || 0)),
        itemStyle: { color: '#64748b' },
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
    benchDirty.value = false
    benchUnsavedGuard.clearSavedDraft()
    benchDrawerVisible.value = false
    if (res.chk005_ticket_no) {
      ElMessage.warning(
        `检出我方独有集中差评！已触发 CHK-005 联席复盘工单：${res.chk005_ticket_no}`,
      )
    } else {
      ElMessage.success('竞品评价差评对标分析完成（买家 PII 已入库前脱敏）')
    }
    await fetchBenchHistory()
  } catch (err: unknown) {
    benchFormError.value = err instanceof Error ? err.message : '执行竞品评价对标失败'
  } finally {
    benchSubmitting.value = false
  }
}

// =========================================================================
// Section B: 运营组内知识中台与 30 天 SOP 巡检 (API-029 KNOWLEDGE_BASE · CHK-014)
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
  keyword: '',
  page: 1,
  page_size: 20,
})

const patrolLoading = ref<boolean>(false)
const patrolSopGaps = ref<SopGapItem[]>([])
const patrolTickets = ref<string[]>([])
const hasPatrolledSop = ref<boolean>(false)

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
  label: '运营知识中台条目编辑草稿',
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

function categoryTagType(cat: string): 'primary' | 'success' | 'warning' {
  if (cat === 'SOP_REVIEW' || cat === 'KNOWLEDGE_SOP') {
    return 'primary'
  }
  if (cat === 'WEEKLY_SELLING_POINT' || cat === 'WEEKLY_NEW_SELLING_PT') {
    return 'success'
  }
  return 'warning'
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
    kbError.value = err instanceof Error ? err.message : '加载运营知识中台失败'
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
    ElMessage.success(action === 'PUBLISH' ? '运营知识条目已发布并入库复用' : '知识草稿已暂存')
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
    const uncovered = patrolSopGaps.value.filter((g) => !g.covered_by_sop)
    if (uncovered.length > 0) {
      ElMessage.warning(
        `巡检检出 ${uncovered.length} 项近 30 天重复 ≥3 次未沉淀 SOP 规则，已派发 CHK-014 提醒运营主管`,
      )
    } else {
      ElMessage.success('近 30 天高频异常已全部覆盖标准复盘 SOP，无 CHK-014 缺口')
    }
  } catch (err: unknown) {
    kbError.value = err instanceof Error ? err.message : '执行 30 天 SOP 缺口巡检失败'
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
    <!-- ==================== Section A: 竞品评价差评对标 (API-028 COMPETITOR_BENCHMARK · CHK-005) ==================== -->
    <section class="panel-card" data-testid="competitor-benchmark-section">
      <div class="panel-head">
        <div>
          <h3>一、竞品评价差评对标分析（API-028 · REQ-033 · CHK-005）</h3>
          <p class="panel-sub">
            对比我方与五大白名单竞品在 7 大服饰体验维度的差评率（入库前 100% 买家 PII 脱敏），检出我方独有集中差评自动触发 CHK-005 转商品 + 运营联席复盘。
          </p>
        </div>
        <div class="btn-group">
          <el-button size="small" plain :icon="Refresh" :loading="benchLoading" @click="fetchBenchHistory">
            刷新对标记录
          </el-button>
          <el-button
            v-if="canAnalyzeReviews"
            size="small"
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

      <div v-if="activeBench" class="bench-body" data-testid="active-benchmark-result">
        <div class="bench-meta-strip">
          <el-tag type="primary" effect="dark" size="small">
            {{ activeBench.spu_code }} · {{ activeBench.spu_name }}
          </el-tag>
          <el-tag type="info" effect="plain" size="small">
            对标竞品：{{ activeBench.competitor_shop_name || activeBench.competitor_brand }}（竞品样本
            {{ activeBench.competitor_reviews_cnt ?? 0 }} 条 / 我方 {{ activeBench.total_reviews_cnt }} 条）
          </el-tag>
          <el-tag
            v-if="activeBench.chk005_ticket_no"
            type="danger"
            effect="dark"
            size="small"
            data-testid="chk005-ticket-badge"
          >
            CHK-005 商品+运营复盘工单：{{ activeBench.chk005_ticket_no }}
          </el-tag>
          <el-tag
            v-if="activeBench.sample_size_insufficient"
            type="warning"
            size="small"
            effect="plain"
          >
            样本量偏低（不足 {{ activeBench.min_sample_size ?? 20 }} 条，仅供趋势参考）
          </el-tag>
          <el-tag
            v-if="activeBench.degraded_to_manual"
            type="warning"
            effect="dark"
            size="small"
          >
            AI 超时降级 · 已展示纯数值对标表
          </el-tag>
        </div>

        <!-- 我方独有集中差评高亮区 -->
        <div
          v-if="(activeBench.self_only_pain_points?.length ?? 0) > 0"
          class="pain-alert-box"
          data-testid="self-only-pain-points-box"
        >
          <el-icon><WarningFilled /></el-icon>
          <div>
            <strong>检出我方独有集中差评（触发 CHK-005 联席复盘）：</strong>
            <div class="pain-chips">
              <el-tag
                v-for="pp in activeBench.self_only_pain_points"
                :key="pp.theme_code"
                type="danger"
                effect="dark"
                size="small"
              >
                {{ pp.theme_label }}：我方 {{ pp.self_neg_rate_pct }}% vs 竞品 {{ pp.comp_neg_rate_pct }}%（+{{ pp.diff_pp }}pp）
              </el-tag>
            </div>
          </div>
        </div>

        <div
          v-if="(activeBench.differentiated_advantages?.length ?? 0) > 0"
          class="adv-chips"
          data-testid="differentiated-advantages-box"
        >
          <span class="mini-label">我方差异化优势维度：</span>
          <el-tag
            v-for="adv in activeBench.differentiated_advantages"
            :key="adv.theme_code"
            type="success"
            effect="plain"
            size="small"
          >
            {{ adv.theme_label }}（我方好评 {{ adv.self_pos_rate_pct }}% vs 竞品 {{ adv.comp_pos_rate_pct }}%）
          </el-tag>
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
            <strong>{{ asDiffRow(row).theme_label }}</strong>
          </template>
          <template #selfNeg="{ row }">
            <span class="mono">{{ asDiffRow(row).self_neg_rate_pct }}% ({{ asDiffRow(row).self_neg_cnt }})</span>
          </template>
          <template #compNeg="{ row }">
            <span class="mono">{{ asDiffRow(row).comp_neg_rate_pct }}% ({{ asDiffRow(row).comp_neg_cnt }})</span>
          </template>
          <template #diffPp="{ row }">
            <span
              class="mono"
              :class="Number(asDiffRow(row).diff_pp) > 0 ? 'text-danger' : 'text-ok'"
            >
              {{ Number(asDiffRow(row).diff_pp) > 0 ? '+' : '' }}{{ asDiffRow(row).diff_pp }}pp
            </span>
          </template>
          <template #diagTag="{ row }">
            <el-tag
              v-if="asDiffRow(row).is_self_only_pain_point"
              type="danger"
              effect="dark"
              size="small"
            >
              我方独有集中差评
            </el-tag>
            <el-tag
              v-else-if="asDiffRow(row).is_differentiated_advantage"
              type="success"
              effect="plain"
              size="small"
            >
              我方差异优势
            </el-tag>
            <el-tag v-else type="info" effect="plain" size="small">基本持平</el-tag>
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
          <strong>AI 对标复盘建议：</strong>{{ activeBench.ai_action_advice }}
        </div>
      </div>

      <div v-else class="empty-hint">
        暂无竞品评价对标记录，点击【发起竞品评价对标】即可按 7 大维度对比我方与五大竞品差评差异。
      </div>
    </section>

    <!-- ==================== Section B: 运营组内知识中台与 30 天 SOP 巡检 (API-029 KNOWLEDGE_BASE · CHK-014) ==================== -->
    <section class="panel-card" data-testid="ops-knowledge-base-section">
      <div class="panel-head">
        <div>
          <h3>二、运营组内知识中台与 30 天高频异常未沉淀 SOP 巡检（API-029 · REQ-044 · CHK-014）</h3>
          <p class="panel-sub">
            集中沉淀复盘 SOP、每周新品卖点与 AI 提示词库，支持一键复制复用计数；近 30 天同类异常重复 ≥3 次且无 SOP 自动派发 CHK-014 蓝灯提醒。
          </p>
        </div>
        <div class="btn-group">
          <el-button
            v-if="canWriteKnowledge"
            size="small"
            type="warning"
            plain
            :loading="patrolLoading"
            data-testid="patrol-sop-gap-btn"
            @click="handlePatrolSopGap"
          >
            执行 30 天高频异常未沉淀 SOP 巡检 (CHK-014)
          </el-button>
          <el-button
            v-if="canWriteKnowledge"
            size="small"
            type="primary"
            :icon="Plus"
            data-testid="open-kb-create-btn"
            @click="openCreateKnowledgeDrawer()"
          >
            新增知识沉淀
          </el-button>
        </div>
      </div>

      <!-- 知识中台 KPI 概览 -->
      <div class="kb-kpi-grid" data-testid="kb-summary-kpis">
        <div class="kb-kpi">
          <span>知识条目总数</span>
          <strong>{{ kbSummary.total_cnt }}</strong>
        </div>
        <div class="kb-kpi">
          <span>复盘 SOP</span>
          <strong>{{ kbSummary.sop_review_cnt }}</strong>
        </div>
        <div class="kb-kpi">
          <span>每周新品卖点</span>
          <strong>{{ kbSummary.weekly_selling_point_cnt }}</strong>
        </div>
        <div class="kb-kpi">
          <span>AI 提示词库</span>
          <strong>{{ kbSummary.ai_prompt_cnt }}</strong>
        </div>
        <div class="kb-kpi kb-kpi--ok">
          <span>组内累计复用次数</span>
          <strong>{{ kbSummary.total_reuse_cnt }}</strong>
        </div>
      </div>

      <!-- 30 天未沉淀 SOP 缺口巡检结果区 -->
      <div
        v-if="hasPatrolledSop"
        class="patrol-panel"
        data-testid="sop-gap-patrol-panel"
      >
        <div class="patrol-head">
          <strong>30 天高频异常未沉淀 SOP 巡检结果（CHK-014）</strong>
          <el-tag v-if="patrolTickets.length > 0" type="warning" effect="dark" size="small">
            触发 CHK-014 工单 {{ patrolTickets.length }} 张
          </el-tag>
          <el-tag v-else type="success" size="small">高频异常均已覆盖 SOP</el-tag>
        </div>

        <div v-if="patrolSopGaps.length > 0" class="gap-list">
          <div
            v-for="gap in patrolSopGaps"
            :key="`${gap.rule_code}-${gap.dept_name}`"
            class="gap-row"
            :data-testid="`sop-gap-row-${gap.rule_code}`"
          >
            <div class="gap-info">
              <div class="gap-title-line">
                <el-tag size="small" type="danger" effect="dark">{{ gap.rule_code }}</el-tag>
                <strong>{{ gap.rule_desc }}</strong>
                <span class="mini-label">
                  {{ gap.dept_name }} · 近 {{ gap.window_days }} 天重复 {{ gap.repeat_cnt }} 次
                </span>
              </div>
              <div class="gap-badges">
                <el-tag
                  :type="gap.covered_by_sop ? 'success' : 'warning'"
                  size="small"
                  effect="plain"
                >
                  {{ gap.covered_by_sop ? '已沉淀复盘 SOP ✓' : '缺少复盘 SOP' }}
                </el-tag>
                <el-tag
                  v-if="gap.chk014_ticket_no"
                  type="primary"
                  effect="dark"
                  size="small"
                  :data-testid="`chk014-ticket-badge-${gap.rule_code}`"
                >
                  CHK-014: {{ gap.chk014_ticket_no }}
                </el-tag>
              </div>
            </div>
            <el-button
              v-if="canWriteKnowledge && !gap.covered_by_sop"
              size="small"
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
      <div class="toolbar-row">
        <div class="filter-group">
          <el-radio-group
            v-model="kbFilters.category"
            size="small"
            data-testid="kb-category-filter"
            @change="handleSearchKnowledge"
          >
            <el-radio-button value="">全部</el-radio-button>
            <el-radio-button value="SOP_REVIEW">复盘 SOP</el-radio-button>
            <el-radio-button value="WEEKLY_SELLING_POINT">每周新品卖点</el-radio-button>
            <el-radio-button value="AI_PROMPT_TEMPLATE">AI 提示词库</el-radio-button>
          </el-radio-group>
          <el-input
            v-model="kbFilters.keyword"
            size="small"
            clearable
            placeholder="检索标题、正文、标签或规则码 (如 CHK-009)"
            style="width: 260px"
            data-testid="kb-search-input"
            @keyup.enter="handleSearchKnowledge"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>
          <el-button size="small" plain :icon="Refresh" :loading="kbLoading" @click="fetchKnowledgeBase">
            检索刷新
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
              <el-tag :type="categoryTagType(item.knowledge_category)" size="small" effect="dark">
                {{ categoryLabel(item.knowledge_category) }}
              </el-tag>
              <strong class="kb-card__title">{{ item.title }}</strong>
              <span class="mono mini-label">{{ item.record_code }} · V{{ item.version }}</span>
            </div>
            <div class="kb-card__actions">
              <el-tag
                size="small"
                type="success"
                effect="plain"
                :data-testid="`kb-reuse-count-${item.record_id}`"
              >
                复用 {{ item.reuse_count }} 次
              </el-tag>
              <el-button
                size="small"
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
                size="small"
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
            <el-tag
              v-for="rc in item.linked_rule_codes"
              :key="rc"
              type="danger"
              size="small"
              effect="plain"
            >
              关联规则 {{ rc }}
            </el-tag>
            <el-tag v-for="t in item.tags" :key="t" size="small" type="info" effect="plain">
              #{{ t }}
            </el-tag>
            <span class="mini-label">
              沉淀人：{{ item.owner_name }} · 更新：{{ item.updated_at }}
            </span>
          </div>

          <pre class="kb-card__content">{{ item.content_markdown }}</pre>
        </article>
      </div>

      <div v-else class="empty-hint">
        暂无匹配的运营知识条目，可点击【新增知识沉淀】或一键沉淀高频异常复盘 SOP。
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

    <!-- 竞品评价对标抽屉 (API-028 COMPETITOR_BENCHMARK) -->
    <el-drawer
      v-model="benchDrawerVisible"
      title="发起竞品评价差评对标分析 (API-028 · CHK-005)"
      size="640px"
      data-testid="competitor-benchmark-drawer"
    >
      <el-alert
        v-if="benchFormError"
        :title="benchFormError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top" size="small">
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

        <el-divider content-position="left">我方评价样本（可留空自动读取已入库评价，入库前 100% 脱敏）</el-divider>
        <div v-for="(r, idx) in benchForm.self_reviews" :key="`self-${idx}`" class="review-draft-row">
          <el-select v-model="r.channel_code" size="small" style="width: 105px" @change="benchDirty = true">
            <el-option v-for="c in CHANNEL_OPTIONS" :key="c.code" :label="c.label" :value="c.code" />
          </el-select>
          <el-input-number v-model="r.rating" size="small" :min="1" :max="5" style="width: 88px" @change="benchDirty = true" />
          <el-input v-model="r.content" size="small" placeholder="输入我方评价内容" style="flex: 1" @input="benchDirty = true" />
          <el-button size="small" link type="danger" :icon="Delete" :disabled="benchForm.self_reviews.length <= 1" @click="removeBenchReviewRow('self', idx)" />
        </div>
        <el-button size="small" plain :icon="Plus" style="margin-bottom: 10px" @click="addBenchReviewRow('self')">
          新增我方评价
        </el-button>

        <el-divider content-position="left">竞品旗舰店评价样本（入库前 100% 脱敏）</el-divider>
        <div v-for="(r, idx) in benchForm.competitor_reviews" :key="`comp-${idx}`" class="review-draft-row">
          <el-select v-model="r.channel_code" size="small" style="width: 105px" @change="benchDirty = true">
            <el-option v-for="c in CHANNEL_OPTIONS" :key="c.code" :label="c.label" :value="c.code" />
          </el-select>
          <el-input-number v-model="r.rating" size="small" :min="1" :max="5" style="width: 88px" @change="benchDirty = true" />
          <el-input v-model="r.content" size="small" placeholder="输入竞品评价内容" style="flex: 1" @input="benchDirty = true" />
          <el-button size="small" link type="danger" :icon="Delete" :disabled="benchForm.competitor_reviews.length <= 1" @click="removeBenchReviewRow('comp', idx)" />
        </div>
        <el-button size="small" plain :icon="Plus" @click="addBenchReviewRow('comp')">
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
            执行 7 维度差评对标
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 新增/编辑知识沉淀抽屉 (API-029 KNOWLEDGE_BASE) -->
    <el-drawer
      v-model="kbDrawerVisible"
      :title="kbForm.record_id ? `编辑知识条目 #${kbForm.record_id}` : '新增运营知识沉淀 (API-029)'"
      size="600px"
      data-testid="kb-editor-drawer"
    >
      <el-alert
        v-if="kbFormError"
        :title="kbFormError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top" size="small">
        <div class="form-row-2">
          <el-form-item label="知识分类" required>
            <el-select v-model="kbForm.knowledge_category" data-testid="kb-category-select" @change="kbDirty = true">
              <el-option label="复盘 SOP (SOP_REVIEW)" value="SOP_REVIEW" />
              <el-option label="每周新品卖点 (WEEKLY_SELLING_POINT)" value="WEEKLY_SELLING_POINT" />
              <el-option label="AI 提示词库 (AI_PROMPT_TEMPLATE)" value="AI_PROMPT_TEMPLATE" />
            </el-select>
          </el-form-item>
          <el-form-item label="关联治理规则码（覆盖 CHK-014 巡检）">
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
            placeholder="例如：CHK-009 流量转化异动 48h 排查与防再发 SOP"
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

        <el-form-item label="知识沉淀正文（纯文本/Markdown，支持一键复制复用）" required>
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
            正式发布并入库
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.kb-bench-wrap {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.panel-card {
  padding: 16px 18px;
  border-radius: 12px;
  border: 1px solid #cbd5e1;
  background: #ffffff;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 10px;
}

.panel-head h3 {
  margin: 0;
  font-size: 15px;
  color: #0f172a;
}

.panel-sub {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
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
  border: 1px solid #cbd5e1;
  background: #ffffff;
  color: #334155;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 11px;
  cursor: pointer;
}

.history-pill.is-active {
  border-color: #2563eb;
  background: #eff6ff;
  color: #1d4ed8;
  font-weight: 700;
}

.bench-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.pain-alert-box {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
  font-size: 12px;
}

.pain-chips {
  margin-top: 6px;
}

.quotes-cell {
  font-size: 12px;
  color: #334155;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.comp-quote {
  color: #64748b;
}

.advice-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12px;
  color: #334155;
  line-height: 1.55;
}

.kb-kpi-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
}

.kb-kpi {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.kb-kpi--ok {
  border-color: #86efac;
  background: #f0fdf4;
}

.kb-kpi span {
  font-size: 11px;
  color: #64748b;
}

.kb-kpi strong {
  font-size: 18px;
  color: #0f172a;
}

.patrol-panel {
  padding: 12px 14px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fcd34d;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.patrol-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
  color: #92400e;
}

.gap-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.gap-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 6px;
  background: #ffffff;
  border: 1px solid #fde68a;
}

.gap-info {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.gap-title-line,
.gap-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
}

.kb-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.kb-card {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.kb-card__head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.kb-card__title-group,
.kb-card__actions,
.kb-card__tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.kb-card__title {
  font-size: 14px;
  color: #0f172a;
}

.kb-card__content {
  margin: 0;
  padding: 10px 12px;
  border-radius: 6px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  font-family: inherit;
  font-size: 12px;
  color: #1e293b;
  white-space: pre-wrap;
  line-height: 1.6;
}

.review-draft-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}

.form-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.form-row-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.empty-hint {
  padding: 20px;
  text-align: center;
  font-size: 12px;
  color: #64748b;
  background: #f8fafc;
  border-radius: 8px;
}

.mini-label {
  font-size: 11px;
  color: #64748b;
}

.text-danger {
  color: #b91c1c;
  font-weight: 700;
}

.text-ok {
  color: #15803d;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
