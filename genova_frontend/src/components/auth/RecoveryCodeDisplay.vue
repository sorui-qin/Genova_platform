<template>
  <div class="space-y-3">
    <p class="text-sm font-medium">{{ t('auth.recoveryCode') }}</p>
    <div class="select-all break-all rounded-md border bg-muted px-3 py-3 font-mono text-sm">{{ code }}</div>
    <p class="text-sm text-muted-foreground">{{ t('auth.recoveryCodeSaveHint') }}</p>
    <div class="flex flex-wrap gap-2">
      <Button type="button" variant="outline" size="sm" @click="copyCode">{{ t('auth.copyRecoveryCode') }}</Button>
      <Button type="button" variant="outline" size="sm" @click="downloadCode">{{ t('auth.downloadRecoveryCode') }}</Button>
    </div>
    <p v-if="copyMessage" role="status" class="text-sm">{{ copyMessage }}</p>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import { copyText } from '@/utils/clipboard'

const props = defineProps<{ code: string; email?: string }>()
const { t } = useI18n()
const copyMessage = ref('')

async function copyCode() {
  try {
    await copyText(props.code)
    copyMessage.value = t('auth.recoveryCodeCopied')
  } catch {
    copyMessage.value = t('auth.recoveryCodeCopyFailed')
  }
}

function downloadCode() {
  const lines = ['Genova']
  if (props.email) lines.push(`${t('auth.email')}: ${props.email}`)
  lines.push(`${t('auth.recoveryCode')}: ${props.code}`)
  const url = URL.createObjectURL(new Blob([lines.join('\n') + '\n'], { type: 'text/plain;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = 'genova-account-recovery.txt'
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
</script>
