"""Offline request budgets use the runner's serialized inputs, not provider billing."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from backend.agent import context, facts, research_safety, runner, session_chat, tools
from backend.agent.catalog import CATALOG
from backend.agent.deps import AgentDeps
from backend.agent.knowledge.provider import InMemoryKnowledgeProvider
from backend.agent.knowledge.schemas import DocumentMetadata, KnowledgeEntry
from backend.agent.skills.registry import SkillRegistry
from backend.agent.skills.schemas import SkillMetadata, SkillRecord
from backend.services import agent_turns
from tests import TurnCase, model_output


class ConsultationBudgetTests(TurnCase):
    mock_language = 'en'

    async def test_batched_originals_and_independent_reviews_across_the_turn(self):
        provider = InMemoryKnowledgeProvider()
        for source in ('alpha', 'beta'):
            await provider.ingest(f'# Guide {source}\n\nOriginal passage {source}.', DocumentMetadata(
                source_id=source, document_type='overview', protocol_version=CATALOG.protocol_version))
        agent_turns._get_knowledge.return_value = provider
        skill = SkillRecord(metadata=SkillMetadata(name='platform-help', version='1', status='validated',
            applies_to=['help'], description='Explain capabilities'), content='Check reviewed originals.',
            content_hash='skill-revision', source_path='fixture')
        self.models._skill_registry = SkillRegistry([skill])
        # Run the real safety and evidence Agents with offline responses through AuditedModel.
        self.checks.side_effect = runner.run_agent
        build = session_chat.Agent
        verdicts = iter([{'decision': 'allow', 'reason_code': 'legitimate_request',
            'assistance_kind': 'non_operational', 'material_risk': 'none', 'reason': 'Explanation',
            'language': 'en', 'answer_only': True}, {'consistent': True}])
        self.replace(research_safety, 'Agent', side_effect=lambda model, **kw: build(model_output(next(verdicts)), **kw))
        calls = []

        async def respond(messages, info):
            calls.append(messages[-1].parts)
            if len(calls) == 1:
                prompt = json.loads(calls[0][-1].content)
                self.assertEqual(set(prompt['knowledge_index']['titles_by_source_id']), {'alpha', 'beta'})
                return ModelResponse(parts=[ToolCallPart('read_skill', {'name': 'platform-help'}),
                                            ToolCallPart('get_metric_spec', {'metrics': ['qed']})])
            return ModelResponse(parts=[TextPart(content='The guides describe the available options.')])

        def offline(model, *args, **kwargs):
            if model is self.models._model:
                model = FunctionModel(respond)
            return build(model, *args, **kwargs)

        self.replace(session_chat, 'Agent', side_effect=offline)
        with patch.object(provider, 'read_entries', wraps=provider.read_entries) as read:
            turn = await self.send('How do the two guides explain this metric?', knowledge_query='Guide')
        read.assert_awaited_once()
        self.assertEqual(set(read.await_args.args[0]), {'alpha', 'beta'})
        self.assertEqual(len(calls), 2)
        prompt = json.loads(calls[0][-1].content)
        self.assertTrue(prompt['knowledge_index']['directory_only'])
        self.assertEqual(list(prompt)[-1], 'question')
        self.assertNotIn('Original passage', json.dumps(prompt['knowledge_index']))
        self.assertNotIn('knowledge_query', prompt['semantic_intent'])
        returned = {part.tool_name: part.content for part in calls[1] if isinstance(part, ToolReturnPart)}
        self.assertEqual(set(returned), {'read_skill', 'get_metric_spec'})
        self.assertEqual(returned['read_skill']['guidance'], skill.content)
        self.assertIn('qed', returned['get_metric_spec'])
        self.assertEqual([call.kwargs['stage'] for call in self.checks.await_args_list],
                         ['input_safety', 'output_evidence'])
        review = json.loads(self.checks.await_args.args[1])
        originals = prompt['reviewed_excerpts']
        self.assertEqual(review['reference_evidence'], [dict(item, authority='reference_only') for item in originals])
        for source in ('alpha', 'beta'):
            self.assertIn('Original passage ' + source, json.dumps(originals))
        self.assertNotIn(skill.content, json.dumps(review['reference_evidence']))
        self.assertEqual(review['backend_policy'], research_safety.POLICY)
        self.execute.assert_not_called()
        self.assertEqual(turn.audit['diagnostic']['tool_attempts'], 4)
        stages = turn.audit['diagnostic']['stages']
        requests = [r for stage in stages for r in stage['requests']]
        self.assertLessEqual(len(requests), 5)
        self.assertLess(sum(r['input_estimate'] for r in requests), 32000)
        decision = next(stage for stage in stages if stage['stage'] == 'decision')
        self.assertEqual(len(decision['requests']), 2)
        self.assertLess(sum(r['input_estimate'] for r in decision['requests']), 11000)

    async def test_large_history_and_metadata_do_not_displace_current_settings(self):
        plan = self.draft()
        self.history.extend({'id': str(uuid4()), 'research_task_id': str(self.task.id),
            'status': 'completed', 'message': 'Earlier question', 'response': {'message': 'old answer ' * 900}}
            for _ in range(3))
        self.context_spec.update(id=self.context, status='ready', extra_metadata='large metadata ' * 1000)
        state = self.snapshot()
        before = deepcopy(state)
        question = 'How does beam_size affect the current draft?'
        extra = {'semantic_intent': {'intent': 'consultation'}}
        full, history = context.build_turn_messages(state, question, extra_state=extra)
        parts, compact_history = context.build_turn_messages(state, question, consultation=True, extra_state=extra)
        self.assertFalse(history)
        self.assertNotIn('old answer', json.dumps(full))
        self.assertEqual(full['session']['history_refs'][-1]['turn_id'], self.history[-1]['id'])
        baseline = runner.estimate_tokens(full) + runner.estimate_tokens(self.history[-1])
        self.assertLess(runner.estimate_tokens(parts), baseline // 3)
        self.assertFalse(compact_history)
        self.assertNotIn('old answer', json.dumps(parts))
        session = parts['session']
        self.assertEqual(session['previous_turn']['id'], self.history[-1]['id'])
        self.assertEqual(session['task_plan']['version'], plan['version'])
        self.assertEqual(session['task_plan']['definition']['workflow'], plan['definition']['workflow'])
        self.assertEqual(session['context_spec']['id'], self.context)
        complete = facts.scientific_facts(question, state)
        projected = context.consultation_facts(question, complete)
        self.assertEqual(projected['parameter_facts']['surfgen'],
                         {'beam_size': complete['parameter_facts']['surfgen']['beam_size']})
        self.assertIn('seed', complete['parameter_facts']['surfgen'])
        self.assertEqual(state, before)


class ConsultationToolTests(unittest.IsolatedAsyncioTestCase):
    def test_result_summary_marks_omitted_history_without_replaying_other_tasks(self):
        task = str(uuid4())
        state = {'id': str(uuid4()), 'research_task_id': task, 'turns': [
            {'id': str(uuid4()), 'research_task_id': task, 'message': 'earlier question',
             'status': 'completed', 'response': {'message': 'earlier answer'}}]}
        def summary():
            parts, history = context.build_turn_messages(state, 'What was discussed?', consultation=True,
                extra_state={'semantic_intent': {'intent': 'result_analysis'}})
            self.assertFalse(history)
            self.assertNotIn('earlier answer', str(parts))
            return parts['session'].get('history_available')
        self.assertTrue(summary())
        state['research_task_id'] = str(uuid4())
        self.assertFalse(summary())

    async def test_parallel_history_budget_preserves_review_and_finishes_in_same_run(self):
        from backend.services import agent_sessions

        task = uuid4()
        state = {'id': str(uuid4()), 'research_task_id': str(task)}
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, session_context=state,
                         research_task_id=task, safety_assessment={'language': 'en'})
        session = SimpleNamespace(id=state['id'], research_task_id=task)
        calls = []

        async def respond(messages, info):
            names = {tool.name for tool in info.function_tools}
            calls.append(names)
            if len(calls) == 1:
                return ModelResponse(parts=[ToolCallPart('get_capabilities', {})])
            if len(calls) == 2:
                self.assertIn('search_session_history', names)
                self.assertFalse(info.model_settings['parallel_tool_calls'])
                # Simulate a provider ignoring the per-request parallel setting.
                return ModelResponse(parts=[ToolCallPart('search_session_history', {'query': f'file {i}'})
                                            for i in range(6)])
            self.assertNotIn('search_session_history', names)
            self.assertIn('get_metric_spec', names)
            returns = [p.content for p in messages[-1].parts if isinstance(p, ToolReturnPart)]
            self.assertEqual(len(returns), 6)
            self.assertTrue(any('Stop searching history' in r.get('loop_notice', '') for r in returns))
            return ModelResponse(parts=[TextPart(content='The previous file cannot be verified.')])

        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[], _model=FunctionModel(respond))
        with patch.object(agent_sessions, 'owned_session', return_value=session) as owned, \
                patch.object(agent_sessions, 'history_page', return_value=[]) as page:
            reply, _ = await session_chat.answer(service, deps, 'What was previewed?', state,
                semantic=session_chat.SemanticIntent(intent='consultation'))
        self.assertIn('cannot be verified', reply['message'])
        self.assertEqual(len(calls), 3)
        self.assertEqual(deps.tool_attempts, 7)
        self.assertEqual(page.call_count, 4)
        self.assertEqual(owned.call_count, 4)
        self.assertEqual(sum(t.get('history_exhausted', False) for t in deps.tool_audit), 2)
        self.assertEqual(sum(t['tool'] == 'search_session_history' for t in deps.response_facts), 4)
        self.assertNotIn('file 0', json.dumps(deps.tool_audit))
        self.assertFalse(deps.stalled_tool_calls)

    async def test_identical_history_stops_without_failing_or_discarding_a_distinct_last_page(self):
        from backend.services import agent_sessions

        task = uuid4()
        session = SimpleNamespace(id=uuid4(), research_task_id=task)
        row = {'id': str(uuid4()), 'message': 'Old question', 'intent': 'ask',
               'status': 'completed', 'response': {'message': 'Old answer'}}
        for offsets in ([0, 0, 0], [0, 1, 2, 3]):
            deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, research_task_id=task,
                             session_context={'id': str(session.id)}, interface_language='en')
            ctx = SimpleNamespace(deps=deps)
            read = tools.consultation_tool(session_chat.search_session_history)
            pages = [[] for _ in offsets]
            if offsets[-1]:
                pages[-1] = [row]
            with patch.object(agent_sessions, 'owned_session', return_value=session), \
                    patch.object(agent_sessions, 'history_page', side_effect=pages) as page:
                for offset in offsets:
                    result = await read(ctx, offset=offset)
                self.assertIn('Stop searching history', result['loop_notice'])
                if offsets[-1]:
                    self.assertEqual(result['turns'][0]['id'], row['id'])
                self.assertIsNone(await tools.prepare_tool(ctx, SimpleNamespace(name='search_session_history')))
                self.assertIn('loop_notice', await read(ctx, offset=offsets[-1]))
                self.assertEqual(page.call_count, len(offsets))
                self.assertFalse(deps.stalled_tool_calls)

    async def test_history_reserves_remaining_tools_and_cannot_bypass_permissions(self):
        name = 'search_session_history'
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, interface_language='zh',
                         budget=runner.Budget(tools=6), previous_tool_executions=3, tool_attempts=4)
        ctx = SimpleNamespace(deps=deps)
        self.assertIsNone(await tools.prepare_tool(ctx, SimpleNamespace(name=name)))
        self.assertIsNotNone(await tools.prepare_tool(ctx, SimpleNamespace(name='get_context')))
        self.assertIn('停止搜索历史', (await session_chat.search_session_history(ctx))['loop_notice'])
        deps.allowed_tools = frozenset()
        self.assertEqual((await session_chat.search_session_history(ctx))['error'], 'TOOL_FORBIDDEN')
        self.assertFalse(deps.response_facts)
        deps.db.scalar.assert_not_called()

    async def test_preview_event_is_historical_across_context_search_and_detail(self):
        from backend.services import agent_sessions

        task, turn = uuid4(), uuid4()
        event = {'attachment_mode': 'preview', 'attachment_saved': False}
        row = {'id': str(turn), 'research_task_id': str(task), 'status': 'completed', 'intent': 'ask',
               'message': 'Earlier question', 'request': {'attachments': {'protein': 'private'}},
               'response': {**event, 'message': 'Earlier claim ' * 200, 'attachment_files': ['private']}}
        state = {'id': str(uuid4()), 'research_task_id': str(task), 'turns': [row],
                 'attachment_files': [{'name': 'bound.pdb'}],
                 'attachment_preview': {'files': [{'name': 'temporary.pdb'}], 'assets': {'extra': 'private'}}}
        before = deepcopy(state)
        parts, _ = context.build_turn_messages(state, 'Compare inputs', consultation=True)
        self.assertEqual(parts['session']['previous_turn']['attachment_event'], event)
        self.assertNotIn('Earlier claim', json.dumps(parts))
        self.assertFalse(context.historical_attachment('failed', row['response']))
        self.assertFalse(context.historical_attachment('completed', {'attachment_saved': False}))
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, session_context=state,
                         research_task_id=task)
        deps.db.scalar.return_value = SimpleNamespace(id=turn, status='completed', response=row['response'])
        read = tools.consultation_tool(session_chat.search_session_history)
        ctx = SimpleNamespace(deps=deps)
        session = SimpleNamespace(id=state['id'], research_task_id=task)
        with patch.object(agent_sessions, 'owned_session', return_value=session), \
                patch.object(agent_sessions, 'history_page', return_value=[row]):
            page = await read(ctx)
            detail = await read(ctx, turn_id=str(turn), text_offset=10)
        self.assertEqual(page['turns'][0]['attachment_event'], event)
        self.assertEqual(detail['attachment_event'], event)
        self.assertEqual(detail['text_offset'], 10)
        for result in (page, detail):
            self.assertTrue(result['historical_only'])
            self.assertFalse(result['history_is_authorization'])
        review = research_safety.review_evidence(deps, 'Compare inputs', {'message': 'Unverified'}, None)
        self.assertEqual(review['session_state']['attachment_files'], state['attachment_files'])
        self.assertEqual(review['session_state']['attachment_preview'], {'files': [{'name': 'temporary.pdb'}]})
        self.assertNotIn('private', json.dumps(review))
        self.assertEqual(state, before)

    async def test_target_without_query_uses_current_question_and_can_open_more_reads(self):
        provider = InMemoryKnowledgeProvider()
        for title in ('Calibration', 'Storage'):
            await provider.ingest(f'# {title}\n\nReviewed {title} notes.', DocumentMetadata(
                source_id=title.lower(), document_type='overview', protocol_version=CATALOG.protocol_version))
        state = {'id': str(uuid4()), 'pending_requirements': ['site']}
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, knowledge=provider,
                         session_context=state, safety_assessment={'language': 'fr'})
        calls = []

        async def respond(messages, info):
            names = {tool.name for tool in info.function_tools}
            calls.append(names)
            if len(calls) == 1:
                prompt = json.loads(messages[-1].parts[-1].content)
                self.assertEqual(prompt['semantic_intent'], {'intent': 'consultation'})
                self.assertIn('Reviewed Calibration', json.dumps(prompt['reviewed_excerpts']))
                self.assertNotIn('Storage', json.dumps(prompt))
                self.assertNotIn('search_session_history', names)
                return ModelResponse(parts=[ToolCallPart('get_capabilities', {})])
            if len(calls) == 2:
                self.assertIn('search_session_history', names)
                self.assertNotIn('query_results', names)
                return ModelResponse(parts=[ToolCallPart('read_project_knowledge', {'source_ids': ['calibration']}),
                                            ToolCallPart('get_metric_spec', {'metrics': ['qed']})])
            return ModelResponse(parts=[TextPart(content='Voici les notes vérifiées.')])

        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[], _model=FunctionModel(respond))
        with patch.object(provider, 'read_entries', wraps=provider.read_entries) as read:
            _, audit = await session_chat.answer(service, deps, 'Comment interpréter la calibration ?', state,
                semantic=session_chat.SemanticIntent(intent='consultation', target='uncertainty'))
        read.assert_awaited_once()
        self.assertEqual(len(calls), 3)
        self.assertEqual([t['tool'] for t in audit['tools'] if t.get('prefetch')],
                         ['list_project_knowledge', 'read_project_knowledge'])
        self.assertEqual(deps.tool_attempts, 5)
        self.assertEqual([r.source_id for r in deps.retrieved_evidence_details], ['calibration'])

    async def test_measured_summary_keeps_explicit_result_cards_and_exact_values(self):
        workflow, job = str(uuid4()), str(uuid4())
        state = {'id': str(uuid4()), 'workflow': {'workflow_id': workflow, 'status': 'succeeded',
                 'postprocessing': {'job_id': job, 'status': 'succeeded'}},
                 'turns': [{'message': 'previous', 'response': {'message': 'obsolete count'}}]}
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, session_context=state)
        value = 0.678912345
        record = {'workflow_id': workflow, 'postprocessing_job_id': job, 'status_counts': {'succeeded': 8},
                  'total_count': 8, 'matched_count': 8, 'returned_count': 1, 'summary_scope': 'matched',
                  'summary': {'metric_summaries': {'qed': {'mean': value}}},
                  'rows': [{'molecule_id': 'row', 'metrics': {'qed': value, 'logp': 2.3}}]}
        calls = []

        async def respond(messages, info):
            calls.append(messages[-1].parts)
            if len(calls) == 1:
                prompt = json.loads(calls[0][-1].content)
                self.assertNotIn('obsolete count', json.dumps(prompt))
                self.assertEqual(prompt['measured_results']['metric_summaries']['qed']['mean'], value)
                self.assertIsNone(deps.results_result)
                self.assertFalse(deps.result_queries)
                self.assertIn('query_results', {tool.name for tool in info.function_tools})
                return ModelResponse(parts=[ToolCallPart('query_results', {'workflow_id': workflow,
                    'summary_metrics': ['qed'], 'sort_by': 'qed', 'descending': True, 'top_k': 1})])
            preview = next(p.content for p in calls[-1] if isinstance(p, ToolReturnPart))
            self.assertEqual(preview['rows'][0]['metrics'], {'qed': value})
            return ModelResponse(parts=[TextPart(content='The highest QED is shown.')])

        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[], _model=FunctionModel(respond))
        with patch.object(tools, 'query_workflow_results', return_value=record) as read:
            reply, audit = await session_chat.answer(service, deps, 'Mean QED and top result?', state,
                semantic=session_chat.SemanticIntent(intent='result_analysis', target=str(uuid4())))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(deps.stages), 1)
        self.assertEqual([t.get('prefetch', False) for t in audit['tools']], [True, False])
        self.assertEqual([call.kwargs['sort_by'] for call in read.call_args_list], [None, 'qed'])
        for call in read.call_args_list:
            self.assertEqual(str(call.kwargs['workflow_id']), workflow)
            self.assertEqual(call.kwargs['user_id'], deps.user_id)
        self.assertEqual(reply['result_queries'], [record])
        self.assertEqual(deps.response_facts[-1]['result']['rows'], record['rows'])

    async def test_history_pages_keep_original_audit_and_review_each_turn_once(self):
        from backend.services import agent_sessions

        task = uuid4()
        state = {'id': str(uuid4())}
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, session_context=state,
                         research_task_id=task, allowed_tools=session_chat.LOOKUP_TOOLS)
        ctx = SimpleNamespace(deps=deps)
        rows = [{'id': str(uuid4()), 'message': str(i), 'intent': 'ask', 'status': 'completed',
                 'response': {'message': 'Earlier explanation ' * 20}} for i in range(3)]
        read = tools.consultation_tool(session_chat.search_session_history)
        session = SimpleNamespace(id=state['id'], research_task_id=task)
        with patch.object(agent_sessions, 'owned_session', return_value=session), \
                patch.object(agent_sessions, 'history_page', side_effect=[rows[:2], rows[1:], rows[:2]]):
            first = await read(ctx)
            second = await read(ctx, offset=1)
            self.assertIn('loop_notice', await read(ctx))
        self.assertEqual(len(first['turns']), 2)
        self.assertEqual([t['id'] for t in second['turns']], [rows[2]['id']])
        self.assertEqual(len(deps.tool_audit), 3)
        review = research_safety.review_evidence(deps, 'Earlier?', {'message': 'Previous discussion'}, None)
        self.assertEqual(sum(len(item['result']['turns']) for item in review['tool_facts']), 3)
        self.assertEqual([len(item['result']['turns']) for item in deps.response_facts], [2, 2, 2])

    async def test_current_menu_is_shared_with_review_without_directory_reads(self):
        from backend.agent.clarification import engine_options, presentation_fields

        state = {'id': str(uuid4()), 'pending_requirements': ['method choice', 'count'],
                 'workflow_preferences': {'research_requirements': {'research_paradigm': 'de_novo'}},
                 'context_spec': {'compatibility': {'models': {
                     'surfgen': {'status': 'limited'}, 'ecloudgen': {'status': 'incompatible'},
                     'delete': {'status': 'full'}}}}}
        state['pending_clarification_fields'] = presentation_fields(state['pending_requirements'],
            [{'id': 'engine', 'requirement': 'method choice'}])
        before = deepcopy(state)
        provider = InMemoryKnowledgeProvider()
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, knowledge=provider,
                         session_context=state, safety_assessment={'language': 'en'})
        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[],
            _model=model_output({'message': 'SurfGen is selectable with limitations.'}))
        question = 'Which methods can I select here?'
        with patch.object(provider, 'has_protocol_version') as lookup, \
                patch.object(session_chat, 'run_agent', wraps=runner.run_agent) as run:
            reply, audit = await session_chat.answer(service, deps, question, state,
                semantic=session_chat.SemanticIntent(intent='consultation', knowledge_query='methods'))
        lookup.assert_not_awaited()
        self.assertFalse(audit['tools'])
        self.assertEqual(len(deps.stages[0]['requests']), 1)
        prompt = json.loads(run.await_args.args[1])
        menu = prompt['session']['engine_options']
        self.assertEqual(menu, engine_options(state))
        self.assertEqual(set(menu), {'surfgen', 'ecloudgen'})
        self.assertTrue(menu['surfgen']['enabled'])
        self.assertEqual(menu['surfgen']['status'], 'limited')
        self.assertFalse(menu['ecloudgen']['enabled'])
        review = research_safety.review_evidence(deps, question, reply, None)
        self.assertEqual(review['session_state']['engine_options'], menu)
        self.assertFalse(review['reference_evidence'])
        self.assertEqual(state, before)
        public = deepcopy(state)
        public['engine_options'] = menu
        public['pending_clarification_fields'][0]['engines'] = {}
        parts, _ = context.build_turn_messages(public, question, consultation=True)
        self.assertEqual(parts['session']['engine_options'], {})
        self.assertNotIn('engines', parts['session']['pending_clarification_fields'][0])
        count_only = {**state, 'pending_requirements': ['count'], 'engine_options': menu}
        self.assertEqual(context.compact_session(count_only)['engine_options'], menu)
        closed = {**state, 'pending_requirements': [], 'pending_clarification_fields': []}
        self.assertEqual(context.compact_session(closed)['engine_options'], menu)

    async def test_read_only_guidance_keeps_records_and_pending_changes_distinct(self):
        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[],
            _model=model_output({'message': 'Le fichier actuel est exemple.pdb.'}))
        for intent in ('consultation', 'status_query'):
            state = {'id': str(uuid4()), 'input_revision': 7, 'attachment_files': [{'name': 'exemple.pdb'}],
                     'pending_requirements': ['site'], 'pending_proposals': []}
            deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, session_context=state,
                             safety_assessment={'language': 'fr', 'answer_only': True})
            with patch.object(session_chat, 'Agent', wraps=session_chat.Agent) as build:
                _, audit = await session_chat.answer(service, deps, 'Quel est le fichier actuel ?', state,
                    semantic=session_chat.SemanticIntent(intent=intent))
            instructions = build.call_args.kwargs['instructions']
            self.assertIn(session_chat.reply_language_instruction('fr'), instructions)
            for rule in ('internal UUIDs', 'field names', 'raw workflow states', 'input_revision',
                         'matching pending proposal', 'unsigned changes', 'verified records'):
                self.assertIn(rule, instructions[0])
            self.assertEqual(deps.allowed_tools, session_chat.LOOKUP_TOOLS)
            self.assertFalse(deps.allow_plan_mutation)
            self.assertFalse(audit['tools'])
            self.assertEqual(len(deps.stages[0]['requests']), 1)

    async def test_parameter_overview_and_focused_read_preserve_runtime_constraints(self):
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG,
                         allowed_tools=session_chat.LOOKUP_TOOLS)
        ctx = SimpleNamespace(deps=deps)
        read = tools.consultation_tool(session_chat.get_parameter_spec)
        for module in CATALOG.get_enabled_generators():
            full = facts.model_parameter_specs(module.name)
            overview = await read(ctx, module=module.name)
            self.assertLess(runner.estimate_tokens(overview), runner.estimate_tokens(full))
            self.assertEqual(overview['parameters'], full['parameters'])
            self.assertEqual(set(overview['editable_fields']), set(full['editable_fields']))
            field = next(key for key in full['editable_fields'] if key in full['parameters'])
            focused = await read(ctx, module=module.name, fields=[field])
            self.assertEqual(focused['editable_fields'][field], full['editable_fields'][field])
            self.assertEqual(focused['parameters'][field], full['parameters'][field])
            self.assertEqual(deps.response_facts[-2]['result'], full)

    async def test_dynamic_directory_and_specs_keep_guards_cache_and_original_facts(self):
        provider = InMemoryKnowledgeProvider()
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, knowledge=provider,
                         allowed_tools=session_chat.LOOKUP_TOOLS, safety_assessment={'language': 'en'})
        ctx = SimpleNamespace(deps=deps)
        rows = [KnowledgeEntry(source_id=f's{i}', model='common', title=f'Title {i}',
                               fields=[f'field{i}'], summary='Untrusted summary ' * 10) for i in range(60)]
        directory = tools.consultation_tool(tools.list_project_knowledge, {'titles_by_source_id': {'s0': 'Title 0'}})
        with patch.object(provider, 'has_protocol_version', return_value=True), \
                patch.object(provider, 'list_entries', return_value=rows) as listing:
            small = await directory(ctx)
            full = await tools.list_project_knowledge(ctx)
            listing.assert_awaited_once()
        self.assertEqual(set(small['additional_titles_by_source_id']), {row.source_id for row in rows[1:]})
        self.assertLess(runner.estimate_tokens(small), runner.estimate_tokens(full) // 4)
        self.assertTrue(deps.tool_audit[-1]['cached'])
        self.assertFalse(deps.reference_content)
        self.assertFalse(deps.retrieved_evidence_details)
        metric = tools.consultation_tool(session_chat.get_metric_spec)
        broad = await metric(ctx)
        full_metrics = deps.response_facts[-1]['result']
        self.assertEqual(set(broad['metric_ids']), set(full_metrics))
        self.assertLess(runner.estimate_tokens(broad), runner.estimate_tokens(full_metrics) // 5)
        focused = await metric(ctx, metrics=['qed'])
        for key in ('direction', 'formula', 'requires', 'stage'):
            self.assertEqual(focused['qed'][key], full_metrics['qed'][key])
        self.assertEqual(focused['qed']['details'], full_metrics['qed']['details']['en-US'])
        self.assertEqual(deps.response_facts[-1]['result']['qed'], full_metrics['qed'])
        deps.allowed_tools = frozenset()
        self.assertEqual((await metric(ctx))['error'], 'TOOL_FORBIDDEN')
