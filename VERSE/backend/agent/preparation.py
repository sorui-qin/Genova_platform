"""Resolve preparation choices against the session's confirmed structure."""
from pydantic import BaseModel, Field, model_validator
from backend.agent.count_edit import count_field
from backend.agent.plan_state import (DE_NOVO, OPTIMIZATION_REQUIREMENTS, active_state, engine_question, holding_plan,
    merge_parameters, method_generation, paradigm, workflow_parameters)
from typing import Literal, Annotated, get_args

from backend.structure_contracts import PreparationOptions, PreparedReceptorSpec, ComponentEdits, StructureSource, Identifier, Vector3, PositiveNumber


class CoordinateSiteRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    center: Vector3
    size: tuple[PositiveNumber, PositiveNumber, PositiveNumber] | None = None


class PreparationChoices(PreparationOptions):
    strategy: Literal['generation_auto_v1']='generation_auto_v1'
    water_policy: Literal['remove_all']='remove_all'
    scope_policy: Literal['supported_protein_v1']='supported_protein_v1'
    receptor_policy: Literal['protein_metals_v1']='protein_metals_v1'

    @model_validator(mode='before')
    @classmethod
    def retained_protonation_default(cls,value):
        if isinstance(value,dict) and value.get('protonation_policy')=='preserve' and 'ph' not in value:
            return {**value,'ph':None}
        return value


class PreparationRequest(BaseModel):
    model_config = {'extra':'forbid'}
    name: Annotated[Identifier,Field(max_length=255)] | None = None
    selected_chain_component_ids: list[str] | None = Field(default=None,
        description='Exact chain component IDs recommended from inspected target evidence and shown for user review. Do not use author chain labels as unique identities.')
    target_chain_component_id: str | None = None
    chain_selection_reason: str = Field(default='', max_length=2000,
        description='Explain target identification and why any additional protein chains need to be retained. Shown before preparation approval.')
    excluded_component_ids: list[str] = Field(default_factory=list)
    retained_component_ids: list[str] = Field(default_factory=list)
    altloc_choices: dict[str,str] = Field(default_factory=dict)
    options: PreparationChoices = Field(default_factory=PreparationChoices,
        description='Unspecified settings preserve confirmed preparation choices; initial requests use runtime defaults.')

    @model_validator(mode='after')
    def target_and_environment(self):
        selected = self.selected_chain_component_ids
        if selected and self.target_chain_component_id and self.target_chain_component_id not in selected:
            raise ValueError('The target chain must be among the selected chains.')
        if selected and len(set(selected)) > 1 and (not self.target_chain_component_id or not self.chain_selection_reason.strip()):
            raise ValueError('Recommend one target chain by default. Retaining additional chains requires an explicit target chain and an explanation for user review.')
        return self


def confirmed_preparation(state,dataset_id,file_id,sha256):
    fields=state.get('confirmed_fields') or {}
    current=(active_state(state).plan.get('definition') or {}).get('preparation') or {}
    candidates=[current.get('prepared_spec'),fields.get('prepared_spec',{}).get('value'),
        ((state.get('scientific_state') or {}).get('values') or {}).get('prepared_spec')]
    return next((spec for spec in candidates if spec and str(spec['source']['dataset_id'])==str(dataset_id)
        and str(spec['source']['file_id'])==str(file_id) and spec['source']['sha256']==sha256),{})


def _chain_scope_component_ids(manifest, selected):
    chains=[component for component in manifest.components if component.selection_kind=='chain_records' and component.atoms]
    scope=set(selected)
    for chain in chains:
        if chain.component_id not in selected:
            continue
        atom=chain.atoms[0]
        scope.update(next((group.component_ids for group in manifest.selection_groups if chain.component_id in group.component_ids),[]))
        unique_chain=sum(component.atoms[0].author_chain_id==atom.author_chain_id for component in chains)==1
        # TER-separated heterogens share author labels only when the polymer identity is unambiguous.
        scope.update(component.component_id for component in manifest.components
            if component.atoms[0].chain_instance_id==atom.chain_instance_id
            or unique_chain and atom.author_chain_id and component.atoms[0].author_chain_id==atom.author_chain_id)
    return scope


