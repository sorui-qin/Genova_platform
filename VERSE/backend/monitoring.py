"""Bounded API telemetry; no request bodies, raw paths, addresses or credentials."""

import asyncio
import hashlib
import hmac
import json
import logging
import uuid
import socket
import threading
import time
from collections import Counter
from datetime import datetime, timezone, timedelta

from genova_runtime.monitoring import ENABLED, ROOT, send_metrics

BINS = (10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000, 120000)
PAGES = {
    "/",
    "/login",
    "/sign_up",
    "/dashboard",
    "/molgen",
    "/molgen/results",
    "/molopt",
    "/results",
    "/settings",
    "/agent",
    "/admin-monitor",
    "/help",
    "/datasets",
    "/protein-preparation",
    "/postprocessing",
    "/protein-context",
    "/forget_password",
    "/datacenter",
    "/molopt/results",
    "/postprocessing/results",
    "/pswd_transit",
}
QUEUE_NAMES = (
    "dispatch",
    "result",
    "surfgen",
    "ecloudgen",
    "delete",
    "epso",
    "tarpass",
    "protein_preparation",
)
_lock = threading.Lock()
_requests = {}
_pages = Counter()
_visitors = set()
_active = set()
_last_business = 0.0


def identity(value):
    from backend.config import settings

    day = datetime.now(timezone.utc).date().isoformat()
    return hmac.new(
        settings.jwt_secret.encode(), f"monitor:{day}:{value}".encode(), hashlib.sha256
    ).hexdigest()[:24]


def record_activity(user_id):
    if ENABLED:
        with _lock:
            if len(_active) < 1000:
                _active.add(identity(f"user:{user_id}"))


def record_page(page, visitor):
    if not ENABLED:
        return
    with _lock:
        _pages[page if page in PAGES else "other"] += 1
        if len(_visitors) < 1500:
            _visitors.add(identity(f"visitor:{visitor}"))


def log_session_write(scope, status, started, interrupted):
    fields = scope.get("state", {}).get("session_write")
    if fields is None:
        return
    code = fields.get("error_code")
    if interrupted:
        code = "REQUEST_INTERRUPTED"
    elif status >= 500 and not code:
        code = "INTERNAL_ERROR"
    elif status >= 400 and not code:
        code = f"HTTP_{status}"
    event = {
        "event": "agent_session_write", "request_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "status": status, "error_code": code, "interrupted": interrupted,
        "method": scope["method"], "route": scope["route"].path,
        "operation": fields["operation"], "retry": fields.get("retry"),
        "replay": fields.get("replay") if status < 400 else None,
    }
    for name in ("session_id", "turn_id", "proposal_id", "command_id", "client_request_id", "research_task_id"):
        value = scope.get("path_params", {}).get(name, fields.get(name))
        if isinstance(value, (str, uuid.UUID)):
            try:
                event[name] = str(uuid.UUID(str(value)))
            except ValueError:
                pass
    logging.getLogger("uvicorn.error").info(json.dumps(event, separators=(",", ":")))


class RequestMetrics:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        aggregate = ENABLED and path.startswith("/api/v1/") and not path.startswith(
            ("/api/v1/admin/monitor", "/api/v1/telemetry/"))
        if scope["type"] != "http" or (not aggregate and scope.get("method") not in {"POST", "PUT", "PATCH", "DELETE"}):
            return await self.app(scope, receive, send)
        started = time.monotonic()
        status = 500
        recorded = False
        interrupted = False

        async def track_receive():
            nonlocal interrupted
            message = await receive()
            if message["type"] == "http.disconnect":
                interrupted = True
            return message

        async def track(message):
            nonlocal status, recorded, interrupted
            if message["type"] == "http.response.start":
                status = message["status"]
            if aggregate and message["type"] == "http.response.start":
                # Time to response headers; streaming bodies do not distort latency.
                route = getattr(scope.get("route"), "path", "other")
                method = scope.get("method", "OTHER")
                if method not in (
                    "GET",
                    "POST",
                    "PUT",
                    "PATCH",
                    "DELETE",
                    "HEAD",
                    "OPTIONS",
                ):
                    method = "OTHER"
                key = f"{method} {route}"
                elapsed = (time.monotonic() - started) * 1000
                count_request(key, status, elapsed)
                recorded = True
            try:
                await send(message)
            except OSError:
                interrupted = True
                raise

        try:
            await self.app(scope, track_receive, track)
        except asyncio.CancelledError:
            interrupted = True
            raise
        finally:
            log_session_write(scope, status, started, interrupted)
            if aggregate and not recorded:
                count_request("other", status, (time.monotonic() - started) * 1000)


