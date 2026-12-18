<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { tutorialDocument } from '@/tutorial/document'
import { useI18n } from 'vue-i18n'
import { Button } from '@/components/ui/button'
import request from '@/utils/request'
import { displayErrorMessage } from '@/utils/requestError'
import { resultPath, startExample, type ExampleRun, type ResultRun } from '@/api/examples'

type Pose = 'original' | 'docked'
type Choice = { pose: Pose; source_index: number; version: string }
const props = defineProps<{
  job: ResultRun
  example?: ExampleRun
  row: { result_id: string; molecule_id: string; smiles: string; has_original_pose?: boolean }
  originalAllowed: boolean
  viewed?: Choice
}>()
const emit = defineEmits<{ cancel: [] }>()
const { locale } = useI18n()
const L = (zh: string, en: string) => locale.value.startsWith('zh') ? zh : en
const router = useRouter()
const context = props.job.params.structure_context
const contextId = props.job.params.protein_context_id
const output = props.job.tasks[0]?.output_payload
const methods = ['delete', 'epso'] as const
const poses = ['original', 'docked'] as const
const choices = ref<Choice[]>([])
const engine = ref<typeof methods[number]>('delete')
const pose = ref<Pose>()
const index = ref<number>()
const loading = ref(true), preparing = ref(false), error = ref(''), warning = ref('')
const controller = new AbortController()
onBeforeUnmount(() => controller.abort())
const records = computed(() => choices.value.filter(c => c.pose === pose.value))
const chooseDelete = computed(() => tutorialDocument && engine.value !== 'delete')
const chooseDocked = computed(() => tutorialDocument && !chooseDelete.value && !loading.value && pose.value !== 'docked')
const selected = computed(() => records.value.find(c => c.source_index === index.value))
function selectPose(value: Pose) {
  pose.value = value
  index.value = records.value.length === 1 ? records.value[0].source_index : undefined
  error.value = ''
}
async function inspect(kind: Pose): Promise<Choice[]> {
  if (!output?.[kind + '_sdf'] || (kind === 'original' && !props.originalAllowed)) return []
  const items: Choice[] = []
  do {
    const { data } = await request.get(`${resultPath(props.job.id, props.example)}/structures`, {
      params: { molecule_id: props.row.molecule_id, pose: kind, offset: items.length, limit: 500 },
      signal: controller.signal,
    })
    if (!data.records.length) break
    if (!data.version || (items.length && data.version !== items[0].version)) throw new Error('Structure version changed')
    for (const record of data.records) items.push({ pose: kind, source_index: record.source_index, version: data.version })
    if (items.length >= data.total) break
  } while (!controller.signal.aborted)
  return items
}
async function load() {
  loading.value = true
  warning.value = ''
  pose.value = undefined
  index.value = undefined
  const manifests = await Promise.allSettled(poses.map(inspect))
  if (controller.signal.aborted) return
  choices.value = manifests.flatMap(r => r.status === 'fulfilled' ? r.value : [])
  const viewed = props.viewed
  if (viewed && choices.value.some(c => c.pose === viewed.pose && c.source_index === viewed.source_index && c.version === viewed.version)) {
    selectPose(viewed.pose)
    index.value = viewed.source_index
  } else if (viewed || manifests.some(r => r.status === 'rejected')) {
    warning.value = L('未能核实全部构象。请重试或明确选择可用构象。', 'Some poses could not be verified. Retry or choose an available pose.')
  } else if (choices.value.length && new Set(choices.value.map(c => c.pose)).size === 1) {
    selectPose(choices.value[0].pose)
  } else if (!choices.value.length) engine.value = 'epso'
  loading.value = false
}
onMounted(load)
const ready = computed(() => !loading.value && !preparing.value && (!!props.example || (!!contextId && !!props.row.result_id))
  && !!props.row.smiles && (engine.value === 'epso' || !!selected.value))
async function prepare() {
  if (!ready.value) return
  preparing.value = true
  error.value = ''
  try {
    if (props.example) {
      await startExample(router, props.example, { engine: engine.value, moleculeId: props.row.molecule_id,
        ...(engine.value === 'delete' ? selected.value : {}) })
      return
    }
    const { data } = await request.post(`${resultPath(props.job.id, props.example)}/postprocessing/optimization-input`, {
      result_id: props.row.result_id, molecule_id: props.row.molecule_id, engine: engine.value,
      ...(engine.value === 'delete' ? selected.value : {}),
    })
    if (controller.signal.aborted) return
    if (data.engine !== engine.value || !data.protein_context_id || (data.engine === 'epso' && !data.ligand_dataset_id))
      throw new Error(L('输入不完整，请重新选择。', 'Incomplete inputs. Select the molecule again.'))
    await router.push({ path: '/molopt', query: { engine: data.engine, protein_context_id: data.protein_context_id, ligand_dataset_id: data.ligand_dataset_id } })
  } catch (exc) {
    error.value = displayErrorMessage(exc)
  } finally { preparing.value = false }
}
</script>

