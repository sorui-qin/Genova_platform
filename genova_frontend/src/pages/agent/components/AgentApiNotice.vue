<template>
  <div v-if="configured === false" role="note" class="flex shrink-0 flex-wrap items-start gap-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-950">
    <Info class="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <p class="font-medium">{{ t('agent.apiSetup.title') }}</p>
        <Button type="button" size="sm" variant="outline" @click="settingsOpen = true">{{ t('agent.apiSetup.configure') }}</Button>
      </div>
      <p class="mt-1 text-xs leading-relaxed">{{ t('agent.apiSetup.description') }}</p>
    </div>
  </div>
  <Dialog v-model:open="settingsOpen">
    <DialogContent class="flex max-h-[85dvh] max-w-2xl flex-col gap-0 overflow-hidden p-0" :aria-describedby="undefined">
      <DialogHeader class="border-b px-5 pb-4 pt-5">
        <DialogTitle>{{ t('settings.agent_api') }}</DialogTitle>
      </DialogHeader>
      <AgentApiSettings embedded />
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuery } from '@tanstack/vue-query'
import { Info } from 'lucide-vue-next'
import { getAgentSettings } from '@/api/genovaBackend'
import { useAgentIdentity } from '@/composables/useAgentIdentity'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import AgentApiSettings from '@/pages/settings/components/AgentApiSettings.vue'

const { t } = useI18n()
const identity = useAgentIdentity()
const settingsOpen = ref(false)
watch(identity, () => { settingsOpen.value = false })
const { data: configured } = useQuery({
  queryKey: computed(() => ['agent-api-readiness', identity.value]),
  enabled: computed(() => Boolean(identity.value)),
  staleTime: 0,
  queryFn: async () => {
    const { data } = await getAgentSettings()
    const activeProfile = data.profiles.find(profile => profile.id === data.active_profile_id)
    if (!data.model) return false
    return activeProfile?.auth_type === 'chatgpt'
      ? activeProfile.connection_status === 'connected'
      : data.has_api_key
  },
})
</script>