def count_request(key, status, elapsed):
    with _lock:
        if key not in _requests and len(_requests) >= 80:
            key = "other"
        row = _requests.setdefault(key, [0, 0, 0] + [0] * (len(BINS) + 1))
        row[0] += 1
        row[1] += int(400 <= status < 500)
        row[2] += int(status >= 500)
        bucket = next(
            (index for index, upper in enumerate(BINS) if elapsed <= upper), len(BINS)
        )
        row[3 + bucket] += 1


async def flush_loop():
    while True:
        await asyncio.sleep(60)
        with _lock:
            batch = {
                "kind": "api",
                "requests": dict(_requests),
                "pages": dict(_pages),
                "visitors": list(_visitors),
                "active": list(_active),
            }
            _requests.clear()
            _pages.clear()
            _visitors.clear()
            _active.clear()
        send_metrics(batch)


def sample_business():
    global _last_business
    if not ENABLED or time.monotonic() - _last_business < 60:
        return
    _last_business = time.monotonic()
    from sqlalchemy import select, func, text
    from backend.db import SessionLocal
    from backend.models import Job, JobTask, QueueOutbox, User
    from backend.config import settings

    result = {"kind": "business", "db_ok": False, "redis_ok": False}
    try:
        with SessionLocal() as db:
            if db.bind.dialect.name == "postgresql":
                db.execute(text("SET LOCAL statement_timeout = '2000ms'"))
            result.update(
                db_ok=True,
                jobs=dict(
                    db.execute(
                        select(Job.status, func.count())
                        .where(Job.is_deleted.is_(False))
                        .group_by(Job.status)
                    ).all()
                ),
                users=db.scalar(select(func.count()).select_from(User)),
                outbox=db.scalar(
                    select(func.count())
                    .select_from(QueueOutbox)
                    .where(QueueOutbox.status == "pending")
                ),
                cancellation_overdue=db.scalar(
                    select(func.count())
                    .select_from(JobTask)
                    .where(
                        JobTask.status == "cancel_requested",
                        JobTask.updated_at
                        < datetime.now(timezone.utc) - timedelta(minutes=5),
                    )
                ),
            )
    except Exception:
        result["db_ok"] = False
    try:
        # Fixed queue keys, never SCAN Redis or retrieve message bodies.
        import redis

        with redis.Redis.from_url(
            settings.redis_url, socket_timeout=2, socket_connect_timeout=2
        ) as client, client.pipeline(transaction=False) as pipe:
            for name in QUEUE_NAMES:
                key = f"genova:queue:{name}"
                pipe.llen(key)
                pipe.llen(key + ":processing")
            counts = pipe.execute()
        result.update(
            redis_ok=True,
            queues={
                name: {"queued": counts[i * 2], "processing": counts[i * 2 + 1]}
                for i, name in enumerate(QUEUE_NAMES)
            },
        )
    except Exception:
        pass
    send_metrics(result)


def admin_rpc(action, **data):
    if not ENABLED:
        raise OSError("Monitoring is not enabled")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(4)
        client.connect(str(ROOT / "admin/admin.sock"))
        client.sendall(json.dumps({"action": action, **data}).encode() + b"\n")
        with client.makefile("rb") as stream:
            response = json.loads(stream.readline(8_000_000))
    if not response.get("ok"):
        raise ValueError(response.get("error", "Monitoring request failed"))
    return response.get("data")
