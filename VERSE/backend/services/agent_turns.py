"""Durable conversation turns shared by the HTTP API and workflow worker."""
import asyncio
import logging
import re
import time
import unicodedata
import uuid
from datetime import timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import aliased
from pydantic_ai.usage import RunUsage

from backend.agent import count_edit
from backend.agent.clarification import (available_engines, field_key, issue_fields, new_questions, planning_state,
                                         presentation_fields, question_key, remaining_fields, sole_engine)
from backend.agent.facts import count_limit
from backend.agent.language import interface_text, session_interface_language, turn_text
from backend.agent.errors import exception_details, failure_details, log_failure
from backend.agent.catalog import CATALOG
from backend.agent.context import needs_source_read_state, summarize_component_ids
from backend.agent.deps import AgentDeps
from backend.agent.runner import diagnostic, Budget
from backend.agent.presentation import commit_outcome, display_outcome, present_agent_response
from backend.agent.reply_guards import commit_feedback, compose_commit_reply, final_guards, unverified_receipt
from backend.agent.language import filter_receipt, read_only_text
from backend.agent.schemas import AgentPageContext, WorkflowPlan, AgentResponse
from backend.agent.plan_state import active_state, holding_plan, merge_parameters, method_generation, paradigm
from backend.agent.preparation import (invalid_metric_edits, objective_changes, postprocessing_conflict, research_parameters,
                                       scope_decision, scoped_workflow, semantic_stage_request)
from backend.agent.session_schemas import SemanticIntent, SessionTurnRequest, SessionDecision, dump_decision
from backend.agent.session_chat import answer, can_pause_reading, edit_parameter, edit_question, parse_intent, post_commit_reply
from backend.agent.user_settings import personal_config, personal_proxy, public_client
from backend.config import settings
from backend.db import SessionLocal
from backend.models import AgentSession, AgentTurn, DatasetFile, ResearchTask, ActionProposal, WorkflowRun
from backend.routers.agent import _get_service, _get_knowledge
from backend.services import agent_sessions as service, task_plans
from backend.services.jobs import DomainValidationError, validate_protein_context_for_generation
from backend.services.results import ResultServiceError
from backend.services.workflows import (WorkflowError, owned_workflow, persist_workflow_preview,
    record_workflow_interaction, claim_planning_request, link_planning_workflow, mark_planning_failed)
from backend.realtime import get_sync_redis_client, publish_user_event_sync
from backend.utils import utcnow
from backend.workflows.bindings import compact_fingerprint

logger = logging.getLogger("backend-agent")


def publish_turn(user_id, turn):
    try:
        with get_sync_redis_client() as client:
            publish_user_event_sync(user_id, {"event": "agent.turn.updated", "object": turn}, redis_client=client)
        return True
    except Exception:
        logger.warning("Agent event unavailable; clients recover from persisted turns")
        return False


def _dump_review_request(request: SessionTurnRequest):
    data = request.model_dump(mode='json')
    if request.selection is not None:
        # A resumed edit must preserve omissions just like dump_decision.
        data['selection'] = request.selection.model_dump(mode='json', exclude_unset=True)
    return data


def _merge_committed_effects(*collections):
    merged = []
    for collection in collections:
        for effect in collection or []:
            if effect not in merged:
                merged.append(effect)
    return merged


def _failed_turn_response(turn, deps, details, *, stage, turn_id, attempt, sequence, partial_reply):
    committed_effects = _merge_committed_effects(
        turn.audit.get("committed_effects", []), deps.committed_effects if deps else [])
    if deps:
        deps.committed_effects = committed_effects
    response = {**partial_reply, **details,
        "error_stage": deps.stages[-1]["stage"] if stage == 'model' and deps and deps.stages else stage,
        "trace_id": deps.trace_id if deps else f"{turn_id}:{attempt}",
        "committed_effects": committed_effects,
        "stream_seq": sequence + 1}
    if deps and deps.safety_assessment:
        response["safety_decision"] = deps.safety_assessment["decision"]
    module_side = bool(deps and ((deps.session_context or {}).get("assets") or {}).get("module_assistant"))
    if module_side and not response.get("message"):
        # The side assistant shows `message` as the reply and the error below it: a failed turn still says what to do next.
        language = deps.interface_language or (turn.request or {}).get("interface_language")
        response["message"] = ("这一轮没有完成，当前页面和对话不受影响。请点「重试」，或换个说法再问一次。" if language == "zh" else
                               "This reply did not finish; the page and conversation are unchanged. Retry, or ask again in different words.")
    return response


_PREREQUISITES = {
    "prepared_context": ("请先上传并准备蛋白，或选择已准备好的蛋白和结合位点。",
                         "Upload and prepare a protein, or choose an existing prepared protein and binding site."),
    "pending_plan": ("请先创建方案，再选择要修改的设置。", "Create a plan first, then choose which settings to change."),
}


def prerequisite_reply(requirement, zh):
    """The fixed prompt for a plan or modify request that lacks its prerequisite, in the page language when the page sent one."""
    return {"message": _PREREQUISITES[requirement][0 if zh else 1], "missing_requirements": [requirement]}


_ACKNOWLEDGEMENT = re.compile(
    r'(?:好(?:的|啊|呀|吧)?|可以|行|嗯+|没问题|同意|确认(?:执行)?|对(?:的)?|是的|收到|明白了?|了解了?|'
    r'(?:那就|就)?(?:按|照)(?:这|那)(?:个|样|份|版)?(?:方案|计划|设置)?(?:来|做|办|执行|继续)?(?:吧|了)?|'
    r'(?:那就|就)?(?:这|那)样(?:吧|办|做)?|'
    r'ok(?:ay)?|yes|yeah|yep|sure|agreed|i agree|confirmed|understood|got it|all right|alright|'
    r'(?:looks|sounds) good(?: to me)?|that works(?: for me)?|(?:please )?(?:go ahead|proceed)|'
    r"(?:let['’]s )?(?:go|proceed) with (?:it|this|that|the plan)|👍(?:️)?)", re.I)


def _pure_confirmation(request):
    if (request.intent not in {'auto', 'ask'} or request.attachments or request.values or request.selection
            or request.task_plan or request.module_context):
        return False
    text = unicodedata.normalize('NFKC', request.message).strip()
    if not text or len(text) > 64:
        return False
    text = re.sub(r'^(?:[哦噢嗯啊唔诶]+|(?:oh|well|um)\b)[ ,.!。]*', '', text, flags=re.I) or text
    # Consume only agreement phrases and punctuation. Any unrecognized text goes to the decision model.
    for _ in range(3):
        match = _ACKNOWLEDGEMENT.match(text)
        if not match:
            return False
        text = text[match.end():].lstrip(' ,.!。')
        if not text:
            return True
    return False


def _invalid_previous_input(turns):
    previous = next((turn for turn in reversed(turns) if turn.get('message')), None)
    if not previous or previous.get('status') not in {'needs_input', 'completed'}:
        return False
    response = previous['response']
    count = {'num_molecules', 'target_num_molecules'}.intersection(response.get('missing_requirements') or [])
    return bool(response.get('validation_errors') or (count and count_edit.non_positive_count(previous['message'])))


def _record_outcome(db, session, task, before, reply, audit, operation, *, draft=None, blocked=False):
    """Read the locked rows after persistence. A preview cannot supply a version or proposal."""
    if draft is None and session.active_workflow_id:
        draft = db.get(WorkflowRun, session.active_workflow_id)
    current = {'task_plan': task.task_plan if task else None, 'input_revision': session.input_revision,
               'workflow_preferences': (task.workflow_preferences or {}) if task else {},
               'pending_requirements': session.pending_requirements}
    if draft:
        current['workflow'] = {'plan': draft.plan_json, 'version': draft.plan_version, 'status': draft.status}
    plan = current['task_plan'] or {}
    result = dict(reply)
    proposal_id = reply.get('proposal_id')
    if proposal_id and not blocked and not reply.get('error_code'):
        proposal = db.get(ActionProposal, uuid.UUID(proposal_id))
        if proposal and proposal.session_id == session.id:
            result['proposal_status'] = proposal.status
            if proposal.kind == 'task_plan' and not active_state(current).matches(proposal):
                result.pop('proposal_id')
            if proposal.kind == 'selection':
                result['ranking'] = proposal.payload['selection']
        else:
            result.pop('proposal_id')
    if not blocked and task and (reply.get('missing_requirements') or holding_plan(current)
                                 or operation in {'read_only', 'hold'}):
        edit = service.staged_edit(db, session, task)
        if edit or plan.get('state') == 'awaiting_approval':
            current['pending_settings'] = edit['settings'] if edit else {}
    saved_fields = []
    if before and not blocked and not reply.get('error_code'):
        for group, values in (('assets', session.assets), ('confirmed_fields', session.confirmed_fields)):
            previous = before.get(group) or {}
            saved_fields.extend(f'{group}.{key}' for key in sorted(previous.keys() | values.keys())
                                if previous.get(key) != values.get(key))
        result['inputs_changed'] = bool(saved_fields)
        if audit.get('preferences_saved'):
            saved_fields.append('work_preferences')
        previous_preferences = before.get('workflow_preferences') or {}
        if previous_preferences.get('site_request') != current['workflow_preferences'].get('site_request'):
            saved_fields.append('site_request')
        if not proposal_id and not reply.get('missing_requirements'):
            previous = previous_preferences.get('research_requirements') or {}
            saved = current['workflow_preferences'].get('research_requirements') or {}
            saved_fields.extend(key for key in sorted(previous.keys() | saved.keys()) if previous.get(key) != saved.get(key))
    if reply.get('error_code') and any(effect.get('kind') == 'inputs_saved'
                                       for effect in audit.get('committed_effects', [])):
        result['inputs_changed'] = True
        saved_fields.append('inputs')
    result['saved_fields'] = saved_fields
    commit, changes = commit_outcome(before, current, result, operation=operation or 'ask', blocked=blocked,
                                     previous_rejected=_invalid_previous_input(before.get('turns', [])))
    audit['actual_commit_outcome'] = commit
    reply.pop('explanation', None)
    reply['commit_outcome'] = display_outcome(commit)
    reply['outcome'] = commit['outcome']
    if reply.get('error_code'):
        reply.update(diff=changes, version=commit['version'], input_revision=commit['input_revision'])
    elif not blocked:
        reply.update(card_summary=commit['card_summary'], diff=changes, version=commit['version'],
                     input_revision=commit['input_revision'])
        if operation != 'keep_current' and plan.get('proposal_id') and plan['proposal_id'] == result.get('proposal_id'):
            reply.update(task_plan=plan, task_plan_version=plan['version'])
    return commit


def _dialogue_type(commit, deps):
    if commit['outcome'] in {'reused', 'noop'}:
        return 'confirmation'
    if commit['outcome'] == 'error' or any(fact.get('tool') == 'get_job_diagnostics'
                                           for fact in deps.response_facts):
        return 'computation_failure'
    if deps.results_result:
        return 'result_analysis'
    if commit['outcome'] == 'needs_input':
        return 'invalid_input' if deps.decision_validation_errors else 'consultation'
    return 'plan_creation' if commit['outcome'] == 'created' else 'parameter_edit'


def has_bound_inputs(state):
    scientific = state.get('scientific_state') or {}
    return bool(state.get('assets') or scientific.get('assets') or state.get('confirmed_fields')
                or scientific.get('values') or active_state(state).plan or scientific.get('workflow')
                or state.get('workflow') or state.get('pending_proposals'))


def supplies_missing_inputs(request, semantic, state):
    if not (semantic and semantic.intent == 'supply_info' and semantic.answers_pending_question):
        return False
    fields = presentation_fields(state.get('pending_requirements') or [],
                                 state.get('pending_clarification_fields') or [])
    missing = {field['id'] if field['type'] != 'text' else field['requirement'] for field in fields}
    assets = state.get('assets') or {}
    if assets.get('protein_context_id') or assets.get('optimization_seed') or state.get('confirmed_fields'):
        return False
    if assets.get('prepared_receptor_id'):
        missing.discard('protein_dataset_id')
    if assets:
        missing.discard('protein_context_id')
    return request.attachments.keys() <= missing - assets.keys()


def preview_only(request, semantic):
    return (request.intent == 'ask' or request.attachment_mode == 'preview'
            or bool(semantic and set(semantic.preserve).intersection({'inputs', 'attachments', *request.attachments})))


def permits_changes(request, semantic, safety, state):
    """Enforce the intersection of safety clearance, UI mode and this turn's explicit intent."""
    if safety.get('decision') != 'allow' or safety.get('answer_only') or safety.get('task_state') != 'allowed':
        return False
    if request.intent == 'ask' or semantic and semantic.read_only:
        return False
    if request.intent == 'auto' and request.attachments:
        if preview_only(request, semantic):
            return False
        if has_bound_inputs(state):
            return bool(semantic and semantic.explicit_input_replacement) or supplies_missing_inputs(request, semantic, state)
    return True


def informational_route(request, safety, audit):
    """A positive informational classification may only narrow the turn to a reviewed read."""
    if (request.intent not in {'auto', 'ask'} or request.attachments or request.module_context
            or request.values or request.selection or request.task_plan or request.clarification_submission
            or request.edit_source_turn_id or request.retry or safety.get('independent_goal')
            or safety.get('task_state') != 'allowed' or safety.get('decision') != 'allow'
            or safety.get('assistance_kind') != 'non_operational' or safety.get('material_risk') != 'none'
            or safety.get('reason_code') != 'legitimate_request' or audit.get('safety_risk_review')
            or audit.get('safety_review_error') or audit.get('clearance_reused')):
        return None
    scope = safety.get('read_scope')
    if scope == 'knowledge':
        return SemanticIntent(intent='consultation')
    if scope == 'records':
        return SemanticIntent(intent='result_analysis')
    return None


def deterministic_intent(request, state, trigger):
    if trigger or request.intent not in {'auto', 'ask'} or request.module_context:
        return None
    plan = active_state(state).plan
    pending_card = (plan.get('state') == 'awaiting_approval'
                    or any(p['kind'] == 'selection' for p in state.get('pending_proposals', [])))
    if _pure_confirmation(request):
        if holding_plan(state):
            previous = (state.get('turns') or [{}])[-1]
            reply = (previous.get('response') or {}).get('message', '')
            if not state.get('pending_requirements') and reply.rstrip().endswith(('?', '？')):
                return None
        if pending_card or holding_plan(state):
            return SemanticIntent(intent='keep_current')
    if request.attachments and not request.message.strip():
        return SemanticIntent(intent='consultation' if has_bound_inputs(state) or preview_only(request, None) else 'supply_info')
    if request.intent == 'ask' and not pending_card and plan.get('state') != 'waiting_input':
        return SemanticIntent(intent='consultation')
    return None


def simple_turn(request, semantic, safety):
    missing_scope = semantic and semantic.intent == 'clarify' and semantic.prior_edit_only
    return bool(semantic and not (
        request.attachments or request.module_context or request.values or request.selection or request.task_plan
        or request.clarification_submission or request.edit_source_turn_id or semantic.reselect
        or semantic.requires_planning or semantic.edit_mode or semantic.condition or semantic.condition_authorized
        or semantic.condition_evidence or (semantic.ambiguities or semantic.targets_pending_edit) and not missing_scope
        or semantic.unresolved_parameters or semantic.assumption or semantic.explicit_input_replacement
        or semantic.answers_pending_question or semantic.removed or semantic.reset
        or request.retry or safety.get('independent_goal')
    ) and safety.get('task_state') == 'allowed' and safety.get('decision') == 'allow')


_STATUS_FIELDS = {
    'phase': r'\b(?:phase|stage|status)\b|阶段|状态|进度',
    'draft_count': r'\b(?:draft_count|(?:target_)?num_molecules|count|quantity)\b|数量',
    'draft_engine': r'\b(?:draft_engine|engine|method|model)\b|引擎|方法|模型',
}


def verified_read_only(request, semantic):
    """Use the semantic target for phrasing. Veto conflicting fields and compound requests."""
    if semantic.has_changes or semantic.count_operation != 'absolute':
        return False
    if semantic.intent == 'keep_current' and _pure_confirmation(request):
        return True
    text = unicodedata.normalize('NFKC', request.message).strip().rstrip('.!?。').strip()
    if not text or re.search(r'[;。!?\n]|\b(?:and|but|or)\b', text, re.I):
        return False
    if semantic.intent == 'keep_current':
        return True
    if semantic.intent != 'status_query' or semantic.target not in _STATUS_FIELDS:
        return False
    # A field name is not required: the router supports paraphrases and other languages.
    return not any(key != semantic.target and re.search(pattern, text, re.I)
                   for key, pattern in _STATUS_FIELDS.items())


def status_message(db, session, task, target, language):
    from backend.agent.language import ENGINE_NAMES
    plan = task.task_plan or {}
    edit = service.staged_edit(db, session, task)
    if not edit and (task_plans.edit_binding(task) or session.pending_requirements or
                     (task.workflow_preferences or {}).get('_hold_plan')):
        return None
    if edit:
        if edit['proposal_id']:
            if edit['proposal_id'] != plan.get('proposal_id'):
                return None
            proposal = db.get(ActionProposal, uuid.UUID(edit['proposal_id']))
            service.validate_binding(db, proposal, session)
        pending = {question_key(f) for f in service.pending_clarification_fields(db, session)}
        settings = edit['settings']
        if target == 'draft_engine' and 'engine' in pending:
            return interface_text(language, '方法尚待选择。', 'The method is still undecided.')
        if target == 'draft_count' and 'num_molecules' in pending:
            return interface_text(language, '数量尚待确认。', 'The count is still undecided.')
        if target == 'draft_engine' and settings.get('engine') in ENGINE_NAMES:
            name = ENGINE_NAMES[settings['engine']]
            return interface_text(language, f'暂存的方法是 {name}。', f'The staged method is {name}.')
        if target == 'draft_count' and type(settings.get('count')) is int:
            count = settings['count']
            return interface_text(language, f'暂存的目标数量为 {count} 个分子。', f'The staged target is {count} molecules.')
        if target == 'phase':
            text = interface_text(language, '要求已暂存，方案生成已暂停。', 'Settings are staged. Drafting is paused.')
            if edit['proposal_id']:
                signed = active_state({'task_plan': plan}).generation
                engine = signed.get('engine')
                original = signed.get(count_edit.count_field(engine)) if engine else None
                if original and 'count' in settings and 'num_molecules' not in pending:
                    text += interface_text(language, f"暂存数量为 {settings['count']}，原方案仍为 {original}。",
                                           f" The staged count is {settings['count']}. The saved draft still targets {original}.")
                else:
                    text += interface_text(language, '原方案未变。', ' The saved draft is unchanged.')
            elif type(settings.get('count')) is int and 'num_molecules' not in pending:
                text += interface_text(language, f"暂存数量为 {settings['count']}。", f" Target count is {settings['count']}.")
            if 'engine' in pending:
                text += interface_text(language, '方法尚待选择。', ' The method is still undecided.')
            elif settings.get('engine') in ENGINE_NAMES:
                selected = ENGINE_NAMES[settings['engine']]
                text += interface_text(language, f'暂存方法为 {selected}。', f' The staged method is {selected}.')
            if pending - {'engine'}:
                text += interface_text(language, '还有待确认的选项。', ' Some choices are still open.')
            return text
        if not edit['proposal_id'] or (target == 'draft_engine' and 'research_paradigm' in settings):
            return None
    if target == 'phase' and plan.get('state') != 'awaiting_approval':
        phases = {
            'awaiting_upload': ('正在等待上传输入文件。', 'Waiting for input files.'),
            'ready_for_planning': ('可以开始拟定方案。', 'Ready to draft a plan.'),
            'executing': ('当前阶段正在执行。', 'The current stage is running.'),
            'analyzing': ('正在分析当前阶段。', 'The current stage is being analyzed.'),
            'results_ready': ('结果已就绪。', 'Results are ready.'),
        }
        if session.phase in phases:
            return interface_text(language, *phases[session.phase])
    if plan.get('state') != 'awaiting_approval' or target not in {'phase', 'draft_count', 'draft_engine'}:
        return None
    if not edit:
        card = service.pending_confirmation(db, session, task, language)
        if not card or not card.get('reused') or card.get('proposal_id') != plan.get('proposal_id'):
            return None
    if target == 'phase':
        return interface_text(language, '当前阶段的方案正在等待批准。', 'The current draft is awaiting approval.')
    active = active_state({'task_plan': plan})
    engine = active.generation.get('engine')
    if plan['definition']['stage'] != 'generation' or engine not in ENGINE_NAMES:
        return None
    if target == 'draft_engine':
        return interface_text(language, f'当前方案使用 {ENGINE_NAMES[engine]}。',
                              f'The current draft uses {ENGINE_NAMES[engine]}.')
    count = active.generation[count_edit.count_field(engine)]
    unit = 'molecule' if count == 1 else 'molecules'
    return interface_text(language, f'当前方案的目标数量为 {count} 个分子。', f'The current draft targets {count} {unit}.')


