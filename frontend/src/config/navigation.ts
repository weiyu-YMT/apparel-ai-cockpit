import type { AuthMeData, WorkbenchTier } from '@/api/auth'

export interface TierVisualProfile {
  tier: WorkbenchTier
  label: string
  shortLabel: string
  badgeText: string
  accentColor: string
  softBg: string
  borderColor: string
  defaultPath: string
  guidanceText: string
}

export interface NavMenuItem {
  key: string
  title: string
  path: string
  pageId: string
  group: string
  tiers: WorkbenchTier[]
  permCode?: string | string[]
  description: string
  badge?: string
  status?: 'live' | 'upcoming'
}

export const TIER_PROFILES: Record<WorkbenchTier, TierVisualProfile> = {
  GM: {
    tier: 'GM',
    label: '总经理驾驶舱',
    shortLabel: '总经理层',
    badgeText: 'GM · 总经理驾驶舱',
    accentColor: '#1f45d6',
    softBg: '#e8eeff',
    borderColor: '#c9d7ff',
    defaultPath: '/cockpit',
    guidanceText: '全局掌握五部门协同进度与当日红黄蓝预警，支持高风险一键督办与四渠道 ROI 基准锁定。',
  },
  MGMT: {
    tier: 'MGMT',
    label: '部门管理视角',
    shortLabel: '管理检查层',
    badgeText: 'MGMT · 管理检查层',
    accentColor: '#5b3fe0',
    softBg: '#efebff',
    borderColor: '#d7ccff',
    defaultPath: '/alerts',
    guidanceText: '聚焦本部门异常工单复核、跨组协办督办与重大事项双签闭环。',
  },
  EMP: {
    tier: 'EMP',
    label: '一线执行视角',
    shortLabel: '员工执行层',
    badgeText: 'EMP · 员工执行层',
    accentColor: '#00785b',
    softBg: '#e0f5ef',
    borderColor: '#b7e7d9',
    defaultPath: '/alerts',
    guidanceText: '直达所属岗位核心业务工作台，表单支持离线暂存与并发版本保护。',
  },
  ADMIN: {
    tier: 'ADMIN',
    label: '系统运维诊断',
    shortLabel: '系统运维层',
    badgeText: 'ADMIN · 系统运维层',
    accentColor: '#5f5a53',
    softBg: '#f6f5f2',
    borderColor: '#d6d2cb',
    defaultPath: '/system-health',
    guidanceText: '实时监测数据库、缓存队列与双桶对象存储连通状态。',
  },
}

/**
 * 动态业务导航菜单清单（按层级与权限码实时裁剪；业务角色隐藏基础设施自检）
 */
