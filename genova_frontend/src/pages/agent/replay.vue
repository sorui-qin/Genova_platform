<script setup lang="ts">
import { computed, defineAsyncComponent, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import AppFrame from '@/components/Layout/appFrame.vue'
import PageHeader from '@/components/workbench/PageHeader.vue'
import MoleculeViewer from '@/components/common/MoleculeViewer.vue'
import record from './recordedSurfGen.json'

const Viewer = defineAsyncComponent(() => import('@/components/molecule/drugflow_molstar.vue'))
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const step = ref(0), selected = ref(0)
const show3d = ref(false), error = ref(false)
const viewer = ref()
const stages = computed(() => [
  [L('研究目标', 'Research goal'), L('用已准备的 2VT4 口袋展示从头设计。保留三维构象，跳过本轮对接。', 'Demonstrate de novo design in a prepared 2VT4 pocket. Keep the generated poses and skip docking for this run.')],
  [L('核对输入与模型', 'Inputs and method'), L('用户选择 SurfGen 生成三维候选，不要求锁定参考配体骨架。使用已有的 20 Å 立方盒。', 'The user chose SurfGen for 3D candidates without a fixed ligand scaffold. The existing site used a 20 Å cube.')],
  [L('暂存与撤销', 'Stage and discard'), L('第一版方案要求 6 个分子。用户暂存数量修改并试用表单，随后放弃修改。待审方案仍为 6 个。', 'The first proposal requested 6 molecules. The user staged a count change, edited it in the form and discarded it. The proposal still requested 6.')],
  [L('审批', 'Approval'), L('用户重新编辑数量并生成第二版方案，核对 10 个分子、跳过 TarPass 后批准生成。', 'The user revised the count, reviewed the second proposal for 10 molecules with TarPass off, then approved generation.')],
  [L('检查生成结果', 'Inspect outputs'), L('生成任务返回 10 条记录。用户检查了三维视图和小环中的双键。能读取的结构仍可能存在不合理的环张力或几何构型。', 'Generation returned 10 records. The user inspected the 3D view and double bonds in small rings. Readable structures may still have implausible geometry or ring strain.')],
])
async function displayPose() {
  error.value = false
  const index = selected.value
  try { await viewer.value.load_overlay(record.rows[index].sdf, 'sdf', 'candidate', 0x2563eb, false, true) }
  catch { if (selected.value === index) error.value = true }
}
</script>

<template>
  <AppFrame>
    <PageHeader :title="L('Agent 运行回放', 'Recorded workflow')">
      <RouterLink class="text-sm text-primary hover:underline" to="/agent">{{ $t('agent.title') }} →</RouterLink>
    </PageHeader>
    <main class="mx-auto max-w-5xl space-y-5 p-4 text-sm sm:p-7">
      <header class="space-y-2">
        <p class="font-medium text-primary">{{ L('只读回放 · 无需 API Key', 'Read-only replay · No API key needed') }}</p>
        <h2 class="text-xl font-semibold">2VT4 · SurfGen</h2>
        <p class="leading-relaxed text-muted-foreground">{{ L('根据真实会话和计算记录整理。切换步骤仅查看历史状态，不会发起对话、审批或计算。', 'Summarized from a recorded session and its actual outputs. Exploring these steps sends no messages, approves no jobs and starts no computation.') }}</p>
      </header>
      <nav class="flex flex-wrap gap-2" :aria-label="L('回放步骤', 'Replay steps')">
        <Button v-for="([label], i) in stages" :key="i" size="sm" :variant="step === i ? 'default' : 'outline'" :aria-current="step === i ? 'step' : undefined" @click="step = i">{{ i + 1 }} · {{ label }}</Button>
      </nav>
      <section class="space-y-4 rounded-xl border bg-card p-5">
        <div aria-live="polite">
          <h3 class="mb-2 text-base font-semibold">{{ stages[step][0] }}</h3>
          <p class="max-w-3xl leading-relaxed">{{ stages[step][1] }}</p>
        </div>
        <p v-if="step === 1" class="font-mono text-xs">{{ L('中心', 'Center') }} (Å) · {{ record.box.center.map(n => n.toFixed(4)).join(' / ') }}</p>
        <p v-if="step === 2" class="rounded-md bg-secondary p-3">SurfGen v1 · 6 → {{ L('暂存 8', '8 staged') }} → {{ L('撤销修改', 'Edits discarded') }} → 6</p>
        <div v-if="step >= 3" class="rounded-lg border p-3">
          <p class="mb-2 font-medium">{{ L('历史审批记录 · 已批准生成', 'Recorded decision · Generation approved') }}</p>
          <p>SurfGen v2 · {{ record.generation.num_molecules }} {{ L('个分子', 'molecules') }} · TarPass {{ L('已跳过', 'skipped') }}</p>
          <details class="mt-2 text-xs"><summary class="cursor-pointer text-primary">{{ L('实际参数', 'Recorded parameters') }}</summary><pre class="mt-2 overflow-auto">{{ JSON.stringify(record.generation, null, 2) }}</pre></details>
        </div>
        <div v-if="step === 4" class="space-y-3">
          <p>{{ L('生成耗时', 'Generation time') }} · {{ record.duration }} s · {{ L('未测定活性，未计算对接分数。', 'No activity measurements or docking scores.') }}</p>
          <div class="flex flex-wrap items-center gap-2">
            <label>{{ L('原始输出行', 'Output row') }}
              <select v-model="selected" class="ml-2 rounded border p-2" @change="error = false">
                <option v-for="(_, index) in record.rows" :key="index" :value="index">{{ index + 1 }} / {{ record.rows.length }}</option>
              </select>
            </label>
            <Button variant="outline" size="sm" @click="show3d = !show3d">{{ show3d ? '2D' : '3D' }}</Button>
            <code class="break-all">{{ record.rows[selected].smiles }}</code>
          </div>
          <div class="flex h-72 justify-center overflow-hidden rounded-lg border">
            <Viewer v-if="show3d" :key="selected" ref="viewer" class="min-w-0 flex-1" :if_sequence_panel="false" :init_show_tree="false" ligand_only @init-complete="displayPose" />
            <MoleculeViewer v-else :smiles="record.rows[selected].smiles" width="270px" height="250px" />
          </div>
          <p v-if="error" role="alert">{{ $t('platform.failedToLoadGeneratedSdf') }}</p>
          <RouterLink class="block text-primary underline" to="/examples?tutorial=1">{{ L('另一个 2VT4 案例 · 用 DELETE 和 TarPass 查看筛选与下一轮优化', 'Separate 2VT4 example · Explore filtering and a second round with DELETE and TarPass') }} →</RouterLink>
        </div>
        <div class="flex items-center justify-between gap-3">
          <Button variant="outline" :disabled="step === 0" @click="step--">{{ L('上一步', 'Back') }}</Button>
          <Button v-if="step < 4" @click="step++">{{ L('下一步', 'Next') }} →</Button>
          <Button v-else variant="outline" @click="step = 0">{{ L('重新播放', 'Replay') }}</Button>
        </div>
      </section>
    </main>
  </AppFrame>
</template>

<route lang="yaml">
meta:
  layout: blank
</route>
