<template>
  <AppFrame :task="null"><div class="flex h-full min-h-0 flex-col">
    <PageHeader :title="$t('platform.allTasksResults')" :help="{ path: '/help', query: { article: 'tasks-results' } }" :help-label="$t('platform.operationGuide')"><Button variant="outline" :disabled="loading || deleting" @click="load">{{ $t('platform.refresh') }}</Button></PageHeader>
    <WorkspaceLayout v-model:open="detailsOpen" :title="$t('platform.taskStatus')">
      <div class="workbench-page flex min-h-full flex-col gap-4">
        <GuestRecoveryBanner v-if="jobs.length || selected" :job-id="detailsOpen ? selected?.id : undefined" tasks-link />
        <div class="workbench-panel overflow-hidden">
          <div class="flex flex-wrap items-end gap-3 border-b bg-secondary p-3">
            <label class="flex flex-col gap-1.5 text-xs text-muted-foreground">{{ $t('platform.module') }}<select v-model="jobType" class="h-9 rounded-md border bg-card px-3 text-sm text-foreground" :disabled="deleting" @change="reset"><option value="">{{ $t('platform.allModules') }}</option><option v-for="(label, key) in modules" :key="key" :value="key">{{ label }}</option></select></label>
            <label class="flex flex-col gap-1.5 text-xs text-muted-foreground">{{ $t('platform.status') }}<select v-model="status" class="h-9 rounded-md border bg-card px-3 text-sm text-foreground" :disabled="deleting" @change="reset"><option value="">{{ $t('platform.allStatuses') }}</option><option v-for="item in statuses" :key="item" :value="item">{{ statusLabel(item) }}</option></select></label>
            <label class="flex min-w-40 flex-1 flex-col gap-1.5 text-xs text-muted-foreground">{{ $t('platform.searchTasks') }}<input v-model="search" type="search" class="h-9 rounded-md border bg-card px-3 text-sm text-foreground" /></label>
            <Button v-if="selectedIds.length" variant="outline" class="text-destructive" :disabled="loading || deleting" @click="deleteJobs(selectedIds)">{{ $t('task.批量删除') }} ({{ selectedIds.length }})</Button>
          </div>
          <FeedbackState v-if="error" kind="error" :title="$t('platform.taskLoadError')" :description="error"><Button variant="outline" @click="load">{{ $t('platform.retry') }}</Button></FeedbackState>
          <FeedbackState v-if="loading && !jobs.length" kind="loading" :title="$t('platform.loading')" />
          <div v-else-if="filteredJobs.length" class="overflow-x-auto"><table class="workbench-list-table min-w-[740px]">
            <thead><tr><th class="w-10"><input v-model="allSelected" type="checkbox" :indeterminate="selectedIds.length > 0 && !allSelected" :disabled="loading || deleting || !selectableJobs.length" :aria-label="$t('platform.selectCurrentPage')" class="h-4 w-4"></th><th class="w-[32%]">{{ $t('platform.task') }}</th><th>{{ $t('platform.module') }}</th><th>{{ $t('platform.status') }}</th><th>{{ $t('platform.updated') }}</th><th class="w-[152px] text-right">{{ $t('task.操作') }}</th></tr></thead>
            <tbody><tr v-for="job in filteredJobs" :key="job.id" :class="{ 'is-selected': (selectedId === job.id && detailsOpen) || selectedIds.includes(job.id) }">
              <td><input v-model="selectedIds" type="checkbox" :value="job.id" :disabled="loading || deleting || !canDelete(job)" :aria-label="jobTitle(job)" class="h-4 w-4"></td>
              <td><button class="max-w-72 truncate text-left font-medium text-primary hover:underline" @click="showDetails(job.id)">{{ jobTitle(job) }}</button><p class="mt-1 font-mono text-xs text-muted-foreground">{{ job.id.slice(0, 8) }}</p></td>
              <td class="min-w-32">{{ modules[job.job_type] || job.job_type }}</td><td><span class="status-badge" :class="statusTone(job.status)">{{ statusLabel(job.status) }}</span></td><td class="whitespace-nowrap text-xs text-muted-foreground">{{ new Date(job.updated_at).toLocaleString($i18n.locale) }}</td>
              <td>
                <div class="flex items-center justify-end gap-1">
                  <div class="flex min-w-[96px] justify-end">
                    <Button v-if="routes[job.job_type] && ['succeeded', 'partial_succeeded'].includes(job.status)" variant="ghost" size="sm" class="h-8 gap-1.5 whitespace-nowrap px-2 text-primary" as-child>
                      <RouterLink :to="{ path: routes[job.job_type], query: { job_id: job.id } }"><Eye class="size-4" aria-hidden="true" />{{ $t('platform.viewResults') }}</RouterLink>
                    </Button>
                  </div>
                  <div class="size-8 shrink-0">
                    <Button v-if="canDelete(job)" type="button" variant="ghost" size="icon" class="size-8 text-muted-foreground hover:bg-destructive/10 hover:text-destructive" :aria-label="$t('platform.delete')" :title="$t('platform.delete')" :disabled="loading || deleting" @click="deleteJobs([job.id])"><Trash2 class="size-4" aria-hidden="true" /></Button>
                  </div>
                </div>
              </td>
            </tr></tbody>
          </table></div>
          <FeedbackState v-else-if="!error" :title="$t(search || jobType || status ? 'platform.noMatchingTasks' : 'platform.noTasksFound')" />
        </div>
        <div v-if="filteredJobs.length || page > 0" class="flex items-center justify-end gap-3"><Button variant="outline" :disabled="loading || deleting || page === 0" @click="changePage(page - 1)">{{ $t('platform.previous') }}</Button><span class="text-xs text-muted-foreground">{{ $t('platform.page') }} {{ page + 1 }}</span><Button variant="outline" :disabled="loading || deleting || !hasMore" @click="changePage(page + 1)">{{ $t('platform.next') }}</Button></div>
      </div>
      <template #auxiliary>
        <FeedbackState v-if="detailLoading" kind="loading" :title="$t('platform.loading')" />
        <div v-else-if="selected" class="space-y-4">
          <div class="flex flex-wrap items-center gap-2"><h2 class="break-words">{{ jobTitle(selected) }}</h2><span class="status-badge" :class="statusTone(selected.status)">{{ statusLabel(selected.status) }}</span></div>
          <p v-if="taskHint" role="status" class="rounded-md bg-slate-50 p-3 text-sm text-slate-700">{{ taskHint }}</p>
          <dl class="space-y-3 text-sm"><div><dt class="text-xs text-muted-foreground">{{ $t('platform.module') }}</dt><dd class="mt-1">{{ jobTypeLabel(selected.job_type) }}</dd></div><div><dt class="text-xs text-muted-foreground">{{ $t('platform.task') }} ID</dt><dd class="mt-1 break-all font-mono text-xs">{{ selected.id }}</dd></div><div v-if="jobContextLabel(selected)"><dt class="text-xs text-muted-foreground">{{ $t('platform.context') }}</dt><dd class="mt-1 break-words">{{ jobContextLabel(selected) }}</dd></div></dl>
          <section v-if="selected.tasks?.length || selected.status === 'failed' || detailHasActions" class="space-y-3 border-t pt-4">
            <template v-if="selected.tasks?.length || selected.status === 'failed'">
              <h3 class="text-sm font-semibold">{{ L('执行详情', 'Execution details') }}</h3>
              <ul v-if="selected.tasks?.length" class="space-y-2">
                <li v-for="task in selected.tasks" :key="task.id" class="overflow-hidden rounded-md border">
                  <div class="flex items-center justify-between gap-2 bg-secondary px-3 py-2">
                    <span class="min-w-0 break-words text-sm font-medium">{{ jobTypeLabel(task.task_code) }}</span>
                    <span class="status-badge shrink-0" :class="statusTone(task.status)">{{ statusLabel(task.status) }}</span>
                  </div>
                  <pre v-if="task.error_message?.trim()" :aria-label="L('错误详情', 'Error details')" class="max-h-56 overflow-auto whitespace-pre-wrap break-words border-t p-3 font-mono text-xs leading-5 text-foreground">{{ task.error_message }}</pre>
                </li>
              </ul>
              <p v-if="selected.status === 'failed' && !errorText" class="text-sm text-muted-foreground">{{ L('未记录详细报错', 'No error details were recorded.') }}</p>
            </template>
            <div v-if="detailHasActions" class="flex flex-wrap items-center gap-2">
              <Button v-if="detailCanView" size="sm" as-child>
                <RouterLink :to="{ path: routes[selected.job_type], query: { job_id: selected.id } }"><Eye class="size-4" aria-hidden="true" />{{ $t('platform.viewResults') }}</RouterLink>
              </Button>
              <Button v-if="restoreRoutes[selected.job_type]" size="sm" variant="outline" as-child>
                <RouterLink :to="{ path: restoreRoutes[selected.job_type], query: { restore_job_id: selected.id } }">{{ $t('platform.restoreTaskParameters') }}</RouterLink>
              </Button>
              <Button v-if="errorText" size="sm" variant="outline" @click="copyError"><Copy class="size-4" aria-hidden="true" />{{ L('复制报错', 'Copy error') }}</Button>
              <Button v-if="selected.params.postprocessing?.source_job_id" type="button" size="sm" variant="outline" @click="showSource(selected.params.postprocessing.source_job_id)">{{ $t('platform.sourceGeneration') }}</Button>
            </div>
          </section>
        </div>
      </template>
    </WorkspaceLayout>
    <AlertDialog v-model:open="deletionOpen">
      <AlertDialogContent class="flex max-h-[85dvh] max-w-3xl flex-col gap-0 overflow-hidden p-0" @escape-key-down="event => { if (deleting) event.preventDefault() }">
        <AlertDialogHeader class="border-b px-5 py-4">
          <AlertDialogTitle>{{ $t('platform.deletionTitle') }}</AlertDialogTitle>
          <AlertDialogDescription>{{ $t('platform.deletionDescription') }}</AlertDialogDescription>
        </AlertDialogHeader>
        <div class="min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          <FeedbackState v-if="deletionError" kind="error" :title="$t('platform.deleteFailed')" :description="deletionError" />
          <template v-if="deletionPreview">
            <section v-if="deletionPreview.blocked.length" class="space-y-2 rounded-md bg-[color:var(--status-failed-bg)] p-3 text-sm text-destructive">
              <p class="font-medium">{{ $t('platform.deletionBlocked') }}</p>
              <ul class="space-y-1"><li v-for="(item, index) in deletionPreview.blocked" :key="index" class="break-all">{{ deletionKindLabel(item.kind) }} ({{ item.id }})</li></ul>
            </section>
            <section v-for="group in deletionGroups" :key="group.kind" class="space-y-2">
              <h3 class="text-sm font-semibold">{{ group.label }} ({{ group.items.length }})</h3>
              <ul class="divide-y rounded-md border px-3 text-sm">
                <li v-for="item in group.items" :key="item.id" class="break-all py-2">
                  <p>{{ item.name }}</p>
                  <code class="text-xs text-muted-foreground">{{ item.id }}</code>
                </li>
              </ul>
            </section>
            <section class="space-y-2">
              <h3 class="text-sm font-semibold">{{ $t('platform.deletionFiles') }} ({{ deletionPreview.files.length }}) <span class="font-normal text-muted-foreground">({{ formatBytes(deletionPreview.reclaimable_bytes) }})</span></h3>
              <ul class="divide-y rounded-md border px-3 text-xs">
                <li v-for="file in deletionPreview.files.slice(filePage * 50, (filePage + 1) * 50)" :key="`${file.kind}/${file.object_id}/${file.name}`" class="flex items-baseline justify-between gap-3 py-2">
                  <span class="min-w-0 break-all">{{ file.kind }}/{{ file.object_id }}/{{ file.name }}</span>
                  <span class="shrink-0 text-muted-foreground">{{ formatBytes(file.size_bytes) }}</span>
                </li>
              </ul>
              <div v-if="deletionPreview.files.length > 50" class="flex items-center justify-end gap-3 text-xs">
                <Button size="sm" variant="outline" :disabled="filePage === 0" @click="filePage--">{{ $t('platform.previous') }}</Button>
                <span>{{ filePage + 1 }} / {{ Math.ceil(deletionPreview.files.length / 50) }}</span>
                <Button size="sm" variant="outline" :disabled="(filePage + 1) * 50 >= deletionPreview.files.length" @click="filePage++">{{ $t('platform.next') }}</Button>
              </div>
            </section>
            <section v-if="deletionPreview.retained.length" class="space-y-2">
              <h3 class="text-sm font-semibold">{{ $t('platform.deletionRetained') }}</h3>
              <ul class="divide-y rounded-md border px-3 text-sm">
                <li v-for="item in deletionPreview.retained" :key="item.id" class="break-all py-2">
                  <p>{{ item.name }}</p>
                  <code class="text-xs text-muted-foreground">{{ item.id }}</code>
                  <p v-for="file in item.files" :key="file.name" class="mt-1 text-xs text-muted-foreground">{{ file.name }} ({{ formatBytes(file.size_bytes) }})</p>
                </li>
              </ul>
            </section>
          </template>
        </div>
        <AlertDialogFooter class="border-t bg-card px-5 py-3">
          <AlertDialogCancel :disabled="deleting">{{ $t('platform.deletionCancel') }}</AlertDialogCancel>
          <Button variant="destructive" :disabled="deleting || !deletionPreview || !!deletionPreview.blocked.length" @click="confirmDelete">{{ $t('platform.deletionConfirm') }}</Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  </div></AppFrame>
