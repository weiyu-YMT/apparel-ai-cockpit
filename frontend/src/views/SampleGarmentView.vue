<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import {
  ArrowDown,
  Cellphone,
  Filter,
  Lock,
  Plus,
  Printer,
  Refresh,
  Search,
  WarningFilled,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  SAMPLE_STATUS_LIST,
  SAMPLE_STATUS_MAP,
  extractSampleBorrowConflict,
  formatSampleStatusLabel,
  getSampleDetail,
  inboundSample,
  listSamples,
  loanOrPatrolSample,
  type SampleAbnormalStatus,
  type SampleBorrowConflictDetail,
  type SampleBorrowPurpose,
  type SampleCreateResponse,
  type SampleGarmentDetail,
  type SampleGarmentItem,
  type SampleLedgerStats,
  type SampleLoanAndPatrolResponse,
  type SampleLoanLogItem,
  type SampleStatus,
} from '@/api/samples'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'
import { parseScannedSampleCode } from '@/utils/wecomSdk'

type SampleGroupTab = 'ALL' | 'IN_LIBRARY' | 'BORROWED' | 'OVERDUE' | 'ABNORMAL'

const BORROWED_STATUS_SET = new Set<string>([
  'PENDING_CONFIRM',
  'PENDING_SHOOTING',
  'BORROWED_LIVE',
  'PENDING_RETURN',
])

const authStore = useAuthStore()
const { goToFlow, readFlowQuery } = useCrossPageFlow()

const canWriteSample = computed<boolean>(() => authStore.hasPerm('product:sample:write'))

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const records = ref<SampleGarmentItem[]>([])
const total = ref<number>(0)
const activeGroupTab = ref<SampleGroupTab>('ALL')
const stats = ref<SampleLedgerStats>({
  total_count: 0,
  in_library_count: 0,
  borrowed_active_count: 0,
  overdue_count: 0,
  abnormal_count: 0,
})

const filters = reactive({
  sample_status: '' as '' | SampleStatus,
  storage_zone: '',
  keyword: '',
  overdue_only: false,
  abnormal_only: false,
  page: 1,
  page_size: 20,
})

const hasExtraFilters = computed<boolean>(() =>
  Boolean(filters.sample_status || filters.storage_zone.trim()),
)

// 5 个核心分段（全部 | 在库 | 已借出 | 逾期 | 异常）
const groupSegmentedOptions = computed<AjSegmentedOption[]>(() => [
  {
    value: 'ALL',
    label: '全部',
    count: stats.value.total_count || undefined,
    testId: 'sample-seg-all',
  },
  {
    value: 'IN_LIBRARY',
    label: '在库',
    count: stats.value.in_library_count || undefined,
    testId: 'sample-seg-in-library',
  },
  {
    value: 'BORROWED',
    label: '已借出',
    count: stats.value.borrowed_active_count || undefined,
    testId: 'sample-seg-borrowed',
  },
  {
    value: 'OVERDUE',
    label: '逾期',
    count: stats.value.overdue_count || undefined,
    testId: 'sample-seg-overdue',
  },
  {
    value: 'ABNORMAL',
    label: '异常',
    count: stats.value.abnormal_count || undefined,
    testId: 'sample-seg-abnormal',
  },
])

const displayedRecords = computed<SampleGarmentItem[]>(() => {
  if (activeGroupTab.value === 'BORROWED' && !filters.sample_status) {
    const borrowed = records.value.filter((item) => BORROWED_STATUS_SET.has(item.sample_status))
    return borrowed.length > 0 ? borrowed : records.value
  }
  return records.value
})

const headerSubtitle = computed<string>(
  () =>
    `在库 ${stats.value.in_library_count} 件 · 已借出 ${stats.value.borrowed_active_count} 件 · 逾期 ${stats.value.overdue_count} 件`,
)

// 全宽 6 列舒展样衣表（严格零成本列）
const sampleColumns: SmartBizTableColumn[] = [
  { prop: 'sample_code', label: '样衣款式', minWidth: 235, slotName: 'garmentCol' },
  { prop: 'storage_zone', label: '存放库位', width: 150 },
  { prop: 'sample_status', label: '当前状态', width: 160, align: 'center', slotName: 'statusCol' },
  { prop: 'current_holder_name', label: '持有人', width: 132, slotName: 'holderCol' },
  { prop: 'expected_return_at', label: '预计归还', minWidth: 165, slotName: 'dueCol' },
]

// 顶栏内嵌胶囊扫码枪输入
const scannerInput = ref<string>('')
const scannerLoading = ref<boolean>(false)
const scannerError = ref<string>('')

// 逾期巡检
const runningPatrol = ref<boolean>(false)
const patrolResult = ref<SampleLoanAndPatrolResponse | null>(null)

// 行级最近借还记录预览缓存（悬停气泡）
const previewLogsCache = reactive<Record<string, SampleLoanLogItem[]>>({})
const previewLoadingMap = reactive<Record<string, boolean>>({})

// 样衣入库弹窗
const inboundDialogVisible = ref<boolean>(false)
const creatingInbound = ref<boolean>(false)
const inboundError = ref<string>('')
const createdLabel = ref<SampleCreateResponse | null>(null)
const inboundForm = reactive({
  sample_code: '',
  spu_code: '',
  temp_style_name: '',
  color_name: '',
  size_code: 'M',
  storage_zone: 'A区-常规样衣架',
  condition_remark: '到样核验完好入库',
})

