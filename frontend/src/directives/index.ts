import type { App, Directive, DirectiveBinding } from 'vue'

export type PermValue = string | string[]

function normalizePermValue(value: PermValue | undefined): string {
  if (!value) {
    return ''
  }
  return Array.isArray(value) ? value.join(',') : value
}

/**
 * v-perm 按钮级权限指令占位（DEV-001 工程底座）：
 * - 当前阶段安全透传并记录 data-perm 属性，便于模板提前声明权限码
 * - DEV-005 接入 API-001 与 authStore.permCodes 后，将在此处执行实际 DOM 移除/禁用逻辑
 */
export const vPerm: Directive<HTMLElement, PermValue | undefined> = {
  mounted(el: HTMLElement, binding: DirectiveBinding<PermValue | undefined>) {
    const perm = normalizePermValue(binding.value)
    if (perm) {
      el.dataset.perm = perm
    }
  },
  updated(el: HTMLElement, binding: DirectiveBinding<PermValue | undefined>) {
    const perm = normalizePermValue(binding.value)
    if (perm) {
      el.dataset.perm = perm
    } else {
      delete el.dataset.perm
    }
  },
}

export function registerDirectives(app: App): void {
  app.directive('perm', vPerm)
}