def verified_count_edit(state, semantic, message, decision, task, *, language=None):
    """Check the entire candidate against the signed stage, independently of the router."""
    from copy import deepcopy
    from backend.agent.language import stage_goal
    plan = task.task_plan or {}
    if (semantic.intent != 'modify_plan' or semantic.changes.model_fields_set != {'num_molecules'}
            or semantic.count_operation != 'absolute' or semantic.targets_pending_edit
            or state.get('pending_requirements') or state.get('has_pending_edit') or task_plans.edit_binding(task)
            or 'optimization_seed' in state['assets'] or 'delete_edit_spec_id' in state['confirmed_fields']
            or plan.get('state') != 'awaiting_approval' or plan != state.get('task_plan')
            or not plan.get('version') or not plan.get('proposal_id')
            or state.get('task_plan_version', plan['version']) != plan['version']
            or decision.operation != 'task_plan' or not decision.task_plan or not decision.generation_request):
        return False
    expected = deepcopy(plan['definition'])
    workflow = expected.get('workflow')
    if (expected['stage'] != 'generation' or not workflow or workflow['missing_requirements']
            or workflow['protein_context_id'] != state['assets'].get('protein_context_id')):
        return False
    generation = workflow['generation']
    engine = generation['engine']
    field = count_edit.count_field(engine)
    current = generation[field]
    count = count_edit.verified_target(message, current, field)
    if count is None and semantic.explanation_requested:
        # resolve_count has already checked the operand in context. A separate question
        # need not itself be a count command. Multiple numbers still require review.
        numbers = re.findall(r'\d+', unicodedata.normalize('NFKC', message))
        if len(numbers) == 1:
            count = count_edit.explicit_count(message)
    if (count is None or count == current or count != semantic.changes.num_molecules
            or not 1 <= count <= count_limit(engine, generation)
            or set(semantic.preserve).intersection({'count', 'num_molecules', 'target_num_molecules'})):
        return False
    # Preservation follows from equality of the complete plan and every sibling decision field.
    generation[field] = count
    language = language or task.assessment.get('language')
    expected['goal'] = stage_goal('generation', workflow, language)
    envelope = SessionDecision(operation='task_plan', command_evidence=message,
        message=interface_text(language, '请核对当前设置。', 'Review the current settings.'))
    return decision.model_dump(mode='json') == {
        **envelope.model_dump(mode='json'), 'task_plan': expected, 'generation_request': generation}


def pending_count_rejection(db, session, task, state):
    """Only the count prompt issued by a standalone rejection belongs to the retained card."""
    plan = task.task_plan or {}
    fields = session.pending_requirements
    if (task_plans.edit_binding(task) or plan.get('state') != 'awaiting_approval'
            or fields not in (['num_molecules'], ['target_num_molecules'])):
        return False
    source = state.get('pending_clarification_turn_id')
    if 'pending_clarification_turn_id' not in state:
        source = next((item['id'] for item in reversed(state['turns']) if item['status'] == 'needs_input'), None)
    row = db.get(AgentTurn, uuid.UUID(source)) if source else None
    return bool(row and row.session_id == session.id and row.research_task_id == task.id
                and row.status == 'needs_input' and row.audit.get('rejected_count_card') == plan['proposal_id']
                and row.response.get('input_revision') == session.input_revision
                and row.response.get('task_plan_version') == plan['version']
                and row.response.get('missing_requirements') == fields
                and row.response.get('validation_errors') == [{'path': fields[0], 'type': 'count_out_of_range'}])


def retained_reply(db, session, task, turn, state, language):
    reply = service.pending_confirmation(db, session, task, language)
    if (reply and reply.get('reused') and pending_count_rejection(db, session, task, state)
            and reply.get('proposal_id') == task.task_plan['proposal_id']):
        session.pending_requirements = []
        note = interface_text(language, '上次输入的无效数量未应用。', 'The previous invalid count was not applied. ')
        reply['message'] = note + reply['message']
    elif reply and _invalid_previous_input(state['turns']):
        rejected = state['turns'][-1]['response'].get('validation_errors') or []
        if rejected and rejected[0].get('path') in {'num_molecules', 'target_num_molecules'}:
            note = interface_text(language, '上次输入的无效数量未应用。', 'The previous invalid count was not applied. ')
        else:
            note = turn_text(turn, '上次的无效输入未应用，', 'The previous invalid input was not applied. ')
        reply['message'] = note + reply['message']
    return reply


def attachment_requests(request):
    changes = [request.model_copy(update={'intent': 'bind', 'values': request.attachments})]
    if request.attachments.get('protein_dataset_id') and request.values.get('protein_file_id'):
        changes.append(request.model_copy(update={'intent': 'select_context',
            'values': {'protein_file_id': request.values['protein_file_id']}}))
    return changes


def preview_attachments(db, session, turn, request, state):
    preview, _, _ = service.preview_inputs(db, session, turn, state, attachment_requests(request), read_only=True)
    # The model can inspect the attachment without losing the identity of the bound inputs.
    return {'assets': preview['assets'], 'confirmed_fields': preview['confirmed_fields'],
            'files': [{'name': row.original_filename, 'file_id': str(row.id), 'dataset_id': str(row.dataset_id)}
                      for row in db.scalars(select(DatasetFile).where(
                          DatasetFile.dataset_id.in_(request.attachments.values())).limit(12))]}


def remember_initial_upload(db, session, turn, request, safety):
    """Keep only the user's first file selection. An informational review grants no task clearance."""
    from backend.agent.research_safety import require_task
    from backend.workflows.commands import design, emit, update_inputs

    task = require_task(db, session.research_task_id, session.owner_user_id, safety['revision'],
                        read_only=True, read_turn=turn)
    if (task.state == 'blocked' or task.assessment.get('decision') in {'clarify', 'refuse'}
            or task.assessment.get('blocked_assessment') or task.task_plan or session.active_workflow_id
            or session.preparation_job_id or session.pending_requirements or session.phase != 'awaiting_upload'
            or session.assets or session.confirmed_fields or task_plans.edit_binding(task)):
        return None
    draft = design(db, session)
    if (draft.owner_user_id != session.owner_user_id or draft.assets or draft.values
            or draft.revision != session.input_revision):
        raise WorkflowError('INPUT_CHANGED', 'Refresh the session before uploading.', 409)
    for change in attachment_requests(request):
        update_inputs(db, draft, change.intent, change.values)
    session.assets = dict(draft.assets)
    session.confirmed_fields = service._confirmed_fields(session, turn, draft.values)
    session.input_revision = draft.revision
    session.phase = ('ready_for_planning' if draft.assets.get('protein_context_id') else
                     'awaiting_site' if draft.assets.get('prepared_receptor_id') else 'awaiting_selection')
    emit(db, draft.id, draft.revision, 'inputs_updated', f'inputs:{draft.id}:{draft.revision}', {'turn_id': str(turn.id)})
    effect = {'kind': 'inputs_saved', 'version': draft.revision}
    turn.audit = {**turn.audit, 'committed_effects': [*turn.audit.get('committed_effects', []), effect]}
    return {'message': turn_text(turn, '已保存输入选择。', 'Input selection has been saved.')}


def unchanged_edit(state, semantic):
    """Compare stated choices, so making an implicit default explicit still counts."""
    from backend.agent.plan_state import generation_settings
    if (semantic.edit_mode not in (None, 'hold') or semantic.explicit_input_replacement
            or semantic.reselect or any(not q._edit_key for q in semantic.unresolved_parameters)):
        return False
    pending = presentation_fields(state.get('pending_requirements') or [], state.get('pending_clarification_fields') or [])
    answered = semantic.changes.model_fields_set | set(semantic.removed) | set(semantic.reset)
    if semantic.answers_pending_question and any(item['type'] == 'text' for item in pending):
        return False
    if {field_key(key) for key in answered}.intersection(question_key(item) for item in pending):
        return False
    current = planning_state(state)
    generation, requirements = research_parameters(current, semantic)
    if semantic.generation:
        generation = generation_settings(generation, semantic.generation)
    before, saved = research_parameters(current)
    if semantic.unresolved_parameters:
        # A rejected edit may leave only an echo of materialized card defaults.
        from backend.agent.plan_state import workflow_requirements
        defaults = workflow_requirements(active_state(current).workflow)
        for key in requirements.keys() - saved.keys():
            if key in defaults and requirements[key] == defaults[key]:
                saved[key] = defaults[key]
    return (generation, requirements) == (before, saved)


def record_generation_choices(db, session, task, preferences, decision, semantic, state, turn):
    from backend.services.task_plans import require_editable
    require_editable(db, session, turn)
    generation, requirements = research_parameters(state, semantic, decision)
    engine = generation.get('engine')
    if semantic and semantic.generation:
        selected = semantic.changes.engine or active_state(state).generation.get('engine')
        if not selected or selected != engine:
            raise WorkflowError('PLAN_CHANGED', 'The generation method changed.', 409)
    if decision.quantity_patch is not None and not semantic:
        requirements['num_molecules'] = decision.quantity_patch
        if engine:
            generation[count_edit.count_field(engine)] = decision.quantity_patch
    if engine and engine not in available_engines(state, paradigm(engine)):
        generation, engine = {}, None
    de_novo = requirements.get('research_paradigm') == 'de_novo'
    if de_novo:
        preferences.pop('seed_source', None)
    clear_seed = de_novo and 'optimization_seed' in session.assets
    clear_edit = (de_novo or engine and engine != 'delete') and 'delete_edit_spec_id' in session.confirmed_fields
    held = holding_plan({'workflow_preferences': preferences}, semantic)
    if not decision.missing_requirements and not held and (clear_seed or clear_edit):
        from backend.workflows.commands import design
        draft = design(db, session)
        if clear_seed:
            session.assets = {k: v for k, v in session.assets.items() if k != 'optimization_seed'}
        if clear_edit:
            session.confirmed_fields = {k: v for k, v in session.confirmed_fields.items() if k != 'delete_edit_spec_id'}
        session.input_revision += 1
        draft.assets, draft.values, draft.revision = dict(session.assets), service.session_values(session), session.input_revision
    if 'ranking' in requirements:
        preferences['selection'] = requirements['ranking']
    post = {}
    if 'prefilters' in requirements:
        post['prefilters'] = requirements['prefilters']
    if 'postprocessing_enabled' in requirements:
        post['choice'] = 'run' if requirements['postprocessing_enabled'] else 'skip'
    previous_choice = (preferences.get('postprocessing') or {}).get('choice')
    if requirements.get('postprocessing_deferred') or ('choice' in post and previous_choice != post['choice']):
        preferences['postprocessing'] = {k: v for k, v in (preferences.get('postprocessing') or {}).items()
                                         if k not in {'choice', 'enabled', 'evidence', 'turn_id', 'updated_at'}}
    if post:
        preferences['postprocessing'] = merge_parameters(preferences.get('postprocessing'), post)
    preferences['research_requirements'] = requirements
    preferences['generation_source'] = 'agent_turn'
    preferences['generation_source_version'] = (task.task_plan or {}).get('version', 0)
    if generation:
        preferences['generation'] = generation
        future = decision.task_plan.workflow if decision.task_plan else None
        if engine in {'delete', 'epso'}:
            seed = (future.seed_source if future else None) or session.assets.get('optimization_seed')
            if seed:
                preferences['seed_source'] = seed
    else:
        preferences.pop('generation', None)


def clarification_changes(choices):
    changes = {k: choices[k] for k in ('engine', 'num_molecules') if k in choices}
    if 'postprocessing' in choices:
        changes['postprocessing_enabled'] = choices['postprocessing']
    return changes


def held_message(language):
    return interface_text(language, '要求已暂存。可以继续修改，结束编辑后再生成待审方案。',
                          'Settings saved. Continue editing or finish to create a draft for review.')


def condition_met(state, semantic, message, invalid_count):
    from backend.agent.clarification import engine_options, verified_option
    if not (semantic.condition_authorized and semantic.condition_evidence.strip()
            and message.count(semantic.condition_evidence) == 1 and semantic.intent == 'modify_plan'
            and bool(semantic.current_equals) == (semantic.condition == 'current_equals')
            and semantic.has_changes and not invalid_count and not semantic.ambiguities
            and not semantic.assumption and not semantic.explicit_input_replacement
            and semantic.edit_mode in (None, 'hold') and not semantic.requires_planning
            and not semantic.removed and not semantic.reset):
        return False
    active = active_state(planning_state(state))
    engine = active.generation.get('engine')
    if not engine or semantic.changes.research_paradigm:
        return False
    if semantic.changes.engine not in (None, engine) and (
            semantic.condition != 'current_equals' or semantic.changes.engine not in available_engines(
                state, paradigm(semantic.changes.engine))):
        return False
    option = engine_options(state, active=active).get(engine)
    if not option or not option['enabled']:
        return False
    if semantic.condition == 'current_equals':
        expected = semantic.current_equals
        pending = {question_key(field) for field in presentation_fields(
            state.get('pending_requirements') or [], state.get('pending_clarification_fields') or [])}
        if any(field_key(key) in pending for key in expected):
            return False
        post = active.requirements.get('postprocessing_enabled')
        if post is None and not active.requirements.get('postprocessing_deferred'):
            post = (active.workflow.get('postprocessing') or {}).get('enabled')
        facts = {'engine': engine, 'num_molecules': count_edit.effective_count(active),
                 'postprocessing_enabled': post}
        evidence = unicodedata.normalize('NFKC', semantic.condition_evidence).lower()
        if 'engine' in expected and engine not in evidence:
            return False
        if 'num_molecules' in expected and re.findall(r'\d+', evidence) != [str(expected['num_molecules'])]:
            return False
        return all(facts[key] == value for key, value in expected.items())
    if semantic.condition == 'count_in_range':
        count = semantic.changes.num_molecules
        return count is not None and option['min'] <= count <= option['max']
    return semantic.condition == 'engine_available' and verified_option(option)


def without_invalid_count(semantic, ask_count, language):
    from backend.agent.session_schemas import SemanticChanges
    changes = semantic.changes.model_dump(exclude_unset=True, exclude={'num_molecules'})
    questions = list(semantic.unresolved_parameters)
    if ask_count and 'num_molecules' not in semantic.reselect and not any(q.id == 'num_molecules' for q in questions):
        questions.append(edit_parameter('num_molecules', language))
    return semantic.model_copy(update={
        'changes': SemanticChanges.model_validate(changes), 'count_operation': 'absolute',
        'count_object': None, 'count_operand': None, 'count_evidence': '',
        'requires_planning': False, 'unresolved_parameters': questions,
        **{key: [name for name in getattr(semantic, key) if field_key(name) != 'num_molecules']
           for key in ('reset', 'removed')}})


def clarification_intent(semantic, choices):
    """A submitted control authorizes its own value, never a hypothetical change in the text."""
    if semantic.intent in {'conditional', 'clarify'}:
        return semantic
    if not choices:
        return semantic.model_copy(update={'requires_planning': True})
    if semantic.read_only:
        semantic = SemanticIntent(intent='supply_info', explanation_requested=True)
    changes = clarification_changes(choices)
    if 'engine' in changes:
        changes['research_paradigm'] = paradigm(changes['engine'])
    return semantic.model_copy(update={
        'intent': 'supply_info', 'requires_planning': True,
        'changes': semantic.changes.model_copy(update=changes),
        **({'count_operand': None, 'count_evidence': '', 'count_object': None, 'count_operation': 'absolute'}
           if 'num_molecules' in changes else {}),
        'reselect': [key for key in semantic.reselect if key not in choices],
        'unresolved_parameters': [item for item in semantic.unresolved_parameters if item.id not in choices],
        **{key: [name for name in getattr(semantic, key) if name not in changes]
           for key in ('preserve', 'removed', 'reset')},
    })


def answers_purpose(semantic, purpose):
    return bool(semantic and semantic.intent == 'supply_info' and semantic.answers_pending_question
                and semantic.target in ('', purpose) and not semantic.has_changes
                and not (semantic.edit_mode or semantic.condition or semantic.explicit_input_replacement
                         or semantic.ambiguities or semantic.unresolved_parameters or semantic.reselect
                         or semantic.explanation_requested or semantic.assumption or semantic.targets_pending_edit))


def submitted_edit(db, session, edit_id):
    from backend.models import DeleteEditSpec
    spec = db.get(DeleteEditSpec, uuid.UUID(edit_id))
    if not spec or spec.owner_user_id != session.owner_user_id:
        raise WorkflowError('INVALID_STRUCTURE_EDIT', 'Select an owned DELETE edit.', 422)
    return {'mode': spec.specification['edit']['mode'], 'edit_spec_id': edit_id}


