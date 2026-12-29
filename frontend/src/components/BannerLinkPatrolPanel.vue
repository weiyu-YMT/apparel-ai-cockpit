<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, Close, Edit, Filter, Plus, Refresh } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import {
  listRiskBanners,
  runRiskPatrolScan,
  saveRiskBanner,
  type BannerManualCheckItem,
  type BannerPatrolItem,
  type BannerPatrolResultStatus,
  type PatrolHitDetail,
  type PatrolScanResponse,
  type RiskChannelCode,
} from '@/api/riskCompliance'
import AjChannelChip from '@/components/AjChannelChip.vue'
import SmartBizTable from '@/components/SmartBizTable.vue'
import StatusBadge, { type BadgeStatus } from '@/components/StatusBadge.vue'
import { useUnsavedGuard } from '@/composables/useUnsavedGuard'
import type { SmartBizTableColumn } from '@/utils/costMasking'
import { formatHumanTime } from '@/utils/crossPageFlows'

const CHANNELS: { code: RiskChannelCode; label: string }[] = [
  { code: 'TMALL', label: '天猫旗舰店' },
  { code: 'DOUYIN', label: '抖音旗舰店' },
  { code: 'WECHAT_VIDEO', label: '微信视频号' },
  { code: 'XIAOHONGSHU', label: '小红书旗舰店' },
]

const loadingList = ref<boolean>(false)
const listError = ref<string>('')
const banners = ref<BannerPatrolItem[]>([])
const total = ref<number>(0)

const filters = reactive({
  channel_code: '' as RiskChannelCode | '',
  patrol_result: '' as BannerPatrolResultStatus | '',
  online_only: true,
  probe_live_urls: false,
  page: 1,
  page_size: 20,
})

const patrolling = ref<boolean>(false)
const lastPatrolResp = ref<PatrolScanResponse | null>(null)
const manualCheckStates = ref<Record<number, boolean>>({})

// 精简为 5 列高呼吸感主表（0 成本字段）
const bannerColumns: SmartBizTableColumn[] = [
  { prop: 'channel_code', label: '渠道与坑位', minWidth: 210, slotName: 'slotCol' },
  { prop: 'expected_spu_code', label: '预期落地款号与链接', minWidth: 260, slotName: 'expectedCol' },
  { prop: 'last_http_status', label: '响应状态', width: 130, align: 'center', slotName: 'httpCol' },
  { prop: 'patrol_result', label: '检测结论', width: 190, align: 'center', slotName: 'resultCol' },
  { prop: 'actions', label: '操作', width: 108, align: 'right', slotName: 'rowActions' },
]

const bannerTableRows = computed<Record<string, unknown>[]>(
  () => banners.value as unknown as Record<string, unknown>[],
)

function asBannerRow(row: Record<string, unknown>): BannerPatrolItem {
  return row as unknown as BannerPatrolItem
}

const chk017Hits = computed<PatrolHitDetail[]>(() =>
  (lastPatrolResp.value?.hit_details ?? []).filter(
    (h) => h.rule_code === 'CHK-017' || h.scope === 'BANNER_LINK',
  ),
)

const manualChecklist = computed<BannerManualCheckItem[]>(() => {
  const fromResp = lastPatrolResp.value?.manual_banner_checklist ?? []
  if (fromResp.length > 0) {
    return fromResp
  }
  return banners.value
    .filter((b) => b.degraded_to_manual)
    .map((b) => ({
      banner_id: b.id,
      channel_code: b.channel_code,
      shop_code: b.shop_code,
      slot_code: b.slot_code,
      target_jump_url: b.target_jump_url,
      expected_spu_code: b.expected_spu_code,
      reason: '平台反爬拦截或访问超时，已自动降级为人工打卡核验',
      checklist_title: '视觉装修岗每日巡店打卡单',
    }))
})

const showManualChecklist = computed<boolean>(
  () =>
    Boolean(lastPatrolResp.value?.banner_degraded_to_manual) || manualChecklist.value.length > 0,
)

function httpBadgeStatus(status: number): BadgeStatus {
  if (status >= 200 && status < 300) {
    return 'success'
  }
  if (status >= 400 || status === 0) {
    return 'danger'
  }
  if (status >= 300) {
    return 'warning'
  }
  return 'muted'
}

function patrolResultBadgeStatus(res: BannerPatrolResultStatus): BadgeStatus {
  if (res === 'OK') {
    return 'success'
  }
  if (res === 'DEAD_LINK') {
    return 'danger'
  }
  return 'warning'
}

