/**
 * 中国服装行业合规标准、GB 18401 安全类别与 GB/T 29862 纤维成分前端确定性校验工具
 * 与 backend/app/rules/apparel_standards.py 保持 1:1 严格对齐
 */

import type { OriginType, SafetyCategory, SkinContactType } from '@/api/products'

export interface FabricFiberItem {
  name: string
  pct: number | string
}

export interface FabricPartComposition {
  part: string
  fibers: FabricFiberItem[]
}

export const ACTIVE_EXEC_STANDARDS: Readonly<Record<string, string>> = {
  'GB 18401-2010': '国家纺织产品基本安全技术规范',
  'GB 31701-2015': '婴幼儿及儿童纺织产品安全技术规范',
  'GB/T 2660-2017': '衬衫',
  'GB/T 2662-2017': '棉服装',
  'GB/T 2664-2017': '男西服、大衣',
  'GB/T 2665-2017': '女西服、大衣',
  'GB/T 2666-2017': '西裤',
  'GB/T 14272-2021': '羽绒服装',
  'GB/T 18132-2016': '丝绸服装',
  'GB/T 22849-2024': '针织T恤衫',
  'GB/T 22853-2019': '针织运动服',
  'GB/T 29862-2013': '纺织品 纤维含量的标识',
  'FZ/T 43015-2021': '桑蚕丝针织服装',
  'FZ/T 73005-2021': '低含毛混纺及仿毛针织品',
  'FZ/T 73009-2021': '羊绒针织品',
  'FZ/T 73018-2021': '毛针织品',
  'FZ/T 73020-2019': '针织休闲服装',
  'FZ/T 73024-2014': '化纤针织内衣',
  'FZ/T 73026-2014': '针织裙、裙套',
  'FZ/T 81004-2022': '连衣裙、裙套',
  'FZ/T 81006-2017': '牛仔服装',
  'FZ/T 81007-2022': '单、夹服装',
  'FZ/T 81008-2021': '茄克衫',
  'FZ/T 81010-2018': '风衣',
  'QB/T 1615-2018': '皮革服装',
}

export const DEPRECATED_EXEC_STANDARDS: Readonly<Record<string, string>> = {
  'GB 18401-2003': 'GB 18401-2010',
  'GB/T 2660-2008': 'GB/T 2660-2017',
  'GB/T 2662-2008': 'GB/T 2662-2017',
  'GB/T 2664-2009': 'GB/T 2664-2017',
  'GB/T 2665-2009': 'GB/T 2665-2017',
  'GB/T 2666-2009': 'GB/T 2666-2017',
  'GB/T 14272-2011': 'GB/T 14272-2021',
  'GB/T 22849-2014': 'GB/T 22849-2024',
  'FZ/T 73005-2012': 'FZ/T 73005-2021',
  'FZ/T 73009-2009': 'FZ/T 73009-2021',
  'FZ/T 73018-2012': 'FZ/T 73018-2021',
  'FZ/T 81004-2012': 'FZ/T 81004-2022',
  'FZ/T 81007-2012': 'FZ/T 81007-2022',
  'FZ/T 81008-2011': 'FZ/T 81008-2021',
  'FZ/T 81010-2009': 'FZ/T 81010-2018',
}

export const GB18401_ALLOWED_SAFETY_CLASSES: Readonly<Record<SkinContactType, readonly SafetyCategory[]>> = {
  INFANT: ['A'],
  DIRECT_SKIN: ['A', 'B'],
  NON_DIRECT: ['A', 'B', 'C'],
}

export const ACADEMIC_FIBER_NAMES: readonly string[] = [
  '绵羊毛',
  '山羊绒',
  '马海毛',
  '羊驼毛',
  '骆驼绒',
  '牦牛绒',
  '兔毛',
  '桑蚕丝',
  '柞蚕丝',
  '棉',
  '亚麻',
  '苎麻',
  '大麻',
  '聚酯纤维',
  '锦纶',
  '聚酰胺纤维',
  '粘纤',
  '粘胶纤维',
  '莱赛尔',
  '莫代尔',
  '氨纶',
  '聚氨酯弹性纤维',
  '腈纶',
  '聚丙烯腈纤维',
  '醋酯纤维',
  '三醋酯纤维',
  '铜氨纤维',
  '再生纤维素纤维',
  '聚乳酸纤维',
  '白鹅绒',
  '灰鹅绒',
  '白鸭绒',
  '灰鸭绒',
  '鹅绒',
  '鸭绒',
  '金属纤维',
  '其他纤维',
]

