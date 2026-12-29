import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus, { ElMessage } from 'element-plus'
import * as csApi from '@/api/cs'
import type { CsAssistantResponse, CsSpuSearchCandidate } from '@/api/cs'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import CsAssistantView from '@/views/CsAssistantView.vue'

function makeSampleCsResponse(): CsAssistantResponse {
  return {
    action: 'GET_SPU_CARD',
    api_id: 'API-032',
    cache_hit: true,
    query_ms: 18,
    matched_by: 'EXACT_SPU_CODE',
    focus_channel: 'TMALL',
    candidate_spus: [
      {
        spu_code: 'SPU-2026AW-088',
        spu_name: '双面绵羊毛桑蚕丝长款大衣',
        standard_title: '2026秋冬双面绵羊毛桑蚕丝长款大衣',
        category_path: '女装/大衣',
        master_status: 'VALIDATED_ACTIVE',
        default_ship_window: '48H',
        promotion_paused: false,
        total_sellable_qty: 90,
        has_stock: true,
        matched_by: 'EXACT_SPU_CODE',
      },
    ],
    spu_param_card: {
      spu_code: 'SPU-2026AW-088',
      spu_name: '双面绵羊毛桑蚕丝长款大衣',
      standard_title: '2026秋冬双面绵羊毛桑蚕丝长款大衣',
      category_path: '女装/大衣',
      skin_contact_type: 'NON_DIRECT',
      skin_contact_label: '非直接接触皮肤',
      origin_type: 'DOMESTIC',
      origin_label: '国产',
      craft_complexity_tag: 'REGULAR',
      exec_standard: 'GB/T 2665-2017',
      safety_category: 'B',
      safety_category_label: 'B类（直接接触皮肤）',
      hangtag_img_url: 'https://oss.local/biz-assets/hangtag-088.jpg',
      default_ship_window: '48H',
      ship_window_desc: '48小时内发货',
      master_status: 'VALIDATED_ACTIVE',
      promotion_paused: false,
      compliance_verified: true,
      fabric_composition_json: [
        {
          part: '面料',
          fibers: [
            { name: '绵羊毛', pct: '85.0' },
            { name: '桑蚕丝', pct: '15.0' },
          ],
        },
      ],
      fabric_composition_summary: '面料：绵羊毛85.0% 桑蚕丝15.0%',
      size_table_json: {
        S: { 胸围: '96cm', 衣长: '106cm' },
        M: { 胸围: '100cm', 衣长: '108cm' },
      },
      available_colors: ['燕麦色', '驼色'],
      available_sizes: ['S', 'M'],
      care_and_selling_json: {},
      wash_care_instructions: '建议专业干洗，不可机洗，低温蒸汽轻烫',
      selling_points: ['双面手工缝制', '轻盈保暖不压肩'],
      missing_experience_fields: ['起球实测反馈'],
      price_range: {
        tag_min: '1699.00',
        tag_max: '1699.00',
        daily_min: '1099.00',
        daily_max: '1099.00',
      },
      total_sellable_qty: 90,
      channel_totals: {
        DOUYIN: 30,
        TMALL: 35,
        WECHAT_VIDEO: 15,
        XIAOHONGSHU: 10,
      },
      inventory_snapshot_available: true,
      inventory_last_calc_at: '2026-12-25T14:20:00+08:00',
      skus: [
        {
          sku_code: 'SKU-2026AW-088-C01-M',
          skc_color_code: 'SPU-2026AW-088-C01',
          color_name: '燕麦色',
          size_code: 'M',
          tag_orig_price: '1699.00',
          daily_sell_price: '1099.00',
          welfare_active: true,
          welfare_price: '999.00',
          welfare_valid_until: '2026-12-31T23:59:59+08:00',
          price_freeze_flag: false,
          total_sellable_qty: 45,
          channel_sellable: {
            DOUYIN: 15,
            TMALL: 20,
            WECHAT_VIDEO: 5,
            XIAOHONGSHU: 5,
          },
          stock_status: 'IN_STOCK',
        },
      ],
      approved_scripts: [
        {
          id: 501,
          entry_code: 'QA-202612-001',
          entry_type: 'PRODUCT_QA',
          scope: 'SPU_SPECIFIC',
          issue_theme_tag: '蒸汽挂烫机熨烫说明',
          approved_standard_text: '亲，这款大衣可用蒸汽挂烫机低温隔布轻烫，切勿高温直压哦~',
          updated_at: '2026-12-25T13:00:00+08:00',
        },
      ],
      quick_reply_snippets: [
        {
          scenario_code: 'COMPOSITION',
          scenario_label: '面料成分答复',
          copy_text: '亲，本款吊牌成分为面料：绵羊毛85.0% 桑蚕丝15.0%，执行标准 GB/T 2665-2017。',
          ready: true,
        },
        {
          scenario_code: 'SIZE',
          scenario_label: '尺码建议答复',
          copy_text: '亲，目前有 S/M 码可选，M 码胸围 100cm、衣长 108cm，可告知身高体重为您推荐哦~',
          ready: true,
        },
        {
          scenario_code: 'WASH_CARE',
          scenario_label: '洗护保养答复',
          copy_text: '亲，本款建议专业干洗，不可机洗，低温蒸汽轻烫即可恢复垂顺。',
          ready: true,
        },
        {
          scenario_code: 'SHIPPING_STOCK',
          scenario_label: '发货与库存答复',
          copy_text: '亲，目前现货 90 件，下单后 48小时内发货哦~',
          ready: true,
        },
      ],
      version: 3,
      updated_at: '2026-12-25T14:25:00+08:00',
    },
    operated_at: '2026-12-25T14:30:00+08:00',
  }
}

