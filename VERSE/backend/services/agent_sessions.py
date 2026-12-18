"""Persistent Agent turns and approved actions; model calls never own this transaction."""
from __future__ import annotations

from copy import deepcopy
from backend.services.jobs import delete_reference_path, optimization_seed_source

from typing import get_args

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.agent.language import ENGINE_NAMES, interface_text, selection_summary, stage_goal, session_text, session_interface_language, turn_text
from backend import schemas
from backend.workflows.contracts import digest
from backend.agent.session_schemas import AssetField, ScientificField, StructureField, SelectionSpec, SessionTurnRequest
from backend.agent.schemas import ResultSelection, WorkflowPlan, calculate_plan_hash
from backend.agent.facts import default_count
from backend.agent.plan_state import (active_state, engine_question,
    merge_parameters, workflow_parameters)
from backend.agent.runner import Budget
from backend.models import AgentSession, AgentTurn, ActionProposal, CandidateSet, Dataset, DatasetFile, EditSession, Job, ResearchTask, WorkflowRun, WorkflowStep, WorkflowPlanningRequest
from backend.services import protein_contexts
from backend.services.jobs import (get_owned_dataset, get_dataset_files, get_owned_job,
    create_protein_preparation_job, validate_protein_context_for_generation,
    create_postprocessing_job, resolve_job_artifact, DomainValidationError, ResourceNotFound)
from backend.services.results import ResultServiceError, load_tarpass_results
from backend.services.workflows import (WorkflowError, POSTPROCESSING_APPROVAL_PROTOCOL_VERSION,
    owned_workflow, workflow_status_dict, workflow_steps, approve_workflow, cancel_workflow)
from backend.utils import utcnow
from genova_runtime.pdb2pqr_compat import file_sha256
from genova_runtime.generation_settings import generation_settings
from genova_runtime.epso_objectives import validate_parameters
from tarpass.filters import METRICS




def owned_session(db, session_id, user_id, *, lock=False):
    stmt = select(AgentSession).where(AgentSession.id == session_id, AgentSession.owner_user_id == user_id)
    row = db.scalar(stmt.with_for_update() if lock else stmt)
    if row is None:
        raise WorkflowError("RESOURCE_NOT_FOUND", "Agent session not found", 404)
    return row


def session_values(session):
    return {key: value["value"] for key, value in session.confirmed_fields.items()}


def postprocessing_operation(db, session):
    run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
    steps = {step.step_key: step for step in workflow_steps(db, run.id)}
    if steps["generation"].status == "succeeded" and steps["postprocessing"].status != "failed":
        return "prepare_postprocessing"
    return "retry_postprocessing"


def record_postprocessing_choice(db, session, turn, choice, evidence):
    if choice not in {"run", "skip"} or not evidence:
        raise WorkflowError("INVALID_INPUT", "A postprocessing choice requires exact user evidence", 422)
    task = db.scalar(select(ResearchTask).where(
        ResearchTask.id == session.research_task_id,
        ResearchTask.owner_user_id == session.owner_user_id,
    ).with_for_update())
    if task is None:
        raise WorkflowError("RESOURCE_NOT_FOUND", "Research task not found", 404)
    preferences = deepcopy(task.workflow_preferences or {})
    preferences["postprocessing"] = {
        **preferences.get('postprocessing', {}),
        "choice": choice,
        "evidence": evidence[:4000],
        "turn_id": str(turn.id),
        "updated_at": utcnow().isoformat(),
    }
    preferences['research_requirements'] = merge_parameters(preferences.get('research_requirements'),
        {'postprocessing_enabled': choice == 'run'})
    preferences['research_requirements'].pop('postprocessing_deferred', None)
    task.workflow_preferences = preferences
    turn.audit = {**(turn.audit or {}), "postprocessing_choice": preferences["postprocessing"]}
    db.flush()
    return preferences["postprocessing"]


def pending_clarification_fields(db, session):
    if not session.pending_requirements:
        return []
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    staged = staged_edit(db, session, task) if task else None
    return _pending_clarification(db, session, (task.task_plan or {}).get('version', 0) if task else 0,
        edit_source=staged['source_turn_id'] if staged else None)[1]


def _pending_clarification(db, session, version=None, *, edit_source=None):
    from backend.agent.clarification import issued_purpose, presentation_fields
    from backend.agent.session_schemas import CLARIFICATION_ALIASES
    requirements = session.pending_requirements or []
    source = None
    known = []
    required = set(requirements)
    unresolved = required.copy()
    if unresolved:
        turns = db.scalars(select(AgentTurn).where(AgentTurn.session_id == session.id, AgentTurn.research_task_id == session.research_task_id,
            AgentTurn.status == "needs_input").order_by(AgentTurn.created_at.desc(), AgentTurn.id.desc()))
        for turn in turns:
            if ((getattr(turn, 'audit', None) or {}).get('retained_questions')
                    or turn.response.get('safety_decision') == 'refuse'):
                continue
            purpose = issued_purpose(turn)
            if purpose and purpose not in required:
                continue
            if edit_source and str(turn.id) != edit_source and not purpose:
                continue
            if (turn.response.get('input_revision', session.input_revision) != session.input_revision or
                    version is not None and turn.response.get('task_plan_version', version) != version):
                continue
            issued = turn.response.get("missing_requirements", [])
            matching = unresolved.intersection(issued)
            if source is None and required.issubset(issued):
                source = str(turn.id)
            saved = [field for field in turn.response.get('clarification_fields', [])
                     if field['requirement'] in matching and field['id'] in CLARIFICATION_ALIASES]
            known.extend(saved)
            unresolved -= {field['requirement'] for field in saved}
            if source and not unresolved:
                break
    return source, presentation_fields(requirements, known)


def pending_edit(db, session, task):
    from backend.agent.plan_state import workflow_requirements
    from backend.services.task_plans import edit_binding
    binding = edit_binding(task)
    if (not binding or binding['input_revision'] != session.input_revision
            or session.phase in {'canceled', 'cancel_requested', 'archived'} or task.state == 'blocked'):
        return None
    proposal = db.get(ActionProposal, uuid.UUID(binding['proposal_id']))
    active = active_state({'task_plan': task.task_plan})
    if (not proposal or proposal.session_id != session.id or proposal.status != 'pending'
            or proposal.kind != 'task_plan' or not active.matches(proposal)):
        return None
    prefs = task.workflow_preferences
    original = workflow_requirements(active.workflow)
    if 'selection' in proposal.payload:
        original['ranking'] = proposal.payload['selection']
    settings = _staged_settings(session, prefs, original, active.generation.get('engine'))
    return {key: binding[key] for key in ('proposal_id', 'version', 'source_turn_id')} | {'settings': settings}


def _staged_settings(session, prefs, original, previous_engine=None):
    names = {'num_molecules': 'count', 'postprocessing_enabled': 'postprocessing'}
    settings = {names.get(key, key): value for key, value in (prefs.get('research_requirements') or {}).items()
                if key in {'num_molecules', 'postprocessing_enabled', 'research_paradigm', 'prefilters', 'ranking'}
                and value != original.get(key)}
    engine = (prefs.get('generation') or {}).get('engine')
    if engine and engine != previous_engine:
        settings['engine'] = engine
    if prefs.get('site_request') and 'site' in session.pending_requirements:
        settings['site_request'] = prefs['site_request']
    return deepcopy(settings)


def mark_staged_edit(session, task, turn, *, hold=False):
    from backend.services.task_plans import mark_pending_edit
    mark_pending_edit(session, task, turn)
    prefs = task.workflow_preferences or {}
    if hold or prefs.get('_hold_plan'):
        # Keep the unsigned source with the hold so finish_edit and restore_choices remove both.
        marker = True if '_pending_edit' in prefs else {
            'source_turn_id': str(turn.id), 'input_revision': session.input_revision,
            'version': (task.task_plan or {}).get('version', 0)}
        task.workflow_preferences = {**prefs, '_hold_plan': marker}


def staged_edit(db, session, task):
    prefs = task.workflow_preferences or {}
    hold = prefs.get('_hold_plan')
    if '_pending_edit' in prefs:
        edit = pending_edit(db, session, task)
        if edit:
            return {**edit, 'held': bool(hold), 'input_revision': session.input_revision}
        return None
    if (active_state({'task_plan': task.task_plan}).plan or session.active_workflow_id
            or task.state == 'blocked' or session.phase in {'canceled', 'cancel_requested', 'archived'}):
        return None
    version = (task.task_plan or {}).get('version', 0)
    if not hold:
        if (not session.pending_requirements or prefs.get('generation_source') != 'agent_turn'
                or prefs.get('generation_source_version', 0) != version):
            return None
        source, _ = _pending_clarification(db, session, version)
        if not source:
            return None
    elif isinstance(hold, dict):
        if hold['input_revision'] != session.input_revision or hold['version'] != version:
            return None
        source = hold['source_turn_id']
    else:
        # Legacy holds only stored a boolean. Never infer the source from a consultation.
        source = db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session.id,
            AgentTurn.research_task_id == task.id, AgentTurn.status.in_(['completed', 'needs_input']),
            AgentTurn.audit['execution_revision'].as_integer() == session.input_revision,
            (AgentTurn.audit['semantic_intent']['edit_mode'].as_string() == 'hold') |
            (AgentTurn.audit['resolved_intent'].as_string() == 'clarification')
        ).order_by(AgentTurn.created_at.desc(), AgentTurn.id.desc()).limit(1))
        if not source:
            return None
    return {'source_turn_id': str(source), 'version': version, 'input_revision': session.input_revision,
            'proposal_id': None, 'held': bool(hold), 'settings': _staged_settings(session, prefs, {})}


def check_pending_edit(db, session, task, *, required=False):
    """Never rebase an expired edit on a new proposal or a different input revision."""
    if required or {'_pending_edit', '_hold_plan'} & (task.workflow_preferences or {}).keys():
        edit = staged_edit(db, session, task)
        if not edit:
            raise WorkflowError('EDIT_CHANGED', 'The pending edit has expired.', 409)
        if edit['proposal_id']:
            validate_binding(db, db.get(ActionProposal, uuid.UUID(edit['proposal_id'])), session)


def _checked_edit(db, session, task, source_id):
    from backend.agent.research_safety import action_clearance
    if clarification_mode(session, task) not in {'save', 'review'}:
        raise WorkflowError('SAFETY_ASSESSMENT_REQUIRED', 'The current task cannot accept edits.', 409)
    edit = staged_edit(db, session, task)
    if not edit or edit['source_turn_id'] != str(source_id):
        raise WorkflowError('EDIT_CHANGED', 'This edit has expired. Refresh the session.', 409)
    origins = [source_id]
    if edit['proposal_id']:
        proposal = db.get(ActionProposal, uuid.UUID(edit['proposal_id']))
        origins.append(proposal.turn_id)
        # Missing clearance permits undo only if the full signed binding is still intact.
        try:
            validate_binding(db, proposal, session)
        except WorkflowError as exc:
            if not action_clearance(task):
                raise WorkflowError('SAFETY_ASSESSMENT_REQUIRED', 'Cannot verify the original proposal.', 409) from exc
            raise
    elif db.scalar(select(ActionProposal.id).where(ActionProposal.session_id == session.id,
            ActionProposal.status == 'pending').limit(1)):
        raise WorkflowError('EDIT_CHANGED', 'A proposal is already pending.', 409)
    for identity in origins:
        origin = db.get(AgentTurn, identity)
        if (not origin or origin.session_id != session.id or origin.research_task_id != task.id
                or getattr(origin, 'status', 'completed') not in {'completed', 'needs_input'}):
            raise WorkflowError('ACTION_STALE', 'The edit or proposal belongs to another task.', 409)
        response = getattr(origin, 'response', None) or {}
        if identity == source_id and (
                response.get('input_revision', session.input_revision) != session.input_revision
                or response.get('task_plan_version', edit['version']) != edit['version']):
            raise WorkflowError('EDIT_CHANGED', 'The original inputs or plan have changed.', 409)
    return edit


def _staged_controls(state, active):
    """Project only shared settings. Issued questions keep their own controls."""
    from backend.agent.clarification import presentation_fields, question_key
    from backend.agent.count_edit import effective_count
    fields = presentation_fields(state['pending_requirements'], state.get('pending_clarification_fields') or [])
    pending = {question_key(field) for field in fields}
    post = active.requirements.get('postprocessing_enabled')
    if post is None and not active.requirements.get('postprocessing_deferred'):
        post = (active.workflow.get('postprocessing') or {}).get('enabled')
    values = {'engine': active.generation.get('engine'), 'num_molecules': effective_count(active),
              'postprocessing': post}
    return {key: value for key, value in values.items() if key not in pending}


def restore_edit_field(db, session, task, turn, source_id, field):
    """Restore only the requested choice under the same binding as a full discard."""
    from backend.agent.clarification import field_key, issue_fields, question_key
    from backend.agent.count_edit import count_field
    from backend.agent.facts import count_limit
    from backend.agent.plan_state import paradigm, workflow_requirements
    from backend.services.task_plans import edit_binding
    edit = _checked_edit(db, session, task, source_id)
    if not edit['proposal_id']:
        raise WorkflowError('EDIT_CHANGED', 'No original proposal is available.', 409)
    proposal = db.get(ActionProposal, uuid.UUID(edit['proposal_id']))
    workflow = proposal.payload['task_plan'].get('workflow') or {}
    original = edit_binding(task).get('original_choices') or {}
    baseline = {**workflow_requirements(workflow), **original.get('research_requirements', {})}
    if 'selection' in proposal.payload:
        baseline['ranking'] = proposal.payload['selection']
    prefs = deepcopy(task.workflow_preferences)
    requirements = prefs.setdefault('research_requirements', {})
    generation = prefs.setdefault('generation', deepcopy(workflow.get('generation') or {}))
    if field == 'engine':
        generation = deepcopy(original.get('generation') or workflow.get('generation') or {})
        if not generation.get('engine'):
            raise WorkflowError('EDIT_CHANGED', 'The original method is unknown.', 409)
        prefs['generation'] = generation
        requirements['research_paradigm'] = paradigm(generation['engine'])
        if 'seed_source' in original or 'seed_source' in workflow:
            prefs['seed_source'] = deepcopy(original.get('seed_source') or workflow.get('seed_source'))
        else:
            prefs.pop('seed_source', None)
    elif field == 'top_k':
        ranking = requirements.setdefault('ranking', deepcopy(prefs.get('selection') or {}))
        ranking.pop('top_k', None)
        if 'top_k' in (baseline.get('ranking') or {}):
            ranking['top_k'] = baseline['ranking']['top_k']
    elif field in baseline:
        requirements[field] = deepcopy(baseline[field])
    else:
        requirements.pop(field, None)
    if field in {'num_molecules', 'engine'} and generation.get('engine'):
        engine = generation['engine']
        count = requirements.get('num_molecules')
        if count is not None and not 1 <= count <= count_limit(engine, generation):
            raise WorkflowError('INVALID_INPUT', 'The restored settings require a different count.', 422)
        generation.pop(count_field(engine), None)
        if count is not None:
            generation[count_field(engine)] = count
    if field in {'ranking', 'top_k'}:
        prefs['selection'] = deepcopy(requirements.get('ranking') or {})
    if field == 'prefilters':
        from backend.agent.plan_state import stated_requirements
        prefs.setdefault('postprocessing', {})['prefilters'] = deepcopy(requirements.get(field, []))
        if field not in stated_requirements(workflow, original.get('research_requirements') or {}):
            requirements.pop(field, None)
    if field == 'postprocessing_enabled':
        post = prefs.setdefault('postprocessing', {})
        for key in ('choice', 'enabled', 'turn_id', 'updated_at', 'evidence'):
            post.pop(key, None)
        requirements.pop('postprocessing_deferred', None)
        if baseline.get('postprocessing_deferred'):
            requirements.pop(field, None)
            requirements['postprocessing_deferred'] = True
        elif field in requirements:
            post['choice'] = 'run' if requirements[field] else 'skip'
    from backend.agent.preparation import postprocessing_conflict
    from backend.agent.clarification import presentation_fields
    fields = [item for item in pending_clarification_fields(db, session) if question_key(item) != field_key(field)]
    if postprocessing_conflict(requirements) and not any(question_key(item) == 'postprocessing' for item in fields):
        fields.extend(presentation_fields(['postprocessing']))
    task.workflow_preferences = prefs
    if not fields and not edit['held']:
        from backend.services.agent_turns import save_clarification
        db.flush()
        state = snapshot(db, session, model_view=True)
        save_clarification(db, session, task, turn, state, {'choices': {}, 'remaining': [], 'text': {}},
                           turn.audit.get('reply_language'), finish=True)
        return
    mark_staged_edit(session, task, turn)
    turn.status = 'needs_input' if fields else 'completed'
    turn.audit = {**turn.audit, 'resolved_intent': 'restore_field', 'execution_revision': session.input_revision}
    turn.response = {'message': interface_text(turn.audit.get('reply_language'),
        '已恢复指定设置，其他修改仍暂存。', 'The requested setting was restored. Other edits remain pending.')}
    issue_fields(session, turn.response, fields, edit['version'])


