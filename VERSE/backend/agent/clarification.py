"""Map explicit requirement IDs to the platform's input cards."""
from typing import get_args

from backend.agent.session_schemas import CLARIFICATION_ALIASES, StructureField


def field_key(name):
    name = CLARIFICATION_ALIASES.get(name, name)
    return 'num_molecules' if name == 'target_num_molecules' else name


def question_key(field):
    # Free text has no shared identity. Only an exact question can answer it.
    return field['requirement'] if field['id'] == 'text' else field_key(field['id'])


def issued_purpose(turn):
    """Identify a safety question by its issuing review, never by its display label."""
    if not turn or turn.response.get('safety_decision') != 'clarify':
        return None
    audit = turn.audit or {}
    if audit.get('purpose_requirement'):
        return audit['purpose_requirement']
    # Older safety replies merged the purpose with any outstanding controls.
    fields = turn.response.get('clarification_fields') or []
    text = [field['requirement'] for field in fields if field['id'] == 'text']
    if (audit.get('safety') or {}).get('decision') == 'clarify' and len(text) == 1:
        return text[0]


def presentation_fields(requirements, fields=()):
    structure_fields = set(get_args(StructureField))
    explicit = {field['requirement']: CLARIFICATION_ALIASES[field['id']] for field in fields
                if field['requirement'] in requirements and field['id'] in CLARIFICATION_ALIASES}
    scopes = {f['requirement']: f['edit_key'] for f in fields if f.get('edit_key') and f['id'] == 'text'}
    result = []
    seen = set()
    for requirement in dict.fromkeys(requirements):
        field_id = CLARIFICATION_ALIASES.get(requirement, explicit.get(requirement, 'text'))
        kind = ('confirmation' if field_id in {'postprocessing', 'preparation_defaults'}
                else 'structure' if field_id in structure_fields else 'engine' if field_id == 'engine'
                else 'delete' if field_id == 'delete_edit_spec_id'
                else 'count' if field_id in {'num_molecules', 'target_num_molecules'} else 'text')
        field = {'requirement': requirement, 'id': field_id, 'type': kind}
        if field_id == 'text' and requirement in scopes:
            field['edit_key'] = scopes[requirement]
        key = field.get('edit_key') or question_key(field)
        if key not in seen:
            result.append(field)
            seen.add(key)
    return result


def remaining_fields(state, reply, answered=(), *, engine=None, paradigm=None, changing_method=False):
    """Carry unaddressed fields forward, retaining the server-issued control and label."""
    from backend.agent.plan_state import DE_NOVO, OPTIMIZATION_REQUIREMENTS
    previous = state.get('pending_requirements') or []
    issued = state.get('pending_clarification_fields') or []
    incoming = reply.get('missing_requirements') or []
    fields = presentation_fields([*previous, *incoming], [*(reply.get('clarification_fields') or []), *issued])
    resolved = {field_key(name) for name in answered}
    if paradigm == 'de_novo' or engine in DE_NOVO:
        resolved.update(OPTIMIZATION_REQUIREMENTS)
    elif engine and engine != 'delete':
        resolved.add('delete_edit_spec_id')
    assets = state.get('assets') or {}
    if changing_method and assets.get('protein_context_id'):
        options = engine_options(state, route=paradigm)
        if any(option['enabled'] for option in options.values()):
            context = state.get('context_spec') or {}
            if (context.get('generation_reference') or context.get('reference_ligand_path')
                    or engine == 'epso' and (assets.get('optimization_seed') or assets.get('ligand_dataset_id'))):
                resolved.update({'ligand_dataset_id', 'generation_reference'})
            resolved.update({'protein_dataset_id', 'protein_file_id', 'prepared_spec', 'prepared_receptor_id',
                             'preparation_defaults', 'valid_structure_selection'})
            if (context.get('site') and not (state.get('workflow_preferences') or {}).get('site_request')
                    and not any(f['id'] == 'site' and f['requirement'] in incoming for f in fields)):
                resolved.add('site')
    if changing_method and issued and (engine or paradigm == 'de_novo'):
        from backend.agent.facts import parameter_facts
        from backend.agent.session_schemas import GenerationKey
        supported = parameter_facts(engine) if engine else {}
        for field in issued:
            key = field.get('edit_key', '').partition('.')[0]
            if (key == 'objectives' and engine != 'epso'
                    or key in get_args(GenerationKey) and engine and key not in supported):
                resolved.add(field['edit_key'])
    return [field for field in fields if question_key(field) not in resolved
            and field['requirement'] not in resolved and field.get('edit_key') not in resolved]


