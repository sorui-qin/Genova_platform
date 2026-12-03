<template>
  <!-- Above the submit button: what is about to run, then what happens afterwards and how long the last run took. -->
  <div class="submit-notice rounded-md border border-l-4 border-l-primary bg-accent px-3 py-3">
    <div class="flex items-center gap-1.5 text-sm font-semibold text-primary"><Bell class="h-4 w-4" />{{ L('提示', 'Before you submit') }}</div>
    <p class="mt-1.5 text-sm leading-relaxed"><slot /></p>
    <div class="mt-3 border-t pt-2 text-xs leading-relaxed text-slate-500">
      <div class="font-semibold">{{ L('说明', 'Note') }}</div>
      <ul class="mt-1 list-disc space-y-1 pl-4">
        <li>{{ L(`提交后自动转到${toResults ? '这个任务的结果页' : '工作台'}，任务在后台排队运行，可以离开本页。任务结束时页面会弹出提示，也可以点右上角的铃铛查看。`, `After submitting you are taken to ${toResults ? 'the results page of this task' : 'the dashboard'}. The task queues and runs in the background, so you can leave this page. A message appears when it ends; the bell at the top right lists it too.`) }}</li>
        <li v-if="lastRun" data-last-run>{{ L(`用时参考：你上一次 ${engineLabel} 任务运行了 ${lastRun}。`, `For reference: your last ${engineLabel} task ran for ${lastRun}.`) }}</li>
      </ul>
    </div>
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
