<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue'
import OfflineDraftBanner from '@/components/OfflineDraftBanner.vue'
import OptimisticConflictModal from '@/components/OptimisticConflictModal.vue'
import { useDraftRecoveryStore } from '@/stores/draftRecoveryStore'

const draftStore = useDraftRecoveryStore()
let cleanupNetworkListeners: (() => void) | null = null

onMounted(() => {
  cleanupNetworkListeners = draftStore.initNetworkListeners()
})

onBeforeUnmount(() => {
  cleanupNetworkListeners?.()
  cleanupNetworkListeners = null
})
</script>

<template>
  <div class="app-root">
    <OfflineDraftBanner />
    <router-view />
    <OptimisticConflictModal />
  </div>
</template>

<style>
*,
*::before,
*::after {
  box-sizing: border-box;
}

html,
body {
  margin: 0;
  padding: 0;
  background-color: #f8fafc;
  color: #0f172a;
  font-family:
    -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei',
    'Helvetica Neue', Arial, sans-serif;
  -webkit-font-smoothing: antialiased;
}
</style>

<style scoped>
.app-root {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}
</style>