def resolve_preparation(deps, request):
    from uuid import UUID
    from backend.services.jobs import get_owned_dataset
    from backend.services.protein_contexts import _protein_file_or_400
    from backend.services.prepared_receptors import get_component_manifest, _validate_edits
    state=deps.session_context or {}
    identity=(state.get('assets') or {}).get('protein_dataset_id')
    if not identity:
        raise ValueError('Confirm an original protein file in the input card before preparation.')
    dataset=get_owned_dataset(deps.db,UUID(identity),deps.user_id)
    fields=state.get('confirmed_fields') or {}
    file=_protein_file_or_400(deps.db,dataset.id,fields.get('protein_file_id',{}).get('value'))
    current=(active_state(state).plan.get('definition') or {}).get('preparation') or {}
    previous=confirmed_preparation(state,dataset.id,file.id,file.sha256)
    if not previous and request.selected_chain_component_ids is None:
        raise ValueError('Inspect the target chain evidence and select one or more actual chain component IDs.')
    source=StructureSource(dataset_id=dataset.id,file_id=file.id,sha256=file.sha256,
        model_id=previous.get('source',{}).get('model_id','1'))
    manifest=get_component_manifest(source,deps.db,deps.user_id)
    edits=dict(previous.get('edits',{}))
    for key in ('excluded_component_ids','retained_component_ids','altloc_choices'):
        if key in request.model_fields_set:
            edits[key]=getattr(request,key)
    excluded=set(edits.get('excluded_component_ids',[]))
    if request.selected_chain_component_ids is not None:
        selected=set(request.selected_chain_component_ids)
        known={component.component_id for component in manifest.components
            if component.selection_kind=='chain_records' and component.atoms}
        if not selected or not selected <= known:
            raise ValueError('Choose one or more actual chain component IDs from inspect_session_protein.')
        component_ids={component.component_id for component in manifest.components}
        previous_edits=previous.get('edits',{})
        if 'excluded_component_ids' not in request.model_fields_set and (
                known & set(previous_edits.get('excluded_component_ids',[]))
                or known & set(previous_edits.get('retained_component_ids',[]))):
            previous_selected=known-set(previous_edits.get('excluded_component_ids',[]))
            excluded.difference_update(component_ids-_chain_scope_component_ids(manifest,previous_selected))
        outside=component_ids-_chain_scope_component_ids(manifest,selected)
        excluded.difference_update(known)
        excluded.update(outside)
        retained=set(edits.get('retained_component_ids',[]))
        retained.difference_update(known|outside)
        retained.update(selected)
        edits['retained_component_ids']=sorted(retained)
    edits['excluded_component_ids']=sorted(excluded)
    options = merge_parameters(previous.get('preparation'), request.options.model_dump(exclude_unset=True))
    spec=PreparedReceptorSpec(version=2,source=source,edits=ComponentEdits(**edits),
        preparation=PreparationChoices.model_validate(options))
    _validate_edits(spec,manifest)
    saved_name=current.get('name') if current.get('prepared_spec') is previous else fields.get('name',{}).get('value')
    result = {'name':request.name or saved_name or f'{dataset.name} prepared'[:255],'prepared_spec':spec.model_dump(mode='json')}
    if request.selected_chain_component_ids:
        result['target_chain_component_id'] = request.target_chain_component_id or request.selected_chain_component_ids[0]
        result['chain_selection_reason'] = request.chain_selection_reason
    else:
        result.update({key: current[key] for key in ('target_chain_component_id', 'chain_selection_reason') if key in current})
    return result


def _metric_changes(previous, edits, removed):
    """Replace only the specified bounds, retaining order and other metrics."""
    if edits == []:
        return []
    from backend.agent.catalog import normalize_metric
    result = [{**rule, 'metric': normalize_metric(rule['metric'])} for rule in previous
              if normalize_metric(rule['metric']) not in removed]

    def side(rule):
        return rule['metric'], {'gte': 'gt', 'lte': 'lt'}.get(rule['op'], rule['op'])

    for edit in edits or []:
        for index, item in enumerate(result):
            if side(item) == side(edit):
                result[index] = edit
                break
        else:
            result.append(edit)
    return result


def objective_changes(generation, semantic):
    """Apply sparse edits to their own metric, using the runtime contract for validation."""
    from genova_runtime.epso_objectives import DEFAULT_OBJECTIVES, validate_objectives
    edits = semantic.changes.objectives
    removed = {key.split('.', 1)[1] for key in semantic.removed if key.startswith('objectives.')}
    resets = {key.split('.', 1)[1] for key in semantic.reset if key.startswith('objectives.')}
    if edits is None and not removed and not resets and 'objectives' not in semantic.removed + semantic.reset:
        return None
    if (generation.get('engine') != 'epso' or semantic.changes.engine not in (None, 'epso')
            or 'objectives' in semantic.removed or edits == []):
        raise ValueError('Choose a compatible method and at least one objective.')
    if 'objectives' in semantic.reset:
        if edits or removed or resets:
            raise ValueError('Conflicting objective reset.')
        return [dict(item) for item in DEFAULT_OBJECTIVES]
    previous = generation.get('objectives', DEFAULT_OBJECTIVES)
    defaults = {item['metric']: item for item in DEFAULT_OBJECTIVES}
    if not removed <= {item['metric'] for item in previous} or not resets <= defaults.keys() or resets & removed:
        raise ValueError('Unknown objective or missing default.')
    result = {item['metric']: item for item in previous if item['metric'] not in removed}
    for metric in defaults:
        if metric in resets:
            result[metric] = dict(defaults[metric])
    seen = set(resets)
    for edit in edits or []:
        metric = edit['metric']
        if metric in seen or metric in removed or len(edit) == 1:
            raise ValueError('Specify one change per objective.')
        seen.add(metric)
        old = result.get(metric, {})
        if 'mode' in edit and edit['mode'] != old.get('mode'):
            from genova_runtime.epso_objectives import MODE_FIELDS
            retained = MODE_FIELDS.get(edit['mode'], set()) | {'weight'}
            if edit['mode'] not in {'minimize', 'maximize', 'seed_relative'}:
                retained.add('softness')
            old = {key: old[key] for key in retained if key in old}
        result[metric] = {**old, **edit}
    objectives = list(result.values())
    validate_objectives(objectives)
    return objectives


