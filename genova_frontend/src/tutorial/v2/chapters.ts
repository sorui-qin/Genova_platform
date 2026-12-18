import { ids, type Lesson, type LocalRequest, type Pair } from './runtime'

import * as optimization from './delete'
import * as evaluation from './tarpass'
import * as generation from './generation'
import * as protein from './protein'

export type Chapter = { id: string; name: Pair; carry?: Pair; steps: Lesson[] }
export const chapters: Chapter[] = [
  { id: 'protein', name: ['蛋白准备', 'Protein preparation'], steps: protein.steps },
  { id: 'generate', name: ['从头生成', 'Generation'], carry: ['已带入准备好的 2VT4 结构和 20 Å 位点。', 'The prepared 2VT4 structure and 20 Å site have been loaded.'],
    steps: generation.steps },
  { id: 'evaluate', name: ['评价与筛选', 'Evaluation'], carry: ['已带入 SurfGen 首批 262 个分子。', 'The first 262 SurfGen molecules have been loaded.'],
    steps: evaluation.steps },
  { id: 'delete', name: ['局部优化', 'Optimization'], carry: ['已载入 m00000025 的对接姿态。', 'The docked pose of m00000025 has been loaded.'],
    steps: optimization.steps },
]
export const handlers: Array<(req: LocalRequest) => Promise<unknown>> = [protein.handle, generation.handle, evaluation.handle, optimization.handle]
export function destination(id: string) {
  if (id.startsWith('protein-')) return '/protein-preparation'
  if (id === 'sg-dashboard') return '/dashboard?job_id=' + ids.sg
  if (id.startsWith('sg-results')) return '/molgen/results?job_id=' + ids.sg
  if (id.startsWith('sg-')) return '/molgen?protein_context_id=' + ids.context + '&engine=surfgen'
  if (id === 'delete-results' || id === 'summary') return '/molopt/results?job_id=' + ids.del
  if (id.startsWith('delete-')) return '/molopt?protein_context_id=' + ids.b + '&ligand_dataset_id=' + ids.ligand + '&engine=delete'
  if (evaluation.resultIds.has(id)) return '/postprocessing/results?job_id=' + ids.tp
  return '/postprocessing?source_job_id=' + ids.sg
}
