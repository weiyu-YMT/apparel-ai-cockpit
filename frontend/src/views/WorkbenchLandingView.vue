<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import AjKpiCard from '@/components/AjKpiCard.vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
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

const deptBaselineRows = [
  { dept: '商品组', emp: 7, mgmt: 5, gm: 0, total: 12, highRisk: 0 },
  { dept: '视觉组', emp: 7, mgmt: 9, gm: 0, total: 16, highRisk: 5 },
  { dept: '运营组', emp: 3, mgmt: 10, gm: 3, total: 16, highRisk: 2 },
  { dept: '采购组', emp: 7, mgmt: 5, gm: 0, total: 12, highRisk: 0 },
  { dept: '客服组', emp: 3, mgmt: 1, gm: 0, total: 4, highRisk: 0 },
  { dept: '合计', emp: 27, mgmt: 30, gm: 3, total: 60, highRisk: 7 },
]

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

const subtitleText = computed<string>(() => {
  const user = authStore.user
  if (!user) return currentProfile.value.guidanceText
  const ch = user.managed_channels.length > 0 ? ` · 负责渠道：${user.managed_channels.join(' / ')}` : ''
  return `${user.name}（${user.dept_name}）· 角色：${user.roles.join(' / ')}${ch}`
})

function openModule(path: string): void {
  void router.push(path)
}
</script>

