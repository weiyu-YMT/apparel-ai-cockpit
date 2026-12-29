import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import * as alertApi from '@/api/alerts'
import * as cockpitApi from '@/api/cockpit'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import AlertSuperviseDrawer from '@/components/AlertSuperviseDrawer.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'
import GmCockpitView from '@/views/GmCockpitView.vue'
import WecomAlertSuperviseH5View from '@/views/WecomAlertSuperviseH5View.vue'

function makeGmUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 100,
    username: 'gm_boss',
    name: '王总',
    dept_code: 'GM',
    dept_name: '总经办',
    tier_level: 'GM',
    available_tiers: ['GM', 'MGMT', 'EMP'],
    roles: ['ROLE_GM'],
    managed_channels: [],
    perm_codes: [
      'cockpit:overview:read',
      'cockpit:alerts:read',
      'cockpit:alerts:supervise',
      'cockpit:alerts:review',
    ],
    mask_cost_price: false,
    ...overrides,
  }
}

function makeDesignerUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 220,
    username: 'visual_designer',
    name: '设计师小赵',
    dept_code: 'VISUAL',
    dept_name: '视觉组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_DESIGNER'],
    managed_channels: [],
    perm_codes: ['cockpit:alerts:read', 'visual:package:read', 'visual:package:write'],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeChk021Ticket(overrides: Partial<alertApi.AlertTicketItem> = {}): alertApi.AlertTicketItem {
  return {
    id: 901,
    ticket_no: 'TKT-CHK021-01',
    rule_code: 'CHK-021',
    orig_no: 'V-08',
    dept_name: '视觉组',
    dept_code: 'VISUAL',
    check_title: '防打假成分核对',
    severity_level: 'HIGH',
    target_entity_type: 'SPU',
    target_entity_key: 'SPU-2026AW-088',
    target_spu: 'SPU-2026AW-088',
    error_summary: '天猫详情页宣传“100%纯羊毛”与吊牌成分“85%绵羊毛15%桑蚕丝”不符',
    error_detail: '防打假高风险：须当日完成详情页替换并双图留痕',
    ai_evidence_snapshot_json: {
      channel: 'TMALL',
      claimed: '100%纯羊毛',
      tag_composition: '85%绵羊毛 15%桑蚕丝',
    },
    hit_count: 2,
    resp_role: 'ROLE_DESIGNER',
    assignee_user_id: 220,
    resp_user_name: '设计师小赵',
    notify_targets: '视觉主管,合规专员,总经理',
    notify_roles_snapshot: 'ROLE_DEPT_HEAD,ROLE_COMPLIANCE,ROLE_GM',
    gm_supervised_flag: false,
    supervise_instruction: null,
    status: 'DISPATCHED',
    ticket_status: 'DISPATCHED',
    sla_deadline: '2026-12-25T22:00:00+08:00',
    is_overdue: false,
    rectify_summary: null,
    rectify_attachments_json: [],
    reviewer_user_id: null,
    compliance_reviewer_id: null,
    requires_compliance_dual_sign: true,
    reject_count: 0,
    closed_at: null,
    version: 1,
    created_at: '2026-12-25T10:00:00+08:00',
    updated_at: '2026-12-25T10:00:00+08:00',
    ...overrides,
  }
}

