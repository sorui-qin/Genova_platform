import type { AgentEngineOption, AgentSessionState, AgentSessionTurn, BackendDataset, ClarificationAnswer, ClarificationSubmission } from '@/api/genovaBackend'
import { generationCountLimit } from '../../../utils/generationForm.ts'

export type ClarificationField = import('@/api/genovaBackend').AgentClarificationField

const structureIds = new Set(['protein_dataset_id', 'protein_file_id', 'prepared_spec', 'prepared_receptor_id', 'site', 'generation_reference', 'valid_structure_selection', 'prepared_context', 'protein_context_id'])

export function requirementKind(requirement: string, fields: ClarificationField[] = []) {
  const field = fields.find(item => item.requirement === requirement)
  if (field) return field.type
  if (structureIds.has(requirement)) return 'structure'
  if (requirement === 'delete_edit_spec_id') return 'delete'
  if (requirement === 'count' || requirement === 'num_molecules' || requirement === 'target_num_molecules') return 'count'
  if (requirement === 'engine' || requirement === 'generator') return 'engine'
  if (['postprocessing', 'preparation_defaults', 'confirmation'].includes(requirement)) return 'confirmation'
  return 'text'
}

export const isStructuralRequirement = (requirement: string, fields: ClarificationField[] = []) => requirementKind(requirement, fields) === 'structure'

export function clarificationRequirements(requirements: string[], metadata: ClarificationField[] = []) {
  return requirements.filter(requirement => !isStructuralRequirement(requirement, metadata))
}

export function candidateResultRoute(set: { postprocessing_job_id?: string }) {
  return set.postprocessing_job_id ? { path: '/postprocessing/results', query: { job_id: set.postprocessing_job_id } } : null
}

export function proteinAttachmentName(request: AgentSessionTurn['request'], datasets: BackendDataset[]) {
  const datasetId = request.attachments.protein_dataset_id
  const dataset = datasets.find(item => item.id === datasetId)
  if (!dataset) return datasetId
  const fileId = request.values?.protein_file_id
  if (fileId) return dataset.files.find(file => file.id === fileId)?.original_filename || datasetId
  const files = dataset.files.length === 1 ? dataset.files : dataset.files.filter(file => file.file_role === 'source_structure')
  return files.length === 1 ? files[0].original_filename : datasetId
}

export function taskPlanMode(plan: AgentSessionState['task_plan'], blocked: boolean, edit?: AgentSessionState['pending_edit' | 'staged_edit']) {
  if (!plan || plan.state === 'canceled') return 'hidden'
  return blocked || edit || ['completed', 'partial'].includes(plan.state) ? 'readonly' : 'active'
}

type Options = Record<string, AgentEngineOption>
type Bounds = { min?: number; max?: number }

export function engineEnabled(option?: AgentEngineOption) {
  return option?.enabled === true && option.status !== 'incompatible'
}

export function engineHint(option: AgentEngineOption | undefined, locale: string) {
  const zh = locale.startsWith('zh')
  const unavailable = zh ? '当前不可用' : 'Unavailable'
  const limited = zh ? '部分支持' : 'Limited support'
  const unknown = zh ? '兼容性未知' : 'Compatibility unknown'
  switch (option?.reason_code) {
    case 'reference_required': return zh ? '需要参考配体' : 'Reference ligand required'
    case 'independent_seed': return zh ? '使用单独提供的种子配体' : 'Uses a separately supplied seed ligand'
    case 'unavailable': return unavailable
    case 'limited': return limited
    case 'unknown': return unknown
  }
  if (!engineEnabled(option)) return unavailable
  if (option?.status === 'limited') return limited
  if (option?.status === 'unknown') return unknown
  return ''
}

export function countHint(range: ReturnType<typeof countRange>, locale: string) {
  const bounds = range.max == null ? `≥ ${range.min}` : `${range.min}–${range.max}`
  return locale.startsWith('zh') ? `请输入整数（${bounds}）` : `Enter an integer (${bounds})`
}

export function defaultGenerator(options: Options) {
  return Object.keys(options).find(key => engineEnabled(options[key]) && options[key].status !== 'unknown') || ''
}

