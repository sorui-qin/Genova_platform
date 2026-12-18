"""Offline contract tests for pending questions, signed drafts and turn replay."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from backend.agent.clarification import remaining_fields, resolve_submission
from backend.agent.language import completion_text, stage_goal
from backend.agent.session_schemas import ClarificationSubmission, SessionReply, SessionTurnRequest
from backend.models import AgentTurn, ResearchTask
from backend.services import agent_sessions as sessions, agent_turns, task_plans
from backend.services.agent_sessions import change_inputs, snapshot as public_snapshot
from backend.services.workflows import WorkflowError
from backend.utils import utcnow
from backend.workflows import commands
from backend.workflows.contracts import Command, digest
from tests import TurnCase, model_output


class QuestionTests(unittest.TestCase):
    def test_model_fields_accept_aliases_and_repeated_labels(self):
        reply = SessionReply(message='Which method?', missing_requirements=['Method?', 'engine'],
            clarification_fields=[{'requirement': 'Method?', 'id': key} for key in ('generator', 'engine')])
        self.assertEqual(remaining_fields({}, reply.model_dump()), [
            {'requirement': 'Method?', 'id': 'engine', 'type': 'engine'}])

    def test_aliases_and_translated_controls_share_one_answer_but_text_does_not(self):
        source = uuid4()
        state = {'pending_requirements': ['How many?', 'Scope?', 'Criterion?'],
                 'pending_clarification_fields': [{'requirement': 'How many?', 'id': 'target_num_molecules'}],
                 'pending_clarification_turn_id': str(source), 'input_revision': 4, 'task_plan_version': 3}
        fields = remaining_fields(state, {'missing_requirements': ['count', 'num_molecules', '数量', 'Scope?'],
                                         'clarification_fields': [{'requirement': '数量', 'id': 'num_molecules'}]})
        self.assertEqual([f['requirement'] for f in fields], state['pending_requirements'])
        submission = ClarificationSubmission(source_turn_id=source, answers={'count': 12},
                                             input_revision=4, task_plan_version=3)
        self.assertEqual(resolve_submission(submission, state)['remaining'], ['Scope?', 'Criterion?'])
        for change in ({'answers': {'text': 'both'}}, {'answers': {'count': 12, 'How many?': 20}},
                       {'source_turn_id': uuid4()}, {'task_plan_version': 2}, {'input_revision': 3}):
            with self.subTest(change=change), self.assertRaises(WorkflowError):
                resolve_submission(submission.model_copy(update=change), state)

    def test_discard_requires_an_isolated_versioned_request(self):
        body = dict(intent='discard_edit', client_request_id=uuid4(), base_revision=1, edit_source_turn_id=uuid4())
        for changes in ({'intent': 'ask'}, {'base_revision': None}, {'edit_source_turn_id': None},
                        {'message': 'also change it'}, {'values': {'name': 'other'}}, {'selection': {}}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                SessionTurnRequest(**{**body, **changes})

    def test_expired_source_is_not_recovered_from_history(self):
        session = SimpleNamespace(id=uuid4(), research_task_id=uuid4(), pending_requirements=['engine'], input_revision=3)
        rows = [SimpleNamespace(id=uuid4(), response={'missing_requirements': ['engine'],
                'input_revision': revision, 'task_plan_version': version}) for revision, version in [(2, 5), (3, 4)]]
        source, _ = sessions._pending_clarification(SimpleNamespace(scalars=lambda stmt: rows), session, 5)
        self.assertIsNone(source)
        session.pending_requirements.append('Scope?')
        rows.append(SimpleNamespace(id=uuid4(), response={'missing_requirements': ['engine'],
                    'input_revision': 3, 'task_plan_version': 5}))
        source, _ = sessions._pending_clarification(SimpleNamespace(scalars=lambda stmt: rows), session, 5)
        self.assertIsNone(source)


class PendingTests(TurnCase):
    mock_language = 'en'

    def setUp(self):
        super().setUp()
        self.replace(agent_turns, 'post_commit_reply', return_value='')
        self.original = deepcopy(self.draft(count=35, postprocessing={'enabled': True, 'prefilters': []}))
        self.proposal = self.proposals[0]
        self.proposal.updated_at = utcnow()
        self.turns[self.proposal.turn_id] = AgentTurn(id=self.proposal.turn_id, session_id=self.session.id,
            research_task_id=self.task.id, status='completed', client_request_id=uuid4(), request={'intent': 'ask',
            'message': ''}, audit={}, response={}, created_at=utcnow(), updated_at=utcnow())

    async def start_edit(self):
        return await self.send('Update the quantity and review the other settings.', 'modify_plan',
            changes={'num_molecules': 62}, requires_planning=True,
            primary={'operation': 'ask', 'message': 'Choose a method and whether to run postprocessing.',
                     'missing_requirements': ['generator', 'confirmation']})

    def submit(self, request):
        # Simulate the ID and timestamps assigned by flush. Keep the real claim and idempotency checks.
        original = self.db.scalars.side_effect

        def rows(stmt):
            if stmt.column_descriptions[0]['expr'] is AgentTurn:
                return SimpleNamespace(all=lambda: list(self.turns.values()))
            return original(stmt)

        def add(row):
            if isinstance(row, AgentTurn):
                row.id, row.audit = uuid4(), {}
                row.created_at = row.updated_at = utcnow()
                self.turns[row.id] = row
            else:
                self.add_row(row)

        with patch.object(self.db, 'scalars', side_effect=rows), patch.object(self.db, 'add', side_effect=add):
            return sessions.submit_request(self.db, self.session, request)

    def answer_request(self, source, answers):
        return SessionTurnRequest(client_request_id=uuid4(), intent='clarification', clarification_submission={
            'source_turn_id': source.id, 'answers': answers, 'input_revision': 1, 'task_plan_version': 1})

    def discard_request(self, source):
        return SessionTurnRequest(client_request_id=uuid4(), intent='discard_edit', base_revision=1,
                                  edit_source_turn_id=source.id, interface_language='en')

    def staged_request(self, source, **changes):
        request = self.answer_request(source, changes)
        request.clarification_submission.staged_proposal_id = self.proposal.id
        return request

    async def test_staged_switch_keeps_the_signed_plan_and_revalidates_the_method(self):
        first = await self.send('Hold the count at 53.', 'modify_plan', edit_mode='hold',
                                changes={'num_molecules': 53})
        view = self.view()
        self.assertIn('epso', view['staged_edit']['engine_options'])
        self.assertNotIn('epso', view['engine_options'])
        request = self.staged_request(first, engine='epso')
        second = self.submit(request)
        self.assertIs(self.submit(request), second)
        self.assertEqual(self.view()['staged_edit']['controls']['engine'], 'epso')
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.proposal.status, 'pending')

    async def test_hold_survives_sparse_controls_chat_refresh_and_finish(self):
        first = await self.send('Hold 56 molecules and ask me about postprocessing.', 'modify_plan',
            edit_mode='hold', changes={'num_molecules': 56}, reselect=['postprocessing'])
        original = deepcopy(task_plans.edit_binding(self.task)['original_choices'])
        self.assertEqual(self.view()['staged_edit']['controls'], {'engine': 'surfgen', 'num_molecules': 56})
        request = self.staged_request(first, num_molecules=61)
        second = self.submit(request)
        self.assertIs(self.submit(request), second)
        self.assertEqual(self.session.pending_requirements, ['postprocessing'])
        self.history.append(sessions.turn_out(second))
        await self.send('Explain the method.', 'consultation')
        self.assertEqual(self.view()['staged_edit']['source_turn_id'], str(second.id))
        third = self.submit(self.answer_request(second, {'postprocessing': False}))
        self.assertFalse(self.session.pending_requirements)
        self.assertTrue(self.view()['staged_edit']['held'])
        fourth = self.submit(self.staged_request(third, engine='ecloudgen'))
        self.assertEqual(task_plans.edit_binding(self.task)['original_choices'], original)
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.proposal.status, 'pending')
        self.submit(SessionTurnRequest(intent='finish_edit', base_revision=1, client_request_id=uuid4(),
                                       edit_source_turn_id=fourth.id))
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], 61)
        self.assertFalse(workflow['postprocessing']['enabled'])
        self.assertNotIn('staged_edit', self.view())

    async def test_review_of_staged_delta_keeps_signed_plan_and_replays_receipt(self):
        from backend.agent.research_safety import SafetyVerdict
        first = await self.start_edit()
        self.task.assessment = {**self.task.assessment, 'needs_action_clearance': True}
        self.assertEqual(self.view()['clarification_mode'], 'review')
        request = self.staged_request(first, num_molecules=68)
        request.clarification_submission.review_before_save = True
        turn = self.submit(request)
        self.assertIs(self.submit(request), turn)
        self.checks.reset_mock()
        self.parser.reset_mock()
        self.checks.side_effect = [SimpleNamespace(output=SafetyVerdict(decision='allow',
            assistance_kind='operational', material_risk='none', reason_code='legitimate_request', reason='safe'))]
        turn.status = 'running'
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.assertEqual(turn.status, 'needs_input', turn.response)
        self.assertIs(self.submit(request), turn)
        self.assertEqual(self.view()['staged_edit']['settings']['count'], 68)
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.proposal.status, 'pending')
        self.checks.assert_awaited_once()
        self.parser.assert_not_called()

    async def test_passive_controls_do_not_finish_until_last_answer(self):
        first = await self.start_edit()
        second = self.submit(self.staged_request(first, num_molecules=68))
        self.assertFalse(self.view()['staged_edit']['held'])
        self.history.append(sessions.turn_out(second))
        third = self.submit(self.answer_request(second, {'postprocessing': False}))
        self.assertEqual(self.session.pending_requirements, ['generator'])
        self.history.append(sessions.turn_out(third))
        self.submit(self.answer_request(third, {'engine': 'surfgen'}))
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 68)

    async def test_stale_or_invalid_delta_cannot_change_source_or_overwrite_choices(self):
        original = task_plans.original_choices(self.task.workflow_preferences)
        first = await self.send('Hold 57 molecules.', 'modify_plan', edit_mode='hold', changes={'num_molecules': 57})
        current = self.submit(self.staged_request(first, num_molecules=64))
        before = deepcopy(self.task.workflow_preferences)
        invalid = [self.staged_request(current, **delta) for delta in (
            {'num_molecules': 64}, {'num_molecules': 9999999}, {'num_molecules': True},
            {'engine': 'unknown'}, {'approved': True}, {'postprocessing': 'yes'})]
        invalid.append(self.staged_request(first, num_molecules=48))
        for key, value in [('staged_proposal_id', uuid4()), ('task_plan_version', 2), ('input_revision', 2)]:
            request = self.staged_request(current, num_molecules=48)
            setattr(request.clarification_submission, key, value)
            invalid.append(request)
        for request in invalid:
            with self.subTest(request=request), self.assertRaises(WorkflowError):
                self.submit(request)
            self.assertEqual(self.task.workflow_preferences, before)
        self.submit(self.discard_request(current))
        self.assertEqual(task_plans.original_choices(self.task.workflow_preferences), original)
        task_plans.require_no_pending_edit(self.task)
        self.assertEqual(self.task.task_plan, self.original)

    async def test_empty_and_identical_holds_preserve_the_existing_source(self):
        for changes in ({}, {'num_molecules': 35}):
            await self.send('Hold 35 molecules.', 'modify_plan', edit_mode='hold', changes=changes)
            self.assertNotIn('staged_edit', self.view())
            task_plans.require_no_pending_edit(self.task)
        first = await self.start_edit()
        await self.send('Hold 62 molecules.', 'modify_plan', edit_mode='hold', changes={'num_molecules': 62})
        self.assertEqual(self.view()['staged_edit']['source_turn_id'], str(first.id))
        self.assertFalse(self.view()['staged_edit']['held'])
        self.assertEqual(self.session.pending_requirements, ['generator', 'confirmation'])

    async def test_unsigned_controls_require_clearance_and_never_approve(self):
        self.task.task_plan = None
        self.proposals.clear()
        self.task.workflow_preferences = {'reply_language': 'en'}
        first = await self.send('Hold SurfGen and 39 molecules.', 'create_plan', edit_mode='hold',
                                changes={'engine': 'surfgen', 'num_molecules': 39})
        request = SessionTurnRequest(client_request_id=uuid4(), intent='clarification', clarification_submission={
            'source_turn_id': first.id, 'answers': {'postprocessing': False}, 'input_revision': 1,
            'task_plan_version': 0, 'staged_proposal_id': 'unsigned'})
        self.task.assessment['needs_action_clearance'] = True
        with self.assertRaises(WorkflowError):
            self.submit(request)
        self.task.assessment.pop('needs_action_clearance')
        second = self.submit(request)
        self.assertIs(self.submit(request), second)
        self.assertFalse(self.proposals)
        self.assertEqual(self.view()['staged_edit']['controls'],
                         {'engine': 'surfgen', 'num_molecules': 39, 'postprocessing': False})
        self.submit(SessionTurnRequest(intent='finish_edit', base_revision=1, client_request_id=uuid4(),
                                       edit_source_turn_id=second.id))
        self.assertEqual([proposal.status for proposal in self.proposals], ['pending'])

    def view(self):
        rows = [t for t in reversed(list(self.turns.values())) if t.status == 'needs_input']
        context = SimpleNamespace(id=self.context, meta={}, name='test', status='ready')
        with patch.object(self.db, 'scalars', side_effect=lambda stmt: rows if stmt.column_descriptions[0]['expr']
                          is AgentTurn else []), patch.object(sessions, 'get_owned_dataset', return_value=context), \
                patch.object(sessions, '_session_presentation', return_value={'drafts': [], 'active_round_id': None}), \
                patch('backend.agent.user_settings.list_work_preferences', return_value=[]):
            return public_snapshot(self.db, self.session)

    async def test_partial_changes_and_consultation_then_exactly_one_replacement(self):
        first = await self.start_edit()
        edit = self.view()['pending_edit']
        self.assertEqual(edit, {'proposal_id': str(self.proposal.id), 'version': 1,
                                'source_turn_id': str(first.id), 'settings': {'count': 62}})
        second = await self.send('Set the count to 79', 'modify_plan', changes={'num_molecules': 79})
        self.assertEqual(second.response['missing_requirements'], ['generator', 'confirmation'])
        self.assertNotIn('proposal_id', second.response)
        self.assertIsNone(second.response.get('task_plan'))
        await self.send('How do these settings affect the output?', 'consultation',
            primary={'message': 'The count sets the requested number of molecules.'})
        self.assertEqual(self.view()['pending_edit']['source_turn_id'], str(second.id))
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.proposal.status, 'pending')
        with self.assertRaises(WorkflowError):
            self.submit(self.answer_request(first, {'engine': 'surfgen'}))
        self.turns = {key: turn for key, turn in self.turns.items() if turn.status != 'queued'}
        request = self.answer_request(second, {'engine': 'ecloudgen'})
        third = self.submit(request)
        self.history.append(sessions.turn_out(third))
        self.assertEqual(third.response['missing_requirements'], ['confirmation'])
        self.assertIs(self.submit(request), third)
        self.assertEqual(len(self.proposals), 1)
        final = self.submit(self.answer_request(third, {'postprocessing': False}))
        self.assertEqual(final.status, 'completed')
        self.assertEqual(self.session.pending_requirements, [])
        self.assertNotIn('pending_edit', self.view())
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertEqual(self.task.task_plan['version'], 2)
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['target_num_molecules'], 79)
        self.assertFalse(workflow['postprocessing']['enabled'])
        with self.assertRaises(WorkflowError):
            task_plans.approve(self.db, self.session, self.proposal)

    async def test_invalid_count_and_mixed_submission_keep_unanswered_field(self):
        await self.start_edit()
        invalid = await self.send('Set the count to -1')
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 62)
        self.assertEqual([f['type'] for f in invalid.response['clarification_fields']], ['engine', 'confirmation'])
        self.assertIn('62', invalid.response['message'])
        # Only an explicit request to choose the quantity again should reopen that control.
        more = await self.send('Also ask me about the scope and let me choose the quantity again.',
            'modify_plan', requires_planning=True, reselect=['num_molecules'],
            primary={'message': 'Which scope and quantity should I use?', 'missing_requirements': ['Scope?', 'count'],
                     'clarification_fields': [{'requirement': 'Scope?', 'id': 'text'},
                                              {'requirement': 'count', 'id': 'num_molecules'}]})
        mixed = self.submit(self.answer_request(more, {'count': 51, 'Scope?': 'Use the full set.'}))
        mixed.status = 'running'
        self.models._auxiliary_model = model_output({'intent': 'supply_info'})
        self.models._model = model_output({'operation': 'ask', 'message': 'Which method should I use?',
            'missing_requirements': ['Which method?'], 'clarification_fields': [{'requirement': 'Which method?', 'id': 'engine'}]})
        await agent_turns.run_turn(self.session.id, mixed.id, self.user, 1, config={})
        self.assertEqual(mixed.status, 'needs_input', mixed.response)
        self.assertEqual(self.session.pending_requirements, ['generator', 'confirmation'])
        self.assertEqual(self.view()['pending_edit']['settings'], {'count': 51})
        self.assertEqual(self.task.task_plan, self.original)

    def test_repeated_context_binding_cannot_unlock_an_unfinished_edit(self):
        source = self.turns[self.proposal.turn_id]
        self.session.pending_requirements = ['valid_structure_selection']
        task_plans.mark_pending_edit(self.session, self.task, source)
        request = SessionTurnRequest(client_request_id=uuid4(), intent='bind', base_revision=1,
                                     values={'protein_context_id': self.context})
        with patch.object(commands, 'design'), patch.object(commands, 'update_inputs', return_value=[]), \
                self.assertRaises(WorkflowError) as error:
            change_inputs(self.db, self.session, source, request)
        self.assertEqual(error.exception.code, 'PENDING_EDIT')
        self.assertIsNotNone(task_plans.edit_binding(self.task))
        self.assertEqual(self.session.pending_requirements, ['valid_structure_selection'])
        self.assertEqual(self.task.task_plan, self.original)

    async def test_approval_guards_run_before_save_and_before_status_change(self):
        await self.start_edit()
        with patch.object(task_plans, 'save') as save, patch.object(commands, 'save_plan') as save_plan:
            for operation in ('approve_task_plan', 'patch_task_plan', 'create_workflow', 'patch_workflow'):
                cmd = Command(command_id=uuid4(), expected_version=1, task_plan_version=1, operation=operation,
                              approve_after_save=operation.endswith('workflow'))
                with self.subTest(operation=operation), self.assertRaises(WorkflowError) as error:
                    commands.execute(self.db, self.session, cmd, source='card')
                self.assertEqual(error.exception.code, 'PENDING_EDIT')
            save.assert_not_called()
            save_plan.assert_not_called()
        with patch.object(self.db, 'scalar', side_effect=lambda stmt: self.task if
                          stmt.column_descriptions[0]['expr'] is ResearchTask else self.proposal):
            with self.assertRaises(WorkflowError):
                sessions.approve_proposal(self.db, self.session, self.proposal.id, self.proposal.action_hash)
            with self.assertRaises(WorkflowError):
                task_plans.approve(self.db, self.session, self.proposal)
        self.assertEqual(self.proposal.status, 'pending')
        self.assertEqual(self.task.task_plan, self.original)

    async def test_rejected_count_preserves_form_and_discard_source(self):
        first = await self.start_edit()
        await self.send('Set the count to -1')
        view = self.view()
        self.assertEqual(view['pending_requirements'], ['generator', 'confirmation'])
        self.assertEqual(view['pending_clarification_turn_id'], str(first.id))
        self.assertEqual(view['pending_edit']['source_turn_id'], str(first.id))
        self.assertNotIn('original_choices', str(view))
        revised = self.submit(self.answer_request(first, {'engine': 'ecloudgen'}))
        self.assertEqual(revised.response['missing_requirements'], ['confirmation'])
        before = set(self.turns)
        with self.assertRaises(WorkflowError):
            self.submit(self.discard_request(first))
        self.assertEqual(set(self.turns), before)

    async def test_legacy_discard_does_not_restore_clearance(self):
        first = await self.start_edit()
        self.task.state = 'unassessed'
        self.task.assessment = {'needs_action_clearance': True}
        request = self.discard_request(first)
        discarded = self.submit(request)
        self.assertIs(self.submit(request), discarded)
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.task.state, 'unassessed')
        self.assertEqual(self.task.assessment, {'needs_action_clearance': True})
        with self.assertRaises(WorkflowError) as denied:
            sessions.approve_proposal(self.db, self.session, self.proposal.id, self.proposal.action_hash)
        self.assertEqual(denied.exception.code, 'SAFETY_ASSESSMENT_REQUIRED')
        self.assertEqual(self.proposal.status, 'pending')

    async def test_finish_held_edit_requires_clearance_and_creates_one_pending_card(self):
        held = await self.send('Hold the count at 58.', 'modify_plan',
                               changes={'num_molecules': 58}, edit_mode='hold')
        request = SessionTurnRequest(intent='finish_edit', base_revision=1, client_request_id=uuid4(),
                                     edit_source_turn_id=held.id)
        self.task.assessment['needs_action_clearance'] = True
        with self.assertRaises(WorkflowError):
            self.submit(request)
        self.task.assessment.pop('needs_action_clearance')
        finished = self.submit(request)
        self.assertIs(self.submit(request), finished)
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 58)
        self.assertIsNone(task_plans.edit_binding(self.task))
        self.assertNotIn('_hold_plan', self.task.workflow_preferences)

    async def test_unsigned_clear_keeps_assets_and_rejects_mixed_payloads(self):
        self.task.task_plan = None
        self.proposals.clear()
        self.task.workflow_preferences = {'reply_language': 'en'}
        assets = deepcopy(self.session.assets)
        held = await self.send('Record 25 molecules for later.', 'create_plan', edit_mode='hold',
                               changes={'num_molecules': 25})
        edit = self.view()['staged_edit']
        self.assertIsNone(edit['proposal_id'])
        self.assertEqual(edit['source_turn_id'], str(held.id))
        body = dict(client_request_id=uuid4(), base_revision=1, edit_source_turn_id=held.id)
        for intent in ('finish_edit', 'clear_draft'):
            for extra in ({'message': 'also edit'}, {'display_message': 'approve'}, {'values': {'name': 'x'}}):
                with self.subTest(intent=intent, extra=extra), self.assertRaises(ValidationError):
                    SessionTurnRequest(intent=intent, **body, **extra)
        result = self.submit(SessionTurnRequest(intent='finish_edit', **body))
        self.assertEqual(result.status, 'needs_input')
        self.assertIn('engine', self.session.pending_requirements)
        current = sessions.staged_edit(self.db, self.session, self.task)
        request = SessionTurnRequest(intent='clear_draft', base_revision=1, client_request_id=uuid4(),
                                     edit_source_turn_id=current['source_turn_id'])
        cleared = self.submit(request)
        self.assertIs(self.submit(request), cleared)
        self.assertEqual(self.session.assets, assets)
        self.assertFalse(self.session.pending_requirements)
        self.assertFalse(self.proposals)
        self.assertNotIn('_hold_plan', self.task.workflow_preferences)

    async def test_discard_is_scoped_idempotent_and_does_not_approve(self):
        self.task.workflow_preferences['unrelated'] = {'preserve': True}
        first = await self.start_edit()
        second = await self.send('Change the count to 80', 'modify_plan', changes={'num_molecules': 80})
        with self.assertRaises(WorkflowError):
            sessions.discard_edit(self.db, self.session, self.task, first, first.id)
        request = self.discard_request(second)
        discarded = self.submit(request)
        self.assertIs(self.submit(request), discarded)
        self.assertIn('unchanged', discarded.response['message'])
        self.assertNotIn('approve', discarded.response['message'].lower())
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 35)
        self.assertEqual(self.task.workflow_preferences['unrelated'], {'preserve': True})
        self.assertEqual(self.session.pending_requirements, [])
        self.assertEqual(self.task.task_plan, self.original)
        self.assertEqual(self.proposal.status, 'pending')
        self.assertNotIn('pending_edit', self.view())
        with self.assertRaises(WorkflowError) as conflict:
            self.submit(request.model_copy(update={'edit_source_turn_id': first.id}))
        self.assertEqual(conflict.exception.code, 'REQUEST_CONFLICT')
        with self.assertRaises(WorkflowError):
            self.submit(self.discard_request(second))

    async def test_discard_rechecks_authorization_and_signed_inputs(self):
        first = await self.start_edit()
        self.proposal.action_hash = '0' * 64
        with self.assertRaises(WorkflowError) as stale:
            sessions.discard_edit(self.db, self.session, self.task, first, first.id)
        self.assertEqual(stale.exception.code, 'INPUT_CHANGED')
        self.task.assessment['needs_action_clearance'] = True
        with self.assertRaises(WorkflowError) as denied:
            self.submit(self.discard_request(first))
        self.assertEqual(denied.exception.code, 'SAFETY_ASSESSMENT_REQUIRED')
        self.assertEqual(self.task.task_plan, self.original)
        self.assertTrue(task_plans.edit_binding(self.task))

    async def test_incomplete_method_switch_does_not_rebind_inputs(self):
        seed = {'dataset_id': str(uuid4())}
        self.session.assets['optimization_seed'] = seed
        old = deepcopy(self.draft('epso', seed_source=seed))
        self.task.workflow_preferences['seed_source'] = seed
        assets = deepcopy(self.session.assets)
        with patch.object(commands, 'design') as design:
            question = await self.send('Switch to de novo design.', 'modify_plan',
                changes={'research_paradigm': 'de_novo', 'num_molecules': 44})
        self.assertEqual(question.response['missing_requirements'], ['engine'])
        self.assertEqual(self.task.task_plan, old)
        self.assertEqual(self.proposals[-1].status, 'pending')
        self.assertEqual(self.session.assets, assets)
        self.assertEqual(self.session.input_revision, 1)
        design.assert_not_called()
        self.assertEqual(self.view()['pending_edit']['settings']['research_paradigm'], 'de_novo')

    async def test_text_answer_completes_mixed_edit_before_evidence_review(self):
        first = await self.send('Change the count and check the scope.', 'modify_plan',
            changes={'num_molecules': 74}, requires_planning=True, primary={'message': 'What scope and options?',
                'missing_requirements': ['Scope?', 'postprocessing'],
                'clarification_fields': [{'requirement': 'Scope?', 'id': 'text'}]})
        mixed = self.submit(self.answer_request(first, {'postprocessing': False, 'Scope?': 'All records.'}))
        mixed.status = 'running'
        self.models._auxiliary_model = model_output({'intent': 'supply_info', 'answers_pending_question': True})
        self.models._model = model_output({'message': 'The scope is clear.'})
        self.checks.reset_mock()
        await agent_turns.run_turn(self.session.id, mixed.id, self.user, 1, config={})
        self.assertEqual(mixed.status, 'completed', mixed.response)
        self.assertIn('output_evidence', [call.kwargs['stage'] for call in self.checks.await_args_list])
        self.assertEqual(self.task.task_plan['version'], 2)
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['num_molecules'], 74)
        self.assertFalse(workflow['postprocessing']['enabled'])
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual([p.status for p in self.proposals], ['stale', 'pending'])

    def test_reconcile_does_not_materialize_an_incomplete_plan(self):
        self.task.task_plan = None
        self.session.phase = 'ready_for_planning'
        self.session.pending_requirements = ['postprocessing', 'Scope?']
        with patch.object(sessions, 'continue_reading'), patch.object(sessions, '_reconcile_session'), \
                patch.object(commands, 'save_plan') as save, patch.object(self.db, 'scalars'):
            sessions._sync_session(self.db, self.session)
        save.assert_not_called()
        self.assertEqual(self.session.pending_requirements, ['postprocessing', 'Scope?'])

    def test_translated_stage_labels_reuse_the_exact_signed_proposal(self):
        turn = self.turns[self.proposal.turn_id]
        save = task_plans.save
        self.task.assessment = {**self.task.assessment, 'language': 'zh'}
        first = save(self.db, self.session, turn, {'completion': completion_text('generation', 'zh')})
        original = deepcopy(first['task_plan'])
        proposal = self.proposals[-1]
        signed = deepcopy((proposal.payload, proposal.input_fingerprint, proposal.action_hash))
        size = len(self.proposals)
        for language in ('en', 'zh', 'en'):
            self.task.assessment = {**self.task.assessment, 'language': language}
            definition = deepcopy(original['definition'])
            definition['goal'] = stage_goal('generation', definition['workflow'], language)
            definition['completion'] = completion_text('generation', language)
            result = save(self.db, self.session, turn, definition)
            self.assertTrue(result['reused'])
            self.assertEqual(result['proposal_id'], str(proposal.id))
            self.assertEqual(self.task.task_plan, original)
            self.assertEqual(len(self.proposals), size)
            self.assertEqual((proposal.payload, proposal.input_fingerprint, proposal.action_hash), signed)
        self.session.input_revision += 1
        changed = save(self.db, self.session, turn, definition)
        self.assertFalse(changed['reused'])
        self.assertEqual(changed['task_plan']['version'], original['version'] + 1)

    def test_structured_objectives_and_custom_completion_are_not_display_labels(self):
        turn = self.turns[self.proposal.turn_id]
        for key, value in [('goal', 'Compare diversity across groups'), ('goal', 'Compare coverage across groups'),
                           ('completion', 'Report coverage for each group'), ('required_candidates', 5)]:
            with self.subTest(field=key, value=value):
                previous = self.proposals[-1]
                version = self.task.task_plan['version']
                result = task_plans.save(self.db, self.session, turn, {key: value})
                self.assertFalse(result['reused'])
                self.assertEqual(result['task_plan']['definition'][key], value)
                self.assertEqual(result['task_plan']['version'], version + 1)
                self.assertEqual(previous.status, 'stale')
                self.assertTrue(task_plans.save(self.db, self.session, turn, {key: value})['reused'])

    def test_normal_card_save_and_approval_with_no_edit(self):
        self.session.pending_requirements = ['An unrelated question']
        self.assertNotIn('pending_edit', self.view())
        turn = self.turns[self.proposal.turn_id]
        draft = task_plans.save(self.db, self.session, turn, {'auto_hours': 8})
        self.assertEqual(draft['task_plan']['version'], 2)
        with patch.object(commands, 'design', return_value=SimpleNamespace(revision=1)):
            task_plans.approve(self.db, self.session, self.proposals[-1])
        self.assertEqual(self.task.task_plan['state'], 'running')
        self.assertEqual(self.session.input_revision, 2)

    def test_request_without_discard_preserves_legacy_hash(self):
        request = SessionTurnRequest(client_request_id=uuid4(), message='Explain this')
        with patch.object(self.db, 'scalars'):
            turn, _ = sessions.claim_turn(self.db, self.session, request)
        self.assertNotIn('edit_source_turn_id', turn.request)
        self.assertEqual(turn.request_hash, digest(turn.request))
