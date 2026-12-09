<template>
  <div class="flex h-dvh flex-col bg-background text-foreground">
    <header class="flex min-h-14 shrink-0 flex-wrap items-center gap-4 border-b bg-card px-4 py-2 sm:px-6">
      <img :src="genovaLogo" alt="Genova" class="h-10 w-auto" />
      <h1 class="text-xl font-semibold">{{ tr('监控后台', 'Monitor') }}</h1>
      <div class="ml-auto flex flex-wrap items-center gap-[var(--header-control-gap)] text-sm">
        <LanguageSwitcher />
        <template v-if="monitorSession">
          <span class="max-w-56 truncate text-slate-600">{{ monitorSession.email }}</span>
          <Button variant="outline" size="sm" :disabled="busy" @click="logout">{{ tr('退出监控后台', 'Sign out') }}</Button>
        </template>
      </div>
    </header>
    <div v-if="error && monitorSession" class="shrink-0 border-b border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700" role="alert">{{ error }}</div>
    <div v-if="restoring" class="flex flex-1 items-center justify-center text-sm text-slate-500">{{ tr('正在检查登录状态…', 'Checking session…') }}</div>
    <main v-else-if="!monitorSession" class="flex min-h-0 flex-1 items-start justify-center overflow-auto px-4 py-12 sm:items-center">
      <form class="w-full max-w-[420px] space-y-4 rounded-lg border bg-card p-6" @submit.prevent="login">
        <div>
          <h2 class="text-xl font-semibold">{{ tr('管理员登录', 'Administrator sign-in') }}</h2>
          <p class="mt-2 text-sm text-slate-500">{{ tr('请输入独立监控后台的邮箱和密码。', 'Enter your independent monitoring credentials.') }}</p>
        </div>
        <label class="block space-y-2 text-sm font-medium">
          <span>{{ tr('邮箱', 'Email') }}</span>
          <Input v-model.trim="email" type="email" autocomplete="username" required maxlength="254" :disabled="busy" />
        </label>
        <label class="block space-y-2 text-sm font-medium">
          <span>{{ tr('监控密码', 'Monitoring password') }}</span>
          <Input v-model="password" type="password" autocomplete="current-password" required :disabled="busy" />
        </label>
        <p v-if="error" class="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-700" role="alert">{{ error }}</p>
        <Button type="submit" class="w-full" :disabled="busy || !email || !password">{{ busy ? tr('登录中…', 'Signing in…') : tr('登录', 'Sign in') }}</Button>
      </form>
    </main>
    <main v-else class="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
      <MonitorCenter ref="center" v-model:tab="tab" @availability="collectorAvailable = $event" @operation="tasks?.refresh()" />
      <TaskManagement v-if="tab === 'tasks'" ref="tasks" :collector-available="collectorAvailable" @operation="(action, target) => center?.askOperation(action, target)" />
    </main>
    <Toaster />
  </div>
</template>

<script setup lang="ts">
import { defineAsyncComponent, onMounted, ref } from 'vue'
import genovaLogo from '../../public/genova-logo.svg?url'
import LanguageSwitcher from '@/components/common/LanguageSwitcher.vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Toaster } from '@/components/ui/toast'
import { monitorError, monitorSession, monitorText as tr, sessionApi } from './api'
import type MonitorCenterComponent from './MonitorCenter.vue'
import type { MonitorTab } from './MonitorCenter.vue'
import type TaskManagementComponent from './TaskManagement.vue'

const MonitorCenter = defineAsyncComponent(() => import('./MonitorCenter.vue'))
const TaskManagement = defineAsyncComponent(() => import('./TaskManagement.vue'))

const restoring = ref(true)
const busy = ref(false)
const email = ref('')
const password = ref('')
const error = ref('')
const tab = ref<MonitorTab>('overview')
const collectorAvailable = ref(false)
const center = ref<InstanceType<typeof MonitorCenterComponent>>()
const tasks = ref<InstanceType<typeof TaskManagementComponent>>()

onMounted(async () => {
  try {
    await sessionApi.restore()
    email.value = monitorSession.value?.email || ''
  } catch (err) {
    error.value = monitorError(err)
  } finally {
    restoring.value = false
  }
})

async function login() {
  if (busy.value || !email.value || !password.value) return
  busy.value = true
  error.value = ''
  try {
    await sessionApi.login(email.value, password.value)
    tab.value = 'overview'
    collectorAvailable.value = false
  } catch (err) {
    error.value = monitorError(err)
  } finally {
    password.value = ''
    busy.value = false
  }
}

async function logout() {
  busy.value = true
  error.value = ''
  try {
    await sessionApi.logout()
  } catch (err) {
    error.value = monitorError(err)
  } finally {
    busy.value = false
  }
}
</script>
