#!/usr/bin/env python3
"""Local, bounded Genova monitoring daemon. No public listener or arbitrary Docker API."""
import argparse
import collections
import concurrent.futures
import fcntl
import grp
import json
import logging
import os
import re
import shutil
import signal
import socket
import socketserver
import sqlite3
import subprocess
import threading
import time
import urllib.request
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path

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
SERVICES = ("postgres", "redis", "backend-api", "frontend", *WORKERS)
GPU_WORKERS = {
    "worker-surfgen": "/opt/conda/envs/surfgen/bin/python",
    "worker-ecloudgen": "python",
    "worker-delete": "python3",
    "worker-epso": "python",
    "worker-tarpass": "python",
}
GPU_INTERVAL = 300
CUDA_RETRY_INTERVAL = 900
CUDA_IDLE_TIMEOUT = 6
CUDA_DEFER_RETRY = 5
TORCH_CHECK = """
import torch
x = torch.tensor([1.0, 2.0], device="cuda")
assert (x + 1).tolist() == [2.0, 3.0], "CUDA result mismatch"
print("CUDA_OK")
"""
# The docking worker does not ship PyTorch. Verify the driver, device context,
# allocation, device memory operation and readback without adding a dependency.
DRIVER_CHECK = """
import ctypes as c
cuda = c.CDLL("libcuda.so.1")
def check(name, *args):
    code = getattr(cuda, name)(*args)
    if code:
        error = c.c_char_p()
        cuda.cuGetErrorName(code, c.byref(error))
        raise RuntimeError(f"{name}: {error.value.decode() if error.value else code}")
device = c.c_int()
context = c.c_void_p()
ptr = c.c_uint64()
value = c.c_uint32()
check("cuInit", 0)
check("cuDeviceGet", c.byref(device), 0)
check("cuCtxCreate_v2", c.byref(context), 0, device)
try:
    check("cuMemAlloc_v2", c.byref(ptr), c.c_size_t(4))
    try:
        check("cuMemsetD32_v2", ptr, c.c_uint(7), c.c_size_t(1))
        check("cuMemcpyDtoH_v2", c.byref(value), ptr, c.c_size_t(4))
        assert value.value == 7, "CUDA readback mismatch"
    finally:
        check("cuMemFree_v2", ptr)
finally:
    check("cuCtxDestroy_v2", context)
print("CUDA_OK")
"""
BINS = (10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10000, 30000, 120000, 120001)
DEFAULTS = {
    "service_misses": 3,
    "disk_warning": 85,
    "disk_critical": 95,
    "api_error_percent": 5,
    "api_min_requests": 20,
    "api_minutes": 3,
    "queue_minutes": 10,
}
DRAIN_TIMEOUT = 30
DAY = 86400
BUDGET = 256 * 1024 * 1024


def command(args, timeout=8):
    result = subprocess.run(
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=True,
    )
    return result.stdout.strip()


def docker(*args, timeout=8):
    return command(["docker", *args], timeout)


def gpu_probe(args, timeout):
    """Only fixed health commands are executed; keep a single bounded error prompt."""
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=timeout
        )
        output = result.stdout.strip()
        if result.returncode == 0 and output:
            return output, {"ok": True, "checked_at": int(time.time()), "error": None}
        lines = (result.stderr or output).strip().splitlines()
        error = lines[-1] if lines else (
            "GPU health check timed out" if result.returncode == 124
            else f"Health check exited with code {result.returncode}"
        )
    except subprocess.TimeoutExpired:
        error = "GPU health check timed out"
    except OSError as exc:
        error = str(exc)
    return "", {"ok": False, "checked_at": int(time.time()), "error": error[:300]}


def gpu_identity(item):
    return item.get("id"), item.get("started")


def service_error(exc):
    if isinstance(exc, subprocess.CalledProcessError):
        lines = (exc.stderr or "").strip().splitlines()
        return lines[-1][:300] if lines else f"Docker command exited with code {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "Docker command timed out"
    if isinstance(exc, BlockingIOError):
        return "Worker is busy or another maintenance operation is in progress"
    return str(exc)[:300] or type(exc).__name__


def container_cpu_ns(pid):
    """Read the container's cumulative CPU time on Linux (cgroup v2 or v1)."""
    for line in Path(f"/proc/{pid}/cgroup").read_text().splitlines():
        _, controllers, relative = line.split(":", 2)
        relative = relative.lstrip("/")
        if not controllers:
            path = Path("/sys/fs/cgroup") / relative / "cpu.stat"
            try:
                for entry in path.read_text().splitlines():
                    key, value = entry.split()
                    if key == "usage_usec":
                        return int(value) * 1000
            except OSError:
                continue
        elif "cpuacct" in controllers.split(","):
            for mount in ("cpuacct", "cpu,cpuacct", "cpuacct,cpu"):
                path = Path("/sys/fs/cgroup") / mount / relative / "cpuacct.usage"
                try:
                    return int(path.read_text())
                except OSError:
                    continue
    raise OSError("Container CPU accounting unavailable")


def percentile(histogram):
    total = sum(histogram)
    if not total:
        return None
    seen = 0
    for bound, count in zip(BINS, histogram):
        seen += count
        if seen >= total * 0.95:
            return bound
    return BINS[-1]


def api_summary(routes, pages):
    total = [0] * (3 + len(BINS))
    for row in routes.values():
        total = [a + b for a, b in zip(total, row)]
    return {
        "requests": total[0],
        "client_errors": total[1],
        "server_errors": total[2],
        "p95_ms": percentile(total[3:]),
        "pv": sum(pages.values()),
        "routes": routes,
        "pages": pages,
    }


def merge_api(records):
    routes, pages = {}, collections.Counter()
    for record in records:
        for key, row in record.get("routes", {}).items():
            if key not in routes and len(routes) >= 80:
                key = "other"
            routes[key] = [a + b for a, b in zip(routes.get(key, [0] * len(row)), row)]
        pages.update(record.get("pages", {}))
    return api_summary(routes, dict(pages))


