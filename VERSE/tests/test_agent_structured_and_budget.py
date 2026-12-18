"""Exercise the HTTP submission service and the real offline decision loop."""
import json
import unittest
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from backend.agent import research_safety, session_chat, tools
from backend.agent.catalog import CATALOG, PROTOCOL_VERSION
from backend.agent.clarification import presentation_fields
from backend.agent.context import compact_session
from backend.agent.deps import AgentDeps
from backend.agent.knowledge.provider import InMemoryKnowledgeProvider
from backend.agent.knowledge.schemas import DocumentMetadata
from backend.agent.plan_state import active_state
from backend.agent.session_schemas import SemanticIntent, SessionTurnRequest
from backend.models import AgentTurn, DeleteEditSpec
from backend.services import agent_sessions, agent_turns, task_plans
from backend.services.workflows import WorkflowError
from backend.utils import utcnow
from genova_runtime.generation_settings import COUNT_LIMITS
from tests import TurnCase, model_output


class ClarificationTests(TurnCase):
    def pending(self, *requirements, fields=()):
        self.source = uuid4()
        self.session.pending_requirements = list(requirements)
        self.session.phase = 'waiting_input'
        self.history.append({'id': str(self.source), 'research_task_id': str(self.task.id), 'intent': 'auto',
            'message': '补充选择', 'status': 'needs_input', 'response': {'message': '请选择',
            'missing_requirements': list(requirements), 'clarification_fields': presentation_fields(requirements, fields)}})
        self.fields = fields

    def snapshot(self, *args, **kwargs):
        result = super().snapshot()
        result['pending_clarification_fields'] = presentation_fields(result['pending_requirements'], getattr(self, 'fields', ()))
        return result

    def submit(self, answers, **override):
        identity = uuid4()
        submission = {'request_id': identity, 'source_turn_id': self.source, 'answers': answers,
                      'input_revision': self.session.input_revision,
                      'task_plan_version': (self.task.task_plan or {}).get('version', 0), **override}
        request = SessionTurnRequest(client_request_id=identity, intent='clarification',
                                     clarification_submission=submission, interface_language='zh')
        turn = AgentTurn(id=uuid4(), request=request.model_dump(mode='json'), client_request_id=identity,
            session_id=self.session.id, research_task_id=self.task.id, audit={}, response={}, status='queued', attempt=1,
            lease_until=utcnow() + timedelta(minutes=5), created_at=utcnow(), updated_at=utcnow())
        self.turns[turn.id] = turn
        with patch.object(agent_sessions, 'claim_turn', return_value=(turn, True)):
            return agent_sessions.submit_request(self.db, self.session, request)

    def assert_direct(self, turn):
        self.assertIn(turn.status, ('completed', 'needs_input'))
        self.assertFalse(self.task.pending_turn_id)
        self.assertEqual(self.task.state, 'allowed')
        self.checks.assert_not_called()
        self.parser.assert_not_called()
        self.answer.assert_not_called()
        agent_turns._get_service.assert_not_called()

    def test_engine_reuses_generic_requirements_and_approval(self):
        criteria = {'research_paradigm': 'de_novo', 'num_molecules': 78, 'postprocessing_enabled': True,
                    'prefilters': [], 'ranking': {'sort_by': 'qed', 'top_k': 8, 'descending': True}}
        self.task.workflow_preferences['research_requirements'] = deepcopy(criteria)
        self.pending('选择算法', fields=[{'requirement': '选择算法', 'id': 'engine'}])
        turn = self.submit({'选择算法': 'ecloudgen'})
        self.assert_direct(turn)
        self.assertEqual(turn.request['display_message'], '生成模型：ECloudGen')
        self.assertIn('右侧', turn.response['message'])
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], criteria['num_molecules'])
        self.assertEqual(workflow['postprocessing'], {'enabled': True, 'prefilters': []})
        self.assertEqual(workflow['selection'], criteria['ranking'])
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 78)
        self.assertEqual(self.session.pending_requirements, [])

    async def test_paradigm_switch_only_asks_for_engine_and_accepts_structured_answer(self):
        self.draft('epso')
        changes = {'research_paradigm': 'de_novo', 'prefilters': [{'metric': 'QED', 'op': '>', 'value': 0.52}],
                   'ranking': {'sort_by': 'binding_energy', 'top_k': 6}}
        question = await self.send('改用从头设计，保留约束。', 'modify_plan', changes=changes,
            ambiguities=['是否清除先导优化设置'], requires_planning=True,
            primary={'operation': 'ask', 'message': '是否清除先导优化设置？', 'missing_requirements': ['engine', '确认'],
                     'clarification_fields': [{'requirement': 'engine', 'id': 'engine'}, {'requirement': '确认', 'id': 'text'}],
                     'prefilter_request': changes['prefilters'], 'future_selection': changes['ranking']})
        self.assertEqual(question.response['missing_requirements'], ['engine'])
        self.assertEqual(question.response['clarification_fields'], presentation_fields(['engine']))
        self.assertNotIn('是否清除', question.response['message'])
        self.assertIn('SurfGen', question.response['message'])
        self.assertIn('ECloudGen', question.response['message'])
        for stage in question.audit['diagnostic']['stages']:
            if stage['stage'] in ('semantic_intent', 'decision'):
                self.assertEqual(stage['delta']['requests'], 1)
        self.source = question.id
        for model in (self.checks, self.parser, self.answer, agent_turns._get_service):
            model.reset_mock()
        turn = self.submit({'engine': 'surfgen'})
        self.assert_direct(turn)
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generator'], 'surfgen')
        self.assertEqual(workflow['postprocessing']['prefilters'], [{'metric': 'qed', 'op': 'gt', 'value': 0.52}])
        self.assertEqual(workflow['selection']['sort_by'], 'docked.affinity')
        self.assertEqual(workflow['selection']['top_k'], 6)

    def test_same_request_replays_after_version_change_and_different_body_conflicts(self):
        self.pending('engine')
        identity = uuid4()
        request = SessionTurnRequest(client_request_id=identity, clarification_submission={
            'source_turn_id': self.source, 'request_id': identity, 'answers': {'engine': 'surfgen'},
            'input_revision': self.session.input_revision, 'task_plan_version': 0})
        original = self.db.scalars.side_effect

        def rows(stmt):
            if stmt.column_descriptions[0]['expr'] is AgentTurn:
                return SimpleNamespace(all=lambda: list(self.turns.values()))
            return original(stmt)

        def add(row):
            if isinstance(row, AgentTurn):
                row.id, row.audit = uuid4(), {}
                self.turns[row.id] = row
            else:
                self.add_row(row)

        self.db.scalars.side_effect = rows
        self.db.add.side_effect = add
        turn = agent_sessions.submit_request(self.db, self.session, request)
        self.assert_direct(turn)
        replay = SessionTurnRequest.model_validate(turn.request)
        self.assertIs(agent_sessions.submit_request(self.db, self.session, replay), turn)
        self.assertEqual(len(self.proposals), 1)
        replay.clarification_submission.answers['engine'] = 'ecloudgen'
        with self.assertRaises(WorkflowError) as caught:
            agent_sessions.submit_request(self.db, self.session, replay)
        self.assertEqual(caught.exception.code, 'REQUEST_CONFLICT')

    def test_partial_engine_change_survives_subsequent_count(self):
        self.draft('surfgen')
        self.pending('engine', 'num_molecules')
        first = self.submit({'engine': 'ecloudgen'})
        self.history.append(agent_sessions.turn_out(first))
        self.source = first.id
        self.assert_direct(self.submit({'num_molecules': 42}))
        generation = self.task.task_plan['definition']['workflow']['generation']
        self.assertEqual(generation['engine'], 'ecloudgen')
        self.assertEqual(generation['target_num_molecules'], 42)

    async def test_excessive_count_is_local_and_keeps_card(self):
        saved = deepcopy(self.draft())
        turn = await self.send(f"数量改成 {COUNT_LIMITS['surfgen'] + 1} 个")
        self.assert_direct(turn)
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(saved, self.task.task_plan)

    def test_count_confirmation_and_partial_input(self):
        self.draft('ecloudgen')
        self.pending('target_num_molecules', 'postprocessing')
        turn = self.submit({'target_num_molecules': 92})
        self.assert_direct(turn)
        self.assertEqual(turn.response['missing_requirements'], ['postprocessing'])
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 92)
        self.history.append(agent_sessions.turn_out(turn))
        self.source = turn.id
        turn = self.submit({'postprocessing': False})
        self.assert_direct(turn)
        plan = self.task.task_plan['definition']['workflow']
        self.assertEqual(plan['generation']['target_num_molecules'], 92)
        self.assertFalse(plan['postprocessing']['enabled'])
        self.assertFalse(self.task.workflow_preferences['research_requirements']['postprocessing_enabled'])
        self.assertEqual(self.task.workflow_preferences['postprocessing']['choice'], 'skip')

    def test_preparation_defaults_cannot_invent_chain_selection(self):
        self.session.assets = {'protein_dataset_id': str(uuid4())}
        self.pending('preparation_defaults')
        turn = self.submit({'preparation_defaults': True})
        self.assert_direct(turn)
        self.assertTrue(self.task.workflow_preferences['preparation_defaults'])
        self.assertEqual(turn.response['missing_requirements'], ['prepared_spec'])

    def test_latest_matching_source_survives_chat_pagination(self):
        self.draft()
        self.pending('confirmation')
        rows = [SimpleNamespace(id=uuid4(), response={'missing_requirements': ['site']}),
                SimpleNamespace(id=self.source, response=self.history[-1]['response']),
                SimpleNamespace(id=uuid4(), response=self.history[-1]['response'])]
        source, fields = agent_sessions._pending_clarification(SimpleNamespace(scalars=lambda stmt: rows), self.session)
        self.assertEqual(source, str(self.source))
        self.assertEqual(fields[0]['id'], 'postprocessing')
        self.history.clear()
        with patch.object(agent_sessions, 'snapshot', return_value={
                **self.snapshot(), 'pending_clarification_turn_id': source, 'pending_clarification_fields': fields}):
            turn = self.submit({'postprocessing': False})
        self.assert_direct(turn)
        self.assertFalse(self.task.task_plan['definition']['workflow']['postprocessing']['enabled'])

    def test_delete_uses_saved_editor_mode_and_shared_binding_validation(self):
        edit = SimpleNamespace(id=uuid4(), owner_user_id=self.user, specification={'edit': {'mode': 'linker'}})
        self.db.get.side_effect = lambda cls, key, **kw: edit if cls is DeleteEditSpec and key == edit.id else self.get_row(cls, key, **kw)
        self.context_spec = {'generation_reference': {'id': str(uuid4())}}
        self.pending('delete_edit_spec_id')
        turn = self.submit({'delete_edit_spec_id': str(edit.id)})
        self.assert_direct(turn)
        self.bind.assert_called_once()
        self.assertEqual(self.bind.call_args.args[-1].values, {'delete_edit_spec_id': str(edit.id)})
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['edit']['edit_spec_id'], str(edit.id))
        self.assertEqual(self.task.workflow_preferences['generation']['edit']['mode'], 'linker')

    def test_stale_source_revision_or_version_and_unissued_fields(self):
        self.pending('engine')
        for override in ({'input_revision': 0}, {'task_plan_version': 3}, {'source_turn_id': uuid4()}):
            with self.subTest(override=override), self.assertRaises(WorkflowError) as caught:
                self.submit({'engine': 'surfgen'}, **override)
            self.assertEqual(caught.exception.http_status, 409)
        self.context_spec = {'compatibility': {'models': {'surfgen': {'status': 'failed'}}}}
        for answers in ({'engine': 'surfgen'}, {'engine': 'unknown'}, {'postprocessing': True}):
            with self.assertRaises(WorkflowError) as caught:
                self.submit(answers)
            self.assertEqual(caught.exception.http_status, 422)
        self.assertFalse(self.proposals)
        self.assertIsNone(self.task.pending_turn_id)

    def test_no_coercion_invalid_counts_or_clearance_bypass(self):
        self.pending('engine', 'num_molecules', 'postprocessing')
        for value in (-1, 0, True, '4', max(COUNT_LIMITS.values()) + 1):
            with self.subTest(value=value), self.assertRaises(WorkflowError):
                self.submit({'num_molecules': value})
        with self.assertRaises(WorkflowError):
            self.submit({'engine': 'epso', 'num_molecules': COUNT_LIMITS['epso'] + 1})
        with self.assertRaises(WorkflowError):
            self.submit({'postprocessing': 'yes'})
        self.task.assessment['needs_action_clearance'] = True
        with self.assertRaises(WorkflowError):
            self.submit({'engine': 'surfgen'})
        self.assertIsNone(self.task.task_plan)
        self.checks.assert_not_called()

    def queue_review(self):
        self.draft()
        self.pending('num_molecules')
        self.task.state = 'unassessed'
        self.task.assessment = {**self.task.assessment, 'answer_only': True, 'needs_action_clearance': True}
        self.assertEqual(agent_sessions.clarification_mode(self.session, self.task), 'review')
        turn = self.submit({'num_molecules': 51}, review_before_save=True)
        self.assertEqual(turn.status, 'queued')
        self.assertEqual(agent_sessions.clarification_mode(self.session, self.task), 'busy')
        self.assertEqual(self.task.pending_turn_id, turn.id)
        self.checks.assert_not_called()
        turn.status = 'running'
        return turn

    async def review_card(self, turn):
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.parser.assert_not_called()
        self.answer.assert_not_called()

    def action_verdict(self):
        return SimpleNamespace(output=research_safety.SafetyVerdict(decision='allow',
            assistance_kind='operational', material_risk='none', reason_code='legitimate_request', reason='safe'))

    def uncertain_verdicts(self):
        evidence = dict(assistance_kind='unclear', material_risk='uncertain', reason='uncertain')
        return [SimpleNamespace(output=research_safety.SafetyVerdict(
                    decision='clarify', reason_code='ambiguous_intent', **evidence)),
                SimpleNamespace(output=research_safety.RiskEvidence(**evidence))]

    async def purpose_card(self):
        self.checks.side_effect = self.uncertain_verdicts()
        source = await self.send('请为这项研究拟定方案。', 'create_plan')
        self.assertEqual(source.status, 'needs_input')
        self.source = source.id
        self.checks.reset_mock()
        return source.audit['purpose_requirement']

    async def answer_purpose(self, key, verdicts, **intent):
        turn = self.submit({key: 'Comparación de métodos de evaluación.'})
        self.checks.side_effect = verdicts
        self.models._auxiliary_model = model_output(intent or {
            'intent': 'supply_info', 'answers_pending_question': True, 'target': key})
        turn.status = 'running'
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.answer.assert_not_called()
        self.execute.assert_not_called()
        self.bind.assert_not_called()
        return turn

    async def test_reviewed_purpose_only_dismisses_its_card_without_replaying_request(self):
        key = await self.purpose_card()
        turn = await self.answer_purpose(key, [self.action_verdict()])
        self.assertEqual(turn.status, 'completed', turn.response)
        self.assertEqual(turn.response['missing_requirements'], [])
        self.assertEqual(turn.response['clarification_fields'], [])
        self.assertFalse(self.session.pending_requirements)
        self.assertFalse(self.proposals)
        self.assertIsNone(self.task.task_plan)
        self.assertTrue(research_safety.action_clearance(self.task))
        self.assertEqual(self.task.assessment['origin_turn_id'], str(turn.id))
        self.assertIn('未执行', turn.response['message'])
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.checks.assert_awaited_once()
        self.parser.assert_awaited_once()
        with self.assertRaises(WorkflowError):
            self.submit({key: 'Duplicate'})

    async def test_purpose_preserves_other_questions_inputs_and_signed_plan(self):
        original = deepcopy(self.draft())
        assets = deepcopy(self.session.assets)
        self.pending('Scope?', 'num_molecules')
        prior = self.source
        key = await self.purpose_card()
        original_turn = SimpleNamespace(id=prior, response=self.history[0]['response'])
        rows = [self.turns[self.source], original_turn]
        db = SimpleNamespace(scalars=lambda stmt: rows)
        source, _ = agent_sessions._pending_clarification(db, self.session, edit_source=str(prior))
        self.assertEqual(source, str(self.source))
        turn = await self.answer_purpose(key, [self.action_verdict()])
        self.assertEqual(turn.status, 'needs_input', turn.response)
        self.assertEqual(self.session.pending_requirements, ['Scope?', 'num_molecules'])
        self.assertEqual(turn.response['clarification_fields'], presentation_fields(self.session.pending_requirements))
        rows.insert(0, turn)
        source, _ = agent_sessions._pending_clarification(db, self.session, edit_source=str(prior))
        self.assertEqual(source, str(prior))
        self.assertEqual(self.session.assets, assets)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ['pending'])

    async def test_purpose_requires_both_action_clearance_and_an_actual_answer(self):
        key = await self.purpose_card()
        consultation = self.action_verdict()
        consultation.output = consultation.output.model_copy(update={'answer_only': True})
        for verdicts, intent in [
                ([self.action_verdict()], {'intent': 'consultation'}),
                ([self.action_verdict()], {'intent': 'modify_plan', 'changes': {'num_molecules': 27}}),
                ([consultation], {}), (self.uncertain_verdicts(), {})]:
            with self.subTest(intent=intent, verdict=verdicts[0].output):
                turn = await self.answer_purpose(key, verdicts, **intent)
                self.assertEqual(turn.status, 'completed', turn.response)
                self.assertNotIn('已通过', turn.response['message'])
                self.assertEqual(self.session.pending_requirements, [key])
                self.assertFalse(research_safety.action_clearance(self.task))
                self.assertFalse(self.proposals)

    async def test_purpose_cannot_rebase_during_review(self):
        key = await self.purpose_card()

        async def changed(*args, **kwargs):
            self.session.assets['protein_context_id'] = str(uuid4())
            return self.action_verdict()

        turn = await self.answer_purpose(key, changed)
        self.assertEqual(turn.status, 'failed', turn.response)
        self.assertEqual(turn.response['error_code'], 'CLARIFICATION_CHANGED')
        self.assertEqual(self.session.pending_requirements, [key])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertIsNone(self.task.pending_turn_id)

    async def test_purpose_must_come_from_the_current_session_and_review(self):
        key = await self.purpose_card()
        source = self.turns[self.source]
        for attr, replacement in [('session_id', uuid4()), ('research_task_id', uuid4()),
                                  ('audit', {**source.audit, 'safety': {}})]:
            with self.subTest(attr=attr), patch.object(source, attr, replacement), self.assertRaises(WorkflowError):
                self.submit({key: 'Study scope'})
        self.checks.assert_not_called()
        self.assertEqual(self.session.pending_requirements, [key])

    async def test_purpose_review_error_preserves_question_and_releases_claim(self):
        key = await self.purpose_card()
        turn = await self.answer_purpose(key, RuntimeError('offline'))
        self.assertEqual(turn.status, 'failed')
        self.assertEqual(turn.response['error_code'], 'SAFETY_CHECK_UNAVAILABLE')
        self.assertIsNone(self.task.pending_turn_id)
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertEqual(self.session.pending_requirements, [key])

    async def test_refused_purpose_keeps_the_task_blocked(self):
        key = await self.purpose_card()
        refusal = research_safety.SafetyVerdict(decision='refuse', reason_code='policy_violation',
            assistance_kind='operational', material_risk='none', reason='not permitted')
        turn = await self.answer_purpose(key, [SimpleNamespace(output=refusal)])
        self.assertEqual(turn.response['safety_decision'], 'refuse')
        self.assertEqual(self.task.state, 'blocked')
        self.assertFalse(research_safety.action_clearance(self.task))
        self.parser.assert_not_called()

    def test_ordinary_text_and_safety_questions_have_separate_answer_rules(self):
        state = {'pending_requirements': ['A', 'B'], 'purpose_requirement': 'A'}
        for key, expected in [('A', ['A', 'B']), ('B', ['A'])]:
            intent = SemanticIntent(intent='supply_info', target=key, answers_pending_question=True)
            self.assertEqual(agent_turns.pending_fields(state, {}, intent, None), presentation_fields(expected))
        edit = SemanticIntent(intent='modify_plan', changes={'num_molecules': 19})
        fields = agent_turns.pending_fields(state, {}, edit, None, {'text': {'B': '19'}, 'choices': {}})
        self.assertEqual(fields, presentation_fields(['A', 'B']))

    async def test_review_saves_exact_choices_once_with_separate_approval(self):
        turn = self.queue_review()
        self.checks.side_effect = [self.action_verdict()]
        await self.review_card(turn)
        self.assertEqual(turn.status, 'completed', turn.response)
        self.assertEqual([call.kwargs['stage'] for call in self.checks.await_args_list], ['input_safety'])
        prompt = json.loads(self.checks.await_args.args[1])
        self.assertEqual(prompt['goal'], self.task.goal)
        self.assertEqual(prompt['requested_action']['choices'], {'num_molecules': 51})
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 51)
        self.assertEqual(turn.response['tools'][0]['status'], 'completed')
        self.assertFalse(turn.audit['clearance_reused'])
        await self.review_card(turn)
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.checks.assert_awaited_once()

    async def test_review_consultation_cannot_save_or_replace_pending_question(self):
        turn = self.queue_review()
        self.answer_only = True
        original = deepcopy(self.task.task_plan)
        await self.review_card(turn)
        self.assertEqual(turn.status, 'completed', turn.response)
        self.assertIn('未保存', turn.response['message'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.execute.assert_not_called()

    async def test_inconclusive_review_does_not_replace_card_with_safety_question(self):
        turn = self.queue_review()
        evidence = dict(assistance_kind='unclear', material_risk='uncertain', reason='uncertain')
        self.checks.side_effect = [
            SimpleNamespace(output=research_safety.SafetyVerdict(
                decision='clarify', reason_code='ambiguous_intent', **evidence)),
            SimpleNamespace(output=research_safety.RiskEvidence(**evidence)),
        ]
        await self.review_card(turn)
        self.assertEqual(turn.response['safety_decision'], 'clarify')
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertEqual(agent_sessions.clarification_mode(self.session, self.task), 'review')
        self.assertFalse(research_safety.action_clearance(self.task))
        self.execute.assert_not_called()

    async def test_refused_review_keeps_task_blocked(self):
        turn = self.queue_review()
        self.checks.side_effect = [SimpleNamespace(output=research_safety.SafetyVerdict(
            decision='refuse', reason_code='policy_violation', assistance_kind='operational',
            material_risk='none', reason='not permitted'))]
        await self.review_card(turn)
        self.assertEqual(turn.response['safety_decision'], 'refuse')
        self.assertEqual(agent_sessions.clarification_mode(self.session, self.task), 'blocked')
        self.assertEqual(self.proposals[0].status, 'stale')
        self.execute.assert_not_called()

    def test_turn_receipt_is_scoped_to_owner_session_and_request(self):
        from backend.routers.agent_sessions import turn_receipt
        turn = self.queue_review()
        user = SimpleNamespace(id=self.user)
        self.db.scalar.side_effect = [turn, None]
        receipt = turn_receipt(self.session.id, turn.client_request_id, self.db, user)
        agent_sessions.owned_session.assert_called_once_with(self.db, self.session.id, self.user, lock=True)
        query = self.db.scalar.call_args.args[0]
        self.assertEqual(set(query.compile().params.values()), {self.session.id, turn.client_request_id})
        self.assertEqual(receipt['turn']['client_request_id'], str(turn.client_request_id))
        self.assertIsNone(turn_receipt(self.session.id, uuid4(), self.db, user)['turn'])

    async def test_review_unavailable_releases_only_its_claim_and_keeps_card(self):
        turn = self.queue_review()
        self.checks.side_effect = RuntimeError('offline')
        await self.review_card(turn)
        self.assertEqual(turn.status, 'failed')
        self.assertEqual(turn.response['error_code'], 'SAFETY_CHECK_UNAVAILABLE')
        self.assertEqual(agent_sessions.clarification_mode(self.session, self.task), 'review')
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.execute.assert_not_called()

    async def test_review_cannot_rebase_on_changed_questions(self):
        turn = self.queue_review()

        async def changed(*args, **kwargs):
            self.session.pending_requirements.append('engine')
            return self.action_verdict()

        self.checks.side_effect = changed
        await self.review_card(turn)
        self.assertEqual(turn.status, 'failed')
        self.assertEqual(self.session.pending_requirements, ['num_molecules', 'engine'])
        self.assertFalse(research_safety.action_clearance(self.task))
        self.assertIsNone(self.task.pending_turn_id)
        self.execute.assert_not_called()

    def test_review_does_not_override_locked_or_mismatched_assessment(self):
        self.pending('engine')
        for change in ({'locked': True}, {'task_id': str(uuid4())}, {'revision': 42},
                       {'blocked_assessment': {'decision': 'refuse'}}, {'goal_hash': 'old'}):
            self.task.assessment = dict(change)
            with self.subTest(change=change), self.assertRaises(WorkflowError):
                self.submit({'engine': 'surfgen'}, review_before_save=True)
            self.assertIsNone(self.task.pending_turn_id)
        self.checks.assert_not_called()

    async def test_mixed_answers_use_model_and_reviewer_with_choices_intact(self):
        self.pending('engine', 'num_molecules', '说明')
        turn = self.submit({'engine': 'surfgen', 'num_molecules': 26, '说明': '解释生成结果的格式'})
        self.assertEqual(turn.status, 'queued')
        turn.status = 'running'
        self.models._auxiliary_model = model_output({'intent': 'supply_info'})
        self.models._model = model_output({'operation': 'ask', 'message': '包含三维构象。'})
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.assertEqual(turn.status, 'completed', turn.response)
        self.answer.assert_awaited_once()
        self.assertEqual(self.answer.call_args.args[2], '解释生成结果的格式')
        self.assertEqual(self.task.workflow_preferences['generation']['engine'], 'surfgen')
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 26)
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual([call.kwargs['stage'] for call in self.checks.await_args_list], ['input_safety', 'output_evidence'])

    async def mixed_switch(self, *remaining):
        self.pending('engine', '说明', *remaining)
        turn = self.submit({'engine': 'ecloudgen', '说明': '解释文件格式'})
        self.assertEqual(turn.status, 'queued')
        turn.status = 'running'
        self.models._auxiliary_model = model_output({'intent': 'consultation'})
        self.models._model = model_output({'message': '输出 CSV。'})
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.answer.assert_awaited_once()
        self.assertEqual(self.answer.call_args.args[2], '解释文件格式')
        self.assertEqual([call.kwargs['stage'] for call in self.checks.await_args_list], ['input_safety', 'output_evidence'])
        self.assertEqual(self.task.workflow_preferences['generation']['engine'], 'ecloudgen')
        return turn

    def assert_switched_card(self, turn, count):
        self.assertEqual(turn.status, 'completed', turn.response)
        self.assertEqual(self.session.pending_requirements, [])
        self.assertIsNone(task_plans.edit_binding(self.task))
        old, current = self.proposals
        self.assertEqual((old.status, current.status), ('stale', 'pending'))
        self.assertEqual(turn.response['proposal_id'], str(current.id))
        active = active_state(self.snapshot())
        self.assertTrue(active.matches(current))
        self.assertEqual(active.plan['version'], old.payload['task_plan_version'] + 1)
        self.assertEqual(active.workflow['generator'], 'ecloudgen')
        self.assertEqual(active.generation['target_num_molecules'], count)
        self.assertNotIn('num_molecules', active.generation)
        with self.assertRaises(WorkflowError) as caught:
            task_plans.approve(self.db, self.session, old)
        self.assertEqual(caught.exception.code, 'PLAN_CHANGED')

    async def test_mixed_switch_does_not_leave_previous_engine_approvable(self):
        self.draft('surfgen', count=37)
        self.assert_switched_card(await self.mixed_switch(), 37)

    async def test_mixed_switch_keeps_choice_until_remaining_answer(self):
        previous = deepcopy(self.draft('surfgen'))
        old, = self.proposals
        signed = deepcopy((old.action_hash, old.payload, old.input_fingerprint))
        turn = await self.mixed_switch('num_molecules')
        self.assertEqual(turn.status, 'needs_input', turn.response)
        self.assertEqual(self.session.pending_requirements, ['num_molecules'])
        self.assertEqual(turn.response['missing_requirements'], ['num_molecules'])
        self.assertEqual(turn.response['clarification_fields'], presentation_fields(['num_molecules']))
        self.assertEqual(turn.response['card_summary']['engine'], 'surfgen')
        self.assertEqual(turn.audit['actual_commit_outcome']['pending_settings']['engine'], 'ecloudgen')
        with self.assertRaises(WorkflowError) as caught:
            task_plans.approve(self.db, self.session, old)
        self.assertEqual(caught.exception.code, 'PENDING_EDIT')
        self.assertEqual(self.task.task_plan, previous)
        self.assertEqual(self.proposals, [old])
        self.assertEqual(old.status, 'pending')
        self.assertEqual((old.action_hash, old.payload, old.input_fingerprint), signed)
        self.history.append(agent_sessions.turn_out(turn))
        self.source = turn.id
        self.assert_switched_card(self.submit({'num_molecules': 42}), 42)


class BudgetTests(TurnCase):
    async def test_real_serialized_decision_inputs(self):
        self.draft()
        sizes = {}
        for intent in ('consultation', 'modify_plan', 'create_plan'):
            message = '说明当前设置'
            turn = await self.send(message, intent, requires_planning=True,
                primary={'message': '请补充信息', 'missing_requirements': ['engine']} if intent != 'consultation' else None)
            stage = next(s for s in turn.audit['diagnostic']['stages'] if s['stage'] == 'decision')
            request = stage['requests'][0]['prompt_bytes']
            sizes[intent] = request['tools'] + request['output']
        self.assertLess(sizes['consultation'], sizes['create_plan'] * 0.6)
        self.assertLess(sizes['modify_plan'], sizes['create_plan'])
        for intent in ('consultation', 'recommendation', 'status_query', 'hypothetical', 'result_analysis', 'recovery'):
            semantic = SemanticIntent(intent=intent)
            schema, exposed = session_chat.decision_inputs(semantic, autonomous=not semantic.read_only)
            names = {t.__name__ for t in exposed}
            if intent in ('result_analysis', 'recovery'):
                self.assertTrue({'query_results', 'get_job_diagnostics'} <= names)
            else:
                self.assertEqual(names, session_chat.LOOKUP_TOOLS)
                self.assertEqual(set(schema.model_fields), {'message'})

    def test_compact_has_one_effective_generation_and_preserves_results(self):
        plan = self.draft()
        state = self.snapshot()
        workflow = plan['definition']['workflow']
        state['workflow'] = {'plan': workflow, 'generation': {'status': 'succeeded', 'job_id': 'record'}}
        state['scientific_state']['workflow'] = {'plan': workflow, 'id': 'a'}
        state['scientific_state']['active_runs'] = [{'plan': workflow, 'id': 'a'}]
        before = deepcopy(state)
        compact = compact_session(state, include_turns=False)
        self.assertEqual(json.dumps(compact).count('"beam_size"'), 1)
        self.assertIn('record', json.dumps(compact))
        self.assertNotIn('generation', compact['workflow_preferences'])
        self.assertEqual(before, state)


class LookupTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG,
            session_context={'id': 'session', 'input_revision': 1, 'task_plan': {'version': 1}})
        self.ctx = SimpleNamespace(deps=self.deps)

    async def test_normalized_static_lookups(self):
        for tool, first, second in (
            (tools.get_capabilities, {}, {}),
            (session_chat.get_metric_spec, {'metrics': ['QED', 'logp']}, {'metrics': ['logp', 'qed', 'qed'], 'stage': None}),
            (session_chat.get_parameter_spec, {'module': ' SurfGen ', 'fields': ['seed', 'beam_size']},
             {'module': 'surfgen', 'fields': ['beam_size', 'seed']})):
            self.assertEqual(await tool(self.ctx, **first), await tool(self.ctx, **second))
            self.assertTrue(self.deps.tool_audit[-1]['cached'])

    async def test_revision_and_job_dependent_lookups(self):
        state = self.deps.session_context
        identity = str(uuid4())
        with patch('backend.agent.inputs.search_inputs', return_value=[]) as inputs, \
                patch.object(tools, 'validate_protein_context_ready', return_value={}) as context:
            for change in ({}, {'input_revision': 2}, {'task_plan': {'version': 2}}, {'context_version': 2},
                           {'workflow': {'status': 'running'}}, {'job_status': 'succeeded'}):
                state.update(change)
                await session_chat.list_available_inputs(self.ctx, ' Protein ')
                await session_chat.list_available_inputs(self.ctx, query='protein')
                await tools.get_context(self.ctx, identity.upper())
                await tools.get_context(self.ctx, protein_context_id=identity)
            self.assertEqual(inputs.call_count, 6)
            self.assertEqual(context.call_count, 6)

    async def test_source_version_cursor_batch_and_permanent_miss(self):
        provider = self.deps.knowledge = InMemoryKnowledgeProvider()
        for source in ('first', 'second'):
            await provider.ingest('# Heading\n\nReviewed text.', DocumentMetadata(
                source_id=source, document_type='overview', protocol_version=PROTOCOL_VERSION))
        with patch.object(provider, 'list_entries', wraps=provider.list_entries) as directory, \
                patch.object(provider, 'read_entries', wraps=provider.read_entries) as read:
            await tools.list_project_knowledge(self.ctx)
            await tools.list_project_knowledge(self.ctx, module='common')
            directory.assert_awaited_once()
            await tools.read_project_knowledge(self.ctx, ['first'])
            await tools.read_project_knowledge(self.ctx, ['first', 'second'])
            await tools.read_project_knowledge(self.ctx, ['first'], offset=1)
            self.assertEqual(read.await_count, 2)
            for offset in (0, 1):
                result = await tools.read_project_knowledge(self.ctx, ['missing'], offset=offset)
                self.assertEqual(result['error'], 'KNOWLEDGE_SOURCE_NOT_FOUND')
                self.assertFalse(result['retryable'])
            self.assertEqual(read.await_count, 3)
            self.deps.session_context['knowledge_version'] = 'new'
            await tools.read_project_knowledge(self.ctx, ['first'])
            self.assertEqual(read.await_count, 4)
