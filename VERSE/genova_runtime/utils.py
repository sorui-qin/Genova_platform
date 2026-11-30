import shlex
import os
import signal
import subprocess
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def command_to_string(cmd: List[str]) -> str:
    return " ".join(shlex.quote(part) for part in cmd)


def _terminate_group(process):
    """The group can outlive its leader; wait for the group, not just Popen.wait()."""
    def send(sig):
        try:
            os.killpg(process.pid, sig)
            return True
        except ProcessLookupError:
            return False

    def alive():
        process.poll()
        if not send(0):
            return False
        # A zombie holds no execution resources; Docker's init reaps it.
        for stat in Path('/proc').glob('[0-9]*/stat'):
            try:
                fields = stat.read_text().rsplit(')', 1)[1].split()
                if int(fields[2]) == process.pid and fields[0] not in {'Z', 'X'}:
                    return True
            except (OSError, IndexError, ValueError):
                continue
        return False

    if send(signal.SIGTERM):
        deadline = time.monotonic() + 10
        while alive() and time.monotonic() < deadline:
            time.sleep(0.1)
        if alive():
            send(signal.SIGKILL)
            while alive():
                time.sleep(0.1)
    process.wait()


@contextmanager
def managed_process(cmd, **kwargs):
    # Nested model tools stay in this session, including commands with their own timeout.
    with tempfile.TemporaryDirectory(prefix='genova-execution-') as scratch:
        env = {**os.environ, **(kwargs.pop('env', None) or {}),
               'GENOVA_MANAGED_GROUP': '1', 'TMPDIR': scratch}
        process = subprocess.Popen(cmd, start_new_session=True, env=env, **kwargs)
        try:
            yield process
        finally:
            try:
                if process.stdin and not process.stdin.closed:
                    process.stdin.close()
            finally:
                _terminate_group(process)


def run_subprocess(cmd: List[str], cwd: Path, dry_run: bool, pass_fds=(), timeout=None, env=None, log_path=None) -> Dict[str, str]:
    cmd_str = command_to_string(cmd)
    if dry_run:
        return {
            "command": cmd_str,
            "stdout": "",
            "stderr": "",
            "returncode": 0,
            "dry_run": True,
        }

    if timeout is None:
        proc = subprocess.run(cmd, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
            capture_output=True, check=False, pass_fds=pass_fds, env=env)
    else:
        managed = os.environ.get('GENOVA_MANAGED_GROUP') == '1'
        process = subprocess.Popen(cmd, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=pass_fds, env=env, start_new_session=not managed)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            if managed:
                # The supervisor reaps the entire group when this child reports failure.
                process.terminate()
            else:
                os.killpg(process.pid, signal.SIGTERM)
            try:
                stdout, stderr = process.communicate(timeout=10)
            except subprocess.TimeoutExpired as error:
                if managed:
                    process.kill()
                    process.wait()
                    stdout = (error.output or b'').decode('utf-8', 'replace')
                    stderr = (error.stderr or b'').decode('utf-8', 'replace')
                    process.stdout.close()
                    process.stderr.close()
                else:
                    _terminate_group(process)
                    stdout, stderr = process.communicate()
            if log_path:
                Path(log_path).write_text(stdout + "\nSTDERR:\n" + stderr)
            raise subprocess.TimeoutExpired(cmd, timeout, output=stdout, stderr=stderr)
        proc = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
    if log_path:
        Path(log_path).write_text(proc.stdout + "\nSTDERR:\n" + proc.stderr)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Command failed ({proc.returncode}): {cmd_str}\n"
            f"STDOUT:\n{proc.stdout[-4000:]}\n"
            f"STDERR:\n{proc.stderr[-4000:]}"
        )

    return {
        "command": cmd_str,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "returncode": proc.returncode,
        "dry_run": False,
    }
