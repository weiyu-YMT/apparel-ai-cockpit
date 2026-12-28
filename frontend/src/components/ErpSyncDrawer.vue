<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Check, Download, Refresh, WarningFilled } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { ApiBizError } from '@/api/http'
import {
  downloadErpPackage,
  erpSyncAndCheck,
  triggerBrowserBlobDownload,
  type ErpSyncAndCheckResponse,
} from '@/api/products'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    spuCode?: string
    spuName?: string
    masterStatus?: string
    erpSpuCode?: string | null
    erpSyncStatus?: string
    promotionPaused?: boolean
    initialTab?: 'single' | 'patrol'
  }>(),
  {
    spuCode: '',
    spuName: '',
    masterStatus: 'DRAFT',
    erpSpuCode: null,
    erpSyncStatus: 'UNSYNCED',
    promotionPaused: false,
    initialTab: 'single',
  },
)

const emit = defineEmits<{
  'update:modelValue': [visible: boolean]
  synced: [result: ErpSyncAndCheckResponse]
}>()

const activeTab = ref<'single' | 'patrol'>(props.initialTab)
const targetSpuCode = ref<string>(props.spuCode)
const manualErpCode = ref<string>(props.erpSpuCode ?? '')
const patrolSpuCodesText = ref<string>('')

const loadingPreview = ref<boolean>(false)
const loadingPush = ref<boolean>(false)
const loadingReceipt = ref<boolean>(false)
const loadingPatrol = ref<boolean>(false)
const downloadingPkg = ref<boolean>(false)

const errorMsg = ref<string>('')
const singleResult = ref<ErpSyncAndCheckResponse | null>(null)
const patrolResult = ref<ErpSyncAndCheckResponse | null>(null)

const tabOptions: AjSegmentedOption[] = [
  { value: 'single', label: '单款 ERP 录入与回执' },
  { value: 'patrol', label: '已上架新款 ERP 巡检 (CHK-055)' },
]

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      activeTab.value = props.initialTab
      targetSpuCode.value = props.spuCode || ''
      manualErpCode.value = props.erpSpuCode || ''
      errorMsg.value = ''
    }
  },
)

watch(
  () => props.spuCode,
  (nextCode) => {
    targetSpuCode.value = nextCode || ''
  },
)

const isMasterActive = computed<boolean>(() => props.masterStatus === 'VALIDATED_ACTIVE')

const previewColumns = computed<SmartBizTableColumn[]>(() => {
  const rows = singleResult.value?.erp_draft_preview ?? []
  const first = rows[0]
  if (!first) {
    return []
  }
  const labelMap: Record<string, string> = {
    spu_code: '标准货号',
    spu_name: '款名',
    sku_code: 'SKU 编码',
    color_name: '颜色',
    size_code: '尺码',
    tag_orig_price: '吊牌原价',
    daily_sell_price: '日常售卖价',
    promo_floor_price: '大促底价',
    unit_cost_price: '采购成本价',
    exec_standard: '执行标准',
    safety_category: '安全类别',
  }
  return Object.keys(first).map((key) => ({
    prop: key,
    label: labelMap[key] ?? key,
    minWidth: 110,
  }))
})

async function handlePreviewDraft(): Promise<void> {
  if (!targetSpuCode.value.trim()) {
    errorMsg.value = '请填写待同步的标准货号 (SPU)'
    return
  }
  loadingPreview.value = true
  errorMsg.value = ''
  try {
    const res = await erpSyncAndCheck({
      mode: 'PUSH_SINGLE',
      spu_codes: [targetSpuCode.value.trim()],
      manual_confirm: false,
    })
    singleResult.value = res
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '生成 ERP 映射预览失败'
  } finally {
    loadingPreview.value = false
  }
}

async function handleConfirmPush(): Promise<void> {
  if (!targetSpuCode.value.trim()) {
    errorMsg.value = '请填写待同步的标准货号 (SPU)'
    return
  }
  loadingPush.value = true
  errorMsg.value = ''
  try {
    const res = await erpSyncAndCheck({
      mode: 'PUSH_SINGLE',
      spu_codes: [targetSpuCode.value.trim()],
      manual_confirm: true,
    })
    singleResult.value = res
    emit('synced', res)
    if (res.degraded_to_excel) {
      ElMessage.warning('ERP 开放接口超时，已自动降级生成标准 Excel 导入兜底包')
    } else if (res.erp_export_file_url) {
      ElMessage.success('已生成标准 ERP Excel 导入包，请下载导入 ERP 后回填编码')
    } else {
      ElMessage.success('ERP 同步成功')
    }
  } catch (err: unknown) {
    errorMsg.value = err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '推送 ERP 失败'
  } finally {
    loadingPush.value = false
  }
}

