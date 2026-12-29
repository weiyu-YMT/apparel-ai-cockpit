import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import { ApiBizError, BIZ_ERROR_CODES } from '@/api/http'
import * as visualPackagesApi from '@/api/visualPackages'
import ImageOverlayCompare from '@/components/ImageOverlayCompare.vue'
import VisualColorFidelityPane from '@/components/VisualColorFidelityPane.vue'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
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
      'ops:listing:read',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeVisualDetail(
  overrides: Partial<visualPackagesApi.VisualPackageDetail> = {},
): visualPackagesApi.VisualPackageDetail {
  return {
    package_id: 61,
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
    white_bg_cnt: 4,
    skc_color_cnt: 2,
    required_skc_cnt: 2,
    detail_slices_cnt: 5,
    color_audit_status: 'UNAUDITED',
    white_bg_route_mode: 'PENDING',
    raw_sha256_hash: 'a1b2c3d4e5f67890abcdef1234567890a1b2c3d4e5f67890abcdef1234567890',
    raw_archive_cnt: 1,
    measured_delta_e: null,
    texture_ssim_score: null,
    max_delta_e: '2.50',
    min_texture_ssim: '0.9800',
    craft_complexity_tag: 'REGULAR',
    routing_reason: null,
    ssim_circuit_broken: false,
    bg_pure_white_ok: false,
    bg_corner_rgb: null,
    aligned_master_preview_path: null,
    version: 2,
    updated_at: '2026-12-25T16:00:00+08:00',
    main_1x1_urls_json: [{ url: 'https://oss.local/biz-assets/1x1.jpg' }],
    main_3x4_urls_json: [{ url: 'https://oss.local/biz-assets/3x4.jpg' }],
    white_bg_urls_json: {},
    skc_color_imgs_json: { 驼色: 'https://oss.local/biz-assets/camel.jpg' },
    detail_slices_json: [{ url: 'https://oss.local/biz-assets/d1.jpg' }],
    required_skc_map: { CAM: '驼色' },
    raw_archive_urls_json: [
      { raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png', sha256: 'a1b2c3d4' },
    ],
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

const SAMPLE_FOUR_CROPS: visualPackagesApi.WhiteBgGeneratedCrop[] = [
  {
    crop_key: 'tmall_white_bg_800',
    label: '天猫纯白底主图',
    platform_hint: '天猫 / 800×800',
    width: 800,
    height: 800,
    url: 's3://biz-assets/white-bg/SPU-2026AW-088/tmall_white_bg_800.png',
    preview_path: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/tmall_white_bg_800',
    bg_corner_rgb: [255, 255, 255],
    bg_pure_white_ok: true,
    size_bytes: 184320,
  },
  {
    crop_key: 'square_1_1_800',
    label: '通用 1:1 方形白底',
    platform_hint: '全渠道 / 800×800',
    width: 800,
    height: 800,
    url: 's3://biz-assets/white-bg/SPU-2026AW-088/square_1_1_800.png',
    preview_path: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/square_1_1_800',
    bg_corner_rgb: [255, 255, 255],
    bg_pure_white_ok: true,
    size_bytes: 176000,
  },
  {
    crop_key: 'portrait_3_4_900x1200',
    label: '竖版 3:4 白底主图',
    platform_hint: '小红书·抖音 / 900×1200',
    width: 900,
    height: 1200,
    url: 's3://biz-assets/white-bg/SPU-2026AW-088/portrait_3_4_900x1200.png',
    preview_path: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/portrait_3_4_900x1200',
    bg_corner_rgb: [255, 255, 255],
    bg_pure_white_ok: true,
    size_bytes: 248000,
  },
  {
    crop_key: 'douyin_card_800',
    label: '抖音商品卡白底',
    platform_hint: '抖音商城 / 800×800',
    width: 800,
    height: 800,
    url: 's3://biz-assets/white-bg/SPU-2026AW-088/douyin_card_800.png',
    preview_path: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/douyin_card_800',
    bg_corner_rgb: [255, 255, 255],
    bg_pure_white_ok: true,
    size_bytes: 179200,
  },
]

describe('DEV-030 PAGE-008 锁纹理零重绘白底图流水线 (API-018)、四平台预览、API-019 叠影联动与非常规人工精修队列', () => {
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

  it('常规面料款: 抽屉内执行锁纹理白底图流水线 -> 展示纯白底 RGB(255,255,255)、SSIM>=0.9800、4 平台画廊，一键载入主画布叠影比对且乐观锁版本递增不回退', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const detail = makeVisualDetail({ version: 2, craft_complexity_tag: 'REGULAR' })
    const pipelineSpy = vi.spyOn(visualPackagesApi, 'runWhiteBgPipeline').mockResolvedValueOnce({
      api_id: 'API-018',
      action: 'RUN_WHITE_BG',
      package_id: 61,
      spu_code: 'SPU-2026AW-088',
      raw_version: 1,
      raw_sha256: detail.raw_sha256_hash ?? null,
      raw_vault_url: 's3://raw-vault/SPU-2026AW-088/v1_raw.png',
      raw_archive_urls_json: detail.raw_archive_urls_json ?? [],
      route_mode: 'AI_BATCH',
      white_bg_route_mode: 'AI_BATCH',
      output_white_bg_urls: {
        tmall_white_bg_800: SAMPLE_FOUR_CROPS[0],
        square_1_1_800: SAMPLE_FOUR_CROPS[1],
        portrait_3_4_900x1200: SAMPLE_FOUR_CROPS[2],
        douyin_card_800: SAMPLE_FOUR_CROPS[3],
      },
      color_delta_e: '1.24',
      texture_ssim: '0.9920',
      degraded_to_manual: false,
      pipeline_status: 'COMPLETED',
      craft_complexity_tag: 'REGULAR',
      routing_reason: '80%常规款走确定性锁纹理白底流水线',
      bg_corner_rgb: [255, 255, 255],
      bg_pure_white_ok: true,
      ssim_circuit_broken: false,
      delta_e_exceeded: false,
      max_delta_e: '2.50',
      min_texture_ssim: '0.9800',
      aligned_master_preview_path: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/aligned_master',
      generated_crops: SAMPLE_FOUR_CROPS,
      manual_checklist: [],
      async_task_id: null,
      version: 3,
      audit_log_id: 960,
      operated_at: '2026-12-25T16:15:00+08:00',
    })

    const previewBlobSpy = vi
      .spyOn(visualPackagesApi, 'fetchWhiteBgPreviewBlobUrl')
      .mockImplementation(async (_spu, cropKey) => `blob:http://localhost/${cropKey}-088`)

    const auditSpy = vi.spyOn(visualPackagesApi, 'runVisualColorAudit').mockResolvedValueOnce({
      api_id: 'API-019',
      mode: 'AUDIT_IMAGE',
      package_id: 61,
      spu_code: 'SPU-2026AW-088',
      color_audit_status: 'APPROVED',
      lighting_benchmark_json: { max_delta_e: '2.50', min_texture_ssim: '0.9800' },
      max_delta_e: '2.50',
      min_texture_ssim: '0.9800',
      delta_e_measured: '1.24',
      texture_ssim_score: '0.9920',
      delta_e_exceeded: false,
      ssim_below_min: false,
      fast_pass_locked: false,
      degraded_to_manual: false,
      manual_checklist: [],
      alert_ticket_no: null,
      version: 4,
      audit_log_id: 961,
      operated_at: '2026-12-25T16:16:00+08:00',
    })

    const wrapper = mount(VisualColorFidelityPane, {
      attachTo: document.body,
      props: { detail },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      expect(wrapper.find('[data-testid="craft-complexity-badge"]').text()).toContain('常规面料')
      // 未执行白底图生成时，真实后端默认 bg_pure_white_ok=false / bg_corner_rgb=null 不误报红标
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').exists()).toBe(false)

      // 1. 打开「素材与裁切库」抽屉，触发锁纹理白底图生成 (version=2)
      await wrapper.find('[data-testid="open-studio-assets-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="run-white-bg-btn"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="white-bg-crop-gallery"]').exists()).toBe(true)
      })
      expect(pipelineSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          action: 'RUN_WHITE_BG',
          spu_code: 'SPU-2026AW-088',
          craft_tags: ['REGULAR'],
          async_mode: false,
          version: 2,
        }),
        expect.any(Object),
      )

      // 2. 验证纯白底 RGB(255,255,255)、核心纹理 SSIM>=0.9800、4 平台裁切卡片
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').text()).toContain('RGB(255, 255, 255)')
      expect(wrapper.find('[data-testid="texture-lock-badge"]').text()).toContain('0.9920')
      expect(wrapper.find('[data-testid="pipeline-delta-e-badge"]').text()).toContain('1.24')
      expect(wrapper.find('[data-testid="white-bg-crop-card-tmall_white_bg_800"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="white-bg-crop-card-square_1_1_800"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="white-bg-crop-card-portrait_3_4_900x1200"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="white-bg-crop-card-douyin_card_800"]').exists()).toBe(true)

      // 3. 点击一键载入主画布叠影比对 -> 拉取 aligned_master Blob 并传入 ImageOverlayCompare
      await wrapper.find('[data-testid="load-aligned-overlay-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(previewBlobSpy).toHaveBeenCalledWith('SPU-2026AW-088', 'aligned_master')
      })
      const overlayCmp = wrapper.findComponent(ImageOverlayCompare)
      expect(overlayCmp.props('candidateUrl')).toBe('blob:http://localhost/aligned_master-088')

      // 4. 40901 版本安全校验：RUN_WHITE_BG 升至 v3 后，后续 API-019 PASS 必须携带 version=3
      await wrapper.find('[data-testid="audit-pass-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(auditSpy).toHaveBeenCalledTimes(1)
      })
      expect(auditSpy.mock.calls[0]?.[0]).toEqual(
        expect.objectContaining({
          mode: 'AUDIT_IMAGE',
          audit_decision: 'PASS',
          version: 3,
        }),
      )
    } finally {
      wrapper.unmount()
    }
  })

  it('非常规工艺镂空蕾丝自动分流人工精修、SSIM<0.9800 熔断转人工并锁放行、10s 超时降级与 42213 无原图拦截', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const laceDetail = makeVisualDetail({
      package_id: 62,
      spu_code: 'SPU-2026AW-099',
      spu_name: '法式重工镂空蕾丝连衣裙',
      craft_complexity_tag: 'HOLLOW_LACE',
      version: 1,
    })

    vi.spyOn(visualPackagesApi, 'runWhiteBgPipeline')
      .mockResolvedValueOnce({
        api_id: 'API-018',
        action: 'RUN_WHITE_BG',
        package_id: 62,
        spu_code: 'SPU-2026AW-099',
        raw_version: 1,
        raw_sha256: laceDetail.raw_sha256_hash ?? null,
        raw_vault_url: 's3://raw-vault/SPU-2026AW-099/v1_raw.png',
        raw_archive_urls_json: [],
        route_mode: 'MANUAL_QUEUE',
        white_bg_route_mode: 'MANUAL_DESIGNER',
        output_white_bg_urls: {},
        color_delta_e: null,
        texture_ssim: null,
        degraded_to_manual: false,
        pipeline_status: 'ROUTED_MANUAL',
        craft_complexity_tag: 'HOLLOW_LACE',
        routing_reason: '命中非常规工艺标签 [HOLLOW_LACE]，严禁自动抠图，已分流设计师人工精修队列',
        bg_corner_rgb: null,
        bg_pure_white_ok: false,
        ssim_circuit_broken: false,
        delta_e_exceeded: false,
        generated_crops: [],
        manual_checklist: [],
        async_task_id: null,
        version: 2,
        audit_log_id: 970,
        operated_at: '2026-12-25T16:20:00+08:00',
      })
      .mockResolvedValueOnce({
        api_id: 'API-018',
        action: 'RUN_WHITE_BG',
        package_id: 62,
        spu_code: 'SPU-2026AW-099',
        raw_version: 1,
        raw_sha256: laceDetail.raw_sha256_hash ?? null,
        raw_vault_url: 's3://raw-vault/SPU-2026AW-099/v1_raw.png',
        raw_archive_urls_json: [],
        route_mode: 'MANUAL_QUEUE',
        white_bg_route_mode: 'MANUAL_DESIGNER',
        output_white_bg_urls: {},
        color_delta_e: '1.80',
        texture_ssim: '0.9310',
        degraded_to_manual: true,
        pipeline_status: 'DEGRADED_MANUAL',
        craft_complexity_tag: 'REGULAR',
        routing_reason: '核心面料纹理 SSIM=0.9310 < 0.9800 触发熔断转人工',
        bg_corner_rgb: [255, 255, 255],
        bg_pure_white_ok: true,
        ssim_circuit_broken: true,
        delta_e_exceeded: false,
        generated_crops: [],
        manual_checklist: ['手工对比镂空边沿与织纹是否受损'],
        async_task_id: null,
        version: 3,
        audit_log_id: 971,
        operated_at: '2026-12-25T16:21:00+08:00',
      })
      .mockRejectedValueOnce(
        new ApiBizError({
          httpStatus: 422,
          code: BIZ_ERROR_CODES.MISSING_RAW_VAULT_HASH,
          message: '未归档实拍原图禁止执行白底图处理(42213)',
          traceId: 'tr-42213-dev030',
        }),
      )

    const wrapper = mount(VisualColorFidelityPane, {
      attachTo: document.body,
      props: { detail: laceDetail },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      // 1. 初始即显示「镂空蕾丝」中文工艺标签，且未测算时不误显纯白底未达标标签
      expect(wrapper.find('[data-testid="craft-complexity-badge"]').text()).toContain('镂空蕾丝')
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').exists()).toBe(false)

      // 2. 打开素材抽屉触发 RUN_WHITE_BG -> 自动分流人工精修，不展示 AI 裁切画廊
      await wrapper.find('[data-testid="open-studio-assets-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="run-white-bg-btn"]').exists()).toBe(true)
      })
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="white-bg-route-mode-badge"]').text()).toContain(
          '分流人工精修',
        )
      })
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="routing-reason-text"]').text()).toContain('HOLLOW_LACE')
      expect(wrapper.find('[data-testid="white-bg-crop-gallery"]').exists()).toBe(false)

      // 3. 模拟 SSIM < 0.9800 熔断 + 降级清单 -> 显示红色熔断提示、锁定放行按钮、渲染人工清单
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="ssim-circuit-broken-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="ssim-circuit-broken-banner"]').text()).toContain('0.9310')
      expect(wrapper.find('[data-testid="color-degraded-manual-box"]').text()).toContain(
        '手工对比镂空边沿与织纹是否受损',
      )
      const passBtn = wrapper.find('[data-testid="audit-pass-btn"]').element as HTMLButtonElement
      expect(passBtn.disabled).toBe(true)

      // 4. 42213 无原图拦截
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="visual-42213-banner"]').exists()).toBe(true)
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('回归校验 (#317): 重载已生成白底包自动拉取认证缩略图 + 识别 bg_white_ok:false + overlay 无 aligned_master 降级首张裁切 + SSIM 恢复后解除熔断锁', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const persistedDetail = makeVisualDetail({
      package_id: 64,
      spu_code: 'SPU-2026AW-108',
      craft_complexity_tag: 'REGULAR',
      white_bg_route_mode: 'MANUAL_DESIGNER',
      ssim_circuit_broken: true,
      bg_pure_white_ok: false,
      bg_corner_rgb: null,
      aligned_master_preview_path: null,
      texture_ssim_score: '0.9410',
      version: 2,
      white_bg_urls_json: {
        tmall_white_bg_800: {
          crop_key: 'tmall_white_bg_800',
          label: '天猫纯白底主图',
          platform_hint: '天猫 / 800×800',
          width: 800,
          height: 800,
          url: 's3://biz-assets/white-bg/SPU-2026AW-108/tmall_white_bg_800.png',
          bg_white_ok: false,
          size_bytes: 162000,
        },
      },
    })

    const previewBlobSpy = vi
      .spyOn(visualPackagesApi, 'fetchWhiteBgPreviewBlobUrl')
      .mockImplementation(async (spu, cropKey) => `blob:http://localhost/${spu}/${cropKey}`)

    vi.spyOn(visualPackagesApi, 'runWhiteBgPipeline').mockResolvedValueOnce({
      api_id: 'API-018',
      action: 'RUN_WHITE_BG',
      package_id: 64,
      spu_code: 'SPU-2026AW-108',
      raw_version: 1,
      raw_sha256: persistedDetail.raw_sha256_hash ?? null,
      raw_vault_url: 's3://raw-vault/SPU-2026AW-108/v1_raw.png',
      raw_archive_urls_json: [],
      route_mode: 'AI_BATCH',
      white_bg_route_mode: 'AI_BATCH',
      output_white_bg_urls: {},
      color_delta_e: '1.18',
      texture_ssim: '0.9940',
      degraded_to_manual: false,
      pipeline_status: 'COMPLETED',
      craft_complexity_tag: 'REGULAR',
      routing_reason: '重跑通过 SSIM 保真校验',
      bg_corner_rgb: [255, 255, 255],
      bg_pure_white_ok: true,
      ssim_circuit_broken: false,
      delta_e_exceeded: false,
      aligned_master_preview_path: null,
      generated_crops: [
        {
          ...SAMPLE_FOUR_CROPS[0]!,
          crop_key: 'tmall_white_bg_800',
          url: 's3://biz-assets/white-bg/SPU-2026AW-108/tmall_white_bg_800.png',
          preview_path: '/api/v1/visual/packages/SPU-2026AW-108/white-bg-preview/tmall_white_bg_800',
        },
      ],
      manual_checklist: [],
      async_task_id: null,
      version: 3,
      audit_log_id: 980,
      operated_at: '2026-12-25T16:35:00+08:00',
    })

    const wrapper = mount(VisualColorFidelityPane, {
      attachTo: document.body,
      props: { detail: persistedDetail },
      global: {
        plugins: [ElementPlus, { install: registerDirectives }],
      },
    })

    try {
      // 1. 挂载重载时自动调用 fetchWhiteBgPreviewBlobUrl，打开素材抽屉可见画廊缩略图与 bg_white_ok:false
      await vi.waitFor(() => {
        expect(previewBlobSpy).toHaveBeenCalledWith('SPU-2026AW-108', 'tmall_white_bg_800')
      })
      await wrapper.find('[data-testid="open-studio-assets-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="white-bg-crop-card-tmall_white_bg_800"]').exists()).toBe(
          true,
        )
      })
      const cropCard = wrapper.find('[data-testid="white-bg-crop-card-tmall_white_bg_800"]')
      expect(cropCard.text()).toContain('底色待复核')
      expect(cropCard.find('img.crop-thumb-img').attributes('src')).toBe(
        'blob:http://localhost/SPU-2026AW-108/tmall_white_bg_800',
      )

      // 2. 初始状态为 ssim_circuit_broken=true -> 显示红框且锁住放行按钮；且 bg_corner_rgb=null 不误显红白底标
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="ssim-circuit-broken-banner"]').exists()).toBe(true)
      expect((wrapper.find('[data-testid="audit-pass-btn"]').element as HTMLButtonElement).disabled).toBe(
        true,
      )

      // 3. aligned_master_preview_path=null 时点击【载入主画布比对】降级加载首个 cropKey (tmall_white_bg_800)
      await wrapper.find('[data-testid="load-aligned-overlay-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.findComponent(ImageOverlayCompare).props('candidateUrl')).toBe(
          'blob:http://localhost/SPU-2026AW-108/tmall_white_bg_800',
        )
      })

      // 4. 重跑 RUN_WHITE_BG 恢复正常 (v3, ssim_circuit_broken=false, SSIM=0.9940) -> 立即解除熔断横幅并解锁放行按钮
      await wrapper.find('[data-testid="run-white-bg-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="ssim-circuit-broken-banner"]').exists()).toBe(false)
      })
      expect(wrapper.find('[data-testid="bg-pure-white-badge"]').text()).toContain('RGB(255, 255, 255)')
      expect((wrapper.find('[data-testid="audit-pass-btn"]').element as HTMLButtonElement).disabled).toBe(
        false,
      )
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-008 人工精修单屏视图、批量白底图生成与 RULE-036 零成本泄漏校验', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-designer'
    authStore.user = makeDesignerUser()

    const regDetail = makeVisualDetail({
      package_id: 61,
      spu_code: 'SPU-2026AW-088',
      craft_complexity_tag: 'REGULAR',
    })
    const laceDetail = makeVisualDetail({
      package_id: 62,
      spu_code: 'SPU-2026AW-099',
      spu_name: '法式重工镂空蕾丝连衣裙',
      craft_complexity_tag: 'HOLLOW_LACE',
      white_bg_route_mode: 'MANUAL_DESIGNER',
      routing_reason: '20% 非常规工艺自动分流人工精修',
    })

    vi.spyOn(visualPackagesApi, 'listVisualPackages').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      records: [regDetail, laceDetail],
    })
    const getDetailSpy = vi
      .spyOn(visualPackagesApi, 'getVisualPackageDetail')
      .mockImplementation(async (spu) => (spu === 'SPU-2026AW-099' ? laceDetail : regDetail))

    const manualQueueSpy = vi
      .spyOn(visualPackagesApi, 'listManualDesignerQueue')
      .mockResolvedValue({
        total: 2,
        page: 1,
        page_size: 20,
        regular_craft_count: 8,
        non_regular_craft_count: 2,
        ai_batch_count: 7,
        manual_designer_count: 3,
        ssim_circuit_broken_count: 1,
        records: [
          {
            package_id: 62,
            spu_id: 99,
            spu_code: 'SPU-2026AW-099',
            spu_name: '法式重工镂空蕾丝连衣裙',
            craft_complexity_tag: 'HOLLOW_LACE',
            white_bg_route_mode: 'MANUAL_DESIGNER',
            routing_reason: '非常规工艺 HOLLOW_LACE 自动转人工',
            ssim_circuit_broken: false,
            degraded_to_manual: false,
            measured_delta_e: null,
            texture_ssim_score: null,
            max_delta_e: '2.50',
            min_texture_ssim: '0.9800',
            raw_sha256_hash: 'aaa111',
            raw_preview_path: '/api/v1/visual/packages/SPU-2026AW-099/raw-preview',
            color_audit_status: 'UNAUDITED',
            version: 2,
            updated_at: '2026-12-25T16:10:00+08:00',
          },
          {
            package_id: 63,
            spu_id: 100,
            spu_code: 'SPU-2026AW-100',
            spu_name: '细针羊绒针织衫',
            craft_complexity_tag: 'REGULAR',
            white_bg_route_mode: 'MANUAL_DESIGNER',
            routing_reason: 'SSIM=0.9420 < 0.9800 熔断转人工',
            ssim_circuit_broken: true,
            degraded_to_manual: true,
            measured_delta_e: '1.90',
            texture_ssim_score: '0.9420',
            max_delta_e: '2.50',
            min_texture_ssim: '0.9800',
            raw_sha256_hash: 'bbb222',
            raw_preview_path: '/api/v1/visual/packages/SPU-2026AW-100/raw-preview',
            color_audit_status: 'UNAUDITED',
            version: 2,
            updated_at: '2026-12-25T16:12:00+08:00',
          },
        ],
      })

    const batchSpy = vi.spyOn(visualPackagesApi, 'runWhiteBgBatch').mockResolvedValueOnce({
      api_id: 'API-018',
      total_count: 2,
      ai_completed_count: 1,
      routed_manual_count: 1,
      degraded_manual_count: 0,
      queued_async_count: 0,
      blocked_count: 0,
      results: [
        {
          spu_code: 'SPU-2026AW-088',
          ok: true,
          error_code: null,
          error_msg: null,
          pipeline_status: 'COMPLETED',
          route_mode: 'AI_BATCH',
          white_bg_route_mode: 'AI_BATCH',
          craft_complexity_tag: 'REGULAR',
          routing_reason: null,
          color_delta_e: '1.15',
          texture_ssim: '0.9935',
          ssim_circuit_broken: false,
          bg_pure_white_ok: true,
          generated_crop_count: 4,
          async_task_id: null,
          version: 3,
        },
        {
          spu_code: 'SPU-2026AW-099',
          ok: true,
          error_code: null,
          error_msg: null,
          pipeline_status: 'ROUTED_MANUAL',
          route_mode: 'MANUAL_QUEUE',
          white_bg_route_mode: 'MANUAL_DESIGNER',
          craft_complexity_tag: 'HOLLOW_LACE',
          routing_reason: '非常规工艺 HOLLOW_LACE 转人工',
          color_delta_e: null,
          texture_ssim: null,
          ssim_circuit_broken: false,
          bg_pure_white_ok: false,
          generated_crop_count: 0,
          async_task_id: null,
          version: 2,
        },
      ],
      operated_at: '2026-12-25T16:25:00+08:00',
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
        expect(wrapper.find('[data-testid="visual-studio-workspace"]').exists()).toBe(true)
      })

      // 1. 切换至「人工精修」单屏视图 -> 拉取 manual-queue 并展示 4 卡 KPI、镂空蕾丝与纹理熔断款
      await wrapper.find('[data-testid="open-manual-queue-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(manualQueueSpy).toHaveBeenCalledTimes(1)
        expect(wrapper.find('[data-testid="manual-queue-kpis"]').exists()).toBe(true)
      })
      expect(wrapper.text()).toContain('SPU-2026AW-099')
      expect(wrapper.text()).toContain('SPU-2026AW-100')
      expect(wrapper.text()).toContain('纹理熔断')

      // 2. 点击「进入工作室 →」-> 切回保真工作室并自动选中 SPU-2026AW-099 加载详情
      await wrapper.find('[data-testid="inspect-manual-queue-btn-SPU-2026AW-099"]').trigger('click')
      await vi.waitFor(() => {
        expect(getDetailSpy).toHaveBeenCalledWith('SPU-2026AW-099')
        expect(wrapper.find('[data-testid="visual-studio-workspace"]').exists()).toBe(true)
      })

      // 3. 打开批量白底图生成抽屉并提交 -> 调用 runWhiteBgBatch 并展示汇总结果
      await wrapper.find('[data-testid="open-batch-white-bg-btn"]').trigger('click')
      await nextTick()
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-batch-white-bg-btn"]')
        ?.click()
      await vi.waitFor(() => {
        expect(batchSpy).toHaveBeenCalledWith(
          expect.objectContaining({
            spu_codes: ['SPU-2026AW-088', 'SPU-2026AW-099'],
            async_mode: false,
          }),
        )
        expect(
          document.body.querySelector('[data-testid="batch-white-bg-result-summary"]'),
        ).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="batch-white-bg-result-summary"]')?.textContent,
      ).toContain('AI 完成 1')

      // RULE-036 零成本字段泄漏断言
      expect(document.body.textContent).not.toContain('unit_cost_price')
      expect(document.body.textContent).not.toContain('settlement_terms_json')
      expect(document.body.textContent).not.toContain('total_order_amount')
      expect(document.body.textContent).not.toContain('采购单价')
    } finally {
      wrapper.unmount()
    }
  })
})
