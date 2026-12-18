import type { BindingSite, ComponentManifest, FileIdentity, PreparedSpec } from '@/types/proteinContext'
import { guide, ids, type Lesson, type LocalRequest } from './runtime'
import env from '../data/v2/protein/environment.json'
import context from '../data/v2/protein/context.json'

export const steps: Lesson[] = [
  {
    id: 'protein-open', title: ['选择示例蛋白', 'Choose the example protein'],
    text: ['点击「数据资源」，从示例库导入 2VT4 受体结构。', 'Open Data Resources to import the 2VT4 receptor from the example library.'],
  },
  {
    id: 'protein-builtin', target: 'protein-examples', title: ['打开示例库', 'Open the example library'],
    text: ['切到「示例数据」。', 'Select the examples tab.'],
  },
  {
    id: 'protein-source', title: ['载入 2VT4', 'Load 2VT4'],
    text: ['选择 2VT4_protein.pdb。', 'Select 2VT4_protein.pdb.'],
  },
  {
    id: 'protein-start', title: ['预览并准备蛋白', 'Preview and prepare the protein'],
    text: ['在左侧结构窗口拖动旋转 2VT4，滚轮缩放。保留默认设置，点击「开始准备」查看预计算结果。', 'Drag to rotate 2VT4 in the left viewer and scroll to zoom. Keep the defaults and start preparation to load the archived result.'],
  },
  {
    id: 'protein-prepared', title: ['查看准备好的结构', 'Inspect the prepared structure'],
    text: ['已载入 2VT4 的准备结果和报告。可展开「处理详情」下载报告。查看后点击「下一步：选择位点」。', 'The prepared structure and report are loaded. Processing details includes the report download. Click Next to select a site.'],
    detail: ['输入含 276 个残基。准备后共有 4471 个原子，修复和质子化步骤已完成。原结构未包含的残基只记录，不补建。', 'The input has 276 residues. The prepared structure has 4,471 atoms after repair and protonation. Missing residues were reported without rebuilding them.'],
  },
  {
    id: 'protein-reference', title: ['指定参考配体', 'Specify a reference ligand'],
    text: ['本例的蛋白文件不含配体。展开对接盒下方的「参考配体」。', 'The protein file contains no ligand. Expand Reference ligand below the docking box.'],
    detail: ['参考配体与受体已在同一坐标系中。用配体位置定位口袋，不需要手动对齐。', 'The reference ligand and receptor share a coordinate frame. The ligand locates the pocket without manual alignment.'],
  },
  {
    id: 'protein-choose', title: ['打开配体选择器', 'Open the ligand picker'],
    text: ['点击「从数据资源选择」。', 'Click Choose from data resources.'],
  },
  {
    id: 'protein-ligand-builtin', target: 'protein-examples', title: ['打开配体示例库', 'Find the example ligand'],
    text: ['切到「示例数据」。', 'Select the examples tab.'],
  },
  {
    id: 'protein-ligand', title: ['载入参考配体', 'Load the reference ligand'],
    text: ['选择 2VT4_ligand.sdf。系统会根据配体自动定位口袋。', 'Select 2VT4_ligand.sdf to locate the pocket automatically.'],
  },
  {
    id: 'protein-box', title: ['调整对接盒', 'Set the docking box'],
    text: ['在左侧确认配体位置，保留自动定位的中心，点击「重置为 20 Å」设置三条边长。', 'Check the ligand on the left and keep the detected center. Click Reset to 20 Å to set all three side lengths.'],
    detail: ['初始盒按配体范围自动调整。归档使用边长 20 Å 的立方体，中心约为 (26.637, 4.862, 0.8465) Å。', 'The initial box follows the ligand bounds. This case used a 20 Å cube centered near (26.637, 4.862, 0.8465) Å.'],
  },
  {
    id: 'protein-save', title: ['构建蛋白环境', 'Build a Protein Context'],
    text: ['核对盒子覆盖配体后点击「保存蛋白环境」。系统会自动检查保存的蛋白环境。', 'Check that the box covers the ligand. Click Save context. The system checks the saved context automatically.'],
  },
  {
    id: 'protein-surfgen', title: ['已构建蛋白环境（Protein Context）', 'Protein Context ready'],
    text: ['保存后系统自动检查输入。后续任务可复用准备好的受体、位点和参考配体。在「下一步」中选择 SurfGen。', 'Inputs are checked automatically on save. The prepared receptor, site and reference ligand can be reused across tasks. Choose SurfGen under Next step.'],
  },
]

