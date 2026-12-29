<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

const props = withDefaults(
  defineProps<{
    severityLevel: string
    slaDeadline?: string | null
    isOverdue?: boolean
    ticketStatus?: string
    nowMs?: number
    compact?: boolean
  }>(),
  {
    slaDeadline: null,
    isOverdue: false,
    ticketStatus: '',
    nowMs: undefined,
    compact: false,
  },
)

const tickNow = ref<number>(Date.now())
let timerId: ReturnType<typeof setInterval> | null = null

onMounted(() => {
  if (props.nowMs === undefined) {
    timerId = setInterval(() => {
      tickNow.value = Date.now()
    }, 30000)
  }
})

onUnmounted(() => {
  if (timerId !== null) {
    clearInterval(timerId)
    timerId = null
  }
})

const effectiveNow = computed<number>(() => props.nowMs ?? tickNow.value)

const isTerminal = computed<boolean>(
  () => props.ticketStatus === 'CLOSED' || props.ticketStatus === 'FALSE_POSITIVE_ARCHIVED',
)

const severityMeta = computed(() => {
  const level = (props.severityLevel || 'LOW').toUpperCase()
  if (level === 'HIGH') {
    return { label: '红灯 · 高风险', shortLabel: '红灯', cssClass: 'sev-high' }
  }
  if (level === 'MEDIUM') {
    return { label: '黄灯 · 常规', shortLabel: '黄灯', cssClass: 'sev-medium' }
  }
  return { label: '蓝灯 · 提示', shortLabel: '蓝灯', cssClass: 'sev-low' }
})

function formatDuration(msAbs: number): string {
  const totalMinutes = Math.max(1, Math.floor(msAbs / 60000))
  const days = Math.floor(totalMinutes / (60 * 24))
  const hours = Math.floor((totalMinutes % (60 * 24)) / 60)
  const mins = totalMinutes % 60
  if (days > 0) {
    return `${days}天${hours}小时`
  }
  if (hours > 0) {
    return `${hours}小时${mins}分`
  }
  return `${mins}分钟`
}

const countdownState = computed(() => {
  if (isTerminal.value) {
    return {
      text: props.ticketStatus === 'CLOSED' ? '已闭环消警' : '误报已归档',
      overdue: false,
      urgent: false,
    }
  }
  const deadlineMs = props.slaDeadline ? Date.parse(props.slaDeadline) : Number.NaN
  if (Number.isNaN(deadlineMs)) {
    return {
      text: props.isOverdue ? '已超期' : '按 SLA 跟进',
      overdue: props.isOverdue,
      urgent: props.isOverdue,
    }
  }
  const diff = deadlineMs - effectiveNow.value
  if (diff <= 0 || props.isOverdue) {
    return {
      text: `已超期 ${formatDuration(Math.abs(diff))}`,
      overdue: true,
      urgent: true,
    }
  }
  const isRed = (props.severityLevel || '').toUpperCase() === 'HIGH'
  return {
    text: isRed ? `当日红灯剩 ${formatDuration(diff)}` : `剩余 ${formatDuration(diff)}`,
    overdue: false,
    urgent: isRed || diff <= 4 * 3600 * 1000,
  }
})
const isActiveHighRisk = computed<boolean>(
  () => !isTerminal.value && (props.severityLevel || '').toUpperCase() === 'HIGH',
)
</script>

<template>
  <span class="sla-badge-group" data-testid="sla-countdown-badge">
    <span class="sev-pill" :class="severityMeta.cssClass">
      <span class="sev-dot" :class="{ 'aj-breathe-dot': isActiveHighRisk }" />
      {{ compact ? severityMeta.shortLabel : severityMeta.label }}
    </span>
    <span
      class="sla-pill aj-num"
      :class="{
        'is-overdue': countdownState.overdue,
        'is-urgent': !countdownState.overdue && countdownState.urgent,
        'is-terminal': isTerminal,
      }"
      data-testid="sla-countdown-text"
    >
      {{ countdownState.text }}
    </span>
  </span>
</template>

<style scoped>
.sla-badge-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sev-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 24px;
  padding: 0 9px;
  border-radius: var(--aj-r-full, 9999px);
  font-size: 12px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}

.sev-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.sev-high {
  color: var(--aj-risk-high-ink, #b42318);
  background: var(--aj-risk-high-tint, #fdecec);
}

.sev-high .sev-dot {
  background: var(--aj-risk-high, #e5484d);
}

.sev-medium {
  color: var(--aj-sun-ink, #8a6100);
  background: var(--aj-sun-tint, #fff6db);
}

.sev-medium .sev-dot {
  background: var(--aj-sun, #ffb800);
}

.sev-low {
  color: var(--aj-cobalt-ink, #1f45d6);
  background: var(--aj-cobalt-tint, #e8eeff);
}

.sev-low .sev-dot {
  background: var(--aj-cobalt, #2d5bff);
}

.sla-pill {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 9px;
  border-radius: var(--aj-r-full, 9999px);
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
  background: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.sla-pill.is-overdue {
  color: #ffffff;
  background: var(--aj-risk-high, #e5484d);
  border-color: var(--aj-risk-high, #e5484d);
}

.sla-pill.is-urgent {
  color: var(--aj-risk-high-ink, #b42318);
  background: var(--aj-risk-high-tint, #fdecec);
  border-color: rgba(229, 72, 77, 0.26);
}

.sla-pill.is-terminal {
  color: var(--aj-emerald-ink, #00785b);
  background: var(--aj-emerald-tint, #e0f5ef);
  border-color: rgba(0, 166, 126, 0.24);
}
</style>
