import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as suppliersApi from '@/api/suppliers'
import type {
  SupplierIncidentItem,
  SupplierIncidentWorkflowResponse,
  SupplierProfileItem,
} from '@/api/suppliers'
import SupplierIncidentPanel from '@/components/SupplierIncidentPanel.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import SupplierProfileView from '@/views/SupplierProfileView.vue'

function makeSupplier(overrides: Partial<SupplierProfileItem> = {}): SupplierProfileItem {
  return {
    id: 10,
    supplier_code: 'SUP-HZ-010',
    supplier_name: '杭州云端服饰厂',
    supplier_type: 'EXISTING',
    credit_code: '91330100MA27Y89K9Z',
    license_url: ['https://oss.local/biz-assets/lic-10.pdf'],
    license_expire_date: '2028-12-31',
    license_expired: false,
    main_category: '女装大衣',
    weekly_capacity_qty: 2000,
    standard_lead_days: 7,
    settlement_terms_json: { cycle: '月结30天', deposit_pct: 30 },
    qc_contact_info: '李质检',
    completeness_rate: 100,
    missing_fields: [],
    status: 'ACTIVE',
    profile_status: 'ACTIVE',
    version: 1,
    created_at: '2026-12-01T10:00:00+08:00',
    updated_at: '2026-12-25T10:00:00+08:00',
    ...overrides,
  }
}

