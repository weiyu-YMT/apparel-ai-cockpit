<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Lock, Unlock } from '@element-plus/icons-vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { TIER_PROFILES, getTierNavItems } from '@/config/navigation'
import { useAuthStore } from '@/stores/authStore'
import { useCockpitAlertStore } from '@/stores/cockpitAlertStore'
import type { SmartBizTableColumn } from '@/utils/costMasking'

const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const alertStore = useCockpitAlertStore()

const guidanceDismissed = ref<boolean>(false)

const currentProfile = computed(() => TIER_PROFILES[authStore.activeTier])

const pageHeading = computed<string>(() => {
  if (typeof route.meta.title === 'string' && route.meta.title) {
    return route.meta.title
  }
  return currentProfile.value.label
})

const isCockpitOverview = computed<boolean>(() => route.path === '/cockpit')

const availableModules = computed(() =>
  getTierNavItems(authStore.activeTier, (code) => authStore.hasPerm(code)).filter(
    (item) => item.path !== route.path,
  ),
)

/**
 * Spec 02 PAGE-001 五部门期初基线职责盘点表（27 员工执行 / 30 管理检查 / 3 总经理汇总 = 60 项，7 项高风险）
 */
const deptBaselineRows = [
  { dept: '商品组', emp: 7, mgmt: 5, gm: 0, total: 12, highRisk: 0 },
  { dept: '视觉组', emp: 7, mgmt: 9, gm: 0, total: 16, highRisk: 5 },
  { dept: '运营组', emp: 3, mgmt: 10, gm: 3, total: 16, highRisk: 2 },
  { dept: '采购组', emp: 7, mgmt: 5, gm: 0, total: 12, highRisk: 0 },
  { dept: '客服组', emp: 3, mgmt: 1, gm: 0, total: 4, highRisk: 0 },
  { dept: '合计', emp: 27, mgmt: 30, gm: 3, total: 60, highRisk: 7 },
]

/**
 * SmartBizTable RULE-036 脱敏防线示例数据：
 * 非授权角色 (maskCostPrice=true) 不会在 DOM 中渲染成本/金额/条款三列
 */
const sampleBizColumns: SmartBizTableColumn[] = [
  { prop: 'spu_code', label: '商品款号 (SPU)', width: 150 },
  { prop: 'title', label: '商品名称', minWidth: 180 },
  { prop: 'tag_price', label: '吊牌价 (元)', width: 110, align: 'right' },
  { prop: 'live_price', label: '直播价 (元)', width: 110, align: 'right' },
  { prop: 'unit_cost_price', label: '采购单价 (元)', width: 125, align: 'right', sensitiveCost: true },
  { prop: 'total_order_amount', label: '采购总额 (元)', width: 130, align: 'right', sensitiveCost: true },
  { prop: 'settlement_terms_json', label: '供应商结算条款', minWidth: 160, sensitiveCost: true },
]

const sampleBizRows: Record<string, unknown>[] = [
  {
    id: 1,
    spu_code: 'SPU-2026AW-088',
    title: '双面绵羊毛桑蚕丝长款大衣',
    tag_price: 1699,
    live_price: 999,
    unit_cost_price: 382.5,
    total_order_amount: 191250,
    settlement_terms_json: '月结30天 · 首批30%定金',
  },
  {
    id: 2,
    spu_code: 'SPU-2026AW-102',
    title: '重磅精纺美利奴圆领针织衫',
    tag_price: 699,
    live_price: 429,
    unit_cost_price: 146.0,
    total_order_amount: 87600,
    settlement_terms_json: '货到验质合格后15天结清',
  },
]

function openModule(path: string): void {
  void router.push(path)
}
</script>

