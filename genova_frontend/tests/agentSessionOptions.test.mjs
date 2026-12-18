import test from 'node:test'
import assert from 'node:assert/strict'
import {
  clarificationOptions, countRange, validCount, defaultGenerator, engineEnabled, editorRange, engineHint, turnRequestState, questionFields,
  retainedAnswers, replacementInput, commandKey, validRequirementAnswer,
} from '../src/pages/agent/components/sessionPresentation.ts'

const options = {
  alpha: { status: 'full', enabled: true, min: 5, max: 90000 },
  beta: { status: 'limited', enabled: true, reason_code: 'limited', min: 2, max: 8 },
  gamma: { status: 'incompatible', enabled: true, min: 1, max: 9 },
  delta: { status: 'unknown', enabled: true, min: 1, max: 7 },
}
const fields = [
  { requirement: 'method', id: 'engine', type: 'engine', engines: options },
  { requirement: 'size', id: 'count', type: 'count', min: 1, max: 90000, engines: options },
]
test('field constraints do not shrink the editable session catalog', () => {
  const scoped = { beta: options.beta }
  assert.deepEqual(clarificationOptions([{ ...fields[0], engines: scoped }], options), scoped)
  assert.deepEqual(clarificationOptions([{ ...fields[1], engines: {} }], options), {})
  assert.deepEqual(clarificationOptions([], options), options)
  assert.equal(defaultGenerator({ delta: options.delta, gamma: options.gamma, beta: options.beta }), 'beta')
  assert.equal(defaultGenerator({ delta: options.delta }), '')
  assert.equal(engineEnabled(options.delta), true)
  assert.equal(engineEnabled({ ...options.beta, enabled: false }), false)
  for (const key of ['gamma', 'outside']) assert.equal(validRequirementAnswer('method', key, false, false, fields), false)
  assert.equal(validRequirementAnswer('engine', 'legacy'), true)
})

test('switching engines revalidates the original integer without clamping', () => {
  const range = countRange(options.beta, fields[1])
  assert.deepEqual(range, { min: 2, max: 8 })
  for (const n of [true, '', 1, 2.5, 9, 70000]) assert.equal(validCount(n, range), false)
  for (const n of [2, '8']) assert.equal(validCount(n, range), true)
  assert.equal(validCount(70000, countRange(options.alpha)), true)
  assert.equal(validCount(4, countRange(undefined, { min: 5, max: 6 })), false)
  assert.equal(validCount(4, countRange()), true)
})

test('conflict retains applicable answers only for the same question and task', () => {
  const before = { id: 's', research_task_id: 't', input_revision: 1, pending_clarification_turn_id: 'q',
    pending_requirements: ['method','size','confirmation','notes'], pending_clarification_fields: fields }
  const next = { ...before, input_revision: 2, pending_requirements: ['method','size','confirmation'] }
  const answers = { method: 'beta', size: 10, confirmation: false, notes: 'x' }
  assert.deepEqual(retainedAnswers(before, next, answers), { method: 'beta', confirmation: false })
  for (const patch of [{ id:'other' }, { research_task_id:'other' }, { research_task_state:'blocked' },
    { pending_clarification_turn_id:'new' }]) assert.deepEqual(retainedAnswers(before, { ...next, ...patch }, answers), {})
})

test('only the latest allowed preview can replace bound inputs with its own attachments', () => {
  const turn = { id:'a', research_task_id:'t', status:'completed', intent:'auto',
    request:{ base_revision:4, attachments:{ protein_dataset_id:'new' }, values:{ protein_file_id:'file' } },
    response:{ attachment_mode:'preview', safety_decision:'allow' } }
  const state = { research_task_id:'t', research_task_state:'allowed', input_revision:4,
    phase:'waiting_input', assets:{ protein_dataset_id:'old' }, turns:[turn] }
  assert.deepEqual(replacementInput(state), { turnId:'a', revision:4, assets:{ protein_dataset_id:'new' }, fileId:'file' })
  for (const patch of [{ assets:{} }, { input_revision:5 }, { research_task_id:'other' }, { research_task_state:'blocked' },
    { phase:'executing' }, { turns:[turn, { id:'b' }] }, { turns:[{ status:'queued' },turn] }])
    assert.equal(replacementInput({ ...state,...patch }), null)
  for (const patch of [{ status:'failed' }, { request:{ base_revision:4 } }, { request:{ attachments:turn.request.attachments } },
    ...[{ attachment_mode:'bound' }, { attachment_mode:undefined }, { safety_decision:'refuse' }, { error_code:'error' }]
      .map(change => ({ response:{ ...turn.response,...change } }))])
    assert.equal(replacementInput({ ...state, turns:[{ ...turn,...patch }] }), null)
})

