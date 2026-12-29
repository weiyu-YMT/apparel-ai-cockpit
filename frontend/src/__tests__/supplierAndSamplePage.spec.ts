import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as samplesApi from '@/api/samples'
import type {
  SampleGarmentDetail,
  SampleGarmentItem,
  SampleLoanAndPatrolResponse,
} from '@/api/samples'
import * as suppliersApi from '@/api/suppliers'
import type {
  SupplierProfileItem,
  SupplierSaveAndPatrolResponse,
} from '@/api/suppliers'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import { parseScannedSampleCode } from '@/utils/wecomSdk'
import SampleGarmentView from '@/views/SampleGarmentView.vue'
import SupplierProfileView from '@/views/SupplierProfileView.vue'
import WecomSampleScanH5View from '@/views/WecomSampleScanH5View.vue'

function makeSupplierItem(overrides: Partial<SupplierProfileItem> = {}): SupplierProfileItem {
  return {
    id: 1,
    supplier_code: 'SUP-NEW-05',
    supplier_name: '杭州星辰针织厂',
    supplier_type: 'NEW',
    credit_code: '91330100MA27Y89K3X',
    license_url: ['https://oss.local/biz-assets/lic-05.pdf'],
    license_expire_date: '2025-11-01',
    license_expired: true,
    main_category: '女装针织',
    weekly_capacity_qty: 1200,
    standard_lead_days: 10,
    settlement_terms_json: { cycle: '月结30天', deposit_pct: 30 },
    qc_contact_info: '陈质检 138****0001',
    completeness_rate: 71,
    missing_fields: ['营业执照已过期(2025-11-01)', '结算方式与条款(settlement_terms_json)'],
    status: 'INCOMPLETE_WARNING',
    profile_status: 'INCOMPLETE_WARNING',
    version: 2,
    created_at: '2026-12-20T10:00:00+08:00',
    updated_at: '2026-12-25T10:00:00+08:00',
    ...overrides,
  }
}

function makeSampleItem(overrides: Partial<SampleGarmentItem> = {}): SampleGarmentItem {
  return {
    id: 10,
    sample_code: 'SMP-202612-0088-1',
    spu_id: 1,
    spu_code: 'SPU-2026AW-088',
    temp_style_name: '双面呢羊毛大衣 燕麦色 M',
    supplier_id: 1,
    storage_zone: 'A区-常规样衣架',
    status: 'IN_LIBRARY',
    sample_status: 'IN_LIBRARY',
    current_holder_id: null,
    current_holder_name: '',
    expected_return_at: null,
    is_overdue: false,
    abnormal_detected_at: null,
    abnormal_follow_note: null,
    escalated_to_head: false,
    qr_label_payload: 'apparel-cockpit://sample/SMP-202612-0088-1?zone=A区-常规样衣架',
    version: 1,
    created_at: '2026-12-24T09:00:00+08:00',
    updated_at: '2026-12-25T09:00:00+08:00',
    ...overrides,
  }
}

function makeSampleDetail(overrides: Partial<SampleGarmentDetail> = {}): SampleGarmentDetail {
  return {
    ...makeSampleItem(),
    loan_logs: [
      {
        id: 1001,
        sample_id: 10,
        action_type: 'INBOUND',
        borrower_user_id: 5,
        borrower_name: '商品专员小王',
        loan_purpose: 'INBOUND',
        from_status: 'IN_LIBRARY',
        to_status: 'IN_LIBRARY',
        condition_remark: '到样核验完好入库',
        created_at: '2026-12-24T09:00:00+08:00',
      },
    ],
    ...overrides,
  }
}

