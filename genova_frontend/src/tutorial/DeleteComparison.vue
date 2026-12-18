<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import { diagram } from './deleteEdit'
import { summarize, type DeleteResults } from './deleteResults'
import PocketViewer from './PocketViewer.vue'
import { useTutorial } from './session'

const props = defineProps<{ data: DeleteResults; limit: number; baseline: number; parentSdf: string; receptorPdb: string }>()
const tutorial = useTutorial()!
const { current, paused, finished } = tutorial
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const { parent, variants, runs } = props.data
const molecules = [parent, ...variants].map(m => ({ ...m, src: diagram(m.svg) }))
const summary = variants.map(v => summarize(v, props.baseline))
const alwaysLower = summary.some(row => row.lower === runs.length)
const index = ref(0)
const run = ref(0)
const docked = ref(true)
const incorrect = ref(false)
const expanded = computed(() => finished.value || current.value === 'compare-judge')
const molecule = computed(() => molecules[index.value])
const pose = computed(() => variants[index.value - 1]?.poses[run.value])
const sdf = computed(() => !pose.value ? props.parentSdf : docked.value ? pose.value.dockedSdf : pose.value.generatedSdf)
const name = (item: { zh: string; en: string }) => L(item.zh, item.en)
const label = computed(() => pose.value
  ? [name(molecule.value), pose.value.run, docked.value ? L('重对接', 'Redocked') : 'DELETE', pose.value.id].join(' ')
  : 'B ' + props.data.parentId)
const fmt = (n: number) => n.toFixed(3)
const score = (i: number) => i === 0 ? props.baseline : variants[i - 1].poses[run.value].docked
const locked = computed(() => !paused.value && current.value === 'compare-docked')

watch([current, paused], () => {
  if (paused.value || finished.value) return
  index.value = current.value === 'compare-pick' ? 0 : 1
  run.value = 0
  docked.value = current.value !== 'compare-docked'
  incorrect.value = false
}, { immediate: true })
function pick(i: number) {
  index.value = i
  docked.value = true
  if (i === 1) tutorial.advance('compare-pick')
}
function answer(yes: boolean) {
  incorrect.value = yes !== alwaysLower
  if (!incorrect.value) tutorial.advance('compare-judge')
}
</script>

