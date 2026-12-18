import assert from 'node:assert/strict'
import test from 'node:test'
import {
  answerScope, canSendCommand, clarificationSource, clarificationSubmission, commitFeedback, discardEditRequest, stagedControls, turnRequestState,
  editActions, editExpired, stagedSettings, turnProgress, discardScope, editRequestState, mergeProposals, proposalMode, proposalTurnId, selectionCardKey, taskPlanMode,
} from '../src/pages/agent/components/sessionPresentation.ts'

function snapshot() {
  return {
    id: 'session', research_task_id: 'task', research_task_state: 'allowed', input_revision: 8,
    task_plan: { proposal_id: 'signed', state: 'awaiting_approval', version: 3 },
    proposals: [{ id: 'signed', kind: 'task_plan', research_task_id: 'task', status: 'pending',
      action_hash: 'signature', input_revision: 8, payload: {} }],
    turns: [], candidate_sets: [], pending_requirements: ['choice'], pending_clarification_turn_id: 'question',
    pending_edit: { proposal_id: 'signed', version: 3, source_turn_id: 'question', settings: { count: 12 } },
  }
}

test('partial answers preserve false, omit empty fields and retry only while still issued', () => {
  const state = { ...snapshot(), pending_requirements: ['confirmation', 'generator', 'count', 'notes', 'delete_edit_spec_id'] }
  const submission = clarificationSubmission(state, 'question', 'partial', state.pending_requirements,
    { confirmation: false, count: '', notes: '  ', extra: true }, [], { id: 'existing' })
  assert.deepEqual(submission.answers, { confirmation: false })
  const request = { client_request_id: 'partial', base_revision: 8, intent: 'clarification', clarification_submission: submission }
  assert.equal(turnRequestState(state, request), 'retry')
  assert.equal(turnRequestState({ ...state, pending_requirements: ['generator'] }, request), 'stale')
})

test('a staged method switch uses its own choices and cannot retry a disabled method', () => {
  const state = snapshot()
  state.pending_requirements = []
  delete state.pending_clarification_turn_id
  state.engine_options = { surfgen: { enabled: true } }
  state.staged_edit = { ...state.pending_edit, held: true, input_revision: 8,
    controls: { engine: 'surfgen' }, engine_options: { epso: { enabled: true, status: 'full' } } }
  const submission = clarificationSubmission(state, 'question', 'edit', [], { engine: 'epso' }, [], undefined, true)
  const request = { client_request_id: 'edit', base_revision: 8, intent: 'clarification', clarification_submission: submission }
  assert.equal(turnRequestState(state, request), 'retry')
  state.staged_edit.engine_options.epso.enabled = false
  assert.equal(turnRequestState(state, request), 'stale')
})

test('staged controls submit a delta against current values and bind retries to the same edit', () => {
  const state = snapshot()
  state.pending_requirements = []
  delete state.pending_clarification_turn_id
  state.staged_edit = { ...state.pending_edit, held: true, input_revision: 8,
    controls: { engine: 'surfgen', num_molecules: 42, postprocessing: true } }
  const values = { engine: 'surfgen', num_molecules: '42', postprocessing: false, approved: true }
  const submission = clarificationSubmission(state, 'question', 'edit', [], values, [], undefined, true)
  assert.deepEqual(submission.answers, { postprocessing: false })
  assert.equal(submission.staged_proposal_id, 'signed')
  assert.equal(stagedControls(state).postprocessing, true)
  const request = { client_request_id: 'edit', base_revision: 8, intent: 'clarification', clarification_submission: submission }
  assert.equal(turnRequestState(state, request), 'retry')
  for (const patch of [{ input_revision: 9 }, { approval_requires_review: true }, { research_task_state: 'blocked' },
    { task_plan_version: 4 }, { staged_edit: { ...state.staged_edit, source_turn_id: 'new' } },
    { task_plan: { ...state.task_plan, proposal_id: 'other' } }]) {
    assert.equal(turnRequestState({ ...state, ...patch }, request), 'stale')
  }
  state.staged_edit.controls.postprocessing = false
  assert.equal(turnRequestState(state, request), 'stale')
  state.turns.push({ client_request_id: 'edit', status: 'completed' })
  assert.equal(turnRequestState(state, request), 'recorded')
})

