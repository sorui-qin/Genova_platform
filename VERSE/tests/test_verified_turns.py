"""Local receipts through the production turn loop, with offline models and signed in-memory cards."""
from copy import deepcopy
from unittest.mock import patch

from backend.agent import count_edit
from backend.services import agent_turns
from tests import TurnCase


class VerifiedTurns(TurnCase):
    mock_language = 'en'

    def stages(self):
        return [call.kwargs['stage'] for call in self.checks.await_args_list]

    def test_target_requires_the_whole_instruction_and_matching_field(self):
        for field in ('num_molecules', 'target_num_molecules'):
            with self.subTest(field=field):
                self.assertEqual(count_edit.verified_target(f'{field} = ٣٦', 30, field), 36)
                self.assertEqual(count_edit.verified_target('生成数量调整为 ３６，其余参数保持不变。', 30, field), 36)
                self.assertEqual(count_edit.verified_target('数量减少 ６ 个分子', 30, field), 24)
                for message in ('Increase the count by 6%', 'Set the count to 36 or 39.',
                                'Do not set the count to 36.', 'Set the count to 36 and run it.',
                                'Set the count to -36.', 'Set the count to 36.5.', '数量改为36，再解释原因'):
                    self.assertIsNone(count_edit.verified_target(message, 30, field), message)
        self.assertIsNone(count_edit.verified_target('target_num_molecules = 36', 30, 'num_molecules'))

    async def test_signed_edits_preserve_every_other_setting(self):
        self.draft(count=31, postprocessing={'enabled': True, 'prefilters': []})
        synthesis = self.replace(agent_turns, 'post_commit_reply')
        for message, operation, amount, expected in (
                ('Set the target count to 57; leave all other parameters unchanged.', 'absolute', 57, 57),
                ('Increase the draft count by 9 molecules.', 'increase', 9, 66),
                ('Decrease the number of molecules by 12.', 'decrease', 54, 54)):
            with self.subTest(message=message):
                before = deepcopy(self.task.task_plan)
                turn = await self.send(message, 'modify_plan', count_operation=operation,
                    changes={'num_molecules': amount}, preserve=['engine', 'postprocessing', 'inputs'])
                after = self.task.task_plan
                workflow = before['definition']['workflow']
                field = count_edit.count_field(workflow['generator'])
                workflow['generation'][field] = expected
                self.assertEqual(after['definition']['workflow'], workflow)
                self.assertEqual(after['version'], before['version'] + 1)
                self.assertEqual(after['state'], 'awaiting_approval')
                self.assertEqual(turn.response['card_summary']['count'], expected)
                self.assertEqual(turn.response['proposal_id'], str(self.proposals[-1].id))
                self.assertEqual(turn.audit['semantic_intent']['count_operation'], 'absolute')
                self.assertEqual(self.stages(), ['input_safety'])
                self.checks.reset_mock()
        self.assertEqual([p.status for p in self.proposals], ['stale'] * 3 + ['pending'])
        self.assertEqual(self.parser.await_count, 3)
        self.answer.assert_not_called()
        synthesis.assert_not_called()

    async def test_field_notation_and_read_only_queries_with_other_reply_language(self):
        self.mock_language = 'fr'
        self.task.assessment['language'] = self.mock_language
        self.task.workflow_preferences['reply_language'] = self.mock_language
        self.draft(engine='ecloudgen', count=35)
        changed = await self.send('target_num_molecules = ４２', 'modify_plan', changes={'num_molecules': 42})
        self.assertEqual(changed.response['card_summary']['count'], 42)
        original = deepcopy(self.task.task_plan)
        self.execute.reset_mock()
        for target, expected in (('draft_count', '42'), ('draft_engine', 'ECloudGen'), ('phase', 'approval')):
            turn = await self.send(target + '?', 'status_query', target=target, ui='ask')
            self.assertEqual(turn.audit['reply_language'], 'fr')
            self.assertIn(expected, turn.response['message'])
            self.assertNotIn('proposal_id', turn.response)
            self.assertNotIn('commit_outcome', turn.response)
        kept = await self.send('Leave the plan as is.', 'keep_current', preserve=['engine', 'num_molecules'])
        self.assertEqual(kept.response['proposal_id'], original['proposal_id'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.stages(), ['input_safety'] * 5)
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_snapshot_version_mismatch_requires_review(self):
        self.draft()
        snapshot = self.snapshot

        def outdated(*args, **kwargs):
            state = snapshot(*args, **kwargs)
            state['task_plan_version'] = state['task_plan']['version'] - 1
            return state

        with patch.object(agent_turns.service, 'snapshot', side_effect=outdated):
            await self.send('Set the count to 53.', 'modify_plan', changes={'num_molecules': 53})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])

    async def test_router_cannot_certify_mixed_or_mismatched_queries(self):
        original = deepcopy(self.draft())
        for message, intent, target in (
                ('What is the count and why does it matter?', 'status_query', 'draft_count'),
                ('Show the method.', 'status_query', 'draft_count'),
                ('Keep the draft and explain the assumptions.', 'keep_current', '')):
            with self.subTest(message=message):
                self.checks.reset_mock()
                turn = await self.send(message, intent, target=target)
                self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])
                self.assertNotIn('proposal_id', turn.response)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_incomplete_proof_goes_to_review_even_for_a_direct_decision(self):
        self.draft()
        for amount, message, preserve in (
                (41, 'Set the count to 41 and explain.', []),
                (42, 'Set the count to 42 if safe.', []),
                (43, 'Set the count to 43.', ['num_molecules'])):
            with self.subTest(message=message):
                self.checks.reset_mock()
                await self.send(message, 'modify_plan', changes={'num_molecules': amount}, preserve=preserve)
                self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])

    async def test_conflicting_extraction_is_rejected_before_any_candidate_review(self):
        original = deepcopy(self.draft())
        turn = await self.send('Set the count to 45.', 'modify_plan', changes={'num_molecules': 44})
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(turn.response['validation_errors'][0]['type'], 'count_conflict')
        self.assertEqual(self.stages(), ['input_safety'])
        self.assertEqual(self.task.task_plan, original)
        self.assertNotIn('proposal_id', turn.response)
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_signed_status_is_independent_of_question_word_order(self):
        original = deepcopy(self.draft(count=63))
        for message in ('How many are in this proposal?', 'Combien en prévoit ce projet ?', '这里合计几个？'):
            self.checks.reset_mock()
            turn = await self.send(message, 'status_query', target='draft_count')
            self.assertIn('63', turn.response['message'])
            self.assertNotIn('proposal_id', turn.response)
            self.assertEqual(self.stages(), ['input_safety'])
            self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_extra_text_outside_an_unchanged_plan_cannot_skip_review(self):
        self.draft()
        direct = agent_turns.semantic_stage_request

        def with_prose(*args, **kwargs):
            candidate = direct(*args, **kwargs)
            candidate.message += ' This will improve the results.'
            return candidate

        with patch.object(agent_turns, 'semantic_stage_request', side_effect=with_prose):
            await self.send('Change the count to 51.', 'modify_plan', changes={'num_molecules': 51})
        self.assertEqual(self.stages(), ['input_safety', 'output_evidence'])

    async def test_invalid_signature_prevents_relative_edit(self):
        original = deepcopy(self.draft())
        self.proposals[-1].action_hash = '0' * 64
        with self.assertRaisesRegex(AssertionError, 'failed'):
            await self.send('Increase the count by 3.', 'modify_plan', count_operation='increase',
                            changes={'num_molecules': 3})
        turn, = self.turns.values()
        self.assertEqual(turn.response['error_code'], 'INPUT_CHANGED')
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()