def discard_edit(db, session, task, turn, source_id):
    from backend.agent.clarification import issue_fields, presentation_fields
    from backend.services.task_plans import APPROVAL_PHASE, edit_binding, restore_choices
    edit = _checked_edit(db, session, task, source_id)
    if not edit['proposal_id']:
        raise WorkflowError('EDIT_CHANGED', 'There is no original proposal to restore.', 409)
    proposal = db.get(ActionProposal, uuid.UUID(edit['proposal_id']))
    definition = proposal.payload['task_plan']
    workflow = definition.get('workflow') or {}
    original = edit_binding(task).get('original_choices')
    if original is None:
        # Legacy edits have no provenance for defaults. Trust only the signed payload.
        from backend.agent.plan_state import stated_requirements
        original = {key: deepcopy(workflow[key]) for key in ('generation', 'seed_source') if workflow.get(key)}
        original['research_requirements'] = stated_requirements(workflow, {})
        if workflow:
            original['postprocessing'] = {'prefilters': deepcopy(workflow['postprocessing']['prefilters'])}
        if proposal.payload.get('selection'):
            original['selection'] = original['research_requirements']['ranking'] = deepcopy(proposal.payload['selection'])
    prefs = restore_choices(task.workflow_preferences, original)
    task.workflow_preferences = prefs
    fields = presentation_fields(workflow.get('missing_requirements') or [])
    session.phase = APPROVAL_PHASE[definition['stage']]
    turn.status = 'needs_input' if fields else 'completed'
    turn.audit = {**turn.audit, 'resolved_intent': 'discard_edit', 'execution_revision': session.input_revision}
    language = turn.request.get('interface_language') or prefs.get('reply_language')
    turn.response = {'message': interface_text(language, '已放弃暂存的修改，原方案保持不变。',
                                        'Pending edits discarded. The original plan is unchanged.'),
                     'proposal_id': edit['proposal_id'], 'task_plan_version': edit['version'], 'reused': True}
    issue_fields(session, turn.response, fields, edit['version'])


def fingerprint(db, session, payload=None):
    from backend.workflows.commands import design
    from backend.workflows.bindings import snapshot_inputs
    draft = design(db, session)
    if draft.owner_user_id != session.owner_user_id or draft.revision != session.input_revision:
        raise WorkflowError("INPUT_CHANGED", "Draft and session projection versions differ; refresh before approval", 409)
    return snapshot_inputs(db, draft.owner_user_id, draft.assets, draft.values, draft.revision, payload)


def release_card_review(db, turn):
    if not (turn.audit or {}).get('card_scope'):
        return
    task = db.scalar(select(ResearchTask).where(ResearchTask.id == turn.research_task_id)
                     .with_for_update().execution_options(populate_existing=True))
    if task and task.pending_turn_id == turn.id:
        task.pending_turn_id = None
        if task.state == 'unassessed':
            task.assessment = {**{k: v for k, v in task.assessment.items()
                                  if k not in {'pending_id', 'pending_until', 'pending_request'}},
                               'revision': task.revision, 'needs_action_clearance': True}


def interrupt_turn(db, session, turn):
    if turn.audit.get('pending_reply_status'):
        # Persistence finished. A missed reply or expired lease must never replay the action.
        audit = dict(turn.audit)
        turn.status = audit.pop('pending_reply_status')
        if turn.response.get('explanation_status') == 'pending':
            turn.response = {**turn.response, 'explanation_status': 'failed',
                'stream_seq': turn.response['stream_seq'] + 1,
                'tools': [{**step, 'status': 'failed'} if step['status'] == 'running' else step
                          for step in turn.response['tools']]}
        turn.audit = audit
        return
    turn.status = "interrupted"
    release_card_review(db, turn)
    planning = db.scalar(select(WorkflowPlanningRequest).where(
        WorkflowPlanningRequest.owner_user_id == session.owner_user_id,
        WorkflowPlanningRequest.client_request_id == uuid.UUID(turn.audit.get("command_turn_id", str(turn.id))),
    ).with_for_update())
    if planning is not None and planning.status == "planning":
        planning.status = "interrupted"
        planning.last_error = "PLANNING_INTERRUPTED"
        planning.updated_at = utcnow()


def claim_turn(db, session, request: SessionTurnRequest, *, queued=False, defer_insert=False):
    now = utcnow()
    body = request.model_dump(mode="json", exclude={"retry"})
    if body.get("clarification_submission") is None:
        body.pop("clarification_submission", None)
    if body.get("task_plan") is None:
        body.pop("task_plan", None)
    if body.get("interface_language") is None:
        body.pop("interface_language", None)
    # The page language can change between a send and its retry; it is not part of what was asked.
    ignored = {'interface_language'}
    if request.clarification_submission:
        # Both labels are derived from the typed answers and can differ on a replay.
        ignored.update({'message', 'display_message'})
    if request.selection is not None:
        # Hash the same sparse edit that the worker will reload.
        body["selection"] = request.selection.model_dump(mode="json", exclude_unset=True)
    content = {k: v for k, v in body.items() if k not in ignored}
    request_hash = digest(content)
    turns = db.scalars(select(AgentTurn).where(AgentTurn.session_id == session.id,
        (AgentTurn.client_request_id == request.client_request_id) | AgentTurn.status.in_(["running", "queued"]))).all()
    existing = None
    for row in turns:
        if row.status == "running" and row.lease_until.replace(tzinfo=timezone.utc) <= now:
            interrupt_turn(db, session, row)
        if row.client_request_id == request.client_request_id:
            existing = row
    if existing:
        if request.retry and existing.audit.get("resumed_by"):
            raise WorkflowError("TURN_SUPERSEDED", "Continue the latest recovery turn instead", 409)
        # Older turns hashed expanded defaults but stored the sparse edit. Check
        # the stored fields even on a hash match with a fully explicit request.
        same_request = existing.request_hash == request_hash
        if request.selection is not None:
            same_request = existing.request.get("selection") == body["selection"] and (
                same_request or existing.request_hash == digest({
                    **content, "selection": request.selection.model_dump(mode="json")}))
        if not same_request:
            raise WorkflowError("REQUEST_CONFLICT", "Request ID was used for different content", 409)
        if not request.retry or existing.status not in {"interrupted", "failed"} or existing.audit.get('card_scope'):
            return existing, False
    if existing and existing.attempt >= 3:
        raise WorkflowError("PLANNING_RETRY_LIMIT", "This turn reached its three-attempt limit", 409)
    if any(row.status == "running" or (row.status == "queued" and (
            defer_insert or not row.audit.get("trigger"))) for row in turns):
        raise WorkflowError("TURN_RUNNING", "Another turn is still running", 409)
    expected_revision = existing.audit.get("execution_revision", request.base_revision) if existing else request.base_revision
    if request.intent != "ask" and expected_revision != session.input_revision:
        raise WorkflowError("INPUT_CHANGED", "Refresh the session before changing its inputs", 409)
    row = existing or AgentTurn(session_id=session.id, client_request_id=request.client_request_id,
                                request_hash=request_hash, request=body, attempt=0)
    if not existing and request.task_plan and request.task_plan._validation_warnings:
        row.audit = {"validation_warnings": request.task_plan._validation_warnings}
    if existing:
        row.audit = {**row.audit, "attempts": {**row.audit.get("attempts", {}), str(row.attempt): {
            "diagnostic": row.audit.get("diagnostic", {}), "status": row.status, "response": row.response,
            "error_code": row.response.get("error_code")}}}
    if existing and request.interface_language:
        row.request = {**row.request, 'interface_language': request.interface_language}
    row.attempt += 1
    row.status = "queued" if queued else "running"
    row.lease_until = now + timedelta(seconds=Budget().lease_seconds)
    row.response = {}
    if not defer_insert:
        db.add(row)
        db.flush()
    return row, True


def _resets_workflow(request):
    return request.intent == "bind" or bool(request.values.keys() & {
        "protein_file_id", "prepared_spec", "site", "generation_reference", "delete_edit_spec_id"})


def _confirmed_fields(session, turn, values):
    return {key: session.confirmed_fields[key]
            if key in session.confirmed_fields and session.confirmed_fields[key]["value"] == value
            else {"value": value, "source": (turn.audit or {}).get("source", "chat"), "turn_id": str(turn.id)}
            for key, value in values.items()}


def preview_inputs(db, session, turn, state, requests, *, read_only=False):
    """Apply the same input rules to an unpersisted draft while the reply is under review."""
    from backend.models import DesignDraft
    from backend.services.task_plans import require_editable
    from backend.workflows.bindings import snapshot_inputs
    from backend.workflows.commands import update_inputs
    if not read_only:
        require_editable(db, session, turn)
    scientific = deepcopy(state["scientific_state"])
    if read_only:
        # Inspect attachments independently, including ligands that cannot replace a live Context.
        scientific.update(assets={}, values={})
        scientific.pop('workflow', None)
    draft = DesignDraft(owner_user_id=session.owner_user_id, revision=scientific["revision"],
                        assets=scientific["assets"], values=scientific["values"])
    candidate = {**state, "scientific_state": scientific}
    if read_only:
        candidate = {'scientific_state': scientific}
    workflow_id = session.active_workflow_id
    for request in requests:
        if update_inputs(db, draft, request.intent, request.values) and _resets_workflow(request):
            workflow_id = None
            scientific.pop("workflow", None)
            candidate.pop("workflow", None)
            candidate.pop("preparation", None)
    if read_only or draft.assets.get("protein_context_id") != session.assets.get("protein_context_id"):
        candidate.pop("context_spec", None)
        candidate.pop("prepared_receptor", None)
        if context_id := draft.assets.get("protein_context_id"):
            context = get_owned_dataset(db, uuid.UUID(context_id), session.owner_user_id)
            candidate["context_spec"] = _context_spec(context)
    scientific.update(assets=draft.assets, values=draft.values, revision=draft.revision)
    candidate.update(assets=draft.assets, values=draft.values, input_revision=draft.revision,
                     confirmed_fields=_confirmed_fields(session, turn, draft.values))
    bound = snapshot_inputs(db, session.owner_user_id, draft.assets, draft.values, draft.revision)
    return candidate, workflow_id, bound


def change_inputs(db, session, turn, request):
    from backend.agent.clarification import issue_fields, presentation_fields
    from backend.agent.research_safety import require_task
    from backend.services.task_plans import require_editable, stop
    task = require_task(db, session.research_task_id, session.owner_user_id)
    require_editable(db, session, turn)
    from backend.workflows.commands import design, emit, update_inputs
    fields = pending_clarification_fields(db, session)
    resolved = {key for key, value in request.values.items() if value is not None}
    if request.values.get('protein_context_id'):
        resolved.update(get_args(StructureField))
    if request.values.get('prepared_spec'):
        resolved.update({'protein_file_id', 'preparation_defaults', 'valid_structure_selection'})
    if request.values.get('prepared_receptor_id'):
        resolved.update(set(get_args(StructureField)) - {'site', 'generation_reference'})
    # The editor saves the fragment. The chat form still needs its confirmation.
    fragment = turn.audit.get('source') == 'visual_editor' and 'delete_edit_spec_id' in resolved
    if fragment:
        resolved.remove('delete_edit_spec_id')
    pending = [field['requirement'] for field in fields if field['id'] not in resolved and field['requirement'] not in resolved]
    from backend.services.task_plans import edit_binding, finish_edit, require_no_pending_edit
    editing = edit_binding(task)
    if editing and fragment and any(f['id'] == 'delete_edit_spec_id' for f in fields):
        draft = design(db, session)
        preview_inputs(db, session, turn, {'scientific_state': {
            'revision': draft.revision, 'assets': draft.assets, 'values': draft.values}}, [request])
        reply = {'message': turn_text(turn, '已保存片段，请在输入卡中确认。', 'Fragment saved. Confirm it in the input card.')}
        issue_fields(session, reply, fields, (task.task_plan or {})['version'])
        return reply
    if editing and pending:
        require_no_pending_edit(task)
    draft = design(db, session)
    changes = update_inputs(db, draft, request.intent, request.values)
    if editing:
        if not changes:
            require_no_pending_edit(task)
        finish_edit(task, keep_hold=True)
    session.assets = dict(draft.assets)
    session.confirmed_fields = _confirmed_fields(session, turn, draft.values)
    session.input_revision = draft.revision
    plan = task.task_plan or {}
    bound_new_input = changes and request.intent == 'bind'
    finished_preparation = (request.values.get('protein_context_id') and session.assets.get('protein_context_id')
                            and plan.get('definition', {}).get('stage') == 'preparation')
    if (bound_new_input or finished_preparation or editing and changes) and plan.get('state') in {'awaiting_approval', 'paused', 'blocked'}:
        stop(db, session, cancel=True)
        session.phase = 'ready_for_planning'
        if not changes:
            # A repeated bind can repair a session that already has this Context.
            for proposal in db.scalars(select(ActionProposal).where(
                    ActionProposal.session_id == session.id, ActionProposal.kind.in_(['task_plan', 'prepare']),
                    ActionProposal.status == 'pending')):
                proposal.status = 'stale'
    if changes:
        session.last_error = None
        if _resets_workflow(request):
            session.active_workflow_id = None
            session.preparation_job_id = None
        for proposal in db.scalars(select(ActionProposal).where(
                ActionProposal.session_id == session.id,
                ActionProposal.status.in_(["pending", "approved"]))).all():
            if proposal.status == "pending" or (
                    proposal.kind == "postprocessing"
                    and not (proposal.execution or {}).get("job_id")):
                proposal.status = "stale"
        emit(db, draft.id, draft.revision, "inputs_updated", f"inputs:{draft.id}:{draft.revision}", {"turn_id": str(turn.id)})
        effects = list((turn.audit or {}).get("committed_effects", []))
        effect = {"kind": "inputs_saved", "version": draft.revision}
        if effect not in effects:
            effects.append(effect)
        turn.audit = {**(turn.audit or {}), "committed_effects": effects}
        session.phase = "ready_for_planning" if session.assets.get("protein_context_id") else ("awaiting_selection" if session.assets else "awaiting_upload")
        if turn.audit.get('source') == 'visual_editor' and pending and request.values.get('delete_edit_spec_id'):
            session.phase = 'waiting_input'
        if session.assets.get('prepared_receptor_id'):
            session.phase, pending = 'awaiting_site', list(dict.fromkeys(pending + ['site']))
    session.pending_requirements = pending
    if changes and (task.workflow_preferences or {}).get('_hold_plan'):
        mark_staged_edit(session, task, turn)
    message = (turn_text(turn, "已保存输入选择。", "Input selection has been saved.") if changes else
               turn_text(turn, "输入选择与当前一致，已保留原有设置。", "The inputs are unchanged. Your current settings are preserved."))
    reply = {"message": message, "missing_requirements": pending, "diff": changes}
    if pending:
        issue_fields(session, reply, presentation_fields(pending, fields), plan.get('version', 0))
    return reply


def create_proposal(db, session, turn, kind, payload, *, workflow=None):
    """Return the proposal and whether the same action is already pending."""
    bound = fingerprint(db, session, payload)
    action_hash = digest({"kind": kind, "payload": payload, "input": bound})
    db.flush()  # An earlier proposal may have been marked stale in this transaction.
    existing = db.scalar(select(ActionProposal).where(ActionProposal.session_id == session.id,
        ActionProposal.action_hash == action_hash, ActionProposal.status == "pending"))
    if existing is not None:
        return existing, True
    proposal = ActionProposal(session_id=session.id, turn_id=turn.id, kind=kind, payload=payload,
        input_fingerprint=bound, action_hash=action_hash,
        workflow_id=workflow.id if workflow else None, status="pending", execution={})
    db.add(proposal)
    db.flush()
    return proposal, False


def prepare_proposal(db, session, turn):
    from backend.agent.clarification import issue_fields, presentation_fields
    from backend.services.task_plans import require_no_pending_edit
    task = db.get(ResearchTask, session.research_task_id)
    require_no_pending_edit(task)
    fields = pending_clarification_fields(db, session)
    values = session_values(session)
    if 'prepared_spec' in values:
        from backend.structure_contracts import PreparedReceptorSpec
        from backend.services.prepared_receptors import get_component_manifest, _validate_edits
        spec = PreparedReceptorSpec.model_validate(values['prepared_spec'])
        if str(spec.source.dataset_id) != session.assets.get('protein_dataset_id'):
            raise WorkflowError('INPUT_CHANGED', 'Preparation source must match the bound protein dataset', 409)
        manifest = get_component_manifest(spec.source, db, session.owner_user_id)
        _validate_edits(spec, manifest)
        remaining = [f for f in fields if f['id'] not in {
            'prepared_spec', 'preparation_defaults', 'protein_dataset_id', 'protein_file_id', 'valid_structure_selection'}]
        if remaining:
            session.phase = 'waiting_input'
            reply = {'message': turn_text(turn, '请补全剩余输入。', 'Complete the remaining fields.')}
            issue_fields(session, reply, remaining, (task.task_plan or {}).get('version', 0))
            return reply
        proposal, _ = create_proposal(db, session, turn, 'prepare', {'preparation_protocol_version': spec.version,
            'prepared_spec': spec.model_dump(mode='json'), 'name': values.get('name', 'Prepared receptor')})
        session.phase, session.pending_requirements = 'awaiting_preparation_approval', remaining
        return {'message': turn_text(turn, '已生成结构准备方案，位点在准备完成后定义。', 'The structure preparation draft is ready. The site is defined after preparation.'), 'proposal_id': str(proposal.id), 'missing_requirements': remaining}
    fields = presentation_fields([*session.pending_requirements, 'prepared_spec'], fields)
    reply = {'message': turn_text(turn, '请在结构卡片确认完整输入、组分操作和准备策略。', 'Confirm the complete inputs, component operations, and preparation settings in the structure card.')}
    issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
    return reply