test('a pending edit suspends the signed card, including when its input revision predates the edit', () => {
  const state = snapshot()
  const [card] = state.proposals
  assert.equal(taskPlanMode(state.task_plan, false, state.pending_edit), 'readonly')
  assert.equal(proposalMode(state, card), 'readonly')
  card.input_revision--
  assert.equal(proposalMode(state, card), 'readonly')
  delete state.pending_edit
  assert.equal(proposalMode(state, card), 'history')
  card.input_revision++
  assert.equal(proposalMode(state, card), 'active')
  assert.equal(taskPlanMode(state.task_plan, false), 'active')
  assert.equal(proposalMode(state, { ...card, action_hash: 'obsolete' }), 'history')
  state.task_plan.proposal_id = 'new-stage'
  assert.equal(proposalMode(state, card), 'history')
  for (const kind of ['workflow', 'prepare', 'selection', 'postprocessing']) {
    card.kind = kind
    assert.equal(proposalMode(state, card), 'active')
    assert.equal(proposalMode({ ...state, pending_edit: snapshot().pending_edit }, card), 'readonly')
    assert.equal(proposalMode({ ...state, research_task_id: 'other' }, card), 'history')
    assert.equal(proposalMode({ ...state, research_task_state: 'blocked' }, card), 'history')
  }
})

test('only current snapshot proposals can authorize an action after a refresh or history load', () => {
  const state = snapshot()
  delete state.pending_edit
  const [card] = state.proposals
  card.kind = 'workflow'
  const older = { ...card, id: 'older' }
  state.proposals = mergeProposals([older, { ...card, action_hash: 'old' }], [card])
  assert.equal(state.proposals.length, 2)
  assert.equal(proposalMode(state, state.proposals[0]), 'history')
  assert.equal(proposalMode(state, card), 'active')
  assert.equal(proposalMode(state, { ...card, input_revision: 7 }), 'history')
  assert.equal(proposalMode(state, { ...card, status: 'stale' }), 'history')
})

test('pending edits block direct and implicit approval paths while preserving input and cancellation', () => {
  const state = snapshot()
  for (const operation of ['approve', 'approve_task_plan', 'resume_task', 'patch_task_plan', 'patch_workflow',
    'create_workflow', 'prepare_postprocessing', 'retry_postprocessing', 'selection']) {
    assert.equal(canSendCommand(state, operation), false)
    assert.equal(canSendCommand({ ...state, pending_edit: null }, operation), true)
  }
  assert.equal(canSendCommand(state, 'cancel'), true)
  assert.equal(canSendCommand(state, 'bind'), true)
  assert.equal(canSendCommand({ ...state, research_task_state: 'blocked' }, 'bind'), false)
})

test('discard and clarification use the same source even outside the loaded history', () => {
  const state = snapshot()
  delete state.pending_clarification_turn_id
  const source = clarificationSource(state)
  const submission = clarificationSubmission(state, source, 'answer', ['choice'], { choice: ' safe ' }, [])
  assert.equal(submission.source_turn_id, 'question')
  assert.deepEqual(submission.answers, { choice: 'safe' })
  assert.deepEqual(discardEditRequest(state, 'id'), {
    intent: 'discard_edit', client_request_id: 'id', edit_source_turn_id: submission.source_turn_id, base_revision: 8,
  })
  state.pending_clarification_turn_id = 'different'
  assert.equal(discardEditRequest(state, 'id'), null)
  state.pending_edit = null
  assert.equal(discardEditRequest(state, 'id'), null)
  assert.equal(clarificationSource(state), 'different')
  assert.equal(discardEditRequest({ ...snapshot(), research_task_state: 'blocked' }, 'id'), null)
})

test('only an unrecorded request in the same edit can retry with the original ID', () => {
  const state = snapshot()
  const request = discardEditRequest(state, 'id')
  const scope = discardScope(state)
  assert.equal(editRequestState(state, request, scope), 'retry')
  assert.deepEqual(discardEditRequest(state, request.client_request_id), request)
  for (const status of ['queued', 'running', 'completed', 'failed', 'interrupted']) {
    const turns = [{ status, client_request_id: 'id' }]
    assert.equal(editRequestState({ ...state, turns }, request, scope), 'recorded')
  }
  assert.equal(editRequestState({ ...state, turns: [{ status: 'running', client_request_id: 'other' }] }, request, scope), 'wait')
  for (const patch of [{ id: 'other' }, { research_task_id: 'other' }, { input_revision: 9 },
    { pending_edit: null }, ...[{ source_turn_id: 'new' }, { version: 4 }, { proposal_id: 'new' }]
      .map(change => ({ pending_edit: { ...state.pending_edit, ...change } }))]) {
    assert.equal(editRequestState({ ...state, ...patch }, request, scope), 'stale')
  }
})

