<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock, Monitor, User } from '@element-plus/icons-vue'
import type { FormInstance, FormRules } from 'element-plus'
import { ApiBizError } from '@/api/http'
import { useAuthStore } from '@/stores/authStore'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const appTitle = import.meta.env.VITE_APP_TITLE || '服装多渠道AI协同与驾驶舱'
const formRef = ref<FormInstance>()
const rememberMe = ref<boolean>(false)
const submitError = ref<string>('')
const submitTraceId = ref<string>('')

const form = reactive({
  username: '',
  password: '',
})

const rules: FormRules = {
  username: [{ required: true, message: '请输入登录账号', trigger: 'blur' }],
  password: [{ required: true, message: '请输入登录密码', trigger: 'blur' }],
}

function resolvePostLoginRoute(): string {
  const redirectParam = route.query.redirect
  if (
    typeof redirectParam === 'string' &&
    redirectParam.startsWith('/') &&
    !redirectParam.startsWith('//') &&
    redirectParam !== '/login' &&
    redirectParam !== '/403'
  ) {
    return redirectParam
  }
  return authStore.defaultRouteForTier()
}

async function handleSubmit(): Promise<void> {
  if (formRef.value) {
    const valid = await formRef.value.validate().catch(() => false)
    if (!valid) {
      return
    }
  } else if (!form.username.trim() || !form.password) {
    submitError.value = '请输入登录账号和密码'
    return
  }

  submitError.value = ''
  submitTraceId.value = ''

  try {
    await authStore.login(
      {
        username: form.username.trim(),
        password: form.password,
      },
      rememberMe.value,
    )
    const target = resolvePostLoginRoute()
    await router.replace(target)
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      submitError.value = err.message || '账号或密码错误，请重试'
      submitTraceId.value = err.traceId
    } else if (err instanceof Error) {
      submitError.value = err.message
    } else {
      submitError.value = '登录请求失败，请检查网络连接'
    }
  }
}
</script>

<template>
  <div class="login-page">
    <div class="login-card">
      <div class="login-brand">
        <div class="login-brand__icon-box">
          <el-icon class="login-brand__icon"><Monitor /></el-icon>
        </div>
        <div>
          <h1 class="login-brand__title">{{ appTitle }}</h1>
          <p class="login-brand__subtitle">
            三层协同工作台 · 员工执行层 / 部门管理检查层 / 总经理驾驶舱
          </p>
        </div>
      </div>

      <el-alert
        v-if="submitError"
        class="login-error"
        type="error"
        show-icon
        :closable="false"
        :title="submitError"
        :description="submitTraceId ? `Trace ID: ${submitTraceId}` : undefined"
        data-testid="login-error-alert"
      />

      <el-form
        ref="formRef"
        :model="form"
        :rules="rules"
        label-position="top"
        size="large"
        @submit.prevent="handleSubmit"
      >
        <el-form-item label="登录账号" prop="username">
          <el-input
            v-model="form.username"
            placeholder="请输入工号或系统账号（如 gm / ops_head / prod_spec）"
            :prefix-icon="User"
            autocomplete="username"
            data-testid="login-username-input"
          />
        </el-form-item>

        <el-form-item label="登录密码" prop="password">
          <el-input
            v-model="form.password"
            type="password"
            show-password
            placeholder="请输入登录密码"
            :prefix-icon="Lock"
            autocomplete="current-password"
            data-testid="login-password-input"
          />
        </el-form-item>

        <div class="login-options">
          <el-checkbox v-model="rememberMe">在本设备保持登录态</el-checkbox>
          <router-link class="login-health-link" to="/system-health">
            基础设施连通自检 →
          </router-link>
        </div>

        <el-button
          type="primary"
          native-type="submit"
          class="login-submit-btn"
          :loading="authStore.loading"
          data-testid="login-submit-btn"
        >
          登录并进入对应层级工作台
        </el-button>
      </el-form>

      <div class="login-security-note">
        <div>安全规范：JWT Bearer 认证 · 13 岗位 RBAC 路由门禁 · RULE-036 成本物理脱敏</div>
        <div>写接口自动注入 UUIDv4 幂等键 · 断网草稿防丢保护 · 40901 乐观锁 Diff 合并</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: linear-gradient(135deg, #f8fafc 0%, #eff6ff 55%, #f1f5f9 100%);
}

.login-card {
  width: 100%;
  max-width: 440px;
  background-color: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  padding: 32px;
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.08);
}

.login-brand {
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 24px;
}

.login-brand__icon-box {
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background-color: #eff6ff;
  border: 1px solid #bfdbfe;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.login-brand__icon {
  font-size: 24px;
  color: #2563eb;
}

.login-brand__title {
  margin: 0;
  font-size: 18px;
  font-weight: 700;
  color: #0f172a;
}

.login-brand__subtitle {
  margin: 4px 0 0;
  font-size: 12px;
  color: #64748b;
}

.login-error {
  margin-bottom: 16px;
}

.login-options {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}

.login-health-link {
  font-size: 12px;
  color: #2563eb;
  text-decoration: none;
  font-weight: 600;
}

.login-health-link:hover {
  text-decoration: underline;
}

.login-submit-btn {
  width: 100%;
  font-weight: 600;
}

.login-security-note {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid #f1f5f9;
  font-size: 11px;
  color: #64748b;
  line-height: 1.7;
  text-align: center;
}
</style>
