"""Runtime parameter and metric facts, separate from reviewed explanations."""
import re
from functools import lru_cache
from backend.agent.catalog import GENERATORS, GENERATION_SCOPE
from backend.agent.plan_state import active_state, paradigm

from backend.agent.schemas import WorkflowPlan, SurfGenConfig, DeleteConfig, DeleteEditConfig, ECloudGenConfig, EPSOConfig
from backend.structure_contracts import PreparationOptions
from genova_runtime.generation_settings import COUNT_LIMITS, DEFAULTS
from genova_runtime.epso_objectives import (AFFINITY_METRIC, AFFINITY_COUNT_LIMIT, AFFINITY_MODE, METRICS,
    DEFAULT_OPTIMIZER, DEFAULT_OBJECTIVES, FIXED_PARAMETERS, OPTIMIZER_LIMITS)
from tarpass.filters import METRIC_INFO, PROPERTY_METRICS


def epso_objective_facts():
    return {
        'metrics': sorted(METRICS),
        'sa': {'range': METRICS['sa'][:2], 'direction': 'higher_is_better', 'scale': 'normalized'},
        AFFINITY_METRIC: {'mode': AFFINITY_MODE, 'direction': 'lower_is_better',
                          'requires': ['validated_receptor', 'docking_box'], 'reference': 'seed'},
        'evaluations': {'formula': 'num_particles * (num_steps + 1)', 'max': OPTIMIZER_LIMITS['evaluations']},
    }


def parameter_specs():
    return {
        "generation": {"defaults": DEFAULTS, "source": "genova_runtime/generation_settings.py::generation_settings"},
        "epso": {"defaults": DEFAULT_OPTIMIZER, "objectives": DEFAULT_OBJECTIVES, "fixed": FIXED_PARAMETERS,
                 "limits": OPTIMIZER_LIMITS, "budget": "num_particles * (num_steps + 1) must not exceed limits.evaluations",
                 "source": "genova_runtime/epso_objectives.py::validate_parameters"},
        "protein_preparation": {"defaults": PreparationOptions(strategy="generation_auto_v1", water_policy="remove_all", scope_policy="supported_protein_v1", receptor_policy="protein_metals_v1").model_dump(mode="json"),
                                "source": "backend/structure_contracts.py::PreparationOptions"},
        "agent_editable_schema": WorkflowPlan.model_json_schema(),
        "scope": "Runtime defaults describe platform capabilities; agent_editable_schema describes the narrower Agent plan inputs.",
    }


@lru_cache(maxsize=1)
def _metric_entries():
    from backend.agent.knowledge.help_catalog import load_catalog
    return {key: entry for entry in load_catalog()['entries'] for key in entry['keys'] if key in METRIC_INFO}


def metric_title(key, language):
    entry = _metric_entries().get(key)
    if not entry:
        raise ValueError("Unknown TarPass metric")
    return entry['translations']['zh-CN' if language == 'zh' else 'en-US']['title']


def _metric_names(key):
    entry = _metric_entries()[key]
    name = key.split('.')[-1]
    return (name, name.replace('_', ' '), *entry['aliases'],
            *(text['title'] for text in entry['translations'].values()))


def metric_specs(metrics=None, stage=None, query=None):
    requested = {key.strip().casefold() for key in metrics} if metrics else None
    term = (query or '').strip().casefold()
    # Match abbreviations as whole words, including components of canonical metric names.
    pattern = re.escape(term)
    if re.fullmatch(r'[a-z0-9]{1,3}', term):
        pattern = rf'(?<![a-z0-9]){pattern}(?![a-z0-9])'
    search = re.compile(pattern, re.I).search
    result = {}
    for key, info in sorted(METRIC_INFO.items()):
        name = key.split('.')[-1]
        scope = 'property' if key in PROPERTY_METRICS else key.split('.')[0]
        if stage and stage.casefold() != scope:
            continue
        if requested and key not in requested and name not in requested:
            continue
        translations = _metric_entries()[key]['translations']
        if term:
            names = (key, *_metric_names(key), *(text['summary'] for text in translations.values()))
            if not any(search(text) for text in names):
                continue
        requires = [] if scope == 'property' else [scope + '_pose']
        if name in {'reference_similarity', 'scaffold_similarity'}:
            requires.append('reference_dataset')
        if name in {'sucos', 'shape_similarity', 'electrostatic_similarity', 'centroid_shift'}:
            requires.append('reference_ligand')
        if name in {'matched_rate', 'fully_matched'}:
            requires.append('key_interactions')
        result[key] = {**info, 'stage': scope, 'requires': requires,
            'descriptions': {lang: text['summary'] for lang, text in translations.items()},
            'details': {lang: text['details'] for lang, text in translations.items()},
            'range': {lang: text['range'] for lang, text in translations.items()},
            'source': 'tarpass/filters.py::METRIC_INFO'}
    return result


