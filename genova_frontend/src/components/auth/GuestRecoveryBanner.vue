<template>
  <div v-if="hasRecoveryContext || issuedRecoveryCode">
    <div v-if="hasRecoveryContext" class="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-950">
      <span v-if="!currentUser?.claim_pending_signin">{{ L('访客恢复链接可访问本次访客会话的全部任务，请私下保存。', 'Keep your recovery link private. It grants access to all tasks in this guest session.') }}</span>
      <Button v-if="!currentUser?.claim_pending_signin" size="sm" variant="outline" @click="copyRecoveryLink">{{ $t('platform.copyRecoveryLink') }}</Button>
      <button type="button" class="underline" @click="maybeOpenDialog">{{ $t(currentUser?.claim_pending_signin ? 'platform.goToSignInPage' : 'platform.claimAccount') }}</button>
    </div>
    <Dialog :open="dialogOpen" @update:open="setDialogOpen">
      <DialogContent class="max-w-lg">
        <DialogHeader>
          <DialogTitle>{{ $t(issuedRecoveryCode ? 'platform.accountClaimed' : currentUser?.claim_pending_signin ? 'platform.claimedPendingSignIn' : 'platform.saveOrClaimThisGuestSession') }}</DialogTitle>
          <DialogDescription>
            {{ $t(issuedRecoveryCode ? 'platform.yourGuestSessionIsNowAttachedToARegularAccount' : currentUser?.claim_pending_signin ? 'platform.claimedPendingSignInDescription' : 'platform.guestRecoveryWarning') }}
          </DialogDescription>
        </DialogHeader>

        <div v-if="issuedRecoveryCode" class="space-y-4">
          <RecoveryCodeDisplay :code="issuedRecoveryCode" :email="issuedRecoveryEmail" />
          <p v-if="!isClaiming && currentUser?.claim_pending_signin" role="alert" class="text-sm text-amber-700">
            {{ $t('platform.claimedAccountSignInFailed', { email: currentUser.email }) }}
          </p>
          <Button class="w-full" :disabled="isClaiming" @click="finishRecoveryCodeDisplay">
            {{ $t(currentUser?.claim_pending_signin ? 'auth.recoveryCodeContinueLogin' : 'auth.recoveryCodeDone') }}
          </Button>
        </div>
        <div v-else class="space-y-4">
          <div v-if="!currentUser?.claim_pending_signin" class="space-y-2">
            <Label class="text-xs font-semibold text-slate-700">{{ $t('platform.recoveryLink') }}</Label>
            <div class="rounded border border-slate-200 bg-slate-50 px-3 py-2 text-xs break-all text-slate-700">
              {{ recoveryLink }}
            </div>
            <Button size="sm" variant="outline" @click="copyRecoveryLink">{{ $t('platform.copyRecoveryLink') }}</Button>
          </div>

          <div class="border-t border-slate-200 pt-4 space-y-3">
            <div v-if="!currentUser?.claim_pending_signin" class="text-sm font-semibold text-slate-900">{{ $t('platform.claimAccount') }}</div>
            <p v-else role="alert" class="text-sm text-amber-700">{{ $t('platform.claimedAccountSignInFailed', { email: currentUser.email }) }}</p>
            <Button v-if="currentUser?.claim_pending_signin" size="sm" variant="outline" @click="goToLogin">{{ $t('platform.goToSignInPage') }}</Button>

            <div v-if="claimError" class="rounded border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
              {{ claimError }}
            </div>

            <div v-if="!currentUser?.claim_pending_signin" class="space-y-1.5">
              <Label for="guest-claim-email" class="text-xs text-slate-600">{{ $t('platform.email') }}</Label>
              <Input id="guest-claim-email" v-model="claimForm.email" type="email" autocomplete="email" />
            </div>

            <div v-if="!currentUser?.claim_pending_signin" class="space-y-1.5">
              <Label for="guest-claim-username" class="text-xs text-slate-600">{{ $t('platform.username') }}</Label>
              <Input id="guest-claim-username" v-model="claimForm.username" autocomplete="username" />
            </div>

            <div class="space-y-1.5">
              <Label for="guest-claim-password" class="text-xs text-slate-600">{{ $t('platform.password') }}</Label>
              <Input id="guest-claim-password" v-model="claimForm.password" type="password" :autocomplete="currentUser?.claim_pending_signin ? 'current-password' : 'new-password'" />
            </div>

            <div v-if="!currentUser?.claim_pending_signin" class="space-y-1.5">
              <Label for="guest-claim-password-confirm" class="text-xs text-slate-600">{{ $t('platform.confirmPassword') }}</Label>
              <Input id="guest-claim-password-confirm" v-model="claimForm.confirmPassword" type="password" autocomplete="new-password" />
            </div>

            <div class="flex items-center justify-end gap-2 pt-1">
              <Button size="sm" variant="outline" :disabled="isClaiming" @click="setDialogOpen(false)">{{ $t('platform.later') }}</Button>
              <Button size="sm" :disabled="isClaiming" @click="submitClaim">
                {{ isClaiming ? $t(currentUser?.claim_pending_signin ? 'platform.loading' : 'platform.claiming') : currentUser?.claim_pending_signin ? $t('platform.retryClaimedAccountSignIn') : $t('platform.claimAccount') }}
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>

