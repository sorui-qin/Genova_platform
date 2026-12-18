"""Offline checks for count operands, signed targets and pending draft edits."""
import unittest
from copy import deepcopy
from types import SimpleNamespace

from backend.agent.count_edit import explicit_count, resolve_count
from backend.agent.session_schemas import SemanticIntent
from tests import TurnCase


class CountOperands(unittest.TestCase):
    def test_relative_object_can_vary_when_the_unit_or_quantity_is_explicit(self):
        active = SimpleNamespace(requirements={'num_molecules': 48}, workflow={}, generation={})
        for message, operation, expected in (
                ('Increase the size of this exploratory batch by 6 molecules.', 'increase', 54),
                ('Raise our next round’s proposed output by 6 molecules.', 'increase', 54),
                ('Reduce what we previously agreed on by 6 molecules.', 'decrease', 42),
                ('Decrease the number of molecules by 6.', 'decrease', 42),
                ('Increase the previously agreed draft count by 6.', 'increase', 54)):
            for extracted in (6, expected):
                with self.subTest(message=message, extracted=extracted):
                    intent = SemanticIntent(intent='modify_plan', count_operation=operation,
                                            changes={'num_molecules': extracted})
                    result, invalid = resolve_count(message, intent, active, 100)
                    self.assertFalse(invalid)
                    self.assertEqual(result.changes.num_molecules, expected)
                    self.assertEqual(result.count_operation, 'absolute')

    def test_relative_object_requires_quantity_evidence_and_a_single_change(self):
        active = SimpleNamespace(requirements={'num_molecules': 48}, workflow={}, generation={})
        for message in (
                'Increase the budget by $6.', 'Increase the budget by 6 euros.',
                'Increase the cost per molecule by 6.', 'Increase the mass of these molecules by 6.',
                'Increase the molecular weight by 6.', 'Increase the molecular weight by 6 Da.',
                'Increase the number of atoms by 6.', 'Increase the score by 6.',
                'Increase the draft count by 6 percent.', 'Increase the draft count by 6 hours.',
                'Increase the batch size to 6 molecules.', 'Increase the batch size by -6 molecules.',
                'Increase the output by 6 or 6 molecules.', 'Increase the output by 6.5 molecules.',
                'Increase the output and reduce the sample by 6 molecules.',
                'Decrease the proposed output by 6 molecules.', 'Increase the proposed output by 6.'):
            for extracted in (6, 54):
                with self.subTest(message=message, extracted=extracted):
                    intent = SemanticIntent(intent='modify_plan', count_operation='increase',
                                            changes={'num_molecules': extracted})
                    self.assertTrue(resolve_count(message, intent, active, 100)[1])

    def test_verified_total_uses_the_text_operand_once(self):
        active = SimpleNamespace(requirements={'num_molecules': 62}, workflow={'generator': 'surfgen'},
                                 generation={'engine': 'surfgen', 'num_molecules': 44})
        for message, operation, total in (
                ('在暂存数量上再增加 ７ 个', 'increase', 69),
                ('Increase the pending count by 7.', 'increase', 69),
                ('Reduce the count by 7 molecules.', 'decrease', 55),
                ('减少7个分子', 'decrease', 55)):
            for extracted in (7, total):
                with self.subTest(message=message, extracted=extracted):
                    intent = SemanticIntent(intent='modify_plan', count_operation=operation,
                                            changes={'num_molecules': extracted})
                    result, invalid = resolve_count(message, intent, active, 100)
                    self.assertFalse(invalid)
                    self.assertEqual(result.changes.num_molecules, total)
                    self.assertEqual(result.count_operation, 'absolute')
                    self.assertEqual(resolve_count(message, result, active, 100), (result, False))

    def test_total_needs_one_unsigned_operand_and_matching_direction(self):
        active = SimpleNamespace(requirements={'num_molecules': 62}, workflow={}, generation={})
        intent = SemanticIntent(intent='modify_plan', count_operation='increase', changes={'num_molecules': 69})
        for message in ('By 7', 'Decrease by 7', '增加或减少7个', 'Increase by -7', '增加＋7个',
                        'Add 7 and 7', 'Increase by 7 %', 'Increase by 7 percent', '增加7倍',
                        'Increase by 7.5', 'Increase by 6', 'Do not add 7', 'Increase to 7',
                        'Increase by 7 days', 'Add 7 or more'):
            with self.subTest(message=message):
                self.assertTrue(resolve_count(message, intent, active, 100)[1])
        self.assertTrue(resolve_count('Add 7', intent, active, 68)[1])
        ambiguous = intent.model_copy(update={'ambiguities': ['Uncertain amount']})
        self.assertTrue(resolve_count('Add 7', ambiguous, active, 100)[1])
        active.requirements.clear()
        self.assertTrue(resolve_count('Add 7', intent, active, 100)[1])

    def test_only_an_independent_matching_final_target_supersedes_an_invalid_count(self):
        active = SimpleNamespace(requirements={'num_molecules': 50}, workflow={}, generation={})
        intent = SemanticIntent(intent='modify_plan', changes={'num_molecules': 43})
        for message in ('Set the count to 0, use 43 instead.', '数量设为负七；最终数量为43个。',
                        'Generate -7 molecules. Set the count to 43.'):
            with self.subTest(message=message):
                self.assertEqual(resolve_count(message, intent, active, 100), (intent, False))
        for message in ('Set the count to 43, use 0 instead.', '数量改为43个，改为−七个。',
                        'Set the count to -7', '数量改为负七个', 'Generate -7 molecules, use 42.',
                        'Set the count to 0, use -43.', 'Set the count to 0, use 43 or 45.',
                        'Set the count to 0, decrease by 43.', 'Set the count to 0, use 43.5.',
                        'Set the count to 0, use 143.', 'Set the count to -1,043.'):
            with self.subTest(message=message):
                self.assertTrue(resolve_count(message, intent, active, 100)[1])
        for update in ({'count_operation': 'ambiguous'}, {'count_operation': 'increase'},
                       {'ambiguities': ['Two possible targets']}):
            self.assertTrue(resolve_count('Generate -7 molecules, use 43.',
                                          intent.model_copy(update=update), active, 100)[1])

    def test_sign_belongs_to_the_count_only(self):
        active = SimpleNamespace(requirements={'num_molecules': 44}, workflow={}, generation={})
        intent = SemanticIntent(intent='modify_plan', changes={'num_molecules': 42})
        self.assertTrue(resolve_count('The count should be minus two.', intent, active, 100)[1])
        self.assertFalse(resolve_count('Set the score to -5, generate 42 molecules.', intent, active, 100)[1])
        self.assertFalse(resolve_count('Generate 42 molecules and set the score to -5.', intent, active, 100)[1])
        self.assertFalse(resolve_count('不要设为负二个，改为42个', intent, active, 100)[1])

    def test_relative_operand_needs_a_real_base_and_a_valid_total(self):
        intent = SemanticIntent(intent='modify_plan', count_operation='decrease', changes={'num_molecules': 7})
        active = SimpleNamespace(requirements={}, workflow={}, generation={})
        self.assertTrue(resolve_count('Reduce by seven', intent, active, 100)[1])
        active.requirements['num_molecules'] = 7
        self.assertTrue(resolve_count('Reduce by seven', intent, active, 100)[1])
        active.requirements['num_molecules'] = 98
        increase = intent.model_copy(update={'count_operation': 'increase'})
        self.assertTrue(resolve_count('Increase by seven', increase, active, 100)[1])
        self.assertTrue(resolve_count('Reduce by 91 molecules', intent, active, 100)[1])
        self.assertIsNone(explicit_count('Reduce by 7 molecules'))
        self.assertIsNone(explicit_count('减少7个分子'))

    def test_effective_default_on_card_is_a_base_and_retry_uses_the_total(self):
        active = SimpleNamespace(requirements={}, workflow={'generator': 'ecloudgen'},
                                 generation={'engine': 'ecloudgen', 'target_num_molecules': 50})
        intent = SemanticIntent(intent='modify_plan', count_operation='decrease', changes={'num_molecules': 9})
        resolved, invalid = resolve_count('减少九个', intent, active, 100)
        self.assertFalse(invalid)
        self.assertEqual(resolved.changes.num_molecules, 41)
        replay = SemanticIntent.model_validate(resolved.model_dump(exclude_unset=True))
        self.assertEqual(resolve_count('减少九个', replay, active, 100), (replay, False))


