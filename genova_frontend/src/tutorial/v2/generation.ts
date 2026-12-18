import { screenArchive } from './tarpassResults'
import { guide, ids, type Lesson, type LocalRequest } from './runtime'

export const steps: Lesson[] = [
  { id: 'sg-submit', get target() { return guide.generationField.value || 'sg-submit' }, title: ['用 SurfGen 从头生成分子', 'Generate molecules with SurfGen'],
    text: ['SurfGen 根据结合口袋生成三维分子。「最多返回有效分子数」为 1000，实际数量可能更少。保持默认设置，点击「提交任务」。', 'SurfGen generates 3D molecules in the pocket. The limit is 1,000 valid molecules and the actual yield may be lower. Keep the defaults and submit the task.'] },
  {
    id: 'sg-dashboard',
    get target() { return guide.notificationsOpen.value ? 'sg-dashboard' : 'task-notifications' },
    get title(): [string, string] {
      return guide.runningId.value ? ['查看 SurfGen 进度', 'Track SurfGen'] : ['SurfGen 已完成', 'SurfGen completed']
    },
    get text(): [string, string] {
      if (!guide.notificationsOpen.value) return guide.runningId.value
        ? ['点击右上角的铃铛，在「任务通知」中查看运行进度。', 'Click the bell at the top right to track progress in Task notifications.']
        : ['点击右上角的铃铛，查看已完成的任务。', 'Open the bell at the top right to find the completed task.']
      return guide.runningId.value
        ? ['正在回放预计算任务。原任务耗时十余分钟。', 'Replaying a precomputed run that took just over ten minutes.']
        : ['点击「查看结果」，打开预计算的分子结构。', 'Select View results to inspect the precomputed structures.']
    },
  },
  { id: 'sg-results', title: ['检查生成结构', 'Inspect the generated structures'],
    text: ['本次生成了 262 个分子。浏览结构后，点击「分子评价」，将它们送入 TarPass。', 'Inspect the 262 generated molecules. Select Molecular evaluation to take them into TarPass.'] },
]

type Archive = { params: Record<string, any>; output: Record<string, any>; rows: any[]; started_at: string; finished_at: string }
async function load(id: string): Promise<Archive> {
  if (id === ids.sg) return (await import('../data/v2/surfgen.json')).default
  if (id === ids.del) return (await import('../data/v2/delete.json')).default
  const archive = (await import('../data/v2/tarpass.json')).default
  const prefilters = guide.prefilters.value
  const { rows, counts, prefilter_counts } = screenArchive(archive.rows, prefilters)
  return { ...archive, rows, params: { ...archive.params, prefilters },
    output: { ...archive.output, counts, prefilter_counts, timings: undefined } }
}

const jobIds: string[] = [ids.sg, ids.tp, ids.del]
const names = new Map<string, string>()
async function job(id: string) {
  const run = await load(id)
  const first = id === ids.sg || id === ids.tp
  const generation = id === ids.sg || id === ids.del
  const job_type = !generation ? 'molecule_postprocessing' : first ? 'molecule_generation' : 'property_optimization'
  const task_code = generation ? job_type : 'tarpass'
  const protein_context_id = first ? ids.context : ids.b
  const engine = first ? 'surfgen' : 'delete'
  const input = generation ? run.params : { ...run.params, source_job_id: ids.sg, protein_context_id }
  const output = generation ? { ...run.output, engine, generated_sdf: true, output_csv: true } : run.output
  const name = generation ? (first ? 'SurfGen' : 'DELETE') : 'TarPass'
  const params: Record<string, any> = { protein_context_id, structure_context: { name: '2VT4' }, ligand_dataset_id: first ? undefined : ids.ligand,
    job_name: names.get(id) || ('2VT4 ' + name + (first ? ' B01' : ' R1')),
    [generation ? job_type : 'postprocessing']: input }
  const running = guide.runningId.value === id
  const status = running ? 'running' : 'succeeded'
  const time = { started_at: run.started_at, finished_at: running ? null : run.finished_at, created_at: run.started_at, updated_at: running ? run.started_at : run.finished_at }
  return { id, owner_user_id: 'tutorial', job_type, params, status, priority: 0, ...time,
    summary: running ? {} : { result_count: run.rows.length, generation_progress: generation ? run.output : undefined },
    tasks: [{ id: id + '-task', job_id: id, task_code, status, input_payload: input, output_payload: running ? null : output, ...time }] }
}

