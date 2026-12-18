"""Offline selection edits, proposal approval and request replay."""
import asyncio
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from backend.agent import session_chat
from backend.agent.catalog import CATALOG
from backend.agent.deps import AgentDeps
from backend.agent.session_schemas import SelectionSpec, SessionDecision, SessionTurnRequest
from backend.models import ActionProposal, AgentTurn, CandidateSet, DesignDraft, ResearchTask
from backend.services import agent_sessions as sessions, agent_turns, results
from backend.services.workflows import WorkflowError
from backend.workflows import results as workflow_results
from backend.workflows.contracts import digest
from tests import model_output


class SelectionReplayTests(unittest.TestCase):
    def test_sparse_request_survives_queue_and_legacy_replay(self):
        db = MagicMock()
        session = SimpleNamespace(id=uuid4(), input_revision=1)
        request = SessionTurnRequest(client_request_id=uuid4(), base_revision=1, intent="selection",
                                     selection={"top_k": 3}, interface_language="en")
        turn, claimed = sessions.claim_turn(db, session, request, queued=True)
        self.assertTrue(claimed)
        self.assertEqual(turn.request["selection"], {"top_k": 3})
        content = {k: v for k, v in turn.request.items() if k != "interface_language"}
        self.assertEqual(turn.request_hash, digest(content))
        turn.status, turn.audit = "completed", {}
        db.scalars.return_value.all.return_value = [turn]
        replay = SessionTurnRequest.model_validate({**turn.request, "interface_language": "zh"})
        self.assertEqual(replay.selection.model_fields_set, {"top_k"})
        expanded = request.selection.model_dump(mode="json")
        for stored_hash in (digest(content), digest({**content, "selection": expanded})):
            turn.request_hash = stored_hash
            self.assertEqual(sessions.claim_turn(db, session, replay), (turn, False))
            for edit in ({"filters": []}, {"summary_metrics": []}, {"name": None}, {"descending": False}, expanded):
                with self.subTest(edit=edit, request_hash=turn.request_hash):
                    changed = replay.model_copy(update={"selection": SelectionSpec(**{"top_k": 3, **edit})})
                    with self.assertRaises(WorkflowError) as error:
                        sessions.claim_turn(db, session, changed)
                    self.assertEqual(error.exception.code, "REQUEST_CONFLICT")
            with self.assertRaises(WorkflowError):
                sessions.claim_turn(db, session, replay.model_copy(update={"message": "changed"}))
        turn.status = "failed"
        retry, claimed = sessions.claim_turn(db, session, replay.model_copy(update={"retry": True}), queued=True)
        self.assertTrue(claimed)
        self.assertIs(retry, turn)
        self.assertEqual((retry.attempt, retry.request["selection"]), (2, {"top_k": 3}))


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.task = ResearchTask(id=uuid4(), owner_user_id=uuid4(), revision=1, state="allowed",
                                 assessment={"state": "allowed", "decision": "allow"}, workflow_preferences={})
        self.run = SimpleNamespace(id=uuid4(), research_task_id=self.task.id)
        self.session = SimpleNamespace(id=uuid4(), owner_user_id=self.task.owner_user_id, research_task_id=self.task.id,
                                       input_revision=1, active_workflow_id=self.run.id, phase="results_ready")
        self.draft = DesignDraft(id=self.session.id, owner_user_id=self.task.owner_user_id,
                                 revision=1, assets={}, values={})
        self.step = SimpleNamespace(job_id=uuid4(), step_key="postprocessing", status="succeeded")
        self.rows = [{"molecule_id": "A", "status": "succeeded", "metrics": {"qed": 0.8, "logp": 2}},
                     {"molecule_id": "B", "status": "partial", "metrics": {"qed": 0.4, "logp": 1}}]
        self.hashes = {"results_json": "result-v1", "docked_sdf": "poses-v1"}
        self.turns, self.proposals, self.saved = {}, [], []
        self.db = MagicMock()
        self.db.get.side_effect = self.get_row
        self.db.add.side_effect = self.add_row
        self.db.scalar.side_effect = self.scalar
        self.db.scalars.side_effect = lambda stmt: [p for p in reversed(self.proposals) if p.status == "pending"]
        self.replace(sessions, "owned_workflow", return_value=self.run)
        self.replace(sessions, "workflow_steps", return_value=[self.step])
        for module in (sessions, results):
            self.replace(module, "load_tarpass_results", side_effect=self.load)
        for module in (sessions, workflow_results):
            self.replace(module, "resolve_job_artifact", side_effect=lambda job, key: key)
            self.replace(module, "file_sha256", side_effect=self.hashes.__getitem__)

    def replace(self, module, name, **kwargs):
        replacement = patch.object(module, name, **kwargs)
        self.addCleanup(replacement.stop)
        replacement.start()

    def load(self, db, *, user_id, job_id):
        self.assertEqual((user_id, job_id), (self.session.owner_user_id, self.step.job_id))
        return SimpleNamespace(id=job_id), SimpleNamespace(output_payload={k: k for k in self.hashes}), self.rows

    def get_row(self, model, identity):
        if model is ActionProposal:
            return next(p for p in self.proposals if p.id == identity)
        if model is AgentTurn:
            return self.turns[identity]
        return {ResearchTask: self.task, DesignDraft: self.draft}[model]

    def add_row(self, row):
        row.id = uuid4()
        if isinstance(row, ActionProposal):
            self.proposals.append(row)
        else:
            self.assertIsInstance(row, CandidateSet)
            self.saved.append(row)

    def scalar(self, stmt):
        model = stmt.column_descriptions[0]["expr"]
        params = stmt.compile().params
        if model is ResearchTask:
            return self.task
        if model is ActionProposal:
            return next((p for p in self.proposals if p.id in params.values() or
                         (p.status == "pending" and p.action_hash in params.values())), None)
        self.assertIs(model, CandidateSet)
        for row in reversed(self.saved):
            if all(params.get(key + "_1", getattr(row, key)) == getattr(row, key)
                   for key in ("proposal_id", "postprocessing_job_id", "artifact_hash", "owner_user_id")):
                return row
        return None

    def preview(self, edit, *, reused=False, matched=None):
        turn = AgentTurn(id=uuid4(), research_task_id=self.task.id, request={}, audit={})
        self.turns[turn.id] = turn
        request = SessionTurnRequest(client_request_id=uuid4(), intent="selection", selection=edit)
        count = len(self.proposals)
        reply = sessions.execute_action(self.db, self.session, turn, request)
        self.assertEqual(reply["reused"], reused)
        self.assertEqual(len(self.proposals), count + (0 if reused else 1))
        if matched is not None:
            self.assertEqual(reply["matched_count"], matched)
        active = [p for p in self.proposals if p.status == "pending"]
        self.assertEqual([str(p.id) for p in active], [reply["proposal_id"]])
        return active[0]

    def approve(self, proposal):
        return sessions.approve_proposal(self.db, self.session, proposal.id, proposal.action_hash)

    def test_chat_partial_edit_keeps_current_card_through_review_reload(self):
        self.task.workflow_preferences = {"selection": SelectionSpec(
            name="old", sort_by="logp", top_k=5, summary_metrics=["qed"]).model_dump()}
        card = self.preview({"name": "current", "sort_by": "qed", "descending": True, "top_k": 1,
                             "filters": [{"metric": "logp", "op": "lt", "value": 3}], "summary_metrics": ["logp"]})
        state = {"id": str(self.session.id), "phase": self.session.phase, "assets": {"protein_context_id": str(uuid4())},
                 "workflow_preferences": self.task.workflow_preferences,
                 "pending_proposals": [{"id": str(card.id), "kind": card.kind, "turn_id": str(card.turn_id)}]}
        deps = AgentDeps(user_id=self.session.owner_user_id, db=self.db, catalog=CATALOG, session_context=state,
                         safety_assessment={"state": "allowed", "language": "en"})
        message = "Keep the top two candidates."
        service = SimpleNamespace(_skill_registry=None, _startup_warnings=[], _model=model_output({
            "message": "Review the updated selection.", "operation": "selection",
            "command_evidence": message, "selection": {"top_k": 2}}))
        _, audit = asyncio.run(session_chat.answer(service, deps, message, state, autonomous=True))
        self.assertEqual(audit["model_decision"]["selection"], {"top_k": 2})
        decision = SessionDecision.model_validate(audit["model_decision"])
        request = SessionTurnRequest(client_request_id=uuid4(), intent=decision.operation, selection=decision.selection)
        restored = SessionTurnRequest.model_validate(agent_turns._dump_review_request(request))
        self.assertEqual(restored.selection.model_fields_set, {"top_k"})
        updated = self.preview(restored.selection)
        self.assertEqual(updated.payload["selection"], {**card.payload["selection"], "top_k": 2})
        self.assertEqual(card.status, "stale")

    def test_same_ids_do_not_authorize_different_conditions(self):
        # Every edit still selects only A, including the change in matched count.
        rule = {"metric": "qed", "op": "gte", "value": 0.6}
        card = self.preview({"filters": [rule], "sort_by": "qed", "top_k": 1}, matched=1)
        for edit in ({"filters": [{**rule, "value": 0.7}]}, {"name": "first"}, {"summary_metrics": ["logp"]},
                     {"descending": True}, {"sort_by": "logp"}, {"top_k": 2}, {"top_k": 1}, {"filters": []}):
            with self.subTest(edit=edit):
                old = card
                card = self.preview(edit, matched=2 if edit == {"filters": []} else 1)
                self.assertNotEqual(card.action_hash, old.action_hash)
                self.assertEqual(old.status, "stale")
                with self.assertRaises(WorkflowError) as error:
                    self.approve(old)
                self.assertEqual(error.exception.code, "ACTION_STALE")
        self.approve(card)
        self.assertEqual(self.saved[0].molecule_ids, ["A"])
        self.assertEqual(self.saved[0].summary["matched_count"], 2)
        self.assertEqual(self.saved[0].selection_spec, card.payload["selection"])

    def test_normalized_equivalence_and_explicit_resets(self):
        rules = [{"metric": "qed", "op": "gt", "value": 0.5}, {"metric": "logp", "op": "lte", "value": 3}]
        self.task.workflow_preferences = {"selection": {"filters": rules, "summary_metrics": ["logp", "qed"],
            "name": " first ", "sort_by": "qed", "descending": True, "top_k": 1}}
        card = self.preview(None)
        self.assertIs(self.preview({"name": "first", "sort_by": "QED", "summary_metrics": ["QED", "logp"],
            "filters": [rules[1], {"metric": "QED", "op": ">", "value": 0.5}]}, reused=True), card)
        self.preview({"summary_metrics": []}, matched=1)
        cleared = self.preview({"filters": []}, matched=2)
        self.assertEqual(cleared.payload["selection"], SelectionSpec(
            name="first", sort_by="qed", descending=True, top_k=1).model_dump())
        self.preview({}, reused=True)
        reset = self.preview({"name": "", "sort_by": None, "descending": False, "top_k": None})
        self.assertEqual(reset.payload["selection"], SelectionSpec().model_dump())
        self.assertIs(self.preview({"sort_by": "molecule_id", "name": None}, reused=True), reset)
        self.assertEqual(self.task.workflow_preferences["selection"]["filters"], rules)

    def test_approved_history_is_immutable_and_scoped_to_source(self):
        original = self.preview({"name": "baseline", "sort_by": "qed", "descending": True, "top_k": 1,
                                 "summary_metrics": ["logp"]})
        self.approve(original)
        self.approve(original)
        self.assertEqual(len(self.saved), 1)
        saved = self.saved[0]
        before = deepcopy((saved.selection_spec, saved.summary, saved.molecule_ids, original.payload))
        self.session.active_workflow_id = None
        edit = self.preview({"top_k": 2})
        self.assertEqual(edit.payload["selection"], {**before[0], "top_k": 2})
        self.approve(edit)
        self.assertEqual(self.saved[1].molecule_ids, ["A", "B"])
        self.assertEqual(self.saved[1].summary["metric_summaries"]["logp"]["mean"], 1.5)
        self.session.active_workflow_id = self.run.id
        self.step.job_id = uuid4()
        other = self.preview({"top_k": 2})
        self.assertEqual(other.payload["selection"], SelectionSpec(top_k=2).model_dump())
        self.assertEqual(original.status, "approved")
        self.assertEqual((saved.selection_spec, saved.summary, saved.molecule_ids, original.payload), before)

    def test_source_artifacts_and_input_binding_are_part_of_identity(self):
        card = self.preview({"name": "old", "top_k": 1})
        self.step.job_id = uuid4()
        changed = self.preview({"top_k": 1})
        self.assertIsNone(changed.payload["selection"]["name"])
        self.assertEqual(card.status, "stale")
        self.hashes["results_json"] = "result-v2"
        self.preview({"top_k": 1})
        self.hashes["docked_sdf"] = "poses-v2"
        self.preview({"top_k": 1})
        self.draft.values = {"changed": True}
        self.preview({"top_k": 1})
        self.preview(None, reused=True)

    def test_approval_rechecks_result_and_pose_files(self):
        for key in self.hashes:
            with self.subTest(key=key):
                card = self.preview({"top_k": 1})
                self.hashes[key] += "-changed"
                with self.assertRaises(WorkflowError) as error:
                    self.approve(card)
                self.assertEqual(error.exception.code, "RESULT_INTEGRITY_ERROR")
                self.assertEqual(card.status, "pending")
                self.assertFalse(self.saved)

    def test_legacy_card_carries_criteria_into_new_pose_binding(self):
        old = self.preview({"name": "keep", "top_k": 1})
        old.payload = {key: value for key, value in old.payload.items() if key != "artifacts"}
        old.input_fingerprint = sessions.fingerprint(self.db, self.session, old.payload)
        old.action_hash = digest({"kind": old.kind, "payload": old.payload, "input": old.input_fingerprint})
        with self.assertRaises(WorkflowError) as error:
            self.approve(old)
        self.assertEqual(error.exception.code, "RESULT_INTEGRITY_ERROR")
        current = self.preview({"top_k": 2})
        self.assertEqual(current.payload["selection"]["name"], "keep")
        self.assertEqual(current.payload["artifacts"], {"docked_sdf": "poses-v1"})
        self.assertEqual(old.status, "stale")
        self.assertFalse(self.saved)

    def test_approval_rechecks_workflow_source(self):
        card = self.preview({"top_k": 1})
        self.step.job_id = uuid4()
        with self.assertRaises(WorkflowError) as error:
            self.approve(card)
        self.assertEqual(error.exception.code, "ACTION_STALE")
        self.assertEqual(card.status, "pending")
        self.assertFalse(self.saved)

    def test_input_change_prevents_approval_and_inheritance(self):
        card = self.preview({"name": "private", "top_k": 1})
        self.session.input_revision = self.draft.revision = 2
        with self.assertRaises(WorkflowError) as error:
            self.approve(card)
        self.assertEqual(error.exception.code, "INPUT_CHANGED")
        current = self.preview({"top_k": 2})
        self.assertIsNone(current.payload["selection"]["name"])
        self.assertEqual(card.status, "stale")
        self.assertFalse(self.saved)

    def test_invalid_preview_does_not_replace_current_card(self):
        card = self.preview({"top_k": 1})
        with self.assertRaises(WorkflowError) as error:
            self.preview({"summary_metrics": ["unknown"]})
        self.assertEqual(error.exception.code, "INVALID_METRIC")
        self.assertIs(self.preview(None, reused=True), card)