const protein = '2VT4_protein.pdb'
const ligand = '2VT4_ligand.sdf'
const complex = 'prepared_complex.cif'
const report = 'preparation_report.json'
const site = env.site
const frame = site.anchor.coordinate_frame_id
const file = (dataset_id: string, file_id: string, sha256: string): FileIdentity => ({ dataset_id, file_id, sha256 })
const assets = import.meta.glob<string>('../data/v2/protein/*.{pdb,cif,sdf,ply,gz}', {
  query: '?url&no-inline', eager: true, import: 'default',
})
const cache = new Map<string, Promise<Blob>>()

async function load(name: string) {
  const url = assets['../data/v2/protein/' + name]
  if (!url) throw guide.reject('本例未归档该文件。', 'This file is not archived for this case.')
  const response = await fetch(url, { credentials: 'omit', redirect: 'error' })
  if (!response.ok) throw guide.reject('无法读取本地案例文件，请重试。', 'Could not load the local case file. Please retry.')
  const blob = await response.blob()
  if (!name.endsWith('.gz')) return blob
  // Some static hosts set Content-Encoding for .gz files, in which case fetch already decoded it.
  const header = new Uint8Array(await blob.slice(0, 2).arrayBuffer())
  const json = header[0] === 31 && header[1] === 139
    ? await new Response(blob.stream().pipeThrough(new DecompressionStream('gzip'))).blob() : blob
  return new Blob([json], { type: 'application/json' })
}

function archived(name: string) {
  if (!cache.has(name)) cache.set(name, load(name).catch(error => { cache.delete(name); throw error }))
  return cache.get(name)!
}

async function inventory(prepared = false): Promise<ComponentManifest> {
  const data = JSON.parse(await (await archived(prepared ? 'prepared.json.gz' : 'source.json.gz')).text())
  data.source.dataset_id = prepared ? ids.prepared : ids.protein
  data.source.file_id = prepared ? complex : protein
  return data
}

function dataset(id: string, name: string, sha256?: string) {
  return { id, name, kind: name.endsWith('.pdb') ? 'protein_pdb' : 'agent_ligand', created_at: '',
    files: [{ id: name, original_filename: name, sha256 }] }
}

function examples() {
  // Only the two files in the case have content. The other built-in names allow a recoverable wrong choice.
  return [dataset(ids.protein, protein, env.source_sha256[protein]), dataset(ids.reference, ligand, env.source_sha256[ligand]),
    dataset('demo-3cl', '3cl.pdb'), dataset('demo-8pxa', '8pxa.pdb'), dataset('demo-3cl-ligand', '3cl_ligand.sdf'),
    dataset('demo-fragment', '2VT4_frag.sdf')]
}

async function preparedReceptor() {
  const [source, receptor, processing] = await Promise.all([
    inventory(), inventory(true), archived(report + '.gz').then(blob => blob.text()).then(JSON.parse),
  ])
  const prepared = file(ids.prepared, complex, env.effective_receptor_sha256)
  return {
    ...processing.requested_spec, source: source.source, id: ids.prepared, name: '2VT4_protein', status: env.prepared_receptor_status,
    component_manifest: source, context_receptor_manifest: receptor, capabilities: processing.capabilities,
    execution: { job_id: ids.prep, status: env.preparation_job_status },
    artifacts: {
      prepared_complex: prepared, context_receptor: prepared,
      context_receptor_map: file(ids.prepared, 'context_receptor_map.json.gz', context.prepared_sha256.context_receptor_map),
      // Public, decoded copies have different hashes from the original private files.
      component_manifest: file(ids.prepared, 'prepared.json', 'e3d23f99e7d0f3e20df077c3bb0465a277ae4afff02a5b2b87c3656287c062ce'),
      report: file(ids.prepared, report, 'f8d9c8dd99b13f3c598d32de06532ae8e54b54fc07dea2ef54c058f6f205ccfc'),
    },
  }
}

