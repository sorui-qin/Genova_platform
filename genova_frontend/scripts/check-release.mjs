// Ketcher is provided with the deployment files and intentionally excluded from Git.
import assert from 'node:assert/strict'
import { readFileSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const dist = new URL('../dist/', import.meta.url)
function asset(name) {
  const file = new URL(name, dist)
  assert(file.href.startsWith(dist.href), 'Invalid asset path')
  const stat = statSync(file, { throwIfNoEntry: false })
  assert(stat?.isFile() && stat.size > 0, 'Missing release asset ' + fileURLToPath(file) +
    (name.startsWith('static/file/standalone/') ? '. Restore Ketcher under public/static/file/standalone/ before building.' : ''))
  return file
}

const editor = 'static/file/standalone/'
const html = readFileSync(asset(editor + 'index.html'), 'utf8')
const manifest = JSON.parse(readFileSync(asset(editor + 'asset-manifest.json'), 'utf8'))
assert(manifest.files['main.js'] && manifest.files['main.css'], 'Incomplete Ketcher manifest')
for (const path of Object.values(manifest.files)) asset(editor + path)
for (const name of ['main.js', 'main.css']) {
  assert(html.includes(manifest.files[name].replace(/^\.\//, '')), 'Ketcher entry point does not match ' + name)
}
asset('static/file/interaction-drawer.standalone.js')
asset('vendor/rdkit/render-worker.js')
asset('vendor/rdkit/RDKit_minimal.js')
assert.equal(readFileSync(asset('vendor/rdkit/RDKit_minimal.wasm')).readUInt32BE(), 0x0061736d, 'Invalid RDKit WASM')
console.log('Verified Ketcher, interaction drawer and RDKit release assets')
