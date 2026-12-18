"""Offline session write telemetry and model usage accounting."""
import asyncio
import json
import logging
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx2 as httpx
from fastapi import FastAPI
from sqlalchemy.orm import Session

from backend import monitoring
from backend.agent.runner import AuditedModel, turn_metrics
from backend.routers import agent_sessions as routes
from backend.workflows.contracts import Command


class SessionWriteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app = FastAPI()
        app.add_middleware(monitoring.RequestMetrics)
        app.include_router(routes.router, prefix="/api/v1")
        self.db = Session()  # Unbound, no database connection.
        self.addCleanup(self.db.close)
        self.user = SimpleNamespace(id=uuid4())
        self.session = SimpleNamespace(id=uuid4(), owner_user_id=self.user.id)
        app.dependency_overrides[routes.get_db] = lambda: self.db
        app.dependency_overrides[routes.get_current_user] = lambda: self.user
        self.base = "/api/v1/agent/sessions"
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                                        base_url="http://offline")
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, path, body, status):
        with patch.object(monitoring, "ENABLED", False), self.assertLogs("uvicorn.error", "INFO") as logs:
            response = await self.client.post(self.base + path + "?q=private", json=body,
                                              headers={"authorization": "Bearer private", "x-request-id": "private"})
        self.assertEqual(response.status_code, status)
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(logs.records[0].levelno, logging.INFO)
        line = logs.records[0].getMessage()
        self.assertNotIn("private", line)
        event = json.loads(line)
        UUID(event["request_id"])
        self.assertEqual(event["status"], status)
        self.assertGreaterEqual(event["elapsed_ms"], 0)
        return event

    async def test_default_uvicorn_log_level_includes_write_events(self):
        from uvicorn.config import LOGGING_CONFIG
        config = LOGGING_CONFIG["loggers"]
        logger = config["uvicorn.error"]
        self.assertLessEqual(logging.getLevelName(logger["level"]), logging.INFO)
        self.assertTrue(logger.get("handlers") or
                        (logger.get("propagate", True) and config["uvicorn"]["handlers"]))

    async def test_validation_never_logs_raw_path_or_invalid_operation(self):
        key = str(uuid4())
        event = await self.post("/private/commands", {"command_id": key, "operation": "private"}, 422)
        self.assertEqual(event["route"], self.base + "/{session_id}/commands")
        self.assertEqual(event["error_code"], "REQUEST_VALIDATION_ERROR")
        self.assertEqual(event["command_id"], key)
        self.assertNotIn("session_id", event)
        proposal = str(uuid4())
        event = await self.post(f"/{self.session.id}/proposals/{proposal}/approve", {"action_hash": "private"}, 422)
        self.assertEqual(event["proposal_id"], proposal)
        self.assertEqual(event["operation"], "approve")

    async def test_rollback_and_unhandled_failure(self):
        key = str(uuid4())
        turn = {"client_request_id": key, "intent": "auto", "message": "private", "retry": True}
        with patch.object(self.db, "rollback") as rollback, patch.object(
                routes, "normalize_and_check_prompt", side_effect=routes.PromptBlocked("private", "private")):
            event = await self.post("/start", {"client_session_id": str(self.session.id), "turn": turn}, 400)
            rollback.assert_called_once()
            self.assertEqual(event["error_code"], "PROMPT_BLOCKED")
            self.assertEqual(event["session_id"], str(self.session.id))
        with patch.object(routes, "normalize_and_check_prompt", return_value="private"), patch.object(
                routes.service, "owned_session", side_effect=[routes.WorkflowError("INPUT_CHANGED", "private", 409),
                                                             RuntimeError("private")]), patch.object(self.db, "rollback") as rollback:
            event = await self.post(f"/{self.session.id}/turns", turn, 409)
            rollback.assert_called_once()
            self.assertEqual(event["error_code"], "INPUT_CHANGED")
            self.assertTrue(event["retry"])
            self.assertEqual(event["client_request_id"], key)
            failure = await self.post(f"/{self.session.id}/turns", turn, 500)
            self.assertEqual(failure["error_code"], "INTERNAL_ERROR")
            self.assertNotEqual(event["request_id"], failure["request_id"])

    async def test_command_replay_preserves_response_and_distinct_http_attempts(self):
        body = Command(command_id=uuid4(), operation="cancel", expected_version=1).model_dump(mode="json")
        body.pop("task_plan_version")
        prior = SimpleNamespace(owner_user_id=self.user.id, target_id=self.session.id, source="card",
                                request_hash=routes.service.digest(body), response={"result": "private"})
        with patch.object(routes.service, "owned_session", return_value=self.session), patch.object(
                self.db, "get", return_value=prior):
            first = await self.post(f"/{self.session.id}/commands", body, 200)
            second = await self.post(f"/{self.session.id}/commands", body, 200)
            conflict = await self.post(f"/{self.session.id}/commands", dict(body, expected_version=2), 409)
        self.assertTrue(first["replay"] and second["replay"])
        self.assertNotEqual(first["request_id"], second["request_id"])
        self.assertEqual(first["command_id"], body["command_id"])
        self.assertEqual(first["operation"], "cancel")
        self.assertIsNone(conflict["replay"])
        self.assertEqual(conflict["error_code"], "IDEMPOTENCY_KEY_REUSED")

    async def test_new_turn_and_replay_share_turn_id(self):
        turn = routes.AgentTurn(id=uuid4(), client_request_id=uuid4(), status="queued")

        def submit(db, session, request):
            if turn not in db:
                db.add(turn)
                db.dispatch.after_flush(db, None)
            return turn

        body = {"client_request_id": str(turn.client_request_id), "intent": "ask"}
        with patch.object(routes.service, "owned_session", return_value=self.session), patch.object(
                routes.service, "reconcile_session"), patch.object(routes, "personal_config"), patch.object(
                routes.service, "submit_request", side_effect=submit), patch.object(
                routes.service, "turn_out", return_value={"message": "private"}), patch.object(self.db, "commit"):
            first = await self.post(f"/{self.session.id}/turns", body, 202)
            repeat = await self.post(f"/{self.session.id}/turns", body, 202)
        self.assertFalse(first["replay"])
        self.assertTrue(repeat["replay"])
        self.assertEqual(first["turn_id"], repeat["turn_id"])

    async def test_cancellation_propagates(self):
        with patch.object(routes.service, "owned_session", side_effect=asyncio.CancelledError), self.assertLogs(
                "uvicorn.error", "INFO") as logs, self.assertRaises(asyncio.CancelledError):
            await self.client.post(f"{self.base}/{self.session.id}/commands",
                                   json={"command_id": str(uuid4()), "operation": "cancel", "expected_version": 0})
        self.assertEqual(json.loads(logs.records[0].getMessage())["error_code"], "REQUEST_INTERRUPTED")


