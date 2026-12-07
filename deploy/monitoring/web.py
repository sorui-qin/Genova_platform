#!/usr/bin/env python3
"""Private administrator website; no Docker access or dependency on Genova's database."""

import argparse
import getpass
import grp
import hashlib
import http.client
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit


API = "/monitor-api/"
COOKIE = "genova_monitor_session"
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 16
MAX_BODY = 16384
MAX_RESPONSE = 8_000_000
PASSWORD_ROUNDS = 600_000
TAILNET = ipaddress.IPv4Network("100.64.0.0/10")


class ApiError(Exception):
    def __init__(self, status, code, detail):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ROUNDS).hex()


def atomic_file(path, contents, mode, uid, gid):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), mode)
            os.fchown(stream.fileno(), uid, gid)
            stream.write(contents.encode())
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def account_path(root):
    return root / "web-auth/account.json"


def load_account(root):
    return json.loads(account_path(root).read_text())


def write_account(root, account, password, group):
    salt = secrets.token_bytes(16)
    account = {**account, "salt": salt.hex(), "hash": password_hash(password, salt)}
    atomic_file(account_path(root), json.dumps(account), 0o640, 0, group)


def provision_business_credential(root, account):
    # The existing root-only admin directory is mounted only into backend-api.
    # systemd supplies the same credential to the unprivileged Web process.
    path = root / "ipc/admin/business-auth.json"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chown(path.parent, 0, 0)
    path.parent.chmod(0o700)
    actor = str(uuid.UUID(account["id"]))
    try:
        existing = json.loads(path.read_text())
        key = existing["key"]
        if existing["actor_id"] == actor and isinstance(key, str) and re.fullmatch(r"[0-9a-f]{64}", key):
            os.chown(path, 0, 0)
            path.chmod(0o600)
            return
    except (OSError, ValueError, KeyError, TypeError):
        pass
    credential = {"actor_id": actor, "key": secrets.token_hex(32)}
    atomic_file(path, json.dumps(credential), 0o600, 0, 0)


def configure_account(root, email, reset, group, owner_uid, owner_gid):
    if os.geteuid() != 0:
        raise SystemExit("Administrator account setup requires sudo.")
    directory = account_path(root).parent
    directory.mkdir(exist_ok=True)
    os.chown(directory, 0, group)
    directory.chmod(0o750)
    initial = root / "first-login.txt"
    if reset:
        account = load_account(root)
        password = getpass.getpass("New monitoring password (8-128 characters): ")
        if not 8 <= len(password) <= 128:
            raise SystemExit("Password must contain 8-128 characters.")
        if password != getpass.getpass("Repeat password: "):
            raise SystemExit("Passwords do not match.")
        write_account(root, account, password, group)
        provision_business_credential(root, account)
        initial.unlink(missing_ok=True)
        print("Password updated. Restart the monitoring Web service to invalidate old sessions.")
        return
    email = email.strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+", email) or len(email) > 254:
        raise SystemExit("Invalid administrator email.")
    if account_path(root).exists():
        account = load_account(root)
        if account["email"] != email:
            raise SystemExit("A different monitoring administrator already exists.")
        os.chown(account_path(root), 0, group)
        account_path(root).chmod(0o640)
        provision_business_credential(root, account)
        print("Existing monitoring administrator preserved.")
        return
    password = secrets.token_urlsafe(24)
    atomic_file(initial, f"{email}\n{password}\n", 0o600, owner_uid, owner_gid)
    account = {"email": email, "id": str(uuid.uuid4())}
    write_account(root, account, password, group)
    provision_business_credential(root, account)
    print(f"Initial login information saved to {initial} (owner-readable only).")


@dataclass
class Session:
    expires_at: float


class Accounts:
    def __init__(self, account):
        self.account = account
        self.sessions = {}
        self.failures = []
        self.lock = threading.RLock()

    def prune(self):
        now = time.time()
        self.sessions = {key: value for key, value in self.sessions.items() if value.expires_at > now}

    def login(self, email, password):
        # One fixed administrator; serialize password checks and bound failed attempts.
        with self.lock:
            now = time.time()
            self.failures = [stamp for stamp in self.failures if now - stamp < 300]
            if len(self.failures) >= 10:
                raise ApiError(429, "rate_limited", "Too many attempts; try again in five minutes")
            valid = secrets.compare_digest(
                password_hash(password, bytes.fromhex(self.account["salt"])), self.account["hash"]
            )
            if not valid or email.strip().lower() != self.account["email"]:
                self.failures.append(now)
                raise ApiError(401, "invalid_credentials", "Invalid email or monitoring password")
            self.failures.clear()
            self.prune()
            while len(self.sessions) >= MAX_SESSIONS:
                self.sessions.pop(next(iter(self.sessions)))
            token = secrets.token_urlsafe(32)
            session = Session(now + SESSION_SECONDS)
            self.sessions[token] = session
            return token, session

    def get(self, token):
        with self.lock:
            self.prune()
            return self.sessions.get(token)

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)

    def public(self, session):
        if not session:
            return {"authenticated": False}
        with self.lock:
            return {
                "authenticated": True,
                "email": self.account["email"], "actor_id": self.account["id"],
                "expires_at": int(session.expires_at),
            }


