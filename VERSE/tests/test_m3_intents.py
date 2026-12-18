"""Offline routing contracts. The auxiliary output is supplied, never inferred by a live model."""
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from backend.agent import research_safety, session_chat
from backend.agent.preparation import research_parameters, semantic_stage_request
from backend.agent.session_schemas import SemanticIntent, SessionDecision
from backend.services import agent_turns, task_plans
from tests import TurnCase, model_output, test_agent_structured_and_budget as structured


class SemanticTurns(TurnCase):
    mock_language = 'en'

    async def test_unmet_condition_and_exploration_cannot_apply_even_a_populated_delta(self):
        original = deepcopy(self.draft())
        self.session.pending_requirements = ['Scope?', 'Criterion?']
        for intent in ('conditional', 'hypothetical', 'clarify', 'recommendation', 'consultation'):
            with self.subTest(intent=intent):
                turn = await self.send('What would this change involve?', intent,
                    changes={'num_molecules': 63}, answers_pending_question=True, target='Scope?')
                self.assertEqual(turn.status, 'completed')
                self.assertFalse(self.answer.await_args.kwargs['autonomous'])
                self.assertEqual(self.session.pending_requirements, ['Scope?', 'Criterion?'])
                self.assertEqual(self.task.task_plan, original)
                self.assertNotIn('proposal_id', turn.response)
        self.execute.assert_not_called()

    async def test_final_correction_wins_over_retracted_invalid_value(self):
        self.draft()
        turn = await self.send('Set the count to 0, correction, use 56 instead.', 'modify_plan',
                               changes={'num_molecules': 56})
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 56)
        self.parser.assert_awaited_once()
        self.answer.assert_not_called()
        self.assertEqual([c.kwargs['stage'] for c in self.checks.await_args_list], ['input_safety', 'output_evidence'])

    async def test_companion_is_read_only_and_only_reviewed_text_reaches_the_receipt(self):
        self.draft()
        corrected = 'The actual count may fall short of the target.'

        async def review(agent, prompt, deps, *, stage):
            if stage == 'output_evidence':
                return SimpleNamespace(output=research_safety.EvidenceVerdict(
                    consistent=False, corrected_message=corrected))
            return await self.safety_response(agent, prompt, deps, stage=stage)

        self.checks.side_effect = review
        with patch.object(agent_turns, 'post_commit_reply') as synthesis:
            turn = await self.send('Change the count to 55 and explain the effect.', 'modify_plan',
                changes={'num_molecules': 55}, explanation_requested=True,
                primary={'message': 'The output is guaranteed to reach the target count.'})
        self.parser.assert_awaited_once()
        self.answer.assert_awaited_once()
        self.assertFalse(self.answer.await_args.kwargs['autonomous'])
        synthesis.assert_not_called()
        self.assertEqual(turn.response['explanation'], corrected)
        self.assertIn(corrected, turn.response['message'])
        self.assertNotIn('guaranteed', turn.response['message'])
        self.assertEqual(self.task.task_plan['definition']['workflow']['generation']['num_molecules'], 55)
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')

    async def test_assumption_is_visible_but_cannot_add_a_stage(self):
        self.draft()
        turn = await self.send('Make the draft a little smaller.', 'modify_plan',
            changes={'num_molecules': 30}, assumption='Start with a smaller candidate set.')
        self.assertIn('Assumption for this draft', turn.response['message'])
        self.assertIn('a smaller candidate set', turn.response['message'])
        self.answer.assert_not_called()
        saved = deepcopy(self.task.task_plan)
        turn = await self.send('What else might help?', 'modify_plan',
            changes={'postprocessing_enabled': True}, assumption='Additional evaluation is needed.')
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertEqual(self.task.task_plan, saved)

    async def test_delegation_is_scoped_to_the_proposed_draft(self):
        self.draft()
        self.context_spec = {'compatibility': {'models': {
            'surfgen': {'status': 'full'}, 'ecloudgen': {'status': 'limited'}}}}
        turn = await self.send('Choose the method for me.', 'modify_plan',
            target='Choose the method', changes={'engine': 'ecloudgen'}, assumption='ECloudGen is faster for broad exploration. SurfGen provides original 3D poses.')
        self.assertEqual(self.task.task_plan['definition']['workflow']['generator'], 'ecloudgen')
        self.assertIn('SurfGen', turn.response['message'])
        self.assertNotIn('approve', turn.response['message'].lower())
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertIn('Assumption for this draft', turn.response['message'])
        self.answer.assert_not_called()

    async def test_switch_discards_stale_method_and_its_count(self):
        self.draft(count=41)
        intent = SemanticIntent(intent='modify_plan', changes={
            'research_paradigm': 'lead_optimization', 'engine': 'surfgen'},
            ambiguities=['The method is unclear.'])
        output = SessionDecision(message='Please choose a method.', generation_request={'engine': 'surfgen', 'num_molecules': 95},
            missing_requirements=['Scope?', 'Criterion?'],
            clarification_fields=[{'requirement': label, 'id': 'text'} for label in ('Scope?', 'Criterion?')])
        deps = SimpleNamespace(session_context=self.snapshot(), safety_assessment={})
        generation, requirements = research_parameters(deps.session_context, intent, output)
        self.assertEqual(generation, {})
        self.assertEqual(requirements['num_molecules'], 41)
        decision = semantic_stage_request(deps, intent, 'Switch approaches', output)
        self.assertEqual(decision.missing_requirements, ['engine', 'Scope?', 'Criterion?'])
        self.assertIsNone(decision.generation_request)
        self.assertEqual([f.id for f in decision.clarification_fields], ['engine', 'text', 'text'])