<script setup lang="ts">
import i18n, { translate } from '@/i18n'

import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { toast } from '@/components/ui/toast/use-toast'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import RecoveryCodeDisplay from '@/components/auth/RecoveryCodeDisplay.vue'
import { claimGuestSessionApi } from '@/api/user'
import { copyText } from '@/utils/clipboard'
import {
  getStoredGuestCode,
  readStoredUserInfo,
  safeAuthRedirect,
} from '@/utils/guestSession'
import { displayErrorMessage } from '@/utils/requestError'

const props = defineProps<{
  jobId?: string
  tasksLink?: boolean
}>()

const L = (zh: string, en: string) => i18n.global.locale.value.startsWith('zh') ? zh : en
const route = useRoute()
const router = useRouter()

const dialogOpen = ref(false)
const isClaiming = ref(false)
const claimError = ref('')
const issuedRecoveryCode = ref('')
const issuedRecoveryEmail = ref('')
const issuedRecoveryOwner = ref('')
const currentUser = ref(readStoredUserInfo())
const pendingRefreshTimers: number[] = []
const claimForm = reactive({
  email: '',
  username: '',
  password: '',
  confirmPassword: '',
})

const guestCode = computed(() => {
  // Read the active session, not a stale account link from browser history.
  return currentUser.value?.is_guest === true ? getStoredGuestCode() : ''
})

const hasRecoveryContext = computed(() => (props.tasksLink || !!props.jobId) && (currentUser.value?.claim_pending_signin === true || (currentUser.value?.is_guest === true && !!guestCode.value)))

const recoveryLink = computed(() => {
  if (!hasRecoveryContext.value || !guestCode.value) return ''
  const resolved = router.resolve({
    path: props.tasksLink ? '/results' : route.path,
    query: { job_id: props.jobId || undefined, gc: guestCode.value },
  })
  return `${window.location.origin}${resolved.href}`
})

function refreshCurrentUser() {
  currentUser.value = readStoredUserInfo()
  if (issuedRecoveryCode.value && currentUser.value?.id !== issuedRecoveryOwner.value) {
    issuedRecoveryCode.value = issuedRecoveryEmail.value = issuedRecoveryOwner.value = ''
    dialogOpen.value = false
  }
}

function refreshAuthState() {
  // Claiming replaces the guest credentials with registered credentials.
  // Do not discard the just-issued code during that in-flight transition.
  if (!isClaiming.value) refreshCurrentUser()
}

const authEvents = ['storage', 'genova:auth-updated', 'genova:auth-cleared']

function scheduleCurrentUserRefresh() {
  for (const delay of [0, 200, 800]) {
    const timer = window.setTimeout(() => {
      refreshCurrentUser()
    }, delay)
    pendingRefreshTimers.push(timer)
  }
}

function maybeOpenDialog() {
  if (!hasRecoveryContext.value) return
  if (dialogOpen.value) return
  dialogOpen.value = true
}

function goToLogin() {
  return router.push({ path: '/login', query: { redirect: safeAuthRedirect(route.fullPath) } })
}

async function finishClaim() {
  dialogOpen.value = false
  const nextQuery = { ...route.query }
  delete nextQuery.gc
  if (props.jobId && !props.tasksLink) nextQuery.job_id = props.jobId
  toast({
    title: translate('platform.accountClaimed'),
    description: translate('platform.yourGuestSessionIsNowAttachedToARegularAccount'),
  })
  await router.replace({ path: route.path, query: nextQuery })
}