def runtime_sources():
    import os
    return {"release": os.environ.get("GENOVA_RELEASE_ID", "unrecorded"),
        "model_images": os.environ.get("GENOVA_MODEL_IMAGES", "unrecorded")}


def effective_generation(plan, seed_source=None):
    config = plan.generation.model_dump(mode="json")
    if plan.generator == "epso":
        result = {"engine": "epso", **validate_parameters(config)}
    else:
        from backend.services.jobs import validated_generation_settings
        result = {**config, **validated_generation_settings(plan.generator, config)}
        if plan.generator == 'ecloudgen' and config.get('num_clouds') is None:
            result['num_clouds'] = None
    seed_source = seed_source or plan.seed_source
    if seed_source and plan.generator == "epso":
        result["seed_source"] = deepcopy(seed_source)
        result["ligand_dataset_id"] = str(seed_source["dataset_id"])
    return result


def workflow_selection(task, ranking):
    """Expand the three WorkflowPlan fields without losing the task's result filters."""
    saved = (task.workflow_preferences or {}).get("selection") if task else None
    if saved and ranking == ResultSelection():
        return SelectionSpec.model_validate(saved)
    return SelectionSpec(**merge_parameters(saved, ranking.model_dump(exclude_unset=True)))


def workflow_proposal(db, session, turn, workflow, selection=None):
    plan = WorkflowPlan.model_validate(workflow.plan_json)
    if str(plan.protein_context_id) != session.assets.get("protein_context_id"):
        raise WorkflowError("INPUT_CHANGED", "The proposed plan must use the session Context", 409)
    context = validate_protein_context_for_generation(db, session.owner_user_id, uuid.UUID(plan.protein_context_id))
    from tarpass.contracts import protein_residues, validate_interactions
    from backend.services.jobs import pick_dataset_file
    extras = session_values(session)
    try:
        interactions = validate_interactions(extras.get("key_interactions", []), protein_residues(context["protein_pdb"]))
    except ValueError as exc:
        raise WorkflowError("INVALID_INTERACTIONS", str(exc), 422) from exc
    reference_id = extras.get("reference_dataset_id")
    if reference_id:
        reference = get_owned_dataset(db, uuid.UUID(str(reference_id)), session.owner_user_id)
        if not pick_dataset_file(get_dataset_files(db, reference.id), ["attachment"], {".sdf", ".smi", ".txt"}):
            raise WorkflowError("INVALID_REFERENCE", "Reference dataset requires SDF or SMILES text", 422)
    if plan.seed_source:
        try:
            seed_dataset_id = uuid.UUID(str(plan.seed_source["dataset_id"]))
            seed_file_id = uuid.UUID(str(plan.seed_source["file_id"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise WorkflowError("INVALID_INPUT", "Optimization seed source is invalid", 422) from exc
        seed_dataset = get_owned_dataset(db, seed_dataset_id, session.owner_user_id)
        seed_file = db.scalar(select(DatasetFile).where(
            DatasetFile.id == seed_file_id, DatasetFile.dataset_id == seed_dataset.id))
        if seed_file is None or Path(seed_file.original_filename).suffix.lower() != ".sdf":
            raise WorkflowError("INVALID_INPUT", "Optimization seed requires one owned SDF file", 422)
        if plan.seed_source.get("sha256") and plan.seed_source["sha256"] != seed_file.sha256:
            raise WorkflowError("INPUT_CHANGED", "Optimization seed artifact changed", 409)
    seed_source = optimization_seed_source(plan, session.assets)
    if selection is None:
        task = db.get(ResearchTask, session.research_task_id)
        selection = workflow_selection(task, plan.selection)
    payload = {"workflow_id": str(workflow.id), "plan_version": workflow.plan_version, "plan_hash": workflow.plan_hash,
        "input_revision": session.input_revision, "plan": workflow.plan_json,
        "effective_generation": effective_generation(plan, seed_source),
        "selection": selection.model_dump(mode="json"),
        "key_interactions": interactions,
        "reference_dataset_id": reference_id, "binding_version": 1,
        "runtime_sources": runtime_sources(),
    }
    if seed_source:
        payload["seed_source"] = deepcopy(seed_source)
    if plan.generator == "delete" and plan.generation.edit.edit_spec_id:
        from backend.models import DeleteEditSpec
        spec = db.get(DeleteEditSpec, plan.generation.edit.edit_spec_id)
        if spec is None or spec.owner_user_id != session.owner_user_id:
            raise WorkflowError("RESOURCE_NOT_FOUND", "DELETE edit specification not found", 404)
        if digest(spec.specification) != spec.spec_hash or file_sha256(delete_reference_path(context)) != spec.reference_sha256:
            raise WorkflowError("INPUT_CHANGED", "DELETE reference ligand changed; reopen the editor", 409)
        if spec.specification["edit"]["mode"] != plan.generation.edit.mode:
            raise WorkflowError("INVALID_INPUT", "DELETE edit mode mismatch", 422)
        payload["effective_generation"]["edit"] = spec.specification["edit"]
        payload["delete_edit_spec"] = {"id": str(spec.id), "hash": spec.spec_hash, "reference_sha256": spec.reference_sha256}
    for old in db.scalars(select(ActionProposal).where(
            ActionProposal.workflow_id == workflow.id,
            ActionProposal.status.in_(["pending", "approved"]))).all():
        if old.status == "pending" or (old.kind == "postprocessing" and not (old.execution or {}).get("job_id")):
            old.status = "stale"
    proposal, _ = create_proposal(db, session, turn, "workflow", payload, workflow=workflow)
    workflow.action_proposal_id = proposal.id
    session.active_workflow_id = workflow.id
    session.phase = "awaiting_workflow_approval"
    return proposal


def can_submit_postprocessing(db, step):
    job = db.get(Job, step.job_id) if step.job_id else None
    return job is None or job.status in {'failed', 'canceled'}


def prepare_postprocessing(db, session, turn, changes):
    from backend.agent.research_safety import require_task
    from backend.services.task_plans import require_no_pending_edit
    from tarpass.filters import validate_filters

    task = require_task(db, session.research_task_id, session.owner_user_id)
    require_no_pending_edit(task)
    if not session.active_workflow_id:
        raise WorkflowError("WORKFLOW_REQUIRED", "Create a generation plan before configuring postprocessing", 409)
    run = owned_workflow(db, session.active_workflow_id, session.owner_user_id, lock=True)
    steps = {step.step_key: step for step in workflow_steps(db, run.id)}
    post = steps.get("postprocessing")
    if post is None:
        raise WorkflowError("WORKFLOW_INVALID", "Workflow postprocessing step is missing", 409)
    if not can_submit_postprocessing(db, post) or post.status in {"submitted", "running", "succeeded"}:
        raise WorkflowError("POSTPROCESSING_ALREADY_STARTED", "Postprocessing has already started; create a new workflow to change it", 409)
    choice = changes.get("choice")
    if choice not in {"run", "skip"}:
        raise WorkflowError("POSTPROCESSING_CHOICE_REQUIRED", "Choose whether to run postprocessing", 422)
    evidence = str(changes.get("evidence") or changes.get("command_evidence") or choice)
    if not turn.audit.get("task_plan_event") and (turn.audit.get("postprocessing_choice") or {}).get("choice") != choice:
        record_postprocessing_choice(db, session, turn, choice, evidence)
    if choice == "skip":
        if task.task_plan and task.task_plan['definition'].get('stage') == 'postprocessing':
            from backend.services.task_plans import store, internal_turn
            value = deepcopy(task.task_plan)
            value['state'] = 'completed'
            value['run']['stop_reason'] = 'user_skipped'
            store(task, value)
            session.phase = 'results_ready'
            internal_turn(db, session, task, f"skip-post:{value['version']}", session_text(db, session, '已跳过后处理，生成结果已保留。', 'Postprocessing was skipped. Generation results have been saved.'))
        post.status = "skipped"
        post.updated_at = utcnow()
        if run.status == "succeeded":
            run.refinement_state = "closed"
            run.updated_at = post.updated_at
            session.phase = "results_ready"
        return {"choice": "skip", "workflow_id": str(run.id), "postprocessing": {"status": "skipped"},
                "message": turn_text(turn, "已记录本研究任务不运行后处理。", "The choice to skip postprocessing for this task has been saved.")}

    workflow_proposal_row = db.get(ActionProposal, run.action_proposal_id) if run.action_proposal_id else None
    bound_payload = workflow_proposal_row.payload if workflow_proposal_row and workflow_proposal_row.kind == "workflow" else {}
    plan = WorkflowPlan.model_validate(run.plan_json)
    supplied = changes.get("postprocessing")
    if supplied is None:
        supplied = {key: changes[key] for key in ("prefilters", "selection") if key in changes}
    if not isinstance(supplied, dict):
        raise WorkflowError("INVALID_INPUT", "Postprocessing parameters must be an object", 422)
    unsupported = set(supplied) - {"enabled", "prefilters", "key_interactions", "reference_dataset_id", "selection"}
    if unsupported:
        raise WorkflowError("INVALID_INPUT", "Unsupported postprocessing parameter", 422)
    try:
        preferences = task.workflow_preferences or {}
        saved = preferences.get('postprocessing', {})
        prefilters = supplied.get("prefilters", saved.get('prefilters', [item.model_dump(mode="json") for item in plan.postprocessing.prefilters]))
        validate_filters(prefilters, pre=True)
        saved_selection = preferences.get("selection") or bound_payload.get("selection") or plan.selection.model_dump(mode="json")
        selection = SelectionSpec.model_validate({**saved_selection, **(supplied.get("selection") or {})})
    except (TypeError, ValueError) as exc:
        raise WorkflowError("INVALID_INPUT", str(exc), 422) from exc
    key_interactions = supplied.get("key_interactions", bound_payload.get("key_interactions", []))
    reference_dataset_id = supplied.get("reference_dataset_id", bound_payload.get("reference_dataset_id"))
    context = validate_protein_context_for_generation(db, session.owner_user_id, uuid.UUID(plan.protein_context_id))
    from tarpass.contracts import protein_residues, validate_interactions
    try:
        key_interactions = validate_interactions(key_interactions, protein_residues(context["protein_pdb"]))
    except (TypeError, ValueError) as exc:
        raise WorkflowError("INVALID_INTERACTIONS", str(exc), 422) from exc
    if reference_dataset_id:
        from backend.services.jobs import pick_dataset_file
        reference = get_owned_dataset(db, uuid.UUID(str(reference_dataset_id)), session.owner_user_id)
        if not pick_dataset_file(get_dataset_files(db, reference.id), ["attachment"], {".sdf", ".smi", ".txt"}):
            raise WorkflowError("INVALID_REFERENCE", "Reference dataset requires SDF or SMILES text", 422)
    post_config = {
        "enabled": True,
        "prefilters": prefilters,
        "key_interactions": deepcopy(key_interactions),
        "reference_dataset_id": str(reference_dataset_id) if reference_dataset_id else None,
        "protein_context_id": str(plan.protein_context_id),
    }
    postprocessing_hash = digest({"config": post_config, "protocol_version": POSTPROCESSING_APPROVAL_PROTOCOL_VERSION})
    payload = {
        "source_workflow_id": str(run.id),
        "workflow_id": str(run.id),
        "generation_plan_version": run.plan_version,
        "generation_plan_hash": run.plan_hash,
        "generation_input_revision": session.input_revision,
        "postprocessing": post_config,
        "selection": selection.model_dump(mode="json"),
        "postprocessing_hash": postprocessing_hash,
        "runtime_config_version": POSTPROCESSING_APPROVAL_PROTOCOL_VERSION,
        "runtime_sources": runtime_sources(),
        **({"reference_dataset_id": str(reference_dataset_id)} if reference_dataset_id else {}),
    }
    for old in db.scalars(select(ActionProposal).where(
            ActionProposal.session_id == session.id,
            ActionProposal.workflow_id == run.id,
            ActionProposal.kind == "postprocessing",
            ActionProposal.status.in_(["pending", "approved"]))).all():
        if old.status == "approved" and (old.execution or {}).get("job_id"):
            continue
        old.status = "stale"
    proposal, _ = create_proposal(db, session, turn, "postprocessing", payload, workflow=run)
    post.status = "authorized" if proposal.status == "approved" else "awaiting_approval"
    post.updated_at = utcnow()
    if steps["generation"].status == "succeeded":
        session.phase = "awaiting_postprocessing_approval" if proposal.status == "pending" else "executing"
    from backend.services.task_plans import capture_postprocessing
    task_draft = capture_postprocessing(db, session, turn, run, proposal)
    if task_draft:
        proposal = db.get(ActionProposal, uuid.UUID(task_draft["proposal_id"]))
    reused = bool(task_draft and task_draft.get("reused"))
    if reused:
        message = turn_text(turn, "后处理方案没有变化。",
            "The postprocessing plan is unchanged.")
    elif task_draft:
        message = turn_text(turn, "已生成后处理方案，计划复用已有结果。",
            "The postprocessing draft uses existing results.")
    else:
        message = turn_text(turn, "后处理已按批准方案绑定。", "Postprocessing has been bound to the approved plan.")
    return {
        "choice": "run", "workflow_id": str(run.id), "proposal": proposal_out(proposal),
        "proposal_id": str(proposal.id), "reused": reused, "message": message,
    }


def validate_binding(db, proposal, session):
    from backend.workflows.bindings import compact_fingerprint
    expected = digest({"kind": proposal.kind, "payload": proposal.payload, "input": proposal.input_fingerprint})
    if (proposal.session_id != session.id or expected != proposal.action_hash
            or fingerprint(db, session, proposal.payload) != compact_fingerprint(proposal.input_fingerprint)):
        raise WorkflowError("INPUT_CHANGED", "Inputs or configuration changed; create and approve a new proposal", 409)


def pending_confirmation(db, session, task, language):
    """Acknowledge only the current signed card. Verbal agreement never approves it."""
    if session.phase in {'canceled', 'cancel_requested', 'archived'}:
        return None
    from backend.services.task_plans import edit_binding
    if edit_binding(task):
        if (task.workflow_preferences or {}).get('_hold_plan') and not session.pending_requirements:
            return {'message': interface_text(language, '要求已暂存，方案更新已暂停。',
                                             'Changes are on hold. The saved draft is unchanged.')}
        return {'message': interface_text(language, '修改尚未完成。请补全剩余输入或放弃修改。',
                                         'Complete the remaining fields or discard the pending changes.')}
    active = active_state({'task_plan': task.task_plan})
    plan = active.plan
    pending = select(ActionProposal).join(AgentTurn, AgentTurn.id == ActionProposal.turn_id).where(
        ActionProposal.session_id == session.id, AgentTurn.research_task_id == task.id,
        ActionProposal.status == 'pending')
    if plan.get('state') == 'awaiting_approval':
        pending = pending.where(ActionProposal.kind == 'task_plan', ActionProposal.id == uuid.UUID(plan['proposal_id']))
    else:
        pending = pending.where(ActionProposal.kind == 'selection')
    proposals = list(db.scalars(pending.limit(2)))
    if len(proposals) != 1:
        return None
    proposal = proposals[0]
    validate_binding(db, proposal, session)
    if proposal.kind == 'task_plan':
        definition = proposal.payload['task_plan']
        if not active.matches(proposal):
            return None
        summary = stage_goal(definition['stage'], definition.get('workflow'), language, brief=True)
        message = interface_text(language,
            f'已保留当前方案（{summary}）。可在右侧卡片核对设置。',
            f'Current draft unchanged ({summary}). You can review the settings on the card on the right.')
    else:
        selection = proposal.payload['selection']
        summary = selection_summary({k: selection.get(k) for k in ('sort_by', 'descending', 'top_k')}, language)
        summary = summary or interface_text(language, '保留全部符合条件的分子', 'keep all eligible molecules')
        message = interface_text(language,
            f'已保留当前筛选方案（{summary}）。可在右侧筛选卡核对候选集。',
            f'Selection unchanged ({summary}). You can review the candidates on the card on the right.')
    return {'message': message, 'proposal_id': str(proposal.id), 'reused': True}


def _pending_selections(db, session):
    return db.scalars(select(ActionProposal).join(AgentTurn, AgentTurn.id == ActionProposal.turn_id)
        .where(ActionProposal.session_id == session.id, AgentTurn.research_task_id == session.research_task_id,
               ActionProposal.kind == "selection", ActionProposal.status == "pending")
        .order_by(ActionProposal.created_at.desc(), ActionProposal.id.desc()))


def _selection_source(db, session):
    run = None
    if session.active_workflow_id:
        run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
        if session.research_task_id and run.research_task_id != session.research_task_id:
            raise WorkflowError("SOURCE_NOT_READY", "Complete postprocessing before selecting candidates", 409)
        job_id = next((step.job_id for step in workflow_steps(db, run.id)
                       if step.step_key == "postprocessing" and step.status == "succeeded"), None)
    else:
        latest = db.scalar(_session_candidate_sets(session).where(
            CandidateSet.owner_user_id == session.owner_user_id).limit(1))
        job_id = latest.postprocessing_job_id if latest else None
    if not job_id:
        raise WorkflowError("SOURCE_NOT_READY", "Complete postprocessing before selecting candidates", 409)
    return run, job_id


def _selection_base(db, session, pending, job_id, artifact_hash, artifacts):
    def current(proposal):
        if (proposal.payload.get("postprocessing_job_id") != str(job_id)
                or proposal.payload.get("artifact_hash") != artifact_hash):
            return False
        try:
            validate_binding(db, proposal, session)
        except WorkflowError as exc:
            if exc.code != "INPUT_CHANGED":
                raise
            return False
        return True

    for proposal in pending:
        # Legacy cards bound only results.json. Their criteria can seed a new
        # preview, but the new pose hashes must be signed before approval.
        if ("artifacts" not in proposal.payload or proposal.payload["artifacts"] == artifacts) and current(proposal):
            return proposal.payload["selection"]
    saved = db.scalar(_session_candidate_sets(session).where(
        CandidateSet.owner_user_id == session.owner_user_id, CandidateSet.postprocessing_job_id == job_id,
        CandidateSet.artifact_hash == artifact_hash, ActionProposal.status == "approved").limit(1))
    if saved and saved.summary.get("artifacts", {}) == artifacts:
        proposal = db.get(ActionProposal, saved.proposal_id)
        if current(proposal) and proposal.payload["selection"] == saved.selection_spec:
            return saved.selection_spec
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    return (task.workflow_preferences or {}).get("selection") if task else None


def _selection_spec(base, edit):
    if edit is None and not base:
        raise WorkflowError("SELECTION_REQUIRED", "Specify selection conditions", 422)
    supplied = edit.model_dump(exclude_unset=True) if edit is not None else {}
    spec = SelectionSpec.model_validate({**(base or {}), **supplied})
    spec.name = (spec.name or "").strip() or None
    if spec.sort_by == "molecule_id":
        spec.sort_by = None
    # Filters are conjunctive and summaries are keyed by metric.
    rules = {(rule.metric, rule.op, rule.value): rule for rule in spec.filters}
    spec.filters = [rules[key] for key in sorted(rules)]
    spec.summary_metrics = sorted(set(spec.summary_metrics))
    return spec


def save_candidate_set(db, session, proposal, job_id):
    from backend.workflows.results import save_candidate_set as save
    _, current_job_id = _selection_source(db, session)
    if current_job_id != job_id:
        raise WorkflowError("ACTION_STALE", "Selection source changed after preview", 409)
    result = save(db, session.owner_user_id, proposal, job_id)
    for old in _pending_selections(db, session):
        if old.id != proposal.id:
            old.status = "stale"
    return result


def approve_proposal(db, session, proposal_id, action_hash):
    from backend.agent.research_safety import require_task
    task = require_task(db, session.research_task_id, session.owner_user_id)
    proposal = db.scalar(select(ActionProposal).where(ActionProposal.id == proposal_id, ActionProposal.session_id == session.id).with_for_update())
    if proposal is None:
        raise WorkflowError("RESOURCE_NOT_FOUND", "Proposal not found", 404)
    if action_hash != proposal.action_hash:
        raise WorkflowError("ACTION_CHANGED", "Approve the exact proposal hash", 409)
    if proposal.status == "approved":
        return proposal
    if proposal.status != "pending" or session.phase in {"cancel_requested", "canceled"}:
        raise WorkflowError("ACTION_STALE", "Proposal is no longer pending", 409)
    from backend.services.task_plans import require_no_pending_edit
    require_no_pending_edit(task)
    origin = db.get(AgentTurn, proposal.turn_id)
    if origin.research_task_id != session.research_task_id:
        raise WorkflowError("ACTION_STALE", "The proposal belongs to a different research task", 409)
    if proposal.kind != 'task_plan':
        from backend.services.task_plans import require_editable
        require_editable(db, session, origin)
    require_task(db, origin.research_task_id, session.owner_user_id)
    validate_binding(db, proposal, session)
    if proposal.kind == "selection":
        save_candidate_set(db, session, proposal, uuid.UUID(proposal.payload["postprocessing_job_id"]))
    proposal.status = "approved"
    if proposal.kind == "task_plan":
        from backend.services.task_plans import approve
        approve(db, session, proposal)
    elif proposal.kind == "prepare":
        if proposal.payload.get('preparation_protocol_version') != 2:
            raise WorkflowError("INVALID_INPUT", "Preparation protocol v2 is required", 422)
        from backend.services.prepared_receptors import create_prepared_receptor
        from backend.structure_contracts import PreparedReceptorCreate
        receptor = create_prepared_receptor(PreparedReceptorCreate(**proposal.payload['prepared_spec'], name=proposal.payload['name']), db, session.owner_user_id)
        job = create_protein_preparation_job(schemas.JobCreateRequest(job_type='protein_preparation', prepared_receptor_id=receptor['id']), db, session.owner_user_id)
        session.assets = {**{k: v for k, v in session.assets.items() if k != 'protein_context_id'}, 'prepared_receptor_id': receptor['id']}
        proposal.execution = {'job_id': str(job.id), 'prepared_receptor_id': receptor['id']}
        from backend.workflows.commands import design
        design(db, session).assets = dict(session.assets)
        session.preparation_job_id, session.phase = job.id, 'preparing'
    elif proposal.kind == "workflow":
        run = owned_workflow(db, proposal.workflow_id, session.owner_user_id, lock=True)
        binding = {'payload':deepcopy(proposal.payload), 'inputs':deepcopy(proposal.input_fingerprint),
            'plan':deepcopy(proposal.payload['plan']), 'effective_generation':deepcopy(proposal.payload['effective_generation']),
            'proposal_id':str(proposal.id), 'action_hash':proposal.action_hash}
        # The locked reload above can discard the unflushed draft's proposal ID.
        run.action_proposal_id = proposal.id
        run.execution_binding = binding
        db.flush()
        run = approve_workflow(db, workflow_id=proposal.workflow_id, owner_user_id=session.owner_user_id,
            plan_version=proposal.payload["plan_version"], plan_hash=proposal.payload["plan_hash"])
        session.phase = "executing"
        proposal.execution = {"workflow_id": str(run.id)}
    elif proposal.kind == "postprocessing":
        from backend.services.workflows import dispatch_postprocessing_proposal
        run = owned_workflow(db, proposal.workflow_id, session.owner_user_id, lock=True)
        steps = {step.step_key: step for step in workflow_steps(db, run.id)}
        can_resume_skipped = (
            run.status == "succeeded"
            and steps.get("generation") is not None
            and steps["generation"].status == "succeeded"
            and steps.get("postprocessing") is not None
            and steps["postprocessing"].status in {"skipped", "awaiting_approval", "authorized"}
        )
        if run.status in {"failed", "canceled", "superseded"} or (run.status == "succeeded" and not can_resume_skipped):
            raise WorkflowError("WORKFLOW_ALREADY_STARTED", "The generation workflow cannot accept this postprocessing approval", 409)
        post = steps.get("postprocessing")
        generation = steps.get("generation")
        if post is None or generation is None or post.job_id or post.status == "skipped":
            raise WorkflowError("POSTPROCESSING_ALREADY_STARTED", "Postprocessing is no longer awaiting approval", 409)
        generation_job = get_owned_job(db, session.owner_user_id, generation.job_id) if generation.job_id else None
        if generation_job and generation_job.status == "succeeded":
            job = dispatch_postprocessing_proposal(db, run, proposal, generation_job)
            post.job_id = job.id
            post.status = "submitted"
            post.updated_at = utcnow()
            session.phase = "executing"
            if run.status == "succeeded":
                run.status = "running"
                run.refinement_state = "running"
                run.updated_at = post.updated_at
                from backend.workflows.commands import emit_workflow_status
                emit_workflow_status(db, run, job.id)
            proposal.execution = {**(proposal.execution or {}), "authorized": True, "job_id": str(job.id)}
        else:
            post.status = "authorized"
            post.updated_at = utcnow()
            proposal.execution = {**(proposal.execution or {}), "authorized": True, "workflow_id": str(run.id)}
    elif proposal.kind == "retry_postprocessing":
        from backend.services.workflows import ACTIVE_JOB_STATUSES, _agent_generation_binding_is_current
        for old in db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id,
                ActionProposal.workflow_id == proposal.workflow_id, ActionProposal.kind == "retry_postprocessing",
                ActionProposal.status == "approved", ActionProposal.id != proposal.id)):
            if old.execution.get("job_id") and get_owned_job(db, session.owner_user_id, uuid.UUID(old.execution["job_id"])).status in ACTIVE_JOB_STATUSES:
                raise WorkflowError("RETRY_NOT_AVAILABLE", "Postprocessing retry is already running", 409)
        run = owned_workflow(db, proposal.workflow_id, session.owner_user_id, lock=True)
        steps = {step.step_key: step for step in workflow_steps(db, run.id)}
        generation = steps.get("generation")
        original = db.get(ActionProposal, run.action_proposal_id) if run.action_proposal_id else None
        try:
            from backend.workflows.bindings import workflow_binding
            workflow_binding(db, run)
            binding_current = _agent_generation_binding_is_current(db, run)
        except WorkflowError:
            binding_current = False
        if (generation is None or generation.status != "succeeded" or generation.job_id is None
                or original is None or original.kind != "workflow" or original.status != "approved"
                or not binding_current):
            raise WorkflowError("INPUT_CHANGED", "The original generation approval is no longer bound to the current session", 409)
        source = get_owned_job(db, session.owner_user_id, uuid.UUID(proposal.payload["source_job_id"]))
        if source.id != generation.job_id or source.owner_user_id != run.owner_user_id or source.status != "succeeded":
            raise WorkflowError("SOURCE_NOT_READY", "Generation has not succeeded", 409)
        retry_config = proposal.payload.get("postprocessing") or {}
        if retry_config.get("source_job_id") != str(source.id):
            raise WorkflowError("INPUT_CHANGED", "Retry source no longer matches the generation step", 409)
        job = create_postprocessing_job(db, owner_user_id=session.owner_user_id, params={"postprocessing": proposal.payload["postprocessing"]})
        proposal.execution = {"job_id": str(job.id)}
        session.phase = "executing"
    db.flush()
    return proposal


def _session_computation_jobs(db, session):
    # Context validation can be reused by independent sessions, so do not cancel it as a session-owned job.
    job_ids = {session.preparation_job_id} if session.preparation_job_id else set()
    for proposal in db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id,
            ActionProposal.status == 'approved', ActionProposal.turn_id.in_(select(AgentTurn.id).where(
                AgentTurn.research_task_id == session.research_task_id)))):
        if proposal.execution.get('job_id'):
            job_ids.add(uuid.UUID(proposal.execution['job_id']))
    return list(db.scalars(select(Job).where(Job.id.in_(job_ids), Job.owner_user_id == session.owner_user_id,
        Job.is_deleted.is_(False))))


