import assert from 'node:assert/strict'
import test from 'node:test'
import { effectiveGenerationSampling, generationCountLimit, savedSampling } from '../src/utils/generationForm.ts'

test('model limits are independent of the requested presets', () => {
  assert.equal(generationCountLimit('epso'), 1000)
  assert.equal(generationCountLimit('epso', [{ metric: 'gnina_affinity' }]), 500)
  assert.equal(generationCountLimit('delete'), 10000)
  assert.equal(generationCountLimit('surfgen'), 50000)
})

test('restoring samples keeps zero, uses recorded inputs, and rejects contradictory or absent settings', () => {
  const defaults = { seed: 2023, element_threshold: 0.3, max_steps: 50 }
  const saved = { seed: 0, element_threshold: 0.3, max_steps: 30 }
  assert.deepEqual(savedSampling(defaults, { seed: 0 }, saved), saved)
  assert.equal(savedSampling(defaults, { seed: 0 }), undefined)
  assert.equal(savedSampling(defaults, { seed: 1 }, saved), undefined)
  assert.equal(savedSampling(defaults, { ...saved, element_threshold: 0.8 }), undefined)
  assert.equal(defaults.seed, 2023)
})

test('an automatic cloud count remains automatic and multi-round SurfGen retains platform seed handling', () => {
  const defaults = { seed: 42, num_clouds: '' }
  const restored = savedSampling(defaults, { seed: 90, num_clouds: null }, { seed: 90, num_clouds: 16 })
  assert.deepEqual(restored, { seed: 90, num_clouds: '' })
  assert.deepEqual(effectiveGenerationSampling('ecloudgen', 100, restored), { seed: 90 })
  assert.deepEqual(effectiveGenerationSampling('surfgen', 1001, { seed: 1 }), {})
})
