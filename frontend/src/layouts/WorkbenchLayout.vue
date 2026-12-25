<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  ArrowDown,
  Bell,
  Expand,
  Fold,
  Lock,
  Monitor,
  SwitchButton,
  Unlock,
} from '@element-plus/icons-vue'
import type { WorkbenchTier } from '@/api/auth'
import {
  TIER_PROFILES,
  getTierNavItems,
  type NavMenuItem,
} from '@/config/navigation'
import { useAuthStore } from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'
import { useDraftRecoveryStore } from '@/stores/draftRecoveryStore'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()
const draftStore = useDraftRecoveryStore()

const appTitle = import.meta.env.VITE_APP_TITLE || '服装多渠道AI协同与驾驶舱'
const sidebarCollapsed = ref<boolean>(false)

const activeProfile = computed(() => TIER_PROFILES[authStore.activeTier])

const visibleNavItems = computed<NavMenuItem[]>(() => {
  if (!authStore.isAuthenticated || !authStore.user) {
    return []
  }
  return getTierNavItems(authStore.activeTier, (code) => authStore.hasPerm(code))
})

const groupedNavItems = computed(() => {
  const groups = new Map<string, NavMenuItem[]>()
  for (const item of visibleNavItems.value) {
    const existing = groups.get(item.group)
    if (existing) {
      existing.push(item)
    } else {
      groups.set(item.group, [item])
    }
  }
  return Array.from(groups.entries()).map(([group, items]) => ({ group, items }))
})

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
  if (route.path !== path) {
    void router.push(path)
  }
}

function handleLogout(): void {
  authStore.logout()
  alertStore.reset()
  void router.push({ name: 'Login' })
}
</script>

<template>
  <div class="workbench-shell" :data-tier="authStore.isAuthenticated ? authStore.activeTier : 'GUEST'">
    <header class="wb-header">
      <div class="wb-header__left">
        <el-button
          v-if="authStore.isAuthenticated"
          class="wb-collapse-btn"
          text
          circle
          :aria-label="sidebarCollapsed ? '展开侧边栏' : '折叠侧边栏'"
          @click="sidebarCollapsed = !sidebarCollapsed"
        >
          <el-icon><Expand v-if="sidebarCollapsed" /><Fold v-else /></el-icon>
        </el-button>

        <div class="wb-brand" @click="handleNavigate(authStore.isAuthenticated ? authStore.defaultRouteForTier() : '/system-health')">
          <el-icon class="wb-brand__icon"><Monitor /></el-icon>
          <span class="wb-brand__title">{{ appTitle }}</span>
        </div>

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
        <el-tag v-else size="small" effect="plain" type="info">访客诊断模式</el-tag>
      </div>

      <div class="wb-header__right">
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

        <!-- 红黄蓝异常提示计数壳（DEV-006/DEV-021 对接位） -->
        <div
          v-if="authStore.isAuthenticated"
          class="wb-alert-pills"
          data-testid="cockpit-alert-pills"
          title="红/黄/蓝未闭环风险工单实时计数"
        >
          <el-icon class="wb-alert-pills__icon"><Bell /></el-icon>
          <span class="alert-pill is-red" data-testid="alert-count-red">红 {{ alertStore.redCount }}</span>
          <span class="alert-pill is-yellow" data-testid="alert-count-yellow">黄 {{ alertStore.yellowCount }}</span>
          <span class="alert-pill is-blue" data-testid="alert-count-blue">蓝 {{ alertStore.blueCount }}</span>
        </div>

        <!-- 离线或草稿暂存微标 -->
        <el-tag
          v-if="draftStore.isOffline"
          size="small"
          type="danger"
          effect="light"
          data-testid="header-offline-tag"
        >
          离线保护中
        </el-tag>
        <el-tag
          v-else-if="draftStore.hasRecoverableDrafts"
          size="small"
          type="warning"
          effect="plain"
          data-testid="header-draft-count"
        >
          暂存草稿 {{ draftStore.allDraftList.length }}
        </el-tag>

        <!-- 已登录用户菜单 -->
        <el-dropdown v-if="authStore.isAuthenticated && authStore.user" trigger="click">
          <button type="button" class="wb-user-trigger" data-testid="user-menu-trigger">
            <span class="wb-user-avatar">{{ authStore.user.name.slice(0, 1) }}</span>
            <span class="wb-user-meta">
              <span class="wb-user-name">{{ authStore.user.name }}</span>
              <span class="wb-user-dept">{{ authStore.user.dept_name }}</span>
            </span>
            <el-icon><ArrowDown /></el-icon>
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

    <div class="wb-body">
      <aside
        v-if="authStore.isAuthenticated && authStore.user"
        class="wb-sidebar"
        :class="{ 'is-collapsed': sidebarCollapsed }"
        aria-label="工作台侧边导航"
        data-testid="workbench-sidebar"
      >
        <div class="wb-sidebar__scroll">
          <div
            v-for="section in groupedNavItems"
            :key="section.group"
            class="wb-nav-group"
          >
            <div v-if="!sidebarCollapsed" class="wb-nav-group__title">
              {{ section.group }}
            </div>
            <button
              v-for="item in section.items"
              :key="item.key"
              type="button"
              class="wb-nav-item"
              :class="{ 'is-active': route.path === item.path }"
              :title="item.title"
              :data-testid="`nav-item-${item.key}`"
              @click="handleNavigate(item.path)"
            >
              <span class="wb-nav-item__page-id">{{ item.pageId }}</span>
              <span v-if="!sidebarCollapsed" class="wb-nav-item__label">{{ item.title }}</span>
              <el-tag
                v-if="!sidebarCollapsed && item.status === 'upcoming'"
                size="small"
                type="info"
                effect="plain"
                class="wb-nav-item__tag"
              >
                规划中
              </el-tag>
            </button>
          </div>
        </div>
      </aside>

      <div class="wb-content-wrap">
        <main class="wb-main">
          <router-view />
        </main>

        <footer class="wb-footer">
          说明：AI 仅做预检与提示，违规/价格/合规类判定权在平台与人工复核；采购成本与供应商结算条款受 RULE-036 全链路脱敏保护。
        </footer>
      </div>
    </div>
  </div>
