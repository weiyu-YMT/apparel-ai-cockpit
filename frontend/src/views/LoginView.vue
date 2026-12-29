<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock, User } from '@element-plus/icons-vue'
import type { FormInstance, FormRules } from 'element-plus'
import { listDevAccountsApi, type DevSandboxAccount } from '@/api/auth'
import { ApiBizError } from '@/api/http'
import {
  DEFAULT_DEV_QUICK_ROLES,
  isDevAutoLoginEnabled,
  useAuthStore,
  type DevQuickRoleOption,
} from '@/stores/authStore'

const router = useRouter()
const route = useRoute()
const authStore = useAuthStore()

const formRef = ref<FormInstance>()
const rememberMe = ref<boolean>(false)
const submitError = ref<string>('')
const submitTraceId = ref<string>('')
const devAutoLoginOn = computed<boolean>(() => isDevAutoLoginEnabled())
const quickRoles = ref<DevQuickRoleOption[]>([...DEFAULT_DEV_QUICK_ROLES])
const quickLoadingUser = ref<string>('')

const COST_VISIBLE_ROLES = new Set(['ROLE_GM', 'ROLE_PROC_SPEC', 'ROLE_DEPT_HEAD'])

function normalizeDevAccounts(accounts: DevSandboxAccount[]): DevQuickRoleOption[] {
  if (accounts.length === 0) {
    return [...DEFAULT_DEV_QUICK_ROLES]
  }
  const map = new Map(accounts.map((a) => [a.username, a]))
  return DEFAULT_DEV_QUICK_ROLES.map((preset) => {
    const live = map.get(preset.username)
    if (!live) return preset
    return {
      username: live.username,
      label: live.real_name || live.name || preset.label,
      deptTag: live.dept_name || live.dept_code || preset.deptTag,
      maskedCost:
        typeof live.mask_cost_price === 'boolean'
          ? live.mask_cost_price
          : !live.role_codes.some((r) => COST_VISIBLE_ROLES.has(r)),
    }
  })
}

async function handleQuickEnter(username: string): Promise<void> {
  if (quickLoadingUser.value) {
    return
  }
  submitError.value = ''
  submitTraceId.value = ''
  quickLoadingUser.value = username
  try {
    await authStore.autoLoginAs(username)
    await router.replace(authStore.defaultRouteForTier())
  } catch (err: unknown) {
    if (err instanceof ApiBizError) {
      submitError.value = err.message || '免密进入失败，请改用账号密码登录'
      submitTraceId.value = err.traceId
    } else if (err instanceof Error) {
      submitError.value = err.message
    } else {
      submitError.value = '免密进入失败，请检查后端服务状态'
    }
  } finally {
    quickLoadingUser.value = ''
  }
}

