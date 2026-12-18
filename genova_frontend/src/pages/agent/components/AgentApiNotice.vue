<template>
  <Button v-if="header" type="button" variant="outline" :class="{ 'text-[color:var(--status-pending)]': configured === false }" :title="t('settings.agent_api')" @click="settingsOpen = true">
    <Settings2 class="size-4" aria-hidden="true" />
    <span role="status">{{ configured === false ? t('agent.apiSetup.title') : t('settings.agent_api') }}</span>
  </Button>
  <div v-else-if="configured === false" role="status" class="flex shrink-0 items-center gap-2 rounded-md bg-[color:var(--status-pending-bg)] px-3 py-2 text-sm text-[color:var(--status-pending)]">
    <Info class="size-4 shrink-0" aria-hidden="true" />
    <span class="min-w-0 flex-1">{{ t('agent.apiSetup.title') }}</span>
    <Button type="button" size="sm" variant="outline" @click="settingsOpen = true">{{ t('agent.apiSetup.configure') }}</Button>
  </div>
  <Dialog v-model:open="settingsOpen">
    <DialogContent class="flex max-h-[85dvh] max-w-2xl flex-col gap-0 overflow-hidden p-0" :aria-describedby="undefined">
      <DialogHeader class="border-b px-5 pb-4 pt-5">
        <DialogTitle>{{ t('settings.agent_api') }}</DialogTitle>
      </DialogHeader>
      <AgentApiSettings v-if="settingsOpen" embedded />
    </DialogContent>
  </Dialog>
</template>

<script setup lang="ts">
import { computed, defineAsyncComponent, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useQuery } from '@tanstack/vue-query'
import { Info, Settings2 } from 'lucide-vue-next'
import { getAgentSettings } from '@/api/genovaBackend'
import { useAgentIdentity } from '@/composables/useAgentIdentity'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'

const AgentApiSettings = defineAsyncComponent(() => import('@/pages/settings/components/AgentApiSettings.vue'))
const { t } = useI18n()
defineProps<{ header?: boolean }>()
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