function patrolResultLabel(res: BannerPatrolResultStatus): string {
  if (res === 'OK') {
    return '正常可达'
  }
  if (res === 'DEAD_LINK') {
    return '链接失效'
  }
  return '落地款号错配'
}

async function fetchBanners(): Promise<void> {
  loadingList.value = true
  listError.value = ''
  try {
    const data = await listRiskBanners({
      channel_code: filters.channel_code || undefined,
      patrol_result: filters.patrol_result || undefined,
      is_online: filters.online_only ? true : undefined,
      page: filters.page,
      page_size: filters.page_size,
    })
    banners.value = data.records
    total.value = data.total
  } catch (err: unknown) {
    listError.value = err instanceof Error ? err.message : '加载首页海报坑位清单失败'
  } finally {
    loadingList.value = false
  }
}

function handleSearch(): void {
  filters.page = 1
  void fetchBanners()
}

function handleResetFilters(): void {
  filters.channel_code = ''
  filters.patrol_result = ''
  filters.online_only = true
  filters.page = 1
  void fetchBanners()
}

async function handleRunBannerPatrol(): Promise<void> {
  patrolling.value = true
  try {
    const res = await runRiskPatrolScan({
      scan_scopes: ['BANNER_LINK'],
      channel_code: filters.channel_code || null,
      probe_live_urls: filters.probe_live_urls,
      dry_run: false,
    })
    lastPatrolResp.value = res
    if (res.banner_patrol_results && res.banner_patrol_results.length > 0) {
      banners.value = res.banner_patrol_results
      total.value = res.banner_patrol_results.length
    }
    if (res.banner_degraded_to_manual) {
      ElMessage.warning('部分渠道触及平台反爬或超时，已自动生成《视觉装修岗每日巡店打卡单》')
    } else if (chk017Hits.value.length > 0) {
      ElMessage.warning(`海报巡检发现 ${chk017Hits.value.length} 项链接失效或错配异常`)
    } else {
      ElMessage.success(`海报巡检通过：扫描 ${res.scanned_cnt} 个在线坑位均可达且落地页匹配`)
    }
    if (!res.banner_patrol_results || res.banner_patrol_results.length === 0) {
      await fetchBanners()
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '首页海报巡检执行失败')
  } finally {
    patrolling.value = false
  }
}

// 登记 / 维护首页海报坑位抽屉
const editDrawerVisible = ref<boolean>(false)
const editSubmitting = ref<boolean>(false)
const editDirty = ref<boolean>(false)
const editError = ref<string>('')

const editForm = reactive({
  banner_id: null as number | null,
  channel_code: 'TMALL' as RiskChannelCode,
  shop_code: 'FLAGSHIP-01',
  slot_code: 'HOME_HERO_01',
  banner_img_url: '',
  target_jump_url: '',
  expected_spu_code: '',
  expected_topic_keyword: '',
  is_online: true,
  version: null as number | null,
})

const editUnsavedGuard = useUnsavedGuard({
  formKey: 'page010:banner-slot-edit',
  label: '首页海报坑位登记草稿',
  isDirty: () => editDrawerVisible.value && editDirty.value,
  getDraftPayload: () => ({ ...editForm }),
})

function openBannerDrawer(row?: BannerPatrolItem): void {
  editError.value = ''
  editDirty.value = false
  if (row) {
    editForm.banner_id = row.id
    editForm.channel_code = row.channel_code
    editForm.shop_code = row.shop_code
    editForm.slot_code = row.slot_code
    editForm.banner_img_url = row.banner_img_url
    editForm.target_jump_url = row.target_jump_url
    editForm.expected_spu_code = row.expected_spu_code ?? ''
    editForm.expected_topic_keyword = row.expected_topic_keyword
    editForm.is_online = row.is_online
    editForm.version = row.version
  } else {
    editForm.banner_id = null
    editForm.channel_code = 'TMALL'
    editForm.shop_code = 'FLAGSHIP-01'
    editForm.slot_code = 'HOME_HERO_01'
    editForm.banner_img_url = ''
    editForm.target_jump_url = ''
    editForm.expected_spu_code = ''
    editForm.expected_topic_keyword = ''
    editForm.is_online = true
    editForm.version = null
  }
  editDrawerVisible.value = true
}

