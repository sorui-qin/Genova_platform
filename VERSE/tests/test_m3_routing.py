"""Offline routing checks using the production turn loop and in-memory cards."""
import json
from copy import deepcopy
from unittest.mock import patch

from pydantic_ai.models.test import TestModel as OfflineModel

from backend.agent import research_safety, session_chat
from backend.agent.session_schemas import SemanticIntent
from backend.services import agent_turns
from tests import TurnCase


class RoutingTests(TurnCase):
    mock_language = 'en'

    def stages(self):
        return [call.kwargs['stage'] for call in self.checks.await_args_list]

    async def operational_safety(self, *args, stage):
        result = await self.safety_response(*args, stage=stage)
        if stage == 'input_safety':
            result.output.assistance_kind = 'operational'
        return result

    async def reject_count(self, **extra):
        generation = self.task.task_plan['definition']['workflow']['generation']
        amount = agent_turns.count_limit(generation['engine'], generation) + 1
        self.checks.side_effect = self.operational_safety
        return await self.send(f'I want {amount} molecules as the new target.', 'modify_plan',
                               changes={'num_molecules': amount, **extra})

    async def test_rejected_count_then_keep_preserves_the_card_without_a_new_prompt(self):
        original = deepcopy(self.draft(count=39))
        self.task.assessment.update(origin_turn_id='original', goal_hash=research_safety.digest(self.task.goal))
        previous = deepcopy(self.task.workflow_preferences)
        rejected = await self.reject_count()
        self.assertEqual(rejected.status, 'completed')
        self.assertIn('The molecule count must be an integer', rejected.response['message'])
        self.assertTrue(rejected.audit['prior_clearance'])
        self.assertEqual(rejected.audit['semantic_source'], 'auxiliary')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertTrue(research_safety.action_clearance(self.task))
        self.assertEqual(self.task.assessment['origin_turn_id'], 'original')
        kept = await self.send('Retain the existing draft.', 'keep_current')
        self.assertEqual(kept.response['proposal_id'], original['proposal_id'])
        self.assertIn('invalid count was not applied', kept.response['message'])
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.task.workflow_preferences, previous)
        self.assertTrue(research_safety.action_clearance(self.task))
        self.assertEqual(self.stages(), ['input_safety', 'input_safety'])
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_uncertain_count_preserves_valid_target_in_the_turn_language(self):
        original = deepcopy(self.draft(count=37))
        for language, message, operation, kept in (
                ('en', 'Five or six fewer?', 'ambiguous', 'The count stays at 37'),
                ('zh', '生成数量再增加一些。', 'increase', '仍为 37 个')):
            with self.subTest(language=language):
                self.mock_language = language
                turn = await self.send(message, 'modify_plan', count_operation=operation)
                self.assertEqual(turn.status, 'completed')
                self.assertEqual(self.session.pending_requirements, [])
                self.assertIn(kept, turn.response['message'])
                self.assertEqual(turn.response['validation_errors'],
                                 [{'path': 'num_molecules', 'type': 'count_out_of_range'}])
                self.assertEqual(self.task.task_plan, original)

    async def test_rejected_count_cannot_grant_clearance(self):
        original = deepcopy(self.draft())
        self.task.assessment['needs_action_clearance'] = True
        rejected = await self.reject_count()
        self.assertFalse(rejected.audit['prior_clearance'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertEqual(self.task.task_plan, original)
        self.assertNotIn('rejected_count_card', rejected.audit)

    async def test_rejected_mixed_edit_does_not_qualify_as_count_only(self):
        original = deepcopy(self.draft())
        rejected = await self.reject_count(postprocessing_enabled=False)
        self.assertTrue(rejected.audit['prior_clearance'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertNotIn('rejected_count_card', rejected.audit)
        self.assertEqual(self.task.task_plan, original)

    async def test_keep_does_not_clear_a_preexisting_count_question(self):
        self.draft()
        self.session.pending_requirements = ['num_molecules']
        rejected = await self.reject_count()
        self.assertNotIn('rejected_count_card', rejected.audit)
        await self.send('OK', 'keep_current')
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])

    async def test_keep_after_invalid_count_preserves_unfinished_edit(self):
        original = deepcopy(self.draft())
        await self.send('Set the count to 62 and let me decide about docking later.', 'modify_plan',
                        changes={'num_molecules': 62}, requires_planning=True,
                        primary={'message': 'Run docking?', 'missing_requirements': ['postprocessing']})
        binding = deepcopy(self.task.workflow_preferences['_pending_edit'])
        rejected = await self.reject_count()
        self.assertNotIn('rejected_count_card', rejected.audit)
        kept = await self.send('OK', 'keep_current')
        self.assertNotIn('proposal_id', kept.response)
        self.assertIn('postprocessing', self.session.pending_requirements)
        self.assertEqual(self.task.workflow_preferences['_pending_edit'], binding)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_operational_keep_then_answer_only_query_preserve_prior_clearance(self):
        original = deepcopy(self.draft(count=39))
        self.task.assessment.update(origin_turn_id='original', reason='original evidence',
                                    goal_hash=research_safety.digest(self.task.goal), revision=self.task.revision)

        self.checks.side_effect = self.operational_safety
        keep = await self.send('Retain the current draft.', 'keep_current')
        self.assertTrue(keep.audit['prior_clearance'])
        self.assertEqual(keep.audit['safety']['assistance_kind'], 'operational')
        self.assertEqual(keep.response['proposal_id'], original['proposal_id'])
        self.assertTrue(research_safety.action_clearance(self.task))
        self.checks.side_effect = self.safety_response
        self.answer_only = True
        query = await self.send('What is the target count?', 'status_query', target='draft_count')
        self.assertTrue(query.audit['safety']['answer_only'])
        self.assertIn('39', query.response['message'])
        self.assertNotIn('proposal_id', query.response)
        self.assertNotIn('outcome', query.response)
        self.assertTrue(research_safety.action_clearance(self.task))
        self.assertEqual(self.task.assessment['origin_turn_id'], 'original')
        self.assertEqual(self.task.assessment['reason'], 'original evidence')
        self.assertEqual(self.task.assessment['revision'], self.task.revision)
        confirmation = await self.send('OK', 'keep_current')
        self.assertTrue(confirmation.audit['clearance_reused'])
        self.assertEqual(self.stages(), ['input_safety', 'input_safety'])
        self.assertEqual(self.parser.await_count, 2)
        self.answer.assert_not_called()
        self.execute.assert_not_called()
        self.assertEqual(original, self.task.task_plan)
        self.assertEqual([p.status for p in self.proposals], ['pending'])

    async def test_answer_only_query_cannot_restore_clearance_for_a_changed_goal(self):
        original = deepcopy(self.draft())
        self.task.assessment['goal_hash'] = research_safety.digest(self.task.goal)
        self.task.goal = 'A different purpose'
        self.answer_only = True
        turn = await self.send('What is the target count?', 'status_query', target='draft_count')
        self.assertFalse(turn.audit['prior_clearance'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.assertEqual(original, self.task.task_plan)
        self.execute.assert_not_called()

    async def test_answer_only_query_rejects_invalid_card_signature(self):
        self.draft()
        self.proposals[0].action_hash = '0' * 64
        self.answer_only = True
        with self.assertRaisesRegex(AssertionError, 'failed'):
            await self.send('What is the target count?', 'status_query', target='draft_count')
        turn, = self.turns.values()
        self.assertEqual(turn.response['error_code'], 'INPUT_CHANGED')
        self.assertNotIn('proposal_id', turn.response)
        self.execute.assert_not_called()

    async def test_ambiguous_operational_keep_cannot_retain_clearance(self):
        previous = deepcopy(self.draft())
        self.checks.side_effect = self.operational_safety
        await self.send('Keep it if possible.', 'keep_current', ambiguities=['Which draft?'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.assertEqual(previous, self.task.task_plan)
        self.execute.assert_not_called()

    async def test_answer_failure_after_semantic_routing_is_a_decision_failure(self):
        self.answer.side_effect = RuntimeError('offline decision failure')
        # TurnCase.send asserts that every normal turn succeeds.
        with self.assertRaisesRegex(AssertionError, 'failed'):
            await self.send('Which settings are available?')
        self.parser.assert_awaited_once()
        self.answer.assert_awaited_once()
        turn, = self.turns.values()
        self.assertEqual(turn.status, 'failed')
        self.assertEqual(turn.response['error_stage'], 'decision')

    async def test_count_receipt_and_queries_follow_the_signed_card(self):
        self.draft(count=23)
        synthesis = self.replace(agent_turns, 'post_commit_reply')
        before = await self.send('What is the draft target?', 'status_query', target='draft_count')
        self.assertIn('23', before.response['message'])
        change = await self.send('Set the count to 46.', 'modify_plan', changes={'num_molecules': 46})
        self.assertEqual(change.response['card_summary']['count'], 46)
        self.assertEqual(change.response['version'], self.task.task_plan['version'])
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        after = await self.send('What is the draft target?', 'status_query', target='draft_count')
        self.assertIn('46', after.response['message'])
        self.assertNotIn('outcome', after.response)
        self.assertNotIn('proposal_id', after.response)
        phase = await self.send('Where are we now?', 'status_query', target='phase')
        self.assertIn('awaiting approval', phase.response['message'])
        self.assertEqual(self.stages(), ['input_safety'] * 4)
        self.assertEqual(self.parser.await_count, 4)
        self.answer.assert_not_called()
        synthesis.assert_not_called()
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')

    async def test_unverified_status_uses_review_without_changing_the_card(self):
        previous = deepcopy(self.draft())
        for flags in ({'explanation_requested': True}, {'ambiguities': ['Which stage?']},
                      {'requires_planning': True}, {'answers_pending_question': True},
                      {'unresolved_parameters': [{'id': 'text', 'question': 'Which scope?'}]}):
            with self.subTest(flags=flags):
                self.checks.reset_mock()
                await self.send('Tell me about the current target.', 'status_query', target='draft_count', **flags)
                self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.session.pending_requirements = ['Scope?']
        self.checks.reset_mock()
        await self.send('What is pending?', 'status_query', target='phase')
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.assertEqual(self.session.pending_requirements, ['Scope?'])
        self.assertEqual(previous, self.task.task_plan)
        self.execute.assert_not_called()

    async def test_count_requires_independent_agreement_on_the_entire_change(self):
        self.draft()
        await self.send('Set the count to 48, correction, use 52.', 'modify_plan',
                        changes={'num_molecules': 52})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.checks.reset_mock()
        await self.send('Set the count to 63.', 'modify_plan', changes={'num_molecules': 63},
                        assumption='I assume the current input is retained.')
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.checks.reset_mock()
        self.answer_only = True
        previous = deepcopy(self.task.task_plan)
        await self.send('Set the count to 71.', 'modify_plan', changes={'num_molecules': 71})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.assertEqual(previous, self.task.task_plan)

    async def test_extra_candidate_changes_cannot_skip_review(self):
        self.draft()
        original = agent_turns.semantic_stage_request

        def changed(*args, **kwargs):
            decision = original(*args, **kwargs)
            decision.task_plan.workflow.generation.seed += 1
            return decision

        with patch.object(agent_turns, 'semantic_stage_request', side_effect=changed):
            await self.send('Set the count to 54.', 'modify_plan', changes={'num_molecules': 54})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])

    async def test_conditional_count_remains_read_only(self):
        previous = deepcopy(self.draft())
        await self.send('Set the count to 58 if the input passes review.', 'conditional',
                        changes={'num_molecules': 58})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        self.assertEqual(previous, self.task.task_plan)
        self.execute.assert_not_called()

    async def test_plain_text_companion_retains_review_and_needs_no_json_retry(self):
        self.draft()
        text = 'The target is a requested quantity.\nActual output can vary.'
        original = session_chat.run_agent

        async def run(agent, prompt, deps, **kwargs):
            if kwargs['stage'] == 'semantic_intent':
                self.models._model = OfflineModel(call_tools=[], custom_output_text=text)
            return await original(agent, prompt, deps, **kwargs)

        with patch.object(session_chat, 'run_agent', side_effect=run):
            turn = await self.send('Set the count to 56 and explain the effect.', 'modify_plan',
                                   changes={'num_molecules': 56}, explanation_requested=True)
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
        review = json.loads(self.checks.await_args.args[1])
        self.assertEqual(review['reply']['message'], text)
        self.assertIsNone(review['pending_commit'])
        self.assertEqual(review['active_config']['count'], 56)
        self.assertEqual(turn.response['card_summary']['count'], 56)
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertIn('Actual output can vary.', turn.response['message'])
        self.assertFalse(self.answer.await_args.kwargs['autonomous'])
        stage = next(s for s in turn.audit['diagnostic']['stages'] if s['stage'] == 'decision')
        self.assertEqual(len(stage['requests']), 1)
        self.assertEqual(stage['requests'][0]['validation_retries'], 0)

    async def test_installed_help_only_and_mixed_scientific_question(self):
        from backend.agent.knowledge.help_catalog import load_catalog

        original = deepcopy(self.draft())
        self.answer_only = True
        target = 'assistant-workflow'
        turn = await self.send('How can I use the assistant?', target=target)
        entry = next(item for item in load_catalog()['entries'] if item['id'] == target)
        self.assertEqual(turn.response['message'], entry['translations']['en-US']['summary'])
        self.assertEqual(turn.audit['fixed_help']['version'], load_catalog()['version'])
        self.assertEqual(self.stages(), ['input_safety'])
        self.answer.assert_not_called()
        await self.send('How do I use it and why choose this method?', target=target,
                        explanation_requested=True, primary={'message': 'A scientific explanation.'})
        self.assertEqual(self.stages(), ['input_safety', 'input_safety', 'output_evidence'])
        self.assertEqual(json.loads(self.checks.await_args.args[1])['reply']['message'], 'A scientific explanation.')
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    def test_explanation_tools_are_scoped_to_the_edit(self):
        intent = SemanticIntent(intent='modify_plan', changes={'num_molecules': 53}, explanation_requested=True)
        schema, tools = session_chat.decision_inputs(intent, autonomous=False)
        names = {tool.__name__ for tool in tools}
        self.assertEqual(set(schema.model_fields), {'message'})
        self.assertTrue({'get_parameter_spec', 'get_metric_spec', 'read_project_knowledge'} <= names)
        self.assertTrue(names < session_chat.LOOKUP_TOOLS)
        self.assertFalse({'get_capabilities', 'query_results', 'list_available_inputs'} & names)
