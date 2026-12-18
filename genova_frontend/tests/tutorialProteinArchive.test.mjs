import assert from 'node:assert/strict'
import test from 'node:test'
import { createHash } from 'node:crypto'
import { readFileSync, readdirSync } from 'node:fs'
import { gunzipSync } from 'node:zlib'

const dir = new URL('../src/tutorial/data/v2/protein/', import.meta.url)
const read = name => readFileSync(new URL(name, dir))
const text = name => (name.endsWith('.gz') ? gunzipSync(read(name)) : read(name)).toString()
const json = name => JSON.parse(text(name))
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const env = json('environment.json')
const context = json('context.json')
const source = json('source.json.gz')
const prepared = json('prepared.json.gz')
const report = json('preparation_report.json.gz')

test('public 2VT4 files match the source archive, with no personal ids or internal paths', () => {
  for (const name of readdirSync(dir)) {
    assert.doesNotMatch(text(name), /\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b|(?:dataset|file|job|user|guest|session|owner)_id|\/(?:home|opt|srv|tmp|app|mnt|data)\/|[a-z]:\\|bearer\s|https?:\/\//i, name)
  }
  assert.equal(sha(read('environment.json')), '281d831cd4a587c0bc2bb858ea01c0d7b598380e627200e19e0e3e82441fa0a5')
  for (const [file, expected] of Object.entries(env.source_sha256)) assert.equal(sha(read(file)), expected)
  for (const [key, expected] of Object.entries(env.archived_artifact_sha256)) assert.equal(context.prepared_sha256[key], expected)
  assert.equal(sha(read('prepared_complex.cif')), env.effective_receptor_sha256)
  assert.equal(sha(read('context_receptor_map.json.gz')), context.prepared_sha256.context_receptor_map)
  // This public copy has different bytes from the private compressed report.
  assert.equal(sha(text('preparation_report.json.gz')), 'f8d9c8dd99b13f3c598d32de06532ae8e54b54fc07dea2ef54c058f6f205ccfc')
  for (const [name, key] of Object.entries({
    'receptor.pdb': 'protein_pdb', 'reference.sdf': 'reference_ligand',
    'pocket.ply': 'surface_ply', 'residue-map.json.gz': 'model_receptor_map.json',
  })) assert.equal(sha(read(name)), env.surfgen_inputs_sha256[key])
})

const xyz = row => [30, 38, 46].map(i => Number(row.slice(i, i + 8)))
test('whole unnamed chain, standard preparation and processing report agree', () => {
  assert.deepEqual(source.source, report.requested_spec.source)
  assert.equal(source.source.sha256, env.source_sha256['2VT4_protein.pdb'])
  assert.equal(source.components.length, 1)
  const [{ atoms, selection_kind }] = source.components
  assert.equal(selection_kind, 'chain_records')
  assert.equal(atoms.length, 2646)
  assert.equal(new Set(atoms.map(a => a.residue_id)).size, 276)
  const pdb = text('2VT4_protein.pdb').split('\n')
  assert(!pdb.some(row => row.startsWith('HETATM')))
  for (const atom of atoms) {
    const row = pdb[atom.source_record - 1]
    assert.equal(row[21], ' ')
    assert.equal(atom.author_chain_id, '')
    assert.deepEqual(xyz(row), atom.coordinates)
  }
  assert.deepEqual(report.requested_spec.preparation, env.preparation)
  assert.equal(env.preparation.ph, 7.4)
  assert.equal(report.requested_spec.edits.excluded_component_ids.length, 0)
  assert.equal(report.status, 'succeeded')
  assert.deepEqual(report.capabilities.operations, env.operations)
  assert.equal(env.operations.repair.status, 'completed')
  assert.equal(env.operations.protonation.status, 'completed')
  assert.equal(env.operations.minimization.status, 'not_requested')
  assert.equal(env.operations.standardization.status, 'not_applicable')
  assert.equal(report.capabilities.structure_validation, 'passed')
})

test('CIF, apo receptor and SurfGen receptor preserve the same 4471 atoms and coordinates', () => {
  const atoms = prepared.components.flatMap(c => c.atoms)
  assert.equal(atoms.length, 4471)
  assert.equal(new Set(atoms.map(a => a.residue_id)).size, 276)
  assert.equal(atoms.filter(a => a.element === 'H').length, 2274)
  assert.equal(atoms.length, report.prepared_atom_count)
  assert.equal(prepared.coordinate_frame_id, source.coordinate_frame_id)
  assert.equal(prepared.source.sha256, report.capabilities.artifact_sha256)
  assert.equal(prepared.source.sha256, env.effective_receptor_sha256)
  const rows = text('prepared_complex.cif').split('\n').filter(row => row.startsWith('ATOM '))
  const pdb = text('receptor.pdb').split('\n').filter(row => row.startsWith('ATOM '))
  const map = json('residue-map.json.gz').atoms
  const apo = json('context_receptor_map.json.gz').entries
  for (const list of [rows, pdb, map, apo]) assert.equal(list.length, atoms.length)
  for (const [i, atom] of atoms.entries()) {
    const row = rows[i].trim().split(/\s+/)
    assert.equal(atom.atom_name, row[3])
    assert.deepEqual(atom.coordinates, row.slice(10, 13).map(Number))
    assert.equal(apo[i].source_atom_id, atom.atom_id)
    assert.equal(apo[i].output_atom_id, atom.atom_id)
    assert.equal(map[i].source_atom_id, atom.atom_id)
    assert.equal(pdb[i].slice(12, 16).trim(), atom.atom_name)
    assert.deepEqual(xyz(pdb[i]), atom.coordinates)
  }
})

function heavyAtoms(file) {
  const rows = text(file).split('\n')
  return rows.slice(4, 4 + Number(rows[3].slice(0, 3))).map(row => row.trim().split(/\s+/))
    .filter(row => row[3] !== 'H').map(row => row.slice(0, 3).map(Number))
}
test('the external ligand anchors, final box and model statuses match the saved site', () => {
  const ligand = heavyAtoms('2VT4_ligand.sdf')
  assert.equal(ligand.length, 21)
  assert.deepEqual(ligand, heavyAtoms('reference.sdf'))
  const { anchor, box } = env.site
  assert.equal(anchor.coordinate_frame_id, source.coordinate_frame_id)
  assert.deepEqual(ligand.map(p => p.map(Math.fround)), anchor.coordinates)
  assert.deepEqual(box.size, [20, 20, 20])
  for (const [i, center] of box.center.entries()) {
    const values = anchor.coordinates.map(p => p[i])
    assert.equal(center, (Math.min(...values) + Math.max(...values)) / 2)
    assert.notEqual(Math.max(...values) - Math.min(...values) + 8, 20)
  }
  assert.deepEqual(context.input_parameters, { version: 1, ph: 7.4, condition_seed: 42 })
  for (const [engine, data] of Object.entries(context.engine_support)) assert.equal(data.status, env.model_compatibility[engine])
  assert.equal(env.model_compatibility.surfgen, 'full')
  assert.equal(env.model_compatibility.tarpass, 'unchecked')
})
