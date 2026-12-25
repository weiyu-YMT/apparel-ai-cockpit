import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as procApi from '@/api/procurement'
import * as productApi from '@/api/products'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import ProcurementWorkbenchView from '@/views/ProcurementWorkbenchView.vue'

function makeProcUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 240,
    username: 'proc_spec',
    name: '采购专员小李',
    dept_code: 'PROC',
    dept_name: '采购组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_PROC_SPEC'],
    managed_channels: [],
    perm_codes: [
      'cockpit:alerts:read',
      'product:spu:read',
      'proc:po:read',
      'proc:po:write',
      'proc:inbound:reconcile',
      'proc:cost:view',
    ],
    mask_cost_price: false,
    ...overrides,
  }
}

function makeWarehouseUser(): AuthMeData {
  return makeProcUser({
    user_id: 241,
    username: 'wh_qc',
    name: '仓库质检员小王',
    dept_code: 'PROC',
    dept_name: '采购仓储组',
    roles: ['ROLE_WAREHOUSE_QC'],
    perm_codes: ['cockpit:alerts:read', 'proc:po:read', 'proc:inbound:reconcile'],
    mask_cost_price: true,
  })
}

function makeGmUser(): AuthMeData {
  return makeProcUser({
    user_id: 100,
    username: 'gm_boss',
    name: '总经理',
    dept_code: 'GM',
    dept_name: '总经办',
    tier_level: 'GM',
    available_tiers: ['GM'],
    roles: ['ROLE_GM'],
    perm_codes: [
      'cockpit:overview:read',
      'cockpit:alerts:read',
      'proc:po:read',
      'proc:po:dept_approve',
      'proc:po:gm_approve',
      'proc:cost:view',
    ],
    mask_cost_price: false,
  })
}

function makePoItem(overrides: Partial<procApi.PurchaseOrderItem> = {}): procApi.PurchaseOrderItem {
  return {
    po_id: 101,
    po_no: 'PO-2026-INF01',
    order_type: 'REORDER_CHASE',
    spu_id: 88,
    spu_code: 'SPU-2026AW-088',
    spu_name: '羊绒双面呢大衣',
    supplier_id: 1,
    supplier_code: 'SUP-HZ-001',
    supplier_name: '杭州锦绣制衣厂',
    forecast_three_factors_json: {},
    sku_order_lines: [],
    ai_total_suggest_qty: 300,
    manual_total_order_qty: 500,
    over_order_rate: '66.67',
    is_ratio_abnormal: false,
    unit_cost_price: '128.50',
    total_order_amount: '64250.00',
    hist_price_diff_rate: '5.50',
    coop_mode_snapshot: '月结30天',
    capacity_verified_flag: true,
    capacity_verify_note: '已核实周产能800件',
    promised_delivery_date: '2026-12-20',
    latest_eta_date: '2026-12-20',
    is_delivery_overdue: false,
    po_status: 'RISK_INTERCEPTED',
    created_by: 240,
    version: 1,
    created_at: '2026-12-25T10:00:00+08:00',
    updated_at: '2026-12-25T10:00:00+08:00',
    ...overrides,
  }
}