def invalid_metric_edits(active, engine, semantic, *, base=None):
    """Validate sparse changes against retained bounds, before applying independent edits."""
    from genova_runtime.epso_objectives import validate_requested_count
    from tarpass.filters import validate_filters
    invalid = set()
    generation = base if base is not None else active.generation
    if generation.get('engine') != engine:
        generation = {'engine': engine}

    def check_objectives(intent):
        objectives = objective_changes(generation, intent)
        count = active.requirements.get('num_molecules')
        if count is None and active.generation.get('engine') == engine:
            count = active.generation.get('num_molecules')
        if (objectives and intent.count_value is None and count is not None
                and 'num_molecules' not in intent.removed + intent.reset):
            validate_requested_count(count, objectives)

    try:
        check_objectives(semantic)
    except ValueError:
        edits = semantic.changes.objectives or []
        keys = {'objectives.' + item['metric'] for item in edits}
        keys.update(k for k in semantic.removed + semantic.reset if k.startswith('objectives.'))

        def check_subset(selected):
            group = [item for item in edits if 'objectives.' + item['metric'] in selected]
            changes = semantic.changes.model_copy(update={'objectives': group or None})
            check_objectives(semantic.model_copy(update={'changes': changes,
                'removed': [k for k in semantic.removed if k in selected or not k.startswith('objectives.')],
                'reset': [k for k in semantic.reset if k in selected or not k.startswith('objectives.')]}))

        for key in keys:
            try:
                check_subset({key})
            except ValueError:
                invalid.add(key)
        try:
            check_subset(keys - invalid)
        except ValueError:
            invalid = {'objectives'}
        if engine != 'epso' or not invalid or semantic.changes.objectives == []:
            invalid = {'objectives'}
    if semantic.changes.prefilters:
        previous = active.selection_inputs(semantic.changes).get('prefilters', [])
        edits = [rule.model_dump() for rule in semantic.changes.prefilters]
        metrics = {rule['metric'] for rule in edits}
        for metric in metrics:
            group = [item for item in edits if item['metric'] == metric]
            try:
                validate_filters(group, pre=True)
                validate_filters(_metric_changes(previous, group, set()), pre=True)
            except ValueError:
                invalid.add(f'prefilters.{metric}')
    return invalid