def issue_fields(session, reply, fields, version):
    session.pending_requirements = [field['requirement'] for field in fields]
    reply.update(missing_requirements=list(session.pending_requirements), clarification_fields=fields,
                 input_revision=session.input_revision, task_plan_version=version)


def planning_state(state):
    """Use unfinished choices for the next edit without modifying the signed snapshot."""
    from backend.agent.plan_state import active_state, holding_plan, workflow_parameters
    active = active_state(state)
    if not ((state.get('pending_requirements') or holding_plan(state) or state.get('has_pending_edit')
             or state.get('pending_edit') or state.get('staged_edit')) and active.preferences_current
            and active.plan.get('state') == 'awaiting_approval' and active.workflow):
        return state
    prefs = state['workflow_preferences']
    generation = prefs.get('generation') or {}
    workflow = None
    if generation.get('engine'):
        workflow = workflow_parameters(active.workflow, generation, prefs.get('research_requirements') or {})
        workflow['protein_context_id'] = active.workflow.get('protein_context_id')
        if prefs.get('seed_source'):
            workflow['seed_source'] = prefs['seed_source']
    definition = {**active.plan['definition'], 'workflow': workflow}
    projected = {**state, 'task_plan': {**active.plan, 'definition': definition}}
    # The service exposes a validated staged_edit, omitting the private binding in snapshots.
    binding = state.get('staged_edit') or prefs.get('_pending_edit') or state.get('pending_edit') or {}
    if (isinstance(binding, dict) and binding.get('proposal_id') and binding['proposal_id'] == active.plan.get('proposal_id')
            and active.plan['definition'].get('stage') == 'generation'
            and binding.get('version') == active.plan.get('version') == prefs.get('generation_source_version')
            and binding.get('input_revision') is not None and binding['input_revision'] == state.get('input_revision')
            and active.workflow.get('protein_context_id')
            and active.workflow['protein_context_id'] == (state.get('assets') or {}).get('protein_context_id')):
        projected.setdefault('_edit_origin', active.workflow)
    return projected


def new_questions(state, semantic):
    """Return new semantic questions and settled controls to ignore in planner echoes."""
    from backend.agent.plan_state import active_state, method_generation, paradigm

    if not semantic or semantic.read_only:
        return [], set()
    pending = state.get('pending_requirements') or []
    if semantic.explicit_input_replacement:
        return semantic.unresolved_parameters, set()
    state = planning_state(state)
    active = active_state(state)
    if (not pending and active.workflow and active.plan.get('definition', {}).get('stage') != 'preparation'
            and not active.requirements.get('postprocessing_deferred')):
        return semantic.unresolved_parameters, set()
    engine = active.generation.get('engine')
    route = semantic.changes.research_paradigm
    cleared = {field_key(key) for key in (*semantic.removed, *semantic.reset)}
    settled = set()
    if 'postprocessing_enabled' in active.requirements or active.requirements.get('postprocessing_deferred'):
        settled.add('postprocessing')
    count = active.requirements.get('num_molecules')
    if count is not None and semantic.count_operation != 'ambiguous':
        from backend.agent.facts import count_limit
        target = semantic.changes.engine or engine
        if route and paradigm(target) != route:
            target = sole_engine(state, route)
        if 1 <= count <= count_limit(target, method_generation(state, active, target)):
            settled.add('num_molecules')
    if (engine and (not route or route == paradigm(engine)) and semantic.changes.engine in (None, engine)
            and not cleared.intersection({'engine', 'research_paradigm'})):
        option = engine_options(state, active=active).get(engine)
        if option and option['enabled']:
            settled.add('engine')
    issued = presentation_fields(pending, state.get('pending_clarification_fields') or [])
    open_keys = {question_key(field) for field in issued}
    settled.difference_update(cleared, semantic.reselect, open_keys,
                              (q.id for q in semantic.unresolved_parameters if q._edit_key))
    existing = open_keys | settled
    questions = [item for item in semantic.unresolved_parameters
                 if item.question not in pending and item.requirement not in existing]
    return questions, settled


