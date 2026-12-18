<script setup lang="ts">
import { onMounted, ref, shallowRef, watch, type Component } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'

const props = defineProps<{ receptorPdb: string; sdf: string; label: string }>()
const emit = defineEmits<{ loading: []; ready: []; error: [] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en

const molstar = shallowRef<Component>()
const viewer = ref<{
  set_visibility: (name: string) => void
  load_structure: (options: object) => Promise<string>
  load_overlay: (text: string, format: string, id: string, color: number, pocket: boolean) => Promise<number[][]>
}>()
const ribbon = ref(false)
const phase = ref<'loading' | 'ready' | 'error'>('loading')

function fail() {
  phase.value = 'error'
  emit('error')
}

async function start() {
  phase.value = 'loading'
  emit('loading')
  try {
    molstar.value = (await import('@/components/molecule/drugflow_molstar.vue')).default
  } catch {
    fail()
  }
}

const initialized = ref(false)
watch([initialized, () => props.sdf], async ([ready, sdf], _, onCleanup) => {
  const target = viewer.value
  if (!ready || !target) return
  let stale = false
  onCleanup(() => { stale = true })
  phase.value = 'loading'
  emit('loading')
  try {
    // Replacing the same overlay removes the old pose and its 5 Å pocket together.
    const coordinates = await target.load_overlay(sdf, 'sdf', 'candidate', 0xf59e0b, true)
    if (stale) return
    if (!coordinates?.length) throw new Error('Empty pose')
    phase.value = 'ready'
    emit('ready')
  } catch {
    if (!stale) fail()
  }
})

async function prepare(ready: boolean) {
  const target = viewer.value
  if (!target || !ready) return fail()
  try {
    await target.load_structure({ render_type: 'default', render_id: '0', format: 'pdb', input: props.receptorPdb, if_clean: true, only_display: true })
    // The cartoon can occlude the ligand. Keep the 5 Å pocket visible independently.
    ribbon.value = false
    target.set_visibility('Polymer')
    initialized.value = true
  } catch {
    fail()
  }
}
onMounted(start)
</script>

<template>
  <div class="relative isolate h-full overflow-hidden rounded-lg border bg-card" :data-pocket-state="phase" role="group" :aria-label="label">
    <div v-if="phase === 'error'" role="alert" class="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-sm">
      {{ L('三维视图不可用。请检查 WebGL 支持，也可继续浏览分子列表。', '3D view unavailable. Check WebGL support or continue with the molecule list.') }}
      <Button size="sm" variant="outline" @click="initialized = false; start()">{{ L('重试', 'Retry') }}</Button>
    </div>
    <component :is="molstar" v-else-if="molstar" ref="viewer" :if_sequence_panel="false" :init_show_tree="false" :show_tool="false" @init-complete="prepare" />
    <div v-if="phase === 'ready'" class="pointer-events-none absolute inset-x-2 top-2 flex items-center justify-between gap-1 text-xs">
      <span class="rounded bg-card/90 px-2 py-1">{{ L('5 Å 口袋', '5 Å pocket') }}</span>
      <label class="pointer-events-auto flex cursor-pointer items-center gap-2 rounded border bg-card/90 px-2 py-1">
        <input v-model="ribbon" type="checkbox" @change="viewer?.set_visibility('Polymer')" />
        {{ L('蛋白丝带', 'Protein ribbon') }}
      </label>
    </div>
    <div v-if="phase === 'loading'" role="status" class="absolute inset-0 grid place-items-center bg-card text-sm text-muted-foreground">
      {{ L('正在加载三维构象…', 'Loading 3D pose…') }}
    </div>
  </div>
</template>

<style scoped>
:deep(.drugflow_molstar) { min-width: 0; min-height: 0; }
</style>
