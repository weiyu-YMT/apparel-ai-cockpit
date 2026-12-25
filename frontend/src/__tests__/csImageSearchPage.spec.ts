import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import * as csApi from '@/api/cs'
import type { CsAssistantResponse, CsImageSearchResponse } from '@/api/cs'
import CsImageSearchPanel from '@/components/CsImageSearchPanel.vue'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import CsAssistantView from '@/views/CsAssistantView.vue'

function makeCsUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 41,
    username: 'cs_front',
    name: '一线客服专员',
    dept_code: 'CS',
    dept_name: '客服组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_CS_SPEC'],
    managed_channels: [],
    perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'cs:assistant:use'],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeSpuCardResp(spuCode = 'SPU-2026AW-088', spuName = '双面绵羊毛桑蚕丝长款大衣'): CsAssistantResponse {
  return {
    action: 'GET_SPU_CARD',
    api_id: 'API-032',
    cache_hit: false,
    query_ms: 24,
    matched_by: 'EXACT_SPU_CODE',
    focus_channel: null,
    candidate_spus: [],
    spu_param_card: {
      spu_code: spuCode,
      spu_name: spuName,
      standard_title: `2026秋冬 ${spuName}`,
      category_path: '女装/大衣',
      skin_contact_type: 'NON_DIRECT',
      skin_contact_label: '非直接接触皮肤',
      origin_type: 'DOMESTIC',
      origin_label: '国产',
      craft_complexity_tag: 'REGULAR',
      exec_standard: 'GB/T 2665-2017',
      safety_category: 'B',
      safety_category_label: 'B类',
      hangtag_img_url: null,
      default_ship_window: '48H',
      ship_window_desc: '48小时内发货',
      master_status: 'VALIDATED_ACTIVE',
      promotion_paused: false,
      compliance_verified: true,
      fabric_composition_json: [],
      fabric_composition_summary: '面料：绵羊毛85.0% 桑蚕丝15.0%',
      size_table_json: { S: { 胸围: '96cm' }, M: { 胸围: '100cm' } },
      available_colors: ['燕麦色'],
      available_sizes: ['S', 'M'],
      care_and_selling_json: {},
      wash_care_instructions: '建议专业干洗，不可机洗',
      selling_points: ['轻盈保暖'],
      missing_experience_fields: [],
      price_range: {
        tag_min: '1699.00',
        tag_max: '1699.00',
        daily_min: '1099.00',
        daily_max: '1099.00',
      },
      total_sellable_qty: 90,
      channel_totals: { DOUYIN: 30, TMALL: 35, WECHAT_VIDEO: 15, XIAOHONGSHU: 10 },
      inventory_snapshot_available: true,
      inventory_last_calc_at: '2026-12-25T16:40:00+08:00',
      skus: [],
      approved_scripts: [
        {
          id: 501,
          entry_code: 'QA-202612-001',
          entry_type: 'PRODUCT_QA',
          scope: 'SPU_SPECIFIC',
          issue_theme_tag: '领口起球说明',
          approved_standard_text: '亲，这款羊毛大衣正常穿着不易起球，建议减少摩擦并干洗护理哦~',
          updated_at: '2026-12-25T16:00:00+08:00',
        },
      ],
      quick_reply_snippets: [
        {
          scenario_code: 'COMPOSITION',
          scenario_label: '面料成分答复',
          copy_text: '亲，本款吊牌成分为绵羊毛85.0% 桑蚕丝15.0%。',
          ready: true,
        },
      ],
      version: 2,
      updated_at: '2026-12-25T16:40:00+08:00',
    },
    operated_at: '2026-12-25T16:45:00+08:00',
  }
}

