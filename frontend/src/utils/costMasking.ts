/**
 * RULE-036 采购成本与供应商条款 9 个敏感字段权威清单
 * 与 backend/app/core/desensitize.py COST_SENSITIVE_KEYS 保持 1:1 严格对齐
 */
export const RULE036_COST_KEYS = [
  'unit_cost_price',
  'total_order_amount',
  'hist_price_diff_rate',
  'coop_mode_snapshot',
  'settlement_terms_json',
  'deduction_amount',
  'cost_price',
  'supplier_quote',
  'rebate_terms',
] as const

export const RULE036_COST_KEY_SET: ReadonlySet<string> = new Set<string>(RULE036_COST_KEYS)

export interface SmartBizTableColumn {
  prop: string
  label: string
  width?: string | number
  minWidth?: string | number
  fixed?: boolean | 'left' | 'right'
  align?: 'left' | 'center' | 'right'
  sortable?: boolean | 'custom'
  showOverflowTooltip?: boolean
  /** 显式标记为成本/结算敏感列；即使 prop 不在 9 键内也会在 maskCostPrice=true 时物理移除 */
  sensitiveCost?: boolean
  /** 可选列级权限码控制 */
  permCode?: string | string[]
  slotName?: string
  formatter?: (row: Record<string, unknown>, value: unknown) => string
}

/**
 * 判断字段名（支持嵌套路径如 `procurement.unit_cost_price`）是否命中 RULE-036 成本敏感键
 */
export function isSensitiveCostProp(prop: string): boolean {
  if (!prop) {
    return false
  }
  const trimmed = prop.trim()
  if (RULE036_COST_KEY_SET.has(trimmed)) {
    return true
  }
  const segments = trimmed.split('.')
  return segments.some((segment) => RULE036_COST_KEY_SET.has(segment))
}

/**
 * 根据 maskCostPrice 与列权限码，物理过滤并返回允许渲染的列定义数组
 */
export function filterVisibleColumns(
  columns: readonly SmartBizTableColumn[],
  maskCostPrice: boolean,
  hasPerm?: (code: string | string[]) => boolean,
): SmartBizTableColumn[] {
  return columns.filter((col) => {
    if (maskCostPrice && (col.sensitiveCost === true || isSensitiveCostProp(col.prop))) {
      return false
    }
    if (col.permCode && hasPerm && !hasPerm(col.permCode)) {
      return false
    }
    return true
  })
}