function makeCockpitOverview(
  pinnedTicket: alertApi.AlertTicketItem,
): cockpitApi.CockpitOverviewResponse {
  return {
    api_id: 'API-002',
    scope_mode: 'GLOBAL',
    highlighted_dept_code: null,
    include_inactive: false,
    matrix: [
      {
        dept_code: 'PROD',
        dept_name: '商品组',
        is_highlighted: false,
        emp_cnt: 7,
        chk_cnt: 5,
        gm_sum_cnt: 0,
        total_cnt: 12,
        high_risk_rule_cnt: 0,
        active_red_cnt: 0,
        active_yellow_cnt: 0,
        active_blue_cnt: 0,
        active_total_cnt: 0,
        overdue_cnt: 0,
        pending_review_cnt: 0,
      },
      {
        dept_code: 'VISUAL',
        dept_name: '视觉组',
        is_highlighted: false,
        emp_cnt: 7,
        chk_cnt: 9,
        gm_sum_cnt: 0,
        total_cnt: 16,
        high_risk_rule_cnt: 5,
        active_red_cnt: 1,
        active_yellow_cnt: 0,
        active_blue_cnt: 0,
        active_total_cnt: 1,
        overdue_cnt: 1,
        pending_review_cnt: 0,
      },
      {
        dept_code: 'OPS',
        dept_name: '运营组',
        is_highlighted: false,
        emp_cnt: 3,
        chk_cnt: 10,
        gm_sum_cnt: 3,
        total_cnt: 16,
        high_risk_rule_cnt: 2,
        active_red_cnt: 0,
        active_yellow_cnt: 1,
        active_blue_cnt: 1,
        active_total_cnt: 2,
        overdue_cnt: 0,
        pending_review_cnt: 0,
      },
      {
        dept_code: 'PROC',
        dept_name: '采购组',
        is_highlighted: false,
        emp_cnt: 7,
        chk_cnt: 5,
        gm_sum_cnt: 0,
        total_cnt: 12,
        high_risk_rule_cnt: 0,
        active_red_cnt: 0,
        active_yellow_cnt: 1,
        active_blue_cnt: 0,
        active_total_cnt: 1,
        overdue_cnt: 0,
        pending_review_cnt: 1,
      },
      {
        dept_code: 'CS',
        dept_name: '客服组',
        is_highlighted: false,
        emp_cnt: 3,
        chk_cnt: 1,
        gm_sum_cnt: 0,
        total_cnt: 4,
        high_risk_rule_cnt: 0,
        active_red_cnt: 0,
        active_yellow_cnt: 0,
        active_blue_cnt: 0,
        active_total_cnt: 0,
        overdue_cnt: 0,
        pending_review_cnt: 0,
      },
    ],
    totals: {
      emp_cnt: 27,
      chk_cnt: 30,
      gm_sum_cnt: 3,
      total_cnt: 60,
      high_risk_rule_cnt: 7,
      active_red_cnt: 1,
      active_yellow_cnt: 2,
      active_blue_cnt: 1,
      active_total_cnt: 4,
      overdue_cnt: 1,
      pending_review_cnt: 1,
    },
    top_priority_alerts: [pinnedTicket],
    business_strip: {
      active_spu_cnt: 42,
      risk_intercepted_po_cnt: 1,
      low_stock_sku_cnt: 3,
      negative_pool_sku_cnt: 1,
      near_or_overdue_order_cnt: 5,
      gm_summary_cards: [
        {
          card_key: 'sales_report',
          rule_code: 'SUM-012',
          title: '全渠道销售日周月报汇总',
          status_label: '已同步',
          badge_text: '覆盖四渠道日销',
          target_route: '/reports',
        },
        {
          card_key: 'competitor_watch',
          rule_code: 'SUM-015',
          title: '五大竞品动态周报',
          status_label: '已生成',
          badge_text: '白名单 5 家竞品',
          target_route: '/reports',
        },
        {
          card_key: 'ad_roi_funnel',
          rule_code: 'SUM-016',
          title: '四渠道投放 ROI 复盘',
          status_label: '待总经理确认',
          badge_text: 'ROI 漏斗实时追踪',
          target_route: '/reports',
        },
      ],
    },
    ai_disclaimer: '说明：AI仅做预检与提示，违规/价格/合规类判定权在平台与人工复核；本看板用于发现问题并派单闭环。',
    refreshed_at: '2026-12-25T16:25:00+08:00',
  }
}

