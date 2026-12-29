<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ArrowLeft, Check, WarningFilled } from '@element-plus/icons-vue'
import { ApiBizError } from '@/api/http'
import {
  SAMPLE_STATUS_MAP,
  extractSampleBorrowConflict,
  formatSampleStatusLabel,
  getSampleDetail,
  loanOrPatrolSample,
  type SampleAbnormalStatus,
  type SampleBorrowConflictDetail,
  type SampleBorrowPurpose,
  type SampleGarmentDetail,
  type SampleLoanAndPatrolResponse,
} from '@/api/samples'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useAuthStore } from '@/stores/authStore'
import { formatHumanTime, useCrossPageFlow } from '@/utils/crossPageFlows'
import {
  isWecomScanAvailable,
  parseScannedSampleCode,
  scanWecomQrCode,
} from '@/utils/wecomSdk'

type SampleActionMode = 'loan' | 'abnormal'

const route = useRoute()
const authStore = useAuthStore()
const { goToFlow } = useCrossPageFlow()

const wecomAvailable = computed<boolean>(() => isWecomScanAvailable())
const manualInput = ref<string>('')
const scanning = ref<boolean>(false)
const loadingSample = ref<boolean>(false)
const submitting = ref<boolean>(false)

const activeSample = ref<SampleGarmentDetail | null>(null)
const actionMode = ref<SampleActionMode>('loan')
const selectedPurpose = ref<SampleBorrowPurpose>('SHOOTING')
const selectedAbnormalStatus = ref<SampleAbnormalStatus>('DAMAGED')
const remark = ref<string>('')

const errorMessage = ref<string>('')
const borrowConflict = ref<SampleBorrowConflictDetail | null>(null)
const lastSuccess = ref<SampleLoanAndPatrolResponse | null>(null)

const actionModeOptions: AjSegmentedOption[] = [
  { value: 'loan', label: '借出与归还' },
  { value: 'abnormal', label: '异常登记' },
]

const ACTION_TYPE_LABELS: Record<string, string> = {
  BORROW: '借出',
  RETURN_OK: '完好归还',
  REPORT_ABNORMAL: '登记异常',
  FOLLOW_ABNORMAL: '异常跟进',
  STOCK_IN: '样衣入库',
}

function formatActionLabel(raw: string): string {
  return ACTION_TYPE_LABELS[raw] ?? raw
}

async function loadSample(rawCode: string): Promise<void> {
  const sampleCode = parseScannedSampleCode(rawCode)
  if (!sampleCode) {
    errorMessage.value = '未识别到有效样衣编码，请重新扫码或输入'
    return
  }
  loadingSample.value = true
  errorMessage.value = ''
  borrowConflict.value = null
  lastSuccess.value = null
  try {
    activeSample.value = await getSampleDetail(sampleCode)
  } catch (err: unknown) {
    activeSample.value = null
    errorMessage.value =
      err instanceof ApiBizError ? err.message : '查询样衣信息失败'
  } finally {
    loadingSample.value = false
  }
}

async function handleWecomScan(): Promise<void> {
  errorMessage.value = ''
  borrowConflict.value = null
  lastSuccess.value = null

  if (!isWecomScanAvailable()) {
    errorMessage.value = '当前未处于企业微信扫码环境，请使用下方手动/扫码枪输入框录入样衣码'
    return
  }

  scanning.value = true
  try {
    const { sampleCode } = await scanWecomQrCode()
    manualInput.value = sampleCode
    await loadSample(sampleCode)
  } catch (err: unknown) {
    errorMessage.value = err instanceof Error ? err.message : '企微扫码失败'
  } finally {
    scanning.value = false
  }
}

async function handleManualLookup(): Promise<void> {
  await loadSample(manualInput.value)
}