test('answers survive a refresh of the same edit but are isolated by question, task and session', () => {
  const state = snapshot()
  const key = answerScope(state)
  assert.equal(answerScope({ ...state, input_revision: 9 }), key)
  for (const patch of [{ id: 'other' }, { research_task_id: 'other' }, { pending_edit: null },
    { pending_clarification_turn_id: 'next' }]) {
    assert.notEqual(answerScope({ ...state, ...patch }), key)
  }
  const request = { client_request_id: 'answer', base_revision: 8, intent: 'clarification',
    clarification_submission: clarificationSubmission(state, 'question', 'answer', [], {}, []) }
  assert.equal(editRequestState(state, request), 'retry')
  assert.equal(editRequestState({ ...state, task_plan_version: 4 }, request), 'stale')
  assert.equal(editRequestState({ ...state, pending_clarification_turn_id: 'other' }, request), 'stale')
  assert.equal(editRequestState({ ...state, turns: [{ client_request_id: 'answer' }] }, request), 'recorded')
  const legacy = { ...state, pending_edit: null, pending_clarification_turn_id: null,
    turns: [{ id: 'question', status: 'needs_input', research_task_id: 'task', response: {} }] }
  assert.equal(editRequestState(legacy, request), 'retry')
  assert.equal(editRequestState({ ...legacy, research_task_id: 'other' }, request), 'stale')
})

function editedTurn(commit = {}, response = {}) {
  return { id: 'edited', status: 'completed', response: {
    proposal_id: 'signed', message: 'Full reply', diff: [{ field: 'workflow.generation.count', before: 0, after: 12 }],
    commit_outcome: { outcome: 'updated', version: 4, operation: 'task_plan', ...commit }, ...response,
  } }
}

test('compact feedback reports persisted edits once, with optional independent explanation', () => {
  const turn = editedTurn({}, { explanation: 'Why this helps' })
  const feedback = commitFeedback(turn, 'fr')
  assert.match(feedback.title, /updated.*v4/i)
  assert.match(feedback.changes, /0 → 12/)
  assert.equal(feedback.message, 'Why this helps')
  assert.match(commitFeedback(turn, 'zh-CN').title, /已更新/)
  assert.equal(commitFeedback(editedTurn(), 'en').message, '')
  for (const outcome of ['reused', 'noop']) {
    const unchanged = commitFeedback(editedTurn({ outcome }), 'en')
    assert.doesNotMatch(unchanged.title, /updated|approved|executed/i)
    assert.equal(unchanged.changes, '')
  }
})

test('saved choices keep the actual question and never claim the card changed', () => {
  const turn = editedTurn({ outcome: 'needs_input', pending_settings: { postprocessing: false }, missing_requirements: ['choice'] },
    { message: 'Which option?', explanation: 'Which option?', proposal_id: undefined })
  turn.status = 'needs_input'
  const feedback = commitFeedback(turn, 'en')
  assert.match(feedback.title, /saved/i)
  assert.doesNotMatch(feedback.title, /updated|approved|executed/i)
  assert.match(feedback.changes, /false|off|no/i)
  assert.doesNotMatch(feedback.changes, /12/)
  assert.equal(feedback.message, 'Which option?')
})

test('a card change with a follow-up still shows the question, while a settings-only update keeps the reply', () => {
  const turn = editedTurn({ outcome: 'needs_input', card_changed: true, missing_requirements: ['choice'] })
  turn.status = 'needs_input'
  const feedback = commitFeedback(turn, 'en')
  assert.match(feedback.title, /updated/i)
  assert.equal(feedback.message, turn.response.message)
  assert.equal(commitFeedback(editedTurn({ card_changed: false }), 'en'), null)
  const selection = editedTurn({ card_summary: { stage: 'selection' }, operation: 'clarification' },
    { diff: [{ field: 'ranking', before: null, after: { top_k: 20, descending: false } }] })
  assert.match(commitFeedback(selection, 'en').title, /selection/i)
  assert.match(commitFeedback(selection, 'zh').changes, /20/)
})

