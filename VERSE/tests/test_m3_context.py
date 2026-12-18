"""Offline context, evidence and history isolation regressions."""
import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from sqlalchemy.dialects import postgresql

from backend.agent import facts, research_safety, session_chat, tools
from backend.agent.catalog import CATALOG
from backend.agent.clarification import planning_state
from backend.agent.context import build_turn_messages, compact_session, consultation_references
from backend.agent.deps import AgentDeps
from backend.agent.knowledge.provider import InMemoryKnowledgeProvider
from backend.agent.knowledge.schemas import DocumentMetadata, KnowledgeEntry
from backend.agent.session_schemas import SemanticIntent
from backend.agent.skills.registry import SkillRegistry
from backend.agent.skills.schemas import SkillMetadata, SkillRecord
from backend.services import agent_sessions
from tests import OfflineModel, TurnCase


def representative_state():
    definition = {'stage': 'preparation', 'goal': 'Prepare the bound file',
                  'preparation': {'water_policy': 'remove_all'}}
    plan = {'version': 4, 'state': 'awaiting_approval', 'proposal_id': 'card', 'definition': definition}
    card = {'id': 'card', 'kind': 'task_plan', 'turn_id': 'origin'}
    turns = [{'id': str(i), 'status': 'completed', 'message': f'Explain observation {i}',
              'response': {'message': f'Observation {i} is from the selected data. '
                           'The preparation stage is awaiting approval. No computation has started. '
                           'The current input remains bound to the same file.'}} for i in range(12)]
    return {'id': 'session', 'phase': 'awaiting_preparation_approval', 'input_revision': 6,
            'task_plan': plan, 'task_plan_version': 4, 'pending_proposals': [card],
            'proposals': [{**card, 'status': 'pending', 'action_hash': 'signature',
                           'payload': {'task_plan_version': 4, 'task_plan': deepcopy(definition)}}],
            'pending_question': 'Which file?', 'pending_requirements': ['protein_file_id'],
            'workflow_preferences': {'user_preferences': ['Always report units']}, 'turns': turns}


class ContextTests(unittest.TestCase):
    def test_status_input_smaller_than_prior_text_alone(self):
        state = representative_state()
        before = deepcopy(state)
        extra = {'semantic_intent': {'intent': 'status_query'}, 'platform_capabilities': {'enabled': True}}
        parts, history = build_turn_messages(state, 'Current status?', extra_state=extra)
        size = len(json.dumps(parts).encode()) + sum(len(m.parts[0].content.encode()) for m in history)
        prior = sum(len((t['message'] + t['response']['message']).encode()) for t in state['turns'])
        self.assertLess(size, prior)
        self.assertEqual(len(history), 2)
        self.assertEqual(next(iter(parts)), 'platform_capabilities')
        self.assertEqual(parts['question'], 'Current status?')
        session = parts['session']
        for key in ('phase', 'input_revision', 'task_plan', 'pending_question', 'pending_requirements',
                    'workflow_preferences'):
            self.assertEqual(session[key], state[key])
        self.assertEqual(session['pending_proposals'][0]['action_hash'], 'signature')
        self.assertEqual(json.dumps(session).count('water_policy'), 1)
        self.assertEqual(state, before)

    def test_stale_versions_and_diagnostics_are_not_current(self):
        state = representative_state()
        state['proposals'].append({'id': 'old', 'kind': 'task_plan', 'status': 'stale'})
        state['turns'][-1]['response'].update(proposal_id='old', message='obsolete')
        state['turns'][-2]['response'].update(task_plan_version=2, message='obsolete')
        state['turns'][-3]['response'].update(diagnostic_notes='long log', message='technical details')
        snapshot = compact_session(state, intent='recovery')
        self.assertEqual(len(snapshot['turns']), 4)
        self.assertEqual(snapshot['turns'][-1]['response'], {'diagnostic_history_ref': '9'})
        self.assertNotIn('obsolete', json.dumps(snapshot))
        self.assertNotIn('long log', json.dumps(snapshot))
        state['task_plan']['state'] = 'canceled'
        snapshot = compact_session(state)
        self.assertIsNone(snapshot['task_plan'])
        self.assertFalse(snapshot['pending_proposals'])