async function handleQuickAction(
  action: 'BORROW' | 'RETURN_OK' | 'REPORT_ABNORMAL' | 'FOLLOW_ABNORMAL',
): Promise<void> {
  if (!activeSample.value) {
    return
  }
  submitting.value = true
  errorMessage.value = ''
  borrowConflict.value = null
  lastSuccess.value = null

  try {
    const res = await loanOrPatrolSample({
      action,
      sample_code: activeSample.value.sample_code,
      purpose: selectedPurpose.value,
      abnormal_status: selectedAbnormalStatus.value,
      remark: remark.value.trim(),
      version: activeSample.value.version,
    })
    lastSuccess.value = res
    remark.value = ''
    activeSample.value = await getSampleDetail(activeSample.value.sample_code)
  } catch (err: unknown) {
    const conflict = extractSampleBorrowConflict(err)
    if (conflict) {
      borrowConflict.value = conflict
    } else if (err instanceof ApiBizError) {
      errorMessage.value = err.message
    } else if (err instanceof Error) {
      errorMessage.value = err.message
    } else {
      errorMessage.value = '提交样衣流转失败'
    }
  } finally {
    submitting.value = false
  }
}

function goBackDesktopLedger(): void {
  void goToFlow('/samples')
}

function statusToBadge(status: string): BadgeStatus {
  const tagType = SAMPLE_STATUS_MAP[status]?.tagType
  if (tagType === 'success') return 'success'
  if (tagType === 'danger') return 'danger'
  if (tagType === 'warning') return 'warning'
  if (tagType === 'primary') return 'info'
  return 'muted'
}

onMounted(() => {
  const initialCode = typeof route.query.sample_code === 'string' ? route.query.sample_code : ''
  if (initialCode) {
    manualInput.value = initialCode
    void loadSample(initialCode)
  }
})

defineExpose({
  handleWecomScan,
  handleManualLookup,
  handleQuickAction,
  activeSample,
  borrowConflict,
  lastSuccess,
  errorMessage,
})
</script>