export function clarificationOptions(fields: ClarificationField[], fallback?: Options) {
  return fields.find(field => field.type === 'engine' && field.engines)?.engines
    ?? fields.find(field => field.type === 'count' && field.engines)?.engines ?? fallback
}

export function countRange(option?: Bounds, fallback?: Bounds) {
  return { min: option?.min ?? fallback?.min ?? 1, max: option?.max ?? fallback?.max }
}

export function editorRange(engine: string, options: Options, objectives: readonly { metric: string }[]) {
  const legacyMax = generationCountLimit(engine, objectives)
  const bounds = countRange(options[engine], { max: legacyMax })
  // A selected objective can impose a tighter limit than the model alone.
  if (legacyMax < generationCountLimit(engine)) bounds.max = Math.min(bounds.max ?? legacyMax, legacyMax)
  return bounds
}

export function validCount(value: unknown, { min, max }: ReturnType<typeof countRange>) {
  return (typeof value === 'number' || typeof value === 'string' && !!value.trim())
    && Number.isSafeInteger(Number(value)) && Number(value) >= min && (max == null || Number(value) <= max)
}

// A count-only question may refer to an engine already chosen in a pending edit.
export function questionFields(session: AgentSessionState, options = session.engine_options): ClarificationField[] {
  const fields: ClarificationField[] = session.pending_clarification_fields ?? clarificationTurnFor(session)?.response.clarification_fields ?? []
  if (session.pending_requirements.some(key => requirementKind(key, fields) === 'engine')) return fields
  const preferences = session.workflow_preferences?.generation as { engine?: string } | undefined
  const engine = stagedEdit(session)?.settings.engine ?? preferences?.engine ?? session.task_plan?.definition?.workflow?.generator
  if (typeof engine !== 'string' || !engine) return fields
  const result = [...fields]
  for (const requirement of session.pending_requirements) {
    if (requirementKind(requirement, fields) !== 'count') continue
    const index = result.findIndex(field => field.requirement === requirement)
    const field = result[index] ?? { requirement, id: requirement, type: 'count' }
    const option = (field.engines ?? options)?.[engine]
    result[index < 0 ? result.length : index] = { ...field, min: field.min ?? option?.min,
      max: field.max ?? option?.max ?? generationCountLimit(engine) }
  }
  return result
}

export function answerRange(requirement: string, fields: ClarificationField[], answers: Record<string, ClarificationAnswer>, options?: Options) {
  const field = fields.find(item => item.requirement === requirement)
  const key = fields.find(item => item.type === 'engine')?.requirement ?? 'engine'
  const engine = String(answers[key] ?? answers.generator ?? '')
  const option = (field?.engines ?? clarificationOptions(fields, options))?.[engine]
  return countRange(option, { min: field?.min, max: field?.max ?? generationCountLimit(engine) })
}

export function retainedAnswers(previous: AgentSessionState, next: AgentSessionState, answers: Record<string, ClarificationAnswer>) {
  const source = clarificationSource(previous)
  if (!source || source !== clarificationSource(next) || previous.id !== next.id || previous.research_task_id !== next.research_task_id
    || previous.staged_edit && previous.input_revision !== next.input_revision
    || (previous.task_plan_version ?? previous.task_plan?.version) !== (next.task_plan_version ?? next.task_plan?.version)
    || next.research_task_state === 'blocked' || stagedEdit(previous)?.proposal_id !== stagedEdit(next)?.proposal_id
    || stagedEdit(previous)?.version !== stagedEdit(next)?.version) return {}
  const oldFields = questionFields(previous)
  const fields = questionFields(next)
  return Object.fromEntries(Object.entries(answers).filter(([key, value]) =>
    previous.pending_requirements.includes(key) && next.pending_requirements.includes(key)
    && requirementKind(key, fields) === requirementKind(key, oldFields)
    && validRequirementAnswer(key, value, false, false, fields, answers, next.engine_options)))
}

