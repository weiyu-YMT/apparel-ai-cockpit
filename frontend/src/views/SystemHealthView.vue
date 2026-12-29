<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Box, Coin, Connection, Refresh } from '@element-plus/icons-vue'
import AjPageHeader from '@/components/AjPageHeader.vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useSystemStore } from '@/stores/systemStore'

const DEFAULT_EXPECTED_TABLES = 23

const systemStore = useSystemStore()

const postgres = computed(() => systemStore.health?.dependencies.postgres ?? null)
const redis = computed(() => systemStore.health?.dependencies.redis ?? null)
const minio = computed(() => systemStore.health?.dependencies.minio ?? null)

const isLeastPrivilegeUser = computed(() => postgres.value?.current_user === 'app_rw_user')

const expectedTableCount = computed<number>(
  () => postgres.value?.expected_table_count ?? DEFAULT_EXPECTED_TABLES,
)

const tableBaselineLabel = computed<string>(() => {
  const count = postgres.value?.table_count
  const expected = expectedTableCount.value
  if (typeof count !== 'number') {
    return `- / ${expected} 张`
  }
  return `${count} / ${expected} 张`
})

const isTableCountHealthy = computed<boolean>(
  () =>
    typeof postgres.value?.table_count === 'number' &&
    postgres.value.table_count >= expectedTableCount.value,
)

function formatLatency(value: number | null | undefined): string {
  if (typeof value !== 'number' || Number.isNaN(value)) {
    return '-'
  }
  return `${value.toFixed(1)} ms`
}

function formatCount(value: number | null | undefined): string {
  return typeof value === 'number' ? String(value) : '-'
}

onMounted(() => {
  void systemStore.checkHealth()
})
</script>

