import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from backend.agent.context import compact_session, platform_capabilities
from backend.agent.catalog import CATALOG
from backend.agent.plan_state import active_state, merge_parameters
from backend.agent.schemas import TarPassConfig
from backend.agent.session_schemas import SemanticIntent
from backend.agent.preparation import research_parameters
from backend.services import agent_sessions, task_plans
from backend.services.workflows import WorkflowError
from backend.workflows import commands
from backend.workflows.commands import patch_plan
from tests import TurnCase


class StateTests(TurnCase):
    async def test_switch_to_de_novo_keeps_requirements_until_engine_choice(self):
        seed = {'dataset_id': str(uuid4())}
        self.session.assets['optimization_seed'] = seed
        self.task.workflow_preferences['seed_source'] = seed
        previous = deepcopy(self.draft('epso', seed_source=seed))
        old, = self.proposals
        signed = deepcopy((old.action_hash, old.payload, old.input_fingerprint))
        assets, revision = deepcopy(self.session.assets), self.session.input_revision
        design = SimpleNamespace(assets=dict(self.session.assets), values={}, revision=self.session.input_revision)
        self.replace(commands, 'design', return_value=design)
        changes = {'research_paradigm': 'de_novo', 'num_molecules': 73, 'postprocessing_enabled': True,
                   'prefilters': [{'metric': 'qed', 'op': 'gte', 'value': 0.57}],
                   'ranking': {'sort_by': 'docked.affinity', 'descending': False, 'top_k': 9}}
        question = await self.send('改做从头设计，生成 73 个，先筛 QED 再对接，按亲和力取前九名。',
                                   'modify_plan', changes=changes)
        self.assertEqual(question.status, 'needs_input')
        self.assertEqual(self.session.pending_requirements, ['engine'])
        self.assertEqual(question.response['missing_requirements'], ['engine'])
        self.assertEqual(question.response['clarification_fields'],
                         [{'requirement': 'engine', 'id': 'engine', 'type': 'engine'}])
        message = question.response['message']
        with self.subTest(prompt='engine'):
            for word in ('SurfGen', 'ECloudGen', '三维', 'TarPass', '选择'):
                self.assertIn(word, message)
            self.assertNotIn('EPSO', message)
            self.assertIn('更快', message)
            self.assertIn('较慢', message)
            self.assertNotRegex(message, '必然|保证|默认|推荐使用')
        self.assertIsNone(platform_capabilities(CATALOG)['default_de_novo'])
        self.assertTrue(active_state(self.snapshot()).matches(old))
        edit = agent_sessions.pending_edit(self.db, self.session, self.task)
        self.assertIsNotNone(edit)
        self.assertEqual(edit['source_turn_id'], str(question.id))
        self.assertEqual(edit['settings']['research_paradigm'], 'de_novo')
        self.assertNotIn('engine', edit['settings'])
        with self.assertRaises(WorkflowError) as caught:
            task_plans.approve(self.db, self.session, old)
        self.assertEqual(caught.exception.code, 'PENDING_EDIT')
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(self.proposals, [old])
        self.assertEqual(old.status, 'pending')
        self.assertEqual((old.action_hash, old.payload, old.input_fingerprint), signed)
        self.assertEqual(self.session.assets, assets)
        self.assertEqual(design.assets, assets)
        self.assertEqual(self.session.input_revision, revision)
        self.assertEqual(design.revision, revision)
        prefs = self.task.workflow_preferences
        self.assertNotIn('generation', prefs)
        self.assertEqual(prefs['research_requirements'], changes)
        selected = await self.send('用 ECloudGen', 'supply_info', changes={'engine': 'ecloudgen'},
                                   answers_pending_question=True)
        self.assertEqual(selected.status, 'completed')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertEqual(old.status, 'stale')
        self.assertEqual((old.action_hash, old.payload, old.input_fingerprint), signed)
        self.assertEqual(len(self.proposals), 2)
        current = self.proposals[-1]
        self.assertEqual(current.status, 'pending')
        self.assertTrue(active_state(self.snapshot()).matches(current))
        self.assertEqual(selected.response['proposal_id'], str(current.id))
        self.assertNotIn('seed_source', self.task.workflow_preferences)
        self.assertNotIn('optimization_seed', self.session.assets)
        self.assertEqual(self.session.assets['protein_context_id'], self.context)
        self.assertEqual(design.assets, self.session.assets)
        self.assertGreater(self.session.input_revision, revision)
        self.assertEqual(self.session.input_revision, design.revision)
        draft = self.task.task_plan['definition']['workflow']
        self.assertEqual(draft['generator'], 'ecloudgen')
        self.assertEqual(draft['generation']['target_num_molecules'], 73)
        self.assertNotIn('objectives', draft['generation'])
        self.assertIsNone(draft['seed_source'])
        self.assertEqual(draft['postprocessing'], {'enabled': True, 'prefilters': changes['prefilters']})
        self.assertEqual(draft['selection'], changes['ranking'])
        self.assertEqual(self.task.task_plan['version'], 2)
        self.answer.assert_not_called()

    async def test_only_verified_method_after_switch_preserves_count_but_not_optimizer(self):
        self.draft('epso', count=43)
        self.context_spec = {'capabilities': {'engine_support': {
            'surfgen': {'status': 'failed'}, 'ecloudgen': {'status': 'limited'}, 'epso': {'status': 'full'}}}}
        turn = await self.send('改为从头设计', 'modify_plan', changes={'research_paradigm': 'de_novo'})
        self.assertEqual(turn.status, 'completed')
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generator'], 'ecloudgen')
        self.assertEqual(workflow['generation']['target_num_molecules'], 43)
        self.assertNotIn('optimizer', workflow['generation'])
        self.assertIsNone(workflow['seed_source'])
        self.assertEqual(self.proposals[-1].status, 'pending')
        self.assertNotIn('批准', turn.response['message'])
        self.answer.assert_not_called()

    def test_method_inference_requires_verified_support_and_respects_reselection(self):
        intent = SemanticIntent(intent='create_plan', changes={'research_paradigm': 'de_novo'})
        for status in ('unknown', 'failed', 'incompatible', 'limited', 'full'):
            with self.subTest(status=status):
                state = {'context_spec': {'compatibility': {'models': {'surfgen': {'status': status}}}}}
                generation, _ = research_parameters(state, intent)
                self.assertEqual(generation, {'engine': 'surfgen'} if status in ('limited', 'full') else {})
                again = intent.model_copy(update={'reselect': ['engine']})
                self.assertEqual(research_parameters(state, again)[0], {})
        state['context_spec']['status'] = 'failed'
        self.assertEqual(research_parameters(state, intent)[0], {})
        self.assertEqual(research_parameters({}, intent)[0], {})

    async def test_partial_context_never_offers_or_saves_failed_engine(self):
        self.context_spec = {'compatibility': {'models': {'surfgen': {'status': 'failed'},
                                                       'ecloudgen': {'status': 'full'}}}}
        turn = await self.send('从头设计一批分子', 'create_plan',
            changes={'research_paradigm': 'de_novo', 'engine': 'surfgen', 'num_molecules': 58})
        self.assertIn('ECloudGen', turn.response['message'])
        self.assertNotIn('SurfGen', turn.response['message'])
        self.assertNotIn('generation', self.task.workflow_preferences)
        self.assertIsNone(self.task.task_plan)
        self.assertIsNone(self.session.last_error)
        await self.send('换用可用的那个', 'supply_info', changes={'engine': 'ecloudgen'})
        self.assertEqual(self.task.task_plan['definition']['workflow']['generator'], 'ecloudgen')
        self.assertIsNone(self.session.last_error)

    def test_reconciliation_prompts_instead_of_saving_incompatible_workflow(self):
        context = SimpleNamespace(id=uuid4(), meta={'compatibility': {'models': {
            'surfgen': {'status': 'failed'}, 'ecloudgen': {'status': 'full'}}}})
        self.task.workflow_preferences = {'generation': {'engine': 'surfgen'}}
        self.session.assets['protein_context_id'] = str(context.id)
        with patch.object(agent_sessions, 'get_owned_dataset', return_value=context), \
                patch.object(agent_sessions, 'continue_reading'), patch.object(agent_sessions, '_reconcile_session'), \
                patch.object(task_plans, 'internal_turn', return_value=SimpleNamespace(response={})) as internal, \
                patch('backend.workflows.commands.save_plan') as save:
            agent_sessions._sync_session(self.db, self.session)
        save.assert_not_called()
        self.assertEqual(self.session.pending_requirements, ['engine'])
        self.assertIsNone(self.session.last_error)
        self.assertIn('ECloudGen', internal.call_args.args[-1])
        self.assertNotIn('SurfGen', internal.call_args.args[-1])

    def test_current_stage_wins_and_wrong_version_cannot_be_approved(self):
        plan = self.draft()
        state = self.snapshot()
        state['scientific_state']['workflow'] = {'status': 'awaiting_approval',
            'plan': {'generator': 'epso', 'generation': {'engine': 'epso', 'num_molecules': 81}}}
        state['workflow_preferences']['generation'] = {'engine': 'epso'}
        active = active_state(state)
        self.assertEqual(active.generation['engine'], 'surfgen')
        snapshot = compact_session(state, include_turns=False)
        self.assertNotIn('plan', snapshot['scientific_state']['workflow'])
        self.assertEqual(snapshot['task_plan']['definition'], plan['definition'])
        proposal = self.proposals[0]
        self.assertTrue(active.matches(proposal))
        proposal.payload['task_plan_version'] -= 1
        self.assertFalse(active.matches(proposal))
        with self.assertRaises(WorkflowError) as caught:
            task_plans.approve(self.db, self.session, proposal)
        self.assertEqual(caught.exception.code, 'PLAN_CHANGED')
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')

    def test_card_uses_current_stage_over_stale_workflow_preview(self):
        current = self.draft('ecloudgen')
        run = SimpleNamespace(id=uuid4(), status='awaiting_approval', plan_version=9,
            plan_hash='older', plan_json={'generator': 'epso'})
        self.session.active_workflow_id = run.id
        self.session.phase = 'awaiting_postprocessing_approval'
        rows = MagicMock()
        rows.all.side_effect = [[run.id], [run], []]
        self.db.scalars.side_effect = None
        self.db.scalars.return_value = rows
        old_round = {'workflow_id': str(run.id), 'engine': 'epso', 'plan_version': 9,
                     'generation': {'status': 'pending'}, 'postprocessing': {'status': 'pending'},
                     'status': 'awaiting_approval'}
        with patch.object(agent_sessions, '_workflow_round', return_value=old_round), \
                patch.object(agent_sessions, 'get_owned_dataset', return_value=SimpleNamespace(meta={})):
            cards = agent_sessions._session_presentation(self.db, self.session, [], self.task.workflow_preferences)
        self.assertEqual(cards['research_plan']['plan'], current['definition']['workflow'])
        self.assertEqual(cards['research_plan']['plan_version'], current['version'])
        self.assertEqual(cards['blocker']['proposal_id'], current['proposal_id'])
        self.assertEqual(cards['rounds'][0]['engine'], 'ecloudgen')
        self.assertEqual([stage['key'] for stage in cards['stages'] if stage['current']], ['generation'])

    def test_engine_change_invalidates_specific_fields_and_translates_count(self):
        before = self.draft('epso', seed_source={'dataset_id': str(uuid4())})['definition']['workflow']
        result = patch_plan(before, {'generator': 'ecloudgen', 'template': 'ecloudgen_tarpass_v1',
                                     'generation': {'engine': 'ecloudgen'}})
        self.assertEqual(result.generation.target_num_molecules, 37)
        self.assertIsNone(result.seed_source)
        self.assertNotIn('optimizer', result.generation.model_dump())
        self.assertEqual(result.postprocessing.model_dump(), before['postprocessing'])

    async def test_compound_edit_and_question_uses_primary_and_retains_settings(self):
        self.draft('ecloudgen', postprocessing={'enabled': False, 'prefilters': []})
        message = '数量改成 64 个，同时解释一下生成数量的含义。'
        result = await self.send(message, 'modify_plan', changes={'num_molecules': 64},
            requires_planning=True, primary={'message': '这是生成的目标数量。', 'operation': 'plan',
                'generation_request': {'engine': 'ecloudgen'}, 'command_evidence': message})
        self.answer.assert_awaited_once()
        self.assertIn('目标数量', result.response['message'])
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], 64)
        self.assertFalse(workflow['postprocessing']['enabled'])
        self.assertEqual(workflow['postprocessing']['prefilters'], [])

    async def test_clarification_on_one_field_keeps_the_other_edit(self):
        self.draft()
        first = await self.send('数量改成 44，筛选严格一点。', 'modify_plan',
            changes={'num_molecules': 44}, ambiguities=['筛选条件'], requires_planning=True,
            primary={'operation': 'ask', 'message': '使用哪些筛选条件？',
                     'missing_requirements': ['筛选条件'],
                     'clarification_fields': [{'requirement': '筛选条件', 'id': 'text'}]})
        self.assertEqual(first.status, 'needs_input')
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 44)
        await self.send('不做前筛了', 'supply_info', changes={'prefilters': []}, answers_pending_question=True)
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['num_molecules'], 44)
        self.assertEqual(workflow['postprocessing']['prefilters'], [])


class MergeTests(unittest.TestCase):
    def test_reset_is_distinct_from_remove_and_omission(self):
        settings = {'prefilters': [{'metric': 'logp', 'op': 'lt', 'value': 3.4}], 'num_molecules': 43}
        state = {'workflow_preferences': {'research_requirements': settings}}
        for change, expected in [({}, settings['prefilters']), ({'removed': ['prefilters']}, []),
                                 ({'reset': ['prefilters']}, TarPassConfig().model_dump()['prefilters'])]:
            with self.subTest(change=change):
                _, merged = research_parameters(state, SemanticIntent(intent='modify_plan', **change))
                self.assertEqual(merged['prefilters'], expected)
                self.assertEqual(merged['num_molecules'], 43)

    def test_nested_merge_is_non_mutating_and_preserves_explicit_null_and_false(self):
        source = {'a': {'keep': 4, 'value': 1, 'items': ['x']}, 'b': True, 'c': 3}
        merged = merge_parameters(source, {'a': {'value': None, 'items': []}, 'b': False}, removed=['c'])
        self.assertEqual(merged, {'a': {'keep': 4, 'value': None, 'items': []}, 'b': False})
        merged['a']['items'].append('y')
        self.assertEqual(source['a']['items'], ['x'])
