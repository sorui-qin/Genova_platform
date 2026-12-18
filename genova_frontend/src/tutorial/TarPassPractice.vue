<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import TarPassFilterEditor from '@/components/molecule/TarPassFilterEditor.vue'
import { validFilters, type MetricFilterDraft } from '@/components/molecule/useTarPassMetrics'
import { useTutorial } from './session'
import type { SurfGenArchive } from './surfgenArchive'
import { exampleRules, isExample, passesRules, sortScores, stages, type Score, type TarPassRow } from './tarpass'
import TarPassPose from './TarPassPose.vue'

const props = defineProps<{ archive: SurfGenArchive; selectedId: string; scores: TarPassRow[] }>()
const tutorial = useTutorial()!
const { current, paused } = tutorial
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const rows = props.scores
const source = new Map(props.archive.rows.map(row => [row.id, row]))
const origin = (row: TarPassRow) => source.get(row.id)!
const letter = (row: TarPassRow) => origin(row).letter
const eligible = rows.filter(row => row.passes)
const shortlist = eligible.filter(letter).sort((a, b) => letter(a)!.localeCompare(letter(b)!))
const selected = shortlist.find(row => row.id === props.selectedId)!
const failed = rows.filter(row => row.status === 'failed')
const clusters = new Set(eligible.map(row => row.cluster)).size
const caseMetrics = { qed: { label: 'QED' }, sa_score: { label: 'SA' } }
const screen = stages.map((stage, index) => ({
  stage,
  count: rows.filter(row => stages.slice(0, index + 1).every(key => !row.failedStages.includes(key))).length,
}))
const checkLabels = computed(() => ({
  structure: L('结构核查', 'Structural checks'),
  qed: 'QED > 0.4', sa: 'SA < 5', mw: '180–450 Da',
  poses: L('两种姿态与评分有效', 'Valid poses and scores'),
  clashes: L('两种姿态均无碰撞', 'No clashes in either pose'),
  alerts: L('无预设结构警示', 'No selected structural alerts'),
  editable: L('允许局部替换', 'Local replacement possible'),
}))

const rules = ref<MetricFilterDraft[]>(exampleRules())
const active = shallowRef<TarPassRow[]>(rows)
const focus = shallowRef(selected)
const inspected = shallowRef<TarPassRow>()
const rank = computed(() => 1 + eligible.filter(row => row.docked! < focus.value.docked!).length)
const mode = ref<'scores' | 'properties' | 'checked' | 'eligible' | 'shortlist'>('scores')
const sortBy = ref<Score>()
const descending = ref(false)
const page = ref(0)
const pageSize = 12
const candidates = computed(() => mode.value === 'shortlist')
const locked = computed(() => !paused.value && current.value !== 'tarpass-pick')
const labels = computed(() => ({
  original: L('原始评分', 'Original score'), docked: L('对接评分', 'Docked score'), cnn: 'CNN',
  qed: 'QED', sa: 'SA', mw: 'MW (Da)', rmsd: 'RMSD (Å)',
}))
const columns = computed<Score[]>(() => {
  if (mode.value === 'properties' || mode.value === 'checked') return ['qed', 'sa', 'mw', 'docked']
  if (candidates.value) return ['docked', 'original', 'qed', 'sa', 'rmsd']
  return ['docked', 'original', 'cnn', 'rmsd']
})
const visible = computed(() => {
  const ordered = sortBy.value ? sortScores(active.value, sortBy.value, descending.value) : active.value
  return ordered.slice(page.value * pageSize, (page.value + 1) * pageSize)
})
function display(next: typeof mode.value, list: TarPassRow[]) {
  inspected.value = undefined
  mode.value = next
  active.value = list
  page.value = 0
  sortBy.value = undefined
  descending.value = false
}