// 借还与历史流水滑出抽屉
const detailDrawerVisible = ref<boolean>(false)
const loadingDetail = ref<boolean>(false)
const actionSubmitting = ref<boolean>(false)
const activeSample = ref<SampleGarmentDetail | null>(null)
const actionError = ref<string>('')
const borrowConflict = ref<SampleBorrowConflictDetail | null>(null)

const loanForm = reactive({
  purpose: 'SHOOTING' as SampleBorrowPurpose,
  expected_return_at: '',
  abnormal_status: 'DAMAGED' as SampleAbnormalStatus,
  remark: '',
})

async function fetchSamples(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const res = await listSamples({
      sample_status: filters.sample_status || undefined,
      storage_zone: filters.storage_zone || undefined,
      keyword: filters.keyword || undefined,
      overdue_only: filters.overdue_only,
      abnormal_only: filters.abnormal_only,
      page: filters.page,
      page_size: filters.page_size,
    })
    records.value = res.records
    total.value = res.total
    stats.value = res.stats
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载样衣台账失败'
  } finally {
    loadingList.value = false
  }
}

function handleGroupTabChange(val: string | number): void {
  const next = String(val) as SampleGroupTab
  activeGroupTab.value = next
  filters.sample_status = ''
  filters.overdue_only = false
  filters.abnormal_only = false
  if (next === 'IN_LIBRARY') {
    filters.sample_status = 'IN_LIBRARY'
  } else if (next === 'OVERDUE') {
    filters.overdue_only = true
  } else if (next === 'ABNORMAL') {
    filters.abnormal_only = true
  }
  filters.page = 1
  void fetchSamples()
}

function selectStatusPill(status: '' | SampleStatus): void {
  filters.sample_status = status
  filters.overdue_only = false
  filters.abnormal_only = false
  if (!status) {
    activeGroupTab.value = 'ALL'
  } else if (status === 'IN_LIBRARY') {
    activeGroupTab.value = 'IN_LIBRARY'
  } else if (BORROWED_STATUS_SET.has(status)) {
    activeGroupTab.value = 'BORROWED'
  } else if (status === 'DAMAGED' || status === 'LOST' || status === 'MISSING_NOT_FOUND') {
    activeGroupTab.value = 'ABNORMAL'
  } else {
    activeGroupTab.value = 'ALL'
  }
  filters.page = 1
  void fetchSamples()
}

function handleResetFilters(): void {
  activeGroupTab.value = 'ALL'
  filters.sample_status = ''
  filters.storage_zone = ''
  filters.keyword = ''
  filters.overdue_only = false
  filters.abnormal_only = false
  filters.page = 1
  void fetchSamples()
}

async function loadRowPreviewLogs(sampleCode: string): Promise<void> {
  const cleanCode = sampleCode.trim()
  if (!cleanCode || previewLogsCache[cleanCode] || previewLoadingMap[cleanCode]) {
    return
  }
  previewLoadingMap[cleanCode] = true
  try {
    const detailData = await getSampleDetail(cleanCode)
    previewLogsCache[cleanCode] = (detailData.loan_logs ?? []).slice(0, 3)
  } catch {
    previewLogsCache[cleanCode] = []
  } finally {
    previewLoadingMap[cleanCode] = false
  }
}

async function openSampleDetailByCode(sampleCode: string): Promise<void> {
  const cleanCode = sampleCode.trim()
  if (!cleanCode) {
    return
  }
  detailDrawerVisible.value = true
  loadingDetail.value = true
  actionError.value = ''
  borrowConflict.value = null
  loanForm.remark = ''
  try {
    const detailData = await getSampleDetail(cleanCode)
    activeSample.value = detailData
    previewLogsCache[cleanCode] = (detailData.loan_logs ?? []).slice(0, 3)
  } catch (err: unknown) {
    activeSample.value = null
    actionError.value = err instanceof ApiBizError ? err.message : '查询样衣详情失败'
  } finally {
    loadingDetail.value = false
  }
}

async function handlePcScanSubmit(): Promise<void> {
  scannerError.value = ''
  const parsedCode = parseScannedSampleCode(scannerInput.value)
  if (!parsedCode) {
    scannerError.value = '请扫描样衣吊牌二维码或输入有效样衣编码'
    return
  }
  scannerLoading.value = true
  try {
    scannerInput.value = ''
    await openSampleDetailByCode(parsedCode)
  } finally {
    scannerLoading.value = false
  }
}

function openInboundDialog(): void {
  createdLabel.value = null
  inboundError.value = ''
  inboundForm.sample_code = ''
  inboundForm.spu_code = ''
  inboundForm.temp_style_name = ''
  inboundForm.color_name = ''
  inboundForm.size_code = 'M'
  inboundForm.storage_zone = 'A区-常规样衣架'
  inboundForm.condition_remark = '到样核验完好入库'
  inboundDialogVisible.value = true
}

