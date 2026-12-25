<script setup lang="ts">
import { Monitor } from '@element-plus/icons-vue'

const appTitle = import.meta.env.VITE_APP_TITLE || '服装多渠道AI协同与驾驶舱'
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <div class="app-header__inner">
        <div class="app-brand">
          <el-icon class="app-brand__icon"><Monitor /></el-icon>
          <span class="app-brand__title">{{ appTitle }}</span>
          <el-tag size="small" effect="plain" type="info">DEV-001 工程底座</el-tag>
        </div>

        <nav class="app-nav" aria-label="主导航">
          <router-link class="app-nav__link" to="/system-health">
            系统连通性自检
          </router-link>
          <span
            v-perm="'cockpit:view'"
            class="app-nav__link is-disabled"
            title="PAGE-001 总经理驾驶舱与三层 RBAC 工作台将于 DEV-005 / DEV-021 接入"
          >
            总经理驾驶舱 (PAGE-001 · 待接入)
          </span>
        </nav>
      </div>
    </header>

    <main class="app-main">
      <router-view />
    </main>
  </div>
</template>

<style>
*,
*::before,
*::after {
  box-sizing: border-box;
}

html,
body {
  margin: 0;
  padding: 0;
  background-color: #f8fafc;
  color: #0f172a;
  font-family:
    -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei',
    'Helvetica Neue', Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
</style>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.app-header {
  position: sticky;
  top: 0;
  z-index: 20;
  background-color: #ffffff;
  border-bottom: 1px solid #e2e8f0;
}

.app-header__inner {
  max-width: 1280px;
  margin: 0 auto;
  padding: 0 24px;
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.app-brand {
  display: flex;
  align-items: center;
  gap: 10px;
}

.app-brand__icon {
  font-size: 20px;
  color: #2563eb;
}

.app-brand__title {
  font-size: 16px;
  font-weight: 700;
  color: #0f172a;
}

.app-nav {
  display: flex;
  align-items: center;
  gap: 12px;
}

.app-nav__link {
  padding: 6px 12px;
  border-radius: 6px;
  font-size: 13px;
  font-weight: 600;
  color: #334155;
  text-decoration: none;
  transition: background-color 0.15s ease, color 0.15s ease;
}

.app-nav__link.router-link-active {
  color: #1d4ed8;
  background-color: #eff6ff;
}

.app-nav__link.is-disabled {
  color: #94a3b8;
  cursor: not-allowed;
}

.app-main {
  width: 100%;
  max-width: 1280px;
  margin: 0 auto;
  padding: 24px;
  flex: 1;
}
</style>