class ModelMetricsTests(unittest.TestCase):
    def test_attempts_deduplicate_checkpoints_and_preserve_unknowns(self):
        sent = {"sent": True, "request_id": "a"}
        failed = dict(sent, failed=True, elapsed_ms=18, input_tokens=None, output_tokens=None)
        complete = dict(sent, request_id="b", elapsed_ms=12, input_tokens=40, output_tokens=8,
                        cache_read_tokens=15, validation_retries=1)
        first = {"id": "1", "stage": "decision", "requests": [failed],
                 "failure": {"error_code": "AGENT_MODEL_OUTPUT_INVALID"}}
        second = {"id": "2", "stage": "reply", "requests": [complete, {"sent": False}]}
        audit = {"attempts": {"1": {"diagnostic": {"stages": [dict(first, requests=[sent])]}}},
                 "actual_commit_outcome": {"outcome": "needs_input"},
                 "diagnostic": {"stages": [first, second], "ledger": {"requests": 99}}}
        metrics = turn_metrics(audit)
        self.assertEqual(metrics["requests"], 2)
        self.assertEqual(metrics["failed_requests"], 1)
        self.assertEqual(metrics["elapsed_ms"], 30)
        self.assertEqual(metrics["usage_missing"], 1)
        self.assertEqual(metrics["validation_failures"], 1)
        self.assertEqual(metrics["validation_retries"], 1)
        self.assertIsNone(metrics["input_tokens"])
        self.assertEqual(metrics["input_tokens_known"], 40)
        self.assertIsNone(metrics["cache_miss_tokens"])
        self.assertEqual(metrics["stages"]["reply"]["cache_miss_tokens"], 25)
        self.assertEqual(metrics["outcome"], "needs_input")

    def test_sdk_default_zero_is_not_evidence_of_cache_miss(self):
        usage = SimpleNamespace(input_tokens=20, output_tokens=3, cache_read_tokens=0,
                                cache_write_tokens=0, details={})
        response = SimpleNamespace(usage=usage, parts=[], finish_reason="stop")
        model = SimpleNamespace(deps=SimpleNamespace(tool_attempts=0))
        row = {"output_allowance": 10, "sent": True}
        AuditedModel.finish(model, row, response, 0)
        self.assertIsNone(row["cache_read_tokens"])
        usage.details["cached_tokens"] = 0
        AuditedModel.finish(model, row, response, 0)
        self.assertEqual(row["cache_read_tokens"], 0)
        metrics = turn_metrics({"diagnostic": {"stages": [{"stage": "reply", "requests": [row]}]}})
        self.assertEqual(metrics["cache_miss_tokens"], 20)

    def test_prior_attempt_only_and_incomplete_retry(self):
        prior = {"stage": "reply", "elapsed_ms": 13, "requests": [
            {"request_id": "one", "sent": True, "input_tokens": 12, "output_tokens": 4,
             "elapsed_ms": 10, "cache_read_tokens": 0, "usage_source": "sdk_normalized_provider"}]}
        current = {"stage": "reply", "requests": [{"request_id": "two", "sent": True}]}
        metrics = turn_metrics({"attempts": {"1": {"diagnostic": {"stages": [prior]}}},
                                "diagnostic": {"stages": [current]}})
        self.assertEqual(metrics["requests"], 2)
        self.assertEqual(metrics["cache_read_tokens_missing"], 2)
        self.assertEqual(metrics["stage_elapsed_ms_known"], 13)
        self.assertEqual(metrics["elapsed_ms_known"], 10)
        self.assertIsNone(metrics["stages"]["reply"]["output_tokens"])
        self.assertIsNone(metrics["outcome"])