<template>
  <div class="h5-shell" data-testid="wecom-sample-scan-h5">
    <header class="h5-header">
      <button type="button" class="h5-back-btn" @click="goBackDesktopLedger">
        <el-icon><ArrowLeft /></el-icon>
        <span>台账</span>
      </button>
      <div class="h5-header__title">样衣扫码借还</div>
      <div class="h5-header__user">{{ authStore.user?.name || '员工' }}</div>
    </header>

    <main class="h5-main">
      <!-- 炭黑企微扫一扫主英雄卡片 -->
      <section class="aj-card h5-card">
        <button
          type="button"
          class="h5-qr-hero-btn"
          :disabled="scanning"
          data-testid="wecom-scan-btn"
          @click="handleWecomScan"
        >
          <svg
            class="h5-qr-frame"
            width="46"
            height="46"
            viewBox="0 0 48 48"
            fill="none"
            aria-hidden="true"
          >
            <path d="M8 16V10C8 8.9 8.9 8 10 8H16" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" />
            <path d="M32 8H38C39.1 8 40 8.9 40 10V16" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" />
            <path d="M40 32V38C40 39.1 39.1 40 38 40H32" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" />
            <path d="M16 40H10C8.9 40 8 39.1 8 38V32" stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round" />
            <line x1="12" y1="24" x2="36" y2="24" stroke="#C9A86A" stroke-width="2.2" stroke-linecap="round" />
          </svg>
          <span class="h5-qr-hero-label">
            {{
              scanning
                ? '正在唤起企微扫码...'
                : wecomAvailable
                  ? '点击调用企微扫一扫'
                  : '点击扫一扫（非企微可下方直录）'
            }}
          </span>
        </button>

        <div class="h5-fallback-box">
          <div class="h5-fallback-label">扫码枪直扫或手动输入样衣编码</div>
          <div class="h5-input-row">
            <input
              v-model="manualInput"
              type="text"
              class="h5-input aj-mono"
              placeholder="SMP-2026AW-0018"
              data-testid="h5-manual-code-input"
              @keyup.enter="handleManualLookup"
            />
            <el-button
              plain
              :loading="loadingSample"
              data-testid="h5-lookup-btn"
              @click="handleManualLookup"
            >
              查询
            </el-button>
          </div>
        </div>
      </section>

      <!-- 并发抢借红色阻断横幅 -->
      <div
        v-if="borrowConflict"
        class="h5-conflict-banner"
        role="alert"
        data-testid="h5-borrow-conflict-alert"
      >
        <div class="h5-conflict-banner__head">
          <el-icon><WarningFilled /></el-icon>
          <span>样衣已被借出，无法重复借领</span>
        </div>
        <div class="h5-conflict-banner__body">
          当前由 {{ borrowConflict.current_holder_name }} 持有（{{
            formatSampleStatusLabel(borrowConflict.current_status)
          }}），预计归还：{{ formatHumanTime(borrowConflict.expected_return_at) }}。
        </div>
      </div>

      <el-alert
        v-if="errorMessage"
        type="error"
        show-icon
        :closable="false"
        :title="errorMessage"
        data-testid="h5-error-alert"
      />

      <!-- 操作成功确认卡 -->
      <div v-if="lastSuccess" class="h5-success-card" data-testid="h5-action-success">
        <div class="h5-success-card__head">
          <el-icon><Check /></el-icon>
          <span>
            流转已记录 #{{ lastSuccess.loan_log_id }} ·
            {{ formatSampleStatusLabel(lastSuccess.prev_status) }} →
            {{ formatSampleStatusLabel(lastSuccess.current_status) }}
          </span>
        </div>
      </div>

      <!-- 扫描命中的样衣卡片与单步聚焦操作 -->
      <section v-if="activeSample" class="aj-card h5-card" data-testid="h5-sample-card">
        <div class="h5-sample-head">
          <div>
            <div class="aj-mono h5-sample-code">{{ activeSample.sample_code }}</div>
            <div class="h5-sample-name">{{ activeSample.temp_style_name }}</div>
          </div>
          <StatusBadge
            :status="statusToBadge(activeSample.sample_status)"
            :label="formatSampleStatusLabel(activeSample.sample_status)"
          />
        </div>

        <div class="h5-sample-meta">
          <div>库位：{{ activeSample.storage_zone }}</div>
          <div>持有人：{{ activeSample.current_holder_name || '在库可用' }}</div>
          <div>预计归还：<span class="aj-num">{{ formatHumanTime(activeSample.expected_return_at) }}</span></div>
        </div>

        <AjSegmented
          v-model="actionMode"
          :options="actionModeOptions"
          size="sm"
          aria-label="样衣操作模式"
        />

        <!-- 模式 A: 借出与归还 -->
        <template v-if="actionMode === 'loan'">
          <div class="h5-field-block">
            <div class="h5-field-label">借出用途</div>
            <div class="h5-purpose-row">
              <button
                v-for="opt in [
                  { val: 'SHOOTING', text: '拍摄' },
                  { val: 'LIVE', text: '直播' },
                  { val: 'CONFIRM', text: '确认' },
                  { val: 'RETURN_PENDING', text: '待还' },
                ] as const"
                :key="opt.val"
                type="button"
                class="h5-purpose-btn"
                :class="{ 'is-active': selectedPurpose === opt.val }"
                @click="selectedPurpose = opt.val"
              >
                {{ opt.text }}
              </button>
            </div>
          </div>

          <div class="h5-field-block">
            <div class="h5-field-label">流转备注（可选）</div>
            <input
              v-model="remark"
              type="text"
              class="h5-input"
              placeholder="例如：棚拍外借 / 完好归还"
            />
          </div>

          <div class="h5-action-grid">
            <el-button
              type="primary"
              size="large"
              :loading="submitting"
              data-testid="h5-borrow-btn"
              @click="handleQuickAction('BORROW')"
            >
              一键借出
            </el-button>
            <el-button
              plain
              size="large"
              :loading="submitting"
              data-testid="h5-return-btn"
              @click="handleQuickAction('RETURN_OK')"
            >
              完好归还
            </el-button>
          </div>
        </template>

        <!-- 模式 B: 异常登记与跟进 -->
        <template v-else>
          <div class="h5-field-block">
            <div class="h5-field-label">异常类型</div>
            <div class="h5-purpose-row">
              <button
                v-for="opt in [
                  { val: 'DAMAGED', text: '损坏/污渍' },
                  { val: 'MISSING_NOT_FOUND', text: '找不到' },
                  { val: 'LOST', text: '丢失' },
                ] as const"
                :key="opt.val"
                type="button"
                class="h5-purpose-btn"
                :class="{ 'is-active': selectedAbnormalStatus === opt.val }"
                @click="selectedAbnormalStatus = opt.val"
              >
                {{ opt.text }}
              </button>
            </div>
          </div>

          <div class="h5-field-block">
            <div class="h5-field-label">异常情况说明</div>
            <input
              v-model="remark"
              type="text"
              class="h5-input"
              placeholder="例如：袖口轻微沾渍，已送清洗"
            />
          </div>

          <div class="h5-action-grid">
            <el-button
              type="danger"
              plain
              size="large"
              :loading="submitting"
              data-testid="h5-report-abnormal-btn"
              @click="handleQuickAction('REPORT_ABNORMAL')"
            >
              登记异常
            </el-button>
            <el-button
              plain
              size="large"
              :loading="submitting"
              data-testid="h5-follow-abnormal-btn"
              @click="handleQuickAction('FOLLOW_ABNORMAL')"
            >
              提交跟进
            </el-button>
          </div>
        </template>

        <!-- 最近流转记录 -->
        <div v-if="activeSample.loan_logs.length > 0" class="h5-logs">
          <div class="h5-field-label">最近借还记录（不可删改）</div>
          <div
            v-for="log in activeSample.loan_logs.slice(0, 5)"
            :key="log.id"
            class="h5-log-row"
          >
            <span>{{ formatActionLabel(log.action_type) }} · {{ formatSampleStatusLabel(log.to_status) }}</span>
            <span class="aj-num">{{ formatHumanTime(log.created_at) }}</span>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
