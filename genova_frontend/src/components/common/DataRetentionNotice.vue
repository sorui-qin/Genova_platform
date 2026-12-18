<template>
  <template v-if="relevant && retention.policy?.enabled">
    <Dialog :open="showDialog" @update:open="value => { if (!value) dismiss() }">
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{{ t('platform.retentionTitle') }}</DialogTitle>
          <DialogDescription class="pt-2 leading-relaxed">{{ t('platform.retentionNotice', { days: retention.policy.retention_days }) }}</DialogDescription>
        </DialogHeader>
        <p v-if="graceEnd" class="text-sm">{{ t('platform.retentionGrace', { date: graceEnd }) }}</p>
        <DialogFooter><Button @click="dismiss">{{ t('platform.retentionAcknowledge') }}</Button></DialogFooter>
      </DialogContent>
    </Dialog>
  </template>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogFooter } from '@/components/ui/dialog'
import { useRetentionStore } from '@/stores/retention'
import { readStoredUserInfo } from '@/utils/guestSession'

const route = useRoute()
const { t, locale } = useI18n()
const retention = useRetentionStore()
const showDialog = ref(false)
const relevant = computed(() => /^\/(datacenter|protein-preparation|molgen|molopt|postprocessing|results|agent)(\/|$)/.test(route.path))
const acknowledgmentKey = computed(() => `genova:retention:${import.meta.env.BASE_URL}:${readStoredUserInfo()?.id || ''}:${retention.policy?.first_enabled_at}`)
const graceEnd = computed(() => {
  if (!retention.policy?.first_enabled_at) return ''
  const end = Date.parse(retention.policy.first_enabled_at) + retention.policy.retention_days * 86400000
  return end > Date.now() ? new Date(end).toLocaleString(locale.value) : ''
})

function dismiss() {
  showDialog.value = false
  try { localStorage.setItem(acknowledgmentKey.value, '1') } catch { /* Storage may be disabled. */ }
}

watch(() => route.path, async () => {
  showDialog.value = false
  if (!relevant.value) return
  try {
    await retention.load()
    if (!relevant.value || !retention.policy?.enabled) return
    try {
      showDialog.value = localStorage.getItem(acknowledgmentKey.value) !== '1'
    } catch { showDialog.value = true }
  } catch (error) { console.error('Failed to load data retention policy:', error) }
}, { immediate: true })
</script>
