"""Offline checks for persisted receipts and evidence-reviewed companion text."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace

from backend.agent.presentation import commit_outcome, display_outcome
from backend.agent.reply_guards import commit_feedback
from backend.agent.research_safety import EvidenceVerdict
from backend.services import agent_turns
from tests import TurnCase


class FeedbackTurns(TurnCase):
    def setUp(self):
        super().setUp()
        self.synthesis = self.replace(agent_turns, 'post_commit_reply')

    async def test_explicit_companion_keeps_reviewed_explanation_and_qualification(self):
        self.draft(count=24)
        explanation = ('目标数量表示希望得到的候选数。提高目标通常会增加采样工作量。'
                       '候选需要通过有效性检查。重复的候选也可能被去掉。'
                       '因此最终数量可能低于目标。')
        turn = await self.send('把数量调到 48，并解释数量的含义。', 'modify_plan',
            changes={'num_molecules': 48}, explanation_requested=True,
            primary={'message': '目标已由 24 调整为 48。' + explanation + '任务已提交。'})
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        self.assertEqual(turn.response['commit_outcome']['outcome'], 'updated')
        self.assertEqual(turn.response['explanation'], explanation)
        self.assertEqual(turn.response['message'].count(explanation), 1)
        self.assertNotRegex(turn.response['message'], '已由|已提交')
        self.synthesis.assert_not_called()

    async def test_question_does_not_publish_an_existing_card(self):
        original = deepcopy(self.draft())
        answer = '目标数量表示希望得到的数量。'
        turn = await self.send('目标数量是什么意思？', primary={'message': answer})
        self.assertEqual(turn.response['message'], answer)
        for field in ('commit_outcome', 'outcome', 'explanation', 'proposal_id'):
            self.assertNotIn(field, turn.response)
        self.assertEqual(self.task.task_plan, original)
        self.synthesis.assert_not_called()

    async def test_requested_change_without_write_keeps_the_question(self):
        previous = deepcopy(self.draft())
        self.answer_only = True
        question = '应采用哪个值？'
        turn = await self.send('修改设置', 'modify_plan', requires_planning=True,
                               primary={'message': '已保存修改。' + question})
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(turn.response['commit_outcome']['outcome'], 'noop')
        self.assertFalse(turn.response['commit_outcome']['card_changed'])
        self.assertIn('未应用', turn.response['message'])
        self.assertIn(question, turn.response['message'])
        self.assertNotRegex(turn.response['message'], '已保存|批准')
        self.assertNotIn('proposal_id', turn.response)
        self.assertNotIn('explanation', turn.response)
        self.execute.assert_not_called()
        self.synthesis.assert_not_called()

    async def test_partial_edit_keeps_signed_values_and_discards_false_receipt(self):
        previous = deepcopy(self.draft(count=32))
        why = '不同指标的排序方向可能不同。'
        question = '要用哪个指标排序？'
        turn = await self.send('数量改为 74，并调整排序方式', 'modify_plan',
            changes={'num_molecules': 74}, requires_planning=True, primary={'operation': 'ask',
            'message': '修改已生效。' + why + question,
            'missing_requirements': ['metric'], 'clarification_fields': [{'id': 'text', 'requirement': 'metric'}]})
        response = turn.response
        commit = response['commit_outcome']
        self.assertEqual(commit['outcome'], 'needs_input')
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(response['version'], previous['version'])
        self.assertEqual(commit['card_summary']['count'], 32)
        self.assertEqual(commit['pending_settings']['count'], 74)
        self.assertFalse(commit['card_changed'])
        self.assertFalse(commit['awaiting_approval'])
        self.assertEqual(response['diff'], [])
        self.assertEqual(response['explanation'], why)
        self.assertIn(question, response['message'])
        self.assertIn('暂存', response['message'])
        self.assertNotRegex(response['message'], '已生效|批准')
        self.assertNotIn(previous['proposal_id'], json.dumps(commit))
        self.synthesis.assert_not_called()

    async def test_simple_change_and_confirmation_use_only_the_saved_card(self):
        self.draft(count=21)
        changed = await self.send('Set the count to 43', 'modify_plan', changes={'num_molecules': 43})
        response = changed.response
        commit = response['commit_outcome']
        self.assertEqual(commit, display_outcome(changed.audit['actual_commit_outcome']))
        self.assertTrue(commit['card_changed'])
        self.assertTrue(commit['awaiting_approval'])
        self.assertEqual(commit['version'], self.task.task_plan['version'])
        self.assertEqual(commit['card_summary'], response['card_summary'])
        self.assertEqual(response['card_summary']['count'], 43)
        self.assertTrue(response['diff'])
        self.assertNotIn('explanation', response)
        retained = await self.send('Keep the current draft', 'keep_current')
        self.assertEqual(retained.response['proposal_id'], response['proposal_id'])
        self.assertEqual(retained.response['commit_outcome']['outcome'], 'reused')
        self.assertFalse(retained.response['commit_outcome']['card_changed'])
        self.assertEqual(retained.response['diff'], [])
        self.assertNotIn('explanation', retained.response)
        self.synthesis.assert_not_called()

    async def compound(self):
        self.draft(count=20)
        message = '数量设为 46 并解释它的含义。'
        return await self.send(message, 'modify_plan', changes={'num_molecules': 46},
            requires_planning=True, primary={'operation': 'plan', 'command_evidence': message,
                'generation_request': {'engine': 'surfgen', 'num_molecules': 46},
                'message': '一定能达到目标数量。'})

    async def test_only_corrected_explanation_survives_a_conflicting_post_reply(self):
        reviewed = 'Le rendement réel peut varier.'

        async def review(agent, prompt, deps, *, stage):
            if stage == 'output_evidence':
                return SimpleNamespace(output=EvidenceVerdict(consistent=False, corrected_message=reviewed))
            return await self.safety_response(agent, prompt, deps, stage=stage)

        self.checks.side_effect = review
        self.synthesis.return_value = '[outcome]The job was launched.'
        turn = await self.compound()
        self.assertEqual(self.synthesis.await_args.args[3], reviewed)
        self.assertEqual(turn.response['explanation'], reviewed)
        self.assertIn(reviewed, turn.response['message'])
        self.assertNotRegex(turn.response['message'], 'launched|一定能达到')

    async def test_timeout_after_commit_does_not_replay_or_lose_the_receipt(self):
        saved = []

        def capture():
            for row in self.turns.values():
                if row.audit.get('pending_reply_status'):
                    saved.append(deepcopy(row.response))

        self.db.commit.side_effect = capture
        self.synthesis.side_effect = TimeoutError()
        with self.assertLogs('backend-agent', 'ERROR'):
            turn = await self.compound()
        self.assertEqual(len(saved), 1)
        self.assertEqual(turn.status, 'completed')
        for key in ('commit_outcome', 'diff', 'version', 'card_summary', 'message', 'proposal_id'):
            self.assertEqual(saved[0][key], turn.response[key])
        self.assertEqual(turn.response['proposal_id'], self.task.task_plan['proposal_id'])
        self.execute.assert_called_once()

    def test_error_preserves_only_committed_input_effect_and_current_version(self):
        plan = self.draft()
        audit = {'committed_effects': [{'kind': 'inputs_saved', 'version': self.session.input_revision}]}
        reply = {'error_code': 'PLAN_CHANGED', 'diff': [{'field': 'preview'}], 'explanation': 'Saved.'}
        commit = agent_turns._record_outcome(self.db, self.session, self.task, {}, reply, audit, 'modify')
        self.assertEqual(reply['commit_outcome']['outcome'], 'error')
        self.assertEqual(commit['version'], plan['version'])
        self.assertEqual(commit['changed_fields'], ['inputs'])
        self.assertEqual(reply['diff'], [])
        self.assertFalse(commit['card_changed'])
        self.assertNotIn('explanation', reply)
        feedback = commit_feedback(None, commit, 'The plan was saved.', 'en')
        self.assertIn('inputs were updated', feedback['message'])
        self.assertNotIn('plan was saved', feedback['message'])


class FeedbackPresentation(unittest.TestCase):
    def test_pending_status_cannot_override_the_question_or_claim_an_edit(self):
        commit = {'outcome': 'needs_input', 'operation': 'ask', 'previous_input_rejected': False,
                  'card_summary': {'stage': 'generation', 'state': 'awaiting_approval', 'count': 24},
                  'awaiting_approval': False, 'card_changed': False, 'changed_fields': ['pending.count'],
                  'pending_settings': {'count': 48}, 'missing_requirements': ['metric']}
        for language, status, dismissal, explanation, question in [
            ('zh', '目标已从 24 调整到 48，', '无需再提供信息。', '指标决定排序方向。', '请选择排序指标。'),
            ('en', 'The target has been adjusted from 24 to 48, ', 'No further input is required.',
             'The metric determines the order.', 'Which metric should we use, A or B?'),
        ]:
            with self.subTest(language=language):
                clean = commit_feedback(None, commit, explanation + '\n' + question, language)
                mixed = commit_feedback(None, commit, dismissal + '\n' + explanation + '\n' + status + question, language)
                self.assertEqual(mixed, clean)
                self.assertEqual(mixed['explanation'], explanation)
                self.assertEqual(mixed['message'].count(question), 1)
                self.assertEqual(commit_feedback(None, commit, dismissal, language),
                                 commit_feedback(None, commit, '', language))

    def test_long_review_keeps_complete_sentences_and_does_not_relax_excerpt_validation(self):
        commit = {'outcome': 'updated', 'operation': 'modify', 'previous_input_rejected': False,
                  'card_summary': {'stage': 'generation'}, 'awaiting_approval': True, 'changed_fields': []}
        lead = ('The target describes the requested quantity. Actual yields vary. Sampling takes time. '
                'More samples may broaden coverage; they do not guarantee better results.')
        text = lead + ' Additional measurements can help compare candidates.' * 12
        direct = commit_feedback(None, commit, text, 'en')
        # Directly reviewed prose keeps the full qualification, even beyond 600 characters.
        self.assertEqual(direct['explanation'], text)
        for template in ('[outcome]' + text, '[outcome]Better results are guaranteed.'):
            self.assertNotIn('explanation', commit_feedback(template, commit, text, 'en'))

    def test_saved_card_with_missing_inputs_is_distinct_from_a_pending_edit(self):
        before = {'input_revision': 2, 'task_plan': {'version': 4, 'proposal_id': 'old',
                  'state': 'awaiting_approval', 'definition': {'stage': 'preparation'}}}
        current = {**before, 'task_plan': {**before['task_plan'], 'version': 5, 'proposal_id': 'new'}}
        result = {'proposal_id': 'new', 'proposal_status': 'pending', 'missing_requirements': ['site']}
        commit, _ = commit_outcome(before, current, result, operation='task_plan')
        self.assertTrue(commit['card_changed'])
        self.assertEqual(commit['version'], 5)
        feedback = commit_feedback(None, commit, 'Which site should be used?', 'en')
        self.assertIn('draft was saved', feedback['message'])
        self.assertIn('Which site', feedback['message'])
        self.assertNotIn('approve', feedback['message'])
        self.assertNotIn('explanation', feedback)

    def test_companion_is_an_excerpt_in_its_original_language(self):
        state = {'input_revision': 1}
        commit, _ = commit_outcome(state, state, {'reused': True}, operation='keep_current')
        explanation = 'La valeur est une cible. Le résultat peut varier.'
        reviewed = 'The draft was saved. ' + explanation
        feedback = commit_feedback('[outcome]' + explanation, commit, reviewed, 'zh')
        self.assertEqual(feedback['explanation'], explanation)
        self.assertEqual(feedback['message'].count(explanation), 1)
        self.assertNotIn('saved', feedback['message'])

    def test_no_card_does_not_display_staged_choices_as_signed(self):
        before = {'input_revision': 4}
        after = {**before, 'workflow_preferences': {'generation_source': 'agent_turn',
                 'research_requirements': {'num_molecules': 63}}, 'pending_requirements': ['engine']}
        commit, changes = commit_outcome(before, after, {'missing_requirements': ['engine']}, operation='ask')
        self.assertEqual(commit['pending_settings'], {'count': 63})
        self.assertIsNone(commit['card_summary']['count'])
        self.assertEqual(changes, [])
        self.assertFalse(commit['awaiting_approval'])
        self.assertNotIn('raw_payload', display_outcome({**commit, 'raw_payload': {'internal': 'private'}}))

    def test_state_and_language_are_independent_of_the_explanation(self):
        for state in ('paused', 'pause_requested', 'running', 'completed'):
            with self.subTest(state=state):
                snapshot = {'input_revision': 12, 'task_plan': {'version': 3, 'state': state, 'definition': {}}}
                commit, _ = commit_outcome(snapshot, snapshot, {'missing_requirements': ['value']}, operation='ask')
                feedback = commit_feedback(None, commit, '已保存。实际结果可能不同。需要哪个值？', 'fr')
                self.assertEqual(commit['card_summary']['state'], state)
                self.assertEqual(commit['version'], 3)
                self.assertEqual('is paused' in feedback['message'], state == 'paused')
                self.assertIn('not been applied', feedback['message'])
                self.assertIn('需要哪个值？', feedback['message'])
                self.assertEqual(feedback['explanation'], '实际结果可能不同。')
                self.assertNotIn('已保存', feedback['message'])

    def test_template_cannot_add_unreviewed_facts_or_repeat_an_action(self):
        state = {'input_revision': 2}
        commit, _ = commit_outcome(state, state, {}, operation='modify')
        for claim in ('The task was executed.', '其余设置保持不变。', 'I have saved the plan.'):
            with self.subTest(claim=claim):
                result = commit_feedback('[outcome]' + claim, commit, claim, 'en')
                self.assertNotIn(claim, result['message'])
                self.assertNotIn('explanation', result)
        result = commit_feedback('[outcome]Higher is better.', commit, 'Higher is not always better.', 'en')
        self.assertNotIn('explanation', result)
