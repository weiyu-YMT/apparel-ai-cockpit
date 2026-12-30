import {
  createRouter,
  createWebHistory,
  type Router,
  type RouterHistory,
  type RouteRecordRaw,
} from 'vue-router'
import { getActivePinia } from 'pinia'
import type { WorkbenchTier } from '@/api/auth'
import { registerUnauthorizedHandler } from '@/api/http'
import pinia from '@/stores'
import {
  isDevAutoLoginEnabled,
  isManualLogout,
  useAuthStore,
} from '@/stores/authStore'

export type { WorkbenchTier }

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    pageId?: string
    permCode?: string | string[]
    tierLevels?: WorkbenchTier[]
    requiresAuth?: boolean
    syncTier?: WorkbenchTier
    legacyWorkbenchRedirect?: boolean
  }
}

const LegacyRedirectStub = { template: '<div />' }

export const routes: RouteRecordRaw[] = [
  {
    path: '/login',
    name: 'Login',
    component: () => import('@/views/LoginView.vue'),
    meta: {
      title: '系统登录',
      requiresAuth: false,
    },
  },
  {
    path: '/h5/sample-scan',
    name: 'WecomSampleScanH5',
    component: () => import('@/views/WecomSampleScanH5View.vue'),
    meta: {
      title: '企微扫码样衣借还 (H5)',
      pageId: 'PAGE-007-H5',
      requiresAuth: true,
      tierLevels: ['EMP', 'MGMT', 'GM'],
      permCode: 'product:sample:read',
    },
  },
  {
    path: '/h5/alert-supervise',
    name: 'WecomAlertSuperviseH5',
    component: () => import('@/views/WecomAlertSuperviseH5View.vue'),
    meta: {
      title: '企微红黄蓝督办与双签 (H5)',
      pageId: 'PAGE-003-H5',
      requiresAuth: true,
      tierLevels: ['EMP', 'MGMT', 'GM'],
      permCode: 'cockpit:alerts:read',
    },
  },
  {
    path: '/',
    component: () => import('@/layouts/WorkbenchLayout.vue'),
    children: [
      {
        path: '',
        name: 'WorkbenchRoot',
        component: LegacyRedirectStub,
        meta: {
          title: '工作台首页',
          requiresAuth: true,
        },
      },
      {
        path: 'cockpit',
        name: 'CockpitOverview',
        component: () => import('@/views/GmCockpitView.vue'),
        meta: {
          title: '总经理驾驶舱',
          pageId: 'PAGE-001',
          requiresAuth: true,
          tierLevels: ['GM', 'MGMT'],
          permCode: 'cockpit:overview:read',
          syncTier: 'GM',
        },
      },
      {
        path: 'alerts',
        name: 'AlertCenter',
        component: () => import('@/views/AlertCenterView.vue'),
        meta: {
          title: '异常督办中心',
          pageId: 'PAGE-003',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'cockpit:alerts:read',
        },
      },
      {
        path: 'workbench/mgmt',
        name: 'MgmtWorkbench',
        component: LegacyRedirectStub,
        meta: {
          title: '部门管理视角',
          requiresAuth: true,
          tierLevels: ['MGMT', 'GM'],
          permCode: 'cockpit:alerts:read',
          syncTier: 'MGMT',
          legacyWorkbenchRedirect: true,
        },
      },
      {
        path: 'workbench/emp',
        name: 'EmpWorkbench',
        component: LegacyRedirectStub,
        meta: {
          title: '一线执行视角',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'cockpit:alerts:read',
          syncTier: 'EMP',
          legacyWorkbenchRedirect: true,
        },
      },
      {
        path: 'workbench/admin',
        name: 'AdminWorkbench',
        component: LegacyRedirectStub,
        meta: {
          title: '系统运维诊断',
          requiresAuth: true,
          tierLevels: ['ADMIN'],
          permCode: ['sys:user:manage', 'sys:audit:read', 'sys:health:read'],
          syncTier: 'ADMIN',
          legacyWorkbenchRedirect: true,
        },
      },
      {
        path: 'reports',
        name: 'ReportsCenter',
        component: () => import('@/views/BusinessReportsView.vue'),
        meta: {
          title: '经营汇总报表中心',
          pageId: 'PAGE-002',
          requiresAuth: true,
          tierLevels: ['GM', 'MGMT', 'EMP'],
          permCode: [
            'reports:sales:read',
            'reports:sales:upload',
            'reports:ad_roi:analyze',
            'reports:ad_roi:lock_target',
          ],
        },
      },
      {
        path: 'products/master',
        name: 'ProductMaster',
        component: () => import('@/views/ProductMasterView.vue'),
        meta: {
          title: '商品主数据与标准规范中心',
          pageId: 'PAGE-004',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'product:spu:read',
        },
      },
      {
        path: 'products',
        redirect: '/products/master',
      },
      {
        path: 'live-schedules',
        name: 'LiveSchedules',
        component: () => import('@/views/LiveScheduleView.vue'),
        meta: {
          title: '直播排期资料提报与准入审核',
          pageId: 'PAGE-005',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'product:live:read',
        },
      },
      {
        path: 'suppliers',
        name: 'SupplierProfiles',
        component: () => import('@/views/SupplierProfileView.vue'),
        meta: {
          title: '供应商档案准入与履约异常双签台账',
          pageId: 'PAGE-006',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: [
            'supplier:profile:read',
            'supplier:incident:create',
            'supplier:incident:dept_approve',
            'supplier:incident:gm_approve',
          ],
        },
      },
      {
        path: 'samples',
        name: 'SampleGarments',
        component: () => import('@/views/SampleGarmentView.vue'),
        meta: {
          title: '样衣数字化台账与借还跟踪',
          pageId: 'PAGE-007',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'product:sample:read',
        },
      },
      {
        path: 'visual/packages',
        alias: '/visual',
        name: 'VisualPackages',
        component: () => import('@/views/VisualPackageView.vue'),
        meta: {
          title: '五槽位视觉素材齐套库',
          pageId: 'PAGE-008',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'visual:package:read',
        },
      },
      {
        path: 'listings/pipeline',
        name: 'ChannelListings',
        component: () => import('@/views/ChannelListingView.vue'),
        meta: {
          title: '四渠道上架与前置双检拦截流水线',
          pageId: 'PAGE-009',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: 'ops:listing:read',
        },
      },
      {
        path: 'risk/compliance',
        name: 'RiskCompliance',
        component: () => import('@/views/RiskComplianceView.vue'),
        meta: {
          title: '店铺合规巡检与价格/促销/海报风控中心',
          pageId: 'PAGE-010',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: ['ops:patrol:scan', 'ops:price:read', 'visual:banner:patrol'],
        },
      },
      {
        path: 'ops/inventory-orders',
        name: 'InventoryAndOrders',
        component: () => import('@/views/InventoryAndOrdersView.vue'),
        meta: {
          title: '四渠道可售库存与待发订单超时催发台',
          pageId: 'PAGE-011',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: ['ops:inventory:read', 'ops:orders:read'],
        },
      },
      {
        path: 'ops/insight-progress',
        name: 'OpsInsightProgress',
        component: () => import('@/views/OpsInsightAndProgressView.vue'),
        meta: {
          title: '评价买家秀洞察与周月工作进度汇报中心',
          pageId: 'PAGE-012',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: ['ops:reviews:analyze', 'ops:reviews:read', 'ops:knowledge:write'],
        },
      },
      {
        path: 'procurement/workbench',
        alias: '/procurement',
        name: 'ProcurementWorkbench',
        component: () => import('@/views/ProcurementWorkbenchView.vue'),
        meta: {
          title: '采购追单测算与出入库容差对账台',
          pageId: 'PAGE-013',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: ['proc:po:read', 'proc:inbound:reconcile', 'proc:live_tier:collab'],
        },
      },
      {
        path: 'cs/assistant',
        alias: '/cs-assistant',
        name: 'CsAssistantCenter',
        component: () => import('@/views/CsAssistantView.vue'),
        meta: {
          title: '客服 AI 赋能助手与品控双闭环工作台',
          pageId: 'PAGE-014',
          requiresAuth: true,
          tierLevels: ['EMP', 'MGMT', 'GM'],
          permCode: [
            'cs:assistant:use',
            'cs:script:approve',
            'cs:qc_defect:import',
            'cs:qc_defect:warehouse_sign',
          ],
        },
      },
      {
        path: 'system-health',
        name: 'SystemHealth',
        component: () => import('@/views/SystemHealthView.vue'),
        meta: {
          title: '系统健康与基础设施连通检查',
          pageId: 'SYS-HEALTH',
          requiresAuth: false,
        },
      },
      {
        path: '403',
        name: 'Forbidden',
        component: () => import('@/views/ForbiddenView.vue'),
        meta: {
          title: '无权限访问 (403)',
          requiresAuth: false,
        },
      },
    ],
  },
  {
    path: '/:pathMatch(.*)*',
    redirect: '/',
  },
]

