import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as csApi from '@/api/cs'
import CsModeBWorkbench from '@/components/CsModeBWorkbench.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import CsAssistantView from '@/views/CsAssistantView.vue'

function makeUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 60,
    username: 'cs_head',
    name: '客服主管',
    dept_code: 'CS',
    dept_name: '客服组',
    tier_level: 'MGMT',
    available_tiers: ['MGMT', 'EMP'],
    roles: ['ROLE_DEPT_HEAD'],
    managed_channels: [],
    perm_codes: [
      'cockpit:alerts:read',
      'cs:assistant:use',
      'cs:script:approve',
      'cs:qc_defect:import',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeQaItem(overrides: Partial<csApi.CsQaScriptItem> = {}): csApi.CsQaScriptItem {
  return {
    id: 701,
    entry_code: 'QA-202612-001',
    entry_type: 'PRODUCT_QA',
    spu_code: 'SPU-2026AW-088',
    spu_name: '双面绵羊毛大衣',
    issue_theme_tag: '蒸汽挂烫说明',
    question_text: '这款大衣可以用家用蒸汽挂烫机熨烫吗？',
    masked_complaint_excerpt: '',
    ai_draft_text: '建议低温隔布蒸汽轻烫，避免高温直压损伤羊绒纤维。',
    empathy_part: '',
    explanation_part: '',
    solution_part: '',
    approved_standard_text: null,
    compliance_warnings: [],
    pii_redaction_summary: {},
    approval_status: 'DRAFT',
    display_stage: 'PENDING_ANSWER',
    frontline_visible: false,
    reject_reason: '',
    degraded_to_manual: true,
    created_by: 41,
    created_by_name: '客服专员',
    version: 1,
    updated_at: '2026-12-25T14:00:00+08:00',
    ...overrides,
  }
}

function makeDefectItem(overrides: Partial<csApi.CsDefectReviewItem> = {}): csApi.CsDefectReviewItem {
  return {
    id: 901,
    entry_code: 'QC-202612-001',
    spu_code: 'SPU-2026AW-088',
    spu_name: '双面绵羊毛大衣',
    review_month: '2026-12',
    issue_theme_tag: '袖口开线与线头',
    defect_qty: 16,
    shipped_qty: 500,
    curr_defect_rate_pct: '3.20',
    prev_defect_rate_pct: '8.50',
    delta_pp: '-5.30',
    is_high_freq: true,
    is_major_defect: false,
    is_repeated_prev_month: true,
    linked_standard_script_id: 801,
    linked_script_code: 'SCR-202612-001',
    linked_script_approved: true,
    warehouse_warn_no: 'WHW-202612-001',
    warehouse_sign_status: 'UNSIGNED',
    warehouse_signed_by_name: null,
    warehouse_signed_at: null,
    rework_plan: '',
    chk036_ticket_no: 'ALT-CHK036-01',
    cc_procurement_notified: true,
    approval_status: 'DUAL_LOOP_OPEN',
    dual_loop_ready: false,
    missing_conditions: ['后道仓管尚未签收品控预警单'],
    version: 1,
    updated_at: '2026-12-25T15:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-029 PAGE-014 Mode B 商品问答(REQ-014)、客诉脱敏审核(REQ-056)与次品CHK-036双闭环(REQ-057)', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('TC-013 REQ-014: 从 ?mode=qa&spu_code=SPU-2026AW-088 直达商品问答协同、AI降级草稿、40001违禁词拦截与采纳沉淀，并验证 size_table_json.rows 数组渲染', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-prod'
    authStore.user = makeUser({
      user_id: 12,
      username: 'prod_spec',
      dept_code: 'PROD',
      roles: ['ROLE_PROD_SPEC'],
      perm_codes: ['product:spu:write', 'cs:assistant:use'],
    })

    const qaItem = makeQaItem()
    vi.spyOn(csApi, 'listCsQaScripts').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 50,
      records: [qaItem],
    })

    const modeBSpy = vi
      .spyOn(csApi, 'runCsModeBAction')
      .mockResolvedValueOnce({
        action: 'QA_DRAFT',
        api_id: 'API-032',
        qa_item: qaItem,
        degraded_to_manual: true,
        operated_at: '2026-12-25T14:05:00+08:00',
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.INVALID_ENUM_FILTER,
          message: '话术包含绝对化违禁词：绝对不缩水',
          traceId: 'tr-40001',
          data: { forbidden_hits: ['绝对不缩水'] },
        }),
      )
      .mockResolvedValueOnce({
        action: 'QA_PUBLISH',
        api_id: 'API-032',
        qa_item: { ...qaItem, approval_status: 'APPROVED', frontline_visible: true, version: 2 },
        operated_at: '2026-12-25T14:06:00+08:00',
      })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant?mode=qa&spu_code=SPU-2026AW-088')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="cs-qa-list"]').exists()).toBe(true)
      })
      expect(wrapper.vm.activeMode).toBe('modeB')
      expect(wrapper.find('[data-testid="qa-degraded-badge"]').exists()).toBe(true)

      // 1. 点击 AI 生成专业草稿 -> 打开采纳沉淀抽屉
      await wrapper.find('[data-testid="qa-draft-btn-701"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="qa-publish-btn"]')).not.toBeNull()
      })

      // 2. 提交含绝对化违禁词 -> 渲染 40001 横幅
      document.body.querySelector<HTMLButtonElement>('[data-testid="qa-publish-btn"]')?.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="qa-40001-banner"]')).not.toBeNull()
      })

      // 3. 修正后合规采纳沉淀 -> 带顶层 version=1 与 40901 回调
      document.body.querySelector<HTMLButtonElement>('[data-testid="qa-publish-btn"]')?.click()
      await vi.waitFor(() => {
        expect(modeBSpy).toHaveBeenCalledTimes(3)
      })
      expect(modeBSpy.mock.calls[2]?.[0]).toEqual(
        expect.objectContaining({
          action: 'QA_PUBLISH',
          entry_id: 701,
          version: 1,
        }),
      )

      // 4. 顺带验证 Mode A normalizedSizeTable 支持 size_table_json.rows 数组结构
      wrapper.vm.activeMode = 'modeA'
      wrapper.vm.lastResponse = {
        action: 'GET_SPU_CARD',
        api_id: 'API-032',
        cache_hit: false,
        query_ms: 12,
        matched_by: 'EXACT_SPU_CODE',
        focus_channel: null,
        candidate_spus: [],
        spu_param_card: {
          spu_code: 'SPU-2026AW-088',
          spu_name: '双面绵羊毛大衣',
          standard_title: '双面绵羊毛大衣',
          category_path: '女装/大衣',
          skin_contact_type: 'NON_DIRECT',
          skin_contact_label: '非直接接触',
          origin_type: 'DOMESTIC',
          origin_label: '国产',
          craft_complexity_tag: 'REGULAR',
          exec_standard: 'GB/T 2665',
          safety_category: 'B',
          safety_category_label: 'B类',
          hangtag_img_url: null,
          default_ship_window: '48H',
          ship_window_desc: '48小时发',
          master_status: 'VALIDATED_ACTIVE',
          promotion_paused: false,
          compliance_verified: true,
          fabric_composition_json: [],
          fabric_composition_summary: '绵羊毛100%',
          size_table_json: {
            rows: [
              { 尺码: 'S', 胸围: '96cm' },
              { 尺码: 'M', 胸围: '100cm' },
            ],
          },
          available_colors: ['驼色'],
          available_sizes: ['S', 'M'],
          care_and_selling_json: {},
          wash_care_instructions: '干洗',
          selling_points: [],
          missing_experience_fields: [],
          price_range: { tag_min: '1299', tag_max: '1299', daily_min: '999', daily_max: '999' },
          total_sellable_qty: 20,
          channel_totals: { DOUYIN: 10, TMALL: 10, WECHAT_VIDEO: 0, XIAOHONGSHU: 0 },
          inventory_snapshot_available: true,
          inventory_last_calc_at: null,
          skus: [],
          approved_scripts: [],
          quick_reply_snippets: [],
          version: 1,
          updated_at: '2026-12-25T14:00:00+08:00',
        },
        operated_at: '2026-12-25T14:00:00+08:00',
      }
      await nextTick()
      expect(wrapper.find('[data-testid="cs-size-table"]').text()).toContain('96cm')
      expect(wrapper.find('[data-testid="cs-size-table"]').text()).toContain('100cm')
    } finally {
      wrapper.unmount()
    }
  })

  it('TC-029 Part A REQ-056: 未核准三段式话术显“未核准·一线不可见”与脱敏手机号，防自审(40303)禁用自建项，客服主管核准后转“已生效上线”', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs-head'
    authStore.user = makeUser({ user_id: 60 })

    let scriptOther = makeQaItem({
      id: 801,
      entry_code: 'SCR-202612-001',
      entry_type: 'CS_SCRIPT',
      issue_theme_tag: '起球与线头客诉',
      masked_complaint_excerpt: '买家张** 反映收货电话 139****6666 大衣袖口起球',
      empathy_part: '非常理解您收到衣服发现线头的心情，给您添麻烦了',
      explanation_part: '本款采用双面手工锁边工艺，个别收口可能留有少量浮线',
      solution_part: '为您承担来回运费办理免费换新或补偿 20 元修整补贴',
      approval_status: 'DRAFT',
      display_stage: 'PENDING_APPROVAL',
      frontline_visible: false,
      created_by: 41,
    })
    const scriptSelf = makeQaItem({
      id: 802,
      entry_code: 'SCR-202612-002',
      entry_type: 'CS_SCRIPT',
      approval_status: 'DRAFT',
      display_stage: 'PENDING_APPROVAL',
      frontline_visible: false,
      created_by: 60,
    })

    vi.spyOn(csApi, 'listCsQaScripts').mockImplementation(async () => ({
      total: 2,
      page: 1,
      page_size: 50,
      records: [scriptOther, scriptSelf],
    }))

    vi.spyOn(csApi, 'runCsModeBAction')
      .mockImplementationOnce(async () => {
        scriptOther = {
          ...scriptOther,
          approval_status: 'APPROVED',
          display_stage: 'APPROVED',
          frontline_visible: true,
          version: 2,
        }
        return {
          action: 'SCRIPT_AUDIT',
          api_id: 'API-032',
          script_item: scriptOther,
          operated_at: '2026-12-25T15:00:00+08:00',
        }
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 403,
          code: BIZ_ERROR_CODES.SELF_REVIEW_FORBIDDEN,
          message: '话术提交人禁止本人自审核准上线',
          traceId: 'tr-40303',
        }),
      )

    const wrapper = mount(CsModeBWorkbench, {
      attachTo: document.body,
      props: { initialSubTab: 'scripts' },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="script-unapproved-badge-801"]').exists()).toBe(true)
      })
      // 未核准标明一线不可见 + 脱敏手机号展示 + 自建项按钮禁用
      expect(wrapper.find('[data-testid="script-unapproved-badge-801"]').text()).toContain(
        '未核准·一线不可见',
      )
      expect(wrapper.text()).toContain('139****6666')
      expect(wrapper.text()).toContain('非常理解您收到衣服发现线头的心情')
      const selfApproveBtn = wrapper.find('[data-testid="approve-script-btn-802"]')
        .element as HTMLButtonElement
      expect(selfApproveBtn.disabled).toBe(true)
      const selfRejectBtn = wrapper.find('[data-testid="reject-script-btn-802"]')
        .element as HTMLButtonElement
      expect(selfRejectBtn.disabled).toBe(true)

      // 核准他人草稿 -> 切换为已生效上线
      await wrapper.find('[data-testid="approve-script-btn-801"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="script-approved-badge-801"]').exists()).toBe(true)
      })

      // 后端 40303 防自审拦截横幅
      await wrapper.vm.handleAuditScript(scriptSelf, 'APPROVE')
      await nextTick()
      expect(wrapper.find('[data-testid="script-40303-banner"]').text()).toContain('40303')
    } finally {
      wrapper.unmount()
    }
  })

  it('TC-029 Part B REQ-057 CHK-036 双闭环: 缺仓管签收遭 42207 硬拦截 -> 后道仓管签收 -> 双条件齐备结案 DUAL_LOOP_CLOSED + 月度对比表且 0 成本泄漏', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs-head'
    authStore.user = makeUser({ user_id: 60 })

    let currentDefect = makeDefectItem()
    vi.spyOn(csApi, 'listCsDefectReviews').mockImplementation(async () => ({
      total: 1,
      page: 1,
      page_size: 50,
      summary: {
        total_cnt: 1,
        dual_loop_open_cnt: currentDefect.approval_status === 'DUAL_LOOP_CLOSED' ? 0 : 1,
        dual_loop_closed_cnt: currentDefect.approval_status === 'DUAL_LOOP_CLOSED' ? 1 : 0,
        unsigned_warn_cnt: currentDefect.warehouse_sign_status === 'UNSIGNED' ? 1 : 0,
      },
      records: [currentDefect],
    }))
    vi.spyOn(csApi, 'listCsQaScripts').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 50,
      records: [],
    })
    vi.spyOn(csApi, 'getCsMonthlyDefectComparison').mockResolvedValue({
      review_month: '2026-12',
      prev_month: '2026-11',
      summary: {
        spu_cnt: 1,
        improved_cnt: 1,
        worsened_cnt: 0,
        unchanged_cnt: 0,
        avg_curr_defect_rate_pct: '3.20',
        avg_prev_defect_rate_pct: '8.50',
        avg_delta_pp: '-5.30',
      },
      items: [
        {
          id: 901,
          entry_code: 'QC-202612-001',
          spu_code: 'SPU-2026AW-088',
          spu_name: '双面绵羊毛大衣',
          issue_theme_tag: '袖口开线与线头',
          review_month: '2026-12',
          defect_qty: 16,
          prev_month_defect_rate: '8.50',
          curr_defect_rate: '3.20',
          delta_pp: '-5.30',
          trend: 'IMPROVED',
          approval_status: 'DUAL_LOOP_OPEN',
          warehouse_sign_status: 'UNSIGNED',
          linked_standard_script_id: 801,
          chk036_ticket_no: 'ALT-CHK036-01',
        },
      ],
      generated_at: '2026-12-25T16:00:00+08:00',
    })

    const modeBSpy = vi
      .spyOn(csApi, 'runCsModeBAction')
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.DUAL_LOOP_CLOSE_UNMET,
          message: 'CHK-036 双闭环未满足，禁止关单',
          traceId: 'tr-42207',
          data: { missing_conditions: ['后道仓管尚未签收品控预警单'] },
        }),
      )
      .mockImplementationOnce(async () => {
        currentDefect = {
          ...currentDefect,
          warehouse_sign_status: 'SIGNED_EXECUTING',
          warehouse_signed_by_name: '仓管老李',
          rework_plan: '剩余 280 件全检剪线头隔离次品',
          dual_loop_ready: true,
          missing_conditions: [],
          version: 2,
        }
        return {
          action: 'SIGN_WAREHOUSE_WARN',
          api_id: 'API-032',
          defect_item: currentDefect,
          operated_at: '2026-12-25T16:05:00+08:00',
        }
      })
      .mockImplementationOnce(async () => {
        currentDefect = {
          ...currentDefect,
          approval_status: 'DUAL_LOOP_CLOSED',
          version: 3,
        }
        return {
          action: 'CLOSE_DEFECT_LOOP',
          api_id: 'API-032',
          defect_item: currentDefect,
          operated_at: '2026-12-25T16:10:00+08:00',
        }
      })

    const wrapper = mount(CsModeBWorkbench, {
      attachTo: document.body,
      props: { initialSubTab: 'defects' },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="chk036-ticket-badge-901"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="toggle-monthly-trend-btn"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="dual-loop-open-badge-901"]').text()).toContain('待双闭环')

      // 展开折叠条查看月度次品率改善对比
      await wrapper.find('[data-testid="toggle-monthly-trend-btn"]').trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="monthly-defect-comparison-card"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="mom-row-SPU-2026AW-088"]').text()).toContain('-5.30 pp')

      // 1. 仓管未签收前尝试关单 -> 触发 42207 硬拦截横幅
      await wrapper.find('[data-testid="close-defect-loop-btn-901"]').trigger('click')
      await nextTick()
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-close-defect-loop-btn"]')
        ?.click()
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="defect-42207-banner"]')).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="defect-42207-banner"]')?.textContent,
      ).toContain('后道仓管尚未签收品控预警单')

      // 2. 切换为后道仓管 (ROLE_WAREHOUSE_QC) -> 签收品控预警单 (version=1)
      authStore.user = makeUser({
        user_id: 75,
        username: 'wh_qc',
        dept_code: 'WAREHOUSE',
        roles: ['ROLE_WAREHOUSE_QC'],
        perm_codes: ['cs:assistant:use', 'cs:qc_defect:warehouse_sign'],
      })
      await nextTick()
      await wrapper.find('[data-testid="warehouse-sign-btn-901"]').trigger('click')
      await nextTick()
      wrapper.vm.warehouseSignForm.rework_plan = '剩余 280 件全检剪线头隔离次品'
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-warehouse-sign-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="loop-warehouse-status-901"]').text()).toContain('仓管老李')
      })

      // 3. 切回客服主管 -> 闭环关单 (version=2) -> DUAL_LOOP_CLOSED
      authStore.user = makeUser({ user_id: 60 })
      await nextTick()
      await wrapper.find('[data-testid="close-defect-loop-btn-901"]').trigger('click')
      await nextTick()
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-close-defect-loop-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="dual-loop-closed-badge-901"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="dual-loop-closed-badge-901"]').text()).toContain('已结案')
      expect(modeBSpy.mock.calls[2]?.[0]).toEqual(
        expect.objectContaining({
          action: 'CLOSE_DEFECT_LOOP',
          entry_id: 901,
          version: 2,
        }),
      )

      // 4. 42223 次品表缺列回归校验：携带 data.errors 时向 ExcelImportDrawer 透传缺列行错，不吞掉错误
      vi.spyOn(csApi, 'importDefectsExcel')
        .mockRejectedValueOnce(
          new ApiBizError({
            httpStatus: 422,
            code: BIZ_ERROR_CODES.DEFECT_TABLE_MISSING_COLS,
            message: '次品表缺少必需列: defect_qty, issue_theme_tag',
            traceId: 'tr-42223-rows',
            data: {
              missing_columns: ['defect_qty', 'issue_theme_tag'],
              errors: [
                {
                  row_index: 1,
                  column_name: 'defect_qty',
                  raw_value: '',
                  error_msg: '缺少必需列 defect_qty',
                },
                {
                  row_index: 1,
                  column_name: 'issue_theme_tag',
                  raw_value: '',
                  error_msg: '缺少必需列 issue_theme_tag',
                },
              ],
            },
          }),
        )
        .mockRejectedValueOnce(
          new ApiBizError({
            httpStatus: 422,
            code: BIZ_ERROR_CODES.DEFECT_TABLE_MISSING_COLS,
            message: '次品表缺少必需列: spu_code',
            traceId: 'tr-42223-no-rows',
            data: { missing_columns: ['spu_code'] },
          }),
        )

      const dummyFile = new File(['xlsx'], 'defects.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      const outcome42223 = await wrapper.vm.uploadDefectsExcel(dummyFile)
      expect(outcome42223.errors).toHaveLength(2)
      expect(outcome42223.errors[0]?.column_name).toBe('defect_qty')
      await nextTick()
      expect(wrapper.find('[data-testid="defect-42223-banner"]').exists()).toBe(true)

      // 无行级 errors 时向上抛出 ApiBizError，由 ExcelImportDrawer 展示抽屉内红条
      await expect(wrapper.vm.uploadDefectsExcel(dummyFile)).rejects.toThrow(
        '次品表缺少必需列: spu_code',
      )

      // RULE-036 严格 0 成本字段泄漏断言
      expect(wrapper.text()).not.toContain('unit_cost_price')
      expect(wrapper.text()).not.toContain('settlement_terms_json')
      expect(wrapper.text()).not.toContain('采购单价')
    } finally {
      wrapper.unmount()
    }
  })
})
