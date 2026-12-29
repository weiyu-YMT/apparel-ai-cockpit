import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as liveApi from '@/api/liveSchedules'
import type {
  LiveScheduleSessionDetail,
  LiveScheduleSessionSummary,
} from '@/api/liveSchedules'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import LiveScheduleView from '@/views/LiveScheduleView.vue'

function makeSessionSummary(): LiveScheduleSessionSummary {
  return {
    schedule_code: 'LIVE-DY-20261226',
    channel_code: 'DOUYIN',
    live_start_at: '2026-12-26T19:00:00+08:00',
    submit_deadline: '2026-12-25T19:00:00+08:00',
    is_past_deadline: false,
    total_items: 2,
    approved_count: 1,
    returned_count: 1,
    filling_count: 0,
    completion_rate: 88,
    latest_updated_at: '2026-12-25T14:40:00+08:00',
  }
}

function makeSessionDetail(): LiveScheduleSessionDetail {
  return {
    schedule_code: 'LIVE-DY-20261226',
    channel_code: 'DOUYIN',
    live_start_at: '2026-12-26T19:00:00+08:00',
    submit_deadline: '2026-12-25T19:00:00+08:00',
    is_past_deadline: false,
    total_items: 2,
    approved_count: 1,
    returned_count: 1,
    filling_count: 0,
    completion_rate: 88,
    items: [
      {
        id: 1,
        schedule_code: 'LIVE-DY-20261226',
        channel_code: 'DOUYIN',
        live_start_at: '2026-12-26T19:00:00+08:00',
        submit_deadline: '2026-12-25T19:00:00+08:00',
        spu_id: 10,
        spu_code: 'SPU-2026AW-088',
        spu_name: '双面绵羊毛长款大衣',
        standard_title: '2026秋冬双面绵羊毛长款大衣',
        master_status: 'VALIDATED_ACTIVE',
        promotion_paused: false,
        live_planned_price: '1099.00',
        tag_orig_price_max: '1699.00',
        daily_sell_price_min: '1099.00',
        promo_floor_price_min: '899.00',
        welfare_active: false,
        welfare_price_min: null,
        price_freeze_flag: false,
        planned_stock_qty: 80,
        available_sellable_qty: 120,
        inventory_snapshot_available: true,
        handcard_selling_points: '绵羊毛85% 桑蚕丝15% 手工双面呢',
        supplier_code: 'SUP-HZ-019',
        supplier_name: '杭州锦绣服饰',
        supplier_weekly_capacity: 500,
        field_completion_rate: 100,
        consistency_check_json: { passed: true, supplier_capacity_synced: true },
        reject_reasons: [],
        warnings: [],
        ticket_no: null,
        audit_status: 'APPROVED_FOR_LIVE',
        is_overdue: false,
        version: 2,
        created_at: '2026-12-25T10:00:00+08:00',
        updated_at: '2026-12-25T14:40:00+08:00',
      },
      {
        id: 2,
        schedule_code: 'LIVE-DY-20261226',
        channel_code: 'DOUYIN',
        live_start_at: '2026-12-26T19:00:00+08:00',
        submit_deadline: '2026-12-25T19:00:00+08:00',
        spu_id: 11,
        spu_code: 'SPU-2026AW-092',
        spu_name: '真丝缎面连衣裙',
        standard_title: '2026新款真丝缎面连衣裙',
        master_status: 'VALIDATED_ACTIVE',
        promotion_paused: false,
        live_planned_price: '999.00',
        tag_orig_price_max: '1899.00',
        daily_sell_price_min: '1399.00',
        promo_floor_price_min: '1299.00',
        welfare_active: false,
        welfare_price_min: null,
        price_freeze_flag: false,
        planned_stock_qty: null,
        available_sellable_qty: 40,
        inventory_snapshot_available: true,
        handcard_selling_points: '桑蚕丝连衣裙',
        supplier_code: null,
        supplier_name: null,
        supplier_weekly_capacity: null,
        field_completion_rate: 50,
        consistency_check_json: { passed: false },
        reject_reasons: ['计划上播库存未填', '直播价999.00低于大促底价1299.00且无有效福利备案'],
        warnings: [],
        ticket_no: 'TKT-CHK054-20261225',
        audit_status: 'RETURNED_FIX',
        is_overdue: false,
        version: 1,
        created_at: '2026-12-25T10:00:00+08:00',
        updated_at: '2026-12-25T14:40:00+08:00',
      },
    ],
  }
}

