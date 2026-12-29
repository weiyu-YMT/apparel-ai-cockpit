import { describe, it, expect, beforeEach, vi } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'
import { defineComponent, h, ref } from 'vue'
import ElementPlus from 'element-plus'

import AjKpiCard from '@/components/AjKpiCard.vue'
import AjChannelChip from '@/components/AjChannelChip.vue'
import AjSegmented from '@/components/AjSegmented.vue'
import AjBulkActionBar from '@/components/AjBulkActionBar.vue'
import AjSparkline from '@/components/AjSparkline.vue'
import AjGarmentCell from '@/components/AjGarmentCell.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import SlaCountdownBadge from '@/components/SlaCountdownBadge.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import ExcelImportDrawer from '@/components/ExcelImportDrawer.vue'
import WorkbenchLayout from '@/layouts/WorkbenchLayout.vue'
import { useAuthStore } from '@/stores/authStore'
import {
  prefersReducedMotion,
  shouldAnimateRouteEnter,
  resetVisitedMotionKeys,
  useCountUp,
} from '@/composables/useAtelierMotion'
import {
  AJ_JEWEL_PALETTE,
  AJ_CHANNEL_CHART_COLORS,
  applyAjChartDefaults,
  buildAjSmoothLineSeries,
} from '@/utils/ajCharts'
import {
  formatHumanSettlement,
  formatHumanTime,
  resolveAlertSourceRoute,
  useCrossPageFlow,
} from '@/utils/crossPageFlows'

function mockReducedMotion(matches: boolean): void {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('prefers-reduced-motion') ? matches : false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })
}