<template>
  <section class="aj-page landing-page" :data-testid="`workbench-view-${authStore.activeTier}`">
    <AjPageHeader
      :title="pageHeading"
      :subtitle="subtitleText"
      :page-id="typeof route.meta.pageId === 'string' ? route.meta.pageId : ''"
    >
      <template #meta>
        <StatusBadge
          :status="alertStore.hasRedAlert ? 'HIGH' : 'healthy'"
          :label="alertStore.hasRedAlert ? `活跃红灯 ${alertStore.redCount} 单` : '红灯风险清零'"
          :pulse="alertStore.hasRedAlert"
        />
      </template>

      <template #actions>
        <el-button
          v-perm="'cockpit:alerts:supervise'"
          plain
          size="small"
          data-testid="perm-btn-supervise"
          @click="openModule('/alerts')"
        >
          发起当日红灯督办
        </el-button>
        <el-button
          v-perm="'reports:ad_roi:lock_target'"
          type="primary"
          size="small"
          data-testid="perm-btn-lock-roi"
          @click="openModule('/reports?tab=ad-roi')"
        >
          总经理锁定 ROI 目标
        </el-button>
        <el-button
          v-perm="'product:spu:write'"
          plain
          size="small"
          data-testid="perm-btn-spu-write"
          @click="openModule('/products/master')"
        >
          新建标准商品 SPU
        </el-button>
        <el-button
          v-perm="'proc:po:write'"
          plain
          size="small"
          data-testid="perm-btn-po-write"
          @click="openModule('/procurement/workbench')"
        >
          发起三要素采购测算
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert
      v-if="!guidanceDismissed"
      type="info"
      show-icon
      :title="`${currentProfile.label} · 操作指引`"
      :description="currentProfile.guidanceText"
      @close="guidanceDismissed = true"
    />

    <!-- 3-Card Atelier Jewel Status Summary -->
    <div class="landing-kpi-grid">
      <AjKpiCard
        variant="hero"
        label="工作台权限层级"
        :value="authStore.availableTiers.map((t) => TIER_PROFILES[t].shortLabel).join(' / ')"
        :delta="`已授权功能权限码 ${authStore.permCodes.size} 项`"
        delta-tone="champagne"
      />
      <AjKpiCard
        label="RULE-036 采购成本保护"
        :value="authStore.maskCostPrice ? '物理脱敏已开启' : '已授权可见成本'"
        :dot-tone="authStore.maskCostPrice ? 'warning' : 'success'"
        delta="20 个敏感成本键双端物理隔离"
        :delta-tone="authStore.maskCostPrice ? 'neutral' : 'up'"
      />
      <AjKpiCard
        label="红 / 黄 / 蓝未闭环工单"
        :value="`${alertStore.redCount} / ${alertStore.yellowCount} / ${alertStore.blueCount}`"
        :dot-tone="alertStore.hasRedAlert ? 'danger' : 'info'"
        :pulse="alertStore.hasRedAlert"
        delta="同步至总经理驾驶舱与 PAGE-003 督办抽屉"
        clickable
        @click="openModule('/alerts')"
      />
    </div>

    <!-- PAGE-001 五部门 60 项基线盘点矩阵 -->
    <section v-if="isCockpitOverview" class="aj-panel">
      <div class="aj-section-head">
        <h3 class="aj-section-title">五部门职责盘点基线（27 执行 / 30 检查 / 3 汇总 = 60 项）</h3>
        <span class="aj-pill aj-pill--info">PAGE-001 底座</span>
      </div>

      <el-table :data="deptBaselineRows" size="small" style="width: 100%">
        <el-table-column prop="dept" label="部门" width="120" />
        <el-table-column prop="emp" label="员工执行事项" align="right" />
        <el-table-column prop="mgmt" label="管理检查标准" align="right" />
        <el-table-column prop="gm" label="总经理汇总报表" align="right" />
        <el-table-column prop="total" label="事项合计" align="right" />
        <el-table-column prop="highRisk" label="红色高风险配置项" align="right" />
      </el-table>
    </section>

    <!-- 当前层级已授权模块导航卡 -->
    <section class="aj-panel">
      <div class="aj-section-head">
        <h3 class="aj-section-title">当前视角可用业务模块</h3>
        <span class="aj-section-sub">仅展示当前岗位拥有权限码的业务入口</span>
      </div>

      <div class="module-grid">
        <button
          v-for="mod in availableModules"
          :key="mod.key"
          type="button"
          class="module-card"
          @click="openModule(mod.path)"
        >
          <div class="module-card__head">
            <span class="module-card__id aj-mono">{{ mod.pageId }}</span>
            <StatusBadge
              :status="mod.status === 'live' ? 'success' : 'muted'"
              :label="mod.status === 'live' ? '已就绪' : '规划中'"
            />
          </div>
          <div class="module-card__title">{{ mod.title }}</div>
          <p class="module-card__desc">{{ mod.description }}</p>
        </button>
      </div>
    </section>

    <!-- SmartBizTable RULE-036 列级成本脱敏实时验证 -->
    <section class="aj-panel">
      <div class="aj-section-head">
        <h3 class="aj-section-title">SmartBizTable 成本列动态裁剪防线（RULE-036）</h3>
        <StatusBadge
          :status="authStore.maskCostPrice ? 'warning' : 'success'"
          :label="authStore.maskCostPrice ? '当前角色：已物理移除成本列' : '当前角色：完整展示成本列'"
        />
      </div>

      <SmartBizTable
        :columns="sampleBizColumns"
        :data="sampleBizRows"
        :show-mask-notice="true"
      />
    </section>
  </section>
</template>

<style scoped>
.landing-kpi-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--aj-gap);
}

@media (max-width: 960px) {
  .landing-kpi-grid {
    grid-template-columns: 1fr;
  }
}

.module-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(248px, 1fr));
  gap: 12px;
}

.module-card {
  padding: 16px;
  border-radius: var(--aj-r-md);
  border: 1px solid var(--aj-line);
  background-color: var(--aj-surface-sunken);
  text-align: left;
  cursor: pointer;
  transition:
    border-color var(--aj-dur-hover) var(--aj-ease-standard),
    background-color var(--aj-dur-hover) var(--aj-ease-standard),
    transform var(--aj-dur-hover) var(--aj-ease-standard);
}

.module-card:hover {
  border-color: var(--aj-line-strong);
  background-color: var(--aj-surface);
  transform: translateY(-2px);
}

.module-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.module-card__id {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--aj-cobalt-ink);
}

.module-card__title {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--aj-ink);
  margin-bottom: 5px;
}

.module-card__desc {
  margin: 0;
  font-size: 12.5px;
  color: var(--aj-ink-2);
  line-height: 1.55;
}
</style>