function resolvePinia() {
  return getActivePinia() ?? pinia
}

/**
 * 创建带完整三层权限守卫的 Vue Router 实例（供应用与 Vitest 复用）
 */
export function createAppRouter(history?: RouterHistory): Router {
  const instance = createRouter({
    history: history ?? createWebHistory(import.meta.env.BASE_URL),
    routes,
  })

  let devAutoLoginFailed = false

  instance.beforeEach(async (to) => {
    const authStore = useAuthStore(resolvePinia())
    const requiresAuth = to.meta.requiresAuth === true

    // 若本地存在 JWT 但尚未拉取 API-001 权限上下文，先自动水合
    if (authStore.token && !authStore.user) {
      try {
        await authStore.fetchMe()
      } catch {
        authStore.clearSession()
        if (requiresAuth && (!isDevAutoLoginEnabled() || isManualLogout() || devAutoLoginFailed)) {
          return {
            name: 'Login',
            query: { redirect: to.fullPath },
          }
        }
      }
    }

    // 仅开发环境免密预览：未登录且未主动退出时自动签发真实 JWT，直达对应层级工作台
    if (
      !authStore.isAuthenticated &&
      isDevAutoLoginEnabled() &&
      !isManualLogout() &&
      !devAutoLoginFailed &&
      to.name !== 'SystemHealth' &&
      to.name !== 'Forbidden'
    ) {
      try {
        await authStore.autoLoginAs()
      } catch {
        devAutoLoginFailed = true
      }
    }

    if (authStore.isAuthenticated) {
      devAutoLoginFailed = false
    }

    // 已登录访问登录页 -> 直接跳转所属工作台
    if (to.name === 'Login') {
      if (authStore.isAuthenticated && authStore.user) {
        const redirectTarget =
          typeof to.query.redirect === 'string' &&
          to.query.redirect.startsWith('/') &&
          !to.query.redirect.startsWith('//') &&
          to.query.redirect !== '/login'
            ? to.query.redirect
            : authStore.defaultRouteForTier()
        return redirectTarget
      }
      return true
    }

    // 根路径自动按角色层级分发
    if (to.name === 'WorkbenchRoot' || to.path === '/') {
      if (authStore.isAuthenticated && authStore.user) {
        return authStore.defaultRouteForTier()
      }
      return { name: 'Login' }
    }

    if (!requiresAuth) {
      return true
    }

    if (!authStore.isAuthenticated || !authStore.user) {
      return {
        name: 'Login',
        query: { redirect: to.fullPath },
      }
    }

    // 校验工作台层级资格 (meta.tierLevels)
    if (to.meta.tierLevels && to.meta.tierLevels.length > 0) {
      const hasTierAccess = authStore.availableTiers.some((tier) =>
        to.meta.tierLevels?.includes(tier),
      )
      if (!hasTierAccess) {
        return {
          name: 'Forbidden',
          query: {
            from: to.fullPath,
            reason: 'tier',
            required: to.meta.tierLevels.join(','),
          },
        }
      }
    }

    // 校验页面级功能权限码 (meta.permCode)
    if (to.meta.permCode && !authStore.hasPerm(to.meta.permCode)) {
      return {
        name: 'Forbidden',
        query: {
          from: to.fullPath,
          reason: 'perm',
          required: Array.isArray(to.meta.permCode)
            ? to.meta.permCode.join(',')
            : to.meta.permCode,
        },
      }
    }

    // 直接访问某层级工作台路由时，若用户具备该层级权限则同步视角
    if (to.meta.syncTier && authStore.availableTiers.includes(to.meta.syncTier)) {
      authStore.setActiveTier(to.meta.syncTier)
    }

    // 兼容历史 /workbench/* 书签链接：鉴权与视角同步后直达该岗位核心业务主页
    if (to.meta.legacyWorkbenchRedirect) {
      return authStore.defaultRouteForTier(to.meta.syncTier)
    }

    return true
  })

  instance.afterEach((to) => {
    const appTitle = import.meta.env.VITE_APP_TITLE || '服装多渠道AI协同与驾驶舱'
    document.title = to.meta.title ? `${to.meta.title} - ${appTitle}` : appTitle
  })

  return instance
}

export const router = createAppRouter()

// 注册 401 / 40101 统一跳转处理器
registerUnauthorizedHandler((redirectFullPath: string) => {
  if (router.currentRoute.value.name === 'Login') {
    return
  }
  const safeRedirect =
    redirectFullPath && redirectFullPath !== '/login' ? redirectFullPath : undefined
  void router.replace({
    name: 'Login',
    query: safeRedirect ? { redirect: safeRedirect } : undefined,
  })
})

export default router