export function replacementInput(session: AgentSessionState) {
  const turn = session.turns[session.turns.length - 1]
  if (!turn || session.research_task_state !== 'allowed' || !session.research_task_id || turn.research_task_id !== session.research_task_id
    || ['preparing', 'executing', 'analyzing', 'cancel_requested', 'canceled', 'archived'].includes(session.phase)
    || session.turns.some(item => ['queued', 'running'].includes(item.status))
    || turn.intent !== 'auto' || !['completed', 'needs_input'].includes(turn.status)
    || turn.response.attachment_mode !== 'preview' || turn.response.safety_decision !== 'allow'
    || turn.response.error_code || turn.response.review_pending || !Number.isInteger(turn.request?.base_revision)
    || turn.request.base_revision !== session.input_revision
    || (turn.response.input_revision != null && turn.response.input_revision !== session.input_revision)
    || (turn.response.task_plan_version != null && turn.response.task_plan_version !== (session.task_plan_version ?? session.task_plan?.version ?? 0))) return null
  const assets = turn.request.attachments
  const roles = ['protein_dataset_id', 'protein_context_id', 'prepared_receptor_id', 'ligand_dataset_id']
  if (!roles.some(key => session.assets[key]) || !assets || !Object.keys(assets).length
    || Object.keys(assets).some(key => !roles.includes(key) || typeof assets[key] !== 'string' || !assets[key])
    || ((assets.protein_context_id || assets.prepared_receptor_id) && Object.keys(assets).length !== 1)
    || (session.assets.protein_context_id && assets.ligand_dataset_id && !assets.protein_dataset_id)) return null
  return { turnId: turn.id, revision: session.input_revision, assets: { ...assets },
    fileId: assets.protein_dataset_id ? turn.request.values?.protein_file_id : undefined }
}

export function commandKey(session: AgentSessionState, command: Record<string, unknown>) {
  return JSON.stringify([session.id, session.research_task_id, command])
}

export function validRequirementAnswer(requirement: string, answer: ClarificationAnswer = '', editReady = false, contextReady = false,
  fields: ClarificationField[] = [], answers: Record<string, ClarificationAnswer> = {}, options?: Options) {
  const kind = requirementKind(requirement, fields)
  if (kind === 'confirmation') return typeof answer === 'boolean'
  if (kind === 'delete') return editReady
  if (kind === 'structure') return contextReady
  if (kind === 'count') return validCount(answer, answerRange(requirement, fields, answers, options))
  if (kind === 'engine') {
    const engines = clarificationOptions(fields, options)
    return typeof answer === 'string' && (engines ? engineEnabled(engines[answer]) : !!answer.trim())
  }
  return Boolean(String(answer).trim())
}

export function stagedControls(session: AgentSessionState): Record<string, ClarificationAnswer | null> {
  const edit = session.staged_edit
  if (!edit?.controls || session.clarification_mode === 'answer' || !currentEdit(session)) return {}
  return Object.fromEntries(Object.entries(edit.controls).filter(([key]) =>
    ['engine', 'num_molecules', 'postprocessing'].includes(key)))
}

export function answerKeys(requirements: string[], answers: Record<string, ClarificationAnswer>,
  current: Record<string, ClarificationAnswer | null> = {}) {
  return requirements.filter(key => {
    const value = answers[key]
    if (value == null || typeof value === 'string' && !value.trim()) return false
    return (key === 'num_molecules' ? Number(value) : value) !== current[key]
  })
}

export function cardMode(session: AgentSessionState, valid: boolean, staged = false, hasText = false) {
  const mode = session.clarification_mode
  if (session.research_task_state === 'blocked' || mode === 'blocked'
    || ['locked', 'blocked', 'cancel_requested', 'canceled', 'archived'].includes(session.phase)) return 'blocked'
  if (mode === 'busy' || session.turns.some(turn => ['queued', 'running'].includes(turn.status))
    || ['preparing', 'executing', 'analyzing'].includes(session.phase)) return 'busy'
  const source = clarificationSource(session)
  const turn = session.turns.find(item => item.id === source)
  if (!source || (!staged && !session.pending_requirements.length)
    || (staged || stagedEdit(session)) && !currentEdit(session)
    || turn && (turn.research_task_id !== session.research_task_id || turn.response.safety_decision === 'refuse'
      || (!staged && turn.status !== 'needs_input')
      || (turn.response.input_revision != null && turn.response.input_revision !== session.input_revision)
      || (turn.response.task_plan_version != null && turn.response.task_plan_version !== (session.task_plan_version ?? session.task_plan?.version ?? 0)))) return 'stale'
  if (mode === 'answer' && !hasText && valid) return 'blocked'
  if (!valid) return 'missing'
  if (hasText) return 'answer'
  return mode === 'review' || session.approval_requires_review || session.research_task_state === 'unassessed' ? 'review' : 'save'
}