async function handleConfirmManualReceipt(): Promise<void> {
  const spu = targetSpuCode.value.trim()
  const erpCode = manualErpCode.value.trim()
  if (!spu || !erpCode) {
    errorMsg.value = '请同时填写标准货号 (SPU) 与 ERP 实际生成的商品编码'
    return
  }
  loadingReceipt.value = true
  errorMsg.value = ''
  try {
    const res = await erpSyncAndCheck({
      mode: 'CONFIRM_MANUAL_RECEIPT',
      spu_codes: [spu],
      manual_erp_receipts: { [spu]: erpCode },
    })
    singleResult.value = res
    emit('synced', res)
    ElMessage.success(`已确认回填 ERP 编码 ${erpCode}，状态已更新为 SYNCED`)
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '回填 ERP 编码失败'
  } finally {
    loadingReceipt.value = false
  }
}

async function handleRunBatchPatrol(): Promise<void> {
  loadingPatrol.value = true
  errorMsg.value = ''
  try {
    const spuCodes = patrolSpuCodesText.value
      .split(/[\s,，;；]+/)
      .map((s) => s.trim())
      .filter(Boolean)

    const res = await erpSyncAndCheck({
      mode: 'BATCH_PATROL',
      spu_codes: spuCodes,
    })
    patrolResult.value = res
    emit('synced', res)
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiBizError ? `[${err.code}] ${err.message}` : '执行 ERP 巡检失败'
  } finally {
    loadingPatrol.value = false
  }
}

async function handleDownloadFallbackPackage(): Promise<void> {
  const pkgTarget =
    singleResult.value?.erp_export_package_name || singleResult.value?.erp_export_file_url
  if (!pkgTarget) {
    return
  }
  downloadingPkg.value = true
  errorMsg.value = ''
  try {
    const file = await downloadErpPackage(pkgTarget)
    triggerBrowserBlobDownload(file.blob, file.filename)
    ElMessage.success(`已开始下载 ${file.filename}`)
  } catch (err: unknown) {
    errorMsg.value =
      err instanceof ApiBizError
        ? `[${err.code}] ${err.message}`
        : '下载 ERP 导入包失败，请检查权限或稍后重试'
  } finally {
    downloadingPkg.value = false
  }
}

function handleClose(): void {
  emit('update:modelValue', false)
}

