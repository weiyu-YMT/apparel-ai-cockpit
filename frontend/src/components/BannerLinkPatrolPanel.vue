<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Check, Close, Edit, Plus, Refresh, WarningFilled } from '@element-plus/icons-vue'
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

const bannerColumns: SmartBizTableColumn[] = [
  { prop: 'channel_code', label: '渠道与坑位', width: 175, fixed: 'left', slotName: 'slotCol' },
  { prop: 'target_jump_url', label: '落地跳转链接', minWidth: 230, slotName: 'jumpUrlCol' },
  { prop: 'expected_spu_code', label: '预期落地款号 / 主题词', width: 185, slotName: 'expectedCol' },
  { prop: 'last_http_status', label: 'HTTP 状态码', width: 118, align: 'center', slotName: 'httpCol' },
  { prop: 'patrol_result', label: '巡检结论 (CHK-017)', width: 195, align: 'center', slotName: 'resultCol' },
  { prop: 'is_online', label: '在线状态', width: 96, align: 'center', slotName: 'onlineCol' },
  { prop: 'actions', label: '操作', width: 90, fixed: 'right', slotName: 'rowActions' },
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
      reason: '平台反爬拦截或抓取超时，已自动降级为人工打卡核查',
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
    return '可达且匹配 (OK)'
  }
  if (res === 'DEAD_LINK') {
    return '死链/不可达 (DEAD_LINK)'
  }
  return '落地货号错配 (TARGET_MISMATCH)'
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
      ElMessage.warning('部分渠道触及平台反爬/抓取超时，已自动生成《视觉装修岗每日巡店打卡单》')
    } else if (chk017Hits.value.length > 0) {
      ElMessage.warning(`首页海报死链巡检发现 ${chk017Hits.value.length} 项异常并派发 CHK-017 工单`)
    } else {
      ElMessage.success(`首页海报巡检通过：扫描 ${res.scanned_cnt} 个在线坑位均可达且落地页匹配`)
    }
    if (!res.banner_patrol_results || res.banner_patrol_results.length === 0) {
      await fetchBanners()
    }
  } catch (err: unknown) {
    ElMessage.error(err instanceof Error ? err.message : '首页海报死链巡检执行失败')
  } finally {
    patrolling.value = false
  }
}

