import assert from 'node:assert/strict'
import test from 'node:test'
import { createTutorialSession } from '../src/tutorial/session.ts'

const steps = ['engine', 'count', 'advanced', 'review']

test('the tutorial only accepts the current action and keeps its own per-tab checkpoint', t => {
  const prior = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  t.after(() => {
    if (prior) Object.defineProperty(globalThis, 'sessionStorage', prior)
    else delete globalThis.sessionStorage
  })
  const saved = new Map([['genova:job-submission:qa:molgen', 'pending']])
  Object.defineProperty(globalThis, 'sessionStorage', {
    configurable: true,
    value: {
      getItem: k => saved.get(k),
      setItem: (k, v) => saved.set(k, v),
      removeItem: k => saved.delete(k),
    },
  })
  const leave = t.mock.fn()
  const start = createTutorialSession(steps, leave)
  start.previous()
  start.advance('review')
  assert.equal(start.index.value, 0)
  start.advance('engine')
  start.advance('engine')
  assert.equal(start.current.value, 'count')
  assert.deepEqual([...saved.values()], ['pending', 'count'])
  const resumed = createTutorialSession(steps, leave)
  assert.equal(resumed.current.value, 'count')
  resumed.paused.value = true
  resumed.advance('count')
  assert.equal(resumed.current.value, 'count')
  resumed.paused.value = false
  resumed.previous()
  assert.equal(resumed.current.value, 'engine')
  for (const target of steps) resumed.advance(target)
  assert.equal(resumed.finished.value, true)
  assert.equal(resumed.current.value, undefined)
  resumed.paused.value = true
  resumed.reset()
  assert.equal(resumed.paused.value, false)
  assert.equal(resumed.index.value, 0)
  assert.equal(resumed.revision.value, 1)
  assert.deepEqual([...saved], [['genova:job-submission:qa:molgen', 'pending']])

  start.advance('count')
  const changed = createTutorialSession(['different', 'targets'], leave)
  assert.equal(changed.index.value, 0)
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, get() { throw new Error('Storage unavailable') } })
  const isolated = createTutorialSession(steps, leave)
  isolated.advance('engine')
  assert.equal(isolated.current.value, 'count')
  isolated.exit()
  assert.equal(leave.mock.callCount(), 1)
  assert.equal(isolated.current.value, 'engine')
})