export type CardMode = ReturnType<typeof cardMode>
export function cardReady(mode: CardMode) {
  return mode === 'save' || mode === 'review' || mode === 'answer'
}

export function canOpenEditor(session: AgentSessionState) {
  return session.research_task_state !== 'blocked' && session.clarification_mode !== 'blocked'
    && session.clarification_mode !== 'busy' && session.clarification_mode !== 'review' && session.clarification_mode !== 'answer'
    && !session.approval_requires_review && session.research_task_state !== 'unassessed'
    && !['locked', 'blocked', 'preparing', 'executing', 'analyzing', 'cancel_requested', 'canceled', 'archived'].includes(session.phase)
    && !session.turns.some(turn => ['queued', 'running'].includes(turn.status))
}

export function clarificationSubmission(
  session: AgentSessionState, sourceTurnId: string, requestId: string, requirements: string[],
  answers: Record<string, ClarificationAnswer>, fields: ClarificationField[], edit?: { id: string }, staged = false,
): ClarificationSubmission {
  const current = staged ? stagedControls(session) : {}
  const entries = answerKeys(staged ? Object.keys(current) : requirements, answers, current).map(requirement => {
    const kind = requirementKind(requirement, fields)
    const value = answers[requirement]
    if (kind === 'delete') return [requirement, edit?.id]
    if (kind === 'count') return [requirement, Number(value)]
    return [requirement, typeof value === 'string' ? value.trim() : value]
  })
  return {
    ...(cardMode(session, true, staged, entries.some(([key]) => requirementKind(String(key), fields) === 'text')) === 'review'
      ? { review_before_save: true } : {}),
    ...(staged ? { staged_proposal_id: session.staged_edit?.proposal_id ?? 'unsigned' } : {}),
    source_turn_id: sourceTurnId, request_id: requestId, answers: Object.fromEntries(entries),
    input_revision: session.input_revision, task_plan_version: session.task_plan_version ?? session.task_plan?.version ?? 0,
  }
}

export function proposalTurnId(proposal: AgentSessionState['proposals'][number], turns: AgentSessionState['turns']) {
  const linked = [...turns].reverse().find(({ response }) =>
    response.proposal_id === proposal.id && response.commit_outcome?.card_changed !== false && !response.reused && !response.noop && !response.error_code
    && !['reused', 'noop', 'blocked', 'error'].includes(response.commit_outcome?.outcome ?? response.outcome)
    && (response.commit_outcome?.outcome !== 'needs_input' || response.commit_outcome.card_changed))
  if (linked) return linked.id
  const origin = turns.find(turn => turn.id === proposal.turn_id)
  // Workflow drafts may be superseded by a stage proposal in the same turn.
  if (origin?.response.proposal_id && origin.response.proposal_id !== proposal.id) return ''
  return origin?.id || ''
}

type Proposal = AgentSessionState['proposals'][number]

export type EditIntent = 'discard_edit' | 'clear_draft' | 'finish_edit'

export function stagedEdit(session: AgentSessionState) {
  return session.staged_edit ?? session.pending_edit
}

