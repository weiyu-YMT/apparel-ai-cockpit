<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  Cellphone,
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
import { useAuthStore } from '@/stores/authStore'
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
    actionError.value = err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '查询样衣详情失败'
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

function statusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  return SAMPLE_STATUS_MAP[status]?.tagType ?? 'info'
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
  <section class="sample-page" data-testid="sample-garment-view">
    <div class="sg-hero">
      <div>
        <div class="sg-hero__title-row">
          <h1 class="sg-hero__title">样衣数字化台账与借还状态跟踪</h1>
          <el-tag size="small" type="primary" effect="plain">PAGE-007 · 9 态防抢借</el-tag>
        </div>
        <p class="sg-hero__subtitle">
          唯一码赋码入库、PC 扫码枪与企微 H5 秒借秒还、只追加借还时间线，以及超 24h 未跟进自动升级 CHK-NEW2 至商品主管
        </p>
      </div>

      <div class="sg-hero__actions">
        <el-button
          v-perm="'product:sample:write'"
          type="primary"
          size="small"
          :icon="Plus"
          data-testid="open-sample-inbound-btn"
          @click="openInboundDialog"
        >
          样衣到样入库
        </el-button>
        <el-button
          size="small"
          type="warning"
          plain
          :icon="Refresh"
          :loading="runningPatrol"
          data-testid="run-sample-patrol-btn"
          @click="handleRunDailyPatrol"
        >
          执行每日逾期巡检 (CHK-NEW2)
        </el-button>
        <el-button
          size="small"
          type="success"
          plain
          :icon="Cellphone"
          data-testid="open-wecom-h5-btn"
          @click="openWecomH5Page"
        >
          企微 H5 扫码借还页
        </el-button>
      </div>
    </div>

    <!-- 5 张快捷统计卡 -->
    <div class="stats-grid" data-testid="sample-stats-cards">
      <button type="button" class="stat-card" @click="selectQuickStat('all')">
        <span class="stat-card__label">全部样衣</span>
        <strong class="stat-card__value">{{ stats.total_count }}</strong>
      </button>
      <button type="button" class="stat-card is-success" @click="selectQuickStat('in_library')">
        <span class="stat-card__label">在库可用</span>
        <strong class="stat-card__value">{{ stats.in_library_count }}</strong>
      </button>
      <button type="button" class="stat-card is-primary" @click="selectQuickStat('borrowed')">
        <span class="stat-card__label">借出流转中</span>
        <strong class="stat-card__value">{{ stats.borrowed_active_count }}</strong>
      </button>
      <button type="button" class="stat-card is-warning" @click="selectQuickStat('overdue')">
        <span class="stat-card__label">长期未归还超期</span>
        <strong class="stat-card__value">{{ stats.overdue_count }}</strong>
      </button>
      <button type="button" class="stat-card is-danger" @click="selectQuickStat('abnormal')">
        <span class="stat-card__label">找不到 / 损坏 / 丢失</span>
        <strong class="stat-card__value">{{ stats.abnormal_count }}</strong>
      </button>
    </div>

    <!-- PC USB 扫码枪快速识别区 -->
    <el-card shadow="never" class="scanner-card">
      <div class="scanner-bar">
        <div class="scanner-bar__label">
          <strong>PC 扫码枪快速借还：</strong>
          <span>光标置于输入框扫样衣吊牌二维码/条形码并按回车，立即弹出借出/归还核验面板</span>
        </div>
        <div class="scanner-bar__controls">
          <input
            v-model="scannerInput"
            type="text"
            class="scanner-input"
            placeholder="扫码枪直扫或粘贴 apparel-cockpit://sample/SMP-... 后按 Enter"
            data-testid="pc-scanner-input"
            @keyup.enter="handlePcScanSubmit"
          />
          <el-button
            type="primary"
            size="small"
            :loading="scannerLoading"
            data-testid="pc-scanner-submit-btn"
            @click="handlePcScanSubmit"
          >
            识别并打开
          </el-button>
        </div>
      </div>
      <div v-if="scannerError" class="scanner-error">{{ scannerError }}</div>
    </el-card>

    <!-- 每日巡检 CHK-NEW2 升级结果提示 -->
    <el-card
      v-if="patrolResult"
      shadow="never"
      class="patrol-card"
      data-testid="sample-patrol-result"
    >
      <div class="patrol-card__head">
        <div class="patrol-card__title">
          <el-icon><WarningFilled /></el-icon>
          <span>
            每日逾期与异常巡检结果：首次催还提醒 {{ patrolResult.reminded_sample_codes.length }} 件 ·
            超 24h 升级商品主管 (CHK-NEW2) {{ patrolResult.escalated_sample_codes.length }} 件
          </span>
        </div>
        <el-button size="small" text @click="patrolResult = null">收起</el-button>
      </div>
      <div v-if="patrolResult.escalated_tickets.length > 0" class="patrol-tickets">
        <el-tag
          v-for="(tkt, idx) in patrolResult.escalated_tickets"
          :key="tkt"
          size="small"
          type="danger"
          effect="dark"
          :data-testid="`patrol-chk-new2-${tkt}`"
        >
          CHK-NEW2 · {{ tkt }}（{{ patrolResult.escalated_sample_codes[idx] ?? '' }}）
        </el-tag>
      </div>
    </el-card>

    <!-- 9 类 DDL 状态快捷筛选胶囊 + 搜索 -->
    <el-card shadow="never" class="sg-card">
      <div class="status-pills" data-testid="sample-status-pills">
        <button
          type="button"
          class="status-pill"
          :class="{ 'is-active': !filters.sample_status && !filters.overdue_only && !filters.abnormal_only }"
          data-testid="status-pill-ALL"
          @click="selectStatusPill('')"
        >
          全部 9 态
        </button>
        <button
          v-for="st in SAMPLE_STATUS_LIST"
          :key="st.value"
          type="button"
          class="status-pill"
          :class="{ 'is-active': filters.sample_status === st.value }"
          :data-testid="`status-pill-${st.value}`"
          @click="selectStatusPill(st.value)"
        >
          {{ st.label }}
        </button>
      </div>

      <div class="sg-search-row">
        <el-input
          v-model="filters.keyword"
          clearable
          size="small"
          placeholder="搜索样衣唯一码 (SMP-...) 或款式名称"
          :prefix-icon="Search"
          style="width: 260px"
          @keyup.enter="fetchSamples"
        />
        <el-input
          v-model="filters.storage_zone"
          clearable
          size="small"
          placeholder="按库位区筛选（如 A区）"
          style="width: 170px"
          @keyup.enter="fetchSamples"
        />
        <el-button size="small" type="primary" @click="fetchSamples">查询</el-button>
      </div>

      <el-alert
        v-if="listError"
        class="mt-10"
        type="error"
        show-icon
        :closable="false"
        :title="listError"
      />

      <el-table
        v-loading="loadingList"
        :data="records"
        border
        stripe
        row-key="sample_code"
        style="width: 100%; margin-top: 12px"
      >
        <el-table-column prop="sample_code" label="样衣唯一码" width="175" fixed="left">
          <template #default="{ row }">
            <span class="mono fw-bold">{{ row.sample_code }}</span>
          </template>
        </el-table-column>
        <el-table-column prop="temp_style_name" label="关联款式 / 样衣名称" min-width="170" />
        <el-table-column prop="spu_code" label="关联 SPU" width="140">
          <template #default="{ row }">{{ row.spu_code || '-' }}</template>
        </el-table-column>
        <el-table-column prop="storage_zone" label="存放库位" width="130" />
        <el-table-column label="当前状态" width="130" align="center">
          <template #default="{ row }">
            <el-tag size="small" :type="statusTagType(row.sample_status)">
              {{ formatSampleStatusLabel(row.sample_status) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="当前持有人" width="115">
          <template #default="{ row }">{{ row.current_holder_name || '在库无借用人' }}</template>
        </el-table-column>
        <el-table-column label="预计归还 / 逾期告警" min-width="195">
          <template #default="{ row }">
            <div class="due-cell">
              <span class="mono">{{ row.expected_return_at ? row.expected_return_at.slice(0, 16).replace('T', ' ') : '-' }}</span>
              <el-tag v-if="row.is_overdue" size="small" type="warning" effect="dark">
                已逾期未还
              </el-tag>
              <el-tag
                v-if="row.escalated_to_head"
                size="small"
                type="danger"
                effect="dark"
                :data-testid="`escalated-badge-${row.sample_code}`"
              >
                CHK-NEW2 已升级主管
              </el-tag>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="140" fixed="right">
          <template #default="{ row }">
            <el-button
              size="small"
              type="primary"
              text
              :data-testid="`open-sample-detail-${row.sample_code}`"
              @click="openSampleDetailByCode(row.sample_code)"
            >
              借还 / 时间线
            </el-button>
          </template>
        </el-table-column>
      </el-table>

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
    </el-card>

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
            <el-button size="small" type="primary" plain :icon="Printer" @click="handlePrintLabel">
              打印标签
            </el-button>
          </div>
          <div class="qr-label-card__body">
            <svg class="qr-svg-preview" viewBox="0 0 80 80" aria-label="样衣二维码占位图">
              <rect x="2" y="2" width="76" height="76" rx="6" fill="#ffffff" stroke="#0f172a" stroke-width="2" />
              <rect x="10" y="10" width="20" height="20" fill="#0f172a" />
              <rect x="50" y="10" width="20" height="20" fill="#0f172a" />
              <rect x="10" y="50" width="20" height="20" fill="#0f172a" />
              <rect x="36" y="36" width="10" height="10" fill="#0f172a" />
              <rect x="52" y="52" width="16" height="16" fill="#0f172a" />
            </svg>
            <div class="qr-label-card__meta">
              <div class="mono fw-bold">{{ createdLabel.sample_code }}</div>
              <div>款式：{{ createdLabel.temp_style_name }}</div>
              <div>库位：{{ createdLabel.storage_zone }}</div>
              <div class="qr-payload-text">
                二维码载荷：<code>{{ createdLabel.qr_label_payload }}</code>
              </div>
            </div>
          </div>
        </div>

        <el-row :gutter="12">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">关联货号 SPU（可选）</label>
              <el-input v-model="inboundForm.spu_code" size="small" placeholder="如 SPU-2026AW-088" />
            </div>
          </el-col>
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">自定义样衣码（留空自动生成）</label>
              <el-input v-model="inboundForm.sample_code" size="small" placeholder="留空自动生成 SMP-..." />
            </div>
          </el-col>
        </el-row>

        <el-row :gutter="12">
          <el-col :span="12">
            <div class="form-field">
              <label class="form-label">款名 / 临时款名</label>
              <el-input v-model="inboundForm.temp_style_name" size="small" placeholder="如 双面呢大衣初样" />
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
          <el-input v-model="inboundForm.storage_zone" size="small" placeholder="如 A区-常规样衣架" />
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
      :title="activeSample ? `样衣流转与只追加时间线 · ${activeSample.sample_code}` : '样衣详情与借还办理'"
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
              <span class="mono fw-bold">{{ activeSample.sample_code }}</span>
              <el-tag size="small" :type="statusTagType(activeSample.sample_status)">
                {{ formatSampleStatusLabel(activeSample.sample_status) }}
              </el-tag>
              <el-tag v-if="activeSample.is_overdue" size="small" type="warning" effect="dark">
                已逾期未还
              </el-tag>
              <el-tag
                v-if="activeSample.escalated_to_head"
                size="small"
                type="danger"
                effect="dark"
              >
                CHK-NEW2 已升级商品主管
              </el-tag>
            </div>
            <div class="sample-summary-box__grid">
              <div>款式名称：<strong>{{ activeSample.temp_style_name }}</strong></div>
              <div>存放库位：<strong>{{ activeSample.storage_zone }}</strong></div>
              <div>当前持有人：<strong>{{ activeSample.current_holder_name || '在库' }}</strong></div>
              <div>预计归还：<strong>{{ activeSample.expected_return_at || '-' }}</strong></div>
              <div class="qr-line">
                吊牌二维码：<code>{{ activeSample.qr_label_payload }}</code>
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
                type="success"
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
                type="warning"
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
              <el-tag size="small" type="info" effect="plain">仅追加 INSERT · 物理防篡改</el-tag>
            </div>

            <div v-if="activeSample.loan_logs.length === 0" class="timeline-empty">
              暂无借还流水记录
            </div>
            <div v-else class="timeline-list">
              <div
                v-for="log in activeSample.loan_logs"
                :key="log.id"
                class="timeline-item"
                :data-testid="`loan-log-${log.id}`"
              >
                <div class="timeline-item__top">
                  <el-tag size="small" effect="plain">{{ log.action_type }}</el-tag>
                  <span class="timeline-item__flow">
                    {{ formatSampleStatusLabel(log.from_status) }} →
                    <strong>{{ formatSampleStatusLabel(log.to_status) }}</strong>
                  </span>
                  <span class="timeline-item__time mono">
                    {{ log.created_at.slice(0, 19).replace('T', ' ') }}
                  </span>
                </div>
                <div class="timeline-item__meta">
                  <span>经办/借用人：{{ log.borrower_name || `#${log.borrower_user_id}` }}</span>
                  <span v-if="log.condition_remark"> · 备注：{{ log.condition_remark }}</span>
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
.sample-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.sg-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.sg-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.sg-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.sg-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.sg-hero__actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.stats-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
  gap: 12px;
}

.stat-card {
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background-color: #ffffff;
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.1s ease;
}

.stat-card:hover {
  border-color: #93c5fd;
  transform: translateY(-1px);
}

.stat-card__label {
  font-size: 12px;
  color: #64748b;
}

.stat-card__value {
  font-size: 22px;
  font-weight: 700;
  color: #0f172a;
}

.stat-card.is-success .stat-card__value {
  color: #15803d;
}

.stat-card.is-primary .stat-card__value {
  color: #1d4ed8;
}

.stat-card.is-warning .stat-card__value {
  color: #d97706;
}

.stat-card.is-danger .stat-card__value {
  color: #dc2626;
}

.scanner-card,
.sg-card,
.patrol-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.scanner-card {
  border-color: #bfdbfe;
  background-color: #eff6ff;
}

.scanner-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.scanner-bar__label {
  font-size: 13px;
  color: #1e3a8a;
}

.scanner-bar__controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 280px;
  max-width: 520px;
}

