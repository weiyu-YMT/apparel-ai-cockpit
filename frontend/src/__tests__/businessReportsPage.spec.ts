import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as reportsApi from '@/api/reports'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import BusinessReportsView from '@/views/BusinessReportsView.vue'

function makeOpsUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 230,
    username: 'ops_analyst',
    name: '渠道运营专员',
    dept_code: 'OPS',
    dept_name: '运营组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_OPS_CHANNEL'],
    managed_channels: ['TMALL', 'DOUYIN', 'XIAOHONGSHU'],
    perm_codes: [
      'cockpit:alerts:read',
      'reports:sales:read',
      'reports:sales:upload',
      'reports:ad_roi:analyze',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeGmUser(): AuthMeData {
  return makeOpsUser({
    user_id: 100,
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
      'reports:sales:read',
      'reports:sales:upload',
      'reports:ad_roi:analyze',
      'reports:ad_roi:lock_target',
    ],
    mask_cost_price: false,
  })
}

function makeSalesResponse(
  overrides: Partial<reportsApi.SalesReportResponse> = {},
): reportsApi.SalesReportResponse {
  return {
    api_id: 'API-005',
    report_id: 11,
    record_code: 'RPT-SALES-2026-12-25',
    period_type: 'DAILY',
    period_code: '2026-12-25',
    status: 'SUBMITTED',
    version: 1,
    summary_table: [
      {
        channel_code: 'TMALL',
        channel_label: '天猫',
        target_amt: '100000.00',
        gross_gmv_amt: '95000.00',
        refund_amt: '15000.00',
        net_sales_amt: '80000.00',
        completion_rate: '80.00',
        gap_amount: '20000.00',
        excess_amount: '0.00',
        status_tag: 'NORMAL',
      },
      {
        channel_code: 'XIAOHONGSHU',
        channel_label: '小红书',
        target_amt: '0.00',
        gross_gmv_amt: '8500.00',
        refund_amt: '500.00',
        net_sales_amt: '8000.00',
        completion_rate: null,
        gap_amount: '0.00',
        excess_amount: '8000.00',
        status_tag: 'NO_TARGET',
      },
    ],
    total_target_amt: '100000.00',
    total_gross_gmv_amt: '103500.00',
    total_refund_amt: '15500.00',
    total_net_sales_amt: '88000.00',
    total_completion_rate: '88.00',
    total_gap_amount: '20000.00',
    trend_points: [
      {
        stat_date: '2026-12-25',
        net_sales_amt: '88000.00',
        target_amt: '100000.00',
        gap_amount: '20000.00',
      },
    ],
    ai_diagnosis_draft: '天猫当日净销 80,000 元，缺口 20,000 元；小红书新店暂未设目标。',
    degraded_to_manual: true,
    history_periods: ['2026-12-25', '2026-12-24'],
    audit_log_id: 301,
    operated_at: '2026-12-25T16:45:00+08:00',
    ...overrides,
  }
}

function makeAdRoiResponse(
  overrides: Partial<reportsApi.AdRoiReportResponse> = {},
): reportsApi.AdRoiReportResponse {
  return {
    api_id: 'API-007',
    report_id: 21,
    record_code: 'RPT-ADROI-2026-W52',
    period_code: '2026-W52',
    status: 'SUBMITTED',
    version: 1,
    rule_version: 2,
    target_confirmed_by_gm: false,
    roi_targets: {
      QIANCHUAN_CARD: '35.00',
      ZHITONGCHE: '15.00',
      YINLI_MOFANG: '15.00',
      WECHAT_HEAT: '15.00',
    },
    channel_metrics: [
      {
        platform_code: 'QIANCHUAN_CARD',
        platform_label: '千川商品卡',
        cost: '5000.00',
        gmv: '185000.00',
        impressions: 420000,
        clicks: 16800,
        paid_orders: 310,
        actual_roi: '37.00',
        target_roi: '35.00',
        roi_diff: '2.00',
        is_below_target: false,
        is_zero_conversion: false,
        ctr: '4.00',
        cvr: '1.85',
        funnel_issue_tag: 'HEALTHY',
      },
      {
        platform_code: 'ZHITONGCHE',
        platform_label: '直通车',
        cost: '10000.00',
        gmv: '120000.00',
        impressions: 280000,
        clicks: 10640,
        paid_orders: 120,
        actual_roi: '12.00',
        target_roi: '15.00',
        roi_diff: '-3.00',
        is_below_target: true,
        is_zero_conversion: false,
        ctr: '3.80',
        cvr: '1.13',
        funnel_issue_tag: 'LOW_CVR_LANDING',
      },
      {
        platform_code: 'WECHAT_HEAT',
        platform_label: '视频号加热',
        cost: '2000.00',
        gmv: '0.00',
        impressions: 60000,
        clicks: 900,
        paid_orders: 0,
        actual_roi: '0.00',
        target_roi: '15.00',
        roi_diff: '-15.00',
        is_below_target: true,
        is_zero_conversion: true,
        ctr: '1.50',
        cvr: '0.00',
        funnel_issue_tag: 'ZERO_CONVERSION',
      },
    ],
    total_cost: '17000.00',
    total_gmv: '305000.00',
    blended_roi: '17.94',
    ai_opt_advice: '直通车实际 ROI 12.00 低于目标 15.00，建议优化详情页转化与断码补货；视频号加热零成交请立即止损。',
    degraded_to_manual: false,
    history_periods: ['2026-W52'],
    audit_log_id: 302,
    operated_at: '2026-12-25T16:46:00+08:00',
    ...overrides,
  }
}