export const WORKBENCH_NAV_ITEMS: readonly NavMenuItem[] = [
  {
    key: 'cockpit',
    title: '总经理驾驶舱',
    path: '/cockpit',
    pageId: 'PAGE-001',
    group: '经营与督办中枢',
    tiers: ['GM', 'MGMT'],
    permCode: 'cockpit:overview:read',
    description: '五部门闭环进度、四渠道销售达成与红灯置顶异常督办',
    status: 'live',
  },
  {
    key: 'alerts-center',
    title: '异常督办中心',
    path: '/alerts',
    pageId: 'PAGE-003',
    group: '经营与督办中枢',
    tiers: ['GM', 'MGMT', 'EMP'],
    permCode: 'cockpit:alerts:read',
    description: '高风险红灯当日督办、整改前后凭证留痕与主管合规双签消警',
    status: 'live',
  },
  {
    key: 'reports',
    title: '经营汇总报表',
    path: '/reports',
    pageId: 'PAGE-002',
    group: '经营与督办中枢',
    tiers: ['GM', 'MGMT', 'EMP'],
    permCode: [
      'reports:sales:read',
      'reports:sales:upload',
      'reports:ad_roi:analyze',
      'reports:ad_roi:lock_target',
    ],
    description: '四渠道销售完成缺口、五大竞品动态周报与投放转化漏斗',
    status: 'live',
  },
  {
    key: 'products',
    title: '商品主档',
    path: '/products/master',
    pageId: 'PAGE-004',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:spu:read',
    description: '款式尺码与价格台账、分部位洗唛成分核验与 ERP 同步',
    status: 'live',
  },
  {
    key: 'live-schedules',
    title: '直播排期与准入',
    path: '/live-schedules',
    pageId: 'PAGE-005',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:live:read',
    description: '直播场次资料齐套审核、产能负荷核验与播后追单衔接',
    status: 'live',
  },
  {
    key: 'suppliers',
    title: '供应商与双签',
    path: '/suppliers',
    pageId: 'PAGE-006',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: [
      'supplier:profile:read',
      'supplier:incident:create',
      'supplier:incident:dept_approve',
      'supplier:incident:gm_approve',
    ],
    description: '供应商准入资质完整率、履约异常台账与重大事项串行双签',
    status: 'live',
  },
  {
    key: 'samples',
    title: '样衣借还台账',
    path: '/samples',
    pageId: 'PAGE-007',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:sample:read',
    description: '样衣在库状态追踪、扫码枪与企微秒借秒还及逾期预警',
    status: 'live',
  },
  {
    key: 'visual-packages',
    title: '视觉保真工作室',
    path: '/visual/packages',
    pageId: 'PAGE-008',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'visual:package:read',
    description: '白底图色差叠影核验、五槽位视觉素材齐套库与四平台裁切',
    status: 'live',
  },
  {
    key: 'listings-pipeline',
    title: '四渠道上架流水线',
    path: '/listings/pipeline',
    pageId: 'PAGE-009',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'ops:listing:read',
    description: '天猫、抖音、视频号、小红书上架草稿生成与前置质检拦截',
    status: 'live',
  },
  {
    key: 'risk-compliance',
    title: '价格与合规风控',
    path: '/risk/compliance',
    pageId: 'PAGE-010',
    group: '风控与合规巡检',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:patrol:scan', 'ops:price:read', 'visual:banner:patrol'],
    description: '价格底线监控、在售链接与首页海报巡检、直播话术合规检测',
    status: 'live',
  },
  {
    key: 'inventory-orders',
    title: '库存与履约监控',
    path: '/ops/inventory-orders',
    pageId: 'PAGE-011',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:inventory:read', 'ops:orders:read'],
    description: '四渠道可售库存分配、待发超时催办与高退货原因归因',
    status: 'live',
  },
  {
    key: 'ops-insight-progress',
    title: '评价洞察与知识库',
    path: '/ops/insight-progress',
    pageId: 'PAGE-012',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:reviews:analyze', 'ops:reviews:read', 'ops:knowledge:write'],
    description: '脱敏买家评价情感聚类、竞品差评对标、知识沉淀与周月汇报',
    status: 'live',
  },
  {
    key: 'procurement',
    title: '采购与入库对账',
    path: '/procurement/workbench',
    pageId: 'PAGE-013',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['proc:po:read', 'proc:inbound:reconcile', 'proc:live_tier:collab'],
    description: '播后追单尺码测算、历史比价与产能核实、交期与入库对账',
    status: 'live',
  },
  {
    key: 'cs-assistant',
    title: '客服智能工作台',
    path: '/cs/assistant',
    pageId: 'PAGE-014',
    group: '客服与品控',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: [
      'cs:assistant:use',
      'cs:script:approve',
      'cs:qc_defect:import',
      'cs:qc_defect:warehouse_sign',
    ],
    description: '款号与以图搜款一线秒查、标准话术复用与次品仓管品控闭环',
    status: 'live',
  },
  {
    key: 'system-health',
    title: '基础设施连通自检',
    path: '/system-health',
    pageId: 'SYS-HEALTH',
    group: '系统运维与诊断',
    tiers: ['ADMIN'],
    permCode: 'sys:health:read',
    description: '数据库、缓存队列与双桶对象存储实时连通健康检查',
    status: 'live',
  },
]