async function handleCreateInbound(): Promise<void> {
  inboundError.value = ''
  if (!inboundForm.storage_zone.trim()) {
    inboundError.value = '请填写存放库位区'
    return
  }
  creatingInbound.value = true
  try {
    const res = await inboundSample({
      sample_code: inboundForm.sample_code.trim() || null,
      spu_code: inboundForm.spu_code.trim() || null,
      temp_style_name: inboundForm.temp_style_name.trim() || null,
      color_name: inboundForm.color_name.trim(),
      size_code: inboundForm.size_code.trim(),
      storage_zone: inboundForm.storage_zone.trim(),
      condition_remark: inboundForm.condition_remark.trim() || '到样核验完好入库',
    })
    createdLabel.value = res
    ElMessage.success(`样衣 ${res.sample_code} 入库成功并已生成吊牌二维码`)
    void fetchSamples()
  } catch (err: unknown) {
    inboundError.value = err instanceof ApiBizError ? err.message : '样衣入库失败'
  } finally {
    creatingInbound.value = false
  }
}

async function handleLoanAction(
  action: 'BORROW' | 'RETURN_OK' | 'REPORT_ABNORMAL' | 'FOLLOW_ABNORMAL' | 'RETURN_SUPPLIER',
): Promise<void> {
  if (!activeSample.value) {
    return
  }
  actionSubmitting.value = true
  actionError.value = ''
  borrowConflict.value = null
  try {
    const res = await loanOrPatrolSample({
      action,
      sample_code: activeSample.value.sample_code,
      purpose: loanForm.purpose,
      expected_return_at: loanForm.expected_return_at.trim() || null,
      abnormal_status: loanForm.abnormal_status,
      remark: loanForm.remark.trim(),
      version: activeSample.value.version,
    })
    ElMessage.success(
      `操作成功：${activeSample.value.sample_code} 已更新为 ${formatSampleStatusLabel(res.current_status)}`,
    )
    loanForm.remark = ''
    await openSampleDetailByCode(activeSample.value.sample_code)
    void fetchSamples()
  } catch (err: unknown) {
    const conflict = extractSampleBorrowConflict(err)
    if (conflict) {
      borrowConflict.value = conflict
    } else if (err instanceof ApiBizError) {
      actionError.value = err.message
    } else if (err instanceof Error) {
      actionError.value = err.message
    } else {
      actionError.value = '样衣流转操作失败'
    }
  } finally {
    actionSubmitting.value = false
  }
}

async function handleRunDailyPatrol(): Promise<void> {
  runningPatrol.value = true
  listError.value = ''
  try {
    const res = await loanOrPatrolSample({
      action: 'DAILY_PATROL',
    })
    patrolResult.value = res
    if (res.escalated_tickets.length > 0) {
      ElMessage.warning(
        `逾期巡检完成：已对 ${res.escalated_sample_codes.length} 件超 24 小时样衣升级督办单`,
      )
    } else {
      ElMessage.success(`逾期巡检完成：发出催还提醒 ${res.reminded_sample_codes.length} 件`)
    }
    void fetchSamples()
  } catch (err: unknown) {
    listError.value = err instanceof ApiBizError ? err.message : '执行样衣逾期巡检失败'
  } finally {
    runningPatrol.value = false
  }
}

function handlePrintLabel(): void {
  if (typeof window !== 'undefined' && typeof window.print === 'function') {
    window.print()
  }
}

function openWecomH5Page(): void {
  void goToFlow('/h5/sample-scan')
}

function sampleBadgeStatus(status: string): BadgeStatus {
  const tagType = SAMPLE_STATUS_MAP[status]?.tagType
  if (tagType === 'success') {
    return 'success'
  }
  if (tagType === 'danger') {
    return 'danger'
  }
  if (tagType === 'warning') {
    return 'warning'
  }
  if (tagType === 'primary') {
    return 'info'
  }
  return 'muted'
}

function formatLoanActionLabel(actionType: string): string {
  const up = actionType.toUpperCase()
  if (up.includes('INBOUND')) {
    return '样衣入库'
  }
  if (up.includes('BORROW')) {
    return '借出流转'
  }
  if (up.includes('RETURN_SUPPLIER')) {
    return '退还供应商'
  }
  if (up.includes('RETURN')) {
    return '完好归还'
  }
  if (up.includes('FOLLOW')) {
    return '异常跟进'
  }
  if (up.includes('ABNORMAL') || up.includes('OVERDUE')) {
    return '异常登记'
  }
  return '状态变更'
}

function timelineDotTone(actionType: string): string {
  const up = actionType.toUpperCase()
  if (up.includes('ABNORMAL') || up.includes('ESCALAT') || up.includes('OVERDUE')) {
    return 'is-danger'
  }
  if (up.includes('RETURN') || up.includes('INBOUND')) {
    return 'is-emerald'
  }
  if (up.includes('BORROW')) {
    return 'is-cobalt'
  }
  return 'is-muted'
}

function surnameInitial(name?: string | null): string {
  const trimmed = (name || '').trim()
  return trimmed ? trimmed.slice(0, 1) : ''
}

onMounted(async () => {
  const query = readFlowQuery()
  const inboundSampleCode = query.sample_code || ''
  const inboundSpu = query.spu || query.spu_code || ''
  if (inboundSampleCode) {
    filters.keyword = inboundSampleCode
  } else if (inboundSpu) {
    filters.keyword = inboundSpu
  }
  await fetchSamples()
  if (inboundSampleCode) {
    await openSampleDetailByCode(inboundSampleCode)
  }
})

