"""Optional local telemetry and maintenance admission, shared by the worker processes."""

import fcntl
import json
import os
import socket
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path("/run/genova-monitor")
SERVICE = os.environ.get("GENOVA_MONITOR_SERVICE", "")
ENABLED = bool(SERVICE)
WORKERS = (
    "backend-worker",
    "workflow-worker",
    "dispatcher",
    "worker-surfgen",
    "worker-ecloudgen",
    "worker-delete",
    "worker-epso",
    "worker-tarpass",
    "worker-protein-preparation",
)
INTERVAL = 60
_last_report = 0.0
_progress = 0


def send_metrics(data):
    if not ENABLED:
        return False
    try:
        payload = json.dumps(
            {"service": SERVICE, "instance": socket.gethostname(), **data},
            separators=(",", ":"),
        ).encode()
        if len(payload) > 120_000:
            return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.sendto(payload, str(ROOT / "ingest/metrics.sock"))
        return True
    except (OSError, ValueError, TypeError):
        return False


def heartbeat(state="idle", **values):
    global _last_report
    if not ENABLED or time.monotonic() - _last_report < INTERVAL:
        return
    _last_report = time.monotonic()
    send_metrics(
        {
            "kind": "heartbeat",
            "state": state,
            "gate_version": 1,
            "progress": _progress,
            **values,
        }
    )


def note_progress(count=1):
    global _progress
    _progress += count


class WorkLease:
    def __init__(self, stream=None):
        self.stream = stream

    def close(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None


def try_work():
    """An intent lock prevents new admissions while a controller waits for active leases.

    The committed marker survives a controller crash during a Docker operation.
    A lease covers reservation, processing, and acknowledgement (including child threads).
    """
    if not ENABLED:
        return WorkLease()
    directory = ROOT / "gate"
    with (directory / "intent.lock").open("r") as intent:
        try:
            fcntl.flock(intent, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if (directory / "restart.json").exists():
            return None
        stream = (directory / "work.lock").open("r")
        try:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            stream.close()
            return None
        return WorkLease(stream)


@contextmanager
def work():
    lease = try_work()
    while lease is None:
        heartbeat("maintenance")
        time.sleep(0.25)
        lease = try_work()
    try:
        yield
    finally:
        lease.close()


def run_leased(lease, function, *args, **kwargs):
    try:
        return function(*args, **kwargs)
    finally:
        lease.close()
