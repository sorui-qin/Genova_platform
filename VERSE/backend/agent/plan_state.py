"""Effective stage and parameter rules shared by chat, cards and workflow commands."""
from copy import deepcopy
from dataclasses import dataclass

from backend.agent.count_edit import count_field
from backend.agent.language import ENGINE_NAMES, interface_text
from tarpass.filters import DEFAULT_PREFILTERS

DE_NOVO = ('surfgen', 'ecloudgen')
LEAD_OPTIMIZATION = ('epso', 'delete')
OPTIMIZATION_REQUIREMENTS = {'ligand_dataset_id', 'generation_reference', 'delete_edit_spec_id'}


def paradigm(engine):
    if engine in DE_NOVO:
        return 'de_novo'
    if engine in LEAD_OPTIMIZATION:
        return 'lead_optimization'


def holding_plan(state, semantic=None):
    """A hold is independent of questions. Only a writable finish request can publish."""
    if semantic and not semantic.read_only and semantic.edit_mode:
        return semantic.edit_mode == 'hold'
    return bool((state.get('workflow_preferences') or {}).get('_hold_plan'))


def generation_settings(generation, settings):
    if generation.get('engine') == 'epso':
        return merge_parameters(generation, {'optimizer': settings})
    return {**generation, **settings}


def checked_settings(message, generation, settings):
    """Check individual assignments first, then the selected method's shared budget."""
    from math import isfinite
    from typing import get_args
    from backend.agent.session_schemas import GenerationKey
    from pydantic import TypeAdapter
    from backend.agent.count_edit import named_number
    from backend.agent.facts import parameter_facts
    from backend.agent.schemas import SourceConfig
    from backend.services.jobs import InvalidParameter, validated_generation_settings
    from genova_runtime.generation_settings import ROUND_TARGET

    engine = generation.get('engine')
    if engine not in ENGINE_NAMES:
        return {}
    specs = parameter_facts(engine)
    accepted = {}
    for key, value in settings.items():
        spec = specs.get(key)
        if (key not in get_args(GenerationKey) or type(value) not in (int, float)
                or not spec or spec.get('agent_editable') is False or 'const' in spec
                or spec['type'] not in {'integer', 'number'}
                or spec['type'] == 'integer' and type(value) is not int
                or type(value) is float and not isfinite(value)
                or 'minimum' in spec and value < spec['minimum']
                or 'maximum' in spec and value > spec['maximum']
                or 'exclusiveMinimum' in spec and value <= spec['exclusiveMinimum']
                or 'multipleOf' in spec and value % spec['multipleOf']
                or engine == 'surfgen' and key == 'seed' and generation.get('num_molecules', 0) > ROUND_TARGET
                or not named_number(message, engine, key, value)):
            continue
        accepted[key] = value
    if not accepted:
        return {}
    candidate = generation_settings(generation, accepted)
    try:
        TypeAdapter(SourceConfig).validate_python(candidate)
        if engine == 'ecloudgen':
            validated_generation_settings(engine, candidate)
    except (InvalidParameter, ValueError, OverflowError):
        # Joint limits can invalidate the pair without invalidating the seed.
        coupled = {'epso': {'num_steps', 'num_particles'}, 'ecloudgen': {'num_clouds', 'decodes_per_cloud'}}
        independent = {key: value for key, value in accepted.items() if key not in coupled.get(engine, ())}
        return checked_settings(message, generation, independent) if independent != accepted else {}
    return accepted


def merge_parameters(before, changes, *, removed=(), reset=(), defaults=None):
    """Omission inherits. Null and lists replace. Removal deletes, reset restores the schema default."""
    result = deepcopy(before or {})
    for key in removed:
        result.pop(key, None)
    for key in reset:
        if defaults and key in defaults:
            result[key] = deepcopy(defaults[key])
        else:
            result.pop(key, None)  # let the destination model supply its default
    if changes.get('engine') and changes['engine'] != result.get('engine'):
        result = {}
    generation = changes.get('generation') or {}
    previous = result.get('generation') or {}
    if generation.get('engine') and previous and generation['engine'] != previous.get('engine'):
        from backend.agent.facts import default_count
        result.pop('seed_source', None)
        result.pop('missing_requirements', None)
        result.pop('generation', None)
        old_count = previous.get(count_field(previous.get('engine')))
        if old_count is not None and previous.get('engine') in ENGINE_NAMES and old_count != default_count(previous['engine']):
            generation = {count_field(generation['engine']): old_count, **generation}
            changes = {**changes, 'generation': generation}
    for key, value in changes.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_parameters(result[key], value)
        else:
            result[key] = deepcopy(value)
    return result