defineExpose({
  scannerInput,
  handlePcScanSubmit,
  handleLoanAction,
  handleRunDailyPatrol,
  openSampleDetailByCode,
  activeSample,
  borrowConflict,
  patrolResult,
  detailDrawerVisible,
  createdLabel,
  activeGroupTab,
})
</script>

<template>
  <section class="aj-page sample-page" data-testid="sample-garment-view">
    <AjPageHeader title="样衣台账" :subtitle="headerSubtitle">
      <template #actions>
        <!-- 顶栏胶囊扫码枪输入框（替代原先占屏的大号扫码说明卡） -->
        <div class="topbar-scanner-pill">
          <span class="topbar-scanner-pill__glyph" aria-hidden="true">║▌║</span>
          <input
            v-model="scannerInput"
            type="text"
            class="topbar-scanner-pill__input"
            placeholder="扫码枪快速借还（回车识别）..."
            data-testid="pc-scanner-input"
            @keyup.enter="handlePcScanSubmit"
          />
          <button
            v-if="scannerInput.trim()"
            type="button"
            class="topbar-scanner-pill__btn"
            :disabled="scannerLoading"
            data-testid="pc-scanner-submit-btn"
            @click="handlePcScanSubmit"
          >
            识别
          </button>
        </div>

        <el-button
          plain
          :icon="Cellphone"
          data-testid="open-wecom-h5-btn"
          @click="openWecomH5Page"
        >
          企微扫码
        </el-button>

        <el-button
          v-perm="'product:sample:write'"
          type="primary"
          :icon="Plus"
          data-testid="open-sample-inbound-btn"
          @click="openInboundDialog"
        >
          样衣入库
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert
      v-if="scannerError"
      type="warning"
      show-icon
      :title="scannerError"
      @close="scannerError = ''"
    />

    <!-- 逾期巡检提示条 -->
    <div
      v-if="patrolResult"
      class="aj-panel patrol-panel"
      data-testid="sample-patrol-result"
    >
      <div class="patrol-panel__head">
        <div class="patrol-panel__title">
          <el-icon><WarningFilled /></el-icon>
          <span class="aj-num">
            每日逾期巡检结果：催还提醒 {{ patrolResult.reminded_sample_codes.length }} 件 · 超 24 小时升级督办
            {{ patrolResult.escalated_sample_codes.length }} 件
          </span>
        </div>
        <el-button text @click="patrolResult = null">收起</el-button>
      </div>
      <div v-if="patrolResult.escalated_tickets.length > 0" class="patrol-tickets">
        <StatusBadge
          v-for="(tkt, idx) in patrolResult.escalated_tickets"
          :key="tkt"
          status="danger"
          pulse
          :label="`逾期督办 ${tkt}（${patrolResult.escalated_sample_codes[idx] ?? ''}）`"
          :data-testid="`patrol-chk-new2-${tkt}`"
        />
      </div>
    </div>

    <!-- 5 核心分段 + 筛选气泡栏 -->
    <div class="aj-toolbar-inline">
      <AjSegmented
        :model-value="activeGroupTab"
        :options="groupSegmentedOptions"
        aria-label="样衣核心状态切换"
        @update:model-value="handleGroupTabChange"
      />

      <div class="sg-toolbar-right">
        <el-input
          v-model="filters.keyword"
          clearable
          placeholder="搜索样衣码 / 款名 / 货号"
          :prefix-icon="Search"
          style="width: 225px"
          @keyup.enter="fetchSamples"
          @clear="fetchSamples"
        />

        <el-popover placement="bottom-end" :width="340" trigger="click" :teleported="false">
          <template #reference>
            <el-button plain data-testid="sample-filter-popover-btn">
              <el-icon><Filter /></el-icon>
              <span>筛选{{ hasExtraFilters ? ' · 已启用' : '' }}</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
          </template>
          <div class="filter-popover" data-testid="sample-status-pills">
            <div class="form-field">
              <label class="form-label">存放库位区</label>
              <el-input
                v-model="filters.storage_zone"
                clearable
                placeholder="如 A区-常规样衣架"
                @keyup.enter="fetchSamples"
              />
            </div>

            <div class="form-field">
              <label class="form-label">细分流转状态</label>
              <div class="substatus-grid">
                <button
                  type="button"
                  class="substatus-pill"
                  :class="{ 'is-active': filters.sample_status === '' }"
                  data-testid="status-pill-ALL"
                  @click="selectStatusPill('')"
                >
                  全部状态
                </button>
                <button
                  v-for="st in SAMPLE_STATUS_LIST"
                  :key="st.value"
                  type="button"
                  class="substatus-pill"
                  :class="{ 'is-active': filters.sample_status === st.value }"
                  :data-testid="`status-pill-${st.value}`"
                  @click="selectStatusPill(st.value)"
                >
                  {{ st.label }}
                </button>
              </div>
            </div>

            <div class="filter-popover__foot">
              <el-button
                plain
                :icon="Refresh"
                :loading="runningPatrol"
                data-testid="run-sample-patrol-btn"
                @click="handleRunDailyPatrol"
              >
                逾期巡检
              </el-button>
              <el-button text @click="handleResetFilters">重置</el-button>
              <el-button type="primary" @click="fetchSamples">应用</el-button>
            </div>
          </div>
        </el-popover>
      </div>
    </div>

    <el-alert v-if="listError" type="error" show-icon :closable="false" :title="listError" />

    <!-- 100% 全宽样衣台账（移除常驻右侧时间线栏，借还记录通过行气泡与滑出抽屉按需查看） -->
    <div class="aj-panel sg-main-panel">
      <SmartBizTable
        :columns="sampleColumns"
        :data="displayedRecords as unknown as Record<string, unknown>[]"
        row-key="sample_code"
        :loading="loadingList"
        empty-text="暂无匹配样衣记录"
      >
        <template #garmentCol="{ row }">
          <AjGarmentCell
            :title="String(row.temp_style_name || row.sample_code)"
            :code="String(row.sample_code)"
            :subtitle="row.spu_code ? String(row.spu_code) : ''"
          />
        </template>

        <template #statusCol="{ row }">
          <div class="status-col-stack">
            <StatusBadge
              :status="sampleBadgeStatus(String(row.sample_status ?? ''))"
              :label="formatSampleStatusLabel(String(row.sample_status ?? ''))"
              :pulse="Boolean(row.escalated_to_head || row.is_overdue)"
            />
            <span
              v-if="row.escalated_to_head"
              class="escalated-sub"
              :data-testid="`escalated-badge-${row.sample_code}`"
            >
              已升级主管督办
            </span>
          </div>
        </template>

        <template #holderCol="{ row }">
          <div v-if="row.current_holder_name" class="holder-cell">
            <span class="surname-avatar">{{ surnameInitial(String(row.current_holder_name)) }}</span>
            <span>{{ row.current_holder_name }}</span>
          </div>
          <span v-else class="muted-dash">—</span>
        </template>

        <template #dueCol="{ row }">
          <div class="due-cell aj-num">
            <span v-if="row.expected_return_at">
              {{ formatHumanTime(String(row.expected_return_at)) }}
            </span>
            <span v-else-if="row.sample_status === 'IN_LIBRARY'" class="ready-dispatch">
              可随时调拨
            </span>
            <span v-else class="muted-dash">—</span>
            <span v-if="row.is_overdue" class="overdue-text">已逾期未还</span>
          </div>
        </template>

        <template #actions>
          <el-table-column label="预计归还与流转" width="248" align="right">
            <template #default="{ row }">
              <div class="row-actions">
                <!-- 行级悬停轻量气泡：最近借还记录 · 不可删改 🔒 -->
                <el-popover
                  placement="bottom-end"
                  :width="316"
                  trigger="hover"
                  @before-enter="loadRowPreviewLogs(String(row.sample_code))"
                >
                  <template #reference>
                    <button
                      type="button"
                      class="history-preview-chip"
                      :data-testid="`preview-history-${row.sample_code}`"
                      @click.stop="openSampleDetailByCode(String(row.sample_code))"
                    >
                      最近记录
                    </button>
                  </template>
                  <div class="loan-popover">
                    <div class="loan-popover__head">
                      <span class="loan-popover__title">最近借还记录</span>
                      <span class="immutable-chip">
                        <el-icon><Lock /></el-icon>
                        <span>不可删改 🔒</span>
                      </span>
                    </div>

                    <div
                      v-if="previewLoadingMap[String(row.sample_code)]"
                      class="loan-popover__empty"
                    >
                      正在读取借还记录...
                    </div>
                    <div
                      v-else-if="(previewLogsCache[String(row.sample_code)] ?? []).length > 0"
                      class="loan-popover__list"
                    >
                      <div
                        v-for="log in previewLogsCache[String(row.sample_code)]"
                        :key="log.id"
                        class="loan-popover__row"
                      >
                        <span class="loan-dot" :class="timelineDotTone(log.action_type)" />
                        <span class="loan-popover__time aj-num">
                          {{ formatHumanTime(log.created_at) }}
                        </span>
                        <span class="loan-popover__user">
                          {{ log.borrower_name || '经办人' }}
                        </span>
                        <span class="loan-popover__act">
                          {{ formatLoanActionLabel(log.action_type) }}
                        </span>
                      </div>
                    </div>
                    <div v-else class="loan-popover__empty">
                      当前状态：{{ formatSampleStatusLabel(String(row.sample_status ?? '')) }}
                    </div>

                    <div class="loan-popover__foot">
                      <button
                        type="button"
                        class="aj-flow-link aj-flow-link--accent"
                        @click="openSampleDetailByCode(String(row.sample_code))"
                      >
                        打开借还与完整流水 →
                      </button>
                    </div>
                  </div>
                </el-popover>

                <el-button
                  text
                  :data-testid="`open-sample-detail-${row.sample_code}`"
                  @click="openSampleDetailByCode(String(row.sample_code))"
                >
                  流水
                </el-button>

                <button
                  type="button"
                  class="aj-flow-link"
                  :data-testid="`flow-to-visual-${row.sample_code}`"
                  @click.stop="
                    goToFlow('/visual/packages', {
                      spu: row.spu_code ? String(row.spu_code) : undefined,
                    })
                  "
                >
                  去视觉台 →
                </button>
              </div>
            </template>
          </el-table-column>
        </template>
      </SmartBizTable>

      <div v-if="total > 0" class="sg-pagination">
        <el-pagination
          v-model:current-page="filters.page"
          v-model:page-size="filters.page_size"
          :page-sizes="[20, 50, 100]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @current-change="fetchSamples"
          @size-change="fetchSamples"
        />
      </div>
    </div>

    <!-- 样衣入库与吊牌二维码打印弹窗 -->
    <el-dialog
      v-model="inboundDialogVisible"
      title="样衣到样入库与吊牌二维码打印"
      width="560px"
      data-testid="sample-inbound-dialog"
    >
      <div class="dialog-body">
        <el-alert
          v-if="inboundError"
          type="error"
          show-icon
          :closable="false"
          :title="inboundError"
        />

        <div v-if="createdLabel" class="qr-label-card" data-testid="printable-qr-card">
          <div class="qr-label-card__head">
            <span class="qr-label-card__title">入库成功 · 样衣吊牌二维码已生成</span>
            <el-button plain :icon="Printer" @click="handlePrintLabel"> 打印标签 </el-button>
          </div>
          <div class="qr-label-card__body">
            <svg class="qr-svg-preview" viewBox="0 0 80 80" aria-label="样衣二维码">
              <rect
                x="2"
                y="2"
                width="76"
                height="76"
                rx="6"
                fill="#ffffff"
                stroke="#1F1F1F"
                stroke-width="2"
              />
              <rect x="10" y="10" width="20" height="20" fill="#1F1F1F" />
              <rect x="50" y="10" width="20" height="20" fill="#1F1F1F" />
              <rect x="10" y="50" width="20" height="20" fill="#1F1F1F" />
              <rect x="36" y="36" width="10" height="10" fill="#1F1F1F" />
              <rect x="52" y="52" width="16" height="16" fill="#1F1F1F" />
            </svg>
            <div class="qr-label-card__meta">
              <div class="aj-num qr-sample-code">{{ createdLabel.sample_code }}</div>
              <div>款式：{{ createdLabel.temp_style_name }}</div>
              <div>库位：{{ createdLabel.storage_zone }}</div>
            </div>
          </div>
        </div>

        <el-row :gutter="16">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">关联商品货号（可选）</label>
              <el-input v-model="inboundForm.spu_code" placeholder="如 SPU-2026AW-088" />
            </div>
          </el-col>
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">自定义样衣码（留空自动生成）</label>
              <el-input v-model="inboundForm.sample_code" placeholder="留空自动生成 SMP-..." />
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="16">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">款名 / 临时款名</label>
              <el-input v-model="inboundForm.temp_style_name" placeholder="如 双面呢大衣初样" />
            </div>
          </el-col>
          <el-col :span="6">
            <div class="form-field">
              <label class="form-label">颜色</label>
              <el-input v-model="inboundForm.color_name" placeholder="燕麦色" />
            </div>
          </el-col>
          <el-col :span="6">
            <div class="form-field">
              <label class="form-label">尺码</label>
              <el-input v-model="inboundForm.size_code" placeholder="M" />
            </div>
          </el-col>
        </el-row>

        <div class="form-field">
          <label class="form-label is-required">存放库位区</label>
          <el-input v-model="inboundForm.storage_zone" placeholder="如 A区-常规样衣架" />
        </div>

        <div class="form-field">
          <label class="form-label">入库完好度备注</label>
          <el-input v-model="inboundForm.condition_remark" />
        </div>
      </div>

      <template #footer>
        <el-button @click="inboundDialogVisible = false">关闭</el-button>
        <el-button
          v-if="canWriteSample"
          type="primary"
          :loading="creatingInbound"
          data-testid="submit-sample-inbound-btn"
          @click="handleCreateInbound"
        >
          确认入库并生成二维码
        </el-button>
      </template>
    </el-dialog>

    <!-- 样衣借还与历史流水滑出抽屉 -->
    <el-drawer
      v-model="detailDrawerVisible"
      :title="activeSample ? `样衣借还与流水 · ${activeSample.sample_code}` : '样衣借还与流水'"
      size="660px"
      data-testid="sample-detail-drawer"
    >
      <el-skeleton :loading="loadingDetail" animated :rows="8">
        <div v-if="activeSample" class="detail-body">
          <!-- 并发抢借冲突提示 -->
          <el-alert
            v-if="borrowConflict"
            type="error"
            show-icon
            :closable="false"
            data-testid="sample-borrow-conflict-alert"
            :title="`样衣已被 [${borrowConflict.current_holder_name}] 借出，请勿重复借用`"
            :description="`当前状态：${formatSampleStatusLabel(borrowConflict.current_status)}；预计归还：${formatHumanTime(borrowConflict.expected_return_at)}`"
          />

          <el-alert
            v-if="actionError"
            type="error"
            show-icon
            :closable="false"
            :title="actionError"
          />

          <div class="sample-summary-box">
            <div class="sample-summary-box__head">
              <div class="sample-summary-box__badges">
                <span class="aj-num sample-summary-code">{{ activeSample.sample_code }}</span>
                <StatusBadge
                  :status="sampleBadgeStatus(activeSample.sample_status)"
                  :label="formatSampleStatusLabel(activeSample.sample_status)"
                />
                <StatusBadge v-if="activeSample.is_overdue" status="warning" label="已逾期未还" />
              </div>
              <button
                type="button"
                class="aj-flow-link aj-flow-link--accent"
                data-testid="drawer-flow-visual"
                @click="
                  goToFlow('/visual/packages', {
                    spu: activeSample.spu_code || undefined,
                  })
                "
              >
                去视觉台 →
              </button>
            </div>
            <div class="sample-summary-box__grid">
              <div>款式名称：<span class="kv-val">{{ activeSample.temp_style_name }}</span></div>
              <div>存放库位：<span class="kv-val">{{ activeSample.storage_zone }}</span></div>
              <div>
                当前持有人：<span class="kv-val">{{ activeSample.current_holder_name || '在库' }}</span>
              </div>
              <div class="aj-num">
                预计归还：<span class="kv-val">{{ formatHumanTime(activeSample.expected_return_at) }}</span>
              </div>
            </div>
          </div>

          <!-- 借还与异常处置 -->
          <div class="action-panel">
            <div class="action-panel__title">快速办理借还与核验</div>

            <el-row :gutter="14">
              <el-col :span="12">
                <div class="form-field">
                  <label class="form-label">借出用途</label>
                  <el-select v-model="loanForm.purpose">
                    <el-option label="拍摄用样" value="SHOOTING" />
                    <el-option label="直播间借出" value="LIVE" />
                    <el-option label="款式核验" value="CONFIRM" />
                    <el-option label="待归还流转" value="RETURN_PENDING" />
                  </el-select>
                </div>
              </el-col>
              <el-col :span="12">
                <div class="form-field">
                  <label class="form-label">异常类型</label>
                  <el-select v-model="loanForm.abnormal_status">
                    <el-option label="损坏 / 污渍" value="DAMAGED" />
                    <el-option label="找不到" value="MISSING_NOT_FOUND" />
                    <el-option label="已丢失" value="LOST" />
                  </el-select>
                </div>
              </el-col>
            </el-row>

            <div class="form-field">
              <label class="form-label">流转与完好度备注</label>
              <el-input
                v-model="loanForm.remark"
                placeholder="填写借出说明、归还核验意见或异常跟进记录"
              />
            </div>

            <div class="action-buttons">
              <el-button
                type="primary"
                :loading="actionSubmitting"
                :disabled="activeSample.sample_status !== 'IN_LIBRARY'"
                data-testid="drawer-borrow-btn"
                @click="handleLoanAction('BORROW')"
              >
                办理借出
              </el-button>
              <el-button
                plain
                :loading="actionSubmitting"
                data-testid="drawer-return-btn"
                @click="handleLoanAction('RETURN_OK')"
              >
                完好归还入库
              </el-button>
              <el-button
                type="danger"
                plain
                :loading="actionSubmitting"
                data-testid="drawer-report-abnormal-btn"
                @click="handleLoanAction('REPORT_ABNORMAL')"
              >
                登记异常
              </el-button>
              <el-button
                plain
                :loading="actionSubmitting"
                data-testid="drawer-follow-abnormal-btn"
                @click="handleLoanAction('FOLLOW_ABNORMAL')"
              >
                异常跟进
              </el-button>
              <el-button
                plain
                :loading="actionSubmitting"
                @click="handleLoanAction('RETURN_SUPPLIER')"
              >
                退还供应商
              </el-button>
            </div>
          </div>

          <!-- 只追加借还记录流水（无数据库底层术语） -->
          <div class="timeline-panel" data-testid="sample-loan-timeline">
            <div class="timeline-panel__head">
              <span class="timeline-panel__title">借还记录流水</span>
              <span class="immutable-chip">
                <el-icon><Lock /></el-icon>
                <span>不可删改 🔒</span>
              </span>
            </div>

            <div v-if="activeSample.loan_logs.length === 0" class="timeline-empty">
              暂无借还流水记录
            </div>
            <div v-else class="v-timeline">
              <div
                v-for="log in activeSample.loan_logs"
                :key="log.id"
                class="v-timeline-item"
                :data-testid="`loan-log-${log.id}`"
              >
                <span class="v-timeline-dot" :class="timelineDotTone(log.action_type)" />
                <div class="v-timeline-body">
                  <div class="v-timeline-top">
                    <span class="v-timeline-time aj-num">
                      {{ formatHumanTime(log.created_at) }}
                    </span>
                    <span class="aj-pill aj-pill--muted">
                      {{ formatLoanActionLabel(log.action_type) }}
                    </span>
                  </div>
                  <div class="v-timeline-title">
                    <span>
                      {{ formatSampleStatusLabel(log.from_status) }} →
                      <span class="kv-val">{{ formatSampleStatusLabel(log.to_status) }}</span>
                    </span>
                  </div>
                  <div class="v-timeline-desc">
                    经办人：{{ log.borrower_name || '系统记录' }}
                    <template v-if="log.condition_remark">
                      · {{ log.condition_remark }}
                    </template>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
        <el-alert
          v-else-if="actionError"
          type="error"
          show-icon
          :closable="false"
          :title="actionError"
        />
      </el-skeleton>
    </el-drawer>
  </section>
