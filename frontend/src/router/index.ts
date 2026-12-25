import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'

export type WorkbenchTier = 'EMP' | 'MGMT' | 'GM'

declare module 'vue-router' {
  interface RouteMeta {
    title?: string
    pageId?: string
    permCode?: string
    tierLevels?: WorkbenchTier[]
    requiresAuth?: boolean
  }
}

const routes: RouteRecordRaw[] = [
  {
    path: '/',
    redirect: { name: 'SystemHealth' },
  },
  {
    path: '/system-health',
    name: 'SystemHealth',
    component: () => import('@/views/SystemHealthView.vue'),
    meta: {
      title: '系统健康与基础设施连通检查',
      requiresAuth: false,
    },
  },
  // PAGE-001 (/cockpit) 及 PAGE-002 ~ PAGE-014 业务动态路由将在 DEV-005 / DEV-021 起接入
]

export const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes,
})

router.afterEach((to) => {
  const appTitle = import.meta.env.VITE_APP_TITLE || '服装多渠道AI协同与驾驶舱'
  document.title = to.meta.title ? `${to.meta.title} - ${appTitle}` : appTitle
})

export default router
