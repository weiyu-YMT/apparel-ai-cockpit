import { createPinia } from 'pinia'

/**
 * Pinia 根实例：
 * - DEV-001 注册 systemStore（基础设施连通性状态）
 * - DEV-005/DEV-021 扩展 authStore、cockpitAlertStore、draftRecoveryStore
 */
export const pinia = createPinia()

export default pinia
