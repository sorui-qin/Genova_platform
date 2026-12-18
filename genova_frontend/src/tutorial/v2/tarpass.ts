import { shallowRef } from 'vue'
import { guide, validPrefilters, ids, type Lesson, type LocalRequest } from './runtime'
import { screenArchive, exportCsv, poseIndex, screeningSummary, selectedSdf, selectRows, type Evaluation } from './tarpassResults'

export const filterTarget = shallowRef('tp-add')
export const candidateId = 'm00000025'
export const summary = shallowRef<ReturnType<typeof screeningSummary>>()

export const steps: Lesson[] = [
  {
    id: 'tp-pre', target: 'tp-submit', title: ['了解 TarPass 默认预筛', 'Review the default prefilters'],
    text: ['默认按 QED、合成可及性和稠环情况预筛，未通过的分子跳过对接。可按需删除规则。点击「开始评价」。', 'Default rules check QED, synthetic accessibility and fused rings before docking. Remove individual rules if needed, then start evaluation.'],
    detail: ['本例用全量评价的归档数据回放预筛。未通过的分子只显示分子性质。', 'This tutorial applies the rules to a fully evaluated archive. Only molecular properties are shown for excluded molecules.'],
  },
  {
    id: 'tp-filters', title: ['筛选评价结果', 'Filter the evaluation results'],
    get text(): [string, string] {
      const s = summary.value
      return s ? [
        s.total + ' 个输入中，' + s.passed + ' 个通过预筛，' + s.succeeded + ' 个评价成功。展开「筛选条件」，缩小候选范围。',
        s.passed + ' of ' + s.total + ' passed prefilters and ' + s.succeeded + ' were evaluated successfully. Expand filters to narrow the list.',
      ] : ['正在读取预计算结果。', 'Loading precomputed results.']
    },
    detail: ['结果筛选只改变显示和导出范围，不重新计算。默认隐藏未通过预筛和评价失败的记录。', 'Result filters only affect the view and exports. Excluded and failed records are hidden by default.'],
  },
  {
    id: 'tp-qed', get target() { return filterTarget.value },
    title: ['按类药性筛选', 'Filter by drug-likeness'],
    text: ['点击「添加筛选条件」，将 QED 阈值改为 0.8，保留大于号，点击「应用筛选」。', 'Add one filter. Set QED > 0.8 and apply the filter.'],
    detail: ['QED 越高，分子性质通常越接近已知药物。0.8 是本次示例的筛选阈值。', 'Higher QED suggests a closer match to typical drug properties. The cutoff is specific to this example.'],
  },
  {
    id: 'tp-sort', title: ['按合成可及性排序', 'Sort by synthetic accessibility'],
    get text(): [string, string] {
      const n = summary.value?.selectedCount ?? '…'
      return [n + ' 个分子符合条件。点击「合成可及性评分」表头的向上箭头。SA 越低，通常越容易合成。', n + ' molecules remain. Click the up arrow in the SA column. Lower SA suggests easier synthesis.']
    },
  },
  {
    id: 'tp-pick', title: ['查看候选分子 m00000025', 'Inspect m00000025'],
    get text(): [string, string] {
      const s = summary.value
      return s ? [
        '该分子的 SA 较低（' + s.sa + '），QED 较高（' + s.qed + '），适合进一步考察。点击该行「三维视图」。',
        'Its low SA (' + s.sa + ') and high QED (' + s.qed + ') make it worth exploring. Open its 3D view.',
      ] : ['正在读取候选信息。', 'Loading the candidate.']
    },
    detail: ['这两项指标描述合成难度和类药性，不能证明靶点活性。', 'These metrics describe synthetic accessibility and drug-likeness. They do not establish biological activity.'],
  },
  {
    id: 'tp-docked', title: ['检查对接姿态', 'Inspect the docked pose'],
    text: ['在「姿态」中选择「对接姿态」，查看 TarPass 预测的口袋内构象。', 'Select the docked pose to inspect the conformation predicted by TarPass in the pocket.'],
  },
  {
    id: 'tp-optimize', side: 'bottom', title: ['从候选分子继续优化', 'Optimize the candidate'],
    text: ['我们想保留主体结构，探索末端甲基的替换方式。点击「用此构象优化」，沿用当前对接姿态。', 'Keep the scaffold and explore alternatives to the terminal methyl group. Choose “Use for optimization” to keep this docked pose.'],
  },
  {
    id: 'tp-prepare', title: ['为什么选择 DELETE？', 'Why use DELETE?'],
    text: ['DELETE 可以固定保留片段，在口袋中重新生成局部结构。确认模型和对接姿态，点击「准备 DELETE 输入」。', 'DELETE keeps a chosen fragment and generates local replacements in the pocket. Check the docked pose and choose “Prepare DELETE inputs”.'],
  },
]
export const resultIds = new Set(steps.slice(1).map(step => step.id))

export const poseVersion = (jobId: string, pose: string) => `${jobId}:${pose}:v2`

