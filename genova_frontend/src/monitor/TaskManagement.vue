<template>
  <section class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-white">
    <div class="flex shrink-0 flex-wrap items-center gap-x-6 gap-y-2 border-b px-4 py-2">
      <div v-for="card in statCards" :key="card.label" class="flex items-center gap-2">
        <component :is="card.icon" class="h-4 w-4 text-slate-500" aria-hidden="true" />
        <span class="text-xs text-slate-600">{{ card.label }}</span>
        <strong class="text-lg font-semibold tabular-nums text-slate-900">{{ card.value ?? '—' }}</strong>
      </div>
    </div>
    <form class="flex shrink-0 flex-wrap items-center gap-2 border-b bg-slate-50 px-4 py-2" @submit.prevent="applyFilters">
      <label class="flex min-w-48 max-w-xl flex-1 items-center gap-2 text-sm">
        <span class="shrink-0 text-xs font-medium text-slate-600">{{ $t('platform.userEmail') }}</span>
        <Input v-model.trim="emailFilter" class="min-w-0" :placeholder="$t('platform.filterByEmailEGZjuEduCn')" maxlength="254" />
      </label>
      <label class="flex items-center gap-2 text-sm">
        <span class="shrink-0 text-xs font-medium text-slate-600">{{ $t('platform.jobStatus') }}</span>
        <select v-model="statusFilter" class="h-9 w-40 border bg-white px-2">
          <option v-for="status in statuses" :key="status.value" :value="status.value">{{ status.label }}</option>
        </select>
      </label>
      <Button type="submit" :disabled="loading">{{ $t('platform.search') }}</Button>
      <Button type="button" variant="outline" :disabled="loading" @click="resetFilters">{{ $t('platform.reset') }}</Button>
    </form>
    <div v-if="error" class="mx-4 mt-4 flex shrink-0 flex-wrap items-center justify-between gap-2 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700" role="alert">
      <span>{{ error }}</span><Button size="sm" variant="outline" :disabled="loading" @click="refresh">{{ tr('重试', 'Retry') }}</Button>
    </div>
    <template v-else>
      <div ref="tableViewport" class="min-h-0 min-w-0 flex-1 overflow-auto overscroll-contain" role="region" :aria-label="tr('任务列表', 'Task list')" tabindex="0">
        <p v-if="!rows.length" class="p-6 text-sm text-slate-500">{{ loading ? $t('platform.loadingMonitorData') : $t('platform.noJobsMatchedTheCurrentFilters') }}</p>
        <table v-else class="w-full min-w-[900px] table-fixed border-separate border-spacing-0 text-sm">
          <colgroup>
            <col class="w-[24%]" />
            <col />
            <col class="w-[132px]" />
            <col class="w-[202px]" />
            <col class="w-[164px]" />
          </colgroup>
          <thead class="text-left text-xs text-slate-600">
            <tr>
              <th class="sticky top-0 z-20 border-b bg-slate-100 px-4 py-3">{{ $t('platform.user') }}</th>
              <th class="sticky top-0 z-20 border-b bg-slate-100 px-3 py-3">{{ tr('任务名称 / 类型', 'Task / type') }}</th>
              <th class="sticky top-0 z-20 border-b bg-slate-100 px-3 py-3">{{ $t('platform.status') }}</th>
              <th class="sticky top-0 z-20 border-b bg-slate-100 px-3 py-3">{{ tr('时间', 'Time') }}</th>
              <th class="sticky right-0 top-0 z-30 border-b border-l bg-slate-100 px-3 py-3 text-right">{{ tr('操作', 'Actions') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.id" class="group hover:bg-slate-50">
              <td class="border-b px-4 py-2 align-middle">
                <div class="truncate font-medium" :title="row.owner_email">{{ row.owner_email }}</div>
                <div class="mt-1 truncate text-xs text-slate-500" :title="row.owner_username">{{ row.owner_username }}</div>
              </td>
              <td class="border-b px-3 py-2 align-middle">
                <div class="line-clamp-2 font-medium [overflow-wrap:anywhere]" :title="taskName(row)">{{ taskName(row) }}</div>
                <div class="mt-1 truncate text-xs text-slate-500" :title="jobType(row.job_type)">{{ jobType(row.job_type) }}</div>
              </td>
              <td class="border-b px-3 py-2 align-middle">
                <span class="inline-flex max-w-full rounded-md border px-2 py-1 text-xs leading-tight" :class="statusClass(row)">{{ statusLabel(row.status) }}</span>
                <div v-if="row.is_deleted" class="mt-1 text-xs text-rose-700">{{ $t('platform.deleted') }}</div>
              </td>
              <td class="border-b px-3 py-2 align-middle text-xs leading-5 text-slate-600">
                <div class="whitespace-nowrap"><span class="mr-2 text-slate-500">{{ tr('创建', 'Created') }}</span>{{ formatListTime(row.created_at) }}</div>
                <div class="whitespace-nowrap"><span class="mr-2 text-slate-500">{{ tr('更新', 'Updated') }}</span>{{ formatListTime(row.updated_at) }}</div>
              </td>
              <td class="sticky right-0 z-10 border-b border-l bg-white px-2 py-2 align-middle group-hover:bg-slate-50">
                <div class="flex items-center justify-end gap-1">
                  <Button size="sm" variant="ghost" class="h-8 px-2" @click="openDetails(row)">{{ tr('详情', 'Details') }}</Button>
                  <DropdownMenu v-if="canCancel(row)" :modal="false">
                    <DropdownMenuTrigger as-child>
                      <Button size="sm" variant="outline" class="h-8 gap-1 px-2" :disabled="!collectorAvailable || loading">
                        {{ tr('操作', 'Actions') }}<ChevronDown class="h-3 w-3" aria-hidden="true" />
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem class="text-red-700" @select="emit('operation', 'cancel_job', row.id)">{{ tr('取消任务', 'Cancel job') }}</DropdownMenuItem>
                      <DropdownMenuItem v-if="row.workflow_id" class="text-red-700" @select="emit('operation', 'cancel_workflow', row.workflow_id!)">{{ tr('取消关联工作流', 'Cancel associated workflow') }}</DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t bg-white px-4 py-2 text-xs text-slate-600">
        <span>{{ shownRange }} / {{ totalMatched }} · {{ tr('第', 'Page') }} {{ page + 1 }} / {{ pageCount }}</span>
        <div class="flex items-center gap-2">
          <span>{{ loading ? $t('platform.refreshing') : `${$t('platform.lastUpdated')} ${formatListTime(lastUpdated)}` }}</span>
          <Button size="sm" variant="outline" :disabled="loading" @click="refresh">{{ tr('刷新', 'Refresh') }}</Button>
          <Button size="sm" variant="outline" :disabled="loading || page === 0" @click="changePage(-1)">{{ tr('上一页', 'Previous') }}</Button>
          <Button size="sm" variant="outline" :disabled="loading || page + 1 >= pageCount" @click="changePage(1)">{{ tr('下一页', 'Next') }}</Button>
        </div>
      </div>
      <p v-if="!collectorAvailable" class="shrink-0 border-t bg-amber-50 px-4 py-2 text-xs text-amber-700">{{ tr('监控采集服务暂不可用，任务取消操作暂时关闭。', 'Task cancellation is unavailable while the collector is offline.') }}</p>
    </template>
  </section>
  <Dialog v-model:open="detailOpen">
    <DialogContent v-if="detail" class="flex max-h-[90dvh] max-w-2xl flex-col gap-0 overflow-hidden p-0">
      <DialogHeader class="shrink-0 border-b px-5 py-4 pr-12">
        <DialogTitle>{{ tr('任务详情', 'Task details') }}</DialogTitle>
        <DialogDescription>{{ jobType(detail.job_type) }} · {{ statusLabel(detail.status) }}</DialogDescription>
      </DialogHeader>
      <div class="min-h-0 flex-1 overflow-auto overscroll-contain px-5 py-4">
        <dl class="grid grid-cols-[9rem_minmax(0,1fr)] gap-x-4 gap-y-3 text-sm">
          <dt class="text-slate-500">{{ $t('platform.taskName') }}</dt>
          <dd class="whitespace-pre-wrap font-medium [overflow-wrap:anywhere]">{{ taskName(detail) }}</dd>
          <dt class="text-slate-500">{{ $t('platform.jobType') }}</dt><dd>{{ jobType(detail.job_type) }}</dd>
          <dt class="text-slate-500">{{ $t('platform.status') }}</dt>
          <dd><span class="inline-flex rounded-md border px-2 py-1 text-xs" :class="statusClass(detail)">{{ statusLabel(detail.status) }}</span><span v-if="detail.is_deleted" class="ml-2 text-rose-700">{{ $t('platform.deleted') }}</span></dd>
          <dt class="text-slate-500">{{ $t('platform.userEmail') }}</dt><dd class="[overflow-wrap:anywhere]">{{ detail.owner_email }}</dd>
          <dt class="text-slate-500">{{ $t('platform.username') }}</dt><dd class="[overflow-wrap:anywhere]">{{ detail.owner_username }}</dd>
          <dt class="text-slate-500">{{ tr('用户 ID', 'User ID') }}</dt><dd class="break-all font-mono text-xs">{{ detail.owner_user_id }}</dd>
          <dt class="text-slate-500">{{ tr('任务 ID', 'Task ID') }}</dt><dd class="break-all font-mono text-xs">{{ detail.id }}</dd>
          <dt class="text-slate-500">{{ tr('关联工作流 ID', 'Workflow ID') }}</dt><dd class="break-all font-mono text-xs">{{ detail.workflow_id || '—' }}</dd>
          <dt class="text-slate-500">{{ tr('优先级', 'Priority') }}</dt><dd>{{ detail.priority }}</dd>
          <dt class="text-slate-500">{{ $t('platform.created') }}</dt><dd>{{ formatTime(detail.created_at) }}</dd>
          <dt class="text-slate-500">{{ $t('platform.updated') }}</dt><dd>{{ formatTime(detail.updated_at) }}</dd>
          <dt class="text-slate-500">{{ tr('开始时间', 'Started') }}</dt><dd>{{ formatTime(detail.started_at) }}</dd>
          <dt class="text-slate-500">{{ tr('结束时间', 'Finished') }}</dt><dd>{{ formatTime(detail.finished_at) }}</dd>
          <dt class="text-slate-500">{{ tr('删除时间', 'Deleted') }}</dt><dd>{{ formatTime(detail.deleted_at) }}</dd>
          <dt class="text-slate-500">{{ $t('platform.summary') }}</dt><dd class="[overflow-wrap:anywhere]">{{ taskCounts(detail.task_counts) }}</dd>
        </dl>
        <section class="mt-5 border-t pt-4" :aria-label="tr('失败详情', 'Failure details')">
          <div class="mb-3 flex items-center justify-between gap-3">
            <h3 class="text-sm font-semibold text-slate-900">{{ tr('失败详情', 'Failure details') }}</h3>
            <Button size="sm" variant="outline" :disabled="failuresLoading" @click="loadFailures(detail.id)">{{ tr('刷新', 'Refresh') }}</Button>
          </div>
          <p v-if="failuresLoading" class="text-sm text-slate-500" role="status">{{ tr('正在读取失败记录…', 'Loading failure records…') }}</p>
          <p v-else-if="failuresError" class="text-sm text-red-700" role="alert">{{ failuresError }}</p>
          <p v-else-if="!failures.length" class="text-sm text-slate-500">{{ tr('没有失败的子任务。', 'No failed subtasks.') }}</p>
          <div v-else class="space-y-3">
            <article v-for="failure in failures" :key="failure.task_id" class="min-w-0 rounded-md border border-red-200 bg-red-50/50 p-3 text-sm">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <strong class="[overflow-wrap:anywhere]">{{ failure.runtime_task || failure.task_code }}</strong>
                <span class="text-xs text-slate-600">{{ formatTime(failure.failed_at) }}</span>
              </div>
              <p v-if="failure.runtime_task && failure.task_code !== failure.runtime_task" class="mt-1 text-xs text-slate-600 [overflow-wrap:anywhere]">{{ failure.task_code }}</p>
              <p class="mt-1 break-all font-mono text-xs text-slate-500">{{ tr('子任务 ID', 'Subtask ID') }}: {{ failure.task_id }}</p>
              <p v-if="failure.error_kind" class="mt-2 font-medium text-red-700">{{ failureSummary(failure.error_kind) }}</p>
              <p v-if="failure.exit_code != null" class="mt-1 text-xs text-slate-600">{{ tr('退出码', 'Exit code') }}: {{ failure.exit_code }}</p>
              <template v-if="failure.error_message">
                <p class="mb-1 mt-3 text-xs font-medium text-slate-600">{{ tr('原始报错提示', 'Original error message') }}</p>
                <pre class="select-text whitespace-pre-wrap rounded border bg-white p-2 font-mono text-xs leading-relaxed [overflow-wrap:anywhere]">{{ failure.error_message }}</pre>
              </template>
              <p v-else class="mt-2 text-sm text-slate-600">{{ failure.error_recorded ? tr('已记录错误，但没有可展示的异常提示。', 'An error was recorded, but no displayable exception message was found.') : tr('未记录详细错误。', 'No detailed error was recorded.') }}</p>
              <div class="mt-3 border-t border-red-100 pt-3">
                <Button size="sm" variant="outline" :disabled="failureLogs[failure.task_id]?.loading" @click="loadFailureLogs(detail.id, failure.task_id)">
                  {{ failureLogs[failure.task_id]?.items ? tr('重新读取日志错误', 'Reload log errors') : tr('查看执行日志错误', 'View execution log errors') }}
                </Button>
                <p v-if="failureLogs[failure.task_id]?.loading" class="mt-2 text-xs text-slate-500" role="status">{{ tr('正在读取日志末尾…', 'Reading log tails…') }}</p>
                <p v-else-if="failureLogs[failure.task_id]?.error" class="mt-2 text-xs text-red-700" role="alert">{{ failureLogs[failure.task_id]?.error }}</p>
                <template v-else-if="failureLogs[failure.task_id]?.items">
                  <p v-if="!failureLogs[failure.task_id]?.items?.length" class="mt-2 text-xs text-slate-600">{{ tr('未找到可读取的任务执行日志。', 'No readable task execution logs were found.') }}</p>
                  <div v-for="log in failureLogs[failure.task_id]?.items" :key="log.source" class="mt-3 min-w-0">
                    <p class="mb-1 break-all font-mono text-xs text-slate-600">{{ log.source }}<span v-if="log.tail_truncated" class="ml-2 font-sans">{{ tr('仅检查末尾', 'Tail only') }}</span></p>
                    <pre v-if="log.error_lines.length" class="select-text whitespace-pre-wrap rounded border bg-white p-2 font-mono text-xs leading-relaxed [overflow-wrap:anywhere]">{{ log.error_lines.join('\n') }}</pre>
                    <p v-else class="text-xs text-slate-600">{{ tr('读取范围内未找到错误提示。', 'No error messages found in the inspected range.') }}</p>
                  </div>
                </template>
              </div>
            </article>
          </div>
        </section>
      </div>
      <DialogFooter class="shrink-0 border-t px-5 py-3">
        <Button variant="outline" @click="detailOpen = false">{{ tr('关闭', 'Close') }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Activity, ChevronDown, ListChecks, Users } from 'lucide-vue-next'
import i18n, { statusLabel, translate } from '@/i18n'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu'
import { createPagePoller } from '@/utils/pagePolling'
import { getAdminMonitor, getAdminMonitorFailureLogs, getAdminMonitorTaskFailures, monitorError, monitorIdentity, monitorText as tr, type AdminMonitorJob, type AdminMonitorStats, type AdminMonitorTaskFailure, type AdminMonitorFailureLog } from './api'

defineProps<{ collectorAvailable: boolean }>()
const emit = defineEmits<{ (event: 'operation', action: 'cancel_job' | 'cancel_workflow', target: string): void }>()
const rows = ref<AdminMonitorJob[]>([])
const stats = ref<AdminMonitorStats>()
const totalMatched = ref(0)
const page = ref(0)
const pageSize = 100
const emailFilter = ref('')
const statusFilter = ref('all')
let filters = { email: '', status: 'all' }
const loading = ref(false)
const lastUpdated = ref<number>()
const error = ref('')
const tableViewport = ref<HTMLDivElement>()
const detailOpen = ref(false)
const selectedRow = ref<AdminMonitorJob | null>(null)
const detail = computed(() => selectedRow.value && (rows.value.find(row => row.id === selectedRow.value?.id) || selectedRow.value))
const failures = ref<AdminMonitorTaskFailure[]>([])
const failuresLoading = ref(false)
const failuresError = ref('')
const failureLogs = ref<Record<string, { loading: boolean; items?: AdminMonitorFailureLog[]; error?: string }>>({})
let failureRequest = 0
const pageCount = computed(() => Math.max(1, Math.ceil(totalMatched.value / pageSize)))
const shownRange = computed(() => rows.value.length ? `${page.value * pageSize + 1}–${page.value * pageSize + rows.value.length}` : '0')
let poller: ReturnType<typeof createPagePoller> | undefined

const activeStatuses = ['pending', 'queued', 'running', 'blocked', 'cancel_requested']
const statuses = computed(() => [
  { value: 'all', label: translate('platform.allStatuses') },
  { value: 'deleted', label: translate('platform.deletedMarker') },
  ...[...activeStatuses, 'succeeded', 'partial_succeeded', 'failed', 'canceled', 'skipped'].map(value => ({ value, label: statusLabel(value) })),
])
const statCards = computed(() => [
  { label: translate('platform.currentTasks'), value: stats.value?.current_jobs, icon: Activity },
  { label: translate('platform.totalTasks'), value: stats.value?.total_jobs, icon: ListChecks },
  { label: translate('platform.totalUsers'), value: stats.value?.total_users, icon: Users },
])
function formatTime(value?: string | number | null) {
  return value ? new Date(value).toLocaleString(i18n.global.locale.value) : '—'
}

const listTimeFormatter = computed(() => new Intl.DateTimeFormat(i18n.global.locale.value, {
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
}))

function formatListTime(value?: string | number | null) {
  return value ? listTimeFormatter.value.format(new Date(value)) : '—'
}

function taskName(row: AdminMonitorJob) {
  return row.job_name || `${row.job_type}_${row.id.slice(0, 8)}`
}

function jobType(value: string) {
  const labels: Record<string, string> = {
    molecule_generation: 'deNovoGeneration', molecule_postprocessing: 'postprocessing',
    protein_preparation: 'proteinPreparation', property_optimization: 'leadOptimization',
  }
  return labels[value] ? translate(`platform.${labels[value]}`) : value
}

function statusClass(row: AdminMonitorJob) {
  if (row.is_deleted || row.status === 'failed') return 'border-red-200 bg-red-50 text-red-700'
  if (activeStatuses.includes(row.status)) return 'border-amber-200 bg-amber-50 text-amber-700'
  if (row.status === 'succeeded') return 'border-emerald-200 bg-emerald-50 text-emerald-700'
  if (row.status === 'partial_succeeded') return 'border-sky-200 bg-sky-50 text-sky-700'
  return 'border-slate-200 bg-slate-100 text-slate-600'
}

function taskCounts(counts: Record<string, number>) {
  const parts = Object.entries(counts).map(([key, count]) => `${key === 'total' ? tr('总计', 'Total') : statusLabel(key)}: ${count}`)
  return parts.join(' / ') || translate('platform.noTaskSummary')
}

function canCancel(row: AdminMonitorJob) {
  return !row.is_deleted && activeStatuses.includes(row.status)
}

function openDetails(row: AdminMonitorJob) {
  selectedRow.value = row
  detailOpen.value = true
}

function failureSummary(kind: string) {
  const labels: Record<string, [string, string]> = {
    gpu_unavailable: ['Worker 无法访问 GPU', 'Worker cannot access the GPU'],
    out_of_memory: ['内存或显存不足', 'Out of memory'],
    timeout: ['执行超时', 'Execution timed out'],
    file_missing: ['文件缺失', 'File not found'],
    queue_dispatch_failed: ['任务分发失败', 'Task dispatch failed'],
  }
  return labels[kind] ? tr(...labels[kind]) : ''
}

async function loadFailures(jobId: string) {
  const current = ++failureRequest
  const identity = monitorIdentity()
  const active = () => current === failureRequest && detailOpen.value && detail.value?.id === jobId && monitorIdentity() === identity
  failuresLoading.value = true
  failuresError.value = ''
  failures.value = []
  failureLogs.value = {}
  try {
    const { data } = await getAdminMonitorTaskFailures(jobId)
    if (active()) failures.value = data
  } catch (err) {
    if (active()) failuresError.value = monitorError(err)
  } finally {
    if (active()) failuresLoading.value = false
  }
}

async function loadFailureLogs(jobId: string, taskId: string) {
  if (failureLogs.value[taskId]?.loading) return
  const current = failureRequest
  const identity = monitorIdentity()
  const active = () => current === failureRequest && detailOpen.value && detail.value?.id === jobId && monitorIdentity() === identity
  failureLogs.value[taskId] = { loading: true }
  try {
    const { data } = await getAdminMonitorFailureLogs(jobId, taskId)
    if (active()) failureLogs.value[taskId] = { loading: false, items: data }
  } catch (err) {
    if (active()) failureLogs.value[taskId] = { loading: false, error: monitorError(err) }
  }
}

// Failure details are fetched on opening or manual refresh. Logs are fetched
// only by the explicit per-subtask button, never by the list poller.
watch([detailOpen, () => detail.value?.id], ([open, id]) => {
  if (open && id) void loadFailures(id)
  else {
    failureRequest++
    failures.value = []
    failuresError.value = ''
    failuresLoading.value = false
    failureLogs.value = {}
  }
})

function resetTableScroll() {
  tableViewport.value?.scrollTo({ top: 0, left: 0 })
}

function clearRows() {
  rows.value = []
  stats.value = undefined
  totalMatched.value = 0
  lastUpdated.value = undefined
}

async function refresh() {
  const current = poller
  if (!current?.visible() || loading.value) return
  loading.value = true
  let failed = false
  try {
    let { data } = await getAdminMonitor({ ...filters, limit: pageSize, offset: page.value * pageSize })
    if (!current.active()) return
    const lastPage = Math.max(0, Math.ceil(data.total_matched / pageSize) - 1)
    if (page.value > lastPage) {
      page.value = lastPage
      resetTableScroll()
      const response = await getAdminMonitor({ ...filters, limit: pageSize, offset: page.value * pageSize })
      data = response.data
      if (!current.active()) return
    }
    rows.value = data.items
    stats.value = data.stats
    totalMatched.value = data.total_matched
    lastUpdated.value = Date.now()
    error.value = ''
  } catch (err) {
    failed = true
    if (current.active()) {
      clearRows()
      error.value = monitorError(err)
    }
  } finally {
    if (poller === current) {
      loading.value = false
      current.schedule(failed)
    }
  }
}

function applyFilters() {
  if (loading.value) return
  filters = { email: emailFilter.value, status: statusFilter.value }
  page.value = 0
  resetTableScroll()
  void refresh()
}

function resetFilters() {
  emailFilter.value = ''
  statusFilter.value = 'all'
  applyFilters()
}

function changePage(delta: number) {
  if (loading.value) return
  page.value += delta
  resetTableScroll()
  void refresh()
}

onMounted(() => {
  poller = createPagePoller(refresh, () => true, 60000, () => true, monitorIdentity)
  void refresh()
})
onUnmounted(() => {
  failureRequest++
  poller?.dispose()
})
defineExpose({ refresh })
</script>