class PendingFields(unittest.TestCase):
    def test_structured_false_and_text_clear_are_distinct_from_omission(self):
        intent = SemanticIntent(intent='supply_info', changes={'prefilters': []},
            reset=['postprocessing_enabled'], unresolved_parameters=[
                {'id': 'postprocessing', 'question': 'Include evaluation?'},
                {'id': 'text', 'question': 'Which criterion?'}])
        combined = agent_turns.clarification_intent(intent, {'postprocessing': False})
        self.assertFalse(combined.reset)
        self.assertEqual(combined.changes.model_dump(exclude_unset=True),
                         {'prefilters': [], 'postprocessing_enabled': False})
        self.assertEqual([q.requirement for q in combined.unresolved_parameters], ['Which criterion?'])

    def test_consultation_inside_a_form_cannot_authorize_its_hypothetical_values(self):
        intent = SemanticIntent(intent='hypothetical', changes={'num_molecules': 95}, removed=['ranking'])
        combined = agent_turns.clarification_intent(intent, {'postprocessing': False})
        self.assertEqual(combined.changes.model_dump(exclude_unset=True), {'postprocessing_enabled': False})
        self.assertFalse(combined.removed)

    def test_explicit_answer_leaves_independent_questions_and_retains_the_issued_label(self):
        state = {'pending_requirements': ['How many?', 'Scope?', 'Criterion?', 'delete_edit_spec_id'],
                 'pending_clarification_fields': [{'requirement': 'How many?', 'id': 'target_num_molecules'}]}
        intent = SemanticIntent(intent='supply_info', answers_pending_question=True, target='Scope?',
                                changes={'research_paradigm': 'de_novo'})
        fields = agent_turns.pending_fields(state, {'missing_requirements': ['count', 'engine']}, intent, None)
        self.assertEqual([f['requirement'] for f in fields], ['How many?', 'Criterion?', 'engine'])

    def test_companion_cannot_use_mutating_tools(self):
        semantic = SemanticIntent(intent='modify_plan', explanation_requested=True)
        schema, tools = session_chat.decision_inputs(semantic, autonomous=False)
        self.assertEqual(set(schema.model_fields), {'message'})
        self.assertEqual({tool.__name__ for tool in tools}, session_chat.LOOKUP_TOOLS)


