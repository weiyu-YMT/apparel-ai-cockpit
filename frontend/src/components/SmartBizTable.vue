<script setup lang="ts">
import { computed } from 'vue'
import { Lock } from '@element-plus/icons-vue'
import { useAuthStore } from '@/stores/authStore'
import {
  filterVisibleColumns,
  type SmartBizTableColumn,
} from '@/utils/costMasking'

const props = withDefaults(
  defineProps<{
    columns: SmartBizTableColumn[]
    data: Record<string, unknown>[]
    rowKey?: string
    loading?: boolean
    stripe?: boolean
    border?: boolean
    density?: 'comfortable' | 'compact'
    selectable?: boolean
    emptyText?: string
    showMaskNotice?: boolean
    hasActiveFilters?: boolean
  }>(),
  {
    rowKey: 'id',
    loading: false,
    stripe: false,
    border: false,
    density: 'comfortable',
    selectable: false,
    emptyText: '暂无业务数据',
    showMaskNotice: false,
    hasActiveFilters: false,
  },
)

const emit = defineEmits<{
  'selection-change': [rows: Record<string, unknown>[]]
  'row-click': [row: Record<string, unknown>]
  'reset-filters': []
}>()

const authStore = useAuthStore()

/**
 * RULE-036 前端双保险：
 * 当 authStore.maskCostPrice === true 时，直接从 columns 定义数组中物理移除所有敏感成本列，
 * 防止在 DOM 中渲染出空表头或空单元格。
 */
const visibleColumns = computed<SmartBizTableColumn[]>(() =>
  filterVisibleColumns(props.columns, authStore.maskCostPrice, (code) =>
    authStore.hasPerm(code),
  ),
)

const strippedCostColumnCount = computed<number>(() => {
  if (!authStore.maskCostPrice) {
    return 0
  }
  return props.columns.length - visibleColumns.value.length
})

function readCellValue(row: Record<string, unknown>, prop: string): unknown {
  if (!prop.includes('.')) {
    return row[prop]
  }
  let cursor: unknown = row
  for (const segment of prop.split('.')) {
    if (cursor && typeof cursor === 'object' && segment in (cursor as Record<string, unknown>)) {
      cursor = (cursor as Record<string, unknown>)[segment]
    } else {
      return undefined
    }
  }
  return cursor
}

function formatCellDisplay(row: Record<string, unknown>, col: SmartBizTableColumn): string {
  const value = readCellValue(row, col.prop)
  if (col.formatter) {
    return col.formatter(row, value)
  }
  if (value === null || value === undefined || value === '') {
    return '-'
  }
  if (typeof value === 'object') {
    return JSON.stringify(value)
  }
  return String(value)
}

function handleSelectionChange(rows: Record<string, unknown>[]): void {
  emit('selection-change', rows)
}

function handleRowClick(row: Record<string, unknown>): void {
  emit('row-click', row)
}

defineExpose({
  visibleColumns,
  strippedCostColumnCount,
})
</script>

<template>
  <div
    class="smart-biz-table aj-table"
    :class="{ 'aj-table--compact': density === 'compact' }"
    :data-density="density"
  >
    <div
      v-if="showMaskNotice && strippedCostColumnCount > 0"
      class="smart-biz-table__mask-notice"
      data-testid="cost-mask-notice"
    >
      <el-icon><Lock /></el-icon>
      <span>
        已按 RULE-036 成本脱敏策略自动物理移除 {{ strippedCostColumnCount }} 列采购成本 / 供应商结算字段
      </span>
    </div>

    <el-skeleton :loading="loading && data.length === 0" animated :rows="5">
      <el-table
        v-loading="loading && data.length > 0"
        :data="data"
        :row-key="rowKey"
        :stripe="stripe"
        :border="border"
        style="width: 100%"
        @selection-change="handleSelectionChange"
        @row-click="handleRowClick"
      >
        <el-table-column
          v-if="selectable"
          type="selection"
          width="48"
          align="center"
          :reserve-selection="true"
        />

        <el-table-column
          v-for="col in visibleColumns"
          :key="col.prop"
          :prop="col.prop"
          :label="col.label"
          :width="col.width"
          :min-width="col.minWidth"
          :fixed="col.fixed"
          :align="col.align ?? 'left'"
          :sortable="col.sortable ?? false"
          :show-overflow-tooltip="col.showOverflowTooltip ?? true"
        >
          <template #default="{ row, $index }">
            <slot
              v-if="col.slotName && $slots[col.slotName]"
              :name="col.slotName"
              :row="row"
              :column="col"
              :index="$index"
              :value="readCellValue(row, col.prop)"
            />
            <slot
              v-else-if="$slots[`cell-${col.prop}`]"
              :name="`cell-${col.prop}`"
              :row="row"
              :column="col"
              :index="$index"
              :value="readCellValue(row, col.prop)"
            />
            <span v-else :class="{ 'aj-num': col.align === 'right' }">
              {{ formatCellDisplay(row, col) }}
            </span>
          </template>
        </el-table-column>

        <slot name="actions" />

        <template #empty>
          <div class="smart-biz-table__empty">
            <p class="smart-biz-table__empty-text">
              {{ hasActiveFilters ? '当前筛选条件下未找到匹配记录' : emptyText }}
            </p>
            <el-button
              v-if="hasActiveFilters"
              size="small"
              type="primary"
              plain
              @click="emit('reset-filters')"
            >
              一键清空筛选
            </el-button>
          </div>
        </template>
      </el-table>
    </el-skeleton>
  </div>
</template>

<style scoped>
.smart-biz-table {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.smart-biz-table__mask-notice {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: var(--aj-r-full, 9999px);
  background-color: var(--aj-surface-sunken, #f6f5f2);
  border: 1px solid var(--aj-line, #e6e3de);
  color: var(--aj-ink-2, #5f5a53);
  font-size: 12px;
  align-self: flex-start;
}

.smart-biz-table__empty {
  padding: 32px 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.smart-biz-table__empty-text {
  margin: 0;
  font-size: 13px;
  color: var(--aj-ink-3, #78736b);
}
</style>
