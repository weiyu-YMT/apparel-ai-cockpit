import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as productsApi from '@/api/products'
import type {
  ComplianceValidateResponse,
  ErpSyncAndCheckResponse,
  ExcelRowError,
  SpuDetailItem,
  SpuSummaryItem,
} from '@/api/products'
import ComplianceOcrPanel from '@/components/ComplianceOcrPanel.vue'
import ErpSyncDrawer from '@/components/ErpSyncDrawer.vue'
import ExcelImportDrawer from '@/components/ExcelImportDrawer.vue'
import FabricCompositionEditor from '@/components/FabricCompositionEditor.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import ProductMasterView from '@/views/ProductMasterView.vue'
import type { FabricPartComposition } from '@/utils/apparelStandards'

function makeSampleSpuSummary(overrides: Partial<SpuSummaryItem> = {}): SpuSummaryItem {
  return {
    id: 1,
    spu_code: 'SPU-2026AW-088',
    spu_name: '双面呢羊毛大衣',
    standard_title: '2026秋冬绵羊毛桑蚕丝长款大衣',
    category_path: '女装/大衣',
    skin_contact_type: 'NON_DIRECT',
    origin_type: 'DOMESTIC',
    craft_complexity_tag: 'REGULAR',
    exec_standard: 'GB/T 2665-2017',
    safety_category: 'B',
    erp_spu_code: null,
    erp_sync_status: 'DIFF_ABNORMAL',
    promotion_paused: true,
    master_status: 'VALIDATED_ACTIVE',
    std_check_status: 'PASS',
    comp_check_status: 'PASS',
    sku_count: 2,
    unit_cost_price: '320.00',
    version: 2,
    created_at: '2026-12-25T10:00:00+08:00',
    updated_at: '2026-12-25T12:00:00+08:00',
    ...overrides,
  }
}

function makeSampleSpuDetail(): SpuDetailItem {
  return {
    id: 1,
    spu_code: 'SPU-2026AW-088',
    spu_name: '双面呢羊毛大衣',
    standard_title: '2026秋冬绵羊毛桑蚕丝长款大衣',
    category_path: '女装/大衣',
    skin_contact_type: 'NON_DIRECT',
    origin_type: 'DOMESTIC',
    craft_complexity_tag: 'REGULAR',
    exec_standard: 'GB/T 2665-2017',
    safety_category: 'B',
    qc_report_url: null,
    customs_decl_url: null,
    hangtag_img_url: 'https://oss.local/hangtag-088.jpg',
    fabric_composition_json: [
      {
        part: '面料',
        fibers: [
          { name: '绵羊毛', pct: '85.0' },
          { name: '桑蚕丝', pct: '15.0' },
        ],
      },
    ],
    size_table_json: { M: { bust: 100 } },
    care_and_selling_json: {},
    primary_supplier_id: 9,
    default_ship_window: '48H',
    erp_spu_code: null,
    erp_sync_status: 'DIFF_ABNORMAL',
    promotion_paused: true,
    master_status: 'VALIDATED_ACTIVE',
    std_check_status: 'PASS',
    comp_check_status: 'PASS',
    degraded_to_manual: false,
    skus: [
      {
        id: 11,
        spu_id: 1,
        spu_code: 'SPU-2026AW-088',
        skc_color_code: 'SPU-2026AW-088-C01',
        color_name: '燕麦色',
        size_code: 'M',
        sku_code: 'SKU-2026AW-088-C01-M',
        stock_stage_type: 'NEW_INBOUND',
        oversell_factor_k: '3.00',
        safety_stock_threshold: 15,
        is_clearance_no_replenish: false,
        tag_orig_price: '1699.00',
        daily_sell_price: '1099.00',
        promo_floor_price: '899.00',
        unit_cost_price: '320.00',
        welfare_registered: false,
        welfare_price: null,
        welfare_valid_until: null,
        price_freeze_flag: false,
        version: 1,
      },
    ],
    version: 2,
    created_at: '2026-12-25T10:00:00+08:00',
    updated_at: '2026-12-25T12:00:00+08:00',
  }
}