def pending_fields(state, reply, semantic, decision, clarification=None, workflow=None):
    """Only submitted answers and explicit changes resolve questions. A plan includes defaults."""
    answered = set()
    if clarification:
        answered.update(clarification['choices'])
        if clarification['choices'] or semantic and semantic.intent == 'supply_info':
            answered.update(clarification['text'])
    if semantic:
        answered.update(semantic.changes.model_fields_set)
        answered.update(semantic.generation)
        answered.update('objectives.' + item['metric'] for item in semantic.changes.objectives or [])
        answered.update('prefilters.' + rule.metric for rule in semantic.changes.prefilters or [])
        # Removing a method can itself require choosing a new one.
        answered.update((set(semantic.removed) | set(semantic.reset)) - {'engine'})
    questions, settled = new_questions(state, semantic)
    unresolved = [item.requirement for item in questions]
    if semantic and not semantic.read_only:
        unresolved.extend(semantic.reselect)
    if unresolved:
        reply = {**reply, 'missing_requirements': [*(reply.get('missing_requirements') or []), *unresolved]}
    if decision:
        if decision.missing_requirements:
            reply = {**reply, 'missing_requirements': [*decision.missing_requirements, *(reply.get('missing_requirements') or [])],
                     'clarification_fields': [*(reply.get('clarification_fields') or []),
                                              *(f.model_dump() for f in decision.clarification_fields)]}
        # A planner preview can repeat the old engine and count while the user
        # answers a different question. Only explicit edits resolve issued controls.
        if not (semantic and state.get('pending_requirements')):
            if decision.postprocessing_choice and 'postprocessing' not in unresolved:
                answered.add('postprocessing')
            if decision.quantity_patch is not None and 'num_molecules' not in unresolved:
                answered.add('num_molecules')
            if (decision.generation_request and not clarification and not unresolved
                    and not (semantic and semantic.has_changes)):
                answered.update(decision.answered_requirements())
        if decision.task_plan and decision.task_plan.stage == 'generation':
            workflow = decision.task_plan.workflow
        elif decision.task_plan:
            workflow = None
        if decision.site_request:
            reply = {**reply, 'missing_requirements': [*(reply.get('missing_requirements') or []), 'site']}
    if workflow and workflow.missing_requirements:
        settled.difference_update(question_key(f) for f in presentation_fields(workflow.missing_requirements))
        reply = {**reply, 'missing_requirements': [*(reply.get('missing_requirements') or []),
                                                   *workflow.missing_requirements]}
    answered.update(settled)
    if semantic and semantic.reselect:
        answered = {key for key in answered if field_key(key) not in semantic.reselect}
    previous = presentation_fields(state.get('pending_requirements') or [], state.get('pending_clarification_fields') or [])
    if semantic and not semantic.read_only:
        replaced = set(semantic.removed + semantic.reset)
        if semantic.changes.prefilters == []:
            replaced.add('prefilters')
        answered.update(f['edit_key'] for f in previous if f.get('edit_key')
                        and f['edit_key'].partition('.')[0] in replaced)
    if semantic and semantic.answers_pending_question and not clarification and not semantic.read_only:
        text = [f['requirement'] for f in previous if f['id'] == 'text']
        if semantic.target in text:
            answered.add(semantic.target)
        elif not semantic.target and len(previous) == 1 and text and semantic.intent == 'supply_info':
            answered.add(text[0])
    # A chat answer cannot stand in for the independently reviewed purpose card.
    answered.discard(state.get('purpose_requirement'))
    engine = semantic.changes.engine if semantic else None
    if not engine and decision and decision.generation_request:
        engine = decision.generation_request.engine
    route = (semantic.changes.research_paradigm if semantic else None) or paradigm(engine)
    changing_method = bool(semantic and not semantic.read_only and not semantic.explicit_input_replacement
                           and (semantic.changes.engine or semantic.changes.research_paradigm))
    if changing_method and (not semantic.changes.engine or semantic.assumption):
        # A planner echo cannot select a method for a paradigm-only request.
        generation, _ = research_parameters(state, semantic)
        engine = generation.get('engine')
        if engine and 'engine' not in unresolved:
            answered.add('engine')
        else:
            answered.discard('engine')
    if route and engine and paradigm(engine) != route:
        engine = None
        answered.discard('engine')
    if engine and engine not in available_engines(state, route):
        answered.discard('engine')
    # A rejected free-text answer can be asked for again, even under the same label.
    answered.difference_update(f['requirement'] for f in presentation_fields(
        reply.get('missing_requirements') or [], reply.get('clarification_fields') or []) if f['id'] == 'text')
    scoped = [{'requirement': q.requirement, 'id': q.id, 'edit_key': q._edit_key}
              for q in questions if q.id == 'text' and q._edit_key]
    if scoped:
        answered.difference_update(f['edit_key'] for f in scoped)
        reply = {**reply, 'clarification_fields': [*(reply.get('clarification_fields') or []), *scoped]}
    return remaining_fields(state, reply, answered, engine=engine, paradigm=route, changing_method=changing_method)


def save_clarification(db, session, task, turn, state, resolved, language, *, finish=False):
    """Save validated controls under the session lock. Never approve a proposal here."""
    from backend.agent.clarification import choice_label
    from backend.agent.preparation import normalize_stage_request, PreparationRequest
    from backend.services.task_plans import require_editable

    require_editable(db, session, turn)
    service.check_pending_edit(db, session, task)
    before = state
    state = planning_state(state)
    choices = resolved['choices']
    if not choices and not finish:
        raise WorkflowError('INVALID_INPUT', interface_text(language, '请至少提交一项选择。', 'Submit at least one choice.'), 422)
    label = choice_label(choices, language)
    if finish:
        label = interface_text(language, '结束编辑，生成待审方案', 'Finish editing and create a draft for review')
        semantic = SemanticIntent(intent='modify_plan', edit_mode='finish')
    else:
        semantic = SemanticIntent(intent='supply_info', changes=clarification_changes(choices), answers_pending_question=True)
    generation, requirements = research_parameters(state, semantic)
    if postprocessing_conflict(requirements) and not any(
            question_key(field) == 'postprocessing' for field in presentation_fields(
                resolved['remaining'], state.get('pending_clarification_fields') or [])):
        raise WorkflowError('INVALID_INPUT', interface_text(language,
            '筛选或排序需要后处理评分。请启用后处理或修改评分要求。',
            'Filtering or ranking requires pose scores. Enable postprocessing or change the metrics.'), 422)
    engine = generation.get('engine')
    unanswered = set(resolved['remaining']) | set(resolved['text'])
    pending = [key for key in state['pending_requirements'] if key in unanswered]
    fields = remaining_fields({**state, 'pending_requirements': pending}, {}, engine=engine,
                              paradigm=requirements.get('research_paradigm'), changing_method='engine' in choices)
    remaining = [field['requirement'] for field in fields]
    active = active_state(state)
    current = active.plan.get('definition') or {}
    decision = SessionDecision(message=label)
    if ('engine' in choices and 'num_molecules' in active.requirements and 'num_molecules' not in requirements
            and not any(field['type'] == 'count' for field in fields)):
        remaining.append(count_edit.count_field(engine))
    edit_input = None
    hold = holding_plan(state, semantic)
    if finish and not remaining and session.assets.get('protein_context_id'):
        from backend.agent.clarification import engine_options
        if not engine or not engine_options(state, active=active).get(engine, {}).get('enabled'):
            remaining.append('engine')
        elif 'num_molecules' not in requirements and (
                'num_molecules' in active.requirements or not active.workflow):
            remaining.append(count_edit.count_field(engine))
    if engine == 'delete':
        edit_id = (choices.get('delete_edit_spec_id') or (generation.get('edit') or {}).get('edit_spec_id')
                   or service.session_values(session).get('delete_edit_spec_id'))
        if edit_id:
            # The shared input path checks ownership and the reference ligand hash.
            edit_input = SessionTurnRequest(client_request_id=turn.client_request_id,
                intent='select_context', values={'delete_edit_spec_id': edit_id})
            generation['edit'] = submitted_edit(db, session, edit_id)
            state = {**state, 'submitted_edit': generation['edit']}
        elif not generation.get('edit'):
            remaining.append('delete_edit_spec_id' if session.assets.get('protein_context_id') else 'valid_structure_selection')
    if engine and (engine != 'delete' or generation.get('edit')):
        from pydantic import TypeAdapter
        from backend.agent.schemas import SourceConfig
        decision.generation_request = TypeAdapter(SourceConfig).validate_python(generation)
    assets = session.assets
    post_only = (set(choices) == {'postprocessing'} and session.active_workflow_id and
                 (current.get('stage') == 'postprocessing' or
                  ((state.get('workflow') or {}).get('generation') or {}).get('status') == 'succeeded'))
    if not remaining and not post_only:
        if assets.get('protein_context_id'):
            if not engine:
                remaining.append('engine')
        elif assets.get('prepared_receptor_id'):
            remaining.append('site')
        elif not assets.get('protein_dataset_id'):
            remaining.append('protein_dataset_id')
        elif (choices.get('preparation_defaults') is False or not (
                current.get('preparation') or service.session_values(session).get('prepared_spec')
                or finish and task.workflow_preferences.get('preparation_defaults'))):
            remaining.append('prepared_spec')
        else:
            options = PreparationRequest().options.model_dump() if choices.get('preparation_defaults') else {}
            decision.preparation_request = PreparationRequest(options=options)
        if not remaining and not hold:
            deps = AgentDeps(user_id=session.owner_user_id, db=db, catalog=CATALOG, session_context=state,
                             safety_assessment={'language': language})
            decision.operation = 'plan' if assets.get('protein_context_id') else 'prepare'
            decision = normalize_stage_request(deps, decision, label, semantic=semantic)
            if decision.task_plan.workflow and decision.task_plan.stage == 'generation':
                remaining.extend(decision.task_plan.workflow.missing_requirements)

    if finish and remaining:
        # A finish command supplies no answers. Keep the hold and all saved choices intact.
        fields = presentation_fields(remaining, fields)
        if [field['requirement'] for field in fields] != session.pending_requirements:
            service.mark_staged_edit(session, task, turn)
        reply = {'message': interface_text(language, '请先补充剩余输入。', 'Complete the remaining inputs first.')}
        issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
        session.phase = 'waiting_input'
        turn.audit = {**turn.audit, 'resolved_intent': 'finish_edit', 'execution_revision': session.input_revision}
        turn.status, turn.response = 'needs_input', reply
        return
    decision.missing_requirements = remaining
    if (remaining or hold) and edit_input:
        service.preview_inputs(db, session, turn, state, [edit_input])
    if remaining or hold:
        service.mark_staged_edit(session, task, turn, hold=hold)
    if 'postprocessing' in choices:
        choice = 'run' if choices['postprocessing'] else 'skip'
        service.record_postprocessing_choice(db, session, turn, choice, label)
    preferences = dict(task.workflow_preferences or {})
    if 'preparation_defaults' in choices:
        preferences['preparation_defaults'] = choices['preparation_defaults']
    record_generation_choices(db, session, task, preferences, decision, semantic, state, turn)
    task.workflow_preferences = preferences
    reply = {}
    if remaining or hold:
        session.phase = 'waiting_input'
        issue_fields(session, reply, presentation_fields(remaining, fields), (task.task_plan or {}).get('version', 0))
        next_step = interface_text(language, '请补充卡片中剩余的输入。', 'Complete the remaining fields in the card.')
    else:
        session.pending_requirements = []
        if edit_input or decision.values or post_only:
            task_plans.finish_edit(task)
        db.flush()
        if edit_input:
            service.change_inputs(db, session, turn, edit_input)
        if decision.values:
            service.change_inputs(db, session, turn, SessionTurnRequest(client_request_id=turn.client_request_id,
                intent='select_context', values=decision.values))
        if post_only:
            reply = service.prepare_postprocessing(db, session, turn, {'choice': choice, 'evidence': label})
        else:
            reply = service.execute_action(db, session, turn, SessionTurnRequest(client_request_id=turn.client_request_id,
                intent='task_plan', task_plan=decision.task_plan), completing_edit=bool(finish or task_plans.edit_binding(task)))
    audit = {**turn.audit, 'resolved_intent': 'finish_edit' if finish else 'clarification',
             'clearance_reused': not turn.audit.get('card_scope'),
             'execution_revision': session.input_revision, 'safety': task.assessment}
    commit = _record_outcome(db, session, task, before, reply, audit, 'clarification')
    if reply.get('proposal_id') and not remaining:
        reply['message'] = compose_commit_reply('', commit, '', language)
    elif remaining:
        reply['reply_body'] = next_step
        reply['message'] = interface_text(language, '已记录选择。', 'Your choices have been recorded. ') + next_step
    elif hold:
        reply['message'] = held_message(language)
    turn.response = {**reply, 'tools': [], 'safety_decision': 'allow'}
    turn.audit = audit
    turn.status = 'needs_input' if remaining else 'completed'


def claim_next_turn():
    with SessionLocal() as db:
        active = aliased(AgentTurn)
        busy = select(active.id).where(active.session_id == AgentTurn.session_id, active.status == "running").exists()
        paused = select(ResearchTask.id).where(ResearchTask.id == AgentTurn.research_task_id,
            ResearchTask.task_plan["state"].as_string().in_(["paused", "pause_requested"])).exists()
        candidates = db.execute(select(AgentTurn.id, AgentTurn.session_id)
            .where(AgentTurn.status == "queued", ~busy, ~paused)
            .order_by(AgentTurn.audit["trigger"].as_string().is_not(None), AgentTurn.created_at, AgentTurn.id)
            .limit(20)).all()
        for turn_id, session_id in candidates:
            session = db.scalar(select(AgentSession).where(AgentSession.id == session_id).with_for_update(skip_locked=True))
            if session is None:
                db.rollback()
                continue
            service.reconcile_session(db, session)
            # Recheck after locking and reconciling the session, which may have paused the task.
            row = db.get(AgentTurn, turn_id, populate_existing=True)
            task = db.get(ResearchTask, row.research_task_id) if row.research_task_id else None
            if task and task.task_plan and task.task_plan['state'] in {'paused', 'pause_requested'}:
                db.commit()
                continue
            running = db.scalar(select(AgentTurn.id).where(AgentTurn.session_id == session.id, AgentTurn.status == "running"))
            if row.status != "queued" or running:
                db.commit()
                continue
            if row.audit.get("trigger") and ((session.phase in {"canceled", "cancel_requested", "archived"} or (session.phase == "failed" and row.audit.get("trigger") != "reading"))
                    or (row.audit.get("execution_revision") != session.input_revision and not (row.audit.get("trigger") == "reading" and row.request["intent"] == "ask"))):
                row.status = "completed"
                row.response = {"message": interface_text(session_interface_language(db, session), "会话状态已改变，已停止原目标的自动续接。", "The session state changed. Automatic continuation of the previous goal has stopped.")}
                db.commit()
                continue
            row.status = "running"
            row.lease_until = utcnow() + timedelta(seconds=Budget().lease_seconds)
            result = (session.id, row.id, session.owner_user_id, row.attempt)
            db.commit()
            return result
    return None


