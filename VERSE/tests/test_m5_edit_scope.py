"""One semantic edit must have the same effect across previews, retries and persistence."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from uuid import uuid4

from backend.agent.clarification import presentation_fields, remaining_fields
from backend.agent.plan_state import active_state
from backend.agent.preparation import (invalid_metric_edits, normalize_stage_request, objective_changes,
                                       repair_stage_decision, research_parameters)
from backend.services.agent_turns import pending_fields
from backend.agent.session_chat import _edit_conflicts, _partial_edit
from backend.agent.session_schemas import SemanticIntent, SessionDecision, dump_decision
from tests import TurnCase


class EditScopeTests(unittest.TestCase):
    def setUp(self):
        self.generation = {'engine': 'epso', 'num_molecules': 34, 'optimizer': {'seed': 8},
            'objectives': [{'metric': 'mw', 'mode': 'range', 'lower': 210, 'upper': 440, 'weight': 2},
                           {'metric': 'qed', 'mode': 'target', 'target': 0.7, 'softness': 0.2}]}
        self.rules = [{'metric': 'molecular_weight', 'op': 'gte', 'value': 200},
                      {'metric': 'molecular_weight', 'op': 'lt', 'value': 480},
                      {'metric': 'hbd', 'op': 'lte', 'value': 4}]
        self.requirements = {'prefilters': self.rules, 'postprocessing_enabled': False,
                             'ranking': {'sort_by': 'qed', 'descending': True, 'top_k': 8}}
        self.state = {'workflow_preferences': {'generation': self.generation,
                                                'research_requirements': self.requirements},
                      'assets': {'protein_context_id': str(uuid4())}}

    def test_property_aliases_are_local_to_each_destination_on_retry_and_removal(self):
        first = SemanticIntent(intent='modify_plan', changes={
            'objectives': [{'metric': 'molecular_weight', 'upper': 410}],
            'prefilters': [{'metric': 'heavy_atom_count', 'op': 'lte', 'value': 30}],
            'ranking': {'sort_by': 'mw', 'summary_metrics': ['heavy_atom_count']}})
        retry = SemanticIntent(intent='modify_plan', changes={
            'objectives': [{'metric': 'MW', 'upper': 410}],
            'prefilters': [{'metric': 'heavy_atoms', 'op': 'lte', 'value': 30}],
            'ranking': {'sort_by': 'molecular_weight', 'summary_metrics': ['heavy_atoms']}})
        self.assertFalse(_edit_conflicts(retry, first))
        self.assertEqual(first.changes.objectives, [{'metric': 'mw', 'upper': 410}])
        protected = SemanticIntent(intent='modify_plan', preserve=['objectives.molecular_weight'],
                                   changes=first.changes)
        self.assertEqual(_edit_conflicts(protected, None), {'objectives.mw'})
        kept = _partial_edit(protected, None, {'objectives.molecular_weight'}, 'en')
        self.assertIsNone(kept.changes.objectives)
        self.assertEqual(kept.changes.ranking, retry.changes.ranking)
        remove = SemanticIntent(intent='modify_plan', removed=['objectives.molecular_weight'])
        self.assertEqual(objective_changes(self.generation, remove), self.generation['objectives'][1:])

    def test_sparse_target_uses_matching_original_or_defaults_only(self):
        from genova_runtime.epso_objectives import DEFAULT_OBJECTIVES
        edit = SemanticIntent(intent='modify_plan', changes={'engine': 'epso',
            'objectives': [{'metric': 'molecular_weight', 'upper': 230}]})
        active = SimpleNamespace(generation={'engine': 'delete'}, requirements={})
        self.assertFalse(invalid_metric_edits(active, 'epso', edit, base=self.generation))
        self.assertEqual(invalid_metric_edits(active, 'epso', edit), {'objectives.mw'})
        self.assertTrue(invalid_metric_edits(active, 'delete', edit, base=self.generation))
        edit.changes.objectives[0]['upper'] = 410
        expected = deepcopy(DEFAULT_OBJECTIVES)
        next(rule for rule in expected if rule['metric'] == 'mw')['upper'] = 410
        self.assertEqual(objective_changes({'engine': 'epso'}, edit), expected)
        self.assertEqual(objective_changes(self.generation, edit)[0],
                         {**self.generation['objectives'][0], 'upper': 410})

    def test_incompatible_definitions_never_become_objectives_or_duplicate_questions(self):
        metrics = ['sa_score', 'lipinski_violations', 'exact_molecular_weight', 'reference_similarity']
        intent = SemanticIntent(intent='modify_plan', changes={'top_k': 5, 'objectives': [
            *({'metric': key, 'mode': 'target', 'target': 0.5} for key in metrics),
            {'metric': 'molecular_weight', 'upper': 400}]})
        invalid = invalid_metric_edits(active_state(self.state), 'epso', intent)
        self.assertEqual(invalid, {'objectives.' + key for key in metrics})
        kept = _partial_edit(intent, None, invalid, 'fr')
        self.assertEqual(kept.changes.objectives, [{'metric': 'mw', 'upper': 400}])
        self.assertEqual([q.question for q in kept.unresolved_parameters], ['Which objectives should I use?'])

    def test_question_identity_survives_reissue_and_method_change(self):
        intent = SemanticIntent(intent='modify_plan', changes={'top_k': 5,
            'objectives': [{'metric': 'molecular_weight', 'upper': 100}]})
        kept = _partial_edit(intent, None, {'objectives.mw'}, 'zh')
        fields = pending_fields(self.state, {}, kept, None)
        self.assertEqual([f['edit_key'] for f in fields], ['objectives.mw'])
        fields[0]['requirement'] = 'Arbitrary localized wording'
        pending = [fields[0]['requirement'], 'Another question']
        state = {'pending_requirements': pending,
                 'pending_clarification_fields': presentation_fields(pending, fields)}
        for remaining in (remaining_fields(state, {}, {'objectives.mw'}),
                          remaining_fields(state, {}, engine='surfgen', changing_method=True)):
            self.assertEqual([f['requirement'] for f in remaining], ['Another question'])
        self.assertEqual(len(remaining_fields(state, {}, {'prefilters.molecular_weight'})), 2)

    def test_invalid_bound_does_not_cancel_an_independent_removal(self):
        intent = SemanticIntent(intent='modify_plan', removed=['objectives.molecular_weight'],
            changes={'objectives': [{'metric': 'qed', 'target': 2}]})
        invalid = invalid_metric_edits(active_state(self.state), 'epso', intent)
        self.assertEqual(invalid, {'objectives.qed'})
        kept = _partial_edit(intent, None, invalid, 'en')
        self.assertEqual(objective_changes(self.generation, kept), self.generation['objectives'][1:])

    def test_metric_scopes_keep_unedited_bounds_and_independent_lists(self):
        before = deepcopy(self.state)
        intent = SemanticIntent(intent='modify_plan', changes={
            'objectives': [{'metric': 'mw', 'upper': 420}],
            'prefilters': [{'metric': 'mw', 'op': 'gt', 'value': 190}],
            'ranking': {'filters': [{'metric': 'mw', 'op': 'lte', 'value': 400}]}})
        config, requirements = research_parameters(self.state, intent)
        expected = deepcopy(self.generation)
        expected['objectives'][0]['upper'] = 420
        self.assertEqual(config, expected)
        self.assertEqual(requirements['prefilters'], [{'metric': 'molecular_weight', 'op': 'gt', 'value': 190}, *self.rules[1:]])
        self.assertEqual(requirements['ranking']['filters'][0]['value'], 400)
        self.assertEqual(requirements['ranking']['top_k'], 8)
        self.assertEqual(self.state, before)

    def test_retry_disagreement_and_preservation_are_metric_local(self):
        first = SemanticIntent(intent='modify_plan', preserve=['prefilters.mw'], changes={
            'objectives': [{'metric': 'mw', 'upper': 410}, {'metric': 'qed', 'target': 0.72}],
            'prefilters': [self.rules[0]], 'top_k': 5})
        retry = first.model_copy(deep=True)
        retry.changes.objectives[0]['upper'] = 460
        conflicts = _edit_conflicts(retry, first)
        self.assertEqual(conflicts, {'objectives.mw', 'prefilters.molecular_weight'})
        kept = _partial_edit(retry, first, conflicts, 'fr')
        self.assertEqual(kept.changes.objectives, [{'metric': 'qed', 'target': 0.72}])
        self.assertIsNone(kept.changes.prefilters)
        self.assertEqual(kept.changes.top_k, 5)
        self.assertEqual(len(kept.unresolved_parameters), 2)
        self.assertEqual({q.question for q in kept.unresolved_parameters},
            {'Which objective should I use for mw?', 'Which prefilter should I use for molecular_weight?'})

    def test_repair_and_reload_cannot_change_unrelated_settings_or_inputs(self):
        intent = SemanticIntent(intent='modify_plan', changes={'top_k': 3}, preserve=['inputs', 'objectives'])
        deps = SimpleNamespace(session_context=self.state, safety_assessment={})
        echo = {'generation_request': {'engine': 'epso', 'num_molecules': 78, 'optimizer': {'seed': 99}},
                'prefilter_request': []}
        output = SessionDecision(message='Review', operation='plan', command_evidence='Edit',
            future_selection={'sort_by': 'mw', 'top_k': 11}, postprocessing_choice='run',
            postprocessing_evidence='Edit', assets={'protein_context_id': uuid4()},
            site_request={'center': [1, 2, 3]}, **echo)
        preview = normalize_stage_request(deps, output, 'Edit', semantic=intent)
        restored = SessionDecision.model_validate(dump_decision(preview))
        revised = repair_stage_decision(deps, restored, echo, 'Edit', semantic=intent)
        workflow = revised.task_plan.workflow
        self.assertEqual(workflow.generation.model_dump(), self.generation)
        self.assertEqual(workflow.selection.model_dump(), {**self.requirements['ranking'], 'top_k': 3})
        self.assertEqual(workflow.postprocessing.model_dump(), {'enabled': False, 'prefilters': self.rules})
        self.assertFalse(revised.assets)
        self.assertIsNone(revised.site_request)
        self.assertIsNone(revised.postprocessing_choice)
        self.assertIsNone(revised.prefilter_request)
        self.assertEqual(workflow.protein_context_id, self.state['assets']['protein_context_id'])


class SavedEditScope(TurnCase):
    def start(self):
        seed = {'dataset_id': str(uuid4()), 'file_id': str(uuid4())}
        self.session.assets['optimization_seed'] = seed
        original = deepcopy(self.draft('epso', seed_source=seed, postprocessing={'enabled': False,
            'prefilters': [{'metric': 'mw', 'op': 'lt', 'value': 460}]}))
        self.turns[self.proposals[0].turn_id] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        return original

    async def test_formal_save_ignores_planner_echoes(self):
        original = self.start()
        message = '只调整 mw 优化目标上限，保留原有预筛。'
        turn = await self.send(message, 'modify_plan', requires_planning=True, preserve=['prefilters'],
            changes={'objectives': [{'metric': 'mw', 'upper': 430}]},
            primary={'operation': 'plan', 'command_evidence': message, 'message': '请核对目标。',
                     'generation_request': {'engine': 'epso', 'num_molecules': 18, 'optimizer': {'seed': 7}},
                     'prefilter_request': [{'metric': 'mw', 'op': 'lt', 'value': 430}],
                     'future_selection': {'top_k': 2}, 'postprocessing_choice': 'run',
                     'postprocessing_evidence': message})
        expected = original['definition']['workflow']
        next(item for item in expected['generation']['objectives'] if item['metric'] == 'mw')['upper'] = 430
        self.assertEqual(self.task.task_plan['definition']['workflow'], expected)
        self.assertEqual(self.task.workflow_preferences['generation'], expected['generation'])
        self.assertEqual(self.proposals[-1].payload['task_plan']['workflow'], expected)
        self.assertEqual(turn.response['proposal_id'], str(self.proposals[-1].id))
        self.assertEqual([item.status for item in self.proposals], ['stale', 'pending'])

    async def test_staged_objective_survives_independent_filter_edit_and_finish(self):
        original = self.start()
        await self.send('先暂存 mw 目标下限', 'modify_plan', edit_mode='hold',
                        changes={'objectives': [{'metric': 'mw', 'lower': 265}]})
        expected = deepcopy(original['definition']['workflow'])
        next(item for item in expected['generation']['objectives'] if item['metric'] == 'mw')['lower'] = 265
        self.assertEqual(self.task.workflow_preferences['generation'], expected['generation'])
        await self.send('只取消预筛', 'modify_plan', preserve=['objectives'], changes={'prefilters': []})
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.task.workflow_preferences['generation'], expected['generation'])
        await self.send('完成编辑，显示方案', 'modify_plan', edit_mode='finish')
        expected['postprocessing']['prefilters'] = []
        self.assertEqual(self.task.task_plan['definition']['workflow'], expected)
        self.assertEqual([item.status for item in self.proposals], ['stale', 'pending'])

    async def test_invalid_objective_keeps_independent_staged_rule_and_discard_restores_original(self):
        original = self.start()
        await self.send('暂存目标和预筛调整', 'modify_plan', edit_mode='hold', changes={
            'objectives': [{'metric': 'mw', 'upper': 100}],
            'prefilters': [{'metric': 'mw', 'op': 'lte', 'value': 455}]})
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['generation'], original['definition']['workflow']['generation'])
        self.assertEqual(prefs['postprocessing']['prefilters'], [{'metric': 'molecular_weight', 'op': 'lte', 'value': 455}])
        self.assertEqual(self.task.task_plan, original)
        await self.send('放弃暂存修改', 'undo', edit_mode='discard')
        self.assertEqual(self.task.workflow_preferences['postprocessing']['prefilters'],
                         original['definition']['workflow']['postprocessing']['prefilters'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([item.status for item in self.proposals], ['pending'])
        self.execute.assert_not_called()