function currentEdit(session: AgentSessionState) {
  const edit = stagedEdit(session)
  if (!edit?.source_turn_id || edit.source_turn_id !== clarificationSource(session)
    || session.research_task_state === 'blocked'
    || ['locked', 'preparing', 'executing', 'analyzing', 'blocked', 'canceled', 'cancel_requested', 'archived'].includes(session.phase)
    || edit.version !== (session.task_plan_version ?? session.task_plan?.version ?? 0)
    || session.staged_edit && session.staged_edit.input_revision !== session.input_revision) return undefined
  if (edit.proposal_id) {
    if (session.task_plan?.proposal_id !== edit.proposal_id || session.task_plan.state !== 'awaiting_approval'
      || session.task_plan.version !== edit.version) return undefined
  } else if (session.proposals.some(item => item.status === 'pending' && !('historyOnly' in item))) return undefined
  return edit
}

export function editActions(session: AgentSessionState): EditIntent[] {
  const edit = currentEdit(session)
  if (!edit || session.clarification_mode && !['save', 'review'].includes(session.clarification_mode)) return []
  if (session.clarification_mode === 'review') return edit.proposal_id ? ['discard_edit'] : []
  if (session.approval_requires_review || session.research_task_state === 'unassessed') return edit.proposal_id ? ['discard_edit'] : []
  const actions: EditIntent[] = [edit.proposal_id ? 'discard_edit' : 'clear_draft']
  if (session.staged_edit?.held && !session.pending_requirements.length) actions.unshift('finish_edit')
  return actions
}

export function stagedSettings(session: AgentSessionState, locale: string) {
  const edit = stagedEdit(session)
  if (!edit) return ''
  if (!edit.proposal_id) return editSettings(edit.settings, locale)
  const plan = session.task_plan
  if (plan?.proposal_id !== edit.proposal_id || plan.version !== edit.version) return ''
  const workflow = plan.definition?.workflow
  const generation = workflow?.generation
  const before: Record<string, unknown> = {
    count: generation?.target_num_molecules ?? generation?.num_molecules,
    engine: generation?.engine ?? workflow?.generator, postprocessing: workflow?.postprocessing?.enabled,
    prefilters: workflow?.postprocessing?.prefilters,
    ranking: session.proposals.find(item => item.id === edit.proposal_id && item.kind === 'task_plan'
      && proposalMode(session, item) === 'readonly')?.payload.selection ?? workflow?.selection,
  }
  const zh = locale.startsWith('zh')
  return settingChanges(edit.settings, before, zh)
}

function settingChanges(settings: Record<string, unknown>, before: Record<string, unknown>, zh: boolean) {
  const values = { ...settings }
  if ('prefilters' in values && !('postprocessing' in values) && before.postprocessing != null)
    values.postprocessing = before.postprocessing
  return Object.entries(values).map(([key, value]) => {
    if (key === 'prefilters' && Array.isArray(value) && Array.isArray(before.prefilters)) {
      const operators: Record<string, string> = { gt: '>', gte: '≥', lt: '<', lte: '≤', eq: '=' }
      const original = before.prefilters
      const changes = value.map(rule => {
        const prior = original.find(item => item.metric === rule.metric && item.op === rule.op)
        if (prior && prior.value === rule.value) return ''
        const metric = rule.metric === 'molecular_weight' ? 'MW' : rule.metric
        return metric + ' ' + (operators[rule.op] || rule.op) + ' ' + (prior ? prior.value + ' → ' : '') + rule.value
      }).filter(Boolean)
      if (changes.length && original.every(item => value.some(rule => item.metric === rule.metric && item.op === rule.op)))
        return changes.join(', ')
    }
    const old = before[key]
    return fieldLabel(key, zh) + (old == null ? ' = ' : ' ' + displayValue(old, zh) + ' → ') + displayValue(value, zh)
  }).join(' · ')
}

export function turnProgress(turn: AgentSessionTurn | undefined, offline: boolean) {
  if (offline) return 'offline'
  if (!turn || turn.status !== 'running') return turn?.status
  const steps = turn.response.tools || []
  for (let i = steps.length - 1; i >= 0; i--) {
    if (steps[i].status === 'running') return steps[i].tool
  }
  return steps.at(-1)?.status === 'failed' ? 'failed' : 'waiting'
}

