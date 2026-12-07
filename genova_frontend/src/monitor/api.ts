import axios, { type AxiosResponse, type InternalAxiosRequestConfig } from 'axios'
import { shallowRef } from 'vue'
import i18n from '@/i18n'

export interface MonitorSession {
  authenticated: boolean
  email: string
  actor_id: string
  expires_at: number
}

export const monitorSession = shallowRef<MonitorSession | null>(null)
let sessionEpoch = 0

function setSession(value: MonitorSession | null) {
  sessionEpoch++
  monitorSession.value = value?.authenticated ? value : null
}

export const monitorIdentity = () => monitorSession.value ? sessionEpoch : undefined

// The independent website uses a server-side session cookie. The private
// business credential stays on the server.
const request = axios.create({
  baseURL: '/monitor-api/',
  headers: { 'X-Genova-Monitor': '1' },
  timeout: 30000,
  withCredentials: true,
})

interface MonitorRequest extends InternalAxiosRequestConfig {
  sessionEpoch?: number
}

request.interceptors.request.use((config: MonitorRequest) => {
  config.sessionEpoch = sessionEpoch
  return config
})
request.interceptors.response.use(response => response, error => {
  const config = error.config as MonitorRequest | undefined
  const code = error.response?.data?.code
  if (config?.sessionEpoch === sessionEpoch && code === 'monitor_auth_required') setSession(null)
  return Promise.reject(error)
})

export const sessionApi = {
  async restore() {
    const response = await request.get<MonitorSession>('session')
    setSession(response.data)
  },
  async login(email: string, password: string) {
    const response = await request.post<MonitorSession>('login', { email, password })
    setSession(response.data)
  },
  async logout() {
    await request.post('logout', {})
    setSession(null)
  },
}

export function monitorText(zh: string, en: string) {
  return String(i18n.global.locale.value).startsWith('zh') ? zh : en
}

export function monitorError(error: any): string {
  const messages: Record<string, [string, string]> = {
    invalid_credentials: ['邮箱或监控密码不正确。', 'Invalid email or monitoring password.'],
    rate_limited: ['登录尝试次数过多，请稍后再试。', 'Too many login attempts. Try again later.'],
    monitor_auth_required: ['监控登录已过期，请重新登录。', 'Monitoring session expired. Sign in again.'],
    business_authorization_unavailable: ['监控与 Genova 后端的授权暂不可用，请检查监控安装和后端版本。', 'Monitoring authorization is unavailable. Check the monitor installation and backend version.'],
    business_unavailable: ['Genova 后端或业务数据库暂不可用。', 'The Genova API or database is unavailable.'],
    collector_unavailable: ['监控采集服务暂不可用。', 'The monitoring collector is unavailable.'],
  }
  const message = messages[error?.response?.data?.code]
  if (message) return monitorText(...message)
  const detail = error?.response?.data?.detail
  return typeof detail === 'string' ? detail : monitorText('请求失败，请重试。', 'Request failed. Try again.')
}

export interface AdminMonitorStats {
  current_jobs: number
  total_jobs: number
  total_users: number
}

export interface AdminMonitorJob {
  id: string
  workflow_id?: string | null
  owner_user_id: string
  owner_email: string
  owner_username: string
  job_type: string
  status: string
  priority: number
  job_name?: string | null
  task_counts: Record<string, number>
  is_deleted: boolean
  deleted_at?: string | null
  created_at: string
  updated_at: string
  started_at?: string | null
  finished_at?: string | null
}

export interface AdminMonitorResponse {
  stats: AdminMonitorStats
  total_matched: number
  items: AdminMonitorJob[]
}

export interface AdminMonitorTaskFailure {
  task_id: string
  task_code: string
  runtime_task?: string | null
  failed_at: string
  error_message?: string | null
  error_recorded: boolean
  error_kind?: string | null
  exit_code?: number | null
}

export function getAdminMonitorTaskFailures(jobId: string) {
  return request.get<AdminMonitorTaskFailure[]>(`tasks/${jobId}/failures`)
}

export interface AdminMonitorFailureLog {
  source: string
  error_lines: string[]
  tail_truncated: boolean
}

export function getAdminMonitorFailureLogs(jobId: string, taskId: string) {
  return request.get<AdminMonitorFailureLog[]>(`tasks/${jobId}/failures/${taskId}/logs`)
}

export async function getAdminMonitor(params?: {
  email?: string
  status?: string
  limit?: number
  offset?: number
}): Promise<AxiosResponse<AdminMonitorResponse>> {
  return request.get<AdminMonitorResponse>('tasks', {
    params: {
      email: params?.email || undefined,
      status: params?.status || undefined,
      limit: params?.limit ?? 100,
      offset: params?.offset ?? 0,
    },
  })
}

export interface MonitorGpuProbe {
  ok: boolean; checked_at: number; error: string | null
}
export interface MonitorService {
  name: string; state: string; health?: string; heartbeat?: number; work_state?: string
  busy?: boolean; restart_pending: boolean; can_restart: boolean; can_start: boolean
  cpu_percent?: number; memory_percent?: number; memory?: string; restarts?: number
  gpu_check?: { visibility: MonitorGpuProbe | null; cuda: MonitorGpuProbe | null; pending: boolean; kind: 'torch' | 'driver' }
  can_check_cuda?: boolean
}
export interface MonitorApiStats {
  requests: number; client_errors: number; server_errors: number; p95_ms: number | null
  pv: number; routes: Record<string, number[]>; pages: Record<string, number>
}
export interface MonitorPoint { ts: number; metrics: Record<string, number | null> }
export interface MonitorSnapshot extends MonitorPoint {
  services: MonitorService[]; gpus: number[]; api: MonitorApiStats; api_fresh: boolean
  host_gpu?: MonitorGpuProbe | null
  inventory_ok: boolean; web_ok: boolean | null; data_timestamp: number | null
  business: { db_ok: boolean; redis_ok: boolean; jobs?: Record<string, number>; queues?: Record<string, {queued: number; processing: number}>; outbox?: number } | null
}
export interface MonitorOverview { enabled: boolean; unavailable?: boolean; snapshot: MonitorSnapshot | null; server_time?: number }
export interface MonitorAlert { id: string; key: string; severity: string; message: string; opened: number; recovered?: number; acknowledged?: number; actor?: string }
export interface MonitorOperation { id: string; action: string; target: string; actor: string; reason: string; created: number; updated: number; state: string; message: string }
export type MonitorAction = 'start_service' | 'restart_service' | 'check_cuda_service' | 'cancel_job' | 'cancel_workflow'
export type MonitorThresholds = Record<'service_misses' | 'disk_warning' | 'disk_critical' | 'api_error_percent' | 'api_min_requests' | 'api_minutes' | 'queue_minutes', number>
export const monitorApi = {
  overview: () => request.get<MonitorOverview>('overview'),
  series: (hours: number) => request.get<{points: MonitorPoint[]; api: MonitorApiStats}>('series', {params: {hours}}),
  alerts: () => request.get<MonitorAlert[]>('alerts'),
  operations: () => request.get<MonitorOperation[]>('operations'),
  operation: (id: string) => request.get<MonitorOperation>(`operations/${id}`),
  settings: () => request.get<MonitorThresholds>('settings'),
  saveSettings: (values: MonitorThresholds) => request.put<MonitorThresholds>('settings', values),
  acknowledge: (id: string) => request.post(`alerts/${id}/ack`, {}),
  operate: (id: string, operation: MonitorAction, target: string, reason?: string) => request.post<MonitorOperation>('operations', {id, operation, target, ...(reason ? {reason, confirmed: true} : {})}),
}
