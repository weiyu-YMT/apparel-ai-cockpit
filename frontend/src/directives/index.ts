import {
  ref,
  watchEffect,
  type App,
  type Directive,
  type DirectiveBinding,
  type Ref,
  type WatchStopHandle,
} from 'vue'
import { getActivePinia } from 'pinia'
import pinia from '@/stores'
import { useAuthStore } from '@/stores/authStore'

export type PermMode = 'remove' | 'hide'
export type PermMatch = 'any' | 'all'

export interface PermBindingObject {
  perm: string | string[]
  mode?: PermMode
  match?: PermMatch
}

export type PermValue = string | string[] | PermBindingObject

interface NormalizedPermConfig {
  perms: string[]
  mode: PermMode
  match: PermMatch
}

interface PermElementRecord {
  bindingRef: Ref<PermValue | undefined>
  stop: WatchStopHandle
  anchor: Comment
  originalDisplay: string
  isDetached: boolean
}

const permElementMap = new WeakMap<HTMLElement, PermElementRecord>()

function normalizePermBinding(value: PermValue | undefined): NormalizedPermConfig {
  if (!value) {
    return { perms: [], mode: 'remove', match: 'any' }
  }
  if (typeof value === 'string') {
    const trimmed = value.trim()
    return {
      perms: trimmed ? [trimmed] : [],
      mode: 'remove',
      match: 'any',
    }
  }
  if (Array.isArray(value)) {
    return {
      perms: value.map((item) => item.trim()).filter(Boolean),
      mode: 'remove',
      match: 'any',
    }
  }
  const rawPerm = value.perm
  const perms = Array.isArray(rawPerm)
    ? rawPerm.map((item) => item.trim()).filter(Boolean)
    : rawPerm.trim()
      ? [rawPerm.trim()]
      : []

  return {
    perms,
    mode: value.mode ?? 'remove',
    match: value.match ?? 'any',
  }
}

function resolvePinia() {
  return getActivePinia() ?? pinia
}

function applyPermissionState(
  el: HTMLElement,
  record: PermElementRecord,
  config: NormalizedPermConfig,
  allowed: boolean,
): void {
  if (config.perms.length > 0) {
    el.dataset.perm = config.perms.join(',')
  } else {
    delete el.dataset.perm
  }

  if (allowed) {
    if (record.isDetached && record.anchor.parentNode) {
      record.anchor.parentNode.insertBefore(el, record.anchor)
      record.anchor.parentNode.removeChild(record.anchor)
      record.isDetached = false
    }
    if (el.dataset.permHidden === 'true') {
      el.style.display = record.originalDisplay
      el.removeAttribute('aria-hidden')
      delete el.dataset.permHidden
    }
    return
  }

  if (config.mode === 'hide') {
    if (record.isDetached && record.anchor.parentNode) {
      record.anchor.parentNode.insertBefore(el, record.anchor)
      record.anchor.parentNode.removeChild(record.anchor)
      record.isDetached = false
    }
    if (el.dataset.permHidden !== 'true') {
      record.originalDisplay = el.style.display
      el.dataset.permHidden = 'true'
    }
    el.style.display = 'none'
    el.setAttribute('aria-hidden', 'true')
    return
  }

  // 默认模式 remove：从 DOM 中物理移除未授权按钮，并通过注释锚点支持权限加载后响应式恢复
  if (!record.isDetached && el.parentNode) {
    el.parentNode.insertBefore(record.anchor, el)
    el.parentNode.removeChild(el)
    record.isDetached = true
  }
}

/**
 * v-perm 按钮与区块级权限指令（DEV-005）：
 * - 支持字符串、字符串数组或 { perm, mode: 'remove' | 'hide', match: 'any' | 'all' }
 * - 响应式监听 authStore.permCodes，未授权元素默认物理移除出 DOM
 */
export const vPerm: Directive<HTMLElement, PermValue | undefined> = {
  mounted(el: HTMLElement, binding: DirectiveBinding<PermValue | undefined>) {
    const bindingRef = ref<PermValue | undefined>(binding.value)
    const anchor = document.createComment('v-perm-anchor')
    const record: PermElementRecord = {
      bindingRef,
      stop: () => {},
      anchor,
      originalDisplay: el.style.display,
      isDetached: false,
    }

    const authStore = useAuthStore(resolvePinia())

    record.stop = watchEffect(() => {
      const config = normalizePermBinding(bindingRef.value)
      const allowed =
        config.perms.length === 0
          ? true
          : config.match === 'all'
            ? config.perms.every((code) => authStore.permCodes.has(code))
            : config.perms.some((code) => authStore.permCodes.has(code))

      applyPermissionState(el, record, config, allowed)
    })

    permElementMap.set(el, record)
  },

  updated(el: HTMLElement, binding: DirectiveBinding<PermValue | undefined>) {
    const record = permElementMap.get(el)
    if (record) {
      record.bindingRef.value = binding.value
    }
  },

  unmounted(el: HTMLElement) {
    const record = permElementMap.get(el)
    if (!record) {
      return
    }
    record.stop()
    if (record.isDetached && record.anchor.parentNode) {
      record.anchor.parentNode.removeChild(record.anchor)
    }
    permElementMap.delete(el)
  },
}

export function registerDirectives(app: App): void {
  app.directive('perm', vPerm)
}
