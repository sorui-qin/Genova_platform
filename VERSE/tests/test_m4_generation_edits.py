"""Offline semantic edits using the same staged settings and signed proposal across turns."""
from copy import deepcopy
import unittest

from pydantic import ValidationError

from backend.agent.plan_state import checked_settings
from backend.agent.session_schemas import SemanticIntent
from backend.services.agent_turns import condition_met
from tests import TurnCase


class NumericSettings(unittest.TestCase):
    def test_numeric_delta_has_no_authority_or_resource_fields(self):
        for key in ('engine', 'num_molecules', 'objectives', 'edit_spec_id', 'owner_user_id',
                    'automation', 'approved', 'budget_multiplier', 'num_swarms'):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                SemanticIntent(intent='modify_plan', generation={key: 1})
        for value in (True, '8', None, {'seed': 8}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                SemanticIntent(intent='modify_plan', generation={'seed': value})

    def test_values_are_verified_with_their_own_labels(self):
        source = {'engine': 'surfgen', 'num_molecules': 48}
        message = 'seed=71, beam_size=330, max_steps=80'
        self.assertEqual(checked_settings(message, source, {'seed': 330, 'beam_size': 71, 'max_steps': 80}),
                         {'max_steps': 80})
        for text in ('seed=71.5', 'seed=71%', 'seed=-71', 'seed=71 or 80', 'do not set seed to 71',
                     'seed=71, seed=72', 'other_seed=71', 'ECloudGen seed=71'):
            with self.subTest(text=text):
                self.assertFalse(checked_settings(text, source, {'seed': 71}))

    def test_fixed_settings_and_joint_limits(self):
        self.assertFalse(checked_settings('seed=7', {'engine': 'delete'}, {'seed': 7}))
        self.assertFalse(checked_settings('seed=7', {'engine': 'surfgen', 'num_molecules': 1200}, {'seed': 7}))
        for engine, text, settings in (
                ('epso', 'num_particles=500, num_steps=100', {'num_particles': 500, 'num_steps': 100}),
                ('ecloudgen', 'num_clouds=256, decodes_per_cloud=1024', {'num_clouds': 256, 'decodes_per_cloud': 1024})):
            with self.subTest(engine=engine):
                self.assertEqual(checked_settings(text + ', seed=7', {'engine': engine}, {**settings, 'seed': 7}),
                                 {'seed': 7})


class GenerationEdits(TurnCase):
    async def test_invalid_setting_does_not_erase_the_other_held_values(self):
        original = deepcopy(self.draft('ecloudgen', count=35))
        turn = await self.send('先暂存，随机种子设为 0，noise=0.25，num_clouds=7，后处理以后决定。',
            'modify_plan', edit_mode='hold', generation={'seed': 0, 'noise': 0.25, 'num_clouds': 7},
            reset=['postprocessing_enabled'])
        self.assertIn('num_clouds', turn.response['message'])
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['generation']['seed'], 0)
        self.assertEqual(prefs['generation']['noise'], 0.25)
        self.assertIsNone(prefs['generation'].get('num_clouds'))
        self.assertTrue(prefs['research_requirements']['postprocessing_deferred'])
        await self.send('如果 seed=99 会怎样？', 'hypothetical', generation={'seed': 99})
        await self.send('生成数量改为 40 个', 'modify_plan', count_operand=40)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()
        await self.send('结束编辑，生成待审方案', 'modify_plan', edit_mode='finish')
        config = self.task.task_plan['definition']['workflow']['generation']
        self.assertEqual((config['seed'], config['noise'], config['target_num_molecules']), (0, 0.25, 40))
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertIsNone(self.session.active_workflow_id)

    async def test_ratio_requests_final_count_without_losing_a_verified_number(self):
        original = deepcopy(self.draft(count=48))
        await self.send('数量增加 25%，beam_size=420', 'modify_plan', count_operation='ambiguous',
                        generation={'beam_size': 420})
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertEqual(self.task.workflow_preferences['generation']['beam_size'], 420)
        self.assertEqual(self.task.task_plan, original)
        await self.send('改用 ECloudGen，数量设为 60 个', 'modify_plan', changes={'engine': 'ecloudgen'},
                        count_operand=60, count_evidence='数量设为 60 个')
        config = self.task.task_plan['definition']['workflow']['generation']
        self.assertEqual(config['target_num_molecules'], 60)
        self.assertNotIn('beam_size', config)

    async def test_assumption_cannot_enable_a_stage_or_erase_the_explicit_seed(self):
        original = deepcopy(self.draft(postprocessing={'enabled': False}))
        await self.send('暂存 seed=73，额外评估有帮助吗？', 'modify_plan', edit_mode='hold',
                        generation={'seed': 73}, changes={'postprocessing_enabled': True},
                        assumption='额外评估可能有帮助。')
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['generation']['seed'], 73)
        self.assertFalse(prefs['research_requirements'].get('postprocessing_enabled'))
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_direct_numeric_revision_preserves_other_fields(self):
        original = deepcopy(self.draft(count=26))
        await self.send('seed=6, max_steps=83', 'modify_plan', generation={'seed': 6, 'max_steps': 83})
        expected = original['definition']['workflow']
        expected['generation'].update(seed=6, max_steps=83)
        self.assertEqual(self.task.task_plan['definition']['workflow'], expected)
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])

    async def test_all_current_facts_are_compared_before_resolving_the_delta(self):
        original = deepcopy(self.draft(count=31, postprocessing={'enabled': False}))
        evidence = '如果当前是 SurfGen、数量 31 个且不做后处理'
        message = evidence + '，数量增加 6 个'
        facts = {'engine': 'surfgen', 'num_molecules': 31, 'postprocessing_enabled': False}
        request = dict(condition='current_equals', condition_evidence=evidence, condition_authorized=True,
                       count_operation='increase', count_operand=6, count_evidence='数量增加 6 个')
        await self.send(message, 'modify_plan', **request, current_equals={**facts, 'postprocessing_enabled': True})
        self.assertEqual(self.task.task_plan, original)
        await self.send(message, 'modify_plan', **request, current_equals=facts)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 37)
        self.execute.assert_called_once()
        self.assertIsNone(self.session.active_workflow_id)

    def test_unresolved_or_unverifiable_facts_cannot_authorize_changes(self):
        self.draft(count=31)
        self.session.pending_requirements = ['num_molecules']
        for condition, expected in (('current_equals', {'num_molecules': 31}), ('current_equals', {}),
                                    ('unknown', {}), ('engine_available', {'engine': 'surfgen'})):
            intent = SemanticIntent(intent='modify_plan', changes={'postprocessing_enabled': False},
                condition=condition, condition_authorized=True, current_equals=expected, condition_evidence='31')
            self.assertFalse(condition_met(self.snapshot(), intent, '31', False))
        with self.assertRaises(ValidationError):
            SemanticIntent(intent='modify_plan', current_equals={'approved': True})