class BusinessAPI:
    """Only the private task-management routes use the local service credential."""

    def __init__(self, credential_path, actor_id, port=18000):
        self.credential_path = credential_path
        self.actor_id = actor_id
        self.port = port

    def credential(self):
        try:
            if self.credential_path is None:
                raise ValueError
            credential = json.loads(self.credential_path.read_text())
            key = credential["key"]
            if credential["actor_id"] != self.actor_id or not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
                raise ValueError
            return key
        except (OSError, ValueError, KeyError, TypeError):
            raise ApiError(503, "business_authorization_unavailable", "Monitoring authorization is unavailable") from None

    def request(self, method, path, data=None):
        key = self.credential()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        headers = {"Accept": "application/json", "User-Agent": "Genova-Monitor", "Authorization": f"GenovaMonitor {key}"}
        body = None
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        try:
            conn.request(method, "/internal/genova-monitor" + path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if response.status in (401, 403):
                raise ApiError(503, "business_authorization_unavailable", "Monitoring authorization is unavailable")
            if len(raw) > MAX_RESPONSE:
                raise ApiError(503, "business_unavailable", "Genova API or database unavailable")
            try:
                result = json.loads(raw)
            except ValueError:
                raise ApiError(503, "business_unavailable", "Invalid response from Genova API") from None
            detail = result.get("detail") if isinstance(result, dict) else None
            if (response.status == 503 and detail == "Monitoring service not configured") or (
                method == "GET" and (response.status == 405 or (response.status == 404 and detail == "Not Found"))
            ):
                raise ApiError(503, "business_authorization_unavailable", "Monitoring authorization is unavailable")
            if response.status >= 500:
                raise ApiError(503, "business_unavailable", "Genova API or database unavailable")
            if response.status != 200:
                raise ApiError(response.status, "business_request_failed", detail[:300] if isinstance(detail, str) else "Genova request failed")
            return result
        except (OSError, http.client.HTTPException):
            raise ApiError(503, "business_unavailable", "Genova API or database unavailable") from None
        finally:
            conn.close()

    def tasks(self, params):
        return self.request("GET", "/tasks?" + urlencode(params))

    def task_failures(self, job_id):
        return self.request("GET", f"/tasks/{job_id}/failures")

    def failure_logs(self, job_id, task_id):
        return self.request("GET", f"/tasks/{job_id}/failures/{task_id}/logs")

    def cancel(self, operation):
        return self.request("POST", "/operations", operation)


def monitor_rpc(root, action, **data):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(4)
            client.connect(str(root / "web-rpc/monitor.sock"))
            client.sendall(json.dumps({"action": action, **data}).encode() + b"\n")
            with client.makefile("rb") as stream:
                response = json.loads(stream.readline(MAX_RESPONSE))
    except (OSError, ValueError, EOFError):
        raise ApiError(503, "collector_unavailable", "Monitoring collector unavailable") from None
    if not response.get("ok"):
        raise ApiError(400, "monitor_request_failed", response.get("error", "Monitoring request failed"))
    return response.get("data")


def credentials(data):
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str) or not 1 <= len(email) <= 254 or not 1 <= len(password) <= 128:
        raise ApiError(400, "invalid_credentials", "Enter a valid email and password")
    return email, password


def integer(value, low, high):
    try:
        result = int(value)
        if not low <= result <= high:
            raise ValueError
        return result
    except (ValueError, TypeError):
        raise ApiError(400, "invalid_request", "Invalid number") from None


def operation_payload(data):
    try:
        operation = data["operation"]
        target = data["target"]
        if not isinstance(target, str) or not 1 <= len(target) <= 80:
            raise ValueError
        reason = data.get("reason")
        if operation in ("restart_service", "check_cuda_service"):
            if not reason:
                reason = "Manual safe restart" if operation == "restart_service" else "Manual CUDA verification"
        elif data.get("confirmed") is not True:
            raise ValueError
        if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 300:
            raise ValueError
        if operation in ("cancel_job", "cancel_workflow"):
            target = str(uuid.UUID(target))
        elif operation not in ("start_service", "restart_service", "check_cuda_service"):
            raise ValueError
        return {"id": str(uuid.UUID(data["id"])), "operation": operation, "target": target, "reason": reason.strip(), "confirmed": True}
    except (KeyError, ValueError, TypeError, AttributeError):
        raise ApiError(400, "invalid_request", "Confirm the operation and enter a reason") from None


