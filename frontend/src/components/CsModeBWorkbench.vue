<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  ArrowDown,
  Check,
  Close,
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
  downloadComplaintsTemplate,
  downloadDefectsTemplate,
  extractCsSelfReviewError,
  extractDefectMissingColsError,
  extractDualLoopUnmetError,
  extractForbiddenWordsError,
  getCsMonthlyDefectComparison,
  importComplaintsExcel,
  importDefectsExcel,
  listCsDefectReviews,
  listCsQaScripts,
  runCsModeBAction,
  type CsDefectReviewItem,
  type CsMonthlyComparisonResponse,
  type CsQaScriptItem,
  type DualLoopUnmetError,
  type ForbiddenWordsError,
} from '@/api/cs'
import { extractExcelErrorsFromError } from '@/api/products'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import { buildAjBarGradient, buildAjTooltip } from '@/utils/ajCharts'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { useCrossPageFlow } from '@/utils/crossPageFlows'

const props = withDefaults(
  defineProps<{
    initialSubTab?: 'qa' | 'scripts' | 'defects'
    initialSpuCode?: string
  }>(),
  {
    initialSubTab: 'qa',
    initialSpuCode: '',
  },
)

const MODE_B_TAB_OPTIONS: AjSegmentedOption[] = [
  { value: 'qa', label: '商品问答协同', testId: 'modeb-tab-qa' },
  { value: 'scripts', label: '客诉脱敏与话术审批', testId: 'modeb-tab-scripts' },
  { value: 'defects', label: '次品双闭环复盘', testId: 'modeb-tab-defects' },
]

const authStore = useAuthStore()
const { readFlowQuery } = useCrossPageFlow()
const flowQuery = readFlowQuery()
const resolvedInitialSpu = props.initialSpuCode || flowQuery.spu || flowQuery.spu_code || ''

// RBAC 显式计算
const canUseAssistant = computed<boolean>(() => authStore.hasPerm('cs:assistant:use'))
const canAnswerQa = computed<boolean>(() =>
  authStore.hasPerm(['product:spu:write', 'cs:script:approve']),
)
const canApproveScript = computed<boolean>(() => authStore.hasPerm('cs:script:approve'))
const canImportDefects = computed<boolean>(() =>
  authStore.hasPerm(['cs:qc_defect:import', 'cs:qc_defect:warehouse_sign']),
)
const canWarehouseSign = computed<boolean>(() =>
  authStore.hasPerm('cs:qc_defect:warehouse_sign'),
)

const subTab = ref<'qa' | 'scripts' | 'defects'>(props.initialSubTab)

watch(
  () => props.initialSubTab,
  (val) => {
    if (val) {
      subTab.value = val
    }
  },
)

// =========================================================================
// Sub-Tab 1: 商品客服专业问答协同
// =========================================================================
const qaLoading = ref<boolean>(false)
const qaError = ref<string>('')
const qaItems = ref<CsQaScriptItem[]>([])
const qaFilters = reactive({
  spu_code: resolvedInitialSpu,
  keyword: '',
  approval_status: '' as '' | 'DRAFT' | 'APPROVED' | 'REJECTED',
})

const askDrawerVisible = ref<boolean>(false)
const askSubmitting = ref<boolean>(false)
const askDirty = ref<boolean>(false)
const askError = ref<string>('')
const askForm = reactive({
  spu_code: resolvedInitialSpu,
  issue_theme_tag: '',
  question_text: '',
})

useUnsavedGuard({
  formKey: 'page014:qa-ask-form',
  label: '一线客服疑难提问单',
  isDirty: () => askDrawerVisible.value && askDirty.value,
  getDraftPayload: () => ({ ...askForm }),
})

const qaPublishDrawerVisible = ref<boolean>(false)
const qaDraftingId = ref<number | null>(null)
const qaPublishing = ref<boolean>(false)
const qaPublishDirty = ref<boolean>(false)
const qaForbiddenErr = ref<ForbiddenWordsError | null>(null)
const qaPublishError = ref<string>('')
const qaPublishForm = reactive({
  entry_id: 0,
  entry_code: '',
  spu_code: '',
  issue_theme_tag: '',
  question_text: '',
  approved_standard_text: '',
  degraded_to_manual: false,
  compliance_warnings: [] as string[],
  version: 1,
})

useUnsavedGuard({
  formKey: 'page014:qa-publish-form',
  label: '商品专业问答答复草稿',
  isDirty: () => qaPublishDrawerVisible.value && qaPublishDirty.value,
  getDraftPayload: () => ({
    entry_id: qaPublishForm.entry_id,
    approved_standard_text: qaPublishForm.approved_standard_text,
  }),
})

async function fetchQaList(): Promise<void> {
  qaLoading.value = true
  qaError.value = ''
  try {
    const res = await listCsQaScripts({
      entry_type: 'PRODUCT_QA',
      spu_code: qaFilters.spu_code || undefined,
      keyword: qaFilters.keyword || undefined,
      approval_status: qaFilters.approval_status || undefined,
      page: 1,
      page_size: 50,
    })
    qaItems.value = res.records
  } catch (err: unknown) {
    qaError.value = err instanceof Error ? err.message : '加载商品客服问答列表失败'
  } finally {
    qaLoading.value = false
  }
}

async function handleSubmitAsk(): Promise<void> {
  askError.value = ''
  if (!askForm.spu_code.trim() || !askForm.question_text.trim()) {
    askError.value = '请填写目标 SPU 货号与具体咨询问题'
    return
  }
  askSubmitting.value = true
  try {
    await runCsModeBAction({
      action: 'QA_ASK',
      spu_code: askForm.spu_code.trim(),
      issue_theme_tag: askForm.issue_theme_tag.trim() || '面料与穿洗咨询',
      question_text: askForm.question_text.trim(),
    })
    askDirty.value = false
    askDrawerVisible.value = false
    askForm.issue_theme_tag = ''
    askForm.question_text = ''
    ElMessage.success('已向商品专员发起专业问答协同')
    await fetchQaList()
  } catch (err: unknown) {
    askError.value = err instanceof Error ? err.message : '发起商品协同提问失败'
  } finally {
    askSubmitting.value = false
  }
}

