<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  Bell,
  Box,
  ChatDotRound,
  DataAnalysis,
  Expand,
  Fold,
  Goods,
  Grid,
  Headset,
  InfoFilled,
  Monitor,
  Picture,
  Search,
  ShoppingCart,
  SwitchButton,
  Tickets,
  UploadFilled,
  UserFilled,
  VideoCamera,
  Warning,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { listDevAccountsApi, type DevSandboxAccount } from '@/api/auth'
import {
  formatDeptDisplayName,
  formatUserIdentitySubtitle,
  getPermittedNavItems,
  groupNavItemsByCategory,
  type NavMenuGroup,
  type NavMenuItem,
} from '@/config/navigation'
import {
  DEFAULT_DEV_QUICK_ROLES,
  isDevAutoLoginEnabled,
  useAuthStore,
  type DevQuickRoleOption,
} from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'
import { useDraftRecoveryStore } from '@/stores/draftRecoveryStore'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()
const draftStore = useDraftRecoveryStore()

const appTitle = import.meta.env.VITE_APP_TITLE || 'Atelier Jewel · 服装多渠道 AI 协同驾驶舱'
const quickJumpVisible = ref<boolean>(false)
const quickJumpKeyword = ref<string>('')
const alertPopoverVisible = ref<boolean>(false)
const isRailCollapsed = ref<boolean>(false)
const userToggledRail = ref<boolean>(false)
const devAutoLoginOn = computed<boolean>(() => isDevAutoLoginEnabled())
const quickRoleOptions = ref<DevQuickRoleOption[]>([...DEFAULT_DEV_QUICK_ROLES])
const switchingRole = ref<string>('')

const totalOpenAlerts = computed<number>(
  () => alertStore.redCount + alertStore.yellowCount + alertStore.blueCount,
)

const COST_VISIBLE_ROLES = new Set(['ROLE_GM', 'ROLE_PROC_SPEC', 'ROLE_DEPT_HEAD'])

function isSystemAdminAccount(acc: DevSandboxAccount): boolean {
  return acc.username === 'sys_admin' || (acc.role_codes ?? []).includes('ROLE_SYS_ADMIN')
}

function mergeDevAccounts(accounts: DevSandboxAccount[]): DevQuickRoleOption[] {
  const businessAccounts = accounts.filter((acc) => !isSystemAdminAccount(acc))
  if (businessAccounts.length === 0) {
    return [...DEFAULT_DEV_QUICK_ROLES]
  }
  const byUsername = new Map<string, DevSandboxAccount>()
  for (const acc of businessAccounts) {
    if (acc.username) {
      byUsername.set(acc.username, acc)
    }
  }
  const ordered: DevQuickRoleOption[] = []
  for (const preset of DEFAULT_DEV_QUICK_ROLES) {
    const live = byUsername.get(preset.username)
    if (live) {
      ordered.push({
        username: live.username,
        label: live.real_name || live.name || preset.label,
        deptTag: formatDeptDisplayName(live.dept_name, live.dept_code) || preset.deptTag,
        maskedCost:
          typeof live.mask_cost_price === 'boolean'
            ? live.mask_cost_price
            : !live.role_codes.some((r) => COST_VISIBLE_ROLES.has(r)),
      })
      byUsername.delete(preset.username)
    } else {
      ordered.push(preset)
    }
  }
  for (const extra of byUsername.values()) {
    if (ordered.length >= 10) break
    ordered.push({
      username: extra.username,
      label: extra.real_name || extra.name || extra.username,
      deptTag: formatDeptDisplayName(extra.dept_name, extra.dept_code),
      maskedCost:
        typeof extra.mask_cost_price === 'boolean'
          ? extra.mask_cost_price
          : !extra.role_codes.some((r) => COST_VISIBLE_ROLES.has(r)),
    })
  }
  return ordered
}

async function hydrateDevQuickRoles(): Promise<void> {
  if (!devAutoLoginOn.value) {
    return
  }
  try {
    const accounts = await listDevAccountsApi()
    quickRoleOptions.value = mergeDevAccounts(accounts)
  } catch {
    quickRoleOptions.value = [...DEFAULT_DEV_QUICK_ROLES]
  }
}

