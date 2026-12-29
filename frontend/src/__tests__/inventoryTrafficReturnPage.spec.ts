import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import * as invApi from '@/api/inventoryOrders'
import TrafficReturnMonitorPanel from '@/components/TrafficReturnMonitorPanel.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import InventoryAndOrdersView from '@/views/InventoryAndOrdersView.vue'

function makeUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 235,
    username: 'ops_health',
    name: '渠道运营专员',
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
  const mk = (code: invApi.SlaBucketCode, lead: number): invApi.OrderBucketSummary => ({
    bucket_code: code,
    warn_lead_hours: lead,
    total_cnt: 0,
    normal_cnt: 0,
    near_overdue_cnt: 0,
    overdue_cnt: 0,
    urged_shipped_cnt: 0,
    reported_delay_cnt: 0,
  })
  return { H24: mk('24H', 4), H48: mk('48H', 8), D3: mk('3D', 18), D7: mk('7D', 24) }
}

function makeSnap(overrides: Partial<invApi.InventorySnapshotItem> = {}): invApi.InventorySnapshotItem {
  return {
    snap_id: 1,
    sku_id: 301,
    spu_id: 88,
    sku_code: 'SKU-REPORTED-1',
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
    applied_formula_desc: '(10 + 20) × 3.00 - 110 = -20',
    raw_sellable_pool_qty: -20,
    sellable_total_qty: 0,
    channel_sellable_json: { DOUYIN: 0, TMALL: 0, WECHAT_VIDEO: 0, XIAOHONGSHU: 0 },
    is_negative_pool: true,
    is_low_stock: true,
    low_stock_channels: ['DOUYIN', 'TMALL'],
    abnormal_stock_report_status: 'REPORTED',
    reported_to_gm_at: '2026-12-25T16:30:00+08:00',
    reported_by_name: '采购专员',
    chk006_ticket_no: 'ALT-CHK006-01',
    chk048_ticket_no: null,
    overdue_order_buckets_json: {},
    last_calc_at: '2026-12-25T16:30:00+08:00',
    version: 3,
    ...overrides,
  }
}