test('legacy messages, consultation, refusals, questions and failures use the full reply', () => {
  for (const response of [{ commit_outcome: undefined, outcome: 'updated' }, { error_code: 'INVALID_INPUT' },
    { safety_decision: 'refuse' }, { review_pending: true }, { stopped_by_user: true },
    { missing_requirements: ['input'] }, { proposal_id: undefined }]) {
    assert.equal(commitFeedback(editedTurn({}, response), 'en'), null)
  }
  for (const commit of [{ outcome: 'blocked' }, { outcome: 'error' }, { outcome: 'needs_input' },
    { operation: 'ask' }, { error_code: 'FAILED' }, { outcome: 'unknown' }]) {
    assert.equal(commitFeedback(editedTurn(commit), 'en'), null)
  }
  for (const status of ['queued', 'running', 'interrupted', 'failed']) {
    assert.equal(commitFeedback({ ...editedTurn(), status }, 'zh'), null)
  }
})

test('selection revisions share a workspace slot, never move a saved or retained card to a later turn', () => {
  const state = snapshot()
  const card = { ...state.proposals[0], kind: 'selection', turn_id: 'original', payload: { postprocessing_job_id: 'job' } }
  const replacement = { ...card, id: 'new', action_hash: 'new' }
  assert.equal(selectionCardKey(state, card), selectionCardKey(state, replacement))
  assert.notEqual(selectionCardKey(state, card), selectionCardKey({ ...state, id: 'other' }, card))
  assert.notEqual(selectionCardKey(state, card), selectionCardKey(state, { ...card, payload: { postprocessing_job_id: 'other' } }))
  state.proposals = [card, replacement]
  assert.equal(proposalMode(state, card), 'history')
  assert.equal(proposalMode(state, replacement), 'readonly')
  card.status = 'approved'
  state.pending_edit = null
  assert.equal(proposalMode(state, card), 'history')
  assert.equal(proposalMode(state, replacement), 'active')
  const turn = editedTurn({ operation: 'selection', outcome: 'reused' })
  assert.equal(proposalTurnId(card, [{ id: 'original', response: {} }, turn]), 'original')
  assert.match(commitFeedback(editedTurn({ operation: 'selection', outcome: 'created' }), 'en').title, /selection/i)
})

test('an unsigned draft can only be cleared or explicitly finished after the missing input arrives', () => {
  const state = snapshot()
  delete state.task_plan
  delete state.pending_edit
  state.proposals = []
  state.staged_edit = { source_turn_id: 'question', proposal_id: null, version: 0, input_revision: 8,
    settings: { count: 23, postprocessing: false }, held: true }
  assert.deepEqual(editActions(state), ['clear_draft'])
  assert.match(stagedSettings(state, 'de'), /Count = 23.*Postprocessing = No/)
  assert.equal(discardEditRequest(state, 'id'), null)
  state.pending_requirements = []
  assert.deepEqual(editActions(state), ['finish_edit', 'clear_draft'])
  const request = discardEditRequest(state, 'id', 'finish_edit')
  assert.deepEqual(request, { client_request_id: 'id', base_revision: 8, edit_source_turn_id: 'question', intent: 'finish_edit' })
  const scope = discardScope(state, request.intent)
  assert.equal(editRequestState(state, request, scope), 'retry')
  assert.equal(editRequestState(state, { ...request, intent: 'clear_draft' }, scope), 'stale')
  state.staged_edit.held = false
  assert.equal(editRequestState(state, request, scope), 'stale')
  assert.equal(discardEditRequest(state, 'clear', 'clear_draft').intent, 'clear_draft')
})

