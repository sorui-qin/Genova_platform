"""Offline regression tests for requested settings omitted from a plan preview."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from pydantic import ValidationError

from backend.agent.session_schemas import SemanticIntent, SessionDecision
from backend.services import agent_sessions, agent_turns, task_plans
from backend.services.workflows import WorkflowError
from tests import TurnCase


class UnresolvedEdits(TurnCase):
    mock_language = 'en'
    question = 'How many ranked results should be retained?'
    note = 'The requested retention limit is deferred.'

    async def incomplete_edit(self):
        self.original = deepcopy(self.draft(count=35))
        message = 'Generate 62 molecules and limit the ranked results. I will give the limit later.'
        turn = await self.send(message, 'modify_plan', changes={'num_molecules': 62},
            requires_planning=True, ambiguities=[self.note],
            unresolved_parameters=[{'id': 'text', 'question': self.question}],
            primary={'operation': 'plan', 'command_evidence': message, 'message': 'Review the draft.',
                     'generation_request': {'engine': 'surfgen', 'num_molecules': 62}})
        self.parser.assert_awaited_once()
        self.answer.assert_awaited_once()
        self.assertEqual(turn.status, 'needs_input')
        self.assertEqual(turn.response['clarification_fields'], [
            {'id': 'text', 'type': 'text', 'requirement': self.question}])
        self.assertNotIn(self.note, str(turn.response))
        self.assertNotIn('proposal_id', turn.response)
        self.assertIsNone(turn.response.get('task_plan'))
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(len(self.proposals), 1)
        self.assertEqual(agent_sessions.pending_edit(self.db, self.session, self.task)['settings']['count'], 62)
        with self.assertRaises(WorkflowError) as blocked:
            task_plans.approve(self.db, self.session, self.proposals[0])
        self.assertEqual(blocked.exception.code, 'PENDING_EDIT')
        return turn

    async def test_only_the_answer_completes_the_revised_edit(self):
        await self.incomplete_edit()
        revised = await self.send('Set the count to 74', 'modify_plan', changes={'num_molecules': 74})
        self.assertEqual(revised.response['missing_requirements'], [self.question])
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(len(self.proposals), 1)
        final = await self.send('Retain the best eight results.', 'supply_info', target=self.question,
                                answers_pending_question=True, changes={'top_k': 8})
        self.assertEqual(final.status, 'completed')
        self.assertFalse(self.session.pending_requirements)
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['num_molecules'], 74)
        self.assertEqual(workflow['selection']['top_k'], 8)

    async def test_interruption_and_relabelled_question_do_not_reopen_a_settled_method(self):
        first = await self.incomplete_edit()
        await self.send('What does ranking affect?', 'consultation',
                        primary={'message': 'Ranking determines the order of results.'})
        revised = await self.send('Change the count to 83.', 'modify_plan', changes={'num_molecules': 83},
            unresolved_parameters=[{'id': 'engine', 'question': 'What retention limit should be used?'}])
        self.assertEqual(revised.response['clarification_fields'], first.response['clarification_fields'])
        self.assertEqual(self.session.pending_requirements, [self.question])
        edit = agent_sessions.pending_edit(self.db, self.session, self.task)
        self.assertEqual(edit['settings']['count'], 83)
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(len(self.proposals), 1)

    async def test_planner_echo_does_not_hide_an_independent_new_question(self):
        await self.incomplete_edit()
        extra = 'Which property limits should be applied?'
        turn = await self.send('Adjust the quantity and let me specify property limits later.', 'modify_plan',
            changes={'num_molecules': 67}, requires_planning=True,
            unresolved_parameters=[{'id': 'engine', 'question': 'How many results should be kept?'},
                                   {'id': 'text', 'question': extra}],
            primary={'message': extra, 'missing_requirements': ['generator']})
        self.assertEqual(turn.response['missing_requirements'], [self.question, extra])
        self.assertEqual(self.task.task_plan, self.original)

    async def test_explicit_reselection_keeps_the_original_question_open(self):
        await self.incomplete_edit()
        turn = await self.send('Let me choose the generation method again.', 'modify_plan',
            reselect=['engine'], unresolved_parameters=[{'id': 'engine', 'question': 'Which method?'}])
        self.assertEqual(turn.response['missing_requirements'], [self.question, 'engine'])
        self.assertEqual(self.task.task_plan, self.original)

    async def test_explicit_discard_restores_the_signed_settings(self):
        source = await self.incomplete_edit()
        origin = self.proposals[0].turn_id
        self.turns[origin] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        discard = SimpleNamespace(request={'interface_language': 'en'}, audit={})
        agent_sessions.discard_edit(self.db, self.session, self.task, discard, source.id)
        self.assertFalse(self.session.pending_requirements)
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 35)
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])

    async def test_explanatory_doubt_does_not_block_a_specified_method(self):
        self.draft()
        message = 'Switch to ECloudGen and explain the output.'
        turn = await self.send(message, 'modify_plan', changes={'engine': 'ecloudgen'},
            ambiguities=['The relative quality of future results is unknown.'], explanation_requested=True,
            requires_planning=True,
            primary={'operation': 'plan', 'command_evidence': message,
                     'generation_request': {'engine': 'ecloudgen'},
                     'message': 'The output contains two-dimensional molecules.'})
        self.assertEqual(turn.status, 'completed')
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generator'], 'ecloudgen')

    async def test_switch_without_method_asks_only_for_the_method(self):
        self.draft('epso')
        turn = await self.send('Switch to de novo design.', 'modify_plan',
            changes={'research_paradigm': 'de_novo'}, ambiguities=['Old options may no longer apply.'],
            requires_planning=True,
            primary={'message': 'Choose a method.', 'missing_requirements': ['engine', 'Clear old settings?'],
                     'clarification_fields': [{'id': 'text', 'requirement': 'Clear old settings?'}]})
        self.assertEqual(turn.response['missing_requirements'], ['engine'])

    async def test_method_switch_keeps_independent_requested_and_pending_questions(self):
        self.draft('epso')
        previous = 'Which ranking metric should be used?'
        self.session.pending_requirements = [previous]
        turn = await self.send('Switch to de novo design and let me set the retention limit later.',
            'modify_plan', changes={'research_paradigm': 'de_novo'}, requires_planning=True,
            unresolved_parameters=[{'id': 'text', 'question': self.question}],
            primary={'message': 'Choose a method.', 'missing_requirements': ['engine', 'Reset options?', self.question],
                     'clarification_fields': [{'id': 'text', 'requirement': label}
                                              for label in ('Reset options?', self.question)]})
        self.assertEqual(turn.response['missing_requirements'], [previous, 'engine', self.question])

    async def test_direct_edit_asks_for_the_missing_control_without_a_planner(self):
        original = deepcopy(self.draft())
        turn = await self.send('Generate 45 molecules and let me choose whether to dock.', 'modify_plan',
            changes={'num_molecules': 45},
            unresolved_parameters=[{'id': 'postprocessing', 'question': 'Should docking be enabled?'}])
        self.answer.assert_not_called()
        self.assertEqual(turn.response['clarification_fields'], [
            {'id': 'postprocessing', 'type': 'confirmation', 'requirement': 'postprocessing'}])
        self.assertEqual(self.task.task_plan, original)
        self.assertTrue(task_plans.edit_binding(self.task))


class PendingParameters(unittest.TestCase):
    def test_incompatible_method_and_previously_issued_control_stay_open(self):
        state = {'pending_requirements': ['Which limits?'],
                 'workflow_preferences': {'generation': {'engine': 'surfgen', 'num_molecules': 30}},
                 'context_spec': {'compatibility': {'models': {'surfgen': {'status': 'incompatible'},
                                                               'ecloudgen': {'status': 'full'}}}}}
        intent = SemanticIntent(intent='modify_plan', changes={'num_molecules': 48},
            unresolved_parameters=[{'id': 'engine', 'question': 'Which method?'}])
        fields = agent_turns.pending_fields(state, {}, intent, None)
        self.assertEqual([f['id'] for f in fields], ['text', 'engine'])
        state.update(pending_requirements=['Which limits?', 'Which method?'],
                     pending_clarification_fields=[{'id': 'engine', 'requirement': 'Which method?'}],
                     context_spec={})
        answer = SemanticIntent(intent='supply_info', answers_pending_question=True, target='Which limits?')
        preview = SessionDecision(message='Review.', generation_request={'engine': 'surfgen'})
        self.assertEqual(agent_turns.pending_fields(state, {}, answer, preview), [
            {'id': 'engine', 'type': 'engine', 'requirement': 'Which method?'}])

    def test_sparse_intent_and_method_menu_contract(self):
        self.assertTrue(SemanticIntent.model_validate({'intent': 'consultation'}).read_only)
        item = {'id': 'engine', 'question': 'Which method should be used?'}
        payload = {'intent': 'modify_plan', 'changes': {'num_molecules': 48},
                   'explanation_requested': True, 'unresolved_parameters': [item]}
        intent = SemanticIntent.model_validate(payload)
        self.assertFalse(intent.read_only)
        self.assertFalse(intent.requires_planning)
        self.assertEqual(intent.model_dump(exclude_unset=True), payload)
        self.assertEqual([f['id'] for f in agent_turns.pending_fields({}, {}, intent, None)], ['engine'])
        with self.assertRaises(ValidationError):
            SemanticIntent.model_validate({**payload, 'type': 'edit'})
        for extra in ({'type': 'menu'}, {'id': None}, {'question': ' '}, {'question': None}):
            with self.subTest(extra=extra), self.assertRaises(ValidationError):
                SemanticIntent.model_validate({**payload, 'unresolved_parameters': [{**item, **extra}]})

    def test_planner_defaults_and_aliases_cannot_resolve_a_requested_count(self):
        semantic = SemanticIntent(intent='modify_plan', unresolved_parameters=[
            {'id': 'num_molecules', 'question': 'How many molecules?'}])
        decision = SessionDecision(message='Review.', generation_request={'engine': 'surfgen', 'num_molecules': 30})
        fields = agent_turns.pending_fields({}, {'missing_requirements': ['count']}, semantic, decision)
        self.assertEqual(fields, [{'requirement': 'count', 'id': 'num_molecules', 'type': 'count'}])
