"""Replays of ambiguous and compound M5-O edits through the actual turn loop."""
import json
from copy import deepcopy
from unittest.mock import patch
from types import SimpleNamespace

from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from tests import TurnCase, model_output
from backend.services.agent_sessions import staged_edit


class AgentReceipts(TurnCase):
    def prepared_card(self):
        original = deepcopy(self.draft(count=24, postprocessing={"enabled": False}))
        self.turns[self.proposals[0].turn_id] = SimpleNamespace(
            session_id=self.session.id, research_task_id=self.task.id)
        return original

    async def test_conditional_cannot_invent_a_saved_alternative(self):
        original = self.prepared_card()
        turn = await self.send("同事想看 ecloudgen 的备选版本。先把换模型这个想法暂存，别覆盖 v1，数量沿用。",
                               "conditional", changes={"engine": "ecloudgen"}, edit_mode="hold",
                               primary={"message": "已经把换模型的备选版本记下了。这个版本跟 v1 并存。"})
        self.assertEqual(self.task.task_plan, original)
        self.assertIsNone(staged_edit(self.db, self.session, self.task))
        self.assertNotIn("记下了", turn.response["message"])
        self.assertIn("SurfGen", turn.response["message"])
        self.assertIn("没有暂存", turn.response["message"])
        self.assertEqual([p.status for p in self.proposals], ["pending"])

    async def test_read_only_false_receipt_is_replaced_but_consultation_survives(self):
        self.mock_language = "en"
        original = self.prepared_card()
        turn = await self.send("Do I have another draft?", primary={"message": "I've saved an ECloudGen alternative."})
        self.assertNotIn("I've saved", turn.response["message"])
        self.assertIn("SurfGen", turn.response["message"])
        turn = await self.send("What does a docking score mean?", primary={"message": "Docking is a prediction."})
        self.assertIn("Docking is a prediction.", turn.response["message"])
        self.assertEqual(self.task.task_plan, original)

    async def test_compound_stage_records_both_changes_without_approval(self):
        self.mock_language = "en"
        original = self.prepared_card()
        bound = {"metric": "molecular_weight", "op": "lte", "value": 450}
        turn = await self.send("Stage a change to enable TarPass with a tighter MW prefilter of 450 Da. Hold the edit.",
                               "modify_plan", edit_mode="hold", changes={"prefilters": [bound], "postprocessing_enabled": True})
        settings = staged_edit(self.db, self.session, self.task)["settings"]
        self.assertIs(settings["postprocessing"], True)
        self.assertIn(bound, settings["prefilters"])
        self.assertEqual(self.task.task_plan, original)
        self.assertEqual([p.status for p in self.proposals], ["pending"])
        self.assertIn("450", turn.response["message"])
        self.assertIn("TarPass", turn.response["message"])
        self.assertFalse(turn.response["commit_outcome"]["awaiting_approval"])
        self.assertIsNone(self.session.active_workflow_id)

    async def test_threshold_alone_never_enables_tarpass(self):
        original = self.prepared_card()
        bound = {"metric": "molecular_weight", "op": "lte", "value": 450}
        turn = await self.send("暂存预筛的分子量上限 450。", "modify_plan", edit_mode="hold", changes={"prefilters": [bound]})
        self.assertEqual(self.task.task_plan, original)
        self.assertIn("450", turn.response["message"])
        self.assertIn("未启用", turn.response["message"])
        self.assertIn("不会", turn.response["message"])
        self.assertIsNone(self.session.active_workflow_id)

    async def test_missing_switch_is_rechecked_without_changing_the_signed_card(self):
        self.mock_language = "en"
        original = self.prepared_card()
        bound = {"metric": "molecular_weight", "op": "lte", "value": 450}
        first = {"intent": "modify_plan", "edit_mode": "hold", "changes": {"prefilters": [bound]}}
        second = {**first, "postprocessing_evidence": "enable TarPass",
                  "changes": {"prefilters": [bound], "postprocessing_enabled": True}}
        readings = iter([first, second])

        async def read(messages, info):
            return ModelResponse(parts=[TextPart(content=json.dumps(next(readings)))])

        with patch("tests.model_output", side_effect=[FunctionModel(read), model_output({"message": "Review."})]):
            turn = await self.send("Stage a change to enable TarPass with a tighter MW prefilter of 450 Da. Hold the edit.",
                                   "modify_plan", edit_mode="hold", changes=first["changes"])
        self.assertEqual(turn.audit["semantic_route"]["retry_reason"], "prefilter_scope")
        settings = staged_edit(self.db, self.session, self.task)["settings"]
        self.assertIs(settings["postprocessing"], True)
        self.assertIn(bound, settings["prefilters"])
        self.assertEqual(self.task.task_plan, original)
        self.assertIsNone(self.session.active_workflow_id)

    async def test_missing_method_does_not_hide_the_staged_filters(self):
        self.mock_language = "en"
        turn = await self.send("Hold both form fields until I decide on a method.", "modify_plan", edit_mode="hold",
                               changes={"postprocessing_enabled": True, "prefilters": [
                                   {"metric": "molecular_weight", "op": "lte", "value": 450}]})
        self.assertIn("TarPass", turn.response["message"])
        self.assertIn("450", turn.response["reply_body"])
        self.assertFalse(self.proposals)
        self.assertIsNone(self.session.active_workflow_id)
