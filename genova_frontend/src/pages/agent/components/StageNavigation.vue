<template>
  <nav class="stage-navigation shrink-0 space-y-2" :class="{ 'stage-navigation-en': !locale.startsWith('zh') }" :aria-label="L('当前任务进度','Current task progress')">
    <div class="stage-track">
      <button
        v-for="(stage, index) in stages"
        :key="stage.key"
        type="button"
        class="stage-button"
        :class="{ 'stage-current': stage.current, 'stage-complete': ['succeeded','ready','skipped'].includes(stage.status), 'stage-failed': stage.status === 'failed' }"
        :aria-current="stage.current ? 'step' : undefined"
        @click="$emit('select', stage)"
      >
        <span class="stage-index" aria-hidden="true">{{ ['succeeded','ready','skipped'].includes(stage.status) ? '✓' : index + 1 }}</span>
        <span class="stage-copy min-w-0 text-left">
          <span class="stage-label">{{ label(stage.key) }}</span>
          <span class="stage-state" :data-status="stage.status">
            <span class="stage-state-dot" aria-hidden="true" />
            <span class="stage-state-text">{{ state(stage.status) }}</span>
          </span>
        </span>
      </button>
    </div>
    <p v-if="blocker" role="status" class="rounded-lg bg-blue-50/60 px-3 py-2 text-xs leading-relaxed text-blue-800">{{ blocker }}</p>
  </nav>
</template>
<script setup lang="ts">
import { useI18n } from 'vue-i18n'
defineProps<{stages:Array<{key:string;status:string;current?:boolean;job_id?:string}>;blocker?:string}>()
defineEmits<{select:[stage:{key:string;status:string;job_id?:string}]}>()
const { locale } = useI18n()
const L=(zh:string,en:string)=>locale.value.startsWith('zh')?zh:en
const label = (key: string) => ({
  input: L('输入', 'Input'),
  preparation: L('蛋白准备', 'Protein Preparation'),
  site: L('位点与输入', 'Site and inputs'),
  generation: L('生成 / 优化', 'Generation / optimization'),
  postprocessing: L('评价与筛选', 'Evaluation & Screening'),
  selection: L('结果与候选', 'Results & candidates'),
}[key] || key)
const state = (value: string) => ({
  pending: L('待开始', 'Not started'),
  waiting: L('待处理', 'Needs input'),
  awaiting_approval: L('待批准', 'Awaiting approval'),
  awaiting_postprocessing_approval: L('待批准评价', 'Awaiting evaluation approval'),
  authorized: L('已授权', 'Authorized'),
  running: L('执行中', 'Running'),
  queued: L('排队中', 'Queued'),
  succeeded: L('已完成', 'Completed'),
  ready: L('已就绪', 'Ready'),
  failed: L('失败', 'Failed'),
  skipped: L('已跳过', 'Skipped'),
  partial_succeeded: L('部分完成', 'Partially completed'),
  blocked: L('等待前置步骤', 'Waiting for prior steps'),
  canceled: L('已取消', 'Canceled'),
}[value] || value)
</script>
<style scoped>
.stage-navigation { width: 100%; border-bottom: 0.5px solid var(--border-default); }
.stage-track { display: flex; gap: 10px; min-width: 0; align-items: stretch; overflow-x: auto; scrollbar-width: thin; }
.stage-button { position: relative; display: flex; flex: 1 0 auto; align-items: center; justify-content: center; gap: 8px; min-height: 60px; border-bottom: 2px solid transparent; padding: 7px 6px 9px; color: var(--text-secondary); font-size: 12px; transition: background-color 250ms ease-out; }
.stage-button:not(:last-child)::after { position: absolute; top: 50%; left: 100%; width: 10px; border-top: 0.5px solid var(--border-default); content: ''; pointer-events: none; }
.stage-button:hover { background: var(--surface-secondary); }
.stage-button:focus-visible { outline: 2px solid var(--action-primary); outline-offset: -2px; }
.stage-index { display: grid; width: 22px; height: 22px; flex-shrink: 0; place-items: center; border: 0.5px solid var(--border-default); border-radius: 50%; background: var(--surface-secondary); font-size: 12px; font-weight: 500; }
.stage-label { display: block; color: var(--text-primary); font-size: 14px; font-weight: 500; line-height: 20px; white-space: nowrap; }
.stage-state { display: flex; align-items: flex-start; gap: 5px; margin-top: 3px; color: var(--text-secondary); font-size: 12px; line-height: 18px; white-space: nowrap; }
.stage-state-dot { width: 6px; height: 6px; flex-shrink: 0; margin-top: 6px; border-radius: 50%; background: currentColor; }
.stage-state-text { min-width: 0; }
.stage-current { border-bottom-color: var(--action-primary); color: var(--action-primary); }
.stage-current .stage-label { color: var(--action-primary); font-weight: 600; }
.stage-current .stage-index { border-color: var(--border-emphasis); background: var(--selection-bg); color: var(--action-primary); }
.stage-current .stage-state { color: var(--action-secondary-text); }
.stage-complete .stage-index { border-color: var(--status-success-bg); background: var(--status-success-bg); color: var(--status-success); }
.stage-state:is([data-status="succeeded"], [data-status="ready"]) { color: var(--status-success); }
.stage-state:is([data-status="running"], [data-status="authorized"]) { color: var(--action-primary); }
.stage-state:is([data-status="waiting"], [data-status="awaiting_approval"], [data-status="awaiting_postprocessing_approval"], [data-status="queued"], [data-status="blocked"], [data-status="partial_succeeded"]) { color: var(--status-pending); }
.stage-failed .stage-state { color: var(--status-failed); }
.stage-failed .stage-index { border-color: var(--status-failed-bg); background: var(--status-failed-bg); color: var(--status-failed); }
.stage-navigation-en .stage-track { gap: 6px; }
.stage-navigation-en .stage-button { flex: 1 0 106px; align-items: flex-start; justify-content: flex-start; gap: 4px; padding: 7px 4px; }
.stage-navigation-en .stage-button:not(:last-child)::after { top: 17px; width: 6px; }
.stage-navigation-en .stage-index { width: 20px; height: 20px; }
.stage-navigation-en .stage-copy { flex: 1; }
.stage-navigation-en .stage-label { min-height: 36px; font-size: 12px; line-height: 18px; white-space: normal; overflow-wrap: break-word; }
.stage-navigation-en .stage-state-text { white-space: normal; overflow-wrap: break-word; }
@media (prefers-reduced-motion: reduce) { .stage-button { transition: none; } }
</style>