export const ACADEMIC_FIBER_SET: ReadonlySet<string> = new Set(ACADEMIC_FIBER_NAMES)

export const COLLOQUIAL_FIBER_ALIASES: Readonly<Record<string, string>> = {
  涤纶: '聚酯纤维',
  冰丝: '粘纤 或 莱赛尔',
  牛奶丝: '聚酯纤维 或 再生蛋白纤维',
  尼龙: '锦纶',
  天丝: '莱赛尔',
  人造棉: '粘纤',
  人棉: '粘纤',
  人丝: '粘纤',
  人造丝: '粘纤',
  纯棉: '棉',
  全棉: '棉',
  精梳棉: '棉',
  羊毛: '绵羊毛',
  澳毛: '绵羊毛',
  羊绒: '山羊绒',
  真丝: '桑蚕丝',
  桑蚕真丝: '桑蚕丝',
  莱卡: '氨纶',
  氨纶丝: '氨纶',
  莫代尔棉: '莫代尔 与 棉 分项标注',
  雪纺: '聚酯纤维 或 桑蚕丝',
  奥戴尔: '粘纤 或 莫代尔',
  醋酸: '醋酯纤维',
  法兰绒: '聚酯纤维 或 棉',
  羽绒: '白鹅绒/灰鹅绒/白鸭绒/灰鸭绒（须注明绒子含量）',
}

export const COMMON_FABRIC_PARTS: readonly string[] = ['面料', '里料', '填充物', '辅料', '罗纹']

/**
 * 将百分比数值无浮点误差转为整数“十分之一百分点”（100.0% === 1000）
 */
export function parsePercentToTenths(raw: number | string | null | undefined): number | null {
  if (raw === null || raw === undefined) {
    return null
  }
  const text = String(raw).trim().replace(/[%％]/g, '')
  if (!text) {
    return null
  }
  const match = /^(-?\d+)(?:\.(\d+))?$/.exec(text)
  if (!match) {
    const parsed = Number(text)
    if (!Number.isFinite(parsed)) {
      return null
    }
    return Math.round(parsed * 10)
  }
  const sign = text.startsWith('-') ? -1 : 1
  const intPart = Math.abs(Number.parseInt(match[1] ?? '0', 10))
  const fracRaw = match[2] ?? ''
  const firstDigit = fracRaw.length > 0 ? Number.parseInt(fracRaw[0] ?? '0', 10) : 0
  const secondDigit = fracRaw.length > 1 ? Number.parseInt(fracRaw[1] ?? '0', 10) : 0
  const carry = secondDigit >= 5 ? 1 : 0
  return sign * (intPart * 10 + firstDigit + carry)
}

export function formatTenthsPercent(tenths: number): string {
  const sign = tenths < 0 ? '-' : ''
  const abs = Math.abs(tenths)
  const whole = Math.floor(abs / 10)
  const frac = abs % 10
  return `${sign}${whole}.${frac}`
}

export interface PartSumEvaluation {
  sumTenths: number
  formattedSum: string
  diffTenths: number
  formattedDiff: string
  isExact100: boolean
  hasInvalidFiberPct: boolean
  colloquialWarnings: Array<{ index: number; rawName: string; suggestion: string; singleReplacement: string | null }>
}

/**
 * 将后端 / 种子库 / 表单传入的任意成分结构规范化为标准 FabricPartComposition[]，
 * 彻底防御 fibers 缺失、对象映射、平铺数组或纯文本导致的运行时 TypeError。
 */