def validate_clarification_state(output, state, *, answer_only=False):
    if answer_only and output.missing_requirements:
        raise ValueError('This is an informational request. Answer in message without missing_requirements or input cards.')
    assets = {**state.get('assets', {}), **getattr(output, 'assets', {})}
    prepared = bool(assets.get('protein_context_id') or assets.get('prepared_receptor_id'))
    for field in presentation_fields(output.missing_requirements, [f.model_dump() for f in output.clarification_fields]):
        if field['id'] in {'site', 'generation_reference'} and not prepared:
            raise ValueError('Site and reference controls require a prepared structure. Ask for the current missing protein/preparation input and preserve future site requirements in site_request.')
        if field['id'] in {'protein_file_id', 'prepared_spec', 'preparation_defaults'} and not (assets.get('protein_dataset_id') or prepared):
            raise ValueError('Protein file and preparation controls require a bound protein source. Ask for protein_dataset_id or valid_structure_selection first.')
        if field['id'] == 'delete_edit_spec_id' and not assets.get('protein_context_id'):
            raise ValueError('The DELETE editor requires a prepared Protein Context. Ask for the missing structure/site input first.')


_ENGINE_REASONS = {
    'unavailable': 'This method is unavailable for the current inputs.',
    'limited': 'This method has limitations for the current inputs.',
    'reference_required': 'A reference ligand is required.',
    'independent_seed': 'Uses the separately supplied seed ligand.',
    'unknown': 'Input compatibility has not been confirmed.',
}


def engine_options(state, *, active=None, route=None, all_routes=False):
    """Project the current edit onto each method, without inheriting another method's settings."""
    from backend.agent.catalog import CATALOG
    from backend.agent.count_edit import count_field
    from backend.agent.facts import count_limit
    from backend.agent.plan_state import active_state, paradigm, method_generation

    state = planning_state(state)
    active = active or active_state(state)
    if not all_routes:
        route = route or active.requirements.get('research_paradigm') or paradigm(active.generation.get('engine'))
    assets = state.get('assets') or {}
    seed = assets.get('optimization_seed') or assets.get('ligand_dataset_id') or active.workflow.get('seed_source')
    origin = state.get('_edit_origin') or {}
    if not seed and origin.get('generator') == 'epso':
        seed = origin.get('seed_source')
    if active.preferences_current and not active.workflow:
        seed = seed or state['workflow_preferences'].get('seed_source')
    context = state.get('context_spec') or {}
    unavailable = (context.get('status', 'ready') != 'ready'
                   or context.get('id') and assets.get('protein_context_id') and context['id'] != assets['protein_context_id']
                   or assets.get('protein_context_id') and state.get('last_error') == 'RESOURCE_NOT_FOUND' and not context)
    models = (context.get('compatibility') or {}).get('models') or {}
    support = (context.get('capabilities') or {}).get('engine_support') or {}
    options = {}
    for spec in CATALOG.get_enabled_generators():
        name = spec.name
        if route and paradigm(name) != route:
            continue
        entry = models.get(name) or support.get(name) or {}
        status = entry.get('status')
        runtime_status = (support.get(name) or {}).get('status')
        if status in {'full', 'limited'} and name in support and runtime_status != 'full':
            status = runtime_status
        if unavailable or status == 'failed':
            status = 'incompatible'
        elif status not in {'full', 'limited', 'incompatible'}:
            status = 'unknown'
        # Before validation a method can be requested explicitly, never inferred as compatible.
        enabled = status in {'full', 'limited'} or (
            status == 'unknown' and not models and not support and context.get('version') != 4)
        # Diagnostic text belongs to the validation record, never to a public option.
        reason_code = {'incompatible': 'unavailable', 'limited': 'limited', 'unknown': 'unknown'}.get(status)
        failed = unavailable or 'failed' in (entry.get('status'), runtime_status)
        if (not failed and 'reference_ligand' in spec.required_context
                and ('generation_reference' in context or context.get('version') == 4)
                and not context.get('generation_reference') and not context.get('reference_ligand_path')):
            status, enabled, reason_code = 'incompatible', False, 'reference_required'
        if name == 'epso' and seed and not failed and status not in {'full', 'limited'}:
            status, enabled, reason_code = 'limited', True, 'independent_seed'
        generation = method_generation(state, active, name)
        bounds = spec.allowed_params[count_field(name)]
        options[name] = {'status': status, 'enabled': enabled, 'min': bounds['min'],
                         'max': min(bounds['max'], count_limit(name, generation))}
        if reason_code:
            options[name].update(reason_code=reason_code, reason=_ENGINE_REASONS[reason_code])
    return options