def _mentioned(text, name):
    if not name:
        return False
    if name.isascii():
        return bool(re.search(r'(?<![a-z0-9_])' + re.escape(name) + r'(?![a-z0-9_])', text, re.I))
    return name in text


def metric_facts(text, referenced=()):
    """Preserve pose scope for qualified IDs. Unqualified labels can refer to both poses."""
    requested = set(referenced)
    unqualified = text
    for key in sorted(METRIC_INFO, key=len, reverse=True):
        if '.' in key and _mentioned(text, key):
            requested.add(key)
            unqualified = re.sub(re.escape(key), ' ', unqualified, flags=re.I)
    return {key: {field: info[field] for field in ('direction', 'unit', 'formula', 'applicability')}
            for key, info in sorted(METRIC_INFO.items())
            if key in requested or any(_mentioned(unqualified, name) for name in _metric_names(key))}


def model_parameter_specs(module="generation", fields=None):
    from backend.agent.preparation import PreparationRequest
    if module == "preparation":
        module = "protein_preparation"
    specs = {
        "generation": {"defaults": DEFAULTS},
        "epso": {"defaults": DEFAULT_OPTIMIZER, "objectives": DEFAULT_OBJECTIVES, "fixed": FIXED_PARAMETERS,
                 "limits": OPTIMIZER_LIMITS, "objective_spec": epso_objective_facts()},
        "protein_preparation": {"defaults": PreparationRequest().options.model_dump(mode='json'),
            "request_schema": PreparationRequest.model_json_schema()},
    }
    if module == "tarpass":
        from tarpass.contracts import INTERACTION_TYPES
        from tarpass.filters import DEFAULT_PREFILTERS, FILTER_OPS
        defaults = {"prefilters": DEFAULT_PREFILTERS, "key_interactions": []}
        editable = {
            "prefilters": {"item": {"metric": sorted(PROPERTY_METRICS), "op": sorted(FILTER_OPS), "value": "finite number"},
                           "boolean_metrics": "eq with 0 or 1", "max_items": 100},
            "key_interactions": {"item": {"interaction_type": sorted(INTERACTION_TYPES), "match_mode": ["any", "all"],
                                          "residues": "selected residues of the source receptor"}, "max_items": 100},
        }
        return {"defaults": {k: v for k, v in defaults.items() if not fields or k in fields},
                "editable_fields": {k: v for k, v in editable.items() if not fields or k in fields}}
    if module in DEFAULTS or module == "epso":
        model = _CONFIGS[module]
        properties = model.model_json_schema()["properties"]
        result = {"defaults": {k: v["default"] for k, v in parameter_facts(module).items() if "default" in v},
                  "editable_fields": {k: v for k, v in properties.items() if not fields or k in fields}}
        result["parameters"] = {k: v for k, v in parameter_facts(module).items() if not fields or k in fields}
        if module == "delete" and (not fields or "edit" in fields):
            result["editable_fields"]["edit"] = DeleteEditConfig.model_json_schema()
            result["session_constraints"] = {"required_edit_field": "edit_spec_id", "confirmation": "visual_editor", "inline_supported": False}
        if module == "epso" and not fields:
            result.update({k: v for k, v in specs["epso"].items() if k != "defaults"})
        return {**result, "defaults": {k: v for k, v in result["defaults"].items() if not fields or k in fields}}
    if module not in {"generation", "epso", "protein_preparation"}:
        return {"error": "UNKNOWN_MODULE"}
    result = specs[module]
    if fields:
        result = {**result, "defaults": {k: v for k, v in result["defaults"].items() if k in fields}}
    return result