describe('DEV-009 PAGE-004 商品主数据与标准规范中心全套组件与页面验证', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('FabricCompositionEditor 精确十分之一百分数求和（99.0% 报错、33.3+33.3+33.4=100.0% 无浮点漂移通过）并提示非标准俗称一键替换', async () => {
    const initialParts: FabricPartComposition[] = [
      {
        part: '面料',
        fibers: [
          { name: '绵羊毛', pct: '85.0' },
          { name: '涤纶', pct: '14.0' },
        ],
      },
    ]

    const wrapper = mount(FabricCompositionEditor, {
      props: {
        modelValue: initialParts,
        'onUpdate:modelValue': (val: FabricPartComposition[]) => {
          void wrapper.setProps({ modelValue: val })
        },
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    // 85.0 + 14.0 = 99.0% -> 红灯报错
    expect(wrapper.vm.allPartsValid).toBe(false)
    const sumBadge = wrapper.find('[data-testid="part-sum-badge-0"]')
    expect(sumBadge.text()).toContain('99.0%')
    expect(sumBadge.text()).toContain('尚缺 1.0%')
    expect(sumBadge.classes()).toContain('is-err')

    // 俗称「涤纶」标黄预警，并支持一键替换为「聚酯纤维」
    const colloquialWarning = wrapper.find('[data-testid="colloquial-warning-0-1"]')
    expect(colloquialWarning.exists()).toBe(true)
    expect(colloquialWarning.text()).toContain('聚酯纤维')

    await wrapper.find('[data-testid="replace-colloquial-0-1"]').trigger('click')
    await nextTick()
    expect(wrapper.find('[data-testid="colloquial-warning-0-1"]').exists()).toBe(false)

    // 改为 33.3 + 33.3 + 33.4 = 100.0%（验证无 JS 浮点误差）
    await wrapper.setProps({
      modelValue: [
        {
          part: '面料',
          fibers: [
            { name: '绵羊毛', pct: '33.3' },
            { name: '桑蚕丝', pct: '33.3' },
            { name: '聚酯纤维', pct: '33.4' },
          ],
        },
      ],
    })
    await nextTick()

    expect(wrapper.vm.allPartsValid).toBe(true)
    expect(wrapper.find('[data-testid="part-sum-badge-0"]').text()).toContain('100.0%')
    expect(wrapper.find('[data-testid="part-sum-badge-0"]').classes()).toContain('is-ok')
  })

  it('ExcelImportDrawer 精确渲染 {row_index, column_name, raw_value, error_msg} 行级报错表并支持按列/关键词筛选与 CSV 导出', async () => {
    const sampleErrors: ExcelRowError[] = [
      {
        row_index: 14,
        column_name: '面料成分比例',
        raw_value: '95%',
        error_msg: '单部位百分比合计须等于100%',
      },
      {
        row_index: 22,
        column_name: 'SKU编码',
        raw_value: 'SKU-2026AW-088-C01-M',
        error_msg: '库中已存在重复 SKU 编码 (40902)',
      },
    ]

    const uploadHandler = vi.fn().mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.EXCEL_TEMPLATE_INVALID,
        message: 'Excel 模板数据校验未通过',
        traceId: 'tr-42202',
        data: { errors: sampleErrors },
      }),
    )

    const wrapper = mount(ExcelImportDrawer, {
      attachTo: document.body,
      props: {
        modelValue: true,
        uploadHandler,
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    // 通过组件暴露方法模拟文件导入 42202 后的错误表渲染与筛选
    wrapper.vm.setErrorsForTest(sampleErrors)
    await nextTick()

    const bodyText = document.body.textContent ?? ''
    expect(bodyText).toContain('第 14 行')
    expect(bodyText).toContain('面料成分比例')
    expect(bodyText).toContain('95%')
    expect(bodyText).toContain('单部位百分比合计须等于100%')
    expect(bodyText).toContain('第 22 行')
    expect(bodyText).toContain('SKU-2026AW-088-C01-M')

    // 按关键词筛选仅保留第 14 行
    const keywordInput = document.body.querySelector(
      '[data-testid="excel-error-keyword-filter"]',
    ) as HTMLInputElement
    keywordInput.value = '95%'
    keywordInput.dispatchEvent(new Event('input'))
    await nextTick()

    expect(wrapper.vm.filteredErrors).toHaveLength(1)
    expect(wrapper.vm.filteredErrors[0]?.row_index).toBe(14)

    // 校验 CSV 导出内容包含 UTF-8 BOM 及全部四列
    const csv = wrapper.vm.buildErrorCsvContent(sampleErrors)
    expect(csv.startsWith('\uFEFF')).toBe(true)
    expect(csv).toContain('面料成分比例')
    expect(csv).toContain('SKU-2026AW-088-C01-M')

    wrapper.unmount()
  })

  it('ComplianceOcrPanel 校验废止标准与贴身C类前置告警，支持 OCR 10秒降级人工核对清单、差异比对与一键采纳推荐标题', async () => {
    const degradedResp: ComplianceValidateResponse = {
      spu_code: 'SPU-2026AW-091',
      master_status: 'VALIDATED_ACTIVE',
      std_check_status: 'PASS',
      comp_check_status: 'PASS',
      degraded_to_manual: true,
      degraded_reason: 'PaddleOCR 服务响应超过 10 秒熔断',
      manual_checklist: [
        '已人工核对吊牌实拍图面料成分与系统录入完全一致',
        '已人工确认商品标题不含无依据材质词与极限词',
      ],
      ocr_diff_warnings: ['OCR 识别到绵羊毛85%，请人工二次核对里料标注'],
      forbidden_words_hit: ['全网第一', '山羊绒'],
      normalized_title_suggestion: '2026秋冬绵羊毛桑蚕丝双面呢大衣',
      downstream_recheck_triggered: true,
      affected_listing_count: 3,
      new_version: 3,
      version: 3,
      audit_log_id: 901,
    }

    const validateSpy = vi
      .spyOn(productsApi, 'complianceValidateSpu')
      .mockResolvedValueOnce(degradedResp)

    const appliedTitles: string[] = []
    const wrapper = mount(ComplianceOcrPanel, {
      props: {
        spuCode: 'SPU-2026AW-091',
        execStandard: 'GB/T 2664-2009', // 已废止旧国标
        safetyCategory: 'C', // 贴身服饰禁选 C 类
        skinContactType: 'DIRECT_SKIN',
        originType: 'IMPORTED', // 进口商品必须填报关单
        qcReportUrl: '',
        customsDeclUrl: '',
        hangtagImgUrl: 'https://oss.local/tag-091.jpg',
        standardTitle: '全网第一奢华山羊绒双面呢大衣',
        fabricComposition: [
          { part: '面料', fibers: [{ name: '绵羊毛', pct: '85.0' }, { name: '桑蚕丝', pct: '15.0' }] },
        ],
        onApplyTitleSuggestion: (title: string) => {
          appliedTitles.push(title)
        },
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    // 1. 客户端前置合规提示：废止国标、DIRECT_SKIN 禁选 C 类、进口报关单必填
    expect(wrapper.find('[data-testid="deprecated-standard-alert"]').text()).toContain(
      'GB/T 2664-2017',
    )
    expect(wrapper.find('[data-testid="safety-class-alert"]').text()).toContain(
      '直接接触皮肤服饰(DIRECT_SKIN)安全类别不得为 C类',
    )
    expect(wrapper.find('[data-testid="customs-decl-input"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="customs-required-alert"]').exists()).toBe(true)

    // 2. 点击执行 API-010 合规校验
    await wrapper.find('[data-testid="run-compliance-btn"]').trigger('click')
    await vi.waitFor(() => {
      expect(validateSpy).toHaveBeenCalledTimes(1)
    })
    await nextTick()

    // 3. 校验 degraded_to_manual 人工自检清单渲染及勾选联动
    expect(wrapper.find('[data-testid="degraded-manual-checklist"]').exists()).toBe(true)
    expect(wrapper.vm.allManualChecklistConfirmed).toBe(false)
    await wrapper.find('[data-testid="manual-check-item-0"]').setValue(true)
    await wrapper.find('[data-testid="manual-check-item-1"]').setValue(true)
    expect(wrapper.vm.allManualChecklistConfirmed).toBe(true)

    // 4. 校验 OCR 差异提示与一键采纳推荐标题
    expect(wrapper.find('[data-testid="ocr-diff-warnings"]').text()).toContain(
      'OCR 识别到绵羊毛85%',
    )
    expect(wrapper.find('[data-testid="normalized-title-text"]').text()).toBe(
      '2026秋冬绵羊毛桑蚕丝双面呢大衣',
    )
    await wrapper.find('[data-testid="apply-title-suggestion-btn"]').trigger('click')
    expect(appliedTitles).toEqual(['2026秋冬绵羊毛桑蚕丝双面呢大衣'])
  })

  it('ComplianceOcrPanel 捕获真实后端 HTTP 422 / 42210 异常载荷，完整渲染 ocr_diff_warnings 左右差异与 unverified_material_words 材质词告警', async () => {
    const err42210 = new ApiBizError({
      httpStatus: 422,
      code: BIZ_ERROR_CODES.FABRIC_COMPOSITION_INVALID,
      message: '吊牌实拍图OCR识别成分与录入成分不一致，禁止生效',
      traceId: 'tr-42210-ocr',
      data: {
        spu_code: 'SPU-2026AW-095',
        std_check_status: 'PASS',
        comp_check_status: 'FAIL',
        violations: ['标题含成分表未出现的受控材质词[山羊绒]'],
        forbidden_words_hit: ['全网第一'],
        unverified_material_words: ['山羊绒'],
        ocr_diff_warnings: ['[面料] 吊牌 OCR 为 绵羊毛85% 桑蚕丝15%，与录入 绵羊毛90% 桑蚕丝10% 不一致'],
        normalized_title_suggestion: '2026秋冬绵羊毛桑蚕丝大衣',
      },
    })

    vi.spyOn(productsApi, 'complianceValidateSpu').mockRejectedValueOnce(err42210)

    const appliedTitles: string[] = []
    const wrapper = mount(ComplianceOcrPanel, {
      props: {
        spuCode: 'SPU-2026AW-095',
        execStandard: 'GB/T 2665-2017',
        safetyCategory: 'B',
        skinContactType: 'NON_DIRECT',
        originType: 'DOMESTIC',
        qcReportUrl: '',
        customsDeclUrl: '',
        hangtagImgUrl: 'https://oss.local/tag-095.jpg',
        standardTitle: '全网第一奢华山羊绒大衣',
        fabricComposition: [
          { part: '面料', fibers: [{ name: '绵羊毛', pct: '90.0' }, { name: '桑蚕丝', pct: '10.0' }] },
        ],
        onApplyTitleSuggestion: (title: string) => {
          appliedTitles.push(title)
        },
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    await wrapper.find('[data-testid="run-compliance-btn"]').trigger('click')
    await vi.waitFor(() => {
      expect(wrapper.find('[data-testid="compliance-server-error"]').exists()).toBe(true)
    })
    await nextTick()

    // 1. 校验 42210 中的 ocr_diff_warnings 正常渲染到左右对比区
    const diffBox = wrapper.find('[data-testid="ocr-diff-warnings"]')
    expect(diffBox.exists()).toBe(true)
    expect(diffBox.text()).toContain('吊牌 OCR 为 绵羊毛85% 桑蚕丝15%')

    // 2. 校验 unverified_material_words（山羊绒）与 forbidden_words_hit（全网第一）共同高亮
    const suggestionBox = wrapper.find('[data-testid="title-suggestion-box"]')
    expect(suggestionBox.exists()).toBe(true)
    expect(suggestionBox.text()).toContain('山羊绒')
    expect(suggestionBox.text()).toContain('全网第一')

    // 3. 校验一键采纳推荐标题仍可用
    await wrapper.find('[data-testid="apply-title-suggestion-btn"]').trigger('click')
    expect(appliedTitles).toEqual(['2026秋冬绵羊毛桑蚕丝大衣'])
  })

  it('ProductMasterView 按 RULE-036 对非授权角色(ROLE_DESIGNER/ROLE_CS_SPEC)彻底隐藏成本列，对采购/总经理完整展示，且 CS 额外隐藏大促底价与供应商', async () => {
    vi.spyOn(productsApi, 'listSpus').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSampleSpuSummary()],
    })
    vi.spyOn(productsApi, 'getSpuDetail').mockResolvedValue(makeSampleSpuDetail())

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const authStore = useAuthStore()

    // 场景 A: 客服专员 ROLE_CS_SPEC (mask_cost_price=true, CS-only)
    authStore.setToken('cs-jwt')
    authStore.setUser({
      user_id: 10,
      username: 'cs_only',
      name: '客服小李',
      dept_code: 'CS',
      dept_name: '客服组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_CS_SPEC'],
      managed_channels: [],
      perm_codes: ['product:spu:read'],
      mask_cost_price: true,
    })

    const wrapper = mount(ProductMasterView, {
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
      expect(wrapper.html()).toContain('SPU-2026AW-088')
    })

    // 主表为 100% 全宽（无常驻右侧洗唛栏），不含采购成本价列与成本数值，也不外露 CHK-055 研发码
    expect(wrapper.find('[data-testid="pm-compliance-inspector"]').exists()).toBe(false)
    expect(wrapper.html()).not.toContain('采购成本价')
    expect(wrapper.html()).not.toContain('320.00')
    expect(wrapper.html()).toContain('已暂停推广')
    expect(wrapper.find('[data-testid="flow-to-visual-SPU-2026AW-088"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="flow-to-live-SPU-2026AW-088"]').exists()).toBe(true)

    // 打开详情抽屉 -> 校验 CS-only 隐藏采购成本价、大促底价与主供应商 ID
    await wrapper.vm.openEditDrawer(makeSampleSpuSummary(), 'basic')
    await nextTick()
    expect(document.body.querySelector('[data-testid="sku-cost-price-col"]')).toBeNull()
    expect(document.body.querySelector('[data-testid="sku-promo-floor-col"]')).toBeNull()
    expect(document.body.querySelector('[data-testid="supplier-id-field"]')).toBeNull()

    // 场景 B: 切换为采购专员 ROLE_PROC_SPEC (mask_cost_price=false)
    authStore.setUser({
      user_id: 20,
      username: 'proc_mgr',
      name: '采购专员',
      dept_code: 'PROC',
      dept_name: '采购组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_PROC_SPEC'],
      managed_channels: [],
      perm_codes: ['product:spu:read', 'product:spu:write', 'proc:cost:view'],
      mask_cost_price: false,
    })
    await nextTick()
    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('采购成本价')
    })
    expect(document.body.querySelector('[data-testid="sku-cost-price-col"]')).not.toBeNull()
    expect(document.body.querySelector('[data-testid="sku-promo-floor-col"]')).not.toBeNull()
    expect(document.body.querySelector('[data-testid="supplier-id-field"]')).not.toBeNull()

    wrapper.unmount()
  })

  it('ErpSyncDrawer 处理 ERP 超时 50201 降级 Excel 兜底包一键认证下载及 BATCH_PATROL promotion_paused / CHK-055 展示', async () => {
    const fallbackResponse: ErpSyncAndCheckResponse = {
      mode: 'PUSH_SINGLE',
      adapter_mode: 'OPEN_API',
      preview_only: false,
      synced_count: 0,
      synced_spu_codes: [],
      unpaused_spu_codes: [],
      diff_abnormal_spus: [],
      degraded_to_excel: true,
      fallback_error_code: 50201,
      fallback_reason: 'ERP OpenAPI timeout after 10s',
      erp_export_file_url: '/api/v1/products/erp-packages/erp-SPU-2026AW-088-nocost.xlsx',
      erp_export_package_name: 'erp-SPU-2026AW-088-nocost.xlsx',
      erp_draft_preview: [],
      audit_log_id: 501,
    }

    const patrolResponse: ErpSyncAndCheckResponse = {
      mode: 'BATCH_PATROL',
      adapter_mode: 'EXCEL_FALLBACK',
      preview_only: false,
      synced_count: 5,
      synced_spu_codes: ['SPU-2026AW-088'],
      unpaused_spu_codes: ['SPU-2026AW-088'],
      diff_abnormal_spus: [
        {
          spu_code: 'SPU-2026AW-093',
          diff_reason: '已上架在售但未同步至 ERP（售价偏差 100.00 元）',
          promotion_paused: true,
          ticket_no: 'TKT-CHK055-20261225',
        },
      ],
      degraded_to_excel: false,
      fallback_error_code: null,
      fallback_reason: null,
      erp_export_file_url: null,
      erp_export_package_name: null,
      erp_draft_preview: [],
      audit_log_id: 502,
    }

    const erpSpy = vi
      .spyOn(productsApi, 'erpSyncAndCheck')
      .mockResolvedValueOnce(fallbackResponse)
      .mockResolvedValueOnce(patrolResponse)

    const downloadSpy = vi.spyOn(productsApi, 'downloadErpPackage').mockResolvedValueOnce({
      blob: new Blob(['xlsx-bytes']),
      filename: 'erp-SPU-2026AW-088-nocost.xlsx',
    })
    const triggerSpy = vi
      .spyOn(productsApi, 'triggerBrowserBlobDownload')
      .mockImplementation(() => {})

    const wrapper = mount(ErpSyncDrawer, {
      attachTo: document.body,
      props: {
        modelValue: true,
        spuCode: 'SPU-2026AW-088',
        spuName: '双面呢羊毛大衣',
        masterStatus: 'VALIDATED_ACTIVE',
        erpSyncStatus: 'UNSYNCED',
        promotionPaused: false,
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    // 1. 触发确认推送 -> 命中 50201 自动降级 Excel 兜底包
    await wrapper.vm.handleConfirmPush()
    await nextTick()

    expect(erpSpy).toHaveBeenCalledWith({
      mode: 'PUSH_SINGLE',
      spu_codes: ['SPU-2026AW-088'],
      manual_confirm: true,
    })

    const fallbackBox = document.body.querySelector('[data-testid="erp-excel-fallback-box"]')
    expect(fallbackBox).not.toBeNull()
    expect(fallbackBox?.textContent).toContain('50201')
    expect(fallbackBox?.textContent).toContain('erp-SPU-2026AW-088-nocost.xlsx')

    // 点击下载兜底导入包
    await wrapper.vm.handleDownloadFallbackPackage()
    expect(downloadSpy).toHaveBeenCalledWith('erp-SPU-2026AW-088-nocost.xlsx')
    expect(triggerSpy).toHaveBeenCalledTimes(1)

    // 2. 触发 BATCH_PATROL -> 展示异常暂停推广与 CHK-055 工单号
    wrapper.vm.activeTab = 'patrol'
    await wrapper.vm.handleRunBatchPatrol()
    await nextTick()

    const abnormalCard = document.body.querySelector('[data-testid="patrol-abnormal-SPU-2026AW-093"]')
    expect(abnormalCard).not.toBeNull()
    expect(abnormalCard?.textContent).toContain('已暂停推广/直播')
    expect(abnormalCard?.textContent).toContain('CHK-055')
    expect(abnormalCard?.textContent).toContain('TKT-CHK055-20261225')

    wrapper.unmount()
  })

  it('PAGE-004 路由 /products/master 严格执行 product:spu:read 权限守卫', async () => {
    const authStore = useAuthStore()
    authStore.setToken('admin-token')
    authStore.setUser({
      user_id: 99,
      username: 'sys_admin',
      name: '系统运维',
      dept_code: 'IT',
      dept_name: '信息部',
      tier_level: 'ADMIN',
      available_tiers: ['ADMIN'],
      roles: ['ROLE_SYS_ADMIN'],
      managed_channels: [],
      perm_codes: ['sys:health:read'],
      mask_cost_price: true,
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/products/master')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('Forbidden')

    // 切换为具备 product:spu:read 的商品专员 -> 放行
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
      perm_codes: ['product:spu:read', 'product:spu:write', 'product:spu:compliance', 'product:erp:sync'],
      mask_cost_price: true,
    })
    await router.push('/products/master?spu=SPU-2026AW-088')
    expect(router.currentRoute.value.name).toBe('ProductMaster')

    // 校验跨页带参直达 ?spu=SPU-2026AW-088 自动过滤并唤起三页签详情抽屉，且点击「去配视觉 →」正确跳转
    vi.spyOn(productsApi, 'listSpus').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSampleSpuSummary({ promotion_paused: false })],
    })
    vi.spyOn(productsApi, 'getSpuDetail').mockResolvedValue(makeSampleSpuDetail())

    const flowWrapper = mount(ProductMasterView, {
      attachTo: document.body,
      global: {
        plugins: [
          ElementPlus,
          router,
          {
            install(app) {
              registerDirectives(app)
            },
          },
        ],
      },
    })

    await vi.waitFor(() => {
      expect(flowWrapper.vm.editDrawerVisible).toBe(true)
      expect(flowWrapper.vm.editForm.spu_code).toBe('SPU-2026AW-088')
    })
    const pushSpy = vi.spyOn(router, 'push')
    await flowWrapper.find('[data-testid="flow-to-visual-SPU-2026AW-088"]').trigger('click')
    expect(pushSpy).toHaveBeenCalledWith({
      path: '/visual/packages',
      query: { spu: 'SPU-2026AW-088' },
    })
    flowWrapper.unmount()
  })

  it('防御性打开详情抽屉：当后端返回的 fabric_composition_json 缺失 fibers 或为对象映射结构时不抛异常并正常渲染洗唛页签', async () => {
    const authStore = useAuthStore()
    authStore.setToken('gm-token')
    authStore.setUser({
      user_id: 1,
      username: 'gm',
      name: '总经理',
      dept_code: 'GM',
      dept_name: '总经办',
      tier_level: 'GM',
      available_tiers: ['GM'],
      roles: ['ROLE_GM'],
      managed_channels: [],
      perm_codes: ['product:spu:read', 'product:spu:write', 'product:spu:compliance'],
      mask_cost_price: false,
    })

    const weirdDetail: SpuDetailItem = {
      ...makeSampleSpuDetail(),
      spu_code: 'SPU-DEMO-26AW-004',
      // 模拟种子数据中缺失 fibers 或对象映射结构
      fabric_composition_json: [
        { part: '面料' } as never,
        { part: '里料', fibers: { 聚酯纤维: 100 } } as never,
      ],
    }
    vi.spyOn(productsApi, 'listSpus').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [makeSampleSpuSummary({ spu_code: 'SPU-DEMO-26AW-004' })],
    })
    vi.spyOn(productsApi, 'getSpuDetail').mockResolvedValue(weirdDetail)

    const wrapper = mount(ProductMasterView, {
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
        expect(wrapper.html()).toContain('SPU-DEMO-26AW-004')
      })

      await wrapper.vm.openEditDrawer(
        makeSampleSpuSummary({ spu_code: 'SPU-DEMO-26AW-004' }),
        'compliance',
      )
      await nextTick()

      expect(wrapper.vm.editDrawerVisible).toBe(true)
      expect(wrapper.vm.editActiveTab).toBe('compliance')
      expect(wrapper.vm.editForm.fabric_composition_json).toEqual([
        { part: '面料', fibers: [] },
        { part: '里料', fibers: [{ name: '聚酯纤维', pct: 100 }] },
      ])
      expect(document.body.querySelector('[data-testid="fabric-composition-editor"]')).not.toBeNull()
    } finally {
      wrapper.unmount()
    }
  })
})
