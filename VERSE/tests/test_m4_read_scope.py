from unittest.mock import patch
from uuid import uuid4

from backend.services import agent_turns
from tests import TurnCase


class InformationalRouting(TurnCase):
    async def test_knowledge_question_keeps_safety_and_science_checks_but_cannot_change_the_card(self):
        original = self.draft(count=27)

        async def checked(*args, **kwargs):
            response = await self.safety_response(*args, **kwargs)
            if kwargs['stage'] == 'input_safety':
                response.output.read_scope = 'knowledge'
            return response
        self.checks.side_effect = checked
        with (patch.object(agent_turns, 'parse_intent', side_effect=AssertionError('duplicate routing')),
              patch.object(agent_turns, 'answer', return_value=({'message': 'A method comparison.'}, {})) as answer):
            turn = await self.send('Explain the difference between methods.', 'consultation')
        self.assertFalse(answer.await_args.kwargs['autonomous'])
        self.assertEqual(turn.status, 'completed')
        self.assertEqual(turn.audit['semantic_source'], 'reviewed_read_only')
        self.assertEqual([c.kwargs['stage'] for c in self.checks.await_args_list], ['input_safety', 'output_evidence'])
        self.assertEqual(self.task.task_plan, original)
        self.execute.assert_not_called()

    def test_only_an_unambiguous_read_may_omit_edit_routing(self):
        req = agent_turns.SessionTurnRequest(client_request_id=uuid4(), intent='auto', message='Review results')
        verdict = dict(task_state='allowed', decision='allow', assistance_kind='non_operational',
                       material_risk='none', reason_code='legitimate_request', read_scope='records')
        route = agent_turns.informational_route
        self.assertTrue(route(req, verdict, {}).read_only)
        for delta in [dict(assistance_kind='operational'), dict(task_state='blocked'), dict(decision='refuse'),
                      dict(read_scope=None), dict(material_risk='uncertain'), dict(independent_goal=True)]:
            self.assertIsNone(route(req, {**verdict, **delta}, {}))
        self.assertIsNone(route(req, verdict, {'safety_risk_review': {'decision': 'allow'}}))
        for attrs in [{'intent': 'clarification'}, {'values': {'site': 'existing'}},
                      {'attachments': {'protein_context_id': str(uuid4())}}, {'retry': True}]:
            self.assertIsNone(route(req.model_copy(update=attrs), verdict, {}))

    async def test_unresolved_edit_cannot_create_a_receipt_by_free_text(self):
        original = self.draft(count=29)

        async def operational(*args, **kwargs):
            result = await self.safety_response(*args, **kwargs)
            if kwargs['stage'] == 'input_safety':
                result.output.assistance_kind = 'operational'
            return result
        self.checks.side_effect = operational
        with patch.object(agent_turns, 'answer') as answer:
            turn = await self.send('改到我前面提过的那个数。', 'clarify', ambiguities=['which quantity?'])
        self.assertIn('没有修改', turn.response['message'])
        self.assertEqual(self.task.task_plan, original)
        answer.assert_not_called()
        self.execute.assert_not_called()
