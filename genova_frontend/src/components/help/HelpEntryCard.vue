<script setup lang="ts">
import { computed } from 'vue'
import { ArrowRight, Check, Link2 } from 'lucide-vue-next'
import type { HelpEntry, HelpLanguage, HelpReference } from '@/api/help'

const props = withDefaults(defineProps<{
  entry: HelpEntry
  language: HelpLanguage
  references: Record<string, HelpReference>
  copied: string
  heading?: 'h2' | 'h3'
}>(), { heading: 'h3' })
defineEmits<{ copy: [id: string] }>()
const text = computed(() => props.entry.translations[props.language])
const zh = computed(() => props.language === 'zh-CN')
const noFixedDefault = computed(() => zh.value ? '未提供固定值' : 'No fixed value specified')
const description = computed(() => {
  const content = [...new Set([text.value.summary, text.value.details, text.value.guidance].filter(Boolean))].join(' ')
  if (props.entry.group !== 'parameters' || !('default' in props.entry)) return content
  const value = props.entry.default
  const defaults = Array.isArray(value)
    ? value.map(objective => `${objective.metric.toUpperCase()} ${objective.mode === 'range' ? `${objective.lower}–${objective.upper}` : `≥ ${objective.lower}`} (${zh.value ? '权重' : 'weight'} ${objective.weight})`).join('; ')
    : value === null ? noFixedDefault.value : String(value)
  return `${zh.value ? `默认值：${defaults}。` : `Default: ${defaults}.`} ${content}`
})
</script>

<template>
  <article :id="entry.id" tabindex="-1" class="help-entry scroll-mt-20 border-b py-5 outline-none">
    <div class="flex items-start justify-between gap-3">
      <component :is="heading" class="font-semibold text-foreground" :class="heading === 'h2' ? 'text-xl' : 'text-base'">{{ text.title }}</component>
      <button type="button" :aria-label="copied === entry.id ? (zh ? '链接已复制' : 'Link copied') : (zh ? '复制条目链接' : 'Copy article link')" :title="zh ? '复制条目链接' : 'Copy article link'" class="shrink-0 rounded p-1 text-muted-foreground hover:bg-secondary hover:text-primary focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary" @click="$emit('copy', entry.id)"><Check v-if="copied === entry.id" class="h-4 w-4" /><Link2 v-else class="h-4 w-4" /></button>
    </div>
    <div v-if="!['parameters', 'guides'].includes(entry.group) && entry.keys.length" class="mt-1.5 flex flex-wrap gap-x-3 gap-y-1"><code v-for="key in entry.keys" :key="key" class="break-all text-xs text-muted-foreground">{{ key }}</code></div>
    <p class="mt-3 whitespace-pre-line text-sm leading-6 text-foreground">{{ description }}</p>
    <RouterLink v-if="entry.route && text.action" :to="entry.route" class="mt-4 inline-flex items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm font-medium text-primary hover:bg-secondary">{{ text.action }}<ArrowRight class="h-4 w-4" aria-hidden="true" /></RouterLink>
    <section v-for="section in text.sections" :key="section.title" class="mt-6">
      <component :is="heading === 'h2' ? 'h3' : 'h4'" class="text-sm font-semibold text-foreground">{{ section.title }}</component>
      <component :is="section.ordered ? 'ol' : 'ul'" class="mt-3 space-y-2 pl-5 text-sm leading-6 text-foreground" :class="section.ordered ? 'list-decimal marker:font-semibold marker:text-primary' : 'list-disc marker:text-muted-foreground'">
        <li v-for="item in section.items" :key="item" class="pl-1">{{ item }}</li>
      </component>
    </section>
    <dl v-if="!['parameters', 'guides'].includes(entry.group) && (text.range || entry.unit || 'default' in entry || entry.references.length)" class="mt-3 flex flex-wrap gap-x-6 gap-y-2 text-xs leading-5">
      <div v-if="text.range" class="flex gap-2"><dt class="shrink-0 text-muted-foreground">{{ zh ? '范围' : 'Range' }}</dt><dd class="text-foreground">{{ text.range }}</dd></div>
      <div v-if="entry.unit" class="flex gap-2"><dt class="text-muted-foreground">{{ zh ? '单位' : 'Unit' }}</dt><dd class="text-foreground">{{ entry.unit }}</dd></div>
      <div v-if="'default' in entry" :class="Array.isArray(entry.default) ? 'w-full' : 'flex gap-2'"><dt class="text-muted-foreground">{{ zh ? '默认值' : 'Default' }}</dt><dd class="text-foreground"><ul v-if="Array.isArray(entry.default)" class="mt-1 space-y-1"><li v-for="(value, index) in entry.default" :key="index"><code>{{ value.metric }}</code>: {{ value.mode === 'range' ? `${value.lower}–${value.upper}` : `≥ ${value.lower}` }}; {{ zh ? '权重' : 'weight' }} {{ value.weight }}</li></ul><template v-else>{{ entry.default === null ? noFixedDefault : entry.default }}</template></dd></div>
      <div v-if="entry.references.length" class="flex gap-2"><dt class="text-muted-foreground">{{ zh ? '参考资料' : 'References' }}</dt><dd class="flex gap-2"><a v-for="id in entry.references" :key="id" :href="references[id].url" :title="references[id].title" :aria-label="references[id].title" target="_blank" rel="noopener noreferrer" class="text-primary hover:underline">[{{ Object.keys(references).indexOf(id) + 1 }}]</a></dd></div>
    </dl>
  </article>
</template>