function properties() {
  display('properties', rows)
  rules.value = exampleRules()
  tutorial.advance('tarpass-properties')
}
function apply() {
  if (!validFilters(rules.value, caseMetrics)) return
  const preset = isExample(rules.value)
  display(preset ? 'checked' : 'properties', rows.filter(row => passesRules(row, rules.value)))
  if (preset) tutorial.advance('tarpass-filter')
}
function sort(key: Score) {
  descending.value = sortBy.value === key ? !descending.value : key === 'qed' || key === 'cnn'
  sortBy.value = key
  page.value = 0
  if (key === 'docked' && !descending.value) tutorial.advance('tarpass-sort')
}
function pick(row: TarPassRow) {
  focus.value = row
  if (row.id === props.selectedId) tutorial.advance('tarpass-pick')
}

// A checkpoint is enough to reconstruct this static case, including reverse navigation.
watch([current, paused], () => {
  if (paused.value) return
  rules.value = exampleRules()
  switch (current.value) {
    case 'tarpass-properties': display('scores', rows); break
    case 'tarpass-filter': display('properties', rows); break
    case 'tarpass-screen': display('checked', rows.filter(row => passesRules(row, rules.value))); break
    case 'tarpass-sort': display('eligible', eligible); break
    case 'tarpass-shortlist': display('eligible', eligible); sortBy.value = 'docked'; break
    default:
      display('shortlist', shortlist)
      focus.value = current.value === 'tarpass-pick' ? shortlist[0] : selected
  }
}, { immediate: true })
</script>
<template>
  <div class="h-full overflow-auto overscroll-contain" data-tarpass-practice>
    <div class="mx-auto max-w-[1640px] p-3 sm:p-5">
      <div class="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
        <h2 class="text-lg font-semibold">TarPass {{ L('评价结果', 'Evaluation results') }}</h2>
        <span>{{ rows.length }} {{ L('个送评', 'evaluated') }}</span>
        <span>{{ rows.length - failed.length }} {{ L('个有评分', 'scored') }}</span>
        <button class="text-amber-800 enabled:underline" :disabled="mode !== 'scores'" @click="display('scores', active === failed ? rows : failed)">
          {{ failed.length }} {{ L('个配体准备失败', 'failed ligand preparation') }}
        </button>
      </div>
      <div class="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1.2fr)_minmax(26rem,1fr)]">
        <section class="min-w-0">
          <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
            <h3 class="font-semibold" aria-live="polite" data-tarpass-count>
              {{ candidates ? L('案例候选', 'Shortlist') : L('当前记录', 'Matching rows') }} {{ active.length }}
            </h3>
            <div v-if="mode === 'scores' || mode === 'properties'" class="flex gap-1">
              <Button size="sm" :variant="mode === 'scores' ? 'default' : 'outline'" :disabled="!paused && mode !== 'scores'"
                @click="display('scores', rows)">{{ L('对接指标', 'Docking') }}</Button>
              <Button size="sm" data-tour="tarpass-properties" :variant="mode === 'properties' ? 'default' : 'outline'"
                @click="properties">QED + SA</Button>
            </div>
            <Button v-else-if="mode === 'eligible'" data-tour="tarpass-shortlist" data-tour-side="above" size="sm" :disabled="!paused && current === 'tarpass-sort'"
              @click="display('shortlist', shortlist); focus = shortlist[0]; tutorial.advance('tarpass-shortlist')">
              {{ L('比较 5 个候选', 'Compare 5 candidates') }}
            </Button>
            <Button v-if="paused" size="sm" variant="outline" @click="display('scores', rows)">{{ L('全部记录', 'All rows') }}</Button>
          </div>
          <div class="workbench-table-scroll" data-score-table :data-tour="candidates ? 'tarpass-table' : undefined">
            <table class="whitespace-nowrap">
              <thead>
                <tr>
                  <th>{{ L('分子编号', 'Molecule ID') }}</th>
                  <th v-for="key in columns" :key="key" class="text-right" :aria-sort="sortBy === key ? (descending ? 'descending' : 'ascending') : undefined">
                    <button class="inline-flex items-center gap-1 py-1 enabled:hover:underline" :disabled="candidates"
                      data-tour-side="above" :data-tour="key === 'docked' && mode === 'eligible' ? 'tarpass-sort' : undefined" @click="sort(key)">
                      {{ labels[key] }}
                      <component :is="sortBy !== key ? ArrowUpDown : descending ? ArrowDown : ArrowUp"
                        v-if="!candidates" class="size-3.5" :class="{ 'text-primary': sortBy === key }" />
                    </button>
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in visible" :key="row.id" :data-row="row.id" :class="{ 'is-selected': candidates && focus.id === row.id }">
                  <td>
                    <button v-if="candidates" class="flex items-center gap-2 text-sm text-primary enabled:hover:underline"
                      :data-tour-compact="row.id === selectedId ? true : undefined" :data-tour="row.id === selectedId ? 'tarpass-pick' : undefined" :disabled="locked" :aria-pressed="focus === row" @click="pick(row)">
                      <b class="grid size-7 place-items-center rounded-full" :class="focus === row ? 'bg-primary text-white' : 'bg-secondary'">{{ letter(row) }}</b>
                      {{ row.id }}
                    </button>
                    <template v-else>
                      <button v-if="mode === 'scores' || mode === 'eligible'" type="button" class="text-primary hover:underline"
                        :aria-pressed="inspected === row" @click="inspected = row">{{ row.id }}</button>
                      <span v-else>{{ row.id }}</span>
                      <span v-if="row.status === 'failed'" class="block text-xs text-amber-800">{{ L('配体准备失败', 'Ligand preparation failed') }}</span>
                    </template>
                  </td>
                  <td v-for="key in columns" :key="key" class="text-right">{{ row[key]?.toFixed(3) ?? '—' }}</td>
                </tr>
                <tr v-if="!visible.length"><td :colspan="columns.length + 1">{{ $t('platform.ppNoResults') }}</td></tr>
              </tbody>
            </table>
          </div>
          <div v-if="active.length > pageSize" class="mt-2 flex items-center justify-end gap-3 text-sm">
            <span>{{ page + 1 }} / {{ Math.ceil(active.length / pageSize) }}</span>
            <Button size="sm" variant="outline" :disabled="page === 0" @click="page--">{{ L('上一页', 'Previous') }}</Button>
            <Button size="sm" variant="outline" :disabled="(page + 1) * pageSize >= active.length" @click="page++">{{ L('下一页', 'Next') }}</Button>
          </div>
          <p v-if="candidates" class="mt-3 text-sm text-muted-foreground">
            <strong class="mb-1 block font-medium text-foreground" data-docked-rank>
              {{ letter(focus) }} {{ L('对接评分排名', 'Docking rank') }} {{ rank }}/{{ eligible.length }} {{ L('簇', 'Cluster') }} {{ focus.cluster }}
            </strong>
            {{ L('从 125 簇中综合考虑可编辑性、评分排名和结构差异，按案例顺序展示 A–E。', 'A–E show a diverse selection from 125 clusters, considering editability and combined rank. Letters follow the case order.') }}
          </p>
          <p v-else class="mt-3 text-xs text-muted-foreground">
            {{ L('原始和对接评分来自模型预测。筛选和排序使用未舍入的数值。', 'Scores are model-predicted affinities. Filtering and sorting use unrounded values.') }}
          </p>
        </section>
        <aside class="min-w-0 space-y-4 rounded-lg border bg-card p-3 text-sm sm:p-4"
          :class="{ 'max-lg:order-first': !candidates && (mode !== 'scores' || inspected) }">
          <TarPassPose v-if="candidates" :row="focus" :source="origin(focus)" :receptor-pdb="archive.receptorPdb" :selected-id="selectedId" />
          <template v-else-if="inspected">
            <Button size="sm" variant="outline" @click="inspected = undefined">{{ L('返回结果概览', 'Back to overview') }}</Button>
            <TarPassPose :row="inspected" :source="origin(inspected)" :receptor-pdb="archive.receptorPdb" :selected-id="selectedId" />
          </template>
          <template v-else-if="mode === 'properties'">
            <h3 class="font-semibold">{{ L('性质筛选', 'Property filters') }}</h3>
            <p class="text-muted-foreground">{{ L('先检查结构，保留 904 个分子。QED 越高越符合类药性偏好，SA 越低通常越容易合成。', '904 molecules pass the structure check. Higher QED suggests greater drug-likeness. Lower SA suggests easier synthesis.') }}</p>
            <TarPassFilterEditor v-model="rules" :metrics="caseMetrics" hide-help />
            <div class="flex flex-wrap items-center gap-2">
              <Button size="sm" data-tour="tarpass-filter" :disabled="!validFilters(rules, caseMetrics)" @click="apply">{{ $t('platform.applyFilters') }}</Button>
              <Button size="sm" variant="outline" @click="rules = exampleRules()">{{ L('恢复示例条件', 'Restore example filters') }}</Button>
            </div>
            <p v-if="active !== rows || !isExample(rules)" role="status" class="text-sm text-amber-800">
              {{ L('可试用自定义条件。恢复示例条件并应用后继续引导。', 'Try custom conditions here. Restore and apply the example filters to continue.') }}
            </p>
          </template>
          <template v-else>
            <h3 class="font-semibold">{{ mode === 'scores' ? L('本轮评价', 'Evaluation setup') : L('逐项筛选 剩余数量', 'Remaining after each check') }}</h3>
            <template v-if="mode === 'scores'">
              <p>{{ L('对同一分子比较 SurfGen 原始构象和重新对接后的构象。', 'Compare each original SurfGen pose with its redocked pose.') }}</p>
              <dl class="space-y-3 text-muted-foreground">
                <div><dt class="font-semibold text-foreground">CNN</dt><dd>{{ L('对接姿态的模型评分。', 'Model score of the redocked pose.') }}</dd></div>
                <div><dt class="font-semibold text-foreground">RMSD</dt><dd>{{ L('在同一受体坐标系中比较姿态变化，单位为 Å。', 'Pose displacement in the same receptor coordinate frame, in Å.') }}</dd></div>
              </dl>
            </template>
            <template v-else>
              <div class="space-y-2">
                <div v-for="(item, i) in screen" :key="item.stage" class="flex justify-between gap-2 border-b pb-2">
                  <span>{{ checkLabels[item.stage] }}</span>
                  <b class="tabular-nums">{{ mode === 'checked' && i > 2 ? '—' : item.count }}</b>
                </div>
              </div>
              <Button v-if="mode === 'checked'" size="sm" data-tour="tarpass-screen"
                @click="display('eligible', eligible); tutorial.advance('tarpass-screen')">{{ L('应用其余 5 项检查', 'Apply 5 remaining checks') }}</Button>
              <p v-else class="font-semibold text-primary">{{ eligible.length }} {{ L('个分子', 'molecules') }} {{ clusters }} {{ L('个簇', 'clusters') }}</p>
              <details class="text-xs leading-relaxed text-muted-foreground">
                <summary class="cursor-pointer">{{ L('查看本例检查规则', 'View case criteria') }}</summary>
                <p class="mt-2">{{ L('排除结构异常和预设警示，包括 PAINS、Glaxo、SureChEMBL 及本例局部规则。核对两种姿态的身份、几何、评分及碰撞。局部替换须有非环单键，保留至少 5 个重原子及原结构的 60%。', 'Check molecular structure and exclude PAINS, Glaxo, SureChEMBL and case-specific alerts. Verify identity, geometry, scores and clashes in both poses. Local replacement requires a non-ring single bond retaining at least 5 heavy atoms and 60% of the structure.') }}</p>
              </details>
            </template>
          </template>
        </aside>
      </div>
    </div>
  </div>
</template>
<style scoped>
.workbench-table-scroll { max-height: none; }
@media (max-width: 640px) {
  .workbench-table-scroll :is(td, th) { padding-left: 8px; padding-right: 8px; font-size: 12px; }
}
</style>
