"""Offline semantic routing for provisional edits and conditional instructions."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from pydantic_ai.messages import ModelResponse, RetryPromptPart, TextPart
from pydantic_ai.models.function import FunctionModel

from backend.agent import session_chat
from backend.agent.session_schemas import SemanticIntent
from backend.services.agent_sessions import snapshot
from tests import TurnCase


class StagingIntentTests(TurnCase):
    mock_language = 'en'
    choices = {'changes': {'num_molecules': 54}, 'unresolved_parameters': [
        {'id': 'text', 'question': 'Which ranking rule should be used?'}]}

    def scripted_router(self, *outputs):
        retries = []
        original = session_chat.Agent

        async def respond(messages, info):
            retries.append([part for part in messages[-1].parts if isinstance(part, RetryPromptPart)])
            return ModelResponse(parts=[TextPart(content=json.dumps(outputs[len(retries) - 1]))])

        def build(model, *args, **kwargs):
            if model is self.models._auxiliary_model:
                model = FunctionModel(respond)
            return original(model, *args, **kwargs)

        self.replace(session_chat, 'Agent', side_effect=build)
        return retries

    def test_sparse_operations_distinguish_explicit_values_and_clears(self):
        omitted = SemanticIntent(intent='modify_plan')
        for data, field in (
                ({'changes': {'postprocessing_enabled': False}}, 'postprocessing'),
                ({'generation': {'seed': 0}}, 'seed'),
                ({'changes': {'prefilters': []}}, 'prefilters'),
                ({'changes': {'top_k': None}}, 'top_k'),
                ({'removed': ['top_k']}, 'top_k'),
                ({'reset': ['top_k']}, 'top_k')):
            with self.subTest(data=data):
                explicit = SemanticIntent(intent='modify_plan', **data)
                self.assertEqual(session_chat._edit_conflicts(explicit, omitted), {field})
        ranking = SemanticIntent(intent='modify_plan', changes={'ranking': {'sort_by': 'qed'}})
        descending = SemanticIntent(intent='modify_plan', changes={'ranking': {'sort_by': 'qed', 'descending': False}})
        self.assertEqual(session_chat._edit_conflicts(ranking, descending), {'ranking'})
        reset = SemanticIntent(intent='modify_plan', reset=['prefilters'])
        removed = SemanticIntent(intent='modify_plan', removed=['prefilters'])
        self.assertEqual(session_chat._edit_conflicts(reset, removed), {'prefilters'})

    def test_router_exposes_only_method_scoped_reasoning(self):
        schema = SemanticIntent.model_json_schema()
        self.assertNotIn('assumption', schema['properties'])
        self.assertIn('delegated_method', schema['properties'])
        self.assertCountEqual(schema['$defs']['DelegatedMethod']['required'], ['engine', 'reason'])
        hint = '结合当前的实验设置解释评价指标。' * 20
        reading = SemanticIntent(intent='consultation', knowledge_query=hint)
        self.assertEqual(reading.knowledge_query, hint[:96])
        self.assertFalse(reading.has_changes)

    async def test_new_draft_keeps_explicit_settings_despite_search_hint_and_redundant_finish(self):
        message = '请用 SurfGen 生成 42 个分子，跳过对接，给我方案。'
        calls = self.scripted_router({'intent': 'create_plan', 'target': message, 'edit_mode': 'finish',
            'knowledge_query': message * 10, 'changes': {'engine': 'SurfGen', 'num_molecules': 42,
                                                        'postprocessing_enabled': False}})
        turn = await self.send(message)
        self.assertEqual(list(map(len, calls)), [0])
        route = turn.audit['semantic_route']
        self.assertEqual(route['first']['mode'], 'finish')
        self.assertIsNone(route['result']['mode'])
        self.assertEqual(route['result']['fields'], ['engine', 'num_molecules', 'postprocessing_enabled'])
        self.assertTrue(route['can_write'])
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        workflow = self.task.task_plan['definition']['workflow']
        self.assertEqual(workflow['generation']['num_molecules'], 42)
        self.assertFalse(workflow['postprocessing']['enabled'])
        self.assertIsNone(self.session.active_workflow_id)

    async def test_sparse_revision_needs_no_hold_but_cannot_finish_a_missing_revision(self):
        self.draft(postprocessing={'enabled': True})
        change = {'postprocessing_enabled': False}
        turn = await self.send('Desactiva el posprocesamiento y muestra el plan.', 'modify_plan',
                               edit_mode='finish', changes=change)
        self.assertEqual(turn.audit['semantic_route']['result']['fields'], ['postprocessing_enabled'])
        self.assertFalse(self.task.task_plan['definition']['workflow']['postprocessing']['enabled'])
        saved = deepcopy(self.task.task_plan)
        for extra in ({}, {'prior_edit_only': True, 'changes': {'postprocessing_enabled': True}},
                      {'finish_question': 'Publish?', 'changes': {'postprocessing_enabled': True}}):
            blocked = await self.send('Finish the previous edit.', 'modify_plan', edit_mode='finish', **extra)
            self.assertFalse(blocked.audit['semantic_route']['can_write'])
            self.assertEqual(self.task.task_plan, saved)

    async def test_delegated_method_needs_verified_support_and_cannot_authorize_other_edits(self):
        original = deepcopy(self.draft(postprocessing={'enabled': False}))
        self.context_spec = {'compatibility': {'models': {
            'surfgen': {'status': 'full'}, 'ecloudgen': {'status': 'limited'}}}}
        message = 'Choose the method for me.'
        choice = {'engine': 'ecloudgen', 'reason': 'ECloudGen is faster. SurfGen provides original poses.'}
        for extra in ({'target': 'absent'}, {'changes': {'postprocessing_enabled': True}},
                      {'changes': {'num_molecules': 72}}, {'changes': {'engine': 'surfgen'}},
                      {'delegated_method': {**choice, 'engine': 'delete'}}, {'ui': 'ask'}):
            with self.subTest(extra=extra):
                turn = await self.send(message, 'modify_plan', **{
                    'target': message, 'delegated_method': choice, **extra})
                self.assertFalse(turn.audit['semantic_route']['can_write'])
                self.assertEqual(self.task.task_plan, original)
        turn = await self.send(message, 'modify_plan', target=message, delegated_method=choice)
        self.assertIn('delegated_method', turn.audit['semantic_route']['first']['flags'])
        self.assertNotIn(choice['reason'], str(turn.audit['semantic_route']))
        self.assertEqual(self.task.task_plan['definition']['workflow']['generator'], 'ecloudgen')
        self.assertEqual(self.task.task_plan['state'], 'awaiting_approval')
        self.assertIn(choice['reason'], turn.response['message'])

    async def test_equivalent_method_and_independent_protections_survive_correction(self):
        original = deepcopy(self.draft(count=28))
        first = {'intent': 'modify_plan', 'edit_mode': 'hold', 'preserve': ['inputs'],
                 'changes': {'engine': 'SurfGen'}, 'generation': {'seed': 17},
                 'ambiguities': ['private note'], 'target': self.context}
        retries = self.scripted_router(first, {**first, 'target': 'other display label',
            'preserve': ['prefilters'], 'changes': {'engine': 'surfgen', 'research_paradigm': 'de_novo'}})
        turn = await self.send('Stage SurfGen with seed=17.')
        self.assertEqual(list(map(len, retries)), [0, 1])
        route = turn.audit['semantic_route']
        self.assertEqual(route['first']['fields'], ['engine', 'seed'])
        self.assertEqual(route['result']['mode'], 'hold')
        self.assertEqual(route['final']['intent'], 'modify_plan')
        self.assertTrue(route['can_write'])
        self.assertNotIn(self.context, str(route))
        self.assertNotIn('private note', str(route))
        self.assertNotIn('semantic_route', turn.response)
        self.assertCountEqual(turn.audit['semantic_intent']['preserve'], ['inputs', 'prefilters'])
        self.assertEqual(self.task.workflow_preferences['generation']['seed'], 17)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_retry_cannot_remove_a_protection_on_the_disputed_field(self):
        original = deepcopy(self.draft(count=28))
        first = {'intent': 'modify_plan', 'generation': {'seed': 17},
                 'changes': {'postprocessing_enabled': True}, 'preserve': ['postprocessing'],
                 'ambiguities': ['Check the evaluation choice.']}
        self.scripted_router(first, {**first, 'preserve': [], 'ambiguities': []})
        turn = await self.send('Use seed=17. Check the evaluation choice.')
        self.assertEqual(turn.audit['semantic_route']['conflicts'], ['postprocessing'])
        self.assertEqual(turn.response['missing_requirements'], ['postprocessing'])
        self.assertEqual(self.task.workflow_preferences['generation']['seed'], 17)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_schema_failure_cannot_authorize_a_corrected_write(self):
        original = deepcopy(self.draft())
        retries = self.scripted_router({'intent': 'modify_plan', 'changes': {'engine': 'unknown'}},
                                       {'intent': 'modify_plan', 'changes': {'engine': 'surfgen'}})
        turn = await self.send('Review the method.')
        self.assertEqual(list(map(len, retries)), [0, 1])
        route = turn.audit['semantic_route']
        self.assertEqual(route['first'], {'invalid': True})
        self.assertEqual(route['reason'], 'invalid_first')
        self.assertEqual(route['final']['intent'], 'clarify')
        self.assertFalse(route['can_write'])
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_model_clarification_is_distinct_from_a_rejected_assumption(self):
        original = deepcopy(self.draft())
        question = await self.send('Which setting?', 'clarify')
        route = question.audit['semantic_route']
        self.assertEqual(route['first']['intent'], 'clarify')
        self.assertNotIn('reason', route)
        rejected = await self.send('Consider another stage.', 'modify_plan',
            changes={'postprocessing_enabled': True}, assumption=self.context)
        route = rejected.audit['semantic_route']
        self.assertIn('assumption', route['first']['flags'])
        self.assertEqual(route['reason'], 'unsupported_assumption')
        self.assertEqual(route['final']['intent'], 'clarify')
        self.assertNotIn(self.context, str(route))
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    def test_equivalent_filter_order_and_limit_location(self):
        rules = [{'metric': 'qed', 'op': 'gte', 'value': 0.48}, {'metric': 'logp', 'op': 'lt', 'value': 4}]
        first = SemanticIntent(intent='modify_plan', changes={'prefilters': rules, 'ranking': {'top_k': 3}})
        second = SemanticIntent(intent='modify_plan', changes={'top_k': 3, 'prefilters': rules[::-1]})
        self.assertFalse(session_chat._edit_conflicts(second, first))

    def test_retry_cannot_expand_scope_or_drop_a_hold(self):
        first = SemanticIntent(intent='modify_plan', edit_mode='hold', count_operand=44,
                               count_evidence='Generate 44 molecules')
        for change in ({'edit_mode': None}, {'edit_mode': 'finish'}, {'prior_edit_only': True},
                       {'explicit_input_replacement': True}, {'answers_pending_question': True},
                       {'requires_planning': True}, {'condition_authorized': True},
                       {'condition': 'unknown'}, {'current_equals': {'postprocessing_enabled': False}}):
            with self.subTest(change=change):
                retry = first.model_copy(update=change)
                self.assertFalse(session_chat._same_scope(first, retry, missing_revision=False, pending=[]))
        for change in ({'count_evidence': ''}, {'count_object': 'other'}, {'count_operation': 'increase'}):
            with self.subTest(change=change):
                retry = first.model_copy(update=change)
                self.assertEqual(session_chat._edit_conflicts(retry, first), {'num_molecules'})

    def test_joint_limits_keep_only_the_independent_setting(self):
        for pair in ({'num_steps': 25, 'num_particles': 8}, {'num_clouds': 4, 'decodes_per_cloud': 10}):
            with self.subTest(pair=pair):
                key = next(iter(pair))
                first = SemanticIntent(intent='modify_plan', generation={**pair, 'seed': 0})
                retry = first.model_copy(update={'generation': {**first.generation, key: pair[key] + 1}})
                conflicts = session_chat._edit_conflicts(retry, first)
                kept = session_chat._partial_edit(retry, first, conflicts, 'en')
                self.assertEqual(kept.generation, {'seed': 0})
                self.assertEqual(len(kept.unresolved_parameters), 1)
                self.assertIn(key, kept.unresolved_parameters[0].question)

    async def test_empty_edit_does_not_authorize_a_planner_guess(self):
        original = deepcopy(self.draft())
        turn = await self.send('Change the one we discussed.', 'modify_plan')
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertFalse(self.answer.await_args.kwargs['autonomous'])
        self.assertEqual(self.task.task_plan, original)
        self.assertFalse(self.session.pending_requirements)
        self.execute.assert_not_called()

    async def test_only_model_correction_can_authorize_staging(self):
        original = deepcopy(self.draft())
        retries = self.scripted_router({'intent': 'conditional', **self.choices},
                                       {'intent': 'modify_plan', **self.choices})
        turn = await self.send('Stage 54 molecules now. Wait for my ranking rule before publishing.')
        self.parser.assert_awaited_once()
        self.assertEqual(list(map(len, retries)), [0, 1])
        self.assertEqual(turn.status, 'needs_input')
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 54)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(len(self.proposals), 1)

    async def test_correction_preserves_controls_across_translation_and_reordering(self):
        original = deepcopy(self.draft())
        first = {'intent': 'clarify', 'changes': {'num_molecules': 47},
                 'preserve': ['prefilters', 'ranking'], 'unresolved_parameters': [
                     {'id': 'postprocessing', 'question': '是否启用后处理？'},
                     {'id': 'engine', 'question': '选择哪个方法？'}]}
        retries = self.scripted_router(first, {**first, 'intent': 'modify_plan',
            'preserve': ['ranking', 'prefilters'], 'knowledge_query': 'method comparison',
            'unresolved_parameters': [{'id': 'engine', 'question': 'Which method?'},
                                      {'id': 'postprocessing', 'question': 'Include docking?'}]})
        turn = await self.send('Set the count to 47. I will choose the method and docking later.')
        self.assertEqual(list(map(len, retries)), [0, 1])
        self.assertCountEqual(turn.response['missing_requirements'], ['engine', 'postprocessing'])
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 47)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_reselection_without_a_replacement_value_requires_model_correction(self):
        original = deepcopy(self.draft())
        choices = {'reselect': ['engine'], 'unresolved_parameters': [
            {'id': 'engine', 'question': 'Which method should be used?'}]}
        retries = self.scripted_router({'intent': 'clarify', **choices}, {'intent': 'modify_plan', **choices})
        turn = await self.send('Let me choose the method again.')
        self.parser.assert_awaited_once()
        self.assertEqual(list(map(len, retries)), [0, 1])
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'modify_plan')
        self.assertEqual(turn.response['missing_requirements'], ['engine'])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(len(self.proposals), 1)
        self.execute.assert_not_called()

    async def test_correcting_a_mixed_question_keeps_values_and_hold(self):
        original = deepcopy(self.draft())
        choice = dict(self.choices, edit_mode='hold', generation={'seed': 33})
        retries = self.scripted_router(
            {'intent': 'consultation', **choice, 'ambiguities': ['Ranking is open.']},
            {'intent': 'modify_plan', **choice})
        await self.send('Stage 54 molecules, seed=33. I will choose the ranking later.')
        self.assertEqual(list(map(len, retries)), [0, 1])
        prefs = self.task.workflow_preferences
        self.assertEqual(prefs['generation']['seed'], 33)
        self.assertEqual(prefs['generation']['num_molecules'], 54)
        self.assertTrue(prefs['_hold_plan'])
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_retry_cannot_change_an_assignment_or_end_a_hold(self):
        original = deepcopy(self.draft())
        choice = dict(self.choices, edit_mode='hold', generation={'seed': 33})
        self.scripted_router({'intent': 'clarify', **choice},
                             {'intent': 'modify_plan', **choice, 'generation': {'seed': 54}})
        turn = await self.send('Stage 54 molecules, seed=33. I will choose the ranking later.')
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertEqual(self.task.task_plan, original)
        self.assertNotIn('_hold_plan', self.task.workflow_preferences)
        self.execute.assert_not_called()

    async def test_only_the_disputed_value_is_reopened_after_correction(self):
        original = deepcopy(self.draft(count=28, postprocessing={'enabled': True}))
        first = {'intent': 'modify_plan', 'count_operand': 52, 'count_evidence': 'Generate 52 molecules',
                 'changes': {'postprocessing_enabled': False}, 'ambiguities': ['Docking choice unclear.']}
        retries = self.scripted_router(first, {**first, 'ambiguities': [], 'changes': {'postprocessing_enabled': True}})
        turn = await self.send('Generate 52 molecules. I am undecided about docking.')
        self.assertEqual(list(map(len, retries)), [0, 1])
        self.assertEqual(turn.response['missing_requirements'], ['postprocessing'])
        self.assertEqual(turn.audit['semantic_intent']['changes'], {'num_molecules': 52})
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 52)
        self.assertEqual(self.task.task_plan, original)
        self.assertNotIn('proposal_id', turn.response)
        self.answer.assert_not_called()
        self.execute.assert_not_called()

    async def test_direction_conflict_cannot_reappear_from_a_saved_operand(self):
        original = deepcopy(self.draft(count=31))
        first = {'intent': 'modify_plan', 'count_operation': 'increase', 'count_operand': 7,
                 'generation': {'seed': 0}, 'ambiguities': ['Direction unclear.']}
        self.scripted_router(first, {**first, 'count_operation': 'decrease', 'ambiguities': []})
        turn = await self.send('seed=0. Adjust the count by 7.')
        saved = SemanticIntent.model_validate(turn.audit['semantic_intent'])
        self.assertIsNone(saved.count_operand)
        self.assertNotIn('num_molecules', saved.changes.model_fields_set)
        self.assertEqual(turn.response['missing_requirements'], ['num_molecules'])
        self.assertEqual(self.task.workflow_preferences['generation']['seed'], 0)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_retry_cannot_add_a_stage_or_prompt_for_an_invented_choice(self):
        original = deepcopy(self.draft(count=34, postprocessing={'enabled': False}))
        first = {'intent': 'modify_plan', 'edit_mode': 'hold', 'generation': {'seed': 26},
                 'ambiguities': ['Additional settings?']}
        self.scripted_router(first, {**first, 'ambiguities': [], 'changes': {'postprocessing_enabled': True}})
        turn = await self.send('Record seed=26.')
        self.assertEqual(self.task.workflow_preferences['generation']['seed'], 26)
        self.assertFalse(self.session.pending_requirements)
        self.assertEqual(turn.audit['semantic_intent']['changes'], {})
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_pose_ranking_is_withheld_with_disputed_docking(self):
        original = deepcopy(self.draft(count=30))
        turn = await self.send('Generate 41 molecules. Let me confirm docking and pose ranking.', 'modify_plan',
            changes={'postprocessing_enabled': False, 'ranking': {'sort_by': 'docked.affinity'},
                     'top_k': 5, 'num_molecules': 41}, reselect=['postprocessing'])
        self.assertEqual(turn.audit['semantic_intent']['changes'], {'num_molecules': 41})
        self.assertEqual(turn.response['missing_requirements'], ['postprocessing'])
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_method_conflict_withholds_its_settings_but_keeps_the_count(self):
        original = deepcopy(self.draft(count=24))
        turn = await self.send('Generate 46 molecules. Let me confirm the method.', 'modify_plan',
            changes={'engine': 'surfgen', 'research_paradigm': 'lead_optimization', 'num_molecules': 46},
            generation={'beam_size': 440})
        self.assertEqual(turn.response['missing_requirements'], ['engine'])
        semantic = SemanticIntent.model_validate(turn.audit['semantic_intent'])
        self.assertEqual(semantic.changes.model_dump(exclude_unset=True), {'num_molecules': 46})
        self.assertFalse(semantic.generation)
        self.assertEqual(self.task.workflow_preferences['research_requirements']['num_molecules'], 46)
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_condition_covers_the_whole_group_even_when_one_edit_is_clear(self):
        original = deepcopy(self.draft(count=33))
        prefs = deepcopy(self.task.workflow_preferences)
        await self.send('If this method is available, generate 53 molecules and change docking.', 'modify_plan',
            changes={'num_molecules': 53, 'postprocessing_enabled': False}, reselect=['postprocessing'],
            condition='engine_available', condition_authorized=True, condition_evidence='If this method is available')
        self.assertEqual(self.task.workflow_preferences, prefs)
        self.assertEqual(self.task.task_plan, original)
        self.assertFalse(self.session.pending_requirements)
        self.execute.assert_not_called()

    async def test_retry_cannot_turn_an_inferred_stage_into_an_instruction(self):
        original = deepcopy(self.draft(postprocessing={'enabled': False}))
        first = {'intent': 'modify_plan', 'changes': {'postprocessing_enabled': True},
                 'assumption': 'Pose scores might help.', 'ambiguities': ['Requested?']}
        self.scripted_router(first, {'intent': 'modify_plan', 'changes': first['changes']})
        turn = await self.send('Might pose scores help?')
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_advice_has_no_correction_path_to_binding_or_publication(self):
        original = deepcopy(self.draft())
        first = {'intent': 'consultation', 'edit_mode': 'hold', 'changes': {'postprocessing_enabled': True},
                 'reselect': ['engine']}
        calls = self.scripted_router(first, {**first, 'intent': 'modify_plan'})
        await self.send('¿Qué sucedería si activara la evaluación?')
        self.assertEqual(list(map(len, calls)), [0])
        self.assertFalse(self.session.pending_requirements)
        self.assertNotIn('_hold_plan', self.task.workflow_preferences)
        self.assertEqual(self.task.task_plan, original)
        self.bind.assert_not_called()
        self.execute.assert_not_called()

    async def test_explicit_binding_is_separate_from_an_unresolved_choice(self):
        from uuid import uuid4
        upload = {'protein_dataset_id': uuid4()}
        choice = {'explicit_input_replacement': True, 'unresolved_parameters': [
            {'id': 'engine', 'question': 'Which method should be used?'}]}
        self.scripted_router({'intent': 'supply_info', **choice, 'assumption': 'Method is undecided.'},
                             {'intent': 'supply_info', **choice})
        await self.send('Save the attached protein now. Let me choose the method later.', attachments=upload)
        self.bind.assert_called_once()
        self.assertEqual(self.bind.call_args.args[-1].values, upload)
        self.assertIn('engine', self.session.pending_requirements)
        self.execute.assert_not_called()

    async def test_repeated_contradiction_stays_read_only(self):
        original = deepcopy(self.draft())
        retries = self.scripted_router({'intent': 'clarify', **self.choices},
                                       {'intent': 'conditional', **self.choices})
        turn = await self.send('Only make those changes if the review passes.')
        self.parser.assert_awaited_once()
        self.assertEqual(list(map(len, retries)), [0, 1])
        intent = self.answer.await_args.kwargs['semantic']
        self.assertTrue(intent.read_only)
        self.assertFalse(intent.has_changes)
        self.assertFalse(intent.unresolved_parameters)
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual(self.session.pending_requirements, [])
        self.assertNotIn('proposal_id', turn.response)
        self.execute.assert_not_called()

    async def test_open_question_is_not_a_staged_edit(self):
        original = deepcopy(self.draft())
        self.session.pending_requirements = ['Which ranking rule?']
        turn = await self.send('Revise just the staged difference.', 'modify_plan',
                               target='pending_edit', changes={'num_molecules': 68})
        self.assertEqual(turn.audit['semantic_intent']['intent'], 'clarify')
        self.assertFalse(self.answer.await_args.kwargs['autonomous'])
        self.assertEqual(self.session.pending_requirements, ['Which ranking rule?'])
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    async def test_verified_pending_binding_and_signed_count_reach_router_separately(self):
        self.draft(count=31)
        await self.send('Stage a new count and ask for the ranking rule.', 'modify_plan', **self.choices)
        self.replace('backend.agent.user_settings', 'list_work_preferences', return_value=[])
        self.replace('backend.services.agent_sessions', 'get_owned_dataset',
                     return_value=SimpleNamespace(id=self.context, meta={}, name='test', status='ready'))
        self.replace('backend.services.agent_sessions', '_session_presentation',
                     return_value={'drafts': [], 'active_round_id': None})
        self.replace('backend.workflows.commands', 'design', return_value=SimpleNamespace(
            id=self.session.id, revision=1, assets=self.session.assets, values={}, provenance='verified'))
        with patch.object(self.db, 'scalars', return_value=[]):
            state = snapshot(self.db, self.session, model_view=True)
        self.assertTrue(state['has_pending_edit'])
        self.assertNotIn('_pending_edit', state['workflow_preferences'])
        self.replace('backend.services.agent_sessions', 'snapshot', return_value=state)
        runs = self.replace(session_chat, 'run_agent', wraps=session_chat.run_agent)
        await self.send('Explain the difference between the two quantities.')
        call = next(c for c in runs.await_args_list if c.kwargs['stage'] == 'semantic_intent')
        summary = json.loads(call.args[1])
        self.assertTrue(summary['pending_edit'])
        self.assertEqual(summary['settings']['num_molecules'], 54)
        self.assertEqual(summary['draft']['num_molecules'], 31)
        self.assertEqual(summary['pending'], [['text', self.session.pending_requirements[0]]])
