<script lang="ts" setup>
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import LanguageSwitcher from '@/components/common/LanguageSwitcher.vue'

const route = useRoute()
const router = useRouter()
const pageKey = computed(() => {
  if (['/molopt', '/molgen'].includes(route.path)) {
    const query = { ...route.query }
    delete query.engine
    delete query.protein_context_id
    return router.resolve({ path: route.path, query, hash: route.hash }).fullPath
  }
  return ['/molgen', '/postprocessing', '/protein-preparation'].includes(route.path) ? route.fullPath : route.path
})
const authPaths = ['/login', '/sign_up', '/forget_password', '/pswd_transit']
const genovaLogo = `${import.meta.env.BASE_URL}genova-logo.svg`

</script>

<template>
  <div v-if="authPaths.includes(route.path)" class="auth-shell">
    <header class="auth-header">
      <div class="auth-container auth-header-row">
        <RouterLink to="/" :aria-label="$t('platform.home')"><img :src="genovaLogo" alt="Genova" /></RouterLink>
        <LanguageSwitcher />
      </div>
    </header>
    <main class="auth-main">
      <router-view :key="pageKey" />
    </main>
    <footer class="auth-footer">
      <div class="auth-container auth-footer-row">
        <span>{{ $t('platform.homeCopyright', { team: $t('platform.homeResearchGroup') }) }}</span>
        <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
          <a v-if="['/forget_password', '/pswd_transit'].includes(route.path)" href="http://beian.miit.gov.cn/" target="_blank" rel="noopener noreferrer">浙ICP备2021033527号</a>
          <a href="https://github.com/sorui-qin/Genova_platform/blob/main/LICENSE" target="_blank" rel="noopener noreferrer">{{ $t('platform.homePlatformLicense') }}</a>
        </div>
      </div>
    </footer>
  </div>
  <router-view v-else :key="pageKey" />
</template>

<style scoped>
.auth-shell { display: flex; min-height: 100dvh; flex-direction: column; background: var(--page-bg); color: var(--text-primary); }
.auth-container { width: 100%; max-width: 72rem; margin-inline: auto; padding-inline: 24px; }
.auth-header { flex-shrink: 0; border-bottom: 0.5px solid var(--border-default); background: var(--surface); }
.auth-header-row { display: flex; min-height: 56px; align-items: center; justify-content: space-between; gap: var(--header-control-gap); }
.auth-header-row img { display: block; width: auto; height: 40px; }
.auth-main { display: flex; flex: 1; align-items: center; justify-content: center; padding: 32px 24px; }
.auth-footer { flex-shrink: 0; border-top: 0.5px solid var(--border-default); }
.auth-footer-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 24px; padding-block: 16px; color: var(--text-secondary); font-size: 12px; }
.auth-footer a:hover { color: var(--action-primary); }
</style>
