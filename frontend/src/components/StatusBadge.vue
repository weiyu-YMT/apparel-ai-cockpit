<script setup lang="ts">
import { computed } from 'vue'

export type BadgeStatus =
  | 'healthy'
  | 'degraded'
  | 'down'
  | 'unknown'
  | 'HIGH'
  | 'MEDIUM'
  | 'LOW'

const props = withDefaults(
  defineProps<{
    status: BadgeStatus
    label?: string
    pulse?: boolean
  }>(),
  {
    label: '',
    pulse: false,
  },
)

const STATUS_META: Record<BadgeStatus, { text: string; tone: string }> = {
  healthy: { text: '运行正常', tone: 'is-success' },
  degraded: { text: '部分降级', tone: 'is-warning' },
  down: { text: '连接异常', tone: 'is-danger' },
  unknown: { text: '待检测', tone: 'is-muted' },
  HIGH: { text: '红-高风险', tone: 'is-danger' },
  MEDIUM: { text: '黄-中风险', tone: 'is-warning' },
  LOW: { text: '蓝-低风险', tone: 'is-info' },
}

const resolvedLabel = computed(() => props.label || STATUS_META[props.status].text)
const toneClass = computed(() => STATUS_META[props.status].tone)
</script>

<template>
  <span class="status-badge" :class="[toneClass, { 'is-pulse': pulse }]">
    <span class="status-badge__dot" aria-hidden="true" />
    <span class="status-badge__text">{{ resolvedLabel }}</span>
  </span>
</template>

<style scoped>
.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  line-height: 1.2;
  letter-spacing: 0.01em;
  border: 1px solid transparent;
  white-space: nowrap;
}

.status-badge__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.is-success {
  color: #15803d;
  background-color: #f0fdf4;
  border-color: #bbf7d0;
}

.is-success .status-badge__dot {
  background-color: #22c55e;
}

.is-warning {
  color: #b45309;
  background-color: #fffbeb;
  border-color: #fde68a;
}

.is-warning .status-badge__dot {
  background-color: #f59e0b;
}

.is-danger {
  color: #b91c1c;
  background-color: #fef2f2;
  border-color: #fecaca;
}

.is-danger .status-badge__dot {
  background-color: #ef4444;
}

.is-info {
  color: #1d4ed8;
  background-color: #eff6ff;
  border-color: #bfdbfe;
}

.is-info .status-badge__dot {
  background-color: #3b82f6;
}

.is-muted {
  color: #475569;
  background-color: #f1f5f9;
  border-color: #cbd5e1;
}

.is-muted .status-badge__dot {
  background-color: #94a3b8;
}

.is-pulse .status-badge__dot {
  animation: status-pulse 1.8s ease-in-out infinite;
}

@keyframes status-pulse {
  0%,
  100% {
    opacity: 1;
    transform: scale(1);
  }
  50% {
    opacity: 0.45;
    transform: scale(1.25);
  }
}
</style>
