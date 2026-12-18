"""Exercise the turn transaction, offline models, presentation and recovery together."""
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic_ai.models.test import TestModel as OfflineModel

from backend.agent import research_safety, session_chat
from backend.agent.reasoning import request_settings
from backend.agent.schemas import AgentResponse, WorkflowPlan, calculate_plan_hash
from backend.agent.service import AgentService
from backend.agent.session_schemas import SessionTurnRequest
from backend.models import AgentTurn, WorkflowInteraction, WorkflowRun
from backend.services import agent_sessions, agent_turns, workflows
from backend.utils import utcnow
from backend.workflows import commands
from tests import TurnCase
from tests import test_agent_structured_and_budget as structured


class PostCommitTests(TurnCase):
    def setUp(self):
        super().setUp()
        self.commits = []
        self.db.commit.side_effect = self.capture_commit
        self.synthesis = self.replace(agent_turns, 'post_commit_reply', wraps=session_chat.post_commit_reply)
        self.calls = self.replace(session_chat, 'run_agent', wraps=session_chat.run_agent)

    def capture_commit(self):
        for turn in self.turns.values():
            if turn.audit.get('pending_reply_status'):
                self.commits.append((deepcopy(self.task.task_plan), deepcopy(turn.response),
                                     agent_sessions.turn_out(turn)['response']))

    async def edit(self, count, *, intent='modify_plan', explanation='数量是目标值，实际产出可能更少。'):
        message = f'请设置生成数量为 {count} 个，并说明含义。'
        return await self.send(message, intent, changes={'num_molecules': count, 'engine': 'surfgen'},
            requires_planning=True, primary={'message': explanation, 'operation': 'plan',
                'generation_request': {'engine': 'surfgen', 'num_molecules': count}, 'command_evidence': message})

    async def test_real_auxiliary_ledger_compact_prompt_and_commit_order(self):
        def offline(model, provider, key, endpoint, client, reasoning):
            settings = request_settings(reasoning) if reasoning.get('capability') else {}
            return OfflineModel(settings=settings, call_tools=[], custom_output_text='[outcome]实际产出可能更少。')

        with patch.object(AgentService, '_resolve_model', side_effect=offline):
            service = AgentService(model='deepseek-flash', api_key='unused', base_url='https://api.deepseek.com',
                                   reasoning={'selection': {'effort': 'high'}})

        async def route(*args):
            intent = await session_chat.parse_intent(*args)
            self.models._auxiliary_model = service._auxiliary_model
            return intent

        self.parser.side_effect = route
        turn = await self.edit(42, intent='create_plan')
        self.assertEqual(turn.response['outcome'], 'created')
        self.assertIn('新建', turn.response['message'])
        self.assertIn('实际产出可能更少', turn.response['message'])
        self.assertIn('右侧', turn.response['message'])
        self.assertEqual(len(self.commits), 1)
        plan, fallback, visible = self.commits[0]
        self.assertEqual(plan, self.task.task_plan)
        self.assertEqual(fallback['proposal_id'], plan['proposal_id'])
        self.assertNotIn('实际产出', fallback['message'])
        self.assertEqual(visible['message'], '')
        last = self.calls.await_args
        self.assertEqual(last.kwargs, {'stage': 'post_commit_reply'})
        self.assertIs(last.args[0].model, service._auxiliary_model)
        prompt = json.loads(last.args[1])
        self.assertEqual(set(prompt), {'actual_commit_outcome', 'reply_language', 'dialogue_type', 'draft_explanation'})
        self.assertEqual(prompt['dialogue_type'], 'plan_creation')
        self.assertEqual(prompt['reply_language'], 'zh')
        self.assertNotIn(self.context, last.args[1])
        self.assertNotIn(str(self.session.id), last.args[1])
        self.assertEqual(prompt['actual_commit_outcome'], turn.audit['actual_commit_outcome'])
        diagnostic = turn.audit['diagnostic']
        stage = diagnostic['stages'][-1]
        self.assertEqual(stage['stage'], 'post_commit_reply')
        self.assertEqual(stage['delta']['requests'], 1)
        self.assertEqual(stage['requests'][0]['reasoning']['effort'], 'none')
        self.assertEqual(stage['requests'][0]['prompt_bytes']['tools'], len('[]'))
        self.assertEqual(diagnostic['ledger']['requests'], 3)
        self.assertEqual(turn.audit['usage'], diagnostic['usage'])

    async def test_updated_then_reused_signed_card_rejects_conflicting_claims(self):
        self.draft(count=26, postprocessing={'enabled': True, 'prefilters': [
            {'metric': 'qed', 'op': 'gt', 'value': 0.6}]}, selection={'sort_by': 'qed', 'top_k': 4})
        self.synthesis.return_value = '[outcome]实际产出可能更少。'
        changed = await self.edit(53)
        self.assertEqual(changed.response['outcome'], 'updated')
        self.assertIn('53', changed.response['message'])
        self.assertEqual(changed.response['version'], 2)
        self.assertIn('workflow.generation.num_molecules', changed.audit['actual_commit_outcome']['changed_fields'])
        card = changed.response['card_summary']
        self.assertEqual((card['engine'], card['count'], card['postprocessing']), ('surfgen', 53, True))
        self.assertEqual(card['prefilters'][0]['value'], 0.6)
        self.assertEqual(card['ranking']['top_k'], 4)
        self.synthesis.return_value = '[outcome]已重新提交并创建新方案。'
        same = await self.edit(53, explanation='已经新建方案。')
        self.assertTrue(same.response['reused'])
        self.assertEqual(same.response['outcome'], 'reused')
        self.assertIn('未变', same.response['message'])
        self.assertNotRegex(same.response['message'], '创建|新建|提交|更新')
        self.assertEqual(same.response['diff'], [])
        for key in ('proposal_id', 'version', 'task_plan', 'card_summary'):
            self.assertEqual(changed.response[key], same.response[key])
        self.assertEqual(self.synthesis.await_args.args[4], 'confirmation')
        self.assertEqual(len(self.proposals), 2)

    async def test_partial_edit_does_not_turn_pending_choices_into_active_parameters(self):
        previous = deepcopy(self.draft(count=35))
        turn = await self.send('修改数量为 67 个并添加筛选条件', 'modify_plan', changes={'num_molecules': 67},
            requires_planning=True, primary={'operation': 'ask', 'message': '请说明筛选依据。',
                'missing_requirements': ['筛选依据'], 'clarification_fields': [{'requirement': '筛选依据', 'id': 'text'}]})
        self.assertEqual(turn.response['outcome'], 'needs_input')
        self.assertEqual(turn.status, 'needs_input')
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(turn.response['card_summary']['count'], 35)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 67)
        self.assertEqual(turn.audit['actual_commit_outcome']['missing_requirements'], ['筛选依据'])
        self.assertEqual(turn.audit['actual_commit_outcome']['pending_settings']['count'], 67)
        self.assertIn('pending.count', turn.audit['actual_commit_outcome']['changed_fields'])
        self.assertFalse(turn.audit['actual_commit_outcome']['card_changed'])
        self.assertEqual(turn.response['diff'], [])
        self.assertIn('暂存', turn.response['message'])
        self.assertIn('尚未应用', turn.response['message'])
        self.assertIn('请说明筛选依据。', turn.response['message'])
        self.assertNotRegex(turn.response['message'], '新建|提交|批准')
        self.synthesis.assert_not_called()

    async def test_timeout_keeps_committed_card_and_final_status(self):
        self.draft()
        self.synthesis.side_effect = TimeoutError()
        with self.assertLogs('backend-agent', 'ERROR'):
            turn = await self.edit(29)
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(turn.response, {**self.commits[0][1], 'stream_seq': turn.response['stream_seq']})
        self.assertEqual(turn.response['task_plan'], self.task.task_plan)
        self.assertEqual(turn.response['proposal_id'], self.task.task_plan['proposal_id'])
        self.assertIn('29', turn.response['message'])
        self.assertNotIn('pending_reply_status', turn.audit)
        self.assertEqual(self.execute.call_count, 1)

    async def test_failed_auxiliary_request_is_charged_without_failing_the_turn(self):
        async def route(*args):
            intent = await session_chat.parse_intent(*args)
            self.replace(self.models._auxiliary_model, 'request', side_effect=TimeoutError())
            return intent

        self.parser.side_effect = route
        with self.assertLogs('backend-agent', 'ERROR'):
            turn = await self.edit(46, intent='create_plan')
        diagnostic = turn.audit['diagnostic']
        self.assertEqual(diagnostic['stages'][-1]['stage'], 'post_commit_reply')
        self.assertIn('failure', diagnostic['stages'][-1])
        self.assertEqual(diagnostic['ledger']['requests'], 3)
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(turn.response['message'], self.commits[0][1]['message'])
        self.assertNotIn('error_code', turn.response)

    async def test_attachment_binding_precedes_the_companion_answer(self):
        replacement = uuid4()

        def bind(db, session, turn, request):
            session.assets = {'protein_dataset_id': str(request.values['protein_dataset_id'])}
            session.input_revision += 1
            return {'message': '已保存输入。'}

        self.bind.side_effect = bind
        self.synthesis.return_value = '[outcome]文件中的结构需要先检查。'
        turn = await self.send('换用这个输入，并说明注意事项。', 'supply_info',
            attachments={'protein_dataset_id': replacement}, explicit_input_replacement=True,
            requires_planning=True, primary={'message': '文件中的结构需要先检查。'})
        self.bind.assert_called_once()
        self.synthesis.assert_awaited_once()
        commit = turn.audit['actual_commit_outcome']
        self.assertEqual(commit['outcome'], 'updated')
        self.assertEqual(commit['input_revision'], self.session.input_revision)
        self.assertIn('assets.protein_dataset_id', commit['changed_fields'])
        self.assertNotIn(str(replacement), json.dumps(commit))
        self.assertIn('已更新输入', turn.response['message'])
        self.assertIn('先检查', turn.response['message'])

    async def test_lease_interruption_recovers_fallback_without_replaying_action(self):
        async def interrupt(*args):
            turn = next(iter(self.turns.values()))
            agent_sessions.interrupt_turn(self.db, self.session, turn)
            return '[outcome]过期回答。'

        self.synthesis.side_effect = interrupt
        turn = await self.edit(28, intent='create_plan')
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(turn.response['message'], self.commits[0][1]['message'])
        self.assertFalse(agent_sessions.turn_out(turn)['can_resume'])
        self.assertEqual(self.execute.call_count, 1)

    async def test_guard_after_synthesis_retains_verbatim_log(self):
        self.draft()
        reviewed = '`quantity_patch` 是目标值，内部重试不会改变科学含义。'

        async def explain(service, deps, commit, explanation, *args):
            deps.response_facts.append({'tool': 'get_job_diagnostics', 'result': {
                'job_id': 'abcd1234-aaaa', 'name': '样本任务', 'tasks': [
                    {'status': 'failed', 'error_last_line': 'WorkerError: quantity_patch unavailable'}]}})
            return '[outcome]' + explanation

        self.synthesis.side_effect = explain
        turn = await self.edit(41, explanation=reviewed)
        self.synthesis.assert_awaited_once()
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        text = turn.response['message']
        self.assertRegex(text, r'分子数量\s*是目标值')
        self.assertIn('不会改变科学含义。', text)
        self.assertNotIn('重试', text)
        self.assertIn('abcd1234', text)
        self.assertEqual(text.count('quantity_patch'), 1)
        self.assertIn('WorkerError: quantity_patch unavailable', text)

        unreviewed = '目标数量也决定了筛选阈值。'
        self.synthesis.side_effect = None
        self.synthesis.return_value = '[outcome]' + unreviewed
        changed = await self.edit(43)
        self.assertEqual(self.synthesis.await_count, 2)
        self.assertNotIn(unreviewed, changed.response['message'])
        self.assertIn('实际产出可能更少。', changed.response['message'])

    async def test_fast_paths_and_read_only_answers_do_not_synthesize(self):
        previous = deepcopy(self.draft())
        invalid = await self.send('数量改为 -3 个分子')
        self.assertEqual(invalid.response['outcome'], 'noop')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertIn('未改动', invalid.response['message'])
        retained = await self.send('好的', 'keep_current')
        self.assertEqual(retained.response['outcome'], 'reused')
        self.assertTrue(retained.audit['actual_commit_outcome']['previous_input_rejected'])
        self.assertIn('未应用', retained.response['message'])
        self.assertEqual(self.task.task_plan, previous)
        await self.send('', ui='select_context', values={'protein_file_id': str(uuid4())})
        self.checks.assert_not_called()
        self.calls.assert_not_called()
        for intent in ('consultation', 'recommendation', 'hypothetical', 'status_query', 'result_analysis'):
            turn = await self.send('请说明当前情况。', intent)
            self.assertEqual(turn.response['message'], '这是只读说明。')
            self.assertNotIn('outcome', turn.response)
        await self.send('生成数量改为 39 个', 'modify_plan', changes={'num_molecules': 39})
        self.synthesis.assert_not_called()

    def test_structured_clarification_skips_all_models(self):
        case = structured.ClarificationTests()
        case.addCleanup = self.addCleanup
        case.setUp()
        case.pending('engine')
        turn = case.submit({'engine': 'surfgen'})
        case.assert_direct(turn)
        self.assertEqual(turn.response['outcome'], 'created')
        self.synthesis.assert_not_called()

    async def test_refusal_cannot_be_rewritten_as_an_action(self):
        async def refuse(service, deps, *args, **kwargs):
            deps.safety_assessment = {'decision': 'refuse', 'task_state': 'blocked', 'language': 'zh'}
            return {'message': '无法处理这项请求。'}

        self.replace(research_safety, 'assess', side_effect=refuse)
        turn = await self.send('被拦截的请求')
        self.assertEqual(turn.response['outcome'], 'blocked')
        self.assertEqual(turn.response['message'], '无法处理这项请求。')
        self.execute.assert_not_called()
        self.synthesis.assert_not_called()

    async def test_persistence_error_does_not_announce_success(self):
        self.draft()
        self.execute.side_effect = workflows.WorkflowError('PLAN_CHANGED', 'changed', 409)
        request = SessionTurnRequest(client_request_id=uuid4(), intent='task_plan', message='保存方案',
                                     task_plan=self.task.task_plan['definition'], interface_language='zh')
        turn = AgentTurn(id=uuid4(), request=request.model_dump(mode='json'), session_id=self.session.id,
            research_task_id=self.task.id, client_request_id=request.client_request_id, audit={}, response={},
            status='running', attempt=1, lease_until=utcnow() + timedelta(minutes=5), created_at=utcnow(), updated_at=utcnow())
        self.turns[turn.id] = turn
        with self.assertLogs('backend-agent', 'ERROR'):
            await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.assertEqual(turn.status, 'failed')
        self.assertEqual(turn.response['outcome'], 'error')
        self.assertEqual(turn.response['error_code'], 'PLAN_CHANGED')
        self.assertNotRegex(turn.response['message'], '已保存|提交|新建')
        self.synthesis.assert_not_called()

    async def test_save_plan_version_diff_interaction_and_noop(self):
        initial = WorkflowPlan.model_validate(self.draft(count=23)['definition']['workflow'])
        run = WorkflowRun(id=uuid4(), owner_user_id=self.user, status='awaiting_approval',
            plan_version=6, plan_json=initial.model_dump(mode='json'), plan_hash=calculate_plan_hash(initial))
        self.session.active_workflow_id = run.id
        for module in (agent_turns, commands, workflows, research_safety):
            self.replace(module, 'owned_workflow', return_value=run)
        self.replace(workflows, 'workflow_steps', return_value=[])
        self.replace(commands, 'design', return_value=SimpleNamespace(condition_ids={}))
        self.replace(agent_sessions, 'workflow_proposal', return_value=SimpleNamespace(id=uuid4()))
        self.replace(agent_turns, 'validate_protein_context_for_generation', return_value={})
        updated = commands.patch_plan(run.plan_json, {'generation': {'num_molecules': 48}})

        async def preview(*args, **kwargs):
            return AgentResponse(message='已新建并重新提交。', workflow_id=run.id, plan_valid=True,
                                 normalized_plan=updated, plan_version=99, plan_hash='preview')

        self.models.plan = preview
        first = await self.send('调整生成数量', ui='modify')
        self.assertEqual(first.status, 'completed')
        self.assertEqual(first.response['outcome'], 'updated')
        self.assertEqual(first.response['diff'], [{'field': 'generation.num_molecules', 'before': 23, 'after': 48}])
        self.assertTrue(first.response['plan_changed'])
        self.assertEqual(first.response['plan_version'], 7)
        self.assertEqual(first.response['task_plan_version'], 2)
        self.assertIn('48', first.response['message'])
        self.assertNotRegex(first.response['message'], '提交|新建')
        second = await self.send('保留当前数量', ui='modify')
        self.assertEqual(second.status, 'completed')
        self.synthesis.assert_not_called()
        self.assertEqual(second.response['outcome'], 'noop')
        self.assertTrue(second.response['noop'])
        self.assertFalse(second.response['plan_changed'])
        self.assertEqual(second.response['diff'], [])
        self.assertNotRegex(second.response['message'], '提交|新建|更新|Resubmitted')
        self.assertEqual(second.response['proposal_id'], first.response['proposal_id'])
        interactions = [call.args[0] for call in self.db.add.call_args_list if isinstance(call.args[0], WorkflowInteraction)]
        self.assertEqual(len(interactions), 2)
        for turn, interaction in zip((first, second), interactions):
            self.assertEqual(turn.response['task_plan'], self.task.task_plan)
            self.assertEqual(turn.response['normalized_plan'], run.plan_json)
            self.assertEqual(turn.response['plan_hash'], run.plan_hash)
            self.assertEqual(turn.response['plan_version'], run.plan_version)
            self.assertEqual(turn.response['version'], self.task.task_plan['version'])
            self.assertEqual(interaction.assistant_message, turn.response['message'])
            self.assertEqual(interaction.resulting_plan_version, run.plan_version)
            self.assertEqual(interaction.resulting_plan_hash, run.plan_hash)