export function editExpired(error: any) {
  return error?.response?.status === 409 || ['EDIT_CHANGED', 'INPUT_CHANGED', 'PLAN_CHANGED', 'CLARIFICATION_CHANGED',
    'ACTION_STALE'].includes(error?.response?.data?.detail?.error_code ?? error?.error_code ?? error?.message)
}

export function canSendCommand(session: AgentSessionState, operation: string) {
  if (operation === 'cancel') return true
  if ((session.approval_requires_review || session.clarification_mode === 'review' || session.clarification_mode === 'blocked')
    && ['approve', 'approve_task_plan', 'patch_task_plan'].includes(operation)) return false
  return session.research_task_state !== 'blocked' && (!stagedEdit(session) || operation === 'bind')
}

// Only the current snapshot can authorize a proposal, even if history still says "pending".
export function mergeProposals(history: Proposal[], current: Proposal[]) {
  const ids = new Set(current.map(item => item.id))
  const earlier = history.filter(item => !ids.has(item.id)).map(item => ({ ...item, historyOnly: true }))
  return [...earlier, ...current]
}

export function selectionCardKey(session: AgentSessionState, proposal: Proposal) {
  return JSON.stringify([session.id, proposal.research_task_id, proposal.payload.postprocessing_job_id || proposal.id])
}

export function proposalMode(session: AgentSessionState, proposal: Proposal) {
  const current = session.proposals.find(item => item.id === proposal.id)
  if (session.research_task_state === 'blocked' || current?.status !== 'pending' || 'historyOnly' in current
    || proposal.status !== 'pending' || proposal.kind !== current.kind
    || (current.research_task_id ?? null) !== (session.research_task_id ?? null)
    || current.action_hash !== proposal.action_hash
    || (current.kind === 'task_plan' && (current.id !== session.task_plan?.proposal_id
      || session.task_plan?.state !== 'awaiting_approval'
      || (session.task_plan_version != null && session.task_plan.version !== session.task_plan_version)))) return 'history'
  if (current.kind === 'selection') {
    const key = selectionCardKey(session, current)
    const latest = [...session.proposals].reverse().find(item => item.kind === 'selection' && selectionCardKey(session, item) === key)
    if (latest !== current || session.candidate_sets?.some(set => set.proposal_id === current.id)) return 'history'
  }
  // The signed card can predate the saved answers. Keep it visible without making it actionable.
  if (session.approval_requires_review && current.kind === 'task_plan') return 'readonly'
  if (stagedEdit(session)?.proposal_id === current.id) return 'readonly'
  const revision = proposal.input_revision ?? proposal.payload.input_revision
  if (revision !== (current.input_revision ?? current.payload.input_revision)
    || (revision != null && revision !== session.input_revision)) return 'history'
  return stagedEdit(session) ? 'readonly' : 'active'
}

export function clarificationTurnFor(session: AgentSessionState) {
  if (session.research_task_state === 'blocked') return
  const source = session.pending_clarification_turn_id || stagedEdit(session)?.source_turn_id
  return [...session.turns].reverse().find(turn => turn.status === 'needs_input' && (!source || turn.id === source)
    && (turn.research_task_id ?? null) === (session.research_task_id ?? null) && turn.response.safety_decision !== 'refuse')
}

export function clarificationSource(session: AgentSessionState) {
  if (session.clarification_mode && session.pending_clarification_turn_id === null && session.pending_requirements.length) return undefined
  return session.pending_clarification_turn_id || stagedEdit(session)?.source_turn_id || clarificationTurnFor(session)?.id
}

export function answerScope(session: AgentSessionState) {
  const edit = stagedEdit(session)
  return JSON.stringify([session.id, session.research_task_id, clarificationSource(session),
    edit ? [edit.proposal_id, edit.version, edit.source_turn_id] : [session.input_revision, session.task_plan_version]])
}

export function discardScope(session: AgentSessionState, intent: EditIntent = 'discard_edit') {
  const scope = [answerScope(session), session.input_revision]
  // Preserve IDs already stored by older clients for discard.
  return JSON.stringify(intent === 'discard_edit' ? scope : [...scope, intent])
}

