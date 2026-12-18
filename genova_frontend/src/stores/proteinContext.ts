import { getProteinContext } from '@/api/proteinContext'
import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { isGuestUser } from '@/utils/guestSession'
import { type ProteinAnalysis, type ProteinContext } from '@/types/proteinContext'
import { createPagePoller } from '@/utils/pagePolling'

export const useProteinContextStore = defineStore(
  'protein-context',
  () => {
    const proteinDatasetId = ref('')
    const proteinFileId = ref('')
    const contextId = ref('')
    const analysis = ref<ProteinAnalysis | null>(null)
    const context = ref<ProteinContext | null>(null)
    const returnPath = ref('/molgen')
    let poller: ReturnType<typeof createPagePoller> | undefined
    let users = 0, revision = 0
    let controller: AbortController | undefined
    const pending = () => Boolean(context.value && Object.values(context.value.compatibility?.models || {}).some(row => row.status === 'pending'))

    // A guest's one job slot is held until all models in this validation job finish.
    const guestValidationPending = computed(() => Boolean(context.value?.compatibility?.job_id && pending() && isGuestUser()))

    async function refresh() {
      if (!poller?.visible() || !pending()) return
      const id = contextId.value, current = ++revision
      controller?.abort(); controller = new AbortController()
      try {
        const result = await getProteinContext(id, controller.signal)
        if (current === revision && poller?.active() && contextId.value === id) setContext(result.data)
      } catch {
        if (current === revision && poller?.active()) poller.schedule(true)
      }
    }

    function startPolling() {
      if (!users++) {
        poller = createPagePoller(refresh, pending, 2000)
        poller.schedule()
      }
      return () => {
        if (--users === 0) {
          revision++; controller?.abort(); poller?.dispose(); poller = undefined
        }
      }
    }

    function setContext(value: ProteinContext) {
      revision++; controller?.abort(); poller?.clear()
      if (value.version !== 4 || value.status === 'archived') { clear(); return }
      context.value = value
      contextId.value = value.id
      proteinDatasetId.value = value.artifacts.effective_receptor.dataset_id
      proteinFileId.value = value.artifacts.effective_receptor.file_id
      poller?.schedule()
    }

    function clear() {
      revision++; controller?.abort(); poller?.clear()
      proteinDatasetId.value = ''
      proteinFileId.value = ''
      contextId.value = ''
      analysis.value = null
      context.value = null
    }

    return {
      proteinDatasetId,
      proteinFileId,
      contextId,
      analysis,
      context,
      returnPath,
      setContext,
      startPolling,
      guestValidationPending,
      clear,
    }
  },
  { persist: true },
)
