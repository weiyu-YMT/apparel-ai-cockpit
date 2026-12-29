import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as riskApi from '@/api/riskCompliance'
import * as visualPackagesApi from '@/api/visualPackages'
import VisualColorFidelityPane from '@/components/VisualColorFidelityPane.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import RiskComplianceView from '@/views/RiskComplianceView.vue'
import VisualPackageView from '@/views/VisualPackageView.vue'

function makeDesignerUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 310,
    username: 'senior_designer',
    name: '资深视觉设计师',
    dept_code: 'VISUAL',
    dept_name: '视觉组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_DESIGNER'],
    managed_channels: [],
    perm_codes: [
      'cockpit:alerts:read',
      'product:spu:read',
      'visual:package:read',
      'visual:package:write',
      'visual:white_bg:run',
      'visual:white_bg:audit',
      'visual:banner:patrol',
      'ops:listing:read',
      'ops:price:read',
      'ops:patrol:scan',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeVisualDetail(
  overrides: Partial<visualPackagesApi.VisualPackageDetail> = {},
): visualPackagesApi.VisualPackageDetail {
  return {
    package_id: 51,
    spu_id: 88,
    spu_code: 'SPU-2026AW-088',
    spu_name: '冬季纯羊绒双面呢大衣',
    master_status: 'VALIDATED_ACTIVE',
    package_version: 1,
    is_current: true,
    package_complete_status: 'COMPLETE',
    is_complete: true,
    main_1x1_ok: true,
    main_3x4_ok: true,
    white_bg_ok: true,
    skc_colors_ok: true,
    detail_slices_ok: true,
    has_size_chart_slice: true,
    missing_skc_colors: [],
    missing_slots: [],
    slot_issues: [],
    main_1x1_cnt: 3,
    main_3x4_cnt: 2,
    white_bg_cnt: 1,
    skc_color_cnt: 2,
    required_skc_cnt: 2,
    detail_slices_cnt: 5,
    color_audit_status: 'UNAUDITED',
    white_bg_route_mode: 'PENDING',
    raw_sha256_hash: null,
    raw_archive_cnt: 0,
    measured_delta_e: null,
    texture_ssim_score: null,
    max_delta_e: '2.50',
    min_texture_ssim: '0.9800',
    version: 1,
    updated_at: '2026-12-25T10:00:00+08:00',
    main_1x1_urls_json: [{ url: 'https://oss.local/biz-assets/1x1.jpg' }],
    main_3x4_urls_json: [{ url: 'https://oss.local/biz-assets/3x4.jpg' }],
    white_bg_urls_json: { main: 'https://oss.local/biz-assets/wb.png' },
    skc_color_imgs_json: { 驼色: 'https://oss.local/biz-assets/camel.jpg' },
    detail_slices_json: [{ url: 'https://oss.local/biz-assets/d1.jpg' }],
    required_skc_map: { CAM: '驼色' },
    raw_archive_urls_json: [],
    lighting_benchmark_json: {
      color_temp_k: 5500,
      exposure_ev: '0.00',
      color_family: '驼色羊绒',
      max_delta_e: '2.50',
      min_texture_ssim: '0.9800',
    },
    ...overrides,
  }
}

describe('DEV-026 PAGE-008 原图WORM留档/色差叠影审核 (API-018/019) & PAGE-010 海报死链巡检 (API-025)', () => {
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

  it('PAGE-008 ARCHIVE_RAW: 未留档原图触发 42213 前置红线拦截并锁定放行；抽屉上传原图后右上角展示「原图已锁定 ⓘ」气泡', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    let currentDetail = makeVisualDetail({ raw_sha256_hash: null, raw_archive_cnt: 0 })
    vi.spyOn(visualPackagesApi, 'listVisualPackages').mockImplementation(async () => ({
      total: 1,
      page: 1,
      page_size: 20,
      records: [currentDetail],
    }))
    vi.spyOn(visualPackagesApi, 'getVisualPackageDetail').mockImplementation(
      async () => currentDetail,
    )

    vi.spyOn(visualPackagesApi, 'runWhiteBgPipeline').mockRejectedValueOnce(
      new ApiBizError({
        httpStatus: 422,
        code: BIZ_ERROR_CODES.MISSING_RAW_VAULT_HASH,
        message: '未归档实拍原图禁止执行白底图处理(原28条红线)',
        traceId: 'tr-42213',
      }),
    )

    const shaHex = 'a1b2c3d4e5f67890abcdef1234567890a1b2c3d4e5f67890abcdef1234567890'
    const archiveSpy = vi
      .spyOn(visualPackagesApi, 'archiveRawPhotoUpload')
      .mockImplementationOnce(async () => {
        currentDetail = makeVisualDetail({
          raw_sha256_hash: shaHex,
          raw_archive_cnt: 1,
          raw_archive_urls_json: [
            { raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png', sha256: shaHex },
          ],
          version: 2,
        })
        return {
          api_id: 'API-018',
          action: 'ARCHIVE_RAW',
          package_id: 51,
          spu_code: 'SPU-2026AW-088',
          raw_version: 1,
          raw_sha256: shaHex,
          raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png',
          raw_archive_urls_json: currentDetail.raw_archive_urls_json ?? [],
          route_mode: 'PENDING',
          white_bg_route_mode: 'PENDING',
          output_white_bg_urls: {},
          color_delta_e: null,
          texture_ssim: null,
          degraded_to_manual: false,
          version: 2,
          audit_log_id: 910,
          operated_at: '2026-12-25T14:00:00+08:00',
        }
      })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/visual/packages')
    await router.isReady()

    const wrapper = mount(VisualPackageView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="visual-color-fidelity-pane"]').exists()).toBe(true)
      })

      // 1. 未归档实拍原图时：展示缺失前置提示 + 锁定【通过保真审核】按钮
      expect(wrapper.find('[data-testid="raw-missing-badge"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="raw-prereq-warning"]').exists()).toBe(true)
      const passBtn = wrapper.find('[data-testid="audit-pass-btn"]').element as HTMLButtonElement
      expect(passBtn.disabled).toBe(true)

      // 2. 打开「素材与裁切库」抽屉，直接触发白底图流水线 -> 展示 42213 前置红线拦截提示
      await wrapper.find('[data-testid="open-studio-assets-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="run-white-bg-btn"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="visual-42213-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="visual-42213-banner"]').text()).toContain('42213')

      // 3. 在抽屉内上传实拍原图至 raw-vault -> 右上角「原图已锁定 ⓘ」气泡内收纳指纹与归档位置
      const fidelityPane = wrapper.findComponent(VisualColorFidelityPane)
      const fakeRawFile = new File([new Uint8Array([137, 80, 78, 71])], 'studio_raw.png', {
        type: 'image/png',
      })
      fidelityPane.vm.selectedRawFile = fakeRawFile
      await wrapper.find('[data-testid="archive-raw-upload-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(archiveSpy).toHaveBeenCalledWith('SPU-2026AW-088', fakeRawFile, 1)
        expect(wrapper.find('[data-testid="raw-lock-popover-trigger"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="raw-lock-popover-trigger"]').text()).toContain('原图已锁定')
      expect(wrapper.find('[data-testid="raw-sha256-badge"]').text()).toContain('a1b2c3d4e5f6')
      expect(wrapper.find('[data-testid="raw-vault-url-text"]').text()).toContain(
        's3://raw-vault/SPU-2026AW-088/v1_raw.png',
      )
      expect(wrapper.text()).not.toContain('unit_cost_price')
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-008 API-019: 叠影滑块/卷帘分屏切换、ΔE>2.50 强锁放行按钮、触发 CHK-032 红灯工单、42214、degraded_to_manual 与普通素材专员 RBAC 拦截', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const archivedDetail = makeVisualDetail({
      raw_sha256_hash: 'deadbeef1234567890abcdef1234567890abcdef1234567890abcdef12345678',
      raw_archive_cnt: 1,
      raw_archive_urls_json: [
        { raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png' },
      ],
      version: 2,
    })

    const auditSpy = vi
      .spyOn(visualPackagesApi, 'runVisualColorAudit')
      .mockResolvedValueOnce({
        api_id: 'API-019',
        mode: 'SET_BENCHMARK',
        package_id: 51,
        spu_code: 'SPU-2026AW-088',
        color_audit_status: 'UNAUDITED',
        lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
        max_delta_e: '2.50',
        min_texture_ssim: '0.9800',
        delta_e_measured: null,
        texture_ssim_score: null,
        delta_e_exceeded: false,
        ssim_below_min: false,
        fast_pass_locked: false,
        degraded_to_manual: false,
        manual_checklist: [],
        alert_ticket_no: null,
        version: 3,
        audit_log_id: 920,
        operated_at: '2026-12-25T14:05:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-019',
        mode: 'AUDIT_IMAGE',
        package_id: 51,
        spu_code: 'SPU-2026AW-088',
        color_audit_status: 'UNAUDITED',
        lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
        max_delta_e: '2.50',
        min_texture_ssim: '0.9800',
        delta_e_measured: '5.42',
        texture_ssim_score: '0.9410',
        delta_e_exceeded: true,
        ssim_below_min: true,
        fast_pass_locked: true,
        degraded_to_manual: false,
        manual_checklist: [],
        alert_ticket_no: null,
        version: 3,
        audit_log_id: 921,
        operated_at: '2026-12-25T14:06:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-019',
        mode: 'AUDIT_IMAGE',
        package_id: 51,
        spu_code: 'SPU-2026AW-088',
        color_audit_status: 'REJECTED_RED_ALERT',
        lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
        max_delta_e: '2.50',
        min_texture_ssim: '0.9800',
        delta_e_measured: '5.42',
        texture_ssim_score: '0.9410',
        delta_e_exceeded: true,
        ssim_below_min: true,
        fast_pass_locked: true,
        degraded_to_manual: true,
        manual_checklist: ['人工 200% 放大核对羊绒肌理是否被重绘'],
        alert_ticket_no: 'ALT-CHK032-901',
        version: 4,
        audit_log_id: 922,
        operated_at: '2026-12-25T14:07:00+08:00',
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.DELTA_E_EXCEEDED,
          message: '色差ΔE超基准且无主管特批说明禁止直接标记PASS',
          traceId: 'tr-42214',
        }),
      )

    const wrapper = mount(VisualColorFidelityPane, {
      attachTo: document.body,
      props: { detail: archivedDetail },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      // 1. 叠影滑块透明度与左右卷帘分屏切换
      const opacitySlider = wrapper.find('[data-testid="overlay-opacity-slider"]')
      await opacitySlider.setValue('75')
      expect(wrapper.find('[data-testid="overlay-candidate-layer"]').attributes('style')).toContain(
        'opacity: 0.75',
      )

      await wrapper.find('[data-testid="compare-mode-split"]').trigger('click')
      const splitSlider = wrapper.find('[data-testid="split-curtain-slider"]')
      await splitSlider.setValue('35')
      expect(wrapper.find('[data-testid="split-candidate-layer"]').attributes('style')).toContain(
        'inset(0 0 0 35%)',
      )

      // 2. 光影基准配置保存 (SET_BENCHMARK)
      await wrapper.find('[data-testid="toggle-benchmark-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="save-benchmark-btn"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="save-benchmark-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(auditSpy).toHaveBeenCalledTimes(1)
      })
      expect(auditSpy.mock.calls[0]?.[0]).toEqual(
        expect.objectContaining({
          mode: 'SET_BENCHMARK',
          package_id: 51,
          spu_code: 'SPU-2026AW-088',
          max_delta_e: '2.50',
          version: 2,
        }),
      )

      // 3. 测算返回 ΔE=5.42 (>2.50) & SSIM=0.9410 (<0.98) -> 红灯超标横幅 + 强锁【通过保真审核】按钮
      await wrapper.find('[data-testid="audit-evaluate-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="color-fidelity-violation-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="metric-delta-e"]').text()).toContain('5.42')
      expect(wrapper.find('[data-testid="metric-texture-ssim"]').text()).toContain('0.9410')
      const passBtn = wrapper.find('[data-testid="audit-pass-btn"]').element as HTMLButtonElement
      expect(passBtn.disabled).toBe(true)

      // 4. 退回重修并触发 CHK-032 红灯工单 + degraded_to_manual 人工核对清单
      wrapper.vm.auditComment = '驼色偏白且袖口纹理糊化，退回设计师重修'
      await wrapper.find('[data-testid="audit-reject-red-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="chk032-ticket-badge"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="chk032-ticket-badge"]').text()).toContain('ALT-CHK032-901')
      expect(wrapper.find('[data-testid="color-degraded-manual-box"]').text()).toContain(
        '人工 200% 放大核对羊绒肌理是否被重绘',
      )

      // 5. 直接调用后端返回 42214 -> 精准渲染 42214 横幅
      await wrapper.vm.handleAuditDecision('PASS')
      await nextTick()
      expect(wrapper.find('[data-testid="visual-42214-banner"]').text()).toContain('42214')

      // 6. 切换为普通素材专员 (ROLE_ASSET_SPEC，无 visual:white_bg:audit) -> 隐藏审核按钮展示只读提示
      authStore.user = makeDesignerUser({
        roles: ['ROLE_ASSET_SPEC'],
        perm_codes: ['visual:package:read', 'visual:package:write'],
      })
      await nextTick()
      expect(wrapper.find('[data-testid="audit-pass-btn"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="audit-role-readonly-hint"]').exists()).toBe(true)
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-010 线上巡店 -> 首页海报检测: 四渠道首页海报死链巡检触发 CHK-017、反爬降级渲染《视觉装修岗每日巡店打卡单》且零成本泄漏', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    vi.spyOn(riskApi, 'listPriceLedger').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 20,
      records: [],
    })

    const deadBanner: riskApi.BannerPatrolItem = {
      id: 2,
      channel_code: 'TMALL',
      shop_code: 'TMALL-MAIN',
      slot_code: 'HOME_HERO_01',
      banner_img_url: 'https://oss.local/biz-assets/hero01.jpg',
      target_jump_url: 'https://detail.tmall.com/item.htm?id=dead404',
      expected_spu_id: 88,
      expected_spu_code: 'SPU-2026AW-088',
      expected_topic_keyword: '双面呢大衣',
      is_online: true,
      last_http_status: 404,
      patrol_result: 'DEAD_LINK',
      last_patrol_at: '2026-12-25T09:05:00+08:00',
      degraded_to_manual: false,
      version: 2,
      updated_at: '2026-12-25T09:05:00+08:00',
    }
    const antiBotBanner: riskApi.BannerPatrolItem = {
      id: 3,
      channel_code: 'DOUYIN',
      shop_code: 'DY-MAIN',
      slot_code: 'HOME_HERO_02',
      banner_img_url: 'https://oss.local/biz-assets/hero02.jpg',
      target_jump_url: 'https://haohuo.jinritemai.com/views/product/item2?id=999',
      expected_spu_id: 89,
      expected_spu_code: 'SPU-2026AW-089',
      expected_topic_keyword: '羊绒衫',
      is_online: true,
      last_http_status: 403,
      patrol_result: 'OK',
      last_patrol_at: '2026-12-25T09:05:00+08:00',
      degraded_to_manual: true,
      version: 1,
      updated_at: '2026-12-25T09:05:00+08:00',
    }

    vi.spyOn(riskApi, 'listRiskBanners').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      records: [deadBanner, antiBotBanner],
    })

    const patrolSpy = vi.spyOn(riskApi, 'runRiskPatrolScan').mockResolvedValue({
      api_id: 'API-025',
      job_id: 'JOB-BANNER-20261225',
      dry_run: false,
      scanned_cnt: 2,
      hit_summary: { HIGH: 0, MEDIUM: 1, LOW: 0 },
      hit_details: [
        {
          rule_code: 'CHK-017',
          severity_level: 'MEDIUM',
          scope: 'BANNER_LINK',
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          evidence_snippet: '首页坑位 HOME_HERO_01 跳转返回 HTTP 404 死链',
          matched_terms: [],
          replacements: {},
          suggested_fix: '立即通知视觉装修岗更换有效落地页链接',
          ticket_id: 817,
          ticket_no: 'ALT-CHK017-01',
        },
      ],
      sanitized_text: null,
      banner_degraded_to_manual: true,
      banner_patrol_results: [deadBanner, antiBotBanner],
      manual_banner_checklist: [
        {
          banner_id: 3,
          channel_code: 'DOUYIN',
          shop_code: 'DY-MAIN',
          slot_code: 'HOME_HERO_02',
          target_jump_url: antiBotBanner.target_jump_url,
          expected_spu_code: 'SPU-2026AW-089',
          reason: '抖音平台返回 HTTP 403 反爬拦截，降级为人工核验',
          checklist_title: '视觉装修岗每日巡店打卡单',
        },
      ],
      audit_log_id: 930,
      operated_at: '2026-12-25T09:05:10+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/risk/compliance')
    await router.isReady()

    const wrapper = mount(RiskComplianceView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      // 切换至线上巡店 -> 首页海报检测
      wrapper.vm.activeTab = 'bannerPatrol'
      await nextTick()

      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="banner-patrol-panel"]').exists()).toBe(true)
        expect(wrapper.find('[data-testid="banner-http-2"]').exists()).toBe(true)
      })

      expect(wrapper.find('[data-testid="banner-http-2"]').text()).toContain('HTTP 404')
      expect(wrapper.find('[data-testid="banner-result-2"]').text()).toContain('链接失效')

      // 触发即时 BANNER_LINK 巡检 -> 展示 CHK-017 工单 + 反爬降级《视觉装修岗每日巡店打卡单》
      await wrapper.find('[data-testid="run-banner-patrol-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(patrolSpy).toHaveBeenCalledWith(
          expect.objectContaining({ scan_scopes: ['BANNER_LINK'] }),
        )
        expect(wrapper.find('[data-testid="chk017-ticket-badge"]').exists()).toBe(true)
      })

      expect(wrapper.find('[data-testid="chk017-ticket-badge"]').text()).toContain('ALT-CHK017-01')
      expect(wrapper.find('[data-testid="banner-manual-checklist-card"]').text()).toContain(
        '《视觉装修岗每日巡店打卡单》',
      )
      expect(wrapper.find('[data-testid="manual-banner-item-3"]').text()).toContain('HOME_HERO_02')

      // RULE-036 零成本字段泄漏
      expect(wrapper.text()).not.toContain('unit_cost_price')
      expect(wrapper.text()).not.toContain('settlement_terms_json')
    } finally {
      wrapper.unmount()
    }
  })

  it('回归防 40901 死锁：同款 SPU 依次 SET_BENCHMARK(v1->v2) -> ARCHIVE_RAW(v2->v3) -> measureUploadWhiteBg 必须携带最新 version=3，且 props.detail 升版清除旧缓存', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const initialDetail = makeVisualDetail({ version: 1, raw_sha256_hash: null })

    const auditSpy = vi.spyOn(visualPackagesApi, 'runVisualColorAudit').mockResolvedValueOnce({
      api_id: 'API-019',
      mode: 'SET_BENCHMARK',
      package_id: 51,
      spu_code: 'SPU-2026AW-088',
      color_audit_status: 'UNAUDITED',
      lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
      max_delta_e: '2.50',
      min_texture_ssim: '0.9800',
      delta_e_measured: '6.10',
      texture_ssim_score: '0.9100',
      delta_e_exceeded: true,
      ssim_below_min: true,
      fast_pass_locked: true,
      degraded_to_manual: false,
      manual_checklist: [],
      alert_ticket_no: null,
      version: 2,
      audit_log_id: 940,
      operated_at: '2026-12-25T15:00:00+08:00',
    })

    const shaHex = 'f0e1d2c3b4a5968778695a4b3c2d1e0ff0e1d2c3b4a5968778695a4b3c2d1e0f'
    const archiveSpy = vi.spyOn(visualPackagesApi, 'archiveRawPhotoUpload').mockResolvedValueOnce({
      api_id: 'API-018',
      action: 'ARCHIVE_RAW',
      package_id: 51,
      spu_code: 'SPU-2026AW-088',
      raw_version: 1,
      raw_sha256: shaHex,
      raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png',
      raw_archive_urls_json: [{ raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png' }],
      route_mode: 'PENDING',
      white_bg_route_mode: 'PENDING',
      output_white_bg_urls: {},
      color_delta_e: null,
      texture_ssim: null,
      degraded_to_manual: false,
      version: 3,
      audit_log_id: 941,
      operated_at: '2026-12-25T15:01:00+08:00',
    })

    const measureSpy = vi.spyOn(visualPackagesApi, 'measureUploadWhiteBg').mockResolvedValueOnce({
      api_id: 'API-019',
      mode: 'AUDIT_IMAGE',
      package_id: 51,
      spu_code: 'SPU-2026AW-088',
      color_audit_status: 'UNAUDITED',
      lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
      max_delta_e: '2.50',
      min_texture_ssim: '0.9800',
      delta_e_measured: '1.10',
      texture_ssim_score: '0.9960',
      delta_e_exceeded: false,
      ssim_below_min: false,
      fast_pass_locked: false,
      degraded_to_manual: false,
      manual_checklist: [],
      alert_ticket_no: null,
      version: 4,
      audit_log_id: 942,
      operated_at: '2026-12-25T15:02:00+08:00',
    })

    const wrapper = mount(VisualColorFidelityPane, {
      attachTo: document.body,
      props: { detail: initialDetail },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      // Step 1: 打开基准与裁切抽屉 -> SET_BENCHMARK v1 -> v2
      await wrapper.find('[data-testid="toggle-benchmark-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="save-benchmark-btn"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="save-benchmark-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(auditSpy).toHaveBeenCalledTimes(1)
      })
      expect(auditSpy.mock.calls[0]?.[0]?.version).toBe(1)

      // Step 2: ARCHIVE_RAW v2 -> v3（应携带 version=2 并清除旧 v2 lastAuditResp，不滞留旧指标）
      const rawFile = new File([new Uint8Array([1, 2, 3])], 'raw.png', { type: 'image/png' })
      wrapper.vm.selectedRawFile = rawFile
      await wrapper.find('[data-testid="archive-raw-upload-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(archiveSpy).toHaveBeenCalledWith('SPU-2026AW-088', rawFile, 2)
      })
      expect(wrapper.find('[data-testid="color-fidelity-violation-banner"]').exists()).toBe(false)

      // Step 3: measureUploadWhiteBg 必须发送最新 version=3
      const wbFile = new File([new Uint8Array([4, 5, 6])], 'wb.png', { type: 'image/png' })
      wrapper.vm.selectedWhiteBgFile = wbFile
      await wrapper.find('[data-testid="measure-upload-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(measureSpy).toHaveBeenCalledTimes(1)
      })
      expect(measureSpy.mock.calls[0]?.[1]?.version).toBe(3)

      // Step 4: 父组件经 API-017 升版 props.detail 至 v5 -> 自动清除旧 v4 缓存并跟踪 v5
      await wrapper.setProps({
        detail: makeVisualDetail({
          version: 5,
          raw_sha256_hash: shaHex,
          raw_archive_cnt: 1,
          measured_delta_e: null,
          texture_ssim_score: null,
        }),
      })
      await nextTick()
      expect(wrapper.vm.lastAuditResp).toBeNull()
      expect(wrapper.vm.lastPipelineResp).toBeNull()
    } finally {
      wrapper.unmount()
    }
  })
})
