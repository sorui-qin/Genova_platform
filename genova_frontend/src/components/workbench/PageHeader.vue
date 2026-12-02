<template>
  <Teleport :to="header.target.value || 'body'" :disabled="!header.target.value">
  <div class="page-header">
    <div class="page-header-copy">
      <h1>{{ title }}</h1>
      <RouterLink v-if="help" :to="help" class="inline-flex items-center gap-1 text-xs text-primary hover:underline"><CircleHelp class="h-4 w-4" aria-hidden="true" />{{ helpLabel || $t('platform.modelHelp') }}</RouterLink>
      <nav v-if="flowAt >= 0" class="flow-track" :aria-label="zh ? '设计流程' : 'Design flow'">
        <div class="flow-thumb" :style="{ transform: `translateX(${thumbAt * 100}%)` }" />
        <RouterLink v-for="(item, i) in flowSteps" :key="i" :to="i === flowAt ? route.fullPath : item.to" class="flow-cell" :class="{ current: i === flowAt }" :aria-current="i === flowAt ? 'step' : undefined">{{ item.label }}</RouterLink>
      </nav>
      <div v-if="$slots.breadcrumb" class="page-header-breadcrumb text-muted-foreground"><slot name="breadcrumb" /></div>
    </div>
    <div v-if="$slots.default" class="flex max-w-full flex-wrap items-center gap-2"><slot /></div>
  </div>
  </Teleport>
</template>
<script lang="ts">
// Where the thumb stood on the previous tool page, so it slides from there when the next page opens.
let lastFlowAt = -1
</script>
<script setup lang="ts">
import { CircleHelp } from 'lucide-vue-next'
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import type { RouteLocationRaw } from 'vue-router'
import { workspaceHeaderKey } from '@/composables/useWorkspace'
defineProps<{ title: string; help?: RouteLocationRaw; helpLabel?: string }>()
const header = inject(workspaceHeaderKey)!
// Flow track on the four tool pages only: the same three steps as on the workbench, the thumb on this page's step.
// The current step links to the address as it is: a bare path would drop the query and reset what the user has selected.
const route = useRoute(), { t, locale } = useI18n()
const zh = computed(() => locale.value.startsWith('zh'))
const flowAt = computed(() => ({ '/protein-preparation': 0, '/molgen': 1, '/molopt': 1, '/postprocessing': 2 } as Record<string, number>)[route.path] ?? -1)
const flowSteps = computed(() => [
  { to: '/protein-preparation', label: t('platform.proteinPreparation') },
  { to: '/molgen', label: zh.value ? '生成或优化' : 'Generate or optimise' },
  { to: '/postprocessing', label: t('platform.postprocessing') },
])
const thumbAt = ref(lastFlowAt >= 0 ? lastFlowAt : flowAt.value)
watch(flowAt, at => { if (at >= 0) thumbAt.value = lastFlowAt = at })
onMounted(() => { header.active.value = true; if (flowAt.value >= 0) requestAnimationFrame(() => { thumbAt.value = lastFlowAt = flowAt.value }) })
onBeforeUnmount(() => { header.active.value = false })
</script>
<style scoped>
.page-header { display: flex; min-width: 0; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; }
.page-header-copy { display: flex; flex: 1 1 auto; min-width: 0; flex-wrap: wrap; align-items: center; gap: 4px 12px; }
.page-header-breadcrumb { flex: 1 1 240px; min-width: 0; font-size: 12px; line-height: 18px; }
.flow-track { position: relative; display: grid; min-width: 0; grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 3px; border: 1px solid var(--border-default); border-radius: 9999px; background: var(--surface-secondary); }
.flow-thumb { position: absolute; top: 3px; bottom: 3px; left: 3px; width: calc((100% - 6px) / 3); border-radius: 9999px; border: 1px solid var(--action-primary); background: var(--surface); transition: transform .45s ease; }
.flow-cell { position: relative; display: flex; min-height: 28px; align-items: center; justify-content: center; padding: 2px 14px; border-radius: 9999px; font-size: 13px; font-weight: 600; line-height: 16px; text-align: center; transition: color .45s ease; }
.flow-cell.current { color: var(--action-primary); }
@media (prefers-reduced-motion: reduce) { .flow-thumb, .flow-cell { transition: none; } }
h1 { max-width: 100%; font-size: 20px; font-weight: 600; line-height: 28px; overflow-wrap: break-word; text-wrap: balance; }
</style>
