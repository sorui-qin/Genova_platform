<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowRight, X } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { chapters } from './chapters'

defineEmits<{ start: []; exit: [] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const dialog = ref<HTMLDialogElement>()
onMounted(() => dialog.value?.showModal())
</script>

<template>
  <dialog ref="dialog" data-tour-welcome aria-labelledby="welcome-title" class="m-auto w-[min(92vw,560px)] space-y-5 rounded-lg border bg-card p-6 text-sm text-card-foreground backdrop:bg-slate-950/25" @cancel.prevent>
    <div class="flex items-center justify-between">
      <h1 id="welcome-title" class="text-base font-semibold">{{ L('欢迎使用 Genova', 'Welcome to Genova') }}</h1>
      <button type="button" :aria-label="L('退出教程', 'Exit tutorial')" @click="$emit('exit')"><X :size="16" /></button>
    </div>
    <p class="leading-relaxed">{{ L('以 β₁ 肾上腺素能受体 2VT4 为例，你将用 SurfGen 从头生成分子，通过 TarPass 评价和筛选候选，再用 DELETE 优化局部结构，比较改造前后的分子。', 'Start with the β₁-adrenergic receptor (2VT4). Generate molecules from scratch with SurfGen, evaluate and filter candidates with TarPass, then use DELETE to make a local edit and compare the structures.') }}</p>
    <ol class="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <li v-for="(group, i) in chapters" :key="group.id" class="text-sm font-medium">
        <span class="mb-1 block text-xs text-primary">0{{ i + 1 }}</span>{{ L(...group.name) }}
      </li>
    </ol>
    <p class="text-xs leading-relaxed text-muted-foreground">{{ L('约 3–5 分钟。教程使用预先计算的真实结果，不会提交计算任务。', 'About 3–5 minutes. This tutorial uses real, precomputed results and submits no jobs.') }}</p>
    <Button type="button" class="w-full" data-tour-start autofocus @click="$emit('start')">{{ L('开始教程', 'Start tutorial') }}<ArrowRight :size="16" /></Button>
  </dialog>
</template>
