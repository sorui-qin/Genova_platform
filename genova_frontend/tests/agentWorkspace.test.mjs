import assert from 'node:assert/strict'
import test from 'node:test'
import { proteinAttachmentName, taskPlanMode } from '../src/pages/agent/components/sessionPresentation.ts'

test('chat labels use the dataset and file attached to that turn', () => {
  const datasets = [
    { id: 'bound', files: [{ id: 'active', original_filename: 'active.pdb' }] },
    { id: 'preview', files: [{ id: 'other', original_filename: 'preview.cif' }] },
  ]
  const request = { attachments: { protein_dataset_id: 'preview' } }
  assert.equal(proteinAttachmentName(request, datasets), 'preview.cif')
  assert.equal(proteinAttachmentName(request, [datasets[0]]), 'preview')
  datasets[1].files.push({ id: 'selected', original_filename: 'selected.pdb' })
  request.values = { protein_file_id: 'selected' }
  assert.equal(proteinAttachmentName(request, datasets), 'selected.pdb')
  request.values.protein_file_id = 'active'
  assert.equal(proteinAttachmentName(request, datasets), 'preview')
})

test('finished stages stay visible without active plan controls', () => {
  for (const state of ['completed', 'partial']) {
    assert.equal(taskPlanMode({ state }, false), 'readonly')
  }
  assert.equal(taskPlanMode({ state: 'awaiting_approval' }, false), 'active')
  assert.equal(taskPlanMode({ state: 'awaiting_approval' }, true), 'readonly')
  assert.equal(taskPlanMode({ state: 'canceled' }, false), 'hidden')
  assert.equal(taskPlanMode(null, false), 'hidden')
})