EVIDENCE_PRIORITY = ('actual_run_results', 'current_effective_draft', 'runtime_definitions',
                     'reviewed_docs', 'general_knowledge', 'inference')
FACT_LAYERS = ('algorithm_capability', 'platform_implementation', 'current_task', 'actual_run_result')
PLATFORM_FACTS = {
    'draft': 'A selection updates the draft. Only approval of the current saved stage starts computation.',
    'postprocessing': 'TarPass is a separate stage. Skipping it disables its docking and prefilters. '
                      'Its setting does not determine optimization objectives or per-step scoring. '
                      'Docked poses are downstream results, separate from original model poses.',
    'protein_preparation.docking_box.reset_to_20_angstrom': 'Sets size to 20×20×20 Å, preserving the center.',
    'protein_preparation.docking_box.center_on_selection': 'Recalculates center and size from the selected coordinates.',
}
_CONFIGS = {'surfgen': SurfGenConfig, 'delete': DeleteConfig, 'ecloudgen': ECloudGenConfig, 'epso': EPSOConfig}


def default_count(engine):
    from backend.agent.count_edit import count_field
    return _CONFIGS[engine].model_fields[count_field(engine)].default


@lru_cache(maxsize=len(_CONFIGS))
def parameter_facts(engine):
    """Compact Agent bounds from the validated schema, with runtime defaults and physical units."""
    from backend.agent.knowledge.help_catalog import load_catalog
    units = {k: e['unit'] for e in load_catalog()['entries'] if e['model'] == engine for k in e['keys']}
    result = {}
    for key, field in _CONFIGS[engine].model_json_schema()['properties'].items():
        if key == 'engine':
            continue
        shape = field.get('anyOf', [field])[0]
        spec = {k: shape[k] for k in ('type', 'minimum', 'maximum', 'exclusiveMinimum', 'multipleOf', 'const') if k in shape}
        spec.setdefault('type', 'object')
        spec['unit'] = units.get(key) or ('molecules' if key in {'num_molecules', 'target_num_molecules'} else '')
        if 'default' in field:
            spec['default'] = DEFAULTS.get(engine, {}).get(key, field['default'])
        if 'anyOf' in field:
            spec['nullable'] = any(item.get('type') == 'null' for item in field['anyOf'])
        result[key] = spec
    # DELETE exposes additional sampling controls on the module page only.
    if engine == 'delete':
        from backend.services.jobs import GENERATION_LIMITS
        for key, default in DEFAULTS[engine].items():
            field = {'default': default, 'unit': units.get(key, ''), 'agent_editable': False,
                     'type': 'integer' if type(default) is int else 'number'}
            if key in GENERATION_LIMITS:
                field.update(minimum=1, maximum=GENERATION_LIMITS[key])
            elif key == 'seed':
                field.update(minimum=0, maximum=2**32 - 1)
            else:
                field['const'] = default
            result[key] = field
    if engine == 'epso':
        result['num_molecules']['maximum_with_gnina_affinity'] = AFFINITY_COUNT_LIMIT
        result['objectives']['default'] = DEFAULT_OBJECTIVES
        result['optimizer']['default'] = DEFAULT_OPTIMIZER
        for key, default in DEFAULT_OPTIMIZER.items():
            spec = {'type': 'integer', 'unit': '', 'default': default, 'minimum': 0 if key == 'seed' else 1}
            if key in OPTIMIZER_LIMITS:
                spec['maximum'] = OPTIMIZER_LIMITS[key]
            elif key == 'num_swarms':
                spec['const'] = default
            else:
                spec['maximum'] = 2**32 - 1
            result[key] = spec
    return result