@dataclass(frozen=True)
class ActiveState:
    plan: dict
    workflow: dict
    generation: dict
    requirements: dict
    preferences_current: bool

    def selection_inputs(self, changes):
        """Only a saved card supplies implicit bounds for edits to the same method."""
        engine = self.generation.get('engine')
        post = self.workflow.get('postprocessing') or {}
        if ('prefilters' not in self.requirements and 'prefilters' in post
                and self.plan.get('proposal_id') and changes.engine in (None, engine)
                and changes.research_paradigm in (None, paradigm(engine))):
            return {**self.requirements, 'prefilters': post['prefilters']}
        return self.requirements

    def matches(self, proposal):
        return (self.plan.get('state') == 'awaiting_approval'
                and self.plan.get('proposal_id') == str(proposal.id)
                and self.plan.get('version') == proposal.payload.get('task_plan_version')
                and self.plan.get('definition') == proposal.payload.get('task_plan'))


def workflow_requirements(workflow):
    generation = workflow.get('generation') or {}
    engine = generation.get('engine')
    requirements = {}
    if engine:
        requirements['research_paradigm'] = paradigm(engine)
        if count_field(engine) in generation:
            requirements['num_molecules'] = generation[count_field(engine)]
    post = workflow.get('postprocessing') or {}
    if 'enabled' in post:
        requirements['postprocessing_enabled'] = post['enabled']
    if 'prefilters' in post:
        requirements['prefilters'] = deepcopy(post['prefilters'])
    if any((workflow.get('selection') or {}).values()):
        requirements['ranking'] = deepcopy(workflow['selection'])
    return requirements


def stated_requirements(workflow, saved):
    """A materialized workflow includes defaults. Only carry those across methods if recorded."""
    from backend.agent.facts import default_count
    requirements = workflow_requirements(workflow)
    engine = (workflow.get('generation') or {}).get('engine')
    # Neither the workflow schema's default on nor the chat draft's default off
    # is evidence of a user choice. The card still displays its effective setting.
    if 'postprocessing_enabled' not in saved:
        requirements.pop('postprocessing_enabled', None)
        if saved.get('postprocessing_deferred'):
            requirements['postprocessing_deferred'] = True
    defaults = {'prefilters': DEFAULT_PREFILTERS}
    if engine in ENGINE_NAMES:
        defaults['num_molecules'] = default_count(engine)
    for key, default in defaults.items():
        if requirements.get(key) == default and saved.get(key) != default:
            requirements.pop(key)
    return requirements


def active_state(state):
    """A live stage wins over a workflow preview. A canceled stage is history only."""
    plan = state.get('task_plan') or {}
    if plan.get('state') == 'canceled':
        plan = {}
    prefs = state.get('workflow_preferences') or {}
    preferences_current = (prefs.get('generation_source') in {'optimization_draft', 'agent_turn'}
                           and prefs.get('generation_source_version', 0) >= plan.get('version', 0))
    run = (state.get('scientific_state') or {}).get('workflow') or state.get('workflow') or {}
    workflow = (plan.get('definition') or {}).get('workflow') or {}
    if preferences_current and plan.get('state') in {'completed', 'partial'}:
        workflow = {}
    if not plan and run.get('status') not in {'canceled', 'superseded'} and not (
            preferences_current and run.get('status') != 'awaiting_approval'):
        workflow = run.get('plan') or {}
    post = prefs.get('postprocessing') or {}
    saved = prefs.get('research_requirements') or {}
    legacy = stated_requirements({'generation': prefs.get('generation'), 'postprocessing': post,
                                  'selection': prefs.get('selection')}, saved)
    if post.get('choice') in {'run', 'skip'}:
        legacy['postprocessing_enabled'] = post['choice'] == 'run'
    requirements = merge_parameters(legacy, saved)
    generation = prefs.get('generation') or {}
    if prefs.get('generation_source') == 'optimization_draft' and generation.get('engine') in LEAD_OPTIMIZATION:
        requirements['research_paradigm'] = 'lead_optimization'
    if workflow:
        generation = workflow['generation']
        current = stated_requirements(workflow, requirements)
        if preferences_current and (state.get('pending_requirements') or holding_plan(state)):
            # A follow-up can confirm a setting while leaving a different question open.
            requirements = merge_parameters(current, requirements)
        else:
            # A default on the current card supersedes a stale value from an older card.
            for key in workflow_requirements(workflow).keys() - current.keys():
                requirements.pop(key, None)
            requirements = merge_parameters(requirements, current)
    elif paradigm(generation.get('engine')) != requirements.get('research_paradigm'):
        generation = {}
    return ActiveState(plan, workflow, generation, requirements, preferences_current)


