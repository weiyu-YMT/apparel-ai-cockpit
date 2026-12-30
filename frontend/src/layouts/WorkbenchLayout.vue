<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  Bell,
  Box,
  ChatDotRound,
  DataAnalysis,
  Goods,
  Grid,
  Headset,
  InfoFilled,
  Lock,
  Monitor,
  Picture,
  Search,
  ShoppingCart,
  SwitchButton,
  Tickets,
  Unlock,
  UploadFilled,
  UserFilled,
  VideoCamera,
  Warning,
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  listDevAccountsApi,
  type DevSandboxAccount,
  type WorkbenchTier,
} from '@/api/auth'
import {
  TIER_PROFILES,
  getTierNavItems,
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
const devAutoLoginOn = computed<boolean>(() => isDevAutoLoginEnabled())
const quickRoleOptions = ref<DevQuickRoleOption[]>([...DEFAULT_DEV_QUICK_ROLES])
const switchingRole = ref<string>('')

const totalOpenAlerts = computed<number>(
  () => alertStore.redCount + alertStore.yellowCount + alertStore.blueCount,
)

const COST_VISIBLE_ROLES = new Set(['ROLE_GM', 'ROLE_PROC_SPEC', 'ROLE_DEPT_HEAD'])

function mergeDevAccounts(accounts: DevSandboxAccount[]): DevQuickRoleOption[] {
  if (accounts.length === 0) {
    return [...DEFAULT_DEV_QUICK_ROLES]
  }
  const byUsername = new Map<string, DevSandboxAccount>()
  for (const acc of accounts) {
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
        deptTag: live.dept_name || live.dept_code || preset.deptTag,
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
      deptTag: extra.dept_name || extra.dept_code || '',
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
    ElMessage.success(`已免密切换为 ${res.user.name}（${res.user.username}）`)
    await router.push(authStore.defaultRouteForTier())
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '免密切换角色失败')
  } finally {
    switchingRole.value = ''
  }
}

const activeProfile = computed(() => TIER_PROFILES[authStore.activeTier])

const visibleNavItems = computed<NavMenuItem[]>(() => {
  if (!authStore.isAuthenticated || !authStore.user) {
    return []
  }
  return getTierNavItems(authStore.activeTier, (code) => authStore.hasPerm(code))
})

const filteredQuickJumpItems = computed<NavMenuItem[]>(() => {
  const kw = quickJumpKeyword.value.trim().toLowerCase()
  if (!kw) {
    return visibleNavItems.value
  }
  return visibleNavItems.value.filter(
    (item) =>
      item.title.toLowerCase().includes(kw) ||
      item.pageId.toLowerCase().includes(kw) ||
      item.group.toLowerCase().includes(kw) ||
      item.description.toLowerCase().includes(kw),
  )
})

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
  () => authStore.activeTier === 'ADMIN' || authStore.hasPerm('sys:health:read'),
)

function resolveNavIcon(key: string): Component {
  return NAV_ICON_MAP[key] ?? Grid
}

