<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronLeft, ChevronRight, LocateFixed } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { useSpotlight } from './useSpotlight'

const props = defineProps<{
  target: string
  step: number
  title: string
  instruction: string
  confirm?: string
  hint?: string
  restoreLabel?: string
  detail?: string
  side?: string
}>()
defineEmits<{ previous: []; confirm: []; restore: []; chapters: [] }>()

const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const delayed = ref(false)
watch(() => props.target, (_, __, cleanup) => {
  delayed.value = false
  const timer = window.setTimeout(() => { delayed.value = true }, 3000)
  cleanup(() => clearTimeout(timer))
}, { immediate: true })
const layer = ref<HTMLElement | null>(null), tip = ref<HTMLElement | null>(null)
const { anchor, portal, visible, bubble, locate, inspecting } = useSpotlight(() => props.target, layer, tip, () => props.side)
</script>

<template>
  <Teleport :to="portal">
    <div ref="layer" class="tour-layer" data-tour-overlay>
      <section v-show="!inspecting || !!hint" ref="tip" :style="bubble" class="tour-tip" :class="{ invisible: !bubble, pointed: visible && !!bubble?.['--arrow-x'] }"
        :aria-label="L('操作引导', 'Guided tour')" data-tour-tip :data-anchor="visible ? target : undefined">
        <div class="tour-card">
          <div v-if="step > 1 || portal !== layer?.ownerDocument.body" class="tour-toolbar mb-2 flex items-center gap-2">
            <button v-if="step > 1" type="button" class="inline-flex items-center text-xs text-primary hover:underline" @click="$emit('previous')"><ChevronLeft class="h-4 w-4" />{{ L('上一步', 'Back') }}</button>
            <button v-if="portal !== layer?.ownerDocument.body" type="button" class="ml-auto text-xs text-primary" @click="$emit('chapters')">{{ L('目录', 'Menu') }}</button>
          </div>
          <div aria-live="polite" aria-atomic="true">
            <h2 class="text-base font-semibold">{{ title }}</h2>
            <p class="mt-1 text-sm text-muted-foreground">{{ anchor ? instruction : L('正在加载…', 'Loading…') }}</p>
          </div>
          <details v-if="detail" class="mt-2 text-xs leading-relaxed"><summary class="cursor-pointer text-primary">{{ L('了解更多', 'Learn more') }}</summary>{{ detail }}</details>
          <p v-if="hint" class="mt-2 rounded-md bg-muted p-2 text-xs leading-relaxed" role="status">{{ hint }}
            <button type="button" class="text-primary underline" @click="$emit('restore')">{{ restoreLabel || L('恢复本步', 'Restore step') }}</button>
          </p>
          <div v-if="visible ? confirm : anchor || delayed" class="mt-3 flex flex-wrap items-center gap-2">
            <button v-if="!visible && !anchor && !hint" type="button" class="text-xs text-primary" @click="$emit('restore')">{{ restoreLabel || L('恢复本步', 'Restore step') }}</button>
            <Button v-if="!visible" class="ml-auto" type="button" size="sm" @click="locate"><LocateFixed />{{ anchor ? L('返回操作位置', 'Return to control') : L('重试', 'Retry') }}</Button>
            <Button v-else-if="confirm" class="ml-auto" type="button" size="sm" @click="$emit('confirm')">{{ confirm }}<ChevronRight /></Button>
          </div>
        </div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.tour-layer { position: fixed; overflow: hidden; pointer-events: none; z-index: 1500; color: var(--text-primary); }
.tour-tip {
  position: absolute; pointer-events: auto; border-radius: 8px;
  background: var(--surface);
}
.tour-card {
  overflow: auto; overscroll-behavior: contain; max-height: inherit;
  padding: 12px 14px; border: 0.5px solid var(--border-strong, var(--border-default)); border-radius: inherit;
}
@media (min-height: 621px) {
  .tour-toolbar button { min-height: 28px; }
}
.pointed::before {
  content: ''; position: absolute; left: var(--arrow-x); top: var(--arrow-y);
  width: 13px; height: 13px; transform: translate(-50%, -50%) rotate(var(--rotation));
  background: var(--surface); border-top: 0.5px solid var(--border-strong, var(--border-default)); border-left: 0.5px solid var(--border-strong, var(--border-default));
}
@media (max-width: 480px), (max-height: 540px) {
  .tour-card { padding: 12px; }
}
@media (max-height: 620px) {
  .tour-card { padding: 8px 12px; }
  .tour-toolbar { margin-bottom: 2px; }
  .tour-card h2 { font-size: 14px; line-height: 18px; }
  .tour-card p { font-size: 14px; line-height: 18px; }
}
@media (max-height: 410px) {
  .tour-card { padding-block: 12px; }
  .tour-card > :last-child { margin-top: 4px; }
}
</style>