function makeDiffItem(overrides: Partial<procApi.InboundDiffItem> = {}): procApi.InboundDiffItem {
  return {
    diff_id: 501,
    po_id: 110,
    po_no: 'PO-010',
    spu_code: 'SPU-2026AW-088',
    sku_code: 'SKU-010-M',
    ordered_qty: 135,
    supplier_shipped_qty: 125,
    shipment_diff_rate: '-7.41',
    logistics_signed_at: '2026-12-24T08:00:00+08:00',
    first_inbound_at: '2026-12-25T12:00:00+08:00',
    is_inbound_timeout: true,
    inbound_timeout_24h: true,
    warehouse_inbound_good_qty: 142,
    purchase_return_out_qty: 0,
    net_inbound_qty: 142,
    tolerance_diff_rate: '5.19',
    applied_tolerance_limit_pct: '3.00',
    is_over_tolerance: true,
    reconcile_status: 'OVER_TOLERANCE',
    follow_and_diff_remark: '超±3%净入库容差且签收超24h未入库',
    deduction_amount: '980.00',
    version: 1,
    updated_at: '2026-12-25T12:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-020 PAGE-013 采购三要素下单测算、虚高拦截复核与出入库容差对账工作台', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('RULE-036 成本物理隔离：ROLE_WAREHOUSE_QC 零成本列/零成本值/CSV脱敏，ROLE_PROC_SPEC 正常可见', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-wh-qc'
    authStore.user = makeWarehouseUser()

    const po = makePoItem()
    const diff = makeDiffItem()

    vi.spyOn(procApi, 'listPurchaseOrders').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [po],
    })
    vi.spyOn(procApi, 'listInboundDiffs').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [diff],
    })

    const whWrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(whWrapper.find('[data-testid="po-status-PO-2026-INF01"]').exists()).toBe(true)
      })

      const whText = whWrapper.text()
      // 严禁泄露任何成本表头或数值（RULE-036）
      expect(whText).not.toContain('采购单价')
      expect(whText).not.toContain('采购总额')
      expect(whText).not.toContain('历史价差')
      expect(whText).not.toContain('结算方式')
      expect(whText).not.toContain('异常扣款')
      expect(whText).not.toContain('128.50')
      expect(whText).not.toContain('64250.00')
      expect(whText).not.toContain('月结30天')
      expect(whText).not.toContain('980.00')
      expect(whWrapper.find('[data-testid="calc-unit-cost-input"]').exists()).toBe(false)
      expect(whWrapper.find('[data-testid="po-calc-card"]').exists()).toBe(false)

      // CSV 导出对 maskCostPrice=true 绝对不包含扣款列与扣款数值
      const maskedCsv = procApi.buildInboundDiscrepancyCsv([diff], true)
      expect(maskedCsv.startsWith('\uFEFF')).toBe(true)
      expect(maskedCsv).toContain('PO-010')
      expect(maskedCsv).not.toContain('扣款金额')
      expect(maskedCsv).not.toContain('980.00')
    } finally {
      whWrapper.unmount()
    }

    // 切换至有成本查看权的 ROLE_PROC_SPEC (maskCostPrice=false)
    authStore.user = makeProcUser()
    const procWrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(procWrapper.find('[data-testid="po-status-PO-2026-INF01"]').exists()).toBe(true)
      })

      const procText = procWrapper.text()
      expect(procText).toContain('采购单价')
      expect(procText).toContain('采购总额')
      expect(procText).toContain('历史价差')
      expect(procText).toContain('结算方式')
      expect(procText).toContain('¥128.50')
      expect(procText).toContain('¥64250.00')
      expect(procText).toContain('月结30天')
      expect(procWrapper.find('[data-testid="calc-unit-cost-input"]').exists()).toBe(true)

      const unmaskedCsv = procApi.buildInboundDiscrepancyCsv([diff], false)
      expect(unmaskedCsv).toContain('扣款金额')
      expect(unmaskedCsv).toContain('980.00')
    } finally {
      procWrapper.unmount()
    }
  })

  it('Tab 1 (Walkthrough Path 2 & TC-027): 双栏实时虚高预警(+66.67% CHK-045) + 42220 产能拦截 + v-perm 隔离总经理特批与 40303 防自审', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-proc-spec'
    authStore.user = makeProcUser()

    const interceptedPo = makePoItem()
    vi.spyOn(procApi, 'listPurchaseOrders').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [interceptedPo],
    })
    vi.spyOn(procApi, 'listInboundDiffs').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const calcSpy = vi
      .spyOn(procApi, 'calcOrSubmitPurchaseOrder')
      .mockResolvedValueOnce({
        api_id: 'API-030',
        step: 'CALC_PREVIEW',
        po_no: null,
        po_status: 'CALC_DRAFT',
        ai_total_suggest_qty: 300,
        manual_total_order_qty: 300,
        over_order_rate: '0.00',
        is_inflated: false,
        is_ratio_abnormal: false,
        max_ratio_dev_pct: '0.00',
        formula_desc: '((80*1.00 + 35*12) * 1.10) - 142 - 100 = 308 -> 300',
        intercept_reasons: [],
        price_reasons: [],
        sku_order_lines: [
          {
            sku_code: 'SKU-088-BLK-S',
            ai_suggest_qty: 70,
            manual_qty: 60,
            hist_size_ratio: '20',
            actual_size_share_pct: '20.00',
          },
          {
            sku_code: 'SKU-088-BLK-M',
            ai_suggest_qty: 130,
            manual_qty: 135,
            hist_size_ratio: '45',
            actual_size_share_pct: '45.00',
          },
          {
            sku_code: 'SKU-088-BLK-L',
            ai_suggest_qty: 70,
            manual_qty: 75,
            hist_size_ratio: '25',
            actual_size_share_pct: '25.00',
          },
          {
            sku_code: 'SKU-088-BLK-XL',
            ai_suggest_qty: 30,
            manual_qty: 30,
            hist_size_ratio: '10',
            actual_size_share_pct: '10.00',
          },
        ],
        supplier_capacity: null,
        ticket_nos: [],
        version: null,
        audit_log_id: null,
        operated_at: '2026-12-25T16:14:00+08:00',
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.CAPACITY_NOT_VERIFIED,
          message: '下单前必须人工核实供应商排产产能并勾选确认(capacity_verified_flag=true)',
          traceId: 'trace-42220',
        }),
      )

    const procWrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(procWrapper.find('[data-testid="po-status-PO-2026-INF01"]').exists()).toBe(true)
      })

      // 初始 300 vs 300 -> 0%，无红灯预警
      expect(procWrapper.find('[data-testid="live-inflation-alert"]').exists()).toBe(false)

      // 填报 SPU 并点击三要素公式试算 -> 必须传 ai_suggest_override: undefined，且把回算的 sku_order_lines 水合至各行 ai_suggest_qty
      await procWrapper.find('input[data-testid="calc-spu-input"]').setValue('SPU-2026AW-088')
      await procWrapper.find('[data-testid="calc-preview-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(calcSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            step: 'CALC_PREVIEW',
            spu_code: 'SPU-2026AW-088',
            ai_suggest_override: undefined,
          }),
        )
        const ai0Input = procWrapper.find('[data-testid="ai-qty-0"] input').element as HTMLInputElement
        expect(ai0Input.value).toBe('70')
      })

      // 将第一行人工量从 60 提至 260（总量 500 vs AI 300 -> +66.67% > 20%）
      const manual0 = procWrapper.find('[data-testid="manual-qty-0"] input')
      await manual0.setValue('260')
      await manual0.trigger('change')

      await vi.waitFor(() => {
        expect(procWrapper.find('[data-testid="live-inflation-badge"]').text()).toContain('+66.67%')
        expect(procWrapper.find('[data-testid="live-inflation-alert"]').exists()).toBe(true)
      })
      expect(procWrapper.find('[data-testid="live-inflation-alert"]').text()).toContain('RISK_INTERCEPTED')

      // 未勾选产能核实直接提交 -> 触发 42220 红色拦截提示条
      await procWrapper.find('[data-testid="create-submit-po-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(procWrapper.find('[data-testid="po-42220-banner"]').exists()).toBe(true)
      })
      expect(calcSpy).toHaveBeenCalledTimes(2)

      // 非总经理角色绝不渲染 v-perm="'proc:po:gm_approve'" 的总经理特批按钮
      expect(procWrapper.find('[data-testid="gm-approve-btn-PO-2026-INF01"]').exists()).toBe(false)
    } finally {
      procWrapper.unmount()
    }

    // 切换为 ROLE_GM 验证总经理特批 + 40303 防自审展示 + 特批成功
    authStore.user = makeGmUser()
    calcSpy
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN,
          message: '虚高拦截/待审采购单须人工复核审批，提交人本人禁止自审放行',
          traceId: 'trace-40303',
        }),
      )
      .mockResolvedValueOnce({
        api_id: 'API-030',
        step: 'REVIEW_INTERCEPTED_PO',
        po_no: 'PO-2026-INF01',
        po_status: 'ORDERED',
        ai_total_suggest_qty: 300,
        manual_total_order_qty: 500,
        over_order_rate: '66.67',
        is_inflated: false,
        is_ratio_abnormal: false,
        max_ratio_dev_pct: '0.00',
        formula_desc: '',
        intercept_reasons: [],
        price_reasons: [],
        sku_order_lines: [],
        supplier_capacity: null,
        ticket_nos: [],
        version: 2,
        audit_log_id: 99,
        operated_at: '2026-12-25T16:15:00+08:00',
      })

    const gmWrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(gmWrapper.find('[data-testid="gm-approve-btn-PO-2026-INF01"]').exists()).toBe(true)
      })

      await gmWrapper.find('[data-testid="gm-approve-btn-PO-2026-INF01"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="submit-po-review-btn"]')).not.toBeNull()
      })

      // 首次提交模拟 40303 防自审提示
      const submitBtn = document.body.querySelector(
        '[data-testid="submit-po-review-btn"]',
      ) as HTMLButtonElement
      submitBtn.click()

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="po-40303-banner"]')).not.toBeNull()
      })

      // 第二次提交成功特批放行
      submitBtn.click()
      await vi.waitFor(() => {
        expect(calcSpy).toHaveBeenLastCalledWith(
          expect.objectContaining({
            step: 'REVIEW_INTERCEPTED_PO',
            po_no: 'PO-2026-INF01',
            decision: 'FORCE_APPROVE',
            issue_immediately: true,
            version: 1,
          }),
          expect.anything(),
        )
      })
    } finally {
      gmWrapper.unmount()
    }
  })

  it('Tab 2 (TC-014): 原约定交期不可篡改 + CHK-056 超期红标 + 42222 缺新ETA校验与每日巡检', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-proc-deliv'
    authStore.user = makeProcUser()

    const overduePo = makePoItem({
      po_id: 202,
      po_no: 'PO-2026-DEL01',
      po_status: 'ORDERED',
      promised_delivery_date: '2026-12-20',
      latest_eta_date: '2026-12-20',
      is_delivery_overdue: true,
    })

    vi.spyOn(procApi, 'listPurchaseOrders').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [overduePo],
    })
    vi.spyOn(procApi, 'listInboundDiffs').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const fulfillSpy = vi
      .spyOn(procApi, 'runFulfillmentOrReconcile')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.MISSING_NEW_ETA,
          message: '延期处置未回写更新后的预计交期(latest_eta_date)',
          traceId: 'trace-42222',
        }),
      )
      .mockResolvedValueOnce({
        api_id: 'API-031',
        mode: 'FOLLOW_DELIVERY',
        po_no: 'PO-2026-DEL01',
        po_status: 'ORDERED',
        promised_delivery_date: '2026-12-20',
        latest_eta_date: '2026-12-28',
        is_delivery_overdue: true,
        due_soon_po_nos: [],
        overdue_po_nos: [],
        shipment_diff_rate: '0.00',
        net_inbound_qty: 0,
        tolerance_diff_rate: '0.00',
        is_over_tolerance: false,
        is_inbound_timeout: false,
        inbound_timeout_24h: false,
        over_po_detail_rows: [],
        timeout_24h_rows: [],
        all_reconciled_rows: [],
        ticket_nos: ['ALT-CHK056-01'],
        version: 2,
        audit_log_id: 101,
        operated_at: '2026-12-25T16:18:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-031',
        mode: 'DAILY_DELIVERY_PATROL',
        po_no: null,
        po_status: null,
        promised_delivery_date: null,
        latest_eta_date: null,
        is_delivery_overdue: true,
        due_soon_po_nos: [],
        overdue_po_nos: ['PO-2026-DEL01'],
        shipment_diff_rate: '0.00',
        net_inbound_qty: 0,
        tolerance_diff_rate: '0.00',
        is_over_tolerance: false,
        is_inbound_timeout: false,
        inbound_timeout_24h: false,
        over_po_detail_rows: [],
        timeout_24h_rows: [],
        all_reconciled_rows: [],
        ticket_nos: ['ALT-CHK056-02'],
        version: null,
        audit_log_id: 102,
        operated_at: '2026-12-25T16:19:00+08:00',
      })

    const wrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(wrapper.find('[data-testid="promised-date-PO-2026-DEL01"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="promised-date-PO-2026-DEL01"]').text()).toContain('2026-12-20')
      expect(wrapper.find('[data-testid="promised-date-PO-2026-DEL01"]').text()).toContain('原交期不可覆盖')
      expect(wrapper.find('[data-testid="chk056-badge-PO-2026-DEL01"]').text()).toContain('CHK-056')

      // 打开延期处置抽屉，不填新 ETA -> 触发 42222 红色拦截提示条
      await wrapper.find('[data-testid="delay-disposal-btn-PO-2026-DEL01"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="submit-delay-btn"]')).not.toBeNull()
      })

      const submitDelayBtn = document.body.querySelector(
        '[data-testid="submit-delay-btn"]',
      ) as HTMLButtonElement
      submitDelayBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="po-42222-banner"]')).not.toBeNull()
      })

      // 填写新 ETA 并提交 -> 原交期 2026-12-20 不可篡改，仅回写 latest_eta_date
      const etaInput = document.body.querySelector(
        'input[data-testid="delay-new-eta-input"]',
      ) as HTMLInputElement
      etaInput.value = '2026-12-28'
      etaInput.dispatchEvent(new Event('input', { bubbles: true }))
      submitDelayBtn.click()

      await vi.waitFor(() => {
        expect(fulfillSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            mode: 'FOLLOW_DELIVERY',
            po_no: 'PO-2026-DEL01',
            is_delayed: true,
            disposal_decision: 'DELAY_CONFIRM',
            latest_eta_date: '2026-12-28',
          }),
          expect.anything(),
        )
      })
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="follow-delivery-notice"]').text()).toContain('2026-12-20')
      })

      // 触发每日货期超期巡检
      await wrapper.find('[data-testid="daily-delivery-patrol-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(fulfillSpy).toHaveBeenLastCalledWith({ mode: 'DAILY_DELIVERY_PATROL' })
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('Tab 3 (TC-028 PO-010) 净入库(142-0=142 +5.19% 24h超时 CHK-047) -> 采退7件转 MATCHED + CSV 导出 + 路由 RBAC', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-wh-reconcile'
    authStore.user = makeWarehouseUser()

    const initialDiff = makeDiffItem()
    const matchedDiff = makeDiffItem({
      purchase_return_out_qty: 7,
      net_inbound_qty: 135,
      tolerance_diff_rate: '0.00',
      is_over_tolerance: false,
      reconcile_status: 'MATCHED',
      follow_and_diff_remark: '采退7件后净入库135=核准135',
    })

    vi.spyOn(procApi, 'listPurchaseOrders').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const listDiffsSpy = vi
      .spyOn(procApi, 'listInboundDiffs')
      .mockResolvedValueOnce({
        total: 1,
        page: 1,
        page_size: 20,
        records: [initialDiff],
      })
      .mockResolvedValueOnce({
        total: 1,
        page: 1,
        page_size: 20,
        records: [matchedDiff],
      })

    const reconcileSpy = vi.spyOn(procApi, 'runFulfillmentOrReconcile').mockResolvedValue({
      api_id: 'API-031',
      mode: 'RECONCILE_INBOUND',
      po_no: 'PO-010',
      po_status: 'COMPLETED',
      promised_delivery_date: null,
      latest_eta_date: null,
      is_delivery_overdue: false,
      due_soon_po_nos: [],
      overdue_po_nos: [],
      shipment_diff_rate: '-7.41',
      net_inbound_qty: 135,
      tolerance_diff_rate: '0.00',
      is_over_tolerance: false,
      is_inbound_timeout: false,
      inbound_timeout_24h: false,
      over_po_detail_rows: [],
      timeout_24h_rows: [],
      all_reconciled_rows: [matchedDiff],
      ticket_nos: [],
      version: 2,
      audit_log_id: 105,
      operated_at: '2026-12-25T16:20:00+08:00',
    })
    const downloadSpy = vi.spyOn(productApi, 'triggerBrowserBlobDownload').mockImplementation(() => {})

    const wrapper = mount(ProcurementWorkbenchView, {
      attachTo: document.body,
      global: {
        plugins: [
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
        expect(wrapper.find('[data-testid="net-inbound-PO-010"]').exists()).toBe(true)
      })

      expect(wrapper.find('[data-testid="chk046-badge-PO-010"]').text()).toContain('-7.41%')
      expect(wrapper.find('[data-testid="net-inbound-PO-010"]').text()).toContain('净入库 142 件')
      expect(wrapper.find('[data-testid="tolerance-rate-PO-010"]').text()).toContain('5.19%')
      expect(wrapper.find('[data-testid="timeout-24h-PO-010"]').text()).toContain('24h')
      expect(wrapper.find('[data-testid="reconcile-status-PO-010"]').text()).toContain('超 ±3% 容差')

      // 导出 CSV
      await wrapper.find('[data-testid="export-discrepancy-csv-btn"]').trigger('click')
      expect(downloadSpy).toHaveBeenCalledWith(
        expect.any(Blob),
        'inbound-discrepancy-and-24h-timeout.csv',
      )

      // 采退 7 件重算 -> 142 - 7 = 135 (MATCHED)
      await wrapper.find('[data-testid="manual-reconcile-btn-PO-010"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="submit-reconcile-btn"]')).not.toBeNull()
      })
      const returnInput = document.body.querySelector(
        '[data-testid="reconcile-return-out-input"] input',
      ) as HTMLInputElement
      returnInput.value = '7'
      returnInput.dispatchEvent(new Event('input', { bubbles: true }))
      returnInput.dispatchEvent(new Event('change', { bubbles: true }))

      const submitRecBtn = document.body.querySelector(
        '[data-testid="submit-reconcile-btn"]',
      ) as HTMLButtonElement
      submitRecBtn.click()

      await vi.waitFor(() => {
        expect(reconcileSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            mode: 'RECONCILE_INBOUND',
            po_no: 'PO-010',
            inbound_items: [
              expect.objectContaining({
                po_no: 'PO-010',
                sku_code: 'SKU-010-M',
                warehouse_inbound_good_qty: 142,
                purchase_return_out_qty: 7,
              }),
            ],
          }),
        )
      })
      await vi.waitFor(() => {
        expect(listDiffsSpy).toHaveBeenCalledTimes(2)
        expect(wrapper.find('[data-testid="net-inbound-PO-010"]').text()).toContain('净入库 135 件')
        expect(wrapper.find('[data-testid="reconcile-status-PO-010"]').text()).toContain('MATCHED 合规')
      })
    } finally {
      wrapper.unmount()
    }

    // 校验 /procurement/workbench 与 /procurement 路由 RBAC 守卫
    const procRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeProcUser()
    await procRouter.push('/procurement/workbench')
    await procRouter.isReady()
    expect(procRouter.currentRoute.value.name).toBe('ProcurementWorkbench')

    const whRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeWarehouseUser()
    await whRouter.push('/procurement')
    await whRouter.isReady()
    expect(whRouter.currentRoute.value.name).toBe('ProcurementWorkbench')

    const designerRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeProcUser({
      roles: ['ROLE_DESIGNER'],
      perm_codes: ['cockpit:alerts:read', 'visual:package:read'],
      mask_cost_price: true,
    })
    await designerRouter.push('/procurement/workbench')
    await designerRouter.isReady()
    expect(designerRouter.currentRoute.value.path).toBe('/403')
  })
})