function makeTop5Response(overrides: Partial<CsImageSearchResponse> = {}): CsImageSearchResponse {
  return {
    api_id: 'API-032',
    action: 'IMAGE_SEARCH',
    elapsed_ms: 82,
    sla_ms: 3000,
    within_sla: true,
    low_confidence_threshold: '0.6500',
    low_confidence_warning: false,
    manual_guidance_tip: '',
    degraded_to_manual: false,
    degraded_reason: '',
    indexed_spu_count: 128,
    top_matches: [
      {
        rank: 1,
        spu_code: 'SPU-2026AW-088',
        spu_name: '双面绵羊毛桑蚕丝长款大衣',
        standard_title: '2026秋冬双面绵羊毛桑蚕丝长款大衣',
        category_name: '女装/大衣',
        main_image_url: '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/tmall_white_bg_800',
        matched_slice_type: 'CROP_UPPER_COLLAR',
        matched_slice_label: '领口/肩部局部切片',
        similarity_score: '0.9640',
        similarity_pct: '96.4',
        total_available_stock: 90,
        in_stock_qty: 90,
        channel_stocks: { DOUYIN: 30, TMALL: 35, WECHAT_VIDEO: 15, XIAOHONGSHU: 10 },
        stock_status: 'IN_STOCK',
        sales_status: 'ON_SALE',
        master_status: 'VALIDATED_ACTIVE',
        promotion_paused: false,
        default_ship_window: '48H',
        is_low_confidence: false,
      },
      {
        rank: 2,
        spu_code: 'SPU-2026AW-052',
        spu_name: '法式廓形双排扣羊毛外套',
        standard_title: '2026秋冬法式廓形双排扣羊毛外套',
        category_name: '女装/外套',
        main_image_url: null,
        matched_slice_type: 'WHITE_BG',
        matched_slice_label: '纯白底主图',
        similarity_score: '0.7810',
        similarity_pct: '78.1',
        total_available_stock: -5,
        in_stock_qty: 0,
        channel_stocks: { DOUYIN: 0, TMALL: 0, WECHAT_VIDEO: 0, XIAOHONGSHU: 0 },
        stock_status: 'OUT_OF_STOCK',
        sales_status: 'OUT_OF_STOCK',
        master_status: 'VALIDATED_ACTIVE',
        promotion_paused: false,
        default_ship_window: '72H',
        is_low_confidence: false,
      },
    ],
    operated_at: '2026-12-25T16:45:00+08:00',
    ...overrides,
  }
}

function dispatchImagePasteEvent(file: File): void {
  const pasteEvent = new Event('paste', { bubbles: true, cancelable: true }) as ClipboardEvent
  Object.defineProperty(pasteEvent, 'clipboardData', {
    value: {
      items: [
        {
          kind: 'file',
          type: file.type,
          getAsFile: () => file,
        },
      ],
      files: [file],
    },
    configurable: true,
  })
  window.dispatchEvent(pasteEvent)
}

