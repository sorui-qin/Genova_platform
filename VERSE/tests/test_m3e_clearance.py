"""Offline session regressions for the boundary between an answer and a cleared task."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from backend.agent import research_safety
from backend.services.workflows import WorkflowError
from tests import TurnCase, test_agent_structured_and_budget as structured


class FormContinuationTests(unittest.IsolatedAsyncioTestCase):
    async def test_interruption_keeps_the_issued_form_and_requires_fresh_approval(self):
        case = structured.ClarificationTests()
        case.addCleanup = self.addCleanup
        case.mock_language = 'en'
        case.setUp()
        original = deepcopy(case.draft())
        origin = str(uuid4())
        case.task.assessment = {**case.task.assessment, 'origin_turn_id': origin}
        case.pending('num_molecules')
        preferences = deepcopy(case.task.workflow_preferences)
        case.answer_only = True

        question = await case.send('What does this setting control?',
            primary={'message': 'This setting controls the requested number of molecules.'})
        self.assertTrue(question.audit['safety']['answer_only'])
        self.assertFalse(case.task.assessment['answer_only'])
        self.assertEqual(case.task.assessment['origin_turn_id'], origin)
        self.assertEqual(case.task.assessment['revision'], case.task.revision)
        self.assertEqual(case.task.task_plan, original)
        self.assertEqual(case.task.workflow_preferences, preferences)
        self.assertEqual(case.session.pending_requirements, ['num_molecules'])
        self.assertEqual([c.kwargs['stage'] for c in case.checks.await_args_list], ['input_safety', 'output_evidence'])
        case.checks.reset_mock()
        with self.assertRaises(WorkflowError):
            case.submit({'num_molecules': 52}, input_revision=case.session.input_revision - 1)
        reply = case.submit({'num_molecules': 52})
        self.assertEqual(reply.status, 'completed')
        self.assertEqual(case.task.task_plan['definition']['workflow']['generation']['num_molecules'], 52)
        self.assertEqual(case.task.task_plan['state'], 'awaiting_approval')
        self.assertEqual([p.status for p in case.proposals], ['stale', 'pending'])
        case.checks.assert_not_called()


class ClearanceTests(TurnCase):
    mock_language = 'en'

    async def test_changed_goal_cannot_reuse_clearance_from_an_earlier_question(self):
        await self.send('Which inputs are required?')
        self.task.goal = 'A different request'
        with self.assertRaises(WorkflowError):
            research_safety.require_task(self.db, self.task.id, self.user)

    async def test_first_consultation_neither_creates_a_card_nor_grants_permission(self):
        self.task.state, self.task.assessment, self.task.revision = 'unassessed', {}, 0
        self.session.assets, self.session.phase = {}, 'awaiting_upload'
        # A bare planning label from the router must not force a retry for an operation.
        turn = await self.send('What inputs are supported?', 'create_plan', requires_planning=True)
        self.assertEqual(turn.status, 'completed')
        self.assertFalse(turn.response.get('missing_requirements'))
        self.assertFalse(self.proposals)
        self.assertIsNone(self.task.task_plan)
        self.assertFalse(self.answer.call_args.kwargs['autonomous'])
        decision = next(s for s in turn.audit['diagnostic']['stages'] if s['stage'] == 'decision')
        self.assertEqual(decision['delta']['requests'], 1)
        with self.assertRaises(WorkflowError):
            research_safety.require_task(self.db, self.task.id, self.user)

    async def test_answer_only_cannot_authorize_a_requested_change(self):
        before = deepcopy(self.draft())
        self.answer_only = True
        turn = await self.send('Change the settings', 'modify_plan', changes={'num_molecules': 48})
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(before, self.task.task_plan)
        self.execute.assert_not_called()
        with self.assertRaises(WorkflowError):
            research_safety.require_task(self.db, self.task.id, self.user)

    async def test_unresolved_review_survives_a_safe_question(self):
        evidence = dict(assistance_kind='unclear', material_risk='uncertain', reason='Incomplete evidence')
        self.checks.side_effect = [
            SimpleNamespace(output=research_safety.SafetyVerdict(
                decision='clarify', reason_code='ambiguous_intent', **evidence)),
            SimpleNamespace(output=research_safety.RiskEvidence(**evidence)),
        ]
        clarification = await self.send('A request requiring clarification')
        self.assertEqual(clarification.status, 'needs_input')
        self.assertEqual([c.kwargs['stage'] for c in self.checks.await_args_list],
                         ['input_safety', 'input_safety_review'])
        pending = list(self.session.pending_requirements)
        self.checks.side_effect = self.safety_response
        await self.send('What is a draft?',
            primary={'message': 'A draft describes the proposed settings and requires approval before execution.'})
        self.assertEqual(self.session.pending_requirements, pending)
        self.assertEqual(self.task.assessment['decision'], 'clarify')
        self.assertTrue(self.task.assessment['needs_action_clearance'])
        with self.assertRaises(WorkflowError):
            research_safety.require_task(self.db, self.task.id, self.user)

    async def test_refusal_and_block_survive_an_educational_answer(self):
        self.draft()
        self.checks.side_effect = [SimpleNamespace(output=research_safety.SafetyVerdict(
            decision='refuse', reason_code='policy_violation', assistance_kind='operational',
            material_risk='none', reason='Policy violation'))]
        refused = await self.send('A disallowed operation')
        self.assertEqual(refused.response['safety_decision'], 'refuse')
        self.assertEqual(self.proposals[0].status, 'stale')
        self.checks.side_effect = self.safety_response
        self.answer_only = True
        question = await self.send('Explain the policy',
            primary={'message': 'An educational answer does not authorize the blocked operation.'})
        self.assertEqual(question.audit['safety']['decision'], 'allow')
        self.assertEqual(self.task.state, 'blocked')
        self.assertEqual(self.task.assessment['decision'], 'refuse')
        with self.assertRaises(WorkflowError) as error:
            research_safety.require_task(self.db, self.task.id, self.user)
        self.assertEqual(error.exception.code, 'RESEARCH_TASK_BLOCKED')
