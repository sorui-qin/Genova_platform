import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'

export async function testDelete(page) {
  const archive = JSON.parse(await readFile(new URL('../src/tutorial/data/v2/delete.json', import.meta.url)))
  const target = id => page.locator('[data-tour="delete-' + id + '"]')
  const tip = page.locator('[data-tour-tip]')
  const step = async id => {
    await page.locator('[data-current-step="delete-' + id + '"]').waitFor({ state: 'attached', timeout: 30000 })
    await target(id).waitFor({ timeout: 30000 })
    await page.locator('[data-tour-tip][data-anchor]').waitFor()
  }
  const workspace = page.getByTestId('delete-editor-workspace')
  const iframe = workspace.locator('iframe')
  const indices = () => iframe.evaluate(frame =>
    [...frame.contentWindow.ketcher.editor.struct().atoms.values()].map(atom => atom.aam - 1).sort((a, b) => a - b))
  const options = workspace.locator('aside button')
  const expected = archive.preview.candidates.find(candidate => candidate.id === archive.params.edit.candidate_id)

  await step('site')
  assert.equal(await workspace.locator('select').inputValue(), 'r_group')
  assert.equal(await options.count(), 5)
  assert.match(await target('site').innerText(), /5/)
  assert.ok(await iframe.evaluate(frame => frame.contentWindow.localStorage === window.localStorage &&
    frame.contentWindow.sessionStorage === window.sessionStorage && !frame.contentWindow.localStorage.getItem('cs_bearer_token')))
  await workspace.locator('select').selectOption('custom')
  await tip.getByText(/本例只保存|Only R-group/).waitFor()
  await workspace.locator('select').selectOption('r_group')
  await options.nth(4).waitFor()
  // Both cuts leave 15 atoms. Only the archived methyl cut is allowed to advance.
  await options.nth(2).click()
  await tip.getByText(/本例只替换|Only the terminal methyl group changes/).waitFor()
  assert.deepEqual(await indices(), archive.preview.candidates[2].retained_atom_indices)
  await tip.getByText(/恢复第 5 个方案|Restore option 5/).click()
  await step('fragment')
  assert.deepEqual(await indices(), expected.retained_atom_indices)
  const originalSize = page.viewportSize()
  for (const viewport of [{ width: 1366, height: 768 }, { width: 1920, height: 1080 }, originalSize]) {
    await page.setViewportSize(viewport)
    await iframe.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
    await page.waitForFunction(() => {
      const editor = document.querySelector('[data-tour=delete-fragment]')?.contentWindow.ketcher.editor
      if (!editor || editor.zoom() < 0.45) return false
      const { viewBox, options } = editor.render
      const { min, max } = editor.struct().getCoordBoundingBox()
      const span = (max.x - min.x) * options.microModeScale / viewBox.width
      return span > 0.5 && span < 1 && Math.abs((max.x + min.x) * options.microModeScale / 2 - viewBox.minX - viewBox.width / 2) < 2
    })
    assert.deepEqual(await indices(), expected.retained_atom_indices)
  }
  await tip.getByRole('button', { name: /已核对片段|Fragment checked/ }).click()
  await step('count')
  const count = target('count').locator('input')
  assert.equal(await count.inputValue(), '1000')
  await target('count').getByRole('button', { name: '100', exact: true }).click()
  await step('submit')
  await page.reload()
  await step('submit')
  await target('fragment').waitFor({ state: 'attached', timeout: 30000 })
  assert.deepEqual(await indices(), expected.retained_atom_indices)
  assert.equal(await count.inputValue(), '100')
  await page.locator('details.workbench-fold > summary').filter({ hasText: /高级设置|Advanced settings/ }).click()
  const seed = page.locator('#delete-seed')
  assert.equal(await seed.inputValue(), '2023')
  await seed.fill('2024')
  await target('submit').click()
  await tip.getByRole('status').filter({ hasText: /2023/ }).waitFor()
  await tip.getByText(/恢复示例参数|Restore example settings/).click()
  assert.equal(await seed.inputValue(), '2023')
  await target('submit').click()
  await step('results')
  assert.equal(await page.locator('[data-tour-header]').getAttribute('data-task'), '20')
  assert.equal(await page.locator('[data-replay]').count(), 0)
  await page.reload()
  await step('results')
  const rows = page.locator('.workbench-table-area tbody tr')
  assert.equal(await rows.count(), 2)
  for (const [index, row] of archive.rows.entries()) {
    const current = rows.nth(index)
    assert.ok((await current.innerText()).includes(row.smiles))
    assert.match(await current.locator('td').nth(1).innerText(), /15.+2/)
    await current.locator('.molecule-viewer svg').waitFor()
    await current.getByRole('button', { name: /三维结构|3D structure/i }).click()
    const viewer = page.getByRole('dialog').filter({ hasText: row.smiles })
    await viewer.locator('[aria-busy=false] canvas:visible').first().waitFor()
    assert.equal(await viewer.getByRole('alert').count(), 0)
    await tip.waitFor({ state: 'hidden' })
    await page.keyboard.press('Escape')
    await viewer.waitFor({ state: 'hidden' })
    await step('results')
  }
  assert.match(await page.locator('.workbench-result-body').innerText(), /搜索次数预算已用尽|Search attempt budget exhausted/)
  const downloading = page.waitForEvent('download')
  await page.getByRole('button', { name: /下载 SDF|Download SDF/ }).click()
  const sdf = await readFile(await (await downloading).path())
  assert.equal(createHash('sha256').update(sdf).digest('hex'), archive.sha256['R1_generation.sdf'])
  await tip.getByRole('button', { name: /比较结构|Compare structures/ }).click()
}
