"""Offline invariants for routed quantities and literal generation parameters."""
from copy import deepcopy
from types import SimpleNamespace
import unittest

from backend.agent.count_edit import named_number, resolve_count, verified_target
from backend.agent.session_chat import _edit_conflicts, _partial_edit
from backend.agent.session_schemas import SemanticIntent
from tests import TurnCase


class CountEvidence(unittest.TestCase):
    def test_integer_representations_agree_before_retry_and_resolution(self):
        for operation, text, total in (('absolute', 'Generate 18 molecules', 18),
                                       ('increase', 'Increase the count by 18', 58)):
            fields = dict(intent='modify_plan', count_object='num_molecules', count_operation=operation,
                          count_evidence=text, changes={'num_molecules': 18})
            first = SemanticIntent(**fields, count_operand='0018')
            self.assertIs(type(first.count_operand), int)
            self.assertFalse(_edit_conflicts(SemanticIntent(**fields, count_operand=18), first))
            result, invalid = self.resolve(text, '0018', operation, changes=fields['changes'])
            self.assertFalse(invalid)
            self.assertEqual(result.changes.num_molecules, total)
            self.assertTrue(self.resolve(text, '18', operation, changes={'num_molecules': 19})[1])
            self.assertTrue(self.resolve(text, '18', operation, limit=total - 1)[1])

    def test_invalid_operands_cannot_borrow_the_explicit_integer(self):
        for value in (None, '', ' ', '+8', '-8', '8e0', '8.0', '8-9', '8%', '%', '0' * 32 + '8', 8.5):
            with self.subTest(value=value):
                self.assertTrue(self.resolve('Generate 8 molecules', value, 'absolute',
                                             changes={'num_molecules': 8})[1])
        with self.assertRaises(ValueError):
            SemanticIntent(intent='modify_plan', count_operand=True)
        self.assertTrue(self.resolve('Generate 9 molecules', '8', 'absolute')[1])

    def resolve(self, text, operand, operation, *, quote=None, current=40, limit=100, audit=None, **fields):
        state = SimpleNamespace(requirements={'num_molecules': current}, workflow={},
                                generation={'engine': 'surfgen', 'num_molecules': 11})
        intent = SemanticIntent(intent='modify_plan', count_operation=operation, count_operand=operand,
                                count_object='num_molecules', count_evidence=text if quote is None else quote, **fields)
        return resolve_count(text, intent, state, limit, audit=audit)

    def test_structured_total_is_independent_of_excerpt_format(self):
        for text, quote in (
                ('第 3 轮，给这批候选留 ４２ 个。', '，给这批候选留42个！'),
                ('Pour ce lot   de ４２ molécules.', 'Pour ce lot de 42 molécules'),
                ('候補は４２個です。', '42'),
                ('seed=142; 42 molecules', '４２'),
                ('42', '42'),
                ('这次想要四十二个分子。', '四十二个'),
                ('Forty-two (42) molecules.', 'Forty-two (42) molecules'),
                ('42（四十二）个分子', '42（四十二）个分子')):
            with self.subTest(text=text):
                audit = {}
                result, invalid = self.resolve(text, 42, 'absolute', quote=quote, audit=audit)
                self.assertFalse(invalid)
                self.assertEqual(result.changes.num_molecules, 42)
                self.assertIsNone(result.count_operand)
                self.assertEqual(audit, {})

    def test_structured_count_is_not_an_english_sentence_template(self):
        for text, excerpt in (('A molecule count of 53 for review', 'molecule count of 53'),
                              ('Fixer le nombre à 53 maintenant', 'nombre à 53'),
                              ('Ajusta la cantidad a 53 por favor', 'cantidad a 53')):
            with self.subTest(text=text):
                result, rejected = self.resolve(text, 53, 'absolute', quote=excerpt)
                self.assertFalse(rejected)
                self.assertEqual(result.changes.num_molecules, 53)
        for text in ('53 mg', '53 Da', '53 steps', '53 hours'):
            self.assertTrue(self.resolve(text, 53, 'absolute', quote='53')[1])

    def test_narrow_excerpt_keeps_source_constraints(self):
        for text in ('count=142', 'count=4 2', 'count=42.5', 'count=-４２', 'count=42%',
                     'score=42', '42 hours', 'Do not generate 42 molecules',
                     '“Generate 42 molecules”', 'count=42; 43 molecules', '43 molecules; count=42',
                     '42 or 43', '43 or 42', '42; 42', '42（四十三）个分子'):
            with self.subTest(text=text):
                self.assertTrue(self.resolve(text, 42, 'absolute', quote='42')[1])
        self.assertTrue(self.resolve('一百四十二个分子', 42, 'absolute', quote='四十二个')[1])
        self.assertTrue(self.resolve('By 42 molecules, decrease the count', 42, 'increase', quote='42')[1])
        for fields in ({'ambiguities': ['unclear']}, {'condition': 'count_in_range'},
                       {'condition': 'current_equals', 'condition_evidence': 'count=42',
                        'condition_authorized': True, 'current_equals': {'num_molecules': 42}}):
            self.assertTrue(self.resolve('count=42', 42, 'absolute', quote='42', **fields)[1])

    def test_comparison_cannot_supply_the_delta_or_replace_the_staged_base(self):
        active = SimpleNamespace(requirements={'num_molecules': 40}, workflow={'generator': 'surfgen'},
                                 generation={'engine': 'surfgen', 'num_molecules': 11})
        intent = SemanticIntent(intent='modify_plan', count_object='num_molecules', count_operand=8,
                                count_operation='increase', count_evidence='8', condition='current_equals',
                                condition_authorized=True, condition_evidence='count=40',
                                current_equals={'num_molecules': 40})
        text = 'count=40, increase by 8'
        result, invalid = resolve_count(text, intent, active, 100)
        self.assertFalse(invalid)
        self.assertEqual(result.changes.num_molecules, 48)
        self.assertTrue(resolve_count(text, intent.model_copy(update={'intent': 'hypothetical'}), active, 100)[1])
        self.assertTrue(resolve_count(text, intent.model_copy(update={
            'count_operand': 40, 'count_evidence': '40'}), active, 100)[1])

    def test_structured_delta_and_rejection_diagnostics(self):
        for text, quote in (('Increase by forty-two molecules', 'forty-two'),
                            ('数量增加 ４２ 个', '42')):
            result, invalid = self.resolve(text, 42, 'increase', quote=quote)
            self.assertFalse(invalid)
            self.assertEqual(result.changes.num_molecules, 82)
        for text, options, reason in (
                ('Increase by 41', {}, 'insufficient_evidence'),
                ('Increase by 42', {'quote': ''}, 'insufficient_evidence'),
                ('Decrease by 42', {}, 'conflict'),
                ('Increase by 42', {'current': None}, 'missing_base'),
                ('Increase by 42', {'limit': 81}, 'out_of_range')):
            with self.subTest(reason=reason):
                audit = {}
                self.assertTrue(self.resolve(text, 42, 'increase', audit=audit, **options)[1])
                self.assertEqual(audit, {'count_rejection': reason})

    def test_local_measurement_does_not_require_a_command_grammar(self):
        for quote, operation, expected in (
                ('Pour cette série de molécules je voudrais 8 au total', 'absolute', 8),
                ('８個だけ分子数を増やしてください', 'increase', 48),
                ('把这轮备选的分子数量再减少 8 个', 'decrease', 32),
                ('By 8 molecules, increase the draft count', 'increase', 48)):
            text = f'Do not change the other 3 settings. {quote}; top_k=5.'
            with self.subTest(text=text):
                result, invalid = self.resolve(text, 8, operation, quote=quote)
                self.assertFalse(invalid)
                self.assertEqual(result.changes.num_molecules, expected)
                self.assertIsNone(verified_target(text, 40, 'num_molecules'))

    def test_independent_labels_and_trailing_context(self):
        for text, quote in (
                ('这场讨论后我们准备用的数量调整到42个吧', '数量调整到42个'),
                ('In our second review we need 42 molecules with seed 307', '42 molecules'),
                ('Seed 307 with 42 molecules', '42 molecules')):
            with self.subTest(text=text):
                edit, invalid = self.resolve(text, 42, 'absolute', quote=quote)
                self.assertFalse(invalid)
                self.assertEqual(edit.changes.num_molecules, 42)
        self.assertTrue(named_number('Seed 307 with 42 molecules', 'surfgen', 'seed', 307))
        for text in ('把种子调到42', 'Keep the residue count at 42', '更改位点总数为42'):
            self.assertTrue(self.resolve(text, 42, 'absolute')[1])

    def test_exact_proportions_and_destinations(self):
        for text, operation, operand, expected in (
                ('数量增加 25%', 'percent_increase', 25, 50),
                ('数量减少 25%', 'percent_decrease', 25, 30),
                ('数量降到 25%', 'percent_of', 25, 10),
                ('数量降到 25 个', 'absolute', 25, 25),
                ('数量调为 1.25 倍', 'multiply', '1.25', 50),
                ('Increase the count by 12.5%', 'percent_increase', '12.5', 45),
                ('分子数 × 2', 'multiply', 2, 80)):
            with self.subTest(text=text):
                result, invalid = self.resolve(text, operand, operation)
                self.assertFalse(invalid)
                self.assertEqual(result.changes.num_molecules, expected)
                self.assertIsNone(result.count_operand)
                self.assertEqual(result.count_operation, 'absolute')
                self.assertEqual(self.resolve(text, operand, operation, limit=expected - 1)[1], True)

    def test_reject_conflicts_and_partial_tokens(self):
        for text, quote, operation in (
                ('数量增加 − 8 个', '8 个', 'increase'),
                ('数量增加 0.8 个', '8 个', 'increase'),
                ('分子数改为 8.5', '分子数改为 8', 'absolute'),
                ('分子数改为 18 个', '8 个', 'absolute'),
                ('Set the count to 8–12', 'Set the count to 8', 'absolute'),
                ('Increase the count by 8%', 'Increase the count by 8', 'increase'),
                ('Decrease the count by 8', 'Decrease the count by 8', 'increase'),
                ('Increase the count to 8', 'Increase the count to 8', 'increase'),
                ('数量增加 8%', '数量增加 8%', 'percent_of'),
                ('数量降到 8%', '数量降到 8%', 'percent_decrease'),
                ('分子数增加 8 个', '分子数减少 8 个', 'decrease'),
                ('count=8; count=9', 'count=8', 'absolute'),
                ('Set the step count to 8', 'count to 8', 'absolute'),
                ('Top K = 8', 'K = 8', 'absolute'),
                ('最大生长步数设为 8', '设为 8', 'absolute'),
                ('beam_size=8', 'beam_size=8', 'absolute')):
            with self.subTest(text=text):
                self.assertTrue(self.resolve(text, 8, operation, quote=quote, current=50)[1])

    def test_no_rounding_or_implicit_base(self):
        for current, operand in ((None, 25), (41, 25), (40, '25.000000000000000001'), (40, 100)):
            with self.subTest(current=current, operand=operand):
                result, invalid = self.resolve(f'数量减少 {operand}%', operand, 'percent_decrease', current=current)
                self.assertTrue(invalid)
                self.assertNotIn('num_molecules', result.changes.model_fields_set)
        self.assertTrue(self.resolve('数量增加 25%', 25, 'percent_increase', changes={'num_molecules': 50})[1])

    def test_disputed_operand_does_not_reappear_on_revalidation(self):
        first = SemanticIntent(intent='modify_plan', count_operand=25, count_operation='percent_of',
                               count_object='num_molecules', count_evidence='数量调整到 25%', generation={'seed': 8})
        retry = first.model_copy(update={'count_operation': 'percent_increase'})
        conflicts = _edit_conflicts(retry, first)
        self.assertEqual(conflicts, {'num_molecules'})
        kept = _partial_edit(retry, first, conflicts, 'en')
        saved = SemanticIntent.model_validate(kept.model_dump(exclude_unset=True))
        self.assertIsNone(saved.count_value)
        self.assertEqual(saved.generation, {'seed': 8})

    def test_literal_belongs_to_its_label(self):
        for text in ('第 3 轮随机种子就用 71 吧', 'Pour ce lot, 71 pour seed.', 'seed=71 beam_size=320'):
            self.assertTrue(named_number(text, 'surfgen', 'seed', 71), text)
        for text in ('seed=−71', 'seed=71.1', 'seed=71,5', 'seed=71%', 'seed=71 or 72',
                     'seed=72 beam_size=71', 'beam_size=71 seed', 'seed=71e2', 'increase seed by 71'):
            self.assertFalse(named_number(text, 'surfgen', 'seed', 71), text)


