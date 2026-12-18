"""HTTP presentation models for backend-owned evidence provenance."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from backend.agent.catalog import GENERATORS, WORKFLOW_TEMPLATES
from backend.agent.errors import AgentErrorSource, RecoveryAction, error_source_for, recovery_action_for, failure_details
from backend.agent.knowledge.help_catalog import load_catalog
from backend.agent.knowledge.ingestion_service import BUNDLED_PROTOCOLS
from backend.agent.plan_state import active_state, workflow_requirements
from backend.agent.schemas import AgentResponse


def _settings(engine, requirements):
    return {'engine': engine, 'research_paradigm': requirements.get('research_paradigm'),
            'count': requirements.get('num_molecules'),
            'postprocessing': requirements.get('postprocessing_enabled'),
            'prefilters': requirements.get('prefilters'), 'ranking': _ranking(requirements.get('ranking') or {})}


def _ranking(selection):
    return {k: selection[k] for k in ('sort_by', 'descending', 'top_k') if k in selection}


def _card_settings(active):
    # Pending answers may be newer than the signed card. Never project them onto that card.
    workflow = active.plan.get('definition', {}).get('workflow') or active.workflow
    return _settings((workflow.get('generation') or {}).get('engine'), workflow_requirements(workflow))


def _parameters(definition):
    # The goal is itself derived from these settings. Exclude prose and plan history.
    return {k: v for k, v in definition.items() if k not in {'goal', 'completion'}}


def commit_outcome(before, current, result, *, operation, previous_rejected=False, blocked=False):
    """Describe persisted choices and the visible card, independently of the planner's preview."""
    from backend.workflows.commands import diff

    old, active = active_state(before), active_state(current)
    plan = active.plan
    definition = plan.get('definition') or {}
    run = current.get('workflow') or {}
    card = _card_settings(active)
    stage = definition.get('stage') or ('generation' if active.workflow else None)
    status = plan.get('state') or run.get('status')
    version = plan.get('version') or run.get('version') or current['input_revision']
    proposal_status = result.get('proposal_status')
    if proposal_status == 'pending':
        proposal_status = 'awaiting_approval'
    if result.get('proposal_id') and 'ranking' in result:
        stage, status = 'selection', proposal_status
        card = {'ranking': _ranking(result['ranking']), 'selected_count': result.get('selected_count')}
    elif result.get('proposal_id') and not plan:
        status = proposal_status
        if operation == 'prepare':
            stage = 'preparation'
        elif operation in {'prepare_postprocessing', 'retry_postprocessing'}:
            stage = 'postprocessing'
    missing = result.get('missing_requirements') or []
    pending = {}
    if (missing or current.get('pending_settings')) and not blocked and not result.get('error_code'):
        if 'pending_settings' in current:
            # The edit binding compares against the signed payload, including its separate selection.
            saved = current['pending_settings']
            pending = {k: saved[k] for k in ('engine', 'research_paradigm', 'count', 'postprocessing', 'prefilters')
                       if k in saved}
            if 'ranking' in saved:
                pending['ranking'] = _ranking(saved['ranking'])
            if 'site_request' in saved:
                pending['site_request'] = True
        elif active.preferences_current:
            prefs = current['workflow_preferences']
            choices = _settings((prefs.get('generation') or {}).get('engine'), prefs.get('research_requirements') or {})
            pending = {k: v for k, v in choices.items() if card.get(k) != v and v is not None}
    changes = []
    if not (result.get('reused') or result.get('noop') or blocked or result.get('error_code')):
        if result.get('diff') is not None:
            changes = result['diff']
        elif stage == 'selection':
            changes = diff({}, card)
        elif definition and plan.get('version') != old.plan.get('version'):
            changes = diff(_parameters(old.plan.get('definition') or {}), _parameters(definition))
        elif active.workflow:
            changes = diff(_card_settings(old), card)
    fields = [change['field'] for change in changes]
    if pending:
        previous = _settings(old.generation.get('engine'), old.requirements)
        fields.extend(f'pending.{key}' for key, value in pending.items() if previous.get(key) != value)
    fields.extend(result.get('saved_fields', []))
    if blocked:
        outcome = 'blocked'
    elif result.get('error_code'):
        outcome = 'error'
    elif missing:
        outcome = 'needs_input'
    elif result.get('reused'):
        outcome = 'reused'
    elif result.get('noop') or (result.get('diff') == [] and not fields):
        outcome = 'noop'
    elif result.get('proposal_id'):
        existing = old.plan.get('state') in {'awaiting_approval', 'blocked', 'paused'} or (
            not old.plan and (before.get('scientific_state', {}).get('workflow') or {}).get('status') == 'awaiting_approval')
        outcome = 'updated' if existing and operation not in {'plan', 'selection'} else 'created'
    elif fields or current['input_revision'] != before.get('input_revision'):
        outcome = 'updated'
    else:
        outcome = 'noop'
    card_changed = bool(result.get('proposal_id') and result['proposal_id'] != old.plan.get('proposal_id')
                        and outcome in {'created', 'updated', 'needs_input'}
                        and not result.get('reused') and not result.get('noop'))
    return {'outcome': outcome, 'version': version, 'input_revision': current['input_revision'],
            'changed_fields': list(dict.fromkeys(fields)), 'pending_settings': pending,
            'card_summary': {'stage': stage, 'state': status, **card},
            'missing_requirements': missing, 'previous_input_rejected': previous_rejected,
            'card_changed': card_changed, 'inputs_changed': bool(result.get('inputs_changed')),
            'awaiting_approval': bool(result.get('proposal_id') and status == proposal_status == 'awaiting_approval'
                                      and outcome not in {'blocked', 'error'}),
            'operation': operation, **({'error_code': result['error_code']} if result.get('error_code') else {})}, changes