describe('DEV-011 PAGE-006 供应商档案、PAGE-007 样衣台账与企微 H5 扫码借还', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    delete window.wx
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    delete window.wx
    document.body.innerHTML = ''
  })

  it('parseScannedSampleCode 兼容后端 URI、JSON、企微条码前缀与纯样衣编码', () => {
    expect(
      parseScannedSampleCode('apparel-cockpit://sample/SMP-202612-0088-1?zone=A%E5%8C%BA'),
    ).toBe('SMP-202612-0088-1')
    expect(parseScannedSampleCode('{"sample_code":"smp-202612-0099-2"}')).toBe('SMP-202612-0099-2')
    expect(parseScannedSampleCode('CODE_128,SMP-202612-0100-3')).toBe('SMP-202612-0100-3')
    expect(parseScannedSampleCode('smp-202612-0101-4')).toBe('SMP-202612-0101-4')
  })

  it('SupplierProfileView 展示 7 项完整率环、缺项与过期标红；RULE-036 隐藏非授权角色结算条款且保存不覆写；WEEKLY_PATROL 展示 CHK-NEW1', async () => {
    const sampleSupplier = makeSupplierItem()
    vi.spyOn(suppliersApi, 'listSuppliers').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [sampleSupplier],
    })
    vi.spyOn(suppliersApi, 'getSupplierDetail').mockResolvedValue(sampleSupplier)

    const patrolResp: SupplierSaveAndPatrolResponse = {
      mode: 'WEEKLY_PATROL',
      supplier_id: null,
      supplier_code: null,
      completeness_rate: null,
      missing_fields: [],
      status: null,
      alert_ticket_no: null,
      version: null,
      profile: null,
      checked_count: 8,
      active_count: 7,
      warning_items: [
        {
          supplier_id: 1,
          supplier_code: 'SUP-NEW-05',
          supplier_name: '杭州星辰针织厂',
          completeness_rate: 71,
          missing_fields: ['营业执照已过期(2025-11-01)'],
          status: 'INCOMPLETE_WARNING',
          alert_ticket_no: 'TKT-CHKNEW1-20261225',
        },
      ],
      audit_log_id: 801,
    }

    const saveSpy = vi
      .spyOn(suppliersApi, 'saveOrPatrolSupplier')
      .mockResolvedValueOnce({
        mode: 'SAVE_ONE',
        supplier_id: 1,
        supplier_code: 'SUP-NEW-05',
        completeness_rate: 71,
        missing_fields: sampleSupplier.missing_fields,
        status: 'INCOMPLETE_WARNING',
        alert_ticket_no: null,
        version: 3,
        profile: { ...sampleSupplier, version: 3 },
        checked_count: 0,
        active_count: 0,
        warning_items: [],
        audit_log_id: 800,
      })
      .mockResolvedValueOnce(patrolResp)

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()

    // 场景 A: 商品专员 ROLE_PROD_SPEC (mask_cost_price=true)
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
      perm_codes: ['supplier:profile:read', 'supplier:profile:write'],
      mask_cost_price: true,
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

    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('SUP-NEW-05')
      expect(wrapper.html()).toContain('营业执照已过期')
    })

    // 7 项完整率进度环存在，且 RULE-036 结算条款表头与商业内容彻底从 DOM 移除
    expect(wrapper.find('[data-testid="completeness-ring-SUP-NEW-05"]').exists()).toBe(true)
    const maskedHeaders = wrapper.findAll('thead th').map((th) => th.text())
    expect(maskedHeaders).not.toContain('结算方式与条款')
    expect(wrapper.html()).not.toContain('月结30天')

    // 打开维护抽屉 -> 不渲染结算条款编辑器，且保存时请求体不含 settlement_terms_json
    await wrapper.vm.openEditDrawer(sampleSupplier)
    await nextTick()
    expect(document.body.querySelector('[data-testid="supplier-settlement-terms-section"]')).toBeNull()
    expect(
      document.body.querySelector('[data-testid="supplier-settlement-masked-notice"]'),
    ).not.toBeNull()

    await wrapper.vm.handleSaveSupplier()
    expect(saveSpy).toHaveBeenCalledTimes(1)
    expect(saveSpy.mock.calls[0]?.[0]).not.toHaveProperty('settlement_terms_json')

    // 执行周一巡检 -> 展示 CHK-NEW1 工单号
    await wrapper.vm.handleRunWeeklyPatrol()
    await nextTick()
    expect(wrapper.find('[data-testid="patrol-warning-SUP-NEW-05"]').text()).toContain(
      'TKT-CHKNEW1-20261225',
    )

    // 场景 B: 切换为采购专员 ROLE_PROC_SPEC (mask_cost_price=false) -> 结算条款列与输入框均可见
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
      perm_codes: ['supplier:profile:read', 'supplier:profile:write', 'proc:cost:view'],
      mask_cost_price: false,
    })
    await nextTick()
    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('结算方式与条款')
      expect(wrapper.html()).toContain('月结30天 · 定金 30%')
      expect(wrapper.html()).not.toContain('{"cycle"')
    })
    expect(wrapper.find('[data-testid="flow-po-sup-SUP-NEW-05"]').exists()).toBe(true)
    expect(
      document.body.querySelector('[data-testid="supplier-settlement-terms-section"]'),
    ).not.toBeNull()

    wrapper.unmount()
  })

  it('SampleGarmentView 覆盖 9 态筛选、PC 扫码枪回车解析 URI、只追加时间线、40905 抢借冲突提示与 DAILY_PATROL CHK-NEW2', async () => {
    const sampleInLib = makeSampleItem()
    const sampleDamaged = makeSampleItem({
      id: 11,
      sample_code: 'SMP-202612-0099-2',
      sample_status: 'DAMAGED',
      status: 'DAMAGED',
      escalated_to_head: true,
    })

    const listSpy = vi.spyOn(samplesApi, 'listSamples').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      stats: {
        total_count: 2,
        in_library_count: 1,
        borrowed_active_count: 0,
        overdue_count: 0,
        abnormal_count: 1,
      },
      records: [sampleInLib, sampleDamaged],
    })
    const detailSpy = vi
      .spyOn(samplesApi, 'getSampleDetail')
      .mockResolvedValue(makeSampleDetail())

    const conflict40905 = new ApiBizError({
      httpStatus: 409,
      code: BIZ_ERROR_CODES.SAMPLE_ALREADY_LOANED,
      message: '该样衣已被 拍摄师A 借出(PENDING_SHOOTING)，禁止重复借出',
      traceId: 'tr-40905',
      data: {
        sample_code: 'SMP-202612-0088-1',
        current_status: 'PENDING_SHOOTING',
        current_holder_id: 102,
        current_holder_name: '拍摄师A',
        expected_return_at: '2026-12-28T14:00:00+08:00',
      },
    })

    const patrolResp: SampleLoanAndPatrolResponse = {
      action: 'DAILY_PATROL',
      sample_code: null,
      prev_status: null,
      current_status: null,
      current_holder_id: null,
      current_holder_name: null,
      expected_return_at: null,
      loan_log_id: null,
      new_version: null,
      version: null,
      reminded_sample_codes: ['SMP-202612-0088-1'],
      escalated_sample_codes: ['SMP-202612-0099-2'],
      escalated_tickets: ['TKT-CHKNEW2-20261225'],
      audit_log_id: 920,
    }

    vi.spyOn(samplesApi, 'loanOrPatrolSample')
      .mockRejectedValueOnce(conflict40905)
      .mockResolvedValueOnce(patrolResp)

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
      perm_codes: ['product:sample:read', 'product:sample:write'],
      mask_cost_price: true,
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/samples')
    await router.isReady()

    const wrapper = mount(SampleGarmentView, {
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

    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('SMP-202612-0088-1')
    })

    // 1. 验证 5 核心分段（全部 | 在库 | 已借出 | 逾期 | 异常）全宽布局（无 app_rw_user 常驻侧栏）及筛选气泡内 9 态胶囊
    expect(wrapper.find('[data-testid="sample-seg-all"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-seg-in-library"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-seg-borrowed"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-seg-overdue"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-seg-abnormal"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="sample-aside-timeline"]').exists()).toBe(false)
    expect(wrapper.html()).not.toContain('app_rw_user')
    expect(wrapper.find('[data-testid="preview-history-SMP-202612-0088-1"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="flow-to-visual-SMP-202612-0088-1"]').exists()).toBe(true)

    for (const status of [
      'IN_LIBRARY',
      'PENDING_CONFIRM',
      'PENDING_SHOOTING',
      'BORROWED_LIVE',
      'PENDING_RETURN',
      'RETURNED_SUPPLIER',
      'MISSING_NOT_FOUND',
      'DAMAGED',
      'LOST',
    ]) {
      expect(wrapper.find(`[data-testid="status-pill-${status}"]`).exists()).toBe(true)
    }

    await wrapper.find('[data-testid="status-pill-DAMAGED"]').trigger('click')
    expect(listSpy).toHaveBeenLastCalledWith(
      expect.objectContaining({ sample_status: 'DAMAGED' }),
    )

    // 2. 模拟 PC USB 扫码枪扫入后端 URI 并按 Enter -> 自动解析 sample_code 拉开借还抽屉与只追加时间线
    const scanInput = wrapper.find('[data-testid="pc-scanner-input"]')
    await scanInput.setValue('apparel-cockpit://sample/SMP-202612-0088-1?zone=A区-常规样衣架')
    await scanInput.trigger('keyup.enter')

    await vi.waitFor(() => {
      expect(detailSpy).toHaveBeenCalledWith('SMP-202612-0088-1')
      expect(document.body.querySelector('[data-testid="sample-loan-timeline"]')).not.toBeNull()
    })
    expect(document.body.textContent).toContain('到样核验完好入库')

    // 3. 并发抢借遇到 40905 -> 展示含持有人「拍摄师A」的显眼冲突警告
    await wrapper.vm.handleLoanAction('BORROW')
    await nextTick()
    const conflictAlert = document.body.querySelector(
      '[data-testid="sample-borrow-conflict-alert"]',
    )
    expect(conflictAlert).not.toBeNull()
    expect(conflictAlert?.textContent).toContain('拍摄师A')
    expect(conflictAlert?.textContent).toContain('12-28 14:00')

    // 4. 触发 DAILY_PATROL -> 展示 CHK-NEW2 升级工单标签
    await wrapper.vm.handleRunDailyPatrol()
    await nextTick()
    expect(wrapper.find('[data-testid="patrol-chk-new2-TKT-CHKNEW2-20261225"]').exists()).toBe(
      true,
    )

    wrapper.unmount()
  })

  it('WecomSampleScanH5View 调用 wx.scanQRCode 一键借出/归还，且在无 wx 环境支持手动兜底与 40905 冲突告警', async () => {
    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()
    authStore.setToken('designer-jwt')
    authStore.setUser({
      user_id: 30,
      username: 'designer_a',
      name: '拍摄师A',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_DESIGNER'],
      managed_channels: [],
      perm_codes: ['product:sample:read'],
      mask_cost_price: true,
    })

    // 注入模拟企微 JSSDK window.wx.scanQRCode
    const wxScanSpy = vi.fn((opts: { success?: (res: { resultStr: string }) => void }) => {
      opts.success?.({
        resultStr: 'apparel-cockpit://sample/SMP-202612-0088-1?zone=A区',
      })
    })
    window.wx = { scanQRCode: wxScanSpy }

    vi.spyOn(samplesApi, 'getSampleDetail').mockResolvedValue(makeSampleDetail())
    const loanSpy = vi
      .spyOn(samplesApi, 'loanOrPatrolSample')
      .mockResolvedValueOnce({
        action: 'BORROW',
        sample_code: 'SMP-202612-0088-1',
        prev_status: 'IN_LIBRARY',
        current_status: 'PENDING_SHOOTING',
        current_holder_id: 30,
        current_holder_name: '拍摄师A',
        expected_return_at: '2026-12-28T14:00:00+08:00',
        loan_log_id: 2001,
        new_version: 2,
        version: 2,
        reminded_sample_codes: [],
        escalated_sample_codes: [],
        escalated_tickets: [],
        audit_log_id: 950,
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 409,
          code: BIZ_ERROR_CODES.SAMPLE_ALREADY_LOANED,
          message: '该样衣已被 直播运营B 借出(BORROWED_LIVE)',
          traceId: 'tr-h5-40905',
          data: {
            sample_code: 'SMP-202612-0088-1',
            current_status: 'BORROWED_LIVE',
            current_holder_id: 31,
            current_holder_name: '直播运营B',
            expected_return_at: '2026-12-27T18:00:00+08:00',
          },
        }),
      )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/h5/sample-scan')
    await router.isReady()

    const wrapper = mount(WecomSampleScanH5View, {
      global: {
        plugins: [activePinia, router, ElementPlus],
      },
    })

    // 1. 点击企微扫一扫 -> 解析 URI 并加载样衣卡
    await wrapper.find('[data-testid="wecom-scan-btn"]').trigger('click')
    await vi.waitFor(() => {
      expect(wxScanSpy).toHaveBeenCalledTimes(1)
      expect(wrapper.find('[data-testid="h5-sample-card"]').exists()).toBe(true)
    })

    // 2. 一键借出成功 -> 显示防篡改流水号 #2001
    await wrapper.find('[data-testid="h5-borrow-btn"]').trigger('click')
    await vi.waitFor(() => {
      expect(loanSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          action: 'BORROW',
          sample_code: 'SMP-202612-0088-1',
        }),
      )
      expect(wrapper.find('[data-testid="h5-action-success"]').text()).toContain('#2001')
    })

    // 3. 再次抢借触发 40905 -> 展示含「直播运营B」的红色拦截横幅
    await wrapper.find('[data-testid="h5-borrow-btn"]').trigger('click')
    await vi.waitFor(() => {
      const conflictBanner = wrapper.find('[data-testid="h5-borrow-conflict-alert"]')
      expect(conflictBanner.exists()).toBe(true)
      expect(conflictBanner.text()).toContain('直播运营B')
    })

    // 4. 移除 window.wx 验证非企微环境兜底提示
    delete window.wx
    await wrapper.vm.handleWecomScan()
    await nextTick()
    expect(wrapper.find('[data-testid="h5-error-alert"]').text()).toContain('手动/扫码枪')
  })

  it('路由守卫严格保护 /suppliers、/samples 与 /h5/sample-scan 权限码', async () => {
    const authStore = useAuthStore()
    authStore.setToken('cs-jwt')
    authStore.setUser({
      user_id: 50,
      username: 'cs_only',
      name: '客服专员',
      dept_code: 'CS',
      dept_name: '客服组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_CS_SPEC'],
      managed_channels: [],
      perm_codes: ['cs:assistant:use'],
      mask_cost_price: true,
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/suppliers')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('Forbidden')

    await router.push('/samples')
    expect(router.currentRoute.value.name).toBe('Forbidden')

    await router.push('/h5/sample-scan')
    expect(router.currentRoute.value.name).toBe('Forbidden')

    // 授予商品专员权限 -> 全部放行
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
      perm_codes: ['supplier:profile:read', 'product:sample:read'],
      mask_cost_price: true,
    })

    await router.push('/suppliers')
    expect(router.currentRoute.value.name).toBe('SupplierProfiles')
    await router.push('/samples')
    expect(router.currentRoute.value.name).toBe('SampleGarments')
    await router.push('/h5/sample-scan')
    expect(router.currentRoute.value.name).toBe('WecomSampleScanH5')
  })
})
