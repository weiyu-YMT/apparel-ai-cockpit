<script setup lang="ts">
import { computed } from 'vue'
import AjSparkline from '@/components/AjSparkline.vue'

export interface AjKpiMiniBar {
  value: number
  color?: string
}

const props = withDefaults(
  defineProps<{
    label: string
    value: string | number
    prefix?: string
    unit?: string
    variant?: 'hero' | 'default'
    delta?: string
    deltaTone?: 'up' | 'down' | 'neutral' | 'champagne'
    dotTone?: 'danger' | 'warning' | 'info' | 'success' | 'violet' | ''
    pulse?: boolean
    sparkData?: number[]
    sparkColor?: string
    miniBars?: AjKpiMiniBar[]
    ringPercent?: number | null
    ringColor?: string
    clickable?: boolean
    staggerIndex?: number
    animateEnter?: boolean
    testId?: string
  }>(),
  {
    prefix: '',
    unit: '',
    variant: 'default',
    delta: '',
    deltaTone: 'neutral',
    dotTone: '',
    pulse: false,
    sparkData: () => [],
    sparkColor: '#00A67E',
    miniBars: () => [],
    ringPercent: null,
    ringColor: '#00A67E',
    clickable: false,
    staggerIndex: 0,
    animateEnter: false,
    testId: '',
  },
)

const emit = defineEmits<{
  click: []
}>()

const isHero = computed<boolean>(() => props.variant === 'hero')
const shouldPulseDot = computed<boolean>(() => props.pulse && props.dotTone === 'danger')

const normalizedMiniBars = computed(() => {
  const list = props.miniBars.slice(0, 6)
  if (list.length === 0) {
    return []
  }
  const maxVal = Math.max(...list.map((b) => Math.max(0, b.value)), 1)
  return list.map((b) => ({
    heightPct: Math.max(16, Math.round((Math.max(0, b.value) / maxVal) * 100)),
    color: b.color || '#2D5BFF',
  }))
})

const clampedRingPct = computed<number>(() => {
  if (props.ringPercent === null || props.ringPercent === undefined) {
    return 0
  }
  return Math.max(0, Math.min(100, props.ringPercent))
})

const RING_CIRCUMFERENCE = 2 * Math.PI * 15
const ringDashOffset = computed<number>(
  () => RING_CIRCUMFERENCE * (1 - clampedRingPct.value / 100),
)

const resolvedDeltaClass = computed<string>(() => {
  if (isHero.value || props.deltaTone === 'champagne') {
    return 'aj-kpi__delta--champagne'
  }
  if (props.deltaTone === 'up') {
    return 'aj-kpi__delta--up'
  }
  if (props.deltaTone === 'down') {
    return 'aj-kpi__delta--down'
  }
  return 'aj-kpi__delta--neutral'
})

function handleClick(): void {
  if (props.clickable) {
    emit('click')
  }
}
</script>

<template>
  <component
    :is="clickable ? 'button' : 'div'"
    :type="clickable ? 'button' : undefined"
    class="aj-kpi"
    :class="[
      isHero ? 'aj-kpi--hero' : 'aj-kpi--default',
      { 'aj-kpi--clickable': clickable, 'aj-enter': animateEnter },
    ]"
    :style="animateEnter ? { '--aj-i': staggerIndex } : undefined"
    :data-variant="variant"
    :data-testid="testId || undefined"
    @click="handleClick"
  >
    <div class="aj-kpi__head">
      <span class="aj-kpi__label">
        <span
          v-if="dotTone"
          class="aj-kpi__dot"
          :class="[`is-${dotTone}`, { 'aj-breathe-dot': shouldPulseDot }]"
          aria-hidden="true"
        />
        <span>{{ label }}</span>
      </span>
      <slot name="extra" />
    </div>

    <div class="aj-kpi__val-row aj-num">
      <span v-if="prefix" class="aj-kpi__prefix">{{ prefix }}</span>
      <span class="aj-kpi__val">{{ value }}</span>
      <span v-if="unit" class="aj-kpi__unit">{{ unit }}</span>
    </div>

    <div class="aj-kpi__bottom">
      <span v-if="delta" class="aj-kpi__delta" :class="resolvedDeltaClass">
        {{ delta }}
      </span>
      <slot name="footer" />

      <div class="aj-kpi__visual">
        <slot name="visual">
          <AjSparkline
            v-if="sparkData.length >= 2"
            :data="sparkData"
            :color="isHero ? '#FFFFFF' : sparkColor"
            :dark="isHero"
            :width="92"
            :height="34"
            :stroke-width="isHero ? 2 : 1.75"
          />
          <div v-else-if="normalizedMiniBars.length > 0" class="aj-kpi__bars" aria-hidden="true">
            <span
              v-for="(bar, idx) in normalizedMiniBars"
              :key="idx"
              class="aj-kpi__bar"
              :style="{ height: `${bar.heightPct}%`, backgroundColor: bar.color }"
            />
          </div>
          <svg
            v-else-if="ringPercent !== null"
            class="aj-kpi__ring"
            width="38"
            height="38"
            viewBox="0 0 38 38"
            aria-hidden="true"
          >
            <circle
              cx="19"
              cy="19"
              r="15"
              fill="none"
              :stroke="isHero ? 'rgba(255,255,255,0.16)' : '#F0EEE9'"
              stroke-width="4"
            />
            <circle
              cx="19"
              cy="19"
              r="15"
              fill="none"
              :stroke="ringColor"
              stroke-width="4"
              stroke-linecap="round"
              :stroke-dasharray="RING_CIRCUMFERENCE"
              :stroke-dashoffset="ringDashOffset"
              transform="rotate(-90 19 19)"
            />
          </svg>
        </slot>
      </div>
    </div>
  </component>
