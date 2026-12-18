"""Offline invariants for session controls and attachment persistence."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from backend.agent.clarification import engine_options, resolve_submission
from backend.agent.research_safety import action_clearance
from backend.agent.session_schemas import ClarificationSubmission, SemanticIntent, SessionTurnRequest
from backend.services import agent_sessions, agent_turns
from backend.services.agent_sessions import snapshot
from backend.services.workflows import WorkflowError
from genova_runtime.epso_objectives import AFFINITY_COUNT_LIMIT, AFFINITY_METRIC
from genova_runtime.generation_settings import COUNT_LIMITS
from tests import TurnCase


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.source = uuid4()
        self.state = {
            'input_revision': 2, 'task_plan_version': 3, 'pending_clarification_turn_id': str(self.source),
            'pending_requirements': ['engine', 'count', 'confirmation'],
            'workflow_preferences': {'research_requirements': {'research_paradigm': 'lead_optimization'}},
            'context_spec': {'compatibility': {'models': {
                'epso': {'status': 'limited', 'reason': 'Partial coverage'},
                'delete': {'status': 'incompatible'}, 'surfgen': {'status': 'full'}}}},
        }

    def submit(self, **answers):
        request = ClarificationSubmission(source_turn_id=self.source, input_revision=2,
                                         task_plan_version=3, answers=answers)
        return resolve_submission(request, self.state)

    def test_only_visible_compatible_choices_and_independent_seed(self):
        options = engine_options(self.state)
        self.assertEqual(set(options), {'delete', 'epso'})
        self.assertEqual(options['epso']['reason_code'], 'limited')
        self.assertNotEqual(options['epso']['reason'], 'Partial coverage')
        self.assertTrue(options['epso']['enabled'])
        self.assertFalse(options['delete']['enabled'])
        for engine in ('delete', 'surfgen'):
            with self.subTest(engine=engine), self.assertRaises(WorkflowError):
                self.submit(engine=engine)
        self.state['context_spec']['compatibility']['models'].pop('epso')
        self.assertEqual(engine_options(self.state)['epso']['status'], 'unknown')
        with self.assertRaises(WorkflowError):
            self.submit(engine='epso')
        self.state['assets'] = {'ligand_dataset_id': str(uuid4())}
        self.assertEqual(self.submit(engine='epso')['remaining'], ['count', 'confirmation'])

    def test_option_reasons_never_expose_validation_diagnostics(self):
        models = self.state['context_spec']['compatibility']['models']
        diagnostic = 'Traceback (most recent call last)\nRuntimeError: /private/tools/check --input /data/raw'
        for status, code, enabled in (
            ('failed', 'unavailable', False), ('incompatible', 'unavailable', False),
            ('limited', 'limited', True), ('unchecked', 'unknown', False), ('full', None, True),
        ):
            with self.subTest(status=status):
                models['epso'] = {'status': status, 'reason': diagnostic, 'error': diagnostic,
                                  'reason_code': diagnostic, 'model_scope': {'reason': diagnostic}}
                before = deepcopy(self.state)
                option = engine_options(self.state)['epso']
                self.assertEqual(self.state, before)
                self.assertEqual(option.get('reason_code'), code)
                self.assertEqual(option['enabled'], enabled)
                self.assertEqual(bool(option.get('reason')), code is not None)
                self.assertNotIn('Traceback', str(option))
                models['epso'] = {'status': status}
                self.assertEqual(engine_options(self.state)['epso'], option)

        self.state['context_spec']['generation_reference'] = None
        self.state['assets'] = {'optimization_seed': {'dataset_id': str(uuid4())}}
        options = engine_options(self.state)
        self.assertEqual(options['delete']['reason_code'], 'reference_required')
        self.assertFalse(options['delete']['enabled'])
        self.assertEqual(options['epso']['reason_code'], 'independent_seed')
        self.assertTrue(options['epso']['enabled'])

    def test_pending_edit_limits_are_order_independent_and_do_not_mutate_signed_plan(self):
        self.state['task_plan'] = {'state': 'awaiting_approval', 'version': 3, 'definition': {
            'workflow': {'generator': 'delete', 'generation': {'engine': 'delete', 'num_molecules': 30}}}}
        self.state['context_spec']['compatibility']['models']['delete']['status'] = 'full'
        self.state['workflow_preferences'].update(generation_source='agent_turn', generation_source_version=3,
            generation={'engine': 'epso', 'objectives': [{'metric': AFFINITY_METRIC}]})
        before = deepcopy(self.state)
        self.assertEqual(engine_options(self.state)['epso']['max'], AFFINITY_COUNT_LIMIT)
        for answers in ({'count': AFFINITY_COUNT_LIMIT + 1}, {'count': AFFINITY_COUNT_LIMIT + 1, 'engine': 'epso'}):
            with self.assertRaisesRegex(WorkflowError, 'num_molecules'):
                self.submit(**answers)
        self.assertEqual(self.submit(count=COUNT_LIMITS['delete'], engine='delete')['remaining'], ['confirmation'])
        self.assertEqual(before, self.state)


class SessionControls(TurnCase):
    mock_language = 'en'

    def test_only_public_snapshot_expands_controls(self):
        self.session.pending_requirements = ['engine', 'count', 'confirmation']
        self.task.workflow_preferences['research_requirements'] = {'research_paradigm': 'de_novo'}
        context = SimpleNamespace(id=self.context, meta={}, name='test', status='ready')
        self.replace(agent_sessions, 'get_owned_dataset', return_value=context)
        self.replace(agent_sessions, '_session_presentation', return_value={'drafts': [], 'active_round_id': None})
        self.replace('backend.agent.user_settings', 'list_work_preferences', return_value=[])
        self.replace('backend.workflows.commands', 'design', return_value=SimpleNamespace(
            id=self.session.id, revision=1, assets=self.session.assets, values={}, provenance='verified'))
        public = snapshot(self.db, self.session)
        model = snapshot(self.db, self.session, model_view=True)
        self.assertEqual(set(public['engine_options']), {'surfgen', 'ecloudgen'})
        for field in public['pending_clarification_fields'][:2]:
            self.assertEqual(field['engines'], public['engine_options'])
            self.assertEqual(field['min'], 1)
            self.assertEqual(field['max'], max(item['max'] for item in field['engines'].values()))
        self.assertNotIn('engines', public['pending_clarification_fields'][2])
        self.assertNotIn('engine_options', model)
        self.assertTrue(all('engines' not in field for field in model['pending_clarification_fields']))

    async def test_first_consultation_keeps_context_for_next_turn_without_action_clearance(self):
        self.session.assets, self.session.phase, self.session.input_revision = {}, 'awaiting_upload', 0
        self.task.state, self.task.assessment, self.task.revision = 'unassessed', {}, 0
        self.answer_only = True
        ready = self.replace('backend.services.jobs', 'validate_protein_context_ready')
        turn = await self.send('Explain this structure.', attachments={'protein_context_id': self.context})
        ready.assert_called_once()
        self.assertEqual(turn.response['attachment_mode'], 'bound')
        self.assertTrue(turn.response['attachment_saved'])
        self.assertEqual(self.session.input_revision, 1)
        self.assertFalse(turn.response.get('missing_requirements'))
        self.assertFalse(action_clearance(self.task))
        await self.send('What inputs are available?')
        self.assertEqual(self.answer.call_args.args[3]['assets'], {'protein_context_id': self.context})
        self.assertFalse(action_clearance(self.task))
        self.assertFalse(self.proposals)
        self.execute.assert_not_called()

    async def test_explicit_preview_on_empty_session_never_binds(self):
        self.session.assets, self.session.phase, self.session.input_revision = {}, 'awaiting_upload', 0
        turn = await self.send('Inspect without saving.', ui='ask', attachments={'protein_dataset_id': uuid4()})
        self.assertEqual(turn.response['attachment_mode'], 'preview')
        self.assertEqual(turn.response['input_revision'], 0)
        self.assertFalse(self.session.assets)
        self.bind.assert_not_called()
        self.execute.assert_not_called()

    async def test_ligand_alone_protects_the_binding_and_preview_cannot_answer_a_question(self):
        self.session.assets = {'ligand_dataset_id': str(uuid4())}
        self.session.pending_requirements = ['protein_dataset_id', 'count']
        before = deepcopy(self.session.assets)
        upload = {'protein_dataset_id': uuid4()}
        turn = await self.send('Inspect this file.', attachments=upload)
        self.assertEqual(turn.response['attachment_mode'], 'preview')
        self.assertFalse(turn.response['attachment_saved'])
        self.assertEqual(self.session.assets, before)
        self.assertEqual(self.session.input_revision, 1)
        self.assertEqual(self.session.pending_requirements, ['protein_dataset_id', 'count'])
        self.bind.assert_not_called()
        request = SessionTurnRequest(client_request_id=uuid4(), intent='auto', attachments=upload)
        semantic = SemanticIntent(intent='supply_info', answers_pending_question=True)
        safety = {'decision': 'allow', 'task_state': 'allowed'}
        self.assertTrue(agent_turns.permits_changes(request, semantic, safety, self.snapshot()))
        request.attachment_mode = 'preview'
        self.assertFalse(agent_turns.permits_changes(request, semantic, safety, self.snapshot()))