def research_parameters(state, semantic=None, decision=None):
    """Merge confirmed generic choices independently of the engine-specific configuration."""
    from backend.agent.facts import count_limit
    from backend.agent.schemas import TarPassConfig
    from backend.agent.session_schemas import SelectionSpec
    from tarpass.filters import validate_filters
    from backend.agent.clarification import method_summary, sole_engine, presentation_fields
    active = active_state(state)
    changes = semantic.changes.model_dump(mode='json', exclude_unset=True) if semantic else {}
    removed = set(semantic.removed) if semantic else set()
    reset = set(semantic.reset) if semantic else set()
    cleared = removed | reset
    # Only legacy requests without a semantic edit take assignments from the planner.
    config = None
    patch = {}
    changes.pop('objectives', None)
    if decision and not semantic:
        config = decision.generation_request
        if not config and decision.task_plan and decision.task_plan.stage != 'postprocessing':
            workflow = decision.task_plan.workflow
            if workflow and 'generation' in workflow.model_fields_set:
                config = workflow.generation
        if config:
            patch = config.model_dump(mode='json', exclude_unset=True)
            count = patch.pop(count_field(config.engine), None)
            if count is not None:
                changes['num_molecules'] = count
        if decision.postprocessing_choice:
            changes['postprocessing_enabled'] = decision.postprocessing_choice == 'run'
        if decision.prefilter_request is not None:
            changes['prefilters'] = [rule.model_dump(mode='json') for rule in decision.prefilter_request]
        if decision.future_selection:
            changes['ranking'] = decision.future_selection.model_dump(mode='json', exclude_unset=True)
    if semantic:
        removed_metrics = {key.split('.', 1)[1] for key in removed if key.startswith('prefilters.')}
        previous = active.selection_inputs(semantic.changes).get('prefilters')
        if changes.get('prefilters') or (removed_metrics and previous is not None):
            changes['prefilters'] = _metric_changes(previous or [], changes.get('prefilters'), removed_metrics)
        ranking = changes.get('ranking') or {}
        if ranking.get('filters'):
            previous = active.requirements.get('ranking') or {}
            ranking['filters'] = _metric_changes(previous.get('filters', []), ranking['filters'], set())
    engine = changes.pop('engine', None)
    route = changes.get('research_paradigm') or paradigm(engine)
    if engine and route != paradigm(engine):
        engine = None
    if config:
        engine = config.engine
        route = paradigm(engine)
    if route:
        changes['research_paradigm'] = route
    if not engine and not {'engine', 'research_paradigm'} & cleared:
        engine = active.generation.get('engine')
    route = route or active.requirements.get('research_paradigm')
    if route and paradigm(engine) != route:
        engine = None
    if (engine and semantic and semantic.assumption and semantic.changes.engine
            and engine not in method_summary(state, active)['verified']):
        engine = None
    if not engine and route and not {'engine', 'research_paradigm'} & cleared:
        pending = presentation_fields(state.get('pending_requirements') or [], state.get('pending_clarification_fields') or [])
        explicit = semantic and (semantic.changes.engine or 'engine' in semantic.reselect
                                 or any(item.id == 'engine' for item in semantic.unresolved_parameters))
        switching = route != active.requirements.get('research_paradigm')
        if not explicit and (switching or not any(field['id'] == 'engine' for field in pending)):
            engine = sole_engine(state, route)
    if 'top_k' in changes:
        changes.setdefault('ranking', {})['top_k'] = changes.pop('top_k')
    if 'top_k' in cleared:
        changes.setdefault('ranking', {}).setdefault('top_k', None)
    if 'postprocessing_enabled' in reset:
        changes['postprocessing_deferred'] = True
    elif 'postprocessing_enabled' in removed:
        changes.setdefault('postprocessing_enabled', False)
    if 'prefilters' in removed:
        changes.setdefault('prefilters', [])
    if 'ranking' in cleared:
        changes.setdefault('ranking', {})
    requirements = merge_parameters(active.requirements, changes, removed=removed, reset=reset,
        defaults={'prefilters': TarPassConfig().model_dump(mode='json')['prefilters']} if 'prefilters' in reset else None)
    if 'num_molecules' in requirements:
        count = requirements['num_molecules']
        if type(count) is not int or count < 1:
            raise ValueError('The molecule count must be a positive integer.')
    if 'postprocessing_enabled' in requirements and type(requirements['postprocessing_enabled']) is not bool:
        raise ValueError('The postprocessing choice must be a boolean.')
    if 'postprocessing_enabled' in requirements:
        requirements.pop('postprocessing_deferred', None)
    if 'prefilters' in requirements:
        # Saved requirements can predate normalization at the model boundary.
        rules = TarPassConfig(prefilters=requirements['prefilters'])
        requirements['prefilters'] = rules.model_dump(mode='json')['prefilters']
        validate_filters(requirements['prefilters'], pre=True)
    if 'ranking' in requirements:
        ranking = SelectionSpec.model_validate(requirements['ranking'])
        validate_ranking(ranking)
        requirements['ranking'] = ranking.model_dump(mode='json', exclude_unset=True)
    generation = {}
    if engine:
        base = method_generation(state, active, engine)
        restoring = bool(base and engine != active.generation.get('engine'))
        generation = merge_parameters(base, {'engine': engine})
        if config and config.engine == engine and not (restoring and semantic and not semantic.generation):
            generation = merge_parameters(generation, patch)
        if semantic:
            from backend.agent.plan_state import generation_settings
            from backend.agent.session_schemas import GenerationKey
            for key in cleared.intersection(get_args(GenerationKey)):
                if engine == 'epso':
                    from genova_runtime.epso_objectives import DEFAULT_OPTIMIZER
                    if key in DEFAULT_OPTIMIZER:
                        generation.setdefault('optimizer', {})[key] = DEFAULT_OPTIMIZER[key]
                else:
                    generation.pop(key, None)
            if semantic.generation:
                generation = generation_settings(generation, semantic.generation)
            objectives = objective_changes(generation, semantic)
            if objectives is not None:
                generation['objectives'] = objectives
            if engine == 'delete' and not generation.get('edit'):
                saved = (state.get('confirmed_fields') or {}).get('delete_edit_spec_id', {}).get('value')
                request = decision.generation_request if decision else None
                if saved and request and request.engine == 'delete' and str(request.edit.edit_spec_id) == str(saved):
                    generation['edit'] = request.edit.model_dump(mode='json')
        if engine == 'delete' and state.get('submitted_edit'):
            generation['edit'] = state['submitted_edit']
        if ('num_molecules' not in changes and requirements.get('num_molecules', 0) > count_limit(engine, generation)):
            # A previously valid count can be impossible with the new method or objectives.
            requirements.pop('num_molecules')
        if 'num_molecules' in requirements:
            generation[count_field(engine)] = requirements['num_molecules']
        else:
            generation.pop(count_field(engine), None)
        if restoring:
            from backend.agent.schemas import SourceConfig
            from pydantic import TypeAdapter
            # Reapply count-dependent schema rules before storing even a held choice.
            generation = TypeAdapter(SourceConfig).validate_python(generation).model_dump(mode='json', exclude_unset=True)
    return generation, requirements


def postprocessing_conflict(requirements):
    """Only pose scores require TarPass. Property filters and top_k can stand alone."""
    from tarpass.filters import PROPERTY_METRICS
    if requirements.get('postprocessing_enabled') is not False:
        return False
    ranking = requirements.get('ranking') or {}
    metrics = {ranking.get('sort_by'), *ranking.get('summary_metrics', [])}
    metrics.update(rule['metric'] for rule in ranking.get('filters', []))
    return bool(metrics - PROPERTY_METRICS - {None, 'molecule_id'})


def invalid_selection_fields(changes, previous=None):
    """Check model-supplied metric names and bounds before they reach the plan merger."""
    from tarpass.filters import validate_filters
    invalid = set()
    previous = previous or {}
    if changes.prefilters is not None:
        try:
            edits = [r.model_dump(mode='json') for r in changes.prefilters]
            validate_filters(edits, pre=True)
            validate_filters(_metric_changes(previous.get('prefilters', []), edits, set()), pre=True)
        except ValueError:
            invalid.add('prefilters')
    if changes.ranking is not None:
        try:
            validate_ranking(changes.ranking)
            if changes.ranking.filters:
                saved = (previous.get('ranking') or {}).get('filters', [])
                edits = [rule.model_dump() for rule in changes.ranking.filters]
                merged = type(changes.ranking)(filters=_metric_changes(saved, edits, set()))
                validate_ranking(merged)
        except ValueError:
            invalid.add('ranking')
    return invalid