class EvidenceTests(TurnCase):
    async def test_scoped_review_checks_the_answer(self):
        self.mock_language = 'en'
        self.draft()
        await self.send('Explain beam_size and QED',
                        primary={'message': 'beam_size maximum is 987654321. For QED lower is better.'})
        checks = [call for call in self.checks.await_args_list if call.kwargs['stage'] == 'output_evidence']
        self.assertEqual(len(checks), 1)
        payload = json.loads(checks[0].args[1])
        self.assertIn('backend_policy', payload)
        self.assertEqual(payload['evidence_priority'], list(facts.EVIDENCE_PRIORITY))
        specs = payload['parameter_facts']['surfgen']
        self.assertEqual(specs['beam_size'], facts.parameter_facts('surfgen')['beam_size'])
        self.assertNotIn('seed', specs)
        issues = {issue['field'] for issue in payload['programmatic_checks']}
        self.assertIn('surfgen.beam_size.maximum', issues)
        self.assertIn('qed.direction', issues)

    async def test_signed_and_staged_inputs_and_observed_results(self):
        plan = self.draft()
        state = self.snapshot()
        signed = deepcopy(plan['definition'])
        state['proposals'] = [{'id': plan['proposal_id'], 'kind': 'task_plan', 'status': 'pending',
            'action_hash': 'signed', 'payload': {'task_plan': signed, 'task_plan_version': plan['version']}}]
        state['pending_requirements'] = ['site']
        state['workflow_preferences'].update(generation_source='agent_turn',
            generation_source_version=plan['version'], generation={'engine': 'surfgen', 'num_molecules': 68},
            research_requirements={'num_molecules': 68})
        state['workflow'] = {'status': 'succeeded', 'generation': {'job_id': 'job', 'result_count': 21}}
        tool = {'tool': 'query_results', 'result': {'job_id': 'job', 'returned_count': 2}}
        ref = {'ref': 'source:revision', 'content': 'Reviewed passage', 'authority': 'reference_only'}
        deps = AgentDeps(user_id=self.user, db=self.db, catalog=CATALOG, session_context=state,
                         response_facts=[tool, deepcopy(tool)], reference_content=[ref])
        before = deepcopy(state)
        review = research_safety.review_evidence(deps, 'How many?', {'message': 'Check the run.'}, None)
        for snapshot in (compact_session(state), compact_session(planning_state(state)), review['session_state']):
            self.assertIn({'field': 'generation.num_molecules', 'before': 37, 'after': 68},
                          snapshot['staged_workflow_changes'])
            self.assertEqual(snapshot['pending_proposals'][0]['action_hash'], 'signed')
        self.assertEqual(review['active_config']['count'], 37)
        self.assertEqual(review['actual_run_result']['generation']['result_count'], 21)
        self.assertEqual(review['user_requirements']['num_molecules'], 68)
        self.assertEqual(review['tool_facts'], [tool])
        self.assertEqual(review['reference_evidence'], [ref])
        self.assertEqual(state, before)


class ConsultationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.provider = InMemoryKnowledgeProvider()
        for source, version, status in [('first', CATALOG.protocol_version, 'validated'),
                ('second', CATALOG.protocol_version, 'validated'), ('obsolete', 'previous', 'validated'),
                ('unreviewed', CATALOG.protocol_version, 'draft')]:
            await self.provider.ingest(f'# Title {source}\n\nPrivate body {source}.', DocumentMetadata(
                source_id=source, document_type='overview', protocol_version=version, status=status))
        skill = SkillRecord(metadata=SkillMetadata(name='platform-help', version='1', status='validated',
            applies_to=['help'], description='Platform help'), content='Use checked guidance.',
            content_hash='reviewed', source_path='fixture')
        self.service = SimpleNamespace(_skill_registry=SkillRegistry([skill]), _startup_warnings=[],
            _model=OfflineModel(call_tools=[], custom_output_text='A short answer.'))
        self.state = {'id': str(uuid4()), 'phase': 'ready_for_planning',
                      'attachment_files': [{'name': 'bound.pdb'}]}

    async def answer(self, semantic, *, blocked=False):
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, knowledge=self.provider,
            session_context=self.state, safety_assessment={'language': 'en',
                'task_state': 'blocked' if blocked else 'allowed'})
        with patch.object(session_chat, 'run_agent', wraps=session_chat.run_agent) as run:
            reply, audit = await session_chat.answer(self.service, deps, 'Tell me about this.', self.state,
                                                     semantic=semantic)
        run.assert_awaited_once()
        self.assertEqual(len(deps.stages[0]['requests']), 1)
        self.assertFalse(deps.allow_plan_mutation)
        self.assertEqual(reply['evidence_details'], [ref.model_dump(mode='json') for ref in deps.retrieved_evidence_details])
        return json.loads(run.await_args.args[1]), deps, audit

    async def test_navigation_is_not_evidence_and_originals_are_batched(self):
        with patch.object(self.provider, 'read_entries', wraps=self.provider.read_entries) as read:
            parts, deps, audit = await self.answer(SemanticIntent(intent='consultation', explanation_requested=True))
            read.assert_not_awaited()
            self.assertNotIn('knowledge_index', parts)
            self.assertFalse(audit['tools'])
            self.assertNotIn('Private body', json.dumps(parts))
            ctx = SimpleNamespace(deps=deps)
            directory = await tools.list_project_knowledge(ctx)
            self.assertTrue(directory['directory_only'])
            self.assertEqual(directory['protocol_version'], CATALOG.protocol_version)
            self.assertEqual({row['source_id'] for row in directory['entries']}, {'first', 'second'})
            skill = await tools.read_skill(ctx, name='platform-help')
            self.assertEqual(skill['guidance'], 'Use checked guidance.')
            self.assertEqual(deps.active_skills[0].content_hash, 'reviewed')
            self.assertEqual(deps.reference_content, [])
            result = await tools.read_project_knowledge(SimpleNamespace(deps=deps), ['first', 'second'])
            read.assert_awaited_once()
            self.assertTrue(result['evidence'])
            self.assertEqual({ref.source_id for ref in deps.retrieved_evidence_details}, {'first', 'second'})
            self.assertTrue(all(ref.protocol_version == CATALOG.protocol_version for ref in deps.retrieved_evidence_details))

    async def test_open_hint_prefetches_only_reviewed_original_and_keeps_full_read(self):
        with patch.object(self.provider, 'read_entries', wraps=self.provider.read_entries) as read:
            parts, deps, audit = await self.answer(SemanticIntent(intent='consultation',
                knowledge_query='first obsolete unreviewed'))
            self.assertEqual([row['tool'] for row in audit['tools']],
                             ['list_project_knowledge', 'read_project_knowledge'])
            self.assertTrue(all(row['completed'] and row['prefetch'] for row in audit['tools']))
            self.assertEqual(deps.tool_attempts, 2)
            self.assertEqual(list(parts['knowledge_index']['titles_by_source_id']), ['first'])
            self.assertIn('Private body first.', json.dumps(parts['reviewed_excerpts']))
            self.assertNotIn('Private body second.', json.dumps(parts))
            self.assertNotIn('supplied_skill', parts)
            self.assertEqual([ref.source_id for ref in deps.retrieved_evidence_details], ['first'])
            review = research_safety.review_evidence(deps, 'Tell me about this.', {'message': 'Answer'}, None)
            self.assertEqual(review['reference_evidence'], deps.reference_content)
            full = await tools.read_project_knowledge(SimpleNamespace(deps=deps), ['first'])
            self.assertTrue(full['evidence'])
            read.assert_awaited_once()

    async def test_excerpt_keeps_exact_range_and_does_not_replace_the_original(self):
        body = '# Calibration\n\n' + 'Context. ' * 170 + 'Calibration uncertainty is documented here.'
        await self.provider.ingest(body, DocumentMetadata(source_id='calibration', document_type='overview',
                                   protocol_version=CATALOG.protocol_version))
        parts, deps, _ = await self.answer(SemanticIntent(intent='consultation',
            knowledge_query='calibration uncertainty'))
        excerpt, = parts['reviewed_excerpts']
        self.assertIn('uncertainty', excerpt['content'])
        self.assertLessEqual(len(excerpt['content']), 1100)
        full = await tools.read_project_knowledge(SimpleNamespace(deps=deps), ['calibration'])
        source = next(item for item in full['evidence'] if item['ref'] == excerpt['ref'])
        self.assertEqual(source['content'][excerpt['start_char']:excerpt['end_char']], excerpt['content'])
        self.assertGreater(sum(len(item['content']) for item in full['evidence']), len(excerpt['content']))

    async def test_status_preview_and_blocked_turns_do_not_prefetch(self):
        self.state['attachment_preview'] = {'files': [{'name': 'temporary.pdb'}]}
        with patch.object(self.provider, 'list_entries', wraps=self.provider.list_entries) as directory:
            for intent, blocked in [('status_query', False), ('consultation', False), ('recommendation', True)]:
                parts, deps, audit = await self.answer(SemanticIntent(intent=intent, knowledge_query='first'), blocked=blocked)
                self.assertFalse(audit['tools'])
                self.assertFalse(audit['skills'])
                self.assertNotIn('knowledge_index', parts)
                self.assertNotIn('supplied_skill', parts)
                self.assertEqual(parts['session']['attachment_preview'], self.state['attachment_preview'])
                self.assertEqual(parts['session']['attachment_files'], self.state['attachment_files'])
                if blocked:
                    self.assertNotIn('search_session_history', deps.allowed_tools)
                if intent == 'status_query':
                    self.assertNotIn('parameter_facts', parts['scientific_facts'])
            directory.assert_not_awaited()

    async def test_directory_bound_and_restricted_reads(self):
        deps = AgentDeps(user_id=uuid4(), db=MagicMock(), catalog=CATALOG, knowledge=self.provider,
                         allowed_tools=frozenset({'list_project_knowledge'}))
        bundle = facts.scientific_facts('', {})
        entries = [KnowledgeEntry(source_id=f'source-{i}', model='common', title='説明説明 ' * 60,
                                  summary='not evidence') for i in range(100)]
        with patch.object(self.provider, 'list_entries', return_value=entries) as directory:
            self.assertFalse(await consultation_references(deps, bundle, query='説明説明'))
            deps.allowed_tools = frozenset({'list_project_knowledge', 'read_project_knowledge'})
            deps.previous_tool_executions = deps.budget.tools - 1
            self.assertFalse(await consultation_references(deps, bundle, query='説明説明'))
            directory.assert_not_awaited()
            deps.previous_tool_executions = 0
            with patch.object(self.provider, 'read_entries', wraps=self.provider.read_entries) as read:
                self.assertFalse(await consultation_references(deps, bundle, query='unrelated'))
                read.assert_not_awaited()
                # A stale directory cannot substitute its summary for missing originals.
                self.assertFalse(await consultation_references(deps, bundle, query='説明説明'))
                self.assertEqual(len(read.await_args.args[0]), 2)
                self.assertFalse(deps.reference_content)
            deps.read_cache.clear()
            entries[0].source_id, entries[1].source_id = 'first', 'second'
            index = (await consultation_references(deps, bundle, query='説明説明'))['knowledge_index']
            self.assertTrue(index['partial'])
            self.assertLessEqual(len(json.dumps(index, ensure_ascii=False).encode()), 3072)
            self.assertNotIn('not evidence', json.dumps(index))

    async def test_missing_protocol_does_not_supply_an_index_or_evidence(self):
        with patch.object(self.provider, 'has_protocol_version', return_value=False), \
                patch.object(self.provider, 'list_entries') as directory:
            parts, deps, _ = await self.answer(SemanticIntent(intent='recommendation', knowledge_query='first'))
            directory.assert_not_awaited()
        self.assertEqual(parts['knowledge_status'], 'PROTOCOL_VERSION_NOT_FOUND')
        self.assertNotIn('knowledge_index', parts)
        self.assertFalse(deps.reference_content)
        self.assertFalse(deps.retrieved_evidence_details)


class HistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_version_lookup_is_owned_scoped_and_read_only(self):
        user, session, task = uuid4(), uuid4(), uuid4()
        db = MagicMock()
        deps = AgentDeps(user_id=user, db=db, catalog=CATALOG, research_task_id=task,
                         session_context={'id': str(session)})
        ctx = SimpleNamespace(deps=deps)
        row = SimpleNamespace(id=session, research_task_id=task)
        db.scalar.return_value = SimpleNamespace(status='stale', action_hash='private',
            payload={'task_plan_version': 2, 'task_plan': {'goal': 'prior'}})
        with patch.object(agent_sessions, 'owned_session', return_value=row) as owned:
            result = await session_chat.search_session_history(ctx, plan_version=2)
            owned.assert_called_once_with(db, session, user)
            query = db.scalar.call_args.args[0].compile(dialect=postgresql.dialect())
            for field in ('agent_action_proposals.session_id', 'agent_turns.session_id',
                          'agent_turns.research_task_id', 'agent_research_tasks.owner_user_id'):
                self.assertIn(field + ' =', str(query))
            for value in (session, task, user, 'task_plan', 'task_plan_version', 2):
                self.assertIn(value, query.params.values())
            self.assertFalse(result['history_is_authorization'])
            self.assertTrue(result['historical_only'])
            self.assertEqual(result['task_plan'], {'goal': 'prior'})
            self.assertNotIn('private', json.dumps(result))
            db.scalar.return_value = None
            missing = await session_chat.search_session_history(ctx, plan_version=3)
            self.assertEqual(missing['error_code'], 'RESOURCE_NOT_FOUND')
            db.scalar.reset_mock()
            for other in (None, uuid4()):
                deps.research_task_id = other
                denied = await session_chat.search_session_history(ctx, plan_version=2)
                self.assertEqual(denied, missing)
            db.scalar.assert_not_called()
            db.commit.assert_not_called()
