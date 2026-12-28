<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    title: string
    code?: string
    subtitle?: string
    imageUrl?: string | null
    compact?: boolean
  }>(),
  {
    code: '',
    subtitle: '',
    imageUrl: null,
    compact: false,
  },
)

const imgBroken = ref<boolean>(false)

watch(
  () => props.imageUrl,
  () => {
    imgBroken.value = false
  },
)

const showImg = computed<boolean>(() => {
  if (!props.imageUrl || imgBroken.value) {
    return false
  }
  const u = props.imageUrl.trim()
  return (
    u.startsWith('http://') ||
    u.startsWith('https://') ||
    u.startsWith('blob:') ||
    u.startsWith('data:image/') ||
    u.startsWith('/')
  )
})
</script>

<template>
  <div class="aj-garment-cell" :class="{ 'is-compact': compact }" data-testid="aj-garment-cell">
    <div class="aj-garment-cell__thumb">
      <img
        v-if="showImg"
        :src="imageUrl || ''"
        :alt="title"
        class="aj-garment-cell__img"
        @error="imgBroken = true"
      />
      <svg
        v-else
        class="aj-garment-cell__placeholder"
        width="28"
        height="36"
        viewBox="0 0 32 42"
        fill="none"
        aria-hidden="true"
      >
        <path
          d="M12.5 8.5L9.5 11L6.5 22L10 23L11.2 16.5L10.5 34.5H21.5L20.8 16.5L22 23L25.5 22L22.5 11L19.5 8.5L16 12L12.5 8.5Z"
          stroke="#A8A39B"
          stroke-width="1.3"
          stroke-linejoin="round"
        />
        <path d="M16 12V34.5" stroke="#D6D2CB" stroke-width="1.1" />
      </svg>
    </div>

    <div class="aj-garment-cell__info">
      <div class="aj-garment-cell__title" :title="title">{{ title }}</div>
      <div v-if="code || subtitle" class="aj-garment-cell__meta">
        <span v-if="code" class="aj-garment-cell__code aj-num">{{ code }}</span>
        <span v-if="subtitle" class="aj-garment-cell__sub">{{ subtitle }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
.aj-garment-cell {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.aj-garment-cell__thumb {
  width: 40px;
  height: 52px;
  border-radius: 8px;
  background-color: #f4f3f1;
  box-shadow: inset 0 0 0 1px var(--aj-line, #e6e3de);
  overflow: hidden;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.aj-garment-cell.is-compact .aj-garment-cell__thumb {
  width: 32px;
  height: 42px;
  border-radius: 6px;
}

.aj-garment-cell__img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.aj-garment-cell__placeholder {
  width: 72%;
  height: 72%;
}

.aj-garment-cell__info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.aj-garment-cell__title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
  line-height: 1.35;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.aj-garment-cell__meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  line-height: 1.3;
}

.aj-garment-cell__code {
  color: var(--aj-ink-2, #5f5a53);
}

.aj-garment-cell__sub {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