async function handleQuickSwitchRole(username: string): Promise<void> {
  if (!username || switchingRole.value) {
    return
  }
  switchingRole.value = username
  try {
    const res = await authStore.autoLoginAs(username)
    alertStore.reset()
    ElMessage.success(`已切换为 ${res.user.name}`)
    await router.push(authStore.defaultRouteForTier())
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '切换预览岗位失败')
  } finally {
    switchingRole.value = ''
  }
}

const userIdentitySubtitle = computed<string>(() => formatUserIdentitySubtitle(authStore.user))

const visibleNavItems = computed<NavMenuItem[]>(() => {
  if (!authStore.isAuthenticated || !authStore.user) {
    return []
  }
  return getPermittedNavItems(authStore.user, (code) => authStore.hasPerm(code))
})

const groupedNavItems = computed<NavMenuGroup[]>(() =>
  groupNavItemsByCategory(visibleNavItems.value),
)

const filteredQuickJumpItems = computed<NavMenuItem[]>(() => {
  const kw = quickJumpKeyword.value.trim().toLowerCase()
  if (!kw) {
    return visibleNavItems.value
  }
  return visibleNavItems.value.filter(
    (item) =>
      item.navLabel.toLowerCase().includes(kw) ||
      item.title.toLowerCase().includes(kw) ||
      item.pageId.toLowerCase().includes(kw) ||
      item.group.toLowerCase().includes(kw) ||
      item.description.toLowerCase().includes(kw),
  )
})

const groupedQuickJumpItems = computed<NavMenuGroup[]>(() =>
  groupNavItemsByCategory(filteredQuickJumpItems.value),
)

const currentNavItem = computed<NavMenuItem | null>(
  () => visibleNavItems.value.find((item) => item.path === route.path) ?? null,
)

const currentPageTitle = computed<string>(
  () =>
    currentNavItem.value?.title ||
    (typeof route.meta.title === 'string' && route.meta.title.trim() ? route.meta.title : '') ||
    'Atelier Jewel',
)

const NAV_ICON_MAP: Record<string, Component> = {
  cockpit: Grid,
  'alerts-center': Warning,
  reports: DataAnalysis,
  products: Goods,
  'live-schedules': VideoCamera,
  suppliers: UserFilled,
  samples: Tickets,
  'visual-packages': Picture,
  'listings-pipeline': UploadFilled,
  'risk-compliance': Bell,
  'inventory-orders': Box,
  'ops-insight-progress': ChatDotRound,
  procurement: ShoppingCart,
  'cs-assistant': Headset,
  'system-health': Monitor,
}

const canViewSystemHealth = computed<boolean>(
  () =>
    (authStore.user?.tier_level === 'ADMIN' ||
      Boolean(authStore.user?.roles.includes('ROLE_SYS_ADMIN'))) &&
    authStore.hasPerm('sys:health:read'),
)

function resolveNavIcon(key: string): Component {
  return NAV_ICON_MAP[key] ?? Grid
}

function handleNavigate(path: string): void {
  quickJumpVisible.value = false
  alertPopoverVisible.value = false
  if (route.path !== path) {
    void router.push(path)
  }
}

function openQuickJump(): void {
  if (!authStore.isAuthenticated) {
    return
  }
  quickJumpKeyword.value = ''
  quickJumpVisible.value = true
}

function handleGlobalKeydown(ev: KeyboardEvent): void {
  if ((ev.metaKey || ev.ctrlKey) && ev.key.toLowerCase() === 'k') {
    if (!authStore.isAuthenticated) {
      return
    }
    ev.preventDefault()
    openQuickJump()
  }
}

function handleLogout(): void {
  authStore.logout({ manual: true })
  alertStore.reset()
  void router.push({ name: 'Login' })
}

function toggleRailCollapsed(): void {
  userToggledRail.value = true
  isRailCollapsed.value = !isRailCollapsed.value
}

function syncResponsiveRail(): void {
  if (typeof window === 'undefined' || userToggledRail.value) {
    return
  }
  if (window.innerWidth > 0 && window.innerWidth < 1024) {
    isRailCollapsed.value = true
  } else {
    isRailCollapsed.value = false
  }
}