class MonitorWeb:
    def __init__(self, root, static_dir, account, business=None):
        self.root, self.static_dir = root, static_dir
        self.accounts = Accounts(account)
        credential_dir = os.environ.get("CREDENTIALS_DIRECTORY")
        credential_path = Path(credential_dir) / "business-auth.json" if credential_dir else None
        self.business = business or BusinessAPI(credential_path, account["id"])
        self.slots = threading.BoundedSemaphore(8)

    def rpc(self, action, **data):
        return monitor_rpc(self.root, action, **data)

    def api(self, method, path, query, data):
        actor = self.accounts.account["id"]
        if method == "GET":
            if path == "tasks":
                params = {
                    "email": query.get("email", "")[:254], "status": query.get("status", "all")[:32],
                    "limit": integer(query.get("limit", "100"), 1, 200),
                    "offset": integer(query.get("offset", "0"), 0, 1_000_000_000),
                }
                return self.business.tasks(params)
            match = re.fullmatch(r"tasks/([0-9a-fA-F-]{36})/failures", path)
            if match:
                return self.business.task_failures(str(uuid.UUID(match.group(1))))
            match = re.fullmatch(r"tasks/([0-9a-fA-F-]{36})/failures/([0-9a-fA-F-]{36})/logs", path)
            if match:
                return self.business.failure_logs(str(uuid.UUID(match.group(1))), str(uuid.UUID(match.group(2))))
            if path == "series":
                return self.rpc("series", hours=integer(query.get("hours", "24"), 1, 336))
            if re.fullmatch(r"operations/[0-9a-fA-F-]{36}", path):
                result = self.rpc("operation", id=str(uuid.UUID(path.split("/")[1])))
                if result is None:
                    raise ApiError(404, "not_found", "Operation not found")
                return result
            if path in ("overview", "alerts", "operations", "settings"):
                if path == "overview":
                    try:
                        return self.rpc(path)
                    except ApiError:
                        return {"enabled": True, "unavailable": True, "snapshot": None}
                return self.rpc(path)
        if method == "POST":
            if path == "operations":
                operation = operation_payload(data)
                if operation["operation"].startswith("cancel_"):
                    return self.business.cancel(operation)
                return self.rpc("begin", **operation, actor=actor)["operation"]
            if re.fullmatch(r"alerts/[0-9a-fA-F-]{36}/ack", path):
                return self.rpc("ack", id=str(uuid.UUID(path.split("/")[1])), actor=actor)
        if method == "PUT" and path == "settings":
            return self.rpc("save_settings", values=data)
        raise ApiError(404, "not_found", "Not found")