// =========================================================================
// 登记 / 编辑首页海报坑位抽屉
// =========================================================================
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
    editError.value = '请填写坑位编码与目标落地跳转链接'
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
    <div class="aj-section-head">
      <div>
        <h3 class="aj-section-title">四渠道首页海报死链与落地页货号匹配巡检 (CHK-017)</h3>
        <span class="aj-section-sub">每日 09:05 自动巡检在线坑位，触及反爬自动切换人工打卡清单</span>
      </div>
      <div class="btn-group">
        <el-button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          size="small"
          plain
          :icon="Plus"
          data-testid="open-banner-create-btn"
          @click="openBannerDrawer()"
        >
          登记首页海报坑位
        </el-button>
        <el-button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          size="small"
          type="primary"
          :icon="WarningFilled"
          :loading="patrolling"
          data-testid="run-banner-patrol-btn"
          @click="handleRunBannerPatrol"
        >
          执行首页海报死链巡检 (CHK-017)
        </el-button>
      </div>
    </div>

    <div class="toolbar-row">
      <div class="filter-group">
        <el-select
          v-model="filters.channel_code"
          clearable
          size="small"
          placeholder="全部四渠道"
          style="width: 145px"
          @change="handleSearch"
        >
          <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
        </el-select>

        <el-select
          v-model="filters.patrol_result"
          clearable
          size="small"
          placeholder="全部巡检状态"
          style="width: 175px"
          @change="handleSearch"
        >
          <el-option label="可达且匹配 (OK)" value="OK" />
          <el-option label="死链/不可达 (DEAD_LINK)" value="DEAD_LINK" />
          <el-option label="落地货号错配 (TARGET_MISMATCH)" value="TARGET_MISMATCH" />
        </el-select>

        <el-checkbox v-model="filters.online_only" size="small" @change="handleSearch">
          仅看在线海报 (is_online)
        </el-checkbox>

        <el-switch
          v-model="filters.probe_live_urls"
          size="small"
          active-text="实网探测"
          inactive-text="快速校验"
          data-testid="banner-probe-live-switch"
        />

        <el-button size="small" plain :icon="Refresh" :loading="loadingList" @click="fetchBanners">
          刷新
        </el-button>
      </div>
    </div>

    <el-alert v-if="listError" :title="listError" type="error" show-icon />

    <!-- CHK-017 死链/错配告警工单汇总卡片 -->
    <div v-if="chk017Hits.length > 0" class="chk017-hits-box" data-testid="banner-chk017-hits">
      <div class="hits-title">
        <strong>本次巡检捕获 {{ chk017Hits.length }} 项首页海报死链 / 落地页错配异常 (CHK-017)</strong>
      </div>
      <div
        v-for="(hit, idx) in chk017Hits"
        :key="`${hit.ticket_no ?? idx}`"
        class="hit-line"
      >
        <StatusBadge
          status="warning"
          :label="`${hit.rule_code} · ${hit.ticket_no || '已记录'}`"
          data-testid="chk017-ticket-badge"
        />
        <AjChannelChip v-if="hit.channel_code" :channel="hit.channel_code" size="sm" />
        <strong class="aj-num">{{ hit.spu_code || '首页坑位' }}</strong>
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
        <strong>《视觉装修岗每日巡店打卡单》（反爬/超时自动降级兜底 · REQ-026）</strong>
        <StatusBadge
          status="warning"
          :label="`共 ${manualChecklist.length} 个坑位需人工核验打卡`"
        />
      </div>
      <p class="checklist-desc">
        因电商平台风控反爬 (403/429/CAPTCHA) 或公网探测超时，系统已安全降级不误报；请视觉装修岗逐项点击跳转核对落地款号后打钩留痕：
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
              <strong class="aj-num">{{ item.slot_code }}</strong>
              <span v-if="item.expected_spu_code" class="aj-num sub-line">
                (预期款号: {{ item.expected_spu_code }})
              </span>
            </div>
            <div class="aj-mono sub-line">{{ item.target_jump_url }}</div>
            <div class="reason-line">降级原因：{{ item.reason }}</div>
          </div>
        </label>
      </div>
    </section>

    <!-- 四渠道首页海报台账表 (0 成本字段) -->
    <SmartBizTable
      :data="bannerTableRows"
      :columns="bannerColumns"
      :loading="loadingList"
      density="compact"
      row-key="id"
      data-testid="banner-patrol-table"
    >
      <template #slotCol="{ row }">
        <div class="cell-stack">
          <div class="slot-inline">
            <AjChannelChip :channel="asBannerRow(row).channel_code" size="sm" />
            <strong class="aj-num">{{ asBannerRow(row).slot_code }}</strong>
          </div>
          <span class="sub-line aj-num">{{ asBannerRow(row).shop_code }}</span>
        </div>
      </template>

      <template #jumpUrlCol="{ row }">
        <span class="aj-mono url-text">{{ asBannerRow(row).target_jump_url }}</span>
      </template>

      <template #expectedCol="{ row }">
        <div class="cell-stack">
          <strong class="aj-num">{{ asBannerRow(row).expected_spu_code || '专题活动页' }}</strong>
          <span v-if="asBannerRow(row).expected_topic_keyword" class="sub-line">
            关键词：{{ asBannerRow(row).expected_topic_keyword }}
          </span>
        </div>
      </template>

      <template #httpCol="{ row }">
        <StatusBadge
          :status="httpBadgeStatus(asBannerRow(row).last_http_status)"
          :label="`HTTP ${asBannerRow(row).last_http_status || 'TIMEOUT'}`"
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
            label="降级人工打卡"
          />
        </div>
      </template>

      <template #onlineCol="{ row }">
        <StatusBadge
          :status="asBannerRow(row).is_online ? 'success' : 'muted'"
          :label="asBannerRow(row).is_online ? '在线' : '已下线'"
        />
      </template>

      <template #rowActions="{ row }">
        <el-button
          v-perm="['visual:banner:patrol', 'ops:patrol:scan']"
          link
          type="primary"
          size="small"
          :icon="Edit"
          :data-testid="`edit-banner-btn-${asBannerRow(row).id}`"
          @click="openBannerDrawer(asBannerRow(row))"
        >
          维护
        </el-button>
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

    <!-- 登记/维护首页海报坑位抽屉 -->
    <el-drawer
      v-model="editDrawerVisible"
      :title="editForm.banner_id ? `维护首页海报坑位 #${editForm.banner_id}` : '登记首页海报坑位 (REQ-026)'"
      size="500px"
      data-testid="banner-edit-drawer"
    >
      <el-alert v-if="editError" :title="editError" type="error" show-icon style="margin-bottom: 10px" />

      <el-form label-position="top" size="small">
        <div class="two-col">
          <el-form-item label="渠道" required>
            <el-select
              v-model="editForm.channel_code"
              :disabled="editForm.banner_id !== null"
              style="width: 100%"
              @change="editDirty = true"
            >
              <el-option v-for="ch in CHANNELS" :key="ch.code" :label="ch.label" :value="ch.code" />
            </el-select>
          </el-form-item>
          <el-form-item label="店铺编码">
            <el-input
              v-model="editForm.shop_code"
              :disabled="editForm.banner_id !== null"
              @input="editDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item label="首页海报坑位编码 (slot_code)" required>
          <el-input
            v-model="editForm.slot_code"
            :disabled="editForm.banner_id !== null"
            placeholder="如 HOME_HERO_01"
            data-testid="banner-slot-input"
            @input="editDirty = true"
          />
        </el-form-item>

        <el-form-item label="海报图片 URL">
          <el-input
            v-model="editForm.banner_img_url"
            placeholder="https://oss.local/biz-assets/banner-01.jpg"
            @input="editDirty = true"
          />
        </el-form-item>

        <el-form-item label="目标跳转落地链接 (target_jump_url)" required>
          <el-input
            v-model="editForm.target_jump_url"
            placeholder="https://detail.tmall.com/item.htm?spu=SPU-2026AW-088"
            data-testid="banner-jump-url-input"
            @input="editDirty = true"
          />
        </el-form-item>

        <div class="two-col">
          <el-form-item label="预期落地标准货号 SPU">
            <el-input
              v-model="editForm.expected_spu_code"
              placeholder="如 SPU-2026AW-088"
              @input="editDirty = true"
            />
          </el-form-item>
          <el-form-item label="预期落地主题关键词">
            <el-input
              v-model="editForm.expected_topic_keyword"
              placeholder="如 冬季羊绒大衣"
              @input="editDirty = true"
            />
          </el-form-item>
        </div>

        <el-form-item label="当前在线状态">
          <el-switch
            v-model="editForm.is_online"
            active-text="在线参与每日 09:05 巡检"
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
  gap: 14px;
}

