import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as invApi from '@/api/inventoryOrders'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import InventoryAndOrdersView from '@/views/InventoryAndOrdersView.vue'

function makeOpsUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 230,
    username: 'ops_inv',
    name: '库存运营专员',
    dept_code: 'OPS',
    dept_name: '运营组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_OPS_CHANNEL'],
    managed_channels: ['DOUYIN', 'TMALL'],
    perm_codes: [
      'cockpit:alerts:read',
      'ops:inventory:read',
      'ops:inventory:recalc',
      'ops:inventory:report_abnormal',
      'ops:orders:read',
      'ops:orders:urge',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeEmptyBuckets(): invApi.OverdueBucketsGroup {
  return {
    H24: {
      bucket_code: '24H',
      warn_lead_hours: 4,
      total_cnt: 0,
      normal_cnt: 0,
      near_overdue_cnt: 0,
      overdue_cnt: 0,
      urged_shipped_cnt: 0,
      reported_delay_cnt: 0,
    },
    H48: {
      bucket_code: '48H',
      warn_lead_hours: 8,
      total_cnt: 0,
      normal_cnt: 0,
      near_overdue_cnt: 0,
      overdue_cnt: 0,
      urged_shipped_cnt: 0,
      reported_delay_cnt: 0,
    },
    D3: {
      bucket_code: '3D',
      warn_lead_hours: 18,
      total_cnt: 0,
      normal_cnt: 0,
      near_overdue_cnt: 0,
      overdue_cnt: 0,
      urged_shipped_cnt: 0,
      reported_delay_cnt: 0,
    },
    D7: {
      bucket_code: '7D',
      warn_lead_hours: 24,
      total_cnt: 0,
      normal_cnt: 0,
      near_overdue_cnt: 0,
      overdue_cnt: 0,
      urged_shipped_cnt: 0,
      reported_delay_cnt: 0,
    },
  }
}

describe('DEV-018 PAGE-011 四渠道同源可售库存公式抽算 & 四档超时待发订单催发台', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('Tab 1 (TC-024): 负库存账面净池(-20)标红亏空 + 四渠道强归零(0) + CHK-006 低库存 + 公式抽算卡与 42217 报备校验', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-inv'
    authStore.user = makeOpsUser()

    const negSnap: invApi.InventorySnapshotItem = {
      snap_id: 1,
      sku_id: 301,
      spu_id: 88,
      sku_code: 'SKU-C-OLD-M',
      spu_code: 'SPU-2026AW-088',
      spu_name: '羊绒双面呢大衣',
      color_name: '驼色',
      size_code: 'M',
      stock_stage_type: 'OLD_RETURN_STOCK',
      oversell_factor_k: '3.00',
      safety_stock_threshold: 15,
      alloc_mode: 'QUOTA_SPLIT',
      po_unarrived_qty: 0,
      new_inbound_total_qty: 0,
      shipped_order_qty: 0,
      unshipped_valid_order_qty: 110,
      return_in_transit_qty: 10,
      return_in_warehouse_qty: 20,
      defect_frozen_qty: 0,
      applied_formula_desc: '(10 + 20) × 3.00 - 110 = -20 → 对外四渠道强归零 0',
      raw_sellable_pool_qty: -20,
      sellable_total_qty: 0,
      channel_sellable_json: { DOUYIN: 0, TMALL: 0, WECHAT_VIDEO: 0, XIAOHONGSHU: 0 },
      is_negative_pool: true,
      is_low_stock: true,
      low_stock_channels: ['DOUYIN', 'TMALL', 'WECHAT_VIDEO', 'XIAOHONGSHU'],
      abnormal_stock_report_status: 'NEED_REPORT',
      chk006_ticket_no: 'ALT-CHK006-01',
      overdue_order_buckets_json: {},
      last_calc_at: '2026-12-25T14:00:00+08:00',
      version: 2,
    }

    const normalSnap: invApi.InventorySnapshotItem = {
      ...negSnap,
      snap_id: 2,
      sku_id: 302,
      sku_code: 'SKU-B-NEW-L',
      stock_stage_type: 'NEW_INBOUND',
      new_inbound_total_qty: 120,
      shipped_order_qty: 180,
      unshipped_valid_order_qty: 90,
      return_in_transit_qty: 0,
      return_in_warehouse_qty: 0,
      applied_formula_desc: '120 × 3.00 - 180 - 90 = 90',
      raw_sellable_pool_qty: 90,
      sellable_total_qty: 90,
      channel_sellable_json: { DOUYIN: 45, TMALL: 27, WECHAT_VIDEO: 11, XIAOHONGSHU: 7 },
      is_negative_pool: false,
      is_low_stock: false,
      low_stock_channels: [],
      abnormal_stock_report_status: 'NORMAL',
      chk006_ticket_no: null,
    }

    vi.spyOn(invApi, 'listInventorySnapshots').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      records: [negSnap, normalSnap],
    })
    vi.spyOn(invApi, 'listPendingOrders').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      overdue_buckets: makeEmptyBuckets(),
      records: [],
    })
    vi.spyOn(invApi, 'getSkuFormulaCard').mockResolvedValue({
      sku_code: 'SKU-C-OLD-M',
      spu_code: 'SPU-2026AW-088',
      spu_name: '羊绒双面呢大衣',
      stock_stage_type: 'OLD_RETURN_STOCK',
      oversell_factor_k: '3.00',
      alloc_mode: 'QUOTA_SPLIT',
      safety_stock_threshold: 15,
      po_unarrived_qty: 0,
      excluded_intercepted_po_qty: 500,
      new_inbound_total_qty: 0,
      shipped_order_qty: 0,
      unshipped_valid_order_qty: 110,
      return_in_transit_qty: 10,
      return_in_warehouse_qty: 20,
      raw_sellable_pool_qty: -20,
      sellable_total_qty: 0,
      channel_sellable_json: { DOUYIN: 0, TMALL: 0, WECHAT_VIDEO: 0, XIAOHONGSHU: 0 },
      applied_formula_desc: '(10 + 20) × 3.00 - 110 = -20 → 对外四渠道强归零 0',
      is_negative_pool: true,
      is_low_stock: true,
      low_stock_channels: ['DOUYIN', 'TMALL'],
      abnormal_stock_report_status: 'NEED_REPORT',
      last_calc_at: '2026-12-25T14:00:00+08:00',
    })
    vi.spyOn(invApi, 'recalculateOrReportInventory').mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.MISSING_INVENTORY_REPORT_REASON,
        message: '异常库存报备必须填写原因分类与整改处置方案',
        traceId: 'tr-42217',
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/inventory-orders')
    await router.isReady()

    const wrapper = mount(InventoryAndOrdersView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="negative-pool-badge-SKU-C-OLD-M"]').exists()).toBe(true)
      })

      // TC-024 C: 负库存 -20 标红亏空，对外 4 渠道强归零 0，展示 CHK-006 且 0 成本字段
      expect(wrapper.find('[data-testid="negative-pool-badge-SKU-C-OLD-M"]').text()).toContain('-20')
      expect(wrapper.find('[data-testid="ch-douyin-SKU-C-OLD-M"]').text()).toBe('0')
      expect(wrapper.find('[data-testid="ch-tmall-SKU-C-OLD-M"]').text()).toBe('0')
      expect(wrapper.find('[data-testid="ch-wechat-SKU-C-OLD-M"]').text()).toBe('0')
      expect(wrapper.find('[data-testid="ch-xhs-SKU-C-OLD-M"]').text()).toBe('0')
      expect(wrapper.find('[data-testid="low-stock-badge-SKU-C-OLD-M"]').text()).toContain('CHK-006')
      expect(wrapper.text()).not.toContain('unit_cost_price')

      // TC-024 B: 90 件拆分 45/27/11/7
      expect(wrapper.find('[data-testid="ch-douyin-SKU-B-NEW-L"]').text()).toBe('45')
      expect(wrapper.find('[data-testid="ch-tmall-SKU-B-NEW-L"]').text()).toBe('27')

      // 跨页业务流转链接：断码款支持「去发起追单 →」，销退高退货款支持「高退货 · 转客服品控 ↗」
      expect(wrapper.find('[data-testid="flow-reorder-SKU-C-OLD-M"]').text()).toContain('去发起追单')
      expect(wrapper.find('[data-testid="flow-cs-qc-SKU-C-OLD-M"]').text()).toContain('转客服品控')

      // 点击公式抽算 -> 展示完整公式与红线 #4 剔除 500 件虚高拦截单说明
      await wrapper.find('[data-testid="formula-btn-SKU-C-OLD-M"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="formula-equation-text"]')).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="formula-equation-text"]')?.textContent,
      ).toContain('(10 + 20) × 3.00 - 110 = -20')
      expect(
        document.body.querySelector('[data-testid="formula-card-content"]')?.textContent,
      ).toContain('500')

      // 点击异常报备 -> 触发 42217 拦截横幅
      await wrapper.find('[data-testid="abnormal-report-btn-SKU-C-OLD-M"]').trigger('click')
      await vi.waitFor(() => {
        expect(
          document.body.querySelector('[data-testid="submit-abnormal-report-btn"]'),
        ).not.toBeNull()
      })
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-abnormal-report-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="abnormal-42217-banner"]')).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="abnormal-42217-banner"]')?.textContent,
      ).toContain('42217')
    } finally {
      wrapper.unmount()
    }
  })

  it('Tab 2 (TC-025): 四档时效卡 (24H/48H/3D/7D)、OVERDUE/NEAR_OVERDUE CHK-007 徽章 vs 7D 50h NORMAL 与 URGE_FEEDBACK 带 version 提交', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-orders'
    authStore.user = makeOpsUser()

    vi.spyOn(invApi, 'listInventorySnapshots').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })

    const nearOrder: invApi.PendingOrderItem = {
      order_id: 501,
      channel_code: 'DOUYIN',
      platform_order_no: 'DY-ORD-24H-01',
      sku_id: 301,
      sku_code: 'SKU-C-OLD-M',
      spu_code: 'SPU-2026AW-088',
      spu_name: '羊绒双面呢大衣',
      order_qty: 2,
      paid_at: '2026-12-24T17:00:00+08:00',
      promise_latest_ship_at: '2026-12-25T17:00:00+08:00',
      sla_bucket: '24H',
      remaining_hours: '3.0',
      warn_lead_hours: 4,
      urge_status: 'NEAR_OVERDUE',
      tracking_no_feedback: '',
      chk007_ticket_no: 'ALT-CHK007-01',
      version: 3,
      updated_at: '2026-12-25T14:00:00+08:00',
    }
    const normal7dOrder: invApi.PendingOrderItem = {
      ...nearOrder,
      order_id: 502,
      channel_code: 'TMALL',
      platform_order_no: 'TM-ORD-7D-01',
      sla_bucket: '7D',
      warn_lead_hours: 24,
      urge_status: 'NORMAL',
      remaining_hours: '50.0',
      chk007_ticket_no: null,
    }

    const buckets = makeEmptyBuckets()
    buckets.H24.total_cnt = 1
    buckets.H24.near_overdue_cnt = 1
    buckets.H48.total_cnt = 1
    buckets.H48.near_overdue_cnt = 1
    buckets.D3.total_cnt = 1
    buckets.D3.overdue_cnt = 1
    buckets.D7.total_cnt = 1
    buckets.D7.normal_cnt = 1

    vi.spyOn(invApi, 'listPendingOrders').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      overdue_buckets: buckets,
      records: [nearOrder, normal7dOrder],
    })

    const urgeSpy = vi.spyOn(invApi, 'runOrderOverdueMonitor').mockResolvedValue({
      api_id: 'API-027',
      monitor_type: 'URGE_FEEDBACK',
      processed_cnt: 1,
      alert_triggered_cnt: 0,
      overdue_buckets: makeEmptyBuckets(),
      chk007_tickets: [],
      orders: [
        {
          ...nearOrder,
          urge_status: 'URGED_SHIPPED',
          tracking_no_feedback: 'SF14285799001',
          version: 4,
        },
      ],
      audit_log_id: 601,
      operated_at: '2026-12-25T14:05:00+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/inventory-orders')
    await router.isReady()

    const wrapper = mount(InventoryAndOrdersView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="order-status-DY-ORD-24H-01"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="bucket-card-24H"]').text()).toContain('临期 1')
      expect(wrapper.find('[data-testid="bucket-card-7D"]').text()).toContain('0 风险')
      expect(wrapper.find('[data-testid="order-status-DY-ORD-24H-01"]').text()).toContain('CHK-007')
      expect(wrapper.find('[data-testid="order-status-TM-ORD-7D-01"]').text()).toContain('正常待发')

      // 提交催发回执 (带乐观锁 version=3，1:1 匹配 feedback_items[])
      await wrapper.find('[data-testid="urge-feedback-btn-DY-ORD-24H-01"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="urge-tracking-input"]')).not.toBeNull()
      })
      const trackingInput = document.body.querySelector<HTMLInputElement>(
        '[data-testid="urge-tracking-input"]',
      )
      if (trackingInput) {
        trackingInput.value = 'SF14285799001'
        trackingInput.dispatchEvent(new Event('input'))
      }
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-urge-feedback-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(urgeSpy).toHaveBeenCalledTimes(1)
      })
      expect(urgeSpy.mock.calls[0]?.[0]).toEqual({
        monitor_type: 'URGE_FEEDBACK',
        feedback_items: [
          {
            order_id: 501,
            channel_code: 'DOUYIN',
            platform_order_no: 'DY-ORD-24H-01',
            urge_status: 'URGED_SHIPPED',
            tracking_no_feedback: 'SF14285799001',
            version: 3,
          },
        ],
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('路由守卫 RBAC: 放行 ops:inventory:read / ops:orders:read 角色访问 /ops/inventory-orders，拦截 ROLE_DESIGNER 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops'
    authStore.user = makeOpsUser()

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/inventory-orders')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/ops/inventory-orders')

    const designerRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeOpsUser({
      user_id: 410,
      username: 'designer_only',
      dept_code: 'VISUAL',
      roles: ['ROLE_DESIGNER'],
      perm_codes: ['cockpit:alerts:read', 'visual:package:read'],
    })

    await designerRouter.push('/ops/inventory-orders')
    await designerRouter.isReady()
    expect(designerRouter.currentRoute.value.path).toBe('/403')
  })
})