describe('DEV-031 PAGE-014 Mode A Ctrl+V 局部细节以图搜款 TOP5 联动右侧参数卡 (API-032 IMAGE_SEARCH)', () => {
  let createObjectUrlSpy: MockInstance<(obj: Blob | MediaSource) => string>
  let revokeObjectUrlSpy: MockInstance<(url: string) => void>

  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'error').mockImplementation(() => ({ close: () => {} }) as never)

    let blobCounter = 0
    createObjectUrlSpy = vi
      .spyOn(URL, 'createObjectURL')
      .mockImplementation(() => `blob:http://localhost/cs-img-${++blobCounter}`)
    revokeObjectUrlSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  })

  afterEach(() => {
    document.body.innerHTML = ''
  })

  it('TC-029 REQ-054: Ctrl+V 粘贴局部领口图 -> 3 秒内返回 TOP5 相似款与库存 -> 点击 TOP1 无缝联动右侧参数卡与话术，卸载回收全部 Blob 且 0 成本/供应商泄漏', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs-front'
    authStore.user = makeCsUser()

    vi.spyOn(csApi, 'getCsImageSearchStats').mockResolvedValueOnce({
      indexed_spu_count: 128,
      indexed_vector_count: 896,
      embedding_dim: 512,
      index_type: 'HNSW_COSINE',
      sla_ms: 3000,
    })

    const searchSpy = vi.spyOn(csApi, 'searchCsByImage').mockResolvedValueOnce(makeTop5Response())
    const thumbSpy = vi
      .spyOn(csApi, 'fetchCsAuthorizedPreviewBlobUrl')
      .mockResolvedValueOnce('blob:http://localhost/match-thumb-088')
    const spuCardSpy = vi
      .spyOn(csApi, 'getCsSpuCardByCode')
      .mockResolvedValueOnce(makeSpuCardResp('SPU-2026AW-088'))

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      attachTo: document.body,
      global: {
        plugins: [router, ElementPlus],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="cs-image-stats-pill"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="cs-image-stats-pill"]').text()).toContain('128 款')

      // 1. 触发全局 Ctrl+V 粘贴局部领口 PNG 截图
      const collarFile = new File([new Uint8Array([137, 80, 78, 71, 13, 10])], 'collar_crop.png', {
        type: 'image/png',
      })
      dispatchImagePasteEvent(collarFile)

      await vi.waitFor(() => {
        expect(searchSpy).toHaveBeenCalledTimes(1)
        expect(wrapper.find('[data-testid="cs-image-results-list"]').exists()).toBe(true)
      })
      expect(createObjectUrlSpy).toHaveBeenCalled()
      expect(wrapper.find('[data-testid="cs-image-query-preview"]').attributes('src')).toContain(
        'blob:http://localhost/cs-img-',
      )
      expect(wrapper.find('[data-testid="cs-image-latency-badge"]').text()).toContain('82 ms')
      expect(wrapper.find('[data-testid="cs-image-sim-SPU-2026AW-088"]').text()).toContain('96.4%')
      expect(wrapper.find('[data-testid="cs-image-slice-SPU-2026AW-088"]').text()).toContain(
        '领口/肩部局部切片',
      )
      expect(wrapper.find('[data-testid="cs-image-stock-SPU-2026AW-088"]').text()).toContain(
        '现货 90 件',
      )
      // 负库存严格钳位为 0 (无现货)
      expect(wrapper.find('[data-testid="cs-image-stock-SPU-2026AW-052"]').text()).toContain(
        '无现货 (0)',
      )
      await vi.waitFor(() => {
        expect(thumbSpy).toHaveBeenCalledWith(
          '/api/v1/visual/packages/SPU-2026AW-088/white-bg-preview/tmall_white_bg_800',
        )
      })

      // 2. 点击 TOP1 相似款卡片 -> 无缝联动右侧 GET_SPU_CARD 参数卡与已审核话术
      await wrapper.find('[data-testid="cs-image-match-SPU-2026AW-088"]').trigger('click')
      await vi.waitFor(() => {
        expect(spuCardSpy).toHaveBeenCalledWith('SPU-2026AW-088', null, true)
        expect(wrapper.find('[data-testid="cs-spu-param-card"]').exists()).toBe(true)
      })
      expect(wrapper.text()).toContain('领口起球说明')
      expect(wrapper.text()).toContain('绵羊毛85.0% 桑蚕丝15.0%')

      // 3. RULE-036 严格零成本/零内部底价/零供应商字段泄漏断言
      const fullText = wrapper.text()
      const fullHtml = wrapper.html()
      for (const forbidden of [
        '采购成本',
        '底价',
        '供应商',
        'unit_cost_price',
        'promo_floor_price',
        'primary_supplier_id',
        'settlement_terms_json',
      ]) {
        expect(fullText).not.toContain(forbidden)
        expect(fullHtml).not.toContain(forbidden)
      }
    } finally {
      wrapper.unmount()
    }

    // 4. 卸载时必须彻底 revokeObjectURL 释放粘贴预览与缩略图 Blob
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith('blob:http://localhost/cs-img-1')
    expect(revokeObjectUrlSpy).toHaveBeenCalledWith('blob:http://localhost/match-thumb-088')
  })

  it('低相似度 low_confidence_warning 人工引导提示、degraded_to_manual 超时/损坏降级提示与非图片格式前端拦阻', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs-front'
    authStore.user = makeCsUser()

    vi.spyOn(csApi, 'getCsImageSearchStats').mockResolvedValueOnce({
      indexed_spu_count: 10,
      indexed_vector_count: 40,
      embedding_dim: 512,
      index_type: 'HNSW_COSINE',
      sla_ms: 3000,
    })

    const searchSpy = vi
      .spyOn(csApi, 'searchCsByImage')
      .mockResolvedValueOnce(
        makeTop5Response({
          elapsed_ms: 115,
          low_confidence_warning: true,
          manual_guidance_tip: '最高相似度仅 48.2%，请引导客户补充全身正面图或吊牌款号核实',
          top_matches: [
            {
              ...makeTop5Response().top_matches[0]!,
              main_image_url: null,
              similarity_score: '0.4820',
              similarity_pct: '48.2',
              is_low_confidence: true,
            },
          ],
        }),
      )
      .mockResolvedValueOnce(
        makeTop5Response({
          elapsed_ms: 10010,
          within_sla: false,
          low_confidence_warning: true,
          degraded_to_manual: true,
          degraded_reason: '特征提取触发 10s 超时保护',
          manual_guidance_tip: '请直接切换上方关键词搜索，按颜色+品类快速定位',
          top_matches: [],
        }),
      )

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      attachTo: document.body,
      global: {
        plugins: [router, ElementPlus],
      },
    })

    try {
      // 1. 不支持的文件格式 (application/pdf) -> 前端即时阻断不发请求
      const badFile = new File(['%PDF-1.4'], 'catalog.pdf', { type: 'application/pdf' })
      const panelCmp = wrapper.findComponent(CsImageSearchPanel)
      await panelCmp.vm.handleImageFile(badFile)
      await nextTick()
      expect(searchSpy).not.toHaveBeenCalled()
      expect(wrapper.find('[data-testid="cs-image-error-banner"]').text()).toContain(
        '请上传清晰的JPG/PNG/WebP格式服装图片(≤5MB)',
      )

      // 2. 低相似度噪声图 -> 展示黄色人工引导核实横幅
      const noiseFile = new File([new Uint8Array([137, 80, 78, 71])], 'noise.png', {
        type: 'image/png',
      })
      dispatchImagePasteEvent(noiseFile)
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="cs-image-low-confidence-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="cs-image-low-confidence-banner"]').text()).toContain(
        '最高相似度仅 48.2%',
      )

      // 3. 10s 超时/坏图降级 -> 展示安全降级引导横幅且回收上一次预览 Blob
      const corruptFile = new File([new Uint8Array([255, 216, 255])], 'corrupt.jpg', {
        type: 'image/jpeg',
      })
      dispatchImagePasteEvent(corruptFile)
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="cs-image-degraded-banner"]').exists()).toBe(true)
      })
      expect(wrapper.find('[data-testid="cs-image-degraded-banner"]').text()).toContain(
        '请直接切换上方关键词搜索',
      )
      expect(revokeObjectUrlSpy).toHaveBeenCalledWith('blob:http://localhost/cs-img-1')
    } finally {
      wrapper.unmount()
    }
  })

  it('切换至 Mode B 自动卸载以图搜款并解绑全局 paste 监听，避免误截获 Mode B 输入', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-cs-front'
    authStore.user = makeCsUser()

    vi.spyOn(csApi, 'getCsImageSearchStats').mockResolvedValueOnce({
      indexed_spu_count: 5,
      indexed_vector_count: 20,
      embedding_dim: 512,
      index_type: 'HNSW_COSINE',
      sla_ms: 3000,
    })
    vi.spyOn(csApi, 'listCsQaScripts').mockResolvedValue({
      total: 0,
      page: 1,
      page_size: 50,
      records: [],
    })
    const searchSpy = vi.spyOn(csApi, 'searchCsByImage').mockResolvedValue(makeTop5Response())

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      attachTo: document.body,
      global: {
        plugins: [router, ElementPlus],
      },
    })

    try {
      expect(wrapper.find('[data-testid="cs-image-search-panel"]').exists()).toBe(true)

      // 切换到 Mode B
      wrapper.vm.activeMode = 'modeB'
      await nextTick()
      expect(wrapper.find('[data-testid="cs-image-search-panel"]').exists()).toBe(false)

      // Mode B 下粘贴图片不应触发 Mode A 以图搜款
      const imgFile = new File([new Uint8Array([137, 80, 78, 71])], 'clip.png', {
        type: 'image/png',
      })
      dispatchImagePasteEvent(imgFile)
      await nextTick()
      expect(searchSpy).not.toHaveBeenCalled()
    } finally {
      wrapper.unmount()
    }
  })
})