</template>

<style scoped>
.workbench-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
  background-color: #f8fafc;
}

.wb-header {
  position: sticky;
  top: 0;
  z-index: 30;
  height: 58px;
  padding: 0 20px;
  background-color: #ffffff;
  border-bottom: 1px solid #e2e8f0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.wb-header__left,
.wb-header__right {
  display: flex;
  align-items: center;
  gap: 12px;
}

.wb-collapse-btn {
  font-size: 16px;
  color: #475569;
}

.wb-brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}

.wb-brand__icon {
  font-size: 20px;
  color: #2563eb;
}

.wb-brand__title {
  font-size: 15px;
  font-weight: 700;
  color: #0f172a;
  white-space: nowrap;
}

.wb-tier-badge {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid transparent;
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
}

.wb-tier-switcher {
  display: inline-flex;
  align-items: center;
  background-color: #f1f5f9;
  padding: 3px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  gap: 2px;
}

.wb-tier-switcher__btn {
  border: none;
  background: transparent;
  padding: 4px 10px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
  cursor: pointer;
  transition: all 0.15s ease;
}

.wb-tier-switcher__btn:hover {
  color: #0f172a;
}

.wb-tier-switcher__btn.is-active {
  background-color: #ffffff;
  color: #1d4ed8;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.08);
}

.wb-alert-pills {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 12px;
}

.wb-alert-pills__icon {
  color: #64748b;
  font-size: 14px;
}

.alert-pill {
  font-weight: 600;
  padding: 1px 6px;
  border-radius: 999px;
}

.alert-pill.is-red {
  color: #b91c1c;
  background-color: #fef2f2;
}

.alert-pill.is-yellow {
  color: #b45309;
  background-color: #fffbeb;
}

.alert-pill.is-blue {
  color: #1d4ed8;
  background-color: #eff6ff;
}

.wb-user-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 4px 10px 4px 6px;
  border-radius: 999px;
  border: 1px solid #e2e8f0;
  background-color: #ffffff;
  cursor: pointer;
  transition: border-color 0.15s ease;
}

.wb-user-trigger:hover {
  border-color: #cbd5e1;
}

.wb-user-avatar {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background-color: #2563eb;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.wb-user-meta {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  line-height: 1.2;
}

.wb-user-name {
  font-size: 12px;
  font-weight: 700;
  color: #0f172a;
}

.wb-user-dept {
  font-size: 11px;
  color: #64748b;
}

.wb-user-dropdown-info {
  font-size: 12px;
  color: #475569;
  line-height: 1.6;
  max-width: 260px;
  white-space: normal;
}

.wb-cost-indicator {
  margin-top: 4px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #0f172a;
  font-weight: 600;
}

.wb-body {
  display: flex;
  flex: 1;
  min-height: 0;
}

.wb-sidebar {
  width: 256px;
  flex-shrink: 0;
  background-color: #ffffff;
  border-right: 1px solid #e2e8f0;
  transition: width 0.2s ease;
}

.wb-sidebar.is-collapsed {
  width: 76px;
}

.wb-sidebar__scroll {
  padding: 14px 10px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.wb-nav-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.wb-nav-group__title {
  padding: 0 10px 4px;
  font-size: 11px;
  font-weight: 700;
  color: #94a3b8;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.wb-nav-item {
  width: 100%;
  border: 1px solid transparent;
  background: transparent;
  border-radius: 8px;
  padding: 8px 10px;
  display: flex;
  align-items: center;
  gap: 8px;
  text-align: left;
  cursor: pointer;
  color: #334155;
  font-size: 13px;
  font-weight: 500;
  transition: all 0.15s ease;
}

.wb-nav-item:hover {
  background-color: #f8fafc;
  color: #0f172a;
}

.wb-nav-item.is-active {
  background-color: #eff6ff;
  border-color: #bfdbfe;
  color: #1d4ed8;
  font-weight: 600;
}

.wb-nav-item__page-id {
  font-size: 10px;
  font-weight: 700;
  padding: 2px 5px;
  border-radius: 4px;
  background-color: #f1f5f9;
  color: #475569;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  flex-shrink: 0;
}

.wb-nav-item.is-active .wb-nav-item__page-id {
  background-color: #dbeafe;
  color: #1d4ed8;
}

.wb-nav-item__label {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wb-nav-item__tag {
  flex-shrink: 0;
}

.wb-content-wrap {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.wb-main {
  width: 100%;
  max-width: 1360px;
  margin: 0 auto;
  padding: 20px 24px;
  flex: 1;
}

.wb-footer {
  padding: 12px 24px;
  font-size: 12px;
  color: #64748b;
  border-top: 1px solid #e2e8f0;
  background-color: #ffffff;
  text-align: center;
}

@media (max-width: 960px) {
  .wb-alert-pills {
    display: none;
  }
  .wb-sidebar {
    width: 210px;
  }
}
</style>