guide.submit = async (id, body) => {
  const required = ['sg-submit', 'tp-pre', 'delete-submit'][jobIds.indexOf(id)]
  if (guide.step.value !== required || guide.paused.value) throw guide.reject('请先完成当前操作。', 'Complete the current action first.')
  if (body.params?.job_name) names.set(id, body.params.job_name)
  if (id === ids.sg) guide.runningId.value = id
  const result = await job(id)
  guide.advance(required)
  return result
}

export async function handle({ path, method, params, body }: LocalRequest): Promise<unknown> {
  if (method === 'POST' && path === '/api/v1/jobs' && body?.job_type === 'molecule_generation') {
    const { params: expected } = await load(ids.sg)
    if (body.protein_context_id !== ids.context) throw guide.reject('请恢复已准备的 2VT4 环境。', 'Restore the prepared 2VT4 site.')
    const actual = body.params.molecule_generation
    const labels: Record<string, [string, string]> = {
      beam_size: ['搜索宽度', 'Beam size'], max_steps: ['最大生长步数', 'Maximum growth steps'],
      seed: ['随机种子', 'Random seed'], num_molecules: ['最多返回有效分子数', 'Maximum valid molecules to return'], engine: ['模型', 'Model'],
    }
    for (const [key, value] of Object.entries(expected)) {
      const [zh, en] = labels[key] ?? ['采样参数', 'Sampling parameter']
      if (actual?.[key] === value) continue
      guide.generationField.value = key === 'num_molecules' ? 'sg-count' : 'sg-' + key
      throw guide.reject('请将' + zh + '恢复为 ' + value + '。', 'Set ' + en + ' back to ' + value + '.')
    }
    return guide.submit(ids.sg, body)
  }
  if (method !== 'GET') return
  if (path === '/api/v1/jobs') {
    if (params.offset) return []
    const chapter = guide.chapter.value
    const count = chapter === 'generate' ? (['sg-dashboard', 'sg-results'].includes(guide.step.value) ? 1 : 0)
      : chapter === 'evaluate' ? (guide.step.value === 'tp-pre' ? 1 : 2)
        : chapter === 'delete' ? (['delete-results', 'summary'].includes(guide.step.value) ? 3 : 2)
          : 0
    const jobs = await Promise.all(jobIds.slice(0, count).reverse().map(job))
    return jobs.filter(item => (!params.job_type || item.job_type === params.job_type)
      && (!params.source_job_id || item.params.postprocessing?.source_job_id === params.source_job_id))
  }
  const match = path.match(/^\/api\/v1\/jobs\/([^/]+)(.*)$/)
  if (!match || !jobIds.includes(match[1])) return
  const [, id, suffix] = match
  if (!suffix) return job(id)
  if (id !== ids.sg && id !== ids.del) return
  if (guide.runningId.value === id) return
  const { rows } = await load(id)
  if (suffix === '/results') {
    const start = Number(params.offset || 0)
    const data = rows.slice(start, start + Number(params.limit || rows.length)).map(({ id, smiles, source_index, extra }) =>
      ({ id, smiles, extra: extra || { source_index } }))
    return { data, headers: { 'x-total-count': String(rows.length) } }
  }
  if (suffix === '/results/summary') return {}
  if (suffix === '/artifact') {
    if (params.key === 'generated_sdf') return new Blob(rows.map(row => row.generatedSdf), { type: 'chemical/x-mdl-sdfile' })
    if (params.key === 'output_csv') return new Blob([['smiles', ...rows.map(row => row.smiles), ''].join('\r\n')], { type: 'text/csv' })
  }
  if (suffix === '/structures/context') return {
    protein: { dataset_id: ids.context, file_id: 'receptor.pdb', format: 'pdb' },
    reference: id === ids.sg ? { dataset_id: ids.context, file_id: 'reference.sdf', format: 'sdf' }
      : { dataset_id: ids.ligand, file_id: ids.ligand, format: 'sdf' },
  }
  if (suffix === '/structures') {
    const records = rows.filter(row => row.id === params.result_id).map(({ source_index }) => ({ source_index }))
    return { version: id, records, total: records.length }
  }
  if (/^\/structures\/\d+$/.test(suffix)) return rows[Number(suffix.split('/').pop())]?.generatedSdf
}
