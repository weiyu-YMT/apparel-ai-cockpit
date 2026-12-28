<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Cellphone,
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
  type SampleStatus,
} from '@/api/samples'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { parseScannedSampleCode } from '@/utils/wecomSdk'

const router = useRouter()
const authStore = useAuthStore()

const canWriteSample = computed<boolean>(() => authStore.hasPerm('product:sample:write'))

// 列表与统计状态
const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const records = ref<SampleGarmentItem[]>([])
const total = ref<number>(0)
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

const statusSegmentedOptions = computed<AjSegmentedOption[]>(() => [
  {
    value: '',
    label: '全部',
    count: stats.value.total_count || undefined,
    testId: 'status-pill-ALL',
  },
  ...SAMPLE_STATUS_LIST.map((st) => ({
    value: st.value,
    label: st.label,
    testId: `status-pill-${st.value}`,
  })),
])

const headerSubtitle = computed<string>(
  () =>
    `在库 ${stats.value.in_library_count} 件，借出流转 ${stats.value.borrowed_active_count} 件，${stats.value.overdue_count} 件超期未归还（超 24h 自动升级商品主管 CHK-NEW2）`,
)

// 严格零成本列定义（<=7列）
const sampleColumns: SmartBizTableColumn[] = [
  { prop: 'sample_code', label: '样衣商品', minWidth: 215, fixed: 'left', slotName: 'garmentCol' },
  { prop: 'storage_zone', label: '存放库位', width: 132 },
  { prop: 'sample_status', label: '当前状态', width: 148, align: 'center', slotName: 'statusCol' },
  { prop: 'current_holder_name', label: '借用人', width: 118, slotName: 'holderCol' },
  { prop: 'expected_return_at', label: '预计归还 / 逾期', minWidth: 165, slotName: 'dueCol' },
]

// PC 扫码枪输入栏
const scannerInput = ref<string>('')
const scannerLoading = ref<boolean>(false)
const scannerError = ref<string>('')

// 每日 09:00 巡检 (DAILY_PATROL / CHK-NEW2)
const runningPatrol = ref<boolean>(false)
const patrolResult = ref<SampleLoanAndPatrolResponse | null>(null)

// 样衣入库弹窗 + 可打印二维码标签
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

// 借还/核验/异常跟进/时间线抽屉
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

function selectStatusPill(status: '' | SampleStatus): void {
  filters.sample_status = status
  filters.overdue_only = false
  filters.abnormal_only = false
  filters.page = 1
  void fetchSamples()
}

function selectQuickStat(kind: 'all' | 'in_library' | 'borrowed' | 'overdue' | 'abnormal'): void {
  filters.sample_status = ''
  filters.overdue_only = false
  filters.abnormal_only = false
  if (kind === 'in_library') {
    filters.sample_status = 'IN_LIBRARY'
  } else if (kind === 'borrowed') {
    filters.sample_status = 'PENDING_SHOOTING'
  } else if (kind === 'overdue') {
    filters.overdue_only = true
  } else if (kind === 'abnormal') {
    filters.abnormal_only = true
  }
  filters.page = 1
  void fetchSamples()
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
    activeSample.value = await getSampleDetail(cleanCode)
  } catch (err: unknown) {
    activeSample.value = null
    actionError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '查询样衣详情失败'
  } finally {
    loadingDetail.value = false
  }
}

/**
 * PC USB 扫码枪回车快速识别 sample_code 或 qr_label_payload 并拉起借还抽屉
 */
