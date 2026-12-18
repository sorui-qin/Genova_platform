"""Offline M4 routing, signed revisions and numeric evidence."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from backend.agent.count_edit import resolve_count
from backend.agent.preparation import postprocessing_conflict
from backend.agent.session_schemas import SemanticIntent
from backend.services import agent_sessions
from tests import TurnCase


class OperandTests(unittest.TestCase):
    def resolve(self, message, evidence, amount=6, operation='increase'):
        semantic = SemanticIntent(intent='modify_plan', count_operand=amount, count_object='num_molecules',
                                  count_operation=operation, count_evidence=evidence)
        active = SimpleNamespace(requirements={'num_molecules': 31}, workflow={}, generation={})
        return resolve_count(message, semantic, active, 100)

    def test_local_operand_and_independent_requirements(self):
        edit = 'Increase the count by 6'
        message = f'Do not change the method. {edit}; retain the top 3.'
        result, invalid = self.resolve(message, edit)
        self.assertFalse(invalid)
        self.assertEqual(result.changes.num_molecules, 37)
        self.assertTrue(self.resolve(message, edit, 37)[1])
        self.assertTrue(self.resolve(message, 'Increase the count by 7')[1])

    def test_evidence_cannot_trim_an_invalid_unit_or_negation(self):
        for message, evidence in (
                ('Do not increase the count by 6', 'increase the count by 6'),
                ('Increase the count by 6 hours', 'Increase the count by 6'),
                ('Increase the score by 6', '6'), ('Increase the step count by 6', 'count by 6'),
                ('Increase the count by 6 or 8', '6'), ('Decrease the count by 6', '6')):
            with self.subTest(message=message):
                self.assertTrue(self.resolve(message, evidence)[1])
        for message in ('Keep the top 6', 'Set the score to 6', 'Set the count to 6 steps'):
            self.assertTrue(self.resolve(message, '6', operation='absolute')[1])

    def test_measured_object_is_verified_outside_the_quote(self):
        for other in ('残基', '原子', '片段', '任务'):
            with self.subTest(other=other):
                self.assertTrue(self.resolve(f'将{other}数量设为6个', '数量设为6个', operation='absolute')[1])
        for subject in ('分子数量', '当前生成数量', '目标总数'):
            self.assertFalse(self.resolve(f'将{subject}设为6个', '设为6个', operation='absolute')[1])

    def test_pose_scores_only(self):
        base = {'postprocessing_enabled': False}
        for ranking in ({'sort_by': 'docked.affinity'}, {'filters': [{'metric': 'original.cnn_score'}]},
                        {'summary_metrics': ['docked.cnn_affinity']}):
            self.assertTrue(postprocessing_conflict({**base, 'ranking': ranking}))
            self.assertFalse(postprocessing_conflict({'postprocessing_enabled': True, 'ranking': ranking}))
        self.assertFalse(postprocessing_conflict({**base, 'ranking': {'sort_by': 'qed', 'top_k': 2}}))


class SemanticTurns(TurnCase):
    async def test_invalid_count_keeps_other_edits_and_does_not_move_source_twice(self):
        original = deepcopy(self.draft(count=31))
        first = await self.send('暂存数量 49 个', 'modify_plan', edit_mode='hold', changes={'num_molecules': 49})
        revised = await self.send('数量改为 -3 个，跳过后处理', 'modify_plan', prior_edit_only=True,
                                  changes={'num_molecules': -3, 'postprocessing_enabled': False})
        self.assertIn('未采用', revised.response['message'])
        self.assertNotEqual(first.id, revised.id)
        await self.send('数量改为 -4 个')
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['_pending_edit']['source_turn_id'], str(revised.id))
        self.assertEqual(prefs['research_requirements']['num_molecules'], 49)
        self.assertFalse(prefs['research_requirements']['postprocessing_enabled'])
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(self.task.task_plan, original)

    async def test_unsigned_hold_and_new_count_question(self):
        await self.send('暂存要求，方法以后选', 'create_plan', edit_mode='hold', reselect=['engine'])
        rejected = await self.send('数量改为 -3 个')
        self.assertEqual(set(self.session.pending_requirements), {'engine', 'num_molecules'})
        edit = agent_sessions.staged_edit(self.db, self.session, self.task)
        self.assertEqual(edit['source_turn_id'], str(rejected.id))
        await self.send('暂存数量 27 个', 'modify_plan', prior_edit_only=True, changes={'num_molecules': 27})
        self.assertEqual(self.session.pending_requirements, ['engine'])
        self.assertFalse(self.proposals)

    async def test_checked_condition_is_atomic(self):
        original = deepcopy(self.draft(count=31))
        condition = '如果当前方法支持这个数量'
        for authorized, count in ((False, 57), (True, 999999)):
            await self.send(f'{condition}，数量设为 {count} 个，跳过后处理', 'modify_plan',
                            condition='count_in_range', condition_evidence=condition, condition_authorized=authorized,
                            count_operand=count, changes={'postprocessing_enabled': False})
            self.assertEqual(self.task.task_plan, original)
            self.assertFalse(self.session.pending_requirements)
        await self.send(f'{condition}，数量设为 57 个', 'modify_plan', condition='count_in_range',
                        condition_evidence=condition, condition_authorized=True, count_operand=57)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 57)
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args[3].intent, 'task_plan')
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertIsNone(self.session.active_workflow_id)

    async def test_pose_ranking_conflict_is_answerable(self):
        original = deepcopy(self.draft(count=31))
        turn = await self.send('生成 45 个分子，跳过后处理，按对接亲和力排序', 'modify_plan',
            changes={'num_molecules': 45, 'postprocessing_enabled': False, 'ranking': {'sort_by': 'docked.affinity'}})
        self.assertIn('后处理评分', turn.response['message'])
        self.assertEqual(self.session.pending_requirements, ['postprocessing'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 45)
        await self.send('改回启用后处理', 'modify_plan', changes={'postprocessing_enabled': True})
        workflow = self.task.task_plan['definition']['workflow']
        self.assertTrue(workflow['postprocessing']['enabled'])
        self.assertEqual(workflow['selection']['sort_by'], 'docked.affinity')
        self.assertEqual(workflow['generation']['num_molecules'], 45)

    async def test_only_a_direct_finish_question_can_make_a_short_yes_publish(self):
        original = deepcopy(self.draft(count=31))
        await self.send('暂存数量 49 个', 'modify_plan', edit_mode='hold', changes={'num_molecules': 49})
        await self.send('好的', 'modify_plan', edit_mode='finish')
        self.assertEqual(self.task.task_plan, original)
        question = '现在结束编辑并生成待审方案吗？'
        self.history[-1]['response']['message'] = question
        await self.send('好的', 'modify_plan', edit_mode='finish', finish_question=question)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 49)
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.execute.assert_called_once()
        self.assertEqual(self.execute.call_args.args[3].intent, 'task_plan')
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertIsNone(self.session.active_workflow_id)

    async def test_finish_question_must_be_the_latest_visible_reply_of_the_current_task(self):
        original = deepcopy(self.draft(count=28))
        await self.send('Hold the change to 35 molecules.', 'modify_plan', edit_mode='hold',
                        changes={'num_molecules': 35})
        question = 'Finish editing and show the revised plan?'
        self.history[-1]['response']['message'] = question
        await self.send('What is the current stage?', 'status_query', target='phase')
        await self.send('Yes.', 'modify_plan', edit_mode='finish', finish_question=question)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()
        self.history[-1]['response']['message'] = 'Details of the draft. ' * 22 + question
        await self.send('Yes.', 'modify_plan', edit_mode='finish', finish_question=question)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 35)
        self.execute.assert_called_once()
        self.assertIsNone(self.session.active_workflow_id)

    async def test_restore_then_discard_under_same_proposal(self):
        original = deepcopy(self.draft(count=31))
        self.turns[self.proposals[0].turn_id] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        await self.send('暂存数量 49 个，跳过后处理', 'modify_plan', edit_mode='hold',
                        changes={'num_molecules': 49, 'postprocessing_enabled': False})
        await self.send('只恢复原数量', 'undo', edit_mode='restore', restore_field='num_molecules')
        requirements = self.task.workflow_preferences['research_requirements']
        self.assertEqual(requirements['num_molecules'], 31)
        self.assertFalse(requirements['postprocessing_enabled'])
        await self.send('好的', 'keep_current')
        self.assertIn('_hold_plan', self.task.workflow_preferences)
        await self.send('放弃整份暂存修改', 'undo', edit_mode='discard')
        self.assertNotIn('_pending_edit', self.task.workflow_preferences)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])
        self.execute.assert_not_called()
