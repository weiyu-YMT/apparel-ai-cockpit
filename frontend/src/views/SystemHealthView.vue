<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { Box, Coin, Connection, Refresh } from '@element-plus/icons-vue'
import StatusBadge from '@/components/StatusBadge.vue'
import { useSystemStore } from '@/stores/systemStore'

const systemStore = useSystemStore()

const postgres = computed(() => systemStore.health?.dependencies.postgres ?? null)
const redis = computed(() => systemStore.health?.dependencies.redis ?? null)
const minio = computed(() => systemStore.health?.dependencies.minio ?? null)

const isLeastPrivilegeUser = computed(() => postgres.value?.current_user === 'app_rw_user')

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
  <section class="health-page">
    <div class="health-hero">
      <div class="health-hero__left">
        <div class="health-hero__title-row">
          <h1 class="health-hero__title">基础设施与依赖服务实时连通面板</h1>
          <StatusBadge
            :status="systemStore.overallStatus"
            :pulse="systemStore.overallStatus !== 'healthy'"
          />
        </div>
        <p class="health-hero__subtitle">
          探测接口 <code>GET /api/v1/healthz</code> · 覆盖 PostgreSQL 16 (app_rw_user)、Redis 7.2 与 MinIO 双桶物理隔离
        </p>
      </div>

      <div class="health-hero__actions">
        <el-button
          type="primary"
          :icon="Refresh"
          :loading="systemStore.loading"
          @click="systemStore.checkHealth()"
        >
          立即刷新检测
        </el-button>
      </div>
    </div>

    <el-alert
      v-if="systemStore.error"
      class="health-alert"
      type="error"
      show-icon
      :closable="false"
      title="后端健康检查请求失败"
      :description="systemStore.error"
    />

    <el-alert
      v-else-if="systemStore.health?.status === 'degraded'"
      class="health-alert"
      type="warning"
      show-icon
      :closable="false"
      :title="`部分基础设施依赖异常（HTTP ${systemStore.httpStatus ?? 503} / code=${systemStore.bizCode ?? 50301}）`"
      :description="systemStore.message || '请检查下方对应依赖项的错误明细'"
    />

    <el-card shadow="never" class="meta-card">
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
          <span class="meta-item__value mono">
            {{ systemStore.httpStatus !== null ? `HTTP ${systemStore.httpStatus}` : '-' }}
            <template v-if="systemStore.bizCode !== null"> · code={{ systemStore.bizCode }}</template>
          </span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">链路追踪 Trace ID</span>
          <span class="meta-item__value mono">{{ systemStore.traceId || '-' }}</span>
        </div>
        <div class="meta-item">
          <span class="meta-item__label">最近探测时间</span>
          <span class="meta-item__value mono">{{ systemStore.lastCheckedAt || '-' }}</span>
        </div>
      </div>
    </el-card>

    <el-skeleton :loading="systemStore.loading && !systemStore.health" animated :rows="6">
      <el-row :gutter="16" class="dep-row">
        <!-- PostgreSQL 16 -->
        <el-col :xs="24" :md="8">
          <el-card shadow="never" class="dep-card">
            <template #header>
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
            </template>

            <dl class="metric-list">
              <div class="metric-row">
                <dt>连接延迟</dt>
                <dd class="mono">{{ formatLatency(postgres?.latency_ms) }}</dd>
              </div>
              <div class="metric-row">
                <dt>运行时账号</dt>
                <dd class="mono">
                  <el-tag
                    v-if="postgres?.current_user"
                    size="small"
                    :type="isLeastPrivilegeUser ? 'success' : 'danger'"
                    effect="light"
                  >
                    {{ postgres.current_user }}
                  </el-tag>
                  <span v-else>-</span>
                </dd>
              </div>
              <div class="metric-row">
                <dt>目标数据库</dt>
                <dd class="mono">{{ postgres?.database || '-' }}</dd>
              </div>
              <div class="metric-row">
                <dt>业务数据表数</dt>
                <dd class="mono">{{ formatCount(postgres?.table_count) }} / 22</dd>
              </div>
              <div class="metric-row">
                <dt>规则种子条数</dt>
                <dd class="mono">{{ formatCount(postgres?.rule_seed_count) }} / 60</dd>
              </div>
              <div class="metric-row">
                <dt>pgvector 扩展</dt>
                <dd>
                  <el-tag
                    v-if="postgres"
                    size="small"
                    :type="postgres.pgvector_installed ? 'success' : postgres.pgvector_available ? 'warning' : 'info'"
                    effect="plain"
                  >
                    {{
                      postgres.pgvector_installed
                        ? '已安装 (vector)'
                        : postgres.pgvector_available
                          ? '镜像可用 / 未启用'
                          : '不可用'
                    }}
                  </el-tag>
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
          </el-card>
        </el-col>

        <!-- Redis 7.2 -->
        <el-col :xs="24" :md="8">
          <el-card shadow="never" class="dep-card">
            <template #header>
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
            </template>

            <dl class="metric-list">
              <div class="metric-row">
                <dt>PING 延迟</dt>
                <dd class="mono">{{ formatLatency(redis?.latency_ms) }}</dd>
              </div>
              <div class="metric-row">
                <dt>探测逻辑库</dt>
                <dd class="mono">{{ redis && redis.db_index !== null ? `DB ${redis.db_index}` : '-' }}</dd>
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
          </el-card>
        </el-col>

        <!-- MinIO Dual-Bucket -->
        <el-col :xs="24" :md="8">
          <el-card shadow="never" class="dep-card">
            <template #header>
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
            </template>

            <dl class="metric-list">
              <div class="metric-row">
                <dt>探测延迟</dt>
                <dd class="mono">{{ formatLatency(minio?.latency_ms) }}</dd>
              </div>
              <div class="metric-row">
                <dt>存储端点</dt>
                <dd class="mono truncate" :title="minio?.endpoint">{{ minio?.endpoint || '-' }}</dd>
              </div>
            </dl>

            <div class="bucket-box">
              <div class="bucket-item">
                <div class="bucket-item__head">
                  <span class="mono bucket-item__name">{{ minio?.raw_vault.bucket ?? 'raw-vault' }}</span>
                  <el-tag
                    size="small"
                    :type="minio?.raw_vault.exists ? 'success' : 'danger'"
                    effect="light"
                  >
                    {{ minio?.raw_vault.exists ? '只读原图桶就绪' : '缺失' }}
                  </el-tag>
                </div>
                <div class="bucket-item__meta">
                  <span>版本控制：{{ minio?.raw_vault.versioning_status ?? '-' }}</span>
                  <span>
                    WORM 对象锁：
                    <strong>{{ minio?.raw_vault.object_lock_enabled ? '已开启' : '未开启' }}</strong>
                  </span>
                </div>
              </div>

              <div class="bucket-item">
                <div class="bucket-item__head">
                  <span class="mono bucket-item__name">{{ minio?.biz_assets.bucket ?? 'biz-assets' }}</span>
                  <el-tag
                    size="small"
                    :type="minio?.biz_assets.exists ? 'success' : 'danger'"
                    effect="light"
                  >
                    {{ minio?.biz_assets.exists ? '业务素材桶就绪' : '缺失' }}
                  </el-tag>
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
          </el-card>
        </el-col>
      </el-row>
    </el-skeleton>

    <footer class="compliance-footer">
      说明：当前页面为 DEV-001 工程脚手架与基础设施连通验证视图；AI 仅做预检与提示，违规/价格/合规类判定权在平台与人工复核。三层工作台导航壳、动态权限路由与 40901 冲突恢复将于 DEV-005 接入。
    </footer>
  </section>