def display_outcome(commit):
    """Keep the HTTP projection independent of future additions to the audit record."""
    fields = ('outcome', 'operation', 'version', 'input_revision', 'error_code', 'changed_fields',
              'pending_settings', 'card_summary', 'missing_requirements', 'previous_input_rejected',
              'card_changed', 'inputs_changed', 'awaiting_approval')
    if commit['outcome'] == 'blocked':
        fields = ('outcome', 'operation', 'version')
    elif commit['outcome'] == 'error':
        fields = ('outcome', 'operation', 'version', 'input_revision', 'error_code', 'changed_fields',
                  'inputs_changed', 'card_changed', 'awaiting_approval')
    return {key: commit[key] for key in fields if key in commit}


def _source_metadata(model, name, category, purpose, metrics=(), related=()) -> dict[str, Any]:
    # Cross-module guides can name the relevant engines in their related articles.
    engines = [engine for engine in GENERATORS if engine == model or engine in related]
    return {
        "name": name,
        "category": category,
        "purpose": purpose,
        "related_workflows": [
            key for key, template in WORKFLOW_TEMPLATES.items()
            if not engines or template.generator in engines
        ],
        "related_components": engines or [model],
        "related_metrics": list(metrics),
    }


def _build_source_metadata() -> dict[str, dict[str, Any]]:
    protocols = {
        "common": ("Genova Platform Operations and Parameter Explanations", "platform_help",
                   "Explain platform operations, parameters and approvals"),
        "protein_preparation": ("Protein Context Preparation", "protein_preparation",
                                "Prepare the receptor, define the site and check model compatibility"),
        "ecloudgen": ("ECloudGen De Novo Molecular Generation", "molecular_generation",
                      "Explain pocket inputs, sampling and two-dimensional outputs"),
        "epso": ("EPSO Property Optimization", "lead_optimization",
                 "Review the seed, objectives and evaluation budget", ["sa", "gnina_affinity"]),
        "surfgen": ("SurfGen Generation Protocol", "molecular_generation",
                    "Explain local surface inputs and original three-dimensional poses"),
        "tarpass": ("TarPass Screening Interpretation Protocol", "molecular_screening",
                    "Interpret property filters and pose measurements", ["qed", "sa_score", "highly_fused"]),
    }
    sources = {
        source_id: _source_metadata(model, *protocols[model])
        for source_id, (_, model, _) in BUNDLED_PROTOCOLS.items()
    }
    for entry in load_catalog()["entries"]:
        metrics = entry["keys"] if entry["group"] in {"properties", "poses"} else []
        for language, text in entry["translations"].items():
            sources[f"help-{entry['id']}-{language}"] = _source_metadata(
                entry["model"], text["title"], entry["group"], text["summary"], metrics, entry.get("related", ()),
            )
    return sources


_SOURCE_METADATA = _build_source_metadata()


class EvidenceCard(BaseModel):
    """User-facing context layered over one unchanged evidence detail."""

    model_config = {"extra": "forbid"}

    source_id: str
    chunk_id: str
    content_hash: str
    revision_id: str
    section: str
    protocol_version: str
    name: str | None = None
    category: str | None = None
    purpose: str | None = None
    related_workflows: list[str] = Field(default_factory=list)
    related_components: list[str] = Field(default_factory=list)
    related_metrics: list[str] = Field(default_factory=list)
    why_cited: str


class AgentPlanResponse(AgentResponse):
    """Additive HTTP response; the model-facing AgentResponse stays unchanged."""

    evidence_cards: list[EvidenceCard] = Field(default_factory=list)
    error_source: AgentErrorSource | None = None
    recovery_action: RecoveryAction | None = None
    status_code: int | None = None
    upstream_status_code: int | None = None
    upstream_error_code: str | None = None


def present_agent_response(response: AgentResponse) -> AgentPlanResponse:
    """Project retrieved evidence into cards without changing retrieval or refs."""

    plan = response.normalized_plan or response.plan
    current_workflow = plan.template if plan else None
    cards: list[EvidenceCard] = []
    for evidence in response.evidence_details:
        metadata = _SOURCE_METADATA.get(evidence.source_id)
        if metadata:
            workflow = ""
            if current_workflow in metadata["related_workflows"]:
                workflow = f" for the current {current_workflow} workflow"
            why_cited = f'Retrieved section "{evidence.section}" from "{metadata["name"]}"{workflow}.'
        else:
            why_cited = (
                f'Retrieved section "{evidence.section}" for this request; '
                "no curated workflow relationship is registered for this source."
            )
            metadata = {
                "name": None,
                "category": None,
                "purpose": None,
                "related_workflows": [],
                "related_components": [],
                "related_metrics": [],
            }
        cards.append(
            EvidenceCard(
                source_id=evidence.source_id,
                chunk_id=evidence.chunk_id,
                content_hash=evidence.content_hash,
                revision_id=evidence.revision_id,
                section=evidence.section,
                protocol_version=evidence.protocol_version,
                why_cited=why_cited,
                **metadata,
            )
        )
    return AgentPlanResponse.model_validate(
        {**response.model_dump(), "evidence_cards": cards,
         "status_code": getattr(response, "status_code", None) or (failure_details(response.error_code)["status_code"] if response.error_code else None),
         "error_source": getattr(response, "error_source", None) or error_source_for(response.error_code), "recovery_action": recovery_action_for(response.error_code)}
    )