def atomic_json(path, data):
    temp = path.with_suffix(".tmp")
    with temp.open("w") as stream:
        json.dump(data, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    descriptor = os.open(path.parent, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def prepare(root, web_group=None):
    for name in ("ipc/admin", "ipc/ingest", "ipc/gates", "history"):
        (root / name).mkdir(parents=True, exist_ok=True)
    (root / "history").chmod(0o700)
    (root / "ipc/admin").chmod(0o700)
    (root / "ipc/ingest").chmod(0o700)
    (root / "ipc/gates").chmod(0o700)
    if web_group is not None:
        directory = root / "web-rpc"
        directory.mkdir(exist_ok=True)
        os.chown(directory, 0, web_group)
        directory.chmod(0o750)
    for service in WORKERS:
        directory = root / "ipc/gates" / service
        directory.mkdir(exist_ok=True)
        for name in ("intent.lock", "work.lock"):
            (directory / name).touch(exist_ok=True)
            (directory / name).chmod(0o600)


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, timeout=3)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA journal_size_limit=4194304;
            PRAGMA max_page_count=60000;
            CREATE TABLE IF NOT EXISTS samples(ts INTEGER PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS hours(ts INTEGER PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS visitors(day INTEGER, id TEXT, PRIMARY KEY(day,id)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS alerts(id TEXT PRIMARY KEY, key TEXT, severity TEXT, message TEXT,
                opened INTEGER, recovered INTEGER, acknowledged INTEGER, actor TEXT);
            CREATE INDEX IF NOT EXISTS alert_key ON alerts(key,recovered);
            CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, action TEXT, target TEXT, actor TEXT,
                reason TEXT, created INTEGER, updated INTEGER, state TEXT, message TEXT);
            CREATE TABLE IF NOT EXISTS cuda_pending(service TEXT PRIMARY KEY, container_id TEXT,
                started TEXT, operation TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT);
        """
        )

    def query(self, sql, values=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, values)]

    def execute(self, sql, values=()):
        with self.lock, self.db:
            self.db.execute(sql, values)

    def settings(self):
        rows = self.query("SELECT data FROM settings WHERE id=1")
        return {**DEFAULTS, **(json.loads(rows[0]["data"]) if rows else {})}

    def save_settings(self, values):
        if set(values) != set(DEFAULTS) or any(
            type(x) is not int for x in values.values()
        ):
            raise ValueError("Invalid settings")
        ranges = {
            "service_misses": (2, 10),
            "disk_warning": (50, 98),
            "disk_critical": (51, 99),
            "api_error_percent": (1, 100),
            "api_min_requests": (1, 10000),
            "api_minutes": (1, 30),
            "queue_minutes": (2, 120),
        }
        if (
            any(not low <= values[key] <= high for key, (low, high) in ranges.items())
            or values["disk_warning"] >= values["disk_critical"]
        ):
            raise ValueError("Invalid alert threshold")
        self.execute(
            "INSERT OR REPLACE INTO settings VALUES(1,?)", (json.dumps(values),)
        )
        return values

    def save_sample(self, stamp, data, visitors):
        with self.lock, self.db:
            day = stamp // DAY
            count = self.db.execute(
                "SELECT count(*) FROM visitors WHERE day=?", (day,)
            ).fetchone()[0]
            self.db.executemany(
                "INSERT OR IGNORE INTO visitors VALUES(?,?)",
                [(day, v) for v in visitors[: max(0, 20000 - count)]],
            )
            data["metrics"]["uv_today"] = (
                self.db.execute(
                    "SELECT count(*) FROM visitors WHERE day=?", (day,)
                ).fetchone()[0]
                if data["metrics"].get("active") is not None
                else None
            )
            self.db.execute(
                "INSERT OR REPLACE INTO samples VALUES(?,?)",
                (stamp, json.dumps(data, separators=(",", ":"))),
            )
            # Roll up complete old hours, retaining minute resolution for at least 24h.
            cutoff = (stamp - DAY) // 3600 * 3600
            rows = self.db.execute(
                "SELECT ts,data FROM samples WHERE ts<? ORDER BY ts", (cutoff,)
            ).fetchall()
            groups = collections.defaultdict(list)
            for row in rows:
                groups[row["ts"] // 3600 * 3600].append(json.loads(row["data"]))
            for hour, points in groups.items():
                gauges = collections.defaultdict(list)
                for point in points:
                    for key, value in point["metrics"].items():
                        if isinstance(value, (int, float)):
                            gauges[key].append(value)
                metrics = {
                    key: round(sum(values) / len(values), 3)
                    for key, values in gauges.items()
                }
                for key in ("uv_today",):
                    if key in gauges:
                        metrics[key] = gauges[key][-1]
                api = merge_api(point["api"] for point in points)
                received = any(
                    point["metrics"].get("api_requests") is not None for point in points
                )
                metrics.update(
                    api_requests=api["requests"],
                    pv=api["pv"],
                    api_5xx=api["server_errors"],
                    api_p95=api["p95_ms"],
                    api_error_percent=(
                        round(100 * api["server_errors"] / api["requests"], 2)
                        if api["requests"]
                        else None
                    ),
                )
                if not received:
                    for key in (
                        "api_requests",
                        "pv",
                        "api_5xx",
                        "api_p95",
                        "api_error_percent",
                    ):
                        metrics[key] = None
                self.db.execute(
                    "INSERT OR REPLACE INTO hours VALUES(?,?)",
                    (hour, json.dumps({"metrics": metrics, "api": api})),
                )
            self.db.execute("DELETE FROM samples WHERE ts<?", (cutoff,))
            self.db.execute("DELETE FROM hours WHERE ts<?", (stamp - 14 * DAY,))
            self.db.execute("DELETE FROM visitors WHERE day<?", (day - 13,))
            self.db.execute(
                "DELETE FROM operations WHERE state='uncertain' AND action!='restart_service' AND updated<?",
                (stamp - 14 * DAY,),
            )
            self.db.execute(
                "DELETE FROM alerts WHERE recovered IS NOT NULL AND recovered<?",
                (stamp - 14 * DAY,),
            )
            self.db.execute(
                "DELETE FROM operations WHERE state NOT IN ('pending','running','partial','uncertain') AND updated<?",
                (stamp - 14 * DAY,),
            )
            self.db.execute(
                "UPDATE operations SET state='uncertain', message='Result not confirmed' WHERE state='pending' AND action LIKE 'cancel_%' AND created<?",
                (stamp - 300,),
            )
            # DB page ceiling is hard; cap live history well below it to leave room for metadata and WAL.
            pages = (
                self.db.execute("PRAGMA page_count").fetchone()[0]
                - self.db.execute("PRAGMA freelist_count").fetchone()[0]
            )
            size = pages * self.db.execute("PRAGMA page_size").fetchone()[0]
            if size > BUDGET * 0.75:
                self.db.execute(
                    "DELETE FROM hours WHERE ts IN (SELECT ts FROM hours ORDER BY ts LIMIT 48)"
                )
                self.db.execute(
                    "DELETE FROM samples WHERE ts IN (SELECT ts FROM samples ORDER BY ts LIMIT 60)"
                )
                self.db.execute("DELETE FROM visitors WHERE day < ?", (day - 1,))

    def series(self, hours):
        since = int(time.time()) - hours * 3600
        rows = self.query(
            "SELECT ts,data FROM hours WHERE ts>=? UNION ALL SELECT ts,data FROM samples WHERE ts>=? ORDER BY ts",
            (since, since),
        )
        points = [{"ts": row["ts"], **json.loads(row["data"])} for row in rows]
        return {
            "points": [{"ts": p["ts"], "metrics": p["metrics"]} for p in points],
            "api": merge_api(p["api"] for p in points),
        }

    def alert(self, key, severity, message, active, now):
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT id,severity FROM alerts WHERE key=? AND recovered IS NULL",
                (key,),
            ).fetchone()
            if active is None:
                return
            if active and row is None:
                self.db.execute(
                    "INSERT INTO alerts VALUES(?,?,?,?,?,NULL,NULL,NULL)",
                    (str(uuid.uuid4()), key, severity, message, now),
                )
            elif active and row["severity"] != severity:
                self.db.execute(
                    "UPDATE alerts SET severity=?,message=? WHERE id=?",
                    (severity, message, row["id"]),
                )
            elif not active and row is not None:
                self.db.execute(
                    "UPDATE alerts SET recovered=? WHERE id=?", (now, row["id"])
                )

    def begin(self, data):
        operation = str(uuid.UUID(data["id"]))
        actor = str(uuid.UUID(data["actor"]))
        action, target = data["operation"], data["target"]
        reason = str(data.get("reason", "")).strip()[:300]
        if (
            action
            not in ("start_service", "restart_service", "check_cuda_service", "cancel_job", "cancel_workflow")
            or not reason
        ):
            raise ValueError("Invalid operation")
        if action.endswith("_service") and target not in WORKERS:
            raise ValueError("Service not allowed")
        if action == "check_cuda_service" and target not in GPU_WORKERS:
            raise ValueError("GPU worker required")
        if action.startswith("cancel_"):
            target = str(uuid.UUID(target))
        with self.lock, self.db:
            old = self.db.execute(
                "SELECT * FROM operations WHERE id=?", (operation,)
            ).fetchone()
            if old:
                if (old["actor"], old["action"], old["target"]) != (
                    actor,
                    action,
                    target,
                ):
                    raise ValueError("Operation ID reused")
                return dict(old), False
            if action == "check_cuda_service":
                # A running or deferred restart already includes this verification.
                active = self.db.execute(
                    "SELECT * FROM operations WHERE target=? AND action IN ('restart_service','check_cuda_service') "
                    "AND state IN ('pending','running','partial') ORDER BY created DESC LIMIT 1",
                    (target,),
                ).fetchone()
                if active:
                    return dict(active), False
            # Prevent unbounded operational history even from a malfunctioning UI.
            if (
                self.db.execute(
                    "SELECT count(*) FROM operations WHERE created>?",
                    (int(time.time()) - 60,),
                ).fetchone()[0]
                >= 30
                or self.db.execute("SELECT count(*) FROM operations").fetchone()[0]
                >= 10000
            ):
                raise ValueError("Too many operations")
            now = int(time.time())
            self.db.execute(
                "INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?)",
                (operation, action, target, actor, reason, now, now, "pending", ""),
            )
            return (
                dict(
                    self.db.execute(
                        "SELECT * FROM operations WHERE id=?", (operation,)
                    ).fetchone()
                ),
                True,
            )

    def finish(self, operation, state, message):
        self.execute(
            "UPDATE operations SET state=?,message=?,updated=? WHERE id=?",
            (state, str(message)[:300], int(time.time()), operation),
        )

    def service_progress(self, operation, state, message):
        if operation is None:
            return
        now = int(time.time())
        line = f"[{time.strftime('%H:%M:%S')}] {str(message)[:500]}"
        self.execute(
            "UPDATE operations SET state=?, message=substr(message || CASE WHEN message='' THEN '' ELSE char(10) END || ?, -2400), updated=? WHERE id=?",
            (state, line, now, operation),
        )

    def defer_cuda(self, service, identity, operation, message):
        if operation is None:
            return
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO cuda_pending VALUES(?,?,?,?)",
                (service, *identity, operation),
            )
            row = self.db.execute("SELECT state,message FROM operations WHERE id=?", (operation,)).fetchone()
            last = row["message"].splitlines()[-1] if row and row["message"] else ""
            if row and (row["state"] != "partial" or not last.endswith(message[:500])):
                self.service_progress(operation, "partial", message)

    def complete_cuda(self, service, operation, state, message):
        with self.lock, self.db:
            self.service_progress(operation, state, message)
            self.db.execute("DELETE FROM cuda_pending WHERE service=? AND operation=?", (service, operation))


class Monitor:
    def __init__(self, root, project, web_url):
        self.root, self.project, self.web_url = root, project, web_url
        prepare(root)
        self.store = Store(root / "history/monitor.sqlite3")
        # Interrupted commands without a committed maintenance marker are not replayed.
        self.store.execute(
            "DELETE FROM cuda_pending WHERE operation NOT IN (SELECT id FROM operations WHERE state IN ('pending','running','partial'))"
        )
        self.store.execute(
            "UPDATE operations SET state='partial' WHERE id IN (SELECT operation FROM cuda_pending)"
        )
        self.store.execute(
            "UPDATE operations SET state='uncertain', message=substr(message || char(10) || 'Previous operation interrupted', -2400) "
            "WHERE state IN ('pending','running','partial') AND id NOT IN (SELECT operation FROM cuda_pending)"
        )
        self.lock = threading.RLock()
        self.containers = {}
        self.heartbeats = {}
        self.business = None
        self.business_time = 0
        self.api = []
        self.visitors = set()
        self.active = {}
        self.active_visitors = {}
        self.api_time = 0
        self.latest = {}
        self.stop = threading.Event()
        self.previous_cpu = None
        self.previous_container_cpu = {}
        self.misses = collections.Counter()
        self.bad_api = 0
        self.queue_wait = {}
        self.next_size = 0
        self.data_bytes = None
        self.data_timestamp = None
        self.data_path = None
        self.control = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.queued = set()
        self.op_lock = threading.Lock()
        self.reconcile_attempted = set()
        self.disk_root = None
        self.gpu_checks = {}
        self.gate_capable = {}
        self.cuda_timer = None
        self.cuda_retry_at = 0
        self.cuda_retry_delay = 0

    def inventory(self):
        output = docker(
            "ps",
            "-aq",
            "--no-trunc",
            "--filter",
            f"label=com.docker.compose.project={self.project}",
        )
        ids = output.splitlines() if output else []
        if not ids:
            return {}
        fmt = '{{json .Id}}\t{{json (index .Config.Labels "com.docker.compose.project")}}\t{{json (index .Config.Labels "com.docker.compose.service")}}\t{{json .State}}\t{{json .RestartCount}}\t{{json .LogPath}}\t{{json .Mounts}}'
        result = {}
        for line in docker("inspect", "--format", fmt, *ids).splitlines():
            cid, project, service, state, restarts, log, mounts = [
                json.loads(value) for value in line.split("\t")
            ]
            if project != self.project or service not in SERVICES:
                continue
            if service in result:  # Ambiguous scaled service: never operate on it.
                result[service] = {"ambiguous": True, "state": "unknown"}
                continue
            result[service] = {
                "id": cid,
                "state": state.get("Status"),
                "health": state.get("Health", {}).get("Status"),
                "started": state.get("StartedAt"),
                "pid": state.get("Pid"),
                "restarts": restarts,
                "log": log,
                "mounts": mounts,
            }
        return result

    def ingest(self, packet):
        service = packet.get("service")
        kind = packet.get("kind")
        with self.lock:
            container = self.containers.get(service, {})
            instance = packet.get("instance", "")
            if (
                not isinstance(instance, str)
                or len(instance) < 12
                or not container.get("id", "").startswith(instance)
            ):
                return
            now = int(time.time())
            if kind == "heartbeat" and service in WORKERS:
                self.heartbeats[service] = {
                    "at": now,
                    "instance": instance,
                    "state": packet.get("state"),
                    "gate_version": packet.get("gate_version"),
                    "progress": packet.get("progress", 0),
                }
                if packet.get("gate_version") == 1:
                    self.gate_capable[service] = container["id"]
                else:
                    self.gate_capable.pop(service, None)
            elif kind == "business" and service == "backend-worker":
                self.business, self.business_time = packet, now
            elif kind == "api" and service == "backend-api":
                routes = {
                    k[:200]: v
                    for k, v in packet.get("requests", {}).items()
                    if isinstance(k, str)
                    and isinstance(v, list)
                    and len(v) == 3 + len(BINS)
                    and all(type(n) is int and 0 <= n <= 10**7 for n in v)
                }
                pages = {
                    k[:80]: v
                    for k, v in packet.get("pages", {}).items()
                    if isinstance(k, str) and type(v) is int and 0 <= v <= 10**7
                }
                if len(self.api) < 10:
                    self.api.append(
                        {
                            "routes": dict(list(routes.items())[:81]),
                            "pages": dict(list(pages.items())[:40]),
                        }
                    )
                self.visitors.update(
                    v
                    for v in packet.get("visitors", [])[:1500]
                    if isinstance(v, str) and re.fullmatch(r"[a-f0-9]{24}", v)
                )
                self.visitors = set(list(self.visitors)[:10000])
                for value in self.visitors:
                    if len(self.active_visitors) < 10000:
                        self.active_visitors[value] = now
                for value in packet.get("active", [])[:1000]:
                    if (
                        isinstance(value, str)
                        and re.fullmatch(r"[a-f0-9]{24}", value)
                        and len(self.active) < 10000
                    ):
                        self.active[value] = now
                self.api_time = now

    def container_cpu(self, inventory):
        """Average CPU usage between consecutive samples, in Docker's per-core units."""
        current, values = {}, {}
        for name, container in inventory.items():
            pid = container.get("pid")
            if container.get("state") != "running" or not container.get("id") or not pid:
                continue
            identity = (container["id"], container.get("started"), pid)
            try:
                stamp, usage = time.monotonic_ns(), container_cpu_ns(pid)
            except (OSError, ValueError):
                continue
            current[identity] = (stamp, usage)
            previous = self.previous_container_cpu.get(identity)
            if previous and stamp > previous[0] and usage >= previous[1]:
                values[name] = round(100 * (usage - previous[1]) / (stamp - previous[0]), 2)
        # New/restarted containers or a missed sample do not have a valid interval.
        self.previous_container_cpu = current
        return values

    def resources(self, inventory):
        result = {}
        with open("/proc/stat") as stream:
            parts = [int(v) for v in stream.readline().split()[1:9]]
        current = (sum(parts), parts[3] + parts[4])
        if self.previous_cpu and current[0] > self.previous_cpu[0]:
            result["cpu_percent"] = round(
                100
                * (
                    1
                    - (current[1] - self.previous_cpu[1])
                    / (current[0] - self.previous_cpu[0])
                ),
                2,
            )
        self.previous_cpu = current
        mem = {
            line.split(":")[0]: int(line.split()[1]) * 1024
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith(("MemTotal:", "MemAvailable:"))
        }
        result.update(
            memory_total=mem["MemTotal"],
            memory_used=mem["MemTotal"] - mem["MemAvailable"],
            memory_percent=round(100 * (1 - mem["MemAvailable"] / mem["MemTotal"]), 2),
        )
        valid = [v for v in inventory.values() if v.get("id")]
        paths = [
            m["Source"]
            for v in valid
            for m in v.get("mounts", [])
            if m.get("Destination") == "/app/data" and m.get("Source")
        ]
        # Development mounts /app, with data under that root.
        if not paths:
            paths = [
                str(Path(m["Source"]) / "data")
                for v in valid
                for m in v.get("mounts", [])
                if m.get("Destination") == "/app" and m.get("Source")
            ]
        self.data_path = paths[0] if paths else self.data_path
        if self.disk_root is None:
            try:
                self.disk_root = docker("info", "--format", "{{.DockerRootDir}}")
            except Exception:
                pass
        disks = {}
        for key, path in [
            ("data", self.data_path),
            ("docker", self.disk_root),
            ("monitor", str(self.root)),
        ]:
            if path:
                try:
                    usage = shutil.disk_usage(path)
                    disks[key] = round(100 * usage.used / usage.total, 2)
                    result.update(
                        {
                            f"disk_{key}_percent": disks[key],
                            f"disk_{key}_free": usage.free,
                            f"disk_{key}_total": usage.total,
                        }
                    )
                except OSError:
                    pass
        logs = 0
        for v in valid:
            if v.get("log"):
                for suffix in ("", ".1", ".2", ".1.gz", ".2.gz"):
                    try:
                        logs += Path(v["log"] + suffix).stat().st_size
                    except OSError:
                        pass
        result["logs_bytes"] = logs
        if self.data_path and time.monotonic() >= self.next_size:
            self.next_size = time.monotonic() + 3600
            # Run at low CPU/I/O priority, independently of minute sampling.
            threading.Thread(
                target=self.measure_data, args=(self.data_path,), daemon=True
            ).start()
        if self.data_bytes is not None:
            result["data_bytes"] = self.data_bytes
        gpus = []
        output, host_gpu = gpu_probe(
            [
                "nvidia-smi",
                "--query-gpu=index,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            4,
        )
        if host_gpu["ok"] and not re.match(r"^\s*\d+\s*,", output):
            host_gpu.update(ok=False, error=output[:300])
        try:
            for line in output.splitlines():
                index, util, used, total, temp = [
                    float(v.strip()) for v in line.split(",")
                ]
                key = f"gpu_{int(index)}"
                result.update(
                    {
                        f"{key}_percent": util,
                        f"{key}_memory_used": used * 1048576,
                        f"{key}_memory_total": total * 1048576,
                        f"{key}_temperature": temp,
                    }
                )
                gpus.append(int(index))
        except ValueError:
            # A readable device and unavailable utilization metrics are different.
            pass
        stats = {}
        for name, percent in self.container_cpu(inventory).items():
            stats[name] = {"cpu_percent": percent}
            result[f"{name}_cpu"] = percent
        running = [v["id"] for v in valid if v["state"] == "running"]
        if running:
            try:
                by_id = {v["id"]: name for name, v in inventory.items() if v.get("id")}
                for line in docker(
                    "stats",
                    "--no-stream",
                    "--no-trunc",
                    "--format",
                    "{{json .}}",
                    *running,
                    timeout=12,
                ).splitlines():
                    row = json.loads(line)
                    name = by_id.get(row.get("ID")) or next(
                        (
                            k
                            for cid, k in by_id.items()
                            if cid.startswith(row.get("ID", "!"))
                        ),
                        None,
                    )
                    if name:
                        stats.setdefault(name, {}).update({
                            "memory_percent": float(row["MemPerc"].strip("%")),
                            "memory": row["MemUsage"],
                        })
                        result[f"{name}_memory_percent"] = stats[name]["memory_percent"]
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                pass
        return result, stats, gpus, host_gpu

    def measure_data(self, path):
        try:
            value = command(
                [
                    "nice",
                    "-n",
                    "19",
                    "ionice",
                    "-c3",
                    "du",
                    "-s",
                    "-x",
                    "--block-size=1",
                    "--",
                    path,
                ],
                30,
            )
            self.data_bytes = int(value.split()[0])
            self.data_timestamp = int(time.time())
        except (OSError, ValueError, subprocess.SubprocessError):
            pass

    def gate_busy(self, name):
        try:
            with (self.root / "ipc/gates" / name / "work.lock").open("r+") as stream:
                try:
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return False
                except BlockingIOError:
                    return True
        except OSError:
            return None

    def gate_confirmed(self, service, item):
        """A heartbeat proves the lock contract for this container ID, not its idle state."""
        cid = item.get("id")
        if not cid:
            return False
        with self.lock:
            beat = self.heartbeats.get(service, {})
            if (time.time() - beat.get("at", 0) <= 180
                    and cid.startswith(beat.get("instance", "!"))):
                if beat.get("gate_version") == 1:
                    self.gate_capable[service] = cid
                else:
                    self.gate_capable.pop(service, None)
            return self.gate_capable.get(service) == cid

    def gpu_record(self, service, item):
        with self.lock:
            identity = gpu_identity(item)
            record = self.gpu_checks.get(service)
            if not record or record["identity"] != identity:
                record = {
                    "identity": identity, "visibility": None, "cuda": None,
                    "needs_cuda": True, "next_visibility": 0,
                }
                pending = self.store.query("SELECT * FROM cuda_pending WHERE service=?", (service,))
                if pending:
                    entry = pending[0]
                    if (entry["container_id"], entry["started"]) == identity:
                        record["pending_operation"] = entry["operation"]
                    else:
                        self.store.complete_cuda(service, entry["operation"], "uncertain",
                            "Container changed before deferred verification; see current GPU status")
                self.gpu_checks[service] = record
            return record

    def gpu_view(self, service, item):
        with self.lock:
            record = self.gpu_checks.get(service)
            if record and (item.get("state") != "running" or record["identity"] != gpu_identity(item)):
                record = None
            return {
                "visibility": record["visibility"] if record else None,
                "cuda": record["cuda"] if record else None,
                "pending": record["needs_cuda"] if record else False,
                "kind": "driver" if service == "worker-tarpass" else "torch",
            }

    def read_gpu_visibility(self, item, record):
        with self.lock:
            record["next_visibility"] = time.monotonic() + GPU_INTERVAL
        output, result = gpu_probe(
            ["docker", "exec", item["id"], "timeout", "-k", "1s", "4s",
             "nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"],
            7,
        )
        if result["ok"] and not all(line.startswith(("GPU-", "MIG-")) for line in output.splitlines()):
            result.update(ok=False, error=output[:300])
        with self.lock:
            previous = record["visibility"]
            record["visibility"] = result
            if previous and previous["ok"] != result["ok"]:
                record["needs_cuda"] = True
                if record["cuda"] and record["cuda"]["ok"]:
                    record["cuda"] = None
            if (result["ok"] and record["cuda"] and not record["cuda"]["ok"]
                    and time.time() - record["cuda"]["checked_at"] >= CUDA_RETRY_INTERVAL):
                record["needs_cuda"] = True
        return result

    def collect_gpu_checks(self, inventory):
        """Check container visibility at most once per five minutes and per instance."""
        for name in GPU_WORKERS:
            with self.op_lock:
                if name in self.queued:
                    continue
                item = inventory.get(name, {})
                with self.lock:
                    current = self.containers.get(name)
                    if current and gpu_identity(current) != gpu_identity(item):
                        # An operation completed after this sampling inventory.
                        continue
            if item.get("state") != "running" or not item.get("id"):
                with self.lock:
                    self.gpu_checks.pop(name, None)
                pending = self.store.query("SELECT operation FROM cuda_pending WHERE service=?", (name,))
                if pending:
                    self.store.complete_cuda(name, pending[0]["operation"], "uncertain", "GPU worker is no longer running")
                continue
            record = self.gpu_record(name, item)
            if time.monotonic() >= record["next_visibility"]:
                self.read_gpu_visibility(item, record)

    def cancel_cuda_timer(self):
        with self.op_lock:
            if self.cuda_timer:
                self.cuda_timer.cancel()
                self.cuda_timer = None

    def schedule_cuda(self):
        """One serial verifier, woken by operation completion or a bounded retry."""
        with self.op_lock:
            if self.stop.is_set() or self.queued:
                return
            with self.lock:
                pending = [(name, record) for name, record in self.gpu_checks.items()
                           if record["needs_cuda"] and (record["visibility"] or record.get("pending_operation"))]
                business = self.business if time.time() - self.business_time <= 180 else None
            # Explicit restart/verification obligations take priority. Periodic
            # background checks still avoid queued business work.
            explicit = [(name, record) for name, record in pending if record.get("pending_operation")]
            queues = (business or {}).get("queues")
            if explicit:
                pending = explicit
            elif not queues or any(q["queued"] or q["processing"] for q in queues.values()):
                pending = []
            if self.cuda_timer:
                self.cuda_timer.cancel()
                self.cuda_timer = None
            if not pending:
                self.cuda_retry_at = 0
                self.cuda_retry_delay = 0
                return
            delay = self.cuda_retry_at - time.monotonic()
            if delay > 0:
                def wake():
                    with self.op_lock:
                        if self.cuda_timer is not timer:
                            return
                        self.cuda_timer = None
                    self.schedule_cuda()
                timer = threading.Timer(delay, wake)
                timer.daemon = True
                self.cuda_timer = timer
                timer.start()
                return
            service = pending[0][0]
            self.queued.add(service)
            self.control.submit(self.check_cuda, service, None)

    def retry_cuda_later(self):
        with self.op_lock:
            self.cuda_retry_delay = min(30, max(CUDA_DEFER_RETRY, 2 * self.cuda_retry_delay))
            self.cuda_retry_at = time.monotonic() + self.cuda_retry_delay

    def enqueue_cuda(self, service, operation=None):
        with self.op_lock:
            if service in self.queued:
                self.store.service_progress(operation, "rejected", "Another operation is in progress")
                return
            self.queued.add(service)
            self.control.submit(self.check_cuda, service, operation)

    @contextmanager
    def cuda_gates(self, inventory, held_service=None):
        """Only real maintenance locks can prove that a shared GPU is idle."""
        with ExitStack() as gates:
            work_gates = []
            for name in GPU_WORKERS:
                if name == held_service:
                    continue
                worker = inventory.get(name, {})
                if worker.get("state") in ("exited", "created") or name not in inventory:
                    continue
                directory = self.root / "ipc/gates" / name
                if worker.get("state") != "running" or not worker.get("id"):
                    raise ValueError(f"{name}: container state is not confirmed")
                if not self.gate_confirmed(name, worker):
                    raise ValueError(f"{name}: maintenance capability not yet confirmed")
                if (directory / "restart.json").exists():
                    raise ValueError(f"{name}: restart still in progress")
                intent = gates.enter_context((directory / "intent.lock").open("r+"))
                try:
                    fcntl.flock(intent, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError(f"{name}: another maintenance operation is in progress") from None
                work_gates.append((name, gates.enter_context((directory / "work.lock").open("r+"))))
            deadline = time.monotonic() + CUDA_IDLE_TIMEOUT
            for name, gate in work_gates:
                while True:
                    try:
                        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if self.stop.is_set() or time.monotonic() >= deadline:
                            raise ValueError(f"{name}: still holding a task lock") from None
                        time.sleep(0.1)
            yield

    def run_cuda_probe(self, service, item, record, operation=None):
        with self.lock:
            visibility = record["visibility"]
        self.store.service_progress(operation, "running", "Running CUDA computation test")
        script = DRIVER_CHECK if service == "worker-tarpass" else TORCH_CHECK
        output, result = gpu_probe(
            ["docker", "exec", item["id"], "timeout", "-k", "2s", "20s",
             GPU_WORKERS[service], "-c", script],
            25,
        )
        if result["ok"] and output.splitlines()[-1] != "CUDA_OK":
            result.update(ok=False, error="CUDA check did not confirm its result")
        with self.lock:
            if self.gpu_checks.get(service) is record:
                record["cuda"] = result
                current = record["visibility"]
                record["needs_cuda"] = bool(current and visibility and current["ok"] != visibility["ok"])
        with self.op_lock:
            self.cuda_retry_at = 0
            self.cuda_retry_delay = 0
        return result

    def defer_gpu_check(self, service, record, operation, message):
        with self.lock:
            record["needs_cuda"] = True
            if operation:
                record["pending_operation"] = operation
                self.store.defer_cuda(service, record["identity"], operation, message)

    def full_gpu_check(self, service, inventory, record, operation, held_service=None):
        """Test all three layers after confirming idle; retry without probing while busy."""
        try:
            with self.cuda_gates(inventory, held_service):
                self.store.service_progress(operation, "running", "Checking host GPU")
                output, host = gpu_probe(["nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader"], 4)
                if host["ok"] and not all(line.startswith(("GPU-", "MIG-")) for line in output.splitlines()):
                    host.update(ok=False, error=output[:300])
                self.store.service_progress(operation, "running", "Host GPU: " + ("passed" if host["ok"] else host["error"]))
                self.store.service_progress(operation, "running", "Checking container GPU visibility")
                visibility = self.read_gpu_visibility(inventory[service], record)
                self.store.service_progress(operation, "running", "Container GPU visibility: " + ("passed" if visibility["ok"] else visibility["error"]))
                result = self.run_cuda_probe(service, inventory[service], record, operation)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            self.defer_gpu_check(service, record, operation,
                "CUDA calculation deferred; will retry when idle: " + service_error(exc))
            self.retry_cuda_later()
            return
        state = "succeeded" if host["ok"] and visibility["ok"] and result["ok"] else "failed"
        self.store.service_progress(operation, "running", "CUDA computation: " + ("passed" if result["ok"] else result["error"]))
        self.store.complete_cuda(service, operation, state, "GPU/CUDA checks passed" if state == "succeeded" else "GPU/CUDA check failed; see details above")
        with self.lock:
            record.pop("pending_operation", None)

    def check_cuda(self, service, operation):
        try:
            inventory = self.inventory()
            item = inventory.get(service, {})
            if service not in GPU_WORKERS or item.get("state") != "running" or not item.get("id"):
                with self.lock:
                    record = self.gpu_checks.pop(service, {})
                linked = operation or record.get("pending_operation")
                self.store.complete_cuda(service, linked, "rejected", "GPU worker is not running")
                return
            record = self.gpu_record(service, item)
            with self.lock:
                linked = record.get("pending_operation")
                self.containers[service] = item
            if operation or linked:
                operation = linked or operation
                if not linked:
                    self.defer_gpu_check(service, record, operation, "Automatic GPU/CUDA verification queued")
                self.full_gpu_check(service, inventory, record, operation)
            else:
                with self.cuda_gates(inventory):
                    self.run_cuda_probe(service, item, record)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            with self.lock:
                record = self.gpu_checks.get(service)
            if record:
                self.defer_gpu_check(service, record, operation or record.get("pending_operation"),
                    "GPU verification waiting: " + service_error(exc))
            elif operation:
                self.store.service_progress(operation, "rejected", service_error(exc))
            self.retry_cuda_later()
        finally:
            with self.op_lock:
                self.queued.discard(service)
            self.schedule_cuda()

    def collect(self):
        now = int(time.time())
        stamp = now // 60 * 60
        try:
            inventory = self.inventory()
            inventory_ok = True
        except (OSError, ValueError, subprocess.SubprocessError):
            inventory = {}
            inventory_ok = False
        with self.lock:
            self.containers = inventory
            business = self.business if now - self.business_time <= 180 else None
            beats = dict(self.heartbeats)
            api_received = bool(self.api)
            api = merge_api(self.api)
            self.api.clear()
            visitors = list(self.visitors)
            self.visitors.clear()
            self.active = {key: t for key, t in self.active.items() if now - t <= 300}
            self.active_visitors = {
                key: t for key, t in self.active_visitors.items() if now - t <= 300
            }
            api_fresh = now - self.api_time <= 180
            active = len(self.active) if api_fresh else None
            active_visitors = len(self.active_visitors) if api_fresh else None
        metrics, stats, gpus, host_gpu = self.resources(inventory)
        if inventory_ok:
            self.collect_gpu_checks(inventory)
        metrics.update(
            api_requests=api["requests"] if api_received else None,
            api_5xx=api["server_errors"] if api_received else None,
            api_p95=api["p95_ms"],
            pv=api["pv"] if api_received else None,
            active=active,
            active_visitors=active_visitors,
            api_error_percent=(
                round(100 * api["server_errors"] / api["requests"], 2)
                if api_received and api["requests"]
                else None
            ),
        )
        if business:
            metrics.update(
                {f"jobs_{k}": v for k, v in business.get("jobs", {}).items()}
            )
            metrics["users"] = business.get("users")
            metrics["outbox"] = business.get("outbox")
            for k, v in business.get("queues", {}).items():
                metrics[f"queue_{k}"] = v["queued"]
                metrics[f"processing_{k}"] = v["processing"]
        services = []
        for name in SERVICES:
            v = inventory.get(name, {})
            beat = beats.get(name, {})
            fresh = now - beat.get("at", 0) <= 180 and v.get("id", "!").startswith(
                beat.get("instance", "?")
            )
            gate = name in WORKERS and fresh and beat.get("gate_version") == 1
            marker = self.root / "ipc/gates" / name / "restart.json"
            state = v.get("state", "missing" if inventory_ok else "unknown")
            services.append(
                {
                    "name": name,
                    "state": state,
                    "health": v.get("health"),
                    "restarts": v.get("restarts"),
                    "heartbeat": beat.get("at") if fresh else None,
                    "work_state": beat.get("state") if fresh else None,
                    "busy": self.gate_busy(name) if gate else None,
                    "restart_pending": marker.exists() if name in WORKERS else False,
                    "can_restart": bool(
                        gate and state == "running" and not marker.exists()
                    ),
                    "can_start": name in WORKERS and state in ("exited", "created"),
                    **stats.get(name, {}),
                }
            )
            if name in GPU_WORKERS:
                services[-1]["gpu_check"] = self.gpu_view(name, v)
                services[-1]["can_check_cuda"] = bool(
                    state == "running" and self.gate_confirmed(name, v) and not marker.exists()
                )
        if self.web_url:
            # Probe configured loopback only; bypass any host proxy environment.
            try:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(self.web_url, timeout=3) as response:
                    web_ok = response.status == 200
            except Exception:
                web_ok = False
        else:
            web_ok = None
        # Dev Vite is not a Docker service.
        if "frontend" not in inventory:
            frontend = next(v for v in services if v["name"] == "frontend")
            frontend.update(
                state=(
                    "running" if web_ok else "unknown" if web_ok is None else "missing"
                ),
                health="healthy" if web_ok else None,
            )
        elif web_ok is not None:
            frontend = next(v for v in services if v["name"] == "frontend")
            frontend["health"] = "healthy" if web_ok else "unhealthy"
        snapshot = {
            "ts": stamp,
            "metrics": metrics,
            "api": api,
            "services": services,
            "gpus": gpus,
            "host_gpu": host_gpu if gpus or any(name in inventory for name in GPU_WORKERS) else None,
            "business": (
                {
                    k: v
                    for k, v in business.items()
                    if k not in ("service", "instance", "kind")
                }
                if business
                else None
            ),
            "api_fresh": api_fresh,
            "inventory_ok": inventory_ok,
            "web_ok": web_ok,
            "data_timestamp": self.data_timestamp,
        }
        self.store.save_sample(stamp, {"metrics": metrics, "api": api}, visitors)
        self.evaluate(snapshot, beats, now)
        with self.lock:
            self.latest = snapshot
        for name in WORKERS:
            marker = self.root / "ipc/gates" / name / "restart.json"
            if marker.exists() and name not in self.reconcile_attempted:
                with self.op_lock:
                    already_queued = name in self.queued
                if not already_queued:
                    self.reconcile_attempted.add(name)
                    try:
                        self.enqueue(
                            json.loads(marker.read_text())["operation"],
                            name,
                            reconcile=True,
                        )
                    except (OSError, KeyError, ValueError):
                        pass
            elif not marker.exists():
                self.reconcile_attempted.discard(name)
        if inventory_ok:
            self.schedule_cuda()

    def evaluate(self, sample, beats, now):
        cfg = self.store.settings()
        metrics = sample["metrics"]
        business = sample["business"]
        inventory_ok = sample["inventory_ok"]
        self.misses["inventory"] = 0 if inventory_ok else self.misses["inventory"] + 1
        self.store.alert("inventory", "critical", "Docker inventory unavailable",
                         self.misses["inventory"] >= cfg["service_misses"], now)
        host_gpu = sample.get("host_gpu")
        self.store.alert(
            "gpu:host", "critical",
            "Host GPU unavailable" + (": " + host_gpu["error"] if host_gpu and host_gpu["error"] else ""),
            None if host_gpu is None else not host_gpu["ok"], now,
        )
        for v in sample["services"]:
            if v["name"] not in GPU_WORKERS:
                continue
            check = v.get("gpu_check", {})
            for kind, label in (("visibility", "GPU visibility"), ("cuda", "CUDA verification")):
                result = check.get(kind)
                self.store.alert(
                    f"gpu:{kind}:{v['name']}", "critical",
                    f"{label}: {v['name']}" + (": " + result["error"] if result and result["error"] else ""),
                    None if result is None else not result["ok"], now,
                )
        for v in sample["services"]:
            name = v["name"]
            unknown = v["state"] == "unknown" or not sample["inventory_ok"]
            if name == "frontend" and sample["web_ok"] is not None:
                unknown = False
            bad = (
                v["state"] != "running"
                or v["health"] == "unhealthy"
                or (name in WORKERS and not v["heartbeat"])
                or (name == "frontend" and sample["web_ok"] is False)
                or (name == "postgres" and business is not None and not business.get("db_ok"))
                or (name == "redis" and business is not None and not business.get("redis_ok"))
            )
            if not unknown:
                self.misses[name] = self.misses[name] + 1 if bad else 0
            self.store.alert(
                "service:" + name,
                "critical",
                "Service unavailable: " + name,
                None if unknown else self.misses[name] >= cfg["service_misses"],
                now,
            )
        for name in ("data", "docker", "monitor"):
            value = metrics.get(f"disk_{name}_percent")
            self.store.alert(
                "disk:" + name,
                (
                    "critical"
                    if value is not None and value >= cfg["disk_critical"]
                    else "warning"
                ),
                "Disk capacity: " + name,
                None if value is None else value >= cfg["disk_warning"],
                now,
            )
        total = metrics.get("api_requests")
        errors = metrics.get("api_5xx")
        if total is not None:
            self.bad_api = (
                self.bad_api + 1
                if total >= cfg["api_min_requests"]
                and errors * 100 / total > cfg["api_error_percent"]
                else 0
            )
        self.store.alert(
            "api_errors",
            "warning",
            "High API server error rate",
            None if total is None else self.bad_api >= cfg["api_minutes"],
            now,
        )
        self.store.alert(
            "cancel_timeout",
            "warning",
            "Cancellation not confirmed after five minutes",
            (
                None
                if business is None or not business.get("db_ok")
                else bool(business.get("cancellation_overdue"))
            ),
            now,
        )
        for queue, name in [
            ("dispatch", "dispatcher"),
            ("result", "backend-worker"),
            *[
                (k, "worker-" + k.replace("_", "-"))
                for k in (
                    "surfgen",
                    "ecloudgen",
                    "delete",
                    "epso",
                    "tarpass",
                    "protein_preparation",
                )
            ],
        ]:
            item = (business or {}).get("queues", {}).get(queue)
            beat = beats.get(name, {})
            if item is None or now - beat.get("at", 0) > 180:
                self.store.alert(
                    "queue:" + queue,
                    "warning",
                    "Queue not progressing: " + queue,
                    None,
                    now,
                )
                continue
            signature = (beat.get("instance"), beat.get("progress"))
            stalled = (
                item["queued"] > 0
                and item["processing"] == 0
                and beat.get("state") == "idle"
            )
            old, since = self.queue_wait.get(queue, (None, now))
            if not stalled or old != signature:
                since = now
            self.queue_wait[queue] = (signature, since)
            self.store.alert(
                "queue:" + queue,
                "warning",
                "Queue not progressing: " + queue,
                stalled and now - since >= cfg["queue_minutes"] * 60,
                now,
            )

    def enqueue(self, operation, service, reconcile=False):
        with self.op_lock:
            if service in self.queued:
                if not reconcile:
                    self.store.service_progress(
                        operation, "rejected", "Another operation is in progress"
                    )
                return
            self.queued.add(service)
        self.control.submit(self.operate, operation, service)

    def operate(self, operation, service):
        directory = self.root / "ipc/gates" / service
        marker = directory / "restart.json"
        try:
            rows = self.store.query("SELECT * FROM operations WHERE id=?", (operation,))
            if not rows:
                return
            row = rows[0]
            committed = marker.exists()
            if committed and json.loads(marker.read_text())["operation"] != operation:
                self.store.service_progress(operation, "rejected", "Another restart is pending")
                return
            self.store.service_progress(operation, "running", "Waiting for service to be idle")
            with (directory / "intent.lock").open("r+") as intent, (
                directory / "work.lock"
            ).open("r+") as gate:
                fcntl.flock(intent, fcntl.LOCK_EX | fcntl.LOCK_NB)
                deadline = time.monotonic() + DRAIN_TIMEOUT
                while True:
                    try:
                        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            self.store.service_progress(
                                operation, "rejected", "Service is busy; no restart was performed"
                            )
                            return
                        time.sleep(0.25)
                self.store.service_progress(operation, "running", "Service is idle; maintenance lock acquired")
                item = self.inventory().get(service, {})
                if not item.get("id"):
                    raise ValueError("Service missing or ambiguous")
                cid = item["id"]
                starting = row["action"] == "start_service"
                already_restarted = False
                if committed:
                    saved = json.loads(marker.read_text())
                    if saved["container"] != cid:
                        raise ValueError("Container changed; local administrator must reconcile")
                    already_restarted = (item["state"] == "running" and item["started"] != saved["started"])
                elif starting:
                    if item["state"] not in ("exited", "created"):
                        raise ValueError("Service is not stopped")
                else:
                    beat = self.heartbeats.get(service, {})
                    if (
                        item["state"] != "running"
                        or beat.get("gate_version") != 1
                        or time.time() - beat.get("at", 0) > 180
                        or not cid.startswith(beat.get("instance", "!"))
                    ):
                        raise ValueError("Fresh maintenance-capable worker heartbeat required")
                    with self.lock:
                        self.gate_capable[service] = cid
                    atomic_json(marker, {"operation": operation, "container": cid, "started": item["started"]})
                if not already_restarted:
                    with self.lock:
                        self.heartbeats.pop(service, None)
                    if not starting and item["state"] == "running":
                        self.store.service_progress(operation, "running", "Stopping container")
                        docker("stop", "--time", "30", cid, timeout=45)
                        self.store.service_progress(operation, "running", "Container stopped")
                    elif item["state"] not in ("exited", "created"):
                        raise ValueError("Unexpected container state")
                    self.store.service_progress(operation, "running", "Starting container")
                    docker("start", cid, timeout=30)
                inventory = self.inventory()
                check = inventory.get(service, {})
                if (check.get("id") != cid or check.get("state") != "running"
                        or (not starting and not already_restarted and check.get("started") == item.get("started"))):
                    raise ValueError("Container start/restart not confirmed")
                self.store.service_progress(operation, "running", "Container started" if starting else "Container restarted successfully")
                with self.lock:
                    self.containers[service] = check
                if service in GPU_WORKERS and not starting:
                    record = self.gpu_record(service, check)
                    self.defer_gpu_check(service, record, operation, "Automatic GPU/CUDA verification queued")
                if marker.exists():
                    marker.unlink()
                if service in GPU_WORKERS and not starting:
                    with self.op_lock:
                        other_operations = self.queued - {service}
                        self.cuda_retry_at = 0
                    with self.lock:
                        earlier_pending = any(name != service and item.get("pending_operation")
                                              for name, item in self.gpu_checks.items())
                    # Other requested restarts take priority over deferred verification.
                    if not other_operations and not earlier_pending:
                        self.full_gpu_check(service, inventory, record, operation, held_service=service)
                else:
                    self.store.service_progress(operation, "succeeded", "Service start confirmed" if starting else "Restart confirmed")
        except (OSError, ValueError, subprocess.SubprocessError, KeyError) as exc:
            self.store.service_progress(
                operation, "uncertain" if marker.exists() else "rejected",
                ("Restart outcome unconfirmed; maintenance retained: " if marker.exists() else "Service operation failed: ") + service_error(exc),
            )
        finally:
            with self.op_lock:
                self.queued.discard(service)
            self.schedule_cuda()

    def rpc(self, request):
        action = request.get("action")
        if action == "overview":
            with self.lock:
                snapshot = self.latest or None
                if snapshot and snapshot["inventory_ok"]:
                    # New checks may finish between minute samples. Expose just
                    # their cached results immediately, without taking another sample.
                    snapshot = {**snapshot, "services": [
                        {**v, "gpu_check": self.gpu_view(v["name"], self.containers.get(v["name"], {}))}
                        if v["name"] in GPU_WORKERS else v
                        for v in snapshot["services"]
                    ]}
                return {
                    "enabled": True,
                    "snapshot": snapshot,
                    "server_time": int(time.time()),
                }
        if action == "series":
            return self.store.series(max(1, min(336, int(request.get("hours", 24)))))
        if action == "alerts":
            return self.store.query(
                "SELECT * FROM alerts ORDER BY recovered IS NOT NULL, opened DESC LIMIT 300"
            )
        if action == "operations":
            return self.store.query(
                "SELECT * FROM operations ORDER BY created DESC LIMIT 200"
            )
        if action == "operation":
            rows = self.store.query("SELECT * FROM operations WHERE id=?", (str(uuid.UUID(request["id"])),))
            return rows[0] if rows else None
        if action == "settings":
            return self.store.settings()
        if action == "save_settings":
            return self.store.save_settings(request["values"])
        if action == "ack":
            self.store.execute(
                "UPDATE alerts SET acknowledged=COALESCE(acknowledged,?),actor=COALESCE(actor,?) WHERE id=?",
                (
                    int(time.time()),
                    str(uuid.UUID(request["actor"])),
                    str(uuid.UUID(request["id"])),
                ),
            )
            return True
        if action == "begin":
            row, created = self.store.begin(request)
            if created and row["action"] == "check_cuda_service":
                self.enqueue_cuda(row["target"], row["id"])
            elif created and row["action"].endswith("_service"):
                self.enqueue(row["id"], row["target"])
            return {"operation": self.store.query("SELECT * FROM operations WHERE id=?", (row["id"],))[0], "created": created}
        if action == "finish":
            operation = str(uuid.UUID(request["id"]))
            rows = self.store.query(
                "SELECT actor,action FROM operations WHERE id=?", (operation,)
            )
            if (
                not rows
                or not rows[0]["action"].startswith("cancel_")
                or rows[0]["actor"] != request["actor"]
                or request["state"] not in ("succeeded", "rejected", "uncertain")
            ):
                raise ValueError("Invalid operation result")
            self.store.finish(operation, request["state"], request.get("message", ""))
            return True
        raise ValueError("Unknown monitoring action")


class AdminHandler(socketserver.StreamRequestHandler):
    def dispatch(self, data):
        return self.server.monitor.rpc(data)

    def handle(self):
        self.request.settimeout(3)
        try:
            data = json.loads(self.rfile.readline(16384))
            response = {"ok": True, "data": self.dispatch(data)}
        except (ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, OSError) as exc:
            response = {
                "ok": False,
                "error": (
                    str(exc)[:300]
                    if isinstance(exc, ValueError)
                    else "Monitoring request unavailable"
                ),
            }
        try:
            self.wfile.write(
                json.dumps(response, separators=(",", ":")).encode() + b"\n"
            )
        except OSError:
            pass


class AdminServer(socketserver.UnixStreamServer):
    request_queue_size = 16


class BusinessHandler(AdminHandler):
    """Only cancellation audit receipts belong to the business API socket."""

    def dispatch(self, data):
        action = data.get("action")
        if action == "begin":
            if data.get("operation") not in ("cancel_job", "cancel_workflow"):
                raise ValueError("Business cancellation operations only")
        elif action != "finish":
            raise ValueError("Business monitoring action not allowed")
        return super().dispatch(data)


class WebHandler(AdminHandler):
    """The unprivileged Web service may manage monitoring and allowlisted workers.

    Job/workflow cancellation and its audit completion stay with the business API.
    """

    def dispatch(self, data):
        action = data.get("action")
        if action == "begin":
            if data.get("operation") not in ("start_service", "restart_service", "check_cuda_service"):
                raise ValueError("Service operations only")
        elif action not in ("overview", "series", "alerts", "operations", "operation", "settings", "save_settings", "ack"):
            raise ValueError("Monitoring action not allowed")
        return super().dispatch(data)


def serve(monitor, web_group=None):
    admin_path = monitor.root / "ipc/admin/admin.sock"
    ingest_path = monitor.root / "ipc/ingest/metrics.sock"
    for path in (admin_path, ingest_path):
        path.unlink(missing_ok=True)
    server = AdminServer(str(admin_path), BusinessHandler)
    server.monitor = monitor
    ingest = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    ingest.bind(str(ingest_path))
    ingest.settimeout(1)
    admin_path.chmod(0o600)
    ingest_path.chmod(0o600)
    web_server = None
    web_path = monitor.root / "web-rpc/monitor.sock"
    if web_group is not None:
        prepare(monitor.root, web_group)
        web_path.unlink(missing_ok=True)
        web_server = AdminServer(str(web_path), WebHandler)
        web_server.monitor = monitor
        os.chown(web_path, 0, web_group)
        web_path.chmod(0o660)

    def receive():
        while not monitor.stop.is_set():
            try:
                monitor.ingest(json.loads(ingest.recv(120001)))
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                pass

    threading.Thread(target=server.serve_forever, daemon=True).start()
    if web_server is not None:
        threading.Thread(target=web_server.serve_forever, daemon=True).start()
    threading.Thread(target=receive, daemon=True).start()
    try:
        # A bounded, single sampler: no overlapping collection cycles.
        failed = False
        while not monitor.stop.is_set():
            start = time.monotonic()
            try:
                monitor.collect()
                if failed:
                    logging.info("Monitoring sampling recovered")
                failed = False
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                sqlite3.Error,
                subprocess.SubprocessError,
            ) as exc:
                if not failed:
                    logging.warning(
                        "Monitoring sampling failed: %s", type(exc).__name__
                    )
                failed = True
            monitor.stop.wait(max(0, 60 - (time.monotonic() - start)))
    finally:
        monitor.stop.set()
        server.shutdown()
        server.server_close()
        if web_server is not None:
            web_server.shutdown()
            web_server.server_close()
            web_path.unlink(missing_ok=True)
        ingest.close()
        monitor.cancel_cuda_timer()
        monitor.control.shutdown(wait=True)
        for path in (admin_path, ingest_path):
            path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--web-url", default="http://127.0.0.1:18001/genova/")
    parser.add_argument("--prepare", action="store_true")
    parser.add_argument("--web-group", help="Group allowed to access the dedicated Web RPC socket")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project):
        parser.error("Invalid Compose project")
    if args.web_url and not re.fullmatch(
        r"http://127\.0\.0\.1:[0-9]{1,5}/genova/", args.web_url
    ):
        parser.error("Probe must be the local Genova URL")
    web_group = grp.getgrnam(args.web_group).gr_gid if args.web_group else None
    if args.prepare:
        prepare(args.root, web_group)
        return
    monitor = Monitor(args.root, args.project, args.web_url)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: monitor.stop.set())
    serve(monitor, web_group)


if __name__ == "__main__":
    main()
