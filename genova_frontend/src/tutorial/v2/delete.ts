import { withAppBase } from '@/utils/appBase'
import { guide, ids, type Lesson, type LocalRequest } from './runtime'

export const steps: Lesson[] = [
  {
    id: 'delete-site', title: ['选择局部改造策略', 'Choose an editing strategy'],
    text: ['R 基团、侧链、连接子和骨架策略可自动列出改造方案，也可在右侧画布自定义编辑。选择「R 基团生成」的第 5 个方案。', 'R-group, side-chain, linker and scaffold strategies suggest edits. You can also edit on the right. Choose option 5 under R-group generation.'],
    detail: ['绿色标出保留片段，红色标出待替换区域。也可指定位点生长或手动删除。本例只归档了 R 基团方案。', 'Green shows what stays and red what changes. You can also grow from a site or delete atoms manually. Only R-group options are archived here.'],
  },
  {
    id: 'delete-fragment', title: ['检查保留片段', 'Inspect the retained fragment'],
    text: ['在 Ketcher 中核对，末端甲基已移除，羟基和两个环仍在，共保留 15 个重原子。', 'Check the Ketcher canvas. The methyl group is gone. Both rings and the hydroxyl group remain, with 15 heavy atoms in total.'],
    detail: ['方案 3 移除羟基，方案 5 移除甲基。保留原子沿用母体的对接坐标。', 'Option 3 removes the hydroxyl group, while option 5 removes the methyl group. Retained atoms keep their docked coordinates.'],
    confirm: ['已核对片段', 'Fragment checked'],
  },
  {
    id: 'delete-count', side: 'left', title: ['设置生成数量', 'Set the generation limit'],
    text: ['将「最多返回有效分子数」设为 100。实际数量取决于保留片段和采样结果。', 'Set the maximum number of valid molecules to 100. Yield depends on the retained fragment and sampling.'],
  },
  {
    id: 'delete-submit', side: 'left', title: ['用 DELETE 替换末端甲基', 'Replace the terminal methyl group'],
    text: ['点击「提交任务」，直接查看 DELETE 的预计算结果。原任务耗时约十秒。', 'Submit the task to open the precomputed DELETE results. The original run took about ten seconds.'],
  },
  {
    id: 'delete-results', title: ['检查两种替换物', 'Inspect the two products'],
    text: ['点击任一行的「三维结构」，查看替换物在口袋中的生成构象。关闭后可与母体比较。', 'Open “3D structure” in either row to inspect the generated pose in the pocket. Close the viewer to compare with the parent.'],
    confirm: ['比较结构', 'Compare structures'],
  },
  { id: 'summary', title: ['结构对照', 'Compare structures'], text: ['', ''] },
]

const archive = async () => (await import('../data/v2/delete.json')).default

// A same-origin iframe has its own Window and would otherwise reopen the user's persistent storage.
async function ketcherDocument() {
  const entry = new URL(withAppBase('static/file/standalone/index.html'), location.origin)
  const response = await fetch(entry, { mode: 'same-origin', credentials: 'omit', redirect: 'error' })
  const html = response.ok ? await response.text() : ''
  if (!/<head>/i.test(html) || !html.includes('./static/js/')) {
    throw guide.reject('无法读取本地 Ketcher 编辑器，请重试。', 'Could not load the local Ketcher editor. Please retry.')
  }
  const base = new URL('.', entry).href
  // Ketcher 2.18's bundled Indigo needs JS evaluation. Limit that capability to its local iframe.
  const nonce = crypto.getRandomValues(new Uint32Array(4)).join('')
  const policy = "default-src 'none'; form-action 'none'; script-src " + base + " 'nonce-" + nonce + "' 'unsafe-eval'; " +
    "style-src " + base + " 'unsafe-inline'; img-src " + base + ' blob: data:; font-src ' + base +
    ' data:; manifest-src ' + base + '; worker-src ' + base + ' blob:'
  return html.replace(/<head>/i, '<head><base href="' + base + '">' +
    '<meta http-equiv="Content-Security-Policy" content="' + policy + '">' +
    '<script nonce="' + nonce + '">for (const key of ["localStorage", "sessionStorage"]) Object.defineProperty(window, key, {value: parent[key]});' +
    'window.addEventListener("storage", event => event.stopImmediatePropagation(), true)</script>')
}

export async function loadEditor() {
  const [{ preview, params }, srcdoc] = await Promise.all([archive(), ketcherDocument()])
  const candidate = preview.candidates.find(item => item.id === params.edit.candidate_id)!
  return { candidate, srcdoc, count: params.num_molecules }
}

