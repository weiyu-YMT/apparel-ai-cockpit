import { getCurrentInstance } from 'vue'
import type { LocationQuery, Router } from 'vue-router'

export interface FlowTarget {
  label: string
  path: string
  query: Record<string, string>
}

interface RouterAwareProxy {
  $router?: Router
  $route?: {
    path?: string
    fullPath?: string
    query?: LocationQuery
  }
}

/**
 * Router-safe cross-page flow helper.
 * Accesses $router/$route via getCurrentInstance().proxy so views mounted directly
 * in unit tests WITHOUT vue-router installed NEVER throw!
 */
export function useCrossPageFlow() {
  const instance = getCurrentInstance()

  function getProxy(): RouterAwareProxy | null {
    return (instance?.proxy as RouterAwareProxy | null) ?? null
  }

  async function goToFlow(
    path: string,
    query?: Record<string, string | number | undefined | null>,
  ): Promise<void> {
    const router = getProxy()?.$router
    if (!router || !path) {
      return
    }
    const cleanQuery: Record<string, string> = {}
    if (query) {
      for (const [key, val] of Object.entries(query)) {
        if (val !== undefined && val !== null && String(val).trim() !== '') {
          cleanQuery[key] = String(val).trim()
        }
      }
    }
    try {
      await router.push(
        Object.keys(cleanQuery).length > 0 ? { path, query: cleanQuery } : { path },
      )
    } catch {
      // Ignore redundant navigation or router teardown errors
    }
  }

  function readFlowQuery(): Record<string, string> {
    const rawQuery = getProxy()?.$route?.query
    if (!rawQuery || typeof rawQuery !== 'object') {
      return {}
    }
    const result: Record<string, string> = {}
    for (const [key, val] of Object.entries(rawQuery)) {
      if (Array.isArray(val)) {
        const first = val.find((item): item is string => typeof item === 'string' && item.trim() !== '')
        if (first) {
          result[key] = first.trim()
        }
      } else if (typeof val === 'string' && val.trim() !== '') {
        result[key] = val.trim()
      }
    }
    return result
  }

  return {
    goToFlow,
    readFlowQuery,
  }
}

/**
 * Maps an alert ticket's rule_code / entity to its upstream operational page so
 * executives and managers can jump straight from PAGE-001 / PAGE-003 into action.
 */
export function resolveAlertSourceRoute(
  ruleCode?: string | null,
  entityType?: string | null,
  entityKey?: string | null,
): FlowTarget | null {
  const rule = (ruleCode || '').trim().toUpperCase()
  const type = (entityType || '').trim().toUpperCase()
  const key = (entityKey || '').trim()

  const withKey = (paramName: string): Record<string, string> => (key ? { [paramName]: key } : {})

  // Product master & washcare
  if (rule === 'CHK-001' || rule === 'CHK-002' || rule === 'CHK-055') {
    return { label: '去商品主档', path: '/products/master', query: withKey('spu') }
  }
  // Visual assets & color fidelity
  if (rule === 'CHK-031' || rule === 'CHK-032' || rule === 'CHK-033') {
    return { label: '去视觉工作台', path: '/visual/packages', query: withKey('spu') }
  }
  // Channel listing precheck
  if (rule === 'CHK-003' || rule === 'CHK-025' || rule === 'CHK-027') {
    return { label: '去上架流水线', path: '/listings/pipeline', query: withKey('spu') }
  }
  // Price, promo, live script & banner risk compliance
  if (
    rule === 'CHK-008' ||
    rule === 'CHK-011' ||
    rule === 'CHK-017' ||
    rule === 'CHK-018' ||
    rule === 'CHK-019' ||
    rule === 'CHK-020' ||
    rule === 'CHK-021' ||
    rule === 'CHK-022'
  ) {
    return { label: '去风控中心', path: '/risk/compliance', query: withKey('spu') }
  }
  // Inventory, overdue orders, traffic & high returns
  if (rule === 'CHK-006' || rule === 'CHK-048') {
    return {
      label: '去库存台',
      path: '/ops/inventory-orders',
      query: { tab: 'inventory', ...withKey('spu') },
    }
  }
  if (rule === 'CHK-007') {
    return {
      label: '去待发催单',
      path: '/ops/inventory-orders',
      query: { tab: 'orders', ...withKey('order') },
    }
  }
  if (rule === 'CHK-009' || rule === 'CHK-010') {
    return {
      label: '去流量退货归因',
      path: '/ops/inventory-orders',
      query: { tab: 'monitor', ...withKey('spu') },
    }
  }
  // Reviews, work progress & knowledge SOP
  if (rule === 'CHK-005' || rule === 'CHK-013' || rule === 'CHK-014') {
    return { label: '去洞察与进度', path: '/ops/insight-progress', query: withKey('keyword') }
  }
  // Procurement & price comparison
  if (rule === 'CHK-044' || rule === 'CHK-045' || rule === 'CHK-046' || rule === 'CHK-047') {
    return { label: '去采购工作台', path: '/procurement/workbench', query: withKey('po') }
  }
  // CS defect dual-loop
  if (rule === 'CHK-036') {
    return {
      label: '去客服品控闭环',
      path: '/cs/assistant',
      query: { mode: 'modeB', ...withKey('spu') },
    }
  }
  // Samples
  if (rule === 'CHK-NEW2') {
    return { label: '去样衣台账', path: '/samples', query: withKey('sample_code') }
  }
  // Supplier admission & incidents
  if (rule === 'CHK-NEW1') {
    return { label: '去供应商台账', path: '/suppliers', query: withKey('keyword') }
  }
  // Live schedule admission
  if (rule === 'CHK-054') {
    return { label: '去直播排期', path: '/live-schedules', query: withKey('schedule') }
  }
  // Reports / ROI
  if (rule === 'SUM-012' || rule === 'SUM-015' || rule === 'SUM-016') {
    const tab = rule === 'SUM-015' ? 'competitor' : rule === 'SUM-016' ? 'ad-roi' : 'sales'
    return { label: '去经营报表', path: '/reports', query: { tab } }
  }

  // Fallback by entityType
  if (type === 'PO' || type === 'PURCHASE_ORDER') {
    return { label: '去采购工作台', path: '/procurement/workbench', query: withKey('po') }
  }
  if (type === 'SUPPLIER') {
    return { label: '去供应商台账', path: '/suppliers', query: withKey('keyword') }
  }
  if (type === 'SAMPLE') {
    return { label: '去样衣台账', path: '/samples', query: withKey('sample_code') }
  }
  if (type === 'SPU' || type === 'SKU') {
    return { label: '去商品主档', path: '/products/master', query: withKey('spu') }
  }

  return null
}