def verified_option(option):
    return (option['enabled'] and option['status'] in {'full', 'limited'}
            and option.get('reason_code') != 'independent_seed')


def available_engines(state, route=None, *, verified=False, all_routes=False):
    return [name for name, option in engine_options(state, route=route, all_routes=all_routes).items()
            if option['enabled'] and (not verified or verified_option(option))]


def method_summary(state, active):
    """Separate selectable preferences from validated input support and outstanding controls."""
    options = engine_options(state, active=active, all_routes=True)
    assets = state.get('assets') or {}
    context = state.get('context_spec') or {}
    reference = context.get('generation_reference') or context.get('reference_ligand_path')
    seed = assets.get('optimization_seed') or assets.get('ligand_dataset_id') or active.workflow.get('seed_source')
    missing = {}
    for name, option in options.items():
        needs = []
        if not assets.get('protein_context_id'):
            needs.append('site' if assets.get('prepared_receptor_id') else
                         'prepared_spec' if assets.get('protein_dataset_id') else 'protein_dataset_id')
        if not reference and (name == 'delete' or name == 'epso' and not seed):
            needs.append('generation_reference' if name == 'delete' else 'generation_reference_or_seed')
        if not verified_option(option) and option.get('reason_code') != 'reference_required':
            needs.append('compatible_context' if option['status'] == 'incompatible' else 'input_validation')
        if name == 'delete' and not (state.get('delete_edit') or state.get('submitted_edit')
                                     or active.generation.get('edit')):
            needs.append('delete_edit_spec_id')
        if needs:
            missing[name] = needs
    return {'available': [name for name, option in options.items() if option['enabled']],
            'verified': [name for name in options if name not in missing], 'method_needs': missing}


def sole_engine(state, route):
    if not route:
        return None
    available = available_engines(state, route, verified=True)
    return available[0] if len(available) == 1 else None


def count_bounds(options, engine):
    if engine in options and options[engine]['enabled']:
        return options[engine]['min'], options[engine]['max']
    candidates = [option for option in options.values() if option['enabled']]
    if not candidates:
        return None
    return min(item['min'] for item in candidates), max(item['max'] for item in candidates)


