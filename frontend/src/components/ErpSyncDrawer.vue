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
  { value: 'single', label: '单款同步与回执' },
  { value: 'patrol', label: '在售款一致性巡检' },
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

function formatMasterStatusLabel(status: string): string {
  if (status === 'VALIDATED_ACTIVE') {
    return '已生效'
  }
  if (status === 'DRAFT') {
    return '待核验'
  }
  return '已归档'
}

function formatErpStatusLabel(status: string): string {
  switch (status) {
    case 'SYNCED':
      return '已同步'
    case 'PENDING_CONFIRM':
      return '待确认回执'
    case 'DIFF_ABNORMAL':
      return '差异异常'
    default:
      return '未同步'
  }
}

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
    minWidth: 112,
    sensitiveCost: key === 'unit_cost_price',
  }))
})

async function handlePreviewDraft(): Promise<void> {
  if (!targetSpuCode.value.trim()) {
    errorMsg.value = '请填写待同步的标准货号'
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
    errorMsg.value = err instanceof ApiBizError ? err.message : '生成 ERP 映射预览失败'
  } finally {
    loadingPreview.value = false
  }
}

async function handleConfirmPush(): Promise<void> {
  if (!targetSpuCode.value.trim()) {
    errorMsg.value = '请填写待同步的标准货号'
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
    errorMsg.value = err instanceof ApiBizError ? err.message : '推送 ERP 失败'
  } finally {
    loadingPush.value = false
  }
}