def validate_ranking(selection):
    from backend.agent.catalog import CATALOG
    from tarpass.filters import validate_filters
    validate_filters([rule.model_dump() for rule in selection.filters])
    metrics = list(selection.summary_metrics)
    if selection.sort_by not in (None, 'molecule_id'):
        metrics.append(selection.sort_by)
    if any(not CATALOG.validate_sort_field(metric) for metric in metrics):
        raise ValueError('Use canonical metric identifiers from get_metric_spec for future ranking and filters.')


def semantic_stage_request(deps, semantic, message, output=None):
    from backend.agent.clarification import new_questions, presentation_fields
    if semantic and semantic.unresolved_parameters:
        new, settled = new_questions(deps.session_context, semantic)
        # Repeating an issued question is not permission to fill its value from defaults.
        # Keep the original control, and let presentation_fields deduplicate it.
        outstanding = [q for q in semantic.unresolved_parameters
                       if q.id != 'text' and q not in new and q.requirement not in settled]
        semantic = semantic.model_copy(update={'unresolved_parameters': new + outstanding})
    decision = _stage_request(deps, semantic, message, output)
    if not semantic or semantic.read_only or not (semantic.unresolved_parameters or semantic.reselect):
        return decision
    from backend.agent.session_schemas import ClarificationField, SessionDecision

    if decision is None:
        if semantic.requires_planning:
            return None
        decision = SessionDecision(message='')
    # Include the actual questions in the candidate before evidence review. A
    # complete planner preview can contain defaults for these same parameters.
    questions = {item.requirement: item.question for item in semantic.unresolved_parameters}
    fields = presentation_fields([*decision.missing_requirements, *questions, *semantic.reselect],
                                 [field.model_dump() for field in decision.clarification_fields])
    decision.missing_requirements = [field['requirement'] for field in fields]
    decision.clarification_fields = [ClarificationField(requirement=f['requirement'], id=f['id']) for f in fields]
    if not decision.message:
        from backend.agent.language import interface_text
        decision.message = '\n'.join(questions.values()) or interface_text(
            (deps.safety_assessment or {}).get('language'), '请重新选择相关设置。', 'Choose the settings again.')
    return decision


def _stage_request(deps, semantic, message, output):
    """Resolve simple edits and engine choices. Leave scientific work to the primary model."""
    from backend.agent.session_schemas import SessionDecision
    from backend.agent.language import interface_text
    from backend.agent.schemas import SourceConfig
    from pydantic import TypeAdapter
    if not semantic or semantic.read_only:
        return output
    state = deps.session_context
    if output is None and (holding_plan(state, semantic) or semantic.edit_mode == 'clear'):
        # Keep the normal compatibility and count checks, but never build a card for this edit.
        output = SessionDecision(message=interface_text(deps.safety_assessment.get('language'),
            '本轮只更新暂存要求。', 'Only the draft settings will be updated.'))
    proposed = output and (output.generation_request or output.task_plan and output.task_plan.stage == 'generation')
    if not semantic.has_changes and semantic.edit_mode != 'finish' and not proposed:
        return output
    active = active_state(state)
    generation, requirements = research_parameters(state, semantic, output)
    route = requirements.get('research_paradigm')
    engine = generation.get('engine')
    from backend.agent.clarification import engine_options
    options = engine_options(state, route=route)
    available = [name for name, option in options.items() if option['enabled']]
    language = deps.safety_assessment.get('language', 'en')
    assets = state.get('assets') or {}
    if not any(assets.get(key) for key in ('protein_dataset_id', 'protein_context_id', 'prepared_receptor_id')):
        # Let the planner locate inputs and keep its protein confirmation card ahead of engine choice.
        if output and output.operation == 'ask' and not output.missing_requirements:
            output.missing_requirements = ['protein_dataset_id']
        return output
    if not assets.get('protein_context_id') and not active.workflow:
        # A missing method must not displace preparation or site confirmation.
        return output
    if engine not in available:
        requirement, question = engine_question(available, language)
        if (options.get(engine, {}).get('reason_code') == 'reference_required'
                and assets.get('protein_context_id')):
            requirement = 'generation_reference'
            question = interface_text(language, '请为当前位点选择生成参考配体。',
                                      'Select a generation reference ligand for this site.')
            if engine == 'epso':
                question = interface_text(language, '请选择生成参考配体，或为 EPSO 提供独立的起始分子。',
                                          'Choose a generation reference ligand or provide a separate EPSO seed.')
        previous_route = active.requirements.get('research_paradigm')
        switching = bool(route and previous_route and route != previous_route)
        if not switching and output and output.preparation_request and not engine:
            output.generation_request = None
            return output
        fields = list(output.clarification_fields) if output else []
        # The engine control covers a paradigm-only switch. Preserve issued and
        # requested questions, and avoid guessing among multiple unexplained fields.
        if switching and output:
            known = set(state.get('pending_requirements') or [])
            known.update(item.requirement for item in semantic.unresolved_parameters)
            extra = [f for f in fields if f.id == 'text' and f.requirement not in known]
            method_only = (requirement == 'engine' and any(f.id == 'engine' for f in fields)
                           and semantic.changes.model_fields_set == {'research_paradigm'}
                           and not (semantic.removed or semantic.reset or semantic.explicit_input_replacement)
                           and output.prefilter_request is None and not output.future_selection)
            notes = {note.strip().rstrip('?？') for note in semantic.ambiguities if note.strip()}
            echo = output.message.strip().rstrip('?？') in notes
            if len(extra) == 1 and (method_only or echo):
                fields.remove(extra[0])
            else:
                fields = [f for f in fields if f not in extra or f.requirement.strip().rstrip('?？') not in notes]
        if (output and output.message and (semantic.requires_planning or semantic.explanation_requested)
                and len(fields) == len(output.clarification_fields)):
            question = output.message + '\n\n' + question
        from backend.agent.clarification import presentation_fields
        controls = presentation_fields([requirement, *(f.requirement for f in fields)], [f.model_dump() for f in fields])
        return SessionDecision(message=question, missing_requirements=[f['requirement'] for f in controls],
            clarification_fields=[{'requirement': item['requirement'], 'id': item['id']}
                                  for item in controls],
            future_selection=output.future_selection if output else None,
            prefilter_request=output.prefilter_request if output else None)
    if ('num_molecules' in active.requirements and 'num_molecules' not in requirements
            and 'num_molecules' not in semantic.reset):
        from backend.agent.facts import count_limit
        limit = count_limit(engine, generation)
        question = interface_text(language,
            f'请确认新的生成数量，范围为 1 到 {limit}。', f'Choose a new molecule count from 1 to {limit}.')
        if output and semantic.explanation_requested:
            question = output.message + '\n\n' + question
        return SessionDecision(message=question,
            missing_requirements=[count_field(engine), *(output.missing_requirements if output else [])],
            clarification_fields=output.clarification_fields if output else [])
    if (output or semantic.requires_planning or semantic.unresolved_parameters or semantic.reselect
            or not state.get('assets', {}).get('protein_context_id')):
        return output
    if engine == 'delete' and not generation.get('edit'):
        return SessionDecision(message=interface_text(language, '请在编辑器中确认要修改的片段。',
            'Confirm the fragment change in the editor.'), missing_requirements=['delete_edit_spec_id'])
    if engine not in DE_NOVO and not (active.workflow.get('generator') == engine
                                      or state.get('_edit_origin') and method_generation(state, active, engine)):
        return None
    if active.plan and (active.plan.get('state') != 'awaiting_approval'
                        or active.plan['definition'].get('stage') != 'generation'):
        return None
    if (not active.workflow and 'num_molecules' not in requirements
            and 'engine' not in state.get('pending_requirements', []) and 'num_molecules' not in semantic.reset):
        return SessionDecision(message=interface_text(language, '希望生成多少个分子？', 'How many molecules should be generated?'),
                               missing_requirements=[count_field(engine)])
    config = TypeAdapter(SourceConfig).validate_python(generation)
    decision = SessionDecision(operation='plan', command_evidence=message, generation_request=config,
        message=interface_text(language, '请核对当前设置。', 'Review the current settings.'))
    if semantic.changes.postprocessing_enabled is not None:
        decision.postprocessing_choice = 'run' if semantic.changes.postprocessing_enabled else 'skip'
        decision.postprocessing_evidence = message
    return normalize_stage_request(deps, decision, message, semantic=semantic)


