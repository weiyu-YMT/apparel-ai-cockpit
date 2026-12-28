import * as echarts from 'echarts/core'
import type { ECBasicOption } from 'echarts/types/dist/shared'
import { prefersReducedMotion } from '@/composables/useAtelierMotion'

/**
 * Atelier Jewel v2 Jewel Data Palette (ordered per DESIGN.md)
 * Max 4 distinct jewel hues per chart; overflow merges into #D6D2CB.
 */
export const AJ_JEWEL_PALETTE = [
  '#2D5BFF', // cobalt
  '#FF6B2C', // tangerine
  '#00A67E', // emerald
  '#7B5CFF', // violet
  '#E8458B', // fuchsia
  '#FFB800', // sun
] as const

/**
 * Fixed 4-channel chart series mapping (strictly 天猫 / 抖音 / 视频号 / 小红书 — zero JD).
 */
export const AJ_CHANNEL_CHART_COLORS: Record<
  'TMALL' | 'DOUYIN' | 'WECHAT_VIDEO' | 'XIAOHONGSHU',
  string
> = {
  TMALL: '#FF6B2C',
  DOUYIN: '#E8458B',
  WECHAT_VIDEO: '#2D5BFF',
  XIAOHONGSHU: '#7B5CFF',
}

export function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace('#', '').trim()
  if (clean.length !== 6) {
    return hex
  }
  const num = Number.parseInt(clean, 16)
  if (Number.isNaN(num)) {
    return hex
  }
  const r = (num >> 16) & 255
  const g = (num >> 8) & 255
  const b = num & 255
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

/**
 * Vertical top-to-bottom bar gradient (default 100% -> 82% opacity per DESIGN.md).
 */
export function buildAjBarGradient(
  hex: string,
  topOpacity = 1,
  bottomOpacity = 0.82,
): echarts.graphic.LinearGradient {
  return new echarts.graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: hexToRgba(hex, topOpacity) },
    { offset: 1, color: hexToRgba(hex, bottomOpacity) },
  ])
}

export interface AjSmoothLineSeriesInput {
  name: string
  data: Array<number | null>
  color: string
  yAxisIndex?: number
  areaOpacity?: number
  showSymbol?: boolean
  lineWidth?: number
  label?: Record<string, unknown>
  markLine?: Record<string, unknown>
}

/**
 * Smooth cubic line series (`smooth: 0.4`, rounded caps, white-core jewel dot, soft area fade).
 */
export function buildAjSmoothLineSeries(input: AjSmoothLineSeriesInput): Record<string, unknown> {
  const areaAlpha = input.areaOpacity ?? 0.16
  return {
    name: input.name,
    type: 'line',
    yAxisIndex: input.yAxisIndex ?? 0,
    data: input.data,
    smooth: 0.4,
    showSymbol: input.showSymbol ?? false,
    symbol: 'circle',
    symbolSize: 8,
    itemStyle: {
      color: '#FFFFFF',
      borderColor: input.color,
      borderWidth: 2,
    },
    lineStyle: {
      width: input.lineWidth ?? 2.5,
      color: input.color,
      cap: 'round',
      join: 'round',
    },
    areaStyle:
      areaAlpha > 0
        ? {
            color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
              { offset: 0, color: hexToRgba(input.color, areaAlpha) },
              { offset: 1, color: hexToRgba(input.color, 0) },
            ]),
          }
        : undefined,
    ...(input.label ? { label: input.label } : {}),
    ...(input.markLine ? { markLine: input.markLine } : {}),
  }
}

/**
 * Charcoal hero tooltip matching DESIGN.md (`#1C1D1F`, `10px` radius, `e3` shadow).
 */
export function buildAjTooltip(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    trigger: 'axis',
    backgroundColor: '#1C1D1F',
    borderWidth: 0,
    padding: [10, 12],
    textStyle: {
      color: '#FFFFFF',
      fontSize: 13,
    },
    extraCssText: 'border-radius:10px;box-shadow:0 12px 32px rgba(31,31,31,.14);',
    ...overrides,
  }
}

/**
 * Non-mutating merge of Atelier Jewel animation & tooltip defaults into any ECharts option.
 */
export function applyAjChartDefaults(option: ECBasicOption): ECBasicOption {
  const reduced = prefersReducedMotion()
  const baseTooltip =
    option.tooltip && typeof option.tooltip === 'object' && !Array.isArray(option.tooltip)
      ? {
          ...buildAjTooltip(),
          ...(option.tooltip as Record<string, unknown>),
        }
      : option.tooltip

  return {
    color: [...AJ_JEWEL_PALETTE],
    animationDuration: reduced ? 0 : 700,
    animationEasing: 'cubicOut',
    animationDurationUpdate: reduced ? 0 : 450,
    animationEasingUpdate: 'cubicOut',
    ...option,
    ...(baseTooltip ? { tooltip: baseTooltip } : {}),
  }
}
