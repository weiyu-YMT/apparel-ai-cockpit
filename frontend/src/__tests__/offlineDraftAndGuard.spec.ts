import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, nextTick, ref } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import { AxiosError } from 'axios'
import { ElMessage } from 'element-plus'
import { createPinia, setActivePinia } from 'pinia'
import { mount } from '@vue/test-utils'
import ElementPlus from 'element-plus'
import http, { ApiBizError } from '@/api/http'
import OfflineDraftBanner from '@/components/OfflineDraftBanner.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import {
  DRAFT_STORAGE_PREFIX,
  useDraftRecoveryStore,
} from '@/stores/draftRecoveryStore'

describe('断网草稿自动暂存恢复（sessionStorage）与 useUnsavedGuard 未保存离开守卫', () => {
  const originalAdapter = http.defaults.adapter

  beforeEach(() => {
    sessionStorage.clear()
    localStorage.clear()
    setActivePinia(createPinia())
  })

  afterEach(() => {
    http.defaults.adapter = originalAdapter
  })

  it('模拟断网 ERR_NETWORK 自动保护表单草稿至 sessionStorage、弹出非破坏中文提示并支持跨会话恢复', async () => {
    const warnSpy = vi
      .spyOn(ElMessage, 'warning')
      .mockImplementation(() => ({ close: () => {} }) as never)

    http.defaults.adapter = async (config) => {
      throw new AxiosError('Network Error', 'ERR_NETWORK', config)
    }

    const draftPayload = {
      spu_code: 'SPU-2026AW-099',
      rectify_summary: '已核对天猫详情页第3屏成分文案并与水洗唛保持一致，附件已上传',
      version: 2,
    }

    await expect(
      http.post('/v1/alerts/TKT-001/rectify', draftPayload, {
        meta: {
          draftKey: 'rectify:TKT-001',
          draftLabel: '工单 TKT-001 整改草稿',
          draftPayload,
        },
      }),
    ).rejects.toBeInstanceOf(ApiBizError)

    expect(warnSpy).toHaveBeenCalledWith(
      '网络中断，已为您自动本地暂存表单草稿，恢复后可一键续传',
    )

    const draftStore = useDraftRecoveryStore()
    expect(draftStore.isOffline).toBe(true)
    expect(draftStore.hasNetworkProtectedDrafts).toBe(true)

    // 直接断言 sessionStorage 已持久化
    const rawStored = sessionStorage.getItem(`${DRAFT_STORAGE_PREFIX}rectify:TKT-001`)
    expect(rawStored).toBeTruthy()

    // 模拟页面刷新重新初始化 Pinia 后仍能 100% 完整恢复草稿
    setActivePinia(createPinia())
    const freshStore = useDraftRecoveryStore()
    const restored = freshStore.restoreDraft<typeof draftPayload>('rectify:TKT-001')
    expect(restored).not.toBeNull()
    expect(restored?.networkProtected).toBe(true)
    expect(restored?.payload).toEqual(draftPayload)

    // 渲染 OfflineDraftBanner 验证离线提示与网络恢复后的续传提示
    freshStore.setOffline(true)
    const bannerWrapper = mount(OfflineDraftBanner, {
      global: {
        plugins: [ElementPlus],
      },
    })
    expect(bannerWrapper.find('[data-testid="offline-draft-banner"]').text()).toContain(
      '网络连接已中断',
    )

    // 网络恢复后显示一键续传横幅
    freshStore.setOffline(false)
    await nextTick()
    expect(bannerWrapper.find('[data-testid="offline-draft-banner"]').text()).toContain(
      '网络已恢复',
    )
    expect(bannerWrapper.find('[data-testid="banner-resume-btn"]').exists()).toBe(true)
  })

  it('useUnsavedGuard 在表单脏状态下拦截路由跳转、响应 window offline 自动暂存并拦截 beforeunload', async () => {
    const confirmLeaveMock = vi.fn<() => Promise<boolean>>().mockResolvedValue(false)

    const FormPage = defineComponent({
      name: 'MockFormPage',
      setup() {
        const summary = ref('')
        const isDirty = ref(false)
        const guard = useUnsavedGuard({
          formKey: 'po:draft-88',
          label: '采购单测算草稿',
          isDirty,
          getDraftPayload: () => ({ summary: summary.value }),
          onRestoreDraft: (payload) => {
            summary.value = String(payload.summary ?? '')
          },
          confirmLeave: confirmLeaveMock,
        })
        return { summary, isDirty, guard }
      },
      template: '<div class="form-page">{{ summary }}</div>',
    })

    const OtherPage = defineComponent({
      name: 'MockOtherPage',
      template: '<div class="other-page">Other</div>',
    })

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/form', name: 'Form', component: FormPage },
        { path: '/other', name: 'Other', component: OtherPage },
      ],
    })
    await router.push('/form')
    await router.isReady()

    const AppHost = defineComponent({
      template: '<router-view />',
    })

    const wrapper = mount(AppHost, {
      global: {
        plugins: [router],
      },
    })

    const formVm = wrapper.findComponent(FormPage).vm
    formVm.summary = '新增120件秋冬羊绒大衣追单'
    formVm.isDirty = true
    await nextTick()

    // 1. 触发浏览器 offline 事件 -> 脏表单立即自动写入 sessionStorage
    window.dispatchEvent(new Event('offline'))
    await nextTick()
    const draftStore = useDraftRecoveryStore()
    expect(draftStore.restoreDraft('po:draft-88')?.payload).toEqual({
      summary: '新增120件秋冬羊绒大衣追单',
    })

    // 2. 尝试路由离开，用户取消确认 -> 导航被拦截留在 /form
    await router.push('/other')
    expect(confirmLeaveMock).toHaveBeenCalledTimes(1)
    expect(router.currentRoute.value.path).toBe('/form')

    // 3. 触发 beforeunload 事件 -> 阻止直接关闭标签页
    const unloadEvent = new Event('beforeunload', { cancelable: true }) as BeforeUnloadEvent
    window.dispatchEvent(unloadEvent)
    expect(unloadEvent.defaultPrevented).toBe(true)

    // 4. 用户确认离开 -> 放行跳转 /other
    confirmLeaveMock.mockResolvedValueOnce(true)
    await router.push('/other')
    expect(router.currentRoute.value.path).toBe('/other')
  })
})