async function handlePcScanSubmit(): Promise<void> {
  scannerError.value = ''
  const parsedCode = parseScannedSampleCode(scannerInput.value)
  if (!parsedCode) {
    scannerError.value = '请扫描样衣吊牌二维码/条形码，或输入有效样衣唯一码'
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
    inboundError.value = err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '样衣入库失败'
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
      `操作成功：${activeSample.value.sample_code} 状态已变更为 ${formatSampleStatusLabel(res.current_status)}`,
    )
    loanForm.remark = ''
    await openSampleDetailByCode(activeSample.value.sample_code)
    void fetchSamples()
  } catch (err: unknown) {
    const conflict = extractSampleBorrowConflict(err)
    if (conflict) {
      borrowConflict.value = conflict
    } else if (err instanceof ApiBizError) {
      actionError.value = `[${err.code}] ${err.message}`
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
        `巡检完成：已对 ${res.escalated_sample_codes.length} 件超 24h 未闭环样衣升级 CHK-NEW2 工单`,
      )
    } else {
      ElMessage.success(
        `巡检完成：发出催还提醒 ${res.reminded_sample_codes.length} 件，无新增 CHK-NEW2 升级`,
      )
    }
    void fetchSamples()
  } catch (err: unknown) {
    listError.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '执行样衣逾期巡检失败'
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
  void router.push('/h5/sample-scan')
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
  return 'is-violet'
}

function surnameInitial(name?: string | null): string {
  const trimmed = (name || '').trim()
  return trimmed ? trimmed.slice(0, 1) : ''
}

onMounted(() => {
  void fetchSamples()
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
})
</script>