async function finishRecoveryCodeDisplay() {
  if (isClaiming.value) return
  const user = readStoredUserInfo()
  const owner = issuedRecoveryOwner.value
  issuedRecoveryCode.value = issuedRecoveryEmail.value = issuedRecoveryOwner.value = ''
  dialogOpen.value = false
  if (!user || user.id !== owner) return
  if (user.claim_pending_signin) await goToLogin()
  else await finishClaim()
}

function setDialogOpen(open: boolean) {
  if (!open && isClaiming.value) return
  if (!open && issuedRecoveryCode.value) {
    void finishRecoveryCodeDisplay()
    return
  }
  dialogOpen.value = open
}

async function copyRecoveryLink() {
  if (!recoveryLink.value) return
  try {
    await copyText(recoveryLink.value)
    toast({
      title: translate('platform.recoveryLinkCopied'),
      description: translate('platform.saveThisLinkCarefullyToRecoverTheGuestSessionLater'),
    })
  } catch {
    toast({
      variant: 'destructive',
      title: translate('platform.copyFailed'),
      description: translate('platform.unableToCopyTheRecoveryLink'),
      duration: 4000,
    })
  }
}

async function submitClaim() {
  if (isClaiming.value) return
  claimError.value = ''
  const pendingUser = readStoredUserInfo()?.claim_pending_signin ? readStoredUserInfo() : null
  if (!claimForm.password || (!pendingUser && (!claimForm.email.trim() || !claimForm.username.trim()))) {
    claimError.value = translate(pendingUser ? 'validation.passwordRequired' : 'platform.emailUsernameAndPasswordAreRequired')
    return
  }
  if (!pendingUser && claimForm.password !== claimForm.confirmPassword) {
    claimError.value = translate('platform.passwordsDoNotMatch')
    return
  }
  if (!pendingUser && claimForm.password.length < 8) {
    claimError.value = translate('validation.passwordMinLength')
    return
  }
  if (!pendingUser && new TextEncoder().encode(claimForm.password).length > 72) {
    claimError.value = translate('settings.PASSWORD_TOO_LONG')
    return
  }

  isClaiming.value = true
  try {
    const response = await claimGuestSessionApi({
      email: pendingUser?.email || claimForm.email.trim(),
      username: pendingUser?.username || claimForm.username.trim(),
      password: claimForm.password,
    }, (code, user) => {
      issuedRecoveryCode.value = code
      issuedRecoveryEmail.value = user.email
      issuedRecoveryOwner.value = user.id
      claimForm.password = claimForm.confirmPassword = ''
      refreshCurrentUser()
      dialogOpen.value = true
    })
    if (readStoredUserInfo()?.id !== response.data.id || readStoredUserInfo()?.claim_pending_signin) return
    refreshCurrentUser()
    if (!issuedRecoveryCode.value) await finishClaim()
  } catch (error: any) {
    refreshCurrentUser()
    if (!currentUser.value?.claim_pending_signin) {
      claimError.value = displayErrorMessage(error, translate('platform.failedToClaimAccount'))
    } else if (pendingUser) {
      // The amber notice explains the pending state; a failed retry needs its own reason.
      const status = error?.response?.status
      claimError.value = translate(status === 401 ? 'auth.unauthorizedError' : status ? 'auth.serverError' : 'auth.networkError')
    }
  } finally {
    isClaiming.value = false
  }
}

watch(
  () => hasRecoveryContext.value,
  (value) => {
    if (value) {
      const currentUser = readStoredUserInfo()
      claimForm.username = claimForm.username || String(currentUser?.username || '')
      if (currentUser?.claim_pending_signin) maybeOpenDialog()
    }
  },
  { immediate: true },
)

watch(
  () => route.fullPath,
  () => {
    refreshCurrentUser()
    if (guestCode.value) {
      scheduleCurrentUserRefresh()
    }
  },
)

onMounted(() => {
  authEvents.forEach(event => window.addEventListener(event, refreshAuthState))
  refreshCurrentUser()
  if (hasRecoveryContext.value) {
    const currentUser = readStoredUserInfo()
    claimForm.username = claimForm.username || String(currentUser?.username || '')
    if (currentUser?.claim_pending_signin) maybeOpenDialog()
  }
  if (guestCode.value) {
    scheduleCurrentUserRefresh()
  }
})

onBeforeUnmount(() => {
  authEvents.forEach(event => window.removeEventListener(event, refreshAuthState))
  for (const timer of pendingRefreshTimers) {
    window.clearTimeout(timer)
  }
})
</script>
