<template>
  <nav class="stage-navigation shrink-0 space-y-2" :aria-label="L('当前任务进度','Current task progress')">
    <div class="flex min-w-0 gap-1 overflow-x-auto pb-1"><button v-for="(stage, index) in stages" :key="stage.key" type="button" class="stage-button" :class="{ 'stage-current': stage.current, 'stage-complete': ['succeeded','ready','skipped'].includes(stage.status) }" :aria-current="stage.current ? 'step' : undefined" @click="$emit('select', stage)"><span class="stage-index" aria-hidden="true">{{ ['succeeded','ready','skipped'].includes(stage.status) ? '✓' : index + 1 }}</span><span class="min-w-0 text-left"><span class="block whitespace-nowrap font-medium">{{ label(stage.key) }}</span><span class="stage-state">{{ state(stage.status) }}</span></span></button></div>
    <p v-if="blocker" role="status" class="rounded-lg bg-blue-50/60 px-3 py-2 text-xs leading-relaxed text-blue-800">{{ blocker }}</p>
  </nav>
</template>
<script setup lang="ts">
import { useI18n } from 'vue-i18n'
defineProps<{stages:Array<{key:string;status:string;current?:boolean;job_id?:string}>;blocker?:string}>()
defineEmits<{select:[stage:{key:string;status:string;job_id?:string}]}>()
const { locale } = useI18n()
const L=(zh:string,en:string)=>locale.value.startsWith('zh')?zh:en
const label=(key:string)=>({input:L('输入','Input'),preparation:L('蛋白准备','Protein'),site:L('位点与输入','Site and inputs'),generation:L('生成 / 优化','Generate / optimize'),postprocessing:L('评价与筛选','Evaluation'),selection:L('结果与候选','Results')}[key]||key)
const state=(value:string)=>({pending:L('待开始','Pending'),waiting:L('待处理','Needs input'),awaiting_approval:L('待批准','Approval'),awaiting_postprocessing_approval:L('待批准评价','Evaluation approval'),authorized:L('已授权','Authorized'),running:L('执行中','Running'),queued:L('排队中','Queued'),succeeded:L('已完成','Complete'),ready:L('已就绪','Ready'),failed:L('失败','Failed'),skipped:L('已跳过','Skipped'),partial_succeeded:L('部分完成','Partial'),blocked:L('等待前置步骤','Blocked'),canceled:L('已取消','Canceled')}[value]||value)
</script>
<style scoped>
.stage-navigation { border-bottom: 0.5px solid var(--border-default); padding-bottom: 10px; }
.stage-button { display: flex; flex: 1 0 auto; align-items: center; gap: 6px; border: 0.5px solid transparent; border-radius: 6px; padding: 6px 8px; color: var(--text-secondary); font-size: 12px; transition: background-color 250ms ease-out; }
.stage-button:hover { background: var(--surface-secondary); }
.stage-index { display: grid; width: 24px; height: 24px; flex-shrink: 0; place-items: center; border: 0.5px solid var(--border-default); border-radius: 4px; background: var(--surface); font-size: 12px; }
.stage-state { display: block; margin-top: 2px; color: var(--text-secondary); font-size: 12px; white-space: nowrap; }
.stage-current { border-color: var(--border-emphasis); background: var(--selection-bg); color: var(--action-primary); }
.stage-current .stage-index { border-color: var(--action-primary); background: var(--action-primary); color: white; }
.stage-current .stage-state { color: var(--action-secondary-text); }
.stage-complete .stage-index { border-color: var(--status-success-bg); background: var(--status-success-bg); color: var(--status-success); }
</style>
