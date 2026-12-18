<script setup lang="ts">
import { cn } from '@/lib/utils'
import { X } from 'lucide-vue-next'
import {
  DialogClose,
  DialogContent,
  type DialogContentEmits,
  type DialogContentProps,
  DialogOverlay,
  DialogPortal,
  useForwardPropsEmits,
} from 'radix-vue'
import { computed, type HTMLAttributes } from 'vue'
import { tutorialDocument } from '@/tutorial/document'
import { useI18n } from 'vue-i18n'

const props = defineProps<DialogContentProps & { class?: HTMLAttributes['class'] }>()
const emits = defineEmits<DialogContentEmits>()
const { t } = useI18n()

// The teaching card is teleported outside the dialog. Using it must not dismiss the current pose.
function keepLessonOpen(event: CustomEvent) {
  if (tutorialDocument && event.target instanceof Element && event.target.closest('[data-tour-overlay], [data-tour-header]')) event.preventDefault()
}

const delegatedProps = computed(() => {
  const { class: _, ...delegated } = props

  return delegated
})

const forwarded = useForwardPropsEmits(delegatedProps, emits)
</script>

<template>
  <DialogPortal>
    <DialogOverlay
      class="fixed inset-0 z-50 bg-[color:var(--modal-overlay)]"
    />
    <DialogContent
      v-bind="forwarded"
      @interact-outside="keepLessonOpen"
      :class="
        cn(
          'fixed left-1/2 top-1/2 z-50 grid max-h-[calc(100dvh-3rem)] w-[calc(100vw-3rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 gap-4 overflow-y-auto rounded-xl border bg-card p-5 shadow-sm',
          props.class,
        )"
    >
      <slot />

      <DialogClose
        :aria-label="t('common.close')"
        class="absolute right-4 top-4 inline-flex size-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none"
      >
        <X class="size-4" aria-hidden="true" />
      </DialogClose>
    </DialogContent>
  </DialogPortal>
</template>
