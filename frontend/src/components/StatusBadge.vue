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
  | 'success'
  | 'warning'
  | 'danger'
  | 'info'
  | 'violet'
  | 'fuchsia'
  | 'tangerine'
  | 'muted'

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

const STATUS_META: Record<BadgeStatus, { text: string; tone: string; isRed: boolean }> = {
  healthy: { text: '运行正常', tone: 'is-success', isRed: false },
  degraded: { text: '部分降级', tone: 'is-warning', isRed: false },
  down: { text: '连接异常', tone: 'is-danger', isRed: true },
  unknown: { text: '待检测', tone: 'is-muted', isRed: false },
  HIGH: { text: '红-高风险', tone: 'is-danger', isRed: true },
  MEDIUM: { text: '黄-中风险', tone: 'is-warning', isRed: false },
  LOW: { text: '蓝-低风险', tone: 'is-info', isRed: false },
  success: { text: '正常', tone: 'is-success', isRed: false },
  warning: { text: '预警', tone: 'is-warning', isRed: false },
  danger: { text: '高风险', tone: 'is-danger', isRed: true },
  info: { text: '低风险', tone: 'is-info', isRed: false },
  violet: { text: 'AI 预检', tone: 'is-violet', isRed: false },
  fuchsia: { text: '关注', tone: 'is-fuchsia', isRed: false },
  tangerine: { text: '待处理', tone: 'is-tangerine', isRed: false },
  muted: { text: '未启用', tone: 'is-muted', isRed: false },
}

const meta = computed(() => STATUS_META[props.status] ?? STATUS_META.unknown)
const resolvedLabel = computed(() => props.label || meta.value.text)
const toneClass = computed(() => meta.value.tone)
// Per DESIGN.md: alert-breathe pulse is strictly reserved for active red high-risk dots.
const shouldPulse = computed<boolean>(() => props.pulse && meta.value.isRed)
</script>

<template>
  <span class="status-badge" :class="[toneClass, { 'is-pulse': shouldPulse }]">
    <span class="status-badge__dot" aria-hidden="true" />
    <span class="status-badge__text">{{ resolvedLabel }}</span>
  </span>
</template>

<style scoped>
.status-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  font-size: 13px;
  font-weight: 500;
  line-height: 1;
  white-space: nowrap;
}

.status-badge__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.is-success {
  color: var(--aj-emerald-ink, #00785b);
  background-color: var(--aj-emerald-tint, #e0f5ef);
}

.is-success .status-badge__dot {
  background-color: var(--aj-emerald, #00a67e);
}

.is-warning {
  color: var(--aj-sun-ink, #8a6100);
  background-color: var(--aj-sun-tint, #fff6db);
}

.is-warning .status-badge__dot {
  background-color: var(--aj-sun, #ffb800);
}

.is-danger {
  color: var(--aj-risk-high-ink, #b42318);
  background-color: var(--aj-risk-high-tint, #fdecec);
}

.is-danger .status-badge__dot {
  background-color: var(--aj-risk-high, #e5484d);
}

.is-info {
  color: var(--aj-cobalt-ink, #1f45d6);
  background-color: var(--aj-cobalt-tint, #e8eeff);
}

.is-info .status-badge__dot {
  background-color: var(--aj-cobalt, #2d5bff);
}

.is-violet {
  color: var(--aj-violet-ink, #5b3fe0);
  background-color: var(--aj-violet-tint, #efebff);
}

.is-violet .status-badge__dot {
  background-color: var(--aj-violet, #7b5cff);
}

.is-fuchsia {
  color: var(--aj-fuchsia-ink, #c02668);
  background-color: var(--aj-fuchsia-tint, #fce8f1);
}

.is-fuchsia .status-badge__dot {
  background-color: var(--aj-fuchsia, #e8458b);
}

.is-tangerine {
  color: var(--aj-tangerine-ink, #c2410c);
  background-color: var(--aj-tangerine-tint, #ffede5);
}

.is-tangerine .status-badge__dot {
  background-color: var(--aj-tangerine, #ff6b2c);
}

.is-muted {
  color: var(--aj-ink-2, #5f5a53);
  background-color: var(--aj-surface-sunken, #f6f5f2);
}

.is-muted .status-badge__dot {
  background-color: var(--aj-ink-3, #78736b);
}

.is-pulse .status-badge__dot {
  animation: aj-status-breathe 2400ms ease-out infinite;
}

@keyframes aj-status-breathe {
  0% {
    box-shadow: 0 0 0 0 rgba(229, 72, 77, 0.45);
  }
  70% {
    box-shadow: 0 0 0 8px rgba(229, 72, 77, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(229, 72, 77, 0);
  }
}
</style>