async def run_turn(session_id, turn_id, user_id, attempt, config=None):
    planning_attempt = None
    planning_request_id = None
    command_turn_id = turn_id
    sequence = 0
    events_available = True
    partial_reply = {"message": "", "tools": []}
    stage = "model"
    deps = None
    attempt_started = time.monotonic()
    deadline = attempt_started + Budget().seconds

    async def progress(*, tool=None, status=None, details=None):
        nonlocal sequence, events_available
        sequence += 1
        # Only verified final text is published; tool progress remains immediate.
        if tool:
            blocks = list(partial_reply["tools"])
            if status == "running":
                blocks.append({"tool": tool, "status": status})
            else:
                for index in reversed(range(len(blocks))):
                    item = blocks[index]
                    if item["tool"] == tool and item["status"] == "running":
                        blocks[index] = {**item, "status": status, **(details or {})}
                        break
            partial_reply["tools"] = blocks
        partial_reply["stream_seq"] = sequence
        with SessionLocal() as db:
            service.owned_session(db, session_id, user_id, lock=True)
            turn = db.get(AgentTurn, turn_id)
            if turn.attempt != attempt or turn.status != "running" or turn.lease_until.replace(tzinfo=timezone.utc) <= utcnow():
                raise WorkflowError("TURN_INTERRUPTED", "This turn is no longer active", 409)
            turn.response = dict(partial_reply)
            turn.audit = {**turn.audit, "tools": list(deps.tool_audit), "diagnostic": diagnostic(deps),
                          "diagnostic_state": deps.diagnostic_state, "source_read_state": summarize_component_ids(deps.source_read_state)}
            db.commit()
        if events_available:
            events_available = publish_turn(user_id, {"session_id": str(session_id), "id": str(turn_id), "attempt": attempt,
                "status": "running", "response": dict(partial_reply)})

    async def run():
        nonlocal planning_attempt, planning_request_id, stage, deps, deadline, command_turn_id, sequence
        with SessionLocal() as db:
            session = service.owned_session(db, session_id, user_id)
            turn = db.get(AgentTurn, turn_id)
            if turn.attempt != attempt or turn.status != "running":
                return
            if turn.lease_until.replace(tzinfo=timezone.utc) <= utcnow():
                service.interrupt_turn(db, session, turn)
                db.commit()
                return
            if turn.audit.get('pending_reply_status'):
                # A duplicate delivery must not re-enter planning after the action committed.
                return
            from backend.agent.research_safety import bind_legacy_turn
            bind_legacy_turn(db,session,turn)
            command_turn_id = uuid.UUID(turn.audit.get("command_turn_id", str(turn.id)))
            checkpoint = turn.audit.get("checkpoint")
            pending_review = turn.audit.get('pending_review')
            request = SessionTurnRequest.model_validate(turn.request)
            clarification = turn.audit.get('clarification')
            submitted = request.clarification_submission
            purpose = (clarification or {}).get('purpose')
            if submitted and (submitted.review_before_save or purpose):
                from backend.agent.research_safety import assess, finish_chat_assessment, require_task
                stage = 'input_safety'
                scope = turn.audit.get('card_scope')
                revision = submitted.input_revision
                check_turn(session, turn, attempt, revision)
                task = db.get(ResearchTask, session.research_task_id)
                state = service.snapshot(db, session, model_view=True)
                if (not scope or not clarification
                        or not purpose and (clarification['text'] or not clarification['choices'])
                        or not task or task.owner_user_id != user_id or task.id != turn.research_task_id
                        or turn.session_id != session.id or task.pending_turn_id != turn.id
                        or service.card_scope(db, session, task, state) != scope
                        or purpose and (service.resolve_card(db, session, task, state, submitted) != clarification
                                        or clarification['text'].get(purpose) != request.message)):
                    raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
                config_value = config if config is not None else personal_config(db, user_id)
                proxy_url = personal_proxy(db, user_id)
                language = request.interface_language or turn.audit.get('reply_language') or 'en'
                deps = AgentDeps(user_id=user_id, db=db, catalog=CATALOG, research_task_id=task.id,
                    workflow_id=session.active_workflow_id, interface_language=language, progress=progress, usage=RunUsage(),
                    deadline=deadline, trace_id=f"{turn_id}:{attempt}", budget=Budget.for_model(config_value.get("context_window")))
                deps.checkpoint_usage = progress
                deps.attempt_started = attempt_started
                db.rollback()
                await progress(tool='stage:input_safety', status='running')
                async with public_client(proxy_url=proxy_url) as client:
                    stopped = await assess(_get_service(config_value, client), deps, request.message,
                                           session=session, turn=turn, route_chat=True)
                await progress(tool='stage:input_safety', status='completed')
                semantic = None
                if purpose and not stopped:
                    stage = 'semantic_intent'
                    state['clarification_answers'] = clarification['text']
                    state['turns'] = [item for item in state['turns'] if item['id'] != str(turn_id)]
                    deps.session_context = state
                    async with public_client(proxy_url=proxy_url) as client:
                        semantic = await parse_intent(_get_service(config_value, client), deps,
                            request.model_copy(update={'intent': 'auto', 'clarification_submission': None}), state)
                db.rollback()
                session = service.owned_session(db, session_id, user_id, lock=True)
                turn = db.get(AgentTurn, turn_id, populate_existing=True)
                check_turn(session, turn, attempt, revision)
                safety = deps.safety_assessment
                if (turn.session_id != session.id or session.research_task_id != turn.research_task_id
                        or str(session.research_task_id) != safety['task_id'] or turn.audit.get('card_scope') != scope
                        or turn.audit.get('clarification') != clarification
                        or SessionTurnRequest.model_validate(turn.request) != request):
                    raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
                writable = (not stopped and safety['decision'] == 'allow' and not safety['answer_only']
                            and safety['assistance_kind'] == 'operational' and safety['material_risk'] == 'none')
                if purpose:
                    language = safety.get('language') or language
                    reviewed = turn.audit.get('safety') or {}
                    if (reviewed.get('origin_turn_id') != str(turn.id)
                            or safety['revision'] != turn.audit['review_revision'] + 1
                            or any(reviewed.get(key) != safety[key] for key in (
                                'task_id', 'revision', 'decision', 'reason_code', 'answer_only',
                                'assistance_kind', 'material_risk'))):
                        raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
                    writable = (writable and safety['task_state'] == 'allowed'
                                and safety['reason_code'] == 'legitimate_request' and not safety.get('independent_goal')
                                and not turn.audit.get('safety_review_error') and not turn.audit.get('clearance_reused')
                                and answers_purpose(semantic, purpose))
                    if semantic:
                        turn.audit = {**turn.audit, 'semantic_intent': semantic.model_dump(mode='json', exclude_unset=True)}
                if writable:
                    task = db.scalar(select(ResearchTask).where(ResearchTask.id == turn.research_task_id,
                        ResearchTask.owner_user_id == user_id).with_for_update().execution_options(populate_existing=True))
                    state = service.snapshot(db, session, model_view=True)
                    if (not task or task.assessment.get('locked') or task.assessment.get('blocked_assessment')
                            or service.card_scope(db, session, task, state) != scope):
                        raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
                if not stopped:
                    # Finalize the provisional verdict and the draft together, under both locks.
                    finish_chat_assessment(db, session, turn, informational=not writable)
                if writable:
                    task = require_task(db, turn.research_task_id, user_id, safety['revision'])
                    if (service.clarification_mode(session, task) != 'save'
                            or service.resolve_card(db, session, task, state, submitted) != clarification):
                        raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the current card.', 409)
                    if purpose:
                        fields = remaining_fields(state, {}, [purpose])
                        reply = {'safety_decision': 'allow', 'message': interface_text(language,
                            '研究目的已通过审查。未执行之前的请求。', 'Research purpose accepted. The earlier request was not run.')}
                        issue_fields(session, reply, fields, submitted.task_plan_version)
                        if fields:
                            reply['message'] += interface_text(language, '请继续补充其余信息。', ' Complete the remaining fields.')
                        elif session.phase == 'waiting_input' and not session.assets and not task.task_plan:
                            session.phase = 'awaiting_upload'
                        turn.audit = {**turn.audit, 'retained_questions': True, 'resolved_intent': 'clarification'}
                        turn.response, turn.status = reply, 'needs_input' if fields else 'completed'
                        session.updated_at = utcnow()
                    else:
                        save_clarification(db, session, task, turn, state, clarification, language)
                elif purpose and not stopped:
                    turn.status = 'completed'
                    turn.response = {'safety_decision': safety['decision'], 'message': interface_text(language,
                        '研究目的仍待确认。请在补问卡中单独说明本次研究的目的。',
                        'The research purpose is still pending. Submit it separately on the clarification card.')}
                else:
                    turn.status = 'completed'
                    turn.response = {'safety_decision': safety['decision'], 'message': (stopped or {}).get('message')
                        or interface_text(language, '本次复核仅允许咨询，选择未保存。请在对话中说明研究目的。',
                                          'Only consultation is allowed. Choices were not saved. Explain the research goal in chat.')}
                turn.response = {**turn.response, 'tools': partial_reply['tools'], 'stream_seq': sequence + 1}
                turn.audit = {**turn.audit, 'diagnostic': diagnostic(deps)}
                db.commit()
                return
            if submitted:
                if not clarification or not clarification.get('text'):
                    raise WorkflowError('INVALID_INPUT', 'A free-text answer is required for this turn.', 422)
                request = request.model_copy(update={'intent': 'auto', 'clarification_submission': None})
            if request.intent != "new_task" and turn.research_task_id and session.research_task_id and turn.research_task_id != session.research_task_id:
                raise WorkflowError("INPUT_CHANGED", "The turn belongs to another research task", 409)
            autonomous = request.intent == "auto"
            revision = session.input_revision
            state = service.snapshot(db, session, model_view=True)
            if submitted and not turn.audit.get('choices_saved'):
                from backend.agent.clarification import resolve_submission
                if resolve_submission(submitted, state) != clarification:
                    raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the clarification before answering.', 409)
            elif submitted and (submitted.task_plan_version != state.get('task_plan_version', (state.get('task_plan') or {}).get('version', 0))
                                or not set(clarification['text']).issubset(state['pending_requirements'])):
                raise WorkflowError('CLARIFICATION_CHANGED', 'This answer is no longer pending.', 409)
            if request.module_context is not None:
                state['module_context'] = request.module_context.model_dump(mode='json')
            if clarification:
                state['clarification_answers'] = {**clarification['choices'], **clarification['text']}
            staged = service.staged_edit(db, session, db.get(ResearchTask, session.research_task_id)) if (
                session.research_task_id and autonomous and not turn.audit.get('trigger')) else None
            if staged:
                state['has_pending_edit'] = True
                state['staged_edit'] = staged
            previous_diagnostic = db.scalar(select(AgentTurn).where(AgentTurn.session_id == session.id,
                AgentTurn.id != turn.id, AgentTurn.research_task_id == session.research_task_id, AgentTurn.audit['diagnostic_state'].is_not(None), AgentTurn.audit['diagnostic_state'] != {})
                .order_by(AgentTurn.created_at.desc()).limit(1))
            # The history filter checks task ownership and excludes internal triggers again after routing.
            state["turns"] = [{"id": item["id"], "intent": item["intent"], "message": item["message"],
                "research_task_id": item.get("research_task_id"), "trigger": item.get("trigger"),
                "status": item["status"], "response": item["response"] if item["status"] in {"completed", "needs_input"} else {"message": "", "error_code": item["response"].get("error_code")}}
                for item in state["turns"] if item["id"] != str(turn_id) and item.get("research_task_id") == (str(session.research_task_id) if session.research_task_id else None)]
            previous_task = db.scalar(select(AgentTurn).where(AgentTurn.session_id == session.id, AgentTurn.research_task_id == session.research_task_id, AgentTurn.id != turn.id,
                (AgentTurn.audit["resolved_intent"].as_string() != "ask") | (AgentTurn.status == "needs_input") |
                AgentTurn.audit["trigger"].as_string().is_not(None)).order_by(AgentTurn.created_at.desc()).limit(1))
            state["continuation"] = turn.audit.get("continuation") if turn.audit.get("trigger") else previous_task.audit.get("continuation") if previous_task else None
            if turn.audit.get("trigger") and state["continuation"]:
                request = request.model_copy(update={"message": state["continuation"]["goal"]})
            state["attachment_files"] = [{"dataset_id": str(f.dataset_id), "file_id": str(f.id), "name": f.original_filename}
                for f in db.scalars(select(DatasetFile).where(DatasetFile.dataset_id.in_(
                    [uuid.UUID(value) for key, value in session.assets.items()
                     if value and (key.endswith('_dataset_id') or key in {'protein_context_id', 'prepared_receptor_id'})])))]
            snapshot_error = None
            try:
                scientific_snapshot = service.fingerprint(db, session) if request.intent not in {"ask", "new_task"} else None
            except (WorkflowError, DomainValidationError) as exc:
                if not autonomous:
                    raise
                scientific_snapshot, snapshot_error = None, exc
            config_value = config if config is not None else personal_config(db, user_id)
            proxy_url = personal_proxy(db, user_id)
            workflow_id = session.active_workflow_id
            context_id = session.assets.get("protein_context_id")
            previous = turn.audit.get("diagnostic", {}) if attempt > 1 and not pending_review else {}
            deadline -= previous.get("active_elapsed_ms", 0) / 1000
            deps = AgentDeps(user_id=user_id, db=db, catalog=CATALOG, knowledge=_get_knowledge(), research_task_id=turn.research_task_id or session.research_task_id,
                workflow_id=workflow_id, protein_context_id=uuid.UUID(context_id) if context_id else None,
                interface_language=request.interface_language or session_interface_language(db, session),
                defer_preview_persistence=True, postprocessing_options=service.session_values(session),
                progress=progress, usage=RunUsage(**previous.get("ledger", {})), session_context=state,
                deadline=deadline, trace_id=f"{turn_id}:{attempt}", budget=Budget.for_model(config_value.get("context_window")))
            deps.checkpoint_usage = progress
            from copy import deepcopy
            deps.diagnostic_state = deepcopy(previous_diagnostic.audit['diagnostic_state'] if previous_diagnostic else {})
            state['diagnostic_history_available'] = bool(deps.diagnostic_state)
            if state["turns"] and state["turns"][-1]["response"].get("diagnostic_evidence"):
                state['diagnostic_investigation'] = deps.diagnostic_state
            if turn.audit.get("trigger") == "reading":
                state["trigger"] = "reading"
            previous_source = db.scalar(select(AgentTurn).where(AgentTurn.session_id == session.id,
                AgentTurn.research_task_id == session.research_task_id, AgentTurn.id != turn.id,
                AgentTurn.audit['source_read_state'].is_not(None), AgentTurn.audit['source_read_state'] != {})
                .order_by(AgentTurn.created_at.desc()).limit(1))
            deps.source_read_state = deepcopy(turn.audit.get('source_read_state') or
                ((previous_source.audit or {}).get('source_read_state') if previous_source else {}) or {})
            if deps.source_read_state and needs_source_read_state(state):
                state['source_read_state'] = deps.source_read_state

            deps.tool_attempts = previous.get("tool_attempts", 0)
            deps.previous_tool_executions = previous.get("tool_attempts", 0)
            deps.previous_usage = previous.get("usage", {})
            deps.previous_ledger = previous.get("ledger", {})
            deps.unknown_output_reserved = previous.get("unknown_output_reserved", 0)
            deps.provider_output_overrun = previous.get("provider_output_overrun")
            deps.previous_elapsed_ms = previous.get("active_elapsed_ms", 0)
            deps.attempt_started = attempt_started
            deps.committed_effects = list(turn.audit.get("committed_effects", []))
            trigger = turn.audit.get("trigger")
            audit = dict(turn.audit)
            db.rollback()
            from backend.agent.research_safety import (action_clearance, assess, require_task, check_reply,
                                                       reuse_clearance, finish_chat_assessment)
            semantic = None if clarification else deterministic_intent(request, state, trigger)
            awaiting_count = any(question_key(field) == 'num_molecules' for field in presentation_fields(
                state['pending_requirements'], state.get('pending_clarification_fields') or []))
            edit_state = planning_state(state)
            count_state = active_state(edit_state)
            previous_count = count_edit.effective_count(count_state)
            rejection_note = ''
            post_question = ''
            current_generation = count_state.generation
            engine = current_generation.get('engine')
            limit = count_limit(engine, current_generation)
            requested = count_edit.requested_count(request.message)
            count_proof = None
            # A single turn can also change the method. Apply its actual limit after routing.
            initial_limit = count_limit(None, {}) if autonomous else limit
            invalid_count = (not trigger and not clarification and not request.attachments
                             and request.intent in {'auto', 'plan', 'modify', 'task_plan', 'prepare'}
                             and (count_edit.invalid_count_command(request.message, awaiting_count=awaiting_count)
                                  or requested is not None and requested > initial_limit))
            direct_input = request.intent in {'bind', 'select_context'}
            fixed_reply = invalid_count or bool(semantic and semantic.intent == 'keep_current')
            await deps.progress(tool="stage:input_safety", status="running")
            stopped_reply = None
            route_chat = False
            if trigger == 'task_plan' and request.intent == 'ask':
                from backend.services.task_plans import approved_analysis
                deps.safety_assessment = approved_analysis(db, session, turn)
            elif not ((fixed_reply or direct_input and not request.message.strip())
                      and reuse_clearance(db, deps, turn, read_only=fixed_reply)):
                route_chat = not trigger and request.intent in {'auto', 'ask'}
                async with public_client(proxy_url=proxy_url) as client:
                    stopped_reply = await assess(_get_service(config_value, client), deps, request.message,
                        session=session, turn=turn, new=request.intent == "new_task", route_chat=route_chat)
            await deps.progress(tool="stage:input_safety", status="completed")
            audit.update(db.get(AgentTurn, turn_id).audit)
            safety = deps.safety_assessment
            remembered = (state.get('workflow_preferences') or {}).get('reply_language')
            audit["reply_language"] = safety.get("language") or remembered or deps.interface_language or 'en'
            remember_language = bool(safety.get('language_signal')) and not audit.get('clearance_reused')
            db.rollback()
            if not stopped_reply and not trigger and request.intent in {'auto', 'ask'} and not invalid_count:
                saved_intent = (checkpoint or pending_review or {}).get('semantic_intent') or audit.get('semantic_intent')
                if (checkpoint or pending_review) and saved_intent:
                    semantic = SemanticIntent.model_validate(saved_intent)
                    for item in semantic.unresolved_parameters:
                        item._edit_key = audit.get('edit_question_keys', {}).get(item.requirement)
                    audit.setdefault('semantic_source', 'checkpoint')
                if semantic is None and not (checkpoint or pending_review or clarification or _pure_confirmation(request)):
                    semantic = informational_route(request, safety, audit)
                    if semantic is not None:
                        audit['semantic_source'] = 'reviewed_read_only'
                if semantic is None and not request.module_context:
                    stage = 'semantic_intent'
                    async with public_client(proxy_url=proxy_url) as client:
                        semantic = await parse_intent(_get_service(config_value, client), deps, request, state)
                    audit['semantic_source'] = 'auxiliary'
                if clarification and semantic:
                    if semantic.read_only and clarification['choices']:
                        audit['clarification_consultation'] = True
                    semantic = clarification_intent(semantic, clarification['choices'])
                if semantic:
                    audit.setdefault('semantic_source', 'deterministic')
                    route = semantic.changes.research_paradigm
                    engine = semantic.changes.engine or engine
                    if route and paradigm(engine) != route:
                        engine = None
                    if not engine and route and not semantic.changes.engine and 'engine' not in semantic.reselect:
                        engine = sole_engine(state, route)
                    base = method_generation(edit_state, count_state, engine) or {'engine': engine}
                    if not semantic.read_only:
                        invalid_metrics = invalid_metric_edits(count_state, engine, semantic, base=base)
                        if invalid_metrics:
                            from backend.agent.session_chat import _partial_edit
                            if semantic.condition or semantic.condition_authorized or semantic.condition_evidence or semantic.current_equals:
                                semantic = SemanticIntent(intent='conditional')
                            else:
                                semantic = _partial_edit(semantic, None, invalid_metrics, audit['reply_language'])
                                if semantic.has_changes:
                                    semantic = semantic.model_copy(update={'edit_mode': 'hold'})
                                else:
                                    rejection_note = edit_question(semantic.target, audit['reply_language'])
                        if not semantic.read_only:
                            objectives = objective_changes(base, semantic)
                            if objectives is not None:
                                base = {**base, 'objectives': objectives}
                    limit = count_limit(engine, base)
                    if clarification and 'num_molecules' in clarification['choices']:
                        invalid_count = not semantic.read_only and not 1 <= clarification['choices']['num_molecules'] <= limit
                    elif not semantic.read_only:
                        routed = semantic
                        semantic, invalid_count = count_edit.resolve_count(
                            request.message, semantic, count_state, limit, awaiting_count=awaiting_count, audit=audit)
                        if not invalid_count and routed.count_operand is not None and routed.count_evidence:
                            count_proof = routed.model_dump(include={
                                'count_operation', 'count_operand', 'count_object', 'count_evidence'})
                    if holding_plan(state) and _pure_confirmation(request) and (
                            semantic.edit_mode != 'finish' or not semantic.finish_question
                            or state.get('pending_requirements') or semantic.has_changes):
                        semantic = SemanticIntent(intent='keep_current')
                        invalid_count = False
                    if not semantic.read_only and (semantic.condition or semantic.condition_authorized
                                                   or semantic.condition_evidence or semantic.current_equals):
                        if (clarification or request.attachments or not condition_met(
                                state, semantic, request.message, invalid_count)):
                            semantic = SemanticIntent(intent='conditional')
                            invalid_count = False
                    audit['semantic_intent'] = semantic.model_dump(mode='json', exclude_unset=True)
            if (request.attachments and semantic and semantic.intent == 'create_plan'
                    and not semantic.has_changes and not semantic.explicit_input_replacement
                    and not semantic.edit_mode and not semantic.reselect and not semantic.unresolved_parameters
                    and safety.get('assistance_kind') == 'non_operational'
                    and not (semantic.target.strip() and semantic.target in request.message)):
                semantic = SemanticIntent(intent='consultation')
                audit['semantic_intent'] = semantic.model_dump(mode='json', exclude_unset=True)
            can_write = permits_changes(request, semantic, safety, state)
            pending = active_state(state).plan
            if pending.get('state') == 'waiting_input' and not trigger and request.intent in {'auto', 'ask'}:
                can_write = False
            if not can_write and (request.attachments or semantic and semantic.read_only):
                invalid_count = False
            elif request.attachments and requested is not None:
                invalid_count = invalid_count or requested > limit
            keep_count = previous_count is not None and 1 <= previous_count <= limit
            if can_write and semantic and autonomous and not stopped_reply:
                if semantic.generation:
                    from backend.agent.plan_state import checked_settings
                    selected = semantic.changes.engine or current_generation.get('engine')
                    undecided = ('engine' in semantic.reselect or any(q.id == 'engine' for q in semantic.unresolved_parameters)
                                 or not semantic.changes.engine and 'engine' in state.get('pending_requirements', []))
                    accepted = {}
                    if (selected and engine == selected and not undecided
                            and (not request.attachments or semantic.changes.engine)
                            and not {'engine', 'research_paradigm'}.intersection(semantic.reset + semantic.removed)
                            and engine in available_engines(state, paradigm(engine))):
                        if not invalid_count and semantic.changes.num_molecules is not None:
                            base = {**base, count_edit.count_field(engine): semantic.changes.num_molecules}
                        accepted = checked_settings(request.message, base, semantic.generation)
                    rejected = sorted(semantic.generation.keys() - accepted.keys())
                    if rejected:
                        names = ', '.join(rejected)
                        rejection_note = interface_text(audit['reply_language'],
                            f'未采用以下参数，请核对方法、参数名和取值范围。{names}',
                            f'Not applied. Check the method, parameter names and limits for {names}.')
                        semantic = semantic.model_copy(update={'generation': accepted})
                        if semantic.condition or not (semantic.has_changes or semantic.explicit_input_replacement
                                or semantic.reselect or semantic.unresolved_parameters or invalid_count):
                            semantic = SemanticIntent(intent='conditional' if semantic.condition else 'clarify')
                            can_write = False
                if (invalid_count and not clarification
                        and (semantic.count_operand is not None or semantic.count_evidence or semantic.count_operation != 'absolute'
                             or count_edit.separate_instruction(request.message) or semantic.generation
                             or semantic.unresolved_parameters or semantic.reselect)):
                    ask_count = not keep_count or semantic.count_operation != 'absolute' or bool(semantic.count_evidence)
                    independent = without_invalid_count(semantic, ask_count, audit['reply_language'])
                    if (independent.has_changes or any(q.id != 'num_molecules' for q in independent.unresolved_parameters)
                            or set(independent.reselect) - {'num_molecules'} or independent.explicit_input_replacement):
                        semantic = independent
                        invalid_count = False
                        rejection_note += interface_text(audit['reply_language'],
                            f'未采用本次生成数量。请给出 1 到 {limit} 之间的最终整数数量。',
                            f'The molecule count was not applied. Enter a final integer count from 1 to {limit}.')
                        if keep_count:
                            rejection_note += interface_text(audit['reply_language'],
                                f'仍保留 {previous_count} 个。', f' Keeping {previous_count} molecules.')
                if can_write and (semantic.changes.prefilters is not None or semantic.changes.ranking is not None):
                    from backend.agent.preparation import invalid_selection_fields
                    from backend.agent.session_schemas import SemanticChanges
                    invalid = invalid_selection_fields(semantic.changes, count_state.selection_inputs(semantic.changes))
                    if invalid:
                        # Preserve the old selection as a whole. An unknown score must never clear
                        # a saved filter or silently produce an approvable default ranking.
                        kept = semantic.changes.model_dump(exclude_unset=True, exclude=invalid)
                        semantic = semantic.model_copy(update={'changes': SemanticChanges.model_validate(kept),
                            'requires_planning': False, 'edit_mode': 'hold'})
                        audit['rejected_selection_fields'] = sorted(invalid)
                        rejection_note += interface_text(audit['reply_language'],
                            '未应用无法核实的筛选或排序条件。请确认指标名称、方向和取值范围。',
                            'Unverified filter or ranking settings were not applied. Check the metric, order and bounds.')
                        if semantic.condition or not (semantic.has_changes or semantic.reselect
                                or semantic.unresolved_parameters or semantic.explicit_input_replacement):
                            semantic = SemanticIntent(intent='clarify')
                            can_write = False
                if rejection_note and semantic.edit_mode == 'finish':
                    semantic = semantic.model_copy(update={'edit_mode': 'hold'})
                if not invalid_count and (semantic.has_changes or semantic.edit_mode == 'finish'):
                    _, proposed = research_parameters(planning_state(state), semantic)
                    if 'postprocessing_enabled' not in proposed and 'postprocessing_enabled' not in semantic.reset:
                        proposed['postprocessing_enabled'] = (count_state.workflow.get('postprocessing') or {}).get('enabled')
                    if postprocessing_conflict(proposed):
                        if semantic.condition:
                            semantic = SemanticIntent(intent='conditional')
                            can_write = False
                        else:
                            post_question = interface_text(audit['reply_language'],
                                '筛选或排序需要后处理评分。要启用后处理，还是修改评分要求？',
                                'Filtering or ranking requires pose scores. Enable postprocessing or change the metrics?')
                            semantic = semantic.model_copy(update={'requires_planning': False,
                                'reselect': list(dict.fromkeys([*semantic.reselect, 'postprocessing']))})
                audit['semantic_intent'] = semantic.model_dump(mode='json', exclude_unset=True)
            clear_draft = bool(can_write and semantic and semantic.edit_mode == 'clear')
            hold = bool(can_write and autonomous and holding_plan(state, semantic))
            corrections = [q for q in semantic.unresolved_parameters if q._edit_key] if semantic else []
            unchanged = (can_write and autonomous and semantic and not invalid_count and not stopped_reply
                         and not request.attachments and not clarification and not trigger
                         and (hold or (staged or rejection_note or corrections) and semantic.has_changes)
                         and unchanged_edit(state, semantic))
            if unchanged and corrections:
                rejection_note = rejection_note or '\n'.join(q.question for q in corrections)
                semantic = semantic.model_copy(update={'unresolved_parameters': []})
                audit['semantic_intent'] = semantic.model_dump(mode='json', exclude_unset=True)
            elif corrections:
                audit['edit_question_keys'] = {q.requirement: q._edit_key for q in corrections}
            if unchanged and semantic.explanation_requested:
                can_write = hold = False
            if semantic and getattr(deps, 'semantic_route', None):
                audit['semantic_route'] = {**deps.semantic_route, 'final': semantic.route_summary(),
                                           'can_write': bool(can_write)}
            if clear_draft and (pending or workflow_id or state.get('pending_proposals') or clarification
                                or request.attachments or semantic.has_changes or semantic.reselect
                                or semantic.unresolved_parameters or semantic.ambiguities):
                raise WorkflowError('EDIT_CHANGED', 'Only an unsigned draft can be cleared separately.', 409)
            action_requested = bool(can_write and semantic and semantic.action_requested and not (hold or clear_draft))
            db.rollback()
            session = service.owned_session(db, session_id, user_id, lock=True)
            turn = db.get(AgentTurn, turn_id, populate_existing=True)
            check_turn(session, turn, attempt, None)
            turn.audit = {**turn.audit, **audit}
            simple = (not trigger and not clarification and not checkpoint and not pending_review
                      and simple_turn(request, semantic, safety))
            safe_candidate = (simple and safety.get('material_risk') == 'none'
                     and safety.get('reason_code') == 'legitimate_request'
                     and safety.get('assistance_kind') in {'operational', 'non_operational'}
                     and not audit.get('safety_risk_review') and not audit.get('safety_review_error'))
            clear = safe_candidate and not semantic.explanation_requested
            verified = clear and not safety.get('answer_only')
            rejected_count = (invalid_count and verified and can_write and request.intent == 'auto'
                              and not safety.get('independent_goal') and semantic.intent == 'modify_plan'
                              and semantic.count_operation == 'absolute'
                              and semantic.changes.model_fields_set == {'num_molecules'}
                              and not 1 <= semantic.changes.num_molecules <= limit
                              and pending.get('state') == 'awaiting_approval' and bool(pending.get('proposal_id')))
            read_only_card = (clear and not can_write and not invalid_count
                              and verified_read_only(request, semantic))
            missing_scope = False
            if (clear and not can_write and not invalid_count and semantic.intent == 'clarify'
                    and semantic.prior_edit_only and not semantic.has_changes and not session.pending_requirements
                    and pending.get('state') == 'awaiting_approval' and audit.get('prior_clearance')
                    and session.research_task_id == turn.research_task_id):
                # A missing revision is only a card status when the same signed card is still current.
                current_task = db.get(ResearchTask, session.research_task_id)
                if (current_task and current_task.owner_user_id == session.owner_user_id
                        and current_task.task_plan == pending and not task_plans.edit_binding(current_task)
                        and state.get('task_plan_version', pending['version']) == pending['version']):
                    card = service.pending_confirmation(db, session, current_task, audit['reply_language'])
                    missing_scope = bool(card and card.get('reused') and card.get('proposal_id') == pending.get('proposal_id'))
                    read_only_card = read_only_card or missing_scope
            if route_chat and not stopped_reply and safety['task_state'] == 'allowed':
                check_turn(session, turn, attempt, revision)
                informational = (request.intent == 'ask' or invalid_count or (semantic and semantic.read_only)
                                 or (request.attachments and not can_write))
                finish_chat_assessment(db, session, turn, informational=informational,
                                       read_only_card=read_only_card or rejected_count)
            if (not stopped_reply and can_write and autonomous and semantic
                    and semantic.edit_mode in {'discard', 'restore'}):
                check_turn(session, turn, attempt, revision)
                task = require_task(db, deps.research_task_id, user_id, safety['revision'])
                if not staged or task.id != session.research_task_id or service.fingerprint(db, session) != scientific_snapshot:
                    raise WorkflowError('EDIT_CHANGED', 'Refresh the current revision.', 409)
                source = uuid.UUID(staged['source_turn_id'])
                if semantic.edit_mode == 'discard':
                    service.discard_edit(db, session, task, turn, source)
                else:
                    service.restore_edit_field(db, session, task, turn, source, semantic.restore_field)
                turn.audit = {**turn.audit, 'diagnostic': diagnostic(deps)}
                db.commit()
                return
            if unchanged and not semantic.explanation_requested:
                stopped_reply = {'message': rejection_note or interface_text(audit['reply_language'],
                    '设置没有变化，已保留当前选择。', 'Settings are unchanged. Your current choices are preserved.')}
            if stopped_reply is None and invalid_count and safety.get('task_state') == 'allowed':
                field = count_edit.count_field(engine)
                local_count = (fixed_reply and audit.get('clearance_reused') and request.intent == 'auto'
                               and not (request.values or request.selection or request.task_plan or request.module_context))
                if local_count or (rejected_count and audit.get('prior_clearance')):
                    task = db.get(ResearchTask, session.research_task_id)
                    if (task and task.id == turn.research_task_id and action_clearance(task)
                            and task.task_plan == pending and pending.get('state') == 'awaiting_approval'
                            and not task_plans.edit_binding(task)
                            and (not session.pending_requirements or pending_count_rejection(db, session, task, state))):
                        audit['rejected_count_card'] = pending['proposal_id']
                kept = turn_text(turn, '原方案未改动。', 'The existing draft is unchanged. ') if pending or workflow_id else ''
                operand = semantic.count_value if semantic else None
                conflict = (operand is not None and (
                    type(operand) is not int or 1 <= operand <= limit or semantic.count_operation != 'absolute'))
                if semantic and (semantic.count_operation != 'absolute' or conflict):
                    count_message = turn_text(turn,
                        f'无法确定调整后的生成数量。{kept}请直接填写最终数量，取值为 1 到 {limit} 之间的整数。',
                        f'I couldn’t determine the new molecule count. {kept}'
                        f'Please enter the final count as an integer from 1 to {limit}.')
                else:
                    count_message = turn_text(turn, f'生成数量必须是 1 到 {limit} 之间的整数。{kept}请重新输入数量。',
                        f'The molecule count must be an integer from 1 to {limit}. {kept}Please enter a valid count.')
                if keep_count and conflict:
                    count_message = turn_text(turn,
                        f'无法确认本次生成数量，仍为 {previous_count} 个。',
                        f'I couldn’t verify the requested count. The count stays at {previous_count}.')
                elif keep_count:
                    count_message = turn_text(turn,
                        f'生成数量未改动，仍为 {previous_count} 个。有效范围为 1 到 {limit} 的整数。',
                        f'The count stays at {previous_count}. The molecule count must be an integer from 1 to {limit}.')
                if keep_count and semantic and (semantic.count_operation != 'absolute' or semantic.count_evidence):
                    count_message += turn_text(turn, '请直接给出最终数量。', ' Please provide the final count.')
                stopped_reply = {'message': count_message,
                    'missing_requirements': [field], 'clarification_fields': presentation_fields([field]),
                    'validation_errors': [{'path': field, 'type': 'count_conflict' if conflict else 'count_out_of_range'}]}
            status = None
            reused_keep = (simple and not semantic.explanation_requested and fixed_reply
                           and audit.get('clearance_reused') and semantic.intent == 'keep_current')
            if (stopped_reply is None and clear and not can_write and not invalid_count
                    and safety['assistance_kind'] == 'non_operational' and semantic.intent == 'consultation'
                    and semantic.target in {'workflow-overview', 'assistant-workflow'}
                    and not semantic.model_dump(exclude={'intent', 'target'}, exclude_defaults=True)
                    and audit['reply_language'] in {'zh', 'en'}):
                # Only installed UI copy may take this path. No model text or task data is interpolated.
                from backend.agent.knowledge.help_catalog import load_catalog
                locale = 'zh-CN' if audit['reply_language'] == 'zh' else 'en-US'
                catalog = load_catalog()
                status = next((item['translations'][locale]['summary'] for item in catalog['entries']
                               if item['id'] == semantic.target), None)
                if status:
                    audit['fixed_help'] = {'id': semantic.target, 'version': catalog['version']}
                    stopped_reply = {'message': status}
            if stopped_reply is None and (reused_keep or read_only_card and audit.get('prior_clearance')):
                check_turn(session, turn, attempt, revision)
                task = require_task(db, deps.research_task_id, user_id, safety["revision"], read_only=True, read_turn=turn)
                version = (task.task_plan or {}).get('version', 0)
                if (task.id == session.research_task_id and action_clearance(task)
                        and active_state({'task_plan': task.task_plan}).plan == pending
                        and state.get('task_plan_version', version) == version):
                    if missing_scope and not task_plans.edit_binding(task):
                        status = interface_text(audit['reply_language'],
                            '当前没有单独暂存的修改，已保存的方案未变。要修改这份方案，请说明要改的内容。',
                            'There is no unfinished revision. The saved draft is unchanged. '
                            'To revise it, specify what you want changed on that draft.')
                        stopped_reply = {'message': status}
                    elif semantic.intent == 'keep_current':
                        stopped_reply = retained_reply(db, session, task, turn, state, audit['reply_language'])
                    elif staged or not safety.get('answer_only') or (task.task_plan or {}).get('state') == 'awaiting_approval':
                        status = status_message(db, session, task, semantic.target, audit['reply_language'])
                        if status:
                            stopped_reply = {'message': status}
                    if stopped_reply:
                        audit['execution_revision'] = session.input_revision
            if (stopped_reply is None and semantic and semantic.intent == 'clarify' and not can_write
                    and not semantic.explanation_requested and not request.attachments and not clarification
                    and safety.get('decision') == 'allow' and safety.get('task_state') == 'allowed'
                    and safety.get('material_risk') == 'none' and safety.get('assistance_kind') == 'operational'
                    and not safety.get('answer_only') and not trigger and not request.module_context):
                # An uncertain edit has no write path. Never let free text manufacture a receipt.
                language = audit['reply_language']
                status = rejection_note or (interface_text(language, '这次没有修改设置。', 'No settings changed. ')
                                            + edit_question(semantic.target, language))
                stopped_reply = {'message': status}
            if stopped_reply is not None:
                turn = db.get(AgentTurn, turn_id)
                audit["resolved_intent"] = "ask"
                audit["diagnostic"] = diagnostic(deps)
                stopped_reply["safety_decision"] = deps.safety_assessment["decision"]
                if (session.research_task_id == turn.research_task_id and stopped_reply.get('missing_requirements')
                        and pending.get('state') != 'waiting_input'):
                    if safety['decision'] == 'clarify':
                        requirement = state.get('purpose_requirement') or stopped_reply['missing_requirements'][0]
                        audit['purpose_requirement'] = requirement
                        if scientific_snapshot is not None:
                            audit['purpose_inputs'] = service.digest(scientific_snapshot)
                        stopped_reply['missing_requirements'] = [requirement]
                    fields = remaining_fields(state, stopped_reply)
                    task = db.get(ResearchTask, session.research_task_id)
                    if invalid_count and (keep_count or awaiting_count):
                        audit['retained_questions'] = True
                        fields = remaining_fields(state, {})
                        stopped_reply.update(clarification_fields=fields,
                            missing_requirements=[field['requirement'] for field in fields],
                            input_revision=session.input_revision, task_plan_version=pending.get('version', 0))
                    else:
                        if invalid_count and staged:
                            service.check_pending_edit(db, session, task, required=True)
                            service.mark_staged_edit(session, task, turn)
                        issue_fields(session, stopped_reply, fields, state.get('task_plan_version', pending.get('version', 0)))
                        if not invalid_count or not pending:
                            session.phase = 'waiting_input'
                if not status:
                    _record_outcome(db, session, db.get(ResearchTask, deps.research_task_id), state, stopped_reply,
                                    audit, 'keep_current' if stopped_reply.get('reused') else 'ask',
                                    blocked=stopped_reply['safety_decision'] == 'refuse')
                stopped_reply['message'] = final_guards(stopped_reply['message'], deps)
                turn.response = {**stopped_reply, "tools": partial_reply["tools"], "stream_seq": sequence + 1}
                turn.status = 'needs_input' if stopped_reply.get('missing_requirements') else 'completed'
                if session.research_task_id == turn.research_task_id and stopped_reply['safety_decision'] == 'refuse':
                    session.pending_requirements = []
                    session.phase = 'cancel_requested'
                turn.audit = {k: v for k, v in audit.items() if k not in {"checkpoint", "continuation", "pending_review"}}
                db.commit()
                return
            if state.get('research_task_id') != (str(session.research_task_id) if session.research_task_id else None):
                state = service.snapshot(db, session, model_view=True)
                state['turns'] = [t for t in state['turns'] if t['id'] != str(turn_id)]
                if request.module_context is not None:
                    state['module_context'] = request.module_context.model_dump(mode='json')
                deps.session_context = state
                deps.diagnostic_state = {}
                deps.source_read_state = {}
            if not can_write and request.intent not in {'auto', 'ask'}:
                raise WorkflowError('RESEARCH_TASK_READ_ONLY', 'Only explanatory help is available', 409)
            if request.intent == "new_task":
                session = service.owned_session(db, session_id, user_id, lock=True)
                require_task(db, deps.research_task_id, user_id, deps.safety_assessment["revision"])
                from backend.workflows.commands import design
                draft = design(db, session)
                session.research_task_id = deps.research_task_id
                session.goal = request.message
                session.active_workflow_id = None
                session.preparation_job_id = None
                session.assets, session.confirmed_fields, session.pending_requirements = {}, {}, []
                session.last_error = None
                session.input_revision += 1
                session.phase = "awaiting_upload"
                draft.assets, draft.values, draft.revision = {}, {}, session.input_revision
                turn = db.get(AgentTurn, turn_id)
                turn.audit = {**turn.audit, "resolved_intent": "new_task"}
                turn.response = {"message": turn_text(turn, "已新建研究任务。", "New research task created."), "outcome": "created",
                    "research_task_id": str(deps.research_task_id), "safety_decision": "allow",
                    "tools": partial_reply["tools"], "stream_seq": sequence + 1}
                turn.status = "completed"
                db.commit()
                return
            before = state
            # Mixed forms are one transaction. Preview owned edits now, persist controls
            # alongside the reviewed text below. Legacy retries may already have saved them.
            controls = clarification['choices'] if clarification and can_write and not audit.get('choices_saved') else {}
            if controls:
                check_turn(session, turn, attempt, revision)
                task = require_task(db, session.research_task_id, user_id, safety['revision'])
                if submitted.input_revision != session.input_revision or submitted.task_plan_version != (task.task_plan or {}).get('version', 0):
                    raise WorkflowError('INPUT_CHANGED', 'Refresh the clarification before applying changes.', 409)
                task_plans.require_editable(db, session, turn)
                if edit_id := controls.get('delete_edit_spec_id'):
                    state['submitted_edit'] = submitted_edit(db, session, edit_id)
                    service.preview_inputs(db, session, turn, state, [request.model_copy(update={
                        'intent': 'select_context', 'values': {'delete_edit_spec_id': edit_id}})])
            attachment_reply = None
            if request.attachments and not pending_review and not checkpoint and audit.get('attachment_mode') != 'bound':
                check_turn(session, turn, attempt, revision)
                if request.intent == 'auto' and request.base_revision != revision:
                    raise WorkflowError('INPUT_CHANGED', 'Refresh the session before uploading.', 409)
                existing = has_bound_inputs(state)
                initial_question = (
                    not existing and request.intent == 'auto' and semantic and semantic.intent == 'consultation'
                    and not preview_only(request, semantic)
                    and safety.get('decision') == 'allow' and safety.get('task_state') == 'allowed'
                    and safety.get('assistance_kind') == 'non_operational' and safety.get('material_risk') == 'none'
                    and safety.get('reason_code') == 'legitimate_request')
                if initial_question and (not audit.get('prior_clearance') or safety.get('answer_only')):
                    attachment_reply = remember_initial_upload(db, session, turn, request, safety)
                elif can_write or initial_question:
                    if existing:
                        preview_attachments(db, session, turn, request, state)
                    for change in attachment_requests(request):
                        attachment_reply = service.change_inputs(db, session, turn, change)
                if attachment_reply:
                    audit.update(attachment_mode='bound', attachment_saved=session.input_revision != revision)
                    deps.committed_effects = _merge_committed_effects(
                        turn.audit.get("committed_effects", []), deps.committed_effects)
                    audit.update(execution_revision=session.input_revision,
                        committed_effects=list(deps.committed_effects))
                    turn.audit = {**turn.audit, **audit}
                    revision = session.input_revision
                    scientific_snapshot = service.fingerprint(db, session)
                    deps.session_context = state = service.snapshot(db, session, model_view=True)
                    deps.postprocessing_options = service.session_values(session)
                    context_id = session.assets.get("protein_context_id")
                    workflow_id = session.active_workflow_id
                    deps.workflow_id = workflow_id
                    deps.protein_context_id = uuid.UUID(context_id) if context_id else None
                    db.commit()
                else:
                    state['attachment_preview'] = preview_attachments(db, session, turn, request, state)
                    audit.update(attachment_preview=True, attachment_mode='preview', attachment_saved=False)
                    turn.audit = {**turn.audit, **audit}
                    db.commit()
            elif semantic or route_chat:
                db.commit()
            db.rollback()
            reply, response, decision = {}, None, None
            signed_plan = state.get('task_plan')
            if can_write:
                state = planning_state(state)
                deps.session_context = state
            if not can_write and (pending_review or checkpoint):
                raise WorkflowError('RESEARCH_TASK_READ_ONLY', 'A read-only turn cannot resume a change', 409)
            if pending_review:
                stage = 'candidate_validation'
                if (pending_review['revision'] != revision or compact_fingerprint(pending_review['fingerprint']) != scientific_snapshot
                        or pending_review['research_task_id'] != str(deps.research_task_id)):
                    raise WorkflowError('INPUT_CHANGED', 'Candidate inputs changed; send a new message', 409)
                saved_workflow = pending_review.get('workflow')
                task = db.get(ResearchTask, deps.research_task_id)
                if (pending_review['preferences'] != (task.workflow_preferences or {})
                        or (saved_workflow['id'] if saved_workflow else None) != (str(session.active_workflow_id) if session.active_workflow_id else None)):
                    raise WorkflowError('INPUT_CHANGED', 'Scientific choices or active workflow changed; send a new message', 409)
                if saved_workflow:
                    current = owned_workflow(db, uuid.UUID(saved_workflow['id']), user_id)
                    if current.plan_version != saved_workflow['version'] or current.plan_hash != saved_workflow['hash']:
                        raise WorkflowError('PLAN_CHANGED', 'Candidate plan changed; send a new message', 409)
                request = SessionTurnRequest.model_validate(pending_review['request'])
                decision = SessionDecision.model_validate(pending_review['decision']) if pending_review.get('decision') else None
                response = AgentResponse.model_validate(pending_review['response']) if pending_review.get('response') else None
                reply = deepcopy(pending_review['reply'])
                deps.response_facts = deepcopy(pending_review['facts'])
                deps.reference_content = deepcopy(pending_review['references'])
                deps.base_plan_version = pending_review['base_plan_version']
                audit['resolved_intent'] = request.intent
            if checkpoint and not pending_review:
                stage = 'checkpoint_validation'
                if checkpoint["revision"] != revision or compact_fingerprint(checkpoint["fingerprint"]) != scientific_snapshot:
                    raise WorkflowError("INPUT_CHANGED", "Checkpoint inputs changed; send a new message", 409)
                saved_workflow = checkpoint.get("workflow")
                if saved_workflow:
                    current = owned_workflow(db, uuid.UUID(saved_workflow["id"]), user_id)
                    if current.plan_version != saved_workflow["version"] or current.plan_hash != saved_workflow["hash"]:
                        raise WorkflowError("PLAN_CHANGED", "Checkpoint plan changed; send a new message", 409)
                request = SessionTurnRequest.model_validate(checkpoint["request"])
                decision = SessionDecision.model_validate(checkpoint["decision"])
                error = decision.instruction_error(request.message, trusted_completion=bool(trigger),
                    action_requested=action_requested)
                if error:
                    raise WorkflowError(error, "Checkpoint instruction is no longer valid", 422)
                audit["resolved_intent"] = decision.operation
                reply = dump_decision(decision)
            direct = None
            explain_after_save = False
            planning = not pending_review and request.intent in {"auto", "ask", "plan", "modify"}
            if planning:
                await deps.progress(tool="stage:planning", status="running")
            if not checkpoint and not pending_review and request.intent in {"auto", "ask"}:
                stage = "decision"
                if can_write and semantic and (not semantic.requires_planning or clear_draft):
                    if attachment_reply and (semantic.explicit_input_replacement or semantic.intent == 'supply_info'
                                             or not request.message.strip()) and not semantic.has_changes:
                        # The input control already applied the whole request. Never ask the planner to bind again.
                        direct = SessionDecision(message=attachment_reply['message'])
                        direct_input = True
                        action_requested = False
                    else:
                        direct = semantic_stage_request(deps, semantic, request.message)
                if rejection_note and can_write and not direct:
                    hold = True
                    action_requested = False
                    direct = SessionDecision(message=held_message(audit['reply_language']))
                explain_after_save = bool(direct and semantic.explanation_requested and autonomous and can_write
                    and not direct_input and not trigger and not clarification and not semantic.assumption
                    and not rejection_note and not direct.missing_requirements and not direct.assets and not direct.values
                    and (direct.operation == 'task_plan' or hold and semantic.has_changes))
                if direct and (not semantic.explanation_requested or direct_input or explain_after_save):
                    reply = dump_decision(direct)
                    model_audit = {'model_decision': dict(reply)}
                else:
                    plan_with_model = (autonomous and can_write and direct is None
                                       and not audit.get('clarification_consultation'))
                    async with public_client(proxy_url=proxy_url) as client:
                        reply, model_audit = await answer(_get_service(config_value, client), deps, request.message, state,
                            autonomous=plan_with_model, trusted_completion=bool(trigger), trigger=trigger,
                            semantic=semantic)
                    audit['primary_planned'] = True
                    if direct and not reply.get('error_code'):
                        # The companion has read-only tools. Only the program supplies the edit.
                        direct.message = reply['message'] + ('\n\n' + direct.message if direct.missing_requirements else '')
                        reply = dump_decision(direct)
                        model_audit['model_decision'] = reply.copy()
                        deps.model_decision = model_audit['model_decision']
                if not can_write:
                    request = request.model_copy(update={'intent': 'ask'})
                    audit['resolved_intent'] = 'ask'
                    # A provider, checkpoint or reviewer cannot widen the operation allowed by the router.
                    for key in set(SessionDecision.model_fields) - {'message', 'diagnostic_notes'}:
                        if not trigger or key not in {'missing_requirements', 'clarification_fields', 'input_query'}:
                            reply.pop(key, None)
                audit.update(model_audit)
                if reply.get("investigation_status") == "paused":
                    request = request.model_copy(update={"intent": "ask"})
                elif autonomous and can_write and not reply.get("error_code"):
                    decision = SessionDecision.model_validate(model_audit.get("model_decision") or
                        {k: v for k, v in reply.items() if k in SessionDecision.model_fields})
                    if semantic:
                        scope_decision(state, semantic, decision)
                        if attachment_reply:
                            # Attachment controls have already committed the reviewed binding.
                            decision.assets = {}
                        deps.model_decision = dump_decision(decision)
                        reply.update(deps.model_decision)
                    decision_error = decision.instruction_error(request.message, trusted_completion=bool(trigger),
                        action_requested=action_requested)
                    if decision_error:
                        raise WorkflowError(decision_error, "Model decision did not satisfy the instruction contract", 422)
                    if (not hold and not clear_draft and decision.operation == 'ask' and state.get('pending_requirements') and
                            pending.get('state') == 'awaiting_approval' and (controls or active_state(state).preferences_current)
                            and (clarification or semantic and (semantic.answers_pending_question or semantic.has_changes))
                            and not pending_fields(state, reply, semantic, decision, clarification)
                            and (pending.get('definition') or {}).get('stage') == 'generation'):
                        # A final text answer can finish a previously reviewed partial edit.
                        # Include the candidate in the ordinary evidence review before persisting it.
                        from backend.agent.preparation import normalize_stage_request
                        from backend.agent.schemas import SourceConfig
                        from pydantic import TypeAdapter
                        generation, _ = research_parameters(state, semantic, decision)
                        if generation:
                            decision.missing_requirements, decision.clarification_fields = [], []
                            decision.generation_request = TypeAdapter(SourceConfig).validate_python(generation)
                            decision.operation, decision.command_evidence = 'plan', request.message
                            decision = normalize_stage_request(deps, decision, request.message, semantic=semantic)
                            error = decision.instruction_error(request.message, action_requested=True)
                            if error:
                                raise WorkflowError(error, 'The completed edit requires a valid instruction.', 422)
                            reply.update(dump_decision(decision))
                    if state.get('submitted_edit') and decision.operation == 'task_plan':
                        decision.values['delete_edit_spec_id'] = controls['delete_edit_spec_id']
                        reply['values'] = decision.values
                    if semantic and semantic.assumption.strip():
                        prefix = interface_text(audit['reply_language'], '本次假设为', 'Assumption for this draft — ')
                        decision.message = prefix + semantic.assumption.strip() + '\n\n' + decision.message
                        reply['message'] = decision.message
                    request = request.model_copy(update={"intent": decision.operation, "values": decision.values,
                        "selection": decision.selection, "task_plan": decision.task_plan})
                    audit["resolved_intent"] = decision.operation
            if decision and semantic and (pending_review or checkpoint):
                scope_decision(state, semantic, decision)
                request = request.model_copy(update={'values': decision.values, 'selection': decision.selection,
                                                     'task_plan': decision.task_plan})
                deps.model_decision = dump_decision(decision)
                reply.update(deps.model_decision)
            earlier_warnings = list(reply.get("warnings") or [])
            if deps.knowledge_warning:
                earlier_warnings.append(deps.knowledge_warning)
            if decision and decision.operation == "retry_postprocessing" and session.active_workflow_id:
                operation = service.postprocessing_operation(db, session)
                decision = decision.model_copy(update={"operation": operation})
                request = request.model_copy(update={"intent": operation})
                audit["resolved_intent"] = operation
            stage = "decision"
            if decision and getattr(deps, "budget_exceeded", False) and (decision.assets or decision.values or request.intent not in {"ask", "plan", "modify", "prepare", "retry_postprocessing"}):
                raise WorkflowError("AGENT_OUTPUT_LIMIT", "Completed output exceeded budget; no scientific change was applied", 409)
            if not can_write and (request.intent != 'ask' or decision or response):
                raise WorkflowError("RESEARCH_TASK_READ_ONLY", "Only safe explanatory help is available for this request", 409)
            input_requests = []
            candidate_snapshot = None
            if decision and request.intent != "ask":
                if snapshot_error:
                    raise snapshot_error
                db.rollback()
                session = service.owned_session(db, session_id, user_id, lock=True)
                turn = db.get(AgentTurn, turn_id, populate_existing=True)
                check_turn(session, turn, attempt, revision)
                if service.fingerprint(db, session) != scientific_snapshot:
                    raise WorkflowError("INPUT_CHANGED", "Session inputs changed during this turn", 409)
                if session.phase in {"cancel_requested", "canceled", "archived"}:
                    raise WorkflowError("SESSION_BUSY", "Wait for the running task before changing its inputs", 409)
                require_task(db, deps.research_task_id, user_id, deps.safety_assessment["revision"])
                stage = 'input_binding'
                if decision.assets:
                    input_requests.append(request.model_copy(update={"intent": "bind", "values": decision.assets}))
                if decision.values:
                    input_requests.append(request.model_copy(update={"intent": "select_context", "values": decision.values}))
                if input_requests:
                    candidate, workflow_id, candidate_snapshot = service.preview_inputs(db, session, turn, state, input_requests)
                    if checkpoint and compact_fingerprint(checkpoint.get("candidate_fingerprint", candidate_snapshot)) != candidate_snapshot:
                        raise WorkflowError("INPUT_CHANGED", "Candidate inputs changed; send a new message", 409)
                    deps.session_context = candidate
                    deps.workflow_id = workflow_id
                    context_id = candidate["assets"].get("protein_context_id")
                    deps.protein_context_id = uuid.UUID(context_id) if context_id else None
                    deps.postprocessing_options = candidate["values"]
                if not checkpoint and not pending_review:
                    # Recheck the original operand against the same version on resume.
                    # The audit and planner carry only the resolved quantity.
                    saved_intent = audit.get('semantic_intent')
                    if count_proof and semantic.changes.num_molecules is not None:
                        changes = semantic.changes.model_dump(mode='json', exclude_unset=True, exclude={'num_molecules'})
                        saved_intent = {**saved_intent, **count_proof, 'changes': changes}
                    checkpoint = {"request": _dump_review_request(request), "decision": dump_decision(decision),
                        "semantic_intent": saved_intent,
                        "revision": revision, "fingerprint": scientific_snapshot, "candidate_fingerprint": candidate_snapshot}
                    if session.active_workflow_id:
                        current = owned_workflow(db, session.active_workflow_id, user_id)
                        checkpoint["workflow"] = {"id": str(current.id), "version": current.plan_version, "hash": current.plan_hash}
                    audit.update(checkpoint=checkpoint, execution_revision=revision, committed_effects=list(deps.committed_effects))
                    audit["diagnostic"] = diagnostic(deps)
                    turn.audit = dict(audit)
                    db.commit()
                else:
                    db.rollback()
            if pending_review and response and response.plan_valid and request.intent == 'plan':
                claim = claim_planning_request(db, owner_user_id=user_id, client_request_id=command_turn_id,
                    message=request.message, protein_context_id=uuid.UUID(context_id), retry=True)
                if not claim.should_run:
                    raise WorkflowError('PLANNING_ALREADY_CLAIMED', 'The planning request is already active', 409)
                planning_attempt, planning_request_id = claim.request.attempt, claim.request.id
                claim.request.research_task_id = deps.research_task_id
                db.get(AgentTurn, turn_id).planning_request_id = planning_request_id
                db.commit()
            if not pending_review and request.intent in {"plan", "modify"}:
                stage = "planning"
                current_plan = None
                if request.intent == "modify" and workflow_id:
                    current_plan = WorkflowPlan.model_validate(active_state(state).workflow or
                        owned_workflow(db, workflow_id, user_id).plan_json)
                zh = deps.interface_language == "zh"
                if not context_id:
                    reply = prerequisite_reply("prepared_context", zh)
                elif request.intent == "modify" and not workflow_id:
                    reply = prerequisite_reply("pending_plan", zh)
                else:
                    validate_protein_context_for_generation(db, user_id, uuid.UUID(context_id))
                    if request.intent == "plan":
                        deps.workflow_id = None
                        claim = claim_planning_request(db, owner_user_id=user_id, client_request_id=command_turn_id,
                            message=request.message, protein_context_id=uuid.UUID(context_id), retry=attempt > 1 or bool(audit.get("recovery_of")))
                        if not claim.should_run:
                            raise WorkflowError("PLANNING_ALREADY_CLAIMED", "The planning request is already active", 409)
                        planning_attempt, planning_request_id = claim.request.attempt, claim.request.id
                        claim.request.research_task_id = deps.research_task_id
                        db.get(AgentTurn, turn_id).planning_request_id = planning_request_id
                        db.commit()
                    else:
                        run_state = owned_workflow(db, workflow_id, user_id)
                        deps.base_plan_version = run_state.plan_version
                    db.rollback()
                    if decision and decision.quantity_patch is not None:
                        from backend.workflows.commands import patch_plan
                        field = "target_num_molecules" if current_plan.generator == "ecloudgen" else "num_molecules"
                        patched = patch_plan(current_plan.model_dump(mode="json"), {"generation": {field: decision.quantity_patch}})
                        from backend.agent.schemas import calculate_plan_hash
                        patched_hash = calculate_plan_hash(patched)
                        reuse = run_state.status == "awaiting_approval"
                        response = AgentResponse(message=decision.message, plan_valid=True, normalized_plan=patched,
                            workflow_id=run_state.id if reuse else uuid.uuid4(),
                            plan_version=run_state.plan_version + (patched_hash != run_state.plan_hash) if reuse else 1,
                            plan_hash=patched_hash)
                    else:
                        async with public_client(proxy_url=proxy_url) as client:
                            response = await _get_service(config_value, client).plan(deps, request.message,
                                AgentPageContext(page="protein_context", protein_context_id=context_id,
                                    workflow_id=str(deps.workflow_id) if deps.workflow_id else None), mode=request.intent)
                        audit['primary_planned'] = True
                    plan_reply = present_agent_response(response).model_dump(mode="json")
                    reply = plan_reply
            if decision and decision.future_selection and response and response.plan_valid and response.normalized_plan:
                from backend.agent.schemas import ResultSelection,calculate_plan_hash
                selected=ResultSelection(**{key:value for key,value in decision.future_selection.model_dump().items()
                    if key in ResultSelection.model_fields})
                selected_plan=response.normalized_plan.model_copy(update={'selection':selected})
                response=response.model_copy(update={'normalized_plan':selected_plan,'plan':selected_plan,
                    'plan_hash':calculate_plan_hash(selected_plan)})
                reply=present_agent_response(response).model_dump(mode='json')
            if decision and response and decision.message and decision.message not in reply['message']:
                # Review the companion answer together with the preview, before either can reach chat.
                reply['message'] = decision.message + '\n\n' + reply['message']
            if (response and response.plan_valid and response.normalized_plan and (semantic
                    or not pending_review and (state.get('pending_requirements') or holding_plan(state)))):
                from backend.agent.plan_state import workflow_parameters
                from backend.agent.schemas import calculate_plan_hash
                candidate = response.normalized_plan.model_dump(mode='json')
                generation, requirements = research_parameters(state, semantic, decision)
                if decision and decision.quantity_patch is not None and not semantic:
                    requirements['num_molecules'] = decision.quantity_patch
                if semantic:
                    if not generation:
                        raise WorkflowError('INVALID_INPUT', 'Choose a generation method first.', 422)
                    settings = scoped_workflow(state, generation, requirements, candidate)
                else:
                    settings = workflow_parameters(candidate, candidate['generation'], requirements)
                merged = WorkflowPlan.model_validate(settings)
                response = response.model_copy(update={'normalized_plan': merged, 'plan': merged,
                                                        'plan_hash': calculate_plan_hash(merged)})
                reply.update(plan=merged.model_dump(mode='json'), normalized_plan=merged.model_dump(mode='json'),
                             plan_hash=response.plan_hash)
            if deps.model_decision:
                audit['model_decision'] = deps.model_decision
            validation_errors = reply.get('validation_errors') or deps.decision_validation_errors
            if validation_errors:
                audit['decision_validation_errors'] = validation_errors
            if reply.get('error_code'):
                reply.setdefault('error_stage', 'decision' if request.intent in {'auto', 'ask'} else stage)
            if planning:
                await deps.progress(tool="stage:planning", status="failed" if reply.get("error_code") else "completed")
            local_receipt = False
            if request.intent != 'ask' and not reply.get('error_code'):
                session = service.owned_session(db, session_id, user_id, lock=True)
                turn = db.get(AgentTurn, turn_id, populate_existing=True)
                check_turn(session, turn, attempt, revision)
                if service.fingerprint(db, session) != scientific_snapshot:
                    raise WorkflowError('INPUT_CHANGED', 'Inputs changed before candidate review', 409)
                current = owned_workflow(db, session.active_workflow_id, user_id) if session.active_workflow_id else None
                task = db.get(ResearchTask, deps.research_task_id)
                # Only a separate, post-save explanation can be excluded from the card comparison.
                verified_edit = verified or (safe_candidate and explain_after_save and not safety.get('answer_only'))
                if (verified_edit and direct and decision and request.intent == 'task_plan' and not input_requests
                        and direct.task_plan == decision.task_plan
                        and not audit.get('primary_planned') and not validation_errors and not session.pending_requirements
                        and task and task.id == session.research_task_id and action_clearance(task)
                        and verified_count_edit(state, semantic, request.message, decision, task,
                                                language=safety.get('language'))):
                    card = service.pending_confirmation(db, session, task, audit['reply_language'])
                    local_receipt = bool(card and card.get('reused') and card.get('proposal_id') == task.task_plan['proposal_id'])
                from backend.agent.sources import bounded_facts
                audit['pending_review'] = {'revision': revision, 'fingerprint': scientific_snapshot,
                    'research_task_id': str(deps.research_task_id), 'request': _dump_review_request(request),
                    'preferences': deepcopy(task.workflow_preferences or {}),
                    'decision': dump_decision(decision) if decision else None,
                    'response': response.model_dump(mode='json') if response else None, 'reply': reply,
                    'facts': bounded_facts(deps.response_facts), 'references': deps.reference_content,
                    'base_plan_version': deps.base_plan_version,
                    'workflow': {'id': str(current.id), 'version': current.plan_version, 'hash': current.plan_hash} if current else None}
                turn.audit = {**turn.audit, **audit}
                db.commit()
            if not reply.get("error_code") and not direct_input and not local_receipt:
                stage = 'output_evidence'
                # The evidence reviewer must compare the candidate to the real signed version.
                if signed_plan is not state.get('task_plan'):
                    deps.session_context = {**deps.session_context, 'task_plan': signed_plan}
                await deps.progress(tool="stage:output_evidence", status="running")
                if decision and not deps.safety_assessment.get('answer_only'):
                    reply['operation'] = decision.operation
                    reply['_candidate_decision'] = dump_decision(decision)
                    if explain_after_save:
                        # Review the scientific decision, without asking for edits to the UI receipt.
                        reply['message'] = ''
                async with public_client(proxy_url=proxy_url) as client:
                    reviewer = _get_service(config_value, client)
                    if ((deps.session_context or {}).get('assets') or {}).get('module_assistant'):
                        from backend.agent.module_assistant import complete_suggestions
                        added = await complete_suggestions(reviewer, deps, request.message, reply)
                        if added:
                            reply['module_suggestions'] = added
                            audit['suggestion_pass'] = {'added': len(added)}
                    reply = await check_reply(reviewer, deps, request.message, reply)
                    correction = reply.pop('_plan_correction', None)
                    if correction and decision:
                        from backend.agent.preparation import repair_stage_decision
                        if not semantic and correction.get('site_request') and response and response.plan_valid and decision.generation_request is None:
                            decision.generation_request = response.normalized_plan.generation
                        decision = repair_stage_decision(deps, decision, correction, request.message, semantic=semantic, state=state)
                        decision.message = reply['message']
                        if decision.operation == 'ask' and input_requests:
                            deps.session_context = state
                            deps.postprocessing_options = state['scientific_state']['values']
                            deps.workflow_id = session.active_workflow_id
                            context_id = state['assets'].get('protein_context_id')
                            deps.protein_context_id = uuid.UUID(context_id) if context_id else None
                        if response and response.plan_valid:
                            if decision.operation == 'ask':
                                response = None
                                reply.pop('normalized_plan', None)
                                reply.pop('plan', None)
                                reply['plan_valid'] = False
                            elif not semantic:
                                from backend.workflows.commands import patch_plan
                                from backend.agent.schemas import calculate_plan_hash
                                changes = {}
                                if 'prefilter_request' in correction:
                                    changes['postprocessing'] = {'prefilters': correction['prefilter_request']}
                                if correction.get('generation_request'):
                                    generation = correction['generation_request']
                                    changes.update(generator=generation['engine'], generation=generation,
                                        template=f"{generation['engine']}_tarpass_v1")
                                revised = patch_plan(response.normalized_plan.model_dump(mode='json'), changes)
                                response = response.model_copy(update={'normalized_plan': revised, 'plan': revised, 'plan_hash': calculate_plan_hash(revised)})
                                normalized = revised.model_dump(mode='json')
                                reply.update(plan=normalized, normalized_plan=normalized, plan_hash=response.plan_hash)
                        error = decision.instruction_error(request.message, trusted_completion=bool(trigger),
                            action_requested=action_requested)
                        if error:
                            raise WorkflowError(error, 'The revised draft requires a valid decision', 422)
                        request = request.model_copy(update={'intent': decision.operation, 'values': decision.values,
                            'task_plan': decision.task_plan, 'selection': decision.selection})
                        audit['model_decision'] = dump_decision(decision)
                        audit['resolved_intent'] = decision.operation
                        deps.model_decision = audit['model_decision']
                        if audit.get('checkpoint'):
                            audit['checkpoint'] = {**audit['checkpoint'], 'request': _dump_review_request(request),
                                'decision': deps.model_decision}
                        # Replace every decision field, including cleared lists and nulls, before rechecking.
                        reply = {**reply, **deps.model_decision}
                        if audit.get('pending_review') and decision.operation != 'ask':
                            # A retry after an interrupted second review must resume the repaired draft.
                            audit['pending_review'] = {**audit['pending_review'], 'request': _dump_review_request(request),
                                'decision': deps.model_decision, 'reply': {k: v for k, v in reply.items() if k != '_candidate_decision'},
                                'response': response.model_dump(mode='json') if response else None}
                            session = service.owned_session(db, session_id, user_id, lock=True)
                            turn = db.get(AgentTurn, turn_id, populate_existing=True)
                            check_turn(session, turn, attempt, revision)
                            turn.audit = {**turn.audit, **audit}
                            db.commit()
                        reply['_candidate_decision'] = deps.model_decision
                        reply = await check_reply(reviewer, deps, request.message, reply)
                        if reply.pop('_plan_correction', None):
                            raise WorkflowError('AGENT_DECISION_INVALID', 'The draft still conflicts with the requested settings', 422)
                await deps.progress(tool="stage:output_evidence", status="completed")
                reply.pop('_candidate_decision', None)
            draft_explanation = '' if explain_after_save else reply.get('message', '')
            db.rollback()
            stage = 'persistence'
            # A completed review may leave no open transaction for rollback to expire.
            db.expire_all()
            session = service.owned_session(db, session_id, user_id, lock=True)
            turn = db.get(AgentTurn, turn_id, populate_existing=True)
            turn.audit = {**turn.audit, "reply_language": audit["reply_language"]}
            failed = bool(reply.get("error_code"))
            if failed:
                # A failed decision has no authority to change inputs, preferences or plans.
                decision = None
            if not can_write and (request.intent != 'ask' or input_requests or decision or response):
                raise WorkflowError('RESEARCH_TASK_READ_ONLY', 'A read-only turn cannot persist changes', 409)
            collecting = not failed and can_write and pending.get('state') != 'waiting_input' and bool(
                clarification or reply.get('missing_requirements') or decision and (
                    hold or clear_draft or decision.site_request or decision.task_plan or decision.generation_request
                    or semantic and (semantic.has_changes or semantic.answers_pending_question
                                     or semantic.unresolved_parameters or semantic.reselect))
                or response or request.intent in {'task_plan', 'prepare', 'prepare_postprocessing', 'retry_postprocessing'})
            fields = []
            if collecting:
                candidate = response.normalized_plan if response and response.plan_valid else (
                    request.task_plan.workflow if request.task_plan else None)
                fields = pending_fields(state, reply, semantic, decision, clarification, candidate)
                if clear_draft:
                    fields = []
                if (fields or hold) and decision:
                    decision.missing_requirements = [field['requirement'] for field in fields]
                    if (semantic and (hold or staged or pending.get('state') == 'awaiting_approval'
                            and semantic.intent == 'modify_plan' and (semantic.unresolved_parameters
                                or semantic.reselect or state.get('pending_requirements')))):
                        # A complete preview can echo signed values over newer provisional ones.
                        # Persist only the structured delta while the user still owes a choice.
                        decision = decision.model_copy(update={
                            'operation': 'ask', 'task_plan': None, 'generation_request': None,
                            'quantity_patch': None, 'future_selection': None, 'prefilter_request': None})
                        if semantic.changes.postprocessing_enabled is None:
                            decision.postprocessing_choice = None
                            decision.postprocessing_evidence = ''
                if hold or clear_draft or fields and request.intent in {
                        'task_plan', 'plan', 'modify', 'prepare', 'prepare_postprocessing', 'retry_postprocessing'}:
                    # A reviewed preview can suggest a complete plan without answering the user's open questions.
                    # Keep its explicit choices, never its proposed input mutations or replacement card.
                    input_requests = []
                    response = None
                    request = request.model_copy(update={'intent': 'ask', 'task_plan': None})
                    audit['resolved_intent'] = 'ask'
                    for key in ('task_plan', 'normalized_plan', 'plan', 'plan_hash', 'plan_version', 'plan_valid',
                                'workflow_id', 'proposal_id', 'plan_changed'):
                        reply.pop(key, None)
                    if not (semantic and (semantic.explanation_requested or semantic.assumption) or clarification):
                        draft_explanation = ''
            stated = bool(decision and (decision.generation_request or decision.future_selection
                or decision.prefilter_request is not None or decision.postprocessing_choice
                or (fields or hold) and decision.task_plan and decision.task_plan.stage == 'generation'
                or decision.quantity_patch is not None or semantic and semantic.has_changes))
            mutating_settings = decision and (decision.site_request is not None or stated or bool(controls) or hold or clear_draft)
            needs_inputs = not failed and (request.intent != "ask" or mutating_settings or collecting)
            check_turn(session, turn, attempt, revision if needs_inputs else None)
            if not failed:
                task = require_task(db, deps.research_task_id, user_id, deps.safety_assessment["revision"],
                                    read_only=not can_write, read_turn=turn)
                locked_plan = active_state({'task_plan': task.task_plan}).plan
                if needs_inputs and locked_plan.get('version') != active_state(state).plan.get('version'):
                    raise WorkflowError('PLAN_CHANGED', 'The current stage changed during this turn', 409)
                if (collecting and autonomous and not trigger and not attachment_reply
                        and service.staged_edit(db, session, task) != staged):
                    raise WorkflowError('EDIT_CHANGED', interface_text(audit['reply_language'],
                        '暂存内容已变化，请刷新后再修改。', 'The pending edit has changed. Refresh the session.'), 409)
                if collecting and submitted and not audit.get('choices_saved'):
                    current_state = service.snapshot(db, session, model_view=True)
                    if resolve_submission(submitted, current_state) != clarification:
                        raise WorkflowError('CLARIFICATION_CHANGED', 'Refresh the clarification before answering.', 409)
                if can_write and remember_language:
                    task.workflow_preferences = {**(task.workflow_preferences or {}), 'reply_language': audit['reply_language']}
                    db.flush()
            if needs_inputs and (session.phase in {"canceled", "cancel_requested", "archived"} or service.fingerprint(db, session) != scientific_snapshot):
                raise WorkflowError("INPUT_CHANGED", "Session inputs changed during this turn", 409)
            if time.monotonic() >= deadline:
                raise TimeoutError("Turn deadline expired before persistence")
            if not failed and getattr(deps, "budget_exceeded", False) and request.intent not in {"ask", "plan", "modify", "prepare", "retry_postprocessing"}:
                raise WorkflowError("AGENT_OUTPUT_LIMIT", "Completed output exceeded budget; no scientific change was applied", 409)
            input_reply = None
            draft = None
            preference_note = ''
            completing_edit = False
            if collecting:
                if session.pending_requirements != state['pending_requirements']:
                    raise WorkflowError('CLARIFICATION_CHANGED', 'The pending questions have changed.', 409)
                service.check_pending_edit(db, session, task, required=bool(semantic and semantic.targets_pending_edit))
                if clear_draft:
                    if not staged:
                        raise WorkflowError('EDIT_CHANGED', 'The current draft has changed.', 409)
                    service._checked_edit(db, session, task, uuid.UUID(staged['source_turn_id']))
                    task_plans.require_editable(db, session, turn)
                    if locked_plan or session.active_workflow_id or '_pending_edit' in (task.workflow_preferences or {}):
                        raise WorkflowError('EDIT_CHANGED', 'The current draft has changed.', 409)
                    task.workflow_preferences = task_plans.restore_choices(task.workflow_preferences or {}, {})
                    session.phase = 'waiting_input' if session.assets else 'awaiting_upload'
                issue_fields(session, reply, fields, (task.task_plan or {}).get('version', 0))
                if not clear_draft and (fields or hold or (
                        stated and request.intent == 'ask' and pending.get('state') == 'awaiting_approval')):
                    if hold:
                        task_plans.require_editable(db, session, turn)
                    new_questions_issued = session.pending_requirements != state['pending_requirements']
                    if (stated or controls or semantic and (semantic.reselect or
                            hold and any(item.id != 'text' for item in semantic.unresolved_parameters))
                            or decision and decision.site_request
                            or new_questions_issued and staged):
                        service.mark_staged_edit(session, task, turn, hold=hold)
                    if session.phase == 'ready_for_planning' or task_plans.edit_binding(task):
                        session.phase = 'waiting_input'
                elif request.intent in {'task_plan', 'prepare_postprocessing'} or (
                        response and response.plan_valid and response.normalized_plan):
                    finishing_hold = semantic and semantic.edit_mode == 'finish'
                    if not autonomous or ((task.workflow_preferences or {}).get('_hold_plan') and not finishing_hold):
                        task_plans.require_no_pending_edit(task)
                    completing_edit = (request.intent == 'task_plan' and not input_requests and autonomous
                                       and bool(task_plans.edit_binding(task) or holding_plan(state)))
                    if not completing_edit:
                        # Input rebinding and workflow saves acquire the same guard inside this transaction.
                        task_plans.finish_edit(task)
                db.flush()
            if not failed and request.intent not in {"ask", "auto"}:
                if deps.safety_assessment.get("answer_only"):
                    raise WorkflowError("RESEARCH_TASK_READ_ONLY", "Only safe explanatory help is available", 409)
                if input_requests:
                    for change in input_requests:
                        input_reply = service.change_inputs(db, session, turn, change)
                    revision = session.input_revision
                    scientific_snapshot = service.fingerprint(db, session)
                    context_id = session.assets.get("protein_context_id")
                    if scientific_snapshot != candidate_snapshot or context_id != deps.session_context["assets"].get("protein_context_id"):
                        raise WorkflowError("INPUT_CHANGED", "Candidate inputs changed during review", 409)
                    db.flush()
            if decision and semantic and 'postprocessing_enabled' in semantic.reset:
                decision.postprocessing_choice = None
            if decision and 'postprocessing' in controls:
                from backend.agent.clarification import choice_label
                choice = 'run' if controls['postprocessing'] else 'skip'
                audit['postprocessing_choice'] = service.record_postprocessing_choice(
                    db, session, turn, choice, choice_label(controls, audit['reply_language']))
            elif decision and decision.postprocessing_choice and not turn.audit.get("postprocessing_choice"):
                if deps.safety_assessment.get('answer_only'):
                    raise WorkflowError('RESEARCH_TASK_READ_ONLY', 'An explanation cannot change postprocessing preferences', 409)
                audit["postprocessing_choice"] = service.record_postprocessing_choice(
                    db, session, turn, decision.postprocessing_choice, decision.postprocessing_evidence
                )
            if decision and decision.preference_request and not turn.audit.get("preferences_saved"):
                from backend.agent.user_settings import save_work_preferences
                saved, skipped = save_work_preferences(db, user_id, [item.text for item in decision.preference_request])
                audit["preferences_saved"] = saved
                if saved:
                    deps.committed_effects = _merge_committed_effects(deps.committed_effects, [{"kind": "work_preferences_saved", "count": len(saved)}])
                if skipped:
                    zh = deps.interface_language == "zh"
                    preference_note = ("未保存：已达到 20 条偏好上限，请先在设置里删除不需要的偏好。" if zh
                        else "Not saved: the limit of 20 saved preferences is reached. Delete one in Settings first.")
            if mutating_settings and not clear_draft:
                if deps.safety_assessment.get('answer_only'):
                    raise WorkflowError('RESEARCH_TASK_READ_ONLY', 'An explanation cannot change draft parameters', 409)
                task=db.get(ResearchTask,deps.research_task_id)
                preferences=dict(task.workflow_preferences or {})
                if 'preparation_defaults' in controls:
                    preferences['preparation_defaults'] = controls['preparation_defaults']
                if decision.site_request is not None:
                    from backend.services.task_plans import require_editable
                    require_editable(db, session, turn)
                    preferences['site_request'] = decision.site_request.model_dump(mode='json')
                    if request.intent == 'ask' and not input_requests and any(session.assets.get(key) for key in ('protein_context_id', 'prepared_receptor_id')):
                        session.phase = 'awaiting_site'
                if stated:
                    record_generation_choices(db, session, task, preferences, decision, semantic, state, turn)
                task.workflow_preferences = preferences
                # save_plan reloads the locked research task with populate_existing.
                db.flush()
            if response and response.plan_valid and response.normalized_plan and not reply.get("error_code"):
                from backend.workflows.commands import save_plan
                saved = save_plan(db, session, turn, response.normalized_plan,
                    expected_plan_version=deps.base_plan_version or None, new=request.intent == "plan",
                    create_workflow_id=response.workflow_id)
                draft = owned_workflow(db, uuid.UUID(saved["workflow_id"]), user_id)
                if planning_attempt:
                    link_planning_workflow(db, owner_user_id=user_id, client_request_id=command_turn_id, attempt=planning_attempt, workflow_id=draft.id)
                    turn.planning_request_id = planning_request_id
                reply.update(saved, plan_hash=draft.plan_hash, plan_version=draft.plan_version,
                             plan=draft.plan_json, normalized_plan=draft.plan_json,
                             plan_changed=bool(saved.get('diff')) and not (saved.get('noop') or saved.get('reused')))
            elif planning_attempt:
                mark_planning_failed(db, owner_user_id=user_id, client_request_id=command_turn_id, attempt=planning_attempt,
                    error_code=reply.get("error_code") or "PLANNING_INCOMPLETE")
            elif request.intent not in {"ask", "plan", "modify", "auto"} and not reply.get("error_code"):
                stage = "action"
                if input_reply and request.intent in {"bind", "select_context"}:
                    result = input_reply
                else:
                    result = service.execute_action(db, session, turn, request, completing_edit=completing_edit)
                if result.get('error_code') and collecting:
                    raise WorkflowError(result['error_code'], result.get('message', 'The draft could not be saved.'), 409)
                reply = {**reply, **result}
                failed = bool(reply.get('error_code'))
            if not failed and reply.get('proposal_id'):
                session.last_error = None
                active = active_state({'task_plan': task.task_plan})
                if active.plan.get('proposal_id') == reply['proposal_id'] and active.plan['definition']['stage'] == 'generation':
                    required = active.workflow.get('missing_requirements') or []
                    reply['missing_requirements'] = list(dict.fromkeys([*(reply.get('missing_requirements') or []), *required]))
            stopped = service.continuation_stopped(db, session.id, turn.created_at, research_task_id=deps.research_task_id)
            if decision and decision.remaining_goal and not hold and not deps.safety_assessment.get('answer_only') and not stopped and not getattr(deps, "budget_exceeded", False) and (request.intent != "ask" or reply.get("missing_requirements")):
                audit["continuation"] = {"goal": decision.remaining_goal, "source_turn_id": str(turn_id), "revision": session.input_revision}
            elif trigger or stopped:
                audit.pop("continuation", None)
            audit["committed_effects"] = _merge_committed_effects(turn.audit.get("committed_effects"), deps.committed_effects)
            audit.pop('pending_review', None)
            audit["execution_revision"] = session.input_revision
            audit["tools"] = deps.tool_audit
            if deps.active_skills:
                audit["skills"] = [{"name": s.metadata.name, "version": s.metadata.version,
                                    "content_hash": s.content_hash} for s in deps.active_skills]
            audit["diagnostic"] = {**diagnostic(deps), "committed_effects": audit["committed_effects"]}
            audit['diagnostic_state'] = deps.diagnostic_state
            audit['source_read_state'] = summarize_component_ids(deps.source_read_state)
            from backend.agent.research_safety import diagnostic_notes
            reply["diagnostic_notes"] = diagnostic_notes(deps)
            warnings = [*earlier_warnings, *(reply.get("warnings") or []),
                        *audit.get("validation_warnings", []), *deps.skill_warnings]
            if deps.knowledge_warning:
                warnings.append(deps.knowledge_warning)
            warnings.extend(audit["diagnostic"]["warnings"])
            reply["warnings"] = [w for w in dict.fromkeys(warnings)
                                 if not reply.get("error_code") or w != "budget_exceeded_after_completion"]
            reply = {k: v for k, v in reply.items() if k not in {"operation", "command_evidence", "values", "assets", "remaining_goal", "quantity_patch", "postprocessing_choice", "postprocessing_evidence", "preparation_request", "generation_request", "future_selection", "site_request", "prefilter_request", "preference_request"}}
            if reply.get("error_code"):
                reply = {**failure_details(reply["error_code"]), **reply, "error_stage": reply.get('error_stage') or stage, "trace_id": deps.trace_id, "committed_effects": deps.committed_effects}
                failure = deps.stages[-1].get("failure", {}) if deps.stages else {}
                if failure.get("error_code") == reply["error_code"]:
                    reply.update(failure)
            reply["clarification_fields"] = presentation_fields(reply.get("missing_requirements", []), reply.get("clarification_fields", []))
            if deps.safety_assessment.get('task_state') == 'blocked':
                for key in ('missing_requirements', 'clarification_fields', 'module_suggestions', 'input_query'):
                    reply.pop(key, None)
            if request.intent == 'bind' and not failed:
                audit.update(attachment_mode='bound', attachment_saved=session.input_revision != before['input_revision'])
            if audit.get('attachment_mode'):
                reply.update(attachment_mode=audit['attachment_mode'], attachment_saved=audit['attachment_saved'])
                if audit['attachment_mode'] == 'preview':
                    reply.update(input_revision=revision, task_plan_version=state.get('task_plan_version', pending.get('version', 0)))
            reply.update(safety_decision=deps.safety_assessment["decision"], stream_seq=sequence + 1, tools=partial_reply["tools"])
            turn.response = dict(reply)
            turn.status = "failed" if reply.get("error_code") else "needs_input" if reply.get("missing_requirements") else "completed"
            if turn.status != "failed" and "checkpoint" in audit:
                audit["checkpoint"] = summarize_component_ids(audit["checkpoint"])
            if "model_decision" in audit:
                audit["model_decision"] = summarize_component_ids(audit["model_decision"])
            turn.audit = dict(audit)
            if (not failed and audit.get('attachment_mode') != 'preview' and pending.get('state') == 'waiting_input' and semantic
                    and not semantic.read_only and semantic.answers_pending_question and not safety.get('answer_only')):
                from backend.services.task_plans import record_answer
                record_answer(task, turn, pending)
            session.updated_at = utcnow()
            if not failed and can_write and session.phase == 'ready_for_planning':
                db.flush()
                service.reconcile_session(db, session)
            recorded_choices = mutating_settings or audit.get('choices_saved') or (decision and decision.preference_request)
            persisted = bool(attachment_reply or can_write and (
                request.intent != 'ask' or recorded_choices or reply.get('missing_requirements')))
            synthesize = False
            requested = bool(semantic and semantic.action_requested and not trigger and audit.get('attachment_mode') != 'preview')
            read_only_claim = (not failed and not trigger and not persisted and not requested and semantic
                               and semantic.read_only and request.intent == 'ask'
                               and (audit.get('semantic_route', {}).get('reason') == 'read_only_edits'
                                    or unverified_receipt(reply.get('message') or '')))
            if read_only_claim:
                task = db.get(ResearchTask, deps.research_task_id)
                commit = _record_outcome(db, session, task, before, reply, audit, 'read_only')
                reply['message'] = read_only_text(commit, audit['reply_language'])
            elif persisted or failed or requested:
                task = db.get(ResearchTask, deps.research_task_id)
                operation = 'bind' if attachment_reply and request.intent == 'ask' else request.intent
                if not failed and collecting and hold and not fields and not clear_draft:
                    operation = 'hold'
                commit = _record_outcome(db, session, task, before, reply, audit, operation, draft=draft)
                if not failed and collecting and clear_draft:
                    reply['message'] = interface_text(audit['reply_language'], '已清空草稿要求，附件已保留。',
                                                      'Draft settings cleared. Attachments are unchanged.')
                elif not failed and collecting and hold and not fields:
                    language = audit['reply_language']
                    if commit['pending_settings']:
                        body = filter_receipt(commit, language)
                        if semantic and semantic.explanation_requested and draft_explanation:
                            reviewed = commit_feedback(None, commit, draft_explanation, language)
                            body = '\n\n'.join(filter(None, (body, reviewed.get('explanation'))))
                        reply['reply_body'] = body
                        reply['message'] = '\n\n'.join(filter(None, (held_message(language), body)))
                    else:
                        reply['message'] = interface_text(language, '没有可确认的暂存修改。请核对当前方案。',
                                                          'No staged changes could be verified. Check the current plan.')
                elif (operation == 'bind' and request.intent == 'ask' and semantic and semantic.read_only
                        and not has_bound_inputs(before) and not failed):
                    # The initial attachment is already bound. The reviewed answer is the entire consultation.
                    reply.pop('commit_outcome')
                    reply['message'] = draft_explanation
                else:
                    keep_question = (commit['outcome'] == 'needs_input'
                                     or commit['outcome'] == 'noop' and not reply.get('proposal_id'))
                    companion = bool(semantic and semantic.requires_planning and audit.get('primary_planned'))
                    keep_explanation = bool(clarification or semantic and (semantic.explanation_requested or semantic.assumption))
                    synthesize = (companion and not keep_explanation and persisted and not keep_question and not failed
                                  and not direct_input and bool(draft_explanation.strip()))
                    # Only the evidence-checked message can supply a question or a companion answer.
                    reviewed = draft_explanation if (keep_question or keep_explanation) and not direct_input else ''
                    reply.update(commit_feedback(None, commit, reviewed, audit['reply_language']))
            if not failed and (rejection_note or post_question):
                synthesize = False
                reply['message'] = '\n\n'.join(filter(None, [reply.get('message'), rejection_note, post_question]))
                if 'commit_outcome' in reply:
                    reply['reply_body'] = '\n\n'.join(filter(None, [
                        reply.get('reply_body', reply.get('explanation')), rejection_note, post_question]))
            if preference_note:
                reply['message'] += '\n\n' + preference_note
                if 'commit_outcome' in reply:
                    reply['reply_body'] = '\n\n'.join(filter(None, [
                        reply.get('reply_body', reply.get('explanation')), preference_note]))
            if reply.get('message'):
                reply['message'] = final_guards(reply['message'], deps)
            if draft:
                interaction = record_workflow_interaction(db, run=draft, interaction_type=request.intent,
                    user_message=request.message, assistant_message=reply['message'], base_plan_version=deps.base_plan_version)
            # Persist the factual fallback atomically with the action. Keep the session serialized
            # until presentation finishes, and never keep a transaction open across a model call.
            explain_after_save = bool(explain_after_save and persisted and turn.status == 'completed'
                                  and (reply.get('proposal_id') or hold) and not post_question)
            if explain_after_save:
                reply['explanation_status'] = 'pending'
                reply['tools'] = [*partial_reply['tools'], {'tool': 'stage:explanation', 'status': 'running'}]
            if synthesize or explain_after_save:
                audit['pending_reply_status'] = turn.status
                turn.status = 'running'
            turn.response = dict(reply)
            turn.audit = dict(audit)
            db.commit()
            if not synthesize and not explain_after_save:
                return

            async def explain_saved():
                # Progress may only append tool states to the committed receipt.
                nonlocal sequence, stage
                stage = 'explanation'
                sequence = reply['stream_seq']
                partial_reply.update(reply)
                publish_turn(user_id, {'session_id': str(session_id), 'id': str(turn_id), 'attempt': attempt,
                    'status': 'running', 'response': dict(partial_reply)})
                current = service.owned_session(db, session_id, user_id, lock=True)
                saved_turn = db.get(AgentTurn, turn_id, populate_existing=True)
                check_turn(current, saved_turn, attempt, audit['execution_revision'])
                require_task(db, deps.research_task_id, user_id, safety['revision'])
                if current.research_task_id != deps.research_task_id:
                    raise WorkflowError('INPUT_CHANGED', 'The active research task changed', 409)
                saved = service.snapshot(db, current, model_view=True)
                if reply.get('proposal_id') and (saved.get('task_plan') or {}).get('proposal_id') != reply['proposal_id']:
                    raise WorkflowError('PLAN_CHANGED', 'The saved proposal changed', 409)
                saved['turns'] = [item for item in saved['turns'] if item['id'] != str(turn_id)]
                deps.session_context = saved
                db.rollback()
                async with public_client(proxy_url=proxy_url) as client:
                    reader = _get_service(config_value, client)
                    candidate, _ = await answer(reader, deps, request.message, saved, autonomous=False, semantic=semantic)
                    if candidate.get('error_code') or not candidate.get('message') or candidate.get('investigation_status'):
                        raise ValueError('No complete explanation')
                    await progress(tool='stage:explanation', status='completed')
                    stage = 'output_evidence'
                    await progress(tool='stage:output_evidence', status='running')
                    checked = await check_reply(reader, deps, request.message,
                                                {'message': candidate['message'], 'operation': 'ask'})
                    explanation = commit_feedback(None, commit, checked['message'], audit['reply_language']).get('explanation')
                    if not explanation:
                        raise ValueError('No verified explanation')
                    explanation = final_guards(explanation, deps)
                    return {'message': reply['message'] + '\n\n' + explanation, 'explanation': explanation,
                            'evidence_details': candidate.get('evidence_details', [])}

            stage = 'post_commit_reply'
            if not explain_after_save:
                deps.checkpoint_usage = None  # Legacy synthesis has no tool progress.
            feedback = {}
            try:
                if explain_after_save:
                    feedback = await asyncio.wait_for(explain_saved(), timeout=max(0, deadline - time.monotonic() - 1))
                else:
                    async with public_client(proxy_url=proxy_url) as client:
                        template = await asyncio.wait_for(post_commit_reply(_get_service(config_value, client), deps,
                            commit, draft_explanation, _dialogue_type(commit, deps), audit['reply_language']),
                            timeout=min(15, max(0, deadline - time.monotonic() - 1)))
                    rendered = commit_feedback(template, commit, draft_explanation, audit['reply_language'])
                    if 'explanation' not in rendered and template.strip() != '[outcome]':
                        rendered = commit_feedback(None, commit, draft_explanation, audit['reply_language'])
                    if preference_note:
                        rendered['message'] += '\n\n' + preference_note
                    rendered['message'] = final_guards(rendered['message'], deps)
                    feedback = rendered
            except Exception as exc:
                log_failure(logger, exc, stage=stage, turn_id=str(turn_id))
            finally:
                db.rollback()
                session = service.owned_session(db, session_id, user_id, lock=True)
                turn = db.get(AgentTurn, turn_id, populate_existing=True)
                if turn.attempt == attempt and turn.status == 'running':
                    if explain_after_save and feedback:
                        check_turn(session, turn, attempt, audit['execution_revision'])
                        current_task = require_task(db, deps.research_task_id, user_id, safety['revision'])
                        if (session.research_task_id != deps.research_task_id or
                                reply.get('proposal_id') and (current_task.task_plan or {}).get('proposal_id') != reply['proposal_id']):
                            feedback = {}
                    audit = dict(turn.audit)
                    turn.status = audit.pop('pending_reply_status')
                    audit['diagnostic'] = {**diagnostic(deps), 'committed_effects': audit['committed_effects']}
                    audit['usage'] = audit['diagnostic']['usage']
                    turn.audit = audit
                    result = {**turn.response, **feedback, 'stream_seq': sequence + 2}
                    if explain_after_save:
                        result.pop('explanation_status')
                        if not feedback:
                            result['explanation_status'] = 'failed'
                        result['tools'] = [{**step, 'status': 'completed' if feedback else 'failed'}
                                           if step['status'] == 'running' else step for step in result['tools']]
                        result['stream_seq'] = sequence + 1
                    turn.response = result
                    if draft:
                        interaction.assistant_message = turn.response['message'][:8000]
                    db.commit()

    async def watch_stop():
        while True:
            await asyncio.sleep(settings.agent_watch_stop_seconds)
            with SessionLocal() as db:
                current = db.execute(select(AgentTurn.status, AgentTurn.attempt).where(AgentTurn.id == turn_id)).one_or_none()
                if current is None or current.status != "running" or current.attempt != attempt:
                    raise WorkflowError("TURN_INTERRUPTED", "This turn is no longer active", 409)

    tasks = [asyncio.create_task(run()), asyncio.create_task(watch_stop())]
    try:
        try:
            done, _ = await asyncio.wait(tasks, timeout=max(0, deadline - time.monotonic()), return_when=asyncio.FIRST_COMPLETED)
            if not done:
                raise TimeoutError("Turn deadline expired")
            for task in done:
                task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as exc:
        if not (isinstance(exc, WorkflowError) and exc.code == "TURN_INTERRUPTED"):
            log_failure(logger, exc, session_id=str(session_id), turn_id=str(turn_id), attempt=attempt, stage=stage)
        with SessionLocal() as db:
            session = service.owned_session(db, session_id, user_id, lock=True)
            turn = db.get(AgentTurn, turn_id)
            if turn.attempt == attempt and turn.status == "running" and turn.audit.get('pending_reply_status'):
                service.interrupt_turn(db, session, turn)
                db.commit()
            elif turn.attempt == attempt and turn.status == "running":
                service.release_card_review(db, turn)
                details = exception_details(exc)
                code = details["error_code"]
                turn.response = _failed_turn_response(turn, deps, details, stage=stage,
                    turn_id=turn_id, attempt=attempt, sequence=sequence, partial_reply=partial_reply)
                committed_effects = turn.response["committed_effects"]
                for step in partial_reply["tools"]:
                    if step["status"] == "running":
                        step.update(status="failed", **details)
                turn.response = {**turn.response, "tools": partial_reply["tools"]}
                if deps:
                    deps.committed_effects = committed_effects
                    turn.audit = {**turn.audit, "tools": list(deps.tool_audit),
                                  **({'semantic_route': deps.semantic_route} if getattr(deps, 'semantic_route', None)
                                     and 'semantic_route' not in turn.audit else {}),
                                  'model_decision': deps.model_decision or turn.audit.get('model_decision'),
                                  'decision_validation_errors': deps.decision_validation_errors,
                                  "committed_effects": committed_effects,
                                  "diagnostic": diagnostic(deps), "diagnostic_state": deps.diagnostic_state, "source_read_state": summarize_component_ids(deps.source_read_state)}
                    if deps.decision_validation_errors:
                        turn.response = {**turn.response, 'validation_errors': deps.decision_validation_errors}
                turn.status = "failed"
                if turn.audit.get('pending_review') and stage == 'output_evidence':
                    turn.response = {**turn.response, 'review_pending': True, 'retryable': True,
                        'recovery_action': 'retry_once_then_switch_model',
                        'message': ('候选方案已保留，最终检查未完成。请重试检查；当前尚未提交可审批方案。'
                            if deps.interface_language == 'zh'
                            else 'The candidate draft is preserved, but the final check is incomplete. Retry the check; no approvable plan has been submitted.')}
                if (deps and not deps.committed_effects and stage in {'model', 'decision'}
                        and can_pause_reading(deps, turn.audit.get('trigger'), code)):
                    from backend.agent.diagnostics import paused_reply
                    turn.response = {**paused_reply(deps, code), 'tools': partial_reply["tools"], 'stream_seq': sequence + 1}
                    turn.status = 'completed'
                if turn.status == 'failed':
                    audit, reply = dict(turn.audit), dict(turn.response)
                    task = db.get(ResearchTask, session.research_task_id) if session.research_task_id else None
                    commit = _record_outcome(db, session, task, {}, reply, audit, audit.get('resolved_intent'))
                    if not reply.get('message'):
                        language = audit.get('reply_language') or (turn.request or {}).get('interface_language')
                        reply['message'] = compose_commit_reply('', commit, '', language)
                    if deps:
                        reply['message'] = final_guards(reply['message'], deps)
                    turn.response, turn.audit = reply, audit
                if turn.audit.get('attachment_mode'):
                    turn.response = {**turn.response, 'attachment_mode': turn.audit['attachment_mode'],
                                     'attachment_saved': turn.audit['attachment_saved']}
                if planning_attempt:
                    mark_planning_failed(db, owner_user_id=user_id, client_request_id=command_turn_id, attempt=planning_attempt, error_code=code)
                db.commit()
    with SessionLocal() as db:
        turn = db.get(AgentTurn, turn_id)
        if turn and turn.attempt == attempt:
            publish_turn(user_id, {**service.turn_out(turn), "session_id": str(session_id),
                                   "input_revision": turn.audit.get("execution_revision")})


def check_turn(session, turn, attempt, revision):
    if turn.attempt != attempt or turn.status != "running" or turn.lease_until.replace(tzinfo=timezone.utc) <= utcnow():
        raise WorkflowError("TURN_INTERRUPTED", "This turn is no longer active", 409)
    if revision is not None and session.input_revision != revision:
        raise WorkflowError("INPUT_CHANGED", "Session inputs changed during this turn", 409)
