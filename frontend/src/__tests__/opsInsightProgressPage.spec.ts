import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as opsApi from '@/api/opsInsightProgress'
import OpsReviewClusterPanel from '@/components/OpsReviewClusterPanel.vue'
import OpsWorkProgressPanel from '@/components/OpsWorkProgressPanel.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import OpsInsightAndProgressView from '@/views/OpsInsightAndProgressView.vue'

function makeOpsUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 240,
    username: 'ops_channel_01',
    name: '抖音运营专员',
    dept_code: 'OPS',
    dept_name: '运营组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_OPS_CHANNEL'],
    managed_channels: ['DOUYIN', 'TMALL', 'WECHAT_VIDEO'],
    perm_codes: [
      'cockpit:alerts:read',
      'ops:reviews:analyze',
      'ops:reviews:read',
      'ops:knowledge:write',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeReviewInsight(
  overrides: Partial<opsApi.ReviewClusterResponse> = {},
): opsApi.ReviewClusterResponse {
  return {
    api_id: 'API-028',
    mode: 'SELF_CLUSTER',
    insight_id: 401,
    insight_type: 'SELF_REVIEW_LOOK',
    spu_code: 'SPU-2026AW-088',
    spu_name: '冬季纯羊绒双面呢大衣',
    period_code: '2026-W52',
    channels_covered: ['DOUYIN', 'TMALL', 'WECHAT_VIDEO'],
    publish_status: 'PUBLISHED',
    version: 2,
    total_reviews_cnt: 3,
    positive_cnt: 2,
    neutral_cnt: 0,
    negative_cnt: 1,
    positive_rate_pct: '66.67',
    negative_rate_pct: '33.33',
    theme_clusters: [
      {
        theme_code: 'FABRIC',
        theme_label: '面料质感',
        total_mentions: 2,
        positive_mentions: 2,
        negative_mentions: 0,
        positive_rate_pct: '100.00',
        negative_rate_pct: '0.00',
        sample_quotes: ['双面呢面料非常顺滑保暖'],
      },
      {
        theme_code: 'SIZE',
        theme_label: '尺码版型',
        total_mentions: 1,
        positive_mentions: 0,
        negative_mentions: 1,
        positive_rate_pct: '0.00',
        negative_rate_pct: '100.00',
        sample_quotes: ['袖长偏长建议拍小一码'],
      },
    ],
    selling_points: [
      {
        tag: '羊绒手感细腻保暖',
        theme_label: '面料质感',
        mention_cnt: 2,
        channel_sources: ['DOUYIN', 'TMALL'],
        sample_quotes: ['双面呢面料非常顺滑保暖'],
      },
    ],
    buyer_pain_points: [
      {
        tag: '袖长略偏长',
        theme_label: '尺码版型',
        mention_cnt: 1,
        channel_sources: ['WECHAT_VIDEO'],
        sample_quotes: ['袖长偏长建议拍小一码'],
      },
    ],
    masked_look_imgs: [
      {
        img_url: 'https://oss.local/biz-assets/look-masked-01.jpg',
        channel_code: 'DOUYIN',
        buyer_nick_masked: '张**',
        caption_masked: '上身非常显瘦，联系 138****8888 换了 S 码',
        likes_cnt: 128,
        is_face_privacy_masked: true,
        privacy_mask_note: '人脸已自动打码脱敏',
      },
    ],
    masked_review_samples: [
      {
        review_id: 'rev-1',
        channel_code: 'DOUYIN',
        rating: 5,
        sentiment: 'POSITIVE',
        theme_tags: ['面料质感'],
        buyer_nick_masked: '张**',
        content_masked: '面料很赞，收货电话 138****8888，杭州市西湖区****',
        pii_redacted_types: ['NICK', 'PHONE', 'ADDRESS'],
        reviewed_at: '2026-12-25T10:00:00+08:00',
      },
    ],
    pii_redaction_summary: {
      masked_phone_cnt: 1,
      masked_id_cnt: 0,
      masked_address_cnt: 1,
      masked_wechat_cnt: 0,
      masked_nick_cnt: 3,
    },
    ai_action_advice: '主图与直播话术重点放大双面呢保暖卖点，尺码表增加袖长提示',
    degraded_to_manual: true,
    benchmark_diffs: [],
    audit_log_id: 901,
    operated_at: '2026-12-25T16:00:00+08:00',
    ...overrides,
  }
}

describe('DEV-028 PAGE-012 三渠道评价脱敏聚类 (API-028) & 周月工作进度 CHK-013 汇报 (API-029)', () => {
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

  it('Tab 1 (REQ-032): 渲染三渠道聚类图/卖点痛点/打码买家秀/脱敏手机号与昵称、AI降级徽标及 .xlsx 42202 行级报错', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-review'
    authStore.user = makeOpsUser()

    const insight = makeReviewInsight()
    vi.spyOn(opsApi, 'listReviewInsights').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      records: [insight],
    })
    const importSpy = vi.spyOn(opsApi, 'importReviewsExcel').mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.EXCEL_TEMPLATE_INVALID,
        message: 'Excel 第 2 行 channel_code 不合法',
        traceId: 'tr-42202',
        data: {
          errors: [
            {
              row_index: 2,
              column_name: 'channel_code',
              raw_value: 'INVALID',
              error_msg: '仅支持 DOUYIN / TMALL / WECHAT_VIDEO / XIAOHONGSHU',
            },
          ],
        },
      }),
    )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/insight-progress')
    await router.isReady()

    const wrapper = mount(OpsInsightAndProgressView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="selling-pain-list-card"]').exists()).toBe(true)
      })

      // 1. 卖点与痛点、AI 超时降级徽标、跨页流转入口、切换子页签查看打码买家秀与脱敏原评 (0 明文手机号 & 0 成本字段)
      expect(wrapper.find('[data-testid="selling-pain-list-card"]').text()).toContain(
        '羊绒手感细腻保暖',
      )
      expect(wrapper.find('[data-testid="selling-pain-list-card"]').text()).toContain('袖长略偏长')
      expect(wrapper.find('[data-testid="flow-to-product-size"]').text()).toContain('去优化主档尺码')
      expect(wrapper.find('[data-testid="flow-to-cs-script"]').text()).toContain('沉淀客服话术')
      expect(wrapper.find('[data-testid="review-degraded-badge"]').exists()).toBe(true)

      await wrapper.find('[data-testid="review-subtab-samples"]').trigger('click')
      await nextTick()
      expect(wrapper.find('[data-testid="look-privacy-badge"]').text()).toContain('人脸隐私已打码')
      expect(wrapper.find('[data-testid="masked-reviews-table"]').text()).toContain('138****8888')
      expect(wrapper.find('[data-testid="masked-reviews-table"]').text()).toContain('张**')
      expect(wrapper.find('[data-testid="pii-redaction-summary-card"]').text()).toContain('手机 1')
      expect(wrapper.text()).not.toContain('unit_cost_price')
      expect(wrapper.text()).not.toContain('settlement_terms_json')

      // 2. 验证 Excel 42202 行级报错返回结构，且绝不把列表搜索词 filters.keyword 当作 spu_code 覆盖传入 (防误触 42218)
      const tab1 = wrapper.findComponent(OpsReviewClusterPanel)
      tab1.vm.filters.keyword = '羊绒大衣'
      const badFile = new File([new Uint8Array([1, 2])], 'bad.xlsx')
      const outcome = await tab1.vm.uploadReviewsExcel(badFile)
      expect(importSpy).toHaveBeenCalledWith(badFile, { period_code: undefined })
      expect(importSpy.mock.calls[0]?.[1]).not.toHaveProperty('spu_code')
      expect(outcome.errors).toHaveLength(1)
      expect(outcome.errors[0]?.row_index).toBe(2)
      expect(outcome.errors[0]?.column_name).toBe('channel_code')
    } finally {
      wrapper.unmount()
    }
  })

  it('Tab 2 (REQ-043 / CHK-013): 未完成原因 <10 字实时标红警告并触发 CHK-013 黄灯，补齐 >=10 字合规提交且带 version 40901 回调', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-ops-progress'
    authStore.user = makeOpsUser()

    vi.spyOn(opsApi, 'listReviewInsights').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })

    const existingRecord: opsApi.WorkProgressRecordItem = {
      record_id: 601,
      record_code: 'PRG-2026W52-01',
      period_type: 'WEEKLY',
      period_code: '2026-W52',
      channel_code: 'DOUYIN',
      title: '2026-W52 抖音周工作汇报',
      owner_user_id: 240,
      owner_name: '抖音运营专员',
      status: 'ABNORMAL_UNEXPLAINED',
      version: 2,
      total_tasks_cnt: 2,
      completed_tasks_cnt: 1,
      unfinished_tasks_cnt: 1,
      completion_rate: '50.00',
      unexplained_unfinished_cnt: 1,
      chk013_ticket_no: 'ALT-CHK013-01',
      tasks: [
        {
          task_id: 't1',
          task_title: '完成5款冬季大衣短视频测款',
          completion_status: 'UNFINISHED',
          result_summary: '完成3款',
          unfinished_reason: '样衣未到',
          unfinished_reason_char_cnt: 4,
          is_reason_valid: false,
          next_action_plan: '催样衣',
        },
      ],
      content_markdown: '',
      updated_at: '2026-12-25T18:00:00+08:00',
    }

    vi.spyOn(opsApi, 'listWorkProgress').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      min_reason_len: 10,
      summary: {
        total_reports: 1,
        submitted_cnt: 0,
        abnormal_unexplained_cnt: 1,
        draft_cnt: 0,
        avg_completion_rate: '50.00',
      },
      records: [existingRecord],
    })

    const operateSpy = vi
      .spyOn(opsApi, 'operateTeamProgressOrKnowledge')
      .mockResolvedValueOnce({
        api_id: 'API-029',
        domain: 'WORK_PROGRESS',
        action: 'SUBMIT',
        record_id: 601,
        record_code: 'PRG-2026W52-01',
        period_type: 'WEEKLY',
        period_code: '2026-W52',
        channel_code: 'DOUYIN',
        title: '2026-W52 抖音周工作汇报',
        owner_user_id: 240,
        owner_name: '抖音运营专员',
        status: 'ABNORMAL_UNEXPLAINED',
        version: 3,
        min_reason_len: 10,
        total_tasks_cnt: 1,
        completed_tasks_cnt: 0,
        unfinished_tasks_cnt: 1,
        completion_rate: '0.00',
        unexplained_unfinished_cnt: 1,
        tasks: existingRecord.tasks,
        content_markdown: '',
        generated_tickets: ['ALT-CHK013-02'],
        patrolled_records: [],
        knowledge_items: [],
        audit_log_id: 951,
        operated_at: '2026-12-25T19:00:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-029',
        domain: 'WORK_PROGRESS',
        action: 'SUBMIT',
        record_id: 601,
        record_code: 'PRG-2026W52-01',
        period_type: 'WEEKLY',
        period_code: '2026-W52',
        channel_code: 'DOUYIN',
        title: '2026-W52 抖音周工作汇报',
        owner_user_id: 240,
        owner_name: '抖音运营专员',
        status: 'SUBMITTED',
        version: 4,
        min_reason_len: 10,
        total_tasks_cnt: 1,
        completed_tasks_cnt: 0,
        unfinished_tasks_cnt: 1,
        completion_rate: '0.00',
        unexplained_unfinished_cnt: 0,
        tasks: [
          {
            ...existingRecord.tasks[0]!,
            unfinished_reason: '因供应商双面呢面料延期到样两天已协调周日补拍完成上线',
            unfinished_reason_char_cnt: 25,
            is_reason_valid: true,
          },
        ],
        content_markdown: '',
        generated_tickets: [],
        patrolled_records: [],
        knowledge_items: [],
        audit_log_id: 952,
        operated_at: '2026-12-25T19:10:00+08:00',
      })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/insight-progress')
    await router.isReady()

    const wrapper = mount(OpsInsightAndProgressView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      wrapper.vm.activeTab = 'progress'
      await nextTick()

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="row-chk013-ticket-601"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="row-chk013-ticket-601"]').text()).toContain('ALT-CHK013-01')

      // 1. 打开编辑抽屉 -> 4 字短原因实时触发红字计数与 short-reason-live-warning
      await wrapper.find('[data-testid="edit-progress-btn-601"]').trigger('click')
      await nextTick()
      expect(document.body.querySelector('[data-testid="short-reason-live-warning"]')).not.toBeNull()
      expect(
        document.body.querySelector('[data-testid="task-reason-counter-0"]')?.textContent,
      ).toContain('4/10')

      // 提交短原因 -> 返回 CHK-013 黄灯工单且透传顶层 version=2 + 40901 回调
      document.body.querySelector<HTMLButtonElement>('[data-testid="submit-progress-btn"]')?.click()
      await vi.waitFor(() => {
        expect(operateSpy).toHaveBeenCalledTimes(1)
        expect(wrapper.find('[data-testid="chk013-ticket-badge"]').exists()).toBe(true)
      })
      expect(operateSpy.mock.calls[0]?.[0]?.version).toBe(2)
      expect(operateSpy.mock.calls[0]?.[1]).toEqual(
        expect.objectContaining({
          onConflictResolved: expect.any(Function),
          onConflictAdopted: expect.any(Function),
        }),
      )
      expect(wrapper.find('[data-testid="chk013-ticket-badge"]').text()).toContain('ALT-CHK013-02')

      // 2. 补足 >=10 字详细原因 -> 实时变绿达标，无短原因警告，合规提交
      await wrapper.find('[data-testid="edit-progress-btn-601"]').trigger('click')
      await nextTick()
      const tab2 = wrapper.findComponent(OpsWorkProgressPanel)
      tab2.vm.editorForm.tasks[0]!.unfinished_reason =
        '因供应商双面呢面料延期到样两天已协调周日补拍完成上线'
      await nextTick()
      expect(document.body.querySelector('[data-testid="short-reason-live-warning"]')).toBeNull()
      expect(
        document.body.querySelector('[data-testid="task-reason-counter-0"]')?.textContent,
      ).toContain('已达标')

      document.body.querySelector<HTMLButtonElement>('[data-testid="submit-progress-btn"]')?.click()
      await vi.waitFor(() => {
        expect(operateSpy).toHaveBeenCalledTimes(2)
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('路由守卫 RBAC: 放行 ROLE_OPS_CHANNEL / ROLE_PROD_SPEC(只读隐藏Tab2与写入按钮) 访问 /ops/insight-progress，拦截 ROLE_WAREHOUSE_QC 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-prod-ro'
    authStore.user = makeOpsUser({
      user_id: 245,
      username: 'prod_spec',
      dept_code: 'PROD',
      roles: ['ROLE_PROD_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'ops:reviews:read'],
    })

    vi.spyOn(opsApi, 'listReviewInsights').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })
    const progressSpy = vi.spyOn(opsApi, 'listWorkProgress')

    const router = createAppRouter(createMemoryHistory())
    await router.push('/ops/insight-progress')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/ops/insight-progress')

    const wrapper = mount(OpsInsightAndProgressView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })
    try {
      await nextTick()
      // 只读角色无法看到导入/录入按钮，也看不到 Tab 2 进度填报
      expect(wrapper.find('[data-testid="open-review-submit-btn"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="ops-work-progress-panel"]').exists()).toBe(false)
      expect(progressSpy).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }

    // 仓库质检无 PAGE-012 权限 -> 重定向至 /403
    authStore.user = makeOpsUser({
      user_id: 250,
      username: 'wh_qc',
      dept_code: 'WAREHOUSE',
      roles: ['ROLE_WAREHOUSE_QC'],
      perm_codes: ['cockpit:alerts:read', 'ops:inventory:read'],
    })
    const blockedRouter = createAppRouter(createMemoryHistory())
    await blockedRouter.push('/ops/insight-progress')
    await blockedRouter.isReady()
    expect(blockedRouter.currentRoute.value.path).toBe('/403')
  })
})