export function getTierNavItems(
  tier: WorkbenchTier,
  hasPerm: (code: string | string[]) => boolean,
): NavMenuItem[] {
  return WORKBENCH_NAV_ITEMS.filter((item) => {
    if (!item.tiers.includes(tier)) {
      return false
    }
    if (item.permCode && !hasPerm(item.permCode)) {
      return false
    }
    return true
  })
}

const ROLE_DISPLAY_NAMES: Readonly<Record<string, string>> = {
  ROLE_GM: '总经理',
  ROLE_DEPT_HEAD: '部门主管',
  ROLE_DESIGNER: '视觉设计师',
  ROLE_CS_SPEC: '一线客服',
  ROLE_CS_AGENT: '一线客服',
  ROLE_PROC_SPEC: '采购专员',
  ROLE_PROD_SPEC: '商品专员',
  ROLE_MERCH_SPEC: '商品专员',
  ROLE_OPS_SPEC: '运营专员',
  ROLE_OPS_CHANNEL: '渠道运营',
  ROLE_COMPLIANCE: '合规专员',
  ROLE_WAREHOUSE_QC: '后道仓管',
  ROLE_SYS_ADMIN: '系统管理员',
}

const DEPT_DISPLAY_NAMES: Readonly<Record<string, string>> = {
  GM: '总经办',
  EXEC: '总经办',
  VISUAL: '视觉组',
  CS: '客服组',
  PROC: '采购组',
  PROD: '商品组',
  OPS: '运营组',
  WAREHOUSE: '仓储质检',
  IT: '信息部',
}

export function formatDeptDisplayName(deptName?: string | null, deptCode?: string | null): string {
  const cleanName = (deptName || '').trim()
  if (cleanName && !/^[A-Z0-9_]+$/.test(cleanName)) {
    return cleanName
  }
  const code = (deptCode || cleanName).trim().toUpperCase()
  return DEPT_DISPLAY_NAMES[code] ?? (cleanName || '')
}

export function formatUserIdentitySubtitle(user: AuthMeData | null): string {
  if (!user) {
    return ''
  }
  const deptLabel = formatDeptDisplayName(user.dept_name, user.dept_code)
  const primaryRole = (user.roles ?? [])
    .map((code) => ROLE_DISPLAY_NAMES[code])
    .find((label): label is string => Boolean(label))
  if (deptLabel && primaryRole && deptLabel !== primaryRole) {
    return `${deptLabel} · ${primaryRole}`
  }
  return deptLabel || primaryRole || ''
}

/**
 * 纯权限驱动导航菜单：按当前登录用户的实际 perm_codes 裁剪业务入口，
 * 无需手动切换“总经理层/管理检查层/员工执行层”；基础设施自检仅对系统管理员展示。
 */
export function getPermittedNavItems(
  user: AuthMeData | null,
  hasPerm: (code: string | string[]) => boolean,
): NavMenuItem[] {
  if (!user) {
    return []
  }
  const isAdmin =
    user.tier_level === 'ADMIN' || (user.roles ?? []).includes('ROLE_SYS_ADMIN')

  return WORKBENCH_NAV_ITEMS.filter((item) => {
    if (item.key === 'system-health') {
      return isAdmin && (!item.permCode || hasPerm(item.permCode))
    }
    if (item.permCode && !hasPerm(item.permCode)) {
      return false
    }
    return true
  })
}

/**
 * 按岗位角色、部门与实际已授权权限码，直接解析各岗位登录/切换后的核心业务主页。
 * 严格校验 perm_codes，杜绝跳入无权限 403 页面或已下线占位页。
 */