describe('DEV-027 PAGE-011 异常库存18:00报备(CHK-048)、流量48h归因(CHK-009)、7日高退货15天批次定位(CHK-010)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'info').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('TC-024 Tab 1: 展示已主动报备/18:00未报备CHK-048徽章，执行 PATROL_UNREPORTED_1800 与带 version 的异常库存 GM 报备', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-proc'
    authStore.user = makeUser({
      roles: ['ROLE_PROC_SPEC'],
      dept_code: 'PROC',
      mask_cost_price: false,
    })

    const reportedSnap = makeSnap()
    const overdueSnap = makeSnap({
      snap_id: 2,
      sku_id: 302,
      sku_code: 'SKU-OVERDUE-2',
      abnormal_stock_report_status: 'UNREPORTED_ALERT',
      reported_to_gm_at: null,
      reported_by_name: null,
      chk048_ticket_no: 'ALT-CHK048-02',
      version: 5,
    })

    vi.spyOn(invApi, 'listInventorySnapshots').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      records: [reportedSnap, overdueSnap],
    })
    vi.spyOn(invApi, 'listPendingOrders').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      overdue_buckets: makeEmptyBuckets(),
      records: [],
    })

    const recalcSpy = vi
      .spyOn(invApi, 'recalculateOrReportInventory')
      .mockResolvedValueOnce({
        api_id: 'API-026',
        action: 'PATROL_UNREPORTED_1800',
        calc_batch_no: 'PATROL-1800-01',
        debounced: false,
        alloc_mode: 'QUOTA_SPLIT',
        updated_sku_cnt: 1,
        low_stock_alert_cnt: 0,
        negative_pool_cnt: 1,
        chk006_tickets: [],
        sku_snapshots: [overdueSnap],
        unreported_alert_cnt: 1,
        chk048_tickets: ['ALT-CHK048-02'],
        cutoff_hhmm: '18:00',
        cutoff_reached: true,
        audit_log_id: 701,
        operated_at: '2026-12-25T18:05:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-026',
        action: 'SUBMIT_ABNORMAL_REPORT',
        calc_batch_no: 'REPORT-01',
        debounced: false,
        alloc_mode: 'QUOTA_SPLIT',
        updated_sku_cnt: 1,
        low_stock_alert_cnt: 0,
        negative_pool_cnt: 1,
        chk006_tickets: [],
        sku_snapshots: [{ ...overdueSnap, abnormal_stock_report_status: 'REPORTED', version: 6 }],
        audit_log_id: 702,
        operated_at: '2026-12-25T18:10:00+08:00',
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
        expect(wrapper.find('[data-testid="gm-reported-badge-SKU-REPORTED-1"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="chk048-unreported-badge-SKU-OVERDUE-2"]').exists()).toBe(
          true,
        )
      })
      expect(wrapper.find('[data-testid="chk048-unreported-badge-SKU-OVERDUE-2"]').text()).toContain(
        'ALT-CHK048-02',
      )

      // 1. 触发 18:00 未报备巡检 -> 展示 CHK-048 工单横幅
      await wrapper.find('[data-testid="run-patrol-1800-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="patrol-1800-result-banner"]').exists()).toBe(true)
      })
      expect(recalcSpy.mock.calls[0]?.[0]).toEqual({
        action: 'PATROL_UNREPORTED_1800',
        force_after_cutoff: true,
      })
      expect(wrapper.find('[data-testid="chk048-ticket-badge"]').text()).toContain('ALT-CHK048-02')

      // 2. 主动提交异常库存 GM 报备 -> 携带顶层 version=5 与 40901 回调
      await wrapper.find('[data-testid="abnormal-report-btn-SKU-OVERDUE-2"]').trigger('click')
      await nextTick()
      wrapper.vm.reportForm.abnormal_reason = '仓库盘亏导致负库存 20 件'
      wrapper.vm.reportForm.disposal_plan = '已紧急追单 100 件并限流抖音渠道'
      await nextTick()
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-abnormal-report-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(recalcSpy).toHaveBeenCalledTimes(2)
      })
      expect(recalcSpy.mock.calls[1]?.[0]).toEqual({
        action: 'SUBMIT_ABNORMAL_REPORT',
        sku_codes: ['SKU-OVERDUE-2'],
        abnormal_reason: '仓库盘亏导致负库存 20 件',
        disposal_plan: '已紧急追单 100 件并限流抖音渠道',
        version: 5,
      })
      expect(recalcSpy.mock.calls[1]?.[1]).toEqual(
        expect.objectContaining({
          onConflictResolved: expect.any(Function),
          onConflictAdopted: expect.any(Function),
        }),
      )
    } finally {
      wrapper.unmount()
    }
  })

  it('TC-025 Tab 3: 流量48h归因线索(CHK-009)+AI降级徽标 & 7日高退货15天关联采购批次定位(CHK-010)且严格0成本泄漏(RULE-036)', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops'
    authStore.user = makeUser({ mask_cost_price: true })

    vi.spyOn(invApi, 'listInventorySnapshots').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    vi.spyOn(invApi, 'listPendingOrders').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      overdue_buckets: makeEmptyBuckets(),
      records: [],
    })
    const summarySpy = vi.spyOn(invApi, 'getShopHealthSummary').mockResolvedValue({
      thresholds: {
        chk009: { uv_drop_pct: 30, cvr_drop_pct: 25 },
        chk010: { max_return_rate_pct: '48.00' },
        chk048: { cutoff_hhmm: '18:00' },
      },
      traffic_snapshots: [],
      return_snapshots: [],
      abnormal_stock_summary: { need_report_cnt: 2, reported_cnt: 1, unreported_alert_cnt: 1 },
      generated_at: '2026-12-25T18:00:00+08:00',
    })

    const monitorSpy = vi
      .spyOn(invApi, 'runOrderOverdueMonitor')
      .mockResolvedValueOnce({
        api_id: 'API-027',
        monitor_type: 'TRAFFIC_ATTRIBUTION',
        processed_cnt: 1,
        alert_triggered_cnt: 1,
        overdue_buckets: null,
        chk007_tickets: [],
        orders: [],
        chk009_tickets: ['ALT-CHK009-01'],
        chk010_tickets: [],
        skipped_small_sample_cnt: 0,
        degraded_to_manual: true,
        ai_summary: '规则线索已完整输出，AI归因总结超时降级',
        traffic_alerts: [
          {
            spu_code: 'SPU-2026AW-088',
            spu_name: '羊绒双面呢大衣',
            channel_code: 'DOUYIN',
            stat_date: '2026-12-25',
            current_uv: 600,
            baseline_7d_uv: 1500,
            uv_7d_change_pct: '-60.00',
            current_cvr_pct: '1.20',
            baseline_7d_cvr_pct: '2.80',
            cvr_7d_change_pct: '-57.14',
            is_promo_calendar_day: false,
            sample_skipped: false,
            is_anomalous: true,
            anomaly_reasons: ['UV 较 7 日基线骤降 60.00%', '转化率较 7 日基线下降 57.14%'],
            clues_48h: [
              {
                clue_type: 'PRICE_CHANGE',
                occurred_at: '2026-12-24T20:00:00+08:00',
                summary: '48h内存在调价或价格冻结变更',
                ref_key: 'SKU-088-CAM-M',
              },
              {
                clue_type: 'STOCK_SIZE_BREAK',
                occurred_at: '2026-12-25T08:00:00+08:00',
                summary: '主力尺码 M/L 可售库存归零断码',
                ref_key: 'SKU-088-CAM-M',
              },
              {
                clue_type: 'NEGATIVE_REVIEW',
                occurred_at: '2026-12-25T10:00:00+08:00',
                summary: '近 48h 新增 4 条色差/尺码差评',
                ref_key: 'REV-48H',
              },
            ],
            ai_attribution_summary: '已自动关联 3 条 48h 变更线索，建议优先补货主力尺码并复核价格',
            degraded_to_manual: true,
            chk009_ticket_no: 'ALT-CHK009-01',
          },
        ],
        return_alerts: [],
        audit_log_id: 710,
        operated_at: '2026-12-25T18:12:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-027',
        monitor_type: 'RETURN_BATCH_TRACE',
        processed_cnt: 1,
        alert_triggered_cnt: 1,
        overdue_buckets: null,
        chk007_tickets: [],
        orders: [],
        chk009_tickets: [],
        chk010_tickets: ['ALT-CHK010-01'],
        skipped_small_sample_cnt: 0,
        degraded_to_manual: false,
        ai_summary: '已定位 1 个近 15 天到货采购批次',
        traffic_alerts: [],
        return_alerts: [
          {
            spu_code: 'SPU-2026AW-088',
            spu_name: '羊绒双面呢大衣',
            channel_code: 'TMALL',
            stat_window_days: 7,
            paid_orders_7d: 200,
            refund_orders_7d: 120,
            shipped_orders_7d: 160,
            return_orders_7d: 96,
            quality_return_orders_7d: 45,
            refund_rate_7d: '60.00',
            return_rate_7d: '60.00',
            quality_return_rate_7d: '28.13',
            top_return_reasons: [{ reason_label: '色差/起球', count: 45, ratio_pct: '46.88' }],
            sample_skipped: false,
            is_anomalous: true,
            anomaly_reasons: ['7日退货率 60.00% 超过阈值 55%'],
            related_po_batches: [
              {
                po_id: 801,
                po_no: 'PO-20261215-008',
                order_type: 'REORDER',
                po_status: 'COMPLETED',
                supplier_id: 10,
                supplier_code: 'SUP-HZ-010',
                supplier_name: '杭州锦绣服饰厂',
                ordered_qty: 300,
                net_inbound_qty: 295,
                promised_delivery_date: '2026-12-18',
                latest_eta_date: '2026-12-18',
                first_inbound_at: '2026-12-17T14:00:00+08:00',
              },
            ],
            ai_joint_review_advice: '请运营主管与客服主管联合品控复检 PO-20261215-008 批次',
            degraded_to_manual: false,
            chk010_ticket_no: 'ALT-CHK010-01',
          },
        ],
        audit_log_id: 711,
        operated_at: '2026-12-25T18:15:00+08:00',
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
      // 切换至 Tab 3
      wrapper.vm.activeTab = 'trafficReturn'
      await nextTick()
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="traffic-return-monitor-panel"]').exists()).toBe(true)
        // 动态 CHK-010 阈值读取后端 max_return_rate_pct (48.00% != 默认 55%)
        expect(wrapper.find('[data-testid="return-batch-trace-section"]').text()).toContain('48.00%')
      })

      // 1. Section A: 打开「48h 流量检测录入」滑出抽屉执行流量 48h 归因检测 (CHK-009) — 默认不注入伪造 ad_spend_change_pct
      await wrapper.find('[data-testid="open-traffic-eval-drawer-btn"]').trigger('click')
      await nextTick()
      await wrapper.find('input[data-testid="traffic-spu-input"]').setValue('SPU-2026AW-088')
      await wrapper.find('[data-testid="run-traffic-attribution-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="chk009-ticket-badge"]').exists()).toBe(true)
      })
      expect(monitorSpy.mock.calls[0]?.[0]?.monitor_type).toBe('TRAFFIC_ATTRIBUTION')
      expect(monitorSpy.mock.calls[0]?.[0]?.traffic_items?.[0]?.ad_spend_change_pct).toBeNull()
      expect(wrapper.find('[data-testid="chk009-ticket-badge"]').text()).toContain('ALT-CHK009-01')
      expect(wrapper.find('[data-testid="traffic-degraded-badge"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="traffic-clue-chip-PRICE_CHANGE"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="traffic-clue-chip-STOCK_SIZE_BREAK"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="traffic-clue-chip-NEGATIVE_REVIEW"]').exists()).toBe(true)

      // 2. Section B: 打开「7日高退货扫描录入」滑出抽屉执行 7 日高退货率与近 15 天关联采购批次定位 (CHK-010 + RULE-036 0 成本字段)
      await wrapper.find('[data-testid="open-return-eval-drawer-btn"]').trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="return-paid-orders-input"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="return-refund-orders-input"]').exists()).toBe(true)
      const tab3Panel = wrapper.findComponent(TrafficReturnMonitorPanel)
      tab3Panel.vm.returnForm.paid_orders_7d = 200
      tab3Panel.vm.returnForm.refund_orders_7d = 120
      tab3Panel.vm.returnForm.shipped_orders_7d = 160
      tab3Panel.vm.returnForm.return_orders_7d = 96
      tab3Panel.vm.returnForm.quality_return_orders_7d = 45
      await wrapper.find('input[data-testid="return-spu-input"]').setValue('SPU-2026AW-088')
      await wrapper.find('[data-testid="run-return-trace-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="chk010-ticket-badge"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="related-po-batches-table"]').exists()).toBe(true)
      })
      expect(monitorSpy.mock.calls[1]?.[0]?.monitor_type).toBe('RETURN_BATCH_TRACE')
      expect(monitorSpy.mock.calls[1]?.[0]?.return_items?.[0]).toEqual(
        expect.objectContaining({
          paid_orders_7d: 200,
          refund_orders_7d: 120,
          shipped_orders_7d: 160,
          return_orders_7d: 96,
        }),
      )
      expect(wrapper.find('[data-testid="chk010-ticket-badge"]').text()).toContain('ALT-CHK010-01')
      const batchesHtml = wrapper.find('[data-testid="related-po-batches-table"]').html()
      expect(batchesHtml).toContain('PO-20261215-008')
      expect(batchesHtml).toContain('杭州锦绣服饰厂')
      // RULE-036 严格断言：近 15 天批次表绝不含任何采购单价/总金额/结算条款表头或字段
      expect(batchesHtml).not.toContain('unit_cost_price')
      expect(batchesHtml).not.toContain('total_order_amount')
      expect(batchesHtml).not.toContain('settlement_terms')
      expect(batchesHtml).not.toContain('采购单价')
      expect(batchesHtml).not.toContain('结算条款')

      // 3. 回归验证：重新筛选返回空列表时立即清空旧卡片（不滞留旧渠道告警）
      await tab3Panel.vm.fetchSummary()
      await nextTick()
      expect(summarySpy).toHaveBeenCalledTimes(2)
      expect(wrapper.find('[data-testid="traffic-alerts-list"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="return-alerts-list"]').exists()).toBe(false)
    } finally {
      wrapper.unmount()
    }
  })

  it('ROLE_CS_SPEC 权限兜底：仅持 ops:orders:read 无库存权限时默认自动落位 pendingOrders Tab 且不发库存列表请求', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs'
    authStore.user = makeUser({
      user_id: 290,
      username: 'cs_spec',
      name: '客服专员',
      dept_code: 'CS',
      dept_name: '客服组',
      roles: ['ROLE_CS_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'ops:orders:read', 'ops:orders:urge', 'cs:assistant:use'],
      mask_cost_price: true,
    })

    const invSpy = vi.spyOn(invApi, 'listInventorySnapshots').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const ordersSpy = vi.spyOn(invApi, 'listPendingOrders').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      overdue_buckets: makeEmptyBuckets(),
      records: [],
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
        expect(ordersSpy).toHaveBeenCalledTimes(1)
      })
      expect(wrapper.vm.activeTab).toBe('pendingOrders')
      expect(invSpy).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })
})
