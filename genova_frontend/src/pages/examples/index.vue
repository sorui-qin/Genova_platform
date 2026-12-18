<script setup lang="ts">
import '@/assets/module-workbench.css'
import { computed, provide, ref, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { withAppBase } from '@/utils/appBase'
import AppFrame from '@/components/Layout/appFrame.vue'
import PageHeader from '@/components/workbench/PageHeader.vue'
import TarPassPanel from '@/components/molecule/TarPassPanel.vue'
import { Button } from '@/components/ui/button'
import { exampleRuns, exampleManifest, exampleResults, startExample, type ExampleManifest } from '@/api/examples'
import { displayErrorMessage } from '@/utils/requestError'
import { moleculePreviews } from '@/utils/moleculeRenderer'
import ExampleGuide from './components/ExampleGuide.vue'
import previews from './data/previews.json'

provide(moleculePreviews, previews)

const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const router = useRouter(), route = useRoute()
const manifest = ref<ExampleManifest>()
const busy = ref(false), error = ref('')
const run = computed(() => exampleRuns.find(key => key === route.query.run) || 'delete-1')
const results = computed(() => manifest.value && exampleResults(manifest.value, run.value))
const names = computed(() => ({
  'delete-1': L('DELETE 第一轮', 'DELETE Round 1'),
  'delete-2': L('DELETE 第二轮', 'DELETE Round 2'),
  ecloudgen: 'ECloudGen → EPSO',
}))
async function load() {
  error.value = ''
  try { manifest.value = await exampleManifest() }
  catch (e) { error.value = displayErrorMessage(e) }
}
async function start() {
  busy.value = true
  error.value = ''
  try { await startExample(router, run.value) }
  catch (e) { error.value = displayErrorMessage(e) }
  finally { busy.value = false }
}
watch(run, () => { if (manifest.value) error.value = '' })
onMounted(load)
</script>

<template>
  <AppFrame>
    <div class="module-workbench flex flex-col examples">
      <PageHeader :title="$t('platform.workedExamples')">
        <RouterLink class="text-sm text-primary hover:underline" to="/agent/replay">{{ L('Agent 回放', 'Agent replay') }} →</RouterLink>
      </PageHeader>
      <section class="flex flex-wrap items-center justify-between gap-3 border-b bg-card px-4 py-3">
        <div>
          <h2 class="text-sm font-semibold">{{ L('2VT4 交互教程，从蛋白准备到分子优化', '2VT4 tutorial from protein preparation to optimization') }}</h2>
          <p class="mt-1 text-xs text-muted-foreground">{{ L('约 3–5 分钟，使用预计算结果，不提交任务', 'About 3–5 min with precomputed results, no jobs submitted') }}</p>
        </div>
        <Button as-child size="sm"><a :href="withAppBase('tutorial?lang=' + locale)" target="_blank" rel="noopener noreferrer">{{ L('开始交互教程', 'Start guided tutorial') }} ↗</a></Button>
      </section>
      <div class="case-bar">
        <nav :aria-label="$t('platform.examples')" class="flex flex-wrap items-center gap-1">
          <strong class="mr-2 text-base font-semibold">2VT4</strong>
          <RouterLink v-for="key in exampleRuns" :key="key" class="case-link" :to="{ query: { run: key } }"
            :aria-current="key === run ? 'page' : undefined">{{ names[key] }}</RouterLink>
        </nav>
        <div class="case-actions flex flex-wrap items-center gap-3">
          <span class="text-xs text-muted-foreground">{{ L('浏览预计算示例，不提交任务', 'Precomputed results, no jobs submitted') }}</span>
          <Button size="sm" :disabled="busy || !manifest" @click="start">{{ L('打开预填表单', 'Open prefilled form') }} →</Button>
        </div>
      </div>
      <p v-if="error" role="alert" class="px-4 py-3 text-sm text-destructive">{{ error }} <button v-if="!manifest" class="underline" @click="load">{{ $t('platform.retry') }}</button></p>
      <p v-else-if="!manifest" role="status" class="px-4 py-3 text-sm">{{ $t('platform.loading') }}</p>
      <TarPassPanel v-if="manifest && results" :key="run" :example="run" :example-result="results.evaluation" :source-job="results.source"
        :source-job-id="run" :initial-job-id="run" standalone mode="results">
        <template #walkthrough="{ filterReady, applied, setRules }">
          <ExampleGuide :run="run" :manifest="manifest" :filter-ready="filterReady" :applied="applied" @filter="setRules" />
        </template>
      </TarPassPanel>
    </div>
  </AppFrame>
</template>

<style scoped>
.examples { height: auto; min-height: 100%; overflow: visible; }
.case-bar { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 10px; padding: 12px 16px 0; font-size: 14px; }
.case-link { padding: 7px 10px; font-size: 13px; font-weight: 500; border-radius: 6px; color: var(--text-secondary); }
.case-link:hover { background: var(--surface-secondary); }
.case-link[aria-current] { color: var(--action-primary); background: var(--selection-bg); }
.examples :deep(.workbench-results), .examples :deep(.workspace-main), .examples :deep(.tarpass-results) { height: auto; overflow: visible; }
.examples :deep(.workspace-auxiliary:not(.panel-drawer *)) { position: sticky; top: 0; height: 92dvh; align-self: start; }
.examples :deep(.tarpass-result-content) { flex: none; }
.examples :deep(.tarpass-result-content > .workbench-table-scroll) { flex: none; max-height: 72dvh; }
.examples :deep(.workbench-table-scroll :is(th, td)) { padding-inline: 8px; }
.examples :deep(.tarpass-options) { max-height: none; overflow: visible; }
@media (max-width: 600px) {
  .case-bar nav { display: grid; grid-template-columns: auto repeat(2, 1fr); width: 100%; }
  .case-link { padding: 7px 6px; font-size: 12px; text-align: center; }
  .case-link:last-child { grid-column: 2 / 4; }
  .case-actions { width: 100%; justify-content: space-between; }
  .case-actions > span { flex: 1 1 96px; }
}
</style>
<route lang="yaml">
meta:
  layout: blank
</route>
