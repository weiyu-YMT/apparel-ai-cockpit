<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/authStore'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()

const attemptedPath = computed<string>(() =>
  typeof route.query.from === 'string' ? route.query.from : '',
)

const denyReason = computed<string>(() =>
  typeof route.query.reason === 'string' ? route.query.reason : '',
)

const requiredHint = computed<string>(() =>
  typeof route.query.required === 'string' ? route.query.required : '',
)

function goBackWorkbench(): void {
  if (authStore.isAuthenticated && authStore.user) {
    void router.replace(authStore.defaultRouteForTier())
  } else {
    void router.replace({ name: 'Login' })
  }
}

function goPrev(): void {
  router.back()
}
</script>

<template>
  <section class="forbidden-page" data-testid="forbidden-view">
    <div class="aj-card forbidden-card">
      <span class="aj-pill aj-pill--danger forbidden-badge">
        <el-icon><Lock /></el-icon>
        <span>HTTP 403 · 访问已拦截</span>
      </span>

      <h1 class="forbidden-card__title">无权访问当前视图</h1>
      <p class="forbidden-card__desc">
        您当前岗位角色无权访问该视图（如需跨组协办请联系系统管理员分配角色权限）。
      </p>

      <dl class="forbidden-meta">
        <div v-if="attemptedPath" class="forbidden-meta__row">
          <dt>尝试访问路径</dt>
          <dd class="aj-mono">{{ attemptedPath }}</dd>
        </div>
        <div v-if="authStore.user" class="forbidden-meta__row">
          <dt>当前账号与部门</dt>
          <dd>{{ authStore.user.name }}（{{ authStore.user.dept_name }} · {{ authStore.activeTier }}）</dd>
        </div>
        <div v-if="authStore.user" class="forbidden-meta__row">
          <dt>已绑岗位角色</dt>
          <dd class="aj-mono">{{ authStore.user.roles.join(', ') || '-' }}</dd>
        </div>
        <div v-if="denyReason || requiredHint" class="forbidden-meta__row">
          <dt>拦截校验依据</dt>
          <dd class="aj-mono">
            {{ denyReason === 'tier' ? '工作台层级不匹配' : '缺少功能权限码' }}
            <template v-if="requiredHint">（需要：{{ requiredHint }}）</template>
          </dd>
        </div>
      </dl>

      <div class="forbidden-actions">
        <el-button type="primary" data-testid="back-workbench-btn" @click="goBackWorkbench">
          返回我的工作台
        </el-button>
        <el-button plain @click="goPrev">返回上一页</el-button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.forbidden-page {
  min-height: 70vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.forbidden-card {
  width: 100%;
  max-width: 560px;
  padding: 36px;
  border-radius: var(--aj-r-xl);
  border: 1px solid var(--aj-line);
  box-shadow: var(--aj-e2);
}

.forbidden-badge {
  margin-bottom: 16px;
}

.forbidden-card__title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  color: var(--aj-ink);
  letter-spacing: -0.01em;
}

.forbidden-card__desc {
  margin: 8px 0 22px;
  font-size: 14px;
  color: var(--aj-ink-2);
  line-height: 1.65;
}

.forbidden-meta {
  margin: 0 0 24px;
  padding: 16px 18px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.forbidden-meta__row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

.forbidden-meta__row dt {
  color: var(--aj-ink-3);
  flex-shrink: 0;
}

.forbidden-meta__row dd {
  margin: 0;
  color: var(--aj-ink);
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}

.forbidden-actions {
  display: flex;
  gap: 10px;
}
</style>
