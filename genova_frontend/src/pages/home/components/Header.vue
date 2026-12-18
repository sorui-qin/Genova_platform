<template>
  <header class="home-header">
    <div class="home-container home-header-row">
      <button type="button" class="home-logo" @click="goHome">
        <img :src="genovaLogo" alt="Genova" />
      </button>

      <div class="home-header-actions">
        <LanguageSwitcher class="home-language-switch" />
        <div v-if="isAuthenticated" class="home-account"><AccountMenu /></div>
        <div v-else class="home-auth-actions">
          <RouterLink to="/login" class="home-button home-button-quiet">{{ $t('platform.signIn') }}</RouterLink>
          <RouterLink to="/sign_up" class="home-button home-button-outline">{{ $t('platform.signUp') }}</RouterLink>
        </div>
      </div>
    </div>
  </header>
</template>

<script setup lang="ts">
import { defineAsyncComponent, onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import LanguageSwitcher from '@/components/common/LanguageSwitcher.vue'
import { useAuth } from '@/composables/useAuth'

const AccountMenu = defineAsyncComponent(() => import('@/components/auth/AccountMenu.vue'))
const genovaLogo = `${import.meta.env.BASE_URL}genova-logo.svg`
const route = useRoute()
const router = useRouter()
const { checkAuth } = useAuth()
const isAuthenticated = ref(false)

function refreshAuth() {
  isAuthenticated.value = checkAuth()
}

function goHome() {
  router.push('/')
  window.scrollTo({ top: 0 })
}

onMounted(() => {
  refreshAuth()
  window.addEventListener('storage', refreshAuth)
  window.addEventListener('focus', refreshAuth)
  window.addEventListener('genova:auth-updated', refreshAuth)
  window.addEventListener('genova:auth-cleared', refreshAuth)
})

onActivated(refreshAuth)
watch(() => route.path, refreshAuth)

onUnmounted(() => {
  window.removeEventListener('storage', refreshAuth)
  window.removeEventListener('focus', refreshAuth)
  window.removeEventListener('genova:auth-updated', refreshAuth)
  window.removeEventListener('genova:auth-cleared', refreshAuth)
})
</script>
