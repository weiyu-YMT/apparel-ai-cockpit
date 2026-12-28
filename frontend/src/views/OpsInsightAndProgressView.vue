<script setup lang="ts">
import { computed, getCurrentInstance, ref } from 'vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import AjSegmented, { type AjSegmentedOption } from '@/components/AjSegmented.vue'
import OpsKnowledgeAndBenchmarkPanel from '@/components/OpsKnowledgeAndBenchmarkPanel.vue'
import OpsReviewClusterPanel from '@/components/OpsReviewClusterPanel.vue'
import OpsWorkProgressPanel from '@/components/OpsWorkProgressPanel.vue'
import { useAuthStore } from '@/stores/authStore'

const authStore = useAuthStore()

const canReadReviews = computed<boolean>(() =>
  authStore.hasPerm(['ops:reviews:analyze', 'ops:reviews:read']),
)
const canWriteProgress = computed<boolean>(() => authStore.hasPerm('ops:knowledge:write'))

function resolveInitialTab(): 'reviews' | 'progress' | 'knowledge' {
  const inst = getCurrentInstance()
  const rawTab = inst?.appContext.config.globalProperties?.$route?.query?.tab
  if (rawTab === 'knowledge') {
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
    opts.push({ value: 'reviews', label: '三渠道脱敏评价聚类', testId: 'page012-tab-reviews' })
  }
  if (canWriteProgress.value) {
    opts.push({ value: 'progress', label: '周月工作进度汇报', testId: 'page012-tab-progress' })
  }
  opts.push({ value: 'knowledge', label: '竞品差评对标与知识中台', testId: 'page012-tab-knowledge' })
  return opts
})

defineExpose({
  activeTab,
})
</script>

<template>
  <div class="aj-page ops-insight-page" data-testid="ops-insight-progress-page">
    <AjPageHeader
      title="评价洞察、工作进度与知识中台"
      subtitle="入库前 100% 脱敏买家隐私信息，联动三渠道七维评价情感聚类、周月进度督办 (CHK-013) 与高频异常 SOP 沉淀 (CHK-014)"
      page-id="PAGE-012"
      badge="红线 #1 PII 脱敏"
    >
      <template #actions>
        <AjSegmented
          v-model="activeTab"
          :options="tabOptions"
          tone="dark"
          aria-label="运营洞察与知识中台切换"
          data-testid="page012-tabs"
        />
      </template>
    </AjPageHeader>

    <OpsReviewClusterPanel v-if="canReadReviews && activeTab === 'reviews'" />

    <OpsWorkProgressPanel v-else-if="canWriteProgress && activeTab === 'progress'" />

    <OpsKnowledgeAndBenchmarkPanel v-else-if="activeTab === 'knowledge'" />
  </div>
</template>

<style scoped>
.ops-insight-page {
  display: flex;
  flex-direction: column;
  gap: var(--aj-gap);
}
</style>
