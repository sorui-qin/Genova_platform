import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import test from 'node:test'

function load(name) {
  const content = readFileSync(new URL(`../src/tutorial/data/v2/${name}.json`, import.meta.url), 'utf8')
  if (name.startsWith('tarpass')) {
    assert.doesNotMatch(content, /interaction_details|input_fingerprint|protein_sha256|dataset_id|source_job_id|https?:|[a-z]:\\\\|\/home\/|\/data\/|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}/i)
  }
  return JSON.parse(content)
}

const first = load('tarpass')
const repeat = load('tarpassR1')
const options = load('tarpassOptions')
const edit = load('delete')
const sha256 = text => createHash('sha256').update(text).digest('hex')

test('TarPass reproduces both unfiltered evaluations and keeps the failed inputs', () => {
  assert.equal(options.residues.length, 276)
  assert.equal(options.metrics.length, 63)
  assert.equal(options.metric_info.pains_alert.type, 'boolean')
  assert.equal(options.metric_info.sa_score.direction, 'lower_is_better')
  assert.equal(options.metric_info.qed.direction, 'higher_is_better')
  for (const [run, total, succeeded] of [[first, 262, 259], [repeat, 2, 2]]) {
    assert.deepEqual(run.params.prefilters, [])
    assert.deepEqual(run.params.key_interactions, [])
    assert.equal(run.params.ph, 7.4)
    assert.deepEqual(run.params.box.size, [20, 20, 20])
    assert.deepEqual(run.params.box.center.map(n => +n.toFixed(4)), [26.637, 4.862, 0.8465])
    assert.equal(run.output.result_count, total)
    assert.equal(run.rows.length, total)
    assert.equal(run.output.prefilter_counts.passed, total)
    assert.equal(run.output.prefilter_counts.submitted_to_docking, succeeded)
    assert.equal(run.output.counts.succeeded, succeeded)
    assert.equal(run.output.counts.failed, total - succeeded)
    assert.equal(run.original.length, total)
    assert.equal(run.docked.length, succeeded)
    assert.deepEqual(run.rows.map(r => r.molecule_id), run.original.map(s => s.split('\n')[0]))
    const success = run.rows.filter(r => r.status === 'succeeded')
    assert.deepEqual(success.map(r => r.molecule_id), run.docked.map(s => s.split('\n')[0]))
    for (const [i, row] of success.entries()) {
      const score = run.docked[i].match(/<minimizedAffinity>[^\n]*\n([^\n]+)/)[1]
      assert.equal(row.metrics.docked.affinity, +score)
    }
    run.rows.forEach((row, i) => assert.equal(row.source_index, i))
  }
  const failed = first.rows.filter(r => r.status === 'failed')
  assert.deepEqual(failed.map(r => r.source_index), [132, 165, 219])
  assert(failed.every(row => row.errors.preparation && !row.metrics.docked))
  assert.equal(new Set([...first.rows, ...repeat.rows].map(r => r.result_id)).size, 264)
})

test('both pose files are byte-for-byte copies and B is the selected docked SDF', () => {
  assert.equal(sha256(first.original.join('')), 'a733041df84ed7663f10df937695d1dcd0e0c03ab880fb932fe4bd7084f43f7f')
  assert.equal(sha256(first.docked.join('')), 'a0386c75c74bd23c3a579126a8b8991d5c5c68e5bd9529d657429c2e85c54e6f')
  assert.equal(sha256(repeat.original.join('')), 'fd941a5812a7a87ad62be1eae37728105d7037783025f67a93b815c922a1988b')
  assert.equal(sha256(repeat.docked.join('')), 'eb57305b31068a389e4bc596f389b2d09b7093f95f15aa33ddae1ff9a5787a56')
  assert.equal(first.rows[25].smiles, edit.parent.smiles)
  assert.equal(first.docked[25], edit.parent.dockedSdf)
  assert.notEqual(first.original[25], edit.parent.dockedSdf)
})

test('strict QED then SA gives 259 → 241 → 219 and ranks B by unrounded metrics', () => {
  const succeeded = first.rows.filter(r => r.status === 'succeeded')
  const qed = succeeded.filter(r => r.metrics.qed > 0.4)
  const selected = qed.filter(r => r.metrics.sa_score < 5)
  assert.deepEqual([succeeded.length, qed.length, selected.length], [259, 241, 219])
  const b = selected.find(r => r.molecule_id === 'm00000025')
  assert.equal(selected.toSorted((a, b) => a.metrics.sa_score - b.metrics.sa_score)[5], b)
  assert.equal(selected.toSorted((a, b) => b.metrics.qed - a.metrics.qed)[10], b)
  assert.deepEqual([b.metrics.docked.affinity, b.metrics.qed, b.metrics.sa_score, b.metrics.pains_alert],
    [-7.8214, 0.8554551729199089, 1.783409344913549, false])
})

test('R1 joins DELETE by molecule and chemical structure, R2 reverses the order', () => {
  for (const [i, row] of repeat.rows.entries()) {
    assert.equal(row.molecule_id, edit.rows[i].id)
    assert.equal(row.smiles, edit.rows[i].smiles)
    const scores = [row.metrics.docked.affinity, ...['R2', 'R3'].map(key =>
      repeat.repeats[key].find(entry => entry.smiles === row.smiles).affinity)]
    assert.deepEqual(scores, i === 0 ? [-7.30308, -7.93528, -7.10745] : [-7.8391, -7.74374, -7.73935])
    assert.equal(row.metrics.pains_alert, i === 0)
    assert.equal(scores.filter(n => n < first.rows[25].metrics.docked.affinity).length, 1)
  }
})
