<script setup lang="ts">
import { computed } from 'vue'

let sparkGradientSeq = 0

const props = withDefaults(
  defineProps<{
    data: number[]
    color?: string
    width?: number
    height?: number
    strokeWidth?: number
    fillOpacity?: number
    showEndDot?: boolean
    dark?: boolean
  }>(),
  {
    color: '#00A67E',
    width: 88,
    height: 28,
    strokeWidth: 1.85,
    fillOpacity: 0.16,
    showEndDot: true,
    dark: false,
  },
)

const gradientId = `aj-spark-grad-${++sparkGradientSeq}`

interface Point {
  x: number
  y: number
}

const resolvedColor = computed<string>(() => (props.dark ? '#FFFFFF' : props.color))
const resolvedFillOpacity = computed<number>(() => (props.dark ? 0.24 : props.fillOpacity))

const points = computed<Point[]>(() => {
  const clean = props.data.filter((v) => Number.isFinite(v))
  if (clean.length === 0) {
    return []
  }
  const padX = 5
  const padY = 5
  const innerW = Math.max(1, props.width - padX * 2)
  const innerH = Math.max(1, props.height - padY * 2)

  if (clean.length === 1) {
    return [
      { x: padX, y: padY + innerH / 2 },
      { x: props.width - padX, y: padY + innerH / 2 },
    ]
  }

  const minVal = Math.min(...clean)
  const maxVal = Math.max(...clean)
  const span = maxVal - minVal || 1

  return clean.map((val, idx) => ({
    x: padX + (innerW * idx) / (clean.length - 1),
    y: padY + innerH - ((val - minVal) / span) * innerH,
  }))
})

/**
 * Smooth Catmull-Rom to cubic Bezier curve — strictly zero jagged zig-zags.
 */
const linePath = computed<string>(() => {
  const pts = points.value
  if (pts.length < 2) {
    return ''
  }
  const first = pts[0]!
  let d = `M ${first.x.toFixed(2)} ${first.y.toFixed(2)}`
  const tension = 0.22

  for (let i = 0; i < pts.length - 1; i += 1) {
    const p0 = pts[Math.max(0, i - 1)]!
    const p1 = pts[i]!
    const p2 = pts[i + 1]!
    const p3 = pts[Math.min(pts.length - 1, i + 2)]!

    const cp1x = p1.x + (p2.x - p0.x) * tension
    const cp1y = p1.y + (p2.y - p0.y) * tension
    const cp2x = p2.x - (p3.x - p1.x) * tension
    const cp2y = p2.y - (p3.y - p1.y) * tension

    d += ` C ${cp1x.toFixed(2)} ${cp1y.toFixed(2)}, ${cp2x.toFixed(2)} ${cp2y.toFixed(2)}, ${p2.x.toFixed(2)} ${p2.y.toFixed(2)}`
  }
  return d
})

const areaPath = computed<string>(() => {
  const pts = points.value
  if (pts.length < 2 || !linePath.value) {
    return ''
  }
  const first = pts[0]!
  const last = pts[pts.length - 1]!
  const bottom = props.height - 1
  return `${linePath.value} L ${last.x.toFixed(2)} ${bottom.toFixed(2)} L ${first.x.toFixed(2)} ${bottom.toFixed(2)} Z`
})

const endPoint = computed<Point | null>(() => {
  const pts = points.value
  return pts.length > 0 ? (pts[pts.length - 1] ?? null) : null
})
</script>

<template>
  <svg
    class="aj-sparkline"
    :width="width"
    :height="height"
    :viewBox="`0 0 ${width} ${height}`"
    fill="none"
    aria-hidden="true"
    data-testid="aj-sparkline"
  >
    <defs>
      <linearGradient :id="gradientId" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" :stop-color="resolvedColor" :stop-opacity="resolvedFillOpacity" />
        <stop offset="100%" :stop-color="resolvedColor" stop-opacity="0" />
      </linearGradient>
    </defs>

    <path v-if="areaPath" :d="areaPath" :fill="`url(#${gradientId})`" />
    <path
      v-if="linePath"
      :d="linePath"
      :stroke="resolvedColor"
      :stroke-width="strokeWidth"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
    <circle
      v-if="showEndDot && endPoint"
      :cx="endPoint.x"
      :cy="endPoint.y"
      r="3.2"
      :fill="dark ? '#1C1D1F' : '#FFFFFF'"
      :stroke="resolvedColor"
      stroke-width="1.8"
    />
  </svg>
</template>

<style scoped>
.aj-sparkline {
  display: block;
  overflow: visible;
  flex-shrink: 0;
}
</style>
