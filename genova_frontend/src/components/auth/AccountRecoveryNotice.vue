<template>
  <div
    v-if="user?.is_guest === false && user.has_recovery_code === false && !user.claim_pending_signin && route.path !== '/settings'"
    class="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-950"
    role="note"
  >
    <p>{{ t('auth.recoveryCodeReminder') }}</p>
    <RouterLink class="font-medium underline" to="/settings">{{ t('auth.recoveryCodeSettings') }}</RouterLink>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { readStoredUserInfo } from '@/utils/guestSession'

const route = useRoute()
const { t } = useI18n()
const user = ref(readStoredUserInfo())
const refreshUser = () => { user.value = readStoredUserInfo() }
const events = ['storage', 'genova:auth-updated', 'genova:auth-cleared']
onMounted(() => events.forEach(event => window.addEventListener(event, refreshUser)))
onBeforeUnmount(() => events.forEach(event => window.removeEventListener(event, refreshUser)))
</script>
