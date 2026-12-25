<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  Check,
  Close,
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
import EChartPanel from '@/components/EChartPanel.vue'
import ExcelImportDrawer, { type ExcelImportOutcome } from '@/components/ExcelImportDrawer.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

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

const authStore = useAuthStore()

// RBAC 显式计算（兼顾路由注册与无指令插件单元测试）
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
// Sub-Tab 1: 商品客服专业问答协同 (REQ-014)
// =========================================================================
const qaLoading = ref<boolean>(false)
const qaError = ref<string>('')
const qaItems = ref<CsQaScriptItem[]>([])
const qaFilters = reactive({
  spu_code: props.initialSpuCode || '',
  keyword: '',
  approval_status: '' as '' | 'DRAFT' | 'APPROVED' | 'REJECTED',
})

// 提问抽屉 (QA_ASK)
const askDrawerVisible = ref<boolean>(false)
const askSubmitting = ref<boolean>(false)
const askDirty = ref<boolean>(false)
const askError = ref<string>('')
const askForm = reactive({
  spu_code: props.initialSpuCode || '',
  issue_theme_tag: '',
  question_text: '',
})

useUnsavedGuard({
  formKey: 'page014:qa-ask-form',
  label: '一线客服疑难提问单',
  isDirty: () => askDrawerVisible.value && askDirty.value,
  getDraftPayload: () => ({ ...askForm }),
})

// 商品专员答复与采纳沉淀抽屉 (QA_DRAFT + QA_PUBLISH)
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
      ElMessage.warning('AI 响应超时已安全降级为结构化草稿，请人工核对后采纳沉淀')
    }
    await fetchQaList()
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '生成 AI 专业答复草稿失败')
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
    ElMessage.success('已采纳并沉淀至客服知识库（Redis 一线热点缓存已实时刷新）')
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
// Sub-Tab 2: 周度客诉脱敏与三段式话术审批 (REQ-056)
// =========================================================================
const scriptsLoading = ref<boolean>(false)
const scriptsError = ref<string>('')
const scriptItems = ref<CsQaScriptItem[]>([])
const scriptFilters = reactive({
  spu_code: '',
  approval_status: '' as '' | 'DRAFT' | 'APPROVED' | 'REJECTED',
  keyword: '',
})
const complaintImportVisible = ref<boolean>(false)
const polishDrawerVisible = ref<boolean>(false)
const polishSubmitting = ref<boolean>(false)
const polishDirty = ref<boolean>(false)
const polishError = ref<string>('')
const polishForm = reactive({
  spu_code: '',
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

// 话术审批状态 (SCRIPT_AUDIT)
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
        ? '已完成 PII 脱敏与规则三段式草稿（未核准·一线不可见），待客服主管审核上线'
        : '已完成 PII 脱敏与 AI 三段式润色（未核准·一线不可见），待客服主管审核上线',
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
        ? `话术 ${item.entry_code} 已核准上线，一线秒查立即可见！`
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
// Sub-Tab 3: 次品表高频款 CHK-036 双闭环与月度品控复盘 (REQ-057)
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
const defectFilters = reactive({
  review_month: '2026-12',
  keyword: '',
})
const defectImportVisible = ref<boolean>(false)
const defect42223Error = ref<string>('')

// 后道仓管签收弹窗 (SIGN_WAREHOUSE_WARN)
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

// CHK-036 双闭环关单弹窗 (CLOSE_DEFECT_LOOP -> 42207)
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

// 严格 0 成本字段的次品复盘列定义
const defectColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '高频次品款 / 主题', width: 205, fixed: 'left', slotName: 'spuCol' },
  { prop: 'curr_defect_rate_pct', label: '次品数 / 次品率', width: 145, align: 'center', slotName: 'rateCol' },
  { prop: 'chk036_ticket_no', label: 'CHK-036 工单', width: 155, align: 'center', slotName: 'ticketCol' },
  { prop: 'linked_script_approved', label: '① 生效标准话术', width: 165, slotName: 'scriptGateCol' },
  { prop: 'warehouse_sign_status', label: '② 后道仓管签收', width: 185, slotName: 'warehouseGateCol' },
  { prop: 'approval_status', label: '双闭环状态', width: 150, align: 'center', slotName: 'loopStatusCol' },
  { prop: 'actions', label: '操作', width: 185, fixed: 'right', slotName: 'rowActions' },
]