describe('Atelier Jewel v2 Phase 1 Foundation Primitives', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    setActivePinia(createPinia())
    resetVisitedMotionKeys()
    mockReducedMotion(false)
  })

  it('AjKpiCard renders hero dark variant, champagne delta, clickable interaction, and restricts breathe pulse to red danger dots', async () => {
    const heroWrapper = mount(AjKpiCard, {
      props: {
        variant: 'hero',
        label: '全渠道月度净 GMV',
        prefix: '¥',
        value: '4,820,600',
        delta: '+18.4% 环比',
        sparkData: [120, 145, 138, 170, 195, 224],
        testId: 'kpi-hero-gmv',
      },
    })

    expect(heroWrapper.attributes('data-variant')).toBe('hero')
    expect(heroWrapper.classes()).toContain('aj-kpi--hero')
    expect(heroWrapper.find('.aj-kpi__delta--champagne').text()).toContain('+18.4%')
    expect(heroWrapper.find('[data-testid="aj-sparkline"]').exists()).toBe(true)

    const dangerClickable = mount(AjKpiCard, {
      props: {
        label: '红灯未消警',
        value: 5,
        unit: '条',
        dotTone: 'danger',
        pulse: true,
        clickable: true,
        miniBars: [
          { value: 10 },
          { value: 25 },
          { value: 15 },
          { value: 40 },
          { value: 30 },
          { value: 50 },
          { value: 99 },
        ],
      },
    })

    expect(dangerClickable.element.tagName).toBe('BUTTON')
    expect(dangerClickable.find('.aj-kpi__dot.is-danger.aj-breathe-dot').exists()).toBe(true)
    expect(dangerClickable.findAll('.aj-kpi__bar')).toHaveLength(6)
    await dangerClickable.trigger('click')
    expect(dangerClickable.emitted('click')).toHaveLength(1)

    const nonDangerPulse = mount(AjKpiCard, {
      props: {
        label: '综合售罄率',
        value: '78.6%',
        dotTone: 'success',
        pulse: true,
        ringPercent: 78.6,
      },
    })
    expect(nonDangerPulse.find('.aj-breathe-dot').exists()).toBe(false)
    expect(nonDangerPulse.find('.aj-kpi__ring').exists()).toBe(true)
  })

  it('AjChannelChip maps strictly our 4 project channels (TMALL/DOUYIN/WECHAT_VIDEO/XIAOHONGSHU) with zero JD', () => {
    const cases: Array<[string, string, string]> = [
      ['TMALL', '天猫', 'TMALL'],
      ['DOUYIN', '抖音', 'DOUYIN'],
      ['WECHAT_VIDEO', '视频号', 'WECHAT_VIDEO'],
      ['XIAOHONGSHU', '小红书', 'XIAOHONGSHU'],
      ['QIANCHUAN_CARD', '千川商品卡', 'DOUYIN'],
      ['WECHAT_HEAT', '视频号加热', 'WECHAT_VIDEO'],
    ]

    for (const [input, expectedLabel, expectedCode] of cases) {
      const wrapper = mount(AjChannelChip, { props: { channel: input } })
      expect(wrapper.text().trim()).toBe(expectedLabel)
      expect(wrapper.attributes('data-channel')).toBe(expectedCode)
    }

    expect(Object.keys(AJ_CHANNEL_CHART_COLORS)).toEqual([
      'TMALL',
      'DOUYIN',
      'WECHAT_VIDEO',
      'XIAOHONGSHU',
    ])
  })

  it('AjSegmented switches active option and emits update:modelValue & change without redundant emits', async () => {
    const wrapper = mount(AjSegmented, {
      props: {
        modelValue: 'ALL',
        tone: 'dark',
        options: [
          { value: 'ALL', label: '全部', count: 24 },
          { value: 'HIGH', label: '红灯预警', count: 5 },
          { value: 'MEDIUM', label: '黄灯常规', count: 12 },
        ],
      },
    })

    expect(wrapper.find('[data-testid="aj-seg-opt-ALL"]').classes()).toContain('is-active')
    await wrapper.find('[data-testid="aj-seg-opt-ALL"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')).toBeUndefined()

    await wrapper.find('[data-testid="aj-seg-opt-HIGH"]').trigger('click')
    expect(wrapper.emitted('update:modelValue')?.[0]).toEqual(['HIGH'])
    expect(wrapper.emitted('change')?.[0]).toEqual(['HIGH'])
  })

  it('AjBulkActionBar toggles visibility by count and emits clear', async () => {
    const wrapper = mount(AjBulkActionBar, {
      props: { count: 0 },
      global: { plugins: [ElementPlus] },
    })
    expect(wrapper.classes()).not.toContain('is-visible')
    expect(wrapper.attributes('aria-hidden')).toBe('true')

    await wrapper.setProps({ count: 3 })
    expect(wrapper.classes()).toContain('is-visible')
    expect(wrapper.attributes('aria-hidden')).toBe('false')
    expect(wrapper.text()).toContain('已选 3 项')

    await wrapper.find('[data-testid="bulk-action-clear-btn"]').trigger('click')
    expect(wrapper.emitted('clear')).toHaveLength(1)
  })

  it('AjSparkline renders smooth cubic Bezier curves; AjGarmentCell rejects unsafe image URLs; AjPageHeader renders header slots', () => {
    const spark = mount(AjSparkline, {
      props: { data: [10, 22, 18, 35, 28, 44], color: '#2D5BFF' },
    })
    const paths = spark.findAll('path')
    expect(paths.length).toBe(2)
    expect(paths[1]?.attributes('d')).toContain(' C ')
    expect(spark.find('circle').exists()).toBe(true)

    const unsafeGarment = mount(AjGarmentCell, {
      props: {
        title: '高领羊绒针织衫',
        code: 'SPU-2026-001',
        imageUrl: 'javascript:alert(1)',
      },
    })
    expect(unsafeGarment.find('img').exists()).toBe(false)
    expect(unsafeGarment.find('.aj-garment-cell__placeholder').exists()).toBe(true)

    const safeGarment = mount(AjGarmentCell, {
      props: {
        title: '双面呢羊毛大衣',
        code: 'SPU-2026-002',
        imageUrl: 'https://cdn.example.com/coat.jpg',
        compact: true,
      },
    })
    expect(safeGarment.find('img').attributes('src')).toBe('https://cdn.example.com/coat.jpg')
    expect(safeGarment.classes()).toContain('is-compact')

    const header = mount(AjPageHeader, {
      props: {
        title: '总经理驾驶舱',
        subtitle: '全渠道经营总览与红灯闭环监控',
        pageId: 'PAGE-002',
        badge: 'LIVE',
      },
      slots: {
        actions: '<button class="test-action-btn">导出</button>',
      },
    })
    expect(header.text()).toContain('总经理驾驶舱')
    expect(header.text()).toContain('PAGE-002')
    expect(header.find('.test-action-btn').exists()).toBe(true)
  })

  it('useAtelierMotion enforces one-shot route entry and honors prefers-reduced-motion', () => {
    expect(prefersReducedMotion()).toBe(false)
    expect(shouldAnimateRouteEnter('cockpit')).toBe(true)
    expect(shouldAnimateRouteEnter('cockpit')).toBe(false)

    mockReducedMotion(true)
    expect(prefersReducedMotion()).toBe(true)
    expect(shouldAnimateRouteEnter('products')).toBe(false)

    let latestDisplay = ''
    const Harness = defineComponent({
      setup() {
        const target = ref(12840.5)
        const { displayValue } = useCountUp(target, { decimals: 1, routeKey: 'kpi-test' })
        return () => {
          latestDisplay = displayValue.value
          return h('span', displayValue.value)
        }
      },
    })
    mount(Harness)
    expect(latestDisplay).toBe('12,840.5')
  })

  it('ajCharts merges charcoal tooltip and jewel palette without mutating source option', () => {
    const srcOption = {
      tooltip: { trigger: 'item' },
      series: [
        buildAjSmoothLineSeries({
          name: '净GMV',
          data: [100, 120, 140],
          color: AJ_CHANNEL_CHART_COLORS.TMALL,
        }),
      ],
    }
    const merged = applyAjChartDefaults(srcOption) as Record<string, unknown>
    expect(merged.color).toEqual([...AJ_JEWEL_PALETTE])
    expect((merged.tooltip as Record<string, unknown>).backgroundColor).toBe('#1C1D1F')
    expect((merged.tooltip as Record<string, unknown>).trigger).toBe('item')
    expect((srcOption.tooltip as Record<string, unknown>).backgroundColor).toBeUndefined()
  })

  it('SlaCountdownBadge breathes strictly on active HIGH severity and stops on terminal CLOSED status', () => {
    const activeHigh = mount(SlaCountdownBadge, {
      props: { severityLevel: 'HIGH', ticketStatus: 'PENDING_ACK' },
    })
    expect(activeHigh.find('.sev-dot.aj-breathe-dot').exists()).toBe(true)

    const closedHigh = mount(SlaCountdownBadge, {
      props: { severityLevel: 'HIGH', ticketStatus: 'CLOSED' },
    })
    expect(closedHigh.find('.sev-dot.aj-breathe-dot').exists()).toBe(false)

    const activeMedium = mount(SlaCountdownBadge, {
      props: { severityLevel: 'MEDIUM', ticketStatus: 'PENDING_ACK' },
    })
    expect(activeMedium.find('.sev-dot.aj-breathe-dot').exists()).toBe(false)
  })

  it('SmartBizTable supports compact density while preserving RULE-036 physical cost stripping', () => {
    const authStore = useAuthStore()
    authStore.user = {
      user_id: 1,
      username: 'emp_test',
      name: '测试专员',
      dept_code: 'OPS',
      dept_name: '运营部',
      roles: ['OPERATIONS_SPECIALIST'],
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      managed_channels: ['TMALL'],
      perm_codes: [],
      mask_cost_price: true,
    }

    const columns: SmartBizTableColumn[] = [
      { prop: 'spu_code', label: '货号' },
      { prop: 'unit_cost_price', label: '拿货单价' },
      { prop: 'total_order_amount', label: '采购总额' },
      { prop: 'sell_price', label: '售卖价', align: 'right' },
    ]

    const wrapper = mount(SmartBizTable, {
      props: {
        data: [
          {
            spu_code: 'SPU-01',
            unit_cost_price: 99,
            total_order_amount: 9900,
            sell_price: 299,
          },
        ],
        columns,
        density: 'compact',
      },
      global: { plugins: [ElementPlus] },
    })

    expect(wrapper.find('.aj-table--compact').exists()).toBe(true)
    const vm = wrapper.vm as unknown as {
      visibleColumns: SmartBizTableColumn[]
      strippedCostColumnCount: number
    }
    expect(vm.strippedCostColumnCount).toBe(2)
    expect(vm.visibleColumns.map((c) => c.prop)).toEqual(['spu_code', 'sell_price'])
  })

  it('ExcelImportDrawer supports standard template download via custom handler and CSV fallback (P2-03)', async () => {
    const createUrlSpy = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-template')
    const revokeUrlSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})

    const customHandler = vi.fn().mockResolvedValue(new Blob(['xlsx-bytes']))
    const withHandler = mount(ExcelImportDrawer, {
      props: {
        modelValue: true,
        uploadHandler: vi.fn(),
        downloadTemplateHandler: customHandler,
        templateFilename: 'spu-template.xlsx',
      },
      global: {
        plugins: [ElementPlus],
      },
    })
    await flushPromises()

    const btn = withHandler.find('[data-testid="excel-download-template-btn"]')
    expect(btn.exists()).toBe(true)
    await btn.trigger('click')
    await flushPromises()
    expect(customHandler).toHaveBeenCalledTimes(1)
    expect(createUrlSpy).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)
    expect(revokeUrlSpy).toHaveBeenCalledTimes(1)
    withHandler.unmount()

    const fallbackDrawer = mount(ExcelImportDrawer, {
      props: {
        modelValue: true,
        uploadHandler: vi.fn(),
        templateColumns: ['spu_code', 'spu_name'],
      },
      global: {
        plugins: [ElementPlus],
      },
    })
    await flushPromises()

    const fallbackVm = fallbackDrawer.vm as unknown as {
      buildTemplateCsvContent: (cols: string[]) => string
    }
    expect(fallbackVm.buildTemplateCsvContent(['spu_code', 'spu_name'])).toBe(
      '\uFEFFspu_code,spu_name\r\n',
    )

    await fallbackDrawer.find('[data-testid="excel-download-template-btn"]').trigger('click')
    await flushPromises()
    expect(createUrlSpy).toHaveBeenCalledTimes(2)
    fallbackDrawer.unmount()
  })

  it('WorkbenchLayout opens ⌘K quick-jump modal and navigates to matched route', async () => {
    const authStore = useAuthStore()
    authStore.setToken('mock-jwt')
    authStore.setUser({
      user_id: 99,
      username: 'gm_demo',
      name: '林致远',
      dept_code: 'EXEC',
      dept_name: '总经办',
      roles: ['ROLE_GM', 'ROLE_MERCH_MGR'],
      tier_level: 'GM',
      available_tiers: ['GM', 'MGMT'],
      managed_channels: ['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'],
      perm_codes: ['cockpit:alerts:read', 'product:spu:read'],
      mask_cost_price: false,
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/cockpit', name: 'Cockpit', component: { template: '<div>Cockpit</div>' } },
        {
          path: '/products/master',
          name: 'ProductsMaster',
          component: { template: '<div>Products</div>' },
        },
        { path: '/alerts', name: 'Alerts', component: { template: '<div>Alerts</div>' } },
      ],
    })
    await router.push('/cockpit')
    await router.isReady()

    const wrapper = mount(WorkbenchLayout, {
      global: {
        plugins: [ElementPlus, router],
      },
    })
    await flushPromises()

    const triggerBtn = wrapper.find('[data-testid="cmd-k-trigger"]')
    expect(triggerBtn.exists()).toBe(true)
    await triggerBtn.trigger('click')
    await flushPromises()

    expect(wrapper.find('[data-testid="cmd-k-dialog"]').exists()).toBe(true)
    const prodJumpBtn = wrapper.find('[data-testid="cmd-k-item-products"]')
    expect(prodJumpBtn.exists()).toBe(true)
    await prodJumpBtn.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/products/master')

    // v3 de-cluttered shell: zero noisy bottom prose footer, subtle rail info trigger present
    expect(wrapper.find('.aj-footer').exists()).toBe(false)
    expect(wrapper.find('[data-testid="rail-info-trigger"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="cockpit-alert-pills"]').exists()).toBe(true)
    wrapper.unmount()
  })

  it('AjPageHeader supports statusPill/statusTone/statusPulse and cleanly omits pageId badge when unset', () => {
    const cleanHeader = mount(AjPageHeader, {
      props: {
        title: '选品档案',
        subtitle: '主数据档案与多渠道定价同步',
        statusPill: '红灯 2 项',
        statusTone: 'danger',
        statusPulse: true,
      },
    })
    expect(cleanHeader.find('.aj-page-header__id').exists()).toBe(false)
    const pill = cleanHeader.find('[data-testid="aj-page-header-status"]')
    expect(pill.exists()).toBe(true)
    expect(pill.classes()).toContain('aj-pill--danger')
    expect(pill.find('.aj-breathe-dot').exists()).toBe(true)
    cleanHeader.unmount()

    const calmHeader = mount(AjPageHeader, {
      props: {
        title: '视觉素材库',
        statusPill: '全部通过',
        statusTone: 'success',
        statusPulse: true,
      },
    })
    expect(calmHeader.find('[data-testid="aj-page-header-status"] .aj-breathe-dot').exists()).toBe(
      false,
    )
    calmHeader.unmount()
  })

  it('useCrossPageFlow works safely without Vue Router and navigates + reads query when router is mounted', async () => {
    const RouterlessHost = defineComponent({
      setup() {
        const flow = useCrossPageFlow()
        return { flow }
      },
      template: '<div />',
    })
    const routerless = mount(RouterlessHost)
    const rlVm = routerless.vm as unknown as { flow: ReturnType<typeof useCrossPageFlow> }
    expect(rlVm.flow.readFlowQuery()).toEqual({})
    await expect(rlVm.flow.goToFlow('/products/master', { spu: 'SPU-001' })).resolves.toBeUndefined()
    routerless.unmount()

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/alerts', component: { template: '<div>Alerts</div>' } },
        { path: '/products/master', component: { template: '<div>Products</div>' } },
      ],
    })
    await router.push('/alerts?rule=CHK-001&severity=HIGH')
    await router.isReady()

    const RoutedHost = defineComponent({
      setup() {
        const flow = useCrossPageFlow()
        return { flow }
      },
      template: '<div />',
    })
    const routed = mount(RoutedHost, {
      global: { plugins: [router] },
    })
    const rVm = routed.vm as unknown as { flow: ReturnType<typeof useCrossPageFlow> }
    expect(rVm.flow.readFlowQuery()).toEqual({ rule: 'CHK-001', severity: 'HIGH' })

    await rVm.flow.goToFlow('/products/master', { spu: 'SPU-2026-01', empty: '', skip: undefined })
    expect(router.currentRoute.value.path).toBe('/products/master')
    expect(router.currentRoute.value.query).toEqual({ spu: 'SPU-2026-01' })
    routed.unmount()
  })

  it('resolveAlertSourceRoute, formatHumanTime, and formatHumanSettlement format business metadata cleanly', () => {
    expect(resolveAlertSourceRoute('CHK-001', 'SPU', 'SPU-100')).toEqual({
      label: '去商品主档',
      path: '/products/master',
      query: { spu: 'SPU-100' },
    })
    expect(resolveAlertSourceRoute('CHK-046', 'PO', 'PO-88')).toEqual({
      label: '去采购工作台',
      path: '/procurement/workbench',
      query: { po: 'PO-88' },
    })
    expect(resolveAlertSourceRoute('CHK-036', 'SPU', 'SPU-9')).toEqual({
      label: '去客服品控闭环',
      path: '/cs/assistant',
      query: { mode: 'modeB', spu: 'SPU-9' },
    })
    expect(resolveAlertSourceRoute('CHK-011', 'SPU', 'SPU-2')).toEqual({
      label: '去风控中心',
      path: '/risk/compliance',
      query: { spu: 'SPU-2' },
    })
    expect(resolveAlertSourceRoute('CHK-054', 'LIVE', 'LS-7')).toEqual({
      label: '去直播排期',
      path: '/live-schedules',
      query: { schedule: 'LS-7' },
    })
    expect(resolveAlertSourceRoute(undefined, 'SAMPLE', 'SMP-01')).toEqual({
      label: '去样衣台账',
      path: '/samples',
      query: { sample_code: 'SMP-01' },
    })
    expect(resolveAlertSourceRoute('UNKNOWN', 'UNKNOWN', '')).toBeNull()

    expect(formatHumanTime('2026-12-28T22:07:22.123+08:00')).toBe('12-28 22:07')
    expect(formatHumanTime('2026-12-28')).toBe('12-28')
    expect(formatHumanTime('')).toBe('—')
    expect(formatHumanTime(null)).toBe('—')

    expect(formatHumanSettlement('{"cycle":"MONTHLY_30","deposit_rate":0.3}')).toBe(
      '月结 30 天 · 定金 30%',
    )
    expect(formatHumanSettlement({ cycle: 'PREPAID', rebate: '2%' })).toBe('预付全款 · 返点 2%')
    expect(formatHumanSettlement('货到付款')).toBe('货到付款')
    expect(formatHumanSettlement(null)).toBe('—')
  })
})
