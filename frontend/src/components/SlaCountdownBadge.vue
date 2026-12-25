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
</script>

<template>
  <span class="sla-badge-group" data-testid="sla-countdown-badge">
    <span class="sev-pill" :class="severityMeta.cssClass">
      <span class="sev-dot" />
      {{ compact ? severityMeta.shortLabel : severityMeta.label }}
    </span>
    <span
      class="sla-pill"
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
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
  line-height: 1.4;
}

.sev-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
}

.sev-high {
  color: #b91c1c;
  background: #fee2e2;
  border: 1px solid #fca5a5;
}

.sev-medium {
  color: #b45309;
  background: #fef3c7;
  border: 1px solid #fcd34d;
}

.sev-low {
  color: #1d4ed8;
  background: #dbeafe;
  border: 1px solid #93c5fd;
}

.sla-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: #334155;
  background: #f1f5f9;
  border: 1px solid #cbd5e1;
  font-variant-numeric: tabular-nums;
}

.sla-pill.is-overdue {
  color: #ffffff;
  background: #dc2626;
  border-color: #b91c1c;
}

.sla-pill.is-urgent {
  color: #991b1b;
  background: #fef2f2;
  border-color: #f87171;
}

.sla-pill.is-terminal {
  color: #15803d;
  background: #dcfce7;
  border-color: #86efac;
}
</style>