test('command identity covers session, task, revision, changes and approval options', () => {
  const command = { operation:'patch', changes:{ count:3 }, expected_version:4 }
  const state = { id:'s', research_task_id:'t' }
  const key = commandKey(state, command)
  assert.equal(commandKey(state, structuredClone(command)), key)
  for (const patch of [{ expected_version:5 }, { operation:'bind' }, { changes:{ count:4 } }, { approve_after_save:true }])
    assert.notEqual(commandKey(state, { ...command,...patch }), key)
  for (const patch of [{ id:'x' }, { research_task_id:'x' }]) assert.notEqual(commandKey({ ...state,...patch }, command), key)
})

import { runSessionCommand } from '../src/pages/agent/components/sessionCommand.ts'

test('lost approval response only queries the command and never submits twice', async () => {
  const pending = new Map()
  const calls = []
  const post = async id => { calls.push(['post', id]); throw new Error('offline') }
  const lookup = async id => { calls.push(['get', id]); return { command_id:id, version:5 } }
  const result = await runSessionCommand(pending, 'approval', () => 'one', post, lookup)
  assert.equal(result.version, 5)
  assert.deepEqual(calls, [['post','one'], ['get','one']])
  assert.equal(pending.size, 0)
})

test('an unresolved command must be checked before an explicit retry', async () => {
  const pending = new Map()
  const calls = []
  const post = async id => { calls.push(id); throw new Error('offline') }
  const offline = async () => { throw new Error('offline') }
  await assert.rejects(runSessionCommand(pending, 'bind', () => 'one', post, offline))
  await assert.rejects(runSessionCommand(pending, 'bind', () => 'two', post, offline))
  assert.deepEqual(calls, ['one'])
  const send = async id => { calls.push(id); return { command_id:id } }
  await runSessionCommand(pending, 'other', () => 'three', send, offline)
  await runSessionCommand(pending, 'bind', () => 'four', send, async () => null)
  assert.deepEqual(calls, ['one','three','one'])
})

test('editors use their own catalog on open and switch, even beyond legacy limits', () => {
  const answers = { method:'beta', size:9 }
  assert.equal(validRequirementAnswer('size', 9, false, false, fields, answers), false)
  assert.equal(validRequirementAnswer('size', 9, false, false, fields, { ...answers, method:'alpha' }), true)
  assert.deepEqual(editorRange('alpha', options, []), { min:5, max:90000 })
  assert.deepEqual(editorRange('beta', options, []), { min:2, max:8 })
  assert.equal(answers.size, 9)
})

test('engine reason codes produce one localized hint without server text', () => {
  for (const [option, reason_code, zh, en] of [
    [options.gamma, 'unavailable', '当前不可用', 'Unavailable'],
    [options.beta, 'limited', '部分支持', 'Limited support'],
    [options.gamma, 'reference_required', '需要参考配体', 'Reference ligand required'],
    [options.beta, 'independent_seed', '使用单独提供的种子配体', 'Uses a separately supplied seed ligand'],
    [{ ...options.delta, enabled:false }, 'unknown', '兼容性未知', 'Compatibility unknown'],
  ]) {
    const input = { ...option, reason_code, reason: 'internal diagnostic' }
    assert.equal(engineHint(input, 'zh-CN'), zh)
    assert.equal(engineHint(input, 'en-US'), en)
    assert.equal(engineHint(input, 'fr'), en)
  }
})