def scoped_workflow(state, generation, requirements, candidate):
    """Rebuild writable fields from the confirmed version, including after preview normalization."""
    previous = active_state(state).workflow
    data = workflow_parameters(previous, generation, requirements)
    data['protein_context_id'] = (state.get('assets') or {}).get('protein_context_id')
    for key in ('warnings', 'missing_requirements', 'evidence_refs'):
        data[key] = candidate.get(key, [])
    if generation['engine'] not in DE_NOVO and not data.get('seed_source'):
        seed = (state.get('assets') or {}).get('optimization_seed')
        if seed:
            data['seed_source'] = seed
    return data


def scope_decision(state, semantic, output):
    """Planner previews and resumed decisions cannot grant additional edit permissions."""
    if not semantic or semantic.read_only:
        return output
    from pydantic import TypeAdapter
    from backend.agent.schemas import SourceConfig, TarPassConfig
    from backend.agent.session_schemas import SelectionSpec
    from backend.agent.task_plan import PlannedWorkflow, TaskPlan

    active = active_state(state)
    generation, requirements = research_parameters(state, semantic, output)
    keys = semantic.changes.model_fields_set | set(semantic.removed + semantic.reset)
    preserved = set(semantic.preserve)
    if not semantic.explicit_input_replacement or preserved & {'inputs', 'attachments'}:
        output.assets = {}
        if active.workflow or semantic.has_changes or semantic.edit_mode or 'inputs' in preserved:
            if output.task_plan and output.task_plan.stage == 'preparation' and output.preparation_request:
                preparation = output.task_plan.preparation
                output.values = {key: preparation[key] for key in ('name', 'prepared_spec') if key in preparation}
            else:
                output.values = {}
            output.site_request = None
            if active.workflow and (state.get('assets') or {}).get('protein_context_id'):
                output.preparation_request = None
    else:
        output.assets = {k: v for k, v in output.assets.items() if k not in preserved}
        output.values = {k: v for k, v in output.values.items() if k not in preserved}
    if output.quantity_patch is not None:
        output.quantity_patch = semantic.changes.num_molecules
    choice = semantic.changes.postprocessing_enabled
    if choice is None or output.postprocessing_choice != ('run' if choice else 'skip'):
        output.postprocessing_choice, output.postprocessing_evidence = None, ''
    if output.prefilter_request is not None:
        output.prefilter_request = (TarPassConfig(prefilters=requirements['prefilters']).prefilters
            if 'prefilters' in requirements and any(key.partition('.')[0] == 'prefilters' for key in keys) else None)
    if output.future_selection is not None:
        output.future_selection = (SelectionSpec.model_validate(requirements.get('ranking', {}))
                                   if keys & {'ranking', 'top_k'} else None)
    if output.operation != 'selection':
        output.selection = None
    if output.generation_request or (output.operation in {'plan', 'modify'} and output.quantity_patch is None):
        output.generation_request = TypeAdapter(SourceConfig).validate_python(generation) if generation else None
    plan = output.task_plan
    if plan and plan.workflow:
        if plan.stage == 'postprocessing':
            generation = active.generation
        if not generation:
            raise ValueError('Choose the generation method first.')
        workflow = scoped_workflow(state, generation, requirements, plan.workflow.model_dump(mode='json'))
        plan.workflow = PlannedWorkflow.model_validate(workflow)
        if plan.stage in {'generation', 'postprocessing'} and not semantic.explicit_input_replacement:
            current = active.plan.get('definition') or {}
            base = current if current.get('stage') == plan.stage else {}
            output.task_plan = TaskPlan.model_validate({**base, 'stage': plan.stage, 'goal': plan.goal,
                'completion': base.get('completion') or plan.completion, 'workflow': plan.workflow})
    return output