function makeIncident(overrides: Partial<SupplierIncidentItem> = {}): SupplierIncidentItem {
  return {
    id: 101,
    incident_no: 'INC-20261225-001',
    supplier_id: 10,
    supplier_code: 'SUP-HZ-010',
    supplier_name: '杭州云端服饰厂',
    supplier_profile_status: 'ACTIVE',
    related_spu_code: 'SPU-2026AW-088',
    related_po_no: 'PO-20261225-001',
    incident_type: 'QUALITY_DEFECT',
    incident_type_label: '质量问题',
    incident_desc: '抽检发现色差与开线超标，拟下调供货单价并扣款',
    rectify_result: null,
    major_change_type: 'PRICE_CHANGE',
    major_change_label: '供货单价变更',
    is_major_change: true,
    target_profile_status: null,
    deduction_amount: '1500.00',
    current_unit_cost_price: '320.00',
    proposed_unit_cost_price: '305.00',
    proposed_settlement_terms: { cycle: '月结45天', deposit_pct: 20 },
    change_payload_json: {
      proposed_unit_cost_price: '305.00',
      deduction_amount: '1500.00',
    },
    dept_head_approver_id: null,
    dept_head_approver_name: null,
    dept_head_approved_at: null,
    gm_approver_id: null,
    gm_approver_name: null,
    gm_approved_at: null,
    incident_status: 'PENDING_DEPT_HEAD',
    approval_stage: 'PENDING_DEPT_HEAD',
    is_overdue_48h: false,
    elapsed_hours: '2.50',
    created_by: 20,
    created_by_name: '采购专员',
    version: 1,
    created_at: '2026-12-25T09:00:00+08:00',
    updated_at: '2026-12-25T09:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-025 PAGE-006 Tab 2 供应商 7 类履约异常与 5 大重大事项串行双签 (API-014 / TC-016)', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'info').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('TC-016 串行双签 E2E：采购提报 PRICE_CHANGE -> 商品主管初审进入 PENDING_GM(主档锁定不刷新) -> 总经理终审生效并刷新 Tab 1 主档', async () => {
    const sup = makeSupplier()
    const pendingDept = makeIncident({ incident_status: 'PENDING_DEPT_HEAD', version: 1 })
    const pendingGm = makeIncident({
      incident_status: 'PENDING_GM',
      approval_stage: 'PENDING_GM',
      dept_head_approver_id: 21,
      dept_head_approver_name: '商品主管',
      dept_head_approved_at: '2026-12-25T10:30:00+08:00',
      version: 2,
    })
    const closedExecuted = makeIncident({
      incident_status: 'CLOSED_EXECUTED',
      approval_stage: 'DUAL_APPROVED_EXECUTED',
      dept_head_approver_id: 21,
      dept_head_approver_name: '商品主管',
      dept_head_approved_at: '2026-12-25T10:30:00+08:00',
      gm_approver_id: 1,
      gm_approver_name: '总经理',
      gm_approved_at: '2026-12-25T11:00:00+08:00',
      version: 3,
    })

    const listSuppliersSpy = vi.spyOn(suppliersApi, 'listSuppliers').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [sup],
    })

    let currentRow = pendingDept
    vi.spyOn(suppliersApi, 'listSupplierIncidents').mockImplementation(async () => ({
      total: 1,
      page: 1,
      page_size: 20,
      records: [currentRow],
    }))
    vi.spyOn(suppliersApi, 'getSupplierIncidentDetail').mockImplementation(async () => currentRow)

    const workflowSpy = vi.spyOn(suppliersApi, 'runSupplierIncidentWorkflow').mockResolvedValue({
      api_id: 'API-014',
      action: 'CREATE',
      incident_id: 101,
      incident_no: 'INC-20261225-001',
      status: 'PENDING_DEPT_HEAD',
      approval_stage: 'PENDING_DEPT_HEAD',
      supplier_updated: false,
      ticket_no: null,
      ticket_nos: [],
      overdue_incident_nos: [],
      checked_count: 0,
      incident: pendingDept,
      version: 1,
      audit_log_id: 901,
      operated_at: '2026-12-25T09:00:00+08:00',
    })

    const approveSpy = vi
      .spyOn(suppliersApi, 'approveSupplierIncident')
      .mockImplementationOnce(async () => {
        currentRow = pendingGm
        return {
          api_id: 'API-014',
          action: 'DEPT_HEAD_APPROVE',
          incident_id: 101,
          incident_no: 'INC-20261225-001',
          status: 'PENDING_GM',
          approval_stage: 'PENDING_GM',
          supplier_updated: false,
          ticket_no: null,
          ticket_nos: [],
          overdue_incident_nos: [],
          checked_count: 0,
          incident: pendingGm,
          version: 2,
          audit_log_id: 902,
          operated_at: '2026-12-25T10:30:00+08:00',
        }
      })
      .mockImplementationOnce(async () => {
        currentRow = closedExecuted
        return {
          api_id: 'API-014',
          action: 'GM_APPROVE',
          incident_id: 101,
          incident_no: 'INC-20261225-001',
          status: 'CLOSED_EXECUTED',
          approval_stage: 'DUAL_APPROVED_EXECUTED',
          supplier_updated: true,
          ticket_no: null,
          ticket_nos: [],
          overdue_incident_nos: [],
          checked_count: 0,
          incident: closedExecuted,
          version: 3,
          audit_log_id: 903,
          operated_at: '2026-12-25T11:00:00+08:00',
        }
      })

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    authStore.setToken('proc-jwt')
    authStore.setUser({
      user_id: 20,
      username: 'proc_spec',
      name: '采购专员',
      dept_code: 'PROC',
      dept_name: '采购组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_PROC_SPEC'],
      managed_channels: [],
      perm_codes: ['supplier:profile:read', 'supplier:incident:create', 'proc:cost:view'],
      mask_cost_price: false,
    })

    const wrapper = mount(SupplierProfileView, {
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

    try {
      await vi.waitFor(() => {
        expect(listSuppliersSpy).toHaveBeenCalledTimes(1)
      })

      // 切换至 Tab 2: 7类履约异常与5大重大事项双签
      wrapper.vm.activeTab = 'incidents'
      await nextTick()
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="supplier-incident-panel"]').exists()).toBe(true)
        expect(wrapper.html()).toContain('INC-20261225-001')
      })

      // 1. 采购专员打开提报抽屉并提交 PRICE_CHANGE + 扣款
      const incidentPanel = wrapper.findComponent(SupplierIncidentPanel)
      await wrapper.find('[data-testid="open-create-incident-btn"]').trigger('click')
      await nextTick()

      incidentPanel.vm.createForm.major_change_type = 'PRICE_CHANGE'
      await nextTick()
      expect(document.body.querySelector('[data-testid="major-lock-notice"]')).not.toBeNull()

      const deductionInput = document.body.querySelector(
        'input[data-testid="create-deduction-input"]',
      ) as HTMLInputElement | null
      const priceInput = document.body.querySelector(
        'input[data-testid="create-proposed-price-input"]',
      ) as HTMLInputElement | null
      const descInput = document.body.querySelector(
        'textarea[data-testid="create-incident-desc-input"]',
      ) as HTMLTextAreaElement | null
      expect(deductionInput).not.toBeNull()
      expect(priceInput).not.toBeNull()
      expect(descInput).not.toBeNull()

      incidentPanel.vm.createForm.deduction_amount = '1500.00'
      incidentPanel.vm.createForm.proposed_unit_cost_price = '305.00'
      incidentPanel.vm.createForm.incident_desc = '抽检发现色差与开线超标，拟下调供货单价并扣款'
      await nextTick()

      const submitBtn = document.body.querySelector(
        '[data-testid="submit-create-incident-btn"]',
      ) as HTMLButtonElement | null
      expect(submitBtn).not.toBeNull()
      submitBtn?.click()

      await vi.waitFor(() => {
        expect(workflowSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            action: 'CREATE',
            major_change_type: 'PRICE_CHANGE',
            deduction_amount: '1500.00',
            proposed_unit_cost_price: '305.00',
          }),
        )
      })

      // 2. 切换为商品主管 (ROLE_DEPT_HEAD, user_id=21 非本人) -> 第 1 棒初审通过进入 PENDING_GM
      authStore.setUser({
        user_id: 21,
        username: 'prod_head',
        name: '商品主管',
        dept_code: 'PROD',
        dept_name: '商品组',
        tier_level: 'MGMT',
        available_tiers: ['MGMT'],
        roles: ['ROLE_DEPT_HEAD'],
        managed_channels: [],
        perm_codes: [
          'supplier:profile:read',
          'supplier:incident:create',
          'supplier:incident:dept_approve',
          'proc:cost:view',
        ],
        mask_cost_price: false,
      })
      await nextTick()

      await wrapper.find('[data-testid="open-incident-workflow-INC-20261225-001"]').trigger('click')
      await nextTick()

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="dept-head-approve-btn"]')).not.toBeNull()
      })

      incidentPanel.vm.workflowForm.approval_comment = '主管复核质检报告属实，同意提交总经理终审'
      ;(
        document.body.querySelector('[data-testid="dept-head-approve-btn"]') as HTMLButtonElement
      ).click()

      await vi.waitFor(() => {
        expect(approveSpy).toHaveBeenCalledTimes(1)
        expect(document.body.querySelector('[data-testid="master-locked-callout"]')).not.toBeNull()
      })
      expect(approveSpy.mock.calls[0]?.[0]).toBe(101)
      expect(approveSpy.mock.calls[0]?.[1]).toEqual({
        action: 'DEPT_HEAD_APPROVE',
        approval_comment: '主管复核质检报告属实，同意提交总经理终审',
        version: 1,
      })
      // 主管初审后主档严格保持锁定：step-dept-head 完成、step-gm-final 未完成、不触发 Tab 1 刷新、无总经理按钮
      expect(
        document.body
          .querySelector('[data-testid="step-dept-head"]')
          ?.classList.contains('is-done'),
      ).toBe(true)
      expect(
        document.body
          .querySelector('[data-testid="step-gm-final"]')
          ?.classList.contains('is-done'),
      ).toBe(false)
      expect(document.body.querySelector('[data-testid="gm-final-approve-btn"]')).toBeNull()
      expect(document.body.querySelector('[data-testid="gm-only-final-hint"]')).not.toBeNull()
      expect(document.body.querySelector('[data-testid="drawer-flow-po"]')).not.toBeNull()
      expect(listSuppliersSpy).toHaveBeenCalledTimes(1)

      // 3. 切换为总经理 (ROLE_GM, user_id=1) -> 第 2 棒终审签批生效，刷新 Tab 1 供应商主档
      authStore.setUser({
        user_id: 1,
        username: 'gm_boss',
        name: '总经理',
        dept_code: 'GM',
        dept_name: '总经办',
        tier_level: 'GM',
        available_tiers: ['GM'],
        roles: ['ROLE_GM'],
        managed_channels: [],
        perm_codes: [
          'supplier:profile:read',
          'supplier:incident:create',
          'supplier:incident:gm_approve',
          'proc:cost:view',
        ],
        mask_cost_price: false,
      })
      await nextTick()

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="gm-final-approve-btn"]')).not.toBeNull()
      })
      incidentPanel.vm.workflowForm.approval_comment = '终审同意降价并扣款生效'
      ;(
        document.body.querySelector('[data-testid="gm-final-approve-btn"]') as HTMLButtonElement
      ).click()

      await vi.waitFor(() => {
        expect(approveSpy).toHaveBeenCalledTimes(2)
        expect(
          document.body
            .querySelector('[data-testid="step-gm-final"]')
            ?.classList.contains('is-done'),
        ).toBe(true)
        // supplier_updated=true 触发父级重新拉取供应商主档
        expect(listSuppliersSpy).toHaveBeenCalledTimes(2)
      })
      expect(approveSpy.mock.calls[1]?.[1]).toEqual({
        action: 'GM_APPROVE',
        approval_comment: '终审同意降价并扣款生效',
        version: 2,
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('40302 / 40303 / 40304 拦截提示、防自审禁用、40901 冲突恢复回调与 48h OVERDUE_PATROL CHK-NEW1 巡检', async () => {
    const overdueRow = makeIncident({
      id: 202,
      incident_no: 'INC-20261223-009',
      incident_status: 'PENDING_DEPT_HEAD',
      created_by: 21,
      is_overdue_48h: true,
      elapsed_hours: '52.40',
      version: 4,
    })

    vi.spyOn(suppliersApi, 'listSupplierIncidents').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [overdueRow],
    })
    vi.spyOn(suppliersApi, 'getSupplierIncidentDetail').mockResolvedValue(overdueRow)

    const patrolResp: SupplierIncidentWorkflowResponse = {
      api_id: 'API-014',
      action: 'OVERDUE_PATROL',
      incident_id: null,
      incident_no: null,
      status: null,
      approval_stage: null,
      supplier_updated: false,
      ticket_no: 'TKT-CHKNEW1-INC-009',
      ticket_nos: ['TKT-CHKNEW1-INC-009'],
      overdue_incident_nos: ['INC-20261223-009'],
      checked_count: 3,
      incident: null,
      version: null,
      audit_log_id: 950,
      operated_at: '2026-12-25T12:00:00+08:00',
    }
    const workflowSpy = vi
      .spyOn(suppliersApi, 'runSupplierIncidentWorkflow')
      .mockResolvedValue(patrolResp)

    const approveSpy = vi
      .spyOn(suppliersApi, 'approveSupplierIncident')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.ONLY_GM_CAN_LOCK_ROI,
          message: '重大事项第2棒终审仅限总经理(ROLE_GM)执行',
          traceId: 'tr-40302',
        }),
      )
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN,
          message: '提报发起人禁止本人自审签批',
          traceId: 'tr-40303',
        }),
      )
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.DUAL_SIGN_REQUIRED,
          message: '未完成商品主管初审前禁止跳过直签终审',
          traceId: 'tr-40304',
        }),
      )
      .mockImplementationOnce(async (_id, _payload, opts) => {
        const resolvedResp: SupplierIncidentWorkflowResponse = {
          api_id: 'API-014',
          action: 'GM_APPROVE',
          incident_id: 202,
          incident_no: 'INC-20261223-009',
          status: 'CLOSED_EXECUTED',
          approval_stage: 'DUAL_APPROVED_EXECUTED',
          supplier_updated: true,
          ticket_no: null,
          ticket_nos: [],
          overdue_incident_nos: [],
          checked_count: 0,
          incident: { ...overdueRow, incident_status: 'CLOSED_EXECUTED', version: 5 },
          version: 5,
          audit_log_id: 951,
          operated_at: '2026-12-25T12:10:00+08:00',
        }
        // 模拟 40901 冲突恢复后 axios 拦截器调用 onConflictResolved 回调
        await opts?.onConflictResolved?.(resolvedResp)
        return resolvedResp
      })

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    // 故意使用与 created_by 相同的 user_id=21 验证防自审禁用与提示横幅
    authStore.setToken('head-self-jwt')
    authStore.setUser({
      user_id: 21,
      username: 'prod_head',
      name: '商品主管',
      dept_code: 'PROD',
      dept_name: '商品组',
      tier_level: 'MGMT',
      available_tiers: ['MGMT'],
      roles: ['ROLE_DEPT_HEAD'],
      managed_channels: [],
      perm_codes: ['supplier:incident:create', 'supplier:incident:dept_approve', 'proc:cost:view'],
      mask_cost_price: false,
    })

    const onSupplierUpdated = vi.fn()
    const wrapper = mount(SupplierIncidentPanel, {
      attachTo: document.body,
      props: {
        suppliers: [makeSupplier()],
        onSupplierUpdated,
      },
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

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="overdue-48h-INC-20261223-009"]').exists()).toBe(true)
      })

      // 1. 48h 超期巡检按钮 (CHK-NEW1)
      await wrapper.find('[data-testid="run-overdue-patrol-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(workflowSpy).toHaveBeenCalledWith({ action: 'OVERDUE_PATROL' })
        expect(wrapper.find('[data-testid="overdue-patrol-notice"]').text()).toContain(
          'TKT-CHKNEW1-INC-009',
        )
      })

      // 2. 打开抽屉 -> 发起人本人命中防自审横幅与按钮禁用
      await wrapper.find('[data-testid="open-incident-workflow-INC-20261223-009"]').trigger('click')
      await nextTick()
      await vi.waitFor(() => {
        expect(
          document.body.querySelector('[data-testid="incident-self-review-banner"]'),
        ).not.toBeNull()
      })
      const deptBtn = document.body.querySelector(
        '[data-testid="dept-head-approve-btn"]',
      ) as HTMLButtonElement | null
      expect(deptBtn?.disabled).toBe(true)

      // 3. 依次验证后端 40302 / 40303 / 40304 精准错误横幅
      await wrapper.vm.handleApprovalAction('GM_APPROVE')
      await nextTick()
      expect(document.body.querySelector('[data-testid="incident-40302-banner"]')?.textContent).toContain(
        '40302',
      )

      await wrapper.vm.handleApprovalAction('DEPT_HEAD_APPROVE')
      await nextTick()
      expect(document.body.querySelector('[data-testid="incident-40303-banner"]')?.textContent).toContain(
        '40303',
      )

      await wrapper.vm.handleApprovalAction('GM_APPROVE')
      await nextTick()
      expect(document.body.querySelector('[data-testid="incident-40304-banner"]')?.textContent).toContain(
        '40304',
      )

      // 4. 40901 合并重试后触发 onConflictResolved 并通知父组件刷新主档
      await wrapper.vm.handleApprovalAction('GM_APPROVE')
      await nextTick()
      expect(approveSpy).toHaveBeenCalledTimes(4)
      expect(wrapper.vm.activeIncident?.version).toBe(5)
      expect(onSupplierUpdated).toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })

  it('RULE-036 物理零成本泄漏：ROLE_WAREHOUSE_QC 进入 /suppliers 默认落位 Tab 2 且 DOM 绝对不含扣款/单价/结算条款；路由守卫拦 ROLE_DESIGNER', async () => {
    const listSuppliersSpy = vi.spyOn(suppliersApi, 'listSuppliers').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    // 故意在 mock 行中携带敏感字段以验证前端 SmartBizTable 与抽屉双保险零泄漏
    const rowWithCost = makeIncident({
      incident_no: 'INC-20261225-077',
      deduction_amount: '1500.00',
      current_unit_cost_price: '320.00',
      proposed_unit_cost_price: '305.00',
      proposed_settlement_terms: { cycle: '月结45天', deposit_pct: 20 },
    })
    vi.spyOn(suppliersApi, 'listSupplierIncidents').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [rowWithCost],
    })
    vi.spyOn(suppliersApi, 'getSupplierIncidentDetail').mockResolvedValue(rowWithCost)

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    authStore.setToken('qc-jwt')
    authStore.setUser({
      user_id: 35,
      username: 'wh_qc',
      name: '仓库质检专员',
      dept_code: 'WAREHOUSE',
      dept_name: '仓库组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_WAREHOUSE_QC'],
      managed_channels: [],
      perm_codes: ['supplier:incident:create'],
      mask_cost_price: true,
    })

    // 1. 路由守卫校验：ROLE_WAREHOUSE_QC 可访问 /suppliers；ROLE_DESIGNER 被拦截至 /403
    const router = createAppRouter(createMemoryHistory())
    await router.push('/suppliers')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/suppliers')

    const wrapper = mount(SupplierProfileView, {
      attachTo: document.body,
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

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="supplier-incident-panel"]').exists()).toBe(true)
        expect(wrapper.html()).toContain('INC-20261225-077')
      })

      // 无 supplier:profile:read 时默认进入 incidents Tab 且绝不发 GET /v1/suppliers
      expect(wrapper.vm.activeTab).toBe('incidents')
      expect(listSuppliersSpy).not.toHaveBeenCalled()

      // RULE-036：表格表头与单元格绝对不含任何扣款/单价/条款字段
      const headers = wrapper.findAll('thead th').map((th) => th.text())
      expect(headers).not.toContain('违约扣款')
      expect(headers).not.toContain('拟调采购单价')
      expect(wrapper.html()).not.toContain('1500.00')
      expect(wrapper.html()).not.toContain('305.00')
      expect(wrapper.html()).not.toContain('月结45天')

      // 打开提报抽屉选择 PRICE_CHANGE / TERMS_CHANGE -> 扣款/单价/条款输入框全部不渲染
      const incidentPanel = wrapper.findComponent(SupplierIncidentPanel)
      incidentPanel.vm.openCreateDrawer(null)
      incidentPanel.vm.createForm.major_change_type = 'PRICE_CHANGE'
      await nextTick()
      expect(document.body.querySelector('[data-testid="create-deduction-input"]')).toBeNull()
      expect(document.body.querySelector('[data-testid="create-proposed-price-input"]')).toBeNull()
      incidentPanel.vm.createForm.major_change_type = 'TERMS_CHANGE'
      await nextTick()
      expect(document.body.querySelector('[data-testid="create-proposed-terms-input"]')).toBeNull()

      // 打开详情抽屉 -> 同样绝对不泄漏 1500.00 / 305.00 / 320.00 / 月结45天
      await incidentPanel.vm.openWorkflowDrawer(rowWithCost)
      await nextTick()
      const drawerHtml =
        document.body.querySelector('[data-testid="incident-workflow-drawer"]')?.innerHTML ?? ''
      expect(drawerHtml).not.toContain('1500.00')
      expect(drawerHtml).not.toContain('305.00')
      expect(drawerHtml).not.toContain('320.00')
      expect(drawerHtml).not.toContain('月结45天')
    } finally {
      wrapper.unmount()
    }

    // 切换为 ROLE_DESIGNER (无 supplier:* 权限) -> 访问 /suppliers 必须被重定向至 /403
    authStore.setUser({
      user_id: 40,
      username: 'designer',
      name: '视觉设计师',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_DESIGNER'],
      managed_channels: [],
      perm_codes: ['visual:package:read'],
      mask_cost_price: true,
    })
    await router.push('/suppliers')
    expect(router.currentRoute.value.name).toBe('Forbidden')
  })
})