describe('DEV-021 V1.0 Finale: PAGE-001 总经理驾驶舱 + PAGE-003 督办双签抽屉 + 企微 H5', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('PAGE-001 精确渲染 111.xlsx 五部门基线(27/30/3=60, 7红)、同步顶栏徽标、置顶红灯督办并打开 PAGE-003 抽屉', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-gm-cockpit'
    authStore.user = makeGmUser()

    const redTicket = makeChk021Ticket()
    vi.spyOn(cockpitApi, 'getCockpitOverview').mockResolvedValue(makeCockpitOverview(redTicket))
    vi.spyOn(alertApi, 'listAlerts').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [redTicket],
    })
    vi.spyOn(alertApi, 'getAlertDetail').mockResolvedValue(redTicket)

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cockpit')
    await router.isReady()

    const wrapper = mount(GmCockpitView, {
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
        expect(wrapper.find('[data-testid="matrix-total-ALL"]').exists()).toBe(true)
      })

      // 验证五部门基线精确对齐 111.xlsx (12/16/16/12/4 -> 合计 60, 高风险 7)
      expect(wrapper.find('[data-testid="matrix-total-PROD"]').text()).toBe('12')
      expect(wrapper.find('[data-testid="matrix-total-VISUAL"]').text()).toBe('16')
      expect(wrapper.find('[data-testid="matrix-total-OPS"]').text()).toBe('16')
      expect(wrapper.find('[data-testid="matrix-total-PROC"]').text()).toBe('12')
      expect(wrapper.find('[data-testid="matrix-total-CS"]').text()).toBe('4')
      expect(wrapper.find('[data-testid="matrix-total-ALL"]').text()).toBe('60')
      expect(wrapper.find('[data-testid="matrix-highrisk-ALL"]').text()).toContain('7')

      // 验证 cockpitAlertStore 已实时同步红/黄/蓝/超期计数
      const alertStore = useCockpitAlertStore()
      expect(alertStore.redCount).toBe(1)
      expect(alertStore.yellowCount).toBe(2)
      expect(alertStore.blueCount).toBe(1)
      expect(alertStore.overdueCount).toBe(1)

      // 验证去堆砌 v3 布局：无重复顶部红灯卡墙，红灯工单置顶合入异常看板 + 4 卡顶排 KPI + 报表快捷直达
      expect(wrapper.find('[data-testid="zone-1-red-banner"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="kpi-intercepted-po"]').text()).toContain('1')
      expect(wrapper.find('[data-testid="cockpit-goto-reports"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="summary-card-SUM-016"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="alert-source-flow-TKT-CHK021-01"]').exists()).toBe(true)

      // 点击异常看板「督办」按钮打开单步聚焦督办双签抽屉
      await wrapper.find('[data-testid="open-drawer-btn-TKT-CHK021-01"]').trigger('click')
      await vi.waitFor(() => {
        const drawerNo = document.body.querySelector('[data-testid="drawer-ticket-no"]')
        expect(drawerNo?.textContent).toContain('TKT-CHK021-01')
      })
      // 抽屉右上角直达源业务单据流转链接 & 单步聚焦动作卡片存在
      expect(document.body.querySelector('[data-testid="drawer-source-flow-btn"]')).not.toBeNull()
      expect(document.body.querySelector('[data-testid="drawer-history-toggle"]')).not.toBeNull()
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-003 抽屉: GM 督办(API-004 + 42201 红灯当日窗口拦截) & 责任人 CHK-021 整改(42206 缺图拦截 -> 双图提交)', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-gm-supervise'
    authStore.user = makeGmUser()

    const ticket = makeChk021Ticket()
    vi.spyOn(alertApi, 'getAlertDetail').mockResolvedValue(ticket)
    const superviseSpy = vi
      .spyOn(alertApi, 'superviseAlert')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.RED_SLA_OUT_OF_WINDOW,
          message: '红灯高风险项 SLA 不得超出当日 22:00 规定窗口',
          traceId: 'trace-42201',
        }),
      )
      .mockResolvedValueOnce({
        ticket_no: 'TKT-CHK021-01',
        status: 'DISPATCHED',
        ticket_status: 'DISPATCHED',
        assignee_user_id: 220,
        assignee_name: '设计师小赵',
        gm_supervised_flag: true,
        supervised_by: '王总',
        supervised_at: '2026-12-25T16:28:00+08:00',
        supervise_instruction: '请视觉组今日18点前完成整改并传双图',
        sla_deadline: '2026-12-25T18:00:00+08:00',
        im_push_status: 'SENT',
        audit_log_id: 201,
        new_version: 2,
        version: 2,
      })

    const gmWrapper = mount(AlertSuperviseDrawer, {
      attachTo: document.body,
      props: {
        modelValue: true,
        ticketNo: 'TKT-CHK021-01',
        initialTicket: ticket,
      },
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
        expect(document.body.querySelector('[data-testid="submit-supervise-btn"]')).not.toBeNull()
      })

      const commentArea = document.body.querySelector(
        'textarea[data-testid="supervise-comment-input"]',
      ) as HTMLTextAreaElement
      commentArea.value = '请视觉组今日18点前完成整改并传双图'
      commentArea.dispatchEvent(new Event('input', { bubbles: true }))

      const submitBtn = document.body.querySelector(
        '[data-testid="submit-supervise-btn"]',
      ) as HTMLButtonElement

      // 首次提交模拟 42201 红灯当日窗口拦截
      submitBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="alert-42201-banner"]')).not.toBeNull()
      })

      // 二次提交成功并显示企微推送确认
      submitBtn.click()
      await vi.waitFor(() => {
        const okBanner = document.body.querySelector('[data-testid="supervise-success-banner"]')
        expect(okBanner?.textContent).toContain('SENT')
      })
      expect(superviseSpy).toHaveBeenCalledTimes(2)
    } finally {
      gmWrapper.unmount()
    }

    // 切换为责任设计师，测试 CHK-021 42206 缺图拦截与双图提交
    authStore.user = makeDesignerUser()
    const rectifySpy = vi
      .spyOn(alertApi, 'rectifyOrReviewAlert')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.MISSING_RECTIFY_EVIDENCE,
          message: 'CHK-021 防打假高风险项须上传改前+改后至少2张截图凭证，禁止提交',
          traceId: 'trace-42206',
        }),
      )
      .mockResolvedValueOnce({
        ticket_no: 'TKT-CHK021-01',
        prev_status: 'DISPATCHED',
        current_status: 'PENDING_REVIEW',
        closed_at: null,
        reviewer_name: null,
        reviewer_user_id: null,
        compliance_reviewer_id: null,
        dual_sign_pending: false,
        pending_role: null,
        note: null,
        reject_count: 0,
        audit_log_id: 202,
        new_version: 2,
        version: 2,
      })

    const desWrapper = mount(AlertSuperviseDrawer, {
      attachTo: document.body,
      props: {
        modelValue: true,
        ticketNo: 'TKT-CHK021-01',
        initialTicket: ticket,
      },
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
        expect(document.body.querySelector('[data-testid="rectify-evidence-hint"]')).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="rectify-evidence-hint"]')?.textContent,
      ).toContain('至少 2 张截图凭证')

      const rectifyComment = document.body.querySelector(
        'textarea[data-testid="rectify-comment-input"]',
      ) as HTMLTextAreaElement
      rectifyComment.value = '已将天猫详情页成分修改为与吊牌完全一致的85%绵羊毛15%桑蚕丝'
      rectifyComment.dispatchEvent(new Event('input', { bubbles: true }))

      const submitRectBtn = document.body.querySelector(
        '[data-testid="submit-rectify-btn"]',
      ) as HTMLButtonElement

      // 缺图触发 42206 红色拦截条
      submitRectBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="alert-42206-banner"]')).not.toBeNull()
      })

      // 填满改前+改后 2 张截图并提交成功
      const att0 = document.body.querySelector(
        'input[data-testid="rectify-attachment-0"]',
      ) as HTMLInputElement
      const att1 = document.body.querySelector(
        'input[data-testid="rectify-attachment-1"]',
      ) as HTMLInputElement
      att0.value = 'https://cdn.example.com/before.jpg'
      att0.dispatchEvent(new Event('input', { bubbles: true }))
      att1.value = 'https://cdn.example.com/after.jpg'
      att1.dispatchEvent(new Event('input', { bubbles: true }))

      submitRectBtn.click()
      await vi.waitFor(() => {
        expect(rectifySpy).toHaveBeenLastCalledWith(
          'TKT-CHK021-01',
          expect.objectContaining({
            action: 'SUBMIT_RECTIFY',
            attachment_urls: [
              'https://cdn.example.com/before.jpg',
              'https://cdn.example.com/after.jpg',
            ],
          }),
          expect.anything(),
        )
      })
    } finally {
      desWrapper.unmount()
    }
  })

  it('PAGE-003 抽屉: 40303 防自审前端硬禁用 + CHK-021 两步双签进度条(40304 / dual_sign_pending -> 合规消警) + CHK-036 42207', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-review-test'

    // 1. 自审场景：当前登录人 user_id == assignee_user_id (220) 且拥有 review 权限 -> 前端立即禁用按钮并亮红
    authStore.user = makeDesignerUser({
      perm_codes: ['cockpit:alerts:read', 'cockpit:alerts:review'],
    })
    const pendingChk021 = makeChk021Ticket({
      status: 'PENDING_REVIEW',
      ticket_status: 'PENDING_REVIEW',
      rectify_summary: '已整改双图留痕',
      rectify_attachments_json: ['https://cdn/1.jpg', 'https://cdn/2.jpg'],
      version: 2,
    })
    vi.spyOn(alertApi, 'getAlertDetail').mockResolvedValue(pendingChk021)

    const selfWrapper = mount(AlertSuperviseDrawer, {
      attachTo: document.body,
      props: { modelValue: true, ticketNo: 'TKT-CHK021-01', initialTicket: pendingChk021 },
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
        expect(document.body.querySelector('[data-testid="self-review-block-banner"]')).not.toBeNull()
      })
      const approveBtn = document.body.querySelector(
        '[data-testid="approve-close-btn"]',
      ) as HTMLButtonElement
      expect(approveBtn.disabled).toBe(true)
    } finally {
      selfWrapper.unmount()
    }

    // 2. CHK-021 双签第 1 棒 (视觉主管) -> 40304 与 dual_sign_pending=true，再第 2 棒 (合规专员) 闭环
    authStore.user = makeGmUser({
      user_id: 301,
      username: 'visual_head',
      name: '视觉主管',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'MGMT',
      available_tiers: ['MGMT'],
      roles: ['ROLE_DEPT_HEAD'],
      perm_codes: ['cockpit:alerts:read', 'cockpit:alerts:review'],
    })
    const leg1DoneTicket = makeChk021Ticket({
      ...pendingChk021,
      reviewer_user_id: 301,
      version: 3,
    })
    vi.spyOn(alertApi, 'getAlertDetail')
      .mockResolvedValueOnce(pendingChk021)
      .mockResolvedValueOnce(leg1DoneTicket)

    const workflowSpy = vi
      .spyOn(alertApi, 'rectifyOrReviewAlert')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.DUAL_SIGN_REQUIRED,
          message: 'CHK-021 须部门主管初审 + 合规专员双签，禁止单签直接闭环',
          traceId: 'trace-40304',
        }),
      )
      .mockResolvedValueOnce({
        ticket_no: 'TKT-CHK021-01',
        prev_status: 'PENDING_REVIEW',
        current_status: 'PENDING_REVIEW',
        closed_at: null,
        reviewer_name: '视觉主管',
        reviewer_user_id: 301,
        compliance_reviewer_id: null,
        dual_sign_pending: true,
        pending_role: 'ROLE_COMPLIANCE',
        note: '第1棒部门主管已签章，待合规专员双签消警',
        reject_count: 0,
        audit_log_id: 205,
        new_version: 3,
        version: 3,
      })

    const headWrapper = mount(AlertSuperviseDrawer, {
      attachTo: document.body,
      props: { modelValue: true, ticketNo: 'TKT-CHK021-01', initialTicket: pendingChk021 },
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
        expect(document.body.querySelector('[data-testid="dual-sign-progress"]')).not.toBeNull()
      })
      const approveBtn = document.body.querySelector(
        '[data-testid="approve-close-btn"]',
      ) as HTMLButtonElement
      expect(approveBtn.disabled).toBe(false)

      // 40304 双签拦截横幅
      approveBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="alert-40304-banner"]')).not.toBeNull()
      })

      // 第 1 棒签章成功 -> dual-sign-pending-banner & Step 1 已签章
      approveBtn.click()
      await vi.waitFor(() => {
        expect(
          document.body.querySelector('[data-testid="dual-sign-pending-banner"]')?.textContent,
        ).toContain('合规专员')
      })
    } finally {
      headWrapper.unmount()
    }

    // 3. CHK-036 42207 双闭环拦截横幅
    const chk036Ticket = makeChk021Ticket({
      ticket_no: 'TKT-CHK036-01',
      rule_code: 'CHK-036',
      requires_compliance_dual_sign: false,
      status: 'PENDING_REVIEW',
      ticket_status: 'PENDING_REVIEW',
    })
    vi.spyOn(alertApi, 'getAlertDetail').mockResolvedValue(chk036Ticket)
    workflowSpy.mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.DUAL_LOOP_CLOSE_UNMET,
        message: 'CHK-036 闭环须同时满足生效标准话术与后道仓管已签收',
        traceId: 'trace-42207',
      }),
    )

    const chk36Wrapper = mount(AlertSuperviseDrawer, {
      attachTo: document.body,
      props: { modelValue: true, ticketNo: 'TKT-CHK036-01', initialTicket: chk036Ticket },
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
        expect(
          document.body.querySelector('[data-testid="chk036-review-script-input"]'),
        ).not.toBeNull()
      })
      const approveBtn = document.body.querySelector(
        '[data-testid="approve-close-btn"]',
      ) as HTMLButtonElement
      approveBtn.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="alert-42207-banner"]')).not.toBeNull()
      })
    } finally {
      chk36Wrapper.unmount()
    }
  })

  it('企微 H5 (/h5/alert-supervise?ticket_no=...) 深链一键督办 + /cockpit & /alerts & /h5 路由 RBAC 守卫', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-h5-gm'
    authStore.user = makeGmUser()

    const ticket = makeChk021Ticket()
    vi.spyOn(alertApi, 'getAlertDetail').mockResolvedValue(ticket)
    vi.spyOn(alertApi, 'listAlerts').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [ticket],
    })
    const supSpy = vi.spyOn(alertApi, 'superviseAlert').mockResolvedValue({
      ticket_no: 'TKT-CHK021-01',
      status: 'DISPATCHED',
      ticket_status: 'DISPATCHED',
      assignee_user_id: 220,
      assignee_name: '设计师小赵',
      gm_supervised_flag: true,
      supervised_by: '王总',
      supervised_at: '2026-12-25T16:30:00+08:00',
      supervise_instruction: '企微一键督办今日必改',
      sla_deadline: '2026-12-25T20:00:00+08:00',
      im_push_status: 'SENT',
      audit_log_id: 210,
      new_version: 2,
      version: 2,
    })

    const h5Router = createAppRouter(createMemoryHistory())
    await h5Router.push('/h5/alert-supervise?ticket_no=TKT-CHK021-01')
    await h5Router.isReady()
    expect(h5Router.currentRoute.value.name).toBe('WecomAlertSuperviseH5')

    const h5Wrapper = mount(WecomAlertSuperviseH5View, {
      attachTo: document.body,
      global: {
        plugins: [
          h5Router,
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
        expect(h5Wrapper.find('[data-testid="h5-ticket-no"]').exists()).toBe(true)
      })
      expect(h5Wrapper.find('[data-testid="h5-ticket-no"]').text()).toBe('TKT-CHK021-01')

      await h5Wrapper
        .find('textarea[data-testid="h5-supervise-input"]')
        .setValue('企微一键督办今日必改')
      await h5Wrapper.find('[data-testid="h5-supervise-submit-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(supSpy).toHaveBeenCalledWith(
          'TKT-CHK021-01',
          expect.objectContaining({
            supervise_comment: '企微一键督办今日必改',
            version: 1,
          }),
        )
        expect(h5Wrapper.find('[data-testid="h5-action-success"]').exists()).toBe(true)
      })
    } finally {
      h5Wrapper.unmount()
    }

    // RBAC 路由守卫校验：/cockpit 放行 GM 与 DeptHead，拦截 ROLE_DESIGNER 至 /403；/alerts 放行 ROLE_DESIGNER
    const gmRouter = createAppRouter(createMemoryHistory())
    await gmRouter.push('/cockpit')
    await gmRouter.isReady()
    expect(gmRouter.currentRoute.value.name).toBe('CockpitOverview')

    const headRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeGmUser({
      user_id: 301,
      tier_level: 'MGMT',
      available_tiers: ['MGMT'],
      roles: ['ROLE_DEPT_HEAD'],
      perm_codes: ['cockpit:overview:read', 'cockpit:alerts:read'],
    })
    await headRouter.push('/cockpit')
    await headRouter.isReady()
    expect(headRouter.currentRoute.value.name).toBe('CockpitOverview')

    const designerRouter = createAppRouter(createMemoryHistory())
    authStore.user = makeDesignerUser()
    await designerRouter.push('/cockpit')
    await designerRouter.isReady()
    expect(designerRouter.currentRoute.value.path).toBe('/403')

    await designerRouter.push('/alerts')
    expect(designerRouter.currentRoute.value.name).toBe('AlertCenter')

    await designerRouter.push('/h5/alert-supervise')
    expect(designerRouter.currentRoute.value.name).toBe('WecomAlertSuperviseH5')
  })
})
