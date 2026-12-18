// Run after npm run build. Static build and local archive only. No requests are forwarded.
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { gunzipSync } from 'node:zlib'
import { defaultPrefilters } from '../src/utils/tarpassDefaults.ts'
import { screenArchive, selectRows } from '../src/tutorial/v2/tarpassResults.ts'

const { chromium } = createRequire(import.meta.url)('playwright')
const base = 'https://tutorial.invalid/genova/'
const out = process.env.V2_OUT || '.'
const read = name => readFileSync(new URL('../src/tutorial/data/v2/' + name, import.meta.url))
const json = name => JSON.parse(read(name + '.json'))
const env = json('protein/environment'), context = json('protein/context')
const runs = { 'demo-surfgen': json('surfgen'), 'demo-delete': json('delete'), 'demo-tarpass': json('tarpass') }
const archive = runs['demo-tarpass']
const prefilterRules = defaultPrefilters()
const screened = screenArchive(archive.rows, prefilterRules)
runs['demo-tarpass'] = { ...archive, rows: screened.rows, params: { ...archive.params, prefilters: prefilterRules },
  output: { ...archive.output, counts: screened.counts, prefilter_counts: screened.prefilter_counts, timings: undefined } }
const edit = runs['demo-delete']
const user = { id: 'normal-user', username: 'Offline test', is_active: true, is_guest: false, is_admin: false }
const token = 'offline-placeholder'
const pdb = '2VT4_protein.pdb', sdf = '2VT4_ligand.sdf', cif = 'prepared_complex.cif'
const file = (dataset_id, file_id, sha256) => ({ dataset_id, file_id, sha256 })
const source = { ...file('demo-protein', pdb, env.source_sha256[pdb]), model_id: '1' }
const ligand = file('demo-reference', sdf, env.source_sha256[sdf])
const datasets = [source, ligand].map(f => ({ id: f.dataset_id, name: f.file_id, created_at: '',
  kind: f === source ? 'protein_pdb' : 'agent_ligand', files: [{ id: f.file_id, original_filename: f.file_id, sha256: f.sha256 }] }))
const manifest = JSON.parse(gunzipSync(read('protein/source.json.gz')))
manifest.source = source
const site = {
  version: 4, id: 'demo-site', name: '2VT4', status: env.protein_context_status, prepared_receptor_id: 'demo-receptor',
  prepared_artifact_sha256: env.effective_receptor_sha256, input_parameters: context.input_parameters, site: env.site,
  artifacts: { effective_receptor: file('demo-site', cif, env.effective_receptor_sha256) },
  generation_reference: { structure: ligand, coordinate_frame_id: env.site.anchor.coordinate_frame_id },
  capabilities: { input_preparation: context.input_preparation, receptor_policy: env.preparation.receptor_policy,
    structure_validation: env.structure_validation, preparation_status: env.preparation_status },
  compatibility: { version: 1, job_id: 'demo-site', models: context.engine_support },
}
const b = { ...site, id: 'demo-b-site', name: '2VT4 DELETE m00000025',
  generation_reference: { ...site.generation_reference, structure: file('demo-b-ligand', 'demo-b-ligand', edit.sha256['B_docked.sdf']) },
  compatibility: { ...site.compatibility, models: { delete: { status: edit.output.context_compatibility }, tarpass: context.engine_support.tarpass } } }
function job(id) {
  const run = runs[id]
  const generation = id === 'demo-surfgen' || id === 'demo-delete'
  const first = id === 'demo-surfgen' || id === 'demo-tarpass'
  const job_type = generation ? first ? 'molecule_generation' : 'property_optimization' : 'molecule_postprocessing'
  const protein_context_id = first ? site.id : b.id
  const input = generation ? run.params : { ...run.params, protein_context_id, source_job_id: first ? 'demo-surfgen' : 'demo-delete' }
  const output = generation ? { ...run.output, engine: run.params.engine, generated_sdf: true, output_csv: true } : run.output
  const name = generation ? first ? 'SurfGen' : 'DELETE' : 'TarPass'
  return { id, job_type, owner_user_id: user.id, status: 'succeeded', created_at: run.started_at,
    started_at: run.started_at, finished_at: run.finished_at, updated_at: run.finished_at,
    params: { job_name: '2VT4 ' + name + (first ? ' B01' : ' R1'), protein_context_id, ligand_dataset_id: first ? undefined : 'demo-b-ligand',
      [generation ? job_type : 'postprocessing']: input },
    summary: { result_count: run.rows.length, generation_progress: generation ? run.output : undefined },
    tasks: [{ id: id + '-task', job_id: id, task_code: generation ? job_type : 'tarpass', status: 'succeeded', input_payload: input, output_payload: output }] }
}

