"""Offline edits against the same in-memory task, signed proposal and session across turns."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from backend.agent.facts import default_count
from backend.agent.plan_state import active_state
from backend.models import WorkflowRun
from backend.services import agent_sessions, agent_turns, task_plans
from backend.services.workflows import WorkflowError
from backend.utils import utcnow
from tests import TurnCase


class StagingTests(TurnCase):
    async def test_explicit_default_is_a_choice_only_once(self):
        count = default_count('surfgen')
        self.draft(count=count)
        self.assertNotIn('num_molecules', self.task.workflow_preferences['research_requirements'])
        first = await self.send(f'暂存 {count} 个分子', 'modify_plan', edit_mode='hold',
                                changes={'num_molecules': count})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], count)
        await self.send(f'暂存 {count} 个分子', 'modify_plan', edit_mode='hold', changes={'num_molecules': count})
        binding = task_plans.edit_binding(self.task)
        self.assertEqual(binding['source_turn_id'], str(first.id))
        self.assertNotIn('num_molecules', binding['original_choices']['research_requirements'])
        self.assertEqual([p.status for p in self.proposals], ['pending'])

    async def test_unsupported_selection_isolated_from_valid_fields(self):
        plan = deepcopy(self.draft(count=31, selection={'top_k': 6}))
        turn = await self.send('先把目标改为 57 个，按估值指标列候选。', 'modify_plan',
            changes={'num_molecules': 57, 'ranking': {'sort_by': 'not_a_metric', 'top_k': 3}})
        self.assertEqual(self.task.task_plan, plan)
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['research_requirements']['num_molecules'], 57)
        self.assertNotEqual((prefs['research_requirements'].get('ranking') or {}).get('top_k'), 3)
        self.assertIn('_hold_plan', prefs)
        self.assertIn('排序', turn.response['message'])
        self.assertEqual(turn.audit['rejected_selection_fields'], ['ranking'])

    async def test_unknown_property_does_not_replace_existing_filter(self):
        plan = deepcopy(self.draft(count=43, postprocessing={'enabled': True,
            'prefilters': [{'metric':'qed', 'op':'gte', 'value': 0.4}]}))
        turn = await self.send('按这个自定义参考属性预筛。', 'modify_plan',
            changes={'prefilters': [{'metric':'unavailable_property', 'op':'lt', 'value':5}]})
        self.assertEqual(self.task.task_plan, plan)
        self.assertFalse(task_plans.edit_binding(self.task))
        self.assertIn('筛选', turn.response['message'])

    async def test_explicit_hold_can_be_discarded_before_first_value(self):
        plan = deepcopy(self.draft(count=21))
        self.turns[self.proposals[0].turn_id] = SimpleNamespace(
            session_id=self.session.id, research_task_id=self.task.id)
        await self.send('暂存本次编辑，生成规模等我决定。', 'modify_plan', edit_mode='hold',
            unresolved_parameters=[{'id': 'num_molecules', 'question': '需要多少个？'}])
        self.assertTrue(task_plans.edit_binding(self.task))
        self.assertEqual(self.task.task_plan, plan)
        await self.send('放弃这次修改', 'undo', edit_mode='discard')
        self.assertFalse(task_plans.edit_binding(self.task))
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual(self.task.task_plan, plan)

    async def test_existing_count_control_stays_open_until_answered(self):
        self.session.pending_requirements = ['engine', 'num_molecules']
        t = await self.send('选 ECloudGen，生成规模稍后决定', 'supply_info',
            changes={'engine':'ecloudgen'}, answers_pending_question=True,
            unresolved_parameters=[{'id':'num_molecules', 'question':'希望生成多少个？'}])
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertFalse(self.task.task_plan)
        self.assertFalse(t.audit.get('primary_planned'))
        await self.send('就按 65 个生成。', 'supply_info', changes={'num_molecules':65},
            answers_pending_question=True)
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['target_num_molecules'], 65)

    def form(self, choices, remaining=()):
        turn = SimpleNamespace(id=uuid4(), client_request_id=uuid4(), audit={}, request={},
                               session_id=self.session.id, research_task_id=self.task.id)
        self.turns[turn.id] = turn
        agent_turns.save_clarification(self.db, self.session, self.task, turn, self.snapshot(),
            {'choices': choices, 'remaining': remaining, 'text': {}}, 'zh')
        return turn

    async def test_first_form_captures_choices_before_write_and_discard_restores_absence(self):
        count = default_count('surfgen')
        self.task.workflow_preferences['research_requirements'] = {
            'num_molecules': count, 'postprocessing_enabled': False}
        plan = deepcopy(self.draft(count=count, postprocessing={'enabled': False, 'prefilters': []},
                                   selection={'top_k': 5, 'descending': False}))
        proposal, = self.proposals
        self.turns[proposal.turn_id] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        self.task.workflow_preferences.update(site_request={'center': [1, 2, 3]}, unrelated='private')
        original = deepcopy(self.task.workflow_preferences)
        self.session.pending_requirements = ['postprocessing', 'engine']
        self.form({'postprocessing': True}, ['engine'])
        saved = deepcopy(task_plans.edit_binding(self.task)['original_choices'])
        self.assertFalse(saved['research_requirements']['postprocessing_enabled'])
        self.assertEqual(saved['research_requirements']['num_molecules'], count)
        self.assertNotIn('unrelated', saved)
        self.assertNotIn('_pending_edit', saved)
        revised = await self.send('改成 41 个，保留前两名', 'modify_plan',
                                  changes={'num_molecules': 41, 'top_k': 2})
        await self.send('解释一下排序设置')
        self.assertEqual(task_plans.edit_binding(self.task)['original_choices'], saved)
        self.task.workflow_preferences['unrelated'] = original['unrelated'] = 'new value'
        agent_sessions.discard_edit(self.db, self.session, self.task, SimpleNamespace(request={}, audit={}), revised.id)
        self.assertEqual(self.task.workflow_preferences, original)
        self.assertEqual(self.task.task_plan, plan)
        self.assertEqual(proposal.status, 'pending')

    async def test_hold_survives_form_and_question_until_review_requested(self):
        original = deepcopy(self.draft(count=31))
        await self.send('先暂存 64 个，模型再选，先别出方案', 'modify_plan', edit_mode='hold',
                        changes={'num_molecules': 64}, reselect=['engine'])
        self.form({'engine': 'ecloudgen'})
        self.assertFalse(self.session.pending_requirements)
        await self.send('不做后处理', 'modify_plan', changes={'postprocessing_enabled': False})
        before = deepcopy(self.task.workflow_preferences)
        await self.send('解释一下后处理的作用')
        self.assertEqual(self.task.workflow_preferences, before)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(len(self.proposals), 1)
        with self.assertRaises(WorkflowError):
            task_plans.approve(self.db, self.session, self.proposals[0])
        final = await self.send('编辑结束，请生成待审方案', 'modify_plan', edit_mode='finish')
        self.assertEqual(final.response['proposal_id'], str(self.proposals[-1].id))
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], 64)
        self.assertFalse(workflow['postprocessing']['enabled'])
        self.assertNotIn('_hold_plan', self.task.workflow_preferences)
        self.assertIsNone(task_plans.edit_binding(self.task))

    async def test_unsigned_status_prioritizes_pending_reselection_and_complete_hold(self):
        await self.send('先暂存 SurfGen 和 29 个', 'create_plan', edit_mode='hold',
                        changes={'engine': 'surfgen', 'num_molecules': 29})
        def status(target):
            return agent_turns.status_message(self.db, self.session, self.task, target, 'fr')

        self.assertIn('paused', status('phase'))
        self.assertIn('29', status('draft_count'))
        self.assertNotIn('SurfGen', status('draft_count'))
        self.assertIn('SurfGen', status('draft_engine'))
        self.session.pending_requirements = ['engine', 'target_num_molecules']
        self.assertNotIn('SurfGen', status('draft_engine'))
        self.assertIn('undecided', status('draft_count'))
        self.assertFalse(self.proposals)
        self.assertIsNone(self.task.task_plan)

    async def test_unsigned_hold_and_clear_leave_inputs_intact(self):
        assets = deepcopy(self.session.assets)
        await self.send('只记录 SurfGen 和 29 个分子', 'create_plan', edit_mode='hold',
                        changes={'engine': 'surfgen', 'num_molecules': 29})
        await self.send('跳过后处理', 'modify_plan', changes={'postprocessing_enabled': False})
        self.assertFalse(self.task.workflow_preferences['research_requirements']['postprocessing_enabled'])
        self.assertNotIn('_pending_edit', self.task.workflow_preferences)
        await self.send('清空这份草稿', 'modify_plan', edit_mode='clear')
        self.assertEqual(self.task.workflow_preferences, {'reply_language': 'zh'})
        self.assertEqual(self.session.assets, assets)
        self.assertFalse(self.proposals)

    async def test_failed_finish_keeps_the_original_binding(self):
        original = deepcopy(self.draft())
        await self.send('暂存数量 24 个', 'modify_plan', changes={'num_molecules': 24}, edit_mode='hold')
        binding = deepcopy(task_plans.edit_binding(self.task))
        with patch.object(agent_turns, 'log_failure'), patch.object(task_plans, 'save',
                side_effect=WorkflowError('PLAN_CHANGED', 'Changed', 409)):
            with self.assertRaisesRegex(AssertionError, 'PLAN_CHANGED'):
                await self.send('结束编辑并出方案', 'modify_plan', edit_mode='finish')
        self.assertEqual(task_plans.edit_binding(self.task), binding)
        self.assertTrue(self.task.workflow_preferences['_hold_plan'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.proposals[0].status, 'pending')

    async def test_method_change_keeps_the_bound_seed_until_completion(self):
        seed = {'dataset_id': str(uuid4()), 'file_id': str(uuid4())}
        self.session.assets['optimization_seed'] = seed
        self.draft('epso', seed_source=seed)
        proposal, = self.proposals
        self.turns[proposal.turn_id] = SimpleNamespace(session_id=self.session.id, research_task_id=self.task.id)
        self.task.workflow_preferences.update(seed_source=seed, postprocessing={'choice': 'skip', 'evidence': 'private'})
        held = await self.send('先把方法暂改为 SurfGen', 'modify_plan', edit_mode='hold', changes={'engine': 'surfgen'})
        saved = task_plans.edit_binding(self.task)['original_choices']
        self.assertNotIn('evidence', saved['postprocessing'])
        self.assertEqual(saved['seed_source'], seed)
        self.assertNotIn('seed_source', self.task.workflow_preferences)
        self.assertNotIn('objectives', self.task.workflow_preferences['generation'])
        self.assertEqual(self.session.assets['optimization_seed'], seed)
        agent_sessions.discard_edit(self.db, self.session, self.task, SimpleNamespace(request={}, audit={}), held.id)
        self.assertEqual(self.task.workflow_preferences['seed_source'], seed)
        self.assertEqual(self.session.input_revision, 1)

    def test_legacy_edit_never_snapshots_interim_values(self):
        self.draft(count=42)
        proposal, = self.proposals
        source = SimpleNamespace(id=uuid4(), session_id=self.session.id, research_task_id=self.task.id)
        self.turns[proposal.turn_id] = self.turns[source.id] = source
        task_plans.mark_pending_edit(self.session, self.task, source)
        task_plans.edit_binding(self.task).pop('original_choices')
        self.task.workflow_preferences['research_requirements']['num_molecules'] = 18
        task_plans.mark_pending_edit(self.session, self.task, source)
        self.assertNotIn('original_choices', task_plans.edit_binding(self.task))
        agent_sessions.discard_edit(self.db, self.session, self.task, SimpleNamespace(request={}, audit={}), source.id)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 42)
        self.assertNotIn('postprocessing_enabled', self.task.workflow_preferences['research_requirements'])
        self.assertIsNone(task_plans.edit_binding(self.task))

    async def test_choices_before_upload_survive_method_selection_and_planner_defaults(self):
        self.replace('backend.agent.inputs', 'search_inputs', return_value=[])
        self.session.assets, self.session.phase = {}, 'awaiting_upload'
        count = default_count('surfgen')
        first = await self.send(f'生成 {count} 个分子并跳过后处理，稍后提供蛋白', 'create_plan',
            changes={'num_molecules': count, 'postprocessing_enabled': False, 'prefilters': []},
            primary={'message': '请上传蛋白。', 'missing_requirements': ['protein_dataset_id', 'count', 'confirmation']})
        self.assertEqual(first.response['missing_requirements'], ['protein_dataset_id'])
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.session.assets = {'protein_dataset_id': str(uuid4())}
        self.session.pending_requirements = ['prepared_spec']
        preparation = await self.send('准备时保留已选数量，不用前筛', 'modify_plan',
            changes={'prefilters': []}, requires_planning=True,
            primary={'message': '请确认准备参数。', 'generation_request': {'engine': 'surfgen', 'num_molecules': 12},
                     'missing_requirements': ['prepared_spec', 'count', 'postprocessing']})
        self.assertEqual(preparation.response['missing_requirements'], ['prepared_spec'])
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], count)
        self.assertFalse(self.task.workflow_preferences['research_requirements']['postprocessing_enabled'])
        self.session.assets = {'protein_context_id': self.context}
        self.session.pending_requirements = ['engine']
        self.form({'engine': 'ecloudgen'})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], count)
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], count)
        self.assertEqual(workflow['postprocessing'], {'enabled': False, 'prefilters': []})
        self.assertEqual(self.proposals[0].status, 'pending')

    async def test_deferred_choice_reopens_only_after_generation(self):
        self.task.workflow_preferences['postprocessing'] = {'choice': 'run', 'evidence': 'private'}
        self.draft(postprocessing={'enabled': True})
        await self.send('等生成结束再决定后处理', 'modify_plan', reset=['postprocessing_enabled'])
        self.assertNotIn('choice', self.task.workflow_preferences['postprocessing'])
        self.assertNotIn('postprocessing_enabled', active_state(self.snapshot()).requirements)
        self.assertFalse(self.session.pending_requirements)
        self.assertFalse(self.task.task_plan['definition']['workflow']['postprocessing']['enabled'])
        workflow = self.task.task_plan['definition']['workflow']
        first = SimpleNamespace(id=uuid4(), research_task_id=self.task.id, plan_json=deepcopy(workflow))
        child = SimpleNamespace(id=uuid4(), status='succeeded', plan_json=deepcopy(workflow))
        child.plan_json['generation']['num_molecules'] = 4
        self.task.task_plan.update(state='running', run={'phase': 'workflow', 'workflow_id': str(child.id),
            'rounds': [str(first.id)], 'deadline': (utcnow() + timedelta(hours=1)).isoformat()})
        steps = [SimpleNamespace(step_key='generation', status='succeeded', job_id=None)]
        question = SimpleNamespace(response={})
        with patch.object(self.db, 'get', side_effect=lambda model, key: child if model is WorkflowRun else self.get_row(model, key)), \
                patch.object(task_plans, 'workflow_steps', return_value=steps), \
                patch.object(task_plans, 'valid_generation_count', return_value=37), \
                patch.object(task_plans, 'internal_turn', return_value=question):
            task_plans._advance(self.db, self.session)
        self.assertEqual(self.session.pending_requirements, ['postprocessing'])
        self.assertEqual(question.status, 'needs_input')
        self.assertNotIn('proposal_id', question.response)

        self.session.pending_requirements = []
        turn = SimpleNamespace(id=uuid4(), audit={})
        agent_sessions.record_postprocessing_choice(self.db, self.session, turn, 'run', '启用后处理')
        proposal = SimpleNamespace(payload={'postprocessing': {'prefilters': [], 'key_interactions': [],
                                   'reference_dataset_id': None}, 'selection': {}})
        steps.append(SimpleNamespace(step_key='postprocessing', status='skipped', job_id=None))
        with patch('backend.services.workflows.owned_workflow', return_value=first), \
                patch.object(self.db, 'get', side_effect=lambda model, key: first if model is WorkflowRun else self.get_row(model, key)), \
                patch.object(task_plans, 'workflow_steps', return_value=steps):
            task_plans.capture_postprocessing(self.db, self.session, turn, child, proposal)
        self.assertEqual(self.task.task_plan['run']['source_workflow_id'], str(first.id))
        self.assertEqual(self.task.task_plan['run']['source_workflow_ids'], [str(first.id), str(child.id)])
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertNotIn('postprocessing_deferred', self.task.workflow_preferences['research_requirements'])
