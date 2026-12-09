<script setup lang="ts">
import { cn } from '@/lib/utils'
import { X } from 'lucide-vue-next'
import { ToastClose, type ToastCloseProps } from 'radix-vue'
import { computed, type HTMLAttributes } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps<ToastCloseProps & {
  class?: HTMLAttributes['class']
}>()

const delegatedProps = computed(() => {
  const { class: _, ...delegated } = props

  return delegated
})
const { t } = useI18n()
</script>

<template>
  <ToastClose v-bind="delegatedProps" :aria-label="t('common.close')" :class="cn('absolute right-2 top-2 rounded-md p-1 text-current opacity-70 transition-opacity hover:opacity-100 focus-visible:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring', props.class)">
    <X class="size-4" aria-hidden="true" />
  </ToastClose>
</template>