async function handleSaveBanner(): Promise<void> {
  editError.value = ''
  if (!editForm.slot_code.trim() || !editForm.target_jump_url.trim()) {
    editError.value = '请填写海报坑位名称与目标落地跳转链接'
    return
  }
  editSubmitting.value = true
  try {
    await saveRiskBanner(
      {
        banner_id: editForm.banner_id,
        channel_code: editForm.channel_code,
        shop_code: editForm.shop_code.trim() || 'FLAGSHIP-01',
        slot_code: editForm.slot_code.trim(),
        banner_img_url: editForm.banner_img_url.trim() || 'https://oss.local/biz-assets/banner.jpg',
        target_jump_url: editForm.target_jump_url.trim(),
        expected_spu_code: editForm.expected_spu_code.trim() || null,
        expected_topic_keyword: editForm.expected_topic_keyword.trim(),
        is_online: editForm.is_online,
        version: editForm.version,
      },
      {
        onConflictResolved: () => {
          editDirty.value = false
          editUnsavedGuard.clearSavedDraft()
          editDrawerVisible.value = false
          void fetchBanners()
        },
      },
    )
    editDirty.value = false
    editUnsavedGuard.clearSavedDraft()
    editDrawerVisible.value = false
    ElMessage.success('首页海报坑位已保存')
    await fetchBanners()
  } catch (err: unknown) {
    editError.value = err instanceof Error ? err.message : '保存首页海报坑位失败'
  } finally {
    editSubmitting.value = false
  }
}

onMounted(() => {
  void fetchBanners()
})

defineExpose({
  filters,
  editForm,
  openBannerDrawer,
  handleSaveBanner,
  handleRunBannerPatrol,
  fetchBanners,
})
</script>

