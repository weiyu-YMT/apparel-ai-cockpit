import type { WorkbenchTier } from '@/api/auth'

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
    guidanceText:
      '10 秒掌握五部门 60 项职责盘点与当日红/黄/蓝未闭环风险，支持红色高风险项一键当日督办与四渠道 ROI 目标锁定。',
  },
  MGMT: {
    tier: 'MGMT',
    label: '部门管理检查台',
    shortLabel: '管理检查层',
    badgeText: 'MGMT · 管理检查台',
    accentColor: '#5b3fe0',
    softBg: '#efebff',
    borderColor: '#d7ccff',
    defaultPath: '/workbench/mgmt',
    guidanceText:
      '聚焦本部门 30 项管理检查标准、跨组协办复核与重大异常双签闭环，严格执行防自审与当日红灯 SLA 追踪。',
  },
  EMP: {
    tier: 'EMP',
    label: '员工协同执行台',
    shortLabel: '员工执行层',
    badgeText: 'EMP · 员工执行台',
    accentColor: '#00785b',
    softBg: '#e0f5ef',
    borderColor: '#b7e7d9',
    defaultPath: '/workbench/emp',
    guidanceText:
      '按岗位标准完成基础执行动作、勾选前置自检要点后自动提交主管复核；表单支持断网暂存与 40901 并发冲突无损合并。',
  },
  ADMIN: {
    tier: 'ADMIN',
    label: '系统管理与健康诊断',
    shortLabel: '系统运维层',
    badgeText: 'ADMIN · 系统诊断台',
    accentColor: '#5f5a53',
    softBg: '#f6f5f2',
    borderColor: '#d6d2cb',
    defaultPath: '/system-health',
    guidanceText:
      '实时监控 PostgreSQL 16 (app_rw_user)、Redis 7 与 MinIO 双桶隔离状态，保障 RBAC 授权与审计防篡改运行。',
  },
}

/**
 * 三层工作台动态导航菜单清单（按 tierLevels 与 permCode 实时裁剪）
 */
