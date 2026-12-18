"""Exercise the same merge and stage projection used by chat and structured choices."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from pydantic import ValidationError

from backend.agent.plan_state import active_state, stated_requirements, workflow_parameters
from backend.agent.preparation import normalize_stage_request, research_parameters, semantic_stage_request
from backend.agent.schemas import EPSOConfig, SurfGenConfig, TarPassConfig
from backend.agent.session_schemas import SemanticChanges, SemanticIntent, SessionDecision, dump_decision
from backend.agent.task_plan import PlannedWorkflow


class ParameterTests(unittest.TestCase):
    def setUp(self):
        self.state = {'workflow_preferences': {
            'generation': {'engine': 'surfgen', 'beam_size': 77, 'num_molecules': 41},
            'research_requirements': {
                'postprocessing_enabled': True,
                'prefilters': [{'metric': 'qed', 'op': 'gte', 'value': 0.58}],
                'ranking': {'sort_by': 'qed', 'descending': True, 'top_k': 8},
            },
        }}

    def test_explicit_edits_outrank_preserve_and_planner_echoes(self):
        before = deepcopy(self.state)
        changes = {'engine': 'ecloudgen', 'num_molecules': 23, 'postprocessing_enabled': False,
                   'prefilters': [], 'top_k': 3}
        intent = SemanticIntent(intent='modify_plan', changes=changes, preserve=list(changes))
        echo = SessionDecision(message='Review', generation_request={'engine': 'surfgen', 'num_molecules': 41},
                               future_selection={'top_k': 8})
        generation, requirements = research_parameters(self.state, intent, echo)
        self.assertEqual(generation, {'engine': 'ecloudgen', 'target_num_molecules': 23})
        self.assertEqual(requirements['ranking'], {'sort_by': 'qed', 'descending': True, 'top_k': 3})
        self.assertEqual(requirements['prefilters'], [])
        self.assertFalse(requirements['postprocessing_enabled'])
        self.assertEqual(self.state, before)

    def test_omission_clear_and_reset_are_distinct(self):
        for operation, expected in [
            ({}, self.state['workflow_preferences']['research_requirements']['prefilters']),
            ({'changes': {'prefilters': []}}, []),
            ({'removed': ['prefilters']}, []),
            ({'reset': ['prefilters']}, TarPassConfig().model_dump()['prefilters']),
        ]:
            with self.subTest(operation=operation):
                intent = SemanticIntent(intent='modify_plan', preserve=['prefilters'], **operation)
                generation, requirements = research_parameters(self.state, intent)
                self.assertEqual(requirements['prefilters'], expected)
                self.assertTrue(requirements['postprocessing_enabled'])
                self.assertEqual(generation['num_molecules'], 41)

    def test_reset_cannot_be_undone_by_a_full_planner_copy(self):
        intent = SemanticIntent(intent='modify_plan', reset=['num_molecules', 'top_k'],
                                removed=['postprocessing_enabled'], preserve=['top_k', 'num_molecules'])
        echo = SessionDecision(message='Review', generation_request=self.state['workflow_preferences']['generation'],
                               future_selection={'top_k': 8})
        generation, requirements = research_parameters(self.state, intent, echo)
        self.assertNotIn('num_molecules', generation)
        self.assertNotIn('num_molecules', requirements)
        self.assertIsNone(requirements['ranking']['top_k'])
        self.assertFalse(requirements['postprocessing_enabled'])
        self.assertEqual(generation['beam_size'], 77)

    def test_null_is_not_an_implicit_request_for_defaults(self):
        for name in ('engine', 'num_molecules', 'postprocessing_enabled', 'prefilters'):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                SemanticChanges(**{name: None})
        decision = SessionDecision(message='Review', future_selection={'top_k': None})
        restored = SessionDecision.model_validate(dump_decision(decision))
        self.assertEqual(restored.future_selection.model_fields_set, {'top_k'})
        _, requirements = research_parameters(self.state, decision=restored)
        self.assertIsNone(requirements['ranking']['top_k'])
        self.assertTrue(requirements['ranking']['descending'])

    def test_switch_uses_destination_defaults_unless_the_same_value_was_explicit(self):
        previous = PlannedWorkflow(generator='epso', template='epso_tarpass_v1',
                                   generation={'engine': 'epso'}, seed_source={'dataset_id': 'old'})
        workflow = previous.model_dump(mode='json')
        for explicit in (False, True):
            with self.subTest(explicit=explicit):
                saved = {'num_molecules': EPSOConfig().num_molecules, 'postprocessing_enabled': True} if explicit else {}
                state = {'assets': {'protein_context_id': 'context'},
                         'workflow_preferences': {'research_requirements': stated_requirements(workflow, saved)},
                         'task_plan': {'state': 'awaiting_approval', 'definition': {
                             'stage': 'generation', 'workflow': workflow}}}
                deps = SimpleNamespace(session_context=state, safety_assessment={})
                intent = SemanticIntent(intent='modify_plan', changes={'engine': 'surfgen'})
                decision = semantic_stage_request(deps, intent, 'Switch methods')
                plan = decision.task_plan.workflow
                self.assertIsNone(plan.seed_source)
                self.assertNotIn('objectives', plan.generation.model_dump())
                self.assertEqual(plan.generation.num_molecules,
                                 EPSOConfig().num_molecules if explicit else SurfGenConfig().num_molecules)
                self.assertEqual(plan.postprocessing.enabled, explicit)

    def test_changing_paradigm_without_a_method_retains_only_shared_choices(self):
        intent = SemanticIntent(intent='modify_plan', changes={'research_paradigm': 'lead_optimization'})
        generation, requirements = research_parameters(self.state, intent)
        self.assertEqual(generation, {})
        self.assertEqual(requirements['num_molecules'], 41)
        self.assertEqual(requirements['ranking']['top_k'], 8)
        self.assertEqual(requirements['research_paradigm'], 'lead_optimization')

    def test_unspecified_postprocessing_stays_off_even_with_prefilters(self):
        for changes in ({}, {'prefilters': []}, {'prefilters': [{'metric': 'qed', 'op': 'gt', 'value': 0.6}]}):
            with self.subTest(changes=changes):
                intent = SemanticIntent(intent='create_plan', changes={'engine': 'surfgen', **changes})
                generation, requirements = research_parameters({}, intent)
                self.assertNotIn('postprocessing_enabled', requirements)
                plan = PlannedWorkflow(**workflow_parameters(active_state({}).workflow, generation, requirements))
                self.assertFalse(plan.postprocessing.enabled)
                saved = stated_requirements(plan.model_dump(mode='json'), requirements)
                self.assertNotIn('postprocessing_enabled', saved)
                self.assertNotIn('num_molecules', saved)

    def test_full_plan_defaults_do_not_replace_an_explicit_count_or_enable_a_stage(self):
        state = {'assets': {'protein_context_id': 'context'},
                 'workflow_preferences': {'research_requirements': {'num_molecules': 49}}}
        deps = SimpleNamespace(session_context=state, safety_assessment={})
        decision = SessionDecision(message='Review', operation='task_plan', task_plan={
            'goal': 'Draft', 'completion': 'Review', 'stage': 'generation', 'workflow': {
                'protein_context_id': 'context', 'generator': 'surfgen', 'generation': {'engine': 'surfgen'}}})
        intent = SemanticIntent(intent='create_plan', changes={'engine': 'surfgen'})
        draft = normalize_stage_request(deps, decision, 'Draft', semantic=intent).task_plan
        self.assertEqual(draft.workflow.generation.num_molecules, 49)
        self.assertFalse(draft.workflow.postprocessing.enabled)

    def test_switch_round_trip_never_recovers_engine_specific_options(self):
        first = SemanticIntent(intent='modify_plan', changes={'engine': 'ecloudgen'})
        generation, requirements = research_parameters(self.state, first)
        self.assertEqual(generation, {'engine': 'ecloudgen', 'target_num_molecules': 41})
        state = {'workflow_preferences': {'generation': generation, 'research_requirements': requirements}}
        second = SemanticIntent(intent='modify_plan', changes={'engine': 'surfgen'})
        generation, requirements = research_parameters(state, second)
        self.assertEqual(generation, {'engine': 'surfgen', 'num_molecules': 41})
        self.assertTrue(requirements['postprocessing_enabled'])

    def test_incompatible_inherited_count_requires_a_new_choice(self):
        from genova_runtime.generation_settings import COUNT_LIMITS
        self.state['workflow_preferences']['generation']['num_molecules'] = COUNT_LIMITS['epso'] + 1
        self.state['assets'] = {'protein_context_id': 'context'}
        intent = SemanticIntent(intent='modify_plan', changes={'engine': 'epso'})
        generation, requirements = research_parameters(self.state, intent)
        self.assertNotIn('num_molecules', generation)
        self.assertNotIn('num_molecules', requirements)
        deps = SimpleNamespace(session_context=self.state, safety_assessment={})
        decision = semantic_stage_request(deps, intent, 'Switch methods')
        self.assertEqual(decision.missing_requirements, ['num_molecules'])
        self.assertIsNone(decision.task_plan)
