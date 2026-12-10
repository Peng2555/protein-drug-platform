import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { moduleDefinitionFromSegment } from '@/config/moduleRegistry'

function moduleChildren(
  base: string,
  views: {
    workspace: () => Promise<unknown>
    new: () => Promise<unknown>
    tasks: () => Promise<unknown>
    task: () => Promise<unknown>
  },
  extraChildren: RouteRecordRaw[] = [],
): RouteRecordRaw {
  const labels = moduleDefinitionFromSegment(base)?.routeTitles
  if (!labels) throw new Error(`Unknown module route segment: ${base}`)
  return {
    path: base,
    component: views.workspace,
    meta: { title: labels.module },
    children: [
      { path: '', name: base, redirect: { name: `${base}-new` } },
      {
        path: 'new',
        name: `${base}-new`,
        component: views.new,
        meta: { title: labels.new },
      },
      {
        path: 'tasks',
        name: `${base}-tasks`,
        component: views.tasks,
        meta: { title: labels.tasks },
      },
      {
        path: 'task/:id',
        name: `${base}-task`,
        component: views.task,
        meta: { title: labels.task },
      },
      {
        path: 'jobs/:id',
        name: `${base}-job`,
        redirect: (to) => ({ name: `${base}-task`, params: { id: to.params.id } }),
      },
      ...extraChildren,
    ],
  }
}

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('@/views/LoginView.vue'),
      meta: { public: true, title: '登录' },
    },
    {
      path: '/',
      component: () => import('@/layouts/MainLayout.vue'),
      children: [
        { path: '', redirect: '/home' },
        {
          path: 'home',
          name: 'home',
          component: () => import('@/views/HomeView.vue'),
          meta: { title: '首页', landing: true },
        },
        {
          path: 'use-cases/:id',
          name: 'use-case',
          component: () => import('@/views/UseCaseDetailView.vue'),
          meta: { title: '研发场景', landing: true },
        },
        {
          path: 'app',
          name: 'app',
          component: () => import('@/views/app/AppToolsView.vue'),
          meta: { title: '计算工具' },
        },
        {
          path: 'workflows',
          name: 'workflows',
          component: () => import('@/views/workflows/WorkflowHubView.vue'),
          meta: { title: '工作流' },
        },
        {
          path: 'workflows/:id',
          name: 'workflow-detail',
          component: () => import('@/views/workflows/WorkflowDetailView.vue'),
          meta: { title: '流水线详情' },
        },
        {
          path: 'antibody-projects',
          name: 'antibody-projects',
          component: () => import('@/views/antibody-projects/AntibodyProjectListView.vue'),
          meta: { title: '抗体改造项目' },
        },
        {
          path: 'antibody-projects/:projectId',
          name: 'antibody-project-detail',
          component: () => import('@/views/antibody-projects/AntibodyProjectDetailView.vue'),
          meta: { title: '抗体项目详情' },
        },
        {
          path: 'fold',
          component: () => import('@/views/fold/FoldWorkspaceView.vue'),
          meta: { title: '结构预测' },
          children: [
            { path: '', name: 'fold', redirect: { name: 'fold-new' } },
            {
              path: 'new',
              name: 'fold-new',
              component: () => import('@/views/fold/FoldNewView.vue'),
              meta: { title: '新建预测' },
            },
            {
              path: 'tasks',
              name: 'fold-tasks',
              component: () => import('@/views/fold/FoldTasksView.vue'),
              meta: { title: '全部任务' },
            },
            {
              path: 'task/:id',
              name: 'fold-task',
              component: () => import('@/views/fold/JobDetailView.vue'),
              meta: { title: '任务详情' },
            },
            {
              path: 'jobs/:id',
              name: 'fold-job',
              redirect: (to) => ({ name: 'fold-task', params: { id: to.params.id } }),
            },
            {
              path: 'batches/:id',
              name: 'fold-batch',
              component: () => import('@/views/fold/BatchDetailView.vue'),
              meta: { title: '批次详情' },
            },
          ],
        },
        moduleChildren(
          'design',
          {
            workspace: () => import('@/views/design/DesignWorkspaceView.vue'),
            new: () => import('@/views/design/DesignNewView.vue'),
            tasks: () => import('@/views/design/DesignTasksView.vue'),
            task: () => import('@/views/design/DesignJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'rosetta',
          {
            workspace: () => import('@/views/rosetta/RosettaWorkspaceView.vue'),
            new: () => import('@/views/rosetta/RosettaNewView.vue'),
            tasks: () => import('@/views/rosetta/RosettaTasksView.vue'),
            task: () => import('@/views/rosetta/RosettaJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'developability',
          {
            workspace: () => import('@/views/developability/DevelopabilityWorkspaceView.vue'),
            new: () => import('@/views/developability/DevelopabilityNewView.vue'),
            tasks: () => import('@/views/developability/DevelopabilityTasksView.vue'),
            task: () => import('@/views/developability/DevelopabilityJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'maturation',
          {
            workspace: () => import('@/views/maturation/MaturationWorkspaceView.vue'),
            new: () => import('@/views/maturation/MaturationNewView.vue'),
            tasks: () => import('@/views/maturation/MaturationTasksView.vue'),
            task: () => import('@/views/maturation/MaturationJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'affinity-redesign',
          {
            workspace: () => import('@/views/affinity-redesign/AffinityRedesignWorkspaceView.vue'),
            new: () => import('@/views/affinity-redesign/AffinityRedesignNewView.vue'),
            tasks: () => import('@/views/affinity-redesign/AffinityRedesignTasksView.vue'),
            task: () => import('@/views/affinity-redesign/AffinityRedesignJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'masking-peptide',
          {
            workspace: () => import('@/views/masking-peptide/MaskingPeptideWorkspaceView.vue'),
            new: () => import('@/views/masking-peptide/MaskingPeptideNewView.vue'),
            tasks: () => import('@/views/masking-peptide/MaskingPeptideTasksView.vue'),
            task: () => import('@/views/masking-peptide/MaskingPeptideJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'hydro-redesign',
          {
            workspace: () => import('@/views/hydro-redesign/HydroRedesignWorkspaceView.vue'),
            new: () => import('@/views/hydro-redesign/HydroRedesignNewView.vue'),
            tasks: () => import('@/views/hydro-redesign/HydroRedesignTasksView.vue'),
            task: () => import('@/views/hydro-redesign/HydroRedesignJobDetailView.vue'),
          },
          [
            {
              path: 'batch/:id',
              name: 'hydro-redesign-batch',
              component: () => import('@/views/hydro-redesign/HydroRedesignBatchDetailView.vue'),
              meta: { title: '批量疏水改造' },
            },
          ],
        ),
        moduleChildren(
          'cic-profile',
          {
            workspace: () => import('@/views/cic-profile/CicProfileWorkspaceView.vue'),
            new: () => import('@/views/cic-profile/CicProfileNewView.vue'),
            tasks: () => import('@/views/cic-profile/CicProfileTasksView.vue'),
            task: () => import('@/views/cic-profile/CicProfileJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'tnp-profile',
          {
            workspace: () => import('@/views/tnp-profile/TnpProfileWorkspaceView.vue'),
            new: () => import('@/views/tnp-profile/TnpProfileNewView.vue'),
            tasks: () => import('@/views/tnp-profile/TnpProfileTasksView.vue'),
            task: () => import('@/views/tnp-profile/TnpProfileJobDetailView.vue'),
          },
          [
            {
              path: 'batch/:id',
              name: 'tnp-profile-batch',
              component: () => import('@/views/tnp-profile/TnpProfileBatchDetailView.vue'),
              meta: { title: '批量画像' },
            },
          ],
        ),
        moduleChildren(
          'tm-disulfide',
          {
            workspace: () => import('@/views/tm-disulfide/TmDisulfideWorkspaceView.vue'),
            new: () => import('@/views/tm-disulfide/TmDisulfideNewView.vue'),
            tasks: () => import('@/views/tm-disulfide/TmDisulfideTasksView.vue'),
            task: () => import('@/views/tm-disulfide/TmDisulfideJobDetailView.vue'),
          },
        ),
        {
          path: 'ras-docking/:pathMatch(.*)*',
          redirect: (to) =>
            to.params.pathMatch ? `/docking/${to.params.pathMatch}` : '/docking',
        },
        moduleChildren(
          'docking',
          {
            workspace: () => import('@/views/docking/DockingWorkspaceView.vue'),
            new: () => import('@/views/docking/DockingNewView.vue'),
            tasks: () => import('@/views/docking/DockingTasksView.vue'),
            task: () => import('@/views/docking/DockingJobDetailView.vue'),
          },
        ),
        moduleChildren(
          'md',
          {
            workspace: () => import('@/views/md/MdWorkspaceView.vue'),
            new: () => import('@/views/md/MdNewView.vue'),
            tasks: () => import('@/views/md/MdTasksView.vue'),
            task: () => import('@/views/md/MdJobDetailView.vue'),
          },
        ),
        {
          path: 'admin',
          component: () => import('@/views/admin/AdminWorkspaceView.vue'),
          meta: { title: '平台管理', admin: true },
          children: [
            { path: '', name: 'admin', redirect: { name: 'admin-overview' } },
            {
              path: 'overview',
              name: 'admin-overview',
              component: () => import('@/views/admin/AdminOverviewView.vue'),
              meta: { title: '系统总览', admin: true },
            },
            {
              path: 'jobs',
              name: 'admin-jobs',
              component: () => import('@/views/admin/AdminJobsView.vue'),
              meta: { title: '全局任务', admin: true },
            },
            {
              path: 'users',
              name: 'admin-users',
              component: () => import('@/views/admin/AdminUsersView.vue'),
              meta: { title: '用户与配额', admin: true },
            },
            {
              path: 'audit',
              name: 'admin-audit',
              component: () => import('@/views/admin/AdminAuditView.vue'),
              meta: { title: '审计日志', admin: true },
            },
          ],
        },
        {
          path: 'legacy',
          name: 'legacy',
          component: () => import('@/views/LegacyFrameView.vue'),
          meta: { title: '经典界面' },
        },
      ],
    },
    { path: '/:pathMatch(.*)*', redirect: '/home' },
  ],
})

router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (to.meta.public) {
    if (auth.isLoggedIn && to.name === 'login') return { name: 'home' }
    return true
  }
  if (!auth.isLoggedIn) {
    const ok = await auth.bootstrap()
    if (!ok) return { name: 'login', query: { redirect: to.fullPath } }
  }
  if (to.meta.admin && !auth.user?.is_admin) {
    try {
      await auth.fetchMe()
    } catch {
      return { name: 'login', query: { redirect: to.fullPath } }
    }
    if (!auth.user?.is_admin) return { name: 'home' }
  }
  return true
})

router.onError((error) => {
  console.error(error)
  const host = document.querySelector('.app-content')
  if (!(host instanceof HTMLElement)) return
  host.replaceChildren()
  const box = document.createElement('div')
  box.style.padding = '1.5rem'
  box.innerHTML = '<h1 style="margin:0 0 .5rem;font-size:1.2rem">页面没有加载出来</h1><p>页面脚本和服务器上的文件对不上。请按 Ctrl+Shift+R 强制刷新。</p>'
  host.appendChild(box)
})

router.afterEach((to) => {
  const page = typeof to.meta.title === 'string' ? to.meta.title : ''
  document.title = page
    ? `${page} · 蛋白质-药物计算平台`
    : '蛋白质-药物计算平台 · 百奥赛图'
})

export default router
