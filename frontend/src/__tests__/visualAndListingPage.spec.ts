import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import type { AuthMeData } from '@/api/auth'
import * as listingsApi from '@/api/listings'
import * as visualPackagesApi from '@/api/visualPackages'
import { registerDirectives } from '@/directives'
import { createAppRouter } from '@/router'
import { useAuthStore } from '@/stores/authStore'
import ChannelListingView from '@/views/ChannelListingView.vue'
import VisualPackageView from '@/views/VisualPackageView.vue'

function makeUser(overrides: Partial<AuthMeData> = {}): AuthMeData {
  return {
    user_id: 301,
    username: 'asset_spec',
    name: '视觉素材专员',
    dept_code: 'VISUAL',
    dept_name: '视觉组',
    tier_level: 'EMP',
    available_tiers: ['EMP'],
    roles: ['ROLE_ASSET_SPEC'],
    managed_channels: [],
    perm_codes: [
      'cockpit:alerts:read',
      'product:spu:read',
      'visual:package:read',
      'visual:package:write',
      'ops:listing:read',
      'ops:listing:precheck',
    ],
    mask_cost_price: true,
    ...overrides,
  }
}

function makeListingSpecUser(): AuthMeData {
  return makeUser({
    user_id: 305,
    username: 'listing_spec',
    name: '多渠道上架专员',
    dept_code: 'OPS',
    dept_name: '运营组',
    roles: ['ROLE_LISTING_SPEC'],
    perm_codes: [
      'cockpit:alerts:read',
      'product:spu:read',
      'visual:package:read',
      'ops:listing:read',
      'ops:listing:draft',
      'ops:listing:precheck',
      'ops:listing:publish',
    ],
  })
}