</template>

<style scoped>
.health-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.health-hero {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
}

.health-hero__title-row {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.health-hero__title {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #0f172a;
}

.health-hero__subtitle {
  margin: 6px 0 0;
  font-size: 13px;
  color: #64748b;
}

.health-hero__subtitle code {
  padding: 2px 6px;
  border-radius: 4px;
  background-color: #e2e8f0;
  color: #0f172a;
  font-size: 12px;
}

.health-alert {
  border-radius: 8px;
}

.meta-card {
  border-radius: 10px;
  border-color: #e2e8f0;
}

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
  color: #64748b;
}

.meta-item__value {
  font-size: 13px;
  font-weight: 600;
  color: #0f172a;
  word-break: break-all;
}

.dep-row {
  row-gap: 16px;
}

.dep-card {
  height: 100%;
  border-radius: 10px;
  border-color: #e2e8f0;
}

.dep-card__header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.dep-card__title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 14px;
  font-weight: 700;
  color: #0f172a;
}

.dep-card__icon {
  color: #2563eb;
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
  color: #64748b;
  flex-shrink: 0;
}

.metric-row dd {
  margin: 0;
  color: #0f172a;
  font-weight: 500;
  text-align: right;
}

.bucket-box {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.bucket-item {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: #f8fafc;
  border: 1px solid #e2e8f0;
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
  font-weight: 700;
  color: #0f172a;
}

.bucket-item__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: #475569;
}

.dep-error {
  margin-top: 12px;
}

.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.truncate {
  max-width: 190px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.compliance-footer {
  margin-top: 4px;
  padding: 12px 16px;
  border-radius: 8px;
  background-color: #f1f5f9;
  border: 1px solid #e2e8f0;
  font-size: 12px;
  color: #475569;
  line-height: 1.6;
}
</style>