export async function getContext(): Promise<any> {
  const hashes = env.surfgen_inputs_sha256
  const models = structuredClone(context.engine_support)
  const artifacts = {
    protein_pdb: file(ids.context, 'receptor.pdb', hashes.protein_pdb),
    reference_ligand: file(ids.context, 'reference.sdf', hashes.reference_ligand),
    surface_ply: file(ids.context, 'pocket.ply', hashes.surface_ply),
    'model_receptor_map.json': file(ids.context, 'residue-map.json.gz', hashes['model_receptor_map.json']),
  }
  return {
    version: 4, id: ids.context, name: '2VT4', status: env.protein_context_status, prepared_receptor_id: ids.prepared,
    prepared_artifact_sha256: context.prepared_sha256.prepared_complex, site: structuredClone(site),
    input_parameters: { ...context.input_parameters }, created_at: context.created_at, updated_at: context.updated_at,
    generation_reference: { structure: file(ids.reference, ligand, env.source_sha256[ligand]), coordinate_frame_id: frame },
    artifacts: { effective_receptor: file(ids.context, complex, env.effective_receptor_sha256),
      anchor_coordinates: file(ids.context, 'anchor_coordinates.json', context.anchor_sha256) },
    capabilities: { receptor_policy: env.preparation.receptor_policy, input_preparation: context.input_preparation,
      structure_validation: env.structure_validation, preparation_status: env.preparation_status, engine_support: models },
    compatibility: { version: 1, job_id: ids.context, models: { ...models, surfgen: { ...models.surfgen, artifacts } } },
  }
}

function checkPreparation(input: PreparedSpec) {
  if (input.source?.dataset_id !== ids.protein || input.source.file_id !== protein ||
      input.source.sha256 !== env.source_sha256[protein] || input.source.model_id !== '1') {
    throw guide.reject('请选择示例文件 2VT4_protein.pdb。', 'Select the example file 2VT4_protein.pdb.')
  }
  if (input.edits?.excluded_component_ids?.length || input.edits?.retained_component_ids?.length ||
      Object.keys(input.edits?.altloc_choices || {}).length) {
    throw guide.reject('本例保留全部蛋白链，请恢复「全部蛋白链」。', 'Use All protein chains for this case.')
  }
  const prep = input.preparation
  if (prep?.protonation_policy !== 'recompute' || prep.ph !== env.preparation.ph) {
    throw guide.reject('请在高级设置中启用质子化，pH 恢复为 7.4。', 'In Advanced settings, enable protonation and restore pH 7.4.')
  }
  if (Object.entries(env.preparation).some(([key, value]) => prep[key as keyof typeof prep] !== value)) {
    throw guide.reject('请打开原子修复和修饰标准化，关闭能量最小化。', 'Enable atom repair and standardization and turn off minimization.')
  }
}

const same = (a: number[], b: number[]) => a?.length === b.length && b.every((v, i) => Number.isFinite(a[i]) && Math.abs(v - a[i]) < 1e-5)
export function matchesAnchor(value: BindingSite | null) {
  const anchor = value?.anchor
  return anchor?.kind === 'coordinates' && anchor.coordinate_frame_id === frame &&
    anchor.coordinates.length === site.anchor.coordinates.length &&
    anchor.coordinates.every((point, i) => same(point, site.anchor.coordinates[i]))
}

export function matchesSize(value: BindingSite | null) {
  return Boolean(value && same(value.box.size, site.box.size))
}

export function matchesCenter(value: BindingSite | null) {
  return Boolean(value && same(value.box.center, site.box.center))
}

export function archivedCoordinates() {
  return site.anchor.coordinates.map(point => [...point])
}

// Derive the guide from the rendered form. A closed dialog or an edited upstream choice
// returns to its control without replacing the user's current form or camera.
export function syncLesson(state: {
  dataOpen: boolean; hasSource: boolean; hasPrepared: boolean; selectingSite: boolean
  details: boolean; referenceOpen: boolean; hasReference: boolean; site: BindingSite | null; saved: boolean
}) {
  const current = guide.step.value
  function show(id: string) {
    if (id === current) return
    if (steps[steps.findIndex(item => item.id === current) + 1]?.id === id) guide.advance(current)
    else guide.returnTo(id)
  }
  if (state.dataOpen) return show(current === 'protein-source' ? current : 'protein-builtin')
  if (!state.hasSource) return show('protein-open')
  if (!state.hasPrepared) return show('protein-start')
  if (!state.selectingSite) return show('protein-prepared')
  if (state.referenceOpen) return show(current === 'protein-ligand' ? current : 'protein-ligand-builtin')
  if (!state.hasReference || !matchesAnchor(state.site)) {
    show(state.details ? 'protein-choose' : 'protein-reference')
    if (state.hasReference) guide.hint('请在「参考配体」中点击「用此配体设置位点」。', 'Under Reference ligand, use this ligand to define the site.')
    return
  }
  if (!matchesCenter(state.site)) {
    show('protein-box')
    guide.hint('中心已改变。先点击「居中到所选区域」，再重置为 20 Å。', 'The center changed. Center on the selection first, then reset to 20 Å.')
    return
  }
  if (!matchesSize(state.site)) return show('protein-box')
  show(state.saved ? 'protein-surfgen' : 'protein-save')
}