test('only the current signed card shows a staged delta and approval stays suspended', () => {
  const state = snapshot()
  state.task_plan.definition = { workflow: { generation: { target_num_molecules: 32 }, postprocessing: { enabled: true } } }
  state.staged_edit = { ...state.pending_edit, input_revision: 8, held: false, settings: { count: 44, postprocessing: false } }
  delete state.pending_edit
  assert.match(stagedSettings(state, 'en'), /32 → 44.*Yes → No/)
  assert.deepEqual(editActions(state), ['discard_edit'])
  assert.equal(canSendCommand(state, 'approve_task_plan'), false)
  assert.equal(proposalMode(state, state.proposals[0]), 'readonly')
  for (const change of [{ input_revision: 7 }, { proposal_id: 'other' }, { version: 2 }, { source_turn_id: 'old' }]) {
    assert.deepEqual(editActions({ ...state, staged_edit: { ...state.staged_edit, ...change } }), [])
  }
  state.task_plan.proposal_id = 'other'
  assert.equal(stagedSettings(state, 'en'), '')
  assert.equal(proposalMode(state, state.proposals[0]), 'history')
  assert.equal(editExpired({ response: { status: 409 } }), true)
  assert.equal(editExpired({ error_code: 'EDIT_CHANGED' }), true)
  assert.equal(editExpired({ response: { status: 503 } }), false)
})

test('progress uses the latest running tool, with separate queue, network and failure states', () => {
  const tools = [{ tool: 'stage:planning', status: 'running' }, { tool: 'read_skill', status: 'running' }]
  const turn = { status: 'running', response: { tools } }
  assert.equal(turnProgress(turn, false), 'read_skill')
  tools[1].status = 'completed'
  assert.equal(turnProgress(turn, false), 'stage:planning')
  tools[0].status = 'completed'
  assert.equal(turnProgress(turn, false), 'waiting')
  assert.equal(turnProgress(turn, true), 'offline')
  assert.equal(turnProgress({ ...turn, status: 'queued' }, false), 'queued')
  assert.equal(turnProgress({ ...turn, status: 'failed' }, false), 'failed')
})

test('only an acknowledged save renders while running and the explanation appears once after review', () => {
  const turn = editedTurn({}, { message: 'Receipt and answer', explanation_status: 'pending', explanation: 'Unreviewed' })
  turn.status = 'running'
  assert.equal(commitFeedback(turn, 'fr').message, '')
  assert.match(commitFeedback(turn, 'fr').changes, /0 → 12/)
  turn.status = 'completed'
  delete turn.response.explanation_status
  turn.response.explanation = 'Explication complète. '.repeat(80).trim()
  assert.equal(commitFeedback(turn, 'fr').message, turn.response.explanation)
  turn.status = 'needs_input'
  Object.assign(turn.response.commit_outcome, { outcome: 'needs_input', card_changed: true })
  turn.response.reply_body = 'Which method?'
  assert.equal(commitFeedback(turn, 'fr').message, 'Which method?')
})

test('A restored card stays read-only until the research goal is cleared for actions', () => {
  const state = { ...snapshot(), approval_requires_review: true }
  assert.deepEqual(editActions(state), ['discard_edit'])
  state.pending_edit = null
  assert.equal(proposalMode(state, state.proposals[0]), 'readonly')
  for (const op of ['approve_task_plan', 'approve', 'patch_task_plan']) assert.equal(canSendCommand(state, op), false)
  assert.equal(canSendCommand(state, 'bind'), true)
  assert.equal(canSendCommand(state, 'cancel'), true)
  state.approval_requires_review = false
  assert.equal(proposalMode(state, state.proposals[0]), 'active')
})

test('staged prefilters show signed and held settings while read-only replies remain consultations', () => {
  const mw = value => [{ metric: 'molecular_weight', op: 'lte', value }]
  const commit = { operation: 'hold', outcome: 'updated', card_changed: false,
    card_summary: { postprocessing: false, prefilters: mw(500) }, pending_settings: { prefilters: mw(450) } }
  const receipt = commitFeedback(editedTurn(commit, { reply_body: 'TarPass is disabled.' }), 'en')
  assert.match(receipt.title, /not approved/)
  assert.match(receipt.changes, /MW ≤ 500 → 450/)
  assert.match(receipt.changes, /No → No/)
  assert.equal(receipt.message, 'TarPass is disabled.')
  assert.equal(commitFeedback(editedTurn({ ...commit, operation: 'read_only' }), 'en'), null)
})

test('a stale approval state or version cannot reactivate a pending proposal', () => {
  const state = snapshot()
  delete state.pending_edit
  state.task_plan.state = 'running'
  assert.equal(proposalMode(state, state.proposals[0]), 'history')
  state.task_plan.state = 'awaiting_approval'
  state.task_plan_version = state.task_plan.version + 1
  assert.equal(proposalMode(state, state.proposals[0]), 'history')
})