describe('DEV-015 PAGE-008 五槽位素材齐套库 & PAGE-009 四渠道上架前置双检流水线', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  it('PAGE-008: 单屏分段切换（保真工作室不堆叠大表）、齐套总览 5 列精准标红缺项与跨页流转去上架', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-visual-asset'
    authStore.user = makeUser()

    const incompletePkg: visualPackagesApi.VisualPackageSummary = {
      package_id: 11,
      spu_id: 88,
      spu_code: 'SPU-2026AW-088',
      spu_name: '冬季纯羊绒双面呢大衣',
      master_status: 'VALIDATED_ACTIVE',
      package_version: 1,
      is_current: true,
      package_complete_status: 'INCOMPLETE',
      is_complete: false,
      main_1x1_ok: true,
      main_3x4_ok: false,
      white_bg_ok: true,
      skc_colors_ok: false,
      detail_slices_ok: true,
      has_size_chart_slice: true,
      missing_skc_colors: ['藏青色'],
      missing_slots: ['MAIN_3X4', 'SKC_COLOR_IMGS'],
      slot_issues: ['缺 3:4 竖版主图', '缺 SKC 颜色图: 藏青色'],
      main_1x1_cnt: 3,
      main_3x4_cnt: 0,
      white_bg_cnt: 1,
      skc_color_cnt: 1,
      required_skc_cnt: 2,
      detail_slices_cnt: 6,
      color_audit_status: 'UNAUDITED',
      white_bg_route_mode: 'PENDING',
      version: 1,
      updated_at: '2026-12-25T10:00:00+08:00',
    }

    const completePkg: visualPackagesApi.VisualPackageSummary = {
      ...incompletePkg,
      package_id: 12,
      spu_id: 89,
      spu_code: 'SPU-2026AW-089',
      spu_name: '精纺美利奴针织衫',
      package_complete_status: 'COMPLETE',
      is_complete: true,
      main_3x4_ok: true,
      skc_colors_ok: true,
      missing_skc_colors: [],
      missing_slots: [],
      slot_issues: [],
      main_3x4_cnt: 2,
      skc_color_cnt: 2,
      required_skc_cnt: 2,
      color_audit_status: 'APPROVED',
    }

    vi.spyOn(visualPackagesApi, 'listVisualPackages').mockResolvedValue({
      total: 2,
      page: 1,
      page_size: 20,
      records: [incompletePkg, completePkg],
    })
    const getDetailSpy = vi
      .spyOn(visualPackagesApi, 'getVisualPackageDetail')
      .mockImplementation(async (spu) => ({
        ...(spu === 'SPU-2026AW-089' ? completePkg : incompletePkg),
        main_1x1_urls_json: [{ url: 'minio://biz-assets/1x1.jpg' }],
        main_3x4_urls_json: spu === 'SPU-2026AW-089' ? [{ url: 'minio://biz-assets/3x4.jpg' }] : [],
        white_bg_urls_json: { main: 'minio://biz-assets/wb.png' },
        skc_color_imgs_json: { 驼色: 'minio://biz-assets/camel.jpg' },
        detail_slices_json: [{ url: 'minio://biz-assets/d1.jpg' }],
        required_skc_map: { CAM: '驼色', NVY: '藏青色' },
      }))

    const collectSpy = vi.spyOn(visualPackagesApi, 'collectVisualPackages').mockResolvedValue({
      api_id: 'API-017',
      batch_no: 'BATCH-20261225',
      total_count: 1,
      complete_count: 1,
      incomplete_count: 0,
      results: [
        {
          spu_code: 'SPU-2026AW-088',
          spu_name: '冬季纯羊绒双面呢大衣',
          package_id: 11,
          package_version: 1,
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
          detail_slices_cnt: 1,
          version: 2,
        },
      ],
      audit_log_id: 801,
      operated_at: '2026-12-25T10:02:00+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/visual/packages?spu=SPU-2026AW-088')
    await router.isReady()

    const wrapper = mount(VisualPackageView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(getDetailSpy).toHaveBeenCalledWith('SPU-2026AW-088')
      })

      // 默认进入「保真工作室」单屏模式，绝不在画布下方同时堆叠全量表格，且款式队列纯中文无英文标签
      expect(wrapper.find('[data-testid="visual-studio-workspace"]').exists()).toBe(true)
      expect(wrapper.find('[data-testid="visual-package-table"]').exists()).toBe(false)
      expect(wrapper.find('[data-testid="visual-spu-queue"]').text()).toContain('款式队列')
      expect(wrapper.find('[data-testid="visual-spu-queue"]').text()).not.toContain('Style Rail')

      // 切换至「齐套总览」单视图：5 列清爽主表精准标红 3:4 缺失与缺藏青色 SKC 图
      await wrapper.find('[data-testid="visual-tab-overview"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="slot-3x4-SPU-2026AW-088"]').exists()).toBe(true)
      })

      expect(wrapper.find('[data-testid="slot-3x4-SPU-2026AW-088"]').text()).toContain(
        '缺 3:4 竖版主图',
      )
      expect(wrapper.find('[data-testid="missing-skc-tag-SPU-2026AW-088-藏青色"]').text()).toContain(
        '缺 藏青色 SKC 图',
      )
      expect(wrapper.find('[data-testid="package-status-SPU-2026AW-088"]').text()).toContain(
        '未齐套禁上架',
      )
      expect(wrapper.find('[data-testid="package-status-SPU-2026AW-089"]').text()).toContain(
        '已齐套',
      )
      expect(wrapper.find('[data-testid="kpi-complete-count"]').text()).toBe('1')
      expect(wrapper.find('[data-testid="kpi-incomplete-count"]').text()).toBe('1')
      expect(wrapper.text()).not.toContain('unit_cost_price')

      // 回归测试：点击「补齐重扫」自动回填已有槽位与 version，补录 3:4 与藏青色后不擦除原有素材
      await wrapper.find('[data-testid="rescan-btn-SPU-2026AW-088"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="collect-3x4-url-input"]')).not.toBeNull()
      })
      const input3x4 = document.body.querySelector<HTMLInputElement>(
        '[data-testid="collect-3x4-url-input"]',
      )
      if (input3x4) {
        input3x4.value = 'minio://biz-assets/3x4.jpg'
        input3x4.dispatchEvent(new Event('input'))
      }
      const navyUrlInput = document.body.querySelector<HTMLInputElement>(
        '[data-testid="collect-skc-url-1"]',
      )
      if (navyUrlInput) {
        navyUrlInput.value = 'minio://biz-assets/navy.jpg'
        navyUrlInput.dispatchEvent(new Event('input'))
      }
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-collect-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(collectSpy).toHaveBeenCalledTimes(1)
      })
      const submittedReq = collectSpy.mock.calls[0]?.[0]
      const submittedItem = submittedReq?.items?.[0]
      expect(submittedItem?.version).toBe(1)
      expect(submittedItem?.main_1x1_assets?.length).toBe(1)
      expect(submittedItem?.main_3x4_assets?.length).toBe(1)
      expect(submittedItem?.white_bg_assets).toHaveProperty('main')
      expect(submittedItem?.skc_color_imgs).toHaveProperty('驼色')
      expect(submittedItem?.skc_color_imgs).toHaveProperty('藏青色')
      expect(submittedItem?.detail_slices?.length).toBe(1)

      // 跨页流转：已齐套款点击「通过 · 去上架 →」携带 ?spu= 跳转至 PAGE-009
      await wrapper.find('[data-testid="go-draft-btn-SPU-2026AW-089"]').trigger('click')
      await vi.waitFor(() => {
        expect(router.currentRoute.value.path).toBe('/listings/pipeline')
        expect(router.currentRoute.value.query.spu).toBe('SPU-2026AW-089')
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-009 (TC-020): 新建草稿按需滑出抽屉、异常优先折叠质检抽屉、已拦截 vs 可发布、批量上架导出 .xlsx 与绕过巡检 CHK-027', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-listing-spec'
    authStore.user = makeListingSpecUser()

    const douyinRow: listingsApi.ListingSummaryItem = {
      id: 101,
      spu_id: 88,
      spu_code: 'SPU-2026AW-088',
      spu_name: '冬季纯羊绒双面呢大衣',
      asset_package_id: 11,
      channel_code: 'DOUYIN',
      shop_code: 'MAIN_FLAGSHIP',
      channel_title: '抖音-冬季纯羊绒双面呢大衣',
      attr_check_status: 'INTERCEPTED',
      visual_precheck_status: 'INTERCEPTED',
      listing_status: 'INTERCEPTED',
      platform_item_id: null,
      platform_item_url: null,
      need_recheck: false,
      failed_attr_count: 1,
      failed_visual_count: 1,
      ticket_nos: ['ALT-CHK003-01', 'ALT-CHK025-01'],
      version: 2,
      created_at: '2026-12-25T10:00:00+08:00',
      updated_at: '2026-12-25T10:05:00+08:00',
    }

    const tmallRow: listingsApi.ListingSummaryItem = {
      ...douyinRow,
      id: 102,
      channel_code: 'TMALL',
      channel_title: '天猫-冬季纯羊绒双面呢大衣',
      attr_check_status: 'PASS',
      visual_precheck_status: 'PASS',
      listing_status: 'READY_TO_PUBLISH',
      failed_attr_count: 0,
      failed_visual_count: 0,
      ticket_nos: [],
    }

    const listSpy = vi.spyOn(listingsApi, 'listChannelListings').mockResolvedValue({
      total: 25,
      page: 1,
      page_size: 20,
      tab_counts: {
        all: 25,
        pending_check: 0,
        intercepted: 1,
        ready_to_publish: 1,
        published: 0,
      },
      records: [douyinRow, tmallRow],
    })

    const detailPayload: listingsApi.ListingDetailItem = {
      ...douyinRow,
      pit_mapping_payload_json: {
        qc_report_url: '',
        default_ship_window: '48H',
        ship_template_id: 'TPL-DY-STD-48H',
      },
      attr_12_check_json: {
        passed: false,
        ticket_no: 'ALT-CHK003-01',
        failed_attrs: ['qc_report: 缺失有效质检报告'],
        items: [
          {
            key: 'qc_report',
            label: '质检报告',
            passed: false,
            status: 'FAIL',
            detail: '缺失有效质检报告链接',
          },
          {
            key: 'customs_declaration',
            label: '进口报关单',
            passed: true,
            status: 'EXEMPT_DOMESTIC',
            detail: '国产款免报关单',
          },
        ],
      },
      visual_4_precheck_json: {
        passed: false,
        ticket_no: 'ALT-CHK025-01',
        degraded_to_manual: false,
        failed_visual_items: ['sku_color_image_match: 藏青色 SKU 错挂驼色图'],
        items: [
          {
            key: 'sku_color_image_match',
            label: '颜色与规格图匹配',
            passed: false,
            status: 'FAIL',
            detail: 'SKU 藏青色 所挂图片识别为 驼色',
            annotations: [],
          },
        ],
      },
      online_patrol_snapshot_json: {},
    }
    vi.spyOn(listingsApi, 'getChannelListingDetail').mockResolvedValue(detailPayload)
    const patchSpy = vi.spyOn(listingsApi, 'patchChannelListing').mockResolvedValue({
      ...detailPayload,
      version: 3,
      pit_mapping_payload_json: {
        qc_report_url: 'minio://biz-assets/qc/SPU-088-qc.pdf',
        default_ship_window: '48H',
        ship_template_id: 'TPL-DY-STD-48H',
      },
    })

    const publishSpy = vi.spyOn(listingsApi, 'batchPublishOrPatrol')
    publishSpy.mockResolvedValueOnce({
      api_id: 'API-022',
      mode: 'PUBLISH_READY',
      adapter_mode: 'EXCEL_FALLBACK',
      published_list: [
        {
          listing_id: 102,
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          shop_code: 'MAIN_FLAGSHIP',
          platform_item_id: 'TMALL-88001',
          platform_item_url: 'https://tmall.example/item/TMALL-88001',
          pit_mapping_ok: true,
          version: 3,
        },
      ],
      intercepted_list: [
        {
          listing_id: 101,
          spu_code: 'SPU-2026AW-088',
          channel_code: 'DOUYIN',
          listing_status: 'INTERCEPTED',
          block_reasons: ['12项属性未通过(CHK-003)', '4项视觉未通过(CHK-025)'],
        },
      ],
      bypass_findings: [],
      bypass_alert_tickets: [],
      export_package_name: 'listing-pack-20261225.xlsx',
      export_file_url: '/api/v1/listings/export-packages/listing-pack-20261225.xlsx',
      degraded_to_excel: false,
      fallback_error_code: null,
      audit_log_id: 901,
      operated_at: '2026-12-25T10:10:00+08:00',
    })

    const downloadSpy = vi
      .spyOn(listingsApi, 'downloadListingExportPackage')
      .mockResolvedValue({
        blob: new Blob(['xlsx-bytes']),
        filename: 'listing-pack-20261225.xlsx',
      })
    vi.spyOn(listingsApi, 'triggerExportBlobDownload').mockImplementation(() => {})

    const router = createAppRouter(createMemoryHistory())
    await router.push('/listings/pipeline')
    await router.isReady()

    const wrapper = mount(ChannelListingView, {
      attachTo: document.body,
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    try {
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="listing-status-101"]').exists()).toBe(true)
      })

      // 主屏 5 列：被拦截行明确显示「已拦截」（绝不显示可发布），合规行显示「可发布」
      expect(wrapper.find('[data-testid="listing-status-101"]').text()).toBe('已拦截')
      expect(wrapper.find('[data-testid="listing-status-102"]').text()).toBe('可发布')
      expect(wrapper.find('[data-testid="flow-back-visual-101"]').text()).toContain('回视觉台')

      // 点击「查看质检」唤起异常优先折叠质检抽屉：置顶展开未通过项，将其余 14 项折叠为单行摘要
      await wrapper.find('[data-testid="inspect-listing-btn-101"]').trigger('click')
      await vi.waitFor(() => {
        expect(wrapper.find('[data-testid="failed-checks-section"]').exists()).toBe(true)
      })

      expect(wrapper.find('[data-testid="chk003-ticket-badge"]').text()).toContain('ALT-CHK003-01')
      expect(wrapper.find('[data-testid="chk025-ticket-badge"]').text()).toContain('ALT-CHK025-01')
      expect(wrapper.find('[data-testid="attr-cell-qc_report"]').text()).toContain(
        '缺失有效质检报告',
      )
      expect(wrapper.find('[data-testid="visual-card-sku_color_image_match"]').text()).toContain(
        '藏青色',
      )
      expect(wrapper.find('[data-testid="visual-card-sku_color_image_match"]').text()).toContain(
        '驼色',
      )
      expect(wrapper.find('[data-testid="passed-checks-collapsible"]').text()).toContain('14 项校验')
      expect(wrapper.vm.passedChecksExpanded).toBe(false)
      await wrapper.find('[data-testid="passed-checks-collapsible"]').trigger('click')
      expect(wrapper.vm.passedChecksExpanded).toBe(true)

      // 勾选抖音(#101) + 天猫(#102) 执行批量上架 API-022
      await wrapper.find('[data-testid="select-listing-101"] input').setValue(true)
      await wrapper.find('[data-testid="select-listing-102"] input').setValue(true)
      await wrapper.find('[data-testid="batch-publish-btn"]').trigger('click')

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="published-item-102"]')).not.toBeNull()
      })
      expect(
        document.body.querySelector('[data-testid="published-item-102"]')?.textContent,
      ).toContain('TMALL-88001')
      expect(
        document.body.querySelector('[data-testid="intercepted-item-101"]')?.textContent,
      ).toContain('CHK-003')

      // 1 键认证下载 .xlsx 坑位回填包
      const downloadBtn = document.body.querySelector<HTMLButtonElement>(
        '[data-testid="download-export-pack-btn"]',
      )
      expect(downloadBtn).not.toBeNull()
      downloadBtn?.click()
      await vi.waitFor(() => {
        expect(downloadSpy).toHaveBeenCalledWith(
          '/api/v1/listings/export-packages/listing-pack-20261225.xlsx',
        )
      })

      // PATROL_BYPASS 巡检捕获私自上架的小红书 SPU-095 -> CHK-027
      publishSpy.mockResolvedValueOnce({
        api_id: 'API-022',
        mode: 'PATROL_BYPASS',
        adapter_mode: 'EXCEL_FALLBACK',
        published_list: [],
        intercepted_list: [],
        bypass_findings: [
          {
            spu_code: 'SPU-2026AW-095',
            channel_code: 'XIAOHONGSHU',
            shop_code: 'MAIN_FLAGSHIP',
            platform_item_id: 'XHS-95001',
            reason: '未通过 12+4 双检私自上架小红书后台',
            ticket_no: 'ALT-CHK027-95',
          },
        ],
        bypass_alert_tickets: ['ALT-CHK027-95'],
        export_package_name: null,
        export_file_url: null,
        degraded_to_excel: false,
        fallback_error_code: null,
        audit_log_id: 902,
        operated_at: '2026-12-25T10:12:00+08:00',
      })

      await wrapper.find('[data-testid="open-patrol-bypass-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="patrol-spu-input"]')).not.toBeNull()
      })
      const spuInput = document.body.querySelector<HTMLInputElement>(
        '[data-testid="patrol-spu-input"]',
      )
      const itemIdInput = document.body.querySelector<HTMLInputElement>(
        '[data-testid="patrol-item-id-input"]',
      )
      if (spuInput) {
        spuInput.value = 'SPU-2026AW-095'
        spuInput.dispatchEvent(new Event('input'))
      }
      if (itemIdInput) {
        itemIdInput.value = 'XHS-95001'
        itemIdInput.dispatchEvent(new Event('input'))
      }
      const runPatrolBtn = document.body.querySelector<HTMLButtonElement>(
        '[data-testid="run-patrol-bypass-btn"]',
      )
      runPatrolBtn?.click()

      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="patrol-bypass-results"]')).not.toBeNull()
      })
      const patrolText =
        document.body.querySelector('[data-testid="patrol-bypass-results"]')?.textContent ?? ''
      expect(patrolText).toContain('ALT-CHK027-95')
      expect(patrolText).toContain('SPU-2026AW-095')

      // 回归测试：分页条在 total > page_size 时渲染，切换页签触发后端 listing_status 查询
      expect(wrapper.find('[data-testid="listings-pagination"]').exists()).toBe(true)
      await wrapper.find('[data-testid="tab-intercepted"] input').trigger('change')
      await vi.waitFor(() => {
        expect(
          listSpy.mock.calls.some((call) => call[0]?.listing_status === 'INTERCEPTED'),
        ).toBe(true)
      })

      // 回归测试：Patch 补正抽屉准确回填并提交 default_ship_window 与 ship_template_id
      await wrapper.find('[data-testid="open-patch-drawer-btn"]').trigger('click')
      await vi.waitFor(() => {
        expect(document.body.querySelector('[data-testid="patch-qc-report-input"]')).not.toBeNull()
      })
      const qcInput = document.body.querySelector<HTMLInputElement>(
        '[data-testid="patch-qc-report-input"]',
      )
      if (qcInput) {
        qcInput.value = 'minio://biz-assets/qc/SPU-088-qc.pdf'
        qcInput.dispatchEvent(new Event('input'))
      }
      document.body
        .querySelector<HTMLButtonElement>('[data-testid="submit-patch-btn"]')
        ?.click()

      await vi.waitFor(() => {
        expect(patchSpy).toHaveBeenCalledTimes(1)
      })
      const patchPayload = patchSpy.mock.calls[0]?.[1]
      expect(patchPayload?.pit_mapping_payload_json).toEqual({
        qc_report_url: 'minio://biz-assets/qc/SPU-088-qc.pdf',
        default_ship_window: '48H',
        ship_template_id: 'TPL-DY-STD-48H',
      })
    } finally {
      wrapper.unmount()
    }
  })

  it('PAGE-009 跨页带参 (?spu=) 自动唤起新建草稿抽屉 & AI 10s 超时安全降级 (50301) 展开人工清单', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-listing-spec'
    authStore.user = makeListingSpecUser()

    const draftRow: listingsApi.ListingSummaryItem = {
      id: 201,
      spu_id: 88,
      spu_code: 'SPU-2026AW-088',
      spu_name: '冬季纯羊绒双面呢大衣',
      asset_package_id: 11,
      channel_code: 'TMALL',
      shop_code: 'MAIN_FLAGSHIP',
      channel_title: '天猫-羊绒大衣',
      attr_check_status: 'PENDING',
      visual_precheck_status: 'PENDING',
      listing_status: 'DRAFT',
      platform_item_id: null,
      platform_item_url: null,
      need_recheck: false,
      failed_attr_count: 0,
      failed_visual_count: 0,
      ticket_nos: [],
      version: 1,
      created_at: '2026-12-25T10:00:00+08:00',
      updated_at: '2026-12-25T10:00:00+08:00',
    }

    vi.spyOn(listingsApi, 'listChannelListings').mockResolvedValue({
      total: 1,
      page: 1,
      page_size: 20,
      tab_counts: {
        all: 1,
        pending_check: 1,
        intercepted: 0,
        ready_to_publish: 0,
        published: 0,
      },
      records: [draftRow],
    })
    vi.spyOn(listingsApi, 'getChannelListingDetail').mockResolvedValue({
      ...draftRow,
      pit_mapping_payload_json: {},
      attr_12_check_json: {},
      visual_4_precheck_json: {},
      online_patrol_snapshot_json: {},
    })

    vi.spyOn(listingsApi, 'runListingPrecheck').mockResolvedValue({
      api_id: 'API-021',
      observation_only: false,
      ready_count: 0,
      intercepted_count: 0,
      degraded_count: 1,
      results: [
        {
          listing_id: 201,
          spu_code: 'SPU-2026AW-088',
          channel_code: 'TMALL',
          attr_12_passed: true,
          attr_items: [],
          failed_attrs: [],
          visual_4_passed: false,
          visual_items: [],
          failed_visual_items: [],
          overall_status: 'DRAFT',
          observation_only: false,
          degraded_to_manual: true,
          fallback_error_code: 50301,
          degraded_reason: 'OCR/视觉子服务超过 10s 超时，已安全降级为 4 项人工逐项核对清单',
          manual_checklist: [
            '1. 人工核对色号色调与实拍原图一致',
            '2. 人工检查主图/详情无广告法极限违禁词',
            '3. 人工核验全部 SKU 颜色与对应规格图一致',
            '4. 人工核验 1:1/3:4 尺寸裁剪与边距合规',
          ],
          ticket_nos: [],
          version: 2,
        },
      ],
      audit_log_id: 903,
      operated_at: '2026-12-25T10:20:00+08:00',
    })

    const router = createAppRouter(createMemoryHistory())
    await router.push('/listings/pipeline?spu=SPU-2026AW-089')
    await router.isReady()

    const wrapper = mount(ChannelListingView, {
      global: {
        plugins: [ElementPlus, router, { install: registerDirectives }],
      },
    })

    // 从 PAGE-008 携带 ?spu= 到达时自动预填货号并唤起新建草稿抽屉
    await vi.waitFor(() => {
      expect(wrapper.vm.draftDrawerVisible).toBe(true)
      expect(wrapper.find('[data-testid="select-listing-201"]').exists()).toBe(true)
    })
    const genTextarea = wrapper.find<HTMLTextAreaElement>('[data-testid="gen-spu-codes-input"]')
    expect(genTextarea.element.value).toBe('SPU-2026AW-089')

    await wrapper.find('[data-testid="select-listing-201"] input').setValue(true)
    await wrapper.find('[data-testid="run-precheck-btn"]').trigger('click')

    await vi.waitFor(() => {
      expect(wrapper.find('[data-testid="ai-timeout-degraded-banner"]').exists()).toBe(true)
    })
    const checklistText = wrapper.find('[data-testid="manual-checklist-items"]').text()
    expect(checklistText).toContain('1. 人工核对色号色调与实拍原图一致')
    expect(checklistText).toContain('4. 人工核验 1:1/3:4 尺寸裁剪与边距合规')
  })

  it('路由守卫 RBAC: 放行授权角色访问 /visual/packages 与 /listings/pipeline，拦截 ROLE_CS_SPEC 至 /403', async () => {
    const authStore = useAuthStore()
    authStore.token = 'jwt-listing'
    authStore.user = makeListingSpecUser()

    const router = createAppRouter(createMemoryHistory())
    await router.push('/visual/packages')
    await router.isReady()
    expect(router.currentRoute.value.path).toBe('/visual/packages')

    await router.push('/listings/pipeline')
    expect(router.currentRoute.value.path).toBe('/listings/pipeline')

    // 切换为一线客服 (无 visual:package:read / ops:listing:read) -> 拦截至 /403
    authStore.user = makeUser({
      user_id: 401,
      username: 'cs_only',
      dept_code: 'CS',
      roles: ['ROLE_CS_SPEC'],
      perm_codes: ['cockpit:alerts:read', 'product:spu:read', 'cs:assistant:use'],
    })

    await router.push('/visual/packages')
    expect(router.currentRoute.value.path).toBe('/403')

    await router.push('/listings/pipeline')
    expect(router.currentRoute.value.path).toBe('/403')
  })
})