export function discardEditRequest(session: AgentSessionState, requestId: string, intent: EditIntent = 'discard_edit') {
  if (!editActions(session).includes(intent)) return null
  return { intent, client_request_id: requestId, base_revision: session.input_revision,
    edit_source_turn_id: stagedEdit(session)!.source_turn_id }
}

export function turnRequestState(session: AgentSessionState, request: Record<string, any>) {
  if (session.turns.some(turn => turn.client_request_id === request.client_request_id)) return 'recorded'
  if (request.clarification_submission) {
    const state = editRequestState(session, request)
    if (state !== 'retry') return state
    const staged = request.clarification_submission.staged_proposal_id != null
    const options = (staged && session.staged_edit?.engine_options) || session.engine_options
    const fields = staged ? [] : questionFields(session)
    const answers = request.clarification_submission.answers
    if (request.intent !== 'clarification' || request.clarification_submission.request_id !== request.client_request_id
      || request.clarification_submission.input_revision !== session.input_revision || !answers) return 'stale'
    const current: Record<string, ClarificationAnswer | null> = staged ? stagedControls(session) : {}
    const keys = answerKeys(staged ? Object.keys(current) : clarificationRequirements(session.pending_requirements, fields), answers, current)
    const values = { ...answers }
    if (current.engine && !values.engine) values.engine = current.engine
    if (!keys.length || keys.length !== Object.keys(answers).length || !keys.every(key =>
      requirementKind(key, fields) === 'delete' ? !!answers[key] && answers[key] === session.confirmed_fields.delete_edit_spec_id?.value
        : validRequirementAnswer(key, answers[key], false, false, fields, values, options))) return 'stale'
    const mode = cardMode(session, true, staged, keys.some(key => requirementKind(key, fields) === 'text'))
    if (mode === 'busy') return 'wait'
    if (!cardReady(mode) || (mode === 'review') !== Boolean(request.clarification_submission.review_before_save)) return 'stale'
    return 'retry'
  }
  if (!['auto', 'new_task'].includes(request.intent) || request.base_revision !== session.input_revision
    || (session.research_task_state === 'blocked' && request.intent !== 'new_task')) return 'stale'
  return session.turns.some(turn => ['queued', 'running'].includes(turn.status)) ? 'wait' : 'retry'
}

export function editRequestState(session: AgentSessionState, request: Record<string, any>, scope?: string) {
  if (session.turns.some(turn => turn.client_request_id === request.client_request_id)) return 'recorded'
  if (session.research_task_state === 'blocked' || request.base_revision !== session.input_revision) return 'stale'
  if (request.edit_source_turn_id) {
    if (scope !== discardScope(session, request.intent) || !editActions(session).includes(request.intent) ||
      request.edit_source_turn_id !== stagedEdit(session)?.source_turn_id) return 'stale'
  } else {
    const submission = request.clarification_submission
    if (!submission || submission.source_turn_id !== clarificationSource(session)
      || submission.task_plan_version !== (session.task_plan_version ?? session.task_plan?.version ?? 0)) return 'stale'
    if (submission.staged_proposal_id != null) {
      if (!Object.keys(stagedControls(session)).length ||
        submission.staged_proposal_id !== (session.staged_edit?.proposal_id ?? 'unsigned')) return 'stale'
    } else if (!session.pending_requirements.length) return 'stale'
  }
  return session.turns.some(turn => ['queued', 'running'].includes(turn.status)) ? 'wait' : 'retry'
}

function fieldLabel(field: string, zh: boolean) {
  const name = field.split('.').pop()!
  const labels: Record<string, string> = {
    research_paradigm: zh ? '研究方式' : 'Research approach', count: zh ? '数量' : 'Count', num_molecules: zh ? '分子数量' : 'Molecule count',
    target_num_molecules: zh ? '目标数量' : 'Target count', engine: zh ? '模型' : 'Model',
    postprocessing: zh ? '后处理' : 'Postprocessing', prefilters: zh ? '预筛条件' : 'Prefilters',
    ranking: zh ? '排序' : 'Ranking', sort_by: zh ? '排序指标' : 'Sort metric',
    descending: zh ? '降序' : 'Descending', top_k: zh ? '保留数量' : 'Keep count',
    selected_count: zh ? '入选数量' : 'Selected', site_request: zh ? '位点' : 'Site',
  }
  return Object.prototype.hasOwnProperty.call(labels, name) ? labels[name] : field
}

