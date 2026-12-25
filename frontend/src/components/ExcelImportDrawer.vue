<script setup lang="ts">
import { computed, ref } from 'vue'
import { Download, Search, UploadFilled } from '@element-plus/icons-vue'
import { ApiBizError } from '@/api/http'
import {
  extractExcelErrorsFromError,
  triggerBrowserBlobDownload,
  type ExcelRowError,
} from '@/api/products'

export interface ExcelImportOutcome {
  successSummary: string
  errors: ExcelRowError[]
}

const props = withDefaults(
  defineProps<{
    modelValue: boolean
    title?: string
    description?: string
    accept?: string
    templateColumns?: string[]
    uploadHandler: (file: File) => Promise<ExcelImportOutcome>
  }>(),
  {
    title: 'Excel 批量导入与行级错误定位',
    description: '支持标准 .xlsx 模板批量导入；若存在格式或业务规则错误，将精确高亮行号、列名与错误原因。',
    accept: '.xlsx',
    templateColumns: () => [
      'spu_code(货号)',
      'spu_name(款名)',
      'category_path(类目)',
      'skc_color_code(SKC编码)',
      'color_name(颜色)',
      'size_code(尺码)',
      'sku_code(SKU编码)',
      'tag_orig_price(吊牌原价)',
      'daily_sell_price(日常售卖价)',
      'promo_floor_price(大促底价)',
    ],
  },
)

const emit = defineEmits<{
  'update:modelValue': [visible: boolean]
  imported: [outcome: ExcelImportOutcome]
}>()

const fileInputRef = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const uploading = ref<boolean>(false)
const successMessage = ref<string>('')
const generalError = ref<string>('')
const rowErrors = ref<ExcelRowError[]>([])
const filterColumn = ref<string>('')
const filterKeyword = ref<string>('')

const distinctColumns = computed<string[]>(() => {
  const cols = new Set<string>()
  for (const item of rowErrors.value) {
    if (item.column_name) {
      cols.add(item.column_name)
    }
  }
  return Array.from(cols)
})

const filteredErrors = computed<ExcelRowError[]>(() => {
  const kw = filterKeyword.value.trim().toLowerCase()
  return rowErrors.value.filter((item) => {
    if (filterColumn.value && item.column_name !== filterColumn.value) {
      return false
    }
    if (!kw) {
      return true
    }
    return (
      String(item.row_index).includes(kw) ||
      item.column_name.toLowerCase().includes(kw) ||
      item.raw_value.toLowerCase().includes(kw) ||
      item.error_msg.toLowerCase().includes(kw)
    )
  })
})

function handleFileInputChange(event: Event): void {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0] ?? null
  selectedFile.value = file
  generalError.value = ''
  successMessage.value = ''
}

function openFilePicker(): void {
  fileInputRef.value?.click()
}

function resetFilters(): void {
  filterColumn.value = ''
  filterKeyword.value = ''
}

async function handleUpload(): Promise<void> {
  if (!selectedFile.value) {
    generalError.value = '请先选择待导入的 .xlsx 文件'
    return
  }
  uploading.value = true
  generalError.value = ''
  successMessage.value = ''
  rowErrors.value = []
  resetFilters()

  try {
    const outcome = await props.uploadHandler(selectedFile.value)
    rowErrors.value = outcome.errors
    if (outcome.errors.length === 0) {
      successMessage.value = outcome.successSummary
    } else {
      generalError.value = `检测到 ${outcome.errors.length} 处数据错误，请修正下方标注行后重新上传`
    }
    emit('imported', outcome)
  } catch (err: unknown) {
    const extracted = extractExcelErrorsFromError(err)
    if (extracted.length > 0) {
      rowErrors.value = extracted
      generalError.value = `导入被拦截：共定位 ${extracted.length} 处行级错误，请修正后重传`
    } else if (err instanceof ApiBizError) {
      generalError.value = err.message || '批量导入失败'
    } else if (err instanceof Error) {
      generalError.value = err.message
    } else {
      generalError.value = '批量导入请求异常，请稍后重试'
    }
  } finally {
    uploading.value = false
  }
}