onMounted(() => {
  if (devAutoLoginOn.value) {
    void listDevAccountsApi()
      .then((list) => {
        quickRoles.value = normalizeDevAccounts(list)
      })
      .catch(() => {
        quickRoles.value = [...DEFAULT_DEV_QUICK_ROLES]
      })
  }
})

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
  <div class="aj-login-page">
    <div class="aj-login-shell">
      <!-- Left Editorial Garment Showcase Panel -->
      <aside class="aj-login-editorial">
        <div class="aj-login-wordmark">
          <span class="aj-login-eyebrow">ATELIER JEWEL</span>
          <p class="aj-login-tagline">女装多渠道 AI 协同驾驶舱</p>
        </div>

        <div class="aj-login-visual" aria-hidden="true">
          <svg
            class="aj-coat-illustration"
            width="216"
            height="266"
            viewBox="0 0 260 320"
            fill="none"
          >
            <!-- Soft studio drop shadow -->
            <ellipse cx="130" cy="296" rx="76" ry="12" fill="#DDD7CC" />
            <!-- Tailored camel double-breasted wool coat silhouette -->
            <path
              d="M96 42L62 66L34 198L64 205L80 124L72 284H188L180 124L196 205L226 198L198 66L164 42L130 68L96 42Z"
              fill="#C7A680"
              stroke="#9D7D59"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <!-- Inner lapel shadow -->
            <path
              d="M96 42L130 122L164 42L148 36L130 68L112 36L96 42Z"
              fill="#B3906A"
            />
            <!-- Left & right notched lapels -->
            <path
              d="M96 42L82 88L102 98L130 132L112 72L96 42Z"
              fill="#D4B591"
              stroke="#9D7D59"
              stroke-width="1.2"
              stroke-linejoin="round"
            />
            <path
              d="M164 42L178 88L158 98L130 132L148 72L164 42Z"
              fill="#D4B591"
              stroke="#9D7D59"
              stroke-width="1.2"
              stroke-linejoin="round"
            />
            <!-- Center front seam -->
            <line x1="130" y1="132" x2="130" y2="284" stroke="#9D7D59" stroke-width="1.3" />
            <!-- Horn buttons -->
            <circle cx="114" cy="148" r="4.5" fill="#5F4934" />
            <circle cx="146" cy="148" r="4.5" fill="#5F4934" />
            <circle cx="114" cy="182" r="4.5" fill="#5F4934" />
            <circle cx="146" cy="182" r="4.5" fill="#5F4934" />
            <!-- Tailored flap pockets -->
            <path d="M84 202H116V209H84Z" fill="#B6936D" stroke="#9D7D59" stroke-width="1" />
            <path d="M144 202H176V209H144Z" fill="#B6936D" stroke="#9D7D59" stroke-width="1" />
          </svg>
        </div>

        <div class="aj-login-channels">
          <span class="aj-pill aj-pill--tangerine">天猫</span>
          <span class="aj-pill aj-pill--fuchsia">抖音</span>
          <span class="aj-pill aj-pill--info">视频号</span>
          <span class="aj-pill aj-pill--violet">小红书</span>
        </div>
      </aside>

      <!-- Right Login Form Panel -->
      <section class="aj-login-form-pane">
        <div class="aj-login-head">
          <h1 class="aj-login-title">登录工作台</h1>
          <p class="aj-login-sub">员工执行层 · 部门管理检查层 · 总经理驾驶舱</p>
        </div>

        <!-- 仅本地预览态展示：免密一键进入角色胶囊 -->
        <section
          v-if="devAutoLoginOn"
          class="aj-dev-quick-card"
          data-testid="dev-quick-login-panel"
        >
          <div class="aj-dev-quick-head">
            <span class="aj-dev-quick-title">免密一键进入（本地预览）</span>
            <span class="aj-pill aj-pill--success">无需密码</span>
          </div>
          <div class="aj-dev-quick-pills">
            <button
              v-for="role in quickRoles"
              :key="role.username"
              type="button"
              class="aj-dev-quick-pill"
              :class="{ 'is-primary': role.username === 'gm' }"
              :disabled="Boolean(quickLoadingUser)"
              :data-testid="`dev-quick-enter-${role.username}`"
              @click="handleQuickEnter(role.username)"
            >
              <span>{{ role.label }}</span>
              <span v-if="role.maskedCost" class="aj-dev-quick-mask">脱敏</span>
            </button>
          </div>
        </section>

        <el-alert
          v-if="submitError"
          class="aj-login-error"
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
          <el-form-item label="账号" prop="username">
            <el-input
              v-model="form.username"
              placeholder="请输入账号（如 gm / ops_head / designer）"
              :prefix-icon="User"
              autocomplete="username"
              data-testid="login-username-input"
            />
          </el-form-item>

          <el-form-item label="密码" prop="password">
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

          <div class="aj-login-options">
            <el-checkbox v-model="rememberMe">在本设备保持登录态</el-checkbox>
            <router-link class="aj-login-health-link" to="/system-health">
              基础设施自检 →
            </router-link>
          </div>

          <el-button
            type="primary"
            native-type="submit"
            class="aj-login-submit-btn"
            :loading="authStore.loading"
            data-testid="login-submit-btn"
          >
            安全登录
          </el-button>
        </el-form>

        <footer class="aj-login-footnote">
          按岗位自动匹配工作视图与数据权限
        </footer>
      </section>
    </div>
  </div>
</template>

