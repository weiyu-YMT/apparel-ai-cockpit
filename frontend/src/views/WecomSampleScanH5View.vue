<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft, Camera, Check, WarningFilled } from '@element-plus/icons-vue'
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
import { useAuthStore } from '@/stores/authStore'
import {
  isWecomScanAvailable,
  parseScannedSampleCode,
  scanWecomQrCode,
} from '@/utils/wecomSdk'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const wecomAvailable = computed<boolean>(() => isWecomScanAvailable())
const manualInput = ref<string>('')
const scanning = ref<boolean>(false)
const loadingSample = ref<boolean>(false)
const submitting = ref<boolean>(false)

const activeSample = ref<SampleGarmentDetail | null>(null)
const selectedPurpose = ref<SampleBorrowPurpose>('SHOOTING')
const selectedAbnormalStatus = ref<SampleAbnormalStatus>('DAMAGED')
const remark = ref<string>('')

const errorMessage = ref<string>('')
const borrowConflict = ref<SampleBorrowConflictDetail | null>(null)
const lastSuccess = ref<SampleLoanAndPatrolResponse | null>(null)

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
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '查询样衣信息失败'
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
    // 刷新样衣最新状态与借还时间线
    activeSample.value = await getSampleDetail(activeSample.value.sample_code)
  } catch (err: unknown) {
    const conflict = extractSampleBorrowConflict(err)
    if (conflict) {
      borrowConflict.value = conflict
    } else if (err instanceof ApiBizError) {
      errorMessage.value = `[${err.code}] ${err.message}`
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
  void router.push('/samples')
}

function statusTagType(status: string): 'success' | 'warning' | 'danger' | 'info' | 'primary' {
  return SAMPLE_STATUS_MAP[status]?.tagType ?? 'info'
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
      <div class="h5-header__title">企微扫码 · 样衣秒借秒还</div>
      <div class="h5-header__user">{{ authStore.user?.name || '员工' }}</div>
    </header>

    <main class="h5-main">
      <!-- 主扫码按钮（企微 JSSDK wx.scanQRCode） -->
      <section class="h5-card">
        <el-button
          type="primary"
          size="large"
          class="h5-scan-btn"
          :icon="Camera"
          :loading="scanning"
          data-testid="wecom-scan-btn"
          @click="handleWecomScan"
        >
          {{ wecomAvailable ? '企微扫一扫吊牌二维码' : '调用企微扫一扫（当前走下方输入兜底）' }}
        </el-button>

        <div class="h5-fallback-box">
          <div class="h5-fallback-label">
            {{
              wecomAvailable
                ? '或手动输入 / 粘贴样衣编码'
                : '非企微客户端兜底：输入样衣码或扫码枪直扫'
            }}
          </div>
          <div class="h5-input-row">
            <input
              v-model="manualInput"
              type="text"
              class="h5-input"
              placeholder="输入 SMP-202612-... 或吊牌二维码链接"
              data-testid="h5-manual-code-input"
              @keyup.enter="handleManualLookup"
            />
            <el-button
              type="primary"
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

      <!-- 40905 并发抢借红色阻断横幅 -->
      <div
        v-if="borrowConflict"
        class="h5-conflict-banner"
        role="alert"
        data-testid="h5-borrow-conflict-alert"
      >
        <div class="h5-conflict-banner__head">
          <el-icon><WarningFilled /></el-icon>
          <strong>并发抢借拦截 (40905)</strong>
        </div>
        <div class="h5-conflict-banner__body">
          该样衣已被 <strong>{{ borrowConflict.current_holder_name }}</strong> 借出（状态：{{
            formatSampleStatusLabel(borrowConflict.current_status)
          }}），预计归还：{{ borrowConflict.expected_return_at || '未指定' }}。
        </div>
      </div>

      <!-- 通用错误提示 -->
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
          <strong>
            已写入防篡改借还流水 #{{ lastSuccess.loan_log_id }} ·
            {{ formatSampleStatusLabel(lastSuccess.prev_status) }} →
            {{ formatSampleStatusLabel(lastSuccess.current_status) }}
          </strong>
        </div>
      </div>

      <!-- 扫描命中的样衣卡片与一键操作按钮 -->
      <section v-if="activeSample" class="h5-card" data-testid="h5-sample-card">
        <div class="h5-sample-head">
          <div>
            <div class="mono h5-sample-code">{{ activeSample.sample_code }}</div>
            <div class="h5-sample-name">{{ activeSample.temp_style_name }}</div>
          </div>
          <el-tag :type="statusTagType(activeSample.sample_status)">
            {{ formatSampleStatusLabel(activeSample.sample_status) }}
          </el-tag>
        </div>

        <div class="h5-sample-meta">
          <div>库位：<strong>{{ activeSample.storage_zone }}</strong></div>
          <div>当前持有人：<strong>{{ activeSample.current_holder_name || '在库可用' }}</strong></div>
          <div>预计归还：<strong>{{ activeSample.expected_return_at || '-' }}</strong></div>
        </div>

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
          <div class="h5-field-label">异常类型（仅登记异常时使用）</div>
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
          <div class="h5-field-label">核验 / 跟进备注（可选）</div>
          <input
            v-model="remark"
            type="text"
            class="h5-input"
            placeholder="例如：棚拍外借 / 完好归还 / 已联系清洗修复"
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
            type="success"
            size="large"
            :loading="submitting"
            data-testid="h5-return-btn"
            @click="handleQuickAction('RETURN_OK')"
          >
            完好归还
          </el-button>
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
            type="warning"
            plain
            size="large"
            :loading="submitting"
            data-testid="h5-follow-abnormal-btn"
            @click="handleQuickAction('FOLLOW_ABNORMAL')"
          >
            提交异常跟进
          </el-button>
        </div>

        <!-- 最近流转记录 -->
        <div v-if="activeSample.loan_logs.length > 0" class="h5-logs">
          <div class="h5-field-label">最近借还记录（不可篡改追加流水）</div>
          <div
            v-for="log in activeSample.loan_logs.slice(0, 5)"
            :key="log.id"
            class="h5-log-row"
          >
            <span>{{ log.action_type }} · {{ formatSampleStatusLabel(log.to_status) }}</span>
            <span class="mono">{{ log.created_at.slice(5, 16).replace('T', ' ') }}</span>
          </div>
        </div>
      </section>
    </main>
  </div>
</template>

<style scoped>
.h5-shell {
  min-height: 100vh;
  background-color: #f1f5f9;
  display: flex;
  flex-direction: column;
  align-items: center;
}

.h5-header {
  width: 100%;
  max-width: 520px;
  height: 52px;
  padding: 0 14px;
  background-color: #1d4ed8;
  color: #ffffff;
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: sticky;
  top: 0;
  z-index: 20;
}

.h5-back-btn {
  border: none;
  background: transparent;
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  cursor: pointer;
}

.h5-header__title {
  font-size: 15px;
  font-weight: 700;
}

.h5-header__user {
  font-size: 12px;
  opacity: 0.9;
}

.h5-main {
  width: 100%;
  max-width: 520px;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.h5-card {
  background-color: #ffffff;
  border-radius: 12px;
  border: 1px solid #e2e8f0;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.h5-scan-btn {
  width: 100%;
  font-weight: 700;
}

.h5-fallback-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-fallback-label,
.h5-field-label {
  font-size: 12px;
  color: #64748b;
  font-weight: 600;
}

.h5-input-row {
  display: flex;
  gap: 8px;
}

.h5-input {
  flex: 1;
  height: 36px;
  padding: 0 10px;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  font-size: 13px;
  width: 100%;
}

.h5-conflict-banner {
  padding: 12px 14px;
  border-radius: 10px;
  background-color: #fef2f2;
  border: 1px solid #fca5a5;
  color: #991b1b;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-conflict-banner__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}

.h5-conflict-banner__body {
  font-size: 13px;
  line-height: 1.5;
}

.h5-success-card {
  padding: 12px 14px;
  border-radius: 10px;
  background-color: #f0fdf4;
  border: 1px solid #86efac;
  color: #166534;
  font-size: 13px;
}

.h5-success-card__head {
  display: flex;
  align-items: center;
  gap: 6px;
}

.h5-sample-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}

.h5-sample-code {
  font-size: 15px;
  font-weight: 700;
  color: #0f172a;
}

.h5-sample-name {
  font-size: 13px;
  color: #475569;
  margin-top: 2px;
}

.h5-sample-meta {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  font-size: 12px;
  color: #475569;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.h5-field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-purpose-row {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(72px, 1fr));
  gap: 6px;
}

.h5-purpose-btn {
  border: 1px solid #cbd5e1;
  background-color: #f8fafc;
  color: #334155;
  border-radius: 8px;
  padding: 7px 6px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.h5-purpose-btn.is-active {
  background-color: #eff6ff;
  border-color: #2563eb;
  color: #1d4ed8;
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
  border-top: 1px solid #f1f5f9;
  padding-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.h5-log-row {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  color: #475569;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
</style>