const defectTableRows = computed<Record<string, unknown>[]>(
  () => defectRows.value as unknown as Record<string, unknown>[],
)

function asDefectRow(row: Record<string, unknown>): CsDefectReviewItem {
  return row as unknown as CsDefectReviewItem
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
    tooltip: { trigger: 'axis' },
    legend: { data: ['上月次品率(%)', '本月次品率(%)'], top: 4 },
    grid: { left: 44, right: 20, top: 36, bottom: 28 },
    xAxis: { type: 'category', data: items.map((i) => i.spu_code) },
    yAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
    series: [
      {
        name: '上月次品率(%)',
        type: 'bar',
        data: items.map((i) => Number(i.prev_month_defect_rate ?? 0)),
        itemStyle: { color: '#94a3b8' },
      },
      {
        name: '本月次品率(%)',
        type: 'bar',
        data: items.map((i) => Number(i.curr_defect_rate ?? 0)),
        itemStyle: { color: '#dc2626' },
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
    ElMessage.success('CHK-036 品控双闭环核验通过，已正式结案 (DUAL_LOOP_CLOSED)')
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
      successSummary: `成功导入 ${res.imported_cnt} 条次品记录，命中高频次品 ${res.high_freq_cnt} 款（派发 CHK-036: ${res.chk036_tickets.length} 张）`,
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

watch(subTab, () => {
  loadActiveSubTab()
})

onMounted(() => {
  loadActiveSubTab()
})

defineExpose({
  subTab,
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
    <el-tabs v-model="subTab" type="border-card" data-testid="cs-mode-b-tabs">
      <!-- ==================== Sub-Tab 1: 商品客服专业问答协同 (REQ-014) ==================== -->
      <el-tab-pane label="1. 商品客服专业问答协同 (REQ-014)" name="qa">
        <div class="tab-stack">
          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="qaFilters.spu_code"
                size="small"
                clearable
                placeholder="按 SPU 货号筛选"
                style="width: 185px"
                @keyup.enter="fetchQaList"
              >
                <template #prefix>
                  <el-icon><Search /></el-icon>
                </template>
              </el-input>
              <el-select
                v-model="qaFilters.approval_status"
                size="small"
                clearable
                placeholder="全部状态"
                style="width: 145px"
                @change="fetchQaList"
              >
                <el-option label="待答复/草稿" value="DRAFT" />
                <el-option label="已沉淀上线" value="APPROVED" />
              </el-select>
              <el-button size="small" plain :icon="Refresh" :loading="qaLoading" @click="fetchQaList">
                刷新
              </el-button>
            </div>

            <div class="btn-group">
              <el-button
                v-if="canUseAssistant"
                size="small"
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
                  <strong class="mono">{{ item.entry_code }}</strong>
                  <el-tag v-if="item.spu_code" size="small" effect="plain">{{ item.spu_code }}</el-tag>
                  <el-tag size="small" type="primary" effect="plain">{{ item.issue_theme_tag }}</el-tag>
                  <el-tag
                    :type="item.approval_status === 'APPROVED' ? 'success' : 'warning'"
                    effect="dark"
                    size="small"
                    :data-testid="`qa-status-${item.id}`"
                  >
                    {{ item.approval_status === 'APPROVED' ? '已沉淀至客服知识库' : '待商品专员答复' }}
                  </el-tag>
                  <el-tag
                    v-if="item.degraded_to_manual"
                    type="warning"
                    effect="plain"
                    size="small"
                    data-testid="qa-degraded-badge"
                  >
                    AI 超时降级人工草稿
                  </el-tag>
                </div>
                <div v-if="canAnswerQa" class="btn-group">
                  <el-button
                    size="small"
                    plain
                    type="primary"
                    :loading="qaDraftingId === item.id"
                    :data-testid="`qa-draft-btn-${item.id}`"
                    @click="handleGenerateQaDraft(item)"
                  >
                    AI 生成专业草稿
                  </el-button>
                  <el-button
                    size="small"
                    type="success"
                    :data-testid="`qa-open-publish-btn-${item.id}`"
                    @click="openQaPublishDrawer(item)"
                  >
                    编辑并采纳沉淀
                  </el-button>
                </div>
              </div>
              <p class="body-line"><strong>一线提问：</strong>{{ item.question_text }}</p>
              <p v-if="item.approved_standard_text || item.ai_draft_text" class="body-line answer-box">
                <strong>{{ item.approval_status === 'APPROVED' ? '已生效标准答复：' : 'AI 专业草稿：' }}</strong>
                {{ item.approved_standard_text || item.ai_draft_text }}
              </p>
            </article>
          </div>
          <div v-else class="empty-hint">暂无商品客服协同问答记录。</div>
        </div>
      </el-tab-pane>

      <!-- ==================== Sub-Tab 2: 周度客诉脱敏与三段式话术审批 (REQ-056) ==================== -->
      <el-tab-pane label="2. 周度客诉脱敏与三段式话术审批 (REQ-056)" name="scripts">
        <div class="tab-stack">
          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="scriptFilters.spu_code"
                size="small"
                clearable
                placeholder="按 SPU 货号筛选"
                style="width: 175px"
                @keyup.enter="fetchScripts"
              />
              <el-select
                v-model="scriptFilters.approval_status"
                size="small"
                clearable
                placeholder="全部审核态"
                style="width: 155px"
                @change="fetchScripts"
              >
                <el-option label="待核准 (一线不可见)" value="DRAFT" />
                <el-option label="已生效上线 (APPROVED)" value="APPROVED" />
                <el-option label="已驳回 (REJECTED)" value="REJECTED" />
              </el-select>
              <el-button size="small" plain :icon="Refresh" :loading="scriptsLoading" @click="fetchScripts">
                刷新
              </el-button>
            </div>

            <div class="btn-group">
              <el-button size="small" plain :icon="Download" @click="handleDownloadComplaintsTemplate">
                下载客诉模板
              </el-button>
              <el-button
                v-if="canUseAssistant"
                size="small"
                plain
                type="primary"
                :icon="Upload"
                data-testid="open-complaints-import-btn"
                @click="complaintImportVisible = true"
              >
                导入周度客诉 (.xlsx)
              </el-button>
              <el-button
                v-if="canUseAssistant"
                size="small"
                type="primary"
                :icon="Plus"
                data-testid="open-complaint-polish-btn"
                @click="polishDrawerVisible = true"
              >
                粘贴客诉 AI 脱敏润色
              </el-button>
            </div>
          </div>

          <div v-if="script40303Error" class="error-banner-red" data-testid="script-40303-banner">
            <strong>40303 防自审拦截：</strong>{{ script40303Error }}
          </div>
          <div v-if="script40001Error" class="error-banner-red" data-testid="script-40001-banner">
            <strong>绝对化违禁词拦截：</strong>{{ script40001Error.message }}
          </div>
          <el-alert v-if="scriptsError" :title="scriptsError" type="error" show-icon />

          <div v-if="scriptItems.length > 0" class="cards-stack" data-testid="cs-scripts-list">
            <article v-for="item in scriptItems" :key="item.id" class="item-card">
              <div class="item-head">
                <div class="title-cluster">
                  <strong class="mono">{{ item.entry_code }}</strong>
                  <el-tag v-if="item.spu_code" size="small" effect="plain">{{ item.spu_code }}</el-tag>
                  <el-tag size="small" type="info" effect="plain">{{ item.issue_theme_tag }}</el-tag>

                  <el-tag
                    v-if="item.approval_status === 'APPROVED' && item.frontline_visible"
                    type="success"
                    effect="dark"
                    size="small"
                    :data-testid="`script-approved-badge-${item.id}`"
                  >
                    已生效上线
                  </el-tag>
                  <el-tag
                    v-else-if="item.approval_status === 'REJECTED'"
                    type="danger"
                    effect="dark"
                    size="small"
                  >
                    已驳回
                  </el-tag>
                  <el-tag
                    v-else
                    type="warning"
                    effect="dark"
                    size="small"
                    :data-testid="`script-unapproved-badge-${item.id}`"
                  >
                    <el-icon><Lock /></el-icon> 未核准·一线不可见
                  </el-tag>

                  <el-tag
                    v-if="item.degraded_to_manual"
                    type="warning"
                    effect="plain"
                    size="small"
                    data-testid="script-degraded-badge"
                  >
                    AI 降级规则三段式
                  </el-tag>
                </div>

                <div
                  v-if="canApproveScript && item.approval_status !== 'APPROVED'"
                  class="btn-group"
                >
                  <el-button
                    size="small"
                    type="success"
                    :icon="Check"
                    :disabled="isSelfCreatedScript(item)"
                    :loading="auditSubmittingId === item.id"
                    :data-testid="`approve-script-btn-${item.id}`"
                    @click="handleAuditScript(item, 'APPROVE')"
                  >
                    核准上线
                  </el-button>
                  <el-button
                    size="small"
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
                <strong>脱敏客诉摘录 (0 明文手机号/地址)：</strong>
                <span>{{ item.masked_complaint_excerpt }}</span>
              </div>

              <!-- 三段式标准话术结构 -->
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
      </el-tab-pane>

      <!-- ==================== Sub-Tab 3: 次品表高频款 CHK-036 双闭环与月度品控复盘 (REQ-057) ==================== -->
      <el-tab-pane label="3. 次品表高频款 CHK-036 双闭环与月度品控复盘 (REQ-057)" name="defects">
        <div class="tab-stack">
          <div class="toolbar-row">
            <div class="filter-group">
              <el-input
                v-model="defectFilters.review_month"
                size="small"
                placeholder="复盘月份 (YYYY-MM)"
                style="width: 145px"
                @keyup.enter="fetchDefectsAndComparison"
              />
              <el-input
                v-model="defectFilters.keyword"
                size="small"
                clearable
                placeholder="按 SPU 货号/次品主题检索"
                style="width: 195px"
                @keyup.enter="fetchDefectsAndComparison"
              />
              <el-button
                size="small"
                plain
                :icon="Refresh"
                :loading="defectsLoading"
                @click="fetchDefectsAndComparison"
              >
                刷新
              </el-button>
            </div>

            <div class="btn-group">
              <el-button size="small" plain :icon="Download" @click="handleDownloadDefectsTemplate">
                下载《次品表》模板
              </el-button>
              <el-button
                v-if="canImportDefects"
                size="small"
                type="primary"
                :icon="Upload"
                data-testid="open-defects-import-btn"
                @click="defectImportVisible = true"
              >
                导入《次品表》(.xlsx)
              </el-button>
            </div>
          </div>

          <div class="summary-pills">
            <el-tag size="small" effect="plain">次品复盘记录：{{ defectSummary.total_cnt }}</el-tag>
            <el-tag size="small" type="danger" effect="dark">
              双闭环待结案 (CHK-036)：{{ defectSummary.dual_loop_open_cnt }}
            </el-tag>
            <el-tag size="small" type="warning" effect="plain">
              待后道仓管签收：{{ defectSummary.unsigned_warn_cnt }}
            </el-tag>
            <el-tag size="small" type="success" effect="plain">
              已双闭环结案：{{ defectSummary.dual_loop_closed_cnt }}
            </el-tag>
          </div>

          <div v-if="defect42223Error" class="error-banner-red" data-testid="defect-42223-banner">
            <strong>42223 次品表缺列拦截：</strong>{{ defect42223Error }}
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
                <strong class="mono">{{ asDefectRow(row).spu_code }}</strong>
                <span class="sub-line">
                  {{ asDefectRow(row).spu_name }} · {{ asDefectRow(row).issue_theme_tag }}
                </span>
              </div>
            </template>

            <template #rateCol="{ row }">
              <div class="cell-stack">
                <strong class="mono text-danger">{{ asDefectRow(row).curr_defect_rate_pct }}%</strong>
                <span class="sub-line">
                  {{ asDefectRow(row).defect_qty }} / {{ asDefectRow(row).shipped_qty }} 件
                </span>
              </div>
            </template>

            <template #ticketCol="{ row }">
              <el-tag
                v-if="asDefectRow(row).chk036_ticket_no"
                type="danger"
                effect="dark"
                size="small"
                :data-testid="`chk036-ticket-badge-${asDefectRow(row).id}`"
              >
                CHK-036 · {{ asDefectRow(row).chk036_ticket_no }}
              </el-tag>
              <span v-else class="sub-line">—</span>
            </template>

            <template #scriptGateCol="{ row }">
              <el-tag
                :type="asDefectRow(row).linked_script_approved ? 'success' : 'danger'"
                effect="plain"
                size="small"
                :data-testid="`loop-script-status-${asDefectRow(row).id}`"
              >
                {{
                  asDefectRow(row).linked_script_approved
                    ? `① 已关联 ${asDefectRow(row).linked_script_code || `#${asDefectRow(row).linked_standard_script_id}`}`
                    : '① 缺已核准标准话术'
                }}
              </el-tag>
            </template>

            <template #warehouseGateCol="{ row }">
              <el-tag
                :type="asDefectRow(row).warehouse_sign_status === 'SIGNED_EXECUTING' ? 'success' : 'warning'"
                effect="plain"
                size="small"
                :data-testid="`loop-warehouse-status-${asDefectRow(row).id}`"
              >
                {{
                  asDefectRow(row).warehouse_sign_status === 'SIGNED_EXECUTING'
                    ? `② 仓管已签收 (${asDefectRow(row).warehouse_signed_by_name || '已核验'})`
                    : '② 待后道仓管签收'
                }}
              </el-tag>
            </template>

            <template #loopStatusCol="{ row }">
              <el-tag
                v-if="asDefectRow(row).approval_status === 'DUAL_LOOP_CLOSED'"
                type="success"
                effect="dark"
                size="small"
                :data-testid="`dual-loop-closed-badge-${asDefectRow(row).id}`"
              >
                DUAL_LOOP_CLOSED
              </el-tag>
              <el-tag v-else type="warning" effect="dark" size="small">
                DUAL_LOOP_OPEN
              </el-tag>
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
                  size="small"
                  :data-testid="`warehouse-sign-btn-${asDefectRow(row).id}`"
                  @click="openWarehouseSignDrawer(asDefectRow(row))"
                >
                  后道仓管签收
                </el-button>
                <el-button
                  v-if="
                    canApproveScript &&
                      asDefectRow(row).approval_status !== 'DUAL_LOOP_CLOSED'
                  "
                  link
                  type="primary"
                  size="small"
                  :data-testid="`close-defect-loop-btn-${asDefectRow(row).id}`"
                  @click="openCloseLoopDrawer(asDefectRow(row))"
                >
                  闭环关单 (CHK-036)
                </el-button>
              </div>
            </template>
          </SmartBizTable>

          <!-- 月度次品率改善对比表与 ECharts 柱状图 -->
          <section
            v-if="monthlyComparison"
            class="item-card"
            data-testid="monthly-defect-comparison-card"
          >
            <div class="item-head">
              <strong>
                月度次品率改善对比 ({{ monthlyComparison.prev_month }} →
                {{ monthlyComparison.review_month }})
              </strong>
              <div class="summary-pills">
                <el-tag size="small" type="success" effect="plain">
                  改善 {{ monthlyComparison.summary.improved_cnt }} 款
                </el-tag>
                <el-tag size="small" type="danger" effect="plain">
                  恶化 {{ monthlyComparison.summary.worsened_cnt }} 款
                </el-tag>
                <el-tag size="small" effect="plain" class="mono">
                  均值变动：{{ monthlyComparison.summary.avg_delta_pp }} pp
                </el-tag>
              </div>
            </div>

            <EChartPanel
              :option="monthlyChartOption"
              height="220px"
              test-id="monthly-defect-mom-chart"
            />

            <div v-if="monthlyComparison.items.length > 0" class="mom-list">
              <div
                v-for="m in monthlyComparison.items"
                :key="m.id"
                class="mom-row"
                :data-testid="`mom-row-${m.spu_code}`"
              >
                <strong class="mono">{{ m.spu_code }}</strong>
                <span>{{ m.issue_theme_tag }}</span>
                <span class="mono">
                  上月 {{ m.prev_month_defect_rate ?? '—' }}% → 本月 {{ m.curr_defect_rate }}%
                </span>
                <el-tag
                  size="small"
                  :type="m.trend === 'IMPROVED' ? 'success' : m.trend === 'WORSENED' ? 'danger' : 'info'"
                  effect="dark"
                >
                  {{ m.delta_pp ? `${m.delta_pp} pp` : m.trend }}
                </el-tag>
              </div>
            </div>
          </section>
        </div>
      </el-tab-pane>
    </el-tabs>

    <!-- 发起一线商品提问抽屉 -->
    <el-drawer v-model="askDrawerVisible" title="向商品专员发起专业答疑 (REQ-014)" size="460px">
      <el-alert v-if="askError" :title="askError" type="error" show-icon style="margin-bottom: 10px" />
      <el-form label-position="top" size="small">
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
      :title="`商品专业答复与一键沉淀：${qaPublishForm.entry_code}`"
      size="520px"
      data-testid="qa-publish-drawer"
    >
      <div v-if="qaForbiddenErr" class="error-banner-red" data-testid="qa-40001-banner">
        <strong>绝对化违禁词拦截：</strong>{{ qaForbiddenErr.message }}
      </div>
      <el-alert
        v-if="qaPublishError"
        :title="qaPublishError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />
      <el-form label-position="top" size="small">
        <el-form-item label="一线提问原文">
          <el-input :model-value="qaPublishForm.question_text" type="textarea" :rows="2" disabled />
        </el-form-item>
        <el-form-item label="标准答复话术（禁止绝对化承诺词，如“绝对不缩水/永不起球”）" required>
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
            type="success"
            :loading="qaPublishing"
            data-testid="qa-publish-btn"
            @click="handlePublishQa"
          >
            采纳并沉淀至客服知识库
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- 粘贴客诉 AI 脱敏润色抽屉 -->
    <el-drawer v-model="polishDrawerVisible" title="客诉脱敏与三段式话术润色 (REQ-056)" size="500px">
      <el-alert v-if="polishError" :title="polishError" type="error" show-icon style="margin-bottom: 10px" />
      <el-form label-position="top" size="small">
        <el-form-item label="关联标准货号 SPU (可选)">
          <el-input v-model="polishForm.spu_code" placeholder="如 SPU-2026AW-088" @input="polishDirty = true" />
        </el-form-item>
        <el-form-item label="客诉高频主题标签">
          <el-input v-model="polishForm.issue_theme_tag" placeholder="如 起球与袖口线头客诉" @input="polishDirty = true" />
        </el-form-item>
        <el-form-item label="客诉原文（系统入库前自动 100% 脱敏手机号/地址/昵称）" required>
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
        style="margin-bottom: 10px"
      />
      <el-form label-position="top" size="small">
        <el-form-item label="后道全检返修与拦截执行方案" required>
          <el-input
            v-model="warehouseSignForm.rework_plan"
            type="textarea"
            :rows="3"
            placeholder="例如：该款剩余现货 280 件全部开箱二次质检剪线头并隔离次品"
            data-testid="warehouse-rework-plan-input"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <div class="drawer-footer">
          <el-button @click="warehouseSignDrawerVisible = false">取消</el-button>
          <el-button
            type="warning"
            :loading="signingWarehouse"
            data-testid="submit-warehouse-sign-btn"
            @click="handleSubmitWarehouseSign"
          >
            确认签收并执行全检
          </el-button>
        </div>
      </template>
    </el-drawer>

    <!-- CHK-036 双闭环关单抽屉 (42207 铁闸) -->
    <el-drawer
      v-model="closeLoopDrawerVisible"
      :title="`CHK-036 品控双闭环关单核验：${closeLoopForm.spu_code}`"
      size="500px"
      data-testid="close-defect-loop-drawer"
    >
      <div v-if="closeLoop42207Err" class="error-banner-red" data-testid="defect-42207-banner">
        <strong>42207 双闭环条件未满足，禁止关单：</strong>{{ closeLoop42207Err.message }}
        <ul v-if="closeLoop42207Err.missing_conditions.length > 0" class="missing-ul">
          <li v-for="(cond, idx) in closeLoop42207Err.missing_conditions" :key="idx">{{ cond }}</li>
        </ul>
      </div>
      <el-alert
        v-if="closeLoopError"
        :title="closeLoopError"
        type="error"
        show-icon
        style="margin-bottom: 10px"
      />
      <el-form label-position="top" size="small">
        <el-form-item label="关联已核准标准话术 (可选补绑)">
          <el-select
            v-model="closeLoopForm.linked_script_id"
            clearable
            placeholder="选择已核准 (APPROVED) 标准话术"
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
            type="success"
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
      description="入库前 100% 自动脱敏手机号、昵称与地址，AI 生成三段式草稿后进入待核准队列（客服主管核准前一线不可见）。"
      accept=".xlsx,.csv"
      :template-columns="['spu_code', 'issue_theme_tag', 'raw_complaint_text']"
      :upload-handler="uploadComplaintsExcel"
    />

    <ExcelImportDrawer
      v-model="defectImportVisible"
      title="批量导入月度《次品表》 (.xlsx / .csv)"
      description="必填列：spu_code, issue_theme_tag, defect_qty, shipped_qty（缺列触发 42223，异常行触发 42202）。"
      accept=".xlsx,.csv"
      :template-columns="['spu_code', 'issue_theme_tag', 'defect_qty', 'shipped_qty', 'prev_month_defect_rate']"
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
  gap: 12px;
}

.toolbar-row,
.item-head,
.mom-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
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

.item-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid #e2e8f0;
  background: #ffffff;
}

.body-line {
  margin: 0;
  font-size: 13px;
  color: #1e293b;
}

.answer-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
}

.pii-preview-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  font-size: 12px;
  color: #334155;
}

.three-part-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.part-box {
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12px;
}

.part-box p {
  margin: 4px 0 0;
  color: #0f172a;
}

.part-label {
  font-weight: 700;
  color: #1d4ed8;
}

.mom-row {
  padding: 8px 10px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12px;
}

.error-banner-red {
  padding: 9px 12px;
  border-radius: 8px;
  background: #fef2f2;
  border: 1px solid #f87171;
  color: #991b1b;
  font-size: 12px;
}

.missing-ul {
  margin: 6px 0 0;
  padding-left: 18px;
}

.sub-line,
.empty-hint {
  font-size: 12px;
  color: #64748b;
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
