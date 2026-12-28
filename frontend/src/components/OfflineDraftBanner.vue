<script setup lang="ts">
import { computed, inject } from 'vue'
import { routerKey } from 'vue-router'
import { Connection, DocumentChecked } from '@element-plus/icons-vue'
import { useDraftRecoveryStore, type SavedDraftEntry } from '@/stores/draftRecoveryStore'

const emit = defineEmits<{
  restore: [entry: SavedDraftEntry]
}>()

const router = inject(routerKey, null)
const draftStore = useDraftRecoveryStore()

const showOfflineBar = computed<boolean>(() => draftStore.isOffline)

const showRecoveryBar = computed<boolean>(
  () =>
    !draftStore.isOffline &&
    !draftStore.bannerDismissed &&
    draftStore.hasNetworkProtectedDrafts,
)

const latestProtectedDraft = computed<SavedDraftEntry | null>(
  () => draftStore.protectedDraftList[0] ?? null,
)

function handleResumeDraft(entry: SavedDraftEntry): void {
  emit('restore', entry)
  if (entry.routePath && router && router.currentRoute.value.fullPath !== entry.routePath) {
    void router.push(entry.routePath)
  }
}

function handleClearProtectedDrafts(): void {
  for (const item of draftStore.protectedDraftList) {
    draftStore.clearDraft(item.formKey)
  }
}
</script>

<template>
  <div
    v-if="showOfflineBar || showRecoveryBar"
    class="offline-draft-banner"
    :class="showOfflineBar ? 'is-offline' : 'is-recoverable'"
    role="status"
    data-testid="offline-draft-banner"
  >
    <div class="offline-draft-banner__content">
      <el-icon class="offline-draft-banner__icon">
        <Connection v-if="showOfflineBar" />
        <DocumentChecked v-else />
      </el-icon>

      <div class="offline-draft-banner__text">
        <template v-if="showOfflineBar">
          <strong>网络连接已中断：</strong>
          系统已自动开启 sessionStorage 表单防丢保护（当前已暂存
          {{ draftStore.allDraftList.length }} 份草稿），网络恢复后可一键续传，请勿关闭当前标签页。
        </template>
        <template v-else-if="latestProtectedDraft">
          <strong>网络已恢复，检测到 {{ draftStore.protectedDraftList.length }} 份断网保护草稿：</strong>
          最近暂存「{{ latestProtectedDraft.label }}」，可继续编辑并提交。
        </template>
      </div>
    </div>

    <div class="offline-draft-banner__actions">
      <el-button
        v-if="!showOfflineBar && latestProtectedDraft"
        size="small"
        type="primary"
        data-testid="banner-resume-btn"
        @click="handleResumeDraft(latestProtectedDraft)"
      >
        前往续传
      </el-button>
      <el-button
        v-if="!showOfflineBar"
        size="small"
        plain
        data-testid="banner-clear-btn"
        @click="handleClearProtectedDrafts"
      >
        清除暂存
      </el-button>
      <el-button
        v-if="!showOfflineBar"
        size="small"
        text
        @click="draftStore.dismissBanner()"
      >
        稍后处理
      </el-button>
    </div>
  </div>
</template>

<style scoped>
.offline-draft-banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 10px 24px;
  font-size: 13px;
  border-bottom: 1px solid transparent;
  flex-wrap: wrap;
}

.offline-draft-banner.is-offline {
  background-color: var(--aj-risk-high-tint, #fdecec);
  border-bottom-color: rgba(229, 72, 77, 0.22);
  color: var(--aj-risk-high-ink, #b42318);
}

.offline-draft-banner.is-recoverable {
  background-color: var(--aj-cobalt-tint, #e8eeff);
  border-bottom-color: rgba(45, 91, 255, 0.22);
  color: var(--aj-cobalt-ink, #1f45d6);
}

.offline-draft-banner__content {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  min-width: 240px;
}

.offline-draft-banner__icon {
  font-size: 17px;
  flex-shrink: 0;
}

.offline-draft-banner__text {
  line-height: 1.5;
  font-variant-numeric: tabular-nums;
}

.offline-draft-banner__actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
</style>
