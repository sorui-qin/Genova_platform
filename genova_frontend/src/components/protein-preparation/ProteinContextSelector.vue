<template>
  <div class="space-y-2">
    <Label>{{ $t('platform.proteinContextLabel') }}</Label>
    <Popover v-model:open="open">
      <PopoverTrigger as-child>
        <Button type="button" variant="outline" class="h-9 w-full justify-between text-left font-normal" :aria-label="$t('platform.proteinContextLabel')" :aria-expanded="open">
          <span class="min-w-0 flex-1 truncate" :class="!modelValue && 'text-muted-foreground'">{{ selectedName || $t('platform.selectAPreparedContext') }}</span>
          <ChevronsUpDown class="size-4 shrink-0 text-muted-foreground" aria-hidden="true" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" :aria-label="$t('platform.proteinContextLabel')" class="flex w-[max(18rem,var(--radix-popover-trigger-width))] flex-col overflow-hidden p-0">
        <Command :model-value="modelValue" :display-value="() => ''" v-model:search-term="search" :filter-function="items => items" :reset-search-term-on-blur="false" class="h-auto min-h-0 flex-1 rounded-none">
          <CommandInput class="h-10" maxlength="200" :aria-label="$t('platform.search')" :placeholder="$t('platform.search')" />
          <CommandList ref="list" class="h-64 min-h-0 max-h-none p-1" :aria-busy="loading">
            <div v-if="loadError" role="alert" class="space-y-2 px-3 py-3 text-center">
              <p class="text-xs text-destructive">{{ loadError }}</p>
              <Button type="button" size="sm" variant="outline" @click="retryLoad">{{ $t('platform.retry') }}</Button>
            </div>
            <CommandItem v-if="modelValue" value="clear-current-selection" :disabled="loading" class="gap-2 text-muted-foreground" @select.prevent="selectContext('')">
              <X class="size-4 shrink-0" aria-hidden="true" />{{ $t('platform.clearSelection') }}
            </CommandItem>
            <CommandItem v-if="selectedOffPage" :value="modelValue" :disabled="loading" class="gap-2" @select.prevent="open = false">
              <Check class="size-4 shrink-0 text-primary" aria-hidden="true" /><span class="min-w-0 flex-1 truncate" :title="selectedName">{{ selectedName }}</span>
            </CommandItem>
            <CommandItem v-for="item in contexts" :key="item.id" :value="item.id" :disabled="loading || !item.ready || searchPending" class="gap-2 px-2 py-2" @select.prevent="selectContext(item.id)">
              <Check class="size-4 shrink-0 text-primary" :class="item.id === modelValue ? 'opacity-100' : 'opacity-0'" aria-hidden="true" />
              <span class="min-w-0 flex-1 truncate" :title="item.name">{{ item.name }}</span>
              <span v-if="!item.ready" class="shrink-0 text-xs text-muted-foreground">{{ $t('platform.unavailable') }}</span>
            </CommandItem>
            <p v-if="!loadError && !loading && !contexts.length" class="px-3 py-8 text-center text-sm text-muted-foreground">{{ $t('platform.noMatchingRecords') }}</p>
          </CommandList>
        </Command>
        <div class="flex shrink-0 items-center justify-between gap-2 border-t px-3 py-2">
          <Button type="button" size="sm" variant="outline" :disabled="loading || searchPending || page === 0" @click="changePage(page - 1)">{{ $t('platform.previous') }}</Button>
          <span class="flex items-center gap-1.5 text-xs text-muted-foreground" aria-live="polite">
            <LoaderCircle class="size-3.5" :class="loading ? 'animate-spin' : 'invisible'" aria-hidden="true" />
            {{ $t('platform.pageNumber', { page: page + 1 }) }}
            <span v-if="loading" class="sr-only">{{ $t('platform.loading') }}</span>
          </span>
          <Button type="button" size="sm" variant="outline" :disabled="loading || searchPending || !hasMore" @click="changePage(page + 1)">{{ $t('platform.next') }}</Button>
        </div>
      </PopoverContent>
    </Popover>
    <slot />
    <slot name="actions"><div class="flex flex-wrap gap-2">
      <Button size="sm" variant="outline" class="text-primary" @click="$emit('create')">{{ $t('platform.createProteinContext') }}</Button>
      <Button v-if="modelValue" size="sm" variant="outline" class="text-primary" @click="$emit('edit')">{{ $t('platform.editReprepare') }}</Button>
    </div></slot>
  </div>