def method_generation(state, active, engine):
    """Reuse only the current method or the original method of this unfinished edit."""
    if engine == active.generation.get('engine'):
        return active.generation
    origin = state.get('_edit_origin') or {}
    if origin.get('generator') != engine or not engine:
        return {}
    assets = state.get('assets') or {}
    seed = assets.get('optimization_seed')
    if not seed and assets.get('ligand_dataset_id'):
        seed = {'dataset_id': assets['ligand_dataset_id']}
    if engine == 'epso' and seed and seed != origin.get('seed_source'):
        return {}
    generation = origin['generation']
    edit = state.get('submitted_edit') or state.get('delete_edit') or {}
    if engine == 'delete' and edit and (edit.get('edit_spec_id') or edit.get('id')) != (
            generation.get('edit') or {}).get('edit_spec_id'):
        return {}
    return generation


def workflow_parameters(previous, generation, requirements):
    """Project generic choices onto the selected engine without copying an old engine's options."""
    engine = generation['engine']
    same = previous.get('generator') == engine
    # Generation was already merged. Merging it again here would restore explicitly reset keys.
    result = deepcopy(previous) if same else {}
    result.update(generator=engine, template=f'{engine}_tarpass_v1', generation=deepcopy(generation))
    if engine in DE_NOVO and result.get('missing_requirements'):
        result['missing_requirements'] = [key for key in result['missing_requirements']
                                          if key not in OPTIMIZATION_REQUIREMENTS]
    if 'num_molecules' in requirements:
        result['generation'][count_field(engine)] = requirements['num_molecules']
    # A new method needs an explicit choice before it can add a postprocessing stage.
    post = result.setdefault('postprocessing', {})
    post.setdefault('enabled', False)
    if 'postprocessing_enabled' in requirements:
        post['enabled'] = requirements['postprocessing_enabled']
    elif requirements.get('postprocessing_deferred'):
        post['enabled'] = False
    if 'prefilters' in requirements:
        post['prefilters'] = deepcopy(requirements['prefilters'])
    if 'ranking' in requirements:
        result['selection'] = {k: v for k, v in requirements['ranking'].items()
                               if k in {'sort_by', 'descending', 'top_k'}}
    return result


def engine_question(available, language):
    if not available:
        return 'valid_structure_selection', interface_text(language,
            '当前结构没有可用的方法。请检查模型输入或选择其他已准备的结构。',
            'No method is available for this structure. Check the inputs or select another prepared structure.')
    descriptions = {
        'surfgen': ('SurfGen 直接生成口袋中的三维构象（SDF 和 SMILES），便于看空间匹配，速度较慢。',
                    'SurfGen generates 3D poses in the pocket (SDF and SMILES) for inspecting fit, but is slower.'),
        'ecloudgen': ('ECloudGen 生成更快，适合大批探索，输出 SMILES，后续可用 TarPass 生成构象并对接。',
                      'ECloudGen is faster for large screens and returns SMILES. TarPass can then build and dock conformers.'),
    }
    if set(available) <= set(DE_NOVO):
        options = [interface_text(language, *descriptions[name]) for name in available]
        return 'engine', '\n'.join([*options, interface_text(language, '请选择生成方法。', 'Please choose a generation method.')])
    labels = [ENGINE_NAMES[name] for name in available]
    return 'engine', interface_text(language, '请选择可用的方法（' + '、'.join(labels) + '）。',
                                    'Choose an available method (' + ', '.join(labels) + ').')