defineExpose({
  activeTab,
  singleResult,
  patrolResult,
  handlePreviewDraft,
  handleConfirmPush,
  handleConfirmManualReceipt,
  handleRunBatchPatrol,
  handleDownloadFallbackPackage,
})
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    title="ERP 双通道同步与已上架进度巡检 (API-011)"
    size="720px"
    destroy-on-close
    data-testid="erp-sync-drawer"
    @close="handleClose"
  >
    <div class="erp-drawer">
      <el-alert
        v-if="errorMsg"
        type="error"
        show-icon
        :closable="false"
        :title="errorMsg"
        data-testid="erp-drawer-error"
      />

      <AjSegmented
        :model-value="activeTab"
        :options="tabOptions"
        tone="dark"
        aria-label="ERP 同步模式切换"
        @update:model-value="(val) => (activeTab = val as 'single' | 'patrol')"
      />

      <div v-if="activeTab === 'single'" class="erp-pane">
        <div class="erp-meta-card">
          <div class="erp-meta-row">
            <span class="erp-meta-label">目标货号</span>
            <el-input
              v-model="targetSpuCode"
              size="small"
              placeholder="请输入已生效 SPU 货号"
              style="width: 220px"
              data-testid="erp-spu-input"
            />
            <span v-if="spuName" class="erp-spu-name">{{ spuName }}</span>
          </div>
          <div class="erp-meta-badges">
            <StatusBadge
              :status="isMasterActive ? 'success' : 'warning'"
              :label="`主数据：${masterStatus}`"
            />
            <StatusBadge status="muted" :label="`ERP 状态：${erpSyncStatus}`" />
            <StatusBadge
              v-if="promotionPaused"
              status="danger"
              pulse
              label="已暂停推广/直播 · CHK-055"
              data-testid="erp-drawer-paused-badge"
            />
          </div>
        </div>

        <el-alert
          v-if="spuCode && !isMasterActive"
          type="warning"
          show-icon
          :closable="false"
          title="当前主数据尚未校验生效（VALIDATED_ACTIVE），推送 ERP 将触发 42212 拦截，请先完成 API-010 合规校验。"
        />

        <div class="erp-actions">
          <el-button
            size="small"
            plain
            :loading="loadingPreview"
            data-testid="erp-preview-btn"
            @click="handlePreviewDraft"
          >
            ① 生成 ERP 映射预览 (manual_confirm=false)
          </el-button>
          <el-button
            size="small"
            type="primary"
            :icon="Check"
            :loading="loadingPush"
            data-testid="erp-confirm-push-btn"
            @click="handleConfirmPush"
          >
            ② 人工确认并同步 ERP (manual_confirm=true)
          </el-button>
        </div>

        <!-- 映射预览表（复用 SmartBizTable 确保 RULE-036 成本脱敏） -->
        <div
          v-if="singleResult && singleResult.erp_draft_preview.length > 0"
          class="erp-section"
          data-testid="erp-draft-preview-section"
        >
          <div class="erp-section__title">
            ERP 自动填充映射预览（{{ singleResult.preview_only ? '仅预览未落库' : '已提交快照' }}）
          </div>
          <SmartBizTable
            :columns="previewColumns"
            :data="singleResult.erp_draft_preview"
            density="compact"
            :show-mask-notice="true"
          />
        </div>

        <!-- 50201 超时降级 / Excel 兜底导入包卡片 -->
        <div
          v-if="singleResult && (singleResult.degraded_to_excel || singleResult.erp_export_file_url)"
          class="fallback-box"
          :class="{ 'is-degraded': singleResult.degraded_to_excel }"
          data-testid="erp-excel-fallback-box"
        >
          <div class="fallback-box__head">
            <el-icon><WarningFilled /></el-icon>
            <strong>
              <template v-if="singleResult.degraded_to_excel">
                ERP 接口超时自动降级（错误码 {{ singleResult.fallback_error_code ?? 50201 }}）·
                已生成标准 Excel 兜底导入包
              </template>
              <template v-else>
                双通道 Excel 导入模式（{{ singleResult.adapter_mode }}）· 导入包已生成
              </template>
            </strong>
          </div>
          <p v-if="singleResult.fallback_reason" class="fallback-box__reason">
            降级原因：{{ singleResult.fallback_reason }}
          </p>
          <div class="fallback-box__meta">
            <span>
              导出文件：<code class="aj-mono">{{
                singleResult.erp_export_package_name || singleResult.erp_export_file_url
              }}</code>
            </span>
            <el-button
              size="small"
              type="primary"
              :icon="Download"
              :loading="downloadingPkg"
              data-testid="erp-download-fallback-btn"
              @click="handleDownloadFallbackPackage"
            >
              下载标准 ERP 导入包 (.xlsx)
            </el-button>
          </div>
        </div>

        <!-- 直连同步成功结果 -->
        <el-alert
          v-else-if="singleResult && !singleResult.preview_only && singleResult.synced_count > 0"
          type="success"
          show-icon
          :closable="false"
          data-testid="erp-sync-success-alert"
          :title="`ERP 同步成功：已同步 ${singleResult.synced_count} 款 (${singleResult.synced_spu_codes.join(', ')})`"
          :description="
            singleResult.unpaused_spu_codes.length > 0
              ? `已自动解除暂停推广标记：${singleResult.unpaused_spu_codes.join(', ')}`
              : undefined
          "
        />

        <!-- 手工导入回填 ERP 编码确认区 -->
        <div class="erp-section erp-receipt-box">
          <div class="erp-section__title">
            ③ 手工导入 ERP 后回填编码确认（CONFIRM_MANUAL_RECEIPT）
          </div>
          <div class="receipt-row">
            <el-input
              v-model="manualErpCode"
              size="small"
              placeholder="输入 ERP 系统内生成的商品编码（如 ERP-SPU-2026001）"
              data-testid="erp-manual-code-input"
            />
            <el-button
              size="small"
              plain
              :loading="loadingReceipt"
              data-testid="erp-manual-receipt-btn"
              @click="handleConfirmManualReceipt"
            >
              确认回填并同步解封
            </el-button>
          </div>
        </div>
      </div>

      <div v-else class="erp-pane">
        <div class="patrol-guide">
          巡检所有已上架在售款（或指定货号列表）：若未录 ERP 或货名/SKU/价格不一致，系统自动置
          <code class="aj-mono">promotion_paused=TRUE</code> 并派发 <strong>CHK-055</strong>
          工单；对齐后复巡自动解封。
        </div>

        <div class="patrol-controls">
          <el-input
            v-model="patrolSpuCodesText"
            size="small"
            placeholder="可选：输入指定货号（逗号或空格分隔），留空则巡检全部在售款"
            data-testid="erp-patrol-spu-input"
          />
          <el-button
            size="small"
            type="primary"
            :icon="Refresh"
            :loading="loadingPatrol"
            data-testid="erp-run-patrol-btn"
            @click="handleRunBatchPatrol"
          >
            立即执行 ERP 一致性巡检
          </el-button>
        </div>

        <div v-if="patrolResult" class="patrol-result" data-testid="erp-patrol-result">
          <div class="patrol-summary">
            <StatusBadge
              status="success"
              :label="`正常同步：${patrolResult.synced_count} 款`"
            />
            <StatusBadge
              status="info"
              :label="`自动解封：${patrolResult.unpaused_spu_codes.length} 款`"
            />
            <StatusBadge
              :status="patrolResult.diff_abnormal_spus.length > 0 ? 'danger' : 'muted'"
              :label="`差异/未录异常：${patrolResult.diff_abnormal_spus.length} 款`"
            />
          </div>

          <div v-if="patrolResult.diff_abnormal_spus.length > 0" class="abnormal-list">
            <div
              v-for="item in patrolResult.diff_abnormal_spus"
              :key="item.spu_code"
              class="abnormal-card"
              :data-testid="`patrol-abnormal-${item.spu_code}`"
            >
              <div class="abnormal-card__head">
                <span class="aj-num abnormal-card__spu">{{ item.spu_code }}</span>
                <div class="abnormal-card__tags">
                  <StatusBadge
                    v-if="item.promotion_paused"
                    status="danger"
                    pulse
                    label="已暂停推广/直播"
                  />
                  <StatusBadge status="info" :label="`CHK-055 · ${item.ticket_no}`" />
                </div>
              </div>
              <div class="abnormal-card__reason">{{ item.diff_reason }}</div>
            </div>
          </div>
          <el-alert
            v-else
            type="success"
            show-icon
            :closable="false"
            title="巡检通过：全部在售新款 ERP 录入与价格均保持一致。"
          />
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.erp-drawer {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.erp-pane {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.erp-meta-card {
  padding: 14px 16px;
  border-radius: 12px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.erp-meta-row {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
  flex-wrap: wrap;
}

.erp-meta-label {
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.erp-spu-name {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.erp-meta-badges {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.erp-actions {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

.erp-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.erp-receipt-box {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
}

.erp-section__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.fallback-box {
  padding: 14px 16px;
  border-radius: 12px;
  background-color: var(--aj-cobalt-tint, #e8eeff);
  border: 1px solid rgba(45, 91, 255, 0.25);
  color: var(--aj-cobalt-ink, #1f45d6);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fallback-box.is-degraded {
  background-color: var(--aj-sun-tint, #fff6db);
  border-color: rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
}

.fallback-box__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.fallback-box__reason {
  margin: 0;
  font-size: 12px;
}

.fallback-box__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
}

.fallback-box__meta code {
  padding: 2px 6px;
  border-radius: var(--aj-r-sm, 6px);
  background-color: rgba(255, 255, 255, 0.78);
}

.receipt-row,
.patrol-controls {
  display: flex;
  gap: 8px;
  align-items: center;
}

.patrol-guide {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 13px;
  line-height: 1.55;
}

.patrol-result {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.patrol-summary {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.abnormal-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.abnormal-card {
  padding: 12px 14px;
  border-radius: 12px;
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.28);
}

.abnormal-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}

.abnormal-card__spu {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.abnormal-card__tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.abnormal-card__reason {
  font-size: 12px;
  color: var(--aj-risk-high-ink, #b42318);
  line-height: 1.55;
}
</style>
