<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    rawUrl?: string | null
    candidateUrl?: string | null
    rawLabel?: string
    candidateLabel?: string
    rawSha256?: string | null
  }>(),
  {
    rawUrl: '',
    candidateUrl: '',
    rawLabel: '实拍原图 (WORM 只读底片)',
    candidateLabel: '白底图候选成品',
    rawSha256: null,
  },
)

const compareMode = ref<'overlay' | 'split'>('overlay')
const overlayOpacity = ref<number>(50)
const splitPercent = ref<number>(50)
const rawImgError = ref<boolean>(false)
const candidateImgError = ref<boolean>(false)

watch(
  () => props.rawUrl,
  () => {
    rawImgError.value = false
  },
)

watch(
  () => props.candidateUrl,
  () => {
    candidateImgError.value = false
  },
)

const isRenderableUrl = (url?: string | null): boolean => {
  if (!url) {
    return false
  }
  const trimmed = url.trim()
  return (
    trimmed.startsWith('http://') ||
    trimmed.startsWith('https://') ||
    trimmed.startsWith('data:image/') ||
    trimmed.startsWith('blob:') ||
    trimmed.startsWith('/')
  )
}

const canRenderRawImg = computed<boolean>(
  () => isRenderableUrl(props.rawUrl) && !rawImgError.value,
)
const canRenderCandidateImg = computed<boolean>(
  () => isRenderableUrl(props.candidateUrl) && !candidateImgError.value,
)

const shortHash = computed<string>(() => {
  if (!props.rawSha256) {
    return ''
  }
  return props.rawSha256.length > 16
    ? `${props.rawSha256.slice(0, 12)}…${props.rawSha256.slice(-4)}`
    : props.rawSha256
})

const overlayLayerStyle = computed<Record<string, string>>(() => ({
  opacity: String(Math.max(0, Math.min(100, overlayOpacity.value)) / 100),
}))

const splitLayerStyle = computed<Record<string, string>>(() => {
  const pct = Math.max(0, Math.min(100, splitPercent.value))
  return {
    clipPath: `inset(0 0 0 ${pct}%)`,
  }
})

const dividerStyle = computed<Record<string, string>>(() => ({
  left: `${Math.max(0, Math.min(100, splitPercent.value))}%`,
}))
</script>

