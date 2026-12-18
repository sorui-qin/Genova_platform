"""Capability Catalog — the single source of truth for what the agent can plan.

All generator availability, allowed parameters, workflow templates, and
TarPass metrics are registered here.  The agent must never infer capabilities
from README files, model knowledge, or any source other than this catalog.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from backend.agent.knowledge.help_catalog import load_catalog
from backend.agent.schemas import EPSOConfig
from genova_runtime.epso_objectives import AFFINITY_COUNT_LIMIT, DEFAULT_OPTIMIZER, METRICS, MODE_FIELDS, OPTIMIZER_LIMITS
from genova_runtime.generation_settings import COUNT_LIMITS, DEFAULT_GENERATION_COUNT, DEFAULTS


# ---------------------------------------------------------------------------
# Generator registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class GeneratorSpec:
    name: str
    enabled: bool
    phase: str  # e.g. "p1", "phase_2", "phase_3"
    description: str
    required_context: list[str] = field(default_factory=list)
    allowed_params: dict[str, Any] = field(default_factory=dict)


GENERATION_SCOPE = {entry['id']: entry['translations']['en-US']['summary']
                    for entry in load_catalog()['entries'] if entry['id'] in {'surfgen', 'ecloudgen'}}


GENERATORS: dict[str, GeneratorSpec] = {
    "surfgen": GeneratorSpec(
        "surfgen", True, "production",
        "The reference ligand or selected site locates the local protein surface. " + GENERATION_SCOPE["surfgen"],
        ["protein_context_id", "prepared_protein", "docking_box"],
        {"num_molecules": {"type": "int", "min": 1, "max": COUNT_LIMITS["surfgen"], "default": DEFAULT_GENERATION_COUNT}},
    ),
    "ecloudgen": GeneratorSpec(
        "ecloudgen", True, "production",
        "Pocket-conditioned generation uses the saved site center when no reference ligand is supplied. " + GENERATION_SCOPE["ecloudgen"],
        ["protein_context_id", "prepared_protein", "docking_box"],
        {"target_num_molecules": {"type": "int", "min": 1, "max": COUNT_LIMITS["ecloudgen"], "default": DEFAULT_GENERATION_COUNT},
         "noise": {"type": "number", "min": 0, "default": DEFAULTS["ecloudgen"]["noise"]}},
    ),
    "delete": GeneratorSpec("delete", True, "production", "DELETE lead optimization from an explicit molecular edit; outputs SMILES CSV and original three-dimensional SDF poses", ["protein_context_id", "prepared_protein", "reference_ligand", "docking_box"], {"num_molecules": {"type": "int", "min": 1, "max": COUNT_LIMITS["delete"], "default": DEFAULT_GENERATION_COUNT}, "edit_modes": ["r_group", "side_chain", "linker", "scaffold_hopping", "custom", "derivation_site"]}),
    "epso": GeneratorSpec("epso", True, "production", "EPSO latent-space optimization from a seed ligand, optionally guided by Gnina docking energy; outputs SMILES CSV, trajectory and metadata for two-dimensional molecule display, without original three-dimensional poses. TarPass can subsequently generate conformations and dock them", ["protein_context_id", "prepared_protein", "reference_ligand", "docking_box"], {"num_molecules": {"type": "int", "min": 1, "max": COUNT_LIMITS["epso"], "max_with_gnina_affinity": AFFINITY_COUNT_LIMIT, "default": EPSOConfig.model_fields["num_molecules"].default},
        "objective_metrics": list(METRICS), "objective_modes": list(MODE_FIELDS),
        "default_optimizer": DEFAULT_OPTIMIZER, "optimizer_limits": OPTIMIZER_LIMITS}),
}


# ---------------------------------------------------------------------------
# Workflow templates
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class WorkflowTemplate:
    key: str
    enabled: bool
    generator: str
    description: str


WORKFLOW_TEMPLATES: dict[str, WorkflowTemplate] = {
    "surfgen_tarpass_v1": WorkflowTemplate("surfgen_tarpass_v1", True, "surfgen", "SurfGen followed by TarPass"),
    "ecloudgen_tarpass_v1": WorkflowTemplate("ecloudgen_tarpass_v1", True, "ecloudgen", "ECloudGen followed by TarPass"),
    "delete_tarpass_v1": WorkflowTemplate("delete_tarpass_v1", True, "delete", "DELETE lead optimization followed by TarPass"),
    "epso_tarpass_v1": WorkflowTemplate("epso_tarpass_v1", True, "epso", "EPSO property optimization followed by TarPass"),
}


# ---------------------------------------------------------------------------
# TarPass metrics (canonical runtime definitions)
# ---------------------------------------------------------------------------

from tarpass.filters import FILTER_OPS as _FILTER_OPS
from tarpass.filters import METRIC_INFO as _METRIC_INFO
from tarpass.filters import PROPERTY_METRICS as _PROPERTY_METRICS

TARPASS_PREFILTER_METRICS: set[str] = set(_PROPERTY_METRICS)
TARPASS_SORT_FIELDS: set[str] = set(_METRIC_INFO)
TARPASS_FILTER_OPS: set[str] = set(_FILTER_OPS)
TARPASS_METRIC_INFO: dict[str, Any] = dict(_METRIC_INFO)


def _metric_aliases():
    # Only these unqualified pose measurements have a defined docked interpretation.
    docked = {'docked.affinity', 'docked.le_heavyatom', 'docked.le_mw'}
    candidates = {}
    for entry in load_catalog()['entries']:
        if entry['model'] != 'tarpass':
            continue
        keys = TARPASS_SORT_FIELDS.intersection(entry['keys'])
        if len(keys) > 1:
            keys &= docked
        for alias in [entry['id'], *entry['aliases']]:
            candidates.setdefault(alias.strip().casefold(), set()).update(keys)
    aliases = {alias: next(iter(keys)) for alias, keys in candidates.items() if len(keys) == 1}
    if 'docked.affinity' in TARPASS_SORT_FIELDS:
        for alias in ('binding_energy', 'docking_score', 'vina_affinity'):
            aliases[alias] = 'docked.affinity'
    if 'logp' in TARPASS_SORT_FIELDS:
        aliases['clogp'] = 'logp'
    # Canonical IDs always win, in particular explicitly scoped original poses.
    aliases.update({key.casefold(): key for key in TARPASS_SORT_FIELDS})
    return aliases


_METRIC_ALIASES = _metric_aliases()
_OP_ALIASES = {'>': 'gt', '>=': 'gte', '≥': 'gte', '<': 'lt', '<=': 'lte', '≤': 'lte', '=': 'eq', '==': 'eq'}


def normalize_metric(metric: str) -> str:
    return _METRIC_ALIASES.get(metric.strip().casefold(), metric)


def normalize_filter_op(op: str) -> str:
    key = op.strip().casefold()
    return _OP_ALIASES.get(key, key)


# ---------------------------------------------------------------------------
# Protocol version
# ---------------------------------------------------------------------------

PROTOCOL_VERSION = "generation-2026-09"


# ---------------------------------------------------------------------------
# Catalog facade
# ---------------------------------------------------------------------------

class CapabilityCatalog:
    """Read-only view of platform capabilities for the agent."""

    @property
    def protocol_version(self) -> str:
        return PROTOCOL_VERSION

    def is_generator_enabled(self, name: str) -> bool:
        spec = GENERATORS.get(name)
        return spec is not None and spec.enabled

    def get_generator(self, name: str) -> GeneratorSpec | None:
        return GENERATORS.get(name)

    def get_enabled_generators(self) -> list[GeneratorSpec]:
        return [g for g in GENERATORS.values() if g.enabled]

    def get_template(self, key: str) -> WorkflowTemplate | None:
        return WORKFLOW_TEMPLATES.get(key)

    def is_template_enabled(self, key: str) -> bool:
        tmpl = WORKFLOW_TEMPLATES.get(key)
        return tmpl is not None and tmpl.enabled

    def validate_prefilter_metric(self, metric: str) -> bool:
        return isinstance(metric, str) and normalize_metric(metric) in TARPASS_PREFILTER_METRICS

    def validate_sort_field(self, field: str) -> bool:
        return isinstance(field, str) and normalize_metric(field) in TARPASS_SORT_FIELDS

    def validate_filter_op(self, op: str) -> bool:
        return isinstance(op, str) and normalize_filter_op(op) in TARPASS_FILTER_OPS

    def to_dict(self) -> dict[str, Any]:
        """Serialize catalog for the get_capabilities tool."""
        return {
            "protocol_version": self.protocol_version,
            "generators": {
                name: {
                    "enabled": spec.enabled,
                    "phase": spec.phase,
                    "description": spec.description,
                    "required_context": spec.required_context,
                    "allowed_params": spec.allowed_params,
                }
                for name, spec in GENERATORS.items()
            },
            "workflow_templates": {
                key: {
                    "enabled": tmpl.enabled,
                    "generator": tmpl.generator,
                    "description": tmpl.description,
                }
                for key, tmpl in WORKFLOW_TEMPLATES.items()
            },
            "tarpass": {
                "prefilter_metrics": sorted(TARPASS_PREFILTER_METRICS),
                "sort_fields": sorted(TARPASS_SORT_FIELDS),
                "filter_ops": sorted(TARPASS_FILTER_OPS),
            },
        }


# Module-level singleton
CATALOG = CapabilityCatalog()
