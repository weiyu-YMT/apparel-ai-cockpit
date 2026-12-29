<script setup lang="ts">
import { computed, ref } from 'vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import OpsKnowledgeAndBenchmarkPanel from '@/components/OpsKnowledgeAndBenchmarkPanel.vue'
import OpsReviewClusterPanel from '@/components/OpsReviewClusterPanel.vue'
import OpsWorkProgressPanel from '@/components/OpsWorkProgressPanel.vue'
import { useAuthStore } from '@/stores/authStore'
import { useCrossPageFlow } from '@/utils/crossPageFlows'

const authStore = useAuthStore()
const { readFlowQuery } = useCrossPageFlow()

const canReadReviews = computed<boolean>(() =>
  authStore.hasPerm(['ops:reviews:analyze', 'ops:reviews:read']),
)
const canWriteProgress = computed<boolean>(() => authStore.hasPerm('ops:knowledge:write'))

const flowQuery = readFlowQuery()
const initialKeyword = ref<string>(flowQuery.spu || flowQuery.keyword || '')

function resolveInitialTab(): 'reviews' | 'progress' | 'knowledge' {
  const rawTab = flowQuery.tab
  if (rawTab === 'knowledge' || rawTab === 'benchmark') {
    return 'knowledge'
  }
  if (rawTab === 'progress' && canWriteProgress.value) {
    return 'progress'
  }
  if (rawTab === 'reviews' && canReadReviews.value) {
    return 'reviews'
  }
  return canReadReviews.value ? 'reviews' : 'progress'
}

const activeTab = ref<'reviews' | 'progress' | 'knowledge'>(resolveInitialTab())

const tabOptions = computed<AjSegmentedOption[]>(() => {
  const opts: AjSegmentedOption[] = []
  if (canReadReviews.value) {
    opts.push({ value: 'reviews', label: '本品评价', testId: 'page012-tab-reviews' })
  }
  if (canWriteProgress.value) {
    opts.push({ value: 'progress', label: '工作进度', testId: 'page012-tab-progress' })
  }
  opts.push({ value: 'knowledge', label: '竞品对标与知识库', testId: 'page012-tab-knowledge' })
  return opts
})

defineExpose({
  activeTab,
})
</script>

<template>
  <div class="aj-page ops-insight-page" data-testid="ops-insight-progress-page">
    <AjPageHeader
      title="评价洞察与知识库"
      status-pill="隐私自动脱敏"
      status-tone="info"
      subtitle="入库前自动掩码买家昵称、手机号与收货地址，聚合多渠道七维评价体验、周月进度汇报与可复用经验库"
    >
      <template #actions>
        <AjSegmented
          v-model="activeTab"
          :options="tabOptions"
          tone="dark"
          aria-label="运营洞察与知识库切换"
          data-testid="page012-tabs"
        />
      </template>
    </AjPageHeader>

    <OpsReviewClusterPanel
      v-if="canReadReviews && activeTab === 'reviews'"
      :initial-keyword="initialKeyword"
    />

    <OpsWorkProgressPanel
      v-else-if="canWriteProgress && activeTab === 'progress'"
      :initial-keyword="initialKeyword"
    />

    <OpsKnowledgeAndBenchmarkPanel
      v-else-if="activeTab === 'knowledge'"
      :initial-keyword="initialKeyword"
    />
  </div>
</template>

<style scoped>
.ops-insight-page {
  display: flex;
  flex-direction: column;
  gap: var(--aj-section-gap);
}
</style>