def count_limit(engine, generation):
    if engine == 'epso' and any(item.get('metric') == AFFINITY_METRIC
                                for item in generation.get('objectives', DEFAULT_OBJECTIVES)):
        return AFFINITY_COUNT_LIMIT
    return COUNT_LIMITS.get(engine, max(COUNT_LIMITS.values()))


def algorithm_facts(engine):
    spec = GENERATORS[engine]
    return {'applicability': paradigm(engine), 'inputs': spec.required_context,
            'outputs': ['SMILES CSV', 'original 3D SDF'] if engine in {'surfgen', 'delete'} else ['2D SMILES CSV'],
            'implementation': spec.description,
            **({'objective_spec': epso_objective_facts()} if engine == 'epso' else {})}


def effective_settings(state):
    """Page forms are already bound to the owned job by page_context, when applicable."""
    page = state.get('module_context') or {}
    if page:
        form = page.get('form') or {}
        if page.get('engine') == 'tarpass':
            return {'postprocessing': {'enabled': True, **form}, 'selection': page.get('view') or {}}
        return {'generation': {**form, 'engine': page.get('engine')}}
    from backend.agent.clarification import planning_state
    active = active_state(planning_state(state) if state.get('staged_edit') else state)
    result = {k: active.workflow[k] for k in ('postprocessing', 'selection') if k in active.workflow}
    result['generation'] = active.generation
    post = dict(result.get('postprocessing') or {})
    requirements = active.requirements
    if 'postprocessing_enabled' in requirements:
        post['enabled'] = requirements['postprocessing_enabled']
    if 'prefilters' in requirements:
        post['prefilters'] = requirements['prefilters']
    run = state.get('workflow') or (state.get('scientific_state') or {}).get('workflow') or {}
    if active.plan.get('state') != 'awaiting_approval':
        bound = (state.get('scientific_state') or {}).get('workflow') or run
        effective = (bound.get('execution_binding') or {}).get('effective_generation')
        if effective and bound.get('status') in {'approved', 'running', 'succeeded', 'failed'}:
            result['generation'] = effective
        if (run.get('postprocessing') or {}).get('status') == 'skipped':
            post['enabled'] = False
    if post:
        result['postprocessing'] = post
    if 'ranking' in requirements:
        result['selection'] = requirements['ranking']
    return result


def active_task_facts(settings):
    generation = settings.get('generation') or {}
    engine = generation.get('engine')
    post = settings.get('postprocessing') or {}
    enabled = post.get('enabled')
    facts = {'engine': engine, 'tarpass_enabled': enabled}
    if engine in _CONFIGS:
        from backend.agent.count_edit import count_field
        facts['count'] = generation.get(count_field(engine))
        facts['parameters'] = {k: v for k, v in generation.items() if k in parameter_facts(engine)
                               and k not in {count_field(engine), 'objectives', 'optimizer', 'edit'}}
    if engine == 'epso':
        objectives = generation.get('objectives')
        # Module forms can contain unfinished edits. Keep invalid values for schema validation only.
        if isinstance(objectives, list):
            facts['objectives'] = objectives
            facts['gnina_affinity_enabled'] = any(isinstance(obj, dict) and obj.get('metric') == AFFINITY_METRIC for obj in objectives)
        optimizer = generation.get('optimizer')
        if isinstance(optimizer, dict):
            facts['optimizer'] = optimizer
    if enabled:
        filters = post.get('prefilters')
        if isinstance(filters, list):
            facts['prefilters'] = filters
    if settings.get('selection'):
        facts['selection'] = settings['selection']
    return facts


def run_result_facts(state):
    """Report only observed status and outputs. A preview has no execution results."""
    run = state.get('workflow') or (state.get('scientific_state') or {}).get('workflow') or {}
    actual = {}
    if run.get('status') not in {None, 'awaiting_approval', 'superseded'}:
        actual = {k: run[k] for k in ('workflow_id', 'id', 'status', 'result_count', 'error') if k in run}
        for stage in ('generation', 'postprocessing'):
            observed = {k: v for k, v in (run.get(stage) or {}).items()
                        if k in {'status', 'job_id', 'finished_at', 'result_count', 'error'} and v is not None}
            if observed:
                actual[stage] = observed
    stage_run = active_state(state).plan.get('run')
    if stage_run:
        actual['stage_run'] = {k: v for k, v in stage_run.items()
                               if k in {'phase', 'round', 'generated_count', 'error', 'stop_reason', 'workflow_id'}}
    return actual


