<template>
  <div class="space-y-3">
    <div class="text-sm font-semibold text-slate-900">{{ $t('platform.proteinInput') }}</div>
    <div class="rounded-lg border border-dashed border-[color:var(--border-emphasis)] bg-secondary p-4 text-center">
      <p class="mb-3 text-xs text-slate-500">{{ label || $t('platform.selectOrUploadAPdbFile') }}</p>
      <div class="flex justify-center gap-2">
        <Button size="sm" variant="outline" :disabled="loading" @click="tutorialDocument ? guide.hint('请从数据资源中选择示例蛋白。', 'Choose the example protein from Data Resources.') : input?.click()">{{ $t('platform.uploadPdb') }}</Button>
        <Button size="sm" variant="outline" :data-tour="tutorialDocument ? 'protein-open' : undefined" :disabled="loading" @click="$emit('choose')">{{ $t('platform.dataCenter') }}</Button>
      </div>
      <input ref="input" class="hidden" type="file" accept=".pdb,.cif,.mmcif" @change="onChange">
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { Button } from '@/components/ui/button'
import { tutorialDocument } from '@/tutorial/document'
import { guide } from '@/tutorial/v2/runtime'

defineProps<{ label?: string; loading?: boolean }>()
const emit = defineEmits<{ upload: [file: File]; choose: [] }>()
const input = ref<HTMLInputElement | null>(null)

function onChange(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  target.value = ''
  if (file) emit('upload', file)
}
</script>
