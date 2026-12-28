<script setup lang="ts">
import { computed, ref } from 'vue'
import { Check, MagicStick, WarningFilled } from '@element-plus/icons-vue'
import { ApiBizError } from '@/api/http'
import {
  complianceValidateSpu,
  type ComplianceValidateResponse,
  type OriginType,
  type SafetyCategory,
  type SkinContactType,
} from '@/api/products'
import StatusBadge from '@/components/StatusBadge.vue'
import {
  ACTIVE_EXEC_STANDARDS,
  evaluateStandardClientHints,
  type FabricPartComposition,
} from '@/utils/apparelStandards'

const props = withDefaults(
  defineProps<{
    spuCode: string
    execStandard: string
    safetyCategory: SafetyCategory
    skinContactType: SkinContactType
    originType: OriginType
    qcReportUrl: string
    customsDeclUrl: string
    hangtagImgUrl: string
    standardTitle: string
    fabricComposition: FabricPartComposition[]
    version?: number | null
    readonly?: boolean
    canRunCompliance?: boolean
  }>(),
  {
    version: null,
    readonly: false,
    canRunCompliance: true,
  },
)

const emit = defineEmits<{
  'update:execStandard': [val: string]
  'update:safetyCategory': [val: SafetyCategory]
  'update:qcReportUrl': [val: string]
  'update:customsDeclUrl': [val: string]
  'update:hangtagImgUrl': [val: string]
  'apply-title-suggestion': [suggestedTitle: string]
  validated: [result: ComplianceValidateResponse]
}>()

const hangtagOcrText = ref<string>('')
const validating = ref<boolean>(false)
const lastResult = ref<ComplianceValidateResponse | null>(null)
const serverError = ref<string>('')
const serverViolations = ref<string[]>([])
const checkedManualItems = ref<Record<number, boolean>>({})

const activeStandardOptions = computed(() =>
  Object.entries(ACTIVE_EXEC_STANDARDS).map(([code, desc]) => ({
    code,
    label: `${code} · ${desc}`,
  })),
)

const clientHints = computed(() =>
  evaluateStandardClientHints({
    execStandard: props.execStandard,
    safetyCategory: props.safetyCategory,
    skinContactType: props.skinContactType,
    originType: props.originType,
    customsDeclUrl: props.customsDeclUrl,
  }),
)

const enteredCompositionSummary = computed<string>(() => {
  if (!props.fabricComposition.length) {
    return '尚未录入部位成分'
  }
  return props.fabricComposition
    .map((part) => {
      const fibersText = part.fibers
        .map((f) => `${f.name || '未填'}${f.pct !== '' && f.pct !== undefined ? `${f.pct}%` : ''}`)
        .join(' ')
      return `${part.part || '未命名部位'}：${fibersText}`
    })
    .join('；')
})

const allManualChecklistConfirmed = computed<boolean>(() => {
  const list = lastResult.value?.manual_checklist ?? []
  if (list.length === 0) {
    return true
  }
  return list.every((_item, idx) => Boolean(checkedManualItems.value[idx]))
})

function extractViolationsFromError(err: ApiBizError): string[] {
  if (!err.data || typeof err.data !== 'object') {
    return []
  }
  const raw = (err.data as Record<string, unknown>).violations
  if (Array.isArray(raw)) {
    return raw.map((item) => String(item))
  }
  return []
}