async function handleGenerateQaDraft(item: CsQaScriptItem): Promise<void> {
  qaDraftingId.value = item.id
  qaForbiddenErr.value = null
  qaPublishError.value = ''
  try {
    const res = await runCsModeBAction({
      action: 'QA_DRAFT',
      entry_id: item.id,
      spu_code: item.spu_code ?? undefined,
      issue_theme_tag: item.issue_theme_tag,
      question_text: item.question_text,
    })
    const updated = res.qa_item ?? item
    openQaPublishDrawer(updated)
    if (res.degraded_to_manual || updated.degraded_to_manual) {
      ElMessage.warning('响应超时已安全降级为结构化草稿，请人工核对后采纳沉淀')
    }
    await fetchQaList()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '生成专业答复草稿失败')
  } finally {
    qaDraftingId.value = null
  }
}

function openQaPublishDrawer(item: CsQaScriptItem): void {
  qaForbiddenErr.value = null
  qaPublishError.value = ''
  qaPublishDirty.value = false
  qaPublishForm.entry_id = item.id
  qaPublishForm.entry_code = item.entry_code
  qaPublishForm.spu_code = item.spu_code ?? ''
  qaPublishForm.issue_theme_tag = item.issue_theme_tag
  qaPublishForm.question_text = item.question_text
  qaPublishForm.approved_standard_text = item.approved_standard_text || item.ai_draft_text || ''
  qaPublishForm.degraded_to_manual = Boolean(item.degraded_to_manual)
  qaPublishForm.compliance_warnings = [...(item.compliance_warnings ?? [])]
  qaPublishForm.version = item.version
  qaPublishDrawerVisible.value = true
}

async function handlePublishQa(): Promise<void> {
  qaForbiddenErr.value = null
  qaPublishError.value = ''
  if (!qaPublishForm.approved_standard_text.trim()) {
    qaPublishError.value = '请填写审核通过的标准答复话术'
    return
  }
  qaPublishing.value = true
  try {
    await runCsModeBAction(
      {
        action: 'QA_PUBLISH',
        entry_id: qaPublishForm.entry_id,
        approved_standard_text: qaPublishForm.approved_standard_text.trim(),
        version: qaPublishForm.version,
      },
      {
        onConflictResolved: () => {
          qaPublishDirty.value = false
          qaPublishDrawerVisible.value = false
          void fetchQaList()
        },
        onConflictAdopted: (_snap, newVer) => {
          qaPublishForm.version = newVer
          qaPublishDirty.value = false
        },
      },
    )
    qaPublishDirty.value = false
    qaPublishDrawerVisible.value = false
    ElMessage.success('已采纳并沉淀至客服知识库（一线秒查热点缓存已同步刷新）')
    await fetchQaList()
  } catch (err: unknown) {
    const fw = extractForbiddenWordsError(err)
    if (fw) {
      qaForbiddenErr.value = fw
      return
    }
    qaPublishError.value = err instanceof Error ? err.message : '采纳并沉淀至客服知识库失败'
  } finally {
    qaPublishing.value = false
  }
}

// =========================================================================
// Sub-Tab 2: 周度客诉脱敏与三段式话术审批
// =========================================================================
const scriptsLoading = ref<boolean>(false)
const scriptsError = ref<string>('')
const scriptItems = ref<CsQaScriptItem[]>([])
const scriptFilters = reactive({
  spu_code: resolvedInitialSpu,
  approval_status: '' as '' | 'DRAFT' | 'APPROVED' | 'REJECTED',
  keyword: '',
})
const complaintImportVisible = ref<boolean>(false)
const polishDrawerVisible = ref<boolean>(false)
const polishSubmitting = ref<boolean>(false)
const polishDirty = ref<boolean>(false)
const polishError = ref<string>('')
const polishForm = reactive({
  spu_code: resolvedInitialSpu,
  issue_theme_tag: '',
  raw_complaint_text: '',
})

useUnsavedGuard({
  formKey: 'page014:complaint-polish-form',
  label: '客诉脱敏润色表单',
  isDirty: () => polishDrawerVisible.value && polishDirty.value,
  getDraftPayload: () => ({
    spu_code: polishForm.spu_code,
    issue_theme_tag: polishForm.issue_theme_tag,
  }),
})

const auditSubmittingId = ref<number | null>(null)
const script40303Error = ref<string>('')
const script40001Error = ref<ForbiddenWordsError | null>(null)

function isSelfCreatedScript(item: CsQaScriptItem): boolean {
  const uid = authStore.user?.user_id
  return typeof uid === 'number' && uid === item.created_by
}

async function fetchScripts(): Promise<void> {
  scriptsLoading.value = true
  scriptsError.value = ''
  try {
    const res = await listCsQaScripts({
      entry_type: 'CS_SCRIPT',
      spu_code: scriptFilters.spu_code || undefined,
      approval_status: scriptFilters.approval_status || undefined,
      keyword: scriptFilters.keyword || undefined,
      page: 1,
      page_size: 50,
    })
    scriptItems.value = res.records
  } catch (err: unknown) {
    scriptsError.value = err instanceof Error ? err.message : '加载客诉三段式话术库失败'
  } finally {
    scriptsLoading.value = false
  }
}

async function handleSubmitPolish(): Promise<void> {
  polishError.value = ''
  if (!polishForm.raw_complaint_text.trim()) {
    polishError.value = '请粘贴待脱敏润色的客诉原文'
    return
  }
  polishSubmitting.value = true
  try {
    const res = await runCsModeBAction({
      action: 'COMPLAINT_POLISH',
      spu_code: polishForm.spu_code.trim() || null,
      issue_theme_tag: polishForm.issue_theme_tag.trim() || '客诉安抚标准话术',
      raw_complaint_text: polishForm.raw_complaint_text.trim(),
    })
    polishDirty.value = false
    polishDrawerVisible.value = false
    polishForm.raw_complaint_text = ''
    ElMessage.success(
      res.degraded_to_manual
        ? '已完成隐私脱敏与规则三段式草稿（未核准·一线不可见），待客服主管审核上线'
        : '已完成隐私脱敏与三段式润色（未核准·一线不可见），待客服主管审核上线',
    )
    await fetchScripts()
  } catch (err: unknown) {
    polishError.value = err instanceof Error ? err.message : '客诉脱敏润色失败'
  } finally {
    polishSubmitting.value = false
  }
}