</template>
<script setup lang="ts">
import GuestRecoveryBanner from '@/components/auth/GuestRecoveryBanner.vue'
import { createPagePoller } from '@/utils/pagePolling'
import { translate, statusLabel } from '@/i18n'

import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { nonEmptyQueryValue, useQueryCleanup } from '@/utils/routeQuery'
import AppFrame from '@/components/Layout/appFrame.vue'
import { Button } from '@/components/ui/button'
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import PageHeader from '@/components/workbench/PageHeader.vue'
import WorkspaceLayout from '@/components/workbench/WorkspaceLayout.vue'
import FeedbackState from '@/components/workbench/FeedbackState.vue'
import { useWorkspaceState } from '@/composables/useWorkspace'
import { jobTitle, jobTypeLabel, jobContextLabel, resultRoutes, toolRoutes, statusTone } from '@/utils/taskPresentation'
import { listBackendJobs, getBackendJob, previewBackendJobDeletion, confirmBackendJobDeletion, type JobDeletionPreview, type BackendJobOut, type BackendJobListOut } from '@/api/genovaBackend'
import { toast } from '@/components/ui/toast/use-toast'
import { displayErrorMessage } from '@/utils/requestError'
import { readStoredUserInfo } from '@/utils/guestSession'
import { Copy, Eye, Trash2 } from 'lucide-vue-next'
import { useI18n } from 'vue-i18n'
import { copyText } from '@/utils/clipboard'
const router = useRouter(), route = useRoute()
// Unknown or empty query parameters are removed from the address bar.
useQueryCleanup(route, router, { job_id: nonEmptyQueryValue })
const modules = computed<Record<string, string>>(() => ({ molecule_generation: translate('platform.deNovoGeneration'), molecule_postprocessing: translate('platform.postprocessing'), protein_preparation: translate('platform.proteinPreparation'), property_optimization: translate('platform.leadOptimization') }))
const routes = resultRoutes, restoreRoutes = toolRoutes
const statuses = ['pending', 'queued', 'running', 'blocked', 'cancel_requested', 'succeeded', 'partial_succeeded', 'failed', 'canceled']
const jobs = ref<BackendJobListOut[]>([]), selected = ref<BackendJobOut | null>(null)
const { jobType, status, page, selectedIds, selectedId, detailsOpen, search } = useWorkspaceState('tasks', () => '', { jobType: '', status: '', page: 0, selectedIds: [] as string[], selectedId: '', detailsOpen: false, search: '' })
const error = ref(''), loading = ref(false), hasMore = ref(false), deleting = ref(false), detailLoading = ref(false)
const filteredJobs = computed(() => jobs.value)
const { locale: i18nLocale } = useI18n()
const L = (zh: string, en: string) => i18nLocale.value.startsWith('zh') ? zh : en
const taskHint = computed(() => {
  switch (selected.value?.status) {
    case 'pending': return L('已收到任务，正在安排执行。请勿重复提交。', 'Task received. Waiting for scheduling. No need to resubmit.')
    case 'queued': return L('正在排队。离开页面不会中断任务。', 'Queued. You can leave this page without interrupting the task.')
    case 'running': return L('任务执行中。可稍后从任务列表查看进度。', 'Running. Check progress later in the task list.')
    case 'partial_succeeded': return L('部分步骤未成功。请先核对执行详情和可用结果。', 'Some steps did not succeed. Check the details and available results.')
    case 'failed':
      if (/generated no valid unique molecules/i.test(errorText.value)) {
        return selected.value.params.property_optimization?.engine === 'delete'
          ? L('本轮未生成有效且唯一的分子。恢复参数后，可改选编辑区域或编辑策略，再手动提交。', 'This run returned no valid unique molecules. Restore the parameters, choose another edit region or strategy, and submit again.')
          : L('本轮未生成有效且唯一的分子。请核对输入结构和采样设置后再提交。', 'No valid unique molecules were returned. Review the input structure and sampling settings before resubmitting.')
      }
      return L('请查看下方报错。恢复参数只会打开表单，请检查输入后再提交。', 'Check the error below. Restoring parameters opens a form for review before resubmission.')
    case 'blocked': return L('任务受阻，请检查前置步骤的状态。', 'Task blocked. Check the preceding steps.')
    case 'succeeded': return L('已完成，可查看结果。', 'Complete. Results are available.')
    default: return ''
  }
})
const errorText = computed(() => (selected.value?.tasks || []).map(task => task.error_message).filter(message => message?.trim()).join('\n\n'))
const detailCanView = computed(() => Boolean(selected.value && routes[selected.value.job_type] && ['succeeded', 'partial_succeeded'].includes(selected.value.status)))
const detailHasActions = computed(() => Boolean(selected.value && (detailCanView.value || restoreRoutes[selected.value.job_type] || errorText.value || selected.value.params.postprocessing?.source_job_id)))
async function copyError() {
  if (!errorText.value) return
  try { await copyText(errorText.value); toast({ title: L('报错信息已复制', 'Error text copied') }) }
  catch { toast({ title: L('复制失败，请手动复制报错', 'Copy failed; copy the error text manually'), variant: 'destructive' }) }
}
const canDelete = (job: BackendJobListOut) => !['pending', 'queued', 'running', 'blocked', 'cancel_requested'].includes(job.status)
const selectableJobs = computed(() => jobs.value.filter(canDelete))
const allSelected = computed({
  get: () => selectableJobs.value.length > 0 && selectableJobs.value.every(job => selectedIds.value.includes(job.id)),
  set: (checked: boolean) => { selectedIds.value = checked ? selectableJobs.value.map(job => job.id) : [] },
})
let searchTimer: ReturnType<typeof setTimeout> | undefined
watch(search, () => { clearTimeout(searchTimer); searchTimer = setTimeout(reset, 250) })
let disposed = false, requestId = 0
const poller = createPagePoller(load, () => !deleting.value && (Boolean(error.value) || jobs.value.some(job => !canDelete(job))), 5000, () => !deleting.value)
let detailRequestId = 0
let controller: AbortController | undefined
async function load() {
  const id = ++requestId
  const owner = readStoredUserInfo()?.id
  const detailRevision = ++detailRequestId
  controller?.abort(); controller = new AbortController()
  poller.clear()
  loading.value = true; error.value = ''
  try {
    const result = (await listBackendJobs({ job_type: jobType.value || undefined, status: status.value || undefined,
      search: search.value.trim() || undefined, limit: 51, offset: page.value * 50, signal: controller.signal })).data
    if (disposed || id !== requestId || readStoredUserInfo()?.id !== owner) return
    hasMore.value = result.length > 50; jobs.value = result.slice(0, 50)
    selectedIds.value = selectedIds.value.filter(id => selectableJobs.value.some(job => job.id === id))
    loading.value = false
    if (detailsOpen.value && selected.value) {
      const selectedJobId = selected.value.id
      const detail = (await getBackendJob(selectedJobId, { summary: true, signal: controller.signal })).data
      if (disposed || id !== requestId || readStoredUserInfo()?.id !== owner) return
      if (detailRevision === detailRequestId && selected.value?.id === selectedJobId) selected.value = detail
    }
    poller.schedule()
  } catch (exc: any) {
    if (!disposed && id === requestId && readStoredUserInfo()?.id === owner) {
      error.value = displayErrorMessage(exc)
      poller.schedule(true)
    }
  }
  finally { if (id === requestId) loading.value = false }
}
function changePage(value: number) { selectedIds.value = []; page.value = value; load() }
function reset() { changePage(0) }
const deletionOpen = ref(false), deletionPreview = ref<JobDeletionPreview | null>(null), deletionError = ref(''), filePage = ref(0)
let deletionIds: string[] = []
const deletionGroups = computed(() => [...new Set(deletionPreview.value?.objects.map(item => item.kind) || [])].map(kind => ({
  kind, label: deletionKindLabel(kind), items: deletionPreview.value!.objects.filter(item => item.kind === kind),
})))
function deletionKindLabel(kind: string) {
  const key = `platform.deletionKind_${kind}`
  const label = translate(key)
  return label === key ? kind : label
}
function formatBytes(bytes: number) { return `${(bytes / 1024 / 1024).toFixed(2)} MB` }
function deletionMessage(exc: any) {
  return displayErrorMessage(exc)
}
async function deleteJobs(selection: string[]) {
  if (loading.value || deleting.value) return
  deletionIds = selectableJobs.value.filter(job => selection.includes(job.id)).map(job => job.id)
  if (!deletionIds.length) return
  deletionOpen.value = true; deletionPreview.value = null; deletionError.value = ''; filePage.value = 0; deleting.value = true
  try { deletionPreview.value = (await previewBackendJobDeletion(deletionIds)).data }
  catch (exc: any) { deletionError.value = deletionMessage(exc) }
  finally { deleting.value = false }
}
async function confirmDelete() {
  if (!deletionPreview.value || deleting.value) return
  deleting.value = true; deletionError.value = ''
  try {
    const result = (await confirmBackendJobDeletion(deletionIds, deletionPreview.value.confirmation_token)).data
    const removed = result.deleted_job_ids
    selectedIds.value = selectedIds.value.filter(id => !removed.includes(id))
    if (selected.value && removed.includes(selected.value.id)) { detailsOpen.value = false; selected.value = null; selectedId.value = '' }
    deletionOpen.value = false
    toast({ title: translate('message.批量删除成功'), description: result.cleanup_status === 'pending' ? translate('platform.deletionPending') : String(removed.length) })
    await load()
    if (!error.value && !jobs.value.length && page.value > 0) { page.value--; await load() }
  } catch (exc: any) {
    deletionError.value = deletionMessage(exc)
    if (exc?.response?.data?.detail?.error_code === 'DELETE_PREVIEW_CHANGED') {
      deletionPreview.value = null
      try { deletionPreview.value = (await previewBackendJobDeletion(deletionIds)).data; filePage.value = 0; deletionError.value = translate('platform.deletionChanged') }
      catch (refreshError: any) { deletionError.value = deletionMessage(refreshError) }
    }
  } finally { deleting.value = false }
}
async function showSource(id: string) {
  try {
    const source = (await getBackendJob(id, { summary: true })).data
    await router.push({ path: routes[source.job_type], query: { job_id: id } })
  } catch (exc: any) { error.value = displayErrorMessage(exc) }
}
async function showDetails(id: string) {
  const revision = ++detailRequestId, owner = readStoredUserInfo()?.id
  selectedId.value = id; detailsOpen.value = true; detailLoading.value = true
  try { const result = (await getBackendJob(id, { summary: true })).data; if (!disposed && revision === detailRequestId && selectedId.value === id && readStoredUserInfo()?.id === owner) selected.value = result }
  catch (exc: any) { if (!disposed && revision === detailRequestId) error.value = displayErrorMessage(exc) }
  finally { detailLoading.value = false }
}
watch(() => route.query.job_id, id => { if (id) void showDetails(String(id)) })
function refreshOnConnection() { if (poller.visible() && !deleting.value) void load() }
onMounted(() => { window.addEventListener('online', refreshOnConnection); window.addEventListener('genova:connection-restored', refreshOnConnection); void load(); const id = String(route.query.job_id || selectedId.value); if (id && (route.query.job_id || detailsOpen.value)) void showDetails(id) })
onBeforeUnmount(() => { window.removeEventListener('online', refreshOnConnection); window.removeEventListener('genova:connection-restored', refreshOnConnection); disposed = true; requestId++; controller?.abort(); clearTimeout(searchTimer); poller.dispose() })
</script>
<route lang="yaml">
meta:
  layout: blank
</route>
