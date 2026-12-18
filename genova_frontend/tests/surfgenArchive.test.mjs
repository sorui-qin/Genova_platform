import assert from 'node:assert/strict'
import test from 'node:test'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { selectedId } from '../src/tutorial/surfgenArchive.ts'

const bytes = readFileSync(new URL('../src/tutorial/data/surfgen.json', import.meta.url))
const { receptorPdb, referenceSdf, rows } = JSON.parse(bytes)

test('the 2VT4 archive preserves the prepared receptor and all 1000 original poses', () => {
  assert.equal(createHash('sha256').update(bytes).digest('hex'), '9ee2b1853eb8859dc396977b9484c8668bdb4e0e090e8dc5752d7740e3f879b4')
  assert.equal(receptorPdb.match(/^ATOM /gm).length, 4471)
  assert.match(referenceSdf, /V2000/)
  assert.equal(rows.length, 1000)
  assert.deepEqual(['B01', 'B02', 'B03', 'B04'].map(batch => rows.filter(row => row.batch === batch).length), [262, 632, 103, 3])
  for (const [index, row] of rows.entries()) {
    assert.equal(row.id, 'm' + String(index).padStart(8, '0'))
    assert(row.smiles.length > 0)
    assert.match(row.originalSdf, /3D\n\n.*V2000/)
    assert.match(row.originalSdf, /\$\$\$\$\n$/)
  }
})

test('the evaluation handoff is B from the first SurfGen batch', () => {
  const candidates = rows.filter(row => row.letter === 'B')
  assert.equal(candidates.length, 1)
  assert.equal(candidates[0].id, selectedId)
  assert.equal(candidates[0].batch, 'B01')
  assert.equal(candidates[0].localId, 'm00000025')
  assert.equal(candidates[0].smiles, 'Cc1cc(OCc2cccnc2)ccc1O')
})