/**
 * Formats ISO timestamps (`2026-12-28T22:07:22.123456+08:00`) into crisp `12-28 22:07`.
 */
export function formatHumanTime(val?: string | null): string {
  if (!val) {
    return '—'
  }
  const trimmed = String(val).trim()
  if (!trimmed) {
    return '—'
  }
  const isoMatch = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(trimmed)
  if (isoMatch) {
    return `${isoMatch[2]}-${isoMatch[3]} ${isoMatch[4]}:${isoMatch[5]}`
  }
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(trimmed)
  if (dateOnlyMatch) {
    return `${dateOnlyMatch[2]}-${dateOnlyMatch[3]}`
  }
  return trimmed
}

const CYCLE_LABELS: Record<string, string> = {
  MONTHLY_30: '月结 30 天',
  MONTHLY_45: '月结 45 天',
  MONTHLY_60: '月结 60 天',
  NET_15: '货到 15 天结',
  NET_30: '月结 30 天',
  NET_45: '月结 45 天',
  NET_60: '月结 60 天',
  COD: '货到付款',
  PREPAY: '款到发货',
  PREPAID: '预付全款',
}

function formatPercentRate(raw: unknown): string | null {
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    const pct = raw > 0 && raw <= 1 ? Math.round(raw * 100) : Math.round(raw)
    return `${pct}%`
  }
  if (typeof raw === 'string' && raw.trim()) {
    const cleaned = raw.trim()
    if (cleaned.endsWith('%')) {
      return cleaned
    }
    const num = Number(cleaned)
    if (!Number.isNaN(num)) {
      const pct = num > 0 && num <= 1 ? Math.round(num * 100) : Math.round(num)
      return `${pct}%`
    }
    return cleaned
  }
  return null
}

/**
 * Formats settlement terms (object or JSON string) into readable Chinese such as
 * `月结 30 天 · 定金 30%`, never dumping raw JSON strings in tables.
 */
export function formatHumanSettlement(val: unknown): string {
  if (val === null || val === undefined || val === '') {
    return '—'
  }
  let parsed: unknown = val
  if (typeof val === 'string') {
    const trimmed = val.trim()
    if (!trimmed) {
      return '—'
    }
    if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) {
      return trimmed
    }
    try {
      parsed = JSON.parse(trimmed)
    } catch {
      return trimmed
    }
  }

  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    return String(parsed)
  }

  const obj = parsed as Record<string, unknown>
  const parts: string[] = []

  const cycleRaw = obj.cycle ?? obj.settlement_cycle ?? obj.pay_cycle ?? obj.mode ?? obj.method
  if (typeof cycleRaw === 'string' && cycleRaw.trim()) {
    const upper = cycleRaw.trim().toUpperCase()
    parts.push(CYCLE_LABELS[upper] ?? cycleRaw.trim())
  } else if (typeof obj.payment_days === 'number' && obj.payment_days > 0) {
    parts.push(`账期 ${obj.payment_days} 天`)
  } else if (typeof obj.days === 'number' && obj.days > 0) {
    parts.push(`账期 ${obj.days} 天`)
  }

  const depositPct = formatPercentRate(obj.deposit_rate ?? obj.deposit_pct ?? obj.prepay_rate)
  if (depositPct) {
    parts.push(`定金 ${depositPct}`)
  }

  const balancePct = formatPercentRate(obj.balance_rate ?? obj.final_rate)
  if (balancePct && !depositPct) {
    parts.push(`尾款 ${balancePct}`)
  }

  if (typeof obj.rebate === 'string' && obj.rebate.trim()) {
    parts.push(`返点 ${obj.rebate.trim()}`)
  } else if (typeof obj.note === 'string' && obj.note.trim()) {
    parts.push(obj.note.trim())
  } else if (typeof obj.remark === 'string' && obj.remark.trim()) {
    parts.push(obj.remark.trim())
  }

  if (parts.length > 0) {
    return parts.join(' · ')
  }

  const fallbackPairs = Object.entries(obj)
    .filter(([, v]) => v !== null && v !== undefined && String(v).trim() !== '')
    .slice(0, 3)
    .map(([k, v]) => `${k}: ${String(v)}`)
  return fallbackPairs.length > 0 ? fallbackPairs.join(' · ') : '—'
}