test('legacy and unrecognized reasons fall back to status without displaying raw values', () => {
  for (const reason_code of [undefined, 'unexpected diagnostic', 'constructor']) {
    const raw = { reason_code, reason: 'internal command' }
    assert.equal(engineHint({ ...options.alpha, ...raw }, 'en'), '')
    assert.equal(engineHint({ ...options.beta, ...raw }, 'en'), 'Limited support')
    assert.equal(engineHint({ ...options.delta, ...raw }, 'zh'), '兼容性未知')
    assert.equal(engineHint({ ...options.alpha, ...raw, enabled:false }, 'zh'), '当前不可用')
  }
})

test('turn recovery checks the receipt before the revision and revalidates prior answers', () => {
  const state = { id:'s', input_revision:2, turns:[], pending_clarification_turn_id:'q',
    pending_clarification_fields:fields, pending_requirements:['method','size'] }
  const request = { intent:'clarification', client_request_id:'id', base_revision:2, clarification_submission:{
    source_turn_id:'q', input_revision:2, request_id:'id', task_plan_version:0, answers:{ method:'beta', size:8 },
  } }
  assert.equal(turnRequestState(state, request), 'retry')
  assert.equal(turnRequestState({ ...state, turns:[{ status:'running' }] }, request), 'wait')
  assert.equal(turnRequestState({ ...state, pending_requirements:['method'] }, request), 'stale')
  assert.equal(turnRequestState({ ...state, input_revision:3, turns:[{ client_request_id:'id' }] }, request), 'recorded')
  request.clarification_submission.answers.size = 9
  assert.equal(turnRequestState(state, request), 'stale')
  const message = { intent:'auto', client_request_id:'a', base_revision:2 }
  assert.equal(turnRequestState(state, message), 'retry')
  assert.equal(turnRequestState({ ...state, input_revision:3 }, message), 'stale')
  assert.equal(turnRequestState(state, { ...message, intent:'approve' }), 'stale')
})

test('count-only questions use the pending engine unless explicit field limits are present', () => {
  const state = { turns:[], pending_requirements:['count'], pending_edit:{ settings:{ engine:'beta' } },
    engine_options:options, workflow_preferences:{ generation:{ engine:'alpha' } } }
  assert.equal(validRequirementAnswer('count', 9, false, false, questionFields(state)), false)
  state.pending_clarification_fields = [{ requirement:'count', type:'count', min:1, max:12 }]
  assert.equal(validRequirementAnswer('count', 9, false, false, questionFields(state)), true)
  state.pending_requirements.push('engine')
  assert.equal(validRequirementAnswer('count', 15, false, false, questionFields(state), { engine:'alpha' }, options), true)
})

import { cardMode, cardReady, canOpenEditor, clarificationSubmission, stagedControls, editActions } from '../src/pages/agent/components/sessionPresentation.ts'
import { checkTurnReceipt, definiteRejection } from '../src/pages/agent/components/sessionCommand.ts'

