<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'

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
    rawLabel: '实拍原图',
    candidateLabel: '锁纹理白底图',
    rawSha256: null,
  },
)

const compareMode = ref<'overlay' | 'split'>('overlay')
const overlayOpacity = ref<number>(50)
const splitPercent = ref<number>(50)
const rawImgError = ref<boolean>(false)
const candidateImgError = ref<boolean>(false)
const stageRef = ref<HTMLElement | null>(null)
const dragging = ref<boolean>(false)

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

const canRenderRawImg = computed<boolean>(() => isRenderableUrl(props.rawUrl) && !rawImgError.value)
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

function updateSplitFromClientX(clientX: number): void {
  const stage = stageRef.value
  if (!stage) {
    return
  }
  const rect = stage.getBoundingClientRect()
  if (rect.width <= 0) {
    return
  }
  const ratio = ((clientX - rect.left) / rect.width) * 100
  splitPercent.value = Math.round(Math.max(0, Math.min(100, ratio)))
}

function handlePointerMove(ev: PointerEvent): void {
  if (!dragging.value) {
    return
  }
  updateSplitFromClientX(ev.clientX)
}

function handlePointerUp(): void {
  dragging.value = false
  if (typeof window !== 'undefined') {
    window.removeEventListener('pointermove', handlePointerMove)
    window.removeEventListener('pointerup', handlePointerUp)
  }
}

function startSplitDrag(ev: PointerEvent): void {
  if (compareMode.value !== 'split') {
    return
  }
  dragging.value = true
  updateSplitFromClientX(ev.clientX)
  if (typeof window !== 'undefined') {
    window.addEventListener('pointermove', handlePointerMove)
    window.addEventListener('pointerup', handlePointerUp)
  }
}

onBeforeUnmount(() => {
  handlePointerUp()
})
</script>

<template>
  <div class="compare-shell" data-testid="image-overlay-compare">
    <div
      ref="stageRef"
      class="compare-stage"
      :class="{ 'is-split-mode': compareMode === 'split', 'is-dragging': dragging }"
    >
      <!-- 底层：实拍原图 (WORM 只读保险库) -->
      <div class="stage-layer stage-layer--raw" data-testid="compare-raw-layer">
        <img
          v-if="canRenderRawImg"
          :src="rawUrl || ''"
          :alt="rawLabel"
          class="stage-img"
          draggable="false"
          @error="rawImgError = true"
        />
        <div v-else class="stage-placeholder stage-placeholder--raw">
          <div class="placeholder-title">{{ rawLabel }}</div>
          <div class="placeholder-uri aj-mono">{{ rawUrl || '未归档实拍原图' }}</div>
          <div v-if="shortHash" class="placeholder-hash aj-mono">SHA-256: {{ shortHash }}</div>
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
          draggable="false"
          @error="candidateImgError = true"
        />
        <div v-else class="stage-placeholder stage-placeholder--candidate">
          <div class="placeholder-title">{{ candidateLabel }}</div>
          <div class="placeholder-uri aj-mono">{{ candidateUrl || '未提供白底图候选成品' }}</div>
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
            draggable="false"
            @error="candidateImgError = true"
          />
          <div v-else class="stage-placeholder stage-placeholder--candidate">
            <div class="placeholder-title">{{ candidateLabel }}</div>
            <div class="placeholder-uri aj-mono">{{ candidateUrl || '未提供白底图候选成品' }}</div>
          </div>
          <span class="corner-badge corner-badge--right">{{ candidateLabel }}</span>
        </div>

        <!-- 白色垂直分割线 + 38px 圆形拖拽柄 -->
        <div
          class="split-divider"
          :style="dividerStyle"
          data-testid="split-divider-bar"
          @pointerdown.prevent="startSplitDrag"
        >
          <button
            type="button"
            class="split-handle"
            aria-label="左右拖动对比分割线"
            @pointerdown.stop.prevent="startSplitDrag"
          >
            <span class="split-handle__arrows" aria-hidden="true">◀ ▶</span>
          </button>
        </div>
      </template>

      <!-- DESIGN.md 唯一允许使用毛玻璃的浮层：白底图对比画布底部浮动胶囊工具条 -->
      <div class="frosted-floating-bar" role="toolbar" aria-label="视觉对比浮动工具条">
        <div class="mode-pills" role="group" aria-label="视觉对比模式">
          <button
            type="button"
            class="mode-pill"
            :class="{ 'is-active': compareMode === 'split' }"
            data-testid="compare-mode-split"
            @click="compareMode = 'split'"
          >
            滑动比对
          </button>
          <button
            type="button"
            class="mode-pill"
            :class="{ 'is-active': compareMode === 'overlay' }"
            data-testid="compare-mode-overlay"
            @click="compareMode = 'overlay'"
          >
            叠影
          </button>
        </div>

        <span class="toolbar-sep" aria-hidden="true" />

        <div v-if="compareMode === 'overlay'" class="slider-control">
          <label for="overlay-opacity-range" class="slider-label">
            透明度 <strong class="aj-num">{{ overlayOpacity }}%</strong>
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
            分割线 <strong class="aj-num">{{ splitPercent }}%</strong>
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
    </div>
  </div>