function handleSwitchTier(tier: WorkbenchTier): void {
  if (tier === authStore.activeTier) {
    return
  }
  const ok = authStore.setActiveTier(tier)
  if (ok) {
    void router.push(authStore.defaultRouteForTier(tier))
  }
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

onMounted(() => {
  if (typeof window !== 'undefined') {
    window.addEventListener('keydown', handleGlobalKeydown)
  }
  if (devAutoLoginOn.value) {
    void hydrateDevQuickRoles()
  }
})

onBeforeUnmount(() => {
  if (typeof window !== 'undefined') {
    window.removeEventListener('keydown', handleGlobalKeydown)
  }
})
</script>

<template>
  <div
    class="aj-shell"
    :class="{ 'is-authenticated': authStore.isAuthenticated && authStore.user }"
    :data-tier="authStore.isAuthenticated ? authStore.activeTier : 'GUEST'"
  >
    <!-- 68px Slim Dark Charcoal Icon Rail (Atelier Jewel v2) -->
    <aside
      v-if="authStore.isAuthenticated && authStore.user"
      class="aj-rail"
      aria-label="工作台侧边导航"
      data-testid="workbench-sidebar"
    >
      <button
        type="button"
        class="aj-rail__logo"
        :title="appTitle"
        @click="handleNavigate(authStore.defaultRouteForTier())"
      >
        A
      </button>

      <nav class="aj-rail__nav" aria-label="主功能导航">
        <el-tooltip
          v-for="item in visibleNavItems"
          :key="item.key"
          :content="item.title"
          placement="right"
          :show-after="120"
        >
          <button
            type="button"
            class="aj-rail__item"
            :class="{ 'is-active': route.path === item.path }"
            :aria-label="item.title"
            :title="item.title"
            :data-testid="`nav-item-${item.key}`"
            @click="handleNavigate(item.path)"
          >
            <span class="aj-rail__pip" aria-hidden="true" />
            <el-icon class="aj-rail__icon">
              <component :is="resolveNavIcon(item.key)" />
            </el-icon>
          </button>
        </el-tooltip>
      </nav>

      <!-- Bottom Subtle Compliance Info + Circular Surname Avatar -->
      <div class="aj-rail__footer">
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

        <el-dropdown trigger="click" placement="right-end">
          <button
            type="button"
            class="aj-rail__avatar"
            :title="`${authStore.user.name} · ${authStore.user.dept_name}`"
            aria-label="当前账号菜单"
            data-testid="rail-avatar-trigger"
          >
            {{ authStore.user.name.slice(0, 1) }}
          </button>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item disabled>
                <div class="wb-user-dropdown-info">
                  <div class="wb-user-dropdown-name">
                    {{ authStore.user.name }} · {{ authStore.user.dept_name }}
                  </div>
                  <div>账号：{{ authStore.user.username }}</div>
                  <div>角色：{{ authStore.user.roles.join(' / ') || '-' }}</div>
                  <div class="wb-cost-indicator">
                    <el-icon>
                      <Lock v-if="authStore.maskCostPrice" />
                      <Unlock v-else />
                    </el-icon>
                    <span>
                      {{ authStore.maskCostPrice ? '成本隔离：采购成本已按岗位隐藏' : '成本隔离：已授权查看采购成本' }}
                    </span>
                  </div>
                </div>
              </el-dropdown-item>
              <template v-if="authStore.isMultiTier">
                <el-dropdown-item
                  v-for="tier in authStore.availableTiers"
                  :key="`rail-tier-${tier}`"
                  :divided="tier === authStore.availableTiers[0]"
                  @click="handleSwitchTier(tier)"
                >
                  切换至：{{ TIER_PROFILES[tier].label }}
                </el-dropdown-item>
              </template>
              <template v-if="devAutoLoginOn">
                <el-dropdown-item divided disabled>
                  <span class="wb-role-switch-heading">免密切换角色（本地预览）</span>
                </el-dropdown-item>
                <el-dropdown-item
                  v-for="role in quickRoleOptions"
                  :key="`rail-role-${role.username}`"
                  :disabled="switchingRole === role.username"
                  @click="handleQuickSwitchRole(role.username)"
                >
                  <div class="wb-role-switch-row">
                    <span>
                      <span
                        v-if="authStore.user.username === role.username"
                        class="wb-role-active-dot"
                      />
                      {{ role.label }}
                      <span class="wb-role-code aj-mono">{{ role.username }}</span>
                    </span>
                    <span v-if="role.maskedCost" class="wb-role-mask-tag">脱敏</span>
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

          <!-- Anchor 3: 用户与工作台视角切换菜单（层级徽标与多视角切换器收纳在此，顶栏保持零堆砌） -->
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
                  <div class="wb-user-dropdown-info">
                    <div class="wb-user-dropdown-name">
                      {{ authStore.user.name }} · {{ authStore.user.dept_name }}
                    </div>
                    <span class="wb-tier-badge" data-testid="active-tier-badge">
                      <span
                        class="wb-tier-badge__dot"
                        :style="{ backgroundColor: activeProfile.accentColor }"
                        aria-hidden="true"
                      />
                      <span>{{ activeProfile.badgeText }}</span>
                    </span>
                    <div>账号：{{ authStore.user.username }}</div>
                    <div>角色：{{ authStore.user.roles.join(' / ') || '-' }}</div>
                    <div class="wb-cost-indicator">
                      <el-icon>
                        <Lock v-if="authStore.maskCostPrice" />
                        <Unlock v-else />
                      </el-icon>
                      <span>
                        {{ authStore.maskCostPrice ? '成本隔离：采购成本已按岗位隐藏' : '成本隔离：已授权查看采购成本' }}
                      </span>
                    </div>
                  </div>
                </el-dropdown-item>
                <div v-if="authStore.isMultiTier" class="wb-dropdown-tier-wrap">
                  <div
                    class="wb-tier-switcher"
                    role="group"
                    aria-label="工作台视角切换"
                    data-testid="tier-switcher"
                  >
                    <button
                      v-for="tier in authStore.availableTiers"
                      :key="tier"
                      type="button"
                      class="wb-tier-switcher__btn"
                      :class="{ 'is-active': tier === authStore.activeTier }"
                      :data-testid="`tier-switch-${tier}`"
                      @click.stop="handleSwitchTier(tier)"
                    >
                      {{ TIER_PROFILES[tier].shortLabel }}
                    </button>
                  </div>
                </div>
                <template v-if="devAutoLoginOn">
                  <el-dropdown-item divided disabled>
                    <span class="wb-role-switch-heading">免密切换角色（本地预览）</span>
                  </el-dropdown-item>
                  <el-dropdown-item
                    v-for="role in quickRoleOptions"
                    :key="`top-role-${role.username}`"
                    :disabled="switchingRole === role.username"
                    :data-testid="`quick-role-${role.username}`"
                    @click="handleQuickSwitchRole(role.username)"
                  >
                    <div class="wb-role-switch-row">
                      <span>
                        <span
                          v-if="authStore.user.username === role.username"
                          class="wb-role-active-dot"
                        />
                        {{ role.label }}
                        <span class="wb-role-code aj-mono">{{ role.username }}</span>
                      </span>
                      <span v-if="role.maskedCost" class="wb-role-mask-tag">脱敏</span>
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
        <button
          v-for="item in filteredQuickJumpItems"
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
              <span>{{ item.title }}</span>
            </div>
            <div class="cmdk-item__desc">{{ item.description }}</div>
          </div>
        </button>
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

/* 68px Slim Charcoal Icon Rail */
.aj-rail {
  width: var(--aj-sidebar-w, 68px);
  flex-shrink: 0;
  position: sticky;
  top: 0;
  height: 100vh;
  background-color: var(--aj-sidebar, #1c1d1f);
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 16px 0 18px;
  gap: 10px;
  z-index: 35;
}

.aj-rail__logo {
  width: 36px;
  height: 36px;
  border-radius: 10px;
  border: 0;
  background-color: #ffffff;
  color: var(--aj-hero, #1c1d1f);
  font-family: Georgia, 'Times New Roman', serif;
  font-size: 19px;
  font-weight: 600;
  display: grid;
  place-items: center;
  cursor: pointer;
  margin-bottom: 10px;
  transition: transform var(--aj-dur-press, 100ms) var(--aj-ease-standard);
}

.aj-rail__logo:active {
  transform: scale(0.95);
}

.aj-rail__nav {
  flex: 1;
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  overflow-y: auto;
  padding: 2px 0;
  scrollbar-width: none;
}

.aj-rail__nav::-webkit-scrollbar {
  display: none;
}

.aj-rail__item {
  position: relative;
  width: 42px;
  height: 40px;
  border-radius: 10px;
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.56);
  display: grid;
  place-items: center;
  cursor: pointer;
  flex-shrink: 0;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    transform var(--aj-dur-press, 100ms) var(--aj-ease-standard);
}

.aj-rail__item:hover {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.08);
}

.aj-rail__item:active {
  transform: scale(0.95);
}

.aj-rail__item.is-active {
  color: #ffffff;
  background-color: rgba(255, 255, 255, 0.14);
}

.aj-rail__pip {
  position: absolute;
  left: -13px;
  width: 3px;
  height: 18px;
  border-radius: 0 3px 3px 0;
  background-color: var(--aj-champagne, #c9a86a);
  opacity: 0;
  transition: opacity var(--aj-dur-state, 240ms) var(--aj-ease-standard);
}

.aj-rail__item.is-active .aj-rail__pip {
  opacity: 1;
}

.aj-rail__icon {
  font-size: 18px;
}

.aj-rail__footer {
  padding-top: 10px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  width: 44px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.aj-rail__info {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.48);
  font-size: 16px;
  display: grid;
  place-items: center;
  cursor: pointer;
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

.aj-rail__avatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  border: 1px solid rgba(201, 168, 106, 0.45);
  background-color: #35363a;
  color: #ffffff;
  font-size: 13px;
  font-weight: 600;
  display: grid;
  place-items: center;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-rail__avatar:hover {
  background-color: #45474c;
  border-color: var(--aj-champagne, #c9a86a);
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
  padding: 10px 36px;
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

.wb-tier-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}

.wb-tier-badge__dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

.wb-dropdown-tier-wrap {
  padding: 8px 12px;
  border-top: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  justify-content: center;
}

.wb-tier-switcher {
  display: inline-flex;
  align-items: center;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  padding: 3px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line, #e6e3de);
  gap: 2px;
}

.wb-tier-switcher__btn {
  border: 0;
  background: transparent;
  height: 26px;
  padding: 0 11px;
  border-radius: var(--aj-r-full, 9999px);
  font-size: 12px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
  cursor: pointer;
  transition:
    background-color var(--aj-dur-state, 240ms) var(--aj-ease-standard),
    color var(--aj-dur-state, 240ms) var(--aj-ease-standard),
    box-shadow var(--aj-dur-state, 240ms) var(--aj-ease-standard);
}

.wb-tier-switcher__btn:hover {
  color: var(--aj-ink, #1f1f1f);
}

.wb-tier-switcher__btn.is-active {
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink, #1f1f1f);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(31, 31, 31, 0.1);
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
  gap: 4px;
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
  min-width: 210px;
}

.wb-user-dropdown-name {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.wb-cost-indicator {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--aj-ink, #1f1f1f);
  font-weight: 500;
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
  max-height: 360px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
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
  font-weight: 600;
  color: var(--aj-ink-3, #78736b);
  letter-spacing: 0.02em;
}

.wb-role-switch-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 196px;
  font-size: 13px;
}

.wb-role-active-dot {
  display: inline-block;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: var(--aj-emerald, #00a67e);
  margin-right: 5px;
  vertical-align: middle;
}

.wb-role-code {
  margin-left: 4px;
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
}

.wb-role-mask-tag {
  padding: 1px 6px;
  border-radius: 9999px;
  background-color: var(--aj-sun-tint, #fff6db);
  color: var(--aj-sun-ink, #8a6100);
  font-size: 12px;
  font-weight: 500;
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