def scientific_facts(text, state, *, settings=None, results=None):
    """Shared, topic-scoped evidence for both assistants and the independent reviewer."""
    settings = effective_settings(state) if settings is None else settings
    current = active_task_facts(settings)
    engines = [name for name in GENERATORS if name == current['engine'] or _mentioned(text, name)]
    selection = current.get('selection') or {}
    metrics = {selection.get('sort_by'), *(selection.get('summary_metrics') or [])}
    for rule in [*(current.get('prefilters') or []), *(selection.get('filters') or [])]:
        if isinstance(rule, dict) and isinstance(rule.get('metric'), str):
            metrics.add(rule['metric'])
    return {
        'evidence_priority': EVIDENCE_PRIORITY, 'fact_layers': FACT_LAYERS,
        'algorithm_facts': {key: algorithm_facts(key) for key in engines},
        'parameter_facts': {key: parameter_facts(key) for key in engines},
        'metric_facts': metric_facts(text, metrics),
        'active_config': current, 'actual_run_result': run_result_facts(state) if results is None else results,
        'usage_scope': {key: GENERATION_SCOPE[key] for key in engines if key in GENERATION_SCOPE},
        'authoritative_platform_facts': PLATFORM_FACTS,
    }


_NUMBER = r'[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[+-]?\d+)?(?![a-z0-9_]|[.,]\d|%)'
_BOUNDS = {'default': 'default|默认值?', 'maximum': 'maximum|max|上限|最大值?', 'minimum': 'minimum|min|下限|最小值?'}


def _value_issues(message, facts):
    """Compare explicit field assignments only within the corresponding scope."""
    actual = facts['actual_run_result']
    values = {}
    for scope in ('', 'generation', 'postprocessing', 'stage_run'):
        record = (actual.get(scope) or {}) if scope else actual
        for key in ('status', 'result_count', 'generated_count', 'matched_count', 'returned_count', 'total_count'):
            if record.get(key) is not None:
                values[f'{scope}.{key}' if scope else key] = record[key]
    summaries = (actual.get('summary') or {}).get('metric_summaries') or {}
    for metric, summary in summaries.items():
        for stat, value in summary.items():
            values[f'{metric}.{stat}'] = value
    active = facts['active_config']
    if active.get('count') is not None:
        from backend.agent.count_edit import count_field
        values[count_field(active['engine'])] = active['count']
    for prefix, fields in (('', active.get('parameters', {})), ('optimizer.', active.get('optimizer', {}))):
        for key, value in fields.items():
            if type(value) in (int, float):
                values[prefix + key] = value
    for key in ('tarpass_enabled', 'gnina_affinity_enabled'):
        if isinstance(active.get(key), bool):
            values[key] = active[key]

    issues = []
    pattern = rf'(?<![a-z0-9_.])([a-z_][a-z0-9_.]*)\s*(?:[:：=]|\bis\b)\s*({_NUMBER}|[a-z_]+)'
    for match in re.finditer(pattern, message, re.I):
        key, raw = match[1].lower(), match[2].lower()
        if key not in values:
            continue
        if any(re.search(rf'(?:{label})\s*$', message[:match.start()], re.I) for label in _BOUNDS.values()):
            continue  # A runtime bound is not a current setting.
        expected = values[key]
        if re.fullmatch(_NUMBER, raw):
            differs = float(raw) != expected
        elif isinstance(expected, (str, bool)) and raw != 'not':
            differs = raw != str(expected).lower()
        else:
            continue
        if differs:
            issues.append({'field': key, 'expected': expected})
    return issues


