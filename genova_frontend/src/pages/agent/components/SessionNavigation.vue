<template>
  <aside class="flex min-h-0 flex-col gap-3 rounded-lg border bg-card p-3">
    <div class="flex items-center justify-between gap-2"><span class="text-sm font-semibold">{{ t('agent.ui.history') }}</span><Button size="icon" variant="ghost" class="size-8" :aria-label="t('platform.closeNavigation')" @click="$emit('collapse')"><ChevronLeft class="size-4" aria-hidden="true" /></Button></div>
    <Button :disabled="busy" @click="$emit('create')"><Plus class="size-4" aria-hidden="true" />{{ t('agent.session.newSession') }}</Button>
    <nav class="min-h-0 flex-1 space-y-1 overflow-y-auto" :aria-label="t('agent.ui.history')"><button v-for="item in history" :key="item.id" class="block w-full truncate rounded-md px-3 py-2 text-left text-sm hover:bg-secondary" :class="item.id === current ? 'bg-accent font-medium text-primary' : 'text-muted-foreground'" :disabled="busy && !switching" :title="item.goal" @click="$emit('restore', item.id)">{{ item.goal || t('agent.session.newSession') }}</button></nav>
  </aside>
</template>
<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { ChevronLeft, Plus } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
const { t } = useI18n()
defineProps<{ history: Array<{id:string; goal:string}>; current?:string; busy:boolean; switching?:boolean }>()
defineEmits<{ create:[]; restore:[id:string]; collapse:[] }>()
</script>
