<template>
  <div class="flex min-h-screen flex-col p-4">
    <div class="flex flex-1 items-center justify-center py-8">
      <main class="flex w-full max-w-md flex-col gap-4">
        <div class="flex items-center gap-3">
          <img :src="genovaIcon" :alt="t('brand.logoAlt')" class="h-8 w-8 object-contain" />
          <h1 class="text-2xl font-bold text-gray-900">Genova</h1>
        </div>

        <Card v-if="newRecoveryCode">
          <CardHeader><CardTitle>{{ t('auth.密码修改成功') }}</CardTitle></CardHeader>
          <CardContent class="space-y-4">
            <RecoveryCodeDisplay :code="newRecoveryCode" :email="form.email" />
            <Button class="w-full" @click="router.push('/login')">{{ t('auth.recoveryCodeContinueLogin') }}</Button>
          </CardContent>
        </Card>

        <Card v-else>
          <CardHeader>
            <div class="flex items-center justify-between gap-2">
              <CardTitle class="text-xl">{{ t('auth.重置密码') }}</CardTitle>
              <Button variant="link" class="h-auto px-0" @click="router.push('/login')">{{ t('auth.backToLogin') }}</Button>
            </div>
            <CardDescription>{{ t('auth.forgotPasswordDescription') }}</CardDescription>
          </CardHeader>
          <CardContent>
            <form class="space-y-4" @submit.prevent="onSubmit">
              <p v-if="errorMessage" role="alert" class="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800">{{ errorMessage }}</p>
              <fieldset class="space-y-4" :disabled="isSubmitting">
                <div class="space-y-2">
                  <Label for="recovery-email">{{ t('auth.email') }}</Label>
                  <Input id="recovery-email" v-model="form.email" type="email" autocomplete="username" required />
                </div>
                <div class="space-y-2">
                  <Label for="recovery-code">{{ t('auth.recoveryCode') }}</Label>
                  <Input id="recovery-code" v-model="form.code" type="password" autocomplete="off" :placeholder="t('auth.recoveryCodePlaceholder')" maxlength="128" required />
                </div>
                <div class="space-y-2">
                  <Label for="recovery-password">{{ t('settings.new_password') }}</Label>
                  <Input id="recovery-password" v-model="form.password" type="password" autocomplete="new-password" minlength="8" maxlength="72" required />
                </div>
                <div class="space-y-2">
                  <Label for="recovery-password-confirm">{{ t('auth.confirmPassword') }}</Label>
                  <Input id="recovery-password-confirm" v-model="form.confirmPassword" type="password" autocomplete="new-password" minlength="8" maxlength="72" required />
                </div>
              </fieldset>
              <Button type="submit" class="w-full" :disabled="isSubmitting">
                <Loader2 v-if="isSubmitting" class="mr-2 h-4 w-4 animate-spin" />
                {{ isSubmitting ? t('auth.submitting') : t('auth.重置密码') }}
              </Button>
              <p class="text-sm text-muted-foreground">{{ t('auth.recoveryCodeLost') }}</p>
            </form>
          </CardContent>
        </Card>
      </main>
    </div>
    <div class="pb-4 text-center">
      <div class="flex items-center justify-center space-x-4 text-xs text-gray-500">
        <a href="#" class="hover:text-gray-700">{{ t('legal.privacyPolicy') }}</a>
        <span>•</span>
        <a href="#" class="hover:text-gray-700">{{ t('legal.legalStatement') }}</a>
        <span>•</span>
        <a href="#" class="hover:text-gray-700">{{ t('legal.businessLicense') }}</a>
        <span>•</span>
        <a href="http://beian.miit.gov.cn/" class="hover:text-gray-700" target="_blank">浙ICP备2021033527号</a>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { Loader2 } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import RecoveryCodeDisplay from '@/components/auth/RecoveryCodeDisplay.vue'
import { recoverPasswordApi } from '@/api/user'
import { displayErrorMessage } from '@/utils/requestError'

const genovaIcon = `${import.meta.env.BASE_URL}genova-icon.svg`
const router = useRouter()
const { t } = useI18n()
const form = reactive({ email: '', code: '', password: '', confirmPassword: '' })
const newRecoveryCode = ref('')
const errorMessage = ref('')
const isSubmitting = ref(false)

async function onSubmit() {
  if (isSubmitting.value) return
  errorMessage.value = ''
  if (!form.code.trim() || form.password.length < 8) {
    errorMessage.value = t('auth.invalidInput')
    return
  }
  if (new TextEncoder().encode(form.password).length > 72) {
    errorMessage.value = t('settings.PASSWORD_TOO_LONG')
    return
  }
  if (form.password !== form.confirmPassword) {
    errorMessage.value = t('validation.passwordMismatch')
    return
  }
  isSubmitting.value = true
  try {
    const { data } = await recoverPasswordApi({
      email: form.email.trim().toLowerCase(),
      recovery_code: form.code.trim(),
      password: form.password,
      confirm_password: form.confirmPassword,
    })
    newRecoveryCode.value = data.recovery_code
    form.code = form.password = form.confirmPassword = ''
  } catch (error: any) {
    const detail = error.response?.data?.detail
    errorMessage.value = detail === 'RECOVERY_CODE_INVALID'
      ? t('auth.recoveryCodeInvalid')
      : detail === 'RECOVERY_INVALID_INPUT'
        ? t('auth.invalidInput')
        : displayErrorMessage(error, t('auth.serverError'))
  } finally {
    isSubmitting.value = false
  }
}
</script>

<route lang="yaml">
  meta:
    layout: blank
</route>