export const WORKBENCH_NAV_ITEMS: readonly NavMenuItem[] = [
  {
    key: 'cockpit',
    title: '总经理驾驶舱总览',
    path: '/cockpit',
    pageId: 'PAGE-001',
    group: '经营与督办中枢',
    tiers: ['GM', 'MGMT'],
    permCode: 'cockpit:overview:read',
    description: '五部门 27/30/3=60 项职责盘点与红黄蓝错误提示看板',
    status: 'live',
  },
  {
    key: 'alerts-center',
    title: '红黄蓝异常督办中心',
    path: '/alerts',
    pageId: 'PAGE-003',
    group: '经营与督办中枢',
    tiers: ['GM', 'MGMT', 'EMP'],
    permCode: 'cockpit:alerts:read',
    description: '高风险红灯当日督办、整改双图留痕、防自审 (40303) 与合规双签消警 (CHK-021/011)',
    status: 'live',
  },
  {
    key: 'mgmt-workbench',
    title: '部门管理检查台',
    path: '/workbench/mgmt',
    pageId: 'PAGE-001-MGMT',
    group: '经营与督办中枢',
    tiers: ['MGMT', 'GM'],
    permCode: 'cockpit:alerts:read',
    description: '本部门异常工单复核、主管督办与跨部门双签审批',
    status: 'live',
  },
  {
    key: 'emp-workbench',
    title: '员工协同执行台',
    path: '/workbench/emp',
    pageId: 'PAGE-001-EMP',
    group: '一线协同执行',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'cockpit:alerts:read',
    description: '岗位日常待办、我的待整改异常工单与标准自检入口',
    status: 'live',
  },
  {
    key: 'reports',
    title: '经营汇总报表中心',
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
    description: '渠道销售日周月报缺口、五大竞品动态与四渠道投放 ROI 漏斗',
    status: 'live',
  },
  {
    key: 'products',
    title: '商品主数据与标准中心',
    path: '/products/master',
    pageId: 'PAGE-004',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:spu:read',
    description: 'SPU/SKU 建档、吊牌 OCR 成分 100% 校验与 ERP 双通道同步',
    status: 'live',
  },
  {
    key: 'live-schedules',
    title: '直播排期资料审核台',
    path: '/live-schedules',
    pageId: 'PAGE-005',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:live:read',
    description: '直播手卡完整度 AI 核对、暂停推广硬拦截 (42211)、产能回写与 CHK-054 退回',
    status: 'live',
  },
  {
    key: 'suppliers',
    title: '供应商档案与履约双签',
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
    description: '7 项准入资质完整率环与周一 CHK-NEW1 巡检；7 类履约异常与 5 大重大事项串行双签',
    status: 'live',
  },
  {
    key: 'samples',
    title: '样衣数字化台账与借还',
    path: '/samples',
    pageId: 'PAGE-007',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'product:sample:read',
    description: '9 态样衣追踪、PC 扫码枪与企微 H5 秒借秒还、24h 超期 CHK-NEW2 升级',
    status: 'live',
  },
  {
    key: 'visual-packages',
    title: '五槽位视觉素材齐套库',
    path: '/visual/packages',
    pageId: 'PAGE-008',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'visual:package:read',
    description: '单款五槽位(1:1/3:4/白底/全SKC/详情)齐套校验与缺项拦截，未齐套禁上架',
    status: 'live',
  },
  {
    key: 'listings-pipeline',
    title: '四渠道上架与前置双检台',
    path: '/listings/pipeline',
    pageId: 'PAGE-009',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: 'ops:listing:read',
    description: '四渠道草稿生成、12项属性(CHK-003)+4项视觉(CHK-025)双检拦截与批量回填/CHK-027绕过巡检',
    status: 'live',
  },
  {
    key: 'risk-compliance',
    title: '合规巡检与价格促销风控',
    path: '/risk/compliance',
    pageId: 'PAGE-010',
    group: '风控与合规巡检',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:patrol:scan', 'ops:price:read', 'visual:banner:patrol'],
    description: '四级价格台账(CHK-008/020)、券后价复算(CHK-022)、防打假成分(CHK-021)、直播话术(CHK-011)与首页海报死链巡检(CHK-017)',
    status: 'live',
  },
  {
    key: 'inventory-orders',
    title: '库存、订单与流量退货预警',
    path: '/ops/inventory-orders',
    pageId: 'PAGE-011',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:inventory:read', 'ops:orders:read'],
    description: '同源可售库存与18:00报备(CHK-006/048)、四档订单催发(CHK-007)、48h流量归因(CHK-009)与7日高退货批次定位(CHK-010)',
    status: 'live',
  },
  {
    key: 'ops-insight-progress',
    title: '评价洞察与周月进度汇报',
    path: '/ops/insight-progress',
    pageId: 'PAGE-012',
    group: '视觉与多渠道运营',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['ops:reviews:analyze', 'ops:reviews:read', 'ops:knowledge:write'],
    description: '三渠道爆款评价 PII 脱敏聚类与买家秀穿搭墙(REQ-032)、渠道周/月工作进度汇报与 CHK-013 督办(REQ-043)',
    status: 'live',
  },
  {
    key: 'procurement',
    title: '采购追单与出入库协同',
    path: '/procurement/workbench',
    pageId: 'PAGE-013',
    group: '商品与供应链',
    tiers: ['EMP', 'MGMT', 'GM'],
    permCode: ['proc:po:read', 'proc:inbound:reconcile', 'proc:live_tier:collab'],
    description: '播后分层与追单区间预估、三要素下单测算、产能/比价复核(CHK-044/045)、交期与净入库容差对账(CHK-056/047)',
    status: 'live',
  },
  {
    key: 'cs-assistant',
    title: '客服秒查与品控双闭环',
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
    description: 'Mode A 款号参数/库存秒查与话术复制；Mode B 商品问答(REQ-014)、周度客诉脱敏审核(REQ-056)与次品表 CHK-036 双闭环(REQ-057)',
    status: 'live',
  },
  {
    key: 'admin-workbench',
    title: '系统管理与权限审计台',
    path: '/workbench/admin',
    pageId: 'PAGE-000-ADMIN',
    group: '系统运维与诊断',
    tiers: ['ADMIN'],
    permCode: ['sys:user:manage', 'sys:audit:read', 'sys:health:read'],
    description: '13 类岗位 RBAC 矩阵核查、RULE-036 脱敏审计与防篡改日志',
    status: 'live',
  },
  {
    key: 'system-health',
    title: '基础设施实时连通检查',
    path: '/system-health',
    pageId: 'SYS-HEALTH',
    group: '系统运维与诊断',
    tiers: ['ADMIN', 'GM', 'MGMT', 'EMP'],
    description: 'PG16 (app_rw_user)、Redis 7.2 与 MinIO 双桶实时健康检查',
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
