import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { comparisonSteps, summarize } from '../src/tutorial/deleteResults.ts'
import { editSteps } from '../src/tutorial/deleteEdit.ts'

const data = name => JSON.parse(readFileSync(new URL('../src/tutorial/data/' + name + '.json', import.meta.url), 'utf8'))
const edit = data('deleteEdit')
const parent = data('tarpass').rows.find(row => row.id === edit.parentId)
const site = edit.sites.find(row => row.id === edit.siteId)

function heavyAtoms(sdf) {
  const lines = sdf.split('\n')
  return lines.slice(4, 4 + Number(lines[3].slice(0, 3))).map(line => line.trim().split(/\s+/).slice(0, 4)).filter(a => a[3] !== 'H')
}

test('DELETE keeps the TarPass pose and the exact coordinates of every retained heavy atom', () => {
  assert.equal(edit.mode, 'r_group')
  assert.equal(createHash('sha256').update(parent.dockedSdf).digest('hex'), edit.poseSha256)
  const atoms = heavyAtoms(parent.dockedSdf)
  assert.equal(edit.sites.length, 5)
  for (const item of edit.sites) {
    assert.deepEqual([...item.removed, ...item.retained].sort((a, b) => a - b), atoms.map((_, i) => i))
    assert.ok(item.retained.includes(item.anchor))
    assert.match(item.svg, /^<svg\s/)
    assert.doesNotMatch(item.svg, /<script|<image|href=/i)
  }
  assert.deepEqual(site.removed, [3])
  assert.equal(site.anchor, 2)
  assert.equal(heavyAtoms(edit.coreSdf).length, 15)
  assert.deepEqual(heavyAtoms(edit.coreSdf), site.retained.map(i => atoms[i]))
})

test('edit checkpoints are stable across languages and lazy loading', () => {
  const zh = editSteps(zh => zh, edit)
  const en = editSteps((_, en) => en)
  assert.deepEqual(zh.map(s => s.id), en.map(s => s.id))
  assert.ok(zh.some(s => s.instruction.includes(edit.group)))
  assert.ok(zh.some(s => s.instruction.includes(String(edit.requested))))
})

const results = data('deleteResults')
test('the three recorded DELETE runs match the same edit and all returned structures', () => {
  assert.equal(results.parentId, edit.parentId)
  assert.equal(results.siteId, edit.siteId)
  assert.equal(results.parent.qed, parent.qed)
  assert.equal(results.parent.sa, parent.sa)
  assert.deepEqual(results.runs.map(r => r.seed), [2023, 10002023, 20002023])
  for (const [i, run] of results.runs.entries()) {
    assert.equal(run.reason, 'search_budget_exhausted')
    assert.equal(run.returned, 2)
    const poses = results.variants.map(v => v.poses[i])
    assert.equal(new Set(poses.map(p => p.id)).size, run.returned)
    for (const pose of poses) {
      assert.equal(pose.run, run.label)
      assert.equal(pose.dockedSdf.split('\n')[0], pose.id)
      assert.equal(heavyAtoms(pose.generatedSdf).length, 17)
      assert.equal(heavyAtoms(pose.dockedSdf).length, 17)
      assert.ok(pose.contacts.includes('Asn310'))
    }
  }
  assert.deepEqual(comparisonSteps(zh => zh).map(s => s.id), comparisonSteps((_, en) => en, results).map(s => s.id))
})

test('compare by structure across local ID changes, using only the docked score', () => {
  const [ethyl, amino] = results.variants
  assert.deepEqual(ethyl.poses.map(p => p.id), ['m00000001', 'm00000000', 'm00000001'])
  assert.deepEqual(ethyl.poses.map(p => p.docked), [-7.8391, -7.74374, -7.73935])
  assert.deepEqual(amino.poses.map(p => p.docked), [-7.30308, -7.93528, -7.10745])
  assert.equal(amino.pains, true)
  assert.equal(ethyl.pains, false)
  assert.equal(summarize(ethyl, parent.docked).mean.toFixed(3), '-7.774')
  assert.equal(summarize(amino, parent.docked).mean.toFixed(3), '-7.449')
  for (const variant of results.variants) {
    assert.equal(summarize(variant, parent.docked).lower, 1)
    assert.equal(summarize(variant, 0).lower, 3)
    assert.equal(summarize(variant, Math.min(...variant.poses.map(p => p.docked))).lower, 0)
  }
})