<template>
  <section class="aj-page health-page" data-testid="system-health-page">
    <AjPageHeader
      title="基础设施与依赖服务实时连通面板"
      subtitle="探测接口 GET /api/v1/healthz · 覆盖 PostgreSQL 16 (app_rw_user / pgvector)、Redis 7.2 与 MinIO 双桶物理隔离"
      page-id="HEALTH"
    >
      <template #meta>
        <StatusBadge
          :status="systemStore.overallStatus"
          :pulse="systemStore.overallStatus === 'down'"
        />
      </template>

      <template #actions>
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="systemStore.loading"
          @click="systemStore.checkHealth()"
        >
          立即刷新检测
        </el-button>
      </template>
    </AjPageHeader>

    <el-alert
      v-if="systemStore.error"
      type="error"
      show-icon
      :closable="false"
      title="后端健康检查请求失败"
      :description="systemStore.error"
    />

    <el-alert
      v-else-if="systemStore.health?.status === 'degraded'"
      type="warning"
      show-icon
      :closable="false"
      :title="`部分基础设施依赖异常（HTTP ${systemStore.httpStatus ?? 503} / code=${systemStore.bizCode ?? 50301}）`"
      :description="systemStore.message || '请检查下方对应依赖项的错误明细'"
    />

    <section class="aj-panel">
      <div class="meta-grid">
        <div class="meta-item">
          <span class="meta-item__label">服务标识</span>
          <span class="meta-item__value">{{ systemStore.health?.service ?? 'apparel-ai-cockpit-backend' }}</span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">环境 / 版本</span>
          <span class="meta-item__value">
            {{ systemStore.health ? `${systemStore.health.env} · v${systemStore.health.version}` : '-' }}
          </span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">HTTP / 业务码</span>
          <span class="meta-item__value aj-mono">
            {{ systemStore.httpStatus !== null ? `HTTP ${systemStore.httpStatus}` : '-' }}
            <template v-if="systemStore.bizCode !== null"> · code={{ systemStore.bizCode }}</template>
          </span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">链路追踪 Trace ID</span>
          <span class="meta-item__value aj-mono">{{ systemStore.traceId || '-' }}</span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">最近探测时间</span>
          <span class="meta-item__value aj-mono">{{ systemStore.lastCheckedAt || '-' }}</span>
        </div>
      </div>
    </section>

    <el-skeleton :loading="systemStore.loading && !systemStore.health" animated :rows="6">
      <div class="dep-grid">
        <!-- PostgreSQL 16 -->
        <article class="aj-panel dep-card">
          <div class="dep-card__header">
            <div class="dep-card__title">
              <el-icon class="dep-card__icon"><Coin /></el-icon>
              <span>PostgreSQL 16 (pgvector)</span>
            </div>
            <StatusBadge
              :status="postgres ? (postgres.ok ? 'healthy' : 'down') : 'unknown'"
              :label="postgres ? (postgres.ok ? '已连通' : '异常') : '未检测'"
            />
          </div>

          <dl class="metric-list">
            <div class="metric-row">
              <dt>连接延迟</dt>
              <dd class="aj-num">{{ formatLatency(postgres?.latency_ms) }}</dd>
            </div>
            <div class="metric-row">
              <dt>运行时账号</dt>
              <dd>
                <StatusBadge
                  v-if="postgres?.current_user"
                  :status="isLeastPrivilegeUser ? 'success' : 'danger'"
                  :label="postgres.current_user"
                />
                <span v-else>-</span>
              </dd>
            </div>
            <div class="metric-row">
              <dt>目标数据库</dt>
              <dd class="aj-mono">{{ postgres?.database || '-' }}</dd>
            </div>
            <div class="metric-row">
              <dt>业务数据表数</dt>
              <dd class="aj-num" data-testid="health-table-count">
                <StatusBadge
                  v-if="postgres && typeof postgres.table_count === 'number'"
                  :status="isTableCountHealthy ? 'success' : 'warning'"
                  :label="tableBaselineLabel"
                />
                <span v-else>{{ tableBaselineLabel }}</span>
              </dd>
            </div>
            <div class="metric-row">
              <dt>规则种子条数</dt>
              <dd class="aj-num">{{ formatCount(postgres?.rule_seed_count) }} / 60</dd>
            </div>
            <div class="metric-row">
              <dt>pgvector 扩展</dt>
              <dd>
                <StatusBadge
                  v-if="postgres"
                  :status="
                    postgres.pgvector_installed
                      ? 'success'
                      : postgres.pgvector_available
                        ? 'warning'
                        : 'muted'
                  "
                  :label="
                    postgres.pgvector_installed
                      ? '已安装 (vector)'
                      : postgres.pgvector_available
                        ? '镜像可用 / 未启用'
                        : '不可用'
                  "
                />
                <span v-else>-</span>
              </dd>
            </div>
          </dl>

          <el-alert
            v-if="postgres?.error"
            class="dep-error"
            type="error"
            :closable="false"
            :title="postgres.error"
          />
        </article>

        <!-- Redis 7.2 -->
        <article class="aj-panel dep-card">
          <div class="dep-card__header">
            <div class="dep-card__title">
              <el-icon class="dep-card__icon"><Connection /></el-icon>
              <span>Redis 7.2 (缓存与队列)</span>
            </div>
            <StatusBadge
              :status="redis ? (redis.ok ? 'healthy' : 'down') : 'unknown'"
              :label="redis ? (redis.ok ? 'PING 正常' : '异常') : '未检测'"
            />
          </div>

          <dl class="metric-list">
            <div class="metric-row">
              <dt>PING 延迟</dt>
              <dd class="aj-num">{{ formatLatency(redis?.latency_ms) }}</dd>
            </div>
            <div class="metric-row">
              <dt>探测逻辑库</dt>
              <dd class="aj-mono">{{ redis && redis.db_index !== null ? `DB ${redis.db_index}` : '-' }}</dd>
            </div>
            <div class="metric-row">
              <dt>键空间用途</dt>
              <dd>幂等锁 / 规则缓存 / Celery 队列</dd>
            </div>
          </dl>

          <el-alert
            v-if="redis?.error"
            class="dep-error"
            type="error"
            :closable="false"
            :title="redis.error"
          />
        </article>

        <!-- MinIO Dual-Bucket -->
        <article class="aj-panel dep-card">
          <div class="dep-card__header">
            <div class="dep-card__title">
              <el-icon class="dep-card__icon"><Box /></el-icon>
              <span>MinIO 双桶对象存储</span>
            </div>
            <StatusBadge
              :status="minio ? (minio.ok ? 'healthy' : 'down') : 'unknown'"
              :label="minio ? (minio.ok ? '双桶就绪' : '异常') : '未检测'"
            />
          </div>

          <dl class="metric-list">
            <div class="metric-row">
              <dt>探测延迟</dt>
              <dd class="aj-num">{{ formatLatency(minio?.latency_ms) }}</dd>
            </div>
            <div class="metric-row">
              <dt>存储端点</dt>
              <dd class="aj-mono truncate" :title="minio?.endpoint">{{ minio?.endpoint || '-' }}</dd>
            </div>
          </dl>

          <div class="bucket-box">
            <div class="bucket-item">
              <div class="bucket-item__head">
                <span class="aj-mono bucket-item__name">{{ minio?.raw_vault.bucket ?? 'raw-vault' }}</span>
                <StatusBadge
                  :status="minio?.raw_vault.exists ? 'success' : 'danger'"
                  :label="minio?.raw_vault.exists ? '只读原图桶就绪' : '缺失'"
                />
              </div>
              <div class="bucket-item__meta">
                <span>版本控制：{{ minio?.raw_vault.versioning_status ?? '-' }}</span>
                <span>
                  WORM 对象锁：<strong>{{ minio?.raw_vault.object_lock_enabled ? '已开启' : '未开启' }}</strong>
                </span>
              </div>
            </div>

            <div class="bucket-item">
              <div class="bucket-item__head">
                <span class="aj-mono bucket-item__name">{{ minio?.biz_assets.bucket ?? 'biz-assets' }}</span>
                <StatusBadge
                  :status="minio?.biz_assets.exists ? 'success' : 'danger'"
                  :label="minio?.biz_assets.exists ? '业务素材桶就绪' : '缺失'"
                />
              </div>
              <div class="bucket-item__meta">
                <span>用途：白底图成品、四渠道上架素材与导出报表</span>
              </div>
            </div>
          </div>

          <el-alert
            v-if="minio?.error"
            class="dep-error"
            type="error"
            :closable="false"
            :title="minio.error"
          />
        </article>
      </div>
    </el-skeleton>

    <footer class="compliance-footer">
      说明：本视图实时探测 PostgreSQL 16 (pgvector / app_rw_user 最小权限)、Redis 7.2 与 MinIO 双桶 (raw-vault WORM / biz-assets) 连通健康度；AI 仅做预检与提示，违规/价格/合规类判定权在平台与人工复核。
    </footer>
  </section>
