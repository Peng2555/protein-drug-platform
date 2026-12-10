<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { fetchAdminAuditLogs, type AdminAuditLog } from '@/api/admin'

const loading = ref(false)
const rows = ref<AdminAuditLog[]>([])
const total = ref(0)
const action = ref('')
const actor = ref('')
const limit = 50
const offset = ref(0)

async function load() {
  loading.value = true
  try {
    const data = await fetchAdminAuditLogs({
      action: action.value || undefined,
      actor: actor.value || undefined,
      limit,
      offset: offset.value,
    })
    rows.value = data.items
    total.value = data.total
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '审计日志加载失败')
  } finally {
    loading.value = false
  }
}

function onSearch() {
  offset.value = 0
  void load()
}

function detailText(row: AdminAuditLog | Record<string, unknown>) {
  const item = row as AdminAuditLog
  if (!item.detail_json) return '—'
  try {
    return JSON.stringify(item.detail_json)
  } catch {
    return String(item.detail_json)
  }
}

onMounted(load)
</script>

<template>
  <div class="admin-audit">
    <div class="toolbar">
      <el-input v-model="action" clearable placeholder="动作，如 job.cancel" style="width: 200px" @keyup.enter="onSearch" />
      <el-input v-model="actor" clearable placeholder="操作者用户名" style="width: 160px" @keyup.enter="onSearch" />
      <el-button type="primary" @click="onSearch">查询</el-button>
      <el-button @click="load">刷新</el-button>
    </div>

    <el-table v-loading="loading" :data="rows" size="small">
      <el-table-column label="时间" min-width="160">
        <template #default="{ row }">{{ new Date(row.created_at).toLocaleString('zh-CN') }}</template>
      </el-table-column>
      <el-table-column prop="actor_username" label="操作者" width="120" />
      <el-table-column prop="action" label="动作" min-width="140" />
      <el-table-column label="对象" min-width="160">
        <template #default="{ row }">
          {{ row.target_type || '—' }}
          <span v-if="row.target_id" class="mono"> {{ row.target_id.slice(0, 8) }}</span>
        </template>
      </el-table-column>
      <el-table-column prop="ip_address" label="IP" width="120">
        <template #default="{ row }">{{ row.ip_address || '—' }}</template>
      </el-table-column>
      <el-table-column label="详情" min-width="220">
        <template #default="{ row }">
          <span class="detail">{{ detailText(row) }}</span>
        </template>
      </el-table-column>
    </el-table>

    <div class="pager">
      <span class="muted">共 {{ total }} 条</span>
      <el-pagination
        layout="prev, pager, next"
        :total="total"
        :page-size="limit"
        :current-page="Math.floor(offset / limit) + 1"
        @current-change="(page: number) => { offset = (page - 1) * limit; load() }"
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
}
.pager {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 0.85rem;
}
.muted { color: var(--muted); font-size: 0.82rem; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.8rem; color: var(--muted); }
.detail {
  display: inline-block;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.8rem;
  color: #4b5563;
}
</style>
