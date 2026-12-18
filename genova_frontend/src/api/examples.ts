import type { Router } from 'vue-router'
import type { BackendJobOut, BackendJobTask } from './genovaBackend'
import { uploadBackendDataset } from './genovaBackend'
import request from '@/utils/request'
import { translate } from '@/i18n'

export const exampleRoot = '/api/v1/examples/2vt4'
export const exampleRuns = ['delete-1', 'delete-2', 'ecloudgen'] as const
export type ExampleRun = typeof exampleRuns[number]
export type ResultRun = Pick<BackendJobOut, 'id' | 'params' | 'status'> & {
  tasks: Pick<BackendJobTask, 'task_code' | 'output_payload' | 'error_message'>[]
}
type Input = { dataset_id: string; file_id: string; sha256: string }
export interface ExampleManifest {
  files: { pdb?: Input; sdf?: Input }
  version: string
  gpu: string
  preparation: { ph: number }
  preparation_seconds: number
  site: { box: { center: number[]; size: number[] } }
  runs: Record<ExampleRun, {
    generation: Record<string, any>
    generation_seconds: number
    evaluation_seconds: number
    result_count: number
    valid_unique_count?: number
    prefilters: unknown[]
  }>
  epso: { parameters: Record<string, any>; seconds: number; rows: Record<string, string>[] }
}

export const exampleManifest = async () => (await request.get<ExampleManifest>(exampleRoot)).data
export const resultPath = (id: string, example?: ExampleRun) =>
  example ? exampleRoot + '/' + example : '/api/v1/jobs/' + id

export function exampleResults(manifest: ExampleManifest, key: ExampleRun) {
  const run = manifest.runs[key]
  const name = '2VT4 · ' + key
  const source: ResultRun = {
    id: key, status: 'succeeded', params: {},
    tasks: [{ task_code: key === 'ecloudgen' ? 'molecule_generation' : 'property_optimization',
      output_payload: { engine: run.generation.engine, result_count: run.result_count,
        generation_stats: { valid_unique_count: run.valid_unique_count } } }],
  }
  const evaluation: ResultRun = {
    id: key, status: 'succeeded',
    params: { job_name: name, structure_context: { name: '2VT4' }, postprocessing: { prefilters: run.prefilters } },
    tasks: [{ task_code: 'tarpass', output_payload: { ...run, original_sdf: key !== 'ecloudgen', docked_sdf: true } }],
  }
  return { source, evaluation }
}

type Candidate = { engine: 'delete' | 'epso'; moleculeId: string; pose?: 'original' | 'docked'; source_index?: number }

export async function startExample(router: Router, key: ExampleRun, candidate?: Candidate) {
  const { files } = await exampleManifest()
  if (!files.pdb || !files.sdf) throw new Error(translate('platform.exampleChanged'))
  const engine = candidate?.engine || (key === 'ecloudgen' ? 'ecloudgen' : 'delete')
  let ligand: string | undefined
  if (candidate || key === 'delete-2') {
    const run = candidate ? key : 'delete-1'
    const choice = candidate || { engine: 'delete', moleculeId: 'm00000000', pose: 'original', source_index: 0 }
    const path = resultPath('', run) + '/seed'
    const { data } = await request.get(path, { responseType: 'blob', params: {
      molecule_id: choice.moleculeId, pose: engine === 'epso' ? 'smiles' : choice.pose,
      index: engine === 'epso' ? undefined : choice.source_index,
    } })
    const file = new File([data], ['2VT4', run, choice.moleculeId, choice.pose || 'seed'].join('_') + '.sdf')
    const result = await uploadBackendDataset({ name: file.name, file, kind: 'agent_ligand', fileRole: 'ligand_input', inputPolicy: 'generation_auto_v1' })
    ligand = result.data.id
  }
  await router.push({ path: '/protein-preparation', query: {
    protein_dataset_id: files.pdb.dataset_id, protein_file_id: files.pdb.file_id,
    example: key, example_ligand: ligand, candidate: candidate?.moleculeId,
    next: engine === 'ecloudgen' ? '/molgen' : '/molopt', module: engine,
  } })
}
