import { beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import SmartBizTable from '@/components/SmartBizTable.vue'
import { useAuthStore } from '@/stores/authStore'
import { RULE036_COST_KEYS, type SmartBizTableColumn } from '@/utils/costMasking'

const ALL_COLUMNS: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品款号' },
  { prop: 'title', label: '商品标题' },
  { prop: 'tag_price', label: '吊牌价' },
  // 全部 9 个 RULE-036 成本敏感键（不依赖 sensitiveCost 标志也必须自动裁剪）
  { prop: 'unit_cost_price', label: '采购单价' },
  { prop: 'total_order_amount', label: '采购总金额' },
  { prop: 'hist_price_diff_rate', label: '历史价差率' },
  { prop: 'coop_mode_snapshot', label: '合作方式快照' },
  { prop: 'supplier_default_coop_mode', label: '供应商默认合作模式' },
  { prop: 'settlement_terms_json', label: '结算条款' },
  { prop: 'deduction_amount', label: '违约扣款金额' },
  { prop: 'cost_price', label: '成本价别名' },
  { prop: 'supplier_quote', label: '供应商报价' },
  { prop: 'rebate_terms', label: '返点政策' },
  // 显式 sensitiveCost: true 自定义成本列 + 嵌套路径成本列
  { prop: 'custom_margin_secret', label: '内部毛利底价', sensitiveCost: true },
  { prop: 'procurement.unit_cost_price', label: '嵌套采购成本' },
]

const SAMPLE_ROWS: Record<string, unknown>[] = [
  {
    id: 1,
    spu_code: 'SPU-2026-001',
    title: '桑蚕丝双面呢大衣',
    tag_price: 1899,
    unit_cost_price: 412.5,
    total_order_amount: 206250,
    hist_price_diff_rate: '+8.2%',
    coop_mode_snapshot: 'FOB包工包料',
    supplier_default_coop_mode: 'CMT清加工',
    settlement_terms_json: '月结30天',
    deduction_amount: 1500,
    cost_price: 412.5,
    supplier_quote: 420.0,
    rebate_terms: '年返2%',
    custom_margin_secret: '68%',
    procurement: { unit_cost_price: 412.5 },
  },
]

describe('SmartBizTable RULE-036 采购成本列物理脱敏裁剪', () => {
  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('RULE036_COST_KEYS 与后端 desensitize.py 21 个敏感键 1:1 完全一致', () => {
    expect(RULE036_COST_KEYS).toEqual([
      'unit_cost_price',
      'total_order_amount',
      'hist_price_diff_rate',
      'coop_mode_snapshot',
      'supplier_default_coop_mode',
      'settlement_terms_json',
      'deduction_amount',
      'cost_price',
      'supplier_quote',
      'rebate_terms',
      'price_compare',
      'hist_latest_unit_cost_price',
      'hist_min_unit_cost_price',
      'category_p50_unit_cost_price',
      'category_p50_diff_rate',
      'price_reasons',
      'negotiation_hints',
      'change_payload_json',
      'proposed_unit_cost_price',
      'current_unit_cost_price',
      'proposed_settlement_terms',
    ])
  })

  it('未登录（fail-closed 默认 maskCostPrice=true）时物理移除所有 9 个成本键与 sensitiveCost 列，不渲染空表头', async () => {
    const authStore = useAuthStore()
    expect(authStore.maskCostPrice).toBe(true)

    const wrapper = mount(SmartBizTable, {
      props: {
        columns: ALL_COLUMNS,
        data: SAMPLE_ROWS,
        showMaskNotice: true,
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('商品款号')
      expect(wrapper.html()).toContain('SPU-2026-001')
    })

    const html = wrapper.html()
    // 公开列完整展示
    expect(html).toContain('商品款号')
    expect(html).toContain('商品标题')
    expect(html).toContain('吊牌价')
    expect(html).toContain('SPU-2026-001')
    expect(wrapper.findAll('thead th')).toHaveLength(3)

    // 12 个敏感列标题与敏感数值均彻底不存在于 DOM
    const forbiddenLabels = [
      '采购单价',
      '采购总金额',
      '历史价差率',
      '合作方式快照',
      '供应商默认合作模式',
      '结算条款',
      '违约扣款金额',
      '成本价别名',
      '供应商报价',
      '返点政策',
      '内部毛利底价',
      '嵌套采购成本',
    ]
    for (const label of forbiddenLabels) {
      expect(html).not.toContain(label)
    }
    expect(html).not.toContain('412.5')
    expect(html).not.toContain('206250')
    expect(html).not.toContain('FOB包工包料')
    expect(html).not.toContain('CMT清加工')

    // 脱敏提示条准确显示被裁剪列数 (12 列)
    const notice = wrapper.find('[data-testid="cost-mask-notice"]')
    expect(notice.exists()).toBe(true)
    expect(notice.text()).toContain('12')
  })

  it('maskCostPrice=true（客服/视觉/运营）裁剪成本列；切换为 maskCostPrice=false（采购/总经理）立即完整渲染', async () => {
    const authStore = useAuthStore()
    authStore.setToken('cs-token')
    authStore.setUser({
      user_id: 11,
      username: 'cs_user',
      name: '客服专员',
      dept_code: 'CS',
      dept_name: '客服组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_CS_SPEC'],
      managed_channels: [],
      perm_codes: ['product:spu:read'],
      mask_cost_price: true,
    })

    const wrapper = mount(SmartBizTable, {
      props: {
        columns: ALL_COLUMNS,
        data: SAMPLE_ROWS,
        showMaskNotice: true,
      },
      global: {
        plugins: [ElementPlus],
      },
    })

    expect(wrapper.vm.visibleColumns.map((c: SmartBizTableColumn) => c.prop)).toEqual([
      'spu_code',
      'title',
      'tag_price',
    ])

    // 切换为采购专员 (mask_cost_price=false)
    authStore.setUser({
      user_id: 22,
      username: 'proc_user',
      name: '采购专员',
      dept_code: 'PROC',
      dept_name: '采购组',
      tier_level: 'EMP',
      available_tiers: ['EMP'],
      roles: ['ROLE_PROC_SPEC'],
      managed_channels: [],
      perm_codes: ['proc:po:read', 'proc:cost:view'],
      mask_cost_price: false,
    })
    await nextTick()
    await vi.waitFor(() => {
      expect(wrapper.html()).toContain('采购单价')
      expect(wrapper.html()).toContain('FOB包工包料')
    })

    expect(wrapper.vm.visibleColumns.length).toBe(ALL_COLUMNS.length)
    expect(wrapper.find('[data-testid="cost-mask-notice"]').exists()).toBe(false)

    const html = wrapper.html()
    expect(html).toContain('采购单价')
    expect(html).toContain('采购总金额')
    expect(html).toContain('结算条款')
    expect(html).toContain('412.5')
    expect(html).toContain('206250')
    expect(html).toContain('FOB包工包料')
    expect(wrapper.findAll('thead th')).toHaveLength(ALL_COLUMNS.length)
  })
})