<template>
  <section class="aj-page sample-page" data-testid="sample-garment-view">
    <AjPageHeader
      title="样衣数字化台账与借还跟踪"
      page-id="PAGE-007"
      :subtitle="headerSubtitle"
    >
      <template #actions>
        <el-button
          size="small"
          plain
          :icon="Cellphone"
          data-testid="open-wecom-h5-btn"
          @click="openWecomH5Page"
        >
          企微 H5 扫码页
        </el-button>
        <el-button
          size="small"
          plain
          :icon="Refresh"
          :loading="runningPatrol"
          data-testid="run-sample-patrol-btn"
          @click="handleRunDailyPatrol"
        >
          每日逾期巡检 (CHK-NEW2)
        </el-button>
        <el-button
          v-perm="'product:sample:write'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="open-sample-inbound-btn"
          @click="openInboundDialog"
        >
          样衣入库赋码
        </el-button>
      </template>
    </AjPageHeader>

    <!-- 醒目 USB 扫码枪快速借还卡片 + 快捷状态统计条 -->
    <div class="aj-panel scanner-panel">
      <div class="scanner-bar">
        <div class="scanner-input-wrap">
          <span class="scanner-icon" aria-hidden="true">║▌║</span>
          <input
            v-model="scannerInput"
            type="text"
            class="scanner-input"
            placeholder="USB 扫码枪快速借还：请扫描样衣吊牌唯一码（如 SMP-26AW-0018），回车自动识别借出/归还"
            data-testid="pc-scanner-input"
            @keyup.enter="handlePcScanSubmit"
          />
        </div>
        <el-button
          type="primary"
          :loading="scannerLoading"
          data-testid="pc-scanner-submit-btn"
          @click="handlePcScanSubmit"
        >
          识别并办理
        </el-button>
      </div>
      <div v-if="scannerError" class="scanner-error">{{ scannerError }}</div>

      <div class="stats-strip" data-testid="sample-stats-cards">
        <button type="button" class="stat-chip" @click="selectQuickStat('all')">
          <span class="stat-chip__label">全部样衣</span>
          <strong class="stat-chip__val aj-num">{{ stats.total_count }}</strong>
        </button>
        <button type="button" class="stat-chip is-emerald" @click="selectQuickStat('in_library')">
          <span class="stat-chip__dot" aria-hidden="true" />
          <span class="stat-chip__label">在库可用</span>
          <strong class="stat-chip__val aj-num">{{ stats.in_library_count }}</strong>
        </button>
        <button type="button" class="stat-chip is-cobalt" @click="selectQuickStat('borrowed')">
          <span class="stat-chip__dot" aria-hidden="true" />
          <span class="stat-chip__label">借出流转</span>
          <strong class="stat-chip__val aj-num">{{ stats.borrowed_active_count }}</strong>
        </button>
        <button type="button" class="stat-chip is-sun" @click="selectQuickStat('overdue')">
          <span class="stat-chip__dot" aria-hidden="true" />
          <span class="stat-chip__label">超期未归还</span>
          <strong class="stat-chip__val aj-num">{{ stats.overdue_count }}</strong>
        </button>
        <button type="button" class="stat-chip is-danger" @click="selectQuickStat('abnormal')">
          <span class="stat-chip__dot" aria-hidden="true" />
          <span class="stat-chip__label">找不到 / 损坏 / 丢失</span>
          <strong class="stat-chip__val aj-num">{{ stats.abnormal_count }}</strong>
        </button>
      </div>
    </div>

    <!-- 每日巡检 CHK-NEW2 升级结果提示 -->
    <div
      v-if="patrolResult"
      class="aj-panel patrol-panel"
      data-testid="sample-patrol-result"
    >
      <div class="patrol-panel__head">
        <div class="patrol-panel__title">
          <el-icon><WarningFilled /></el-icon>
          <span class="aj-num">
            每日逾期与异常巡检结果：首次催还提醒 {{ patrolResult.reminded_sample_codes.length }} 件 ·
            超 24h 升级商品主管 (CHK-NEW2) {{ patrolResult.escalated_sample_codes.length }} 件
          </span>
        </div>
        <el-button size="small" text @click="patrolResult = null">收起</el-button>
      </div>
      <div v-if="patrolResult.escalated_tickets.length > 0" class="patrol-tickets">
        <StatusBadge
          v-for="(tkt, idx) in patrolResult.escalated_tickets"
          :key="tkt"
          status="danger"
          pulse
          :label="`CHK-NEW2 · ${tkt}（${patrolResult.escalated_sample_codes[idx] ?? ''}）`"
          :data-testid="`patrol-chk-new2-${tkt}`"
        />
      </div>
    </div>

    <!-- 主工作区：左侧 9 态筛选与样衣表 + 右侧不可篡改借还流水（仅追加） -->
    <div class="aj-grid-main-aside">
      <div class="aj-panel sg-main-panel">
        <div class="status-seg-wrap" data-testid="sample-status-pills">
          <AjSegmented
            :model-value="filters.sample_status"
            :options="statusSegmentedOptions"
            size="sm"
            aria-label="样衣状态筛选"
            @update:model-value="(val) => selectStatusPill(String(val) as '' | SampleStatus)"
          />
        </div>

        <div class="sg-search-row">
          <el-input
            v-model="filters.keyword"
            clearable
            size="small"
            placeholder="搜索样衣唯一码 (SMP-...) 或款式名称"
            :prefix-icon="Search"
            style="width: 245px"
            @keyup.enter="fetchSamples"
          />
          <el-input
            v-model="filters.storage_zone"
            clearable
            size="small"
            placeholder="按库位区筛选（如 A区）"
            style="width: 160px"
            @keyup.enter="fetchSamples"
          />
          <el-button size="small" type="primary" @click="fetchSamples">查询</el-button>
        </div>

        <el-alert
          v-if="listError"
          type="error"
          show-icon
          :closable="false"
          :title="listError"
        />

        <SmartBizTable
          :columns="sampleColumns"
          :data="records as unknown as Record<string, unknown>[]"
          row-key="sample_code"
          :loading="loadingList"
          empty-text="暂无匹配样衣记录"
        >
          <template #garmentCol="{ row }">
            <AjGarmentCell
              :title="String(row.temp_style_name || row.sample_code)"
              :code="String(row.sample_code)"
              :subtitle="row.spu_code ? String(row.spu_code) : ''"
              compact
            />
          </template>

          <template #statusCol="{ row }">
            <div class="status-col-stack">
              <StatusBadge
                :status="sampleBadgeStatus(String(row.sample_status ?? ''))"
                :label="formatSampleStatusLabel(String(row.sample_status ?? ''))"
                :pulse="Boolean(row.escalated_to_head || row.is_overdue)"
              />
              <StatusBadge
                v-if="row.escalated_to_head"
                status="danger"
                pulse
                label="超期升级 CHK-NEW2"
                :data-testid="`escalated-badge-${row.sample_code}`"
              />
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
              <span>
                {{
                  row.expected_return_at
                    ? String(row.expected_return_at).slice(5, 16).replace('T', ' ')
                    : '—'
                }}
              </span>
              <span v-if="row.is_overdue" class="overdue-text">已逾期未还</span>
            </div>
          </template>

          <template #actions>
            <el-table-column label="操作" width="118" fixed="right">
              <template #default="{ row }">
                <el-button
                  size="small"
                  text
                  :data-testid="`open-sample-detail-${row.sample_code}`"
                  @click="openSampleDetailByCode(String(row.sample_code))"
                >
                  借还 / 流水
                </el-button>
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

      <!-- 右侧不可篡改借还流水（仅追加） -->
      <aside class="aj-panel aside-timeline-panel" data-testid="sample-aside-timeline">
        <div class="aside-timeline__head">
          <h2 class="aj-section-title">不可篡改借还流水（仅追加）</h2>
          <span class="worm-badge aj-mono">
            <el-icon><Lock /></el-icon>
            物理防删改 · app_rw_user
          </span>
        </div>

        <div v-if="activeSample && activeSample.loan_logs.length > 0" class="v-timeline">
          <div
            v-for="log in activeSample.loan_logs"
            :key="`aside-${log.id}`"
            class="v-timeline-item"
          >
            <span class="v-timeline-dot" :class="timelineDotTone(log.action_type)" />
            <div class="v-timeline-body">
              <div class="v-timeline-top">
                <span class="v-timeline-time aj-num">
                  {{ log.created_at.slice(5, 16).replace('T', ' ') }}
                </span>
                <span class="v-timeline-id aj-mono">#LOG-{{ log.id }}</span>
              </div>
              <div class="v-timeline-title">
                <span v-if="log.borrower_name" class="surname-avatar surname-avatar--xs">
                  {{ surnameInitial(log.borrower_name) }}
                </span>
                <strong>{{ log.borrower_name || `#${log.borrower_user_id}` }}</strong>
                <span>{{ log.action_type }}</span>
              </div>
              <div class="v-timeline-desc">
                {{ formatSampleStatusLabel(log.from_status) }} →
                <strong>{{ formatSampleStatusLabel(log.to_status) }}</strong>
                <template v-if="log.condition_remark"> · {{ log.condition_remark }}</template>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="aside-timeline__empty">
          扫码或点击左侧任意样衣【借还 / 流水】，查看由数据库权限 <code>app_rw_user</code>
          物理锁定（仅允许 INSERT）的全链路借还审计流水。
        </div>
      </aside>
    </div>

    <!-- 样衣入库与可打印二维码标签弹窗 (API-015) -->
    <el-dialog
      v-model="inboundDialogVisible"
      title="样衣到样入库与唯一码二维码打印 (API-015)"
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
            <strong>入库成功 · 样衣吊牌二维码标签已生成</strong>
            <el-button size="small" plain :icon="Printer" @click="handlePrintLabel">
              打印标签
            </el-button>
          </div>
          <div class="qr-label-card__body">
            <svg class="qr-svg-preview" viewBox="0 0 80 80" aria-label="样衣二维码占位图">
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
              <div class="aj-num fw-bold">{{ createdLabel.sample_code }}</div>
              <div>款式：{{ createdLabel.temp_style_name }}</div>
              <div>库位：{{ createdLabel.storage_zone }}</div>
              <div class="qr-payload-text">
                二维码载荷：<code class="aj-mono">{{ createdLabel.qr_label_payload }}</code>
              </div>
            </div>
          </div>
        </div>

        <el-row :gutter="12">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">关联货号 SPU（可选）</label>
              <el-input
                v-model="inboundForm.spu_code"
                size="small"
                placeholder="如 SPU-2026AW-088"
              />
            </div>
          </el-col>
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">自定义样衣码（留空自动生成）</label>
              <el-input
                v-model="inboundForm.sample_code"
                size="small"
                placeholder="留空自动生成 SMP-..."
              />
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">款名 / 临时款名</label>
              <el-input
                v-model="inboundForm.temp_style_name"
                size="small"
                placeholder="如 双面呢大衣初样"
              />
            </div>
          </el-col>
          <el-col :span="6">
            <div class="form-field">
              <label class="form-label">颜色</label>
              <el-input v-model="inboundForm.color_name" size="small" placeholder="燕麦色" />
            </div>
          </el-col>
          <el-col :span="6">
            <div class="form-field">
              <label class="form-label">尺码</label>
              <el-input v-model="inboundForm.size_code" size="small" placeholder="M" />
            </div>
          </el-col>
        </el-row>

        <div class="form-field">
          <label class="form-label is-required">存放库位区</label>
          <el-input
            v-model="inboundForm.storage_zone"
            size="small"
            placeholder="如 A区-常规样衣架"
          />
        </div>

        <div class="form-field">
          <label class="form-label">入库完好度备注</label>
          <el-input v-model="inboundForm.condition_remark" size="small" />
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

    <!-- 样衣详情、快速借还、40905 抢借告警与只追加时间线抽屉 (API-016) -->
    <el-drawer
      v-model="detailDrawerVisible"
      :title="
        activeSample ? `样衣流转与只追加时间线 · ${activeSample.sample_code}` : '样衣详情与借还办理'
      "
      size="680px"
      data-testid="sample-detail-drawer"
    >
      <el-skeleton :loading="loadingDetail" animated :rows="8">
        <div v-if="activeSample" class="detail-body">
          <!-- 40905 并发抢借冲突显眼红色提示 -->
          <el-alert
            v-if="borrowConflict"
            type="error"
            show-icon
            :closable="false"
            data-testid="sample-borrow-conflict-alert"
            :title="`并发抢借拦截 (40905)：该样衣已被 [${borrowConflict.current_holder_name}] 借出`"
            :description="`当前状态：${formatSampleStatusLabel(borrowConflict.current_status)}；预计归还：${borrowConflict.expected_return_at || '未指定'}。请勿重复借出。`"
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
              <span class="aj-num fw-bold">{{ activeSample.sample_code }}</span>
              <StatusBadge
                :status="sampleBadgeStatus(activeSample.sample_status)"
                :label="formatSampleStatusLabel(activeSample.sample_status)"
              />
              <StatusBadge v-if="activeSample.is_overdue" status="warning" label="已逾期未还" />
              <StatusBadge
                v-if="activeSample.escalated_to_head"
                status="danger"
                pulse
                label="CHK-NEW2 已升级商品主管"
              />
            </div>
            <div class="sample-summary-box__grid">
              <div>款式名称：<strong>{{ activeSample.temp_style_name }}</strong></div>
              <div>存放库位：<strong>{{ activeSample.storage_zone }}</strong></div>
              <div>当前持有人：<strong>{{ activeSample.current_holder_name || '在库' }}</strong></div>
              <div class="aj-num">
                预计归还：<strong>{{ activeSample.expected_return_at || '-' }}</strong>
              </div>
              <div class="qr-line">
                吊牌二维码：<code class="aj-mono">{{ activeSample.qr_label_payload }}</code>
              </div>
            </div>
          </div>

          <!-- 借还与异常处置面板 -->
          <div class="action-panel">
            <div class="action-panel__title">快速办理流转 (API-016)</div>

            <el-row :gutter="10">
              <el-col :span="12">
                <div class="form-field">
                  <label class="form-label">借出用途 (BORROW)</label>
                  <el-select v-model="loanForm.purpose" size="small">
                    <el-option label="拍摄用样 (SHOOTING -> 待拍摄)" value="SHOOTING" />
                    <el-option label="直播间借出 (LIVE -> 借出直播)" value="LIVE" />
                    <el-option label="款式核验 (CONFIRM -> 待确认)" value="CONFIRM" />
                    <el-option label="待归还流转 (RETURN_PENDING)" value="RETURN_PENDING" />
                  </el-select>
                </div>
              </el-col>
              <el-col :span="12">
                <div class="form-field">
                  <label class="form-label">异常类型 (REPORT_ABNORMAL)</label>
                  <el-select v-model="loanForm.abnormal_status" size="small">
                    <el-option label="损坏 / 污渍 (DAMAGED)" value="DAMAGED" />
                    <el-option label="找不到 (MISSING_NOT_FOUND)" value="MISSING_NOT_FOUND" />
                    <el-option label="丢失 (LOST)" value="LOST" />
                  </el-select>
                </div>
              </el-col>
            </el-row>

            <div class="form-field">
              <label class="form-label">流转 / 核验 / 异常跟进说明</label>
              <el-input
                v-model="loanForm.remark"
                size="small"
                placeholder="填写借出说明、归还完好核验意见或异常责任跟进记录"
              />
            </div>

            <div class="action-buttons">
              <el-button
                size="small"
                type="primary"
                :loading="actionSubmitting"
                :disabled="activeSample.sample_status !== 'IN_LIBRARY'"
                data-testid="drawer-borrow-btn"
                @click="handleLoanAction('BORROW')"
              >
                办理借出 (BORROW)
              </el-button>
              <el-button
                size="small"
                plain
                :loading="actionSubmitting"
                data-testid="drawer-return-btn"
                @click="handleLoanAction('RETURN_OK')"
              >
                完好归还入库 (RETURN_OK)
              </el-button>
              <el-button
                size="small"
                type="danger"
                plain
                :loading="actionSubmitting"
                data-testid="drawer-report-abnormal-btn"
                @click="handleLoanAction('REPORT_ABNORMAL')"
              >
                登记异常 (REPORT_ABNORMAL)
              </el-button>
              <el-button
                size="small"
                plain
                :loading="actionSubmitting"
                data-testid="drawer-follow-abnormal-btn"
                @click="handleLoanAction('FOLLOW_ABNORMAL')"
              >
                异常跟进 (FOLLOW_ABNORMAL)
              </el-button>
              <el-button
                size="small"
                plain
                :loading="actionSubmitting"
                @click="handleLoanAction('RETURN_SUPPLIER')"
              >
                退还供应商
              </el-button>
            </div>
          </div>

          <!-- 不可篡改只追加借还流水时间线 -->
          <div class="timeline-panel" data-testid="sample-loan-timeline">
            <div class="timeline-panel__head">
              <strong>全链路借还流水时间线 (prod_sample_loan_log)</strong>
              <span class="worm-badge aj-mono">
                <el-icon><Lock /></el-icon>
                物理防删改 · app_rw_user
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
                      {{ log.created_at.slice(0, 19).replace('T', ' ') }}
                    </span>
                    <span class="v-timeline-id aj-mono">#LOG-{{ log.id }}</span>
                  </div>
                  <div class="v-timeline-title">
                    <span class="aj-pill aj-pill--muted">{{ log.action_type }}</span>
                    <span>
                      {{ formatSampleStatusLabel(log.from_status) }} →
                      <strong>{{ formatSampleStatusLabel(log.to_status) }}</strong>
                    </span>
                  </div>
                  <div class="v-timeline-desc">
                    经办/借用人：{{ log.borrower_name || `#${log.borrower_user_id}` }}
                    <template v-if="log.condition_remark">
                      · 备注：{{ log.condition_remark }}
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
/* USB 扫码枪突出白卡 */
.scanner-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.scanner-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.scanner-input-wrap {
  flex: 1;
  min-width: 280px;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 42px;
  padding: 0 14px;
  border-radius: 12px;
  border: 1px solid var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface, #ffffff);
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.scanner-input-wrap:focus-within {
  border-color: var(--aj-focus, #2d5bff);
}

.scanner-icon {
  font-family: var(--aj-font-mono);
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
  letter-spacing: -1px;
  flex-shrink: 0;
}

.scanner-input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  font-size: 14px;
  color: var(--aj-ink, #1f1f1f);
}

.scanner-input::placeholder {
  color: var(--aj-ink-3, #78736b);
}

.scanner-error {
  font-size: 12px;
  color: var(--aj-risk-high-ink, #b42318);
}

.stats-strip {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.stat-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12.5px;
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.stat-chip:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface, #ffffff);
}

.stat-chip__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.stat-chip.is-emerald .stat-chip__dot {
  background-color: var(--aj-emerald, #00a67e);
}

.stat-chip.is-cobalt .stat-chip__dot {
  background-color: var(--aj-cobalt, #2d5bff);
}

.stat-chip.is-sun .stat-chip__dot {
  background-color: var(--aj-sun, #ffb800);
}

.stat-chip.is-danger .stat-chip__dot {
  background-color: var(--aj-risk-high, #e5484d);
}

.stat-chip__val {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

/* 巡检结果 */
.patrol-panel {
  border: 1px solid rgba(229, 72, 77, 0.28);
  background-color: var(--aj-risk-high-tint, #fdecec);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.patrol-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.patrol-panel__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.patrol-tickets {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

/* 左主表 */
.sg-main-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.status-seg-wrap {
  overflow-x: auto;
  padding-bottom: 2px;
}

.sg-search-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.status-col-stack {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
}

.holder-cell {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.surname-avatar {
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background-color: #e9e5de;
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.surname-avatar--xs {
  width: 20px;
  height: 20px;
  font-size: 11px;
}

.muted-dash {
  color: var(--aj-ink-3, #78736b);
}

.due-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.overdue-text {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.sg-pagination {
  margin-top: 6px;
  display: flex;
  justify-content: flex-end;
}

/* 右侧物理防删改垂直时间线 */
.aside-timeline-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
  align-self: start;
}

.aside-timeline__head {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.worm-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  align-self: flex-start;
  height: 26px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 11.5px;
}

.aside-timeline__empty {
  padding: 24px 12px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--aj-ink-3, #78736b);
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

.v-timeline-dot.is-violet {
  background-color: var(--aj-violet, #7b5cff);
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
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.v-timeline-id {
  font-size: 11px;
  color: var(--aj-ink-3, #78736b);
}

.v-timeline-title {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.v-timeline-desc {
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
  line-height: 1.5;
}

/* 弹窗与抽屉 */
.dialog-body,
.detail-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.qr-label-card {
  padding: 14px;
  border-radius: 12px;
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
}

.qr-label-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  font-size: 13px;
  color: var(--aj-emerald-ink, #00785b);
}

.qr-label-card__body {
  display: flex;
  align-items: center;
  gap: 14px;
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
  font-size: 12px;
  color: var(--aj-ink, #1f1f1f);
}

.qr-payload-text code {
  font-size: 11px;
  word-break: break-all;
}

.sample-summary-box {
  padding: 14px 16px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.sample-summary-box__head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.sample-summary-box__grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 6px 12px;
  font-size: 12.5px;
  color: var(--aj-ink-2, #5f5a53);
}

.qr-line {
  grid-column: 1 / -1;
}

.action-panel {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.action-panel__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.action-buttons {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.timeline-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.timeline-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.timeline-empty {
  padding: 16px;
  text-align: center;
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  border: 1px dashed var(--aj-line-strong, #d6d2cb);
  border-radius: 10px;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.form-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.fw-bold {
  font-weight: 600;
}
</style>