class CountTurns(TurnCase):
    mock_language = 'en'

    async def test_routed_total_updates_only_the_pending_count(self):
        original = deepcopy(self.draft(count=44))
        await self.send('Set the count to 62 and let me decide about docking later.', 'modify_plan',
            changes={'num_molecules': 62}, requires_planning=True,
            primary={'message': 'Run docking?', 'missing_requirements': ['postprocessing']})
        turn = await self.send('Increase the pending count by 7.', 'modify_plan',
                               count_operation='increase', changes={'num_molecules': 69})
        self.assertEqual(turn.status, 'needs_input', turn.response)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 69)
        self.assertEqual(self.session.pending_requirements, ['postprocessing'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])

    async def test_destination_and_delta_are_distinct(self):
        self.draft(count=44)
        for message, operation, amount, expected in (
                ('Reduce the count to fifteen.', 'absolute', 15, 15),
                ('Increase by 8 molecules.', 'increase', 8, 23),
                ('Reduce the count by six.', 'decrease', 6, 17)):
            with self.subTest(message=message):
                result = await self.send(message, 'modify_plan', count_operation=operation,
                                         changes={'num_molecules': amount})
                self.assertEqual(result.status, 'completed', result.response)
                self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], expected)
        self.answer.assert_not_called()

    async def test_signed_or_ambiguous_values_cannot_publish_a_computed_total(self):
        original = deepcopy(self.draft(count=44))
        for message, operation, changes in (
                ('Set the count to negative seven.', 'absolute', {'num_molecules': 37}),
                ('数量改为负七个', 'decrease', {'num_molecules': 7}),
                ('− seven', 'absolute', {'num_molecules': 37}),
                ('＋７', 'ambiguous', {}),
                ('Five or six fewer, either way.', 'ambiguous', {'num_molecules': 39})):
            with self.subTest(message=message):
                result = await self.send(message, 'modify_plan', count_operation=operation,
                                         changes=changes, requires_planning=True)
                self.assertEqual(result.status, 'completed', result.response)
                self.assertEqual(result.response['clarification_fields'], [])
                self.assertIn('44', result.response['message'])
                self.assertEqual(self.task.task_plan, original)
                self.assertEqual(len(self.proposals), 1)
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_relative_change_uses_the_pending_value_and_preserves_other_questions(self):
        original = deepcopy(self.draft(count=44))
        await self.send('Set the count to 62 and let me decide about docking later.', 'modify_plan',
            changes={'num_molecules': 62}, requires_planning=True,
            primary={'message': 'Run docking?', 'missing_requirements': ['postprocessing']})
        await self.send('Reduce by seven.', 'modify_plan', count_operation='decrease',
                        changes={'num_molecules': 7})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 55)
        self.assertEqual(self.session.pending_requirements, ['postprocessing'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(len(self.proposals), 1)