async function handleRunCompliance(): Promise<void> {
  if (!props.spuCode.trim()) {
    serverError.value = '请先在第一步保存商品货号 (SPU) 后再执行 AI 预检合规校验'
    return
  }

  validating.value = true
  serverError.value = ''
  serverViolations.value = []

  try {
    const result = await complianceValidateSpu(props.spuCode.trim(), {
      exec_standard: props.execStandard,
      safety_category: props.safetyCategory,
      qc_report_url: props.qcReportUrl.trim() || null,
      customs_decl_url: props.customsDeclUrl.trim() || null,
      hangtag_img_url: props.hangtagImgUrl.trim() || null,
      hangtag_ocr_text: hangtagOcrText.value.trim() || null,
      standard_title: props.standardTitle,
      fabric_composition_json: props.fabricComposition,
      manual_confirm: true,
      version: props.version ?? undefined,
    })
    lastResult.value = result
    checkedManualItems.value = {}
    emit('validated', result)
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      serverError.value = `[${err.code}] ${err.message}`
      serverViolations.value = extractViolationsFromError(err)
      // 完整提取后端 42210/42209 错误载荷中的 OCR 差异、未核实材质词、违禁词与推荐标题
      if (err.data && typeof err.data === 'object') {
        const errData = err.data as Record<string, unknown>
        const forbiddenRaw = Array.isArray(errData.forbidden_words_hit)
          ? errData.forbidden_words_hit.map(String)
          : []
        const unverifiedRaw = Array.isArray(errData.unverified_material_words)
          ? errData.unverified_material_words.map(String)
          : []
        const combinedForbidden = Array.from(new Set([...forbiddenRaw, ...unverifiedRaw]))
        const ocrDiffs = Array.isArray(errData.ocr_diff_warnings)
          ? errData.ocr_diff_warnings.map(String)
          : []
        const suggestion =
          typeof errData.normalized_title_suggestion === 'string'
            ? errData.normalized_title_suggestion
            : ''
        if (ocrDiffs.length > 0 || combinedForbidden.length > 0 || suggestion) {
          lastResult.value = {
            spu_code: props.spuCode,
            master_status: 'DRAFT',
            std_check_status:
              errData.std_check_status === 'FAIL' || err.code === 42209 ? 'FAIL' : 'PASS',
            comp_check_status: 'FAIL',
            degraded_to_manual: false,
            degraded_reason: null,
            manual_checklist: [],
            ocr_diff_warnings: ocrDiffs,
            forbidden_words_hit: combinedForbidden,
            normalized_title_suggestion: suggestion,
            downstream_recheck_triggered: false,
            affected_listing_count: 0,
            new_version: props.version ?? 1,
            version: props.version ?? 1,
            audit_log_id: 0,
          }
        }
      }
    } else if (err instanceof Error) {
      serverError.value = err.message
    } else {
      serverError.value = 'AI 预检合规校验请求异常'
    }
  } finally {
    validating.value = false
  }
}

function handleApplySuggestedTitle(): void {
  const suggestion = lastResult.value?.normalized_title_suggestion?.trim()
  if (suggestion) {
    emit('apply-title-suggestion', suggestion)
  }
}

function setValidationResultForTest(result: ComplianceValidateResponse): void {
  lastResult.value = result
  checkedManualItems.value = {}
}

defineExpose({
  lastResult,
  clientHints,
  allManualChecklistConfirmed,
  setValidationResultForTest,
  handleRunCompliance,
})
</script>