<template>
  <section class="landing-page" :data-testid="`workbench-view-${authStore.activeTier}`">
    <div class="landing-hero">
      <div>
        <div class="landing-hero__title-row">
          <h1 class="landing-hero__title">{{ pageHeading }}</h1>
          <el-tag v-if="route.meta.pageId" size="small" type="info" effect="plain">
            {{ route.meta.pageId }}
          </el-tag>
          <StatusBadge
            :status="alertStore.hasRedAlert ? 'HIGH' : 'healthy'"
            :label="alertStore.hasRedAlert ? `活跃红灯 ${alertStore.redCount} 单` : '红灯风险清零'"
            :pulse="alertStore.hasRedAlert"
          />
        </div>
        <p class="landing-hero__meta">
          当前登录：<strong>{{ authStore.user?.name }}</strong>（{{ authStore.user?.dept_name }}）·
          角色：<code>{{ authStore.user?.roles.join(' / ') }}</code>
          <template v-if="authStore.user && authStore.user.managed_channels.length > 0">
            · 负责渠道：<code>{{ authStore.user.managed_channels.join(' / ') }}</code>
          </template>
        </p>
      </div>

      <!-- v-perm 按钮级权限演示操作区 -->
      <div class="landing-hero__actions">
        <el-button
          v-perm="'cockpit:alerts:supervise'"
          type="danger"
          plain
          size="small"
          data-testid="perm-btn-supervise"
        >
          发起当日红灯督办
        </el-button>
        <el-button
          v-perm="'reports:ad_roi:lock_target'"
          type="primary"
          size="small"
          data-testid="perm-btn-lock-roi"
        >
          总经理锁定 ROI 目标
        </el-button>
        <el-button
          v-perm="'product:spu:write'"
          type="success"
          plain
          size="small"
          data-testid="perm-btn-spu-write"
        >
          新建标准商品 SPU
        </el-button>
        <el-button
          v-perm="'proc:po:write'"
          type="warning"
          plain
          size="small"
          data-testid="perm-btn-po-write"
        >
          发起三要素采购测算
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="!guidanceDismissed"
      type="info"
      show-icon
      :title="`${currentProfile.label} · 操作指引`"
      :description="currentProfile.guidanceText"
      @close="guidanceDismissed = true"
    />

    <!-- 安全上下文与 RULE-036 状态概览 -->
    <el-row :gutter="16" class="summary-row">
      <el-col :xs="24" :md="8">
        <el-card shadow="never" class="info-card">
          <div class="info-card__label">工作台权限范围</div>
          <div class="info-card__value">
            {{ authStore.availableTiers.map((t) => TIER_PROFILES[t].shortLabel).join(' / ') }}
          </div>
          <div class="info-card__sub">
            已授权功能权限码 {{ authStore.permCodes.size }} 项（API-001 动态下发）
          </div>
        </el-card>
      </el-col>

      <el-col :xs="24" :md="8">
        <el-card shadow="never" class="info-card">
          <div class="info-card__label">RULE-036 采购成本保护状态</div>
          <div class="info-card__value is-flex">
            <el-icon :class="authStore.maskCostPrice ? 'tone-safe' : 'tone-open'">
              <Lock v-if="authStore.maskCostPrice" />
              <Unlock v-else />
            </el-icon>
            <span>{{ authStore.maskCostPrice ? '强制物理脱敏（隐藏成本）' : '已授权可见采购成本' }}</span>
          </div>
          <div class="info-card__sub">
            SmartBizTable 与后端 ASGI 切面双重守护 9 个成本敏感键
          </div>
        </el-card>
      </el-col>

      <el-col :xs="24" :md="8">
        <el-card shadow="never" class="info-card">
          <div class="info-card__label">红 / 黄 / 蓝未闭环工单</div>
          <div class="info-card__value alert-counters">
            <span class="c-red">红 {{ alertStore.redCount }}</span>
            <span class="c-yellow">黄 {{ alertStore.yellowCount }}</span>
            <span class="c-blue">蓝 {{ alertStore.blueCount }}</span>
          </div>
          <div class="info-card__sub">
            实时规则引擎与督办闭环将于 DEV-006 / DEV-021 接入
          </div>
        </el-card>
      </el-col>
    </el-row>

    <!-- PAGE-001 五部门 60 项基线盘点矩阵 -->
    <el-card v-if="isCockpitOverview" shadow="never" class="panel-card">
      <template #header>
        <div class="panel-card__header">
          <span>五部门职责盘点基线（27 员工执行 / 30 管理检查 / 3 总经理汇总 = 60 项）</span>
          <el-tag size="small" type="primary" effect="plain">PAGE-001 底座</el-tag>
        </div>
      </template>

      <el-table :data="deptBaselineRows" border stripe size="small" style="width: 100%">
        <el-table-column prop="dept" label="部门" width="120" />
        <el-table-column prop="emp" label="员工执行事项" align="right" />
        <el-table-column prop="mgmt" label="管理检查标准" align="right" />
        <el-table-column prop="gm" label="总经理汇总报表" align="right" />
        <el-table-column prop="total" label="事项合计" align="right" />
        <el-table-column prop="highRisk" label="红色高风险配置项" align="right" />
      </el-table>
    </el-card>

    <!-- 当前层级已授权模块导航卡 -->
    <el-card shadow="never" class="panel-card">
      <template #header>
        <div class="panel-card__header">
          <span>当前视角可用业务模块</span>
          <span class="panel-card__hint">仅展示您拥有权限码的业务入口</span>
        </div>
      </template>

      <div class="module-grid">
        <div
          v-for="mod in availableModules"
          :key="mod.key"
          class="module-card"
          @click="openModule(mod.path)"
        >
          <div class="module-card__head">
            <span class="module-card__id">{{ mod.pageId }}</span>
            <el-tag size="small" :type="mod.status === 'live' ? 'success' : 'info'" effect="plain">
              {{ mod.status === 'live' ? '已就绪' : '待后续迭代接入' }}
            </el-tag>
          </div>
          <div class="module-card__title">{{ mod.title }}</div>
          <p class="module-card__desc">{{ mod.description }}</p>
        </div>
      </div>
    </el-card>

    <!-- SmartBizTable RULE-036 列级成本脱敏实时验证 -->
    <el-card shadow="never" class="panel-card">
      <template #header>
        <div class="panel-card__header">
          <span>SmartBizTable 成本列动态裁剪防线（RULE-036）</span>
          <el-tag size="small" :type="authStore.maskCostPrice ? 'warning' : 'success'" effect="plain">
            {{ authStore.maskCostPrice ? '当前角色：已移除成本列' : '当前角色：完整展示成本列' }}
          </el-tag>
        </div>
      </template>

      <SmartBizTable
        :columns="sampleBizColumns"
        :data="sampleBizRows"
        :show-mask-notice="true"
      />
    </el-card>
  </section>
