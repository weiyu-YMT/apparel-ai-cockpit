<script setup lang="ts">
import { Close } from '@element-plus/icons-vue'

withDefaults(
  defineProps<{
    count: number
    label?: string
  }>(),
  {
    label: '项',
  },
)

const emit = defineEmits<{
  clear: []
}>()
</script>

<template>
  <div
    class="aj-bulk-bar"
    :class="{ 'is-visible': count > 0 }"
    role="toolbar"
    aria-label="批量操作"
    :aria-hidden="count <= 0"
    data-testid="aj-bulk-action-bar"
  >
    <span class="aj-bulk-bar__count">
      已选 <strong class="aj-num">{{ count }}</strong> {{ label }}
    </span>

    <div class="aj-bulk-bar__actions">
      <slot />
    </div>

    <button
      type="button"
      class="aj-bulk-bar__close"
      aria-label="取消选择"
      data-testid="bulk-action-clear-btn"
      @click="emit('clear')"
    >
      <el-icon><Close /></el-icon>
    </button>
  </div>
</template>

<style scoped>
.aj-bulk-bar {
  position: fixed;
  left: calc(50% + var(--aj-sidebar-w, 68px) / 2);
  bottom: 28px;
  transform: translate(-50%, 16px);
  opacity: 0;
  pointer-events: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 44px;
  padding: 0 8px 0 18px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-hero, #1c1d1f);
  color: var(--aj-on-hero, #ffffff);
  box-shadow: var(--aj-e3);
  font-size: 13.5px;
  z-index: 40;
  transition:
    transform var(--aj-dur-exit, 200ms) var(--aj-ease-accelerate, cubic-bezier(0.4, 0, 1, 1)),
    opacity var(--aj-dur-exit, 200ms) var(--aj-ease-accelerate, cubic-bezier(0.4, 0, 1, 1));
}

.aj-bulk-bar.is-visible {
  transform: translate(-50%, 0);
  opacity: 1;
  pointer-events: auto;
  transition:
    transform var(--aj-dur-enter, 320ms) var(--aj-ease-emphasized, cubic-bezier(0.16, 1, 0.3, 1)),
    opacity var(--aj-dur-enter, 320ms) var(--aj-ease-emphasized, cubic-bezier(0.16, 1, 0.3, 1));
}

.aj-bulk-bar__count {
  white-space: nowrap;
  margin-right: 6px;
  color: var(--aj-on-hero-2, #a8a39b);
}

.aj-bulk-bar__count strong {
  color: #ffffff;
  font-weight: 600;
  margin: 0 3px;
}

.aj-bulk-bar__actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.aj-bulk-bar__actions :deep(button) {
  height: 32px;
  padding: 0 12px;
  border: 0;
  border-radius: var(--aj-r-full, 9999px);
  background: transparent;
  color: rgba(255, 255, 255, 0.88);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.aj-bulk-bar__actions :deep(button:hover) {
  background-color: rgba(255, 255, 255, 0.12);
  color: #ffffff;
}

.aj-bulk-bar__close {
  width: 30px;
  height: 30px;
  border: 0;
  border-radius: var(--aj-r-full, 9999px);
  background: transparent;
  color: rgba(255, 255, 255, 0.72);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.aj-bulk-bar__close:hover {
  background-color: rgba(255, 255, 255, 0.12);
  color: #ffffff;
}

@media (max-width: 768px) {
  .aj-bulk-bar {
    left: 50%;
  }
}
</style>