<template>
  <section class="space-y-4 text-sm" :aria-busy="preparing">
    <div class="space-y-1">
      <h3 class="text-base font-semibold">{{ row.molecule_id }}</h3>
      <p class="break-words text-xs text-muted-foreground">TarPass {{ job.params.job_name || job.id.slice(0, 8) }}</p>
      <p class="break-words text-xs text-muted-foreground">{{ $t('platform.context') }} {{ context?.name || contextId?.slice(0, 8) || '—' }}</p>
      <details><summary class="cursor-pointer text-xs text-primary">SMILES</summary><p class="break-all py-2 font-mono text-xs">{{ row.smiles }}</p></details>
    </div>
    <p v-if="!example && (!contextId || !row.result_id)" role="alert">{{ L('缺少评估位点或结果编号，请重新评估。', 'Missing evaluation site or result ID. Run a new evaluation.') }}</p>
    <p v-if="loading" role="status">{{ $t('platform.loading') }}</p>
    <p v-if="warning" class="text-amber-800">{{ warning }} <button class="underline" :disabled="preparing" @click="load">{{ $t('platform.retry') }}</button></p>
    <fieldset :disabled="loading || preparing" class="space-y-2">
      <legend class="font-medium">{{ L('优化方法', 'Optimization method') }}</legend>
      <label v-for="method in methods" :key="method" :data-tour="chooseDelete && method === 'delete' ? 'tp-prepare' : undefined" class="flex cursor-pointer items-start gap-2 rounded-lg border p-3" :class="engine === method ? 'border-primary bg-primary/5' : ''">
        <input v-model="engine" type="radio" :value="method" class="mt-1" :disabled="method === 'delete' && !choices.length" @change="error = ''">
        <span><b>{{ method.toUpperCase() }}</b><span class="mt-1 block text-xs text-muted-foreground">{{ method === 'delete' ? L('保留位点，用所选三维构象建立新环境。下一页重新指定编辑区域。', 'Keep the site and create a Context from the selected 3D pose. Choose new edits on the next page.') : L('沿用评估位点，用完整 SMILES 作种子，不使用三维坐标。', 'Reuse the evaluation site and seed from the full SMILES without 3D coordinates.') }}</span></span>
      </label>
    </fieldset>
    <p v-if="!loading && !choices.length" role="status" class="text-xs text-amber-800">{{ L('没有可用的三维构象，无法使用 DELETE。不会自动对接。', 'DELETE needs a 3D pose. No docking will be started automatically.') }}</p>
    <fieldset v-if="engine === 'delete' && choices.length" :disabled="preparing" class="space-y-2">
      <legend class="font-medium">{{ L('选择三维构象', 'Choose a 3D pose') }}</legend>
      <label v-for="kind in poses" :key="kind" :data-tour="chooseDocked && kind === 'docked' ? 'tp-prepare' : undefined" class="flex items-center gap-2">
        <input type="radio" :checked="pose === kind" :disabled="!choices.some(c => c.pose === kind)" @change="selectPose(kind)">
        {{ $t('platform.' + kind) }} <span v-if="!choices.some(c => c.pose === kind)" class="text-xs text-muted-foreground">{{ L('不可用', 'Unavailable') }}</span>
      </label>
      <label v-if="records.length" class="block text-xs">{{ $t('platform.bindingConformer') }}
        <select v-model="index" class="ml-2 rounded border p-2" :disabled="records.length === 1" @change="error = ''">
          <option :value="undefined" disabled>{{ L('请选择', 'Select') }}</option>
          <option v-for="c in records" :key="c.source_index" :value="c.source_index">{{ c.source_index + 1 }}</option>
        </select>
      </label>
      <p v-if="pose === 'docked'" class="text-xs text-muted-foreground">{{ L('将使用对接文件中的实际结构。质子化状态或立体化学可能与原始 SMILES 不同。', 'The docked structure may differ from the input SMILES in protonation or stereochemistry.') }}</p>
    </fieldset>
    <p v-if="example" class="text-xs text-muted-foreground">{{ L('将候选保存到个人数据资源，随后在蛋白准备页确认示例位点。不会提交优化。', 'Save a private copy of the candidate and review the site in Protein Preparation. No optimization will be submitted.') }}</p>
    <p v-else class="text-xs text-muted-foreground">{{ L('仅准备输入。请在下一页确认参数后提交优化。', 'Prepare inputs only. Review and submit the optimization on the next page.') }}</p>
    <p v-if="error" role="alert" class="break-words text-destructive">{{ error }}</p>
    <div class="flex flex-wrap gap-2">
      <Button :data-tour="tutorialDocument && !chooseDelete && !chooseDocked ? 'tp-prepare' : undefined" :disabled="!ready || chooseDelete || chooseDocked" @click="prepare">{{ preparing ? $t('platform.loading') : L('准备 ' + engine.toUpperCase() + ' 输入', 'Prepare ' + engine.toUpperCase() + ' inputs') }}</Button>
      <Button variant="outline" :disabled="preparing" @click="emit('cancel')">{{ $t('common.cancel') }}</Button>
    </div>
  </section>
</template>
