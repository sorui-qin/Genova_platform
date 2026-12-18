<template>
  <article tabindex="-1" data-testid="selection-approval" class="space-y-4 rounded-lg border border-blue-200 bg-white p-4 text-sm">
    <header class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="font-semibold">{{ L('推荐候选集', 'Recommended candidate set') }}</h3>
      <span class="rounded-full bg-amber-50 px-2 py-1 text-xs font-medium text-amber-800">{{ approvalPaused ? L('审批已暂停', 'Approval paused') : L('待批准', 'Awaiting approval') }}</span>
    </header>
    <p v-if="selection.name" class="break-words font-medium">{{ selection.name }}</p>
    <section class="space-y-2">
      <h4 class="text-xs text-slate-500">{{ L('筛选条件（同时满足）', 'Filters (match all)') }}</h4>
      <ul v-if="selection.filters?.length" class="divide-y rounded-md border px-3">
        <li v-for="(rule, index) in selection.filters" :key="index" class="flex items-baseline justify-between gap-3 py-2">
          <span class="min-w-0 break-words">{{ metricLabel(rule.metric) }}</span>
          <strong class="shrink-0 font-medium tabular-nums">{{ operators[rule.op] }} {{ rule.value }}</strong>
        </li>
      </ul>
      <p v-else>{{ L('不限制筛选条件', 'No filters') }}</p>
    </section>
    <dl class="grid grid-cols-2 gap-3 rounded-md bg-slate-50 p-3">
      <div class="col-span-2">
        <dt>{{ L('排序指标', 'Sort metric') }}</dt>
        <dd>{{ metricLabel(selection.sort_by || 'molecule_id') }}</dd>
      </div>
      <div><dt>{{ L('排序方向', 'Order') }}</dt><dd>{{ selection.descending ? L('从高到低', 'High to low') : L('从低到高', 'Low to high') }}</dd></div>
      <div><dt>{{ L('保留数量', 'Keep count') }}</dt><dd>{{ selection.top_k ?? L('全部', 'All') }}</dd></div>
      <div v-if="counts.matched_count != null"><dt>{{ L('符合条件', 'Matching') }}</dt><dd>{{ counts.matched_count }}</dd></div>
      <div v-if="counts.selected_count != null"><dt>{{ L('将保存', 'To save') }}</dt><dd>{{ counts.selected_count }}</dd></div>
    </dl>
    <details>
      <summary class="cursor-pointer text-xs text-slate-500">{{ L('高级选项', 'Advanced') }}</summary>
      <pre class="mt-2 max-h-60 overflow-auto whitespace-pre-wrap break-all text-xs">{{ JSON.stringify(proposal, null, 2) }}</pre>
    </details>
    <Button v-if="!approvalPaused" class="h-auto w-full whitespace-normal" :disabled="busy" @click="$emit('approve')">
      {{ L('批准保存候选集', 'Approve & save candidate set') }}
    </Button>
  </article>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import { useTarPassMetrics, type MetricInfo, type MetricFilter } from '@/components/molecule/useTarPassMetrics'
import type { AgentSessionState } from '@/api/genovaBackend'

const props = defineProps<{
  proposal: AgentSessionState['proposals'][number]
  counts: { matched_count?: number; selected_count?: number }
  metrics: MetricInfo
  busy: boolean
  approvalPaused?: boolean
}>()
defineEmits<{ approve: [] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const { metricLabel } = useTarPassMetrics(() => props.metrics)
const operators = { gt: '>', gte: '≥', lt: '<', lte: '≤', eq: '=' }
const selection = computed<{ name?: string; filters: MetricFilter[]; sort_by?: string; descending: boolean; top_k?: number }>(
  () => props.proposal.payload.selection,
)
</script>

<style scoped>
dt { color: var(--text-secondary); font-size: 12px; }
dd { margin-top: 4px; font-weight: 600; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
</style>