describe('DEV-013 PAGE-005 直播排期资料提报与准入审核台', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    document.body.innerHTML = ''
    vi.restoreAllMocks()
  })

  it('渲染场次列表、明细矩阵（准入通过/退回补齐/CHK-054/供应商产能同步），且对 ROLE_PROD_SPEC 物理隐藏主管终审按钮并拦截 42211 暂停推广款', async () => {
    vi.spyOn(liveApi, 'listLiveSchedules').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSessionSummary()],
    })
    vi.spyOn(liveApi, 'getLiveScheduleDetail').mockResolvedValue(makeSessionDetail())

    const pausedErr = new ApiBizError({
      httpStatus: 422,
      code: BIZ_ERROR_CODES.PROMOTION_PAUSED_SPU_BLOCKED,
      message: '含已标记暂停推广(ERP异常)商品禁止进入排期',
      traceId: 'tr-42211',
      data: { paused_spu_codes: ['SPU-2026AW-093'] },
    })
    vi.spyOn(liveApi, 'submitOrAuditLiveSchedule').mockRejectedValueOnce(pausedErr)

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    authStore.setToken('prod-jwt')
    authStore.setUser({
      user_id: 12,
      username: 'prod_spec',
      name: '商品专员',
      dept_code: 'PROD',
      dept_name: '商品组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_PROD_SPEC'],
      managed_channels: [],
      perm_codes: ['product:live:read', 'product:live:submit'],
      mask_cost_price: true,
    })

    const wrapper = mount(LiveScheduleView, {
      attachTo: document.body,
      global: {
        plugins: [
          activePinia,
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
      expect(wrapper.html()).toContain('LIVE-DY-20261226')
      expect(wrapper.html()).toContain('SPU-2026AW-088')
      expect(wrapper.html()).toContain('SPU-2026AW-092')
    })

    // 1. 主从分栏渲染正确：已准入行展示「播后追单 →」，退回行展示「去主档补齐 ↗」
    expect(wrapper.find('.aj-master-detail').exists()).toBe(true)
    expect(wrapper.find('[data-testid="capacity-synced-SPU-2026AW-088"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="audit-status-SPU-2026AW-088"]').text()).toContain('准入通过')
    expect(wrapper.find('[data-testid="flow-reorder-SPU-2026AW-088"]').text()).toContain('播后追单')
    expect(wrapper.find('[data-testid="audit-status-SPU-2026AW-092"]').text()).toContain('退回补齐')
    expect(wrapper.find('[data-testid="flow-fix-spu-SPU-2026AW-092"]').text()).toContain('去主档补齐')
    expect(wrapper.find('[data-testid="chk054-ticket-SPU-2026AW-092"]').text()).toContain(
      'TKT-CHK054-20261225',
    )

    // 2. ROLE_PROD_SPEC 的主管终审按钮 (HEAD_AUDIT) 与截止巡检按钮被 v-perm 物理移除
    expect(wrapper.find('[data-testid="head-audit-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="run-deadline-patrol-btn"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="open-submit-drawer-btn"]').exists()).toBe(true)

    // 3. 提交含暂停推广款的排期 -> 触发 42211 红标硬拦截并列出 paused_spu_codes
    wrapper.vm.openSubmitDrawer(false)
    wrapper.vm.submitForm.schedule_code = 'LIVE-DY-20261227'
    wrapper.vm.submitForm.items = [
      {
        spu_code: 'SPU-2026AW-093',
        live_planned_price: '899.00',
        planned_stock_qty: 50,
        handcard_selling_points: '秋冬羊毛针织',
        supplier_weekly_capacity: 300,
        version: null,
      },
    ]
    await wrapper.vm.handleSubmitCheck()
    await nextTick()

    const pausedBanner = document.body.querySelector('[data-testid="paused-spu-42211-alert"]')
    expect(pausedBanner).not.toBeNull()
    expect(pausedBanner?.textContent).toContain('42211')
    expect(pausedBanner?.textContent).toContain('SPU-2026AW-093')

    wrapper.unmount()
  })

  it('商品主管/总经理具备 product:live:audit 时展示并可执行 HEAD_AUDIT 部分通过终审、产能回写与 CHK-054 退回汇总', async () => {
    vi.spyOn(liveApi, 'listLiveSchedules').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSessionSummary()],
    })
    vi.spyOn(liveApi, 'getLiveScheduleDetail').mockResolvedValue(makeSessionDetail())

    const auditSpy = vi.spyOn(liveApi, 'submitOrAuditLiveSchedule').mockResolvedValueOnce({
      api_id: 'API-012',
      action: 'HEAD_AUDIT',
      schedule_id: 'LIVE-DY-20261226',
      schedule_code: 'LIVE-DY-20261226',
      channel_code: 'DOUYIN',
      live_start_at: '2026-12-26T19:00:00+08:00',
      submit_deadline: '2026-12-25T19:00:00+08:00',
      completion_rate: 88,
      total_items: 2,
      approved_count: 1,
      filling_count: 0,
      returned_count: 1,
      passed_spus: ['SPU-2026AW-088'],
      rejected_spus: [
        {
          schedule_code: 'LIVE-DY-20261226',
          spu_code: 'SPU-2026AW-092',
          spu_name: '真丝缎面连衣裙',
          field_completion_rate: 50,
          audit_status: 'RETURNED_FIX',
          reject_reasons: ['破价未备案'],
          ticket_no: 'TKT-CHK054-NEW',
        },
      ],
      synced_supplier_capacities: [
        {
          spu_code: 'SPU-2026AW-088',
          supplier_code: 'SUP-HZ-019',
          supplier_name: '杭州锦绣服饰',
          previous_weekly_capacity: 400,
          new_weekly_capacity: 500,
        },
      ],
      items: makeSessionDetail().items,
      audit_log_id: 701,
      operated_at: '2026-12-25T14:45:00+08:00',
    })

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    authStore.setToken('head-jwt')
    authStore.setUser({
      user_id: 21,
      username: 'prod_head',
      name: '商品主管',
      dept_code: 'PROD',
      dept_name: '商品组',
      tier_level: 'MGMT',
      available_tiers: ['MGMT', 'EMP'],
      roles: ['ROLE_DEPT_HEAD'],
      managed_channels: [],
      perm_codes: ['product:live:read', 'product:live:submit', 'product:live:audit'],
      mask_cost_price: false,
    })

    const wrapper = mount(LiveScheduleView, {
      global: {
        plugins: [
          activePinia,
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
      expect(wrapper.find('[data-testid="head-audit-btn"]').exists()).toBe(true)
    })

    await wrapper.find('[data-testid="head-audit-btn"]').trigger('click')
    await vi.waitFor(() => {
      expect(auditSpy).toHaveBeenCalledWith({
        action: 'HEAD_AUDIT',
        schedule_code: 'LIVE-DY-20261226',
        allow_late_override: false,
      })
      expect(wrapper.find('[data-testid="live-audit-result"]').exists()).toBe(true)
    })

    expect(wrapper.find('[data-testid="audit-capacity-sync-tag"]').text()).toContain('1 款')
    expect(wrapper.find('[data-testid="rejected-spu-SPU-2026AW-092"]').text()).toContain(
      'TKT-CHK054-NEW',
    )
  })

  it('路由守卫对 /live-schedules 放行 ROLE_PROD_SPEC 与 ROLE_GM，拦截 ROLE_DESIGNER 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.setToken('designer-jwt')
    authStore.setUser({
      user_id: 31,
      username: 'designer',
      name: '设计师',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_DESIGNER'],
      managed_channels: [],
      perm_codes: ['visual:package:read'],
      mask_cost_price: true,
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/live-schedules')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('Forbidden')

    authStore.setUser({
      user_id: 12,
      username: 'prod_spec',
      name: '商品专员',
      dept_code: 'PROD',
      dept_name: '商品组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_PROD_SPEC'],
      managed_channels: [],
      perm_codes: ['product:live:read', 'product:live:submit'],
      mask_cost_price: true,
    })
    await router.push('/live-schedules')
    expect(router.currentRoute.value.name).toBe('LiveSchedules')
  })
})
