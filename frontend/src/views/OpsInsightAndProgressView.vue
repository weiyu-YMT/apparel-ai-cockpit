<script setup lang="ts">
import { computed, ref } from 'vue'
import OpsReviewClusterPanel from '@/components/OpsReviewClusterPanel.vue'
import OpsWorkProgressPanel from '@/components/OpsWorkProgressPanel.vue'
import { useAuthStore } from '@/stores/authStore'

const authStore = useAuthStore()

const canReadReviews = computed<boolean>(() =>
  authStore.hasPerm(['ops:reviews:analyze', 'ops:reviews:read']),
)
const canWriteProgress = computed<boolean>(() => authStore.hasPerm('ops:knowledge:write'))

const activeTab = ref<'reviews' | 'progress' | 'knowledge'>(
  canReadReviews.value ? 'reviews' : 'progress',
)

defineExpose({
  activeTab,
})
</script>

<template>
  <div class="ops-insight-page" data-testid="ops-insight-progress-page">
    <section class="page-hero">
      <div>
        <div class="hero-tags">
          <span class="page-id-badge">PAGE-012</span>
          <span class="rule-badge">
            红线 #1 买家 PII 入库前 100% 脱敏 · REQ-032 三渠道评价聚类 · REQ-043 周/月进度 CHK-013 督办
          </span>
        </div>
        <h2 class="page-title">评价买家秀洞察、周月工作进度汇报与运营知识中台</h2>
        <p class="page-subtitle">
          聚合抖音、天猫、微信视频号爆款评价情感聚类与人脸打码买家秀，生成《卖点-买家需求清单》；统筹周/月工作计划结果汇报（未完成少于 10 字自动触发 CHK-013 黄灯推运营主管与总经理）。
        </p>
      </div>
    </section>

    <el-tabs v-model="activeTab" type="border-card" data-testid="page012-tabs">
      <el-tab-pane
        v-if="canReadReviews"
        label="1. 三渠道爆款评价聚类与脱敏买家秀 (API-028)"
        name="reviews"
      >
        <OpsReviewClusterPanel />
      </el-tab-pane>

      <el-tab-pane
        v-if="canWriteProgress"
        label="2. 渠道周/月工作进度结果汇报 (API-029 · CHK-013)"
        name="progress"
        lazy
      >
        <OpsWorkProgressPanel />
      </el-tab-pane>

      <el-tab-pane
        label="3. 运营知识中台与竞品评价对标 (DEV-032 扩展位)"
        name="knowledge"
        lazy
      >
        <div class="extensible-slot" data-testid="dev032-extensible-slot">
          <h3>运营组内知识中台（复盘 SOP / 每周卖点 / AI 提示词库）与竞品对标</h3>
          <p>
            本分区已按 <code>API-028 (COMPETITOR_BENCHMARK · CHK-005)</code> 与
            <code>API-029 (KNOWLEDGE_BASE · CHK-014)</code> 协议预留标准插槽，将于 Sprint 5（DEV-032）上线全量竞品评价差评对标与组内知识沉淀检索能力。
          </p>
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.ops-insight-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.page-hero {
  padding: 18px 22px;
  background: linear-gradient(135deg, #ffffff 0%, #eff6ff 100%);
  border: 1px solid #bfdbfe;
  border-radius: 12px;
}

.hero-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 6px;
}

.page-id-badge {
  font-size: 12px;
  font-weight: 700;
  color: #1d4ed8;
  background: #dbeafe;
  padding: 2px 8px;
  border-radius: 999px;
}

.rule-badge {
  font-size: 12px;
  font-weight: 600;
  color: #0f766e;
  background: #ccfbf1;
  padding: 2px 10px;
  border-radius: 999px;
}

.page-title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.page-subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #475569;
}

.extensible-slot {
  padding: 20px;
  border-radius: 10px;
  border: 1px dashed #94a3b8;
  background: #f8fafc;
  color: #334155;
  font-size: 13px;
}

.extensible-slot h3 {
  margin: 0 0 8px;
  font-size: 15px;
  color: #0f172a;
}
</style>
