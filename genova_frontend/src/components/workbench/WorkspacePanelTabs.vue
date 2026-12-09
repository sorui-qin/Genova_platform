<template>
  <div ref="root" class="contents">
    <!-- In a side panel whose only other view is the assistant: one title, and the assistant is reached from an ask bar pinned to the panel's bottom. -->
    <template v-if="paired">
      <div class="flex min-w-0 items-center gap-3">
        <Button v-if="model === 'assistant'" variant="outline" size="sm" @click="model = tabs[0].value"><ArrowLeft class="h-4 w-4" aria-hidden="true" />{{ zh ? `返回${tabs[0].label}` : `Back to ${tabs[0].label.toLowerCase()}` }}</Button>
        <h2 class="text-base font-semibold">{{ model === 'assistant' ? (zh ? '智能助手' : 'Assistant') : tabs[0].value === 'parameters' ? (zh ? '任务参数' : 'Task parameters') : tabs[0].label }}</h2>
      </div>
      <Teleport v-if="tabs.length === 2 && model !== 'assistant'" :to="panel">
        <button type="button" class="ask-bar" @click="ask"><Bot class="h-4 w-4 shrink-0" aria-hidden="true" /><span>{{ zh ? '向助手提问…' : 'Ask the assistant…' }}</span></button>
      </Teleport>
    </template>
    <div v-else-if="mounted" role="tablist" :aria-label="label" class="flex min-w-0 flex-wrap gap-1">
      <Button v-for="(tab, index) in tabs" :key="tab.value" :ref="element => buttons[index] = element" role="tab" :aria-selected="model === tab.value" :tabindex="model === tab.value ? 0 : -1" :variant="model === tab.value ? 'secondary' : 'ghost'" size="sm" @click="model = tab.value" @keydown="move($event, index)">{{ tab.label }}</Button>
    </div>
  </div>
</template>
<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowLeft, Bot } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
const props = defineProps<{ tabs: Array<{ value: string; label: string }>; label: string }>()
const model = defineModel<string>({ required: true })
const { locale } = useI18n()
const zh = computed(() => locale.value.startsWith('zh'))
const root = ref<HTMLElement>(), panel = ref<HTMLElement | null>(null), mounted = ref(false)
const paired = computed(() => Boolean(panel.value) && props.tabs.length > 0 && props.tabs.length <= 2 && (props.tabs.length === 1 || props.tabs[1].value === 'assistant'))
onMounted(() => { panel.value = root.value?.closest<HTMLElement>('aside.workspace-auxiliary') || null; mounted.value = true })
async function ask() {
  model.value = 'assistant'
  await nextTick()
  setTimeout(() => panel.value?.querySelector('textarea')?.focus(), 300)   // the assistant view mounts on first open
}
const buttons: any[] = []
async function move(event: KeyboardEvent, index: number) {
  const count = props.tabs.length
  const next = { ArrowLeft: (index + count - 1) % count, ArrowRight: (index + 1) % count, Home: 0, End: count - 1 }[event.key]
  if (next === undefined) return
  event.preventDefault()
  model.value = props.tabs[next].value
  await nextTick()
  buttons[next]?.$el?.focus()
}
</script>
<style scoped>
.ask-bar { display: flex; width: 100%; flex-shrink: 0; align-items: center; gap: 10px; padding: 12px 16px; border-top: 0.5px solid var(--border-default); background: var(--surface); color: var(--text-secondary); cursor: text; }
.ask-bar span { display: flex; height: 36px; flex: 1; align-items: center; padding: 0 12px; border: 0.5px solid var(--border-default); border-radius: 6px; background: var(--surface-secondary); font-size: 14px; }
</style>