</template>

<style scoped>
.aj-kpi {
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  min-height: 140px;
  padding: var(--aj-card-pad, 24px 28px);
  border-radius: var(--aj-r-lg, 16px);
  box-shadow: var(--aj-e1);
  border: 0;
  text-align: left;
  width: 100%;
  transition:
    transform var(--aj-dur-hover) var(--aj-ease-standard),
    box-shadow var(--aj-dur-hover) var(--aj-ease-standard);
}

.aj-kpi--default {
  background-color: var(--aj-surface);
  color: var(--aj-ink);
}

.aj-kpi--hero {
  background-color: var(--aj-hero);
  color: var(--aj-on-hero);
}

.aj-kpi--clickable {
  cursor: pointer;
}

.aj-kpi--clickable:hover {
  transform: translateY(-2px);
  box-shadow: var(--aj-e2);
}

.aj-kpi--clickable:active {
  transform: translateY(0) scale(0.99);
}

.aj-kpi__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aj-kpi__label {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: var(--aj-fs-caption, 12px);
  font-weight: 500;
  letter-spacing: 0.01em;
  color: var(--aj-ink-2);
}

.aj-kpi--hero .aj-kpi__label {
  color: var(--aj-on-hero-2);
}

.aj-kpi__dot {
  width: 6px;
  height: 6px;
  border-radius: var(--aj-r-full);
  flex-shrink: 0;
}

.aj-kpi__dot.is-danger {
  background-color: var(--aj-risk-high);
}

.aj-kpi__dot.is-warning {
  background-color: var(--aj-sun);
}

.aj-kpi__dot.is-info {
  background-color: var(--aj-cobalt);
}

.aj-kpi__dot.is-success {
  background-color: var(--aj-emerald);
}

.aj-kpi__dot.is-violet {
  background-color: var(--aj-violet);
}

.aj-kpi__val-row {
  display: flex;
  align-items: baseline;
  gap: 4px;
  margin-top: 14px;
  font-family: var(--aj-font-num);
  line-height: 1.08;
  letter-spacing: -0.03em;
}

.aj-kpi__val {
  font-size: var(--aj-fs-kpi, 32px);
  font-weight: 600;
}

.aj-kpi--hero .aj-kpi__val {
  font-size: var(--aj-fs-kpi-hero, 36px);
  font-weight: 600;
}

.aj-kpi__prefix {
  font-size: 16px;
  font-weight: 500;
  margin-right: 2px;
}

.aj-kpi__unit {
  font-size: 13px;
  font-weight: 500;
  letter-spacing: 0;
  color: var(--aj-ink-2);
}

.aj-kpi--hero .aj-kpi__unit {
  color: var(--aj-on-hero-2);
}

.aj-kpi__bottom {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 10px;
  margin-top: 16px;
  min-height: 26px;
}

.aj-kpi__delta {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  padding: 0 9px;
  border-radius: var(--aj-r-sm);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}

.aj-kpi__delta--champagne {
  padding: 0;
  background-color: transparent;
  color: var(--aj-champagne);
  font-size: 12.5px;
}

.aj-kpi__delta--up {
  background-color: var(--aj-emerald-tint);
  color: var(--aj-emerald-ink);
}

.aj-kpi__delta--down {
  background-color: var(--aj-risk-high-tint);
  color: var(--aj-risk-high-ink);
}

.aj-kpi__delta--neutral {
  background-color: var(--aj-surface-sunken);
  color: var(--aj-ink-2);
}

.aj-kpi__visual {
  margin-left: auto;
  display: flex;
  align-items: flex-end;
}

.aj-kpi__bars {
  display: flex;
  align-items: flex-end;
  gap: 4px;
  height: 32px;
}

.aj-kpi__bar {
  width: 8px;
  border-radius: 4px 4px 0 0;
  display: block;
}

.aj-kpi__ring {
  display: block;
}
</style>