describe('DEV-012 PAGE-014 一线客服款号参数秒查与一键复制话术工作台', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
    vi.spyOn(ElMessage, 'success').mockImplementation(() => ({ close: () => {} }) as never)
    vi.spyOn(ElMessage, 'warning').mockImplementation(() => ({ close: () => {} }) as never)
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('回车秒查完整渲染吊牌成分、尺码表、洗护说明、实时库存、已审核话术与 4 项快捷话术，且 DOM 0 成本/底价/供应商泄漏', async () => {
    const resp = makeSampleCsResponse()
    const querySpy = vi.spyOn(csApi, 'queryCsSpuCard').mockResolvedValueOnce(resp)
    const searchCandidates: CsSpuSearchCandidate[] = resp.candidate_spus
    vi.spyOn(csApi, 'searchCsSpuCandidates').mockResolvedValue(searchCandidates)

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      global: {
        plugins: [activePinia, router, ElementPlus],
      },
    })

    const searchInput = wrapper.find('[data-testid="cs-search-input"]')
    await searchInput.setValue('SPU-2026AW-088')
    await searchInput.trigger('keyup.enter')

    await vi.waitFor(() => {
      expect(querySpy).toHaveBeenCalledWith(
        expect.objectContaining({
          keyword: 'SPU-2026AW-088',
          include_general_scripts: true,
        }),
      )
      expect(wrapper.find('[data-testid="cs-spu-param-card"]').exists()).toBe(true)
    })

    const fullText = wrapper.text()
    // 完整展示核心接待参数与三子页签（标准话术 / 成分与尺码 / 次品闭环）
    expect(fullText).toContain('18 ms')
    expect(fullText).toContain('热点缓存命中')
    expect(fullText).toContain('蒸汽挂烫机熨烫说明')
    expect(fullText).toContain('48小时内发货')
    expect(wrapper.find('[data-testid="cs-flow-to-inventory"]').exists()).toBe(true)

    // 切换至「成分与尺码」子页签校验吊牌成分、尺码表、洗护与 SKU 库存
    await wrapper.find('[data-testid="cs-subtab-specs"]').trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('面料：绵羊毛85.0% 桑蚕丝15.0%')
    expect(wrapper.text()).toContain('100cm')
    expect(wrapper.text()).toContain('建议专业干洗，不可机洗')
    expect(wrapper.text()).toContain('SKU-2026AW-088-C01-M')

    // 4 项一键复制快捷话术全部渲染
    for (const code of ['COMPOSITION', 'SIZE', 'WASH_CARE', 'SHIPPING_STOCK']) {
      expect(wrapper.find(`[data-testid="quick-snippet-${code}"]`).exists()).toBe(true)
    }

    // 零成本、零内部底价、零供应商字段、零 DRAFT 研发枚举泄漏断言
    const html = wrapper.html()
    for (const forbidden of [
      '采购成本',
      '底价',
      '供应商',
      'unit_cost_price',
      'promo_floor_price',
      'primary_supplier_id',
      'settlement_terms_json',
      'DRAFT',
      'pgvector',
    ]) {
      expect(fullText).not.toContain(forbidden)
      expect(html).not.toContain(forbidden)
    }
  })

  it('一键复制快捷话术与已审核标准话术准确写入 navigator.clipboard 并反馈“已复制”状态', async () => {
    const resp = makeSampleCsResponse()
    vi.spyOn(csApi, 'queryCsSpuCard').mockResolvedValueOnce(resp)

    const writeTextMock = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: writeTextMock },
      configurable: true,
    })

    const activePinia = createPinia()
    setActivePinia(activePinia)
    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()

    const wrapper = mount(CsAssistantView, {
      global: {
        plugins: [activePinia, router, ElementPlus],
      },
    })

    wrapper.vm.searchKeyword = '088'
    await wrapper.vm.handleLookupEnter()
    await nextTick()

    // 1. 复制成分快捷话术
    await wrapper.find('[data-testid="copy-snippet-btn-COMPOSITION"]').trigger('click')
    await nextTick()
    expect(writeTextMock).toHaveBeenCalledWith(
      '亲，本款吊牌成分为面料：绵羊毛85.0% 桑蚕丝15.0%，执行标准 GB/T 2665-2017。',
    )
    expect(wrapper.find('[data-testid="copy-snippet-btn-COMPOSITION"]').text()).toContain('已复制')

    // 2. 复制已审核商品专业 QA 话术
    await wrapper.find('[data-testid="copy-script-btn-501"]').trigger('click')
    await nextTick()
    expect(writeTextMock).toHaveBeenCalledWith(
      '亲，这款大衣可用蒸汽挂烫机低温隔布轻烫，切勿高温直压哦~',
    )
    expect(wrapper.find('[data-testid="copy-script-btn-501"]').text()).toContain('已复制')
  })

  it('路由守卫对 /cs/assistant 放行 ROLE_CS_SPEC (cs:assistant:use) 并拦截 ROLE_DESIGNER 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.setToken('designer-jwt')
    authStore.setUser({
      user_id: 31,
      username: 'designer_b',
      name: '设计师',
      dept_code: 'VISUAL',
      dept_name: '视觉组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_DESIGNER'],
      managed_channels: [],
      perm_codes: ['visual:package:read', 'product:spu:read'],
      mask_cost_price: true,
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/cs/assistant')
    await router.isReady()
    expect(router.currentRoute.value.name).toBe('Forbidden')

    // 切换为一线客服 ROLE_CS_SPEC -> 放行
    authStore.setUser({
      user_id: 41,
      username: 'cs_front',
      name: '客服专员',
      dept_code: 'CS',
      dept_name: '客服组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_CS_SPEC'],
      managed_channels: [],
      perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'cs:assistant:use'],
      mask_cost_price: true,
    })

    await router.push('/cs/assistant')
    expect(router.currentRoute.value.name).toBe('CsAssistantCenter')
  })
})