def cancel_session(db, session, *, initiating_turn_id=None):
    from backend.services.jobs import cancel_owned_job
    from backend.services.task_plans import stop
    from backend.services.workflows import ACTIVE_JOB_STATUSES
    stop(db, session, cancel=True)
    for turn_id in list(db.scalars(select(AgentTurn.id).where(AgentTurn.session_id == session.id,
            AgentTurn.status.in_(['queued', 'running'])))):
        if turn_id != initiating_turn_id:
            stop_turn(db, session, turn_id)
    if session.active_workflow_id:
        run = owned_workflow(db, session.active_workflow_id, session.owner_user_id, lock=True)
        if run.status in {'awaiting_approval', 'approved', 'running', 'cancel_requested'}:
            cancel_workflow(db, workflow_id=run.id, owner_user_id=session.owner_user_id)
    for job in _session_computation_jobs(db, session):
        if job.status in ACTIVE_JOB_STATUSES:
            cancel_owned_job(db, session.owner_user_id, job.id)
    session.phase = 'cancel_requested'
    db.flush()
    _reconcile_session(db, session)


def _reconcile_session(db, session):
    now = utcnow()
    if session.phase == "cancel_requested":
        from backend.services.workflows import ACTIVE_JOB_STATUSES
        if db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session.id,
                AgentTurn.status.in_(['queued', 'running'])).limit(1)):
            return
        jobs = _session_computation_jobs(db, session)
        if session.active_workflow_id:
            run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
            if run.status in {"approved", "running", "cancel_requested"}:
                return
        if any(job.status in ACTIVE_JOB_STATUSES for job in jobs):
            return
        session.phase = "canceled"
        from backend.workflows.commands import emit
        emit(db, session.id, session.input_revision, "cancellation_confirmed", f"canceled:{session.id}:{session.input_revision}")
    if session.phase in {"canceled", "archived"}:
        return
    if session.phase == 'preparing' and session.assets.get('context_validation_job_id'):
        context = get_owned_dataset(db, uuid.UUID(session.assets['protein_context_id']), session.owner_user_id)
        states = (context.meta.get('compatibility') or {}).get('models', {})
        if any(row['status'] == 'pending' for row in states.values()):
            return
        usable = any(row['status'] in {'full', 'limited'} for row in states.values())
        session.phase = 'ready_for_planning' if usable else 'failed'
        if not usable:
            session.pending_requirements = list(dict.fromkeys([*session.pending_requirements, 'site']))
        session.last_error = None if usable else 'CONTEXT_INPUTS_INCOMPATIBLE'
        return
    if session.phase == "preparing" and session.preparation_job_id:
        job = get_owned_job(db, session.owner_user_id, session.preparation_job_id)
        if job.status == "succeeded" and (job.params or {}).get('preparation_protocol_version') == 2:
            from backend.services.prepared_receptors import get_prepared_receptor
            prepared = get_prepared_receptor(uuid.UUID(session.assets['prepared_receptor_id']), db, session.owner_user_id)
            if prepared['status'] != 'ready':
                session.phase, session.last_error = 'failed', 'PREPARATION_INVALID'
            else:
                session.phase = 'awaiting_site'
                session.pending_requirements = list(dict.fromkeys([*session.pending_requirements, 'site']))
            return
        if job.status in {"failed", "canceled"}:
            session.phase = "failed"
            session.last_error = "PREPARATION_" + job.status.upper()
    if session.phase == 'executing' and not session.active_workflow_id:
        proposal = db.scalar(select(ActionProposal).where(ActionProposal.session_id == session.id,
            ActionProposal.status == 'approved', ActionProposal.execution['job_id'].as_string().is_not(None),
            ActionProposal.turn_id.in_(select(AgentTurn.id).where(AgentTurn.research_task_id == session.research_task_id)))
            .order_by(ActionProposal.created_at.desc()).limit(1))
        if proposal:
            job = get_owned_job(db, session.owner_user_id, uuid.UUID(proposal.execution['job_id']))
            if job.status in {'succeeded', 'failed', 'canceled'}:
                session.phase = 'results_ready' if job.status == 'succeeded' else job.status
                session.last_error = None if job.status == 'succeeded' else 'POSTPROCESSING_' + job.status.upper()
    if session.phase != "executing" or not session.active_workflow_id:
        return
    proposals = db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id, ActionProposal.status == "approved").order_by(ActionProposal.created_at.desc())).all()
    retry = next((p for p in proposals if p.kind == "retry_postprocessing" and p.workflow_id == session.active_workflow_id), None)
    if retry and retry.execution.get("job_id"):
        job = get_owned_job(db, session.owner_user_id, uuid.UUID(retry.execution["job_id"]))
        if job.status == "succeeded":
            session.phase = "results_ready"
        elif job.status in {"failed", "canceled"}:
            session.phase = "failed"
            session.last_error = "POSTPROCESSING_" + job.status.upper()
        return
    run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
    run_steps = {step.step_key: step for step in workflow_steps(db, run.id)}
    if (run.status == "running"
            and run_steps.get("generation")
            and run_steps["generation"].status == "succeeded"
            and run_steps.get("postprocessing")
            and run_steps["postprocessing"].status == "awaiting_approval"):
        session.phase = "awaiting_postprocessing_approval"
        return
    if run.status == "succeeded":
        session.phase = "results_ready"
    elif run.status in {"failed", "canceled"}:
        session.phase = "failed" if run.status == "failed" else "canceled"
        session.last_error = "WORKFLOW_" + run.status.upper()