</template>

<style scoped>
/* 顶栏胶囊扫码输入框 */
.topbar-scanner-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: var(--aj-control-h, 36px);
  width: 280px;
  padding: 0 12px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface, #ffffff);
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.topbar-scanner-pill:focus-within {
  border-color: var(--aj-focus, #2d5bff);
}

.topbar-scanner-pill__glyph {
  font-family: var(--aj-font-mono);
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
  letter-spacing: -1px;
  flex-shrink: 0;
}

.topbar-scanner-pill__input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink, #1f1f1f);
}

.topbar-scanner-pill__input::placeholder {
  color: var(--aj-ink-3, #78736b);
}

.topbar-scanner-pill__btn {
  height: 24px;
  padding: 0 10px;
  border: none;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-ink, #1f1f1f);
  color: var(--aj-on-hero, #ffffff);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
}

/* 巡检结果 */
.patrol-panel {
  border: 1px solid rgba(229, 72, 77, 0.28);
  background-color: var(--aj-risk-high-tint, #fdecec);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.patrol-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.patrol-panel__title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.patrol-tickets {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

/* 工具栏与筛选气泡 */
.sg-toolbar-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.filter-popover {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 4px;
}

.substatus-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.substatus-pill {
  height: 28px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.substatus-pill.is-active {
  background-color: var(--aj-ink, #1f1f1f);
  border-color: var(--aj-ink, #1f1f1f);
  color: var(--aj-on-hero, #ffffff);
}

.filter-popover__foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
}

/* 主表 */
.sg-main-panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.status-col-stack {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.escalated-sub {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-risk-high-ink, #b42318);
}

.holder-cell {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
}

.surname-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background-color: #e9e5de;
  color: var(--aj-ink-2, #5f5a53);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.muted-dash {
  color: var(--aj-ink-3, #78736b);
}

.due-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
}

.ready-dispatch {
  color: var(--aj-ink-2, #5f5a53);
}

.overdue-text {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-risk-high-ink, #b42318);
}

.row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}

.history-preview-chip {
  height: 28px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-family: var(--aj-font-sans);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  cursor: pointer;
  transition: background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.history-preview-chip:hover {
  background-color: var(--aj-surface-hover, #faf9f7);
  color: var(--aj-ink, #1f1f1f);
}

/* 行悬停借还记录气泡 */
.loan-popover {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px;
}

.loan-popover__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.loan-popover__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.immutable-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
}

.loan-popover__list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.loan-popover__row {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink, #1f1f1f);
}

.loan-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background-color: var(--aj-ink-3, #78736b);
  flex-shrink: 0;
}

.loan-dot.is-cobalt {
  background-color: var(--aj-cobalt, #2d5bff);
}

.loan-dot.is-emerald {
  background-color: var(--aj-emerald, #00a67e);
}

.loan-dot.is-danger {
  background-color: var(--aj-risk-high, #e5484d);
}

.loan-popover__time {
  color: var(--aj-ink-2, #5f5a53);
}

.loan-popover__user {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.loan-popover__act {
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.loan-popover__empty {
  padding: 10px 0;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.loan-popover__foot {
  padding-top: 8px;
  border-top: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  justify-content: flex-end;
}

.sg-pagination {
  margin-top: 4px;
  display: flex;
  justify-content: flex-end;
}

/* 抽屉与时间线 */
.dialog-body,
.detail-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.qr-label-card {
  padding: 16px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
}

.qr-label-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.qr-label-card__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-emerald-ink, #00785b);
}

.qr-label-card__body {
  display: flex;
  align-items: center;
  gap: 16px;
}

.qr-svg-preview {
  width: 72px;
  height: 72px;
  flex-shrink: 0;
}

.qr-label-card__meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink, #1f1f1f);
}

.qr-sample-code {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
}

.sample-summary-box {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.sample-summary-box__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.sample-summary-box__badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sample-summary-code {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.sample-summary-box__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-2, #5f5a53);
}

.kv-val {
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.action-panel {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.action-panel__title,
.timeline-panel__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.action-buttons {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.timeline-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.timeline-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.timeline-empty {
  padding: 20px;
  text-align: center;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
  border: 1px dashed var(--aj-line-strong, #d6d2cb);
  border-radius: var(--aj-r-md, 10px);
}

.v-timeline {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-left: 18px;
}

.v-timeline::before {
  content: '';
  position: absolute;
  top: 6px;
  bottom: 6px;
  left: 4px;
  width: 1.5px;
  background-color: var(--aj-line, #e6e3de);
}

.v-timeline-item {
  position: relative;
  display: flex;
  flex-direction: column;
}

.v-timeline-dot {
  position: absolute;
  left: -17.5px;
  top: 5px;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--aj-cobalt, #2d5bff);
  box-shadow: 0 0 0 3px var(--aj-surface, #ffffff);
}

.v-timeline-dot.is-danger {
  background-color: var(--aj-risk-high, #e5484d);
}

.v-timeline-dot.is-emerald {
  background-color: var(--aj-emerald, #00a67e);
}

.v-timeline-dot.is-cobalt {
  background-color: var(--aj-cobalt, #2d5bff);
}

.v-timeline-dot.is-muted {
  background-color: var(--aj-ink-3, #78736b);
}

.v-timeline-body {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.v-timeline-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.v-timeline-time {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.v-timeline-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
}

.v-timeline-desc {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
  line-height: 1.5;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.form-label {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.form-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}
</style>
