import { apiJson } from './client'

export interface AdminDisk {
  name: string
  path: string
  total_gb: number
  used_gb: number
  free_gb: number
  used_percent: number
  level: string
}

export interface AdminGpu {
  index: number
  name: string | null
  utilization_gpu: number | null
  memory_used_mb: number | null
  memory_total_mb: number | null
}

export interface AdminOverview {
  status: string
  database: string
  redis: string
  queues: Record<string, number>
  queue_depth: number
  running_jobs: number
  queued_jobs: number
  failed_jobs_24h: number
  job_status_counts: Record<string, number>
  gpu_workers_configured: number
  workers: {
    online?: string[]
    active_counts?: Record<string, number>
    error?: string | null
  }
  gpus: AdminGpu[]
  disks: AdminDisk[]
  engines: Array<{ id: string; label: string }>
  warnings: string[]
}

export interface AdminJob {
  id: string
  name: string | null
  engine: string
  engine_label: string
  status: string
  stage: string | null
  user_id: string
  owner_username: string | null
  batch_id: string | null
  celery_task_id: string | null
  error_message: string | null
  runtime_seconds: number | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface AdminUserStats {
  id: string
  username: string
  email: string | null
  is_admin: boolean
  account_status: string
  max_queued_jobs: number | null
  effective_queue_cap: number | null
  last_login_at: string | null
  created_at: string
  job_total: number
  job_running: number
  job_queued: number
  job_failed: number
  job_done: number
}

export interface AdminAuditLog {
  id: string
  actor_user_id: string | null
  actor_username: string
  action: string
  target_type: string
  target_id: string | null
  detail_json: Record<string, unknown> | null
  ip_address: string | null
  request_id: string | null
  created_at: string
}

export function fetchAdminOverview() {
  return apiJson<AdminOverview>('/api/admin/overview')
}

export function fetchAdminJobs(params: Record<string, string | number | undefined>) {
  return apiJson<{ items: AdminJob[]; total: number }>('/api/admin/jobs', { params })
}

export function fetchAdminZombies() {
  return apiJson<{ items: AdminJob[]; total: number }>('/api/admin/jobs/zombies')
}

export function adminCancelJob(jobId: string) {
  return apiJson<AdminJob>(`/api/admin/jobs/${jobId}/cancel`, { method: 'POST' })
}

export function adminRetryJob(jobId: string) {
  return apiJson<AdminJob>(`/api/admin/jobs/${jobId}/retry`, { method: 'POST' })
}

export function adminRequeueJob(jobId: string) {
  return apiJson<AdminJob>(`/api/admin/jobs/${jobId}/requeue`, { method: 'POST' })
}

export function adminReclaimZombies(action: 'fail' | 'requeue' = 'fail') {
  return apiJson<{ count: number; items: Array<Record<string, unknown>> }>(
    '/api/admin/jobs/reclaim-zombies',
    { method: 'POST', data: { action } },
  )
}

export function fetchAdminUserStats() {
  return apiJson<{ items: AdminUserStats[]; total: number; global_queue_cap: number }>(
    '/api/admin/users',
  )
}

export function fetchAdminAuditLogs(params: Record<string, string | number | undefined>) {
  return apiJson<{ items: AdminAuditLog[]; total: number }>('/api/admin/audit-logs', { params })
}