<template>
  <div class="compare-shell" data-testid="image-overlay-compare">
    <div class="compare-toolbar">
      <div class="mode-buttons" role="group" aria-label="视觉对比模式">
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': compareMode === 'overlay' }"
          data-testid="compare-mode-overlay"
          @click="compareMode = 'overlay'"
        >
          叠影透明度比对
        </button>
        <button
          type="button"
          class="mode-btn"
          :class="{ 'is-active': compareMode === 'split' }"
          data-testid="compare-mode-split"
          @click="compareMode = 'split'"
        >
          左右卷帘分屏
        </button>
      </div>

      <div v-if="compareMode === 'overlay'" class="slider-control">
        <label for="overlay-opacity-range" class="slider-label">
          成品叠影透明度：<strong class="mono">{{ overlayOpacity }}%</strong>
        </label>
        <input
          id="overlay-opacity-range"
          v-model.number="overlayOpacity"
          type="range"
          min="0"
          max="100"
          step="1"
          class="range-input"
          data-testid="overlay-opacity-slider"
        />
      </div>

      <div v-else class="slider-control">
        <label for="split-curtain-range" class="slider-label">
          卷帘分割线：<strong class="mono">{{ splitPercent }}%</strong>
        </label>
        <input
          id="split-curtain-range"
          v-model.number="splitPercent"
          type="range"
          min="0"
          max="100"
          step="1"
          class="range-input"
          data-testid="split-curtain-slider"
        />
      </div>
    </div>

    <div class="compare-stage">
      <!-- 底层：实拍原图 (WORM 只读保险库) -->
      <div class="stage-layer stage-layer--raw" data-testid="compare-raw-layer">
        <img
          v-if="canRenderRawImg"
          :src="rawUrl || ''"
          :alt="rawLabel"
          class="stage-img"
          @error="rawImgError = true"
        />
        <div v-else class="stage-placeholder stage-placeholder--raw">
          <div class="placeholder-title">{{ rawLabel }}</div>
          <div class="placeholder-uri mono">{{ rawUrl || '未归档实拍原图' }}</div>
          <div v-if="shortHash" class="placeholder-hash mono">SHA-256: {{ shortHash }}</div>
        </div>
        <span class="corner-badge corner-badge--left">{{ rawLabel }}</span>
      </div>

      <!-- 顶层：白底图候选成品（叠影透明度或左右卷帘） -->
      <div
        v-if="compareMode === 'overlay'"
        class="stage-layer stage-layer--candidate"
        :style="overlayLayerStyle"
        data-testid="overlay-candidate-layer"
      >
        <img
          v-if="canRenderCandidateImg"
          :src="candidateUrl || ''"
          :alt="candidateLabel"
          class="stage-img"
          @error="candidateImgError = true"
        />
        <div v-else class="stage-placeholder stage-placeholder--candidate">
          <div class="placeholder-title">{{ candidateLabel }}</div>
          <div class="placeholder-uri mono">{{ candidateUrl || '未提供白底图候选成品' }}</div>
        </div>
        <span class="corner-badge corner-badge--right">{{ candidateLabel }}</span>
      </div>

      <template v-else>
        <div
          class="stage-layer stage-layer--candidate"
          :style="splitLayerStyle"
          data-testid="split-candidate-layer"
        >
          <img
            v-if="canRenderCandidateImg"
            :src="candidateUrl || ''"
            :alt="candidateLabel"
            class="stage-img"
            @error="candidateImgError = true"
          />
          <div v-else class="stage-placeholder stage-placeholder--candidate">
            <div class="placeholder-title">{{ candidateLabel }}</div>
            <div class="placeholder-uri mono">{{ candidateUrl || '未提供白底图候选成品' }}</div>
          </div>
          <span class="corner-badge corner-badge--right">{{ candidateLabel }}</span>
        </div>
        <div class="split-divider" :style="dividerStyle" data-testid="split-divider-bar" />
      </template>
    </div>
  </div>
</template>

<style scoped>
.compare-shell {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px;
  border-radius: 10px;
  border: 1px solid #cbd5e1;
  background: #f8fafc;
}

.compare-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.mode-buttons {
  display: inline-flex;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  overflow: hidden;
  background: #ffffff;
}

.mode-btn {
  border: none;
  background: transparent;
  padding: 5px 11px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
  cursor: pointer;
}

.mode-btn.is-active {
  background: #1d4ed8;
  color: #ffffff;
}

.slider-control {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 210px;
  justify-content: flex-end;
}

.slider-label {
  font-size: 12px;
  color: #334155;
  white-space: nowrap;
}

.range-input {
  width: 150px;
  accent-color: #1d4ed8;
}

.compare-stage {
  position: relative;
  height: 220px;
  border-radius: 8px;
  overflow: hidden;
  border: 1px solid #cbd5e1;
  background: repeating-conic-gradient(#f1f5f9 0% 25%, #ffffff 0% 50%) 50% / 16px 16px;
}

.stage-layer {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.stage-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.stage-placeholder {
  width: 100%;
  height: 100%;
  padding: 18px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 6px;
}

.stage-placeholder--raw {
  background: linear-gradient(135deg, #eff6ff 0%, #e0f2fe 100%);
  color: #1e3a8a;
}

.stage-placeholder--candidate {
  background: linear-gradient(135deg, #ffffff 0%, #f8fafc 100%);
  color: #0f172a;
}

.placeholder-title {
  font-size: 13px;
  font-weight: 700;
}

.placeholder-uri {
  font-size: 11px;
  color: #475569;
  word-break: break-all;
  max-width: 90%;
}

.placeholder-hash {
  font-size: 11px;
  color: #0f766e;
  background: #ccfbf1;
  padding: 2px 8px;
  border-radius: 999px;
}

.corner-badge {
  position: absolute;
  top: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  pointer-events: none;
}

.corner-badge--left {
  left: 8px;
  background: rgba(15, 23, 42, 0.78);
  color: #ffffff;
}

.corner-badge--right {
  right: 8px;
  background: rgba(29, 78, 216, 0.85);
  color: #ffffff;
}

.split-divider {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  background: #1d4ed8;
  box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.9);
  pointer-events: none;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}
</style>