onMounted(() => {
  if (typeof window !== 'undefined') {
    syncResponsiveRail()
    window.addEventListener('keydown', handleGlobalKeydown)
    window.addEventListener('resize', syncResponsiveRail)
  }
  if (devAutoLoginOn.value) {
    void hydrateDevQuickRoles()
  }
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleGlobalKeydown)
    window.removeEventListener('resize', syncResponsiveRail)
  }
})
</script>

<template>
  <div
    class="aj-shell"
    :class="{ 'is-authenticated': authStore.isAuthenticated && authStore.user }"
    :data-tier="authStore.isAuthenticated ? authStore.activeTier : 'GUEST'"
  >
    <!-- Categorized Charcoal Sidebar (216px default expanded / 68px optional collapsed) -->
    <aside
      v-if="authStore.isAuthenticated && authStore.user"
      class="aj-rail"
      :class="{ 'is-collapsed': isRailCollapsed }"
      aria-label="工作台侧边导航"
      data-testid="workbench-sidebar"
    >
      <div class="aj-rail__brand-bar">
        <button
          type="button"
          class="aj-rail__brand-btn"
          :title="appTitle"
          @click="handleNavigate(authStore.defaultRouteForTier())"
        >
          <span class="aj-rail__logo">A</span>
          <span v-if="!isRailCollapsed" class="aj-rail__brand-title">女装协同工作台</span>
        </button>

        <button
          type="button"
          class="aj-rail__toggle"
          :aria-label="isRailCollapsed ? '展开侧边栏' : '收起侧边栏'"
          :title="isRailCollapsed ? '展开侧边栏' : '收起侧边栏'"
          data-testid="rail-collapse-toggle"
          @click="toggleRailCollapsed"
        >
          <el-icon>
            <Expand v-if="isRailCollapsed" />
            <Fold v-else />
          </el-icon>
        </button>
      </div>

      <nav class="aj-rail__nav" aria-label="主功能导航">
        <div
          v-for="(group, gIdx) in groupedNavItems"
          :key="group.group"
          class="aj-rail__group"
          :class="{ 'is-first': gIdx === 0 }"
        >
          <div
            v-if="!isRailCollapsed"
            class="aj-rail__group-label"
            :data-testid="`nav-group-${group.group}`"
          >
            {{ group.group }}
          </div>
          <div
            v-else-if="gIdx > 0"
            class="aj-rail__group-divider"
            aria-hidden="true"
          />

          <el-tooltip
            v-for="item in group.items"
            :key="item.key"
            :content="item.navLabel"
            placement="right"
            :show-after="120"
            :disabled="!isRailCollapsed"
          >
            <button
              type="button"
              class="aj-rail__item"
              :class="{ 'is-active': route.path === item.path }"
              :aria-label="item.navLabel"
              :title="isRailCollapsed ? item.navLabel : undefined"
              :data-testid="`nav-item-${item.key}`"
              @click="handleNavigate(item.path)"
            >
              <span class="aj-rail__pip" aria-hidden="true" />
              <el-icon class="aj-rail__icon">
                <component :is="resolveNavIcon(item.key)" />
              </el-icon>
              <span v-if="!isRailCollapsed" class="aj-rail__label">{{ item.navLabel }}</span>
            </button>
          </el-tooltip>
        </div>
      </nav>

      <!-- Bottom User Identity Dropdown + Subtle Compliance Info Popover -->
      <div class="aj-rail__footer">
        <el-dropdown trigger="click" placement="right-end">
          <button
            type="button"
            class="aj-rail__user-btn"
            :title="`${authStore.user.name} · ${authStore.user.dept_name}`"
            aria-label="当前账号菜单"
            data-testid="rail-avatar-trigger"
          >
            <span class="aj-rail__avatar">{{ authStore.user.name.slice(0, 1) }}</span>
            <span v-if="!isRailCollapsed" class="aj-rail__user-name">{{ authStore.user.name }}</span>
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>
                <div class="wb-user-dropdown-info">
                  <div class="wb-user-dropdown-name">{{ authStore.user.name }}</div>
                  <div v-if="userIdentitySubtitle" class="wb-user-dropdown-sub">
                    {{ userIdentitySubtitle }}
                  </div>
                </div>
              </el-dropdown-item>
              <template v-if="devAutoLoginOn">
                <el-dropdown-item divided disabled>
                  <span class="wb-role-switch-heading">切换预览岗位</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="role in quickRoleOptions"
                  :key="`rail-role-${role.username}`"
                  :disabled="switchingRole === role.username"
                  @click="handleQuickSwitchRole(role.username)"
                >
                  <div class="wb-role-switch-row">
                    <span class="wb-role-switch-name">
                      <span
                        v-if="authStore.user.username === role.username"
                        class="wb-role-active-dot"
                      />
                      {{ role.label }}
                    </span>
                    <span v-if="role.deptTag" class="wb-role-dept">{{ role.deptTag }}</span>
                  </div>
                </el-dropdown-item>
              </template>
              <el-dropdown-item
                v-if="canViewSystemHealth"
                divided
                @click="handleNavigate('/system-health')"
              >
                基础设施连通自检
              </el-dropdown-item>
              <el-dropdown-item :divided="!canViewSystemHealth" @click="handleLogout">
                <el-icon><SwitchButton /></el-icon>
                <span>退出登录</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>

        <el-popover placement="right-end" :width="268" trigger="click">
          <template #reference>
            <button
              type="button"
              class="aj-rail__info"
              aria-label="隐私与协同说明"
              title="隐私与协同说明"
              data-testid="rail-info-trigger"
            >
              <el-icon><InfoFilled /></el-icon>
            </button>
          </template>
          <div class="aj-rail-info-card" data-testid="rail-info-popover">
            <div class="aj-rail-info-card__title">隐私与协同说明</div>
            <p class="aj-rail-info-card__desc">
              采购成本按岗位自动物理隔离 · AI 建议仅供辅助决策，合规与定价判定权归平台及人工复核。
            </p>
          </div>
        </el-popover>
      </div>
    </aside>

    <!-- Main Right Shell (Calm 3-Anchor 64px Header + Breathing Limestone Canvas) -->
    <div class="aj-shell__body">
      <header class="aj-topbar">
        <div class="aj-topbar__left">
          <button
            type="button"
            class="aj-brand-crumb"
            @click="
              handleNavigate(
                authStore.isAuthenticated ? authStore.defaultRouteForTier() : '/system-health',
              )
            "
          >
            <span class="aj-brand-crumb__page">{{ currentPageTitle }}</span>
          </button>

          <span v-if="!authStore.isAuthenticated" class="aj-pill aj-pill--muted">访客诊断模式</span>
        </div>

        <div class="aj-topbar__right">
          <!-- 离线或草稿暂存微标（仅触发时出现） -->
          <span
            v-if="draftStore.isOffline"
            class="aj-pill aj-pill--danger"
            data-testid="header-offline-tag"
          >
            <span class="aj-pill__dot aj-breathe-dot" aria-hidden="true" />
            离线保护中
          </span>
          <span
            v-else-if="draftStore.hasRecoverableDrafts"
            class="aj-pill aj-pill--warning"
            data-testid="header-draft-count"
          >
            <span class="aj-pill__dot" aria-hidden="true" />
            暂存草稿 {{ draftStore.allDraftList.length }}
          </span>

          <!-- Anchor 1: ⌘K 搜索 -->
          <button
            v-if="authStore.isAuthenticated"
            type="button"
            class="aj-cmdk-btn"
            data-testid="cmd-k-trigger"
            @click="openQuickJump"
          >
            <el-icon><Search /></el-icon>
            <span class="aj-cmdk-btn__placeholder">搜索</span>
            <kbd class="aj-cmdk-btn__kbd">⌘K</kbd>
          </button>

          <!-- Anchor 2: 紧凑异常铃铛 Popover -->
          <el-popover
            v-if="authStore.isAuthenticated"
            v-model:visible="alertPopoverVisible"
            placement="bottom-end"
            :width="248"
            trigger="click"
          >
            <template #reference>
              <button
                type="button"
                class="wb-alert-bell"
                data-testid="cockpit-alert-pills"
                aria-label="未闭环预警提醒"
                title="未闭环预警提醒"
              >
                <el-icon class="wb-alert-bell__icon"><Bell /></el-icon>
                <span
                  v-if="alertStore.redCount > 0"
                  class="wb-alert-bell__dot is-red aj-breathe-dot"
                  aria-hidden="true"
                />
                <span
                  v-else-if="totalOpenAlerts > 0"
                  class="wb-alert-bell__dot is-muted"
                  aria-hidden="true"
                />
              </button>
            </template>

            <div class="wb-alert-popover">
              <div class="wb-alert-popover__head">
                <span class="wb-alert-popover__title">未闭环预警</span>
                <span class="wb-alert-popover__total aj-num">{{ totalOpenAlerts }} 条</span>
              </div>
              <div class="wb-alert-popover__rows">
                <div class="wb-alert-popover__row" data-testid="alert-count-red">
                  <span class="wb-alert-popover__label">
                    <span class="wb-alert-popover__dot is-red" aria-hidden="true" />
                    红灯紧急
                  </span>
                  <span class="wb-alert-popover__val is-red aj-num">{{ alertStore.redCount }}</span>
                </div>
                <div class="wb-alert-popover__row" data-testid="alert-count-yellow">
                  <span class="wb-alert-popover__label">
                    <span class="wb-alert-popover__dot is-yellow" aria-hidden="true" />
                    黄灯关注
                  </span>
                  <span class="wb-alert-popover__val aj-num">{{ alertStore.yellowCount }}</span>
                </div>
                <div class="wb-alert-popover__row" data-testid="alert-count-blue">
                  <span class="wb-alert-popover__label">
                    <span class="wb-alert-popover__dot is-blue" aria-hidden="true" />
                    蓝灯提示
                  </span>
                  <span class="wb-alert-popover__val aj-num">{{ alertStore.blueCount }}</span>
                </div>
              </div>
              <button
                type="button"
                class="aj-flow-link aj-flow-link--accent wb-alert-popover__cta"
                data-testid="alert-popover-goto"
                @click="handleNavigate('/alerts')"
              >
                前往异常督办 →
              </button>
            </div>
          </el-popover>

          <!-- Anchor 3: 极简用户菜单 -->
          <el-dropdown
            v-if="authStore.isAuthenticated && authStore.user"
            trigger="click"
            :teleported="false"
          >
            <button type="button" class="wb-user-trigger" data-testid="user-menu-trigger">
              <span class="wb-user-avatar">{{ authStore.user.name.slice(0, 1) }}</span>
              <span class="wb-user-name">{{ authStore.user.name }}</span>
              <el-icon class="wb-user-caret"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  <div class="wb-user-dropdown-info" data-testid="user-profile-header">
                    <div class="wb-user-dropdown-name">{{ authStore.user.name }}</div>
                    <div v-if="userIdentitySubtitle" class="wb-user-dropdown-sub">
                      {{ userIdentitySubtitle }}
                    </div>
                  </div>
                </el-dropdown-item>
                <template v-if="devAutoLoginOn">
                  <el-dropdown-item divided disabled>
                    <span class="wb-role-switch-heading">切换预览岗位</span>
                  </el-dropdown-item>
                  <el-dropdown-item
                    v-for="role in quickRoleOptions"
                    :key="`top-role-${role.username}`"
                    :disabled="switchingRole === role.username"
                    :data-testid="`quick-role-${role.username}`"
                    @click="handleQuickSwitchRole(role.username)"
                  >
                    <div class="wb-role-switch-row">
                      <span class="wb-role-switch-name">
                        <span
                          v-if="authStore.user.username === role.username"
                          class="wb-role-active-dot"
                        />
                        {{ role.label }}
                      </span>
                      <span v-if="role.deptTag" class="wb-role-dept">{{ role.deptTag }}</span>
                    </div>
                  </el-dropdown-item>
                </template>
                <el-dropdown-item
                  v-if="canViewSystemHealth"
                  divided
                  @click="handleNavigate('/system-health')"
                >
                  基础设施连通自检
                </el-dropdown-item>
                <el-dropdown-item
                  :divided="!canViewSystemHealth"
                  data-testid="logout-btn"
                  @click="handleLogout"
                >
                  <el-icon><SwitchButton /></el-icon>
                  <span>退出登录</span>
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>

          <el-button
            v-else
            type="primary"
            size="small"
            data-testid="header-login-btn"
            @click="handleNavigate('/login')"
          >
            登录系统
          </el-button>
        </div>
      </header>

      <main class="aj-main">
        <div class="aj-main__inner">
          <router-view />
        </div>
      </main>
    </div>

    <!-- ⌘K Quick-Jump Navigation Dialog -->
    <el-dialog
      v-model="quickJumpVisible"
      title="快速跳转工作台"
      width="520px"
      :close-on-click-modal="true"
      data-testid="cmd-k-dialog"
    >
      <el-input
        v-model="quickJumpKeyword"
        placeholder="搜索模块、页面或业务关键词..."
        :prefix-icon="Search"
        clearable
        autofocus
        data-testid="cmd-k-input"
      />
      <div class="cmdk-list">
        <div
          v-for="group in groupedQuickJumpItems"
          :key="`cmdk-group-${group.group}`"
          class="cmdk-group"
        >
          <div class="cmdk-group__label">{{ group.group }}</div>
          <button
            v-for="item in group.items"
            :key="`cmdk-${item.key}`"
            type="button"
            class="cmdk-item"
            :class="{ 'is-current': route.path === item.path }"
            :data-testid="`cmd-k-item-${item.key}`"
            @click="handleNavigate(item.path)"
          >
            <el-icon class="cmdk-item__icon">
              <component :is="resolveNavIcon(item.key)" />
            </el-icon>
            <div class="cmdk-item__text">
              <div class="cmdk-item__title">
                <span>{{ item.navLabel }}</span>
              </div>
              <div class="cmdk-item__desc">{{ item.description }}</div>
            </div>
          </button>
        </div>
        <div v-if="filteredQuickJumpItems.length === 0" class="cmdk-empty">
          未匹配到当前权限范围内的页面
        </div>
      </div>
    </el-dialog>
  </div>
