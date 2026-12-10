<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { apiJson } from '@/api/client'
import { fetchAdminUserStats, type AdminUserStats } from '@/api/admin'

interface AdminUser {
  id: string
  username: string
  email: string | null
  is_admin: boolean
  account_status: string
  max_queued_jobs: number | null
  last_login_at: string | null
  created_at: string
}

const users = ref<AdminUser[]>([])
const stats = ref<AdminUserStats[]>([])
const globalCap = ref(0)
const loading = ref(false)

const statusText: Record<string, string> = {
  pending: '待审批',
  active: '已启用',
  disabled: '已禁用',
}

function statsFor(userId: string) {
  return stats.value.find((item) => item.id === userId)
}

async function load() {
  loading.value = true
  try {
    const [userRows, statsPayload] = await Promise.all([
      apiJson<AdminUser[]>('/api/auth/users'),
      fetchAdminUserStats(),
    ])
    users.value = userRows
    stats.value = statsPayload.items
    globalCap.value = statsPayload.global_queue_cap
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '用户加载失败')
  } finally {
    loading.value = false
  }
}

async function act(row: AdminUser | Record<string, unknown>, action: 'approve' | 'enable' | 'disable') {
  const user = row as AdminUser
  try {
    await apiJson(`/api/auth/users/${user.id}/${action}`, { method: 'POST' })
    ElMessage.success('已更新')
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '操作失败')
  }
}

async function toggleAdmin(row: AdminUser | Record<string, unknown>) {
  const user = row as AdminUser
  try {
    await apiJson(`/api/auth/users/${user.id}`, {
      method: 'PATCH',
      data: { is_admin: !user.is_admin },
    })
    await load()
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '操作失败')
  }
}

async function resetPassword(row: AdminUser | Record<string, unknown>) {
  const user = row as AdminUser
  try {
    const { value } = await ElMessageBox.prompt(`为 ${user.username} 设置新密码`, '重置密码', {
      inputType: 'password',
      inputPlaceholder: '至少 6 位',
      confirmButtonText: '保存',
    })
    if (!value || value.length < 6) {
      ElMessage.warning('新密码至少 6 位')
      return
    }
    await apiJson(`/api/auth/users/${user.id}/password`, {
      method: 'POST',
      data: { new_password: value },
    })
    ElMessage.success('密码已重置，该用户需要重新登录')
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error instanceof Error ? error.message : '重置失败')
  }
}

async function editQuota(row: AdminUser | Record<string, unknown>) {
  const user = row as AdminUser
  try {
    const { value } = await ElMessageBox.prompt(
      `为 ${user.username} 设置排队上限（留空=跟随全局 ${globalCap.value}；0=不限制）`,
      '用户配额',
      {
        inputValue: user.max_queued_jobs == null ? '' : String(user.max_queued_jobs),
        inputPlaceholder: '空 / 0 / 正整数',
        confirmButtonText: '保存',
      },
    )
    const trimmed = (value ?? '').trim()
    let maxQueued: number | null
    if (!trimmed) maxQueued = null
    else {
      const n = Number(trimmed)
      if (!Number.isInteger(n) || n < 0) {
        ElMessage.warning('请输入非负整数，或留空跟随全局')
        return
      }
      maxQueued = n
    }
    await apiJson(`/api/auth/users/${user.id}/quota`, {
      method: 'PATCH',
      data: { max_queued_jobs: maxQueued },
    })
    ElMessage.success('配额已更新')
    await load()
  } catch (error) {
    if (error === 'cancel' || error === 'close') return
    ElMessage.error(error instanceof Error ? error.message : '配额更新失败')
  }
}

onMounted(load)
</script>

<template>
  <div class="admin-users">
    <div class="section-head">
      <div>
        <h2>用户与配额</h2>
        <p>
          审批新注册、启停账号、设置管理员与排队配额。全局默认上限：
          {{ globalCap > 0 ? globalCap : '不限制' }}。
        </p>
      </div>
      <el-button @click="load">刷新</el-button>
    </div>
    <el-table v-loading="loading" :data="users" size="small">
      <el-table-column prop="username" label="用户名" min-width="120" />
      <el-table-column prop="email" label="邮箱" min-width="150">
        <template #default="{ row }">{{ row.email || '—' }}</template>
      </el-table-column>
      <el-table-column label="状态" width="90">
        <template #default="{ row }">{{ statusText[row.account_status] || row.account_status }}</template>
      </el-table-column>
      <el-table-column label="管理员" width="80">
        <template #default="{ row }">{{ row.is_admin ? '是' : '否' }}</template>
      </el-table-column>
      <el-table-column label="配额" width="100">
        <template #default="{ row }">
          {{ row.max_queued_jobs == null ? `全局(${globalCap || '∞'})` : row.max_queued_jobs === 0 ? '不限' : row.max_queued_jobs }}
        </template>
      </el-table-column>
      <el-table-column label="任务统计" min-width="160">
        <template #default="{ row }">
          <template v-if="statsFor(row.id)">
            总 {{ statsFor(row.id)!.job_total }} · 跑 {{ statsFor(row.id)!.job_running }} ·
            排 {{ statsFor(row.id)!.job_queued }} · 败 {{ statsFor(row.id)!.job_failed }}
          </template>
          <template v-else>—</template>
        </template>
      </el-table-column>
      <el-table-column label="最近登录" min-width="150">
        <template #default="{ row }">
          {{ row.last_login_at ? new Date(row.last_login_at).toLocaleString('zh-CN') : '—' }}
        </template>
      </el-table-column>
      <el-table-column label="注册时间" min-width="150">
        <template #default="{ row }">{{ new Date(row.created_at).toLocaleString('zh-CN') }}</template>
      </el-table-column>
      <el-table-column label="操作" min-width="320">
        <template #default="{ row }">
          <el-button v-if="row.account_status === 'pending'" text type="primary" @click="act(row, 'approve')">审批通过</el-button>
          <el-button v-if="row.account_status === 'disabled'" text type="primary" @click="act(row, 'enable')">启用</el-button>
          <el-button v-if="row.account_status !== 'disabled'" text type="warning" @click="act(row, 'disable')">禁用</el-button>
          <el-button text @click="toggleAdmin(row)">{{ row.is_admin ? '取消管理员' : '设为管理员' }}</el-button>
          <el-button text @click="editQuota(row)">配额</el-button>
          <el-button text @click="resetPassword(row)">重置密码</el-button>
        </template>
      </el-table-column>
    </el-table>
  </div>
</template>

<style scoped lang="scss">
h2 { margin: 0 0 0.25rem; font-size: 1.05rem; }
p { margin: 0; color: var(--muted); font-size: 0.88rem; }
.section-head { display: flex; justify-content: space-between; align-items: flex-start; margin-bottom: 1rem; }
</style>