export function resolveUserDefaultHome(
  user: AuthMeData | null,
  tier?: WorkbenchTier,
): string {
  if (!user) {
    return '/login'
  }

  const permSet = new Set(user.perm_codes ?? [])
  const hasPerm = (code: string | string[]): boolean => {
    if (Array.isArray(code)) {
      return code.some((item) => permSet.has(item))
    }
    return permSet.has(code)
  }

  const roleSet = new Set(user.roles ?? [])
  const dept = (user.dept_code || '').trim().toUpperCase()
  const effectiveTier: WorkbenchTier = tier ?? user.tier_level ?? 'EMP'

  // 1. 系统管理员 / ADMIN 层级 -> 基础设施连通自检
  if (effectiveTier === 'ADMIN' || roleSet.has('ROLE_SYS_ADMIN')) {
    return '/system-health'
  }

  // 2. 总经理视角 -> 总经理驾驶舱
  if (effectiveTier === 'GM' && hasPerm('cockpit:overview:read')) {
    return '/cockpit'
  }

  // 3. 总经理切换至管理/执行视角时直达异常督办或对应层级首个非驾驶舱业务页
  if (roleSet.has('ROLE_GM') && effectiveTier !== 'GM') {
    if (hasPerm('cockpit:alerts:read')) {
      return '/alerts'
    }
    const tierItems = getTierNavItems(effectiveTier, hasPerm)
    const nextItem = tierItems.find((item) => item.path !== '/cockpit')
    if (nextItem) {
      return nextItem.path
    }
  }

  // 4. 按岗位角色与部门直达各自核心业务主页
  // 4a. 视觉设计师 / 视觉组 -> 视觉保真工作室
  if ((roleSet.has('ROLE_DESIGNER') || dept === 'VISUAL') && hasPerm('visual:package:read')) {
    return '/visual/packages'
  }

  // 4b. 一线客服 / 后道仓管 -> 客服智能工作台
  if (
    (roleSet.has('ROLE_CS_SPEC') ||
      roleSet.has('ROLE_CS_AGENT') ||
      roleSet.has('ROLE_WAREHOUSE_QC') ||
      dept === 'CS' ||
      dept === 'WAREHOUSE') &&
    hasPerm([
      'cs:assistant:use',
      'cs:script:approve',
      'cs:qc_defect:import',
      'cs:qc_defect:warehouse_sign',
    ])
  ) {
    return '/cs/assistant'
  }

  // 4c. 采购专员 / 采购组 -> 采购与入库对账
  if (
    (roleSet.has('ROLE_PROC_SPEC') || dept === 'PROC') &&
    hasPerm(['proc:po:read', 'proc:inbound:reconcile', 'proc:live_tier:collab'])
  ) {
    return '/procurement/workbench'
  }

  // 4d. 商品专员 / 商品组 -> 商品主档
  if (
    (roleSet.has('ROLE_MERCH_SPEC') || roleSet.has('ROLE_PROD_SPEC') || dept === 'PROD') &&
    hasPerm('product:spu:read')
  ) {
    return '/products/master'
  }

  // 4e. 合规专员 -> 价格与合规风控
  if (
    roleSet.has('ROLE_COMPLIANCE') &&
    hasPerm(['ops:patrol:scan', 'ops:price:read', 'visual:banner:patrol'])
  ) {
    return '/risk/compliance'
  }

  // 4f. 运营岗位 / 运营组 -> 四渠道上架 -> 库存监控 -> 经营报表 -> 异常督办
  if (roleSet.has('ROLE_OPS_SPEC') || roleSet.has('ROLE_OPS_CHANNEL') || dept === 'OPS') {
    if (hasPerm('ops:listing:read')) {
      return '/listings/pipeline'
    }
    if (hasPerm(['ops:inventory:read', 'ops:orders:read'])) {
      return '/ops/inventory-orders'
    }
    if (
      hasPerm([
        'reports:sales:read',
        'reports:sales:upload',
        'reports:ad_roi:analyze',
        'reports:ad_roi:lock_target',
      ])
    ) {
      return '/reports'
    }
    if (hasPerm('cockpit:alerts:read')) {
      return '/alerts'
    }
  }

  // 5. 通用已授权业务页兜底
  if (hasPerm('cockpit:alerts:read')) {
    return '/alerts'
  }
  const tierItems = getTierNavItems(effectiveTier, hasPerm)
  if (tierItems.length > 0 && tierItems[0]) {
    return tierItems[0].path
  }
  if (hasPerm('cockpit:overview:read')) {
    return '/cockpit'
  }
  return '/system-health'
}
