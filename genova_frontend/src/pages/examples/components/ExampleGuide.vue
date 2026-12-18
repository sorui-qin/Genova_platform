<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { Download, ChevronRight } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import type { MetricFilter } from '@/components/molecule/useTarPassMetrics'
import MoleculeViewer from '@/components/common/MoleculeViewer.vue'
import { exampleRoot, type ExampleManifest, type ExampleRun } from '@/api/examples'
import { withAppBase } from '@/utils/appBase'
import inputs from '../data/inputs.json'

const props = defineProps<{ manifest: ExampleManifest; run: ExampleRun; filterReady: boolean; applied: MetricFilter[] }>()
defineEmits<{ filter: [rules: MetricFilter[]] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const guide = ref<HTMLElement>()
const step = ref(0)
watch(step, () => {
  if (guide.value && guide.value.getBoundingClientRect().top < 0) guide.value.scrollIntoView({ block: 'start' })
}, { flush: 'post' })
const qedRule: MetricFilter = { metric: 'qed', op: 'gt', value: 0.61 }
const exampleApplied = computed(() => {
  const [rule] = props.applied
  return props.applied.length === 1 && rule.metric === qedRule.metric && rule.op === qedRule.op && rule.value === qedRule.value
})
const first = computed(() => props.run === 'delete-1')
const cloud = computed(() => props.run === 'ecloudgen')
const input = computed(() => inputs.runs[props.run])
const current = computed(() => props.manifest.runs[props.run])
const settings = computed(() => current.value.generation)
const epso = computed(() => props.manifest.epso)
const stages = computed(() => [
  L('输入与口袋', 'Inputs & pocket'),
  cloud.value ? L('从头生成', 'De novo design') : L('侧链编辑', 'Side-chain edit'),
  L('评估与筛选', 'Evaluate & filter'),
  cloud.value ? L('EPSO 优化', 'EPSO optimization') : first.value ? L('进入第二轮', 'Next round') : L('回看两轮', 'Compare rounds'),
])
const durations = computed(() => [props.manifest.preparation_seconds, current.value.generation_seconds,
  current.value.evaluation_seconds, cloud.value ? epso.value.seconds : null])
const coordinates = (values: number[]) => values.map(v => v.toFixed(3)).join(' / ')
const fileUrl = (key: 'protein' | 'reference') => withAppBase(exampleRoot + '/' + props.run + '/artifact?key=' + key)
const recordUrl = computed(() => 'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(props.manifest, null, 2)))
const previewUrl = computed(() => 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(input.value.svg))
</script>

<template>
  <section ref="guide" class="guide" :aria-label="L('示例步骤', 'Example walkthrough')">
    <nav :aria-label="L('步骤', 'Steps')" class="steps">
      <button v-for="(label, i) in stages" :key="i" type="button" :aria-current="step === i ? 'step' : undefined" @click="step = i">
        <span>{{ i + 1 }}</span>{{ label }}
      </button>
    </nav>
    <div class="guide-body" :class="{ 'with-figure': step < 2 && manifest.version === inputs.version }">
      <figure v-if="step < 2 && manifest.version === inputs.version">
        <img :src="previewUrl" :alt="cloud ? L('定位口袋的参考配体', 'Pocket reference ligand') : L('起始配体的保留和移除区域', 'Retained and removed atoms of the starting ligand')" />
        <figcaption v-if="cloud">{{ L('口袋定位配体', 'Reference for pocket placement') }}</figcaption>
        <figcaption v-else>
          <span><i class="kept"></i>{{ L('保留 ' + input.retained + ' 个原子', input.retained + ' retained atoms') }}</span>
          <span><i class="removed"></i>{{ L('移除 ' + input.removed + ' 个原子', input.removed + ' removed') }}</span>
        </figcaption>
      </figure>
      <div class="stage" aria-live="polite">
        <template v-if="step === 0">
          <h2>{{ cloud ? L('从这个口袋出发，能生成哪些不同的分子？', 'What can we design from the pocket alone?')
            : first ? L('保留核心结构，替换侧链后选哪个分子？', 'Which side-chain replacement should we carry forward?')
            : L('沿用第一轮的位点，第二轮得到了新结构吗？', 'Did the second edit produce a new structure?') }}</h2>
          <p v-if="run === 'delete-2'">{{ L('把第一轮 m00000000 的原始构象作为编辑起点。受体和口袋保持不变。打开表单时会将该构象保存为输入文件。', 'Start from the original pose of m00000000 in round 1. Keep the receptor and pocket fixed. Opening the form saves this pose as an input file.') }}</p>
          <p v-else>{{ L('用 2VT4_protein.pdb 准备受体，用 2VT4_ligand.sdf 定位口袋。', 'Prepare the receptor from 2VT4_protein.pdb and locate the pocket with 2VT4_ligand.sdf.') }}
            {{ cloud ? L('参考配体只用于定位，不锁定骨架。', 'The reference locates the site without fixing a scaffold.') : L('参考配体也是本轮的编辑起点。', 'The reference ligand is also the starting structure for the edit.') }}</p>
          <dl class="facts">
            <div><dt>pH</dt><dd>{{ manifest.preparation.ph }}</dd></div>
            <div><dt>{{ L('盒中心', 'Box center') }} (Å)</dt><dd>{{ coordinates(manifest.site.box.center) }}</dd></div>
            <div><dt>{{ L('盒尺寸', 'Box size') }} (Å)</dt><dd>{{ coordinates(manifest.site.box.size) }}</dd></div>
          </dl>
          <div class="links">
            <a :href="fileUrl('protein')" download="2VT4-prepared.pdb"><Download />{{ L('已准备的受体', 'Prepared receptor') }} PDB</a>
            <a :href="fileUrl('reference')" :download="'2VT4-' + run + '-reference.sdf'"><Download />{{ L('本轮参考配体', 'Reference ligand') }} SDF</a>
          </div>
        </template>
        <template v-else-if="step === 1">
          <h2>{{ cloud ? L('用 ECloudGen 生成二维候选', 'Generate 2D candidates with ECloudGen') : L('在 DELETE 中选择侧链编辑', 'Choose side-chain editing in DELETE') }}</h2>
          <p>{{ cloud ? L('在从头生成页面选用已准备的口袋。电子云采样和解码得到 SMILES，三维构象来自下一步对接。', 'Select the prepared pocket in De Novo Generation. Decoding yields SMILES. Docking provides the 3D poses in the next step.')
            : L('在先导优化页面核对起始配体。绿色原子保留，橙色区域移除。下方候选图中的蓝色原子是新增部分。', 'Check the starting ligand in Lead Optimization. Keep the green atoms and remove the orange ones. Blue atoms in the candidates below show the additions.') }}</p>
          <dl class="facts">
            <template v-if="cloud">
              <div><dt>{{ L('电子云数', 'Clouds') }}</dt><dd>{{ settings.num_clouds }}</dd></div>
              <div><dt>{{ L('每个云的解码次数', 'Decodes per cloud') }}</dt><dd>{{ settings.decodes_per_cloud }}</dd></div>
            </template>
            <template v-else>
              <div><dt>{{ L('束宽', 'Beam size') }}</dt><dd>{{ settings.beam_size }}</dd></div>
              <div><dt>{{ L('最大步数', 'Max steps') }}</dt><dd>{{ settings.max_steps }}</dd></div>
            </template>
            <div><dt>{{ L('随机种子', 'Seed') }}</dt><dd>{{ settings.seed }}</dd></div>
            <div><dt>{{ L('目标分子数', 'Target count') }}</dt><dd>{{ settings.target_num_molecules ?? settings.num_molecules }}</dd></div>
          </dl>
        </template>
        <template v-else-if="step === 2">
          <h2>{{ L('用 TarPass 比较候选分子', 'Compare candidates with TarPass') }}</h2>
          <p>{{ L('这次评估没有设置性质预筛或关键相互作用限制。按对接分数排序，再打开三维视图检查相互作用。计算分数不能证明实验活性。', 'This run used no property prefilters or required interactions. Sort by docked affinity and inspect contacts in 3D. Scores do not establish experimental activity.') }}</p>
          <p>{{ cloud ? L('生成时没有三维坐标，只能比较对接构象。', 'The generated molecules lacked 3D coordinates, so only docked poses are available.')
            : L('在三维视图中叠合原始构象和重新对接的构象，比较姿态变化。', 'In the 3D view, overlay the original and redocked poses to compare their orientation.') }}</p>
          <div v-if="first" class="flex flex-wrap items-center gap-3">
            <Button variant="outline" size="sm" :disabled="!filterReady || (!!applied.length && !exampleApplied)" @click="$emit('filter', exampleApplied ? [] : [{ ...qedRule }])">
              {{ exampleApplied ? L('撤销示例筛选', 'Undo example filter') : L('试用筛选', 'Try filter') }} QED &gt; {{ qedRule.value }}
            </Button>
            <span v-if="applied.length && !exampleApplied" class="text-xs text-muted-foreground">{{ L('请先清除自定义筛选。', 'Clear your custom filters first.') }}</span>
            <span v-else-if="!exampleApplied" class="text-xs text-muted-foreground">{{ L('哪一个分子会留下？', 'Which candidate remains?') }}</span>
          </div>
        </template>
        <template v-else-if="first">
          <h2>{{ L('为什么选择 m00000000？', 'Why carry m00000000 forward?') }}</h2>
          <p>{{ L('只有这个分子的 QED 大于 0.61。示例沿用它的原始构象和同一个口袋，进入下一轮侧链编辑。', 'Only this candidate has QED above 0.61. Round 2 uses its original pose in the same pocket for another side-chain edit.') }}</p>
          <RouterLink class="step-link" :to="{ query: { run: 'delete-2' } }">{{ L('查看第二轮的输入', 'Inspect the round 2 input') }} →</RouterLink>
        </template>
        <template v-else-if="!cloud">
          <h2>{{ L('两条记录中只有一条与起点不同', 'Only one structure differs from the starting ligand') }}</h2>
          <p>{{ L('本轮 m00000001 与第一轮 m00000000 的 SMILES 相同。每轮都重新编号，跨轮比较时请核对结构。', 'Round 2 m00000001 has the same SMILES as round 1 m00000000. IDs restart each round, so match structures across rounds.') }}</p>
          <RouterLink class="step-link" :to="{ query: { run: 'delete-1' } }">← {{ L('回到第一轮', 'Review round 1') }}</RouterLink>
        </template>
        <template v-else>
          <h2>{{ L('从 m00000000 的完整 SMILES 开始优化', 'Start EPSO from the full SMILES of m00000000') }}</h2>
          <p><code v-if="manifest.version === inputs.version" class="break-all">{{ inputs.epsoSeed }}</code>
            {{ epso.parameters.optimizer.num_particles }} {{ L('个粒子', 'particles') }} × {{ epso.parameters.optimizer.num_steps }} {{ L('步', 'steps') }} {{ L('随机种子', 'Seed') }} {{ epso.parameters.optimizer.seed }}</p>
          <dl class="facts">
            <div v-for="target in epso.parameters.objectives" :key="target.metric">
              <dt>{{ $t('platform.epsoMetric_' + target.metric) }}</dt>
              <dd>{{ target.upper == null ? '≥ ' + target.lower : target.lower + '–' + target.upper }}</dd>
            </div>
          </dl>
          <p>{{ L('两个输出的适应度相同。EPSO 使用归一化 SA（越高越好），不能与下方 TarPass 的原始 SA 评分直接比较。', 'Both outputs have equal fitness. EPSO uses normalized SA (higher is better). Compare it separately from the raw TarPass SA score below.') }}</p>
          <div class="epso-results">
            <div v-for="row in epso.rows" :key="row.rank">
              <MoleculeViewer :smiles="row.smiles" width="250px" height="120px" />
              <p class="break-all font-mono text-xs">{{ row.smiles }}</p>
              <p>QED {{ Number(row.qed).toFixed(3) }} SA {{ row.sa }} MW {{ Number(row.mw).toFixed(2) }} Fitness {{ row.fitness }}</p>
            </div>
          </div>
        </template>
      </div>
    </div>
    <footer>
      <span v-if="durations[step] != null">{{ L('本步计算耗时', 'Recorded compute time') }} {{ durations[step] }} s {{ manifest.gpu }}</span>
      <a :href="recordUrl" download="2VT4-record.json"><Download />{{ L('参数与输入校验值', 'Settings & input checksums') }} JSON</a>
      <button v-if="step < stages.length - 1" type="button" class="step-link" @click="step++">{{ L('下一步', 'Next') }}<ChevronRight /></button>
    </footer>
  </section>
</template>

<style scoped>
.guide { scroll-margin-top: 64px; border: 1px solid var(--border-default); border-radius: 10px; background: var(--surface); overflow: hidden; }
.steps { display: grid; grid-template-columns: repeat(4, 1fr); background: var(--surface-secondary); }
.steps button { display: flex; align-items: center; justify-content: center; gap: 8px; padding: 11px 6px; border-bottom: 2px solid transparent; color: var(--text-secondary); font-weight: 500; }
.steps button:hover { background: var(--selection-bg); }
.steps button[aria-current] { color: var(--action-primary); border-bottom-color: currentColor; background: var(--selection-bg); }
.steps span { display: grid; place-items: center; width: 21px; height: 21px; border-radius: 50%; background: var(--surface); font-size: 12px; }
.steps button[aria-current] span { background: var(--action-primary); color: white; }
.guide-body { display: grid; align-items: center; padding: 16px 22px; gap: 20px; }
.with-figure { grid-template-columns: minmax(215px, 27%) minmax(0, 1fr); }
figure { display: grid; justify-items: center; gap: 6px; }
figure img { width: 100%; max-width: 275px; height: 132px; object-fit: contain; }
figcaption, footer, .links, a, .step-link, figcaption span { display: flex; align-items: center; gap: 5px; }
figcaption, footer, .links { flex-wrap: wrap; color: var(--text-secondary); font-size: 12px; }
figcaption { gap: 8px; }
figcaption i { width: 10px; height: 10px; border-radius: 50%; }
.kept { background: rgb(30% 80% 50%); }
.removed { background: rgb(100% 55% 45%); }
.stage { display: grid; gap: 10px; min-width: 0; }
h2 { font-size: 18px; line-height: 1.4; font-weight: 600; text-wrap: balance; }
p { line-height: 1.5; color: var(--text-secondary); }
.facts { display: flex; flex-wrap: wrap; gap: 8px 28px; font-variant-numeric: tabular-nums; }
dt { color: var(--text-secondary); font-size: 12px; }
dd { font-weight: 500; }
.links, footer { gap: 8px 20px; }
a, .step-link { width: fit-content; font-weight: 500; color: var(--action-primary); }
a:hover, .step-link:hover { text-decoration: underline; }
footer { padding: 9px 20px; border-top: 1px solid var(--border-default); }
footer button { margin-left: auto; font-size: 14px; }
svg { width: 14px; height: 14px; }
.epso-results { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr)); gap: 16px; }
.epso-results > div { display: grid; justify-items: center; gap: 6px; min-width: 0; text-align: center; font-size: 12px; }
@container (max-width: 790px) {
  .steps { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .steps button { justify-content: start; font-size: 12px; gap: 4px; text-align: left; }
  .steps span { flex-shrink: 0; }
  .guide-body { grid-template-columns: minmax(0, 1fr); padding: 12px; gap: 12px; }
  figure img { height: 112px; }
  h2 { font-size: 16px; }
  footer { padding: 10px 12px; }
  .facts { gap: 6px 14px; }
}
</style>