const browser = await chromium.launch({ headless: true, args: ['--enable-unsafe-swiftshader'] })
const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'zh-CN', viewport: { width: 1440, height: 900 } })
const errors = [], blocked = [], api = [], comparisons = []
let normal, tutorial, draft
ctx.setDefaultTimeout(20000)
ctx.on('page', page => {
  page.on('pageerror', e => errors.push(e.message))
  page.on('websocket', () => { if (page.url().startsWith(base + 'tutorial')) blocked.push('tutorial WebSocket') })
})
async function intercept(route) {
  const req = route.request(), url = new URL(req.url()), method = req.method()
  const reject = () => { blocked.push(method + ' ' + url.pathname); return route.abort() }
  if (!url.href.startsWith(base)) return reject()
  const rel = url.pathname.slice('/genova/'.length)
  if (!rel.startsWith('api/v1/')) {
    if (method !== 'GET') return reject()
    const name = !rel || /^(examples|tutorial|protein-preparation|molgen|molopt|postprocessing)(\/results)?$/.test(rel) ? 'index.html' : rel
    if (!/^(index\.html$|assets\/|vendor\/|static\/|favicon|genova-|images\/|fonts\/)/.test(name)) return reject()
    const path = fileURLToPath(new URL('../dist/' + name, import.meta.url))
    if (!existsSync(path)) return reject()
    return route.fulfill({ path })
  }
  if (req.frame().page().url().startsWith(base + 'tutorial')) return reject()
  const key = rel.slice('api/v1/'.length), query = url.searchParams
  const answer = (json, headers = {}) => route.fulfill({ json, headers })
  api.push(method + ' ' + key)
  // Only read-only queries. Requests to create jobs, upload files or change business data fail the test.
  if (method === 'POST') {
    const body = req.postDataJSON()
    if (key === 'jobs/property-optimization/edit-candidates' && body.mode === edit.params.edit.mode && body.protein_context_id === b.id) return answer(edit.preview)
    const results = /^jobs\/(demo-tarpass)\/postprocessing\/(results|export-counts)$/.exec(key)
    if (!results) return reject()
    const sourceRun = runs[results[1]]
    const selected = selectRows(sourceRun.rows, body)
    if (results[2] === 'export-counts') {
      const count = files => selected.filter(row => files.some(sdf => sdf.startsWith(row.molecule_id + '\n'))).length
      return answer({ csv: selected.length, docked: count(sourceRun.docked), original: count(sourceRun.original) })
    }
    const rows = selected.slice(body.offset, body.offset + body.limit)
    return answer({ total: selected.length, rows })
  }
  if (method !== 'GET') return reject()
  if (key === 'auth/me') return answer(user)
  if (key === 'help') return answer(json('metrics'))
  if (key === 'telemetry/enabled' || key === 'platform/retention') return answer({ enabled: false })
  // The legacy examples have a different archive. Verify the entry points with that manifest offline.
  if (key === 'examples/2vt4') return route.fulfill({ status: 503, json: { detail: 'Offline fixture' } })
  if (key === 'datasets') return answer([])
  if (key === 'datasets/builtin') return answer(datasets)
  if (key === 'datasets/demo-protein/component-manifest') return answer(manifest)
  const dataset = datasets.find(item => key === 'datasets/' + item.id)
  if (dataset) return answer(dataset)
  if (key === 'datasets/demo-b-ligand') return answer({ id: 'demo-b-ligand', files: [{ id: 'demo-b-ligand', original_filename: 'B_docked.sdf' }] })
  if (key === 'datasets/demo-b-ligand/download') return route.fulfill({ body: edit.parent.dockedSdf })
  if (/^datasets\/(demo-protein|demo-reference|demo-site)\/download$/.test(key)) {
    const name = query.get('file_id')
    if ([pdb, sdf, cif].includes(name)) return route.fulfill({ body: read('protein/' + name) })
  }
  if (key === 'prepared-receptors') return answer([])
  if (key === 'protein-contexts') return answer([site, b].map(({ id, name, status }) => ({ id, name, status, ready: true })))
  if (key === 'protein-contexts/' + site.id) return answer(site)
  if (key === 'protein-contexts/' + b.id) return answer(b)
  if (key === 'jobs') return answer(Object.keys(runs).map(job).filter(j => (!query.get('job_type') || query.get('job_type') === j.job_type)
    && (!query.get('source_job_id') || query.get('source_job_id') === j.params.postprocessing?.source_job_id)))
  const [, id, operation] = /^jobs\/([^/]+)(?:\/(.+))?$/.exec(key) || []
  if (runs[id]) {
    if (!operation) return answer(job(id))
    if (operation === 'postprocessing/options') return answer(json('tarpassOptions'))
    if (operation === 'results/summary') return answer({})
    if (operation === 'results') {
      const start = Number(query.get('offset') || 0), rows = runs[id].rows
      return answer(rows.slice(start, start + Number(query.get('limit') || rows.length)).map(({ id, smiles, extra, source_index }) =>
        ({ id, smiles, extra: extra || { source_index } })), { 'x-total-count': String(rows.length) })
    }
  }
  return reject()
}
const openNormal = async path => {
  await normal.goto(base + path)
  await normal.locator('.workbench main').waitFor()
  assert.equal(await normal.locator('[data-tour-header], [data-tour]').count(), 0)
}
async function pair(id, path, ready) {
  // Exercise real refresh restoration, using only a synthetic checkpoint in this disposable context.
  await normal.evaluate(step => {
    const key = 'genova:tutorial:2vt4:v2'
    const saved = JSON.parse(localStorage.getItem(key))
    localStorage.setItem(key, JSON.stringify({ ...saved, step, paused: true }))
  }, id)
  await Promise.all([openNormal(path), tutorial.reload()])
  await tutorial.locator('[data-current-step="' + id + '"] [data-resume]').waitFor()
  assert.equal(await tutorial.locator('[data-tour-overlay]').count(), 0)
  assert.equal(new URL(tutorial.url()).pathname, '/genova/tutorial')
  for (const page of [normal, tutorial]) await page.locator(ready).first().waitFor({ state: 'attached', timeout: 35000 })
}
async function compare(id, selector) {
  const readControls = page => page.locator(selector).evaluateAll(nodes => nodes.map(node => ({
    element: node.tagName, type: node.type || '', label: node.getAttribute('aria-label') || '',
    value: node.matches('input[type="number"], select') ? node.value : undefined,
    text: node.matches('button, th, summary, h2, a') ? (node.querySelector(':scope > .molecule-viewer') ? node.querySelector(':scope > span').textContent : node.textContent).trim().replace(/\s+/g, ' ') : undefined,
    checked: node.checked, disabled: node.matches(':disabled'), readOnly: node.readOnly,
  })))
  const a = await readControls(normal), b = await readControls(tutorial)
  assert.ok(a.length, id)
  assert.deepEqual(b, a, id)
  const palette = page => page.evaluate(() => {
    const style = getComputedStyle(document.documentElement)
    return ['--action-primary', '--primary', '--surface', '--foreground', '--border'].map(key => style.getPropertyValue(key))
  })
  assert.deepEqual(await palette(tutorial), await palette(normal), id + ' palette')
  comparisons.push({ id, controls: a })
  console.log('MATCH', id, a.length)
}
const controls = 'fieldset.workbench-form :is(button,summary,input,select)'
const advanced = '.workbench-form input[type="number"], .workbench-form select, .workbench-form > button.w-full'
const prefilters = '.submit-panel :is(.filter-row select,.filter-row input,.filter-remove,button.w-full),.workbench-table-scroll th'
const columns = '.workbench-table-scroll th, .workbench-pagination button'
try {
  await ctx.routeWebSocket('**/*', () => {}) // no connectToServer
  await ctx.route('**/*', intercept)
  await ctx.addInitScript(({ user, token }) => {
    if (window !== window.top || location.origin !== 'https://tutorial.invalid' || location.pathname.endsWith('/tutorial')) return
    if (!localStorage.getItem('cs_user_info')) {
      localStorage.setItem('cs_user_info', JSON.stringify(user))
      localStorage.setItem('cs_bearer_token', token)
      localStorage.setItem('cs_signined', 'true')
      localStorage.setItem('language', 'zh-CN')
    }
  }, { user, token })
  normal = await ctx.newPage()
  await normal.goto(base)
  const entries = normal.locator('.home-entry-actions a')
  await entries.first().waitFor()
  assert.deepEqual(await entries.evaluateAll(links => links.map(a => a.pathname)), ['/genova/dashboard', '/genova/examples', '/genova/help'])
  assert.equal(await entries.first().evaluate(a => a.classList.contains('home-button-primary')), true)
  for (const lang of ['en-US', 'zh-CN']) {
    await normal.locator('.language-switch label[lang="' + lang + '"]').click()
    await normal.locator('html[lang="' + lang + '"]').waitFor()
    for (const width of [320, 390, 481, 960, 1024, 1440]) {
      await normal.setViewportSize({ width, height: 900 })
      const [primary, example, help] = await entries.evaluateAll(links => links.map(a => {
        const { x, y, right, bottom } = a.getBoundingClientRect()
        return { x, y, right, bottom, fits: a.scrollWidth <= a.clientWidth + 1 }
      }))
      assert.ok([primary, example, help].every(item => item.fits && item.x >= 0 && item.right <= width), lang + ' at ' + width)
      assert.equal(example.y, help.y)
      assert.ok(width <= 440 ? primary.bottom < example.y : primary.y === example.y, lang + ' at ' + width)
    }
  }
  await entries.nth(1).click()
  await normal.waitForURL(base + 'examples')
  const link = normal.locator('a[href*="tutorial?lang="]')
  await link.waitFor()
  assert.equal(await link.getAttribute('target'), '_blank')
  assert.ok((await link.getAttribute('rel')).split(/\s+/).includes('noopener'))
  await normal.locator('a[href$="/agent/replay"]').waitFor()
  await normal.getByRole('button', { name: /打开预填表单/ }).waitFor()
  await normal.locator('.language-switch label[lang="en-US"]').click()
  await normal.locator('a[href$="tutorial?lang=en-US"]').waitFor()
  await normal.locator('.language-switch label[lang="zh-CN"]').click()
  await normal.locator('a[href$="tutorial?lang=zh-CN"]').waitFor()

  // Keep an actual unsent draft open in another ordinary tab.
  draft = await ctx.newPage()
  await draft.goto(base + 'molgen')
  const count = draft.getByLabel('分子数量', { exact: true }), name = draft.locator('.workbench-form input[maxlength]').first()
  await count.fill('321')
  await name.fill('unsent draft')
  assert.ok(await draft.getByRole('button', { name: '提交任务' }).isDisabled())
  const checkpoint = () => normal.evaluate(() => [localStorage.getItem('cs_user_info'), localStorage.getItem('cs_bearer_token'),
    localStorage.getItem('language'), sessionStorage.getItem('genova:job-submission:normal-user:molopt')])
  await normal.evaluate(() => sessionStorage.setItem('genova:job-submission:normal-user:molopt', '{"key":"draft","payload":{}}'))
  const original = await checkpoint()
  const opened = ctx.waitForEvent('page')
  await link.click()
  tutorial = await opened
  await tutorial.locator('[data-tour-start]').click()
  await tutorial.locator('[data-tour-tip][data-anchor]').waitFor()
  assert.equal(normal.url(), base + 'examples')
  assert.deepEqual(await tutorial.evaluate(() => [window.opener === null, localStorage.getItem('cs_bearer_token'), sessionStorage.getItem('genova:job-submission:normal-user:molopt')]), [true, null, null])
  assert.equal(await tutorial.locator('.language-switch').count(), 0)
  assert.equal(await tutorial.locator('[data-tour-ring]').count(), 0)
  await tutorial.locator('[data-tour-header]').getByText('EN', { exact: true }).click()
  await tutorial.locator('html[lang="en-US"]').waitFor()
  assert.deepEqual(await checkpoint(), original)
  await tutorial.locator('[data-tour-header]').getByText('中文', { exact: true }).click()
  await tutorial.locator('[data-pause]').click()
  await tutorial.locator('[data-resume]').waitFor()
  assert.deepEqual(await checkpoint(), original)
  await normal.evaluate(() => sessionStorage.removeItem('genova:job-submission:normal-user:molopt'))

  await openNormal('protein-preparation')
  await normal.getByRole('button', { name: '数据资源' }).waitFor()
  await compare('protein-empty', controls)
  for (const page of [normal, tutorial]) {
    await page.getByRole('button', { name: '数据资源' }).click()
    await page.getByRole('tab', { name: '示例数据' }).click()
    await page.locator('[title="2VT4_protein.pdb"]').waitFor()
  }
  await compare('protein-modal', '[role="dialog"] [role="tab"],[title="2VT4_protein.pdb"] > button')
  await pair('protein-start', 'protein-preparation?protein_dataset_id=demo-protein&protein_file_id=' + pdb, 'fieldset.workbench-form button.w-full:enabled')
  assert.equal(await normal.getByLabel('质子化 pH').inputValue(), '7.4')
  assert.ok(await normal.locator('[name=protein-scope]').first().isChecked())
  await compare('protein-loaded', controls)

  await pair('sg-submit', 'molgen?protein_context_id=demo-site&engine=surfgen', 'details.context-summary')
  for (const page of [normal, tutorial]) {
    await page.locator('.generation-fields').locator('..').locator('summary').click()
    assert.equal(await page.locator('#generation-engine').inputValue(), 'surfgen')
    assert.equal(await page.getByLabel('分子数量', { exact: true }).inputValue(), '1000')
    const values = await page.locator('.generation-fields input').evaluateAll(rows => rows.map(r => [Number(r.value), r.readOnly]))
    assert.deepEqual(values, [[500,false],[50,false],[0.3,true],[0.4,true],[2020,false]])
  }
  await compare('surfgen', advanced)
  for (const [id, path] of [['sg-results', 'molgen/results?job_id=demo-surfgen'], ['tp-filters', 'postprocessing/results?job_id=demo-tarpass'],
    ['delete-results', 'molopt/results?job_id=demo-delete']]) {
    await pair(id, path, '.workbench-table-scroll tbody tr td')
    const rows = page => page.locator('.workbench-table-scroll tbody tr').count()
    assert.equal(await rows(normal), await rows(tutorial))
    assert.ok(await rows(normal) > 0)
    await compare(id, columns)
  }
  for (const [step, source] of [['tp-pre', 'demo-surfgen']]) {
    await pair(step, 'postprocessing?source_job_id=' + source, '.submit-panel .filter-row:nth-child(3)')
    for (const page of [normal, tutorial]) {
      await page.locator('.workbench-table-scroll th').first().waitFor()
      assert.deepEqual(await page.locator('.submit-panel .filter-metric').evaluateAll(els => els.map(e => e.value)), ['qed','sa_score','highly_fused'])
      assert.ok(await page.getByRole('button', { name: '开始评价' }).isEnabled())
    }
    await compare(step, prefilters)
  }
  const candidates = '[data-testid="delete-editor-workspace"] aside button'
  await pair('delete-site', 'molopt?protein_context_id=demo-b-site&ligand_dataset_id=demo-b-ligand&engine=delete', candidates + ':enabled')
  for (const page of [normal, tutorial]) {
    assert.equal(await page.locator('#delete-edit-mode').inputValue(), 'r_group')
    assert.equal(await page.locator(candidates).count(), 5)
    // MoleculeViewer draws only intersecting previews. Check every drawing before comparing the controls.
    for (const candidate of await page.locator(candidates).all()) {
      await candidate.scrollIntoViewIfNeeded()
      await candidate.locator('.molecule-viewer svg').waitFor()
    }
    await page.locator(candidates).first().scrollIntoViewIfNeeded()
    assert.equal(await page.locator('#delete-seed').inputValue(), '2023')
  }
  await compare('delete', advanced + ',#delete-edit-mode,' + candidates)
  assert.equal(await count.inputValue(), '321')
  assert.equal(await name.inputValue(), 'unsent draft')
  assert.equal(draft.url(), base + 'molgen')
  assert.deepEqual((await checkpoint()).slice(0, 3), original.slice(0, 3))
  assert.equal(await normal.locator('[data-tour-header]').count(), 0)
  // Recreate the sentinel removed before the paired views, then verify it survives closing this tab.
  await normal.evaluate(value => sessionStorage.setItem('genova:job-submission:normal-user:molopt', value), original[3])
  await Promise.all([tutorial.waitForEvent('close'), tutorial.locator('[data-tour-header]').getByRole('button', { name: '退出教程' }).click()])
  assert.deepEqual(await checkpoint(), original)
  assert.deepEqual(errors, [])
  assert.deepEqual(blocked, [])
  console.log('PASS normal routes, isolated draft, locale, independent tab and', comparisons.length, 'paired views')
} catch (error) {
  console.error('blocked', blocked, 'errors', errors, 'last API calls', api.slice(-12))
  for (const [page, label] of [[normal, 'normal'], [tutorial, 'tutorial']]) {
    if (!page || page.isClosed()) continue
    console.error(label, page.url(), (await page.locator('body').innerText({ timeout: 1200 }).catch(() => '')).slice(-600))
  }
  throw error
} finally {
  writeFileSync(out + '/normal-checks.json', JSON.stringify({ comparisons, api, errors, blocked }, null, 2))
  await browser.close()
}