function submit(body: any) {
  const input = body.params?.postprocessing
  if (input?.source_job_id !== ids.sg || (input.protein_context_id && input.protein_context_id !== ids.context)) {
    throw guide.reject('请恢复本章的源任务和对应位点。', 'Restore the source job and site for this chapter.')
  }
  if (!validPrefilters(input.prefilters))
    throw guide.reject('可逐条删除默认规则。其他预筛条件没有对应的示例。', 'Remove any default rules you wish. This example only supports those rules.')
  if (!Array.isArray(input.key_interactions) || input.key_interactions.length || input.reference_dataset_id)
    throw guide.reject('请移除必需相互作用并取消额外参考分子集。', 'Remove required interactions and deselect the extra reference dataset.')
  guide.prefilters.value = input.prefilters.map((rule: object) => ({ ...rule }))
  return guide.submit(ids.tp, body)
}

export async function handle({ path, method, params, body }: LocalRequest): Promise<unknown> {
  if (path === '/api/v1/jobs' && method === 'POST' && body?.job_type === 'molecule_postprocessing')
    return submit(body)
  const match = path.match(/^\/api\/v1\/jobs\/([^/]+)\/(.+)$/)
  if (!match) return
  const [, id, route] = match
  if (route === 'postprocessing/options' && method === 'GET' && id === ids.sg)
    return (await import('../data/v2/tarpassOptions.json')).default
  if (id !== ids.tp) return
  if (route === 'postprocessing/interactions-2d')
    throw guide.reject('本例未归档二维相互作用图，可查看已有的接触列表。', 'This example has no archived interaction diagram. The contact list is available.')
  if (method === 'GET' && route === 'structures/context') {
    return {
      protein: { dataset_id: ids.context, file_id: 'receptor.pdb', format: 'pdb' },
      reference: { dataset_id: ids.context, file_id: 'reference.sdf', format: 'sdf' },
    }
  }
  const run: Evaluation = (await import('../data/v2/tarpass.json')).default
  const { rows: evaluated } = screenArchive(run.rows, guide.prefilters.value)
  const visible = (moleculeId: string) => evaluated.some(r => r.molecule_id === moleculeId && r.status !== 'prefiltered')
  if (method === 'GET' && (route === 'structures' || /^structures\/\d+$/.test(route))) {
    const pose = params.pose
    if (pose !== 'original' && pose !== 'docked') return
    const records = pose === 'original' ? run.original : run.docked
    if (route === 'structures') {
      const index = visible(params.molecule_id) ? poseIndex(records, params.molecule_id) : -1
      return {
        total: index < 0 ? 0 : 1,
        records: index < 0 || Number(params.offset) > 0 ? [] : [{ source_index: index }],
        version: poseVersion(id, pose),
      }
    }
    const sdf = records[Number(route.split('/')[1])]
    return sdf && visible(sdf.split('\n', 1)[0]) ? sdf : undefined
  }
  if (method !== 'POST') return
  if (route === 'postprocessing/optimization-input') {
    const parent = (await import('../data/v2/delete.json')).default.parent
    const row = evaluated.find(r => r.status === 'succeeded' && r.molecule_id === parent.id && r.smiles === parent.smiles)
    if (guide.step.value !== 'tp-prepare' || !row || body.engine !== 'delete'
      || body.result_id !== row.result_id || body.molecule_id !== row.molecule_id
      || body.pose !== 'docked' || body.version !== poseVersion(id, 'docked')
      || run.docked[body.source_index] !== parent.dockedSdf) {
      throw guide.reject('请从 m00000025 的三维视图选择对接姿态，使用 DELETE。', 'Use DELETE with the docked pose from the 3D view of m00000025.')
    }
    return { engine: 'delete', protein_context_id: ids.b, ligand_dataset_id: ids.ligand }
  }
  if (!['postprocessing/results', 'postprocessing/export-counts', 'postprocessing/export'].includes(route)) return
  if (body.clustering)
    throw guide.reject('本例未归档聚类结果，请关闭聚类。', 'Clustering is not archived in this example. Turn it off to continue.')
  const selected = selectRows(evaluated, body)
  if (route === 'postprocessing/results') {
    const offset = Number(body.offset || 0)
    const rows = selected.slice(offset, offset + Number(body.limit || 25))
    summary.value = screeningSummary(evaluated, candidateId)
    return { rows, total: selected.length }
  }
  if (route === 'postprocessing/export-counts') {
    return {
      csv: selected.length, original: selectedSdf(selected, run.original).length,
      docked: selectedSdf(selected, run.docked).length,
    }
  }
  const csv = body.format === 'csv'
  const records = csv
    ? [exportCsv(selected, (await import('../data/v2/tarpassOptions.json')).default.metrics)]
    : selectedSdf(selected, body.pose === 'original' ? run.original : run.docked)
  const exported = csv ? selected.length : records.length
  return {
    data: new Blob(records, { type: csv ? 'text/csv' : 'chemical/x-mdl-sdfile' }),
    headers: { 'x-exported-count': String(exported), 'x-skipped-count': String(selected.length - exported) },
  }
}