def proposal_out(row):
    return {"id": str(row.id), "kind": row.kind, "payload": row.payload, "action_hash": row.action_hash,
            "input_revision": (row.input_fingerprint or {}).get("revision"),
            "status": row.status, "execution": row.execution, "turn_id": str(row.turn_id),
            "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}


def turn_out(row):
    response = row.response
    if (row.status == 'running' and row.audit.get('pending_reply_status')
            and response.get('explanation_status') != 'pending'):
        response = {'message': '', 'stream_seq': response['stream_seq'], 'tools': response['tools']}
    return {"id": str(row.id), "research_task_id": str(row.research_task_id) if row.research_task_id else None, "client_request_id": str(row.client_request_id), "intent": row.request["intent"],
        "message": row.request["message"], "request": row.request, "source": row.audit.get("source", "chat"), "status": row.status, "attempt": row.attempt, "response": response, "trigger": row.audit.get("trigger"),
        "resumed_by": row.audit.get("resumed_by") or row.audit.get('reading_resumed_by'), "recovery_of": row.audit.get("recovery_of"), "recovery_count": row.audit.get("recovery_count", 0),
        "can_resume": not row.audit.get('card_scope') and not row.audit.get('pending_review') and row.audit.get("trigger") != "task_plan" and row.status in {"failed", "interrupted"} and row.audit.get("recovery_count", 0) < 2 and not (row.audit.get("resumed_by") or row.audit.get('reading_resumed_by')),
        "created_at": row.created_at.isoformat(), "updated_at": row.updated_at.isoformat()}


def _workflow_round(db, run, candidate_sets, preferences):
    status = workflow_status_dict(db, run, session_preferences=preferences)
    generation = status["generation"]
    postprocessing = status["postprocessing"]
    related = [item for item in candidate_sets if item["workflow_id"] == str(run.id)]
    return {
        "workflow_id": str(run.id),
        "engine": (run.plan_json.get("generation") or {}).get("engine") or run.plan_json.get("generator"),
        "status": run.status,
        "plan_version": run.plan_version,
        "generation": generation,
        "postprocessing": postprocessing,
        "result_summary": related[0]["summary"] if related else None,
        "candidate_set_ids": [item["id"] for item in related],
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "updated_at": run.updated_at.isoformat() if run.updated_at else None,
    }


def _session_candidate_sets(session):
    return (select(CandidateSet)
        .join(ActionProposal, ActionProposal.id == CandidateSet.proposal_id)
        .join(AgentTurn, AgentTurn.id == ActionProposal.turn_id)
        .where(CandidateSet.session_id == session.id, AgentTurn.research_task_id == session.research_task_id)
        .order_by(CandidateSet.created_at.desc(), CandidateSet.id.desc()))


def _session_presentation(db, session, candidate_sets, preferences):
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    active = active_state({'task_plan': task.task_plan if task else None, 'workflow_preferences': preferences})
    plan = active.plan
    stage = plan.get('definition', {}).get('stage')
    pending_stage = stage if plan.get('state') == 'awaiting_approval' else None
    workflow_ids = set(db.scalars(select(ActionProposal.workflow_id).where(
        ActionProposal.session_id == session.id, ActionProposal.workflow_id.is_not(None))).all())
    if session.active_workflow_id:
        workflow_ids.add(session.active_workflow_id)
    query = select(WorkflowRun).where(
        WorkflowRun.owner_user_id == session.owner_user_id, WorkflowRun.id.in_(workflow_ids))
    if session.research_task_id:
        query = query.where(WorkflowRun.research_task_id == session.research_task_id)
    runs = db.scalars(query.order_by(WorkflowRun.created_at.asc(), WorkflowRun.id.asc())).all()
    rounds = [_workflow_round(db, run, candidate_sets, preferences if run.id == session.active_workflow_id else None)
              for run in runs]
    generation_job_ids = {round["generation"].get("job_id") for round in rounds if round["generation"].get("job_id")}
    bound_postprocessing_ids = {round["postprocessing"].get("job_id") for round in rounds if round["postprocessing"].get("job_id")}
    related_postprocessing_jobs = []
    if generation_job_ids:
        for job in db.scalars(select(Job).where(
                Job.owner_user_id == session.owner_user_id,
                Job.job_type == "molecule_postprocessing",
                Job.params["postprocessing"]["source_job_id"].astext.in_(generation_job_ids),
            ).order_by(Job.created_at.desc()).limit(100)).all():
            source_job_id = str(((job.params or {}).get("postprocessing") or {}).get("source_job_id") or "")
            if source_job_id in generation_job_ids and str(job.id) not in bound_postprocessing_ids:
                related_postprocessing_jobs.append({"id": str(job.id), "source_job_id": source_job_id, "status": job.status})
    active_round_id = next((str(run.id) for run in runs if run.id == session.active_workflow_id), None)
    phase = session.phase
    current_key = {
        "awaiting_upload": "input", "awaiting_selection": "input", "selecting_input": "input",
        "preparing": "preparation", "awaiting_preparation_approval": "preparation",
        "awaiting_site": "site", "saving_site": "site", "ready_for_planning": "generation",
        "planning": "generation", "awaiting_approval": "generation", "awaiting_workflow_approval": "generation",
        "executing": "generation", "results_ready": "selection", "failed": "selection", "canceled": "selection",
        "awaiting_postprocessing_approval": "postprocessing",
    }.get(phase, "input")
    assets = session.assets or {}
    input_ready = bool(assets.get("protein_dataset_id") or assets.get("protein_context_id") or assets.get("prepared_receptor_id"))
    prepared_ready = bool(assets.get("prepared_receptor_id"))
    context_ready = bool(assets.get("protein_context_id"))
    if not prepared_ready and assets.get("protein_context_id"):
        try:
            context = get_owned_dataset(db, uuid.UUID(assets["protein_context_id"]), session.owner_user_id)
        except ResourceNotFound:
            context_ready = False
            input_ready = bool(assets.get('protein_dataset_id'))
        else:
            prepared_ready = bool((context.meta or {}).get("prepared_receptor_id"))
    round_status = None
    if phase == "waiting_input" and context_ready and "engine" in (session.pending_requirements or []):
        current_key = "generation"
    active_round = next((item for item in rounds if item["workflow_id"] == active_round_id), None)
    if active_round:
        round_status = active_round
        if (active_round["generation"]["status"] == "succeeded"
                and active_round["postprocessing"]["status"] not in {"succeeded", "skipped"}):
            current_key = "postprocessing"
    if pending_stage:
        current_key = pending_stage
        if active_round and active.workflow and active_round['status'] == 'awaiting_approval':
            active_round.update(engine=active.workflow['generator'], plan_version=plan['version'])
    prep_status = None
    prep_job_id = None
    if session.preparation_job_id:
        job = get_owned_job(db, session.owner_user_id, session.preparation_job_id)
        prep_status, prep_job_id = job.status, str(job.id)
    elif prepared_ready:
        prep_status = "succeeded"
    elif input_ready:
        prep_status = "pending"
    else:
        prep_status = "blocked"
    generation_stage = active_round["generation"]["status"] if active_round else ("succeeded" if context_ready and phase == "results_ready" else "pending")
    postprocessing_stage = active_round["postprocessing"]["status"] if active_round else "pending"
    selection_stage = "succeeded" if candidate_sets else ("ready" if postprocessing_stage == "succeeded" else "pending")
    stages = [
        {"key": "input", "status": "succeeded" if input_ready else "blocked", "current": current_key == "input",
         "reason": None if input_ready else "protein_input_required"},
        {"key": "preparation", "status": prep_status, "current": current_key == "preparation", "job_id": prep_job_id},
        {"key": "site", "status": "succeeded" if context_ready else ("blocked" if prepared_ready else "pending"),
         "current": current_key == "site", "reason": None if context_ready else ("binding_site_required" if prepared_ready else None)},
        {"key": "generation", "status": generation_stage, "current": current_key == "generation",
         "job_id": active_round["generation"].get("job_id") if active_round else None},
        {"key": "postprocessing", "status": postprocessing_stage, "current": current_key == "postprocessing",
         "job_id": active_round["postprocessing"].get("job_id") if active_round else None},
        {"key": "selection", "status": selection_stage, "current": current_key == "selection"},
    ]
    for item in stages:
        if item['key'] == pending_stage:
            item['status'] = 'awaiting_approval'
    blocker = None
    if session.pending_requirements:
        blocker = {"kind": "input", "requirements": list(session.pending_requirements), "reason": "input_required"}
    elif session.last_error:
        blocker = {"kind": "error", "reason": session.last_error}
    elif pending_stage:
        reason = 'postprocessing_approval_required' if pending_stage == 'postprocessing' else 'workflow_approval_required'
        blocker = {'kind': 'approval', 'reason': reason, 'workflow_id': active_round_id, 'proposal_id': plan['proposal_id']}
    elif round_status and round_status["status"] == "awaiting_approval":
        blocker = {"kind": "approval", "reason": "workflow_approval_required", "workflow_id": active_round_id}
    elif round_status and round_status["generation"]["status"] == "succeeded" and round_status["postprocessing"]["status"] == "awaiting_approval":
        post_proposal = db.scalar(select(ActionProposal).where(
            ActionProposal.session_id == session.id,
            ActionProposal.workflow_id == session.active_workflow_id,
            ActionProposal.kind == "postprocessing",
            ActionProposal.status == "pending",
        ).order_by(ActionProposal.created_at.desc()))
        blocker = {"kind": "approval", "reason": "postprocessing_approval_required", "workflow_id": active_round_id,
                   "proposal_id": str(post_proposal.id) if post_proposal else None}
    drafts = [{"id": str(row.id), "kind": row.kind, "status": row.status,
               "expected_version": row.expected_revision,
               "has_draft": bool((row.state or {}).get("draft")),
               "created_at": row.created_at.isoformat() if row.created_at else None}
              for row in db.scalars(select(EditSession).where(
                  EditSession.session_id == session.id,
                  EditSession.owner_user_id == session.owner_user_id,
              ).order_by(EditSession.created_at.desc(), EditSession.id.desc()).limit(12)).all()]
    research_plan = None
    if active_round:
        run = next((row for row in runs if str(row.id) == active_round_id), None)
        if run is not None:
            generation_proposal = db.scalar(select(ActionProposal).where(
                ActionProposal.session_id == session.id, ActionProposal.workflow_id == run.id,
                ActionProposal.kind == "workflow",
            ).order_by(ActionProposal.created_at.desc()))
            post_proposal = db.scalar(select(ActionProposal).where(
                ActionProposal.session_id == session.id, ActionProposal.workflow_id == run.id,
                ActionProposal.kind == "postprocessing",
            ).order_by(ActionProposal.created_at.desc()))
            if (stage in {'generation', 'postprocessing'} and plan.get('proposal_id')
                    and plan.get('state') not in {'canceled', 'completed', 'partial'}):
                current = db.get(ActionProposal, uuid.UUID(plan['proposal_id']))
                if (current and current.session_id == session.id and current.kind == 'task_plan'
                        and (plan['state'] != 'awaiting_approval' or active.matches(current))):
                    if stage == 'generation' or not generation_proposal or generation_proposal.status == 'stale':
                        generation_proposal = current
                    if stage == 'postprocessing':
                        post_proposal = current
            compact_proposal = lambda row: ({
                "id": str(row.id), "status": row.status, "action_hash": row.action_hash,
                "execution": row.execution, "created_at": row.created_at.isoformat() if row.created_at else None,
            } if row else None)
            research_plan = {
                "workflow_id": str(run.id), "plan_version": run.plan_version, "plan_hash": run.plan_hash,
                "plan": deepcopy(run.plan_json), "status": run.status,
                "generation_approval": compact_proposal(generation_proposal),
                "postprocessing_approval": compact_proposal(post_proposal),
                "postprocessing_status": active_round["postprocessing"],
            }
            if pending_stage and active.workflow.get('protein_context_id'):
                research_plan.update(plan=deepcopy(active.workflow), plan_version=plan['version'],
                    plan_hash=calculate_plan_hash(active.workflow),
                    status=plan['state'])
    return {"rounds": rounds, "stages": stages, "active_round_id": active_round_id,
            "blocker": blocker, "drafts": drafts, "related_postprocessing_jobs": related_postprocessing_jobs,
            "research_plan": research_plan}


def _context_spec(context):
    return {**deepcopy(context.meta or {}), "id": str(context.id), "name": context.name, "status": context.status}


def snapshot(db, session, *, model_view=False):
    limit = 24 if model_view else 50
    turns = select(AgentTurn).where(AgentTurn.session_id == session.id)
    if model_view:
        turns = turns.where(AgentTurn.audit['trigger'].as_string().is_(None))
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    version = (task.task_plan or {}).get('version', 0) if task else 0
    staged = staged_edit(db, session, task) if task else None
    clarification_source, fields = _pending_clarification(db, session, version,
        edit_source=staged['source_turn_id'] if staged else None)
    result = {"id": str(session.id), "research_task_id": str(session.research_task_id) if session.research_task_id else None, "goal": session.goal, "phase": session.phase, "input_revision": session.input_revision,
        "assets": session.assets, "confirmed_fields": session.confirmed_fields, "pending_requirements": session.pending_requirements,
        "pending_clarification_fields": fields,
        "last_error": session.last_error, "turns": [turn_out(r) for r in db.scalars(turns.order_by(AgentTurn.created_at.desc(), AgentTurn.id.desc()).limit(limit))][::-1],
        "proposals": [proposal_out(p) for p in db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id).order_by(ActionProposal.created_at.desc()).limit(12 if model_view else 50))][::-1],
        "candidate_sets": [{"id": str(s.id), "summary": s.summary, "proposal_id": str(s.proposal_id),
            "selection": s.selection_spec,
            "postprocessing_job_id": str(s.postprocessing_job_id),
            "workflow_id": str(proposal.workflow_id) if (proposal := db.get(ActionProposal, s.proposal_id)).workflow_id else None,
            "created_at": s.created_at.isoformat()} for s in db.scalars(_session_candidate_sets(session).limit(2 if model_view else 50))][::-1]}
    result['research_task_state'] = task.state if task else None
    legacy_task = task and str(session.id) in task.assessment.get('legacy_session_ids', [])
    if legacy_task:
        for turn in result['turns']:
            if turn['research_task_id'] is None and datetime.fromisoformat(turn['created_at']) <= task.created_at:
                turn['research_task_id'] = str(task.id)
    if task and task.state == 'blocked':
        result['pending_requirements'] = []
        result['pending_clarification_fields'] = []
        for turn in result['turns']:
            if turn['research_task_id'] == result['research_task_id']:
                turn['can_resume'] = False
    result['turns'] = [turn for turn in result['turns'] if turn.get('trigger') != 'task_plan'
        or turn.get('response', {}).get('message') or turn.get('status') in {'queued', 'running', 'failed'}]
    active = active_state({'task_plan': task.task_plan if task else None})
    result["task_plan"] = deepcopy(active.plan) or None
    result['task_plan_version'] = version
    if result['pending_requirements']:
        result['pending_clarification_turn_id'] = clarification_source
        if clarification_source:
            from backend.agent.clarification import issued_purpose
            source = db.get(AgentTurn, uuid.UUID(clarification_source))
            purpose = issued_purpose(source)
            if purpose and model_view:
                result['purpose_requirement'] = purpose
            elif purpose:
                # The safety question temporarily has its own source. Keep the edit binding intact.
                staged = None
    if model_view and (result['task_plan'] or {}).get('state') == 'waiting_input':
        question_id = result['task_plan']['run'].get('analysis_turn_id')
        question = db.get(AgentTurn, uuid.UUID(question_id)) if question_id else None
        if question and question.research_task_id == task.id:
            result['pending_question'] = question.response.get('message', '')
    if result['task_plan'] and not model_view:
        from backend.agent.research_safety import action_clearance
        if result['task_plan']['state'] == 'awaiting_approval' and not task.pending_turn_id:
            result['approval_requires_review'] = not action_clearance(task)
        result['task_plan']['history'] = [{'version': proposal.payload.get('task_plan_version'), 'status': proposal.status,
            'created_at': proposal.created_at.isoformat()} for proposal in db.scalars(select(ActionProposal).join(AgentTurn, AgentTurn.id == ActionProposal.turn_id).where(
                ActionProposal.session_id == session.id, AgentTurn.research_task_id == session.research_task_id,
                ActionProposal.kind == 'task_plan').order_by(ActionProposal.created_at.desc()).limit(30))]
    result["workflow_preferences"] = deepcopy(task.workflow_preferences or {}) if task else {}
    result['workflow_preferences'].pop('_pending_edit', None)
    if result['workflow_preferences'].get('_hold_plan'):
        result['workflow_preferences']['_hold_plan'] = True
    if staged:
        result['staged_edit'] = staged
        if model_view:
            result['has_pending_edit'] = True
        elif staged['proposal_id']:
            result['pending_edit'] = {k: staged[k] for k in ('proposal_id', 'version', 'source_turn_id', 'settings')}
    from backend.agent.user_settings import list_work_preferences
    # The researcher's saved standing preferences apply to every session, so each snapshot carries them.
    saved_preferences = list_work_preferences(db, session.owner_user_id)
    if saved_preferences:
        result["workflow_preferences"]["user_preferences"] = saved_preferences
    result["presentation"] = _session_presentation(db, session, result["candidate_sets"], result["workflow_preferences"])
    result["drafts"] = result["presentation"]["drafts"]
    pose_draft = (session.assets or {}).get("optimization_pose_draft")
    if pose_draft and pose_draft.get("next_step"):
        result["pose_preparation_draft"] = {**pose_draft["next_step"], "seed": pose_draft.get("seed"),
                                             "source": pose_draft.get("source")}
    pose_job = (session.assets or {}).get("optimization_pose_job")
    if pose_job and pose_job.get("job_id"):
        job = get_owned_job(db, session.owner_user_id, uuid.UUID(pose_job["job_id"]))
        result["pose_preparation"] = {**pose_job, "status": job.status}
    if (not any(session.assets.get(key) for key in ('protein_dataset_id', 'protein_context_id', 'prepared_receptor_id'))
            and any(field['id'] == 'protein_dataset_id' for field in result['pending_clarification_fields'])):
        from backend.agent.inputs import search_inputs
        query = next((turn['response']['input_query'] for turn in reversed(result['turns'])
            if turn['status'] == 'needs_input' and turn['research_task_id'] == result['research_task_id'] and turn['response'].get('input_query')), session.goal)
        result['input_selection'] = {'candidates': search_inputs(db, session.owner_user_id, query, protein_only=True)}
    if model_view:
        allowed_turns = set(db.scalars(select(AgentTurn.id).where(AgentTurn.session_id == session.id, AgentTurn.research_task_id == session.research_task_id)))
        result['turns'] = [t for t in result['turns'] if uuid.UUID(t['id']) in allowed_turns]
        result['proposals'] = [p for p in result['proposals'] if uuid.UUID(p['turn_id']) in allowed_turns]
        from backend.workflows.commands import design
        draft = design(db, session)
        result["scientific_state"] = {"draft_id": str(draft.id), "revision": draft.revision,
            "assets": draft.assets, "values": draft.values, "provenance": draft.provenance}
        if result["presentation"]["active_round_id"]:
            run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
            result["scientific_state"]["workflow"] = {"id": str(run.id), "status": run.status,
                "plan": run.plan_json, "version": run.plan_version, "hash": run.plan_hash,
                "execution_binding": run.execution_binding}
        result["scientific_state"]["active_runs"] = [{"id": str(run.id), "status": run.status,
            "plan": run.plan_json, "execution_binding": run.execution_binding}
            for run in db.scalars(select(WorkflowRun).join(ActionProposal, ActionProposal.workflow_id == WorkflowRun.id)
                .where(ActionProposal.session_id == session.id, ActionProposal.status == "approved",
                    WorkflowRun.owner_user_id == session.owner_user_id, WorkflowRun.research_task_id == session.research_task_id, WorkflowRun.status.in_(["approved", "running", "cancel_requested"]))
                .distinct().order_by(WorkflowRun.created_at.desc()).limit(3))]
        result["pending_proposals"] = [{"id": str(p.id), "kind": p.kind, "turn_id": str(p.turn_id)}
            for p in db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id,
                ActionProposal.status == "pending", ActionProposal.turn_id.in_(allowed_turns)).order_by(ActionProposal.created_at.desc()).limit(20))]
        result["task_summary"] = [{"source_turn_id": str(t.id), "user_goal": t.request["message"],
            "status": t.status, "resolved_intent": t.audit.get("resolved_intent"),
            "saved_effects": t.audit.get("committed_effects", []), "proposal_id": t.response.get("proposal_id")}
            for t in db.scalars(select(AgentTurn).where(AgentTurn.session_id == session.id, AgentTurn.research_task_id == session.research_task_id,
                AgentTurn.audit["trigger"].as_string().is_(None),
                (AgentTurn.audit["resolved_intent"].as_string() != "ask") | (AgentTurn.status == "needs_input") |
                AgentTurn.request["intent"].as_string().not_in(["auto", "ask"]))
                .order_by(AgentTurn.created_at.desc()).limit(12))]
    if session_values(session).get("delete_edit_spec_id"):
        from backend.models import DeleteEditSpec
        edit = db.get(DeleteEditSpec, uuid.UUID(session_values(session)["delete_edit_spec_id"]))
        if edit and edit.owner_user_id == session.owner_user_id:
            result["delete_edit"] = {"id": str(edit.id), "mode": edit.specification["edit"]["mode"]}
    for item in result["proposals"]:
        origin = db.get(AgentTurn, uuid.UUID(item["turn_id"]))
        origin_task_id = origin.research_task_id or (task.id if legacy_task and origin.created_at <= task.created_at else None)
        item["research_task_id"] = str(origin_task_id) if origin_task_id else None
        if item["execution"].get("job_id"):
            job = get_owned_job(db, session.owner_user_id, uuid.UUID(item["execution"]["job_id"]))
            item["job_status"] = job.status
        if item["execution"].get("workflow_id"):
            run = owned_workflow(db, uuid.UUID(item["execution"]["workflow_id"]), session.owner_user_id)
            item["workflow"] = workflow_status_dict(db, run,
                session_preferences=result["workflow_preferences"] if run.id == session.active_workflow_id else None)
    if session.assets.get("protein_context_id"):
        try:
            context = get_owned_dataset(db, uuid.UUID(session.assets["protein_context_id"]), session.owner_user_id)
        except ResourceNotFound:
            result['last_error'] = 'RESOURCE_NOT_FOUND'
        else:
            result['context_spec'] = _context_spec(context)
    prepared_id = session.assets.get('prepared_receptor_id') or (result.get('context_spec') or {}).get('prepared_receptor_id')
    if prepared_id:
        prepared = get_owned_dataset(db, uuid.UUID(prepared_id), session.owner_user_id)
        meta = prepared.meta or {}
        result['prepared_receptor'] = {
            "id": str(prepared.id), "name": prepared.name, "status": prepared.status,
            **{key: deepcopy(meta[key]) for key in (
                "version", "source", "preparation", "edits", "artifacts", "capabilities",
                "execution", "failure_artifacts", "warnings",
            ) if key in meta},
            "created_at": prepared.created_at.isoformat() if prepared.created_at else None,
            "updated_at": prepared.updated_at.isoformat() if prepared.updated_at else None,
        }
    if session.preparation_job_id:
        job = get_owned_job(db, session.owner_user_id, session.preparation_job_id)
        result["preparation"] = {"job_id": str(job.id), "status": job.status}
    if result["presentation"]["active_round_id"]:
        from backend.models import DesignDraft
        draft = db.get(DesignDraft, session.id)
        if draft is None and session.input_revision:
            raise WorkflowError("INPUT_UNVERIFIED", "Create a new session with current input bindings", 409)
        ids = (draft.condition_ids or {}).get(str(session.active_workflow_id), []) if draft else []
        run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
        result["workflow"] = workflow_status_dict(db, run, session_preferences=result["workflow_preferences"])
        result["workflow"]["prefilter_conditions"] = [{"id": key, **rule} for key, rule in zip(ids, run.plan_json["postprocessing"]["prefilters"])]
    if session.phase in {"cancel_requested", "canceled"}:
        result["process_termination_confirmed"] = False
    if not model_view:
        from backend.agent.clarification import count_bounds, engine_options, planning_state
        result['clarification_mode'] = clarification_mode(session, task)
        controls = result
        if result["presentation"]["active_round_id"]:
            controls = {**result, 'workflow': {'status': run.status, 'plan': run.plan_json}}
        active = active_state(planning_state(controls))
        if staged:
            staged['controls'] = _staged_controls(result, active)
            if 'engine' in staged['controls']:
                staged['engine_options'] = engine_options(controls, active=active, all_routes=True)
        options = engine_options(controls, active=active)
        result['engine_options'] = options
        bounds = count_bounds(options, active.generation.get('engine'))
        for field in result['pending_clarification_fields']:
            if field['type'] in {'engine', 'count'}:
                field['engines'] = options
                if bounds:
                    field.update(min=bounds[0], max=bounds[1])
    return result