</template>

<style scoped>
.compare-shell {
  display: flex;
  flex-direction: column;
}

.compare-stage {
  position: relative;
  height: 320px;
  border-radius: 14px;
  overflow: hidden;
  border: 1px solid var(--aj-line, #e6e3de);
  background: linear-gradient(90deg, #cbc2b5 0%, #dcd5ca 50%, #ffffff 50%, #ffffff 100%);
  user-select: none;
}

.compare-stage.is-dragging {
  cursor: ew-resize;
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
  padding: 20px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 6px;
}

.stage-placeholder--raw {
  background: linear-gradient(135deg, #e7e1d7 0%, #ded7cb 100%);
  color: var(--aj-ink, #1f1f1f);
}

.stage-placeholder--candidate {
  background-color: #ffffff;
  color: var(--aj-ink, #1f1f1f);
}

.placeholder-title {
  font-size: 14px;
  font-weight: 600;
}

.placeholder-uri {
  font-size: 11px;
  color: var(--aj-ink-2, #5f5a53);
  word-break: break-all;
  max-width: 85%;
}

.placeholder-hash {
  font-size: 11px;
  color: var(--aj-emerald-ink, #00785b);
  background-color: var(--aj-emerald-tint, #e0f5ef);
  padding: 2px 10px;
  border-radius: var(--aj-r-full, 9999px);
}

.corner-badge {
  position: absolute;
  top: 12px;
  padding: 4px 12px;
  border-radius: var(--aj-r-sm, 6px);
  font-size: 12px;
  font-weight: 500;
  pointer-events: none;
  box-shadow: var(--aj-e1);
}

.corner-badge--left {
  left: 12px;
  background-color: rgba(255, 255, 255, 0.92);
  color: var(--aj-ink, #1f1f1f);
}

.corner-badge--right {
  right: 12px;
  background-color: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink, #1f1f1f);
}

/* 白色垂直分割线 + 38px 圆形拖拽柄 */
.split-divider {
  position: absolute;
  top: 0;
  bottom: 0;
  width: 2px;
  margin-left: -1px;
  background-color: #ffffff;
  box-shadow: 0 0 12px rgba(28, 29, 31, 0.32);
  cursor: ew-resize;
  z-index: 3;
}

.split-handle {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  width: 38px;
  height: 38px;
  border-radius: 50%;
  border: 2px solid #ffffff;
  background-color: #ffffff;
  color: var(--aj-ink, #1f1f1f);
  box-shadow: var(--aj-e3);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: ew-resize;
  padding: 0;
  transition: transform var(--aj-dur-press, 100ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.split-handle:active {
  transform: translate(-50%, -50%) scale(0.95);
}

.split-handle__arrows {
  font-size: 10px;
  letter-spacing: 2px;
  line-height: 1;
}

/* 唯一允许毛玻璃的浮动底部胶囊工具条 */
.frosted-floating-bar {
  position: absolute;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  z-index: 4;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  padding: 5px 12px 5px 6px;
  border-radius: var(--aj-r-full, 9999px);
  background: rgba(28, 29, 31, 0.78);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border: 1px solid rgba(255, 255, 255, 0.14);
  box-shadow: var(--aj-e3);
  color: #ffffff;
  max-width: calc(100% - 24px);
}

.mode-pills {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}

.mode-pill {
  height: 28px;
  padding: 0 12px;
  border: none;
  border-radius: var(--aj-r-full, 9999px);
  background: transparent;
  color: rgba(255, 255, 255, 0.78);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1)),
    color var(--aj-dur-state, 240ms) var(--aj-ease-standard, cubic-bezier(0.2, 0, 0, 1));
}

.mode-pill:hover {
  color: #ffffff;
}

.mode-pill.is-active {
  background-color: rgba(255, 255, 255, 0.18);
  color: #ffffff;
  font-weight: 600;
}

.toolbar-sep {
  width: 1px;
  height: 16px;
  background-color: rgba(255, 255, 255, 0.22);
  flex-shrink: 0;
}

.slider-control {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.slider-label {
  font-size: 12px;
  color: rgba(255, 255, 255, 0.86);
  white-space: nowrap;
}

.range-input {
  width: 112px;
  accent-color: #ffffff;
  cursor: pointer;
}
</style>