<template>
  <div class="banner-patrol-panel" data-testid="banner-patrol-panel">
    <div class="aj-toolbar-inline">
      <div>
        <h3 class="aj-section-title">四渠道首页海报链接与落地款号检测</h3>
        <span class="aj-section-sub">每日定时巡检在线海报，触及平台反爬自动切换人工核验打卡单</span>
      </div>

      <div class="btn-group">
        <el-popover placement="bottom-end" :width="280" trigger="click">
          <template #reference>
            <button type="button" class="aj-btn aj-btn--secondary">
              <el-icon><Filter /></el-icon>
              <span>筛选与探测 ▾</span>
            </button>
          </template>
          <div class="popover-filter-stack">
            <el-select
              v-model="filters.channel_code"
              clearable
              placeholder="全部四渠道"
              style="width: 100%"
              @change="handleSearch"
            >
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>

            <el-select
              v-model="filters.patrol_result"
              clearable
              placeholder="全部检测结论"
              style="width: 100%"
              @change="handleSearch"
            >
              <el-option label="正常可达" value="OK" />
              <el-option label="链接失效" value="DEAD_LINK" />
              <el-option label="落地款号错配" value="TARGET_MISMATCH" />
            </el-select>

            <el-checkbox v-model="filters.online_only" @change="handleSearch">
              仅看在线海报
            </el-checkbox>

            <el-switch
              v-model="filters.probe_live_urls"
              active-text="开启实网探测"
              inactive-text="快照快速校验"
              data-testid="banner-probe-live-switch"
            />

            <div class="popover-filter-actions">
              <el-button plain @click="handleResetFilters">重置</el-button>
              <el-button type="primary" @click="handleSearch">应用</el-button>
            </div>
          </div>
        </el-popover>

        <button type="button" class="aj-btn aj-btn--ghost" @click="fetchBanners">
          <el-icon><Refresh /></el-icon>
          <span>刷新</span>
        </button>

        <button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          type="button"
          class="aj-btn aj-btn--secondary"
          data-testid="open-banner-create-btn"
          @click="openBannerDrawer()"
        >
          <el-icon><Plus /></el-icon>
          <span>登记海报坑位</span>
        </button>

        <button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          type="button"
          class="aj-btn aj-btn--primary"
          :disabled="patrolling"
          data-testid="run-banner-patrol-btn"
          @click="handleRunBannerPatrol"
        >
          <span>立即检测海报</span>
        </button>
      </div>
    </div>

    <el-alert v-if="listError" :title="listError" type="error" show-icon />

    <!-- 海报异常汇总卡片 -->
    <div v-if="chk017Hits.length > 0" class="chk017-hits-box" data-testid="banner-chk017-hits">
      <div class="hits-title">
        本次检测发现 {{ chk017Hits.length }} 项首页海报链接失效或落地款号错配
      </div>
      <div v-for="(hit, idx) in chk017Hits" :key="`${hit.ticket_no ?? idx}`" class="hit-line">
        <StatusBadge
          status="warning"
          :label="`督办工单 ${hit.ticket_no || '已记录'}`"
          data-testid="chk017-ticket-badge"
        />
        <AjChannelChip v-if="hit.channel_code" :channel="hit.channel_code" size="sm" />
        <span class="hit-spu aj-num">{{ hit.spu_code || '首页坑位' }}</span>
        <span class="hit-snippet">{{ hit.evidence_snippet }}</span>
        <span class="hit-fix">建议：{{ hit.suggested_fix }}</span>
      </div>
    </div>

    <!-- 反爬/超时安全降级：《视觉装修岗每日巡店打卡单》 -->
    <section
      v-if="showManualChecklist"
      class="manual-checklist-card"
      data-testid="banner-manual-checklist-card"
    >
      <div class="checklist-head">
        <span class="checklist-title">《视觉装修岗每日巡店打卡单》</span>
        <StatusBadge
          status="warning"
          :label="`共 ${manualChecklist.length} 个坑位需人工核验打卡`"
        />
      </div>
      <p class="checklist-desc">
        部分平台触发访问风控或超时，系统已安全切换为人工核验，请逐项点击跳转确认落地款号无误后勾选：
      </p>
      <div class="checklist-list">
        <label
          v-for="item in manualChecklist"
          :key="item.banner_id"
          class="checklist-row"
          :data-testid="`manual-banner-item-${item.banner_id}`"
        >
          <input v-model="manualCheckStates[item.banner_id]" type="checkbox" />
          <div class="checklist-row__info">
            <div class="checklist-row__title">
              <AjChannelChip :channel="item.channel_code" size="sm" />
              <span class="slot-code aj-num">{{ item.slot_code }}</span>
              <span v-if="item.expected_spu_code" class="aj-num sub-line">
                预期款号：{{ item.expected_spu_code }}
              </span>
            </div>
            <div class="aj-mono sub-line">{{ item.target_jump_url }}</div>
            <div class="reason-line">说明：{{ item.reason }}</div>
          </div>
        </label>
      </div>
    </section>

    <!-- 5 列清爽首页海报台账表（0 成本字段） -->
    <SmartBizTable
      :data="bannerTableRows"
      :columns="bannerColumns"
      :loading="loadingList"
      row-key="id"
      data-testid="banner-patrol-table"
    >
      <template #slotCol="{ row }">
        <div class="cell-stack">
          <div class="slot-inline">
            <AjChannelChip :channel="asBannerRow(row).channel_code" size="sm" />
            <span class="slot-code aj-num">{{ asBannerRow(row).slot_code }}</span>
          </div>
          <span class="sub-line">
            {{ asBannerRow(row).is_online ? '在线展示中' : '已下线' }} · {{ formatHumanTime(asBannerRow(row).last_patrol_at) }}
          </span>
        </div>
      </template>

      <template #expectedCol="{ row }">
        <el-popover placement="top-start" :width="340" trigger="hover">
          <template #reference>
            <div class="cell-stack url-hover-trigger">
              <span class="expected-spu aj-num">
                {{ asBannerRow(row).expected_spu_code || '专题活动落地页' }}
                <template v-if="asBannerRow(row).expected_topic_keyword">
                  · {{ asBannerRow(row).expected_topic_keyword }}
                </template>
              </span>
              <span class="url-preview aj-mono">{{ asBannerRow(row).target_jump_url }}</span>
            </div>
          </template>
          <div class="url-popover">
            <div class="url-popover__label">落地跳转链接</div>
            <div class="url-popover__val aj-mono">{{ asBannerRow(row).target_jump_url }}</div>
          </div>
        </el-popover>
      </template>

      <template #httpCol="{ row }">
        <StatusBadge
          :status="httpBadgeStatus(asBannerRow(row).last_http_status)"
          :label="`HTTP ${asBannerRow(row).last_http_status || '超时'}`"
          :data-testid="`banner-http-${asBannerRow(row).id}`"
        />
      </template>

      <template #resultCol="{ row }">
        <div class="result-cell">
          <StatusBadge
            :status="patrolResultBadgeStatus(asBannerRow(row).patrol_result)"
            :label="patrolResultLabel(asBannerRow(row).patrol_result)"
            :pulse="asBannerRow(row).patrol_result === 'DEAD_LINK'"
            :data-testid="`banner-result-${asBannerRow(row).id}`"
          />
          <StatusBadge
            v-if="asBannerRow(row).degraded_to_manual"
            status="warning"
            label="人工打卡"
          />
        </div>
      </template>

      <template #rowActions="{ row }">
        <button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          type="button"
          class="aj-flow-link"
          :data-testid="`edit-banner-btn-${asBannerRow(row).id}`"
          @click="openBannerDrawer(asBannerRow(row))"
        >
          <el-icon><Edit /></el-icon>
          <span>维护</span>
        </button>
      </template>
    </SmartBizTable>

    <div v-if="total > filters.page_size" class="pager-bar">
      <el-pagination
        v-model:current-page="filters.page"
        v-model:page-size="filters.page_size"
        :total="total"
        :page-sizes="[20, 50, 100]"
        layout="total, sizes, prev, pager, next"
        @change="fetchBanners"
      />
    </div>

    <!-- 登记 / 维护首页海报坑位滑出抽屉 -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="editForm.banner_id ? `维护首页海报坑位 #${editForm.banner_id}` : '登记首页海报坑位'"
      size="500px"
      data-testid="banner-edit-drawer"
    >
      <el-alert
        v-if="editError"
        :title="editError"
        type="error"
        show-icon
        style="margin-bottom: 14px"
      />

      <el-form label-position="top">
        <div class="two-col">
          <el-form-item label="所属渠道" required>
            <el-select
              v-model="editForm.channel_code"
              :disabled="editForm.banner_id !== null"
              style="width: 100%"
              @change="editDirty = true"
            >
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
          </el-form-item>
          <el-form-item label="店铺标识">
            <el-input
              v-model="editForm.shop_code"
              :disabled="editForm.banner_id !== null"
              @input="editDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item label="首页海报坑位编码" required>
          <el-input
            v-model="editForm.slot_code"
            :disabled="editForm.banner_id !== null"
            placeholder="例如 HOME_HERO_01"
            data-testid="banner-slot-input"
            @input="editDirty = true"
          />
        </el-form-item>

        <el-form-item label="海报图片地址">
          <el-input
            v-model="editForm.banner_img_url"
            placeholder="输入海报图片地址"
            @input="editDirty = true"
          />
        </el-form-item>

        <el-form-item label="目标落地跳转链接" required>
          <el-input
            v-model="editForm.target_jump_url"
            placeholder="https://detail.tmall.com/item.htm?spu=SPU-2026AW-088"
            data-testid="banner-jump-url-input"
            @input="editDirty = true"
          />
        </el-form-item>

        <div class="two-col">
          <el-form-item label="预期落地款式货号">
            <el-input
              v-model="editForm.expected_spu_code"
              placeholder="例如 SPU-2026AW-088"
              @input="editDirty = true"
            />
          </el-form-item>
          <el-form-item label="预期落地主题词">
            <el-input
              v-model="editForm.expected_topic_keyword"
              placeholder="例如 冬季羊绒大衣"
              @input="editDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item label="当前在线状态">
          <el-switch
            v-model="editForm.is_online"
            active-text="在线参与每日巡检"
            inactive-text="已下线"
            @change="editDirty = true"
          />
        </el-form-item>
      </el-form>

      <template #footer>
        <div class="drawer-footer">
          <el-button :icon="Close" @click="editDrawerVisible = false">取消</el-button>
          <el-button
            type="primary"
            :icon="Check"
            :loading="editSubmitting"
            data-testid="submit-banner-btn"
            @click="handleSaveBanner"
          >
            保存海报坑位
          </el-button>
        </div>
      </template>
    </el-drawer>
  </div>