def execute_action(db, session, turn, request, *, completing_edit=False):
    if request.intent in {'prepare', 'save_site', 'prepare_postprocessing', 'retry_postprocessing'}:
        from backend.services.task_plans import require_editable
        require_editable(db, session, turn)
    if request.intent == 'task_plan':
        from backend.services.task_plans import save
        result = save(db, session, turn, request.task_plan.model_dump(mode='json'), completing_edit=completing_edit)
        result['warnings'] = [*request.task_plan._validation_warnings, *result['warnings']]
        return result
    if request.intent == "prepare_postprocessing":
        choice = (turn.audit.get("postprocessing_choice") or {}).get("choice") or "run"
        return prepare_postprocessing(db, session, turn, {"choice": choice, "evidence": request.message,
            "selection": request.selection.model_dump(mode="json", exclude_unset=True) if request.selection else None})
    if request.intent in {"bind", "select_context"}:
        reply = change_inputs(db, session, turn, request)
    elif request.intent == "prepare":
        try:
            reply = prepare_proposal(db, session, turn)
        except HTTPException as exc:
            if exc.status_code not in {400, 422}:
                raise
            from backend.agent.clarification import issue_fields, presentation_fields
            fields = presentation_fields([*session.pending_requirements, 'valid_structure_selection'],
                                         pending_clarification_fields(db, session))
            task = db.get(ResearchTask, session.research_task_id)
            reply = {'message': str(exc.detail)}
            issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
    elif request.intent == 'save_site':
        from backend.agent.clarification import issue_fields
        from backend.services.binding_sites import create_site
        from backend.services.prepared_receptors import get_prepared_receptor
        from backend.services.task_plans import edit_binding, finish_edit, require_no_pending_edit, stop
        task = db.get(ResearchTask, session.research_task_id)
        fields = [field for field in pending_clarification_fields(db, session) if field['type'] != 'structure']
        if fields and edit_binding(task):
            require_no_pending_edit(task)
        receptor_id = session.assets.get('prepared_receptor_id')
        if not receptor_id:
            raise WorkflowError('PREPARED_RECEPTOR_REQUIRED', 'Prepare a receptor before defining a site', 422)
        prepared = get_prepared_receptor(uuid.UUID(receptor_id), db, session.owner_user_id)
        if prepared['status'] != 'ready' or not request.values.get('site'):
            raise WorkflowError('SITE_REQUIRED', 'Complete preparation and define a site first', 422)
        if request.values.get('prepared_artifact_sha256') not in {None, prepared['artifacts']['prepared_complex']['sha256']}:
            raise WorkflowError('INPUT_CHANGED', 'Prepared artifact binding changed', 409)
        context = create_site({'version': 4, 'name': request.values.get('name', 'Binding site'),
            'prepared_receptor_id': receptor_id,
            'prepared_artifact_sha256': prepared['artifacts']['prepared_complex']['sha256'],
            'site': request.values['site'], 'generation_reference': request.values.get('generation_reference'), 'input_parameters': request.values.get('input_parameters')}, db, session.owner_user_id)
        from backend.workflows.commands import update_inputs, design
        draft = design(db, session)
        update_inputs(db, draft, 'bind', {'protein_context_id': context['id']})
        session.assets, session.input_revision = dict(draft.assets), draft.revision
        session.confirmed_fields = {}
        if edit_binding(task):
            finish_edit(task, keep_hold=True)
            stop(db, session, cancel=True)
        if (task.workflow_preferences or {}).get('_hold_plan'):
            mark_staged_edit(session, task, turn)
        if task and 'site_request' in (task.workflow_preferences or {}):
            task.workflow_preferences = {key: value for key, value in task.workflow_preferences.items() if key != 'site_request'}
        session.active_workflow_id, session.phase = None, 'ready_for_planning'
        if context.get('compatibility'):
            session.assets = {**session.assets, 'context_validation_job_id':context['compatibility']['job_id']}
            session.phase = 'preparing'
        for proposal in db.scalars(select(ActionProposal).where(
                ActionProposal.session_id == session.id,
                ActionProposal.status.in_(['pending', 'approved']))).all():
            if proposal.status == 'pending' or (
                    proposal.kind == 'postprocessing' and not (proposal.execution or {}).get('job_id')):
                proposal.status = 'stale'
        reply = {'message': turn_text(turn, '位点已保存，尚未启动生成计算。', 'The site has been saved. Generation has not started.'), 'protein_context_id': context['id']}
        issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
    elif request.intent == "selection":
        from backend.workflows.results import select_candidates, selection_artifacts
        run, job_id = _selection_source(db, session)
        job, task, rows = load_tarpass_results(db, user_id=session.owner_user_id, job_id=job_id)
        artifact_hash = file_sha256(resolve_job_artifact(job, task.output_payload["results_json"]))
        artifacts = selection_artifacts(job, task)
        pending = list(_pending_selections(db, session))
        base = _selection_base(db, session, pending, job.id, artifact_hash, artifacts)
        selection = _selection_spec(base, request.selection)
        matched_count, _, molecule_ids, _ = select_candidates(rows, selection)
        payload = {"postprocessing_job_id": str(job.id), "selection": selection.model_dump(mode="json"),
                   "artifact_hash": artifact_hash, "artifacts": artifacts}
        proposal, reused = create_proposal(db, session, turn, "selection", payload, workflow=run)
        if reused and proposal not in pending:
            raise WorkflowError("ACTION_STALE", "Selection belongs to another research task", 409)
        for old in pending:
            if old.id != proposal.id:
                old.status = "stale"
        if reused:
            message = turn_text(turn, "筛选条件未变。请确认现有卡片，保存候选集。",
                "Selection criteria are unchanged. Confirm the existing card to save the candidate set.")
        else:
            message = turn_text(turn, "筛选方案已生成，候选集尚未保存。", "The selection draft is ready. The candidate set has not been saved.")
        reply = {"message": message, "proposal_id": str(proposal.id), "reused": reused,
                 "matched_count": matched_count, "selected_count": len(molecule_ids)}
    else:
        run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
        steps = {s.step_key: s for s in workflow_steps(db, run.id)}
        if run.status != "failed" or steps["generation"].status != "succeeded" or steps["postprocessing"].status != "failed":
            raise WorkflowError("RETRY_NOT_AVAILABLE", "Only failed postprocessing with successful generation can be retried", 409)
        return prepare_postprocessing(db, session, turn, {'choice': 'run', 'evidence': 'user requested postprocessing retry'})
    return reply


def clarification_mode(session, task):
    from backend.agent.research_safety import action_clearance
    from backend.services.task_plans import ACTIVE
    if (not task or task.id != session.research_task_id or task.owner_user_id != session.owner_user_id
            or task.state not in {'allowed', 'unassessed'}
            or session.phase in {'locked', 'blocked', 'canceled', 'cancel_requested', 'archived'}):
        return 'blocked'
    if (task.pending_turn_id or session.phase in {'preparing', 'executing', 'analyzing'}
            or (task.task_plan or {}).get('state') in ACTIVE):
        return 'busy'
    assessment = task.assessment or {}
    if (assessment.get('locked') or assessment.get('blocked_assessment') or assessment.get('pending_id')
            or assessment.get('decision') == 'refuse' or assessment.get('state') == 'blocked'
            or assessment.get('task_id', str(task.id)) != str(task.id)
            or assessment.get('revision', task.revision) != task.revision
            or 'goal_hash' in assessment and assessment['goal_hash'] != digest(task.goal)):
        return 'blocked'
    if (task.task_plan or {}).get('state') == 'waiting_input':
        return 'answer'
    if action_clearance(task):
        return 'save'
    # Paused plans cannot consume queued turns.
    return 'busy' if (task.task_plan or {}).get('state') == 'paused' else 'review'


def card_scope(db, session, task, state):
    # Bind the review to the same inputs, goal, draft and complete set of questions.
    workflow = None
    if session.active_workflow_id:
        run = owned_workflow(db, session.active_workflow_id, session.owner_user_id)
        if run.research_task_id != task.id:
            raise WorkflowError('ACTION_STALE', 'The active workflow belongs to another task.', 409)
        workflow = [str(run.id), run.plan_version, run.status, run.plan_json]
    return digest([str(session.id), str(task.id), session.goal, task.goal, session.phase,
                   workflow, fingerprint(db, session), session.assets,
                   session.confirmed_fields, task.task_plan, task.workflow_preferences,
                   state.get('scientific_state'), state.get('pending_proposals'),
                   state.get('pending_clarification_turn_id'), state['pending_requirements'],
                   state.get('pending_clarification_fields')])


def purpose_requirement(db, session, task, submission):
    from backend.agent.clarification import issued_purpose
    source = db.get(AgentTurn, submission.source_turn_id, populate_existing=True)
    if not source or source.response.get('safety_decision') != 'clarify':
        return None
    evidence = source.audit.get('safety') or {}
    requirement = issued_purpose(source)
    if (source.session_id != session.id or source.research_task_id != task.id
            or source.status != 'needs_input' or source.audit.get('retained_questions')
            or evidence.get('decision') != 'clarify' or evidence.get('origin_turn_id') != str(source.id)
            or evidence.get('task_id') != str(task.id) or evidence.get('goal_hash') != digest(task.goal)
            or not 0 < evidence.get('revision', 0) <= task.revision
            or source.response.get('input_revision') != session.input_revision
            or source.response.get('task_plan_version') != (task.task_plan or {}).get('version', 0)
            or 'purpose_inputs' in source.audit and source.audit['purpose_inputs'] != digest(fingerprint(db, session))
            or requirement not in session.pending_requirements
            or requirement not in source.response.get('missing_requirements', [])):
        raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
    return requirement


