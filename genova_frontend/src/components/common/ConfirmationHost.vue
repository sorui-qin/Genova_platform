<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle } from '@/components/ui/alert-dialog'
import { Button } from '@/components/ui/button'
import { completeConfirmation, pendingConfirmation } from '@/composables/useConfirmation'

const { t } = useI18n()
const cancel = () => completeConfirmation(false)
let previousFocus: HTMLElement | null = null

watch(pendingConfirmation, value => {
  if (value) previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null
}, { flush: 'sync' })

function restoreFocus(event: Event) {
  if (pendingConfirmation.value) return
  if (previousFocus?.isConnected) {
    event.preventDefault()
    previousFocus.focus({ preventScroll: true })
  }
  previousFocus = null
}

onMounted(() => {
  window.addEventListener('genova:auth-changing', cancel)
  window.addEventListener('genova:auth-cleared', cancel)
})
onBeforeUnmount(() => {
  window.removeEventListener('genova:auth-changing', cancel)
  window.removeEventListener('genova:auth-cleared', cancel)
  cancel()
})
</script>

<template>
  <AlertDialog :open="Boolean(pendingConfirmation)" @update:open="value => { if (!value) cancel() }">
    <AlertDialogContent class="z-[300]" overlay-class="z-[300]" @close-auto-focus="restoreFocus">
      <AlertDialogHeader>
        <AlertDialogTitle>{{ pendingConfirmation?.title }}</AlertDialogTitle>
        <AlertDialogDescription class="whitespace-pre-line break-words">{{ pendingConfirmation?.message }}</AlertDialogDescription>
      </AlertDialogHeader>
      <AlertDialogFooter>
        <AlertDialogCancel>{{ t('common.cancel') }}</AlertDialogCancel>
        <Button type="button" :variant="pendingConfirmation?.destructive ? 'destructive' : 'default'" @click="completeConfirmation(true)">{{ pendingConfirmation?.confirmLabel }}</Button>
      </AlertDialogFooter>
    </AlertDialogContent>
  </AlertDialog>
</template>