async function handleConfirmManualReceipt(): Promise<void> {
  const spu = targetSpuCode.value.trim()
  const erpCode = manualErpCode.value.trim()
  if (!spu || !erpCode) {
    errorMsg.value = '请同时填写标准货号与 ERP 实际生成的商品编码'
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
    ElMessage.success(`已确认回填 ERP 编码 ${erpCode}，同步状态已更新`)
  } catch (err: unknown) {
    errorMsg.value = err instanceof ApiBizError ? err.message : '回填 ERP 编码失败'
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
    errorMsg.value = err instanceof ApiBizError ? err.message : '执行 ERP 巡检失败'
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
      err instanceof ApiBizError ? err.message : '下载 ERP 导入包失败，请检查权限或稍后重试'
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
    title="ERP 双通道同步与一致性巡检"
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
              placeholder="请输入已生效商品货号"
              style="width: 240px"
              data-testid="erp-spu-input"
            />
            <span v-if="spuName" class="erp-spu-name">{{ spuName }}</span>
          </div>
          <div class="erp-meta-badges">
            <StatusBadge
              :status="isMasterActive ? 'success' : 'warning'"
              :label="`主档：${formatMasterStatusLabel(masterStatus)}`"
            />
            <StatusBadge status="muted" :label="`ERP：${formatErpStatusLabel(erpSyncStatus)}`" />
            <StatusBadge
              v-if="promotionPaused"
              status="danger"
              pulse
              label="已暂停推广"
              data-testid="erp-drawer-paused-badge"
            />
          </div>
        </div>

        <el-alert
          v-if="spuCode && !isMasterActive"
          type="warning"
          show-icon
          :closable="false"
          title="当前商品主档尚未完成合规核验生效，请先完成洗唛与执行标准核验后再同步至 ERP。"
        />

        <div class="erp-actions">
          <el-button
            plain
            :loading="loadingPreview"
            data-testid="erp-preview-btn"
            @click="handlePreviewDraft"
          >
            ① 生成映射预览
          </el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="loadingPush"
            data-testid="erp-confirm-push-btn"
            @click="handleConfirmPush"
          >
            ② 确认同步至 ERP
          </el-button>
        </div>

        <div
          v-if="singleResult && singleResult.erp_draft_preview.length > 0"
          class="erp-section"
          data-testid="erp-draft-preview-section"
        >
          <div class="erp-section__title">
            ERP 映射预览（{{ singleResult.preview_only ? '仅预览未提交' : '已提交快照' }}）
          </div>
          <SmartBizTable
            :columns="previewColumns"
            :data="singleResult.erp_draft_preview"
            :show-mask-notice="true"
          />
        </div>

        <div
          v-if="singleResult && (singleResult.degraded_to_excel || singleResult.erp_export_file_url)"
          class="fallback-box"
          :class="{ 'is-degraded': singleResult.degraded_to_excel }"
          data-testid="erp-excel-fallback-box"
        >
          <div class="fallback-box__head">
            <el-icon><WarningFilled /></el-icon>
            <span class="fallback-box__title">
              <template v-if="singleResult.degraded_to_excel">
                ERP 接口超时自动降级（{{ singleResult.fallback_error_code ?? 50201 }}）· 已生成标准
                Excel 兜底导入包
              </template>
              <template v-else> 双通道 Excel 导入包已生成 </template>
            </span>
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

        <div class="erp-section erp-receipt-box">
          <div class="erp-section__title">③ 手工导入后回填 ERP 编码确认</div>
          <div class="receipt-row">
            <el-input
              v-model="manualErpCode"
              placeholder="输入 ERP 系统内生成的商品编码（如 ERP-SPU-2026001）"
              data-testid="erp-manual-code-input"
            />
            <el-button
              plain
              :loading="loadingReceipt"
              data-testid="erp-manual-receipt-btn"
              @click="handleConfirmManualReceipt"
            >
              确认回填并解封
            </el-button>
          </div>
        </div>
      </div>

      <div v-else class="erp-pane">
        <div class="patrol-guide">
          巡检所有已上架在售款式（或指定货号列表）：若未录 ERP 或款名、规格、售价不一致，系统将自动暂停推广排期并生成督办单，核对一致后复巡自动解封。
        </div>

        <div class="patrol-controls">
          <el-input
            v-model="patrolSpuCodesText"
            placeholder="可选：输入指定货号（逗号或空格分隔），留空则巡检全部在售款"
            data-testid="erp-patrol-spu-input"
          />
          <el-button
            type="primary"
            :icon="Refresh"
            :loading="loadingPatrol"
            data-testid="erp-run-patrol-btn"
            @click="handleRunBatchPatrol"
          >
            立即执行一致性巡检
          </el-button>
        </div>

        <div v-if="patrolResult" class="patrol-result" data-testid="erp-patrol-result">
          <div class="patrol-summary">
            <StatusBadge status="success" :label="`正常同步：${patrolResult.synced_count} 款`" />
            <StatusBadge
              status="info"
              :label="`自动解封：${patrolResult.unpaused_spu_codes.length} 款`"
            />
            <StatusBadge
              :status="patrolResult.diff_abnormal_spus.length > 0 ? 'danger' : 'muted'"
              :label="`差异异常：${patrolResult.diff_abnormal_spus.length} 款`"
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
            title="巡检通过：全部在售新款 ERP 录入与售价均保持一致。"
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
  gap: 18px;
}

.erp-pane {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.erp-meta-card {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.erp-meta-row {
  display: flex;
  align-items: center;
  gap: 12px;
  font-size: var(--aj-fs-body, 14px);
  flex-wrap: wrap;
}

.erp-meta-label {
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.erp-spu-name {
  font-weight: 500;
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
  gap: 12px;
  flex-wrap: wrap;
}

.erp-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.erp-receipt-box {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
}

.erp-section__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.fallback-box {
  padding: 16px 20px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-cobalt-tint, #e8eeff);
  border: 1px solid rgba(45, 91, 255, 0.25);
  color: var(--aj-cobalt-ink, #1f45d6);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.fallback-box.is-degraded {
  background-color: var(--aj-sun-tint, #fff6db);
  border-color: rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
}

.fallback-box__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
}

.fallback-box__title {
  font-weight: 500;
}

.fallback-box__reason {
  margin: 0;
  font-size: var(--aj-fs-caption, 12px);
}

.fallback-box__meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: var(--aj-fs-caption, 12px);
}

.fallback-box__meta code {
  padding: 2px 8px;
  border-radius: var(--aj-r-sm, 6px);
  background-color: rgba(255, 255, 255, 0.78);
}

.receipt-row,
.patrol-controls {
  display: flex;
  gap: 10px;
  align-items: center;
}

.patrol-guide {
  padding: 14px 16px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
  font-size: var(--aj-fs-body, 14px);
  line-height: 1.6;
}

.patrol-result {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.patrol-summary {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.abnormal-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.abnormal-card {
  padding: 14px 16px;
  border-radius: var(--aj-r-lg, 16px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.28);
}

.abnormal-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
  flex-wrap: wrap;
}

.abnormal-card__spu {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.abnormal-card__tags {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.abnormal-card__reason {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-risk-high-ink, #b42318);
  line-height: 1.6;
}
</style>