def verification_issues(message, facts, settings):
    """Check explicit assertions. Leave ambiguous prose and conditional advice to the reviewer."""
    issues = []
    active = facts['active_config']
    generation = settings.get('generation') or {}
    engine = active['engine']
    if engine in _CONFIGS:
        from pydantic import ValidationError
        model = _CONFIGS[engine]
        try:
            model.model_validate({k: v for k, v in generation.items() if k in model.model_fields})
        except ValidationError as exc:
            issues.extend({'field': '.'.join(map(str, err['loc'])) or engine, 'error': err['msg']}
                          for err in exc.errors(include_input=False, include_url=False))
    message = message.replace('`', '')
    issues.extend(_value_issues(_assertions(message), facts))
    for name, fields in facts['parameter_facts'].items():
        for field, spec in fields.items():
            if spec['type'] not in {'integer', 'number'}:
                continue
            for key, label in _BOUNDS.items():
                if key not in spec:
                    continue
                bound = rf'(?:{field}\s*(?:的\s*)?(?:{label})|(?:{label})\s*{field})'
                pattern = rf'(?<![a-z_]){bound}\s*(?:is|为|是|[:：=])?\s*({_NUMBER})'
                for match in re.finditer(pattern, message, re.I):
                    if len(facts['parameter_facts']) > 1:
                        prefix = re.split(r'[，,。；;\n]', message[:match.start()])[-1]
                        scoped = [model for model in facts['parameter_facts'] if _mentioned(prefix, model)]
                        if scoped and name not in scoped:
                            continue
                    if float(match[1]) != spec[key]:
                        issues.append({'field': f'{name}.{field}.{key}', 'expected': spec[key]})
    return issues + assertion_issues(message, active, facts['metric_facts'])


def _assertions(message):
    # A condition before a comma can govern the rest of the sentence.
    sentences = re.split(r'[。！；\n;]|\.(?=\s|$)', message)
    conditional = re.compile(r'如果|假如|只有|可选|可以|支持|若|一旦|\b(if|when|could|can|would|optional|supports?)\b', re.I)
    return '，'.join(sentence for sentence in sentences if not conditional.search(sentence))


def assertion_issues(message, active, metrics):
    issues = []
    for clause in re.split('[，,]', _assertions(message)):
        for feature, label in [('gnina_affinity_enabled', r'gnina(?:_affinity)?|对接|\bdock(?:s|ing)?\b'),
                               ('tarpass_enabled', 'tarpass')]:
            if active.get(feature) is None or not re.search(label, clause, re.I):
                continue
            if feature == 'gnina_affinity_enabled':
                if re.search('tarpass', clause, re.I) or not re.search(
                        r'gnina|epso|优化|每一?[步轮]|iteration|(?:each|every) step', clause, re.I):
                    continue
            negative = re.search(r'跳过|关闭|禁用|未(?:启用|开启)|没有|不(?:会|做|进行|启用|需要|是)|\b(skip\w*|disabled|off|no|not|never)\b', clause, re.I)
            positive = re.search(r'开启|已启用|会进行|每一?[步轮]|\b(enabled|is on|every|each)\b', clause, re.I)
            if (negative or positive) and bool(negative) == active[feature]:
                issues.append({'field': feature, 'expected': active[feature]})
        for key, spec in metrics.items():
            if not (_mentioned(clause, key) or any(_mentioned(clause, n) for n in _metric_names(key))):
                continue
            if key == 'sa_score' and active['engine'] == 'epso' and not re.search(r'sa_score|tarpass', clause, re.I):
                continue  # The normalized EPSO objective has its own direction.
            for direction, phrase in [('higher_is_better', r'越[大高]越好|higher is better'),
                                      ('lower_is_better', r'越[小低]越好|lower is better')]:
                if re.search(phrase, clause, re.I) and spec['direction'] != direction:
                    issues.append({'field': key + '.direction', 'expected': spec['direction']})
            if spec['formula']:
                match = re.search(rf'{re.escape(key.split(".")[-1])}\s*=\s*(.+)', clause, re.I)
                if match and not re.fullmatch(_NUMBER, match[1].strip(), re.I) and (
                        re.sub(r'\s+', '', match[1]) != re.sub(r'\s+', '', spec['formula'])):
                    issues.append({'field': key + '.formula', 'expected': spec['formula']})
    return issues