def normalize_stage_request(deps, output, message, *, semantic=None):
    """Convert a requested goal to the currently actionable stage, without execution."""
    from backend.agent.task_plan import TaskPlan, PlannedWorkflow
    from backend.agent.schemas import ResultSelection
    from backend.agent.language import completion_text, stage_goal
    language = (deps.safety_assessment or {}).get('language', 'en')
    scope_decision(deps.session_context or {}, semantic, output)
    if output.prefilter_request is not None:
        from tarpass.filters import validate_filters
        validate_filters([rule.model_dump(mode='json') for rule in output.prefilter_request], pre=True)
        if output.task_plan and output.task_plan.workflow:
            output.task_plan.workflow.postprocessing.prefilters = output.prefilter_request
    state=deps.session_context or {}
    assets=state.get('assets') or {}
    if output.site_request and (assets.get('protein_context_id') or assets.get('prepared_receptor_id')) and output.preparation_request is None:
        if output.task_plan and output.task_plan.workflow and output.generation_request is None:
            output.generation_request = output.task_plan.workflow.generation
        output.future_selection = output.future_selection or output.selection
        output.selection = None
        output.operation = 'ask'
        output.quantity_patch = None
        output.task_plan = None
        output.values = {}
        output.assets = {}
        output.missing_requirements = list(dict.fromkeys([*output.missing_requirements, 'site']))
        return output
    if output.operation == 'prepare' and output.preparation_request is None and 'prepared_spec' in output.missing_requirements:
        return output
    selection=output.future_selection or output.selection
    if selection and (output.future_selection or output.preparation_request or output.generation_request):
        validate_ranking(selection)
    if output.future_selection and output.task_plan and output.task_plan.workflow:
        output.task_plan.workflow.selection=ResultSelection(**{key:value for key,value in output.future_selection.model_dump().items()
            if key in ResultSelection.model_fields})
    if output.task_plan:
        plan = output.task_plan
        if not semantic and plan.workflow and plan.stage != 'postprocessing' and not output.generation_request:
            # The full-plan schema also supplies defaults. Apply the same choices as a sparse edit.
            config, requirements = research_parameters(state, semantic, output)
            if config.get('engine') != plan.workflow.generator:
                raise ValueError('Use the requested method and provide its generation settings.')
            previous = active_state(state).workflow
            resolved = workflow_parameters(previous, config, requirements)
            data = plan.workflow.model_dump(mode='json')
            data['generation'] = config
            if config['engine'] in DE_NOVO:
                data.pop('seed_source', None)
                data['missing_requirements'] = [key for key in data['missing_requirements']
                                                if key not in OPTIMIZATION_REQUIREMENTS]
            data['postprocessing']['enabled'] = resolved['postprocessing']['enabled']
            if 'prefilters' in requirements:
                data['postprocessing']['prefilters'] = requirements['prefilters']
            if 'selection' in resolved:
                data['selection'] = resolved['selection']
            plan.workflow = PlannedWorkflow.model_validate(data)
        plan.goal = stage_goal(plan.stage, plan.workflow.model_dump(mode='json') if plan.workflow else None,
                               language, selection.model_dump(mode='json') if selection else None)
    if output.operation == 'ask' or (output.preparation_request is None and output.generation_request is None):
        return output
    if output.operation not in {'prepare','plan','modify','task_plan'}:
        raise ValueError('Use prepare or plan for preparation_request/generation_request; use ask without requests for explanations.')
    if output.task_plan is not None or output.preparation_request and output.values.get('prepared_spec'):
        raise ValueError('Return preparation_request/generation_request without task_plan or values.prepared_spec. The backend constructs the current stage from these requests.')
    active = active_state(state)
    current = active.plan.get('definition') or {}
    saved_values=(state.get('scientific_state') or {}).get('values') or {}
    extras={key:output.values.get(key,current.get(key,saved_values.get(key,default)))
        for key,default in (('key_interactions',[]),('reference_dataset_id',None))}
    config, requirements = research_parameters(state, semantic, output)
    if selection and not output.future_selection:
        requirements['ranking'] = selection.model_dump(mode='json')
    workflow = None
    if config:
        engine = config['engine']
        data = workflow_parameters(active.workflow, config, requirements)
        origin = state.get('_edit_origin') or {}
        if (engine == 'epso' and origin.get('generator') == engine and active.workflow.get('generator') != engine
                and method_generation(state, active, engine)):
            data['seed_source'] = origin.get('seed_source')
        data['protein_context_id'] = assets.get('protein_context_id')
        data['missing_requirements']=[item for item in data.get('missing_requirements',[]) if item!='ligand_dataset_id']
        workflow=PlannedWorkflow(**data)
        context = state.get('context_spec') or {}
        seed = engine == 'epso' and (assets.get('ligand_dataset_id') or assets.get('optimization_seed') or workflow.seed_source)
        reference = context.get('generation_reference') or context.get('reference_ligand_path')
        if not assets.get('protein_context_id'):
            reference = reference or saved_values.get('generation_reference') or state.get('generation_reference') or state.get('reference_ligand_path')
        if engine in {'epso','delete'} and not (seed or reference):
            # The stage stays visible but is marked: it cannot run until a second-kind file or a reference ligand is provided.
            workflow.missing_requirements=list(dict.fromkeys([*workflow.missing_requirements,'ligand_dataset_id']))
    stage = 'generation' if assets.get('protein_context_id') and output.preparation_request is None else 'preparation'
    goal = stage_goal(stage, workflow.model_dump(mode='json') if workflow else None, language,
                      selection.model_dump(mode='json') if selection else None)
    if stage == 'generation':
        if workflow is None:
            raise ValueError('A generation goal requires generation_request with the requested engine and count.')
        base = current if current.get('stage') == 'generation' else {}
        if semantic and not semantic.explicit_input_replacement and (
                semantic.changes.engine or semantic.changes.research_paradigm):
            base = {**base, 'preparation': None}
        output.task_plan = TaskPlan.model_validate({**base, **extras, 'stage': 'generation', 'goal': goal,
            'completion': base.get('completion') or completion_text('generation', language), 'workflow': workflow})
    else:
        if not assets.get('protein_dataset_id'):
            raise ValueError('Confirm the protein input first; return ask with missing_requirements=["protein_dataset_id"].')
        preparation=resolve_preparation(deps,output.preparation_request) if output.preparation_request else (
            current.get('preparation') or resolve_preparation(deps,PreparationRequest()))
        output.values={**output.values,'name':preparation.get('name','Prepared receptor'),'prepared_spec':preparation['prepared_spec']}
        output.task_plan=TaskPlan(stage='preparation',goal=goal,
            completion=completion_text('preparation', language),preparation=preparation,workflow=workflow,**extras)
        output.remaining_goal=output.remaining_goal or (message if workflow else '')
    output.operation='task_plan'
    return output