.h5-shell {
  min-height: 100vh;
  background-color: var(--aj-canvas, #eceae6);
  display: flex;
  flex-direction: column;
  align-items: center;
}

.h5-header {
  width: 100%;
  max-width: 520px;
  height: 54px;
  padding: 0 16px;
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink, #1f1f1f);
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 20;
}

.h5-back-btn {
  border: 0;
  background: transparent;
  color: var(--aj-ink-2, #5f5a53);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  cursor: pointer;
}

.h5-header__title {
  font-size: 15px;
  font-weight: 600;
}

.h5-header__user {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.h5-main {
  width: 100%;
  max-width: 520px;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.h5-card {
  padding: 18px;
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.h5-qr-hero-btn {
  width: 100%;
  min-height: 132px;
  border: 0;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-hero, #1c1d1f);
  color: var(--aj-on-hero, #ffffff);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  cursor: pointer;
  transition: transform var(--aj-dur-press, 100ms) var(--aj-ease-standard);
}

.h5-qr-hero-btn:active:not(:disabled) {
  transform: scale(0.98);
}

.h5-qr-frame {
  width: 46px;
  height: 46px;
}

.h5-qr-hero-label {
  font-size: 14px;
  font-weight: 500;
  color: rgba(255, 255, 255, 0.92);
}

.h5-fallback-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-fallback-label,
.h5-field-label {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  font-weight: 500;
}

.h5-input-row {
  display: flex;
  gap: 8px;
}

.h5-input {
  flex: 1;
  height: 38px;
  padding: 0 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink, #1f1f1f);
  font-size: 14px;
  width: 100%;
}

.h5-conflict-banner {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.28);
  color: var(--aj-risk-high-ink, #b42318);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-conflict-banner__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
  font-weight: 500;
}

.h5-conflict-banner__body {
  font-size: 13px;
  line-height: 1.55;
}

.h5-success-card {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  color: var(--aj-emerald-ink, #00785b);
  font-size: 13px;
}

.h5-success-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
}

.h5-sample-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.h5-sample-code {
  font-size: 15px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.h5-sample-name {
  font-size: 14px;
  color: var(--aj-ink-2, #5f5a53);
  margin-top: 2px;
}

.h5-sample-meta {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.h5-field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-purpose-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(72px, 1fr));
  gap: 8px;
}

.h5-purpose-btn {
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  border-radius: var(--aj-r-full, 9999px);
  padding: 8px 10px;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.h5-purpose-btn.is-active {
  background-color: var(--aj-hero, #1c1d1f);
  border-color: var(--aj-hero, #1c1d1f);
  color: var(--aj-on-hero, #ffffff);
}

.h5-action-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.h5-action-grid .el-button {
  margin-left: 0;
}

.h5-logs {
  border-top: 1px solid var(--aj-grid, #efede9);
  padding-top: 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-log-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
}
</style>