function displayValue(value: unknown, zh: boolean): string {
  if (value == null) return '—'
  if (typeof value === 'boolean') return zh ? (value ? '是' : '否') : (value ? 'Yes' : 'No')
  if (typeof value !== 'object') return String(value)
  return JSON.stringify(value)
}

export function editSettings(settings: Record<string, unknown>, locale: string) {
  const zh = locale.startsWith('zh')
  return Object.entries(settings).map(([key, value]) => fieldLabel(key, zh) + ' = ' + displayValue(value, zh)).join(' · ')
}

export function commitFeedback(turn: AgentSessionTurn, locale: string) {
  const { response, status } = turn
  const commit = response.commit_outcome
  if (!commit || !Number.isInteger(commit.version) || commit.error_code || response.error_code ||
    response.safety_decision === 'refuse' || response.review_pending || response.stopped_by_user ||
    turn.trigger || response.results || response.result_queries?.length) return null

  const { outcome, operation, version, pending_settings: settings } = commit
  const zh = locale.startsWith('zh')
  const pending = status === 'running' && response.explanation_status === 'pending'
  const body = response.reply_body ?? response.message ?? ''
  if (operation === 'read_only') return null
  const saved = commit.card_changed === false && settings && Object.keys(settings).length > 0
  if (saved && (pending || status === 'completed') && ['updated', 'noop'].includes(outcome)) {
    const staged = operation === 'hold'
    const title = staged ? (zh ? '已暂存，未批准执行' : 'Staged · not approved') : (zh ? '设置已暂存' : 'Draft settings saved')
    return { title, changes: staged ? settingChanges(settings, commit.card_summary || {}, zh) : editSettings(settings, locale),
      message: pending ? '' : response.reply_body ?? response.explanation ?? '' }
  }
  const question = outcome === 'needs_input' && status === 'needs_input'
  if (question && !commit.card_changed && settings && Object.keys(settings).length) {
    return {
      title: (zh ? '修改已暂存，待补充信息' : 'Changes saved, awaiting input') + ' · v' + version,
      changes: settingChanges(settings, commit.card_summary || {}, zh),
      message: body,
    }
  }
  if (question && !commit.card_changed) return null
  if (!question && ((!pending && status !== 'completed') || response.missing_requirements?.length || commit.missing_requirements?.length)) return null
  if (!response.proposal_id || !['modify', 'task_plan', 'clarification', 'selection', 'plan', 'prepare', 'prepare_postprocessing', 'keep_current'].includes(operation)) return null
  const selection = operation === 'selection' || commit.card_summary?.stage === 'selection'
  const updated = selection ? (zh ? '筛选方案已更新' : 'Selection updated') : (zh ? '方案已更新' : 'Plan updated')
  let title: string
  if (outcome === 'reused') title = zh ? '沿用原方案' : 'Existing plan retained'
  else if (outcome === 'noop') title = zh ? '方案未变' : 'Plan unchanged'
  else if (commit.card_changed === false) return null
  else if (outcome === 'created') title = selection ? (zh ? '已生成筛选方案' : 'Selection proposed') : (zh ? '已创建方案' : 'Plan created')
  else if (outcome === 'updated' || question) title = updated
  else return null

  const changes = (response.diff || []).map(({ field, before, after }) => {
    const label = fieldLabel(field, zh)
    return label + ' ' + (before == null ? '' : displayValue(before, zh) + ' → ') + displayValue(after, zh)
  })
  const fields = changes.length ? changes : (commit.changed_fields || []).map(field => fieldLabel(field, zh))
  return {
    title: title + ' · v' + version,
    changes: ['noop', 'reused'].includes(outcome) ? '' : fields.join(' · '),
    message: pending ? '' : question ? body : response.reply_body ?? response.explanation?.trim() ?? '',
  }
}