def resolve_submission(submission, state, *, allow_switch=False):
    """Use only server-issued field types. Unknown requirements can only collect text."""
    from uuid import UUID
    from backend.agent.catalog import CATALOG
    from backend.agent.plan_state import active_state
    from backend.agent.count_edit import count_field
    from backend.agent.safety import normalize_and_check_prompt
    from backend.services.workflows import WorkflowError

    if submission.input_revision != state['input_revision']:
        raise WorkflowError('INPUT_CHANGED', 'The inputs have changed. Refresh the session.', 409)
    version = state.get('task_plan_version', (state.get('task_plan') or {}).get('version', 0))
    if submission.task_plan_version != version:
        raise WorkflowError('PLAN_CHANGED', 'The draft has changed. Refresh the session.', 409)
    requirements = state.get('pending_requirements') or []
    source = state.get('pending_clarification_turn_id')
    issued = state.get('pending_clarification_fields') or []
    if 'pending_clarification_turn_id' not in state:
        prefs = state.get('workflow_preferences') or {}
        binding = state.get('pending_edit') or prefs.get('_pending_edit') or prefs.get('_hold_plan')
        edit_source = binding.get('source_turn_id') if isinstance(binding, dict) else None
        for turn in reversed(state.get('turns') or []):
            if edit_source and turn['id'] != edit_source:
                continue
            response = turn['response']
            if (turn['status'] == 'needs_input' and turn.get('research_task_id') == state.get('research_task_id')
                    and response.get('input_revision', state['input_revision']) == state['input_revision']
                    and response.get('task_plan_version', version) == version
                    and set(requirements).issubset(response.get('missing_requirements', []))):
                source = turn['id']
                issued = issued or response.get('clarification_fields', [])
                break
    if not requirements or source != str(submission.source_turn_id):
        raise WorkflowError('CLARIFICATION_CHANGED', 'This clarification has expired. Refresh the session.', 409)
    fields = presentation_fields(requirements, issued)
    choices, text, answered = {}, {}, set()
    for key, value in submission.answers.items():
        matches = [f for f in fields if f['requirement'] == key]
        if not matches:
            matches = [f for f in fields if f['id'] != 'text' and question_key(f) == field_key(key)]
        if len(matches) != 1 or matches[0]['requirement'] in answered:
            raise WorkflowError('INVALID_INPUT', 'Choose an unambiguous pending field.', 422)
        field = matches[0]
        requirement, name = field['requirement'], field['id']
        answered.add(requirement)
        if field['type'] == 'text':
            if not isinstance(value, str) or not value.strip() or len(value) > 1000:
                raise WorkflowError('INVALID_INPUT', 'Enter a short text answer.', 422)
            text[requirement] = normalize_and_check_prompt(value)
            continue
        if field['type'] == 'count':
            name = 'num_molecules'
            valid = type(value) is int
        elif field['type'] == 'engine':
            valid = isinstance(value, str) and CATALOG.is_generator_enabled(value)
        elif field['type'] == 'confirmation':
            valid = type(value) is bool
        elif field['type'] == 'delete':
            valid = isinstance(value, str) and bool(state.get('assets', {}).get('protein_context_id'))
            if valid:
                try:
                    value = str(UUID(value))
                except ValueError:
                    valid = False
        else:
            valid = False
        if not valid or name in choices:
            raise WorkflowError('INVALID_INPUT', f'Invalid or duplicate answer for {name}.', 422)
        choices[name] = value
    if len('\n'.join(text.values())) > 4000:
        raise WorkflowError('INVALID_INPUT', 'Text answers exceed the message limit.', 422)
    active = active_state(planning_state(state))
    if 'delete_edit_spec_id' in choices:
        if choices.setdefault('engine', 'delete') != 'delete':
            raise WorkflowError('INVALID_STRUCTURE_EDIT', 'A saved edit requires DELETE.', 422)
    engine = choices.get('engine', active.generation.get('engine'))
    if choices:
        options = engine_options(state, active=active, all_routes=allow_switch and 'engine' in choices)
        if engine and not options.get(engine, {}).get('enabled'):
            raise WorkflowError('INCOMPATIBLE_ENGINE', 'engine: Choose a compatible method for this structure.', 422)
        count = choices.get('num_molecules')
        if count is None and engine == active.generation.get('engine'):
            count = active.requirements.get('num_molecules')
        bounds = count_bounds(options, engine)
        if count is not None and (not bounds or not bounds[0] <= count <= bounds[1]):
            name = count_field(engine)
            message = f'Expected an integer from {bounds[0]} to {bounds[1]}.' if bounds else 'No available method.'
            raise WorkflowError('INVALID_INPUT', f'{name}: {message}', 422)
    return {'choices': choices, 'text': text, 'remaining': [
        field['requirement'] for field in fields if field['requirement'] not in answered]}


def choice_label(choices, language):
    from backend.agent.language import ENGINE_NAMES, interface_text
    labels = []
    for name, value in choices.items():
        if name == 'engine':
            labels.append(interface_text(language, '生成模型：', 'Method: ') + ENGINE_NAMES[value])
        elif name == 'num_molecules':
            labels.append(interface_text(language, '生成数量：', 'Count: ') + str(value))
        elif name == 'postprocessing':
            labels.append(interface_text(language, '启用 TarPass 对接', 'Enable TarPass docking') if value else
                          interface_text(language, '跳过 TarPass 对接', 'Skip TarPass docking'))
        elif name == 'preparation_defaults':
            labels.append(interface_text(language, '采用默认准备参数', 'Use preparation defaults') if value else
                          interface_text(language, '手动设置准备参数', 'Review preparation settings'))
        elif name == 'delete_edit_spec_id':
            labels.append(interface_text(language, '采用已保存的片段编辑', 'Use saved fragment edit'))
    return ('，' if language == 'zh' else ', ').join(labels)
