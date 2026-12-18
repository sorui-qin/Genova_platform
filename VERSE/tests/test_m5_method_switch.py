"""Method choices across signed, unfinished and published plans."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from backend.agent import session_chat
from backend.agent.clarification import available_engines, engine_options, method_summary, planning_state, resolve_submission
from backend.agent.facts import default_count
from backend.agent.plan_state import active_state
from backend.agent.preparation import research_parameters, semantic_stage_request
from backend.agent.session_schemas import ClarificationSubmission, SemanticIntent, SessionTurnRequest
from backend.services import agent_turns
from backend.services.workflows import WorkflowError
from genova_runtime.generation_settings import COUNT_LIMITS
from tests import TurnCase


class MethodChoices(unittest.TestCase):
    def test_preview_and_early_choice_are_not_verified_inputs(self):
        state = {'attachment_preview': {'assets': {'protein_context_id': 'preview'}},
                 'workflow_preferences': {'generation': {'engine': 'surfgen'}}}
        self.assertFalse(method_summary(state, active_state(state))['verified'])
        explicit = SemanticIntent(intent='create_plan', changes={'engine': 'ecloudgen'})
        self.assertEqual(research_parameters(state, explicit)[0], {'engine': 'ecloudgen'})
        inferred = explicit.model_copy(update={'assumption': 'Faster exploration.'})
        self.assertFalse(research_parameters(state, inferred)[0])

    def test_file_selection_belongs_only_to_a_source_dataset(self):
        file_id = str(uuid4())
        for key in ('protein_context_id', 'prepared_receptor_id', 'protein_dataset_id'):
            request = SessionTurnRequest(client_request_id=uuid4(), intent='auto',
                attachments={key: uuid4()}, values={'protein_file_id': file_id})
            changes = agent_turns.attachment_requests(request)
            self.assertEqual(changes[0].values, request.attachments)
            self.assertEqual([c.values for c in changes[1:]],
                             [{'protein_file_id': file_id}] if key == 'protein_dataset_id' else [])

    def test_verified_support_excludes_unchecked_cache_and_conditional_seed(self):
        state = {'assets': {'protein_context_id': 'ctx', 'optimization_seed': {'dataset_id': 'seed'}},
                 'context_spec': {'generation_reference': None,
                    'compatibility': {'models': {'surfgen': {'status': 'full'}, 'ecloudgen': {'status': 'limited'}}},
                    'capabilities': {'engine_support': {'surfgen': {'status': 'unchecked'}}}}}
        summary = method_summary(state, active_state(state))
        self.assertEqual(summary['verified'], ['ecloudgen'])
        self.assertIn('generation_reference', summary['method_needs']['delete'])
        self.assertIn('input_validation', summary['method_needs']['epso'])
        self.assertTrue(engine_options(state)['epso']['enabled'])
        self.assertNotIn('epso', available_engines(state, verified=True))
        state['context_spec']['id'] = 'other'
        self.assertFalse(available_engines(state, all_routes=True))

    def test_stale_method_controls_leave_independent_questions_intact(self):
        state = {'assets': {'protein_context_id': 'ctx'},
                 'context_spec': {'generation_reference': None, 'compatibility': {'models': {
                     'ecloudgen': {'status': 'full'}}}},
                 'workflow_preferences': {'research_requirements': {'research_paradigm': 'lead_optimization'}},
                 'pending_requirements': ['engine', 'Reference?', 'delete_edit_spec_id', 'protein_file_id',
                                          'valid_structure_selection', 'postprocessing', 'Scope?'],
                 'pending_clarification_fields': [{'requirement': 'Reference?', 'id': 'generation_reference'}]}
        intent = SemanticIntent(intent='modify_plan', changes={'research_paradigm': 'de_novo'})
        fields = agent_turns.pending_fields(state, {}, intent, None)
        self.assertEqual([f['requirement'] for f in fields], ['postprocessing', 'Scope?'])

    def test_restoration_requires_the_same_revision_proposal_and_context(self):
        count = default_count('surfgen')
        state = {'input_revision': 7, 'assets': {'protein_context_id': 'ctx'},
            'staged_edit': {'input_revision': 7, 'version': 3, 'proposal_id': 'signed'},
            'task_plan': {'state': 'awaiting_approval', 'version': 3, 'proposal_id': 'signed',
                'definition': {'stage': 'generation', 'workflow': {'generator': 'surfgen',
                    'protein_context_id': 'ctx', 'generation': {'engine': 'surfgen', 'beam_size': 321,
                                                               'num_molecules': 41}}}},
            'workflow_preferences': {'generation_source': 'agent_turn', 'generation_source_version': 3,
                'generation': {'engine': 'ecloudgen', 'noise': 0.25, 'target_num_molecules': count},
                'research_requirements': {'research_paradigm': 'de_novo', 'num_molecules': count,
                                          'postprocessing_enabled': False, 'ranking': {'top_k': 4}}}}
        original = deepcopy(state)
        intent = SemanticIntent(intent='modify_plan', changes={'engine': 'surfgen'})
        generation, requirements = research_parameters(planning_state(state), intent)
        self.assertEqual(generation, {'engine': 'surfgen', 'beam_size': 321, 'num_molecules': count})
        self.assertFalse(requirements['postprocessing_enabled'])
        self.assertEqual(requirements['ranking']['top_k'], 4)
        self.assertEqual(state, original)
        for change in ({'input_revision': 8}, {'assets': {'protein_context_id': 'other'}},
                       {'staged_edit': {**state['staged_edit'], 'proposal_id': 'other'}},
                       {'staged_edit': {**state['staged_edit'], 'version': 2}}):
            with self.subTest(change=change):
                generation, _ = research_parameters(planning_state({**state, **change}), intent)
                self.assertNotIn('beam_size', generation)

    def test_change_reopens_count_outside_new_range(self):
        state = {'assets': {'protein_context_id': 'ctx'}, 'context_spec': {'generation_reference': {'id': 'r'}},
                 'workflow_preferences': {'generation': {'engine': 'ecloudgen',
                    'target_num_molecules': COUNT_LIMITS['epso'] + 1}}}
        deps = SimpleNamespace(session_context=state, safety_assessment={'language': 'fr'})
        intent = SemanticIntent(intent='modify_plan', changes={'engine': 'epso'})
        decision = semantic_stage_request(deps, intent, 'Change method')
        self.assertEqual(decision.missing_requirements, ['num_molecules'])
        self.assertIn('Choose a new molecule count', decision.message)
        self.assertIsNone(decision.task_plan)


class MethodTurns(TurnCase):
    def test_engine_form_reopens_only_inherited_out_of_range_count(self):
        amount = COUNT_LIMITS['epso'] + 1
        self.task.workflow_preferences['research_requirements'] = {
            'research_paradigm': 'lead_optimization', 'num_molecules': amount}
        self.session.pending_requirements = ['engine', 'generation_reference']
        self.context_spec = {'generation_reference': {'id': 'r'},
                             'compatibility': {'models': {'epso': {'status': 'full'}}}}
        source = uuid4()
        state = {**self.snapshot(), 'pending_clarification_turn_id': str(source)}
        submission = ClarificationSubmission(source_turn_id=source, input_revision=self.session.input_revision,
                                             task_plan_version=0, answers={'engine': 'epso'})
        with self.assertRaises(WorkflowError):
            resolve_submission(submission.model_copy(update={'answers': {'engine': 'epso', 'count': amount}}),
                               {**state, 'pending_requirements': ['engine', 'count']})
        turn = SimpleNamespace(id=uuid4(), client_request_id=uuid4(), audit={}, request={},
                               session_id=self.session.id, research_task_id=self.task.id)
        self.turns[turn.id] = turn
        agent_turns.save_clarification(self.db, self.session, self.task, turn, state,
                                       resolve_submission(submission, state), 'zh')
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertEqual(self.task.workflow_preferences['generation'], {'engine': 'epso'})
        self.assertFalse(self.proposals)

    async def test_router_sees_across_routes_while_controls_stay_scoped(self):
        self.draft('epso', count=37)
        self.context_spec = {'generation_reference': None, 'compatibility': {'models': {
            'surfgen': {'status': 'full'}, 'ecloudgen': {'status': 'limited'}}}}
        self.session.pending_requirements = ['generation_reference']
        self.assertEqual(set(engine_options(self.snapshot())), {'epso', 'delete'})
        from backend.agent.context import compact_session
        context = compact_session(self.snapshot())
        self.assertEqual(context['method_switches'], {'surfgen': 'full', 'ecloudgen': 'limited'})
        self.assertEqual(set(context['engine_options']), {'epso', 'delete'})
        calls = self.replace(session_chat, 'run_agent', wraps=session_chat.run_agent)
        turn = await self.send('改为从头设计', 'modify_plan', changes={'research_paradigm': 'de_novo'})
        router, = [c for c in calls.await_args_list if c.kwargs['stage'] == 'semantic_intent']
        summary = json.loads(router.args[1])
        self.assertEqual(summary['engine'], 'epso')
        self.assertCountEqual(summary['verified'], ['surfgen', 'ecloudgen'])
        self.assertCountEqual(summary['available'], summary['verified'])
        self.assertEqual(turn.response['missing_requirements'], ['engine'])
        self.assertEqual(set(engine_options(self.snapshot())), {'surfgen', 'ecloudgen'})
        self.assertEqual(self.session.assets, {'protein_context_id': self.context})
        self.answer.assert_not_called()

    async def test_only_unfinished_round_trip_restores_signed_settings(self):
        self.draft(count=31)
        await self.send('beam_size=317', 'modify_plan', generation={'beam_size': 317})
        signed = deepcopy(self.task.task_plan)
        await self.send('暂时改用 ECloudGen，数量改成 52 个', 'modify_plan', edit_mode='hold',
                        changes={'engine': 'ecloudgen', 'num_molecules': 52})
        self.assertEqual(self.task.task_plan, signed)
        self.assertNotIn('beam_size', self.task.workflow_preferences['generation'])
        await self.send('切回 SurfGen', 'modify_plan', changes={'engine': 'surfgen'})
        self.assertEqual(self.task.workflow_preferences['generation']['beam_size'], 317)
        await self.send('结束编辑并出方案', 'modify_plan', edit_mode='finish')
        generation = self.task.task_plan['definition']['workflow']['generation']
        self.assertEqual((generation['beam_size'], generation['num_molecules']), (317, 52))
        await self.send('改用 ECloudGen', 'modify_plan', changes={'engine': 'ecloudgen'})
        await self.send('改用 SurfGen', 'modify_plan', changes={'engine': 'surfgen'})
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['beam_size'], 500)
        self.assertEqual(sum(p.status == 'pending' for p in self.proposals), 1)
        self.answer.assert_not_called()
