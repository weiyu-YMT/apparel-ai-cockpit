<script setup lang="ts">
import { computed } from 'vue'
import { Delete, Plus, WarningFilled } from '@element-plus/icons-vue'
import StatusBadge from '@/components/StatusBadge.vue'
import {
  ACADEMIC_FIBER_NAMES,
  COLLOQUIAL_FIBER_ALIASES,
  COMMON_FABRIC_PARTS,
  evaluatePartComposition,
  normalizeFabricParts,
  type FabricPartComposition,
  type PartSumEvaluation,
} from '@/utils/apparelStandards'

const props = withDefaults(
  defineProps<{
    modelValue: FabricPartComposition[]
    readonly?: boolean
  }>(),
  {
    readonly: false,
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: FabricPartComposition[]]
}>()

const safeParts = computed<FabricPartComposition[]>(() =>
  normalizeFabricParts(props.modelValue),
)

const partEvaluations = computed<PartSumEvaluation[]>(() =>
  safeParts.value.map((part) => evaluatePartComposition(part)),
)

const allPartsValid = computed<boolean>(
  () =>
    safeParts.value.length > 0 &&
    partEvaluations.value.every(
      (evalItem) => evalItem.isExact100 && evalItem.colloquialWarnings.length === 0,
    ),
)

function cloneModel(): FabricPartComposition[] {
  return safeParts.value.map((part) => ({
    part: part.part,
    fibers: (Array.isArray(part.fibers) ? part.fibers : []).map((fiber) => ({
      name: fiber.name,
      pct: fiber.pct,
    })),
  }))
}

function emitNext(next: FabricPartComposition[]): void {
  emit('update:modelValue', next)
}

function addPart(presetName = ''): void {
  const existingNames = new Set(safeParts.value.map((p) => p.part))
  const chosenName =
    presetName ||
    COMMON_FABRIC_PARTS.find((name) => !existingNames.has(name)) ||
    `部位${safeParts.value.length + 1}`
  const next = cloneModel()
  next.push({
    part: chosenName,
    fibers: [{ name: '', pct: 100 }],
  })
  emitNext(next)
}

function removePart(partIndex: number): void {
  const next = cloneModel()
  next.splice(partIndex, 1)
  emitNext(next)
}

function updatePartName(partIndex: number, name: string): void {
  const next = cloneModel()
  const target = next[partIndex]
  if (target) {
    target.part = name
    emitNext(next)
  }
}

function addFiber(partIndex: number): void {
  const next = cloneModel()
  const target = next[partIndex]
  if (target) {
    target.fibers.push({ name: '', pct: 0 })
    emitNext(next)
  }
}

function removeFiber(partIndex: number, fiberIndex: number): void {
  const next = cloneModel()
  const target = next[partIndex]
  if (target && target.fibers.length > 1) {
    target.fibers.splice(fiberIndex, 1)
    emitNext(next)
  }
}

function updateFiberName(partIndex: number, fiberIndex: number, name: string): void {
  const next = cloneModel()
  const fiber = next[partIndex]?.fibers[fiberIndex]
  if (fiber) {
    fiber.name = name
    emitNext(next)
  }
}

function updateFiberPct(partIndex: number, fiberIndex: number, rawVal: string | number): void {
  const next = cloneModel()
  const fiber = next[partIndex]?.fibers[fiberIndex]
  if (fiber) {
    fiber.pct = rawVal
    emitNext(next)
  }
}

function getColloquialHint(
  name: string,
): { suggestion: string; singleReplacement: string | null } | null {
  const trimmed = name.trim()
  if (!trimmed || !(trimmed in COLLOQUIAL_FIBER_ALIASES)) {
    return null
  }
  const suggestion = COLLOQUIAL_FIBER_ALIASES[trimmed] ?? ''
  const singleReplacement = ACADEMIC_FIBER_NAMES.includes(suggestion) ? suggestion : null
  return { suggestion, singleReplacement }
}

defineExpose({
  partEvaluations,
  allPartsValid,
})
</script>