</template>

<style scoped>
.banner-patrol-panel {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.btn-group,
.slot-inline,
.checklist-row__title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.popover-filter-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.popover-filter-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

.chk017-hits-box {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.28);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.hits-title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-risk-high-ink);
}

.hit-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink);
}

.hit-spu {
  font-weight: 500;
}

.hit-snippet {
  color: var(--aj-risk-high-ink);
}

.hit-fix {
  color: var(--aj-ink-2);
}

.manual-checklist-card {
  padding: 16px 18px;
  border-radius: 12px;
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.checklist-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.checklist-title {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 600;
  color: var(--aj-sun-ink);
}

.checklist-desc {
  margin: 0;
  font-size: var(--aj-fs-label, 13px);
  color: var(--aj-ink-2);
}

.checklist-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.checklist-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-size: var(--aj-fs-label, 13px);
  cursor: pointer;
}

.checklist-row__info {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.reason-line {
  color: var(--aj-sun-ink);
  font-size: var(--aj-fs-caption, 12px);
}

.cell-stack {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.slot-code,
.expected-spu {
  font-size: var(--aj-fs-body, 14px);
  font-weight: 500;
  color: var(--aj-ink);
}

.result-cell {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.sub-line {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3);
}

.url-hover-trigger {
  cursor: pointer;
}

.url-preview {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 300px;
}

.url-popover {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.url-popover__label {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink-3);
}

.url-popover__val {
  font-size: var(--aj-fs-caption, 12px);
  color: var(--aj-ink);
  word-break: break-all;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
}
</style>