</template>

<style scoped>
.landing-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.landing-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.landing-hero__title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.landing-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.landing-hero__meta {
  margin: 6px 0 0;
  font-size: 13px;
  color: #475569;
}

.landing-hero__meta code {
  padding: 1px 6px;
  border-radius: 4px;
  background-color: #e2e8f0;
  color: #0f172a;
  font-size: 12px;
}

.landing-hero__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.summary-row {
  row-gap: 16px;
}

.info-card {
  height: 100%;
  border-radius: 10px;
  border-color: #e2e8f0;
}

.info-card__label {
  font-size: 12px;
  color: #64748b;
  margin-bottom: 8px;
}

.info-card__value {
  font-size: 16px;
  font-weight: 700;
  color: #0f172a;
  margin-bottom: 6px;
}

.info-card__value.is-flex {
  display: flex;
  align-items: center;
  gap: 6px;
}

.tone-safe {
  color: #d97706;
}

.tone-open {
  color: #16a34a;
}

.info-card__sub {
  font-size: 12px;
  color: #64748b;
}

.alert-counters {
  display: flex;
  gap: 12px;
}

.c-red {
  color: #b91c1c;
}

.c-yellow {
  color: #b45309;
}

.c-blue {
  color: #1d4ed8;
}

.panel-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

.panel-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
}

.panel-card__hint {
  font-size: 12px;
  font-weight: 400;
  color: #64748b;
}

.module-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
  gap: 12px;
}

.module-card {
  padding: 14px;
  border-radius: 8px;
  border: 1px solid #e2e8f0;
  background-color: #f8fafc;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease;
}

.module-card:hover {
  border-color: #93c5fd;
  background-color: #ffffff;
}

.module-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.module-card__id {
  font-size: 11px;
  font-weight: 700;
  color: #2563eb;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.module-card__title {
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
  margin-bottom: 4px;
}

.module-card__desc {
  margin: 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
}
</style>
