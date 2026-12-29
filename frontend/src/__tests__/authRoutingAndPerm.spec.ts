import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData, LoginResponseData, WorkbenchTier } from '@/api/auth'
import * as authApi from '@/api/auth'
import { ApiBizError } from '@/api/http'
import { registerDirectives } from '@/directives'
import WorkbenchLayout from '@/layouts/WorkbenchLayout.vue'
import { createAppRouter } from '@/router'
import { setDevAutoLoginOverrideForTest, useAuthStore } from '@/stores/authStore'
import LoginView from '@/views/LoginView.vue'

function makeUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 101,
    username: 'cs_alice',
    name: '林小美',
    dept_code: 'CS',
    dept_name: '客服组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_CS_SPEC'],
    managed_channels: [],
    perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'cs:assistant:use'],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeLoginResponse(user: AuthMeData): LoginResponseData {
  return {
    access_token: `jwt-token-${user.username}`,
    token_type: 'bearer',
    expires_in: 7200,
    user,
  }
}

describe('三层工作台角色登录自动路由、403 权限守卫与 v-perm 指令', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setDevAutoLoginOverrideForTest(null)
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    setDevAutoLoginOverrideForTest(null)
  })

  it.each<{
    label: string
    tier: WorkbenchTier
    user: AuthMeData
    expectedPath: string
  }>([
    {
      label: 'EMP 员工执行台',
      tier: 'EMP',
      user: makeUser({
        username: 'emp_cs',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_CS_SPEC'],
        perm_codes: ['cockpit:alerts:read', 'cs:assistant:use'],
      }),
      expectedPath: '/workbench/emp',
    },
    {
      label: 'MGMT 部门管理检查台',
      tier: 'MGMT',
      user: makeUser({
        user_id: 201,
        username: 'ops_head',
        name: '周主管',
        dept_code: 'OPS',
        dept_name: '运营组',
        tier_level: 'MGMT',
        available_tiers: ['MGMT', 'EMP'],
        roles: ['ROLE_DEPT_HEAD'],
        perm_codes: ['cockpit:overview:read', 'cockpit:alerts:read', 'cockpit:alerts:supervise'],
      }),
      expectedPath: '/workbench/mgmt',
    },
    {
      label: 'GM 总经理驾驶舱',
      tier: 'GM',
      user: makeUser({
        user_id: 301,
        username: 'gm_boss',
        name: '王总',
        dept_code: 'GM',
        dept_name: '总经办',
        tier_level: 'GM',
        available_tiers: ['GM', 'MGMT', 'EMP'],
        roles: ['ROLE_GM'],
        perm_codes: [
          'cockpit:overview:read',
          'cockpit:alerts:read',
          'cockpit:alerts:supervise',
          'reports:ad_roi:lock_target',
          'proc:cost:view',
        ],
        mask_cost_price: false,
      }),
      expectedPath: '/cockpit',
    },
    {
      label: 'ADMIN 系统管理与健康诊断',
      tier: 'ADMIN',
      user: makeUser({
        user_id: 401,
        username: 'sys_admin',
        name: '系统管理员',
        dept_code: 'IT',
        dept_name: '信息部',
        tier_level: 'ADMIN',
        available_tiers: ['ADMIN'],
        roles: ['ROLE_SYS_ADMIN'],
        perm_codes: ['sys:user:manage', 'sys:audit:read', 'sys:health:read'],
      }),
      expectedPath: '/system-health',
    },
  ])('登录 $label 后自动路由至 $expectedPath', async ({ user, expectedPath }) => {
    const activePinia = createPinia()
    setActivePinia(activePinia)
    vi.spyOn(authApi, 'loginApi').mockResolvedValueOnce(makeLoginResponse(user))

    const router = createAppRouter(createMemoryHistory())
    await router.push('/login')
    await router.isReady()

    const wrapper = mount(LoginView, {
      global: {
        plugins: [activePinia, router, ElementPlus],
      },
    })

    await wrapper.find('[data-testid="login-username-input"]').setValue(user.username)
    await wrapper.find('[data-testid="login-password-input"]').setValue('Secret#2026')
    await wrapper.find('form').trigger('submit.prevent')

    await vi.waitFor(() => {
      expect(router.currentRoute.value.path).toBe(expectedPath)
    })

    const authStore = useAuthStore()
    expect(authStore.token).toBe(`jwt-token-${user.username}`)
    expect(authStore.user?.username).toBe(user.username)
    expect(authStore.activeTier).toBe(user.tier_level)
  })

  it('未登录访问受保护路由跳转 /login?redirect=...；公开 /system-health 放行', async () => {
    const router = createAppRouter(createMemoryHistory())

    await router.push('/cockpit')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('Login')
    expect(router.currentRoute.value.query.redirect).toBe('/cockpit')

    await router.push('/system-health')
    expect(router.currentRoute.value.name).toBe('SystemHealth')
  })

  it('路由守卫在有 token 但无 user 时自动水合 fetchMe，并把越权角色拦截至 /403', async () => {
    const empUser = makeUser({
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_CS_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'cs:assistant:use'],
    })
    const fetchMeSpy = vi.spyOn(authApi, 'fetchAuthMeApi').mockResolvedValueOnce(empUser)

    const authStore = useAuthStore()
    authStore.setToken('persisted-jwt-token')
    expect(authStore.user).toBeNull()

    const router = createAppRouter(createMemoryHistory())
    // 尝试越权访问总经理驾驶舱 (/cockpit)
    await router.push('/cockpit')
    await router.isReady()

    expect(fetchMeSpy).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.name).toBe('Forbidden')
    expect(router.currentRoute.value.query.from).toBe('/cockpit')

    // 尝试越权访问无权限码的采购页面 (/procurement)
    await router.push('/procurement')
    expect(router.currentRoute.value.name).toBe('Forbidden')
    expect(router.currentRoute.value.query.reason).toBe('perm')

    // 访问自身授权的员工执行台与客服助手页面均放行
    await router.push('/workbench/emp')
    expect(router.currentRoute.value.name).toBe('EmpWorkbench')

    await router.push('/cs-assistant')
    expect(router.currentRoute.value.name).toBe('CsAssistantCenter')
  })

  it('多层级跨角色用户在顶栏展示层级切换器并可无缝切换工作台；单层级用户隐藏切换器', async () => {
    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    const gmUser = makeUser({
      tier_level: 'GM',
      available_tiers: ['GM', 'MGMT', 'EMP'],
      roles: ['ROLE_GM'],
      perm_codes: ['cockpit:overview:read', 'cockpit:alerts:read', 'cockpit:alerts:supervise'],
      mask_cost_price: false,
    })
    authStore.setToken('gm-token')
    authStore.setUser(gmUser)

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cockpit')
    await router.isReady()

    const wrapper = mount(WorkbenchLayout, {
      global: {
        plugins: [
          activePinia,
          router,
          ElementPlus,
          {
            install(app) {
              registerDirectives(app)
            },
          },
        ],
      },
    })

    expect(wrapper.find('[data-testid="tier-switcher"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="active-tier-badge"]').text()).toContain('GM')

    // 切换至 MGMT 管理检查层
    await wrapper.find('[data-testid="tier-switch-MGMT"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.path).toBe('/workbench/mgmt')
    })
    expect(authStore.activeTier).toBe('MGMT')
    expect(wrapper.find('[data-testid="active-tier-badge"]').text()).toContain('MGMT')

    // 切换为单层级 EMP 用户 -> 切换器消失
    authStore.setUser(
      makeUser({
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_CS_SPEC'],
        perm_codes: ['cockpit:alerts:read'],
      }),
    )
    await nextTick()
    expect(wrapper.find('[data-testid="tier-switcher"]').exists()).toBe(false)
  })

  it('v-perm 指令物理移除未授权按钮，支持 hide 模式与 authStore.permCodes 响应式变更', async () => {
    const authStore = useAuthStore()
    authStore.setToken('emp-token')
    authStore.setUser(
      makeUser({
        perm_codes: ['product:spu:write'],
      }),
    )

    const HostComponent = defineComponent({
      template: `
        <div>
          <button id="btn-allowed" v-perm="'product:spu:write'">新建商品</button>
          <button id="btn-denied" v-perm="'reports:ad_roi:lock_target'">锁定ROI</button>
          <button id="btn-hidden" v-perm="{ perm: 'cockpit:alerts:supervise', mode: 'hide' }">督办</button>
          <button id="btn-any" v-perm="['non:exist', 'product:spu:write']">任一命中</button>
          <button id="btn-all" v-perm="{ perm: ['product:spu:write', 'proc:po:write'], match: 'all' }">全部命中</button>
        </div>
      `,
    })

    const wrapper = mount(HostComponent, {
      global: {
        plugins: [
          {
            install(app) {
              registerDirectives(app)
            },
          },
        ],
      },
    })

    expect(wrapper.find('#btn-allowed').exists()).toBe(true)
    // 默认 remove 模式物理移出 DOM
    expect(wrapper.find('#btn-denied').exists()).toBe(false)
    // hide 模式保留 DOM 但设置 display: none
    const hiddenBtn = wrapper.find('#btn-hidden')
    expect(hiddenBtn.exists()).toBe(true)
    expect((hiddenBtn.element as HTMLElement).style.display).toBe('none')
    expect(wrapper.find('#btn-any').exists()).toBe(true)
    expect(wrapper.find('#btn-all').exists()).toBe(false)

    // 权限动态升级为 GM -> 被移除按钮自动响应恢复到 DOM
    authStore.setUser(
      makeUser({
        tier_level: 'GM',
        available_tiers: ['GM', 'MGMT', 'EMP'],
        roles: ['ROLE_GM'],
        perm_codes: [
          'product:spu:write',
          'reports:ad_roi:lock_target',
          'cockpit:alerts:supervise',
          'proc:po:write',
        ],
      }),
    )
    await nextTick()

    expect(wrapper.find('#btn-denied').exists()).toBe(true)
    expect((wrapper.find('#btn-hidden').element as HTMLElement).style.display).not.toBe('none')
    expect(wrapper.find('#btn-all').exists()).toBe(true)

    // 登出后全部受控按钮自动移除
    authStore.logout()
    await nextTick()
    expect(wrapper.find('#btn-allowed').exists()).toBe(false)
    expect(wrapper.find('#btn-denied').exists()).toBe(false)
  })

  it('开发态免密预览开启时：访问 / 自动调用 devAutoLoginApi 直达 /cockpit，且 LoginView 展示一键免密角色胶囊', async () => {
    setDevAutoLoginOverrideForTest(true)
    const gmUser = makeUser({
      user_id: 301,
      username: 'gm',
      name: '林总',
      dept_code: 'GM',
      dept_name: '总经办',
      tier_level: 'GM',
      available_tiers: ['GM', 'MGMT', 'EMP'],
      roles: ['ROLE_GM'],
      perm_codes: ['cockpit:overview:read', 'cockpit:alerts:read'],
      mask_cost_price: false,
    })

    const autoSpy = vi
      .spyOn(authApi, 'devAutoLoginApi')
      .mockResolvedValue(makeLoginResponse(gmUser))
    vi.spyOn(authApi, 'listDevAccountsApi').mockResolvedValue([
      { username: 'gm', real_name: '林总', dept_code: 'GM', role_codes: ['ROLE_GM'] },
      {
        username: 'designer',
        real_name: '视觉设计师',
        dept_code: 'VISUAL',
        role_codes: ['ROLE_DESIGNER'],
      },
    ])

    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    await router.isReady()

    expect(autoSpy).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe('/cockpit')

    const authStore = useAuthStore()
    expect(authStore.isAuthenticated).toBe(true)
    expect(authStore.user?.username).toBe('gm')

    // 主动退出后回到 /login 不被自动弹回，且显示免密一键进入面板
    authStore.logout({ manual: true })
    await router.push('/login')
    expect(router.currentRoute.value.name).toBe('Login')

    const loginWrapper = mount(LoginView, {
      global: {
        plugins: [router, ElementPlus],
      },
    })
    expect(loginWrapper.find('[data-testid="dev-quick-login-panel"]').exists()).toBe(true)
    await loginWrapper.find('[data-testid="dev-quick-enter-gm"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.path).toBe('/cockpit')
    })
  })

  it('开发态免密预览开启但后端返回 403 时，优雅回退至 /login 且不触发无限循环', async () => {
    setDevAutoLoginOverrideForTest(true)
    const autoSpy = vi.spyOn(authApi, 'devAutoLoginApi').mockRejectedValue(
      new ApiBizError({
        httpStatus: 403,
        code: 40301,
        message: '仅开发环境开启免密预览时允许调用',
        traceId: 'tr-dev-403',
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/')
    await router.isReady()

    expect(autoSpy).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.name).toBe('Login')
  })
})