</template>

<script setup lang="ts">
import { translate } from '@/i18n'

import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Check, ChevronsUpDown, LoaderCircle, X } from 'lucide-vue-next'
import { listProteinContexts } from '@/api/proteinContext'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { Command, CommandInput, CommandItem, CommandList } from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import type { ProteinContext, ProteinContextListItem } from '@/types/proteinContext'
import { displayErrorMessage } from '@/utils/requestError'

const props = defineProps<{ modelValue: string; context?: ProteinContext | null }>()
const emit = defineEmits<{
  select: [id: string, context?: ProteinContextListItem]
  create: []
  edit: []
  error: [message: string]
}>()
const contexts = ref<ProteinContextListItem[]>([])
const selectedContext = ref<ProteinContextListItem | null>(null)
const open = ref(false)
const loading = ref(false)
const search = ref(''), page = ref(0), hasMore = ref(false)
const loadedSearch = ref(''), loadError = ref('')
const list = ref<InstanceType<typeof CommandList> | null>(null)
const selectedOffPage = computed(() => Boolean(props.modelValue) && !contexts.value.some(item => item.id === props.modelValue))
const selectedName = computed(() => {
  if (!props.modelValue) return ''
  return contexts.value.find(item => item.id === props.modelValue)?.name
    || (props.context?.id === props.modelValue ? props.context.name : '')
    || (selectedContext.value?.id === props.modelValue ? selectedContext.value.name : '')
    || props.modelValue
})
const searchPending = computed(() => search.value.trim() !== loadedSearch.value)
let controller: AbortController | undefined, revision = 0
let searchTimer: ReturnType<typeof setTimeout> | undefined
let requestedPage = 0

function selectContext(id: string) {
  if (loading.value) return
  selectedContext.value = contexts.value.find(item => item.id === id) || null
  emit('select', id, selectedContext.value || undefined)
  open.value = false
}
async function load(targetPage = 0) {
  requestedPage = targetPage
  const current = ++revision
  controller?.abort(); controller = new AbortController()
  const query = search.value.trim()
  loading.value = true
  loadError.value = ''
  try {
    const result = (await listProteinContexts({ limit: 21, offset: targetPage * 20, search: query || undefined, signal: controller.signal })).data
    if (current !== revision) return
    page.value = targetPage
    loadedSearch.value = query
    hasMore.value = result.length > 20
    contexts.value = result.slice(0, 20)
    const selected = contexts.value.find(item => item.id === props.modelValue)
    if (selected) selectedContext.value = selected
    await nextTick()
    if (list.value?.$el) list.value.$el.scrollTop = 0
  } catch (error: any) {
    if (current !== revision) return
    loadError.value = displayErrorMessage(error, translate('platform.failedToLoadProteinContexts'))
    emit('error', loadError.value)
    await nextTick()
    if (list.value?.$el) list.value.$el.scrollTop = 0
  } finally {
    if (current === revision) loading.value = false
  }
}
function changePage(value: number) { if (!loading.value && !searchPending.value) void load(value) }
function retryLoad() { void load(searchPending.value ? 0 : requestedPage) }
watch(search, () => {
  clearTimeout(searchTimer)
  revision++; controller?.abort()
  loading.value = true
  loadError.value = ''
  searchTimer = setTimeout(() => void load(0), 250)
})
onMounted(() => load())
onBeforeUnmount(() => {
  revision++; controller?.abort(); clearTimeout(searchTimer)
})
</script>
