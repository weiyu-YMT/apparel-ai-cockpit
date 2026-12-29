<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  Bell,
  Box,
  ChatDotRound,
  Checked,
  DataAnalysis,
  Goods,
  Grid,
  Headset,
  Lock,
  Monitor,
  Odometer,
  Picture,
  Search,
  Setting,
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
const devAutoLoginOn = computed<boolean>(() => isDevAutoLoginEnabled())
const quickRoleOptions = ref<DevQuickRoleOption[]>([...DEFAULT_DEV_QUICK_ROLES])
const switchingRole = ref<string>('')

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

const NAV_ICON_MAP: Record<string, Component> = {
  cockpit: Grid,
  'alerts-center': Warning,
  'mgmt-workbench': Checked,
  'emp-workbench': Odometer,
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
  'admin-workbench': Setting,
  'system-health': Monitor,
}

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
          :content="`${item.title} (${item.pageId})`"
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

      <!-- Bottom Circular Surname Avatar Popover -->
      <div class="aj-rail__footer">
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
                      {{ authStore.maskCostPrice ? 'RULE-036：采购成本已脱敏' : 'RULE-036：已授权查看成本' }}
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
              <el-dropdown-item divided @click="handleNavigate('/system-health')">
                基础设施连通自检
              </el-dropdown-item>
              <el-dropdown-item @click="handleLogout">
                <el-icon><SwitchButton /></el-icon>
                <span>退出登录</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </aside>

    <!-- Main Right Shell (Top Utility Bar + Limestone Canvas + Calm Footer) -->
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
            <span class="aj-brand-crumb__mark">Atelier Jewel</span>
            <span v-if="currentNavItem" class="aj-brand-crumb__sep">/</span>
            <span v-if="currentNavItem" class="aj-brand-crumb__page">{{ currentNavItem.title }}</span>
          </button>

          <span
            v-if="authStore.isAuthenticated && authStore.user"
            class="wb-tier-badge"
            data-testid="active-tier-badge"
            :style="{
              color: activeProfile.accentColor,
              backgroundColor: activeProfile.softBg,
              borderColor: activeProfile.borderColor,
            }"
          >
            {{ activeProfile.badgeText }}
          </span>
          <span v-else class="aj-pill aj-pill--muted">访客诊断模式</span>
        </div>

        <div class="aj-topbar__right">
          <!-- 跨层级多角色切换器 -->
          <div
            v-if="authStore.isAuthenticated && authStore.isMultiTier"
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
              @click="handleSwitchTier(tier)"
            >
              {{ TIER_PROFILES[tier].shortLabel }}
            </button>
          </div>

          <!-- ⌘K 快速跳转搜索框 -->
          <button
            v-if="authStore.isAuthenticated"
            type="button"
            class="aj-cmdk-btn"
            data-testid="cmd-k-trigger"
            @click="openQuickJump"
          >
            <el-icon><Search /></el-icon>
            <span class="aj-cmdk-btn__placeholder">搜索模块、页面</span>
            <kbd class="aj-cmdk-btn__kbd">⌘K</kbd>
          </button>

          <!-- 红黄蓝异常提示计数壳（点击直达 PAGE-003） -->
          <button
            v-if="authStore.isAuthenticated"
            type="button"
            class="wb-alert-pills"
            data-testid="cockpit-alert-pills"
            title="红/黄/蓝未闭环风险工单实时计数"
            @click="handleNavigate('/alerts')"
          >
            <el-icon class="wb-alert-pills__icon"><Bell /></el-icon>
            <span
              class="alert-pill is-red aj-num"
              :class="{ 'has-active': alertStore.redCount > 0 }"
              data-testid="alert-count-red"
            >
              红 {{ alertStore.redCount }}
            </span>
            <span class="alert-pill is-yellow aj-num" data-testid="alert-count-yellow">
              黄 {{ alertStore.yellowCount }}
            </span>
            <span class="alert-pill is-blue aj-num" data-testid="alert-count-blue">
              蓝 {{ alertStore.blueCount }}
            </span>
          </button>

          <!-- 离线或草稿暂存微标 -->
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

          <!-- 已登录用户菜单 -->
          <el-dropdown v-if="authStore.isAuthenticated && authStore.user" trigger="click">
            <button type="button" class="wb-user-trigger" data-testid="user-menu-trigger">
              <span class="wb-user-avatar">{{ authStore.user.name.slice(0, 1) }}</span>
              <span class="wb-user-meta">
                <span class="wb-user-name">{{ authStore.user.name }}</span>
                <span class="wb-user-dept">{{ authStore.user.dept_name }}</span>
              </span>
              <el-icon class="wb-user-caret"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  <div class="wb-user-dropdown-info">
                    <div>账号：{{ authStore.user.username }}</div>
                    <div>角色：{{ authStore.user.roles.join(' / ') || '-' }}</div>
                    <div class="wb-cost-indicator">
                      <el-icon>
                        <Lock v-if="authStore.maskCostPrice" />
                        <Unlock v-else />
                      </el-icon>
                      <span>
                        {{ authStore.maskCostPrice ? 'RULE-036：采购成本已脱敏' : 'RULE-036：已授权查看成本' }}
                      </span>
                    </div>
                  </div>
                </el-dropdown-item>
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
                <el-dropdown-item divided @click="handleNavigate('/system-health')">
                  基础设施连通自检
                </el-dropdown-item>
                <el-dropdown-item data-testid="logout-btn" @click="handleLogout">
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

      <footer class="aj-footer">
        说明：AI 仅做预检与提示，违规/价格/合规类判定权在平台与人工复核；采购成本与供应商结算条款受 RULE-036 全链路物理脱敏保护。
      </footer>
    </div>

    <!-- ⌘K Quick-Jump Navigation Dialog -->
    <el-dialog
      v-model="quickJumpVisible"
      title="快速跳转工作台模块 (⌘K)"
      width="540px"
      :close-on-click-modal="true"
      data-testid="cmd-k-dialog"
    >
      <el-input
        v-model="quickJumpKeyword"
        placeholder="输入页面名称、PAGE-ID 或业务关键词..."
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
              <span class="cmdk-item__pid aj-num">{{ item.pageId }}</span>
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
  font-weight: 700;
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
  padding-top: 8px;
  border-top: 1px solid rgba(255, 255, 255, 0.08);
  width: 44px;
  display: flex;
  justify-content: center;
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
  min-height: 58px;
  padding: 10px var(--aj-page-pad, 32px);
  background-color: var(--aj-canvas, #eceae6);
  border-bottom: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
}

