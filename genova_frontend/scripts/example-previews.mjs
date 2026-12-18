// Run with node scripts/example-previews.mjs from a checkout with the public 2VT4 archive.
// Use the shipped renderer so atom indices, stereochemistry and coordinates match live results.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { gunzipSync } from 'node:zlib'
import { comparisonColors } from '../src/utils/tarpassDefaults.ts'

const archive = new URL('../../VERSE/backend/examples/2vt4.json.gz', import.meta.url)
const folder = new URL('../src/pages/examples/data/', import.meta.url)
const snapshot = JSON.parse(gunzipSync(readFileSync(archive)))
const vendor = name => readFileSync(new URL('../public/vendor/rdkit/' + name, import.meta.url))
const init = runInNewContext(vendor('RDKit_minimal.js') + '\ninitRDKitModule', {
  console, TextDecoder, TextEncoder, setTimeout, clearTimeout, performance,
})
const rdkit = await init({ wasmBinary: vendor('RDKit_minimal.wasm') })
let result
const self = { initRDKitModule: () => rdkit, postMessage: response => { result = response } }
runInNewContext(vendor('render-worker.js').toString(), { self, importScripts() {} })

const previews = {}
const inputs = { version: snapshot.manifest.version, runs: {} }
async function draw(input, width, height, colors = {}, reference = false) {
  const data = {
    input, smarts: '', width, height, atoms: [], colors, showAtomIndex: false,
    bondWidth: 2, regenerateCoords: false, removeHs: false, rotation: 0,
  }
  await self.onmessage({ data })
  assert(!result.error, result.error)
  assert.match(result.svg, /<svg\b/)
  assert.match(result.svg, /<path\b/)
  assert.doesNotMatch(result.svg, /<(?!\/?(?:svg|rect|path|ellipse)\b|[?!])|\bon\w+\s*=|href\s*=|url\s*\(/i)
  if (reference) return result.svg
  previews[JSON.stringify(data)] = result.svg
}

// The reference is visible before table results arrive and remains stable when filtering.
for (const [key, run] of Object.entries(snapshot.runs)) {
  const edit = run.edit_context
  const cloud = key === 'ecloudgen'
  if (!cloud) assert.equal(edit.status, 'available')
  const ligand = cloud ? rdkit.get_mol(run.reference) : null
  const input = cloud ? ligand.get_smiles() : edit.molfile
  ligand?.delete()
  inputs.runs[key] = {
    svg: await draw(input, 320, 180, comparisonColors(edit, true), true),
    retained: edit?.retained_atom_indices.length ?? 0,
    removed: edit?.changed_atom_indices.length ?? 0,
  }
  for (const row of run.rows) {
    await draw(row.edit_preview?.molfile || row.smiles, 180, 130, comparisonColors(row.edit_preview))
    await draw(row.smiles, 260, 180)
  }
}
for (const row of snapshot.epso.rows) await draw(row.smiles, 250, 120)

const first = snapshot.runs['delete-1']
const second = snapshot.runs['delete-2']
const chosen = first.rows.filter(row => row.metrics.qed > 0.61)
assert.deepEqual(chosen.map(row => row.molecule_id), ['m00000000'])
assert.equal(second.reference, first.records.original.find(row => row.molecule_id === chosen[0].molecule_id).sdf)
assert.equal(second.rows.find(row => row.molecule_id === 'm00000001').smiles, chosen[0].smiles)
inputs.epsoSeed = snapshot.runs.ecloudgen.rows.find(row => row.molecule_id === 'm00000000').smiles

for (const [name, values] of Object.entries({ previews, inputs })) {
  const file = new URL(name + '.json', folder)
  const json = JSON.stringify(values, null, 2) + '\n'
  if (process.argv.includes('--check')) {
    assert(readFileSync(file, 'utf8') === json, 'Regenerate ' + name + ' with node scripts/example-previews.mjs')
  } else {
    writeFileSync(file, json)
  }
}
console.log(Object.keys(previews).length, 'result drawings and', Object.keys(inputs.runs).length, 'inputs')
