<script setup lang="ts">
import { computed, ref } from 'vue'
import { WarningFilled } from '@element-plus/icons-vue'
import { useConflictStore, type ConflictDiffField } from '@/stores/conflictStore'

const conflictStore = useConflictStore()
const showChangedOnly = ref<boolean>(false)

const displayedFields = computed<ConflictDiffField[]>(() => {
  if (showChangedOnly.value) {
    return conflictStore.diffFields.filter((item) => item.changed)
  }
  return conflictStore.diffFields
})

function formatValue(value: unknown): string {
  if (value === undefined) {
    return '（未填写）'
  }
  if (value === null) {
    return '（空）'
  }
  if (typeof value === 'boolean') {
    return value ? '是' : '否'
  }
  if (typeof value === 'object') {
    return JSON.stringify(value, null, 2)
  }
  return String(value)
}

async function handleRetrySubmit(): Promise<void> {
  await conflictStore.retryWithNewVersion()
}

function handleAdoptServer(): void {
  conflictStore.adoptServerLatest()
}
</script>

<template>
  <el-dialog
    :model-value="conflictStore.visible"
    width="780px"
    :close-on-click-modal="false"
    :close-on-press-escape="!conflictStore.submitting"
    :show-close="!conflictStore.submitting"
    class="conflict-modal"
    data-testid="optimistic-conflict-modal"
    @close="conflictStore.closeConflict()"
  >
    <template #header>
      <div class="conflict-modal__header">
        <div class="conflict-modal__title-group">
          <el-icon class="conflict-modal__icon"><WarningFilled /></el-icon>
          <span class="conflict-modal__title">
            并发版本冲突 (40901) · {{ conflictStore.entityLabel }}
          </span>
        </div>
        <div class="conflict-modal__versions">
          <el-tag size="small" type="info" effect="plain">
            草稿版本 v{{ conflictStore.expectedVersion }}
          </el-tag>
          <span class="conflict-modal__arrow">→</span>
          <el-tag size="small" type="warning" effect="light">
            服务端最新 v{{ conflictStore.newVersion }}
          </el-tag>
        </div>
      </div>
    </template>

    <div class="conflict-modal__body">
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        :title="conflictStore.message || '该记录已被同事抢先保存更新'"
        description="您当前填写的草稿已完整保留，无需重新录入。请核对下方左右差异后，选择【基于最新版本继续提交】或【放弃草稿采用最新】。"
      />

      <el-alert
        v-if="conflictStore.submitError"
        class="conflict-modal__error"
        type="error"
        show-icon
        :closable="false"
        :title="conflictStore.submitError"
      />

      <div class="conflict-modal__toolbar">
        <span class="conflict-modal__summary">
          共对比 {{ conflictStore.diffFields.length }} 项字段，其中
          <strong>{{ conflictStore.changedCount }}</strong> 项存在差异
          <template v-if="conflictStore.traceId">
            · Trace ID: <code>{{ conflictStore.traceId }}</code>
          </template>
        </span>
        <el-checkbox v-model="showChangedOnly" size="small">仅显示差异字段</el-checkbox>
      </div>

      <div class="diff-table-wrapper">
        <table class="diff-table" data-testid="conflict-diff-table">
          <thead>
            <tr>
              <th class="col-field">业务字段</th>
              <th class="col-server">
                同事刚保存的最新服务端状态 (v{{ conflictStore.newVersion }})
              </th>
              <th class="col-local">
                您当前填写的草稿 (v{{ conflictStore.expectedVersion }})
              </th>
              <th class="col-status">对比</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in displayedFields"
              :key="row.field"
              :class="{ 'is-changed': row.changed }"
              :data-field="row.field"
              :data-changed="String(row.changed)"
            >
              <td class="col-field">
                <div class="field-label">{{ row.label }}</div>
                <div class="field-key">{{ row.field }}</div>
              </td>
              <td class="col-server">
                <pre class="diff-value">{{ formatValue(row.serverValue) }}</pre>
              </td>
              <td class="col-local">
                <pre class="diff-value">{{ formatValue(row.localValue) }}</pre>
              </td>
              <td class="col-status">
                <el-tag
                  size="small"
                  :type="row.changed ? 'danger' : 'info'"
                  :effect="row.changed ? 'light' : 'plain'"
                >
                  {{ row.changed ? '存在差异' : '一致' }}
                </el-tag>
              </td>
            </tr>
            <tr v-if="displayedFields.length === 0">
              <td colspan="4" class="diff-empty">
                当前无可展示的差异字段（仅版本号已递增为 v{{ conflictStore.newVersion }}）
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <template #footer>
      <div class="conflict-modal__footer">
        <el-button
          :disabled="conflictStore.submitting"
          data-testid="conflict-adopt-btn"
          @click="handleAdoptServer"
        >
          放弃草稿采用最新
        </el-button>
        <el-button
          type="primary"
          :loading="conflictStore.submitting"
          data-testid="conflict-retry-btn"
          @click="handleRetrySubmit"
        >
          基于最新版本继续提交 (v{{ conflictStore.newVersion }})
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.conflict-modal__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.conflict-modal__title-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.conflict-modal__icon {
  color: var(--aj-sun-ink, #8a6100);
  font-size: 19px;
}

.conflict-modal__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
  letter-spacing: -0.01em;
}

.conflict-modal__versions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-variant-numeric: tabular-nums;
}

.conflict-modal__arrow {
  color: var(--aj-ink-3, #78736b);
  font-size: 12px;
}

.conflict-modal__body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.conflict-modal__error {
  margin-top: 4px;
}

.conflict-modal__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  color: var(--aj-ink-2, #5f5a53);
  font-variant-numeric: tabular-nums;
}

.conflict-modal__summary code {
  padding: 2px 6px;
  border-radius: var(--aj-r-sm, 6px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink, #1f1f1f);
  font-family: var(--aj-font-mono);
}

.diff-table-wrapper {
  max-height: 360px;
  overflow: auto;
  border: 1px solid var(--aj-line, #e6e3de);
  border-radius: var(--aj-r-md, 10px);
  background-color: var(--aj-surface, #ffffff);
}

.diff-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.diff-table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background-color: var(--aj-surface-sunken, #f6f5f2);
  color: var(--aj-ink-3, #78736b);
  font-size: 12px;
  font-weight: 600;
  text-align: left;
  padding: 10px 14px;
  border-bottom: 1px solid var(--aj-line, #e6e3de);
}

.diff-table td {
  padding: 10px 14px;
  border-bottom: 1px solid var(--aj-grid, #efede9);
  vertical-align: top;
}

.diff-table tr.is-changed {
  background-color: var(--aj-sun-tint, #fff6db);
}

.diff-table tr.is-changed td.col-local {
  background-color: var(--aj-cobalt-tint, #e8eeff);
}

.col-field {
  width: 170px;
}

.col-status {
  width: 84px;
  text-align: center;
}

.field-label {
  font-weight: 600;
  color: var(--aj-ink, #1f1f1f);
}

.field-key {
  font-size: 12px;
  color: var(--aj-ink-3, #78736b);
  font-family: var(--aj-font-mono);
}

.diff-value {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.5;
  color: var(--aj-ink, #1f1f1f);
}

.diff-empty {
  text-align: center;
  color: var(--aj-ink-3, #78736b);
  padding: 24px 12px;
}

.conflict-modal__footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