.toolbar-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.filter-group,
.btn-group,
.slot-inline,
.checklist-row__title {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.chk017-hits-box {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-risk-high-tint);
  border: 1px solid rgba(229, 72, 77, 0.28);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.hits-title {
  font-size: 13px;
  color: var(--aj-risk-high-ink);
}

.hit-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12.5px;
  color: var(--aj-ink);
}

.hit-snippet {
  color: var(--aj-risk-high-ink);
}

.hit-fix {
  color: var(--aj-ink-2);
}

.manual-checklist-card {
  padding: 14px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-sun-tint);
  border: 1px solid rgba(255, 184, 0, 0.4);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.checklist-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 13px;
  color: var(--aj-sun-ink);
}

.checklist-desc {
  margin: 0;
  font-size: 12.5px;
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
  padding: 10px 12px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface);
  border: 1px solid var(--aj-line);
  font-size: 12.5px;
  cursor: pointer;
}

.checklist-row__info {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.reason-line {
  color: var(--aj-sun-ink);
  font-size: 12px;
}

.cell-stack,
.result-cell {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.result-cell {
  align-items: center;
}

.sub-line {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.url-text {
  font-size: 12px;
  color: var(--aj-ink-2);
  word-break: break-all;
}

.two-col {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.pager-bar {
  display: flex;
  justify-content: flex-end;
}

.drawer-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}
</style>