def resolve_card(db, session, task, state, submission, has_message=False):
    from backend.agent.clarification import resolve_submission, planning_state
    language = (task.workflow_preferences or {}).get('reply_language', 'en')
    if submission.staged_proposal_id is not None:
        edit = _checked_edit(db, session, task, submission.source_turn_id)
        if (str(submission.staged_proposal_id) != (edit['proposal_id'] or 'unsigned')
                or has_message
                or state.get('pending_clarification_turn_id') not in (None, edit['source_turn_id'])
                or state['pending_requirements'] and state.get('pending_clarification_turn_id', edit['source_turn_id']) is None):
            raise WorkflowError('EDIT_CHANGED', interface_text(language,
                '暂存内容已变化，请刷新后再修改。', 'Refresh the current edit.'), 409)
        controls = _staged_controls(state, active_state(planning_state(state)))
        if not submission.answers.keys() <= controls.keys():
            raise WorkflowError('INVALID_INPUT', interface_text(language, '请选择可修改的暂存设置。', 'Choose an editable draft setting.'), 422)
        resolved = resolve_submission(submission, {**state, 'pending_requirements': list(submission.answers),
            'pending_clarification_turn_id': edit['source_turn_id'], 'pending_clarification_fields': []},
            allow_switch=True)
        if any(value == controls[key] for key, value in resolved['choices'].items()):
            raise WorkflowError('INVALID_INPUT', interface_text(language, '请只提交有变化的设置。', 'Submit only changed settings.'), 422)
        resolved['remaining'] = state['pending_requirements']
    else:
        resolved = resolve_submission(submission, state)
    if (task.task_plan or {}).get('state') == 'waiting_input' and resolved['choices']:
        raise WorkflowError('SESSION_BUSY', 'Answer the running task before editing the plan.', 409)
    check_pending_edit(db, session, task)
    edit = staged_edit(db, session, task)
    purpose = purpose_requirement(db, session, task, submission)
    if purpose:
        if set(resolved['text']) != {purpose} or resolved['choices'] or submission.staged_proposal_id:
            raise WorkflowError('INVALID_INPUT', interface_text(language,
                '请先单独提交研究目的。', 'Submit the research purpose separately first.'), 422)
        resolved['purpose'] = purpose
    if (edit and not purpose and edit['source_turn_id'] != str(submission.source_turn_id)
            or not edit and isinstance((task.workflow_preferences or {}).get('_hold_plan'), dict)):
        raise WorkflowError('CLARIFICATION_CHANGED', 'This clarification has expired.', 409)
    return resolved


def submit_request(db, session, request):
    binding = (session.assets or {}).get('module_assistant')
    if binding:
        if request.intent != 'ask' or request.module_context is None or request.attachments or request.values or request.task_plan or request.selection:
            raise WorkflowError('INVALID_INPUT', 'Module assistants only accept questions and parameter suggestions', 422)
        from backend.agent.module_assistant import page_context
        try:
            page_context(db, session.owner_user_id, binding, request.module_context)
        except ValueError as exc:
            raise WorkflowError('INVALID_INPUT', str(exc), 422) from exc
    elif request.module_context is not None:
        raise WorkflowError('INVALID_INPUT', 'Module context requires a module conversation', 422)
    if request.intent == "auto" and not request.message.strip() and not request.attachments:
        raise WorkflowError("EMPTY_MESSAGE", "Send a message or an attachment", 422)
    if request.attachments and request.intent not in {"auto", "ask"}:
        raise WorkflowError("INVALID_INPUT", "Attachments require a conversation turn", 422)
    if request.intent in {"plan", "modify"} and session.phase in {"cancel_requested", "canceled", "archived"}:
        raise WorkflowError("SESSION_BUSY", "The current session cannot create another plan", 409)
    structured = bool(request.edit_source_turn_id or request.clarification_submission)
    turn, claimed = claim_turn(db, session, request, queued=True, defer_insert=structured)
    if not claimed:
        return turn
    from backend.agent.research_safety import claim_assessment, ensure_task, pending_active
    if turn.research_task_id and request.intent != "new_task" and turn.research_task_id != session.research_task_id:
        raise WorkflowError("INPUT_CHANGED", "The turn belongs to another research task", 409)
    from backend.models import ResearchTask
    if structured or turn.research_task_id:
        # Never create or reassign a research task while resolving an old UI control.
        task = db.scalar(select(ResearchTask).where(ResearchTask.id == (turn.research_task_id or session.research_task_id),
            ResearchTask.owner_user_id == session.owner_user_id).with_for_update().execution_options(populate_existing=True))
    else:
        task = ensure_task(db, session.owner_user_id, request.message or session.goal, session=session,
                           new=request.intent == "new_task")
    if task is None:
        raise WorkflowError('RESOURCE_NOT_FOUND', 'Research task not found', 404)
    if structured and session.active_workflow_id:
        workflow = db.get(WorkflowRun, session.active_workflow_id)
        if not workflow or workflow.owner_user_id != session.owner_user_id or workflow.research_task_id != task.id:
            raise WorkflowError('ACTION_STALE', 'The active workflow belongs to another task.', 409)
    if task.pending_turn_id != turn.id and pending_active(db, task):
        raise WorkflowError('SAFETY_ASSESSMENT_REQUIRED', 'Another assessment is in progress', 409)
    turn.research_task_id = task.id
    if request.edit_source_turn_id:
        from backend.agent.research_safety import require_task
        from backend.services import task_plans
        from backend.services.agent_turns import save_clarification
        turn.audit = turn.audit or {}
        if request.intent == 'discard_edit':
            discard_edit(db, session, task, turn, request.edit_source_turn_id)
            db.add(turn)
        else:
            task = require_task(db, task.id, session.owner_user_id)
            edit = _checked_edit(db, session, task, request.edit_source_turn_id)
            language = request.interface_language or task.workflow_preferences.get('reply_language', 'en')
            if request.intent == 'clear_draft':
                if edit['proposal_id']:
                    raise WorkflowError('EDIT_CHANGED', 'Only an unsigned draft can be cleared.', 409)
                task.workflow_preferences = task_plans.restore_choices(task.workflow_preferences, {})
                session.pending_requirements = []
                session.phase = 'waiting_input' if session.assets else 'awaiting_upload'
                turn.audit = {'resolved_intent': request.intent, 'execution_revision': session.input_revision}
                turn.status = 'completed'
                turn.response = {'message': interface_text(language, '已清空草稿要求，附件已保留。',
                    'Draft settings cleared. Attachments are unchanged.')}
                db.add(turn)
            else:
                state = snapshot(db, session, model_view=True)
                db.add(turn)
                db.flush()
                save_clarification(db, session, task, turn, state,
                    {'choices': {}, 'remaining': session.pending_requirements, 'text': {}}, language, finish=True)
        db.flush()
        session.updated_at = session.last_user_activity_at = utcnow()
        return turn
    if request.clarification_submission:
        from backend.agent.clarification import choice_label
        from backend.services.agent_turns import save_clarification
        mode = clarification_mode(session, task)
        if mode in {'blocked', 'busy'}:
            raise WorkflowError('SESSION_BUSY', 'The current session cannot accept changes.', 409)
        # Use the same bound inputs and workflow as the planner, including saved interaction constraints.
        state = snapshot(db, session, model_view=True)
        submission = request.clarification_submission
        language = request.interface_language or (task.workflow_preferences or {}).get('reply_language', 'en')
        resolved = resolve_card(db, session, task, state, submission, bool(request.message or request.display_message))
        if submission.review_before_save and (resolved['text'] or mode != 'review'):
            raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the card before reviewing.', 409)
        label = choice_label(resolved['choices'], language)
        text = '\n'.join(resolved['text'].values())
        if not text and not submission.review_before_save:
            from backend.agent.research_safety import require_task
            task = require_task(db, task.id, session.owner_user_id)
        db.add(turn)
        db.flush()
        turn.request = {**turn.request, 'message': text or label,
                        'display_message': '\n'.join(filter(None, (label, text)))[:4000]}
        turn.audit = {**turn.audit, 'clarification': resolved, 'reply_language': language}
        if submission.review_before_save or resolved.get('purpose'):
            turn.audit = {**turn.audit, 'card_scope': card_scope(db, session, task, state),
                          'review_revision': task.revision}
        elif not text:
            save_clarification(db, session, task, turn, state, resolved, language)
            session.updated_at = session.last_user_activity_at = utcnow()
            return turn
    claim_assessment(task, turn)
    if not session.goal and not request.clarification_submission and request.message.strip():
        session.goal = request.message.strip()[:4000]
    session.updated_at = utcnow()
    session.last_user_activity_at = utcnow()
    return turn


def reconcile_session(db, session):
    try:
        with db.begin_nested():
            _sync_session(db, session)
            if session.pending_requirements and session.phase in {'waiting_input', 'awaiting_selection', 'awaiting_site'}:
                _ensure_question_source(db, session)
    except (ResourceNotFound, WorkflowError) as error:
        if error.code != 'RESOURCE_NOT_FOUND':
            raise
        session.phase = 'awaiting_selection'
        session.last_error = error.code
        if session.assets.get('protein_context_id'):
            session.pending_requirements = list(dict.fromkeys([*session.pending_requirements, 'protein_context_id']))


def _ensure_question_source(db, session):
    """A binding or stage transition can leave questions without a submit-capable turn."""
    from backend.agent.clarification import issue_fields
    from backend.services.task_plans import internal_turn
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    if not task or task.pending_turn_id or task.state != 'allowed' or (task.task_plan or {}).get('state') == 'waiting_input':
        return
    version = (task.task_plan or {}).get('version', 0)
    staged = staged_edit(db, session, task)
    source, fields = _pending_clarification(db, session, version,
        edit_source=staged['source_turn_id'] if staged else None)
    if source:
        return
    key = digest([session.input_revision, version, fields, staged['source_turn_id'] if staged else None])
    turn = internal_turn(db, session, task, f'pending:{key}', session_text(db, session,
        '请补充剩余的输入。', 'Complete the remaining inputs.'))
    reply = dict(turn.response)
    issue_fields(session, reply, fields, version)
    turn.status, turn.response = 'needs_input', reply
    if staged:
        mark_staged_edit(session, task, turn)


def _method_state(session, task, context, seed_source):
    assets = dict(session.assets)
    if seed_source:
        assets['optimization_seed'] = seed_source
    return {'assets': assets, 'task_plan': task.task_plan, 'workflow_preferences': task.workflow_preferences,
            'context_spec': {**(context.meta or {}), 'status': getattr(context, 'status', 'ready')}}


def needs_engine_choice(db, session, task, context, engine, seed_source):
    from backend.agent.clarification import available_engines, issue_fields, presentation_fields
    from backend.services.task_plans import internal_turn

    available = available_engines(_method_state(session, task, context, seed_source))
    if engine in available:
        return False
    requirement, message = engine_question(available, session_interface_language(db, session))
    session.phase = 'waiting_input'
    fields = presentation_fields([*session.pending_requirements, requirement], pending_clarification_fields(db, session))
    session.last_error = None
    key = digest([str(context.id), session.input_revision, (task.task_plan or {}).get('version'), engine, available])
    turn = internal_turn(db, session, task, f'method-required:{key}', message)
    turn.status = 'needs_input'
    reply = dict(turn.response)
    issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
    turn.response = reply
    return True


def _sync_session(db, session):
    if isinstance(session, AgentSession):
        db.flush()
        db.refresh(session, with_for_update=True)
    now = utcnow()
    for turn in db.scalars(select(AgentTurn).where(AgentTurn.session_id == session.id, AgentTurn.status == "running", AgentTurn.lease_until < now)):
        interrupt_turn(db, session, turn)
    if session.phase == 'cancel_requested':
        _reconcile_session(db, session)
        return
    if session.phase in {'canceled', 'archived'}:
        return
    if session.active_workflow_id and session.phase in {'executing', 'analyzing', 'awaiting_workflow_approval', 'awaiting_postprocessing_approval'}:
        run = db.get(WorkflowRun, session.active_workflow_id)
        if run and run.status in {'cancel_requested', 'canceled'}:
            # A workflow canceled through its own API must also stop its automatic continuation.
            from backend.services.task_plans import stop
            stop(db, session, cancel=True)
            for turn_id in list(db.scalars(select(AgentTurn.id).where(AgentTurn.session_id == session.id,
                    AgentTurn.research_task_id == session.research_task_id, AgentTurn.status.in_(['queued', 'running']),
                    AgentTurn.audit['trigger'].as_string().in_(['task_plan', 'reading'])))):
                stop_turn(db, session, turn_id)
            session.phase = 'cancel_requested'
            db.flush()
            _reconcile_session(db, session)
            return
    explicit_turn = db.scalar(select(AgentTurn.id).where(
        AgentTurn.session_id == session.id,
        AgentTurn.status.in_(["queued", "running"]),
        AgentTurn.audit["trigger"].as_string().is_(None),
    ).order_by(AgentTurn.created_at).with_for_update().limit(1))
    if explicit_turn:
        return
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    if task and task.state == 'blocked':
        session.pending_requirements = []
        return
    if (session.assets or {}).get('module_assistant'):
        return
    if session.research_task_id:
        continue_reading(db, session)
    from backend.services import task_plans
    if session.research_task_id and task_plans.advance(db, session):
        return
    _reconcile_session(db, session)
    if session.phase in {"canceled", "cancel_requested"}:
        return
    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
    active_turn = db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session.id,
        AgentTurn.status.in_(['queued', 'running'])).order_by(AgentTurn.created_at).with_for_update().limit(1))
    from backend.agent.research_safety import action_clearance
    if session.phase == 'ready_for_planning' and session.pending_requirements:
        session.phase = 'waiting_input'
    if (task and action_clearance(task) and not task.pending_turn_id and not active_turn
            and session.phase == 'ready_for_planning' and session.assets.get('protein_context_id')
            and not (task.workflow_preferences or {}).get('_hold_plan')):
        from backend.agent.schemas import WorkflowPlan
        from backend.workflows.commands import save_plan
        values = session_values(session)
        preferences = task.workflow_preferences or {}
        active = active_state({'task_plan': task.task_plan, 'workflow_preferences': preferences})
        future = active.workflow
        versioned = task.task_plan or {}
        preference_version = preferences.get('generation_source_version', 0)
        use_preferences = active.preferences_current and not future
        requested = active.generation
        if use_preferences:
            seed_source = preferences.get('seed_source') or session.assets.get('optimization_seed')
        else:
            seed_source = future.get('seed_source')
        engine = requested.get('engine')
        if engine and engine not in ENGINE_NAMES:
            raise WorkflowError('INVALID_INPUT', 'Choose a supported generation or optimization method', 422)
        context = get_owned_dataset(db, uuid.UUID(session.assets['protein_context_id']), session.owner_user_id)
        if not engine:
            from backend.agent.clarification import sole_engine
            engine = sole_engine(_method_state(session, task, context, seed_source),
                                 active.requirements.get('research_paradigm'))
            if engine:
                requested = {'engine': engine}
        if needs_engine_choice(db, session, task, context, engine, seed_source or session.assets.get('optimization_seed')):
            return
        if engine in {'surfgen', 'ecloudgen'} and not (not use_preferences and future.get('seed_source')):
            seed_source = None
        elif seed_source is None and engine in {'delete', 'epso'}:
            seed_source = session.assets.get('optimization_seed')
        field = 'target_num_molecules' if engine == 'ecloudgen' else 'num_molecules'
        parameters = workflow_parameters(future, requested, active.requirements)
        postprocessing = parameters['postprocessing']
        selection = parameters.get('selection', {})
        generation = parameters['generation']
        generation.setdefault(field, int(values.get(field, values.get('num_molecules', default_count(engine)))))
        if engine == 'delete':
            edit_spec_id = generation.get('edit', {}).get('edit_spec_id') or values.get('delete_edit_spec_id')
            spec = None
            if edit_spec_id:
                from backend.models import DeleteEditSpec
                try:
                    spec = db.get(DeleteEditSpec, uuid.UUID(str(edit_spec_id)))
                except (TypeError, ValueError):
                    spec = None
            context_valid = False
            if spec and spec.owner_user_id == session.owner_user_id:
                try:
                    context = validate_protein_context_for_generation(
                        db, session.owner_user_id, uuid.UUID(session.assets['protein_context_id']))
                    context_valid = file_sha256(delete_reference_path(context)) == spec.reference_sha256
                except (KeyError, ValueError, WorkflowError, DomainValidationError):
                    context_valid = False
            if not context_valid:
                source_key = digest({
                    'context': session.assets['protein_context_id'],
                    'engine': engine,
                    'seed_source': seed_source,
                    'task_plan_version': versioned.get('version', 0),
                    'generation_source_version': preference_version if use_preferences else None,
                })
                missing = task_plans.internal_turn(db, session, task, f'delete-editor-required:{source_key}',
                    session_text(db, session, 'DELETE 需要先在结构编辑器中保存编辑片段；保存后再继续创建方案。', 'Save the DELETE fragments in the structure editor before creating the plan.'))
                session.phase, session.pending_requirements = 'waiting_input', ['delete_edit_spec_id']
                missing.status = 'needs_input'
                # The saved edit is bound to the current Context reference and is checked again at submission.
                if missing.status == 'needs_input':
                    missing.response = {'message': session_text(db, session, 'DELETE 需要先在结构编辑器中保存编辑片段；保存后再继续创建方案。', 'Save the DELETE fragments in the structure editor before creating the plan.'),
                        'missing_requirements': ['delete_edit_spec_id']}
            else:
                generation = {**generation, 'edit': {
                    'mode': spec.specification['edit']['mode'], 'edit_spec_id': str(spec.id)}}
        if engine != 'delete' or (spec and context_valid):
            try:
                plan = WorkflowPlan(protein_context_id=session.assets['protein_context_id'], generator=engine,
                    template=f'{engine}_tarpass_v1', generation=generation,
                    seed_source=deepcopy(seed_source), postprocessing=postprocessing, selection=selection)
                effective_generation(plan)
            except (ValueError, DomainValidationError) as error:
                session.phase, session.pending_requirements = 'waiting_input', ['engine']
                session.last_error = 'INVALID_GENERATION_PARAMETERS'
                turn = task_plans.internal_turn(db, session, task,
                    f"parameters-required:{session.assets['protein_context_id']}:{digest(generation)}",
                    session_text(db, session,
                        '蛋白准备和位点选择已完成，尚未启动分子计算。方案参数不完整或无效。'
                        + ('EPSO 需要至少一个有效的优化目标。请核对目标和参数。'
                           if engine == 'epso' else '请重新确认计算方法，再核对方案中的参数。'),
                        'Protein preparation and site selection are complete. Molecular computation has not started. The plan parameters are incomplete or invalid. '
                        + ('EPSO requires at least one valid objective. Check the objectives and parameters.'
                           if engine == 'epso' else 'Confirm the method again and review the plan parameters.')))
                turn.status = 'needs_input'
                turn.response = {**turn.response, 'missing_requirements': ['engine'],
                    'clarification_fields': [{'requirement': 'engine', 'id': 'engine'}],
                    'validation_error': str(error)[:2000]}
                return
            source_key = digest({
                'context': session.assets['protein_context_id'],
                'workflow': plan.model_dump(mode='json'),
                'task_plan_version': versioned.get('version', 0),
                'generation_source_version': preference_version if use_preferences else None,
            })
            key = f"context-ready:{source_key}"
            turn = task_plans.internal_turn(db, session, task, key,
                session_text(db, session, '位点与模型输入已准备好，已生成下一阶段草稿。可在卡片核对模型和参数。', 'The binding site and model inputs are ready. The next-stage draft is ready for review.'))
            if not db.scalar(select(ActionProposal.id).where(ActionProposal.turn_id == turn.id)):
                save_plan(db, session, turn, plan, new=True, reuse_revision=True)
                # This turn creates a draft, so it must receive a separate approval.
                stage_turn = task_plans.internal_turn(db, session, task, key + ':stage')
                draft = task_plans.save(db, session, stage_turn, {'stage': 'generation', 'workflow': plan.model_dump(mode='json'), 'preparation': None, 'site': None})
                turn.response = {**turn.response, 'proposal_id': draft['proposal_id']}
                run = db.get(WorkflowRun, session.active_workflow_id)
                db.get(ActionProposal, run.action_proposal_id).status = 'stale'
    proposals = db.scalars(select(ActionProposal).where(ActionProposal.session_id == session.id,
        ActionProposal.status == 'approved').order_by(ActionProposal.created_at)).all()
    for proposal in proposals:
        origin = db.get(AgentTurn, proposal.turn_id)
        if proposal.kind == 'task_plan' or origin.audit.get('task_plan_event') or origin.research_task_id != session.research_task_id:
            continue
        job_id = proposal.execution.get('job_id')
        if proposal.kind == 'workflow':
            run = db.scalar(select(WorkflowRun).where(WorkflowRun.id == proposal.workflow_id,
                WorkflowRun.owner_user_id == session.owner_user_id)) if proposal.workflow_id else None
            if run is None:
                proposal.status = 'stale'
                continue
            generation = next(step for step in workflow_steps(db, run.id) if step.step_key == 'generation')
            resource_id, status = str(run.id), generation.status
            label = ('分子生成／优化', 'Molecular generation / optimization')
        elif job_id:
            job = get_owned_job(db, session.owner_user_id, uuid.UUID(job_id))
            resource_id, status = str(job.id), job.status
            label = ('蛋白准备', 'Protein preparation') if proposal.kind == 'prepare' else ('后处理', 'Postprocessing')
        else:
            continue
        if status not in {'succeeded', 'failed', 'canceled'}:
            continue
        key = uuid.uuid5(session.id, f'completion:{proposal.id}:{resource_id}:{status}')
        if db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session.id, AgentTurn.client_request_id == key)):
            continue
        following = ('', '')
        if status == 'succeeded':
            if proposal.kind == 'prepare':
                following = ('下一步请在结构编辑器中确认结合位点；保存后会生成分子计算草稿。', ' Confirm the binding site in the structure editor next. Saving it creates a molecular calculation draft.')
            elif proposal.kind != 'workflow':
                following = ('你可以让我帮助分析结果，或选择分子参与后续优化。', ' You can ask me to analyze the results or select molecules for further optimization.')
        language = session_interface_language(db, session)
        index = 0 if language == 'zh' else 1
        ending = {'succeeded': ('已完成。', ' is complete.'), 'failed': ('执行失败，已停止。请查看错误后重试或修改方案。', ' failed and has stopped. Inspect the error, then retry or revise the plan.'), 'canceled': ('已取消。', ' was canceled.')}[status]
        request = SessionTurnRequest(client_request_id=key, intent='ask', interface_language=language).model_dump(mode='json')
        db.add(AgentTurn(session_id=session.id, research_task_id=origin.research_task_id, client_request_id=key,
            request_hash=digest(request), request=request, status='completed', attempt=1,
            audit={'trigger': 'completion', 'proposal_id': str(proposal.id), 'execution_revision': session.input_revision},
            response={'message': label[index] + ending[index] + following[index]}))
        db.flush()