export function normalizeFabricParts(raw: unknown): FabricPartComposition[] {
  if (!raw) {
    return []
  }

  const parseFiberString = (text: string): FabricFiberItem[] => {
    const out: FabricFiberItem[] = []
    const regex = /([\u4e00-\u9fa5A-Za-z/]+)\s*([0-9]+(?:\.[0-9]+)?)\s*[%％]?/g
    let match = regex.exec(text)
    while (match !== null) {
      const name = (match[1] ?? '').trim()
      const pct = Number(match[2])
      if (name && Number.isFinite(pct)) {
        out.push({ name, pct })
      }
      match = regex.exec(text)
    }
    return out
  }

  const normalizeFiberList = (val: unknown): FabricFiberItem[] => {
    if (Array.isArray(val)) {
      return val
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
        .map((item) => ({
          name: typeof item.name === 'string' ? item.name : typeof item.fiber === 'string' ? item.fiber : '',
          pct:
            typeof item.pct === 'number' || typeof item.pct === 'string'
              ? item.pct
              : typeof item.percent === 'number' || typeof item.percent === 'string'
                ? item.percent
                : typeof item.ratio === 'number' || typeof item.ratio === 'string'
                  ? item.ratio
                  : '',
        }))
    }
    if (typeof val === 'string') {
      return parseFiberString(val)
    }
    if (val && typeof val === 'object') {
      const obj = val as Record<string, unknown>
      return Object.entries(obj)
        .filter(([, v]) => typeof v === 'number' || typeof v === 'string')
        .map(([k, v]) => ({
          name: k,
          pct: v as number | string,
        }))
    }
    return []
  }

  if (typeof raw === 'string') {
    const trimmed = raw.trim()
    if (!trimmed) {
      return []
    }
    if (trimmed.startsWith('[') || trimmed.startsWith('{')) {
      try {
        return normalizeFabricParts(JSON.parse(trimmed))
      } catch {
        // Fallback to plain text parser
      }
    }
    const fibers = parseFiberString(trimmed)
    return fibers.length > 0 ? [{ part: '面料', fibers }] : []
  }

  if (Array.isArray(raw)) {
    if (raw.length === 0) {
      return []
    }
    // 兼容平铺纤维数组 [{ name: '绵羊毛', pct: 85 }, ...]
    const looksLikeFlatFibers = raw.every(
      (item) =>
        Boolean(item) &&
        typeof item === 'object' &&
        !('fibers' in (item as Record<string, unknown>)) &&
        !('part' in (item as Record<string, unknown>)) &&
        ('name' in (item as Record<string, unknown>) || 'fiber' in (item as Record<string, unknown>)),
    )
    if (looksLikeFlatFibers) {
      return [{ part: '面料', fibers: normalizeFiberList(raw) }]
    }

    return raw
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
      .map((item) => {
        const partName =
          typeof item.part === 'string'
            ? item.part
            : typeof item.part_name === 'string'
              ? item.part_name
              : '面料'
        const rawFibers =
          'fibers' in item
            ? item.fibers
            : 'composition' in item
              ? item.composition
              : 'items' in item
                ? item.items
                : []
        return {
          part: partName,
          fibers: normalizeFiberList(rawFibers),
        }
      })
  }

  if (typeof raw === 'object') {
    const obj = raw as Record<string, unknown>
    const entries = Object.entries(obj)
    if (entries.length === 0) {
      return []
    }
    // 若顶层键直接映射到数值（如 {"绵羊毛": 85, "桑蚕丝": 15}），归入默认「面料」部位
    const allScalarValues = entries.every(([, v]) => typeof v === 'number' || typeof v === 'string')
    if (allScalarValues) {
      const fibers = normalizeFiberList(obj)
      return fibers.length > 0 ? [{ part: '面料', fibers }] : []
    }
    return entries.map(([partKey, val]) => ({
      part: partKey || '面料',
      fibers: normalizeFiberList(val),
    }))
  }

  return []
}

