import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as opsApi from '@/api/opsInsightProgress'
import * as reportsApi from '@/api/reports'
import CompetitorReportPanel from '@/components/CompetitorReportPanel.vue'
import OpsKnowledgeAndBenchmarkPanel from '@/components/OpsKnowledgeAndBenchmarkPanel.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import BusinessReportsView from '@/views/BusinessReportsView.vue'
import OpsInsightAndProgressView from '@/views/OpsInsightAndProgressView.vue'

function makeOpsLeadUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 210,
    username: 'ops_head',
    name: '运营主管',
    dept_code: 'OPS',
    dept_name: '运营组',
    tier_level: 'MGMT',
    available_tiers: ['EMP', 'MGMT'],
    roles: ['ROLE_DEPT_HEAD'],
    managed_channels: ['TMALL', 'DOUYIN', 'WECHAT_VIDEO', 'XIAOHONGSHU'],
    perm_codes: [
      'cockpit:alerts:read',
      'reports:sales:read',
      'reports:sales:upload',
      'reports:competitor:generate',
      'reports:ad_roi:analyze',
      'ops:reviews:analyze',
      'ops:reviews:read',
      'ops:knowledge:write',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeCompetitorReport(
  overrides: Partial<reportsApi.CompetitorReportResponse> = {},
): reportsApi.CompetitorReportResponse {
  return {
    api_id: 'API-006',
    report_id: 801,
    period_type: 'WEEKLY',
    period_code: '2026-W52',
    publish_status: 'PUBLISHED',
    version: 2,
    whitelist_shops: ['JNBY官方旗舰店', 'AP官方旗舰店', '致知服饰旗舰店', '麦檬官方旗舰店', 'moco官方旗舰店'],
    covered_shops: ['JNBY官方旗舰店', 'AP官方旗舰店', '致知服饰旗舰店', '麦檬官方旗舰店'],
    missing_shops: ['moco官方旗舰店'],
    competitor_matrix: [
      {
        brand_code: 'JNBY',
        shop_name: 'JNBY官方旗舰店',
        collection_status: 'COLLECTED',
        status_label: '已实采',
        new_spu_cnt: 22,
        avg_price: '1380.00',
        price_band: '899-2199元',
        top_hot_sales_qty: 740,
        promo_mechanism: '满1000减150',
        negative_keywords: ['袖口略紧'],
        insights: [
          {
            title: '冬季双面呢大衣放量',
            detail: '头部款周销 740 件，主推 1380 元价位带',
            source_record_ids: ['OBS-JNBY-001'],
            collected_at: '2026-12-25T10:00:00+08:00',
          },
        ],
        source_record_ids: ['OBS-JNBY-001'],
        collected_at: '2026-12-25T10:00:00+08:00',
      },
      {
        brand_code: 'AP',
        shop_name: 'AP官方旗舰店',
        collection_status: 'COLLECTED',
        status_label: '已实采',
        new_spu_cnt: 14,
        avg_price: '1120.00',
        price_band: '699-1699元',
        top_hot_sales_qty: 420,
        promo_mechanism: '直播间立减100',
        negative_keywords: ['偏薄'],
        insights: [],
        source_record_ids: ['OBS-AP-001'],
        collected_at: '2026-12-25T10:05:00+08:00',
      },
      {
        brand_code: '致知',
        shop_name: '致知服饰旗舰店',
        collection_status: 'COLLECTED',
        status_label: '已实采',
        new_spu_cnt: 10,
        avg_price: '1560.00',
        price_band: '999-2499元',
        top_hot_sales_qty: 310,
        promo_mechanism: '会员满赠丝巾',
        negative_keywords: [],
        insights: [],
        source_record_ids: ['OBS-ZHIZHI-001'],
        collected_at: '2026-12-25T10:10:00+08:00',
      },
      {
        brand_code: '麦檬',
        shop_name: '麦檬官方旗舰店',
        collection_status: 'COLLECTED',
        status_label: '已实采',
        new_spu_cnt: 16,
        avg_price: '980.00',
        price_band: '599-1499元',
        top_hot_sales_qty: 530,
        promo_mechanism: '2件88折',
        negative_keywords: ['领口偏小'],
        insights: [],
        source_record_ids: ['OBS-MM-001'],
        collected_at: '2026-12-25T10:15:00+08:00',
      },
      {
        brand_code: 'moco',
        shop_name: 'moco官方旗舰店',
        collection_status: 'NOT_COLLECTED',
        status_label: '当期未采集，暂不臆造结论',
        new_spu_cnt: null,
        avg_price: null,
        price_band: '',
        top_hot_sales_qty: null,
        promo_mechanism: '',
        negative_keywords: [],
        insights: [],
        source_record_ids: [],
        collected_at: null,
      },
    ],
    ai_response_suggestions: [
      {
        suggestion_id: 'SUG-01',
        title: '锚定 JNBY 1380 元大衣价位带强化羊毛克重卖点',
        action_detail: '针对 JNBY 实采主推款，在直播间强化我方双面呢版型与满减机制对比',
        priority: 'HIGH',
        target_shop_names: ['JNBY官方旗舰店'],
        source_record_ids: ['OBS-JNBY-001'],
      },
    ],
    data_source_refs: [
      {
        record_id: 'OBS-JNBY-001',
        brand_code: 'JNBY',
        shop_name: 'JNBY官方旗舰店',
        collected_at: '2026-12-25T10:00:00+08:00',
        summary: '上新22款，均价1380元，头部爆款周销740件',
      },
    ],
    ai_action_advice: '本周覆盖4家竞品，moco当期未采集严禁外推；建议聚焦冬季大衣连带满减。',
    degraded_to_manual: true,
    history_periods: ['2026-W52', '2026-W51'],
    audit_log_id: 991,
    operated_at: '2026-12-25T17:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-032 PAGE-002 Tab 2 五大竞品防幻觉周月报 (API-006) & PAGE-012 Tab 3 竞品差评对标与知识中台 (API-028/029)', () => {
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

  it('TC-006 PAGE-002 Tab 2 API-006: 完整渲染 5 家白名单店铺，moco 显式标注未采集防幻觉，原文证据 ID 可点击回溯，支持 .xlsx 42202 定位与降级徽标', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-head'
    authStore.user = makeOpsLeadUser()

    vi.spyOn(reportsApi, 'getSalesReportSummary').mockResolvedValue({
      api_id: 'API-005',
      report_id: null,
      record_code: null,
      period_type: 'DAILY',
      period_code: '2026-12-25',
      status: 'DRAFT',
      version: 1,
      summary_table: [],
      total_target_amt: '0.00',
      total_gross_gmv_amt: '0.00',
      total_refund_amt: '0.00',
      total_net_sales_amt: '0.00',
      total_completion_rate: null,
      total_gap_amount: '0.00',
      trend_points: [],
      ai_diagnosis_draft: '',
      degraded_to_manual: false,
      history_periods: [],
      audit_log_id: null,
      operated_at: '2026-12-25T17:00:00+08:00',
    })
    vi.spyOn(reportsApi, 'getAdRoiReportSummary').mockResolvedValue({
      api_id: 'API-007',
      report_id: null,
      record_code: null,
      period_code: '2026-W52',
      status: 'DRAFT',
      version: 1,
      rule_version: 1,
      target_confirmed_by_gm: false,
      roi_targets: { QIANCHUAN_CARD: '35.00', ZHITONGCHE: '15.00', YINLI_MOFANG: '15.00', WECHAT_HEAT: '15.00' },
      channel_metrics: [],
      total_cost: '0.00',
      total_gmv: '0.00',
      blended_roi: null,
      ai_opt_advice: '',
      degraded_to_manual: false,
      history_periods: [],
      audit_log_id: null,
      operated_at: '2026-12-25T17:00:00+08:00',
    })

    const compSpy = vi
      .spyOn(reportsApi, 'getCompetitorReportSummary')
      .mockResolvedValue(makeCompetitorReport())

    vi.spyOn(reportsApi, 'importCompetitorReportExcel').mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.EXCEL_TEMPLATE_INVALID,
        message: '存在非白名单竞品店铺',
        traceId: 'tr-42202-comp',
        data: {
          errors: [
            {
              row_index: 3,
              column_name: 'shop_name',
              raw_value: '未知店铺X',
              error_msg: '仅允许白名单 5 家旗舰店',
            },
          ],
        },
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/reports?tab=competitor')
    await router.isReady()

    const wrapper = mount(BusinessReportsView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(compSpy).toHaveBeenCalled()
        expect(wrapper.find('[data-testid="competitor-covered-tag"]').text()).toContain('4 / 5')
      })

      // 1. 全部 5 家白名单卡片均展示
      for (const brand of ['JNBY', 'AP', '致知', '麦檬', 'moco']) {
        expect(wrapper.find(`[data-testid="competitor-card-${brand}"]`).exists()).toBe(true)
      }
      expect(wrapper.find('[data-testid="competitor-covered-tag"]').text()).toContain('4 / 5')
      expect(wrapper.find('[data-testid="competitor-missing-tag"]').text()).toContain('1 家')
      expect(wrapper.find('[data-testid="competitor-degraded-badge"]').exists()).toBe(true)

      // 2. moco 缺数显式防幻觉留白，无任何编造价格/销量
      const mocoMissing = wrapper.find('[data-testid="competitor-not-collected-moco"]')
      expect(mocoMissing.exists()).toBe(true)
      expect(mocoMissing.text()).toContain('当期未采集')

      // 3. 点击原文证据 ID -> 高亮并追踪 data_source_refs 记录
      await wrapper.find('[data-testid="source-ref-chip-OBS-JNBY-001"]').trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="traced-source-ref-banner"]').text()).toContain(
        'OBS-JNBY-001',
      )
      expect(wrapper.find('[data-testid="source-ref-row-OBS-JNBY-001"]').classes()).toContain(
        'is-highlighted',
      )

      // 4. Excel 导入 42202 行级报错精准回传给 ExcelImportDrawer + 手工表单初始中性空态（防误提交假数据）
      const compPanel = wrapper.findComponent(CompetitorReportPanel)
      expect(compPanel.vm.manualForm.rows[0]?.new_spu_cnt).toBeNull()
      expect(compPanel.vm.manualForm.rows[0]?.avg_price).toBe('')
      expect(compPanel.vm.manualForm.rows[0]?.top_hot_sales_qty).toBeNull()
      expect(compPanel.vm.manualForm.rows[0]?.record_id).toBe('')
      const badFile = new File(['xlsx'], 'comp.xlsx', {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      })
      const outcome = await compPanel.vm.uploadCompetitorExcelHandler(badFile)
      expect(outcome.errors).toHaveLength(1)
      expect(outcome.errors[0]?.row_index).toBe(3)
      expect(outcome.errors[0]?.column_name).toBe('shop_name')

      // RULE-036 零成本字段泄漏
      expect(wrapper.text()).not.toContain('unit_cost_price')
      expect(wrapper.text()).not.toContain('settlement_terms_json')
    } finally {
      wrapper.unmount()
    }
  })

  it('TC-026 PAGE-012 Tab 3 API-028 COMPETITOR_BENCHMARK (CHK-005) & API-029 KNOWLEDGE_BASE (复制复用 + CHK-014 巡检一键沉淀)', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-head'
    authStore.user = makeOpsLeadUser()

    const writeTextMock = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextMock },
      configurable: true,
    })

    const benchResult: opsApi.ReviewClusterResponse = {
      api_id: 'API-028',
      mode: 'COMPETITOR_BENCHMARK',
      insight_id: 701,
      insight_type: 'COMPETITOR_EVAL_BENCH',
      spu_code: 'SPU-2026AW-088',
      spu_name: '冬季双面呢长款大衣',
      period_code: '2026-W52',
      channels_covered: ['TMALL'],
      publish_status: 'PUBLISHED',
      version: 1,
      total_reviews_cnt: 50,
      positive_cnt: 35,
      neutral_cnt: 5,
      negative_cnt: 10,
      positive_rate_pct: '70.00',
      negative_rate_pct: '20.00',
      theme_clusters: [],
      selling_points: [],
      buyer_pain_points: [],
      masked_look_imgs: [],
      masked_review_samples: [],
      pii_redaction_summary: {
        masked_phone_cnt: 1,
        masked_id_cnt: 0,
        masked_address_cnt: 0,
        masked_wechat_cnt: 0,
        masked_nick_cnt: 2,
      },
      ai_action_advice: '我方拉链工艺差评率显著高于 JNBY，请商品与运营联合复盘供应商五金件。',
      degraded_to_manual: false,
      competitor_brand: 'JNBY',
      competitor_shop_name: 'JNBY官方旗舰店',
      competitor_reviews_cnt: 50,
      sample_size_insufficient: false,
      min_sample_size: 10,
      benchmark_diffs: [
        {
          theme_code: 'WORKMANSHIP',
          theme_label: '工艺做工/拉链五金',
          self_neg_cnt: 7,
          self_neg_rate_pct: '14.00',
          comp_neg_cnt: 1,
          comp_neg_rate_pct: '2.00',
          diff_pp: '12.00',
          ratio_vs_competitor: '7.00',
          self_pos_rate_pct: '72.00',
          comp_pos_rate_pct: '88.00',
          is_self_only_pain_point: true,
          is_differentiated_advantage: false,
          self_evidence_quotes: ['拉链卡顿拉不上（联系 138****9999）'],
          competitor_evidence_quotes: ['五金顺滑无异响'],
        },
        {
          theme_code: 'FABRIC_QUALITY',
          theme_label: '面料质感',
          self_neg_cnt: 1,
          self_neg_rate_pct: '2.00',
          comp_neg_cnt: 5,
          comp_neg_rate_pct: '10.00',
          diff_pp: '-8.00',
          ratio_vs_competitor: '0.20',
          self_pos_rate_pct: '92.00',
          comp_pos_rate_pct: '76.00',
          is_self_only_pain_point: false,
          is_differentiated_advantage: true,
          self_evidence_quotes: ['羊绒手感非常柔软'],
          competitor_evidence_quotes: ['略微扎皮肤'],
        },
      ],
      self_only_pain_points: [
        {
          theme_code: 'WORKMANSHIP',
          theme_label: '工艺做工/拉链五金',
          self_neg_cnt: 7,
          self_neg_rate_pct: '14.00',
          comp_neg_cnt: 1,
          comp_neg_rate_pct: '2.00',
          diff_pp: '12.00',
          ratio_vs_competitor: '7.00',
          self_pos_rate_pct: '72.00',
          comp_pos_rate_pct: '88.00',
          is_self_only_pain_point: true,
          is_differentiated_advantage: false,
          self_evidence_quotes: ['拉链卡顿拉不上（联系 138****9999）'],
          competitor_evidence_quotes: ['五金顺滑无异响'],
        },
      ],
      differentiated_advantages: [
        {
          theme_code: 'FABRIC_QUALITY',
          theme_label: '面料质感',
          self_neg_cnt: 1,
          self_neg_rate_pct: '2.00',
          comp_neg_cnt: 5,
          comp_neg_rate_pct: '10.00',
          diff_pp: '-8.00',
          ratio_vs_competitor: '0.20',
          self_pos_rate_pct: '92.00',
          comp_pos_rate_pct: '76.00',
          is_self_only_pain_point: false,
          is_differentiated_advantage: true,
          self_evidence_quotes: ['羊绒手感非常柔软'],
          competitor_evidence_quotes: ['略微扎皮肤'],
        },
      ],
      chk005_ticket_no: 'ALT-CHK005-20261225',
      audit_log_id: 992,
      operated_at: '2026-12-25T17:05:00+08:00',
    }

    vi.spyOn(opsApi, 'listReviewInsights').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const benchSpy = vi
      .spyOn(opsApi, 'clusterAndBenchmarkReviews')
      .mockResolvedValueOnce(benchResult)

    const initialKbItem: opsApi.KnowledgeEntryItem = {
      record_id: 501,
      record_code: 'KB-202612-001',
      knowledge_category: 'AI_PROMPT_TEMPLATE',
      record_category: 'AI_PROMPT_TEMPLATE',
      period_type: 'ADHOC',
      period_code: '2026-W52',
      title: '冬季大衣卖点提炼 AI 提示词模板',
      content_markdown: '请基于已脱敏买家秀提炼 3 条核心卖点并禁用极限词。',
      tags: ['大衣', 'AI提示词'],
      linked_rule_codes: ['CHK-021'],
      applicable_channels: ['TMALL', 'DOUYIN'],
      spu_code: null,
      owner_user_id: 210,
      owner_name: '运营主管',
      reuse_count: 3,
      status: 'PUBLISHED',
      version: 1,
      updated_at: '2026-12-25T15:00:00+08:00',
    }

    let kbList: opsApi.KnowledgeEntryItem[] = [initialKbItem]
    vi.spyOn(opsApi, 'listKnowledgeBase').mockImplementation(async () => ({
      total: kbList.length,
      page: 1,
      page_size: 20,
      summary: {
        total_cnt: kbList.length,
        sop_review_cnt: kbList.filter((k) => k.knowledge_category === 'SOP_REVIEW').length,
        weekly_selling_point_cnt: 0,
        ai_prompt_cnt: 1,
        total_reuse_cnt: kbList.reduce((acc, k) => acc + k.reuse_count, 0),
      },
      records: kbList,
    }))

    const reuseSpy = vi.spyOn(opsApi, 'reuseKnowledgeEntry').mockResolvedValueOnce({
      ...initialKbItem,
      reuse_count: 4,
    })

    const patrolSpy = vi.spyOn(opsApi, 'patrolKnowledgeSopGap').mockResolvedValueOnce({
      api_id: 'API-029',
      domain: 'KNOWLEDGE_BASE',
      action: 'PATROL_SOP_GAP',
      record_id: null,
      record_code: null,
      period_type: null,
      period_code: null,
      channel_code: null,
      title: null,
      owner_user_id: null,
      owner_name: null,
      status: null,
      version: null,
      min_reason_len: 10,
      total_tasks_cnt: 0,
      completed_tasks_cnt: 0,
      unfinished_tasks_cnt: 0,
      completion_rate: '0.00',
      unexplained_unfinished_cnt: 0,
      tasks: [],
      content_markdown: '',
      generated_tickets: ['ALT-CHK014-009'],
      patrolled_records: [],
      knowledge_items: [],
      sop_gaps: [
        {
          rule_code: 'CHK-009',
          rule_desc: '单日店铺流量/转化异动 48h 归因预警',
          dept_name: '运营组',
          severity_level: 'MEDIUM',
          repeat_cnt: 4,
          window_days: 30,
          covered_by_sop: false,
          chk014_ticket_no: 'ALT-CHK014-009',
          sample_ticket_nos: ['ALT-009-1', 'ALT-009-2', 'ALT-009-3', 'ALT-009-4'],
        },
      ],
      audit_log_id: 993,
      operated_at: '2026-12-25T17:10:00+08:00',
    })

    const saveKbSpy = vi
      .spyOn(opsApi, 'operateTeamProgressOrKnowledge')
      .mockImplementationOnce(async (req) => {
        const created: opsApi.KnowledgeEntryItem = {
          record_id: 502,
          record_code: 'KB-202612-002',
          knowledge_category: req.knowledge_category ?? 'SOP_REVIEW',
          record_category: 'KNOWLEDGE_SOP',
          period_type: 'ADHOC',
          period_code: '2026-W52',
          title: req.title ?? '',
          content_markdown: req.content_markdown ?? '',
          tags: req.tags ?? [],
          linked_rule_codes: req.linked_rule_codes ?? [],
          applicable_channels: req.applicable_channels ?? [],
          spu_code: null,
          owner_user_id: 210,
          owner_name: '运营主管',
          reuse_count: 0,
          status: 'PUBLISHED',
          version: 1,
          updated_at: '2026-12-25T17:15:00+08:00',
        }
        kbList = [created, ...kbList]
        return {
          api_id: 'API-029',
          domain: 'KNOWLEDGE_BASE',
          action: 'PUBLISH',
          record_id: 502,
          record_code: 'KB-202612-002',
          period_type: null,
          period_code: '2026-W52',
          channel_code: null,
          title: created.title,
          owner_user_id: 210,
          owner_name: '运营主管',
          status: 'PUBLISHED',
          version: 1,
          min_reason_len: 10,
          total_tasks_cnt: 0,
          completed_tasks_cnt: 0,
          unfinished_tasks_cnt: 0,
          completion_rate: '0.00',
          unexplained_unfinished_cnt: 0,
          tasks: [],
          content_markdown: created.content_markdown,
          generated_tickets: [],
          patrolled_records: [],
          knowledge_item: created,
          knowledge_items: kbList,
          sop_gaps: [],
          audit_log_id: 994,
          operated_at: '2026-12-25T17:15:00+08:00',
        }
      })

    const wrapper = mount(OpsInsightAndProgressView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      wrapper.vm.activeTab = 'knowledge'
      await nextTick()

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="ops-knowledge-benchmark-panel"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="kb-card-501"]').exists()).toBe(true)
      })

      // 1. 发起竞品评价差评对标 (COMPETITOR_BENCHMARK) -> 展示 CHK-005 工单与我方独有集中差评
      await wrapper.find('[data-testid="open-benchmark-drawer-btn"]').trigger('click')
      await nextTick()
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-benchmark-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(benchSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            mode: 'COMPETITOR_BENCHMARK',
            spu_code: 'SPU-2026AW-088',
            competitor_brand: 'JNBY',
          }),
          expect.any(Object),
        )
        expect(wrapper.find('[data-testid="chk005-ticket-badge"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="chk005-ticket-badge"]').text()).toContain(
        'ALT-CHK005-20261225',
      )
      expect(wrapper.find('[data-testid="self-only-pain-points-box"]').text()).toContain('14.00%')
      expect(wrapper.find('[data-testid="competitor-benchmark-chart"]').exists()).toBe(true)
      // 脱敏手机号校验（无明文手机号）
      expect(wrapper.text()).toContain('138****9999')

      // 2. 知识中台一键复制复用 -> 写入剪贴板并递增 reuse_count (3 -> 4)
      await wrapper.find('[data-testid="kb-reuse-btn-501"]').trigger('click')
      await vi.waitFor(() => {
        expect(reuseSpy).toHaveBeenCalledWith(501)
        expect(wrapper.find('[data-testid="kb-reuse-count-501"]').text()).toContain('复用 4 次')
      })
      expect(writeTextMock).toHaveBeenCalledWith('请基于已脱敏买家秀提炼 3 条核心卖点并禁用极限词。')

      // 3. 执行 30 天高频异常未沉淀 SOP 巡检 (CHK-014) -> 不硬编码阈值，交由后端动态读取 cfg_check_rule_dict(CHK-014)
      await wrapper.find('[data-testid="patrol-sop-gap-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(patrolSpy).toHaveBeenCalledWith({})
        expect(wrapper.find('[data-testid="chk014-ticket-badge-CHK-009"]').exists()).toBe(true)
      })

      // 4. 点击【立即沉淀该规则 SOP】-> 自动预填 SOP_REVIEW + linked_rule_codes=['CHK-009'] 并发布入库
      await wrapper.find('[data-testid="prefill-sop-btn-CHK-009"]').trigger('click')
      await nextTick()
      const panelCmp = wrapper.findComponent(OpsKnowledgeAndBenchmarkPanel)
      expect(panelCmp.vm.kbForm.knowledge_category).toBe('SOP_REVIEW')
      expect(panelCmp.vm.kbForm.linked_rule_codes).toEqual(['CHK-009'])

      document.body.querySelector<HTMLButtonElement>('[data-testid="kb-publish-btn"]')?.click()
      await vi.waitFor(() => {
        expect(saveKbSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            domain: 'KNOWLEDGE_BASE',
            action: 'PUBLISH',
            knowledge_category: 'SOP_REVIEW',
            linked_rule_codes: ['CHK-009'],
          }),
          expect.any(Object),
        )
        expect(wrapper.find('[data-testid="kb-card-502"]').exists()).toBe(true)
      })

      // RULE-036 零成本字段泄漏断言
      expect(wrapper.text()).not.toContain('unit_cost_price')
      expect(wrapper.text()).not.toContain('settlement_terms_json')
      expect(wrapper.text()).not.toContain('total_order_amount')
    } finally {
      wrapper.unmount()
    }
  })
})
