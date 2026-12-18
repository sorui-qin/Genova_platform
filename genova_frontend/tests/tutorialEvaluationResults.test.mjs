import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {
  exampleFilters, exportCsv, screenArchive, poseIndex, screeningSummary, selectedSdf, selectRows,
} from '../src/tutorial/v2/tarpassResults.ts'

import { defaultPrefilters } from '../src/utils/tarpassDefaults.ts'

const fixture = name => JSON.parse(readFileSync(new URL(`../src/tutorial/data/v2/${name}.json`, import.meta.url), 'utf8'))
const { rows, docked, original } = fixture('tarpass')

test('the result adapter applies strict filters to raw metrics, supports booleans and leaves rows intact', () => {
  assert.deepEqual(screeningSummary(rows, 'm00000025'), {
    total: 262, passed: 262, succeeded: 259, failed: 3, selectedCount: 26,
    saRank: 1, qed: '0.855', sa: '1.783',
  })
  const eligible = selectRows(rows, { filters: exampleFilters, sort_by: 'sa_score' })
  assert.equal(eligible.length, 26)
  assert.equal(eligible[0].molecule_id, 'm00000025')
  assert.equal(rows[25].molecule_id, 'm00000025')
  const threshold = (qed, sa_score) => ({ ...rows[0], metrics: { qed, sa_score } })
  assert.equal(selectRows([threshold(0.8, 2), threshold(0.7999, 5), threshold(null, 3)], { filters: exampleFilters }).length, 0)
  assert.equal(selectRows([threshold(0.8001, 6)], { filters: exampleFilters }).length, 1)
  const repeat = fixture('tarpassR1')
  const pains = selectRows(repeat.rows, { filters: [{ metric: 'pains_alert', op: 'eq', value: 1 }] })
  assert.equal(pains.length, 1)
  assert.equal(pains[0].smiles, 'NCc1cc(OCc2cccnc2)ccc1O')
})

test('failed records sort last in both directions and do not shift docked structure lookup', () => {
  for (const descending of [false, true]) {
    const all = selectRows(rows, { include_failed: true, sort_by: 'docked.affinity', descending })
    assert.equal(all.length, 262)
    assert.deepEqual(all.slice(-3).map(row => row.source_index), [132, 165, 219])
  }
  assert.equal(poseIndex(docked, 'm00000132'), -1)
  assert.equal(poseIndex(original, 'm00000132'), 132)
  assert.equal(poseIndex(docked, 'm00000220'), 217)
  assert.equal(poseIndex(original, 'm00000220'), 220)
  assert.equal(poseIndex(docked, 'm00000025'), 25)
  assert.equal(selectedSdf(rows, docked).length, 259)
  assert.equal(selectedSdf(rows, original).length, 262)
})

test('CSV and SDF export the applied selection across pages, preserving the sort and omitting internal keys', () => {
  const selected = selectRows(rows, { filters: exampleFilters, sort_by: 'sa_score' })
  const csv = exportCsv(selected, fixture('tarpassOptions').metrics)
  const lines = csv.trimEnd().split('\r\n')
  assert.equal(lines.length, 27)
  assert.match(lines[0], /^molecule_id,source_index,smiles,status,has_original_pose,/)
  assert.match(lines[1], /^m00000025,25,/)
  assert.doesNotMatch(csv, /tutorial-b01|result_id|interaction_details/)
  assert.deepEqual(selectedSdf(selected, docked).map(sdf => sdf.split('\n')[0]), selected.map(row => row.molecule_id))
})

test('all subsets of live prefilters give consistent counts, export scope and a reachable example', () => {
  const defaults = defaultPrefilters()
  assert.deepEqual(defaults.map(rule => rule.metric), ['qed', 'sa_score', 'highly_fused'])
  const inputs = JSON.stringify(rows)
  const totals = [[262, 259, 26], [244, 241, 26], [239, 236, 26], [222, 219, 26],
    [45, 44, 13], [43, 42, 13], [41, 40, 13], [40, 39, 13]]
  totals.forEach(([passed, succeeded, selected], mask) => {
    const rules = defaults.filter((_, i) => mask & (1 << i))
    const run = screenArchive(rows, rules)
    const summary = screeningSummary(run.rows, 'm00000025')
    assert.deepEqual(run.prefilter_counts, { evaluated: 262, passed, filtered: 262 - passed, submitted_to_docking: succeeded })
    assert.deepEqual(run.counts, { succeeded, failed: passed - succeeded, partial: 0, invalid: 0, prefiltered: 262 - passed })
    assert.equal(selectRows(run.rows, {}).length, succeeded)
    assert.equal(selectRows(run.rows, { include_failed: true }).length, passed)
    assert.equal(selectRows(run.rows, { include_prefiltered: true, include_failed: true }).length, 262)
    assert.equal(summary.selectedCount, selected)
    assert.equal(summary.saRank, 1)
    assert.equal(selectedSdf(run.rows, docked).length, succeeded)
    assert.equal(selectedSdf(run.rows, original).length, passed)
    for (const row of run.rows.filter(row => row.status === 'prefiltered')) {
      assert.equal(row.has_original_pose, false)
      assert.ok(row.prefilter_reasons.length)
      assert.equal(row.metrics.docked, undefined)
      assert.equal(row.metrics.original, undefined)
      assert.ok(Number.isFinite(row.metrics.qed))
      assert.equal(selectedSdf([row], docked).length, 0)
    }
  })
  assert.equal(JSON.stringify(rows), inputs)
})
