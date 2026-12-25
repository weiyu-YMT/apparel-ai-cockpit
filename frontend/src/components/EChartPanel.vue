<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, FunnelChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  TooltipComponent,
} from 'echarts/components'
import { SVGRenderer } from 'echarts/renderers'
import type { ECBasicOption } from 'echarts/types/dist/shared'

echarts.use([
  BarChart,
  LineChart,
  FunnelChart,
  GridComponent,
  LegendComponent,
  MarkLineComponent,
  TitleComponent,
  TooltipComponent,
  SVGRenderer,
])

const props = withDefaults(
  defineProps<{
    option: ECBasicOption | null
    height?: string
    loading?: boolean
    emptyText?: string
    testId?: string
  }>(),
  {
    height: '300px',
    loading: false,
    emptyText: '暂无可视化图表数据',
    testId: 'echart-panel',
  },
)

const containerRef = ref<HTMLElement | null>(null)
const chartReady = ref<boolean>(false)
let chartInstance: echarts.ECharts | null = null
let resizeObserver: ResizeObserver | null = null

const hasOption = computed<boolean>(() => Boolean(props.option))

function renderChart(): void {
  if (!containerRef.value || !props.option) {
    return
  }
  try {
    if (!chartInstance) {
      chartInstance = echarts.init(containerRef.value, undefined, {
        renderer: 'svg',
        width: containerRef.value.clientWidth || 560,
        height: containerRef.value.clientHeight || Number.parseInt(props.height, 10) || 300,
      })
    }
    chartInstance.setOption(props.option, { notMerge: true })
    chartReady.value = true
  } catch {
    // 兜底保护：无图形上下文环境下保持安全退化不抛未捕获异常
    chartReady.value = false
  }
}

function handleResize(): void {
  if (chartInstance && containerRef.value) {
    const w = containerRef.value.clientWidth
    const h = containerRef.value.clientHeight
    if (w > 0 && h > 0) {
      chartInstance.resize({ width: w, height: h })
    }
  }
}

onMounted(() => {
  renderChart()
  if (typeof ResizeObserver !== 'undefined' && containerRef.value) {
    resizeObserver = new ResizeObserver(() => {
      handleResize()
    })
    resizeObserver.observe(containerRef.value)
  } else if (typeof window !== 'undefined') {
    window.addEventListener('resize', handleResize)
  }
})

watch(
  () => props.option,
  () => {
    renderChart()
  },
  { deep: true },
)

onBeforeUnmount(() => {
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  } else if (typeof window !== 'undefined') {
    window.removeEventListener('resize', handleResize)
  }
  if (chartInstance) {
    chartInstance.dispose()
    chartInstance = null
  }
})
</script>

<template>
  <div
    class="echart-panel"
    :style="{ height: props.height }"
    :data-testid="props.testId"
    :data-chart-ready="chartReady ? 'true' : 'false'"
  >
    <div v-if="props.loading" class="echart-overlay">图表加载中...</div>
    <div v-else-if="!hasOption" class="echart-overlay">{{ props.emptyText }}</div>
    <div ref="containerRef" class="echart-canvas" />
  </div>
</template>

<style scoped>
.echart-panel {
  position: relative;
  width: 100%;
  min-height: 220px;
}

.echart-canvas {
  width: 100%;
  height: 100%;
}

.echart-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #64748b;
  font-size: 13px;
  background: rgba(248, 250, 252, 0.72);
  z-index: 2;
  border-radius: 8px;
}
</style>