class MixedAnswers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.case = case = structured.ClarificationTests()
        case.addCleanup = self.addCleanup
        case.mock_language = 'en'
        case.setUp()
        self.original = deepcopy(case.draft())
        case.pending('count', 'Scope?', 'Criterion?', 'postprocessing')
        self.answers = {'count': 52, 'Scope?': 'All records.'}
        self.turn = None
        case.models._auxiliary_model = model_output({'intent': 'supply_info', 'answers_pending_question': True})
        case.models._model = model_output({'message': 'Which criterion should I use?'})

    async def run_answer(self):
        if self.turn is None:
            self.turn = self.case.submit(self.answers)
        self.turn.status = 'running'
        await agent_turns.run_turn(self.case.session.id, self.turn.id, self.case.user, self.turn.attempt, config={})

    async def test_choices_are_visible_to_the_router_and_saved_only_after_review(self):
        case = self.case
        seen = []

        async def check(agent, prompt, deps, *, stage):
            if stage == 'output_evidence':
                seen.append(deepcopy(case.task.workflow_preferences))
            return await case.safety_response(agent, prompt, deps, stage=stage)

        before = deepcopy(case.task.workflow_preferences)
        case.checks.side_effect = check
        await self.run_answer()
        self.assertEqual(self.turn.status, 'needs_input', self.turn.response)
        self.assertEqual(seen, [before])
        self.assertEqual(case.parser.await_args.args[3]['clarification_answers'],
                         {'num_molecules': 52, 'Scope?': 'All records.'})
        self.assertEqual(case.task.workflow_preferences['research_requirements']['num_molecules'], 52)
        self.assertEqual(case.session.pending_requirements, ['Criterion?', 'postprocessing'])
        self.assertEqual(case.task.task_plan, self.original)
        self.assertTrue(task_plans.edit_binding(case.task))

    async def test_failed_review_leaves_no_partial_write_and_replays_one_candidate(self):
        case = self.case
        self.answers.update({'Criterion?': 'Use the saved rule.', 'postprocessing': False})
        case.models._model = model_output({'message': '范围和判据均已明确。'})
        before = deepcopy(case.task.workflow_preferences)
        questions = list(case.session.pending_requirements)
        with patch.object(research_safety, 'check_reply', side_effect=TimeoutError()), \
                patch.object(agent_turns, 'log_failure'):
            await self.run_answer()
        self.assertEqual(self.turn.status, 'failed')
        self.assertTrue(self.turn.response['review_pending'])
        self.assertEqual(case.task.workflow_preferences, before)
        self.assertEqual(case.session.pending_requirements, questions)
        self.assertEqual(case.task.task_plan, self.original)
        case.execute.assert_not_called()

        # A recovery carries the candidate and its checkpoint, without the old top-level routing audit.
        self.turn.audit = {k: self.turn.audit[k] for k in ('checkpoint', 'pending_review', 'clarification')}
        self.turn.attempt += 1
        research_safety.claim_assessment(case.task, self.turn)
        await self.run_answer()
        self.assertEqual(self.turn.status, 'completed', self.turn.response)
        self.assertEqual(case.task.task_plan['version'], self.original['version'] + 1)
        self.assertEqual([p.status for p in case.proposals], ['stale', 'pending'])
        self.assertEqual(case.task.workflow_preferences['postprocessing']['choice'], 'skip')
        case.parser.assert_awaited_once()
        case.answer.assert_awaited_once()
        case.execute.assert_called_once()

    async def test_read_only_clearance_cannot_stage_any_part_of_a_form(self):
        case = self.case
        case.answer_only = True
        before = deepcopy(case.task.workflow_preferences)
        await self.run_answer()
        self.assertEqual(self.turn.status, 'completed', self.turn.response)
        self.assertEqual(case.task.workflow_preferences, before)
        self.assertEqual(case.session.pending_requirements, ['count', 'Scope?', 'Criterion?', 'postprocessing'])
        self.assertEqual(case.task.task_plan, self.original)
        case.execute.assert_not_called()