<style scoped>
.aj-login-page {
  min-height: 100vh;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 28px 20px;
  background-color: var(--aj-canvas, #eceae6);
}

.aj-login-shell {
  width: 100%;
  max-width: 880px;
  min-height: 520px;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  background-color: var(--aj-surface, #ffffff);
  border-radius: var(--aj-r-xl, 20px);
  box-shadow: var(--aj-e3);
  overflow: hidden;
  border: 1px solid var(--aj-line, #e6e3de);
}

.aj-login-editorial {
  background: radial-gradient(circle at 50% 46%, #f5f2ec 0%, #e7e2da 100%);
  padding: 36px 32px 28px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  border-right: 1px solid var(--aj-line, #e6e3de);
}

.aj-login-eyebrow {
  display: block;
  font-size: 22px;
  font-weight: 500;
  letter-spacing: 0.14em;
  color: var(--aj-ink, #1f1f1f);
}

.aj-login-tagline {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
}

.aj-login-visual {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px 0;
}

.aj-coat-illustration {
  width: 216px;
  height: 266px;
  flex-shrink: 0;
  display: block;
}

.aj-login-channels {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px;
}

.aj-login-form-pane {
  padding: 40px 42px 34px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  background-color: var(--aj-surface, #ffffff);
}

.aj-login-head {
  margin-bottom: 24px;
}

.aj-login-title {
  margin: 0;
  font-size: 22px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
  letter-spacing: -0.01em;
}

.aj-login-sub {
  margin: 6px 0 0;
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
}

.aj-login-error {
  margin-bottom: 16px;
}

.aj-dev-quick-card {
  margin-bottom: 18px;
  padding: 12px 14px;
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.aj-dev-quick-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.aj-dev-quick-title {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.aj-login-form-pane :deep(.el-input__wrapper) {
  min-height: 42px;
  border-radius: var(--aj-r-md, 10px);
}

.aj-dev-quick-pills {
  display: flex;
  flex-wrap: nowrap;
  overflow-x: auto;
  gap: 8px;
  padding-bottom: 2px;
  scrollbar-width: none;
}

.aj-dev-quick-pills::-webkit-scrollbar {
  display: none;
}

.aj-dev-quick-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--aj-r-full, 9999px);
  border: 1px solid var(--aj-line-strong, #d6d2cb);
  background-color: var(--aj-surface, #ffffff);
  color: var(--aj-ink, #1f1f1f);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition:
    background-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard),
    border-color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-dev-quick-pill:hover:not(:disabled) {
  border-color: var(--aj-ink, #1f1f1f);
}

.aj-dev-quick-pill.is-primary {
  background-color: var(--aj-hero, #1c1d1f);
  border-color: var(--aj-hero, #1c1d1f);
  color: var(--aj-on-hero, #ffffff);
}

.aj-dev-quick-pill.is-primary:hover:not(:disabled) {
  background-color: #333230;
}

.aj-dev-quick-pill:disabled {
  opacity: 0.6;
  cursor: wait;
}

.aj-dev-quick-mask {
  font-size: 12px;
  color: var(--aj-sun-ink, #8a6100);
  background-color: var(--aj-sun-tint, #fff6db);
  padding: 0 6px;
  border-radius: 9999px;
}

.aj-login-options {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 22px;
}

.aj-login-health-link {
  font-size: 13px;
  color: var(--aj-ink-2, #5f5a53);
  text-decoration: none;
  font-weight: 500;
  transition: color var(--aj-dur-hover, 160ms) var(--aj-ease-standard);
}

.aj-login-health-link:hover {
  color: var(--aj-ink, #1f1f1f);
  text-decoration: underline;
}

.aj-login-submit-btn {
  width: 100%;
  height: 44px;
  font-size: 15px;
  font-weight: 600;
}

.aj-login-footnote {
  margin-top: 24px;
  padding-top: 16px;
  border-top: 1px solid var(--aj-grid, #efede9);
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  line-height: 1.6;
  text-align: center;
}

@media (max-width: 680px) {
  .aj-login-shell {
    grid-template-columns: 1fr;
    max-width: 440px;
    min-height: auto;
  }

  .aj-login-editorial {
    padding: 22px 24px 18px;
    border-right: 0;
    border-bottom: 1px solid var(--aj-line, #e6e3de);
    gap: 12px;
  }

  .aj-login-visual {
    display: none;
  }

  .aj-login-form-pane {
    padding: 28px 24px;
  }
}
</style>