describe('DEV-023 PAGE-002 经营汇总报表中心 (API-005 渠道销售 + API-007 四渠道投放 ROI)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('Tab 1 (TC-005): 日/周/月切换、天猫80%与缺口20000、小红书零目标显“未设目标”、AI降级徽标、ECharts 与 Excel 行级报错', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-sales'
    authStore.user = makeOpsUser()

    const salesSpy = vi
      .spyOn(reportsApi, 'getSalesReportSummary')
      .mockResolvedValueOnce(makeSalesResponse())
      .mockResolvedValueOnce(
        makeSalesResponse({
          period_type: 'WEEKLY',
          period_code: '2026-W52',
        }),
      )
    vi.spyOn(reportsApi, 'getAdRoiReportSummary').mockResolvedValue(makeAdRoiResponse())
    vi.spyOn(reportsApi, 'importSalesReportExcel').mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.EXCEL_TEMPLATE_INVALID,
        message: 'Excel 模板校验失败',
        traceId: 'trace-42202',
        data: {
          errors: [
            {
              row_index: 2,
              column_name: 'gross_gmv_amt',
              raw_value: '-500',
              error_msg: '支付GMV不可为负数',
            },
          ],
        },
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/reports?tab=sales')
    await router.isReady()

    const wrapper = mount(BusinessReportsView, {
      attachTo: document.body,
      global: {
        plugins: [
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

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="sales-net-TMALL"]').exists()).toBe(true)
      })

      // TC-005 精确校验：天猫净销 80000.00 / 完成度 80.00% / 缺口 20000.00；小红书零目标显示“未设目标”
      expect(wrapper.find('[data-testid="sales-net-TMALL"]').text()).toContain('80000.00')
      expect(wrapper.find('[data-testid="sales-rate-TMALL"]').text()).toContain('80.00%')
      expect(wrapper.find('[data-testid="sales-gap-TMALL"]').text()).toContain('20000.00')
      expect(wrapper.find('[data-testid="sales-rate-XIAOHONGSHU"]').text()).toContain('未设目标')
      expect(wrapper.find('[data-testid="sales-degraded-badge"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="sales-trend-chart"]').exists()).toBe(true)

      // 切换周报触发重新查询
      await wrapper.find('[data-testid="period-btn-WEEKLY"] input').setValue(true)
      await vi.waitFor(() => {
        expect(salesSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            period_type: 'WEEKLY',
            period_code: '2026-W52',
          }),
        )
      })

      // 打开 Excel 导入抽屉并模拟 42202 行级校验错误
      await wrapper.find('[data-testid="open-sales-import-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('input[type="file"]')).not.toBeNull()
      })
      const fileInput = document.body.querySelector('input[type="file"]') as HTMLInputElement
      const badFile = new File(['bad'], 'sales.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      Object.defineProperty(fileInput, 'files', { value: [badFile], configurable: true })
      fileInput.dispatchEvent(new Event('change', { bubbles: true }))

      let submitUpload: HTMLButtonElement | null = null
      await vi.waitFor(() => {
        submitUpload = document.body.querySelector(
          '[data-testid="excel-upload-submit-btn"]',
        ) as HTMLButtonElement | null
        expect(submitUpload).not.toBeNull()
        expect(submitUpload?.disabled).toBe(false)
      })
      submitUpload!.click()

      await vi.waitFor(() => {
        expect(document.body.textContent).toContain('支付GMV不可为负数')
        expect(document.body.textContent).toContain('gross_gmv_amt')
      })

      // 在手工录入抽屉切换至新周期时，绝不携带旧周期 version（防止误报 40901）
      const uploadSpy = vi
        .spyOn(reportsApi, 'uploadSummarizeSalesReport')
        .mockResolvedValueOnce(makeSalesResponse({ period_code: '2026-12-26', version: 1 }))
      await wrapper.find('[data-testid="open-sales-manual-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('input[data-testid="sales-manual-period-input"]')).not.toBeNull()
      })
      const manualPeriodInput = document.body.querySelector(
        'input[data-testid="sales-manual-period-input"]',
      ) as HTMLInputElement
      manualPeriodInput.value = '2026-12-26'
      manualPeriodInput.dispatchEvent(new Event('input', { bubbles: true }))
      const submitManualBtn = document.body.querySelector(
        '[data-testid="submit-sales-manual-btn"]',
      ) as HTMLButtonElement
      submitManualBtn.click()
      await vi.waitFor(() => {
        expect(uploadSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            period_code: '2026-12-26',
            version: undefined,
          }),
          expect.anything(),
        )
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('Tab 3 (TC-007): 暂定35/15/15/15横幅、直通车未达标(-3.00)、零成交置顶预警、ECharts漏斗、非GM隐藏锁定按钮、GM锁定消角标与40302 + RULE-036零成本泄漏', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-roi'
    authStore.user = makeOpsUser()

    vi.spyOn(reportsApi, 'getSalesReportSummary').mockResolvedValue(makeSalesResponse())
    vi.spyOn(reportsApi, 'getAdRoiReportSummary').mockResolvedValue(makeAdRoiResponse())

    const router = createAppRouter(createMemoryHistory())
    await router.push('/reports?tab=ad-roi')
    await router.isReady()

    // 1. 非总经理角色：物理隐藏 gm-lock-roi-btn 且零采购成本字段泄漏
    const opsWrapper = mount(BusinessReportsView, {
      attachTo: document.body,
      global: {
        plugins: [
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

    try {
      await vi.waitFor(() => {
        expect(opsWrapper.find('[data-testid="roi-actual-ZHITONGCHE"]').exists()).toBe(true)
      })

      expect(opsWrapper.find('[data-testid="roi-provisional-banner"]').text()).toContain(
        '待总经理确认',
      )
      expect(opsWrapper.find('[data-testid="roi-actual-ZHITONGCHE"]').text()).toContain('12.00')
      expect(opsWrapper.find('[data-testid="roi-diff-ZHITONGCHE"]').text()).toContain('-3.00')
      expect(opsWrapper.find('[data-testid="roi-funnel-tag-WECHAT_HEAT"]').text()).toContain(
        '花钱零成交',
      )
      expect(opsWrapper.find('[data-testid="ad-roi-benchmark-chart"]').exists()).toBe(true)
      expect(opsWrapper.find('[data-testid="ad-funnel-chart"]').exists()).toBe(true)

      // 非 GM 绝不渲染锁定按钮，显示权限提示
      expect(opsWrapper.find('[data-testid="gm-lock-roi-btn"]').exists()).toBe(false)
      expect(opsWrapper.find('[data-testid="roi-gm-only-hint"]').exists()).toBe(true)

      // RULE-036 零采购成本泄漏校验
      const opsText = opsWrapper.text()
      expect(opsText).not.toContain('unit_cost_price')
      expect(opsText).not.toContain('采购单价')
      expect(opsText).not.toContain('settlement_terms_json')
    } finally {
      opsWrapper.unmount()
    }

    // 2. 切换为 ROLE_GM：可见锁定按钮、处理 40302 报错并成功锁定消去“待总经理确认”横幅
    authStore.user = makeGmUser()
    const lockSpy = vi
      .spyOn(reportsApi, 'lockAdRoiTargets')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.ONLY_GM_CAN_LOCK_ROI,
          message: '仅总经理(ROLE_GM)有权正式锁定四渠道 ROI 基准目标',
          traceId: 'trace-40302',
        }),
      )
      .mockResolvedValueOnce(
        makeAdRoiResponse({
          target_confirmed_by_gm: true,
          rule_version: 3,
        }),
      )

    const gmWrapper = mount(BusinessReportsView, {
      attachTo: document.body,
      global: {
        plugins: [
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

    try {
      await vi.waitFor(() => {
        expect(gmWrapper.find('[data-testid="gm-lock-roi-btn"]').exists()).toBe(true)
      })

      await gmWrapper.find('[data-testid="gm-lock-roi-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="confirm-lock-roi-btn"]')).not.toBeNull()
      })

      const confirmBtn = document.body.querySelector(
        '[data-testid="confirm-lock-roi-btn"]',
      ) as HTMLButtonElement

      // 首次提交模拟 40302 提示条
      confirmBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="roi-40302-banner"]')).not.toBeNull()
      })

      // 第二次提交成功锁定 -> 暂定横幅消失、正式锁定徽标出现
      confirmBtn.click()
      await vi.waitFor(() => {
        expect(lockSpy).toHaveBeenCalledTimes(2)
        expect(gmWrapper.find('[data-testid="roi-confirmed-badge"]').exists()).toBe(true)
        expect(gmWrapper.find('[data-testid="roi-provisional-banner"]').exists()).toBe(false)
      })
    } finally {
      gmWrapper.unmount()
    }
  })

  it('路由守卫 RBAC: /reports 放行 ROLE_GM 与 ROLE_OPS_CHANNEL，拦截 ROLE_CS_SPEC 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-reports-rbac'
    authStore.user = makeOpsUser()

    const opsRouter = createAppRouter(createMemoryHistory())
    await opsRouter.push('/reports')
    await opsRouter.isReady()
    expect(opsRouter.currentRoute.value.name).toBe('ReportsCenter')

    const gmRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeGmUser()
    await gmRouter.push('/reports?tab=ad-roi')
    await gmRouter.isReady()
    expect(gmRouter.currentRoute.value.name).toBe('ReportsCenter')

    const csRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeOpsUser({
      roles: ['ROLE_CS_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'cs:assistant:use'],
    })
    await csRouter.push('/reports')
    await csRouter.isReady()
    expect(csRouter.currentRoute.value.path).toBe('/403')
  })
})
