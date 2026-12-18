<script setup lang="ts">
import { computed, defineAsyncComponent, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import MoleculeViewer from '@/components/common/MoleculeViewer.vue'
import { Button } from '@/components/ui/button'
import { comparisonColors } from '@/utils/tarpassDefaults'
import { chapters } from './chapters'
import { jump } from './navigation'
import archive from '../data/v2/delete.json'

defineEmits<{ exit: []; chapters: [] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const dialog = ref<HTMLDialogElement>()
onMounted(() => dialog.value?.showModal())
const Molstar = defineAsyncComponent(() => import('@/components/molecule/drugflow_molstar.vue'))
const viewer = ref<InstanceType<typeof Molstar>>()
const selected = ref(0)
const spatial = ref(false)
const ready = ref(false)
const unavailable = ref(false)

function toggleView() {
  if (!spatial.value) {
    const canvas = document.createElement('canvas')
    const context = canvas.getContext('webgl2') || canvas.getContext('webgl')
    if (!context) { unavailable.value = true; return }
    context.getExtension('WEBGL_lose_context')?.loseContext()
  }
  ready.value = false
  spatial.value = !spatial.value
}
async function showOverlay(initialized: boolean) {
  const target = viewer.value
  if (!target) return
  ready.value = false
  try {
    if (!initialized) throw new Error('WebGL unavailable')
    await target.load_overlay(archive.parent.dockedSdf, 'sdf', 'parent', 0xf59e0b)
    await target.load_overlay(archive.rows[selected.value].generatedSdf, 'sdf', 'product', 0x1f4b99, false, true)
    ready.value = true
  } catch {
    if (viewer.value !== target) return
    unavailable.value = true
    spatial.value = false
  }
}
const structures = computed(() => [
  { title: L('母体', 'Parent'), group: '—CH₃', id: archive.parent.id, preview: archive.parent.edit_context },
  ...archive.rows.map(row => ({
    title: row.id === 'm00000000' ? L('氨甲基', 'Aminomethyl') : L('乙基', 'Ethyl'),
    group: row.id === 'm00000000' ? '—CH₂NH₂' : '—CH₂CH₃',
    id: row.id, preview: row.extra.edit_preview,
  })),
])
</script>

<template>
  <dialog ref="dialog" data-tour-summary class="m-auto w-[min(94vw,850px)] space-y-4 rounded-lg border bg-card p-5 text-sm text-card-foreground backdrop:bg-slate-950/25" aria-labelledby="compare-title" @cancel.prevent>
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h2 id="compare-title" class="text-base font-semibold">{{ L('比较优化前后的结构', 'Compare the parent and products') }}</h2>
      <Button v-if="!unavailable" variant="outline" size="sm" data-tour-spatial @click="toggleView">
        {{ spatial ? L('二维对照', '2D comparison') : L('三维叠合', '3D overlay') }}
      </Button>
    </div>
    <p v-if="unavailable" class="text-xs text-muted-foreground" role="status">{{ L('当前无法显示三维结构，已保留二维对照。', '3D is unavailable. The 2D comparison is still available.') }}</p>
    <div v-if="spatial" class="space-y-2" :data-overlay-ready="ready">
      <label class="flex flex-wrap items-center gap-2">
        {{ L('母体对接姿态与 DELETE 生成构象叠合', 'Docked parent overlaid with a DELETE-generated pose') }}
        <select v-model="selected" :disabled="!ready" class="ml-auto rounded border bg-card p-1" @change="showOverlay(true)">
          <option v-for="(item, i) in structures.slice(1)" :key="item.id" :value="i">{{ item.title }} {{ item.group }}</option>
        </select>
      </label>
      <div class="flex h-[min(42vh,360px)] min-h-[220px]">
        <Molstar ref="viewer" class="min-w-0 flex-1" :if_sequence_panel="false" :init_show_tree="false" :ligand_only="true" @init-complete="showOverlay" />
      </div>
      <p class="text-xs text-muted-foreground">{{ L('橙色碳原子属于母体，蓝色碳原子属于替换物。', 'Orange carbons belong to the parent and blue carbons to the product.') }}</p>
    </div>
    <template v-else>
    <p>{{ L('DELETE 保留了 15 个重原子，将末端甲基分别换成氨甲基和乙基。绿色表示保留，橙色表示移除，蓝色表示新增。', 'DELETE kept 15 heavy atoms and replaced the terminal methyl with aminomethyl or ethyl. Green marks retained atoms, orange marks removed atoms and blue marks additions.') }}</p>
    <div class="grid gap-3 sm:grid-cols-3">
      <figure v-for="(item, i) in structures" :key="item.id" class="min-w-0 rounded-md border p-2 text-center max-sm:grid max-sm:grid-cols-[100px_1fr] max-sm:items-center">
        <figcaption class="font-medium">{{ item.title }} {{ item.group }}</figcaption>
        <MoleculeViewer :smiles="item.preview.molfile" class="max-sm:row-span-2" width="100%" height="clamp(100px, 17vh, 150px)" :highlight-atom-colors="comparisonColors(item.preview, i === 0)" />
        <span class="text-xs text-muted-foreground">{{ item.id }}</span>
      </figure>
    </div>
    </template>
    <p>{{ L('你已完成从头生成、评价筛选和一轮局部优化。下一轮可将新分子送入 TarPass 评价，判断哪些结构值得继续优化。', 'You have completed de novo generation, screening and one round of local optimization. Evaluate the new molecules in TarPass to decide which ones to explore next.') }}</p>
    <footer class="flex flex-wrap justify-end gap-2">
      <Button variant="outline" @click="$emit('chapters')">{{ L('回顾教程', 'Review tutorial') }}</Button>
      <Button variant="outline" @click="jump(chapters[0], true)">{{ L('重新练习', 'Restart') }}</Button>
      <Button @click="$emit('exit')">{{ L('结束教程', 'Finish tutorial') }}</Button>
    </footer>
  </dialog>
</template>
