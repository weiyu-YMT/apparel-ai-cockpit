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
  normalizeFabricParts,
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
  const parts = normalizeFabricParts(props.fabricComposition)
  if (!parts.length) {
    return '尚未录入部位成分'
  }
  return parts
    .map((part) => {
      const fibers = Array.isArray(part.fibers) ? part.fibers : []
      const fibersText = fibers
        .map((f) => `${f.name || '未填'}${f.pct !== '' && f.pct !== undefined ? `${f.pct}%` : ''}`)
        .join(' ')
      return `${part.part || '未命名部位'}：${fibersText || '待录入'}`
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
    serverError.value = '请先在基础尺码页保存商品货号后再执行吊牌识别核验'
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
      serverError.value = err.message
      serverViolations.value = extractViolationsFromError(err)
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
      serverError.value = '吊牌识别与合规校验请求异常'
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
        <span class="compliance-panel__section-title">执行标准与安全技术类别</span>
      </div>

      <el-row :gutter="16">
        <el-col :xs="24" :sm="13">
          <div class="field-item">
            <label class="field-label">服装执行标准号</label>
            <el-select
              :model-value="execStandard"
              :disabled="readonly"
              filterable
              allow-create
              default-first-option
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

        <el-col :xs="24" :sm="11">
          <div class="field-item">
            <label class="field-label">GB 18401 安全技术类别</label>
            <el-radio-group
              :model-value="safetyCategory"
              :disabled="readonly"
              data-testid="safety-category-group"
              @update:model-value="
                (val: string | number | boolean | undefined) =>
                  emit('update:safetyCategory', String(val) as SafetyCategory)
              "
            >
              <el-radio-button value="A">A类 婴幼儿</el-radio-button>
              <el-radio-button value="B">B类 直接接触</el-radio-button>
              <el-radio-button value="C">C类 非直接接触</el-radio-button>
            </el-radio-group>
          </div>
        </el-col>
      </el-row>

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

      <el-row :gutter="16">
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">质检报告附件链接</label>
            <el-input
              :model-value="qcReportUrl"
              :disabled="readonly"
              placeholder="可选：质检报告文件链接"
              @update:model-value="(val: string) => emit('update:qcReportUrl', val)"
            />
          </div>
        </el-col>

        <el-col v-if="originType === 'IMPORTED'" :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label is-required">进口报关单附件链接</label>
            <el-input
              :model-value="customsDeclUrl"
              :disabled="readonly"
              placeholder="进口商品必填：报关单文件链接"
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
        <span class="compliance-panel__section-title">实拍吊牌识别与防打假比对</span>
        <StatusBadge status="violet" label="智能预检 · 支持人工复核" />
      </div>

      <el-row :gutter="16">
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">吊牌 / 水洗唛实拍图链接</label>
            <el-input
              :model-value="hangtagImgUrl"
              :disabled="readonly"
              placeholder="输入吊牌实拍图地址，自动核对成分与材质词"
              data-testid="hangtag-img-input"
              @update:model-value="(val: string) => emit('update:hangtagImgUrl', val)"
            />
          </div>
        </el-col>
        <el-col :xs="24" :sm="12">
          <div class="field-item">
            <label class="field-label">当前录入洗唛成分摘要</label>
            <div class="summary-preview aj-num">{{ enteredCompositionSummary }}</div>
          </div>
        </el-col>
      </el-row>

      <div class="field-item">
        <label class="field-label">吊牌文字识别原文（可选，供人工核对）</label>
        <el-input
          v-model="hangtagOcrText"
          :disabled="readonly"
          type="textarea"
          :rows="2"
          placeholder="例如：面料：绵羊毛85% 桑蚕丝15% | 里料：聚酯纤维100%"
          data-testid="hangtag-ocr-textarea"
        />
      </div>

      <div v-if="!readonly && canRunCompliance" class="compliance-panel__run-bar">
        <el-button
          type="primary"
          :icon="MagicStick"
          :loading="validating"
          :disabled="!spuCode.trim()"
          data-testid="run-compliance-btn"
          @click="handleRunCompliance"
        >
          {{ validating ? '吊牌识别与合规核验中...' : '执行吊牌识别与合规核验' }}
        </el-button>
        <span class="compliance-panel__hint">
          识别超时 10 秒将自动切换至人工核对清单，不阻塞上新排期
        </span>
      </div>
    </div>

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

    <div v-if="lastResult" class="result-box" data-testid="compliance-result-box">
      <div class="result-box__status-row">
        <StatusBadge
          :status="lastResult.std_check_status === 'PASS' ? 'success' : 'danger'"
          :label="`执行标准：${lastResult.std_check_status === 'PASS' ? '核验通过' : '待修正'}`"
        />
        <StatusBadge
          :status="lastResult.comp_check_status === 'PASS' ? 'success' : 'danger'"
          :label="`吊牌识别与标题：${lastResult.comp_check_status === 'PASS' ? '一致通过' : '存在差异'}`"
        />
        <StatusBadge
          :status="lastResult.master_status === 'VALIDATED_ACTIVE' ? 'success' : 'muted'"
          :label="`主档状态：${lastResult.master_status === 'VALIDATED_ACTIVE' ? '已生效' : '待核验'}`"
        />
        <StatusBadge
          v-if="lastResult.downstream_recheck_triggered"
          status="warning"
          :label="`已触发 ${lastResult.affected_listing_count} 条下游在售草稿复检`"
        />
      </div>

      <div
        v-if="lastResult.degraded_to_manual"
        class="degraded-box"
        data-testid="degraded-manual-checklist"
      >
        <div class="degraded-box__head">
          <el-icon><WarningFilled /></el-icon>
          <span class="degraded-box__title">
            吊牌识别超时已切换人工核对模式（{{ lastResult.degraded_reason || '识别响应超 10 秒' }}）
          </span>
        </div>
        <p class="degraded-box__desc">请逐项核对吊牌实拍图后勾选确认：</p>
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

      <div
        v-if="lastResult.ocr_diff_warnings.length > 0"
        class="diff-warning-box"
        data-testid="ocr-diff-warnings"
      >
        <div class="diff-warning-box__title">吊牌识别与系统录入成分差异对比</div>
        <div class="diff-side-by-side">
          <div class="diff-col">
            <div class="diff-col__head">吊牌识别提示</div>
            <ul class="diff-list">
              <li v-for="(warn, idx) in lastResult.ocr_diff_warnings" :key="idx">{{ warn }}</li>
            </ul>
          </div>
          <div class="diff-col">
            <div class="diff-col__head">系统当前录入成分</div>
            <div class="diff-col__text aj-num">{{ enteredCompositionSummary }}</div>
          </div>
        </div>
      </div>

      <div
        v-if="lastResult.forbidden_words_hit.length > 0 || lastResult.normalized_title_suggestion"
        class="title-suggestion-box"
        data-testid="title-suggestion-box"
      >
        <div v-if="lastResult.forbidden_words_hit.length > 0" class="forbidden-row">
          <span class="forbidden-label">命中极限词 / 未核实材质词：</span>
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
            <span class="suggestion-label">合规推荐标题：</span>
            <span class="suggestion-title" data-testid="normalized-title-text">
              {{ lastResult.normalized_title_suggestion }}
            </span>
          </div>
          <el-button
            v-if="!readonly"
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
  gap: 16px;
}

.compliance-panel__section {
  padding: 18px 20px;
  border-radius: var(--aj-r-lg, 16px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.compliance-panel__section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.compliance-panel__section-title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.field-item {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.field-label {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.field-label.is-required::before {
  content: '* ';
  color: var(--aj-risk-high, #e5484d);
}

.summary-preview {
  min-height: var(--aj-control-h, 36px);
  padding: 7px 12px;
  border-radius: var(--aj-r-md, 10px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.5;
  display: flex;
  align-items: center;
}

.compliance-panel__run-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.compliance-panel__hint {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3, #78736b);
}

.violation-list {
  margin: 6px 0 0;
  padding-left: 18px;
  font-size: var(--aj-fs-caption, 12px);
  line-height: 1.6;
}

.result-box {
  padding: 18px 20px;
  border-radius: var(--aj-r-lg, 16px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.result-box__status-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.degraded-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.36);
  color: var(--aj-sun-ink, #8a6100);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.degraded-box__head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
}

.degraded-box__title {
  font-weight: 500;
}

.degraded-box__desc {
  margin: 0;
  font-size: var(--aj-fs-caption, 12px);
}

.checklist-items {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.checklist-item {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
  cursor: pointer;
}

.diff-warning-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-risk-high-tint, #fdecec);
  border: 1px solid rgba(229, 72, 77, 0.28);
}

.diff-warning-box__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-risk-high-ink, #b42318);
  margin-bottom: 10px;
}

.diff-side-by-side {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 12px;
}

.diff-col {
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid rgba(229, 72, 77, 0.2);
  border-radius: var(--aj-r-md, 10px);
  padding: 12px 14px;
}

.diff-col__head {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
  margin-bottom: 6px;
}

.diff-list {
  margin: 0;
  padding-left: 16px;
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-risk-high-ink, #b42318);
  line-height: 1.6;
}

.diff-col__text {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.6;
}

.title-suggestion-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  border: 1px solid rgba(0, 166, 126, 0.28);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.forbidden-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.forbidden-label {
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  color: var(--aj-risk-high-ink, #b42318);
}

.suggestion-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.suggestion-text {
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink, #1f1f1f);
}

.suggestion-label {
  color: var(--aj-emerald-ink, #00785b);
  font-weight: 500;
}

.suggestion-title {
  font-weight: 500;
}
</style>
