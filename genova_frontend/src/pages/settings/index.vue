<template>
  <app_frame>
    <PageHeader :title="t('settings.settings')" />
    <div class="workbench-page mx-auto max-w-5xl space-y-5">
      <section class="workbench-panel p-4">
        <h2 class="text-base font-semibold">{{ t('settings.my_profile') }}</h2>
        <dl class="mt-2">
          <div class="settings-row">
            <dt>{{ t('settings.username') }}</dt>
            <dd class="flex items-center justify-between gap-3">
              <span class="min-w-0 break-words font-medium">{{ state.username || '—' }}</span>
              <span class="flex size-10 shrink-0 items-center justify-center rounded-full bg-primary text-base font-semibold text-primary-foreground" aria-hidden="true">{{ getAvatarText(state.username || state.team_name.value) }}</span>
            </dd>
          </div>
          <div v-if="state.team_name.value" class="settings-row">
            <dt>{{ t('manage.团队名称') }}</dt>
            <dd class="break-words">{{ state.team_name.value }}</dd>
          </div>
        </dl>
      </section>

      <section class="workbench-panel p-4">
        <h2 class="mb-2 text-base font-semibold">{{ t('settings.account_security') }}</h2>
        <dl>
          <div class="settings-row">
            <dt>{{ t('settings.Email') }}</dt>
            <dd class="break-all">{{ state.email.value || '—' }}</dd>
          </div>
          <div v-if="!isGuest" class="settings-row">
            <dt>{{ t('settings.Password') }}</dt>
            <dd class="flex flex-wrap items-center justify-between gap-3">
              <span class="text-muted-foreground">••••••••••</span>
              <Button variant="outline" size="sm" @click="password_click">{{ t('settings.change_password') }}</Button>
            </dd>
          </div>
          <div v-if="!isGuest" class="settings-row items-start">
            <dt class="pt-1">{{ t('auth.recoveryCode') }}</dt>
            <dd>
              <div class="flex flex-wrap items-center justify-between gap-3">
                <span class="status-badge" :class="hasRecoveryCode ? 'status-success' : 'status-pending'">{{ t(hasRecoveryCode ? 'settings.recovery_code_set' : 'settings.recovery_code_unset') }}</span>
                <Button variant="outline" size="sm" @click="setRecoveryDialogOpen(true)">{{ t(hasRecoveryCode ? 'settings.recovery_code_replace' : 'settings.recovery_code_generate') }}</Button>
              </div>
              <p class="mt-2 text-xs leading-relaxed text-muted-foreground">{{ t('settings.recovery_code_description') }}</p>
            </dd>
          </div>
        </dl>
      </section>

      <section class="space-y-3" aria-labelledby="agent-configuration-title">
        <h2 id="agent-configuration-title" class="text-base font-semibold">{{ t('settings.agent_configuration') }}</h2>
        <AgentApiSettings />
        <AgentProxySettings />
        <AgentWorkPreferences />
      </section>
    </div>

    <!-- Password Change Dialog -->
    <Dialog v-if="!isGuest" :open="dialogOptions1.visible" @update:open="setPasswordDialogOpen">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{{ dialogOptions1.title }}</DialogTitle>
          <DialogDescription class="sr-only">{{ t('platform.dialogA11y.password') }}</DialogDescription>
        </DialogHeader>
        <form class="space-y-4" @submit.prevent="handlePasswordChange">
        <fieldset class="space-y-4" :disabled="passwordSaving">
          <div>
            <Label for="current-password">{{ t('settings.current_password') }}</Label>
            <Input 
              id="current-password" 
              type="password" 
              v-model="passwordForm.currentPassword"
              autocomplete="current-password"
              required
              maxlength="128"
              class="mt-1"
            />
          </div>
          <div>
            <Label for="new-password">{{ t('settings.new_password') }}</Label>
            <Input 
              id="new-password" 
              type="password" 
              v-model="passwordForm.newPassword"
              autocomplete="new-password"
              required
              minlength="8"
              maxlength="72"
              class="mt-1"
            />
          </div>
          <div>
            <Label for="confirm-password">{{ t('settings.confirm_password') }}</Label>
            <Input 
              id="confirm-password" 
              type="password" 
              v-model="passwordForm.confirmPassword"
              autocomplete="new-password"
              required
              maxlength="72"
              class="mt-1"
            />
          </div>
        </fieldset>
        <p v-if="passwordError" role="alert" class="text-sm text-red-700">{{ t(`settings.${passwordError}`) }}</p>
        <DialogFooter>
          <Button type="button" variant="outline" :disabled="passwordSaving" @click="setPasswordDialogOpen(false)">
            {{ t('result.取消') }}
          </Button>
          <Button type="submit" :disabled="passwordSaving">
            {{ passwordSaving ? t('settings.password_saving') : t('result.保存') }}
          </Button>
        </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>

    <Dialog v-if="!isGuest" :open="recoveryDialogOpen" @update:open="setRecoveryDialogOpen">
      <DialogContent class="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{{ t('auth.recoveryCode') }}</DialogTitle>
          <DialogDescription>{{ t(recoveryCode ? 'settings.recovery_code_description' : hasRecoveryCode ? 'settings.recovery_code_replace_confirm' : 'settings.recovery_code_confirm') }}</DialogDescription>
        </DialogHeader>
        <div v-if="recoveryCode" class="space-y-4">
          <RecoveryCodeDisplay :code="recoveryCode" :email="recoveryEmail" />
          <Button class="w-full" @click="setRecoveryDialogOpen(false)">{{ t('auth.recoveryCodeDone') }}</Button>
        </div>
        <form v-else class="space-y-4" @submit.prevent="handleRecoveryCode">
          <div class="space-y-2">
            <Label for="recovery-current-password">{{ t('settings.current_password') }}</Label>
            <Input id="recovery-current-password" v-model="recoveryPassword" type="password" autocomplete="current-password" maxlength="128" required :disabled="recoverySaving" />
          </div>
          <p v-if="recoveryError" role="alert" class="text-sm text-red-700">{{ recoveryError }}</p>
          <DialogFooter>
            <Button type="button" variant="outline" :disabled="recoverySaving" @click="setRecoveryDialogOpen(false)">{{ t('result.取消') }}</Button>
            <Button type="submit" :disabled="recoverySaving">
              {{ recoverySaving ? t('settings.password_saving') : t(hasRecoveryCode ? 'settings.recovery_code_replace' : 'settings.recovery_code_generate') }}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>

  </app_frame>
