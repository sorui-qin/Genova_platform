from copy import deepcopy
from itertools import permutations
from uuid import uuid4

from backend.agent.count_edit import non_positive_count
from backend.agent.session_schemas import READ_ONLY_INTENTS
from tests import TurnCase


class BehaviorProperties(TurnCase):
    async def test_first_unchanged_edit_keeps_original_card(self):
        original = deepcopy(self.draft())
        result = await self.send('目标仍设为 37 个', 'modify_plan', changes={'num_molecules': 37})
        self.assertTrue(result.response['reused'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(len(self.proposals), 1)

    async def test_explicit_reset_returns_to_runtime_count_default(self):
        from backend.agent.schemas import ECloudGenConfig
        self.draft('ecloudgen')
        await self.send('把数量恢复默认', 'modify_plan', reset=['num_molecules'])
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], ECloudGenConfig().target_num_molecules)

    async def test_equivalent_phrasings_and_repeated_edit_reuse_one_version(self):
        self.draft()
        first = None
        for text in ('这批请做 61 个', 'Set the target count to 61.', '数量改成61个', '六十一个就够了'):
            with self.subTest(text=text):
                turn = await self.send(text, 'modify_plan', changes={'num_molecules': 61})
                self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 61)
                if first:
                    self.assertTrue(turn.response['reused'])
                    self.assertEqual(self.task.task_plan, first)
                first = deepcopy(self.task.task_plan)
        self.assertEqual(len(self.proposals), 2)
        self.assertEqual(first['version'], 2)

    async def test_locality_and_recovery_across_counts(self):
        previous = self.draft('ecloudgen', selection={'sort_by': 'qed', 'descending': True, 'top_k': 4})
        for value in (0, -1, -107, 23, 49, 0, 71):
            with self.subTest(value=value):
                before = deepcopy(previous)
                turn = await self.send(f'生成数量改成 {value} 个', 'modify_plan', changes={'num_molecules': value})
                previous = self.task.task_plan
                if value <= 0:
                    self.assertEqual(previous, before)
                    self.assertEqual(turn.status, 'completed')
                    self.assertEqual(self.session.pending_requirements, [])
                else:
                    expected = before['definition']['workflow']
                    expected['generation']['target_num_molecules'] = value
                    self.assertEqual(previous['definition']['workflow'], expected)
                    self.assertEqual(previous['version'], before['version'] + 1)

    async def test_negation_does_not_apply_rejected_changes(self):
        before = deepcopy(self.draft())
        for message in ('不要把数量改成 0 个', 'Do not change the count to -33 molecules.', '先别换模型'):
            with self.subTest(message=message):
                self.assertFalse(non_positive_count(message))
                turn = await self.send(message, 'keep_current', preserve=['num_molecules', 'engine'])
                self.assertTrue(turn.response['reused'])
                self.assertEqual(self.task.task_plan, before)

    async def test_read_only_intents_cannot_persist_even_if_model_returns_an_operation(self):
        before = deepcopy(self.draft())
        prefs, assets = deepcopy(self.task.workflow_preferences), deepcopy(self.session.assets)
        self.session.pending_requirements = ['保留这条问题']
        for intent in sorted(READ_ONLY_INTENTS):
            with self.subTest(intent=intent):
                self.answer.return_value = ({'message': '说明', 'operation': 'task_plan', 'task_plan': before,
                    'postprocessing_choice': 'skip', 'missing_requirements': ['engine']}, {})
                turn = await self.send('请解释备选方案的影响', intent, changes={'num_molecules': 91},
                    explicit_input_replacement=True, answers_pending_question=True,
                    attachments={'protein_dataset_id': uuid4()})
                self.assertEqual(turn.status, 'completed')
                self.assertNotIn('task_plan', turn.response)
                self.assertEqual(self.task.task_plan, before)
                self.assertEqual(self.task.workflow_preferences, prefs)
                self.assertEqual(self.session.assets, assets)
                self.assertEqual(self.session.pending_requirements, ['保留这条问题'])
                self.assertEqual(self.session.input_revision, 1)
        self.assertEqual(len(self.proposals), 1)
        self.execute.assert_not_called()
        self.bind.assert_not_called()
        self.reconcile.assert_not_called()

    async def test_order_independence_of_engine_and_generic_choices(self):
        groups = [
            ('数量和对接', {'num_molecules': 47, 'postprocessing_enabled': True}),
            ('前筛和排序', {'prefilters': [], 'ranking': {'sort_by': 'qed', 'descending': True}, 'top_k': 7}),
            ('选 ECloudGen', {'engine': 'ecloudgen'})]
        expected = None
        for ordered in permutations(groups):
            with self.subTest(order=[name for name, _ in ordered]):
                self.task.task_plan = None
                self.task.workflow_preferences = {}
                self.proposals.clear()
                self.history.clear()
                self.session.pending_requirements = []
                self.session.phase = 'ready_for_planning'
                for name, changes in ordered:
                    await self.send(name, 'modify_plan', changes={'research_paradigm': 'de_novo', **changes})
                workflow = self.task.task_plan['definition']['workflow']
                self.assertEqual(workflow['generation']['target_num_molecules'], 47)
                self.assertEqual(workflow['selection']['top_k'], 7)
                self.assertEqual(workflow['postprocessing'], {'enabled': True, 'prefilters': []})
                if expected:
                    self.assertEqual(expected, workflow)
                expected = deepcopy(workflow)
