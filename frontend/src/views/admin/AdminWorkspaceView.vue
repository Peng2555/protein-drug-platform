<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

const tabs = [
  { name: 'admin-overview', label: '系统总览', path: '/admin/overview' },
  { name: 'admin-jobs', label: '全局任务', path: '/admin/jobs' },
  { name: 'admin-users', label: '用户与配额', path: '/admin/users' },
  { name: 'admin-audit', label: '审计日志', path: '/admin/audit' },
] as const

const active = computed(() => String(route.name || 'admin-overview'))

function go(path: string) {
  void router.push(path)
}
</script>

<template>
  <div class="admin-workspace page-card">
    <div class="admin-workspace__head">
      <div>
        <h1>平台管理中心</h1>
        <p>监控队列与资源、治理全平台计算任务、管理用户配额，并查看审计记录。</p>
      </div>
    </div>
    <div class="admin-workspace__tabs">
      <button
        v-for="tab in tabs"
        :key="tab.name"
        type="button"
        class="admin-tab"
        :class="{ 'admin-tab--active': active === tab.name }"
        @click="go(tab.path)"
      >
        {{ tab.label }}
      </button>
    </div>
    <div class="admin-workspace__body">
      <RouterView />
    </div>
  </div>
</template>

<style scoped lang="scss">
.admin-workspace {
  padding: 1.2rem 1.35rem 1.5rem;
}

.admin-workspace__head {
  margin-bottom: 1rem;

  h1 {
    margin: 0;
    font-size: 1.35rem;
    font-weight: 800;
    letter-spacing: -0.02em;
    color: #111827;
  }

  p {
    margin: 0.35rem 0 0;
    color: var(--muted);
    font-size: 0.92rem;
  }
}

.admin-workspace__tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  padding-bottom: 0.85rem;
  border-bottom: 1px solid #e5e7eb;
  margin-bottom: 1rem;
}

.admin-tab {
  border: 1px solid transparent;
  background: transparent;
  color: #4b5563;
  border-radius: 999px;
  padding: 0.35rem 0.85rem;
  font-size: 0.88rem;
  cursor: pointer;

  &:hover {
    background: #f3f4f6;
  }

  &--active {
    background: #ecfdf8;
    border-color: rgba(0, 172, 161, 0.35);
    color: #0f766e;
    font-weight: 600;
  }
}
</style>