export function checkCandidate(matched: boolean, dirty: boolean, mode: string) {
  if (guide.paused.value || guide.restoring.value) return
  if (matched) guide.advance('delete-site')
  else if (dirty) {
    guide.returnTo('delete-site')
    if (mode !== 'r_group') {
      guide.hint('本例只保存了「R 基团生成」的方案，请切回该策略并选择第 5 个方案。', 'Only R-group generation was recorded. Switch back to this strategy and select candidate 5.')
      return
    }
    guide.hint('本例只替换末端甲基。请用「R 基团生成」的第 5 个方案恢复保留片段。', 'Only the terminal methyl group changes in this case. Choose R-group candidate 5 to restore the fragment.')
  }
}

async function context() {
  const [{ getContext }, { sha256, output }] = await Promise.all([import('./protein'), archive()])
  const source = await getContext()
  const input = { dataset_id: ids.ligand, file_id: ids.ligand, sha256: sha256['B_docked.sdf'] }
  const prepared = { dataset_id: ids.ligand, file_id: 'B_prepared.sdf', sha256: sha256['B_prepared.sdf'] }
  const models = {
    delete: { status: output.context_compatibility, artifacts: {
      protein_pdb: source.compatibility.models.surfgen.artifacts.protein_pdb, reference_ligand: prepared,
    } },
    tarpass: source.compatibility.models.tarpass,
  }
  return {
    ...source, id: ids.b, name: '2VT4 DELETE m00000025',
    generation_reference: { structure: input, coordinate_frame_id: source.site.anchor.coordinate_frame_id },
    compatibility: { version: 1, job_id: ids.b, models },
    capabilities: { ...source.capabilities, engine_support: models },
  }
}

async function submit(body: any) {
  const { params } = await archive()
  const settings = body.params?.property_optimization
  if (settings?.engine !== params.engine || body.protein_context_id !== ids.b || body.ligand_dataset_id) {
    throw guide.reject('请使用已载入母体对接姿态的蛋白环境和 DELETE。', 'Use DELETE with the protein context containing the docked pose of the parent.')
  }
  if (settings.edit?.mode !== params.edit.mode || settings.edit.candidate_id !== params.edit.candidate_id ||
      settings.edit.edited_molfile || settings.edit.anchor_atom_index != null) {
    throw guide.reject('请重新选择第 5 个方案，只移除末端甲基。', 'Choose candidate 5 again to remove only the terminal methyl group.')
  }
  if (settings.num_molecules !== params.num_molecules) {
    throw guide.reject('请将返回上限设为 100。', 'Set the return limit to 100.')
  }
  for (const [key, zh, en] of [
    ['seed', '随机种子', 'seed'], ['beam_size', '搜索宽度', 'beam size'], ['max_steps', '最大步数', 'maximum steps'],
    ['element_threshold', '元素概率阈值', 'element threshold'], ['bond_threshold', '成键概率阈值', 'bond threshold'],
  ] as const) {
    if (settings[key] !== params[key]) {
      throw guide.reject('请在高级设置中将' + zh + '恢复为 ' + params[key] + '。', 'In Advanced settings, restore the ' + en + ' to ' + params[key] + '.')
    }
  }
  if (guide.step.value !== 'delete-submit') {
    throw guide.reject('请先核对保留片段和返回上限。', 'Review the fragment and return limit before submitting.')
  }
  return guide.submit(ids.del, body)
}

export async function handle({ path, method, params, body }: LocalRequest): Promise<unknown> {
  if (method === 'GET' && path === '/api/v1/protein-contexts/' + ids.b) return context()
  const dataset = '/api/v1/datasets/' + ids.ligand
  if (method === 'GET' && path === dataset) {
    const { sha256 } = await archive()
    return { id: ids.ligand, name: 'B_docked.sdf', kind: 'ligand_sdf', files: [
      { id: ids.ligand, original_filename: 'B_docked.sdf', file_role: 'ligand_input', sha256: sha256['B_docked.sdf'] },
    ] }
  }
  if (method === 'GET' && path === dataset + '/download') {
    const { parent } = await archive()
    if (params.file_id !== ids.ligand && params.file_id !== 'B_prepared.sdf') return
    return new Blob([params.file_id === ids.ligand ? parent.dockedSdf : parent.preparedSdf], { type: 'chemical/x-mdl-sdfile' })
  }
  if (method === 'POST' && path === '/api/v1/jobs/property-optimization/edit-candidates') {
    if (body?.protein_context_id !== ids.b || body.ligand_dataset_id) {
      throw guide.reject('请选择含母体对接姿态的 2VT4 环境。', 'Select the 2VT4 context containing the docked pose of the parent.')
    }
    const { preview, params: recorded } = await archive()
    if (body.mode === recorded.edit.mode) return preview
    return { ...preview, candidates: [] }
  }
  if (method === 'POST' && path === '/api/v1/jobs' && body?.job_type === 'property_optimization') return submit(body)
}
