import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from backend.agent.service import AgentService
from backend.agent import session_chat
from backend.agent.deps import AgentDeps
from backend.services import task_plans
from tests import TurnCase


class IntentTests(TurnCase):
    async def test_first_raw_protein_consultation_does_not_request_action(self):
        self.session.assets = {'protein_dataset_id': str(uuid4())}
        self.session.phase = 'awaiting_selection'
        turn = await self.send('我只有一个原始 PDB，能先介绍一下可行的思路吗？')
        self.assertFalse(turn.audit['safety']['answer_only'])
        self.assertEqual(turn.status, 'completed')
        self.assertNotIn('error_code', turn.response)
        self.assertNotIn('task_plan', turn.response)
        self.assertIsNone(self.task.task_plan)
        self.assertFalse(self.answer.call_args.kwargs['autonomous'])
        self.execute.assert_not_called()

    async def test_retention_after_invalid_edit_and_direct_agreement(self):
        before = deepcopy(self.draft(postprocessing={'enabled': True,
            'prefilters': [{'metric': 'qed', 'op': 'gt', 'value': 0.56}]}))
        rejected = await self.send('生成数量改成 -8 个')
        self.assertEqual(rejected.status, 'completed')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(self.task.task_plan, before)
        self.parser.assert_not_called()
        self.checks.assert_not_called()
        reply = await self.send('哦好吧，还是沿用刚才有效的设置好了', 'keep_current')
        self.parser.assert_awaited_once()
        self.assertIn('未应用', reply.response['message'])
        for text in ('SurfGen', '37', 'TarPass', '0.56'):
            self.assertIn(text, reply.response['message'])
        self.assertEqual(reply.audit['semantic_source'], 'auxiliary')
        self.assertEqual([s['stage'] for s in reply.audit['diagnostic']['stages']], ['semantic_intent'])
        self.assertEqual(reply.audit['diagnostic']['ledger']['requests'], 1)
        sizes = reply.audit['diagnostic']['stages'][0]['requests'][0]['prompt_bytes']
        self.assertLess(sum(sizes.values()), 10000)
        self.assertEqual(sizes['tools'], len('[]'))
        self.checks.reset_mock()
        for message in ('哦，好吧', '同意', '嗯，按这个方案来吧', 'Oh, sounds good!'):
            result = await self.send(message, 'keep_current')
            self.assertTrue(result.response['reused'])
            self.assertEqual(self.task.task_plan, before)
        self.parser.assert_awaited_once()
        self.checks.assert_not_called()
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_attachment_preview_and_explicit_replacement(self):
        before = deepcopy(self.draft())
        assets = deepcopy(self.session.assets)
        attachment = {'protein_dataset_id': uuid4()}
        turn = await self.send('看看附件，和当前的有什么差别？', attachments=attachment)
        self.preview.assert_called_once()
        self.assertTrue(self.preview.call_args.kwargs['read_only'])
        self.assertTrue(turn.audit['attachment_preview'])
        context = self.answer.call_args.args[3]
        self.assertEqual(context['assets'], assets)
        self.assertEqual(context['attachment_preview']['assets']['protein_dataset_id'],
                         str(attachment['protein_dataset_id']))
        # Inspect the new file, stopping before any disk access or structure processing.
        deps = AgentDeps(user_id=self.user, db=self.db, catalog=None, session_context=context)
        with patch('backend.services.protein_contexts._protein_file_or_400', side_effect=LookupError) as get_file:
            with self.assertRaises(LookupError):
                await session_chat.inspect_session_protein.__wrapped__(SimpleNamespace(deps=deps), preview_attachment=True)
        self.assertEqual(get_file.call_args.args[1], attachment['protein_dataset_id'])
        self.bind.assert_not_called()
        self.assertEqual(self.session.assets, assets)
        self.assertEqual(self.task.task_plan, before)
        self.answer.return_value = ({'message': '已选择。', 'operation': 'ask'}, {})
        await self.send('把当前输入替换为新上传的文件', 'supply_info', attachments=attachment,
                        explicit_input_replacement=True)
        self.assertEqual(self.preview.call_count, 2)
        self.bind.assert_called_once()
        self.assertEqual(self.bind.call_args.args[-1].values, attachment)

    async def test_empty_session_and_explicit_controls(self):
        self.session.assets = {}
        self.session.phase = 'awaiting_upload'
        self.answer.return_value = ({'message': '已选择。'}, {})
        await self.send('', attachments={'protein_dataset_id': uuid4()})
        self.assertEqual(self.bind.call_count, 1)
        self.checks.reset_mock()
        await self.send('', ui='bind', values={'protein_context_id': str(uuid4())})
        await self.send('', ui='select_context', values={'protein_file_id': str(uuid4())})
        self.assertEqual([c.args[-1].intent for c in self.bind.call_args_list], ['bind', 'bind', 'select_context'])
        self.parser.assert_not_called()
        self.preview.assert_not_called()
        self.checks.assert_not_called()

    async def test_waiting_question_survives_interrupt_and_accepts_actual_answer(self):
        self.session.phase = 'waiting_input'
        self.session.pending_requirements = ['选择分析范围']
        self.task.task_plan = {'state': 'waiting_input', 'version': 3,
            'run': {'analysis_turn_id': str(uuid4())}}
        before = deepcopy(self.task.task_plan)
        with patch.object(task_plans, '_advance') as advance:
            await self.send('顺便问一句，排序指标是什么意思？')
            self.assertEqual(self.task.task_plan, before)
            self.assertEqual(self.session.pending_requirements, ['选择分析范围'])
            self.assertTrue(task_plans.advance(self.db, self.session))
            advance.assert_not_called()
        answer = await self.send('只看第一批的结果', 'supply_info', answers_pending_question=True)
        self.assertEqual(self.task.task_plan['run']['answer_turn_id'], str(answer.id))
        self.turns[UUID(before['run']['analysis_turn_id'])] = SimpleNamespace(request={'message': '数据范围？'})
        with patch.object(task_plans, 'internal_turn', return_value=SimpleNamespace(id=uuid4())) as follow:
            task_plans._advance(self.db, self.session)
        self.assertEqual(self.task.task_plan['state'], 'analyzing')
        self.assertIn(answer.request['message'], follow.call_args.args[-1])
        self.assertNotIn('answer_turn_id', self.task.task_plan['run'])

    async def test_unrelated_answer_flag_cannot_override_read_only_intent(self):
        self.session.phase = 'waiting_input'
        self.task.task_plan = {'state': 'waiting_input', 'version': 6, 'run': {'analysis_turn_id': str(uuid4())}}
        await self.send('先查一下进度', 'status_query', answers_pending_question=True)
        self.assertNotIn('answer_turn_id', self.task.task_plan['run'])

    async def test_hypothetical_invalid_count_is_a_question(self):
        before = deepcopy(self.draft())
        result = await self.send('如果把生成数量设为 0 个，会有什么影响？', 'hypothetical')
        self.assertEqual(result.status, 'completed')
        self.parser.assert_awaited_once()
        self.assertEqual(self.task.task_plan, before)
        self.assertEqual(result.audit['resolved_intent'], 'ask')

    async def test_answer_only_restricts_even_a_positive_action_classification(self):
        self.answer_only = True
        before = deepcopy(self.draft())
        await self.send('修改现有方案', 'modify_plan', changes={'num_molecules': 83})
        self.assertEqual(self.task.task_plan, before)
        self.execute.assert_not_called()


class AuxiliaryReasoningTests(unittest.TestCase):
    def test_auxiliary_uses_lowest_supported_reasoning_without_changing_primary(self):
        cases = [
            ('deepseek-flash', 'https://api.deepseek.com', 'effort', 'high', 'none'),
            ('gpt-6-luna', 'https://api.openai.com/v1', 'effort', 'high', 'none'),
            ('glm-5.3', 'https://open.bigmodel.cn/api/paas/v4', 'effort', 'high', 'low'),
            ('glm-5', 'https://api.z.ai/api/paas/v4', 'thinking', True, False),
            ('qwen3.6-plus', 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'thinking', True, False)]
        for model, url, key, primary, minimum in cases:
            with self.subTest(model=model), patch.object(AgentService, '_resolve_model', side_effect=lambda *args: args[-1]), \
                    patch.object(AgentService, '_build_agent'):
                config = {'selection': {key: primary}}
                service = AgentService(model=model, api_key='unused', base_url=url, reasoning=config)
                self.assertEqual(service._model, {'selection': {key: primary}})
                self.assertEqual(config, {'selection': {key: primary}})
                self.assertEqual(service._auxiliary_model['selection'][key], minimum)
