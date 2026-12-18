import assert from 'node:assert/strict'
import test from 'node:test'
import { matchesSourceLigand, savedAnchorCoordinates, savedSourceFiles, verifiedSourceText } from '../src/pages/agent/components/agentSourceSite.ts'

const file = (dataset_id, file_id) => ({ dataset_id, file_id, sha256: 'a'.repeat(64) })
function fixture() {
  const source = { ...file('upload', 'structure'), model_id: '1' }
  const receptor = file('prepared', 'receptor')
  const summary = {
    id: 'prepared', source,
    artifacts: { prepared_complex: file('prepared', 'complex'), context_receptor: receptor },
  }
  const context = {
    id: 'ctx',
    site: {
      anchor: { kind: 'source_components', component_ids: ['ligand'], source: { ...source }, coordinate_frame_id: 'frame' },
      box: { center: [2, 3, 4], size: [10, 12, 11] }, center_policy: 'manual', exclude_from_receptor: ['excluded'],
    },
    generation_reference: { kind: 'source_component', source_component_id: 'ligand', coordinate_frame_id: 'frame' },
    artifacts: { effective_receptor: { ...receptor }, anchor_coordinates: file('ctx', 'points') },
    capabilities: { effective_receptor_sha256: receptor.sha256 },
    compatibility: { models: { delete: { status: 'full', artifacts: { reference_ligand: file('ctx', 'sdf') } } } },
  }
  return { context, summary, selection: { ...structuredClone(context), session_id: 'session' } }
}

test('a saved source site keeps its component identity and separate display ligand', () => {
  const { context, summary, selection } = fixture()
  const preview = savedSourceFiles(context, summary, selection)
  assert.deepEqual(preview.anchor, context.site.anchor)
  assert.equal(preview.anchors.file_id, 'points')
  assert.equal(preview.ligand.file_id, 'sdf')
})

test('changed or incomplete bindings require the full editor', () => {
  for (const mutate of [
    ({ selection }) => { selection.site_request = { center: [1, 2, 3] } },
    ({ selection }) => { selection.id = 'other' },
    ({ selection }) => { selection.site.exclude_from_receptor = [] },
    ({ selection }) => { selection.site.anchor.component_ids = ['other'] },
    ({ selection }) => { selection.generation_reference = null },
    ({ summary }) => { summary.source.model_id = '2' },
    ({ summary }) => { summary.source.sha256 = 'b'.repeat(64) },
    ({ summary }) => { summary.artifacts.context_receptor.file_id = 'other' },
    ({ context }) => { context.artifacts.anchor_coordinates.dataset_id = 'other' },
    ({ context }) => { delete context.artifacts.anchor_coordinates },
    ({ context }) => { context.compatibility.models.delete.status = 'unchecked' },
    ({ context }) => { delete context.compatibility },
  ]) {
    const input = fixture()
    mutate(input)
    assert.equal(savedSourceFiles(input.context, input.summary, input.selection), undefined)
  }
})

test('only real 3D points in the saved coordinate frame can recenter the box', () => {
  const payload = { version: 1, coordinate_frame_id: 'frame', coordinates: [[1, 0, 3], [4, 5, 6]] }
  assert.deepEqual(savedAnchorCoordinates(payload, 'frame'), payload.coordinates)
  assert.equal(savedAnchorCoordinates(payload, 'other'), undefined)
  for (const coordinates of [[], [[1, 2]], [[0, null, 1]], [[0, Infinity, 1]]])
    assert.equal(savedAnchorCoordinates({ ...payload, coordinates }, 'frame'), undefined)
})

test('the overlay must match the saved heavy atoms within SDF precision', async () => {
  const anchors = [[0, 1, 2], [3, 4, 5]]
  assert.ok(matchesSourceLigand(anchors, [[0, 1.0001, 2], [3, 4, 5]]))
  assert.ok(!matchesSourceLigand(anchors, [[0, 1, 2]]))
  assert.ok(!matchesSourceLigand(anchors, [[0, 1, 2], [3, 4, 5.01]]))
  assert.ok(!matchesSourceLigand(anchors, [[0, 1, 2], [3, 4, NaN]]))
  const hash = 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad'
  assert.ok(await verifiedSourceText({ sha256: hash }, 'abc'))
  assert.ok(!await verifiedSourceText({ sha256: hash }, 'abd'))
})