async function handleAuditScript(
  item: CsQaScriptItem,
  decision: 'APPROVE' | 'REJECT',
): Promise<void> {
  script40303Error.value = ''
  script40001Error.value = null
  auditSubmittingId.value = item.id
  try {
    await runCsModeBAction(
      {
        action: 'SCRIPT_AUDIT',
        entry_id: item.id,
        decision,
        approved_standard_text:
          decision === 'APPROVE'
            ? item.approved_standard_text || item.ai_draft_text
            : undefined,
        reject_reason: decision === 'REJECT' ? '需进一步核实面料参数与承诺措辞' : undefined,
        version: item.version,
      },
      {
        onConflictResolved: () => {
          void fetchScripts()
        },
      },
    )
    ElMessage.success(
      decision === 'APPROVE'
        ? `话术 ${item.entry_code} 已核准上线，一线秒查立即可见`
        : `话术 ${item.entry_code} 已驳回修改`,
    )
    await fetchScripts()
  } catch (err: unknown) {
    const selfErr = extractCsSelfReviewError(err)
    if (selfErr) {
      script40303Error.value = selfErr
      return
    }
    const fw = extractForbiddenWordsError(err)
    if (fw) {
      script40001Error.value = fw
      return
    }
    ElMessage.error(err instanceof Error ? err.message : '话术审批操作失败')
  } finally {
    auditSubmittingId.value = null
  }
}

