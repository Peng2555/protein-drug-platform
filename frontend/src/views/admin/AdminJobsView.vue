<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  adminCancelJob,
  adminReclaimZombies,
  adminRequeueJob,
  adminRetryJob,
  fetchAdminJobs,
  fetchAdminOverview,
  fetchAdminZombies,
  type AdminJob,
} from '@/api/admin'

const loading = ref(false)
const rows = ref<AdminJob[]>([])
const total = ref(0)
const zombies = ref<AdminJob[]>([])
const engines = ref<Array<{ id: string; label: string }>>([])

const filters = reactive({
  status: '',
  engine: '',
  username: '',
  q: '',
  limit: 50,
  offset: 0,
})

const statusText: Record<string, string> = {
  queued: '排队',
  running: '运行中',
  done: '完成',
  failed: '失败',
  cancelled: '已取消',
}

async function load() {
  loading.value = true
  try {
    const params: Record<string, string | number | undefined> = {
      limit: filters.limit,
      offset: filters.offset,
    }
    if (filters.status) params.status = filters.status
    if (filters.engine) params.engine = filters.engine
    if (filters.username) params.username = filters.username
    if (filters.q) params.q = filters.q
    const data = await fetchAdminJobs(params)
    rows.value = data.items
    total.value = data.total
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '任务列表加载失败')
  } finally {
    loading.value = false
  }
}

async function loadMeta() {
  try {
    const [overview, zombieData] = await Promise.all([fetchAdminOverview(), fetchAdminZombies()])
    engines.value = overview.engines
    zombies.value = zombieData.items
  } catch {
    /* overview/zombie optional on first paint */
  }
}

async function act(row: AdminJob | Record<string, unknown>, kind: 'cancel' | 'retry' | 'requeue') {
  const job = row as AdminJob
  try {
    if (kind === 'cancel') {
      await ElMessageBox.confirm(`确认强制取消任务 ${job.name || job.id}？`, '取消任务', {
        type: 'warning',
      })
      await adminCancelJob(job.id)
    } else if (kind === 'retry') {
      await adminRetryJob(job.id)
    } else {
      await adminRequeueJob(job.id)
    }
    ElMessage.success('操作已完成')
    await Promise.all([load(), loadMeta()])
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error instanceof Error ? error.message : '操作失败')
  }
}

async function reclaim(action: 'fail' | 'requeue') {
  try {
    await ElMessageBox.confirm(
      action === 'fail'
        ? `将把 ${zombies.value.length} 个疑似僵尸任务标记为失败，是否继续？`
        : `将把 ${zombies.value.length} 个疑似僵尸任务重新入队，是否继续？`,
      '回收僵尸任务',
      { type: 'warning' },
    )
    const result = await adminReclaimZombies(action)
    ElMessage.success(`已处理 ${result.count} 个任务`)
    await Promise.all([load(), loadMeta()])
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error instanceof Error ? error.message : '回收失败')
  }
}

function onSearch() {
  filters.offset = 0
  void load()
}

onMounted(async () => {
  await Promise.all([load(), loadMeta()])
})
</script>

<template>
  <div class="admin-jobs">
    <div class="toolbar">
      <el-select v-model="filters.status" clearable placeholder="状态" style="width: 120px" @change="onSearch">
        <el-option v-for="(label, key) in statusText" :key="key" :label="label" :value="key" />
      </el-select>
      <el-select v-model="filters.engine" clearable placeholder="引擎" style="width: 180px" filterable @change="onSearch">
        <el-option v-for="eng in engines" :key="eng.id" :label="eng.label" :value="eng.id" />
      </el-select>
      <el-input v-model="filters.username" clearable placeholder="用户名" style="width: 140px" @keyup.enter="onSearch" />
      <el-input v-model="filters.q" clearable placeholder="任务名 / ID / 错误" style="width: 220px" @keyup.enter="onSearch" />
      <el-button type="primary" @click="onSearch">查询</el-button>
      <el-button @click="load">刷新</el-button>
      <el-button :disabled="!zombies.length" type="warning" plain @click="reclaim('fail')">
        回收僵尸（失败 {{ zombies.length }}）
      </el-button>
      <el-button :disabled="!zombies.length" plain @click="reclaim('requeue')">重新入队僵尸</el-button>
    </div>

    <el-table v-loading="loading" :data="rows" size="small" style="width: 100%">
      <el-table-column prop="name" label="任务" min-width="160">
        <template #default="{ row }">
          <div>{{ row.name || '—' }}</div>
          <div class="muted mono">{{ row.id.slice(0, 8) }}</div>
        </template>
      </el-table-column>
      <el-table-column prop="engine_label" label="引擎" min-width="130" />
      <el-table-column label="状态" width="90">
        <template #default="{ row }">{{ statusText[row.status] || row.status }}</template>
      </el-table-column>
      <el-table-column prop="owner_username" label="用户" width="110">
        <template #default="{ row }">{{ row.owner_username || '—' }}</template>
      </el-table-column>
      <el-table-column label="创建时间" min-width="160">
        <template #default="{ row }">{{ new Date(row.created_at).toLocaleString('zh-CN') }}</template>
      </el-table-column>
      <el-table-column label="错误" min-width="180">
        <template #default="{ row }">
          <span class="err">{{ row.error_message || '—' }}</span>
        </template>
      </el-table-column>
      <el-table-column label="操作" min-width="220" fixed="right">
        <template #default="{ row }">
          <el-button
            v-if="row.status === 'queued' || row.status === 'running'"
            text
            type="warning"
            @click="act(row, 'cancel')"
          >
            强杀
          </el-button>
          <el-button
            v-if="row.status === 'failed' || row.status === 'cancelled'"
            text
            type="primary"
            @click="act(row, 'retry')"
          >
            重试
          </el-button>
          <el-button
            v-if="row.status === 'queued' || row.status === 'failed' || row.status === 'cancelled'"
            text
            @click="act(row, 'requeue')"
          >
            重新入队
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <span class="muted">共 {{ total }} 条</span>
      <el-pagination
        layout="prev, pager, next"
        :total="total"
        :page-size="filters.limit"
        :current-page="Math.floor(filters.offset / filters.limit) + 1"
        @current-change="(page: number) => { filters.offset = (page - 1) * filters.limit; load() }"
      />
    </div>
  </div>
</template>

<style scoped lang="scss">
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
  margin-bottom: 0.85rem;
  align-items: center;
}

.pager {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 0.85rem;
}

.muted { color: var(--muted); font-size: 0.82rem; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.err {
  display: inline-block;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #b45309;
  font-size: 0.82rem;
}
</style>
