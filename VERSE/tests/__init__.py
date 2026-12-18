"""Offline fixtures for the session service. No provider, Redis, database or job submission."""
import json
import unittest
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from pydantic_ai.models.test import TestModel as OfflineModel

from backend.agent import research_safety
from backend.agent.session_schemas import SemanticIntent, SessionTurnRequest
from backend.agent.task_plan import PlannedWorkflow, TaskPlan
from backend.models import ActionProposal, AgentTurn, ResearchTask
from backend.services import agent_sessions, agent_turns, task_plans
from backend.utils import utcnow


@asynccontextmanager
async def offline_client(**kwargs):
    yield None


def model_output(data):
    return OfflineModel(call_tools=[], custom_output_text=json.dumps(data, ensure_ascii=False))


class TurnCase(unittest.IsolatedAsyncioTestCase):
    """Drive the production turn loop and plan persistence against in-memory rows."""

    mock_language = 'zh'

    def setUp(self):
        self.user, self.context = uuid4(), str(uuid4())
        self.task = ResearchTask(id=uuid4(), owner_user_id=self.user, state='allowed', revision=1,
            goal='研究', workflow_preferences={'reply_language': 'zh'},
            assessment={'decision': 'allow', 'state': 'allowed', 'language': 'zh', 'answer_only': False})
        self.session = SimpleNamespace(id=uuid4(), owner_user_id=self.user, research_task_id=self.task.id,
            input_revision=1, assets={'protein_context_id': self.context}, confirmed_fields={}, pending_requirements=[],
            active_workflow_id=None, preparation_job_id=None, last_error=None, phase='ready_for_planning', goal='研究')
        self.history, self.proposals, self.turns = [], [], {}
        self.context_spec = {}
        self.db = MagicMock()
        self.db.__enter__.return_value = self.db
        self.db.get.side_effect = self.get_row
        self.db.scalar.side_effect = lambda stmt: self.task if stmt.column_descriptions[0]['expr'] is ResearchTask else None
        self.db.scalars.side_effect = lambda stmt: (
            [p for p in self.proposals if p.status == 'pending']
            if stmt.column_descriptions[0]['expr'] is ActionProposal else [])
        self.db.add.side_effect = self.add_row
        self.replace(agent_turns, 'SessionLocal', return_value=self.db)
        self.replace(agent_turns, 'public_client', offline_client)
        self.replace(agent_turns, 'personal_proxy', return_value=None)
        self.replace(agent_turns, 'publish_turn', return_value=False)
        self.replace(agent_turns, '_get_knowledge', return_value=None)
        self.models = SimpleNamespace(_model=None, _auxiliary_model=None, _skill_registry=None, _startup_warnings=[])
        self.replace(agent_turns, '_get_service', return_value=self.models)
        self.replace(agent_sessions, 'owned_session', return_value=self.session)
        self.replace(agent_sessions, 'snapshot', side_effect=self.snapshot)
        self.replace(agent_sessions, 'fingerprint', side_effect=lambda *args: {'revision': self.session.input_revision, 'resources': []})
        self.replace(agent_sessions, 'continuation_stopped', return_value=False)
        self.reconcile = self.replace(agent_sessions, 'reconcile_session')
        self.replace(task_plans, 'object_session', return_value=self.db)
        self.replace('backend.services.jobs', 'validate_protein_context_for_generation', return_value={})
        self.replace('backend.services.jobs', 'validate_generation_context_support')
        self.checks = self.replace(research_safety, 'run_agent', side_effect=self.safety_response)
        self.answer = self.replace(agent_turns, 'answer', wraps=agent_turns.answer)
        self.parser = self.replace(agent_turns, 'parse_intent', wraps=agent_turns.parse_intent)
        self.execute = self.replace(agent_sessions, 'execute_action', wraps=agent_sessions.execute_action)
        self.bind = self.replace(agent_sessions, 'change_inputs', return_value={'message': '已保存输入。'})
        self.preview = self.replace(agent_sessions, 'preview_inputs', wraps=agent_sessions.preview_inputs)
        self.replace('backend.services.jobs', 'get_owned_dataset',
                     side_effect=lambda db, identity, user: SimpleNamespace(id=identity, kind='protein', status='ready'))
        self.replace('backend.workflows.bindings', 'snapshot_inputs', return_value={})
        self.answer_only = False

    def replace(self, target, name, *args, **kwargs):
        mock = (patch(target + '.' + name, *args, **kwargs) if isinstance(target, str)
                else patch.object(target, name, *args, **kwargs))
        self.addCleanup(mock.stop)
        return mock.start()

    def add_row(self, row):
        if isinstance(row, ActionProposal):
            row.id = uuid4()
            row.created_at = utcnow()
            self.proposals.append(row)

    def get_row(self, entity, identity, **kwargs):
        if entity is ResearchTask and identity == self.task.id:
            return self.task
        if entity is AgentTurn:
            return self.turns.get(identity)
        if entity is ActionProposal:
            return next((p for p in self.proposals if p.id == identity), None)

    def snapshot(self, *args, **kwargs):
        return deepcopy({'id': str(self.session.id), 'research_task_id': str(self.task.id),
            'assets': self.session.assets, 'phase': self.session.phase, 'input_revision': self.session.input_revision,
            'pending_requirements': self.session.pending_requirements, 'confirmed_fields': self.session.confirmed_fields,
            'scientific_state': {'revision': self.session.input_revision, 'values': {}, 'assets': self.session.assets},
            'turns': self.history, 'workflow_preferences': self.task.workflow_preferences,
            'context_spec': self.context_spec, 'task_plan': self.task.task_plan, 'pending_proposals': []})

    async def safety_response(self, agent, prompt, deps, *, stage):
        if stage == 'input_safety':
            verdict = research_safety.SafetyVerdict(decision='allow', reason_code='legitimate_request',
                assistance_kind='non_operational', material_risk='none', reason='safe',
                language=self.mock_language, answer_only=self.answer_only)
        else:
            self.assertEqual(stage, 'output_evidence')
            verdict = research_safety.EvidenceVerdict(consistent=True)
        return SimpleNamespace(output=verdict)

    def draft(self, engine='surfgen', count=37, **settings):
        field = 'target_num_molecules' if engine == 'ecloudgen' else 'num_molecules'
        workflow = PlannedWorkflow(generator=engine, template=f'{engine}_tarpass_v1', protein_context_id=self.context,
            generation={'engine': engine, field: count}, **settings)
        plan = TaskPlan(stage='generation', workflow=workflow, goal='方案', completion='完成')
        turn = SimpleNamespace(id=uuid4(), client_request_id=uuid4(), audit={}, request={'interface_language': 'zh'})
        task_plans.save(self.db, self.session, turn, plan.model_dump(mode='json'))
        return self.task.task_plan

    async def send(self, message, intent='consultation', *, changes=None, ui='auto', attachments=None,
                   values=None, primary=None, **routing):
        semantic = SemanticIntent(intent=intent, changes=changes or {}, **routing)
        self.models._auxiliary_model = model_output(semantic.model_dump(mode='json', exclude_unset=True))
        default_reply = 'This is a read-only explanation.' if self.mock_language == 'en' else '这是只读说明。'
        self.models._model = model_output(primary or {'message': default_reply})
        request = SessionTurnRequest(client_request_id=uuid4(), intent=ui, message=message,
            attachments=attachments or {}, values=values or {}, base_revision=self.session.input_revision,
            interface_language='zh')
        turn = AgentTurn(id=uuid4(), request=request.model_dump(mode='json'), research_task_id=self.task.id,
            session_id=self.session.id, client_request_id=request.client_request_id, audit={}, response={},
            status='running', attempt=1, lease_until=utcnow() + timedelta(minutes=5),
            created_at=utcnow(), updated_at=utcnow())
        self.turns[turn.id] = turn
        with patch.object(agent_sessions, 'claim_turn', return_value=(turn, True)):
            agent_sessions.submit_request(self.db, self.session, request)
        await agent_turns.run_turn(self.session.id, turn.id, self.user, 1, config={})
        self.history.append(agent_sessions.turn_out(turn))
        self.assertNotEqual(turn.status, 'failed', turn.response)
        return turn
