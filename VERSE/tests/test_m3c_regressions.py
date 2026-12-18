"""Offline regressions for reviewed answers, TarPass choices and persisted rankings."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from sqlalchemy.dialects import postgresql

from backend.agent.catalog import CATALOG
from backend.agent.preparation import research_parameters, validate_ranking
from backend.agent.reply_guards import commit_feedback, compose_commit_reply
from backend.agent.schemas import MetricFilter, ResultSelection
from backend.agent.session_schemas import SelectionSpec, SemanticChanges, SemanticIntent
from backend.routers import postprocessing
from backend.services import agent_turns
from tarpass.filters import METRIC_INFO, validate_filters
from tests import TurnCase


class ReviewedAnswers(TurnCase):
    async def test_initial_upload_preserves_reviewed_consultation(self):
        self.session.assets = {}
        self.session.phase = 'awaiting_upload'
        dataset = uuid4()

        def bind(db, session, turn, request):
            session.assets = {'protein_dataset_id': str(request.values['protein_dataset_id'])}
            session.input_revision += 1
            return {'message': '已保存输入。'}

        self.bind.side_effect = bind
        synthesis = self.replace(agent_turns, 'post_commit_reply')
        answer = ('先检查结构。核对链和缺失残基。保存位点前要确认范围。\n\n'
                  '可以先了解准备步骤。批准后才会执行。也可以稍后再创建方案。')
        turn = await self.send('请介绍附件里的原始结构。', attachments={'protein_dataset_id': dataset},
                               primary={'message': answer})
        self.assertEqual(self.session.assets['protein_dataset_id'], str(dataset))
        self.assertEqual(turn.audit['actual_commit_outcome']['operation'], 'bind')
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        self.assertEqual(turn.response['message'], answer)
        synthesis.assert_not_called()
        self.execute.assert_not_called()

    async def test_missing_protein_keeps_upload_guidance_before_method_choice(self):
        self.session.assets = {}
        self.session.phase = 'awaiting_upload'
        self.replace('backend.agent.inputs', 'search_inputs', return_value=[])
        answer = '生成需要蛋白结构来定义口袋。请先上传或选择蛋白文件。确认后再准备结构。'
        turn = await self.send('开始从头生成。', 'create_plan', changes={'research_paradigm': 'de_novo'},
            primary={'message': answer, 'operation': 'ask', 'missing_requirements': ['protein_dataset_id'],
                     'clarification_fields': [{'requirement': 'protein_dataset_id', 'id': 'protein_dataset_id'}]})
        self.assertEqual(turn.status, 'needs_input')
        self.assertEqual(turn.response['missing_requirements'], ['protein_dataset_id'])
        self.assertEqual([field['id'] for field in turn.response['clarification_fields']], ['protein_dataset_id'])
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        self.assertEqual(turn.response['explanation'], '生成需要蛋白结构来定义口袋。确认后再准备结构。')
        message = turn.response['message']
        self.assertIn(turn.response['explanation'], message)
        self.assertIn('请先上传或选择蛋白文件。', message)
        self.assertNotIn('上传', turn.response['explanation'])
        commit = turn.audit['actual_commit_outcome']
        self.assertFalse(commit['inputs_changed'])
        self.assertNotIn('assets.protein_dataset_id', commit['changed_fields'])
        self.assertNotRegex(message, '输入已更新|已更新输入|已保存输入|已新建|已提交')
        self.assertFalse(self.session.assets)
        self.assertIsNone(self.task.task_plan)
        self.bind.assert_not_called()

    async def test_pending_edit_keeps_guidance_even_if_synthesis_disagrees(self):
        previous = deepcopy(self.draft())
        synthesis = self.replace(agent_turns, 'post_commit_reply', return_value='[outcome]已重新提交任务。')
        answer = '筛选需要明确判据。分数方向取决于指标。可以先比较各自的含义。'
        turn = await self.send('调整数量和筛选条件。', 'modify_plan', changes={'num_molecules': 45},
            requires_planning=True, primary={'message': answer, 'operation': 'ask', 'missing_requirements': ['判据'],
                                             'clarification_fields': [{'requirement': '判据', 'id': 'text'}]})
        self.assertEqual(turn.response['outcome'], 'needs_input')
        self.assertEqual(turn.response['missing_requirements'], ['判据'])
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 45)
        commit = turn.audit['actual_commit_outcome']
        self.assertIn('pending.count', commit['changed_fields'])
        self.assertEqual(commit['pending_settings']['count'], 45)
        self.assertFalse(commit['inputs_changed'])
        self.assertFalse(commit['card_changed'])
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        self.assertEqual(turn.response['explanation'], answer)
        message = turn.response['message']
        self.assertIn(answer, message)
        self.assertIn('暂存', message)
        self.assertIn('尚未应用', message)
        self.assertIn('请补全输入卡中的选项。', message)
        self.assertNotRegex(message, '提交|已批准|已新建|输入已更新|已更新输入')
        synthesis.assert_not_called()


class ReplyTests(unittest.TestCase):
    def reply(self, outcome, extra, *, explanation=None, language='zh'):
        commit = {'operation': 'plan', 'outcome': outcome, 'previous_input_rejected': False,
                  'awaiting_approval': outcome != 'needs_input', 'changed_fields': [], 'pending_settings': {},
                  'missing_requirements': ['engine'] if outcome == 'needs_input' else [],
                  'card_summary': {'stage': 'generation', 'engine': 'surfgen', 'count': 31, 'postprocessing': False}}
        return compose_commit_reply('[outcome]' + extra, commit, extra if explanation is None else explanation, language)

    def test_workflow_guidance_and_length(self):
        zh = '保存前可以检查参数。批准后才会执行。结果可以另行保存。后续可以沿用位点。'
        en = 'Review the settings. Once approved, the job can run. Save the results for comparison.'
        for outcome in ('created', 'updated', 'reused', 'noop'):
            with self.subTest(outcome=outcome):
                self.assertIn(zh, self.reply(outcome, zh))
                self.assertIn(en, self.reply(outcome, en, language='en'))
                self.assertNotIn(zh, self.reply(outcome, zh + '再检查一次。'))

    def test_pending_input_distinguishes_binding_from_draft_creation(self):
        guidance = '请在输入卡中选择方法。批准后才会执行任务。'
        answer = '已更新输入选择。' + guidance
        before = {'assets': {}, 'input_revision': 1}
        for saved in (False, True):
            with self.subTest(saved=saved):
                session = SimpleNamespace(active_workflow_id=None, confirmed_fields={}, pending_requirements=['engine'],
                    assets={'protein_dataset_id': str(uuid4())} if saved else {}, input_revision=2 if saved else 1)
                reply = {'missing_requirements': ['engine']}
                commit = agent_turns._record_outcome(None, session, None, before, reply, {}, 'bind')
                self.assertEqual(commit['outcome'], 'needs_input')
                self.assertEqual(commit['changed_fields'], ['assets.protein_dataset_id'] if saved else [])
                self.assertEqual(commit['inputs_changed'], saved)
                self.assertFalse(commit['card_changed'])
                feedback = commit_feedback('[outcome]已新建方案。', commit, answer, 'zh')
                self.assertEqual(feedback, commit_feedback(None, commit, guidance, 'zh'))
                self.assertEqual(feedback['explanation'], '批准后才会执行任务。')
                message = feedback['message']
                self.assertIn(feedback['explanation'], message)
                self.assertIn('请在输入卡中选择方法。', message)
                self.assertNotRegex(message, '已新建|已创建|已保存阶段草稿|已更新输入选择')
                self.assertEqual(message.count('输入已更新。'), int(saved))
        self.assertNotIn('提交了任务', self.reply('needs_input', '我提交了任务。'))
        for outcome in ('created', 'updated'):
            message = self.reply(outcome, '其他设置保持不变。确认后可以保存结果。')
            self.assertNotIn('其他设置保持不变。', message)
            self.assertIn('确认后可以保存结果。', message)

    def test_commit_contradictions_and_unverified_facts(self):
        for outcome in ('reused', 'noop', 'needs_input'):
            for claim in ('已创建新方案。', '已重新提交。', '已修改方案。', '任务已执行。',
                          'Resubmitted a new plan.', 'The draft was created.', 'I have launched the job.'):
                with self.subTest(outcome=outcome, claim=claim):
                    self.assertNotIn(claim, self.reply(outcome, claim))
        for outcome in ('created', 'updated'):
            for claim in ('方案未变。', '已保留原方案。', 'The draft is unchanged.', '目标是 52 个分子。', 'TarPass 已启用。'):
                self.assertNotIn(claim, self.reply(outcome, claim))
            self.assertNotIn('0.79', self.reply(outcome, '阈值为 0.79。', explanation='请核对阈值。'))


class MetricTests(unittest.TestCase):
    def test_runtime_aliases_scopes_and_comparisons(self):
        aliases = {'QED': 'qed', 'sa': 'sa_score', 'SA_score': 'sa_score', 'MW': 'molecular_weight',
                   'LogP': 'logp', 'cLogP': 'logp', '氢键供体': 'hbd', 'HBA': 'hba', 'TPSA': 'tpsa',
                   'binding_energy': 'docked.affinity', 'affinity': 'docked.affinity',
                   'docking_score': 'docked.affinity', 'VINA_AFFINITY': 'docked.affinity',
                   'le_heavyatom': 'docked.le_heavyatom', 'le_mw': 'docked.le_mw'}
        for key in METRIC_INFO:
            aliases[key.upper()] = key
        for alias, canonical in aliases.items():
            with self.subTest(alias=alias):
                self.assertIn(canonical, METRIC_INFO)
                self.assertEqual(ResultSelection(sort_by=alias).sort_by, canonical)
                self.assertEqual(SelectionSpec(summary_metrics=[alias]).summary_metrics, [canonical])
                self.assertTrue(CATALOG.validate_sort_field(alias))
        for op, synonyms in {'gt': ['>', 'GT'], 'gte': ['>=', '≥', 'gte'], 'lt': ['<', 'lt'],
                             'lte': ['<=', '≤', 'LTE'], 'eq': ['=', '==', 'eq']}.items():
            for symbol in synonyms:
                rule = MetricFilter(metric=' QED ', op=symbol, value=0.65)
                self.assertEqual((rule.metric, rule.op), ('qed', op))
                validate_filters([rule.model_dump()], pre=True)

    def test_nested_semantics_and_invalid_filters(self):
        changes = SemanticChanges(prefilters=[{'metric': 'QED', 'op': '>', 'value': 0.55}],
            ranking={'sort_by': 'binding_energy', 'filters': [{'metric': 'affinity', 'op': '≤', 'value': -6}]})
        intent = SemanticIntent(intent='modify_plan', changes=changes)
        _, saved = research_parameters({}, intent)
        self.assertEqual(saved['prefilters'], [{'metric': 'qed', 'op': 'gt', 'value': 0.55}])
        self.assertEqual(saved['ranking']['sort_by'], 'docked.affinity')
        self.assertEqual(saved['ranking']['filters'], [{'metric': 'docked.affinity', 'op': 'lte', 'value': -6}])
        for metric in ('unknown', 'bad.affinity', 'cnn_score'):
            self.assertFalse(CATALOG.validate_sort_field(metric))
            self.assertFalse(CATALOG.validate_prefilter_metric(metric))
            with self.assertRaises(ValueError):
                validate_ranking(SelectionSpec(sort_by=metric))
        self.assertFalse(CATALOG.validate_prefilter_metric('binding_energy'))
        with self.assertRaises(ValueError):
            research_parameters({}, SemanticIntent(intent='modify_plan', changes={'prefilters': [
                {'metric': 'affinity', 'op': '<', 'value': -4}]}))
        with self.assertRaises(ValueError):
            MetricFilter(metric='qed', op='!=', value=0)


class CandidateOrderTests(unittest.TestCase):
    def query(self, ids, **values):
        db = MagicMock()
        job = SimpleNamespace(id=uuid4())
        task = SimpleNamespace(id=uuid4(), status='succeeded', output_payload={'results_json': 'results.json'})
        db.scalar.side_effect = [job, task, SimpleNamespace(artifact_hash='same', molecule_ids=ids)]
        query = postprocessing.ResultQuery(candidate_set_id=uuid4() if ids is not None else None, **values)
        with patch.object(postprocessing, 'ensure_tarpass_rows'), patch.object(postprocessing, 'resolve_job_artifact'), \
                patch.object(postprocessing, 'file_sha256', return_value='same'):
            _, _, statement = postprocessing.selected_statement(db, SimpleNamespace(id=uuid4()), job.id, query)
        return statement.offset(query.offset).limit(query.limit).compile(dialect=postgresql.dialect())

    def test_persisted_order_precedes_pagination_and_explicit_sort_overrides_it(self):
        ids = ['mol-z', 'mol-b', 'mol-x', 'mol-a']
        compiled = self.query(ids, offset=1, limit=2)
        self.assertIn(ids, compiled.params.values())
        sql = str(compiled)
        self.assertIn('WITH ORDINALITY AS candidate(molecule_id, position)', sql)
        self.assertRegex(sql, r'ORDER BY candidate\.position\s+LIMIT')
        for field in ('molecule_id', 'docked.affinity'):
            manual = str(self.query(ids, sort_by=field, descending=True))
            self.assertIn('DESC NULLS LAST', manual)
            self.assertNotIn('ORDER BY candidate.position', manual)
        regular = str(self.query(None))
        self.assertNotIn('WITH ORDINALITY', regular)
        self.assertIn('ASC NULLS LAST', regular)
