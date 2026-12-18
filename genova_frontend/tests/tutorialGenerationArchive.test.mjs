import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'

const file = name => readFileSync(new URL('../src/tutorial/data/v2/' + name, import.meta.url))
const hash = data => createHash('sha256').update(data).digest('hex')
const sg = JSON.parse(file('surfgen.json'))
const tp = JSON.parse(file('tarpass.json'))

test('SurfGen B01 uses the archived site, settings and first batch only', () => {
  for (const name of ['receptor.pdb', 'reference.sdf']) {
    assert.equal(hash(file('protein/' + name)), sg.sha256[name])
  }
  assert.equal(sg.batch, 'B01')
  assert.deepEqual(sg.params, { engine: 'surfgen', num_molecules: 1000, beam_size: 500,
    max_steps: 50, seed: 2020, element_threshold: .3, bond_threshold: .4 })
  assert.equal(sg.output.stop_reason, 'max_steps')
  assert.equal(sg.output.result_count, 262)
  assert.equal(sg.rows.length, 262)
  assert.equal(hash(sg.rows.map(r => r.generatedSdf).join('')), sg.sha256['generated.sdf'])
  assert.equal(hash(['smiles', ...sg.rows.map(r => r.smiles), ''].join('\r\n')), sg.sha256['generated_molecules.csv'])
})

test('All TarPass inputs preserve B01 atom order, elements and coordinates', () => {
  // TarPass can canonicalize SMILES and re-encode aromatic bonds on export.
  function atoms(sdf) {
    const lines = sdf.split('\n')
    const count = Number(lines[3].slice(0, 3))
    assert.ok(count > 0)
    return lines.slice(4, 4 + count).map(row => row.slice(0, 34))
  }
  assert.equal(tp.original.length, sg.rows.length)
  sg.rows.forEach((row, i) => {
    assert.equal(tp.rows[i].source_index, i)
    assert.equal(tp.rows[i].molecule_id, row.id)
    assert.deepEqual(atoms(tp.original[i]), atoms(row.generatedSdf))
  })
})
