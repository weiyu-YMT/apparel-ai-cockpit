<script setup lang="ts">
import { computed } from 'vue'

type StatusTone = 'danger' | 'warning' | 'info' | 'success' | 'violet' | 'muted'

const props = withDefaults(
  defineProps<{
    title: string
    subtitle?: string
    pageId?: string
    badge?: string
    statusPill?: string
    statusTone?: StatusTone
    statusPulse?: boolean
  }>(),
  {
    subtitle: '',
    pageId: '',
    badge: '',
    statusPill: '',
    statusTone: 'muted',
    statusPulse: false,
  },
)

const shouldPulseStatus = computed<boolean>(
  () => props.statusPulse && props.statusTone === 'danger',
)
</script>

<template>
  <header class="aj-page-header" data-testid="aj-page-header">
    <div class="aj-page-header__left">
      <div class="aj-page-header__title-row">
        <h1 class="aj-page-header__title">{{ title }}</h1>
        <span
          v-if="statusPill"
          class="aj-pill"
          :class="`aj-pill--${statusTone}`"
          data-testid="aj-page-header-status"
        >
          <span
            class="aj-pill__dot"
            :class="{ 'aj-breathe-dot': shouldPulseStatus }"
            aria-hidden="true"
          />
          <span>{{ statusPill }}</span>
        </span>
        <span v-if="pageId" class="aj-page-header__id aj-num">{{ pageId }}</span>
        <span v-if="badge" class="aj-page-header__badge">{{ badge }}</span>
        <slot name="meta" />
      </div>
      <p v-if="subtitle" class="aj-page-header__sub">{{ subtitle }}</p>
    </div>

    <div v-if="$slots.actions" class="aj-page-header__actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.aj-page-header {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  padding-bottom: 20px;
  border-bottom: 1px solid var(--aj-line);
  flex-wrap: wrap;
}

.aj-page-header__left {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.aj-page-header__title-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.aj-page-header__title {
  margin: 0;
  font-size: var(--aj-fs-page, 22px);
  font-weight: 600;
  line-height: 1.3;
  color: var(--aj-ink);
  letter-spacing: -0.02em;
}

.aj-page-header__id {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 8px;
  border-radius: var(--aj-r-sm);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  color: var(--aj-ink-2);
  font-size: 12px;
  font-weight: 500;
}

.aj-page-header__badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full);
  background-color: var(--aj-cobalt-tint);
  color: var(--aj-cobalt-ink);
  font-size: 12px;
  font-weight: 500;
}

.aj-page-header__sub {
  margin: 0;
  max-width: 640px;
  font-size: 13px;
  font-weight: 400;
  color: var(--aj-ink-2);
  line-height: 1.55;
}

.aj-page-header__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
</style>