function checkSite(body: any) {
  const input = body.input_parameters, ref = body.generation_reference
  if (body.prepared_receptor_id !== ids.prepared || body.prepared_artifact_sha256 !== env.effective_receptor_sha256 ||
      input?.ph !== env.ph || input.condition_seed !== context.input_parameters.condition_seed || body.site?.exclude_from_receptor?.length) {
    throw guide.reject('请恢复本例准备好的 2VT4 结构。', 'Restore the prepared 2VT4 structure for this case.')
  }
  if (ref?.structure?.dataset_id !== ids.reference || ref.structure.file_id !== ligand ||
      ref.structure.sha256 !== env.source_sha256[ligand] || ref.coordinate_frame_id !== frame || !matchesAnchor(body.site)) {
    throw guide.reject('请选择 2VT4_ligand.sdf，点击「用此配体设置位点」。', 'Select 2VT4_ligand.sdf and use this ligand to define the site.')
  }
  if (!matchesCenter(body.site)) {
    throw guide.reject('请重新按选中配体居中，再重置为 20 Å。', 'Recenter on the selected ligand, then reset to 20 Å.')
  }
  if (!matchesSize(body.site)) {
    throw guide.reject('归档中的三条边长均为 20 Å，请重置。', 'Reset the box to 20 Å on all three axes.')
  }
}

export async function handle({ path, method, params, body }: LocalRequest): Promise<unknown> {
  const base = '/api/v1/'
  if (!path.startsWith(base)) return
  const url = path.slice(base.length)
  if (method === 'GET') {
    if (url === 'datasets') return []
    if (url === 'datasets/builtin') return examples()
    if (url === 'prepared-receptors') return []
    if (url === 'prepared-receptors/' + ids.prepared) return preparedReceptor()
    if (url === 'protein-contexts/' + ids.context) return getContext()
    if (url === 'protein-contexts') {
      const item = await getContext()
      const list = [{ id: item.id, name: item.name, status: item.status, ready: true }]
      if (['delete', 'compare'].includes(guide.chapter.value)) {
        list.push({ id: ids.b, name: '2VT4 DELETE m00000025', status: 'ready', ready: true })
      }
      return Number(params.offset) ? [] : list.filter(row => row.name.toLowerCase().includes(String(params.search || '').toLowerCase()))
    }
    if (url === 'jobs/' + ids.prep) {
      return { id: ids.prep, job_type: 'protein_preparation', status: env.preparation_job_status,
        params: { prepared_receptor_id: ids.prepared }, tasks: [] }
    }
    const data = /^datasets\/([^/]+)(?:\/(component-manifest|download))?$/.exec(url)
    if (!data) return
    const [, id, action] = data
    const item = examples().find(row => row.id === id)
    if (item) {
      if (!item.files[0].sha256 || (params.file_id && params.file_id !== item.name)) {
        const expected = item.kind === 'protein_pdb' ? protein : ligand
        throw guide.reject('本例未使用 ' + item.name + '，请选择 ' + expected + '。', item.name + ' is outside this case. Select ' + expected + '.')
      }
      if (!action) return item
      if (action === 'download') return archived(item.name)
      if (id === ids.protein && params.sha256 === env.source_sha256[protein] && params.model_id === '1') return inventory()
    }
    const name = params.file_id
    if (action === 'download' && id === ids.prepared) {
      if (name === complex) return archived(complex)
      if (name === report || name === 'prepared.json') return archived(name + '.gz')
    }
    if (action === 'download' && id === ids.context && [complex, 'receptor.pdb', 'reference.sdf', 'pocket.ply'].includes(name)) {
      return archived(name)
    }
    return
  }
  if (method !== 'POST') return
  if (url === 'prepared-receptors') {
    checkPreparation(body)
    guide.hint('原蛋白准备约十秒，正在读取此前的结果。', 'The original preparation took about ten seconds. Loading the saved result.')
    return { id: ids.prepared, status: 'draft', name: body.name, source: body.source, preparation: body.preparation, edits: body.edits }
  }
  if (url === 'jobs' && body?.job_type === 'protein_preparation' && body.prepared_receptor_id === ids.prepared) {
    return { id: ids.prep, job_type: body.job_type, status: env.preparation_job_status, params: { prepared_receptor_id: ids.prepared } }
  }
  if (url === 'protein-contexts') {
    checkSite(body)
    guide.hint('正在读取已保存的检查结果。', 'Loading the saved compatibility checks.')
    return { ...await getContext(), name: body.name }
  }
}
