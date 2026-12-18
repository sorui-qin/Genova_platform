<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { List, Check, Pause, Play, X, RotateCcw, Database } from 'lucide-vue-next'
import './theme.css'
import { setLanguage } from '@/i18n'
import Welcome from './Welcome.vue'
import TutorialOverlay from '../TutorialOverlay.vue'
import { guide, type Pair } from './runtime'
import { chapters } from './chapters'
import { completed, taskNumber, jump, lesson, previous, restore, total } from './navigation'

const Summary = defineAsyncComponent(() => import('./Summary.vue'))
const { locale } = useI18n()
const zh = computed(() => locale.value.startsWith('zh'))
const L = (cn: string, en: string) => zh.value ? cn : en
const label = (pair: Pair) => pair[zh.value ? 0 : 1]
const { welcome, step, paused, chapter, message, recovery } = guide
const current = computed(() => chapters.find(group => group.id === chapter.value)!)
const menu = ref<HTMLDialogElement>()
const exited = ref(false)
function close() { menu.value?.close() }
function leave() {
  close()
  exited.value = true
  window.close()
}
</script>

<template>
  <header data-tour-header :data-current-step="welcome ? 'welcome' : step" :data-task="taskNumber" :data-total="total">
    <button type="button" class="flex min-w-0 items-center gap-2" data-tour-menu :aria-label="L('教程目录', 'Tutorial chapters')" @click="menu?.showModal()">
      <List :size="16" class="shrink-0" />
      <span class="truncate lg:hidden">{{ label(current.name) }}</span>
    </button>
    <div class="tour-counter" role="progressbar" :aria-label="L('教程进度', 'Tutorial progress')" :aria-valuenow="taskNumber" aria-valuemin="0" :aria-valuemax="total">
      <strong>{{ taskNumber }}</strong> / {{ total }}
    </div>
    <nav class="hidden gap-1 lg:flex" :aria-label="L('教程章节', 'Tutorial chapters')">
      <button v-for="(group, i) in chapters" :key="group.id" type="button" class="flex items-center gap-1.5 px-2"
        :aria-current="chapter === group.id ? 'step' : undefined" :data-tour-chapter="group.id" @click="group.id !== chapter && jump(group)">
        <Check v-if="completed.includes(group.id)" :size="14" /><span v-else>{{ i + 1 }}</span>{{ label(group.name) }}
      </button>
    </nav>
    <div class="ml-auto flex shrink-0 items-center gap-2 sm:gap-4">
      <span class="flex items-center gap-1 text-xs" :title="L('使用预计算结果，不提交任务', 'Precomputed results, no jobs submitted')">
        <Database :size="14" /><span class="hidden min-[480px]:inline">{{ L('预计算结果', 'Precomputed results') }}</span>
      </span>
      <button v-if="paused" type="button" class="flex items-center gap-1" data-resume :aria-label="L('恢复引导', 'Resume guide')" @click="paused = false">
        <Play :size="15" /><span class="hidden sm:inline">{{ L('恢复', 'Resume') }}</span>
      </button>
      <button v-else type="button" class="flex items-center gap-1" data-pause :aria-label="L('暂停引导', 'Pause guide')" @click="paused = true">
        <Pause :size="15" /><span class="hidden sm:inline">{{ L('暂停', 'Pause') }}</span>
      </button>
      <button type="button" class="hidden sm:block" @click="setLanguage(zh ? 'en-US' : 'zh-CN')">{{ zh ? 'EN' : '中文' }}</button>
      <button type="button" :aria-label="L('退出教程', 'Exit tutorial')" class="flex items-center gap-1" @click="leave"><X :size="16" /><span class="hidden sm:inline">{{ L('退出', 'Exit') }}</span></button>
    </div>
  </header>
  <dialog ref="menu" class="m-auto w-[min(92vw,380px)] rounded-lg border bg-card p-5 text-card-foreground backdrop:bg-slate-950/25">
    <div class="mb-3 flex items-center justify-between">
      <strong>2VT4 {{ L('练习目录', 'Tutorial chapters') }}</strong>
      <button type="button" :aria-label="L('关闭', 'Close')" @click="close"><X :size="18" /></button>
    </div>
    <button v-for="(group, i) in chapters" :key="group.id" class="flex w-full items-center gap-3 rounded-md p-3 text-left text-sm hover:bg-muted"
      :class="{ 'bg-muted font-semibold': chapter === group.id }" :data-chapter="group.id" type="button" @click="close(); jump(group)">
      <span class="text-muted-foreground">0{{ i + 1 }}</span>{{ label(group.name) }}
      <Check v-if="completed.includes(group.id)" :size="16" class="ml-auto text-primary" />
    </button>
    <div class="mt-4 flex justify-between border-t pt-4 text-sm">
      <button type="button" class="flex items-center gap-2" data-restart @click="close(); jump(chapters[0], true)"><RotateCcw :size="14" />{{ L('重新练习', 'Restart') }}</button>
      <button type="button" @click="setLanguage(zh ? 'en-US' : 'zh-CN')">{{ zh ? 'English' : '中文' }}</button>
      <button type="button" @click="leave">{{ L('退出教程', 'Exit tutorial') }}</button>
    </div>
  </dialog>
  <div v-if="exited" class="fixed inset-0 z-[2000] grid place-items-center bg-background">
    <section class="space-y-4 text-center"><h2>{{ L('进度已保存在本机。可关闭此标签页。', 'You can close this tab. Progress is stored locally.') }}</h2>
      <button class="text-primary" @click="exited = false">{{ L('继续练习', 'Continue') }}</button>
    </section>
  </div>
  <Welcome v-else-if="welcome" @start="welcome = false" @exit="leave" />
  <Summary v-else-if="step === 'summary'" @exit="leave" @chapters="menu?.showModal()" />
  <TutorialOverlay v-else-if="!paused && lesson" :key="taskNumber" :target="lesson.target || step"
    :title="label(lesson.title)" :instruction="label(lesson.text)" :step="taskNumber"
    :confirm="lesson.confirm && label(lesson.confirm)" :hint="message && label(message)" :restore-label="recovery && label(recovery.label)"
    :detail="lesson.detail && label(lesson.detail)" :side="lesson.side"
    @previous="previous" @confirm="guide.advance(step)" @restore="recovery ? recovery.run() : restore()" @chapters="menu?.showModal()" />
</template>

<style>
body:has([data-tour-header]) { --tour-height: 44px; }
body:has([data-tour-header]) .workbench { height: calc(100dvh - var(--tour-height)); }
[data-tour-header] {
  display: flex; align-items: center; gap: 12px; height: var(--tour-height); padding: 0 16px;
  position: relative; z-index: 400; pointer-events: auto; font-size: 14px; font-weight: 500;
  background: var(--action-primary); color: hsl(var(--primary-foreground));
}
[data-tour-header] button { min-height: 32px; border-radius: 4px; white-space: nowrap; }
[data-tour-header] button:hover { background: var(--action-hover); }
[data-tour-header] button[aria-current] { color: var(--action-primary); background: var(--surface); font-weight: 600; }
.tour-counter { flex: none; font-variant-numeric: tabular-nums; }
.tour-counter strong { font-size: 16px; }
@media (max-width: 639px) {
  [data-tour-header] { gap: 8px; padding: 0 10px; font-size: 12px; }
  [data-tour-header] button { min-width: 28px; justify-content: center; }
  [data-tour-header] button[data-tour-menu] { min-width: 0; }
}
</style>