class Handler(BaseHTTPRequestHandler):
    server_version = "Genova-Monitor"
    sys_version = ""

    def log_message(self, *_):
        pass  # Polling, account names and request bodies must not generate access logs.

    def respond(self, status, body, content_type="application/json; charset=utf-8", cookie=None, cache="no-store"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        if cookie is not None:
            expiry = SESSION_SECONDS if cookie else 0
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path={API}; HttpOnly; SameSite=Strict; Max-Age={expiry}")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json_response(self, status, data, cookie=None):
        self.respond(status, json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), cookie=cookie)

    def body(self):
        size = integer(self.headers.get("Content-Length", "0"), 0, MAX_BODY)
        if self.headers.get("Transfer-Encoding") or (size and self.headers.get_content_type() != "application/json"):
            raise ApiError(400, "invalid_request", "JSON request required")
        data = json.loads(self.rfile.read(size)) if size else {}
        if not isinstance(data, dict):
            raise ApiError(400, "invalid_request", "JSON object required")
        return data

    def session_token(self):
        try:
            cookies = SimpleCookie(self.headers.get("Cookie", ""))
            return cookies[COOKIE].value if COOKIE in cookies else ""
        except CookieError:
            return ""

    def dispatch(self):
        host = self.headers.get("Host", "").lower()
        if host not in self.server.allowed_hosts:
            raise ApiError(403, "invalid_origin", "Host not allowed")
        if len(self.path) > 2048:
            raise ApiError(400, "invalid_request", "Request path too long")
        url = urlsplit(self.path)
        app = self.server.app
        if not url.path.startswith(API):
            if self.command not in ("GET", "HEAD"):
                raise ApiError(405, "not_allowed", "Method not allowed")
            if url.path == "/":
                file = app.static_dir / "index.html"
                cache = "no-store"
            elif re.fullmatch(r"/assets/[A-Za-z0-9_.-]+\.(js|css|svg|png|woff2)", url.path):
                file = app.static_dir / url.path[1:]
                cache = "public, max-age=31536000, immutable"
            else:
                raise ApiError(404, "not_found", "Not found")
            if not file.is_file():
                raise ApiError(404, "not_found", "Not found")
            self.respond(200, file.read_bytes(), mimetypes.guess_type(file)[0] or "application/octet-stream", cache=cache)
            return
        if self.headers.get("X-Genova-Monitor") != "1":
            raise ApiError(403, "invalid_origin", "Same-origin request required")
        if self.command in ("POST", "PUT") and self.headers.get("Origin") != f"http://{host}":
            raise ApiError(403, "invalid_origin", "Same-origin request required")
        path = url.path[len(API):]
        token = self.session_token()
        session = app.accounts.get(token)
        if self.command == "GET" and path == "session":
            self.json_response(200, app.accounts.public(session))
            return
        if self.command == "POST" and path == "login":
            email, password = credentials(self.body())
            new_token, session = app.accounts.login(email, password)
            app.accounts.logout(token)
            self.json_response(200, app.accounts.public(session), cookie=new_token)
            return
        if self.command == "POST" and path == "logout":
            app.accounts.logout(token)
            self.json_response(200, {"authenticated": False}, cookie="")
            return
        if session is None:
            raise ApiError(401, "monitor_auth_required", "Sign in to the monitoring website")
        query = {key: values[-1] for key, values in parse_qs(url.query, max_num_fields=6, keep_blank_values=True).items()}
        data = self.body() if self.command in ("POST", "PUT") else {}
        self.json_response(200, app.api(self.command, path, query, data))

    def handle_request(self):
        try:
            self.dispatch()
        except ApiError as exc:
            self.json_response(exc.status, {"code": exc.code, "detail": exc.detail})
        except (ValueError, TypeError, KeyError, AttributeError):
            self.json_response(400, {"code": "invalid_request", "detail": "Invalid request"})
        except OSError:
            # A closed or timed-out connection has no client left to notify.
            pass

    do_GET = do_POST = do_PUT = do_HEAD = handle_request


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address, app):
        self.app = app
        self.slots = app.slots
        super().__init__(address, Handler)
        host, port = self.server_address
        self.allowed_hosts = {f"{host}:{port}"}
        if host == "127.0.0.1":
            self.allowed_hosts.add(f"localhost:{port}")

    def server_bind(self):
        if ipaddress.IPv4Address(self.server_address[0]) in TAILNET:
            # Linux permits binding the configured private address before Tailscale
            # brings its interface up after a reboot. Never listen on all addresses.
            self.socket.setsockopt(socket.IPPROTO_IP, getattr(socket, "IP_FREEBIND", 15), 1)
        super().server_bind()

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(8)
        return connection, address

    def verify_request(self, request, address):
        if self.server_address[0] == "127.0.0.1":
            return ipaddress.IPv4Address(address[0]).is_loopback
        return ipaddress.IPv4Address(address[0]) in TAILNET

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Disconnected browsers are routine. Unexpected failures log only their type.
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            logging.warning("Monitoring web request failed: %s", type(error).__name__)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--static-dir", type=Path)
    parser.add_argument("--port", type=int, default=18002)
    parser.add_argument("--tailnet-ip", default="")
    parser.add_argument("--create-account", metavar="EMAIL")
    parser.add_argument("--reset-password", action="store_true")
    parser.add_argument("--owner-uid", type=int, default=0)
    parser.add_argument("--owner-gid", type=int, default=0)
    args = parser.parse_args()
    if args.create_account or args.reset_password:
        configure_account(args.root, args.create_account, args.reset_password,
                          grp.getgrnam("genova-monitor-web").gr_gid, args.owner_uid, args.owner_gid)
        return
    if not args.static_dir or not (args.static_dir / "index.html").is_file():
        parser.error("Monitoring Web bundle is missing")
    if args.tailnet_ip and ipaddress.IPv4Address(args.tailnet_ip) not in TAILNET:
        parser.error("Remote listener must use the Tailscale IPv4 address")
    app = MonitorWeb(args.root, args.static_dir, load_account(args.root))
    local = WebServer(("127.0.0.1", args.port), app)
    remote = WebServer((args.tailnet_ip, args.port), app) if args.tailnet_ip else None
    if remote:
        threading.Thread(target=remote.serve_forever, daemon=True).start()
    print("Monitoring Web service ready", flush=True)
    try:
        local.serve_forever()
    finally:
        if remote:
            remote.shutdown()
            remote.server_close()
        local.server_close()


if __name__ == "__main__":
    main()