<template>
  <div class="fabric-editor" data-testid="fabric-composition-editor">
    <div class="fabric-editor__header">
      <div class="fabric-editor__title-group">
        <span class="fabric-editor__title">分部位纤维成分（合计须精确 100.0%）</span>
        <StatusBadge
          :status="allPartsValid ? 'success' : 'danger'"
          :label="allPartsValid ? '全部部位精确 100.0%' : '待修正成分或纤维学名'"
          data-testid="fabric-overall-status"
        />
      </div>

      <div v-if="!readonly" class="fabric-editor__quick-adds">
        <el-button plain :icon="Plus" data-testid="add-part-btn" @click="addPart()">
          新增部位
        </el-button>
        <el-button text @click="addPart('里料')">+ 里料</el-button>
        <el-button text @click="addPart('填充物')">+ 填充物</el-button>
      </div>
    </div>

    <div v-if="safeParts.length === 0" class="fabric-editor__empty">
      尚未录入部位纤维成分，请点击「新增部位」按水洗唛逐部位录入。
    </div>

    <div
      v-for="(part, pIdx) in safeParts"
      :key="`${part.part}-${pIdx}`"
      class="part-card"
      :class="{
        'is-valid': partEvaluations[pIdx]?.isExact100,
        'is-invalid': !partEvaluations[pIdx]?.isExact100,
      }"
      :data-testid="`fabric-part-${pIdx}`"
    >
      <div class="part-card__head">
        <div class="part-card__name-wrap">
          <el-input
            :model-value="part.part"
            :disabled="readonly"
            placeholder="部位名称（如：面料 / 里料）"
            style="width: 168px"
            :data-testid="`part-name-input-${pIdx}`"
            @update:model-value="(val: string) => updatePartName(pIdx, val)"
          />

          <span
            class="sum-pill aj-num"
            :class="partEvaluations[pIdx]?.isExact100 ? 'is-ok' : 'is-err'"
            :data-testid="`part-sum-badge-${pIdx}`"
          >
            <span class="sum-pill__dot" aria-hidden="true" />
            合计 {{ partEvaluations[pIdx]?.formattedSum ?? '0.0' }}%
            <template v-if="partEvaluations[pIdx]?.isExact100"> · 达标 </template>
            <template v-else-if="(partEvaluations[pIdx]?.diffTenths ?? 0) > 0">
              · 尚缺 {{ partEvaluations[pIdx]?.formattedDiff }}%
            </template>
            <template v-else>
              · 超出 {{ partEvaluations[pIdx]?.formattedDiff }}%
            </template>
          </span>
        </div>

        <div v-if="!readonly" class="part-card__actions">
          <el-button
            text
            :icon="Plus"
            :data-testid="`add-fiber-btn-${pIdx}`"
            @click="addFiber(pIdx)"
          >
            添加纤维
          </el-button>
          <el-button
            type="danger"
            text
            :icon="Delete"
            :disabled="safeParts.length <= 1"
            :data-testid="`remove-part-btn-${pIdx}`"
            @click="removePart(pIdx)"
          >
            删除部位
          </el-button>
        </div>
      </div>

      <div class="fiber-rows">
        <div v-for="(fiber, fIdx) in part.fibers" :key="`${pIdx}-${fIdx}`" class="fiber-row-wrap">
          <div class="fiber-row">
            <el-select
              :model-value="fiber.name"
              :disabled="readonly"
              filterable
              allow-create
              default-first-option
              placeholder="选择或输入 GB/T 29862 纤维学名"
              class="fiber-row__name"
              :data-testid="`fiber-name-${pIdx}-${fIdx}`"
              @update:model-value="(val: string) => updateFiberName(pIdx, fIdx, val)"
            >
              <el-option
                v-for="stdName in ACADEMIC_FIBER_NAMES"
                :key="stdName"
                :label="stdName"
                :value="stdName"
              />
            </el-select>

            <div class="fiber-row__pct-group">
              <input
                type="number"
                step="0.1"
                min="0"
                max="100"
                class="pct-input aj-num"
                :disabled="readonly"
                :value="fiber.pct"
                :data-testid="`fiber-pct-${pIdx}-${fIdx}`"
                @input="
                  (e: Event) =>
                    updateFiberPct(pIdx, fIdx, (e.target as HTMLInputElement).value)
                "
              />
              <span class="pct-unit">%</span>
            </div>

            <el-button
              v-if="!readonly"
              type="danger"
              text
              :icon="Delete"
              :disabled="part.fibers.length <= 1"
              :data-testid="`remove-fiber-${pIdx}-${fIdx}`"
              @click="removeFiber(pIdx, fIdx)"
            />
          </div>

          <div
            v-if="getColloquialHint(fiber.name)"
            class="colloquial-hint"
            :data-testid="`colloquial-warning-${pIdx}-${fIdx}`"
          >
            <el-icon><WarningFilled /></el-icon>
            <span>
              非标准纤维俗称「{{ fiber.name }}」，建议按国标学名改为
              <span class="colloquial-std">{{ getColloquialHint(fiber.name)?.suggestion }}</span>
            </span>
            <el-button
              v-if="!readonly && getColloquialHint(fiber.name)?.singleReplacement"
              type="warning"
              text
              :data-testid="`replace-colloquial-${pIdx}-${fIdx}`"
              @click="
                updateFiberName(
                  pIdx,
                  fIdx,
                  getColloquialHint(fiber.name)?.singleReplacement ?? fiber.name,
                )
              "
            >
              一键替换为「{{ getColloquialHint(fiber.name)?.singleReplacement }}」
            </el-button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.fabric-editor {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.fabric-editor__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.fabric-editor__title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.fabric-editor__title {
  font-size: var(--aj-fs-card, 15px);
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.fabric-editor__quick-adds {
  display: flex;
  align-items: center;
  gap: 6px;
}

.fabric-editor__empty {
  padding: 20px;
  text-align: center;
  font-size: var(--aj-fs-body, 14px);
  color: var(--aj-ink-3, #78736b);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px dashed var(--aj-line-strong, #d6d2cb);
  border-radius: var(--aj-r-md, 10px);
}

.part-card {
  border-radius: var(--aj-r-lg, 16px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  padding: 16px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.part-card.is-valid {
  border-color: rgba(0, 166, 126, 0.32);
  background-color: var(--aj-surface, #ffffff);
}

.part-card.is-invalid {
  border-color: rgba(229, 72, 77, 0.36);
  background-color: rgba(253, 236, 236, 0.32);
}

.part-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.part-card__name-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.sum-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
}

.sum-pill__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.sum-pill.is-ok {
  color: var(--aj-emerald-ink, #00785b);
  background-color: var(--aj-emerald-tint, #e0f5ef);
}

.sum-pill.is-ok .sum-pill__dot {
  background-color: var(--aj-emerald, #00a67e);
}

.sum-pill.is-err {
  color: var(--aj-risk-high-ink, #b42318);
  background-color: var(--aj-risk-high-tint, #fdecec);
}

.sum-pill.is-err .sum-pill__dot {
  background-color: var(--aj-risk-high, #e5484d);
}

.part-card__actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.fiber-rows {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.fiber-row-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.fiber-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.fiber-row__name {
  flex: 1;
}

.fiber-row__pct-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pct-input {
  width: 96px;
  height: var(--aj-control-h, 36px);
  padding: 0 12px;
  border: 1px solid var(--aj-line-strong, #d6d2cb);
  border-radius: var(--aj-r-md, 10px);
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  text-align: right;
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink, #1f1f1f);
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.pct-input:focus {
  outline: none;
  border-color: var(--aj-focus, #2d5bff);
}

.pct-unit {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2, #5f5a53);
  font-weight: 500;
}

.colloquial-hint {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-sun-tint, #fff6db);
  border: 1px solid rgba(255, 184, 0, 0.35);
  color: var(--aj-sun-ink, #8a6100);
  font-size: var(--aj-fs-caption, 12px);
  flex-wrap: wrap;
}

.colloquial-std {
  font-weight: 500;
}
</style>
