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
    <div class="forbidden-card">
      <div class="forbidden-card__badge">
        <el-icon class="forbidden-card__icon"><Lock /></el-icon>
        <span>HTTP 403 · 访问已拦截</span>
      </div>

      <h1 class="forbidden-card__title">无权访问当前视图</h1>
      <p class="forbidden-card__desc">
        您当前岗位角色无权访问该视图（如需跨组协办请联系管理员分配角色）。
      </p>

      <dl class="forbidden-meta">
        <div v-if="attemptedPath" class="forbidden-meta__row">
          <dt>尝试访问路径</dt>
          <dd class="mono">{{ attemptedPath }}</dd>
        </div>
        <div v-if="authStore.user" class="forbidden-meta__row">
          <dt>当前账号与部门</dt>
          <dd>{{ authStore.user.name }}（{{ authStore.user.dept_name }} · {{ authStore.activeTier }}）</dd>
        </div>
        <div v-if="authStore.user" class="forbidden-meta__row">
          <dt>已绑岗位角色</dt>
          <dd class="mono">{{ authStore.user.roles.join(', ') || '-' }}</dd>
        </div>
        <div v-if="denyReason || requiredHint" class="forbidden-meta__row">
          <dt>拦截校验依据</dt>
          <dd class="mono">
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
  background-color: #ffffff;
  border: 1px solid #fecaca;
  border-radius: 12px;
  padding: 32px;
  box-shadow: 0 8px 24px rgba(15, 23, 42, 0.05);
}

.forbidden-card__badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 999px;
  background-color: #fef2f2;
  color: #b91c1c;
  font-size: 12px;
  font-weight: 700;
  margin-bottom: 14px;
}

.forbidden-card__icon {
  font-size: 14px;
}

.forbidden-card__title {
  margin: 0;
  font-size: 22px;
  font-weight: 700;
  color: #0f172a;
}

.forbidden-card__desc {
  margin: 8px 0 20px;
  font-size: 14px;
  color: #475569;
  line-height: 1.6;
}

.forbidden-meta {
  margin: 0 0 24px;
  padding: 14px 16px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.forbidden-meta__row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

.forbidden-meta__row dt {
  color: #64748b;
  flex-shrink: 0;
}

.forbidden-meta__row dd {
  margin: 0;
  color: #0f172a;
  font-weight: 500;
  text-align: right;
  word-break: break-all;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.forbidden-actions {
  display: flex;
  gap: 12px;
}
</style>