def history_page(db, session, *, query="", offset=0, limit=50, research_task_id=None):
    stmt = select(AgentTurn).where(AgentTurn.session_id == session.id)
    if research_task_id is not None:
        stmt = stmt.where(AgentTurn.research_task_id == research_task_id)
    if query:
        stmt = stmt.where(AgentTurn.request["message"].as_string().contains(query[:200], autoescape=True) |
                          AgentTurn.response["message"].as_string().contains(query[:200], autoescape=True) |
                          AgentTurn.response["diagnostic_notes"].as_string().contains(query[:200], autoescape=True))
    turns = [turn_out(row) for row in db.scalars(stmt.order_by(AgentTurn.created_at.desc(), AgentTurn.id.desc()).offset(offset).limit(limit))]
    proposals = [proposal_out(row) for row in db.scalars(select(ActionProposal).where(
        ActionProposal.session_id == session.id, ActionProposal.turn_id.in_([uuid.UUID(t["id"]) for t in turns])))]
    for turn in turns:
        turn["proposals"] = [p for p in proposals if p["turn_id"] == turn["id"]]
    return turns


def continuation_stopped(db, session_id, since, *, research_task_id=None):
    return db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session_id,
        (AgentTurn.audit["operation"].as_string() == "archive") | ((AgentTurn.audit["operation"].as_string() == "stop_continuation") & (AgentTurn.research_task_id == research_task_id)),
        AgentTurn.created_at > since).limit(1)) is not None


def stop_turn(db, session, turn_id):
    turn = db.scalar(select(AgentTurn).where(AgentTurn.id == turn_id, AgentTurn.session_id == session.id))
    if turn is None:
        raise WorkflowError("RESOURCE_NOT_FOUND", "Turn not found", 404)
    if turn.status not in {"queued", "running"}:
        return turn
    interrupt_turn(db, session, turn)
    if turn.status != 'interrupted':
        return turn
    turn.status = "canceled"
    turn.lease_until = None
    turn.response = {**turn.response, "message": "", "stopped_by_user": True,
        "stream_seq": turn.response.get("stream_seq", 0) + 1,
        "tools": [{**tool, "status": "canceled"} if tool.get("status") == "running" else tool
                  for tool in turn.response.get("tools", [])]}
    if turn.research_task_id:
        task = db.get(ResearchTask, turn.research_task_id)
        if task.pending_turn_id == turn.id:
            task.pending_turn_id = None
    session.last_user_activity_at = utcnow()
    return turn


def resume_turn(db, session, turn_id, *, interface_language=None):
    from sqlalchemy import func
    from backend.models import User
    source = db.scalar(select(AgentTurn).where(AgentTurn.id == turn_id, AgentTurn.session_id == session.id))
    if source is None:
        raise WorkflowError("RESOURCE_NOT_FOUND", "Turn not found", 404)
    from backend.agent.research_safety import bind_legacy_turn, claim_assessment, pending_active
    bind_legacy_turn(db,session,source)
    task = db.scalar(select(ResearchTask).where(ResearchTask.id == source.research_task_id,
        ResearchTask.owner_user_id == session.owner_user_id).with_for_update().execution_options(populate_existing=True))
    if task and task.state == 'blocked':
        raise WorkflowError('RESEARCH_TASK_BLOCKED', 'This research task is not cleared for scientific operations', 409)
    if task and task.pending_turn_id != source.id and pending_active(db, task):
        raise WorkflowError('SAFETY_ASSESSMENT_REQUIRED', 'Another assessment is in progress', 409)
    retry_new_task = source.request['intent'] == 'new_task' and source.response.get('error_code') == 'SAFETY_CHECK_UNAVAILABLE'
    if source.research_task_id != session.research_task_id and not retry_new_task:
        raise WorkflowError("INPUT_CHANGED", "The stopped turn belongs to another research task", 409)
    resumed_by = source.audit.get('resumed_by') or source.audit.get('reading_resumed_by')
    if resumed_by:
        return db.get(AgentTurn, uuid.UUID(resumed_by))
    if source.audit.get('card_scope'):
        raise WorkflowError('TURN_NOT_RECOVERABLE', 'Review the current card again.', 409)
    if source.status not in {"failed", "interrupted"}:
        raise WorkflowError("TURN_NOT_RECOVERABLE", "Only a stopped turn can be continued", 409)
    # A completion turn runs its continuation goal; once stopped there is nothing to resume.
    if source.audit.get("trigger") and (not source.audit.get("continuation") or continuation_stopped(db, session.id, source.created_at, research_task_id=source.research_task_id)):
        raise WorkflowError("TURN_NOT_RECOVERABLE", "Automatic continuation was stopped; send a new message", 409)
    count = source.audit.get("recovery_count", 0)
    if count >= 2:
        raise WorkflowError("TURN_RECOVERY_LIMIT", "This task has used its two explicit continuations", 409)
    if session.phase == "archived" or (session.phase in {"canceled", "cancel_requested"} and not retry_new_task):
        raise WorkflowError("SESSION_BUSY", "This session cannot continue the stopped task", 409)
    revision = source.audit.get("execution_revision", source.request.get("base_revision"))
    if source.request["intent"] != "ask" and revision != session.input_revision:
        raise WorkflowError("INPUT_CHANGED", "Inputs changed; send a new message for the current state", 409)
    db.scalar(select(User).where(User.id == session.owner_user_id).with_for_update())
    recent = db.scalar(select(func.count()).select_from(AgentTurn).join(AgentSession).where(
        AgentSession.owner_user_id == session.owner_user_id, AgentTurn.created_at > utcnow() - timedelta(hours=1),
        AgentTurn.audit["recovery_of"].as_string().is_not(None)))
    if recent >= 10:
        raise WorkflowError("TURN_RECOVERY_RATE_LIMIT", "Too many continuations; try again later", 429)
    client_id = str(uuid.uuid4())
    submission = source.request.get('clarification_submission')
    if submission and submission['task_plan_version'] != (task.task_plan or {}).get('version', 0):
        raise WorkflowError('PLAN_CHANGED', 'Refresh the clarification before continuing.', 409)
    request = SessionTurnRequest.model_validate({**source.request, "client_request_id": client_id,
        **({'clarification_submission': {**submission, 'request_id': client_id}} if submission else {}),
        "base_revision": session.input_revision, "retry": False,
        "interface_language": interface_language or session_interface_language(db, session)})
    row, _ = claim_turn(db, session, request, queued=True)
    row.research_task_id = source.research_task_id
    root = source.audit.get("command_turn_id", str(source.id))
    row.audit = {"recovery_of": str(source.id), "recovery_count": count + 1, "command_turn_id": root,
        "checkpoint": source.audit.get("checkpoint"), "execution_revision": session.input_revision,
        **({'pending_review': source.audit['pending_review']} if source.audit.get('pending_review') else {}),
        "source_read_state": source.audit.get("source_read_state", {}),
        "committed_effects": source.audit.get("committed_effects", []),
        **{key: source.audit[key] for key in ("trigger", "proposal_id", "continuation", "clarification", "choices_saved") if source.audit.get(key)}}
    if row.research_task_id:
        claim_assessment(task, row)
    source.audit = {**source.audit, "resumed_by": str(row.id)}
    return row


def continue_reading(db, session):
    from backend.agent.session_chat import is_reading_turn

    if session.phase in {'paused', 'cancel_requested', 'canceled', 'archived'}:
        return
    recent = select(AgentTurn).where(AgentTurn.session_id == session.id,
        AgentTurn.research_task_id == session.research_task_id,
        AgentTurn.audit['trigger'].as_string().is_distinct_from('task_plan')).order_by(
            AgentTurn.created_at.desc(), AgentTurn.id.desc())
    source = db.scalar(recent.limit(1))
    if source is None or source.audit.get('pending_review') or source.audit.get('reading_stopped'):
        return
    paused = source.status == 'completed' and source.response.get('investigation_status') == 'paused'
    interrupted = source.status == 'interrupted' or (source.status == 'failed' and source.response.get('retryable'))
    if not paused and not interrupted:
        return
    if interrupted and (not is_reading_turn(source.audit.get('trigger'), source.audit.get('tools', []))
            or not (source.audit.get('source_read_state') or source.audit.get('diagnostic_state'))):
        return
    effects = [*source.response.get('committed_effects', []), *source.audit.get('committed_effects', [])]
    if any(effect['kind'] != 'inputs_saved' for effect in effects) or source.audit.get('reading_resumed_by'):
        return
    if continuation_stopped(db, session.id, source.created_at, research_task_id=session.research_task_id):
        source.audit = {**source.audit, 'reading_stopped': True}
        return
    if source.audit.get('trigger') == 'reading':
        limit = 3
        triggers = db.scalars(recent.with_only_columns(AgentTurn.audit['trigger'].as_string()).limit(limit)).all()
        if triggers == ['reading'] * limit:
            source.audit = {**source.audit, 'reading_stopped': True}
            source.response = {**source.response, 'investigation_status': 'blocked',
                'message': session_text(db, session, f'已连续自动续读 {limit} 次，读取位置和已有结果已保留。请发送新消息继续。',
                    f'Automatic reading stopped after {limit} continuations. Your progress is saved. Send a new message to continue.')}
            db.flush()
            return
    progress = source.audit.get('source_read_state') or source.audit.get('diagnostic_state') or {}
    previous = source.audit.get('reading_progress')
    stalled = source.audit.get('reading_stalled', 0) + 1 if progress == previous else 0
    if stalled >= 2:
        source.audit = {**source.audit, 'reading_stalled':stalled}
        source.response = {**source.response, 'investigation_status':'blocked',
            'message':(source.response.get('message') or '') + '\n\n' + session_text(db, session, '连续两次读取没有取得进展，已停止自动续读；读取位置与已有结果已保留。', 'Reading made no progress in two consecutive attempts. Automatic continuation has stopped; your reading progress and results have been saved.')}
        db.flush()
        return
    task = db.get(ResearchTask, session.research_task_id)
    if task.task_plan and (task.task_plan['state'] in {'paused','pause_requested','blocked','waiting_input'} or (
            task.task_plan.get('run', {}).get('deadline') and utcnow() >= datetime.fromisoformat(task.task_plan['run']['deadline']))):
        return
    identity = uuid.uuid5(source.id, 'continue-reading')
    intent = source.audit.get('resolved_intent', source.request['intent'])
    intent = intent if intent in {'ask','plan','modify'} else 'ask'
    request = SessionTurnRequest.model_validate({**source.request, 'client_request_id':identity,
        'intent':intent, 'base_revision':session.input_revision, 'retry':False, 'attachments':{}, 'values':{}})
    body = request.model_dump(mode='json')
    row = AgentTurn(id=identity, session_id=session.id, research_task_id=session.research_task_id,
        client_request_id=identity, request_hash=digest(body), request=body, status='queued', attempt=1,
        response={}, audit={'trigger':'reading', 'execution_revision':session.input_revision,
            'reading_progress':progress, 'reading_stalled':stalled,
            'source_read_state':source.audit.get('source_read_state', {}), 'diagnostic_state':source.audit.get('diagnostic_state', {})})
    db.add(row)
    source.audit = {**source.audit, 'reading_resumed_by':str(row.id)}
    source.response = {**source.response, 'investigation_status':'continuing',
        'message':source.response.get('message') or session_text(db, session, '已保存读取位置，将继续查看并回答。', 'Reading progress has been saved. I will continue reviewing it and respond.')}
    db.flush()