test('card submission distinguishes saved permission, explicit review and a text answer', () => {
  const session = { id:'s', research_task_id:'t', research_task_state:'allowed', phase:'waiting_input',
    input_revision:2, pending_clarification_turn_id:'q', pending_requirements:['method','size','note'],
    pending_clarification_fields:fields, turns:[], clarification_mode:'save' }
  const submit = answers => clarificationSubmission(session, 'q', 'id', session.pending_requirements, answers, fields)
  assert.equal(cardMode(session, true), 'save')
  assert.equal(submit({ method:'beta' }).review_before_save, undefined)
  session.clarification_mode = 'review'
  assert.equal(cardMode(session, true), 'review')
  assert.equal(canOpenEditor(session), false)
  const submission = submit({ method:'beta', size:'7' })
  assert.equal(submission.review_before_save, true)
  assert.deepEqual(submission.answers, { method:'beta', size:7 })
  assert.equal(cardMode(session, true, false, true), 'answer')
  assert.equal(submit({ note:'text', method:'beta' }).review_before_save, undefined)
  const request = { client_request_id:'id', intent:'clarification', base_revision:2, clarification_submission:submission }
  assert.equal(turnRequestState(session, request), 'retry')
  assert.equal(turnRequestState({ ...session, clarification_mode:'save' }, request), 'stale')
  assert.equal(cardMode(session, false), 'missing')
  for (const [patch, expected] of [
    [{ pending_clarification_turn_id:null, turns:[{ id:'old', status:'needs_input' }] }, 'stale'],
    [{ turns:[{ id:'q', status:'needs_input', research_task_id:'t', response:{ input_revision:1 } }] }, 'stale'],
    [{ turns:[{ id:'q', status:'needs_input', research_task_id:'other', response:{} }] }, 'stale'],
    [{ research_task_state:'blocked' }, 'blocked'], [{ phase:'archived' }, 'blocked'],
    [{ clarification_mode:'busy' }, 'busy'], [{ turns:[{ status:'queued' }] }, 'busy'],
  ]) {
    const mode = cardMode({ ...session, ...patch }, true)
    assert.equal(mode, expected)
    assert.equal(cardReady(mode), false)
  }
})

test('unsigned staged changes survive review progress without enabling finish or approval', () => {
  const session = { id:'s', research_task_id:'t', research_task_state:'unassessed', clarification_mode:'review',
    input_revision:3, turns:[], pending_requirements:[], proposals:[], staged_edit:{ held:true, source_turn_id:'q',
      version:0, input_revision:3, proposal_id:null, controls:{ num_molecules:7, postprocessing:true } } }
  const answers = { num_molecules:7, postprocessing:false }
  assert.deepEqual(editActions(session), [])
  assert.equal(cardMode(session, true, true), 'review')
  const submission = clarificationSubmission(session, 'q', 'id', [], answers, [], undefined, true)
  assert.equal(submission.staged_proposal_id, 'unsigned')
  assert.equal(submission.review_before_save, true)
  assert.deepEqual(submission.answers, { postprocessing:false })
  session.clarification_mode = 'busy'
  assert.deepEqual(stagedControls(session), session.staged_edit.controls)
  assert.equal(cardMode(session, true, true), 'busy')
  session.clarification_mode = 'review'
  session.input_revision++
  assert.equal(cardMode(session, true, true), 'stale')
})

test('definite rejections never query or replay, uncertain receipts must match the original ID', async () => {
  for (const status of [400, 401, 403, 404, 409, 422, 429]) {
    const pending = new Map(), calls = []
    const error = { response:{ status } }
    assert.equal(definiteRejection(error), true)
    await assert.rejects(runSessionCommand(pending, 'card', () => 'first',
      async id => { calls.push(id); throw error }, async () => { calls.push('lookup') }))
    assert.deepEqual(calls, ['first'])
    assert.equal(pending.size, 0)
  }
  for (const status of [undefined, 408, 502]) assert.equal(definiteRejection({ response:{ status } }), false)
  assert.equal(await checkTurnReceipt('original', async id => ({ client_request_id:id })), 'recorded')
  assert.equal(await checkTurnReceipt('original', async () => null), 'absent')
  await assert.rejects(checkTurnReceipt('original', async () => ({ client_request_id:'other' })))
  await assert.rejects(checkTurnReceipt('original', async () => { throw new Error('offline') }))
})

test('missing command response queries the original ID and a failed query never authorizes another post', async () => {
  const pending = new Map(), calls = []
  const post = async id => { calls.push(['post', id]) }
  const lookup = async id => { calls.push(['lookup', id]); throw new Error('offline') }
  await assert.rejects(runSessionCommand(pending, 'save', () => 'first', post, lookup))
  await assert.rejects(runSessionCommand(pending, 'save', () => 'second', post, lookup))
  assert.deepEqual(calls, [['post', 'first'], ['lookup', 'first'], ['lookup', 'first']])
  assert.equal(pending.get('save'), 'first')
})
