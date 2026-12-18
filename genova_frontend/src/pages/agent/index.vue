<template>
  <AppFrame :task="null">
    <div class="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50">
      <PageHeader :title="translate('agent.title')" :help="{ path: '/help', query: { article: 'assistant-workflow' } }" :help-label="translate('platform.operationGuide')">
          <AgentApiNotice header />
      </PageHeader>
      <AgentSessionPanel v-if="agentIdentity" :key="agentIdentity" />
    </div>
  </AppFrame>
</template>
<script setup lang="ts">
import PageHeader from '@/components/workbench/PageHeader.vue'
import { translate } from '@/i18n'
import AppFrame from '@/components/Layout/appFrame.vue'
import AgentApiNotice from './components/AgentApiNotice.vue'
import AgentSessionPanel from './components/AgentSessionPanel.vue'
import { useAgentIdentity } from '@/composables/useAgentIdentity'
const agentIdentity = useAgentIdentity()
</script>
<route lang="yaml">
meta:
  layout: blank
</route>
