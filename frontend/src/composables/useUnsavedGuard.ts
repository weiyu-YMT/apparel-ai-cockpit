import {
  computed,
  getCurrentInstance,
  onBeforeUnmount,
  onMounted,
  unref,
  watch,
  type ComputedRef,
  type MaybeRef,
} from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import { ElMessageBox } from 'element-plus'
import {
  useDraftRecoveryStore,
  type SavedDraftEntry,
} from '@/stores/draftRecoveryStore'

export interface UseUnsavedGuardOptions<T extends Record<string, unknown>> {
  formKey: string
  label?: string
  isDirty: MaybeRef<boolean> | (() => boolean)
  getDraftPayload: () => T
  onRestoreDraft?: (payload: T, entry: SavedDraftEntry<T>) => void
  confirmTitle?: string
  confirmMessage?: string
  routePath?: string
  /** 自定义离开确认钩子（默认为 Element Plus 二次确认弹窗，测试可按需覆盖） */
  confirmLeave?: () => Promise<boolean>
}

export interface UseUnsavedGuardReturn<T extends Record<string, unknown>> {
  dirty: ComputedRef<boolean>
  savedDraft: ComputedRef<SavedDraftEntry<T> | null>
  hasSavedDraft: ComputedRef<boolean>
  saveDraftNow: (networkProtected?: boolean) => SavedDraftEntry<T>
  restoreSavedDraft: () => SavedDraftEntry<T> | null
  clearSavedDraft: () => void
  checkBeforeLeave: () => Promise<boolean>
}

async function defaultConfirmLeave(title: string, message: string): Promise<boolean> {
  try {
    await ElMessageBox.confirm(message, title, {
      confirmButtonText: '确认离开（草稿已暂存）',
      cancelButtonText: '继续编辑',
      type: 'warning',
      distinguishCancelAndClose: true,
    })
    return true
  } catch {
    return false
  }
}

/**
 * 表单未保存离开守卫 + 断网 sessionStorage 草稿自动保护组合式函数（DEV-005）：
 * - 路由跳转拦截（onBeforeRouteLeave）
 * - 浏览器刷新/关闭拦截（window beforeunload）
 * - 断网事件（window offline）及脏数据变更自动落盘至 draftRecoveryStore
 */
export function useUnsavedGuard<T extends Record<string, unknown>>(
  options: UseUnsavedGuardOptions<T>,
): UseUnsavedGuardReturn<T> {
  const draftStore = useDraftRecoveryStore()

  const dirty = computed<boolean>(() => {
    if (typeof options.isDirty === 'function') {
      return Boolean(options.isDirty())
    }
    return Boolean(unref(options.isDirty))
  })

  const savedDraft = computed<SavedDraftEntry<T> | null>(() => {
    const entry = draftStore.drafts[options.formKey]
    return entry ? (entry as SavedDraftEntry<T>) : null
  })

  const hasSavedDraft = computed<boolean>(() => savedDraft.value !== null)

  function resolveRoutePath(): string | undefined {
    if (options.routePath) {
      return options.routePath
    }
    if (typeof window !== 'undefined') {
      return `${window.location.pathname}${window.location.search}`
    }
    return undefined
  }

  function saveDraftNow(networkProtected = false): SavedDraftEntry<T> {
    return draftStore.saveDraft(options.formKey, options.getDraftPayload(), {
      label: options.label ?? options.formKey,
      networkProtected: networkProtected || draftStore.isOffline,
      routePath: resolveRoutePath(),
    })
  }

  function restoreSavedDraft(): SavedDraftEntry<T> | null {
    const restored = draftStore.restoreDraft<T>(options.formKey)
    if (restored && options.onRestoreDraft) {
      options.onRestoreDraft(restored.payload, restored)
    }
    return restored
  }

  function clearSavedDraft(): void {
    draftStore.clearDraft(options.formKey)
  }

  async function checkBeforeLeave(): Promise<boolean> {
    if (!dirty.value) {
      return true
    }
    // 离开前始终先落盘暂存一份草稿，确保数据绝对不丢失
    saveDraftNow(draftStore.isOffline)

    const confirmTitle = options.confirmTitle ?? '当前表单存在未保存内容'
    const confirmMessage =
      options.confirmMessage ??
      '您有尚未提交的编辑内容，离开前系统已自动本地暂存草稿。确认要离开当前页面吗？'

    if (options.confirmLeave) {
      return options.confirmLeave()
    }
    return defaultConfirmLeave(confirmTitle, confirmMessage)
  }

  const unregisterLiveDraft = draftStore.registerLiveDraft(options.formKey, () => {
    if (!dirty.value) {
      return null
    }
    return {
      payload: options.getDraftPayload(),
      label: options.label ?? options.formKey,
      routePath: resolveRoutePath(),
    }
  })

  // 当系统检测到断网时，如果当前表单为脏状态则立即持久化并标记网络保护
  const stopOfflineWatch = watch(
    () => draftStore.isOffline,
    (offline) => {
      if (offline && dirty.value) {
        saveDraftNow(true)
      }
    },
  )

  const handleBeforeUnload = (event: BeforeUnloadEvent): void => {
    if (!dirty.value) {
      return
    }
    saveDraftNow(draftStore.isOffline)
    event.preventDefault()
    event.returnValue = ''
  }

  const handleWindowOffline = (): void => {
    draftStore.setOffline(true)
    if (dirty.value) {
      saveDraftNow(true)
    }
  }

  const instance = getCurrentInstance()
  if (instance) {
    onMounted(() => {
      if (typeof window !== 'undefined') {
        window.addEventListener('beforeunload', handleBeforeUnload)
        window.addEventListener('offline', handleWindowOffline)
      }
    })

    onBeforeUnmount(() => {
      stopOfflineWatch()
      unregisterLiveDraft()
      if (typeof window !== 'undefined') {
        window.removeEventListener('beforeunload', handleBeforeUnload)
        window.removeEventListener('offline', handleWindowOffline)
      }
    })

    try {
      onBeforeRouteLeave(async () => checkBeforeLeave())
    } catch {
      // 允许在非路由测试组件中安全使用
    }
  }

  return {
    dirty,
    savedDraft,
    hasSavedDraft,
    saveDraftNow,
    restoreSavedDraft,
    clearSavedDraft,
    checkBeforeLeave,
  }
}
