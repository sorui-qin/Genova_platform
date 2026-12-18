import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { contactGroups, exampleRules, isExample, passesRules, sortScores, stages } from '../src/tutorial/tarpass.ts'

const archive = name => JSON.parse(readFileSync(new URL('../src/tutorial/data/' + name + '.json', import.meta.url), 'utf8')).rows
const primary = archive('surfgen')
const rows = archive('tarpass')

test('the TarPass archive preserves all inputs and failed preparations', () => {
  assert.equal(rows.length, 1000)
  assert.equal(new Set(rows.map(row => row.id)).size, 1000)
  assert.deepEqual(rows.map(row => row.id), primary.map(row => row.id))
  assert.equal(rows.filter(row => row.status === 'failed').length, 20)
  for (const row of rows) {
    if (row.status === 'failed') {
      assert.equal(row.docked, null)
      assert.equal(row.dockedSdf, null)
      assert(!row.passes)
    } else {
      assert(Number.isFinite(row.original) && Number.isFinite(row.docked))
      assert(row.dockedSdf.includes('M  END'))
    }
    assert.equal(!row.failedStages.length, row.passes)
    assert.equal(passesRules(row, exampleRules()), !row.failedStages.some(stage => ['structure', 'qed', 'sa'].includes(stage)))
  }
})

test('strict QED and raw SA thresholds reproduce the cumulative screen', () => {
  const sample = { failedStages: [], qed: 0.4, sa: 3 }
  assert(!passesRules(sample, exampleRules()))
  assert(!passesRules({ ...sample, qed: 0.7, sa: 5 }, exampleRules()))
  assert(!passesRules({ ...sample, qed: null }, exampleRules()))
  assert(passesRules(sample, [{ metric: 'qed', op: 'between', value: 0.4, upper: 0.7 }]))
  assert(isExample(exampleRules().reverse()))
  assert(!isExample([{ metric: 'sa_score', op: 'lte', value: 5 }, exampleRules()[0]]))
  let eligible = rows
  const counts = stages.map(stage => {
    eligible = eligible.filter(row => !row.failedStages.includes(stage))
    return eligible.length
  })
  assert.deepEqual(counts, [904, 708, 567, 536, 524, 252, 190, 180])
  assert.equal(new Set(eligible.map(row => row.cluster)).size, 125)
  assert(eligible.every(row => row.originalNoClashes && row.dockedNoClashes))
  for (const descending of [true, false]) assert.equal(sortScores(rows, 'docked', descending).at(-1).docked, null)
  const sorted = sortScores(eligible, 'docked')
  assert.equal(sorted[0].id, 'm00000495')
  assert.equal(sorted[121].id, 'm00000025')
})

test('five eligible clusters supply A–E and both poses of B predict a contact with Asn310', () => {
  const shortlist = primary.filter(row => row.letter).sort((a, b) => a.letter.localeCompare(b.letter))
  assert.deepEqual(shortlist.map(row => row.letter), [...'ABCDE'])
  const selected = shortlist.map(item => rows.find(row => row.id === item.id))
  assert(selected.every(row => row.passes && row.dockedSdf))
  assert.equal(new Set(selected.map(row => row.cluster)).size, 5)
  assert.equal(selected[1].id, 'm00000025')
  for (const pose of ['original', 'docked']) {
    const groups = contactGroups(selected[1][pose + 'Contacts'])
    assert(groups.get('acceptor').includes('Asn310'))
  }
  const groups = contactGroups(['pi:Phe201', 'hydrophobic:Phe201', 'pi:Phe201', 'hydrophobic:Val122'])
  assert.deepEqual([...groups], [['pi', ['Phe201']], ['hydrophobic', ['Val122']]])
})