</template>

<script setup lang="ts">
import { translate } from '@/i18n'
import AgentApiSettings from './components/AgentApiSettings.vue'
import AgentProxySettings from './components/AgentProxySettings.vue'
import AgentWorkPreferences from './components/AgentWorkPreferences.vue'

import { ref, reactive, onMounted, onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'

import app_frame from '@/components/Layout/appFrame.vue'
import PageHeader from '@/components/workbench/PageHeader.vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import RecoveryCodeDisplay from '@/components/auth/RecoveryCodeDisplay.vue'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'

import { getCurrentUserApi, changePasswordApi, replaceRecoveryCodeApi } from '@/api/user.ts'
import { isCancel } from 'axios'
import { isGuestUser, readStoredUserInfo, persistUserInfo } from '@/utils/guestSession'
import { displayErrorMessage } from '@/utils/requestError'
import { toast } from '@/components/ui/toast/use-toast'

const { t } = useI18n()

interface UserField {
  value: string
  is_edit: boolean
}

interface UserState {
  team_name: UserField
  email: UserField
  name: UserField
  password: UserField
  username: string
}

const state = reactive<UserState>({
  team_name: {
    value: '',
    is_edit: false
  },
  email: {
    value: '',
    is_edit: false
  },
  name: {
    value: '',
    is_edit: false
  },
  password: {
    value: t('settings.setup'),
    is_edit: false
  },
  username: ''
})

const isGuest = ref(isGuestUser())
const hasRecoveryCode = ref(readStoredUserInfo()?.has_recovery_code === true)
const recoveryOwnerId = ref(readStoredUserInfo()?.id || '')
const recoveryDialogOpen = ref(false)
const recoverySaving = ref(false)
const recoveryPassword = ref('')
const recoveryCode = ref('')
const recoveryEmail = ref('')
const recoveryError = ref('')

const refreshGuestStatus = () => {
  const user = readStoredUserInfo()
  isGuest.value = user?.is_guest === true
  hasRecoveryCode.value = user?.has_recovery_code === true
  const owner = user?.id || ''
  if (owner !== recoveryOwnerId.value) {
    recoveryOwnerId.value = owner
    recoveryDialogOpen.value = false
    recoveryPassword.value = recoveryCode.value = recoveryEmail.value = recoveryError.value = ''
  }
  if (isGuest.value) dialogOptions1.value.visible = false
}
const authEvents = ['storage', 'genova:auth-updated', 'genova:auth-cleared']
onMounted(() => authEvents.forEach(event => window.addEventListener(event, refreshGuestStatus)))
onBeforeUnmount(() => authEvents.forEach(event => window.removeEventListener(event, refreshGuestStatus)))


const dialogOptions1 = ref({
  visible: false,
  title: '',
})

const passwordForm = ref({
  currentPassword: '',
  newPassword: '',
  confirmPassword: ''
})

const passwordSaving = ref(false)
const passwordError = ref('')

const setPasswordDialogOpen = (open: boolean) => {
  if (passwordSaving.value || isGuestUser()) return
  dialogOptions1.value.visible = open
  passwordError.value = ''
  passwordForm.value = { currentPassword: '', newPassword: '', confirmPassword: '' }
}

const password_click = () => {
  setPasswordDialogOpen(true)
  dialogOptions1.value.title = t('settings.change_login_pwd')
}

const handlePasswordChange = async () => {
  if (passwordSaving.value || isGuestUser()) return
  passwordError.value = ''
  const { currentPassword, newPassword, confirmPassword } = passwordForm.value
  if (!currentPassword || newPassword.length < 8) {
    passwordError.value = 'PASSWORD_INVALID_INPUT'
    return
  }
  if (new TextEncoder().encode(newPassword).length > 72) {
    passwordError.value = 'PASSWORD_TOO_LONG'
    return
  }
  if (newPassword !== confirmPassword) {
    passwordError.value = 'password_mismatch'
    return
  }
  passwordSaving.value = true
  try {
    const { data } = await changePasswordApi({ current_password: currentPassword, new_password: newPassword })
    localStorage.setItem('cs_bearer_token', data.access_token)
    localStorage.setItem('cs_refresh_token', data.refresh_token)
    window.dispatchEvent(new Event('genova:auth-updated'))
    passwordSaving.value = false
    setPasswordDialogOpen(false)
    toast({ title: t('common.success'), description: t('settings.password_change_success') })
  } catch (error: any) {
    // Signed out or switched account meanwhile: the reply's tokens belong to an identity this tab no longer uses.
    if (isCancel(error)) {
      dialogOptions1.value.visible = false
      return
    }
    const code = error.response?.data?.detail
    passwordError.value = ['PASSWORD_CURRENT_INCORRECT', 'PASSWORD_UNCHANGED', 'PASSWORD_TOO_LONG',
      'PASSWORD_GUEST_ACCOUNT', 'PASSWORD_INVALID_INPUT'].includes(code) ? code : 'password_change_failed'
  } finally {
    passwordSaving.value = false
  }
}

function setRecoveryDialogOpen(open: boolean) {
  if (recoverySaving.value || isGuestUser()) return
  recoveryDialogOpen.value = open
  recoveryPassword.value = recoveryCode.value = recoveryEmail.value = recoveryError.value = ''
}

async function handleRecoveryCode() {
  if (recoverySaving.value || isGuestUser()) return
  recoveryError.value = ''
  if (!recoveryPassword.value) {
    recoveryError.value = t('validation.passwordRequired')
    return
  }
  recoverySaving.value = true
  try {
    const { data } = await replaceRecoveryCodeApi(recoveryPassword.value)
    const { recovery_code, ...user } = data
    recoveryPassword.value = ''
    recoveryCode.value = recovery_code
    recoveryEmail.value = user.email
    persistUserInfo(user)
  } catch (error: any) {
    if (isCancel(error)) {
      recoveryDialogOpen.value = false
      recoveryPassword.value = recoveryCode.value = recoveryEmail.value = ''
      return
    }
    recoveryError.value = error.response?.data?.detail === 'RECOVERY_INVALID_INPUT'
      ? t('auth.invalidInput')
      : displayErrorMessage(error, t('settings.recovery_code_failed'))
  } finally {
    recoverySaving.value = false
  }
}

const get_role = () => {
  getCurrentUserApi()
    .then((res: any) => {
      if (res.data) {
        isGuest.value = isGuestUser()
        hasRecoveryCode.value = res.data.has_recovery_code === true
        state.email.value = res.data.email || ''
        state.name.value = res.data.username || ''
        state.team_name.value = ''
        
        // Set username from name
        state.username = res.data.username || ''
        
      }
    })
    .catch((error: any) => {
      console.error('Failed to fetch user role data:', error)
      toast({
        title: t('common.error'),
        description: translate('platform.failedToLoadUserInformation'),
        variant: 'destructive'
      })
    })
}

const getAvatarText = (text: string) => {
  if (!text) return ''
  
  // Check if text contains Chinese characters
  const chineseRegex = /[\u4e00-\u9fff]/
  if (chineseRegex.test(text)) {
    // Return first Chinese character
    const chineseMatch = text.match(chineseRegex)
    return chineseMatch ? chineseMatch[0] : text.charAt(0).toUpperCase()
  }
  
  // For English text, return first letter
  return text.charAt(0).toUpperCase()
}

onMounted(() => {
  get_role()
})
</script>

<style scoped>
.settings-row { display: grid; grid-template-columns: 176px minmax(0, 1fr); align-items: center; gap: 12px; padding-block: 10px; font-size: 14px; }
.settings-row.items-start { align-items: start; }
.settings-row + .settings-row { border-top: 0.5px solid var(--border-default); }
.settings-row dt { color: var(--text-secondary); }
.settings-row dd { min-width: 0; }
@media (max-width: 767px) {
  .settings-row { grid-template-columns: minmax(0, 1fr); gap: 6px; }
}
</style>


<route lang="yaml">
  meta:
    layout: blank
</route>