.aj-topbar__left,
.aj-topbar__right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.aj-brand-crumb {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: 0;
  background: transparent;
  padding: 0;
  cursor: pointer;
  color: var(--aj-ink, #1f1f1f);
}

.aj-brand-crumb__mark {
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.02em;
}

.aj-brand-crumb__sep {
  color: var(--aj-ink-3, #78736b);
}

.aj-brand-crumb__page {
  font-size: 13px;
  font-weight: 500;
  color: var(--aj-ink-2, #5f5a53);
}

.wb-tier-badge {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid transparent;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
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
  height: 34px;
  min-width: 190px;
  padding: 0 10px 0 12px;
  border-radius: var(--aj-r-md, 10px);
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
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 5px;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
}

.wb-alert-pills {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 34px;
  padding: 0 10px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface, #ffffff);
  border: 1px solid var(--aj-line, #e6e3de);
  font-size: 12px;
  cursor: pointer;
  transition: border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.wb-alert-pills:hover {
  border-color: var(--aj-line-strong, #d6d2cb);
}

.wb-alert-pills__icon {
  color: var(--aj-ink-2, #5f5a53);
  font-size: 14px;
}

.alert-pill {
  font-weight: 600;
  padding: 2px 7px;
  border-radius: var(--aj-r-full, 9999px);
  line-height: 1.2;
}

.alert-pill.is-red {
  color: var(--aj-risk-high-ink, #b42318);
  background-color: var(--aj-risk-high-tint, #fdecec);
}

.alert-pill.is-yellow {
  color: var(--aj-sun-ink, #8a6100);
  background-color: var(--aj-sun-tint, #fff6db);
}

.alert-pill.is-blue {
  color: var(--aj-cobalt-ink, #1f45d6);
  background-color: var(--aj-cobalt-tint, #e8eeff);
}

.wb-user-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 34px;
  padding: 0 10px 0 5px;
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
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background-color: #e9e5de;
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.wb-user-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  line-height: 1.15;
}

.wb-user-name {
  font-size: 12px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.wb-user-dept {
  font-size: 10.5px;
  color: var(--aj-ink-3, #78736b);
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
  padding: 22px var(--aj-page-pad, 32px) 48px;
  min-width: 0;
}

.aj-main__inner {
  width: 100%;
  max-width: 1680px;
  margin: 0 auto;
}

.aj-footer {
  padding: 14px var(--aj-page-pad, 32px);
  border-top: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-3, #78736b);
  font-size: 12px;
  text-align: center;
}

/* ⌘K Quick Jump List */
.cmdk-list {
  margin-top: 12px;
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
  font-size: 13.5px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.cmdk-item__pid {
  font-size: 11px;
  color: var(--aj-ink-3, #78736b);
  font-weight: 500;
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
  font-size: 11px;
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
  font-size: 12.5px;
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
  font-size: 11px;
  color: var(--aj-ink-3, #78736b);
}

.wb-role-mask-tag {
  padding: 1px 6px;
  border-radius: 9999px;
  background-color: var(--aj-sun-tint, #fff6db);
  color: var(--aj-sun-ink, #8a6100);
  font-size: 10.5px;
  font-weight: 600;
}

@media (max-width: 1440px) {
  .aj-topbar,
  .aj-main,
  .aj-footer {
    padding-left: 24px;
    padding-right: 24px;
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
