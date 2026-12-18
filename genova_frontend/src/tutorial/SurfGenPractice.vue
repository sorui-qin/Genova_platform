<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ChevronLeft, ChevronRight, Crosshair } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import PocketViewer from './PocketViewer.vue'
import { useTutorial } from './session'
import { selectedId, type SurfGenArchive, type SurfGenRow } from './surfgenArchive'

const props = defineProps<{ archive: SurfGenArchive }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const tutorial = useTutorial()!
const { current, paused } = tutorial
const rows = props.archive.rows
const candidate = rows.find(row => row.id === selectedId)!
const previewKey = 'genova:tutorial:surfgen:preview'

function restore() {
  if (current.value === 'surfgen-evaluate') return candidate
  if (current.value === 'surfgen-focus') {
    try {
      const id = sessionStorage.getItem(previewKey)
      return rows.find(row => row.id === id) ?? rows[0]
    } catch { return rows[0] }
  }
}

const selected = shallowRef<SurfGenRow | undefined>(restore())
const pageSize = 25
const pages = Math.ceil(rows.length / pageSize)
const pageOf = (row: SurfGenRow) => Math.floor(rows.indexOf(row) / pageSize) + 1
const page = ref(selected.value ? pageOf(selected.value) : 1)
const pagedRows = computed(() => rows.slice((page.value - 1) * pageSize, page.value * pageSize))
const scroll = ref<HTMLDivElement>()
const loading = ref(true)
const label = computed(() => selected.value
  ? L('SurfGen 原始构象', 'Original SurfGen pose') + (selected.value === candidate ? ' B ' : ' ') + selected.value.id
  : L('参考配体', 'Reference ligand') + ' cyanopindolol')

watch(page, () => scroll.value?.scrollTo(0, 0))
// Save only the public archive ID while inspecting a freely chosen pose.
watch([current, selected], ([step, row]) => {
  try {
    if (step === 'surfgen-focus' && row) sessionStorage.setItem(previewKey, row.id)
    else sessionStorage.removeItem(previewKey)
  } catch { /* The selection is still available in memory. */ }
}, { immediate: true, flush: 'sync' })

watch([selected, paused], ([row, stopped]) => {
  if (!stopped && current.value === 'surfgen-evaluate' && row !== candidate) tutorial.previous()
})

function choose(row: SurfGenRow) {
  selected.value = row
  if (current.value === 'surfgen-select') tutorial.advance('surfgen-select')
  else if (row === candidate) tutorial.advance('surfgen-focus')
}

function focusCandidate() {
  page.value = pageOf(candidate)
  scroll.value?.scrollTo(0, 0)
  choose(candidate)
}
</script>

<template>
  <div class="module-workbench flex flex-col">
    <div class="workbench-toolbar">
      <h2>SurfGen {{ L('预计算结果', 'Precomputed results') }}</h2>
      <details class="text-xs leading-5 text-muted-foreground">
        <summary class="cursor-pointer">{{ L('首批上限 1000，实际生成 262。四批去重后取前 1000 个。', 'First batch: 262 generated (limit 1000). First 1000 unique molecules from four batches.') }}</summary>
        <p>{{ L('四批分别生成 262、633、106、50 个。共 1051 个，排除 9 个重复后按首次出现顺序截取。', 'The four batches yielded 262, 633, 106 and 50 molecules. We removed 9 duplicates from 1051 and kept the first 1000 in generation order.') }}</p>
        <p>{{ L('首批种子 2020，逐批增加 10000000。生成构象未经对接，不代表实验结合。', 'The seed started at 2020 and increased by 10000000 per batch. Generated poses are undocked and do not establish binding.') }}</p>
      </details>
    </div>
    <div class="practice min-h-0 flex-1 gap-3 p-3">
      <section class="flex min-h-0 min-w-0 flex-col gap-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <Button size="sm" variant="outline" data-tour="surfgen-focus" :disabled="loading || (current === 'surfgen-select' && !paused)" @click="focusCandidate">
            <Crosshair class="h-4 w-4" />{{ L('定位 B', 'Focus B') }}
          </Button>
          <Button size="sm" data-tour="surfgen-evaluate" :disabled="loading || current !== 'surfgen-evaluate' || selected !== candidate || paused"
            @click="tutorial.advance('surfgen-evaluate')">{{ L('查看 TarPass 结果', 'View TarPass results') }}</Button>
        </div>
        <div ref="scroll" class="workbench-table-scroll">
          <table class="table-fixed" :aria-label="L('生成分子', 'Generated molecules')">
            <thead>
              <tr>
                <th class="w-[120px]">{{ L('分子编号', 'Molecule ID') }}</th>
                <th class="w-[68px]">{{ L('批次', 'Batch') }}</th>
                <th>SMILES</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, index) in pagedRows" :key="row.id" class="cursor-pointer" :class="{ 'is-selected': selected === row }" @click="choose(row)">
                <td>
                  <button type="button" class="min-h-7 font-mono text-sm text-primary hover:underline" :aria-pressed="selected === row"
                    :data-tour="index === 0 ? 'surfgen-select' : undefined" :data-molecule="row.id">
                    {{ row.id }}<span v-if="row === candidate" class="ml-1 font-semibold">B</span>
                  </button>
                </td>
                <td class="text-xs">{{ row.batch }}</td>
                <td class="truncate font-mono text-xs" :title="row.smiles">{{ row.smiles }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="workbench-pagination">
          <Button size="sm" variant="outline" :disabled="page === 1" :aria-label="L('上一页', 'Previous page')" @click="page--"><ChevronLeft /></Button>
          <select v-model.number="page" class="h-8 rounded-md border bg-card px-2" :aria-label="L('分子范围', 'Molecule range')">
            <option v-for="n in pages" :key="n" :value="n">{{ (n - 1) * pageSize + 1 }}–{{ n * pageSize }} / {{ rows.length }}</option>
          </select>
          <Button size="sm" variant="outline" :disabled="page === pages" :aria-label="L('下一页', 'Next page')" @click="page++"><ChevronRight /></Button>
        </div>
      </section>
      <section class="pose flex min-h-0 min-w-0 flex-col gap-2">
        <h2 aria-live="polite" class="text-sm font-semibold">{{ label }}</h2>
        <div class="min-h-0 flex-1">
          <PocketViewer :receptor-pdb="archive.receptorPdb" :sdf="selected?.originalSdf ?? archive.referenceSdf" :label="label"
            @loading="loading = true" @ready="loading = false" @error="loading = false" />
        </div>
        <p v-if="selected" class="break-all font-mono text-xs">{{ selected.smiles }}</p>
        <p v-else class="text-xs text-muted-foreground">{{ L('在列表中选择分子，查看它在 2VT4 口袋中的原始构象。', 'Select a molecule to view its original pose in the 2VT4 pocket.') }}</p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.practice {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  grid-template-rows: minmax(260px, 1fr);
  overflow: auto;
}
@media (max-width: 767px) {
  .practice {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(230px, 45%) minmax(260px, 1fr);
  }
  .pose { grid-row: 1; }
}
</style>