<template>
  <div class="compliance-panel" data-testid="compliance-ocr-panel">
    <div class="compliance-panel__section">
      <div class="compliance-panel__section-head">
        <span class="compliance-panel__section-title">执行标准与 GB 18401 安全类别（REQ-010）</span>
      </div>

      <el-row :gutter="12">
        <el-col :xs="24" :sm="14">
          <div class="field-item">
            <label class="field-label">服装执行标准号</label>
            <el-select
              :model-value="execStandard"
              :disabled="readonly"
              filterable
              allow-create
              default-first-option
              size="small"
              placeholder="选择现行国标/行标或手工输入（如 GB/T 2665-2017）"
              style="width: 100%"
              data-testid="exec-standard-select"
              @update:model-value="(val: string) => emit('update:execStandard', val)"
            >
              <el-option
                v-for="opt in activeStandardOptions"
                :key="opt.code"
                :label="opt.label"
                :value="opt.code"
              />
            </el-select>
          </div>
        </el-col>

        <el-col :xs="24" :sm="10">
          <div class="field-item">
            <label class="field-label">GB 18401 安全技术类别</label>
            <el-radio-group
              :model-value="safetyCategory"
              :disabled="readonly"
              size="small"
              data-testid="safety-category-group"
              @update:model-value="
                (val: string | number | boolean | undefined) =>
                  emit('update:safetyCategory', String(val) as SafetyCategory)
              "
            >
              <el-radio-button value="A">A类（婴幼儿）</el-radio-button>
              <el-radio-button value="B">B类（直接接触皮肤）</el-radio-button>
              <el-radio-button value="C">C类（非直接接触）</el-radio-button>
            </el-radio-group>
          </div>
        </el-col>
      </el-row>

      <!-- 客户端前置合规提示 -->
      <el-alert
        v-if="clientHints.isDeprecated"
        type="error"
        show-icon
        :closable="false"
        data-testid="deprecated-standard-alert"
        :title="`执行标准 ${execStandard} 已废止，请替换为现行标准 ${clientHints.recommendedReplacement}`"
      >
        <template #default>
          <el-button
            v-if="!readonly && clientHints.recommendedReplacement"
            size="small"
            type="danger"
            plain
            data-testid="replace-deprecated-std-btn"
            @click="emit('update:execStandard', clientHints.recommendedReplacement)"
          >
            一键替换为 {{ clientHints.recommendedReplacement }}
          </el-button>
        </template>
      </el-alert>

      <el-alert
        v-if="clientHints.safetyViolation"
        type="error"
        show-icon
        :closable="false"
        data-testid="safety-class-alert"
        :title="clientHints.safetyViolation"
      />

      <el-row :gutter="12">
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">质检报告链接 (qc_report_url)</label>
            <el-input
              :model-value="qcReportUrl"
              :disabled="readonly"
              size="small"
              placeholder="可选：质检报告 OSS 链接"
              @update:model-value="(val: string) => emit('update:qcReportUrl', val)"
            />
          </div>
        </el-col>

        <el-col v-if="originType === 'IMPORTED'" :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label is-required">进口报关单附件链接 (customs_decl_url)</label>
            <el-input
              :model-value="customsDeclUrl"
              :disabled="readonly"
              size="small"
              placeholder="进口商品必填：报关单 OSS 链接"
              data-testid="customs-decl-input"
              @update:model-value="(val: string) => emit('update:customsDeclUrl', val)"
            />
          </div>
        </el-col>
      </el-row>

      <el-alert
        v-if="clientHints.customsRequiredViolation"
        type="warning"
        show-icon
        :closable="false"
        data-testid="customs-required-alert"
        :title="clientHints.customsRequiredViolation"
      />
    </div>

    <div class="compliance-panel__section">
      <div class="compliance-panel__section-head">
        <span class="compliance-panel__section-title">AI 预检 · 实拍吊牌 OCR 比对与防打假校验（REQ-011）</span>
        <StatusBadge status="violet" label="AI 预检 · 支持人工复核" />
      </div>

      <el-row :gutter="12">
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">吊牌 / 水洗唛实拍图 URL</label>
            <el-input
              :model-value="hangtagImgUrl"
              :disabled="readonly"
              size="small"
              placeholder="输入 OSS 吊牌原图地址，触发 10 秒超时保护 OCR 核对"
              data-testid="hangtag-img-input"
              @update:model-value="(val: string) => emit('update:hangtagImgUrl', val)"
            />
          </div>
        </el-col>
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">已录入洗唛成分实时摘要</label>
            <div class="summary-preview aj-num">{{ enteredCompositionSummary }}</div>
          </div>
        </el-col>
      </el-row>

      <div class="field-item">
        <label class="field-label">吊牌 OCR 提取原文（可选，便于联调与人工抽检复核）</label>
        <el-input
          v-model="hangtagOcrText"
          :disabled="readonly"
          type="textarea"
          :rows="2"
          size="small"
          placeholder="例如：面料：绵羊毛85% 桑蚕丝15% | 里料：聚酯纤维100%"
          data-testid="hangtag-ocr-textarea"
        />
      </div>

      <div v-if="!readonly && canRunCompliance" class="compliance-panel__run-bar">
        <el-button
          type="primary"
          size="small"
          :icon="MagicStick"
          :loading="validating"
          :disabled="!spuCode.trim()"
          data-testid="run-compliance-btn"
          @click="handleRunCompliance"
        >
          {{ validating ? 'AI 预检与吊牌 OCR 校验中...' : '执行 AI 预检 · 吊牌 OCR 与防打假校验 (API-010)' }}
        </el-button>
        <span class="compliance-panel__hint">
          10 秒算力熔断保护：OCR 超时自动切换至人工复核清单，不阻塞上新排期
        </span>
      </div>
    </div>

    <!-- 服务端拦截错误 -->
    <el-alert
      v-if="serverError"
      type="error"
      show-icon
      :closable="false"
      :title="serverError"
      data-testid="compliance-server-error"
    >
      <template v-if="serverViolations.length > 0" #default>
        <ul class="violation-list">
          <li v-for="(item, idx) in serverViolations" :key="idx">{{ item }}</li>
        </ul>
      </template>
    </el-alert>

    <!-- 校验结果展示区 -->
    <div v-if="lastResult" class="result-box" data-testid="compliance-result-box">
      <div class="result-box__status-row">
        <StatusBadge
          :status="lastResult.std_check_status === 'PASS' ? 'success' : 'danger'"
          :label="`执行标准/安全类别：${lastResult.std_check_status}`"
        />
        <StatusBadge
          :status="lastResult.comp_check_status === 'PASS' ? 'success' : 'danger'"
          :label="`洗唛成分/标题防打假：${lastResult.comp_check_status}`"
        />
        <StatusBadge
          :status="lastResult.master_status === 'VALIDATED_ACTIVE' ? 'success' : 'muted'"
          :label="`主数据状态：${lastResult.master_status}`"
        />
        <StatusBadge
          v-if="lastResult.downstream_recheck_triggered"
          status="warning"
          :label="`已触发 ${lastResult.affected_listing_count} 条下游在售草稿复检`"
        />
      </div>

      <!-- 10秒熔断降级人工自检清单 -->
      <div
        v-if="lastResult.degraded_to_manual"
        class="degraded-box"
        data-testid="degraded-manual-checklist"
      >
        <div class="degraded-box__head">
          <el-icon><WarningFilled /></el-icon>
          <strong>
            AI 预检吊牌 OCR 超时降级人工核对模式（{{
              lastResult.degraded_reason || 'OCR 引擎 >10s 熔断'
            }}）
          </strong>
        </div>
        <p class="degraded-box__desc">
          已无缝切换为人工复核清单，请逐项人工核对吊牌原图后勾选确认：
        </p>
        <div class="checklist-items">
          <label
            v-for="(item, idx) in lastResult.manual_checklist"
            :key="idx"
            class="checklist-item"
          >
            <input
              v-model="checkedManualItems[idx]"
              type="checkbox"
              :data-testid="`manual-check-item-${idx}`"
            />
            <span>{{ item }}</span>
          </label>
        </div>
        <div class="degraded-box__foot">
          <StatusBadge
            :status="allManualChecklistConfirmed ? 'success' : 'warning'"
            :label="
              allManualChecklistConfirmed ? '人工核对清单已全部勾选' : '请完成全部人工核对项勾选'
            "
            data-testid="manual-checklist-status"
          />
        </div>
      </div>

      <!-- OCR 逐部位比对差异警告 -->
      <div
        v-if="lastResult.ocr_diff_warnings.length > 0"
        class="diff-warning-box"
        data-testid="ocr-diff-warnings"
      >
        <div class="diff-warning-box__title">AI 预检 · 吊牌 OCR 与录入成分比对差异提示</div>
        <div class="diff-side-by-side">
          <div class="diff-col">
            <div class="diff-col__head">吊牌 OCR 识别预警明细</div>
            <ul class="diff-list">
              <li v-for="(warn, idx) in lastResult.ocr_diff_warnings" :key="idx">{{ warn }}</li>
            </ul>
          </div>
          <div class="diff-col">
            <div class="diff-col__head">当前系统录入成分摘要</div>
            <div class="diff-col__text aj-num">{{ enteredCompositionSummary }}</div>
          </div>
        </div>
      </div>

      <!-- 标题违禁词与合规推荐标题一键采纳 -->
      <div
        v-if="lastResult.forbidden_words_hit.length > 0 || lastResult.normalized_title_suggestion"
        class="title-suggestion-box"
        data-testid="title-suggestion-box"
      >
        <div v-if="lastResult.forbidden_words_hit.length > 0" class="forbidden-row">
          <span class="forbidden-label">命中极限词 / 受控材质词：</span>
          <span
            v-for="word in lastResult.forbidden_words_hit"
            :key="word"
            class="aj-pill aj-pill--danger"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            {{ word }}
          </span>
        </div>

        <div v-if="lastResult.normalized_title_suggestion" class="suggestion-row">
          <div class="suggestion-text">
            <span class="suggestion-label">AI 预检合规推荐标题：</span>
            <strong data-testid="normalized-title-text">
              {{ lastResult.normalized_title_suggestion }}
            </strong>
          </div>
          <el-button
            v-if="!readonly"
            size="small"
            plain
            :icon="Check"
            data-testid="apply-title-suggestion-btn"
            @click="handleApplySuggestedTitle"
          >
            一键采纳推荐标题
          </el-button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.compliance-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.compliance-panel__section {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.compliance-panel__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.compliance-panel__section-title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.field-item {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.field-label {
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.field-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.summary-preview {
  min-height: 30px;
  padding: 6px 10px;
  border-radius: var(--aj-r-sm, 6px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  font-size: 12px;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.5;
}

.compliance-panel__run-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.compliance-panel__hint {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.violation-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.6;
}

.result-box {
  padding: 14px 16px;
  border-radius: 12px;
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-box__status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.degraded-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.degraded-box__head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.degraded-box__desc {
  margin: 0;
  font-size: 12px;
}

.checklist-items {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.checklist-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
  cursor: pointer;
}

.diff-warning-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.28);
}

.diff-warning-box__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
  margin-bottom: 8px;
}

.diff-side-by-side {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 10px;
}

.diff-col {
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid rgba(229, 72, 77, 0.2);
  border-radius: var(--aj-r-sm, 6px);
  padding: 10px 12px;
}

.diff-col__head {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-ink-2, #5f5a53);
  margin-bottom: 4px;
}

.diff-list {
  margin: 0;
  padding-left: 16px;
  font-size: 12px;
  color: var(--aj-risk-high-ink, #b42318);
  line-height: 1.55;
}

.diff-col__text {
  font-size: 12px;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.55;
}

.title-suggestion-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.forbidden-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.forbidden-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
}

.suggestion-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.suggestion-text {
  font-size: 13px;
  color: var(--aj-ink, #1f1f1f);
}

.suggestion-label {
  color: var(--aj-emerald-ink, #00785b);
  font-weight: 500;
}
</style>
