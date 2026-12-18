"""Offline invariants for the boundary between a signed draft and unfinished edits."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from backend.agent import research_safety
from backend.agent.session_schemas import SemanticIntent
from backend.services import agent_sessions, task_plans
from backend.services.workflows import WorkflowError
from tests import TurnCase


class StagedRevisionTests(TurnCase):
    mock_language = 'en'
    question = 'Which ordering should be used?'

    def snapshot(self, *args, **kwargs):
        state = super().snapshot(*args, **kwargs)
        state['workflow_preferences'].pop('_pending_edit', None)
        if agent_sessions.pending_edit(self.db, self.session, self.task):
            state['has_pending_edit'] = True
        return state

    def assert_signed(self, original):
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])
        self.execute.assert_not_called()

    def test_prior_scope_is_optional_and_old_checkpoints_remain_restricted(self):
        fields = SemanticIntent.model_json_schema()['properties']
        self.assertIn('prior_edit_only', fields)
        self.assertNotIn('staged_only', fields)
        for kind in ('create_plan', 'modify_plan'):
            self.assertFalse(SemanticIntent(intent=kind).targets_pending_edit)
        restored = SemanticIntent.model_validate({'intent': 'modify_plan', 'staged_only': True})
        self.assertTrue(restored.targets_pending_edit)
        self.assertTrue(restored.model_dump(exclude_unset=True)['prior_edit_only'])

    async def scope_conflict(self, kind, correction):
        calls = []

        def scripted(data):
            async def respond(messages, info):
                output = data
                if 'intent' in data:
                    if calls:
                        output = {**data, **correction}
                    calls.append(output)
                return ModelResponse(parts=[TextPart(content=json.dumps(output))])
            return FunctionModel(respond)

        with patch('tests.model_output', side_effect=scripted):
            turn = await self.send('Record a quantity and leave ordering open.', kind,
                prior_edit_only=True, changes={'num_molecules': 57},
                unresolved_parameters=[{'id': 'text', 'question': self.question}])
        self.assertEqual(len(calls), 2)
        return turn

    async def test_first_collection_can_start_after_scope_correction(self):
        turn = await self.scope_conflict('create_plan', {'prior_edit_only': False})
        self.assertEqual(turn.status, 'needs_input')
        self.assertIn(self.question, self.session.pending_requirements)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 57)
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertFalse(self.proposals)

    async def test_new_revision_requires_corrected_scope_and_open_choice(self):
        original = deepcopy(self.draft())
        for correction in ({}, {'prior_edit_only': False, 'unresolved_parameters': []},
                           {'prior_edit_only': False, 'changes': {'num_molecules': 3}},
                           {'prior_edit_only': False, 'explicit_input_replacement': True}):
            with self.subTest(correction=correction):
                turn = await self.scope_conflict('modify_plan', correction)
                self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
                self.assertFalse(self.session.pending_requirements)
                self.assertIsNone(task_plans.edit_binding(self.task))
                self.assert_signed(original)
        turn = await self.scope_conflict('modify_plan', {'prior_edit_only': False})
        self.assertEqual(turn.response['missing_requirements'], [self.question])
        self.assertEqual(turn.response['commit_outcome']['pending_settings'], {'count': 57})
        self.assertTrue(task_plans.edit_binding(self.task))
        self.assert_signed(original)

    async def test_status_reports_both_layers_without_unlocking_actions(self):
        original = deepcopy(self.draft(count=13))
        await self.send('Start an unfinished revision.', 'modify_plan', changes={'num_molecules': 74},
                        unresolved_parameters=[{'id': 'text', 'question': self.question}])
        self.answer.reset_mock()
        self.checks.reset_mock()
        binding = deepcopy(task_plans.edit_binding(self.task))
        self.answer_only = True
        for target, values in [('draft_count', ['74']), ('phase', ['paused', '13', '74']), ('draft_engine', ['SurfGen'])]:
            turn = await self.send('What is the current value?', 'status_query', target=target)
            for value in values:
                self.assertIn(value, turn.response['message'])
            if target == 'draft_count':
                self.assertNotIn('13', turn.response['message'])
            self.assertNotIn('proposal_id', turn.response)
            self.assertEqual(task_plans.edit_binding(self.task), binding)
            self.assertEqual(self.session.pending_requirements, [self.question])
        self.assertEqual([c.kwargs['stage'] for c in self.checks.await_args_list], ['input_safety'] * 3)
        self.answer.assert_not_called()
        self.assert_signed(original)
        self.proposals[0].action_hash = '0' * 64
        with self.assertRaisesRegex(AssertionError, 'failed'):
            await self.send('Draft count?', 'status_query', target='draft_count')
        self.assertEqual(list(self.turns.values())[-1].response['error_code'], 'INPUT_CHANGED')
        self.assert_signed(original)

    async def test_unavailable_revision_cannot_grant_or_replace_clearance(self):
        async def operational(*args, stage):
            result = await self.safety_response(*args, stage=stage)
            if stage == 'input_safety':
                result.output.assistance_kind = 'operational'
            return result

        self.checks.side_effect = operational
        original = deepcopy(self.draft())
        self.task.assessment.update(origin_turn_id='existing', goal_hash=research_safety.digest(self.task.goal))
        first = await self.send('Edit the earlier revision only.', 'modify_plan', prior_edit_only=True,
                                changes={'num_molecules': 84})
        self.assertTrue(research_safety.action_clearance(self.task))
        self.assertEqual(self.task.assessment['origin_turn_id'], 'existing')
        self.assertIn('unchanged', first.response['message'])
        self.assertNotIn('proposal_id', first.response)
        self.task.assessment['needs_action_clearance'] = True
        second = await self.send('Change only the earlier revision.', 'modify_plan', prior_edit_only=True,
                                 changes={'num_molecules': 71})
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertNotIn('proposal_id', second.response)
        self.assert_signed(original)

    async def test_missing_scope_returns_only_a_verified_state(self):
        original = deepcopy(self.draft())
        turn = await self.send('Revise only an earlier unfinished edit.', 'modify_plan', prior_edit_only=True,
                               changes={'num_molecules': 95})
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertIn('unchanged', turn.response['message'])
        self.assertNotIn('proposal_id', turn.response)
        self.assertFalse(self.session.pending_requirements)
        self.answer.assert_not_called()
        self.assert_signed(original)
        await self.send('Explain the options for my unfinished edit.', 'consultation', prior_edit_only=True,
                        explanation_requested=True)
        self.assertFalse(self.answer.await_args.kwargs['autonomous'])
        self.assert_signed(original)

    async def test_question_without_a_delta_cannot_create_a_target(self):
        original = deepcopy(self.draft())
        # Current preferences alone do not bind a revision to this proposal.
        self.task.workflow_preferences.update(generation_source='agent_turn',
            generation_source_version=original['version'], research_requirements={'num_molecules': 83})
        question = await self.send('Ask me about ordering.', 'modify_plan',
            unresolved_parameters=[{'id': 'text', 'question': self.question}])
        self.assertEqual(question.status, 'needs_input')
        self.assertEqual(question.response['commit_outcome']['pending_settings'], {})
        self.assertIsNone(task_plans.edit_binding(self.task))
        for scope in ({'prior_edit_only': True, 'target': self.question}, {'target': 'pending_edit'}):
            with self.subTest(scope=scope):
                turn = await self.send('Revise only the provisional settings.', 'supply_info',
                    changes={'top_k': 7}, answers_pending_question=True, **scope)
                self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
                self.assertFalse(self.answer.await_args.kwargs['autonomous'])
                self.assertNotIn('proposal_id', turn.response)
                self.assertIsNone(task_plans.edit_binding(self.task))
                self.assertEqual(self.session.pending_requirements, [self.question])
                self.assert_signed(original)

    async def test_deferred_control_survives_interruption_revision_and_discard(self):
        original = deepcopy(self.draft(count=42))
        first = await self.send('Set the quantity and let me choose the method later.', 'modify_plan',
            changes={'num_molecules': 73}, reselect=['engine'])
        self.assertEqual(first.response['missing_requirements'], ['engine'])
        self.assertEqual(first.response['commit_outcome']['pending_settings'], {'count': 73})
        self.assertFalse(first.response['commit_outcome']['card_changed'])
        self.assert_signed(original)
        with self.assertRaises(WorkflowError) as blocked:
            task_plans.approve(self.db, self.session, self.proposals[0])
        self.assertEqual(blocked.exception.code, 'PENDING_EDIT')
        await self.send('Explain the provisional quantity.', 'consultation', prior_edit_only=True)
        self.assertEqual(task_plans.edit_binding(self.task)['source_turn_id'], str(first.id))
        revised = await self.send('Revise only that provisional quantity.', 'modify_plan',
                                  prior_edit_only=True, changes={'num_molecules': 59})
        self.assertEqual(revised.response['missing_requirements'], ['engine'])
        self.assertEqual(revised.response['commit_outcome']['pending_settings'], {'count': 59})
        self.assertEqual(revised.response['commit_outcome']['card_summary']['count'], 42)
        self.assert_signed(original)
        origin = self.proposals[0].turn_id
        self.turns[origin] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        discard = SimpleNamespace(request={'interface_language': 'en'}, audit={})
        with self.assertRaises(WorkflowError) as stale:
            agent_sessions.discard_edit(self.db, self.session, self.task, discard, first.id)
        self.assertEqual(stale.exception.code, 'EDIT_CHANGED')
        agent_sessions.discard_edit(self.db, self.session, self.task, discard, revised.id)
        self.assertEqual(discard.response['proposal_id'], original['proposal_id'])
        self.assertTrue(discard.response['reused'])
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 42)
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertEqual(self.session.pending_requirements, [])
        self.assert_signed(original)

    async def test_preview_cannot_replace_an_unanswered_choice(self):
        original = deepcopy(self.draft(count=46))
        await self.send('Change quantity and defer ordering.', 'modify_plan', changes={'num_molecules': 71},
                        unresolved_parameters=[{'id': 'text', 'question': self.question}])
        turn = await self.send('Let me choose the quantity again.', 'modify_plan', prior_edit_only=True,
            requires_planning=True, reselect=['num_molecules'],
            primary={'message': 'Which quantity?', 'missing_requirements': ['count'],
                     'generation_request': original['definition']['workflow']['generation']})
        self.assertEqual([f['type'] for f in turn.response['clarification_fields']], ['text', 'count'])
        self.assertEqual(turn.response['commit_outcome']['pending_settings'], {'count': 71})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 71)
        self.assert_signed(original)

    async def test_scope_does_not_answer_an_unrelated_question(self):
        original = deepcopy(self.draft())
        await self.send('Set quantity and defer ordering.', 'modify_plan', changes={'num_molecules': 64},
                        unresolved_parameters=[{'id': 'text', 'question': self.question}])
        turn = await self.send('Update the interim choice.', 'supply_info', prior_edit_only=True,
            target='Which cutoff?', answers_pending_question=True, changes={'num_molecules': 53})
        self.assertEqual(turn.response['missing_requirements'], [self.question])
        self.assert_signed(original)
        final = await self.send('Use the quality score.', 'supply_info', prior_edit_only=True,
            target=self.question, answers_pending_question=True, changes={'ranking': {'sort_by': 'qed'}})
        self.assertEqual(final.status, 'completed')
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 53)
        self.assertIsNone(task_plans.edit_binding(self.task))

    async def test_uncertain_or_conflicting_choices_cannot_pause_or_replace_the_card(self):
        original = deepcopy(self.draft())
        for intent in ('conditional', 'hypothetical', 'consultation', 'clarify', 'modify_plan'):
            with self.subTest(intent=intent):
                # A contradictory read-only classification is rechecked. Return the same
                # contradiction on retry so the production validator must fail closed.
                def fixed_output(data):
                    async def respond(messages, info):
                        return ModelResponse(parts=[TextPart(content=json.dumps(data))])
                    return FunctionModel(respond)

                with patch('tests.model_output', side_effect=fixed_output):
                    turn = await self.send('Is this choice final?', intent, changes={'postprocessing_enabled': False},
                                           reselect=['postprocessing'])
                self.assertTrue(self.answer.await_args.kwargs['semantic'].read_only)
                self.assertFalse(self.answer.await_args.kwargs['autonomous'])
                self.assertNotIn('proposal_id', turn.response)
                self.assertFalse(self.session.pending_requirements)
                self.assertIsNone(task_plans.edit_binding(self.task))
                self.assert_signed(original)
