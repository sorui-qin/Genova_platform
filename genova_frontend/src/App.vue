<script setup lang="ts">
import { defineAsyncComponent, onBeforeUnmount, shallowRef, watch } from 'vue'
import { tutorialDocument } from '@/tutorial/document'
import { guide } from '@/tutorial/v2/runtime'
import Loading from '@/components/Loading/index.vue'
import { useToast } from '@/components/ui/toast/use-toast'
import { completeConfirmation, pendingConfirmation } from '@/composables/useConfirmation'

const Tour = tutorialDocument ? defineAsyncComponent(() => import('@/tutorial/v2/Tour.vue')) : null
const { toasts } = useToast()
const Toaster = defineAsyncComponent(() => import('@/components/ui/toast/Toaster.vue'))
const ConfirmationHost = shallowRef<typeof import('@/components/common/ConfirmationHost.vue').default>()

// Keep cancellation active while the first dialog loads, and keep its host mounted to restore focus.
const cancel = () => completeConfirmation(false)
window.addEventListener('genova:auth-changing', cancel)
window.addEventListener('genova:auth-cleared', cancel)
onBeforeUnmount(() => {
  window.removeEventListener('genova:auth-changing', cancel)
  window.removeEventListener('genova:auth-cleared', cancel)
  cancel()
})
watch(pendingConfirmation, async value => {
  if (!value || ConfirmationHost.value) return
  try {
    ConfirmationHost.value = (await import('@/components/common/ConfirmationHost.vue')).default
  } catch (error) {
    cancel()
    console.error(error)
  }
}, { immediate: true })

const VueQueryDevtools = import.meta.env.DEV && import.meta.env.VITE_DEVTOOLS === 'true'
  ? defineAsyncComponent(() => import('@tanstack/vue-query-devtools').then(module => module.VueQueryDevtools))
  : null
</script>

<template>
  <Toaster v-if="toasts.length" />
  <component :is="ConfirmationHost" v-if="ConfirmationHost" />
  <VueQueryDevtools v-if="VueQueryDevtools" />

  <Tour v-if="Tour" />
  <Suspense>
    <router-view v-slot="{ Component }">
      <component :is="Component" :key="tutorialDocument ? guide.revision.value : undefined" />
    </router-view>

    <template #fallback>
      <Loading />
    </template>
  </Suspense>
</template>
