import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as riskApi from '@/api/riskCompliance'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import RiskComplianceView from '@/views/RiskComplianceView.vue'

function makeOpsChannelUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 210,
    username: 'ops_channel',
    name: '渠道运营专员',
    dept_code: 'OPS',
    dept_name: '运营组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_OPS_CHANNEL'],
    managed_channels: ['TMALL', 'DOUYIN'],
    perm_codes: [
      'cockpit:alerts:read',
      'ops:price:read',
      'ops:price:apply',
      'ops:promo:recalc',
      'ops:patrol:scan',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeSampleLedgerRow(overrides: Partial<riskApi.PriceLedgerRowItem> = {}): riskApi.PriceLedgerRowItem {
  return {
    sku_id: 1001,
    spu_id: 88,
    spu_code: 'SPU-2026AW-088',
    spu_name: '冬季纯羊绒双面呢大衣',
    sku_code: 'SKU-088-CAM-M',
    color_name: '驼色',
    size_code: 'M',
    tag_orig_price: '1699.00',
    daily_sell_price: '1299.00',
    promo_floor_price: '1099.00',
    unit_cost_price: '420.00',
    welfare_registered: false,
    welfare_price: null,
    welfare_valid_until: null,
    welfare_active: false,
    price_freeze_flag: true,
    version: 2,
    updated_at: '2026-12-25T10:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-017 PAGE-010 店铺合规巡检与价格/促销/直播话术风控中心', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('价格底线: RULE-036 物理裁剪成本列、展示红灯冻结徽章、v-perm 拦截福利款/解冻权限与抽屉发起价格巡检 (CHK-008/020)', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-channel'
    authStore.user = makeOpsChannelUser()

    vi.spyOn(riskApi, 'listPriceLedger').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSampleLedgerRow()],
    })

    const operateSpy = vi.spyOn(riskApi, 'operatePriceLedger').mockResolvedValue({
      api_id: 'API-023',
      action: 'PATROL_PRICE_LEDGER',
      sku_code: null,
      ledger_version: null,
      tag_orig_price: null,
      daily_sell_price: null,
      promo_floor_price: null,
      welfare_registered: null,
      welfare_price: null,
      welfare_valid_until: null,
      price_freeze_flag: true,
      patrol_results: [
        {
          sku_code: 'SKU-088-CAM-M',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          expected_anchor_price: '1299.00',
          observed_sell_price: '1199.00',
          observed_display_price: '1199.00',
          is_exempt_welfare: false,
          welfare_expired: false,
          sell_price_mismatch: true,
          display_price_mismatch: true,
          price_freeze_flag: true,
          reasons: ['线上实售价 1199.00 低于核准价 1299.00 (CHK-008)', '主图展示价 1199.00 不符 (CHK-020)'],
          ticket_nos: ['ALT-CHK008-01', 'ALT-CHK020-01'],
        },
      ],
      frozen_sku_codes: ['SKU-088-CAM-M'],
      alert_tickets: ['ALT-CHK008-01', 'ALT-CHK020-01'],
      audit_log_id: 501,
      operated_at: '2026-12-25T10:15:00+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/risk/compliance')
    await router.isReady()

    const wrapper = mount(RiskComplianceView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="freeze-badge-SKU-088-CAM-M"]').exists()).toBe(true)
      })

      // 1. RULE-036: 非成本角色 (maskCostPrice=true) 物理移除“采购成本价”表头与 420.00 数据
      expect(wrapper.text()).not.toContain('采购成本价')
      expect(wrapper.text()).not.toContain('420.00')
      expect(wrapper.find('[data-testid="freeze-badge-SKU-088-CAM-M"]').text()).toContain('红灯冻结')

      // 2. v-perm="ops:price:approve": 渠道运营物理不可见审批福利款与复核解冻按钮
      expect(wrapper.find('[data-testid="edit-price-btn-SKU-088-CAM-M"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="register-welfare-btn-SKU-088-CAM-M"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="unfreeze-btn-SKU-088-CAM-M"]').exists()).toBe(false)

      // 3. 唤起「发起价格巡检」滑出抽屉执行价格与展示价巡检 -> 展示 CHK-008 + CHK-020 红灯工单
      await wrapper.find('[data-testid="open-price-patrol-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="price-patrol-sku-input"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="price-patrol-sku-input"]').setValue('SKU-088-CAM-M')
      await wrapper.find('[data-testid="price-patrol-sell-input"]').setValue('1199.00')
      await wrapper.find('[data-testid="price-patrol-display-input"]').setValue('1199.00')
      await wrapper.find('[data-testid="run-price-patrol-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="price-patrol-findings"]').exists()).toBe(true)
      })
      expect(operateSpy).toHaveBeenCalledTimes(1)
      expect(wrapper.find('[data-testid="price-patrol-findings"]').text()).toContain('ALT-CHK008-01')
      expect(wrapper.find('[data-testid="price-patrol-findings"]').text()).toContain('ALT-CHK020-01')
    } finally {
      wrapper.unmount()
    }
  })

  it('话术与试算 -> 大促券后试算 (TC-023): 单视图聚焦、阶梯满1200减150复算1149.00 vs 宣传999.00 (diff=-150.00, CHK-022) + 40002阶梯冲突提示', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-head'
    authStore.user = makeOpsChannelUser({
      roles: ['ROLE_DEPT_HEAD'],
      tier_level: 'MGMT',
      available_tiers: ['MGMT', 'EMP'],
      perm_codes: ['ops:price:read', 'ops:price:approve', 'ops:promo:recalc', 'ops:patrol:scan'],
    })

    vi.spyOn(riskApi, 'listPriceLedger').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })

    const promoSpy = vi.spyOn(riskApi, 'runPromoRecalcPatrol')
    promoSpy.mockResolvedValueOnce({
      api_id: 'API-024',
      activity_id: 'ACT-2026-WINTER-01',
      channel_code: 'TMALL',
      dry_run: false,
      error_count: 1,
      calc_results: [
        {
          sku_code: 'SKU-088-CAM-M',
          spu_code: 'SPU-2026AW-088',
          activity_price: '1299.00',
          full_reduce_amt: '150.00',
          coupon_discount_amt: '0.00',
          instant_discount_amt: '0.00',
          system_calc_price: '1149.00',
          claimed_price: '999.00',
          diff_amt: '-150.00',
          protection_floor_price: '1099.00',
          below_floor: false,
          is_expired_online: true,
          is_error: true,
          error_reasons: ['宣传券后价 999.00 与系统复算 1149.00 偏差 -150.00 元', '活动已结束超过 15 分钟横幅仍在线'],
          formula_desc: '1299.00 - 150.00(满1200减150) = 1149.00',
          red_ticket_id: 701,
          red_ticket_no: 'ALT-CHK022-01',
        },
      ],
      audit_log_id: 502,
      operated_at: '2026-12-25T00:20:00+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/risk/compliance')
    await router.isReady()

    const wrapper = mount(RiskComplianceView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      // 切换至「话术与试算」->「大促券后试算」（与直播话术检测互斥单视图，绝不上下堆叠）
      await wrapper.find('[data-testid="risk-tab-scriptPromo"]').trigger('click')
      await wrapper.find('[data-testid="calc-sub-promo"]').trigger('click')
      expect(wrapper.find('[data-testid="live-script-input"]').exists()).toBe(false)

      await wrapper.find('[data-testid="promo-sku-input"]').setValue('SKU-088-CAM-M')
      await wrapper.find('[data-testid="promo-formal-patrol-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="promo-calc-results"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="promo-system-price"]').text()).toContain('1149.00')
      expect(wrapper.find('[data-testid="promo-diff-amt"]').text()).toContain('-150.00')
      expect(wrapper.find('[data-testid="chk022-ticket-badge"]').text()).toContain('ALT-CHK022-01')
      expect(wrapper.find('[data-testid="promo-expired-badge"]').exists()).toBe(true)

      // 模拟 40002 阶梯规则自相矛盾
      promoSpy.mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.INVALID_PROMO_TIER,
          message: '满减阶梯门槛配置逻辑自相矛盾',
          traceId: 'tr-40002',
        }),
      )
      await wrapper.find('[data-testid="promo-dryrun-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="promo-40002-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="promo-40002-banner"]').text()).toContain('40002')
    } finally {
      wrapper.unmount()
    }
  })

  it('直播话术检测高亮与悬浮一键替换/跨页同步直播排期 + 线上巡店全维报告 (TC-022 CHK-018/019/021/011 与 42901 频控)', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-compliance'
    authStore.user = makeOpsChannelUser({
      user_id: 220,
      username: 'compliance_officer',
      dept_code: 'COMPLIANCE',
      roles: ['ROLE_COMPLIANCE'],
      tier_level: 'MGMT',
      available_tiers: ['MGMT'],
      perm_codes: [
        'cockpit:alerts:read',
        'ops:patrol:scan',
        'ops:price:read',
        'product:live:read',
      ],
    })

    vi.spyOn(riskApi, 'listPriceLedger').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })

    const scanSpy = vi.spyOn(riskApi, 'runRiskPatrolScan')
    // 第一次：直播话术 dry_run 高亮
    scanSpy.mockResolvedValueOnce({
      api_id: 'API-025',
      job_id: 'PATROL-SCRIPT-01',
      dry_run: true,
      scanned_cnt: 1,
      hit_summary: { HIGH: 1, MEDIUM: 0, LOW: 0 },
      hit_details: [
        {
          rule_code: 'CHK-011',
          severity_level: 'HIGH',
          scope: 'LIVE_SCRIPT',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'DOUYIN',
          evidence_snippet: '直播话术命中高危违规表达: 包治关节寒气',
          matched_terms: ['包治关节寒气'],
          replacements: { 包治关节寒气: '秋冬加厚保暖，日常防风护膝体感舒适' },
          suggested_fix: '将「包治关节寒气」替换为「秋冬加厚保暖，日常防风护膝体感舒适」',
          ticket_id: null,
          ticket_no: null,
        },
      ],
      sanitized_text: '姐妹们这款羊毛裤穿了秋冬加厚保暖，日常防风护膝体感舒适！',
      audit_log_id: null,
      operated_at: '2026-12-25T10:30:00+08:00',
    })

    // 第二次：线上巡店 TC-022 全维巡店（3红 + 1蓝）
    scanSpy.mockResolvedValueOnce({
      api_id: 'API-025',
      job_id: 'PATROL-SHOP-01',
      dry_run: false,
      scanned_cnt: 3,
      hit_summary: { HIGH: 3, MEDIUM: 0, LOW: 1 },
      hit_details: [
        {
          rule_code: 'CHK-018',
          severity_level: 'HIGH',
          scope: 'MAIN_IMG',
          spu_code: 'SPU-2026AW-081',
          channel_code: 'TMALL',
          evidence_snippet: '主图促销字占比 28% 超 20% 阈值且含极限词「全网销量第一」',
          matched_terms: ['全网销量第一'],
          replacements: { 全网销量第一: '店铺人气热销款' },
          suggested_fix: '更换纯净实拍主图',
          ticket_id: 801,
          ticket_no: 'ALT-CHK018-01',
        },
        {
          rule_code: 'CHK-021',
          severity_level: 'HIGH',
          scope: 'FABRIC_HANGTAG',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          evidence_snippet: '详情页写 100%纯羊毛，与吊牌 85%绵羊毛+15%桑蚕丝不符',
          matched_terms: ['100%纯羊毛'],
          replacements: {},
          suggested_fix: '修正详情页成分与吊牌逐字一致并提交合规双复核',
          ticket_id: 802,
          ticket_no: 'ALT-CHK021-01',
        },
        {
          rule_code: 'CHK-011',
          severity_level: 'HIGH',
          scope: 'LIVE_SCRIPT',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'DOUYIN',
          evidence_snippet: '晚场直播手卡写「穿了包治关节寒气」',
          matched_terms: ['包治关节寒气'],
          replacements: { 包治关节寒气: '秋冬加厚保暖，日常防风护膝体感舒适' },
          suggested_fix: '将「包治关节寒气」替换为「秋冬加厚保暖，日常防风护膝体感舒适」',
          ticket_id: 803,
          ticket_no: 'ALT-CHK011-01',
        },
        {
          rule_code: 'CHK-019',
          severity_level: 'LOW',
          scope: 'SIZE_TABLE',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          evidence_snippet: '详情页尺码表缺少在售尺码 XL',
          matched_terms: ['XL'],
          replacements: {},
          suggested_fix: '补全 XL 尺码实测数据',
          ticket_id: 804,
          ticket_no: 'ALT-CHK019-01',
        },
      ],
      sanitized_text: null,
      audit_log_id: 503,
      operated_at: '2026-12-25T10:35:00+08:00',
    })

    // 第三次：42901 5分钟频控
    scanSpy.mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.PATROL_SCAN_RATE_LIMITED,
        message: '全店深度扫描任务正在运行中，请勿5分钟内重复触发',
        traceId: 'tr-42901',
        data: { cooldown_sec: 280 },
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/risk/compliance?spu=SPU-2026AW-088')
    await router.isReady()

    const wrapper = mount(RiskComplianceView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      // 切换至「话术与试算」-> 直播话术检测：输入含违规医疗词的直播话术 -> 高亮并一键替换为安全话术
      await wrapper.find('[data-testid="risk-tab-scriptPromo"]').trigger('click')
      const scriptInput = wrapper.find('[data-testid="live-script-input"]')
      await scriptInput.setValue('姐妹们这款羊毛裤穿了包治关节寒气！')
      await wrapper.find('[data-testid="script-dryrun-scan-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="script-risk-mark"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="script-risk-mark"]').text()).toBe('包治关节寒气')

      await wrapper.find('[data-testid="apply-safe-script-btn"]').trigger('click')
      const textareaEl = wrapper.find<HTMLTextAreaElement>('[data-testid="live-script-input"]')
      expect(textareaEl.element.value).toContain('秋冬加厚保暖，日常防风护膝体感舒适')
      expect(textareaEl.element.value).not.toContain('包治关节寒气')

      // 切换至「线上巡店」-> 在售链接巡检：3 红 (CHK-018/021/011) + 1 蓝 (CHK-019)
      await wrapper.find('[data-testid="risk-tab-patrol"]').trigger('click')
      // 清空跨页预填的货号以触发全店扫描
      await wrapper.find('[data-testid="patrol-spus-input"]').setValue('')
      await wrapper.find('[data-testid="run-shop-patrol-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="shop-patrol-report"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="patrol-high-count"]').text()).toBe('3')
      expect(wrapper.find('[data-testid="patrol-low-count"]').text()).toBe('1')
      expect(wrapper.find('[data-testid="patrol-finding-CHK-018"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="patrol-finding-CHK-021"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="patrol-finding-CHK-011"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="patrol-finding-CHK-019"]').exists()).toBe(true)

      // 再次触发全店巡检 -> 展示 42901 友好倒计时冷却提示
      await wrapper.find('[data-testid="run-shop-patrol-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="patrol-42901-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="patrol-42901-banner"]').text()).toContain('280')

      // 切回话术页点击「同步至直播排期 →」跨页流转
      await wrapper.find('[data-testid="risk-tab-scriptPromo"]').trigger('click')
      await wrapper.find('[data-testid="flow-to-live-schedules-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(router.currentRoute.value.path).toBe('/live-schedules')
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('路由守卫 RBAC: 放行授权运营/合规/总经理访问 /risk/compliance，拦截无权限 ROLE_CS_SPEC 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops'
    authStore.user = makeOpsChannelUser()

    const router = createAppRouter(createMemoryHistory())
    await router.push('/risk/compliance')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/risk/compliance')

    const csRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeOpsChannelUser({
      user_id: 405,
      username: 'cs_spec',
      dept_code: 'CS',
      roles: ['ROLE_CS_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'cs:assistant:use'],
    })

    await csRouter.push('/risk/compliance')
    await csRouter.isReady()
    expect(csRouter.currentRoute.value.path).toBe('/403')
  })
})