<template>
  <div data-comparison class="h-full overflow-auto overscroll-contain">
    <div class="mx-auto max-w-7xl space-y-3 p-3 text-sm sm:p-5">
      <div class="flex flex-wrap items-baseline gap-x-4 gap-y-1">
        <h2 class="text-lg font-semibold">{{ L('DELETE 替换前后', 'DELETE Before and after') }}</h2>
        <p class="text-muted-foreground" data-search-yield>
          {{ runs.length }} {{ L('轮', 'runs') }} {{ L('每轮上限', 'Limit per run') }} {{ limit }}
          {{ L('每轮得到相同的 ' + variants.length + ' 种结构', 'Same ' + variants.length + ' structures in each run') }}
          <span v-if="runs.every(r => r.reason === 'search_budget_exhausted')"> {{ L('搜索预算用尽', 'Search budget exhausted') }}</span>
        </p>
      </div>
      <div class="grid items-start gap-4 lg:grid-cols-[1.1fr_1fr] lg:grid-rows-[auto_1fr]">
        <div data-tour="compare-pick" class="grid min-w-0 grid-cols-3 gap-1.5 sm:gap-3">
          <button v-for="(item, i) in molecules" :key="item.key" type="button" :data-variant="item.key"
            class="flex min-w-0 flex-col items-center gap-1 rounded-lg border p-1.5 text-xs enabled:hover:border-primary sm:p-3"
            :disabled="locked" :aria-pressed="index === i" :class="index === i ? 'border-primary bg-blue-50' : 'bg-card'" @click="pick(i)">
            <span class="max-w-full font-semibold [overflow-wrap:anywhere] sm:text-sm">{{ name(item) }}</span>
            <img :src="item.src" width="500" height="250" :alt="item.smiles" class="mt-auto" />
            <span class="text-muted-foreground">{{ i ? 'DELETE' : 'TarPass' }}</span>
          </button>
        </div>
        <section class="min-w-0 space-y-3 rounded-lg border bg-card p-3 sm:p-4 lg:col-start-2 lg:row-span-2 lg:row-start-1">
          <div data-tour="compare-docked" data-tour-side="above" class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="font-semibold">{{ name(molecule) }} {{ pose?.run ?? L('单次基线', 'Single reference') }}</h3>
            <div v-if="pose" class="flex gap-1">
              <Button size="sm" :variant="docked ? 'outline' : 'default'" :aria-pressed="!docked" data-generated @click="docked = false">
                {{ L('生成姿态', 'Generated') }}
              </Button>
              <Button size="sm" :variant="docked ? 'default' : 'outline'" :aria-pressed="docked" data-redock
                @click="docked = true; tutorial.advance('compare-docked')">{{ L('重对接', 'Redocked') }}</Button>
            </div>
          </div>
          <div class="h-[clamp(14rem,38vh,26rem)]">
            <PocketViewer :receptor-pdb="receptorPdb" :sdf="sdf" :label="label" />
          </div>
          <div class="space-y-2 text-xs">
            <div class="flex flex-wrap justify-between gap-1 text-muted-foreground">
              <code class="break-all">{{ molecule.smiles }}</code>
              <span>{{ pose?.id ?? data.parentId }}</span>
            </div>
            <template v-if="docked">
              <p class="flex flex-wrap gap-x-2" data-hbonds>
                <strong>{{ L('预测氢键', 'Predicted H-bonds') }}</strong>
                <span>{{ (pose?.contacts ?? parent.contacts).join(' ') || '—' }}</span>
              </p>
              <p>{{ L('对接评分', 'Docked score') }} <strong>{{ fmt(score(index)) }}</strong> kcal/mol pH {{ data.ph }}
                <span v-if="pose?.charge"> {{ L('对接电荷', 'Docked charge') }} {{ pose.charge > 0 ? '+' : '' }}{{ pose.charge }}</span>
              </p>
            </template>
            <p v-else>{{ L('这是 DELETE 的生成坐标。下表评分对应 TarPass 重对接后的姿态。', 'These are DELETE coordinates. The table reports the redocked poses scored by TarPass.') }}</p>
            <p v-if="molecule.pains" data-pains class="rounded bg-amber-50 p-2 text-amber-900">
              {{ L('命中 PAINS 结构警示，需进一步核查可能的检测干扰。', 'A PAINS alert flags possible assay interference for review.') }}
            </p>
          </div>
          <div v-if="expanded" class="flex flex-wrap items-center gap-2 border-t pt-2 text-xs">
            <span>{{ L('查看轮次', 'View run') }}</span>
            <Button v-for="(r, i) in runs" :key="r.label" size="sm" :variant="run === i ? 'default' : 'outline'"
              :data-run="r.label" :aria-pressed="run === i" @click="run = i; docked = true">{{ r.label }}</Button>
            <span>Seed {{ runs[run].seed }}</span>
          </div>
        </section>
        <section class="min-w-0 space-y-3 rounded-lg border bg-card p-3 sm:p-4">
          <div data-tour="compare-runs" class="space-y-2">
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3 class="font-semibold">{{ L('TarPass 对照', 'TarPass comparison') }} {{ runs[run].label }}</h3>
              <Button v-if="!expanded" size="sm" data-all-runs :disabled="paused || current !== 'compare-runs'" @click="tutorial.advance('compare-runs')">
                {{ L('查看各轮评分', 'Scores across seeds') }}
              </Button>
              <span v-else class="text-xs text-muted-foreground">{{ L('B 仅评价一次', 'B was scored once') }}</span>
            </div>
            <table class="w-full text-left text-xs tabular-nums sm:text-sm" data-metrics>
              <thead><tr class="text-muted-foreground">
                <th>{{ L('结构', 'Molecule') }}</th><th>{{ L('对接', 'Docked') }} ↓</th><th>QED ↑</th><th>SA ↓</th><th>PAINS</th>
              </tr></thead>
              <tbody>
                <tr v-for="(item, i) in molecules" :key="item.key" :class="index === i && 'bg-blue-50'" :data-score-row="item.key">
                  <th>{{ name(item) }}</th><td>{{ fmt(score(i)) }}</td><td>{{ fmt(item.qed) }}</td><td>{{ fmt(item.sa) }}</td>
                  <td :class="item.pains && 'font-semibold text-amber-800'">{{ item.pains ? L('警示', 'Alert') : '—' }}</td>
                </tr>
              </tbody>
            </table>
            <p class="text-xs text-muted-foreground">{{ L('对接评分单位为 kcal/mol。QED 越高，类药性评分越好。SA 越低，合成预计越容易。', 'Docking scores in kcal/mol. Higher QED suggests better drug-likeness. Lower SA suggests easier synthesis.') }}</p>
          </div>
          <div v-if="expanded" data-tour="compare-judge">
            <div data-tour-compact class="space-y-2">
              <h3 class="font-semibold">{{ L('各轮重对接评分', 'Redocked scores') }} B {{ fmt(baseline) }}</h3>
              <table class="w-full text-xs tabular-nums sm:text-sm" data-repeats>
                <thead><tr class="text-muted-foreground">
                  <th>{{ L('轮次', 'Run') }}</th><th v-for="v in variants" :key="v.key">{{ name(v) }}</th>
                </tr></thead>
                <tbody>
                  <tr v-for="(r, i) in runs" :key="r.label" :class="run === i && 'bg-blue-50'">
                    <th>{{ r.label }}</th><td v-for="v in variants" :key="v.key">{{ fmt(v.poses[i].docked) }}</td>
                  </tr>
                  <tr><th>{{ L('均值', 'Mean') }}</th><td v-for="(s, i) in summary" :key="i">{{ fmt(s.mean) }}</td></tr>
                  <tr><th>{{ L('低于 B', 'Below B') }}</th><td v-for="(s, i) in summary" :key="i">{{ s.lower }}/{{ runs.length }}</td></tr>
                </tbody>
              </table>
              <div v-if="!finished" class="space-y-1">
                <div class="flex gap-2">
                  <Button v-for="yes in [true, false]" :key="String(yes)" size="sm" variant="outline" :disabled="paused"
                    :data-answer="String(yes)" @click="answer(yes)">{{ yes ? L('有', 'Yes') : L('没有', 'No') }}</Button>
                </div>
                <p v-if="incorrect" role="status" data-retry-answer class="text-xs text-amber-800">
                  {{ L('看「低于 B」这一行。只有每轮都更低才算。', 'Check the Below B row. A replacement needs a lower score in every run.') }}
                </p>
              </div>
              <p v-else role="status" data-conclusion class="rounded-md bg-blue-50 p-2 text-xs leading-relaxed text-blue-950">
                {{ alwaysLower ? L('至少一种替换物每轮的评分都低于 B。', 'At least one replacement scored below B in every run.') :
                  L('没有一种替换物每轮都优于 B。', 'No replacement scored below B in every run.') }}
                {{ L('B 只有一次评分，模型预测不能证明实验活性提高。', 'B has one reference score. Model predictions cannot establish improved experimental activity.') }}
              </p>
            </div>
          </div>
        </section>
      </div>
    </div>
  </div>
</template>

<style scoped>
th, td { padding: 0.34rem 0.18rem; text-align: right; overflow-wrap: anywhere; }
th:first-child { text-align: left; }
@media (min-width: 1024px) and (max-height: 820px) {
  th, td { padding-block: 0.18rem; }
  [data-variant] img { max-height: 4.5rem; object-fit: contain; }
}
@media (max-width: 380px) {
  th, td { font-size: 11px; padding: 0.28rem 0.1rem; }
}
</style>