export function evaluatePartComposition(
  part: Partial<FabricPartComposition> | null | undefined,
): PartSumEvaluation {
  let sumTenths = 0
  let hasInvalidFiberPct = false
  const colloquialWarnings: PartSumEvaluation['colloquialWarnings'] = []
  const fibers = Array.isArray(part?.fibers) ? part.fibers : []

  fibers.forEach((fiber, index) => {
    const trimmedName = typeof fiber?.name === 'string' ? fiber.name.trim() : ''
    if (trimmedName && trimmedName in COLLOQUIAL_FIBER_ALIASES) {
      const suggestion = COLLOQUIAL_FIBER_ALIASES[trimmedName] ?? ''
      const singleReplacement = ACADEMIC_FIBER_SET.has(suggestion) ? suggestion : null
      colloquialWarnings.push({
        index,
        rawName: trimmedName,
        suggestion,
        singleReplacement,
      })
    }

    const tenths = parsePercentToTenths(fiber?.pct)
    if (tenths === null || tenths <= 0 || tenths > 1000) {
      hasInvalidFiberPct = true
    } else {
      sumTenths += tenths
    }
  })

  const diffTenths = 1000 - sumTenths
  return {
    sumTenths,
    formattedSum: formatTenthsPercent(sumTenths),
    diffTenths,
    formattedDiff: formatTenthsPercent(Math.abs(diffTenths)),
    isExact100: fibers.length > 0 && !hasInvalidFiberPct && sumTenths === 1000,
    hasInvalidFiberPct,
    colloquialWarnings,
  }
}

export function normalizeExecStandardCode(raw: string): string {
  const compact = raw.trim().toUpperCase().replace(/\s+/g, ' ')
  return compact.replace(/^(GB\/T|GB|FZ\/T|FZ|QB\/T|QB)\s*(\d)/, '$1 $2')
}

export interface StandardClientHintResult {
  isDeprecated: boolean
  recommendedReplacement: string | null
  safetyViolation: string | null
  customsRequiredViolation: string | null
  allowedSafetyClasses: readonly SafetyCategory[]
}

export function evaluateStandardClientHints(params: {
  execStandard: string
  safetyCategory: SafetyCategory
  skinContactType: SkinContactType
  originType: OriginType
  customsDeclUrl?: string | null
}): StandardClientHintResult {
  const normalized = normalizeExecStandardCode(params.execStandard || '')
  const recommendedReplacement = DEPRECATED_EXEC_STANDARDS[normalized] ?? null
  const isDeprecated = recommendedReplacement !== null

  const allowedSafetyClasses =
    GB18401_ALLOWED_SAFETY_CLASSES[params.skinContactType] ?? (['A', 'B', 'C'] as const)

  let safetyViolation: string | null = null
  if (!allowedSafetyClasses.includes(params.safetyCategory)) {
    if (params.skinContactType === 'INFANT') {
      safetyViolation = `婴幼儿服饰(INFANT)安全技术类别必须为 A类，严禁选择 ${params.safetyCategory}类`
    } else if (params.skinContactType === 'DIRECT_SKIN') {
      safetyViolation = `直接接触皮肤服饰(DIRECT_SKIN)安全类别不得为 ${params.safetyCategory}类，须为 A类 或 B类`
    }
  }

  const customsRequiredViolation =
    params.originType === 'IMPORTED' && !(params.customsDeclUrl ?? '').trim()
      ? '进口商品(IMPORTED)必须填报/上传进口报关单附件链接'
      : null

  return {
    isDeprecated,
    recommendedReplacement,
    safetyViolation,
    customsRequiredViolation,
    allowedSafetyClasses,
  }
}

const ELEVATED_INTERNAL_ROLES = new Set([
  'ROLE_GM',
  'ROLE_DEPT_HEAD',
  'ROLE_PROC_SPEC',
  'ROLE_PROD_SPEC',
  'ROLE_DATA_SPEC',
])

/**
 * 与后端 product_service._is_cs_only_user 严格对齐：纯一线客服隐藏供应商主档与大促底价
 */
export function isCsOnlyRoles(roles: readonly string[]): boolean {
  if (!roles.includes('ROLE_CS_SPEC')) {
    return false
  }
  return !roles.some((role) => ELEVATED_INTERNAL_ROLES.has(role))
}