class SavedExplanationTests(TurnCase):
    async def change_and_explain(self):
        return await self.send('把数量调到 48，并解释数量的含义。', 'modify_plan',
                               changes={'num_molecules': 48}, explanation_requested=True)

    async def test_committed_snapshot_and_event_precede_read_only_answer_and_review(self):
        self.draft(count=24)
        observations = []
        raw = '未经检查的回答'
        checked = '目标数量不保证实际产出。'

        async def explain(service, deps, question, state, *, autonomous, semantic):
            event = agent_turns.publish_turn.call_args.args[1]
            observations.append((autonomous, deepcopy(state['task_plan']), deepcopy(event)))
            return {'message': raw, 'operation': 'task_plan', 'values': {'untrusted': True}}, {}

        async def review(agent, prompt, deps, *, stage):
            if stage == 'output_evidence' and json.loads(prompt)['reply'].get('message') == raw:
                current = next(iter(self.turns.values()))
                observations.append(deepcopy(agent_sessions.turn_out(current)))
                return SimpleNamespace(output=research_safety.EvidenceVerdict(
                    consistent=False, corrected_message=checked))
            return await self.safety_response(agent, prompt, deps, stage=stage)

        self.answer.side_effect = explain
        self.checks.side_effect = review
        turn = await self.change_and_explain()
        (autonomous, plan, event), reviewing = observations
        self.assertFalse(autonomous)
        self.assertEqual(plan, self.task.task_plan)
        self.assertEqual(plan['definition']['workflow']['generation']['num_molecules'], 48)
        self.assertEqual(plan['state'], 'awaiting_approval')
        for update in (event, reviewing):
            self.assertEqual(update['status'], 'running')
            response = update['response']
            self.assertEqual(response['explanation_status'], 'pending')
            self.assertEqual(response['proposal_id'], plan['proposal_id'])
            self.assertEqual(response['commit_outcome'], turn.response['commit_outcome'])
            self.assertEqual(response['diff'], turn.response['diff'])
            self.assertNotIn('explanation', response)
            self.assertNotIn(raw, json.dumps(response, ensure_ascii=False))
        self.assertEqual(turn.response['explanation'], checked)
        self.assertEqual(turn.response['message'].count(checked), 1)
        self.assertNotIn('untrusted', self.session.confirmed_fields)
        self.execute.assert_called_once()

    async def test_timeout_preserves_save_and_duplicate_delivery_cannot_replay_it(self):
        self.draft(count=24)

        async def timeout(*args, **kwargs):
            current = next(iter(self.turns.values()))
            await agent_turns.run_turn(self.session.id, current.id, self.user, current.attempt, config={})
            raise TimeoutError()

        self.answer.side_effect = timeout
        with self.assertLogs('backend-agent', 'ERROR'):
            turn = await self.change_and_explain()
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(turn.response['explanation_status'], 'failed')
        self.assertEqual(turn.response['proposal_id'], self.task.task_plan['proposal_id'])
        self.assertEqual(turn.response['outcome'], 'updated')
        self.assertNotIn('explanation', turn.response)
        self.assertFalse(agent_sessions.turn_out(turn)['can_resume'])
        self.assertFalse(any(step['status'] == 'running' for step in turn.response['tools']))
        self.execute.assert_called_once()

    async def test_task_change_during_review_suppresses_answer(self):
        self.draft(count=24)

        async def explain(*args, **kwargs):
            self.session.research_task_id = uuid4()
            return {'message': '不应出现在其他任务中的解释。'}, {}

        self.answer.side_effect = explain
        turn = await self.change_and_explain()
        self.assertEqual(turn.response['explanation_status'], 'failed')
        self.assertNotIn('其他任务', turn.response['message'])
        self.execute.assert_called_once()

    async def test_answer_only_clearance_cannot_commit_or_publish_a_pending_save(self):
        previous = deepcopy(self.draft())
        self.answer_only = True
        turn = await self.change_and_explain()
        self.assertEqual(self.task.task_plan, previous)
        self.assertNotIn('explanation_status', turn.response)
        self.assertFalse(any(call.args[1]['response'].get('explanation_status')
                             for call in agent_turns.publish_turn.call_args_list))
        self.execute.assert_not_called()
