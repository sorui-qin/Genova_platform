import unittest
from types import SimpleNamespace

from backend.agent.count_edit import resolve_count, verified_target
from backend.agent.session_schemas import SemanticIntent


class CountOperandScope(unittest.TestCase):
    def resolve(self, message, operation='increase', amount=8):
        active = SimpleNamespace(requirements={'num_molecules': 30}, workflow={}, generation={})
        intent = SemanticIntent(intent='modify_plan', count_operation=operation,
                                changes={'num_molecules': amount})
        return resolve_count(message, intent, active, 100)

    def test_independent_negation_preserves_the_operand_and_requires_review(self):
        for edit, other, operation, total in (
                ('Increase the draft count by 8', "I haven't decided on the engine yet", 'increase', 38),
                ('Subtract 8 from the molecule count', 'Do not change anything else', 'decrease', 22),
                ('本轮的分子数增加8个', '下一阶段的设置尚未决定', 'increase', 38),
                ('减少8个分子', '其他参数先不要动', 'decrease', 22)):
            for message in (f'{edit}; {other}.', f'{other}。{edit}。'):
                for amount in (8, total):
                    with self.subTest(message=message, amount=amount):
                        result, invalid = self.resolve(message, operation, amount)
                        self.assertFalse(invalid)
                        self.assertEqual(result.count_operation, 'absolute')
                        self.assertEqual(result.changes.num_molecules, total)
                        self.assertIsNone(verified_target(message, 30, 'num_molecules'))
                self.assertTrue(self.resolve(message, operation, total + 1)[1])

    def test_declared_choice_is_independent_of_tense_or_article(self):
        for other in ("We haven't confirmed our display settings", "I have not chosen an output format option",
                      "The export setting has not been selected yet", "下一页的选择还没敲定"):
            result, invalid = self.resolve(f'{other}. Increase the count by 8.')
            self.assertFalse(invalid, other)
            self.assertEqual(result.changes.num_molecules, 38)
        for other in ("I haven't authorized the change", "I have not approved it yet", "我还没批准修改"):
            self.assertTrue(self.resolve(f'Increase the count by 8. {other}')[1], other)

    def test_negation_requires_two_unambiguous_scopes(self):
        for message in (
                "I haven't decided yet. Increase the count by 8.",
                "Increase the count by 8, but I haven't decided on it.",
                "Increase the count by 8; the count is not decided.",
                "Do not increase the count by 8; I haven't decided on the engine.",
                'Increase the count by 8; do not execute the plan.',
                'Increase the count by 8; cancel everything.',
                'Increase by 8; do not change anything else.',
                'Increase the count by 8; do not change anything else; withdraw the request.',
                'Increase the count by 8; do not change the other 2 settings.',
                'Increase the count by 8; do not change anything else and reduce it.',
                '数量增加8个，但先不执行。', '数量增加8个，撤回。', '先不要增加8个分子，其他设置尚未决定。',
                '数量增加8个，数量设置尚未决定。', '数量增加8个，其他设置尚未决定，不要执行。'):
            with self.subTest(message=message):
                self.assertTrue(self.resolve(message)[1])
                self.assertIsNone(verified_target(message, 30, 'num_molecules'))

    def test_scoped_count_and_separate_clause(self):
        for message, operation, total in (
                ('Increase the count for this batch by 8, then explain the effect.', 'increase', 38),
                ('Decrease the number of molecules in the draft by 8; explain why.', 'decrease', 22),
                ('Increase the count by 8 molecules and explain the change.', 'increase', 38),
                ('请把当前的分子数量增加 ８ 个，再附加说明。', 'increase', 38),
                ('减少分子数量 8 个，说明影响。', 'decrease', 22),
                ('第二批备选的分子数增加 8 个。', 'increase', 38),
                ('本次演练的生成总数减少8个，解释含义。', 'decrease', 22)):
            for amount in (8, total):
                with self.subTest(message=message, amount=amount):
                    result, invalid = self.resolve(message, operation, amount)
                    self.assertFalse(invalid)
                    self.assertEqual(result.changes.num_molecules, total)
                    self.assertEqual(result.count_operation, 'absolute')
                    self.assertIsNone(verified_target(message, 30, 'num_molecules'))

    def test_other_clause_cannot_supply_or_override_the_operand(self):
        for message in (
                'Increase the count; use 8 molecules.', 'Increase the count by8 molecules.',
                'Increase the count by 8, or leave it alone.', 'Increase the count by 8, then decrease it.',
                'Increase the count by 8; do not apply it.', 'Increase the count by 8, explain 2 examples.',
                'Increase the count by 8 hours, then explain.', 'Increase the count by 8%; explain.',
                'Increase the number of atoms in this batch by 8, then explain.',
                'Increase the atom count by 8.', 'Increase the mass of the molecules by 8.',
                '把原子数量增加8个，说明原因。', '这批的原子数增加8个。', '数量增加8个小时，再说明。', '数量增加8个，但不要执行。'):
            with self.subTest(message=message):
                self.assertTrue(self.resolve(message)[1])

    def test_operand_position_does_not_change_the_total(self):
        for operation, total, messages in (
                ('increase', 38, (
                    'Add 8 molecules to the count for this round.',
                    'The molecule count should increase by 8.',
                    'By 8 molecules, increase the draft count.',
                    'Increase by 8 the number of molecules in this batch.',
                    'Increase the count by 8 molecules for this round.',
                    '这轮的分子数增加8个。', '增加这轮的分子数8个。')),
                ('decrease', 22, (
                    'Subtract 8 from the molecule count.',
                    'The draft count should be reduced by 8 molecules.',
                    'Decrease the count for this round by 8 个分子.',
                    '这轮的分子数减少 8 molecules。'))):
            for message in messages:
                for amount in (8, total):
                    with self.subTest(message=message, amount=amount):
                        resolved, invalid = self.resolve(message, operation, amount)
                        self.assertFalse(invalid)
                        self.assertEqual(resolved.changes.num_molecules, total)
                        self.assertEqual(resolved.count_operation, 'absolute')

    def test_measurement_verification_does_not_depend_on_the_name_of_a_workspace(self):
        for label in ('the worksheet', 'our second demonstration', 'this exercise'):
            result, invalid = self.resolve(f'Could you increase the count in {label} by 8?')
            self.assertFalse(invalid)
            self.assertEqual(result.changes.num_molecules, 38)
            self.assertTrue(self.resolve(f'Increase the number of groups in {label} by 8.')[1])

    def test_moving_the_object_does_not_bypass_measurement_checks(self):
        for subject in ('the atom count', 'the number of hours', 'the budget', 'the molecular weight'):
            for message in (f'Add 8 molecules to {subject}.', f'{subject} should increase by 8 molecules.',
                            f'By 8 molecules, increase {subject}.', f'Increase by 8 {subject}.'):
                with self.subTest(message=message):
                    self.assertTrue(self.resolve(message)[1])
        for message in ('Add 8 hours to the count.', 'Add 8 molecules from the count.',
                        'Add 8% to the count.', 'Add 8-10 molecules to the count.',
                        'Do not add 8 molecules to the count.', 'Add 8 to the count and decrease it.',
                        'By 8 molecules; increase the count.', 'Increase the count by 8 for this round only if safe.',
                        '增加这轮的原子数8个。', '这轮的分子数增加8 hours。', '增加8个原子。'):
            with self.subTest(message=message):
                self.assertTrue(self.resolve(message)[1])