</template>

<style scoped>
.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 14px;
}

.meta-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.meta-item__label {
  font-size: 12px;
  color: var(--aj-ink-3);
}

.meta-item__value {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink);
  word-break: break-all;
}

.dep-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--aj-gap);
}

@media (max-width: 1024px) {
  .dep-grid {
    grid-template-columns: 1fr;
  }
}

.dep-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.dep-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--aj-grid);
}

.dep-card__title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--aj-ink);
}

.dep-card__icon {
  color: var(--aj-cobalt);
  font-size: 16px;
}

.metric-list {
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.metric-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
}

.metric-row dt {
  color: var(--aj-ink-3);
  flex-shrink: 0;
}

.metric-row dd {
  margin: 0;
  color: var(--aj-ink);
  font-weight: 500;
  text-align: right;
}

.bucket-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.bucket-item {
  padding: 12px 14px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
}

.bucket-item__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.bucket-item__name {
  font-size: 13px;
  font-weight: 600;
  color: var(--aj-ink);
}

.bucket-item__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--aj-ink-2);
}

.dep-error {
  margin-top: 4px;
}

.truncate {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.compliance-footer {
  padding: 12px 16px;
  border-radius: var(--aj-r-md);
  background-color: var(--aj-surface-sunken);
  border: 1px solid var(--aj-line);
  font-size: 12px;
  color: var(--aj-ink-3);
  line-height: 1.6;
}
</style>