def repair_stage_decision(deps, decision, correction, message, *, semantic=None, state=None):
    from backend.agent.session_schemas import SessionDecision, dump_decision
    if semantic:
        # A review can raise an unresolved issue, never authorize another assignment.
        decision = scope_decision(state if state is not None else deps.session_context, semantic, decision)
        correction = {key: value for key, value in correction.items()
                      if key == 'unresolved_requirements' or key == 'site_request' and semantic.explicit_input_replacement}
        if not correction:
            return decision
    data = dump_decision(decision)
    for field in ('site_request', 'prefilter_request', 'generation_request'):
        if correction.get(field) is not None:
            data[field] = correction[field]
    if correction.get('unresolved_requirements'):
        from backend.agent.clarification import presentation_fields
        fields = presentation_fields(correction['unresolved_requirements'], data.get('clarification_fields', []))
        data.update(operation='ask', task_plan=None, assets={}, values={}, generation_request=None, quantity_patch=None,
            prefilter_request=None, postprocessing_choice=None, postprocessing_evidence='',
            preparation_request=None, future_selection=None, selection=None,
            missing_requirements=correction['unresolved_requirements'],
            clarification_fields=[{'requirement': field['requirement'], 'id': field['id']} for field in fields])
    elif data['operation'] == 'prepare_postprocessing':
        # This stage edits the existing run. Its complete prefilter list lives on the decision.
        data['task_plan'] = None
        return normalize_stage_request(deps, SessionDecision.model_validate(data), message)
    elif data.get('task_plan') and data['task_plan'].get('workflow'):
        workflow = data['task_plan']['workflow']
        if correction.get('prefilter_request') is not None:
            workflow['postprocessing']['prefilters'] = correction['prefilter_request']
        if correction.get('generation_request'):
            generation = correction['generation_request']
            data['task_plan']['workflow'] = merge_parameters(workflow, {
                'generator': generation['engine'], 'generation': generation,
                'template': f"{generation['engine']}_tarpass_v1"})
    result = SessionDecision.model_validate(data)
    if result.prefilter_request is not None:
        from tarpass.filters import validate_filters
        validate_filters([rule.model_dump(mode='json') for rule in result.prefilter_request], pre=True)
    if result.site_request and not correction.get('unresolved_requirements') and (not result.task_plan or result.task_plan.stage != 'preparation'):
        result = normalize_stage_request(deps, result, message, semantic=semantic)
    return result
