<template>
  <!-- Above the submit button: what is about to run, then what happens afterwards and how long the last run took. -->
  <div class="submit-notice rounded-lg border border-info/20 bg-info-surface p-3">
    <div class="flex items-center gap-1.5 text-sm font-semibold text-info-foreground"><Bell class="h-4 w-4" />{{ L('提示', 'Before you submit') }}</div>
    <p class="mt-2 text-sm leading-relaxed"><slot /></p>
    <p class="mt-2 text-xs leading-relaxed text-muted-foreground">{{ L(`提交后进入${toResults ? '任务结果页' : '工作台'}，任务在后台排队运行。完成后可在右上角通知中查看。`, `After submission, the task runs in the background. You will be taken to ${toResults ? 'the task results' : 'the dashboard'} and notified when it completes.`) }}</p>
    <p v-if="lastRun" data-last-run class="mt-1 text-xs text-muted-foreground">{{ L(`上次 ${engineLabel} 任务用时：${lastRun}。`, `Last ${engineLabel} run: ${lastRun}.`) }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Bell } from 'lucide-vue-next'
import { getBackendJob, listBackendJobs } from '@/api/genovaBackend'

const props = defineProps<{ jobType: string; engine?: string; engineLabel: string; toResults?: boolean }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const lastRun = ref('')

function span(ms: number) {
  const minutes = Math.round(ms / 60000), h = Math.floor(minutes / 60), m = minutes % 60
  if (minutes < 1) return L('不到 1 分钟', 'under a minute')
  return L(`${h ? `${h} 小时 ` : ''}${m || !h ? `${m} 分钟` : ''}`.trim(), `${h ? `${h} h ` : ''}${m || !h ? `${m} min` : ''}`.trim())
}

// ponytail: one past run of the same engine, read from the user's own job list; replace with a platform estimate (queue + runtime) when the backend offers one.
watch(() => props.engine, async engine => {
  lastRun.value = ''
  try {
    const { data } = await listBackendJobs({ job_type: props.jobType, status: 'succeeded', limit: 20 })
    const last = data.find(job => !engine || job.params?.[props.jobType]?.engine === engine)
    if (!last) return
    const job = (await getBackendJob(last.id)).data
    if (props.engine === engine && job.started_at && job.finished_at) lastRun.value = span(Date.parse(job.finished_at) - Date.parse(job.started_at))
  } catch { /* the line is optional */ }
}, { immediate: true })
</script>