async function uploadComplaintsExcel(file: File): Promise<ExcelImportOutcome> {
  try {
    const res = await importComplaintsExcel(file)
    await fetchScripts()
    return {
      successSummary: `成功导入并脱敏生成 ${res.imported_cnt} 条待核准三段式话术（一线暂不可见）`,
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

// =========================================================================
// Sub-Tab 3: 次品高频款双闭环与月度品控复盘
// =========================================================================
const defectsLoading = ref<boolean>(false)
const defectsError = ref<string>('')
const defectRows = ref<CsDefectReviewItem[]>([])
const defectSummary = ref({
  total_cnt: 0,
  dual_loop_open_cnt: 0,
  dual_loop_closed_cnt: 0,
  unsigned_warn_cnt: 0,
})
const monthlyComparison = ref<CsMonthlyComparisonResponse | null>(null)
const showMonthlyTrend = ref<boolean>(false)
const defectFilters = reactive({
  review_month: '2026-12',
  keyword: resolvedInitialSpu,
})
const defectImportVisible = ref<boolean>(false)
const defect42223Error = ref<string>('')

const warehouseSignDrawerVisible = ref<boolean>(false)
const signingWarehouse = ref<boolean>(false)
const warehouseSignError = ref<string>('')
const warehouseSignForm = reactive({
  entry_id: 0,
  entry_code: '',
  spu_code: '',
  rework_plan: '',
  version: 1,
})

const closeLoopDrawerVisible = ref<boolean>(false)
const closingLoop = ref<boolean>(false)
const closeLoop42207Err = ref<DualLoopUnmetError | null>(null)
const closeLoopError = ref<string>('')
const closeLoopForm = reactive({
  entry_id: 0,
  entry_code: '',
  spu_code: '',
  linked_script_id: null as number | null,
  close_note: '',
  version: 1,
})

// 6 列呼吸版次品双闭环台账表（5 个核心数据列 + 1 个操作列）
const defectColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '高频次品款与工单', minWidth: 225, fixed: 'left', slotName: 'spuCol' },
  { prop: 'curr_defect_rate_pct', label: '次品率与件数', width: 145, align: 'center', slotName: 'rateCol' },
  { prop: 'linked_script_approved', label: '① 生效标准话术', minWidth: 175, slotName: 'scriptGateCol' },
  { prop: 'warehouse_sign_status', label: '② 后道仓管签收', minWidth: 185, slotName: 'warehouseGateCol' },
  { prop: 'approval_status', label: '闭环状态', width: 145, align: 'center', slotName: 'loopStatusCol' },
  { prop: 'actions', label: '操作', width: 185, fixed: 'right', slotName: 'rowActions' },
]

const defectTableRows = computed<Record<string, unknown>[]>(
  () => defectRows.value as unknown as Record<string, unknown>[],
)

function asDefectRow(row: Record<string, unknown>): CsDefectReviewItem {
  return row as unknown as CsDefectReviewItem
}

function trendLabel(trend: string): string {
  if (trend === 'IMPROVED') return '改善'
  if (trend === 'WORSENED') return '恶化'
  return '持平'
}

const approvedScriptChoices = ref<CsQaScriptItem[]>([])
const approvedScriptOptions = computed<CsQaScriptItem[]>(() => {
  const merged = new Map<number, CsQaScriptItem>()
  for (const s of [...qaItems.value, ...scriptItems.value, ...approvedScriptChoices.value]) {
    if (s.approval_status === 'APPROVED') {
      merged.set(s.id, s)
    }
  }
  return Array.from(merged.values())
})

const monthlyChartOption = computed<ECBasicOption | null>(() => {
  const items = monthlyComparison.value?.items ?? []
  if (items.length === 0) {
    return null
  }
  return {
    tooltip: buildAjTooltip(),
    legend: {
      data: ['上月次品率 (%)', '本月次品率 (%)'],
      top: 0,
      right: 4,
      icon: 'circle',
      itemWidth: 8,
      itemHeight: 8,
      textStyle: { color: '#5F5A53', fontSize: 12 },
    },
    grid: { left: 46, right: 16, top: 34, bottom: 26 },
    xAxis: {
      type: 'category',
      data: items.map((i) => i.spu_code),
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { color: '#78736B', fontSize: 12 },
    },
    yAxis: {
      type: 'value',
      axisLine: { show: false },
      axisTick: { show: false },
      axisLabel: { formatter: '{value}%', color: '#78736B', fontSize: 12 },
      splitLine: { lineStyle: { color: '#EFEDE9', width: 1 } },
    },
    series: [
      {
        name: '上月次品率 (%)',
        type: 'bar',
        barMaxWidth: 26,
        data: items.map((i) => Number(i.prev_month_defect_rate ?? 0)),
        itemStyle: {
          color: buildAjBarGradient('#2D5BFF', 0.55, 0.4),
          borderRadius: [6, 6, 0, 0],
        },
      },
      {
        name: '本月次品率 (%)',
        type: 'bar',
        barMaxWidth: 26,
        data: items.map((i) => Number(i.curr_defect_rate ?? 0)),
        itemStyle: {
          color: buildAjBarGradient('#E8458B'),
          borderRadius: [6, 6, 0, 0],
        },
      },
    ],
  }
})

async function fetchDefectsAndComparison(): Promise<void> {
  defectsLoading.value = true
  defectsError.value = ''
  try {
    const [listRes, compRes] = await Promise.all([
      listCsDefectReviews({
        review_month: defectFilters.review_month || undefined,
        keyword: defectFilters.keyword || undefined,
        page: 1,
        page_size: 50,
      }),
      getCsMonthlyDefectComparison({
        review_month: defectFilters.review_month || undefined,
      }),
    ])
    defectRows.value = listRes.records
    defectSummary.value = listRes.summary
    monthlyComparison.value = compRes
  } catch (err: unknown) {
    defectsError.value = err instanceof Error ? err.message : '加载次品复盘双闭环与月度对比失败'
  } finally {
    defectsLoading.value = false
  }
}

function openWarehouseSignDrawer(row: CsDefectReviewItem): void {
  warehouseSignError.value = ''
  warehouseSignForm.entry_id = row.id
  warehouseSignForm.entry_code = row.entry_code
  warehouseSignForm.spu_code = row.spu_code
  warehouseSignForm.rework_plan = row.rework_plan || ''
  warehouseSignForm.version = row.version
  warehouseSignDrawerVisible.value = true
}

async function handleSubmitWarehouseSign(): Promise<void> {
  warehouseSignError.value = ''
  if (!warehouseSignForm.rework_plan.trim()) {
    warehouseSignError.value = '请填写后道仓管全检返修与拦截执行方案'
    return
  }
  signingWarehouse.value = true
  try {
    await runCsModeBAction(
      {
        action: 'SIGN_WAREHOUSE_WARN',
        entry_id: warehouseSignForm.entry_id,
        rework_plan: warehouseSignForm.rework_plan.trim(),
        version: warehouseSignForm.version,
      },
      {
        onConflictResolved: () => {
          warehouseSignDrawerVisible.value = false
          void fetchDefectsAndComparison()
        },
      },
    )
    warehouseSignDrawerVisible.value = false
    ElMessage.success(`后道仓管已签收品控预警单 (${warehouseSignForm.spu_code})`)
    await fetchDefectsAndComparison()
  } catch (err: unknown) {
    warehouseSignError.value = err instanceof Error ? err.message : '签收品控预警单失败'
  } finally {
    signingWarehouse.value = false
  }
}

function openCloseLoopDrawer(row: CsDefectReviewItem): void {
  closeLoop42207Err.value = null
  closeLoopError.value = ''
  closeLoopForm.entry_id = row.id
  closeLoopForm.entry_code = row.entry_code
  closeLoopForm.spu_code = row.spu_code
  closeLoopForm.linked_script_id = row.linked_standard_script_id ?? null
  closeLoopForm.close_note = ''
  closeLoopForm.version = row.version
  closeLoopDrawerVisible.value = true
  if (approvedScriptOptions.value.length === 0) {
    void listCsQaScripts({ approval_status: 'APPROVED', page: 1, page_size: 50 })
      .then((res) => {
        approvedScriptChoices.value = res.records
      })
      .catch(() => {
        // Ignore silent option preload failure
      })
  }
}

async function handleSubmitCloseLoop(): Promise<void> {
  closeLoop42207Err.value = null
  closeLoopError.value = ''
  closingLoop.value = true
  try {
    await runCsModeBAction(
      {
        action: 'CLOSE_DEFECT_LOOP',
        entry_id: closeLoopForm.entry_id,
        linked_script_id: closeLoopForm.linked_script_id,
        close_note: closeLoopForm.close_note.trim() || '双闭环核验通过',
        version: closeLoopForm.version,
      },
      {
        onConflictResolved: () => {
          closeLoopDrawerVisible.value = false
          void fetchDefectsAndComparison()
        },
      },
    )
    closeLoopDrawerVisible.value = false
    ElMessage.success('品控双闭环核验通过，已正式结案')
    await fetchDefectsAndComparison()
  } catch (err: unknown) {
    const err42207 = extractDualLoopUnmetError(err)
    if (err42207) {
      closeLoop42207Err.value = err42207
      return
    }
    closeLoopError.value = err instanceof Error ? err.message : '闭环关单提交失败'
  } finally {
    closingLoop.value = false
  }
}

async function uploadDefectsExcel(file: File): Promise<ExcelImportOutcome> {
  defect42223Error.value = ''
  try {
    const res = await importDefectsExcel(file, defectFilters.review_month || undefined)
    await fetchDefectsAndComparison()
    return {
      successSummary: `成功导入 ${res.imported_cnt} 条次品记录，命中高频次品 ${res.high_freq_cnt} 款（派发工单 ${res.chk036_tickets.length} 张）`,
      errors: [],
    }
  } catch (err: unknown) {
    const missingCols = extractDefectMissingColsError(err)
    const rowErrors = extractExcelErrorsFromError(err)
    if (missingCols) {
      defect42223Error.value = missingCols
      if (rowErrors.length > 0) {
        return { successSummary: '', errors: rowErrors }
      }
      throw err
    }
    if (rowErrors.length > 0) {
      return { successSummary: '', errors: rowErrors }
    }
    throw err
  }
}

function triggerDownload(blob: Blob, filename: string): void {
  if (typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
    return
  }
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

async function handleDownloadComplaintsTemplate(): Promise<void> {
  try {
    triggerDownload(await downloadComplaintsTemplate(), 'cs_complaints_template.xlsx')
  } catch {
    ElMessage.error('下载周度客诉模板失败')
  }
}

async function handleDownloadDefectsTemplate(): Promise<void> {
  try {
    triggerDownload(await downloadDefectsTemplate(), 'cs_defects_template.xlsx')
  } catch {
    ElMessage.error('下载《次品表》模板失败')
  }
}

function loadActiveSubTab(): void {
  if (subTab.value === 'qa') {
    void fetchQaList()
  } else if (subTab.value === 'scripts') {
    void fetchScripts()
  } else {
    void fetchDefectsAndComparison()
  }
}

watch(
  () => props.initialSpuCode,
  (spu) => {
    if (spu) {
      qaFilters.spu_code = spu
      scriptFilters.spu_code = spu
      defectFilters.keyword = spu
      askForm.spu_code = spu
      polishForm.spu_code = spu
    }
  },
)

watch(subTab, () => {
  loadActiveSubTab()
})

onMounted(() => {
  loadActiveSubTab()
})

defineExpose({
  subTab,
  showMonthlyTrend,
  qaFilters,
  askForm,
  qaPublishForm,
  polishForm,
  warehouseSignForm,
  closeLoopForm,
  fetchQaList,
  fetchScripts,
  fetchDefectsAndComparison,
  openQaPublishDrawer,
  openWarehouseSignDrawer,
  openCloseLoopDrawer,
  handleSubmitCloseLoop,
  handleAuditScript,
  uploadDefectsExcel,
})
</script>

<template>
  <section class="mode-b-shell" data-testid="cs-mode-b-workbench">
    <div class="mode-b-nav">
      <AjSegmented
        v-model="subTab"
        :options="MODE_B_TAB_OPTIONS"
        aria-label="话术与次品闭环子模块切换"
        data-testid="cs-mode-b-tabs"
      />
    </div>

    <!-- ==================== Sub-Tab 1: 商品问答协同 ==================== -->
    <div v-if="subTab === 'qa'" class="aj-panel tab-stack">
      <div class="aj-toolbar-inline">
        <div class="filter-group">
          <el-input
            v-model="qaFilters.spu_code"
            clearable
            placeholder="搜索 SPU 货号"
            style="width: 210px"
            @keyup.enter="fetchQaList"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-popover placement="bottom-start" :width="240" trigger="click">
            <template #reference>
              <el-button plain :icon="Filter">
                <span>筛选{{ qaFilters.approval_status ? ' (1)' : '' }}</span>
                <el-icon class="el-icon--right"><ArrowDown /></el-icon>
              </el-button>
            </template>
            <div class="popover-filter-box">
              <span class="sub-line">问答处理状态</span>
              <el-select
                v-model="qaFilters.approval_status"
                clearable
                placeholder="全部状态"
                :teleported="false"
                @change="fetchQaList"
              >
                <el-option label="待商品专员答复" value="DRAFT" />
                <el-option label="已沉淀上线" value="APPROVED" />
              </el-select>
            </div>
          </el-popover>

          <el-button plain :icon="Refresh" :loading="qaLoading" @click="fetchQaList">
            刷新
          </el-button>
        </div>

        <div class="btn-group">
          <el-button
            v-if="canUseAssistant"
            type="primary"
            :icon="Plus"
            data-testid="open-qa-ask-btn"
            @click="askDrawerVisible = true"
          >
            发起商品专业提问
          </el-button>
        </div>
      </div>

      <el-alert v-if="qaError" :title="qaError" type="error" show-icon />

      <div v-if="qaItems.length > 0" class="cards-stack" data-testid="cs-qa-list">
        <article v-for="item in qaItems" :key="item.id" class="item-card">
          <div class="item-head">
            <div class="title-cluster">
              <span class="cell-code aj-num">{{ item.entry_code }}</span>
              <span v-if="item.spu_code" class="aj-pill aj-pill--muted aj-num">{{ item.spu_code }}</span>
              <span class="aj-pill aj-pill--info">{{ item.issue_theme_tag }}</span>
              <StatusBadge
                :status="item.approval_status === 'APPROVED' ? 'success' : 'warning'"
                :label="item.approval_status === 'APPROVED' ? '已沉淀至客服知识库' : '待商品专员答复'"
                :data-testid="`qa-status-${item.id}`"
              />
              <StatusBadge
                v-if="item.degraded_to_manual"
                status="warning"
                label="结构化降级草稿"
                data-testid="qa-degraded-badge"
              />
            </div>
            <div v-if="canAnswerQa" class="btn-group">
              <el-button
                plain
                :loading="qaDraftingId === item.id"
                :data-testid="`qa-draft-btn-${item.id}`"
                @click="handleGenerateQaDraft(item)"
              >
                生成专业草稿
              </el-button>
              <el-button
                type="primary"
                :data-testid="`qa-open-publish-btn-${item.id}`"
                @click="openQaPublishDrawer(item)"
              >
                编辑并采纳沉淀
              </el-button>
            </div>
          </div>
          <p class="body-line"><span class="cell-title">一线提问：</span>{{ item.question_text }}</p>
          <p v-if="item.approved_standard_text || item.ai_draft_text" class="body-line answer-box">
            <span class="cell-title">{{ item.approval_status === 'APPROVED' ? '已生效标准答复：' : '专业答复建议：' }}</span>
            {{ item.approved_standard_text || item.ai_draft_text }}
          </p>
        </article>
      </div>
      <div v-else class="empty-hint">暂无商品客服协同问答记录。</div>
    </div>

    <!-- ==================== Sub-Tab 2: 客诉脱敏与话术审批 ==================== -->
    <div v-else-if="subTab === 'scripts'" class="aj-panel tab-stack">
      <div class="aj-toolbar-inline">
        <div class="filter-group">
          <el-input
            v-model="scriptFilters.spu_code"
            clearable
            placeholder="搜索 SPU 货号"
            style="width: 210px"
            @keyup.enter="fetchScripts"
          >
            <template #prefix>
              <el-icon><Search /></el-icon>
            </template>
          </el-input>

          <el-popover placement="bottom-start" :width="250" trigger="click">
            <template #reference>
              <el-button plain :icon="Filter">
                <span>筛选{{ scriptFilters.approval_status ? ' (1)' : '' }}</span>
                <el-icon class="el-icon--right"><ArrowDown /></el-icon>
              </el-button>
            </template>
            <div class="popover-filter-box">
              <span class="sub-line">话术审核状态</span>
              <el-select
                v-model="scriptFilters.approval_status"
                clearable
                placeholder="全部审核态"
                :teleported="false"
                @change="fetchScripts"
              >
                <el-option label="待核准（一线不可见）" value="DRAFT" />
                <el-option label="已生效上线" value="APPROVED" />
                <el-option label="已驳回" value="REJECTED" />
              </el-select>
            </div>
          </el-popover>

          <el-button plain :icon="Refresh" :loading="scriptsLoading" @click="fetchScripts">
            刷新
          </el-button>
        </div>

        <div class="btn-group">
          <el-button plain :icon="Download" @click="handleDownloadComplaintsTemplate">
            下载模板
          </el-button>
          <el-button
            v-if="canUseAssistant"
            plain
            :icon="Upload"
            data-testid="open-complaints-import-btn"
            @click="complaintImportVisible = true"
          >
            导入周度客诉
          </el-button>
          <el-button
            v-if="canUseAssistant"
            type="primary"
            :icon="Plus"
            data-testid="open-complaint-polish-btn"
            @click="polishDrawerVisible = true"
          >
            粘贴客诉脱敏润色
          </el-button>
        </div>
      </div>

      <div v-if="script40303Error" class="error-banner-red" data-testid="script-40303-banner">
        <span>40303 防自审拦截：{{ script40303Error }}</span>
      </div>
      <div v-if="script40001Error" class="error-banner-red" data-testid="script-40001-banner">
        <span>绝对化违禁词拦截：{{ script40001Error.message }}</span>
      </div>
      <el-alert v-if="scriptsError" :title="scriptsError" type="error" show-icon />

      <div v-if="scriptItems.length > 0" class="cards-stack" data-testid="cs-scripts-list">
        <article v-for="item in scriptItems" :key="item.id" class="item-card">
          <div class="item-head">
            <div class="title-cluster">
              <span class="cell-code aj-num">{{ item.entry_code }}</span>
              <span v-if="item.spu_code" class="aj-pill aj-pill--muted aj-num">{{ item.spu_code }}</span>
              <span class="aj-pill aj-pill--info">{{ item.issue_theme_tag }}</span>

              <StatusBadge
                v-if="item.approval_status === 'APPROVED' && item.frontline_visible"
                status="success"
                label="已生效上线"
                :data-testid="`script-approved-badge-${item.id}`"
              />
              <StatusBadge
                v-else-if="item.approval_status === 'REJECTED'"
                status="danger"
                label="已驳回"
              />
              <span
                v-else
                class="aj-pill aj-pill--warning"
                :data-testid="`script-unapproved-badge-${item.id}`"
              >
                <span class="aj-pill__dot" />
                <el-icon><Lock /></el-icon>
                <span>未核准·一线不可见</span>
              </span>

              <StatusBadge
                v-if="item.degraded_to_manual"
                status="warning"
                label="规则三段式草稿"
                data-testid="script-degraded-badge"
              />
            </div>

            <div
              v-if="canApproveScript && item.approval_status !== 'APPROVED'"
              class="btn-group"
            >
              <el-button
                type="primary"
                :icon="Check"
                :disabled="isSelfCreatedScript(item)"
                :loading="auditSubmittingId === item.id"
                :data-testid="`approve-script-btn-${item.id}`"
                @click="handleAuditScript(item, 'APPROVE')"
              >
                核准上线
              </el-button>
              <el-button
                type="danger"
                plain
                :icon="Close"
                :disabled="isSelfCreatedScript(item)"
                :loading="auditSubmittingId === item.id"
                :data-testid="`reject-script-btn-${item.id}`"
                @click="handleAuditScript(item, 'REJECT')"
              >
                驳回
              </el-button>
            </div>
          </div>

          <div v-if="item.masked_complaint_excerpt" class="pii-preview-box">
            <span class="cell-title">脱敏客诉摘录：</span>
            <span>{{ item.masked_complaint_excerpt }}</span>
          </div>

          <div class="three-part-grid">
            <div class="part-box">
              <span class="part-label">① 共情安抚</span>
              <p>{{ item.empathy_part || '—' }}</p>
            </div>
            <div class="part-box">
              <span class="part-label">② 专业解释</span>
              <p>{{ item.explanation_part || '—' }}</p>
            </div>
            <div class="part-box">
              <span class="part-label">③ 解决方案</span>
              <p>{{ item.solution_part || '—' }}</p>
            </div>
          </div>
        </article>
      </div>
      <div v-else class="empty-hint">暂无客诉三段式话术记录，可导入周度客诉表或粘贴客诉原文润色。</div>
    </div>

    <!-- ==================== Sub-Tab 3: 次品双闭环复盘 ==================== -->
    <div v-else class="tab-stack">
      <section class="aj-panel tab-stack">
        <div class="aj-toolbar-inline">
          <div class="filter-group">
            <el-input
              v-model="defectFilters.review_month"
              placeholder="复盘月份 (YYYY-MM)"
              style="width: 155px"
              @keyup.enter="fetchDefectsAndComparison"
            />
            <el-input
              v-model="defectFilters.keyword"
              clearable
              placeholder="搜索 SPU 或次品主题"
              style="width: 215px"
              @keyup.enter="fetchDefectsAndComparison"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>
            <el-button
              plain
              :icon="Refresh"
              :loading="defectsLoading"
              @click="fetchDefectsAndComparison"
            >
              刷新
            </el-button>
          </div>

          <div class="btn-group">
            <el-button plain :icon="Download" @click="handleDownloadDefectsTemplate">
              下载模板
            </el-button>
            <el-button
              v-if="canImportDefects"
              type="primary"
              :icon="Upload"
              data-testid="open-defects-import-btn"
              @click="defectImportVisible = true"
            >
              导入《次品表》
            </el-button>
          </div>
        </div>

        <div class="summary-pills">
          <span class="aj-pill aj-pill--muted aj-num">复盘记录：{{ defectSummary.total_cnt }}</span>
          <StatusBadge
            status="danger"
            :label="`待双闭环：${defectSummary.dual_loop_open_cnt}`"
            :pulse="defectSummary.dual_loop_open_cnt > 0"
          />
          <StatusBadge
            status="warning"
            :label="`待后道仓管签收：${defectSummary.unsigned_warn_cnt}`"
          />
          <StatusBadge
            status="success"
            :label="`已结案：${defectSummary.dual_loop_closed_cnt}`"
          />
        </div>

        <div v-if="defect42223Error" class="error-banner-red" data-testid="defect-42223-banner">
          <span>42223 次品表缺列拦截：{{ defect42223Error }}</span>
        </div>
        <el-alert v-if="defectsError" :title="defectsError" type="error" show-icon />

        <SmartBizTable
          :data="defectTableRows"
          :columns="defectColumns"
          :loading="defectsLoading"
          row-key="id"
          data-testid="cs-defects-table"
        >
          <template #spuCol="{ row }">
            <div class="cell-stack">
              <div class="title-cluster">
                <span class="cell-code aj-num">{{ asDefectRow(row).spu_code }}</span>
                <StatusBadge
                  v-if="asDefectRow(row).chk036_ticket_no"
                  status="danger"
                  :label="`CHK-036 · ${asDefectRow(row).chk036_ticket_no}`"
                  :pulse="asDefectRow(row).approval_status !== 'DUAL_LOOP_CLOSED'"
                  :data-testid="`chk036-ticket-badge-${asDefectRow(row).id}`"
                />
              </div>
              <span class="sub-line">
                {{ asDefectRow(row).spu_name }} · {{ asDefectRow(row).issue_theme_tag }}
              </span>
            </div>
          </template>

          <template #rateCol="{ row }">
            <div class="cell-stack">
              <span class="cell-code aj-num text-danger">{{ asDefectRow(row).curr_defect_rate_pct }}%</span>
              <span class="sub-line aj-num">
                {{ asDefectRow(row).defect_qty }} / {{ asDefectRow(row).shipped_qty }} 件
              </span>
            </div>
          </template>

          <template #scriptGateCol="{ row }">
            <StatusBadge
              :status="asDefectRow(row).linked_script_approved ? 'success' : 'danger'"
              :label="
                asDefectRow(row).linked_script_approved
                  ? `① 已关联 ${asDefectRow(row).linked_script_code || `#${asDefectRow(row).linked_standard_script_id}`}`
                  : '① 缺已核准标准话术'
              "
              :data-testid="`loop-script-status-${asDefectRow(row).id}`"
            />
          </template>

          <template #warehouseGateCol="{ row }">
            <StatusBadge
              :status="asDefectRow(row).warehouse_sign_status === 'SIGNED_EXECUTING' ? 'success' : 'warning'"
              :label="
                asDefectRow(row).warehouse_sign_status === 'SIGNED_EXECUTING'
                  ? `② 仓管已签收 (${asDefectRow(row).warehouse_signed_by_name || '已核验'})`
                  : '② 待后道仓管签收'
              "
              :data-testid="`loop-warehouse-status-${asDefectRow(row).id}`"
            />
          </template>

          <template #loopStatusCol="{ row }">
            <StatusBadge
              v-if="asDefectRow(row).approval_status === 'DUAL_LOOP_CLOSED'"
              status="success"
              label="已结案"
              :data-testid="`dual-loop-closed-badge-${asDefectRow(row).id}`"
            />
            <StatusBadge
              v-else
              status="warning"
              label="待双闭环"
              :data-testid="`dual-loop-open-badge-${asDefectRow(row).id}`"
            />
          </template>

          <template #rowActions="{ row }">
            <div class="btn-group">
              <el-button
                v-if="
                  canWarehouseSign &&
                    asDefectRow(row).warehouse_sign_status !== 'SIGNED_EXECUTING'
                "
                link
                type="warning"
                :data-testid="`warehouse-sign-btn-${asDefectRow(row).id}`"
                @click="openWarehouseSignDrawer(asDefectRow(row))"
              >
                仓管签收
              </el-button>
              <el-button
                v-if="
                  canApproveScript &&
                    asDefectRow(row).approval_status !== 'DUAL_LOOP_CLOSED'
                "
                link
                type="primary"
                :data-testid="`close-defect-loop-btn-${asDefectRow(row).id}`"
                @click="openCloseLoopDrawer(asDefectRow(row))"
              >
                闭环关单
              </el-button>
            </div>
          </template>
        </SmartBizTable>
      </section>

      <!-- 单行折叠条：月度次品率改善对比（避免图表常驻挤压主表） -->
      <template v-if="monthlyComparison">
        <div class="aj-collapsible-bar" data-testid="toggle-monthly-trend-bar">
          <div class="summary-pills">
            <span class="cell-title aj-num">
              月度次品率改善对比 ({{ monthlyComparison.prev_month }} → {{ monthlyComparison.review_month }})
            </span>
            <StatusBadge status="success" :label="`改善 ${monthlyComparison.summary.improved_cnt} 款`" />
            <StatusBadge status="danger" :label="`恶化 ${monthlyComparison.summary.worsened_cnt} 款`" />
            <span class="aj-pill aj-pill--muted aj-num">
              均值变动：{{ monthlyComparison.summary.avg_delta_pp }} pp
            </span>
          </div>
          <button
            type="button"
            class="aj-flow-link aj-flow-link--accent"
            data-testid="toggle-monthly-trend-btn"
            @click="showMonthlyTrend = !showMonthlyTrend"
          >
            {{ showMonthlyTrend ? '收起月度改善趋势 ▴' : '查看月度改善趋势 ▸' }}
          </button>
        </div>

        <section
          v-if="showMonthlyTrend"
          class="aj-panel tab-stack"
          data-testid="monthly-defect-comparison-card"
        >
          <EChartPanel
            :option="monthlyChartOption"
            height="230px"
            test-id="monthly-defect-mom-chart"
          />

          <div v-if="monthlyComparison.items.length > 0" class="mom-list">
            <div
              v-for="m in monthlyComparison.items"
              :key="m.id"
              class="mom-row"
              :data-testid="`mom-row-${m.spu_code}`"
            >
              <span class="cell-code aj-num">{{ m.spu_code }}</span>
              <span>{{ m.issue_theme_tag }}</span>
              <span class="aj-num">
                上月 {{ m.prev_month_defect_rate ?? '—' }}% → 本月 {{ m.curr_defect_rate }}%
              </span>
              <StatusBadge
                :status="m.trend === 'IMPROVED' ? 'success' : m.trend === 'WORSENED' ? 'danger' : 'muted'"
                :label="m.delta_pp ? `${m.delta_pp} pp` : trendLabel(m.trend)"
              />
            </div>
          </div>
        </section>
      </template>
    </div>

    <!-- 发起一线商品提问抽屉 -->
    <el-drawer v-model="askDrawerVisible" title="向商品专员发起专业答疑" size="460px">
      <el-alert v-if="askError" :title="askError" type="error" show-icon style="margin-bottom: 12px" />
      <el-form label-position="top">
        <el-form-item label="标准货号 SPU" required>
          <el-input v-model="askForm.spu_code" placeholder="如 SPU-2026AW-088" @input="askDirty = true" />
        </el-form-item>
        <el-form-item label="问题主题标签">
          <el-input v-model="askForm.issue_theme_tag" placeholder="如 机洗是否缩水" @input="askDirty = true" />
        </el-form-item>
        <el-form-item label="客户原始疑问说明" required>
          <el-input v-model="askForm.question_text" type="textarea" :rows="3" @input="askDirty = true" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="askDrawerVisible = false">取消</el-button>
          <el-button type="primary" :loading="askSubmitting" data-testid="submit-qa-ask-btn" @click="handleSubmitAsk">
            提交提问
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 商品专业问答采纳沉淀抽屉 -->
    <el-drawer
      v-model="qaPublishDrawerVisible"
      :title="`商品专业答复与沉淀：${qaPublishForm.entry_code}`"
      size="520px"
      data-testid="qa-publish-drawer"
    >
      <div v-if="qaForbiddenErr" class="error-banner-red" data-testid="qa-40001-banner">
        <span>绝对化违禁词拦截：{{ qaForbiddenErr.message }}</span>
      </div>
      <el-alert
        v-if="qaPublishError"
        :title="qaPublishError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="一线提问原文">
          <el-input :model-value="qaPublishForm.question_text" type="textarea" :rows="2" disabled />
        </el-form-item>
        <el-form-item label="标准答复话术（禁止绝对化承诺词，如“绝对不缩水”或“永不起球”）" required>
          <el-input
            v-model="qaPublishForm.approved_standard_text"
            type="textarea"
            :rows="4"
            data-testid="qa-publish-text-input"
            @input="qaPublishDirty = true"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="qaPublishDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="qaPublishing"
            data-testid="qa-publish-btn"
            @click="handlePublishQa"
          >
            采纳并沉淀至客服知识库
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 粘贴客诉脱敏润色抽屉 -->
    <el-drawer v-model="polishDrawerVisible" title="客诉脱敏与三段式话术润色" size="500px">
      <el-alert v-if="polishError" :title="polishError" type="error" show-icon style="margin-bottom: 12px" />
      <el-form label-position="top">
        <el-form-item label="关联标准货号 SPU（可选）">
          <el-input v-model="polishForm.spu_code" placeholder="如 SPU-2026AW-088" @input="polishDirty = true" />
        </el-form-item>
        <el-form-item label="客诉高频主题标签">
          <el-input v-model="polishForm.issue_theme_tag" placeholder="如 起球与袖口线头客诉" @input="polishDirty = true" />
        </el-form-item>
        <el-form-item label="客诉原文（系统入库前自动脱敏手机号、地址与昵称）" required>
          <el-input
            v-model="polishForm.raw_complaint_text"
            type="textarea"
            :rows="4"
            data-testid="complaint-raw-input"
            @input="polishDirty = true"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="polishDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="polishSubmitting"
            data-testid="submit-complaint-polish-btn"
            @click="handleSubmitPolish"
          >
            脱敏并生成三段式草稿
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 后道仓管签收品控预警单抽屉 -->
    <el-drawer
      v-model="warehouseSignDrawerVisible"
      :title="`后道仓管签收品控预警单：${warehouseSignForm.spu_code}`"
      size="460px"
      data-testid="warehouse-sign-drawer"
    >
      <el-alert
        v-if="warehouseSignError"
        :title="warehouseSignError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="后道全检返修与拦截执行方案" required>
          <el-input
            v-model="warehouseSignForm.rework_plan"
            type="textarea"
            :rows="3"
            placeholder="例如：该款剩余现货全部开箱二次质检剪线头并隔离次品"
            data-testid="warehouse-rework-plan-input"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="warehouseSignDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="signingWarehouse"
            data-testid="submit-warehouse-sign-btn"
            @click="handleSubmitWarehouseSign"
          >
            确认签收并执行全检
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 双闭环关单抽屉 (42207 铁闸) -->
    <el-drawer
      v-model="closeLoopDrawerVisible"
      :title="`品控双闭环关单核验：${closeLoopForm.spu_code}`"
      size="500px"
      data-testid="close-defect-loop-drawer"
    >
      <div v-if="closeLoop42207Err" class="error-banner-red" data-testid="defect-42207-banner">
        <span>42207 双闭环条件未满足，禁止关单：{{ closeLoop42207Err.message }}</span>
        <ul v-if="closeLoop42207Err.missing_conditions.length > 0" class="missing-ul">
          <li v-for="(cond, idx) in closeLoop42207Err.missing_conditions" :key="idx">{{ cond }}</li>
        </ul>
      </div>
      <el-alert
        v-if="closeLoopError"
        :title="closeLoopError"
        type="error"
        show-icon
        style="margin-bottom: 12px"
      />
      <el-form label-position="top">
        <el-form-item label="关联已核准标准话术（可选补绑）">
          <el-select
            v-model="closeLoopForm.linked_script_id"
            clearable
            placeholder="选择已生效标准话术"
            style="width: 100%"
          >
            <el-option
              v-for="s in approvedScriptOptions"
              :key="s.id"
              :label="`${s.entry_code} · ${s.issue_theme_tag}`"
              :value="s.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="双闭环复核结案说明">
          <el-input v-model="closeLoopForm.close_note" type="textarea" :rows="2" />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="closeLoopDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="closingLoop"
            data-testid="submit-close-defect-loop-btn"
            @click="handleSubmitCloseLoop"
          >
            核验双闭环并结案
          </el-button>
        </div>
      </template>
    </el-drawer>

    <ExcelImportDrawer
      v-model="complaintImportVisible"
      title="批量导入周度客诉记录 (.xlsx / .csv)"
      description="入库前自动脱敏手机号、昵称与地址，生成三段式草稿后进入待核准队列（客服主管核准前一线不可见）。"
      accept=".xlsx,.csv"
      :template-columns="['spu_code', 'issue_theme_tag', 'raw_complaint_text']"
      :download-template-handler="downloadComplaintsTemplate"
      template-filename="cs_complaints_template.xlsx"
      :upload-handler="uploadComplaintsExcel"
    />

    <ExcelImportDrawer
      v-model="defectImportVisible"
      title="批量导入月度《次品表》 (.xlsx / .csv)"
      description="必填列：spu_code, issue_theme_tag, defect_qty, shipped_qty。"
      accept=".xlsx,.csv"
      :template-columns="['spu_code', 'issue_theme_tag', 'defect_qty', 'shipped_qty', 'prev_month_defect_rate']"
      :download-template-handler="downloadDefectsTemplate"
      template-filename="cs_defects_template.xlsx"
      :upload-handler="uploadDefectsExcel"
    />
  </section>
</template>

<style scoped>
.mode-b-shell,
.tab-stack,
.cards-stack,
.cell-stack,
.mom-list {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}

.mode-b-nav {
  display: flex;
  align-items: center;
}

.item-head,
.mom-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group,
.title-cluster,
.summary-pills {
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

.item-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px 20px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
}

.cell-code {
  font-size: var(--aj-fs-body);
  font-weight: 600;
  color: var(--aj-ink);
}

.cell-title {
  font-size: var(--aj-fs-body);
  font-weight: 500;
  color: var(--aj-ink);
}

.body-line {
  margin: 0;
  font-size: var(--aj-fs-body);
  color: var(--aj-ink);
  line-height: 1.6;
}

.answer-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-emerald-tint);
  border: 1px solid rgba(0, 166, 126, 0.25);
  color: var(--aj-ink);
}

.pii-preview-box {
  padding: 10px 14px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-label);
  color: var(--aj-ink-2);
}

.three-part-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}

.part-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-label);
}

.part-box p {
  margin: 6px 0 0;
  color: var(--aj-ink);
  line-height: 1.6;
}

.part-label {
  font-weight: 600;
  color: var(--aj-cobalt-ink);
}

.mom-row {
  padding: 12px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-label);
}

.error-banner-red {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.3);
  color: var(--aj-risk-high-ink);
  font-size: var(--aj-fs-label);
}

.missing-ul {
  margin: 6px 0 0;
  padding-left: 18px;
}

.sub-line,
.empty-hint {
  font-size: var(--aj-fs-caption);
  color: var(--aj-ink-3);
}

.text-danger {
  color: var(--aj-risk-high-ink);
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 12px;
}

@media (max-width: 960px) {
  .three-part-grid {
    grid-template-columns: 1fr;
  }
}
</style>