</template>

<style scoped>
.aj-shell {
  min-height: 100vh;
  display: flex;
  background-color: var(--aj-canvas, #eceae6);
  color: var(--aj-ink, #1f1f1f);
}

/* Categorized Charcoal Sidebar (216px default / 68px collapsed) */
.aj-rail {
  width: var(--aj-rail-w, 216px);
  flex-shrink: 0;
  position: sticky;
  top: 0;
  height: 100vh;
  background-color: var(--aj-sidebar, #1c1d1f);
  display: flex;
  flex-direction: column;
  z-index: 35;
  transition: width var(--aj-dur-state, 240ms) var(--aj-ease-standard);
}

.aj-rail.is-collapsed {
  width: var(--aj-sidebar-collapsed-w, 68px);
}

.aj-rail__brand-bar {
  height: 56px;
  flex-shrink: 0;
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.06);
}

.aj-rail.is-collapsed .aj-rail__brand-bar {
  padding: 0;
  justify-content: center;
  flex-direction: column;
  height: auto;
  padding-top: 12px;
  padding-bottom: 10px;
  gap: 8px;
}

.aj-rail__brand-btn {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  border: 0;
  background: transparent;
  padding: 0;
  cursor: pointer;
  min-width: 0;
}

.aj-rail__logo {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background-color: #f6f5f2;
  color: var(--aj-hero, #1c1d1f);
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 17px;
  font-weight: 600;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  transition: transform var(--aj-dur-press, 100ms) var(--aj-ease-standard);
}

.aj-rail__brand-btn:active .aj-rail__logo {
  transform: scale(0.95);
}

.aj-rail__brand-title {
  font-size: 14px;
  font-weight: 600;
  color: #f6f5f2;
  letter-spacing: 0.01em;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.aj-rail__toggle {
  width: 28px;
  height: 28px;
  border-radius: 7px;
  border: 0;
  background: transparent;
  color: rgba(246, 245, 242, 0.48);
  font-size: 15px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
  transition:
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-rail__toggle:hover {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.08);
}

.aj-rail__nav {
  flex: 1;
  width: 100%;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
  padding: 6px 10px 8px;
  scrollbar-width: none;
}

.aj-rail.is-collapsed .aj-rail__nav {
  align-items: center;
  padding: 8px 0;
  gap: 2px;
}

.aj-rail__nav::-webkit-scrollbar {
  display: none;
}

.aj-rail__group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.aj-rail.is-collapsed .aj-rail__group {
  align-items: center;
  width: 100%;
}

.aj-rail__group-label {
  padding: 9px 10px 3px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.35;
  color: rgba(246, 245, 242, 0.44);
  letter-spacing: 0.02em;
  user-select: none;
}

.aj-rail__group.is-first .aj-rail__group-label {
  padding-top: 2px;
}

.aj-rail__group-divider {
  width: 24px;
  height: 1px;
  margin: 6px 0;
  background-color: rgba(255, 255, 255, 0.1);
}

.aj-rail__item {
  position: relative;
  width: 100%;
  height: 33px;
  padding: 0 10px;
  border-radius: 8px;
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.76);
  display: flex;
  align-items: center;
  gap: 10px;
  text-align: left;
  cursor: pointer;
  flex-shrink: 0;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    transform var(--aj-dur-press, 100ms) var(--aj-ease-standard);
}

.aj-rail.is-collapsed .aj-rail__item {
  width: 42px;
  height: 38px;
  padding: 0;
  justify-content: center;
}

.aj-rail__item:hover {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.08);
}

.aj-rail__item:active {
  transform: scale(0.98);
}

.aj-rail__item.is-active {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.11);
}

.aj-rail__pip {
  position: absolute;
  left: 0;
  top: 50%;
  transform: translateY(-50%);
  width: 3px;
  height: 15px;
  border-radius: 0 3px 3px 0;
  background-color: var(--aj-champagne, #c9a86a);
  opacity: 0;
  transition: opacity var(--aj-dur-state, 240ms) var(--aj-ease-standard);
}

.aj-rail.is-collapsed .aj-rail__pip {
  left: -13px;
}

.aj-rail__item.is-active .aj-rail__pip {
  opacity: 1;
}

.aj-rail__icon {
  font-size: 16px;
  flex-shrink: 0;
  opacity: 0.85;
}

.aj-rail__item.is-active .aj-rail__icon {
  opacity: 1;
}

.aj-rail__label {
  font-size: 13.5px;
  font-weight: 400;
  line-height: 1.25;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.aj-rail__item.is-active .aj-rail__label {
  font-weight: 500;
}

.aj-rail__footer {
  height: 50px;
  flex-shrink: 0;
  padding: 0 12px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aj-rail.is-collapsed .aj-rail__footer {
  height: auto;
  padding: 10px 0 14px;
  flex-direction: column-reverse;
  justify-content: center;
  gap: 8px;
}

.aj-rail__user-btn {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  border: 0;
  background: transparent;
  padding: 4px 6px 4px 2px;
  border-radius: 8px;
  cursor: pointer;
  min-width: 0;
  transition: background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-rail__user-btn:hover {
  background-color: rgba(255, 255, 255, 0.08);
}

.aj-rail.is-collapsed .aj-rail__user-btn {
  padding: 0;
}

.aj-rail__avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid rgba(201, 168, 106, 0.45);
  background-color: #35363a;
  color: #ffffff;
  font-size: 12px;
  font-weight: 600;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}

.aj-rail__user-name {
  font-size: 13px;
  font-weight: 500;
  color: #f6f5f2;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.aj-rail__info {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.48);
  font-size: 16px;
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
  transition:
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-rail__info:hover {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.08);
}

.aj-rail-info-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.aj-rail-info-card__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.aj-rail-info-card__desc {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--aj-ink-2, #5f5a53);
}

/* Right Main Column */
.aj-shell__body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.aj-topbar {
  position: sticky;
  top: 0;
  z-index: 30;
  min-height: var(--aj-topbar-h, 64px);
  padding: 10px 28px;
  background-color: var(--aj-canvas, #eceae6);
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.aj-topbar__left,
.aj-topbar__right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.aj-brand-crumb {
  display: inline-flex;
  align-items: center;
  border: 0;
  background: transparent;
  padding: 0;
  cursor: pointer;
  color: var(--aj-ink, #1f1f1f);
}

.aj-brand-crumb__page {
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--aj-ink, #1f1f1f);
}

.aj-cmdk-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  min-width: 156px;
  padding: 0 10px 0 14px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink-3, #78736b);
  font-size: 13px;
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-cmdk-btn:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
  color: var(--aj-ink, #1f1f1f);
}

.aj-cmdk-btn__placeholder {
  white-space: nowrap;
}

.aj-cmdk-btn__kbd {
  margin-left: auto;
  font-family: var(--aj-font-sans);
  font-size: 12px;
  padding: 1px 6px;
  border-radius: 6px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
}

.wb-alert-bell {
  position: relative;
  width: 36px;
  height: 36px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink-2, #5f5a53);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.wb-alert-bell:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
  color: var(--aj-ink, #1f1f1f);
}

.wb-alert-bell__icon {
  font-size: 16px;
}

.wb-alert-bell__dot {
  position: absolute;
  top: 7px;
  right: 7px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  border: 1.5px solid var(--aj-surface, #ffffff);
}

.wb-alert-bell__dot.is-red {
  background-color: var(--aj-risk-high, #d92d20);
}

.wb-alert-bell__dot.is-muted {
  background-color: var(--aj-sun, #d89b00);
}

.wb-alert-popover {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.wb-alert-popover__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.wb-alert-popover__title {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.wb-alert-popover__total {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.wb-alert-popover__rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.wb-alert-popover__row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
}

.wb-alert-popover__label {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.wb-alert-popover__dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}

.wb-alert-popover__dot.is-red {
  background-color: var(--aj-risk-high, #d92d20);
}

.wb-alert-popover__dot.is-yellow {
  background-color: var(--aj-sun, #d89b00);
}

.wb-alert-popover__dot.is-blue {
  background-color: var(--aj-cobalt, #2d5bff);
}

.wb-alert-popover__val {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.wb-alert-popover__val.is-red {
  color: var(--aj-risk-high-ink, #b42318);
}

.wb-alert-popover__cta {
  width: 100%;
  justify-content: center;
  padding-top: 10px;
  border-top: 1px solid var(--aj-line, #e6e3de);
  border-radius: 0;
}

.wb-user-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 12px 0 5px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface, #ffffff);
  cursor: pointer;
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.wb-user-trigger:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
}

.wb-user-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background-color: #e9e5de;
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.wb-user-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink, #1f1f1f);
}

.wb-user-caret {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.wb-user-dropdown-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 176px;
}

.wb-user-dropdown-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.wb-user-dropdown-sub {
  font-size: 12px;
  font-weight: 400;
  color: var(--aj-ink-3, #78736b);
}

.aj-main {
  flex: 1;
  padding: var(--aj-page-pad, 32px 36px 44px);
  min-width: 0;
}

.aj-main__inner {
  width: 100%;
  max-width: 1680px;
  margin: 0 auto;
}

/* ⌘K Quick Jump List */
.cmdk-list {
  margin-top: 14px;
  max-height: 380px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cmdk-group {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.cmdk-group__label {
  padding: 4px 12px 2px;
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-3, #78736b);
}

.cmdk-item {
  width: 100%;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 12px;
  border: 0;
  border-radius: var(--aj-r-md, 10px);
  background: transparent;
  text-align: left;
  cursor: pointer;
  transition: background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.cmdk-item:hover,
.cmdk-item.is-current {
  background-color: var(--aj-surface-sunken, #f6f5f2);
}

.cmdk-item__icon {
  margin-top: 2px;
  font-size: 16px;
  color: var(--aj-ink-2, #5f5a53);
}

.cmdk-item__text {
  flex: 1;
  min-width: 0;
}

.cmdk-item__title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.cmdk-item__desc {
  margin-top: 2px;
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.cmdk-empty {
  padding: 20px;
  text-align: center;
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
}

.wb-role-switch-heading {
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-3, #78736b);
}

.wb-role-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  min-width: 184px;
  font-size: 13px;
}

.wb-role-switch-name {
  display: inline-flex;
  align-items: center;
  color: var(--aj-ink, #1f1f1f);
}

.wb-role-active-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: var(--aj-emerald, #00a67e);
  margin-right: 6px;
  flex-shrink: 0;
}

.wb-role-dept {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

@media (max-width: 1440px) {
  .aj-topbar {
    padding-left: 24px;
    padding-right: 24px;
  }

  .aj-main {
    padding: 24px 24px 36px;
  }
}

@media (max-width: 768px) {
  .aj-cmdk-btn {
    min-width: auto;
  }

  .aj-cmdk-btn__placeholder {
    display: none;
  }
}
</style>
