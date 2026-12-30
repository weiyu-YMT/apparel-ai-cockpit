import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData, LoginResponseData, WorkbenchTier } from '@/api/auth'
import * as authApi from '@/api/auth'
import { ApiBizError } from '@/api/http'
import { getTierNavItems, WORKBENCH_NAV_ITEMS } from '@/config/navigation'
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

describe('角色直达业务主页路由、遗留 /workbench/* 重定向、403 守卫与 v-perm 指令', () => {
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
      label: '视觉设计师直达视觉保真工作室',
      tier: 'EMP',
      user: makeUser({
        user_id: 102,
        username: 'designer',
        name: '许设计师',
        dept_code: 'VISUAL',
        dept_name: '视觉组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_DESIGNER'],
        perm_codes: ['cockpit:alerts:read', 'visual:package:read', 'visual:package:write'],
      }),
      expectedPath: '/visual/packages',
    },
    {
      label: '一线客服直达客服智能工作台',
      tier: 'EMP',
      user: makeUser({
        username: 'emp_cs',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_CS_SPEC'],
        perm_codes: ['cockpit:alerts:read', 'cs:assistant:use'],
      }),
      expectedPath: '/cs/assistant',
    },
    {
      label: '后道仓管直达客服品控闭环工作台',
      tier: 'EMP',
      user: makeUser({
        user_id: 103,
        username: 'warehouse_qc',
        name: '仓管老周',
        dept_code: 'WAREHOUSE',
        dept_name: '仓储质检',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_WAREHOUSE_QC'],
        perm_codes: ['cockpit:alerts:read', 'cs:qc_defect:warehouse_sign'],
      }),
      expectedPath: '/cs/assistant',
    },
    {
      label: '采购专员直达采购与入库对账台',
      tier: 'EMP',
      user: makeUser({
        user_id: 104,
        username: 'proc_spec',
        name: '采购专员',
        dept_code: 'PROC',
        dept_name: '采购组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_PROC_SPEC'],
        perm_codes: ['cockpit:alerts:read', 'proc:po:read', 'proc:cost:view'],
        mask_cost_price: false,
      }),
      expectedPath: '/procurement/workbench',
    },
    {
      label: '商品专员直达商品主档',
      tier: 'EMP',
      user: makeUser({
        user_id: 105,
        username: 'prod_spec',
        name: '商品专员',
        dept_code: 'PROD',
        dept_name: '商品组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_PROD_SPEC'],
        perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'product:spu:write'],
      }),
      expectedPath: '/products/master',
    },
    {
      label: '合规专员直达价格与合规风控',
      tier: 'EMP',
      user: makeUser({
        user_id: 106,
        username: 'compliance_spec',
        name: '合规专员',
        dept_code: 'OPS',
        dept_name: '合规组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_COMPLIANCE'],
        perm_codes: ['cockpit:alerts:read', 'ops:patrol:scan'],
      }),
      expectedPath: '/risk/compliance',
    },
    {
      label: '运营主管（有上架权限）直达四渠道上架流水线',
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
        perm_codes: [
          'cockpit:overview:read',
          'cockpit:alerts:read',
          'cockpit:alerts:supervise',
          'ops:listing:read',
        ],
      }),
      expectedPath: '/listings/pipeline',
    },
    {
      label: '运营主管（仅异常督办权限）直达异常督办中心',
      tier: 'MGMT',
      user: makeUser({
        user_id: 202,
        username: 'ops_head_alerts',
        name: '周主管',
        dept_code: 'OPS',
        dept_name: '运营组',
        tier_level: 'MGMT',
        available_tiers: ['MGMT', 'EMP'],
        roles: ['ROLE_DEPT_HEAD'],
        perm_codes: ['cockpit:overview:read', 'cockpit:alerts:read', 'cockpit:alerts:supervise'],
      }),
      expectedPath: '/alerts',
    },
    {
      label: 'GM 总经理直达总经理驾驶舱',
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
      label: 'ADMIN 系统管理员直达基础设施连通自检',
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
  ])('登录「$label」后自动直达 $expectedPath', async ({ user, expectedPath }) => {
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

  it('路由守卫自动水合 fetchMe，越权拦截至 /403，且遗留 /workbench/* 书签自动重定向至真实业务页', async () => {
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

    // EMP 越权访问 /workbench/mgmt 仍被拦截至 /403
    await router.push('/workbench/mgmt')
    expect(router.currentRoute.value.name).toBe('Forbidden')

    // 遗留书签 /workbench/emp 自动重定向至客服核心业务页 (/cs/assistant)
    await router.push('/workbench/emp')
    expect(router.currentRoute.value.path).toBe('/cs/assistant')
    expect(router.currentRoute.value.name).toBe('CsAssistantCenter')

    // 直接访问授权业务页放行
    await router.push('/cs-assistant')
    expect(router.currentRoute.value.name).toBe('CsAssistantCenter')
  })

  it('侧边栏与 ⌘K 菜单对 GM/MGMT/EMP 彻底隐藏 /workbench/* 占位页与 /system-health；仅 ADMIN 展示基础设施自检', () => {
    const allowAll = () => true

    for (const bizTier of ['GM', 'MGMT', 'EMP'] as const) {
      const items = getTierNavItems(bizTier, allowAll)
      expect(items.some((item) => item.path.startsWith('/workbench/'))).toBe(false)
      expect(items.some((item) => item.path === '/system-health')).toBe(false)
    }

    const adminItems = getTierNavItems('ADMIN', (code) =>
      Array.isArray(code) ? code.includes('sys:health:read') : code === 'sys:health:read',
    )
    expect(adminItems.map((item) => item.path)).toEqual(['/system-health'])

    // ⌘K 描述文案保持纯中文业务表达，无研发内部编码
    const allDescriptions = WORKBENCH_NAV_ITEMS.map((item) => item.description).join(' ')
    expect(allDescriptions).not.toMatch(/40303|42211|CHK-\d+|REQ-\d+|app_rw_user|Mode [AB]/)
  })

  it('用户菜单仅展示清爽中文姓名与部门职务，彻底移除层级切换器与技术字段，并按权限动态更新侧边栏导航', async () => {
    setDevAutoLoginOverrideForTest(true)
    vi.spyOn(authApi, 'listDevAccountsApi').mockResolvedValue([
      { username: 'gm', real_name: '林总', dept_code: 'GM', dept_name: '总经办', role_codes: ['ROLE_GM'] },
      {
        username: 'designer',
        real_name: '许设计师',
        dept_code: 'VISUAL',
        dept_name: '视觉组',
        role_codes: ['ROLE_DESIGNER'],
      },
      {
        username: 'sys_admin',
        real_name: '系统运维',
        dept_code: 'IT',
        dept_name: '信息部',
        role_codes: ['ROLE_SYS_ADMIN'],
      },
    ])

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    const gmUser = makeUser({
      username: 'gm',
      name: '林总',
      dept_code: 'GM',
      dept_name: '总经办',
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

    await vi.waitFor(() => {
      expect(wrapper.find('[data-testid="quick-role-designer"]').text()).toContain('许设计师')
    })

    // 彻底移除旧层级切换器、active-tier-badge、技术角色码、账号/成本隔离字段与 sys_admin 选项
    expect(wrapper.find('[data-testid="tier-switcher"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="active-tier-badge"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="quick-role-sys_admin"]').exists()).toBe(false)

    const profileHeader = wrapper.find('[data-testid="user-profile-header"]')
    expect(profileHeader.text()).toContain('林总')
    expect(profileHeader.text()).toContain('总经办')
    expect(profileHeader.text()).not.toContain('ROLE_GM')
    expect(profileHeader.text()).not.toContain('账号：')
    expect(profileHeader.text()).not.toContain('成本隔离')

    const designerOptionText = wrapper.find('[data-testid="quick-role-designer"]').text()
    expect(designerOptionText).toContain('许设计师')
    expect(designerOptionText).toContain('视觉组')
    expect(designerOptionText).not.toContain('designer')
    expect(designerOptionText).not.toContain('脱敏')

    // 侧边栏纯按 perm_codes 动态裁剪，业务岗不显示基础设施自检
    expect(wrapper.find('[data-testid="nav-item-cockpit"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="nav-item-alerts-center"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="nav-item-visual-packages"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="nav-item-system-health"]').exists()).toBe(false)

    // 遗留书签 /workbench/mgmt 自动重定向至 /alerts
    await router.push('/workbench/mgmt')
    expect(router.currentRoute.value.path).toBe('/alerts')

    // 动态变更用户权限为视觉设计师 -> 侧边栏自动移除驾驶舱、显示视觉保真工作室
    authStore.setUser(
      makeUser({
        username: 'designer',
        name: '许设计师',
        dept_code: 'VISUAL',
        dept_name: '视觉组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_DESIGNER'],
        perm_codes: ['cockpit:alerts:read', 'visual:package:read'],
      }),
    )
    await nextTick()
    expect(wrapper.find('[data-testid="nav-item-cockpit"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="nav-item-visual-packages"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="nav-item-system-health"]').exists()).toBe(false)

    wrapper.unmount()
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
    expect(wrapper.find('#btn-denied').exists()).toBe(false)
    const hiddenBtn = wrapper.find('#btn-hidden')
    expect(hiddenBtn.exists()).toBe(true)
    expect((hiddenBtn.element as HTMLElement).style.display).toBe('none')
    expect(wrapper.find('#btn-any').exists()).toBe(true)
    expect(wrapper.find('#btn-all').exists()).toBe(false)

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

    authStore.logout()
    await nextTick()
    expect(wrapper.find('#btn-allowed').exists()).toBe(false)
    expect(wrapper.find('#btn-denied').exists()).toBe(false)
  })

  it('开发态免密预览开启时：访问 / 自动调用 devAutoLoginApi 直达 /cockpit，且一键切换角色直达对应核心业务主页', async () => {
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
    const designerUser = makeUser({
      user_id: 302,
      username: 'designer',
      name: '许设计师',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_DESIGNER'],
      perm_codes: ['cockpit:alerts:read', 'visual:package:read'],
      mask_cost_price: true,
    })

    const autoSpy = vi
      .spyOn(authApi, 'devAutoLoginApi')
      .mockImplementation(async (username?: string) => {
        if (username === 'designer') {
          return makeLoginResponse(designerUser)
        }
        return makeLoginResponse(gmUser)
      })
    vi.spyOn(authApi, 'listDevAccountsApi').mockResolvedValue([
      { username: 'gm', real_name: '林总', dept_code: 'GM', role_codes: ['ROLE_GM'] },
      {
        username: 'designer',
        real_name: '许设计师',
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
    await loginWrapper.find('[data-testid="dev-quick-enter-designer"]').trigger('click')
    await vi.waitFor(() => {
      expect(router.currentRoute.value.path).toBe('/visual/packages')
    })
    loginWrapper.unmount()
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

  it('侧边栏默认展开展示 6 大业务分类与中文菜单名，按角色自动裁剪空分组，并支持折叠切换', async () => {
    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()

    const fullGmUser = makeUser({
      username: 'gm',
      name: '林总',
      dept_code: 'GM',
      dept_name: '总经办',
      tier_level: 'GM',
      available_tiers: ['GM', 'MGMT', 'EMP'],
      roles: ['ROLE_GM'],
      perm_codes: [
        'cockpit:overview:read',
        'reports:sales:read',
        'cockpit:alerts:read',
        'ops:listing:read',
        'ops:patrol:scan',
        'ops:inventory:read',
        'ops:reviews:read',
        'product:spu:read',
        'product:live:read',
        'product:sample:read',
        'proc:po:read',
        'supplier:profile:read',
        'visual:package:read',
        'cs:assistant:use',
      ],
      mask_cost_price: false,
    })
    authStore.setToken('gm-full-token')
    authStore.setUser(fullGmUser)

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cockpit')
    await router.isReady()

    const wrapper = mount(WorkbenchLayout, {
      global: {
        stubs: {
          RouterView: { template: '<div data-testid="stub-router-view" />' },
        },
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

    // 1. GM 默认展开态展示全部 6 大业务分组与中文标签（无系统运维分组）
    const sidebar = wrapper.find('[data-testid="workbench-sidebar"]')
    expect(sidebar.classes()).not.toContain('is-collapsed')
    for (const group of ['总览与督办', '运营', '商品', '采购', '设计', '客服']) {
      expect(sidebar.find(`[data-testid="nav-group-${group}"]`).exists()).toBe(true)
    }
    expect(sidebar.find('[data-testid="nav-group-系统运维"]').exists()).toBe(false)
    expect(sidebar.find('[data-testid="nav-item-cockpit"]').text()).toContain('总经理驾驶舱')
    expect(sidebar.find('[data-testid="nav-item-listings-pipeline"]').text()).toContain('四渠道上架')
    expect(sidebar.find('[data-testid="nav-item-products"]').text()).toContain('商品主档')
    expect(sidebar.find('[data-testid="nav-item-procurement"]').text()).toContain('采购与对账')
    expect(sidebar.find('[data-testid="nav-item-visual-packages"]').text()).toContain('视觉与白底图')
    expect(sidebar.find('[data-testid="nav-item-cs-assistant"]').text()).toContain('客服工作台')

    // 2. 点击折叠按钮 -> 切换为 68px 图标态，隐藏分组标题与文字标签；再点击恢复展开
    await sidebar.find('[data-testid="rail-collapse-toggle"]').trigger('click')
    await nextTick()
    expect(sidebar.classes()).toContain('is-collapsed')
    expect(sidebar.find('[data-testid="nav-group-运营"]').exists()).toBe(false)
    expect(sidebar.find('.aj-rail__label').exists()).toBe(false)

    await sidebar.find('[data-testid="rail-collapse-toggle"]').trigger('click')
    await nextTick()
    expect(sidebar.classes()).not.toContain('is-collapsed')
    expect(sidebar.find('[data-testid="nav-group-运营"]').exists()).toBe(true)
    expect(sidebar.find('.aj-rail__label').exists()).toBe(true)

    // 3. 切换为视觉设计师 -> 仅渲染有权限的非空分组（总览与督办 / 设计），空分组自动隐藏
    authStore.setUser(
      makeUser({
        username: 'designer',
        name: '许设计师',
        dept_code: 'VISUAL',
        dept_name: '视觉组',
        tier_level: 'EMP',
        available_tiers: ['EMP'],
        roles: ['ROLE_DESIGNER'],
        perm_codes: ['cockpit:alerts:read', 'visual:package:read'],
      }),
    )
    await nextTick()
    expect(sidebar.find('[data-testid="nav-group-总览与督办"]').exists()).toBe(true)
    expect(sidebar.find('[data-testid="nav-group-设计"]').exists()).toBe(true)
    expect(sidebar.find('[data-testid="nav-group-运营"]').exists()).toBe(false)
    expect(sidebar.find('[data-testid="nav-group-商品"]').exists()).toBe(false)
    expect(sidebar.find('[data-testid="nav-group-采购"]').exists()).toBe(false)
    expect(sidebar.find('[data-testid="nav-group-客服"]').exists()).toBe(false)

    wrapper.unmount()
  })
})