function escapeCsvCell(val: string | number): string {
  const str = String(val ?? '')
  if (/[",\n\r]/.test(str)) {
    return `"${str.replace(/"/g, '""')}"`
  }
  return str
}

function buildErrorCsvContent(errors: ExcelRowError[]): string {
  const header = ['行号 (row_index)', '列名 (column_name)', '原始填报值 (raw_value)', '错误原因 (error_msg)']
  const lines = [
    header.map(escapeCsvCell).join(','),
    ...errors.map((row) =>
      [row.row_index, row.column_name, row.raw_value, row.error_msg].map(escapeCsvCell).join(','),
    ),
  ]
  return `\uFEFF${lines.join('\r\n')}`
}

function handleExportErrorReport(): void {
  if (filteredErrors.value.length === 0) {
    return
  }
  const csv = buildErrorCsvContent(filteredErrors.value)
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
  const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
  triggerBrowserBlobDownload(blob, `excel-import-errors-${ts}.csv`)
}

function handleClose(): void {
  emit('update:modelValue', false)
}

defineExpose({
  setErrorsForTest(errors: ExcelRowError[]) {
    rowErrors.value = errors
  },
  filteredErrors,
  buildErrorCsvContent,
})
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="title"
    size="680px"
    destroy-on-close
    data-testid="excel-import-drawer"
    @close="handleClose"
  >
    <div class="excel-drawer">
      <el-alert
        type="info"
        show-icon
        :closable="false"
        :title="description"
      />

      <div v-if="templateColumns.length > 0" class="excel-drawer__cols">
        <span class="excel-drawer__cols-title">标准模板必填列：</span>
        <el-tag
          v-for="col in templateColumns"
          :key="col"
          size="small"
          type="info"
          effect="plain"
        >
          {{ col }}
        </el-tag>
      </div>

      <div class="excel-upload-box">
        <input
          ref="fileInputRef"
          type="file"
          :accept="accept"
          class="excel-upload-box__input"
          data-testid="excel-file-input"
          @change="handleFileInputChange"
        />

        <el-icon class="excel-upload-box__icon"><UploadFilled /></el-icon>
        <div class="excel-upload-box__text">
          <template v-if="selectedFile">
            已选择文件：<strong>{{ selectedFile.name }}</strong>
            （{{ (selectedFile.size / 1024).toFixed(1) }} KB）
          </template>
          <template v-else>
            请选择标准 <code>{{ accept }}</code> 表格文件进行批量校验与导入
          </template>
        </div>

        <div class="excel-upload-box__actions">
          <el-button size="small" plain @click="openFilePicker">选择文件</el-button>
          <el-button
            size="small"
            type="primary"
            :loading="uploading"
            :disabled="!selectedFile"
            data-testid="excel-upload-submit-btn"
            @click="handleUpload"
          >
            开始校验并导入
          </el-button>
        </div>
      </div>

      <el-alert
        v-if="successMessage"
        type="success"
        show-icon
        :closable="false"
        :title="successMessage"
        data-testid="excel-import-success"
      />

      <el-alert
        v-if="generalError"
        type="error"
        show-icon
        :closable="false"
        :title="generalError"
        data-testid="excel-import-error-alert"
      />

      <!-- 错误明细筛选与精确定位表（Spec 07 Ch4.3） -->
      <div v-if="rowErrors.length > 0" class="error-panel" data-testid="excel-error-panel">
        <div class="error-panel__toolbar">
          <div class="error-panel__filters">
            <el-select
              v-model="filterColumn"
              clearable
              size="small"
              placeholder="按错误列名筛选"
              style="width: 170px"
              data-testid="excel-error-col-filter"
            >
              <el-option
                v-for="col in distinctColumns"
                :key="col"
                :label="col"
                :value="col"
              />
            </el-select>

            <el-input
              v-model="filterKeyword"
              clearable
              size="small"
              placeholder="搜索行号 / 原值 / 错误原因"
              :prefix-icon="Search"
              style="width: 220px"
              data-testid="excel-error-keyword-filter"
            />

            <el-button
              v-if="filterColumn || filterKeyword"
              size="small"
              text
              type="primary"
              @click="resetFilters"
            >
              清空筛选
            </el-button>
          </div>

          <el-button
            size="small"
            type="warning"
            plain
            :icon="Download"
            data-testid="excel-export-errors-btn"
            @click="handleExportErrorReport"
          >
            导出红字报错清单 ({{ filteredErrors.length }})
          </el-button>
        </div>

        <div class="error-table-wrap">
          <table class="error-table" data-testid="excel-error-table">
            <thead>
              <tr>
                <th style="width: 72px">行号</th>
                <th style="width: 140px">出错列名</th>
                <th style="width: 140px">原始填报值</th>
                <th>错误定位与修正指引</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="(item, idx) in filteredErrors"
                :key="`${item.row_index}-${item.column_name}-${idx}`"
                :data-row-index="item.row_index"
              >
                <td class="mono">第 {{ item.row_index }} 行</td>
                <td class="col-name">{{ item.column_name }}</td>
                <td class="raw-val">{{ item.raw_value || '（空）' }}</td>
                <td class="err-msg">{{ item.error_msg }}</td>
              </tr>
              <tr v-if="filteredErrors.length === 0">
                <td colspan="4" class="empty-row">当前筛选条件下无匹配错误项</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.excel-drawer {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.excel-drawer__cols {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.excel-drawer__cols-title {
  font-size: 12px;
  color: #64748b;
  font-weight: 600;
}

.excel-upload-box {
  position: relative;
  border: 1.5px dashed #cbd5e1;
  border-radius: 10px;
  background-color: #f8fafc;
  padding: 20px 16px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  text-align: center;
}

.excel-upload-box__input {
  display: none;
}

.excel-upload-box__icon {
  font-size: 32px;
  color: #2563eb;
}

.excel-upload-box__text {
  font-size: 13px;
  color: #334155;
}

.excel-upload-box__actions {
  display: flex;
  gap: 10px;
}

.error-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.error-panel__toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.error-panel__filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.error-table-wrap {
  max-height: 360px;
  overflow: auto;
  border: 1px solid #fecaca;
  border-radius: 8px;
}

.error-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.error-table th {
  position: sticky;
  top: 0;
  background-color: #fef2f2;
  color: #991b1b;
  font-weight: 700;
  text-align: left;
  padding: 8px 10px;
  border-bottom: 1px solid #fecaca;
}

.error-table td {
  padding: 8px 10px;
  border-bottom: 1px solid #fee2e2;
  vertical-align: top;
}

.col-name {
  font-weight: 600;
  color: #0f172a;
}

.raw-val {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  color: #475569;
  word-break: break-all;
}

.err-msg {
  color: #b91c1c;
  line-height: 1.5;
}

.empty-row {
  text-align: center;
  color: #64748b;
  padding: 20px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
</style>