.scanner-input {
  flex: 1;
  height: 32px;
  padding: 0 12px;
  border: 1px solid #93c5fd;
  border-radius: 6px;
  font-size: 13px;
  background-color: #ffffff;
  color: #0f172a;
}

.scanner-input:focus {
  outline: none;
  border-color: #2563eb;
}

.scanner-error {
  margin-top: 6px;
  font-size: 12px;
  color: #dc2626;
}

.patrol-card {
  border-color: #fecaca;
  background-color: #fef2f2;
}

.patrol-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.patrol-card__title {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 700;
  color: #991b1b;
}

.patrol-tickets {
  margin-top: 8px;
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.status-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.status-pill {
  border: 1px solid #e2e8f0;
  background-color: #f8fafc;
  color: #475569;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}

.status-pill:hover {
  border-color: #93c5fd;
  color: #1d4ed8;
}

.status-pill.is-active {
  background-color: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
}

.sg-search-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.due-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sg-pagination {
  margin-top: 14px;
  display: flex;
  justify-content: flex-end;
}

.dialog-body,
.detail-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.qr-label-card {
  padding: 12px;
  border-radius: 8px;
  background-color: #f0fdf4;
  border: 1px solid #bbf7d0;
}

.qr-label-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  font-size: 13px;
  color: #14532d;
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
  color: #1e293b;
}

.qr-payload-text code {
  font-size: 11px;
  word-break: break-all;
}

.sample-summary-box {
  padding: 12px 14px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 8px;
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
  font-size: 12px;
  color: #475569;
}

.qr-line {
  grid-column: 1 / -1;
}

.action-panel {
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.action-panel__title {
  font-size: 13px;
  font-weight: 700;
  color: #0f172a;
}

.action-buttons {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.timeline-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.timeline-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #0f172a;
}

.timeline-empty {
  padding: 16px;
  text-align: center;
  font-size: 12px;
  color: #64748b;
  border: 1px dashed #cbd5e1;
  border-radius: 8px;
}

.timeline-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.timeline-item {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border-left: 3px solid #2563eb;
  font-size: 12px;
}

.timeline-item__top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}

.timeline-item__flow {
  color: #334155;
}

.timeline-item__time {
  color: #64748b;
  font-size: 11px;
}

.timeline-item__meta {
  color: #475569;
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.form-label {
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.form-label.is-required::before {
  content: '* ';
  color: #dc2626;
}

.mt-10 {
  margin-top: 10px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.fw-bold {
  font-weight: 700;
}
</style>
