<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { fetchAdminOverview, type AdminOverview } from '@/api/admin'

const overview = ref<AdminOverview | null>(null)
const loading = ref(false)
let timer: ReturnType<typeof setInterval> | undefined

async function load() {
  loading.value = true
  try {
    overview.value = await fetchAdminOverview()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '总览加载失败')
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
  timer = setInterval(() => void load(), 15_000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div v-loading="loading" class="admin-overview">
    <div v-if="overview?.warnings?.length" class="admin-overview__warnings">
      <el-alert
        v-for="(warn, idx) in overview.warnings"
        :key="idx"
        :title="warn"
        type="warning"
        show-icon
        :closable="false"
        style="margin-bottom: 0.5rem"
      />
    </div>

    <div class="metric-grid">
      <div class="metric">
        <span>服务状态</span>
        <strong>{{ overview?.status ?? '—' }}</strong>
      </div>
      <div class="metric">
        <span>运行中</span>
        <strong>{{ overview?.running_jobs ?? '—' }}</strong>
      </div>
      <div class="metric">
        <span>排队中</span>
        <strong>{{ overview?.queued_jobs ?? '—' }}</strong>
      </div>
      <div class="metric">
        <span>队列深度</span>
        <strong>{{ overview?.queue_depth ?? '—' }}</strong>
      </div>
      <div class="metric">
        <span>近 24h 失败</span>
        <strong>{{ overview?.failed_jobs_24h ?? '—' }}</strong>
      </div>
      <div class="metric">
        <span>在线 Worker</span>
        <strong>{{ overview?.workers?.online?.length ?? 0 }}</strong>
      </div>
    </div>

    <div class="panel-grid">
      <section class="panel">
        <h2>依赖与队列</h2>
        <p>数据库：{{ overview?.database }}</p>
        <p>Redis：{{ overview?.redis }}</p>
        <ul>
          <li v-for="(depth, name) in overview?.queues || {}" :key="name">
            {{ name }}：{{ depth }}
          </li>
        </ul>
        <p>配置 GPU Worker 数：{{ overview?.gpu_workers_configured }}</p>
      </section>

      <section class="panel">
        <h2>Celery Worker</h2>
        <p v-if="overview?.workers?.error" class="muted">{{ overview.workers.error }}</p>
        <ul v-else>
          <li v-for="name in overview?.workers?.online || []" :key="name">
            {{ name }}
            <span class="muted">（活跃 {{ overview?.workers?.active_counts?.[name] ?? 0 }}）</span>
          </li>
          <li v-if="!(overview?.workers?.online || []).length" class="muted">暂无在线 Worker</li>
        </ul>
      </section>

      <section class="panel">
        <h2>本机 GPU</h2>
        <el-table v-if="overview?.gpus?.length" :data="overview.gpus" size="small">
          <el-table-column prop="index" label="#" width="50" />
          <el-table-column prop="name" label="型号" min-width="140" />
          <el-table-column label="利用率" width="90">
            <template #default="{ row }">{{ row.utilization_gpu ?? '—' }}%</template>
          </el-table-column>
          <el-table-column label="显存" min-width="140">
            <template #default="{ row }">
              {{ row.memory_used_mb ?? '—' }} / {{ row.memory_total_mb ?? '—' }} MiB
            </template>
          </el-table-column>
        </el-table>
        <p v-else class="muted">未检测到 nvidia-smi 或无 GPU 数据</p>
      </section>

      <section class="panel">
        <h2>磁盘水位</h2>
        <el-table v-if="overview?.disks?.length" :data="overview.disks" size="small">
          <el-table-column prop="name" label="分区" width="80" />
          <el-table-column prop="path" label="路径" min-width="140" />
          <el-table-column label="已用" width="90">
            <template #default="{ row }">
              <el-tag
                size="small"
                :type="row.level === 'critical' ? 'danger' : row.level === 'warn' ? 'warning' : 'success'"
                effect="plain"
              >
                {{ row.used_percent }}%
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="剩余" width="100">
            <template #default="{ row }">{{ row.free_gb }} GB</template>
          </el-table-column>
        </el-table>
      </section>
    </div>
  </div>
</template>

<style scoped lang="scss">
.metric-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
  gap: 0.75rem;
  margin-bottom: 1rem;
}

.metric {
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 0.75rem 0.9rem;
  background: #fff;

  span {
    display: block;
    font-size: 0.75rem;
    color: var(--muted);
  }

  strong {
    display: block;
    margin-top: 0.25rem;
    font-size: 1.2rem;
    color: #111827;
    font-variant-numeric: tabular-nums;
  }
}

.panel-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: 0.9rem;
}

.panel {
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 0.9rem 1rem;
  background: #fff;

  h2 {
    margin: 0 0 0.6rem;
    font-size: 0.98rem;
  }

  p, li {
    margin: 0.25rem 0;
    font-size: 0.88rem;
  }

  ul {
    margin: 0.35rem 0 0;
    padding-left: 1.1rem;
  }
}

.muted { color: var(--muted); }
</style>
