import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const bytes = file => readFileSync(new URL('../src/tutorial/data/v2/' + file, import.meta.url))
const archive = name => JSON.parse(bytes(name + '.json'))
const digest = value => createHash('sha256').update(value).digest('hex')
const { run, parent, params, output, preview, fragmentSdf, rows, sha256 } = archive('delete')

function heavyAtoms(molfile) {
  const lines = molfile.split('\n')
  return lines.slice(4, 4 + Number(lines[3].slice(0, 3)))
    .map(line => line.trim().split(/\s+/).slice(0, 4))
    .filter(atom => atom[3] !== 'H')
}

function mapIndices(molfile) {
  const atoms = molfile.split('M  V30 BEGIN ATOM\n')[1].split('\nM  V30 END ATOM')[0]
  return atoms.split('\n').map(line => Number(line.split(' ').at(-1)) - 1)
}

test('DELETE starts with the B01 docked pose, preserving its coordinates and receptor', () => {
  const first = archive('tarpass')
  const row = first.rows.find(row => row.molecule_id === parent.id)
  assert.equal(parent.batch, 'B01')
  assert.equal(parent.id, 'm00000025')
  assert.equal(parent.pose, 'docked')
  assert.equal(parent.smiles, row.smiles)
  assert.equal(parent.dockedSdf, first.docked[row.source_index])
  assert.equal(digest(parent.dockedSdf), '237ae8651b5fe3e835b193b259fe779741f54079929c12e4766fd89cc6958de2')
  assert.equal(digest(parent.dockedSdf), sha256['B_docked.sdf'])
  assert.equal(digest(parent.preparedSdf), sha256['B_prepared.sdf'])
  assert.equal(digest(bytes('protein/receptor.pdb')), sha256['receptor.pdb'])
  assert.deepEqual(heavyAtoms(parent.preparedSdf), heavyAtoms(parent.dockedSdf))
})

test('all five Ketcher candidates retain their atom maps, and only the recorded edit removes the methyl group', () => {
  assert.equal(digest(JSON.stringify(preview)), 'b7327df5795934dc846488107eca7dc754aa374fda4b412b3bf448617d261e49')
  const reference = heavyAtoms(parent.preparedSdf)
  assert.equal(preview.atom_count, 16)
  assert.deepEqual(mapIndices(preview.reference_molfile), reference.map((_, i) => i))
  assert.equal(new Set(preview.candidates.map(row => row.id)).size, 5)
  for (const candidate of preview.candidates) {
    assert.deepEqual(mapIndices(candidate.retained_molfile), candidate.retained_atom_indices)
    assert.ok(candidate.retained_atom_indices.includes(candidate.anchor_atom_indices[0]))
  }
  const chosen = preview.candidates.find(candidate => candidate.id === params.edit.candidate_id)
  assert.equal(chosen, preview.candidates[4])
  assert.deepEqual(chosen.anchor_atom_indices, [2])
  assert.deepEqual(chosen.retained_atom_indices, reference.map((_, i) => i).filter(i => i !== 3))
  assert.equal(digest(fragmentSdf), sha256['fragment.sdf'])
  assert.deepEqual(heavyAtoms(fragmentSdf), chosen.retained_atom_indices.map(index => reference[index]))
  assert.deepEqual(parent.edit_context.retained_atom_indices, chosen.retained_atom_indices)
  assert.deepEqual(parent.edit_context.changed_atom_indices, [3])
})

test('R1 matches the two raw outputs and the reevaluation by structure and source index', () => {
  assert.equal(run, 'R1')
  assert.deepEqual(params, {
    engine: 'delete', edit: { mode: 'r_group', candidate_id: 'd2276d5778ba0952dd97' },
    num_molecules: 100, seed: 2023, beam_size: 500, max_steps: 50, element_threshold: 0.3, bond_threshold: 0.4,
  })
  assert.equal(output.stop_reason, 'search_budget_exhausted')
  assert.equal(output.result_count, 2)
  assert.equal(rows.length, output.result_count)
  assert.equal(output.requested_count, params.num_molecules)
  assert.equal(output.shortfall, params.num_molecules - rows.length)
  assert.equal(digest(rows.map(row => row.generatedSdf).join('')), sha256['R1_generation.sdf'])
  assert.equal(digest(['smiles', ...rows.map(row => row.smiles), ''].join('\r\n')), sha256['R1_generation.csv'])
  const repeat = archive('tarpassR1')
  for (const [i, row] of rows.entries()) {
    const record = repeat.rows.find(item => item.source_index === i)
    assert.equal(row.id, record.molecule_id)
    assert.equal(row.source_index, i)
    assert.equal(row.smiles, record.smiles)
    const atoms = heavyAtoms(row.generatedSdf)
    assert.deepEqual(atoms, heavyAtoms(repeat.original[i]))
    const edit = row.extra.edit_preview
    assert.deepEqual(heavyAtoms(edit.molfile).map(atom => atom[3]), atoms.map(atom => atom[3]))
    assert.deepEqual(edit.retained_atom_indices.map(index => atoms[index]).sort(), heavyAtoms(fragmentSdf).sort())
    assert.deepEqual(edit.changed_atom_indices.map(index => atoms[index][3]), i === 0 ? ['C', 'N'] : ['C', 'C'])
  }
  assert.doesNotMatch(bytes('delete.json').toString(), /\/app\/data\/|\/home\/|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}|owner_user_id|10002023|20002023/)
})
