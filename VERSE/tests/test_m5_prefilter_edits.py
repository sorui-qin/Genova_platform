"""Sparse prefilter edits against saved proposals and their staged projections."""
from copy import deepcopy
from types import SimpleNamespace

from backend.agent.plan_state import active_state
from backend.agent.preparation import invalid_metric_edits, invalid_selection_fields, research_parameters
from backend.agent.session_schemas import SemanticIntent
from tarpass.filters import DEFAULT_PREFILTERS
from tests import TurnCase


class PrefilterEdits(TurnCase):
    def original_card(self, enabled=False):
        original = deepcopy(self.draft(postprocessing={'enabled': enabled}))
        self.turns[self.proposals[0].turn_id] = SimpleNamespace(
            session_id=self.session.id, research_task_id=self.task.id)
        self.assertEqual(original['definition']['workflow']['postprocessing']['prefilters'], DEFAULT_PREFILTERS)
        self.assertNotIn('prefilters', self.task.workflow_preferences['research_requirements'])
        return original

    async def test_single_bound_replaces_only_its_side_on_disabled_card(self):
        original = self.original_card()
        expected = deepcopy(original['definition']['workflow'])
        rule = {'metric': 'qed', 'op': 'gte', 'value': 0.62}
        expected['postprocessing']['prefilters'][0] = rule
        message = '只把预筛 QED 下限改成大于等于 0.62。'
        await self.send(message, 'modify_plan', changes={'prefilters': [rule]}, requires_planning=True,
                        primary={'operation': 'plan', 'command_evidence': message, 'message': '请核对预筛条件。',
                                 'prefilter_request': [rule]})
        self.assertEqual(self.task.task_plan['definition']['workflow'], expected)
        self.assertEqual(self.proposals[-1].payload['task_plan']['workflow'], expected)
        self.assertEqual(self.proposals[0].payload['task_plan'], original['definition'])
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertNotIn('postprocessing_enabled', self.task.workflow_preferences['research_requirements'])
        self.assertIsNone(self.session.active_workflow_id)

    async def test_staged_edits_keep_opposite_bound_and_publish_together(self):
        original = self.original_card(enabled=True)
        upper = {'metric': 'qed', 'op': 'lt', 'value': 0.9}
        lower = {'metric': 'qed', 'op': 'gt', 'value': 0.55}
        await self.send('暂存预筛 QED 小于 0.9', 'modify_plan', edit_mode='hold', changes={'prefilters': [upper]})
        await self.send('再把 QED 下限调到大于 0.55', 'modify_plan', changes={'prefilters': [lower]})
        expected = [lower, *DEFAULT_PREFILTERS[1:], upper]
        self.assertEqual(self.task.workflow_preferences['postprocessing']['prefilters'], expected)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])
        await self.send('完成编辑，显示方案', 'modify_plan', edit_mode='finish')
        self.assertEqual(self.task.task_plan['definition']['workflow']['postprocessing'],
                         {'enabled': True, 'prefilters': expected})
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])

    async def test_restore_implicit_defaults_does_not_record_a_user_choice(self):
        original = self.original_card()
        await self.send('暂存取消预筛', 'modify_plan', edit_mode='hold', changes={'prefilters': []})
        rule = {'metric': 'hbd', 'op': 'lte', 'value': 3}
        await self.send('增加 HBD 预筛上限 3', 'modify_plan', changes={'prefilters': [rule]})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['prefilters'], [rule])
        await self.send('恢复原预筛', 'undo', edit_mode='restore', restore_field='prefilters')
        self.assertNotIn('prefilters', self.task.workflow_preferences['research_requirements'])
        self.assertEqual(self.task.workflow_preferences['postprocessing']['prefilters'], DEFAULT_PREFILTERS)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    def test_validation_checks_retained_bounds_only_for_current_card(self):
        rule = {'metric': 'qed', 'op': 'lte', 'value': 0.4}
        intent = SemanticIntent(intent='modify_plan', changes={'prefilters': [rule]})
        self.assertEqual(research_parameters(self.snapshot(), intent)[1]['prefilters'], [rule])
        self.original_card()
        state = self.snapshot()
        active = active_state(state)
        self.assertEqual(invalid_metric_edits(active, 'surfgen', intent), {'prefilters.qed'})
        self.assertEqual(invalid_selection_fields(intent.changes, active.selection_inputs(intent.changes)),
                         {'prefilters'})
        with self.assertRaises(ValueError):
            research_parameters(state, intent)
        self.assertNotIn('prefilters', research_parameters(state)[1])
        remove = SemanticIntent(intent='modify_plan', removed=['prefilters.qed'])
        self.assertEqual(research_parameters(state, remove)[1]['prefilters'], DEFAULT_PREFILTERS[1:])
        reset = SemanticIntent(intent='modify_plan', reset=['prefilters'])
        self.assertEqual(research_parameters(state, reset)[1]['prefilters'], DEFAULT_PREFILTERS)

    def test_only_explicit_defaults_follow_a_method_switch(self):
        self.original_card()
        state = self.snapshot()
        rule = {'metric': 'hbd', 'op': 'lte', 'value': 3}
        switch = SemanticIntent(intent='modify_plan', changes={'engine': 'ecloudgen', 'prefilters': [rule]})
        self.assertEqual(research_parameters(state, switch)[1]['prefilters'], [rule])
        state['workflow_preferences']['research_requirements']['prefilters'] = deepcopy(DEFAULT_PREFILTERS)
        self.assertEqual(research_parameters(state, switch)[1]['prefilters'], [*DEFAULT_PREFILTERS, rule])
