<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'

export interface AjSegmentedOption {
  value: string | number
  label: string
  count?: number | string
  testId?: string
}

const props = withDefaults(
  defineProps<{
    modelValue: string | number
    options: AjSegmentedOption[]
    tone?: 'light' | 'dark'
    size?: 'sm' | 'md'
    ariaLabel?: string
  }>(),
  {
    tone: 'light',
    size: 'md',
    ariaLabel: '分段切换',
  },
)

const emit = defineEmits<{
  'update:modelValue': [value: string | number]
  change: [value: string | number]
}>()

const btnRefs = ref<Array<HTMLButtonElement | null>>([])
const thumbWidth = ref<number>(0)
const thumbLeft = ref<number>(0)

function setBtnRef(el: unknown, idx: number): void {
  btnRefs.value[idx] = el instanceof HTMLButtonElement ? el : null
}

function updateThumb(): void {
  const idx = props.options.findIndex((opt) => opt.value === props.modelValue)
  if (idx < 0) {
    thumbWidth.value = 0
    return
  }
  const btn = btnRefs.value[idx]
  if (!btn || btn.offsetWidth <= 0) {
    thumbWidth.value = 0
    return
  }
  thumbWidth.value = btn.offsetWidth
  thumbLeft.value = Math.max(0, btn.offsetLeft - 3)
}

function handleSelect(val: string | number): void {
  if (val === props.modelValue) {
    return
  }
  emit('update:modelValue', val)
  emit('change', val)
}

watch(
  [() => props.modelValue, () => props.options.length],
  () => {
    void nextTick(updateThumb)
  },
  { flush: 'post' },
)

onMounted(() => {
  void nextTick(updateThumb)
  if (typeof window !== 'undefined') {
    window.addEventListener('resize', updateThumb)
  }
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('resize', updateThumb)
  }
})
</script>

<template>
  <div
    class="aj-seg"
    :class="[`is-${tone}`, `is-${size}`, { 'has-measured-thumb': thumbWidth > 0 }]"
    role="tablist"
    :aria-label="ariaLabel"
    data-testid="aj-segmented"
  >
    <span
      v-if="thumbWidth > 0"
      class="aj-seg__thumb"
      :style="{
        width: `${thumbWidth}px`,
        transform: `translateX(${thumbLeft}px)`,
      }"
      aria-hidden="true"
    />
    <button
      v-for="(opt, idx) in options"
      :key="String(opt.value)"
      :ref="(el) => setBtnRef(el, idx)"
      type="button"
      role="tab"
      class="aj-seg__btn"
      :class="{ 'is-active': opt.value === modelValue }"
      :aria-selected="opt.value === modelValue"
      :data-testid="opt.testId || `aj-seg-opt-${opt.value}`"
      @click="handleSelect(opt.value)"
    >
      <span>{{ opt.label }}</span>
      <span v-if="opt.count !== undefined && opt.count !== ''" class="aj-seg__count aj-num">
        {{ opt.count }}
      </span>
    </button>
  </div>
</template>

<style scoped>
.aj-seg {
  position: relative;
  display: inline-flex;
  align-items: center;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border-radius: var(--aj-r-full, 9999px);
  padding: 3px;
  box-shadow: inset 0 0 0 1px var(--aj-line, #e6e3de);
  gap: 2px;
}

.aj-seg__thumb {
  position: absolute;
  top: 3px;
  left: 3px;
  height: calc(100% - 6px);
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface, #ffffff);
  box-shadow: 0 1px 3px rgba(31, 31, 31, 0.12);
  transition:
    transform var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    width var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
  pointer-events: none;
}

.aj-seg.is-dark .aj-seg__thumb {
  background-color: var(--aj-ink, #1f1f1f);
  box-shadow: 0 2px 6px rgba(31, 31, 31, 0.18);
}

.aj-seg__btn {
  position: relative;
  z-index: 1;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 14px;
  border: 0;
  border-radius: var(--aj-r-full, 9999px);
  background: transparent;
  color: var(--aj-ink-2, #5f5a53);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    color var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    background-color var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.aj-seg.is-sm .aj-seg__btn {
  height: 24px;
  padding: 0 10px;
  font-size: 12px;
}

.aj-seg__btn:hover {
  color: var(--aj-ink, #1f1f1f);
}

.aj-seg__btn.is-active {
  color: var(--aj-ink, #1f1f1f);
  font-weight: 600;
}

/* Fallback active fill when offsetWidth is unavailable (SSR / jsdom / happy-dom) */
.aj-seg:not(.has-measured-thumb) .aj-seg__btn.is-active {
  background-color: var(--aj-surface, #ffffff);
  box-shadow: 0 1px 3px rgba(31, 31, 31, 0.12);
}

.aj-seg.is-dark .aj-seg__btn.is-active {
  color: #ffffff;
}

.aj-seg.is-dark:not(.has-measured-thumb) .aj-seg__btn.is-active {
  background-color: var(--aj-ink, #1f1f1f);
}

.aj-seg__count {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  font-weight: 500;
}

.aj-seg.is-dark .aj-seg__btn.is-active .aj-seg__count {
  color: var(--aj-on-hero-2, #a8a39b);
}
</style>