class StagedCount(TurnCase):
    async def test_rejected_count_and_unchanged_method_do_not_open_an_edit(self):
        plan = deepcopy(self.draft(count=31))
        prefs = deepcopy(self.task.workflow_preferences)
        turn = await self.send('Keep SurfGen. Generate 45 molecules.', 'modify_plan', edit_mode='hold',
            count_object='num_molecules', count_operand='44', count_evidence='Generate 45 molecules',
            changes={'num_molecules': 44, 'engine': 'surfgen'})
        self.assertEqual(turn.audit['count_rejection'], 'insufficient_evidence')
        self.assertFalse(turn.audit['semantic_intent'].get('reselect'))
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual(self.task.workflow_preferences, prefs)
        self.assertEqual(self.task.task_plan, plan)
        self.execute.assert_not_called()

    async def test_each_change_uses_the_latest_held_value(self):
        original = deepcopy(self.draft('ecloudgen', count=32))
        for text, operation, operand, expected in (
                ('分子数增加 25%', 'percent_increase', 25, 40),
                ('分子数改为 1.5 倍', 'multiply', '1.5', 60),
                ('分子数减少 8 个', 'decrease', 8, 52)):
            turn = await self.send(text, 'modify_plan', edit_mode='hold', count_object='target_num_molecules',
                                   count_operation=operation, count_operand=operand, count_evidence=text)
            self.assertEqual(turn.audit['semantic_intent']['changes']['num_molecules'], expected)
            self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], expected)
            self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_inexact_percentage_does_not_erase_an_independent_assignment(self):
        original = deepcopy(self.draft(count=31))
        await self.send('数量增加 25%，seed=71', 'modify_plan', count_operation='percent_increase',
                        count_object='num_molecules', count_operand=25, count_evidence='数量增加 25%',
                        generation={'seed': 71})
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertEqual(self.task.workflow_preferences['generation']['seed'], 71)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()
