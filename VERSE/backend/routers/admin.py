import json
import os
import re
import secrets
import stat
from contextlib import ExitStack
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend import schemas
from backend.config import settings
from backend.db import get_db
from backend.models import Job, JobTask, User, WorkflowStep, WorkflowRun
from backend.monitoring import admin_rpc, record_page, PAGES
from genova_runtime.monitoring import ENABLED, ROOT, SERVICE


router = APIRouter(prefix="/internal/genova-monitor", include_in_schema=False)

ACTIVE_JOB_STATUSES = {"pending", "running", "queued", "blocked", "cancel_requested"}


def require_monitor_actor(authorization: str | None = Header(default=None)) -> UUID:
    """Only the installed monitoring service can query and cancel other users' tasks."""
    scheme, _, key = (authorization or "").partition(" ")
    if scheme.lower() != "genovamonitor" or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise HTTPException(401, "Monitoring authorization required")
    if not ENABLED or SERVICE != "backend-api":
        raise HTTPException(503, "Monitoring service not configured")
    try:
        credential = json.loads((ROOT / "admin/business-auth.json").read_text())
        actor = UUID(credential["actor_id"])
        expected = credential["key"]
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("Invalid monitoring credential")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise HTTPException(503, "Monitoring service not configured") from None
    if not secrets.compare_digest(key, expected):
        raise HTTPException(401, "Monitoring authorization required")
    return actor


@router.get("/tasks", response_model=schemas.AdminMonitorResponseOut)
def get_admin_monitor(
    email: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _: UUID = Depends(require_monitor_actor),
    db: Session = Depends(get_db),
):
    try:
        return list_monitor_tasks(db, email, status, limit, offset)
    except SQLAlchemyError:
        raise HTTPException(503, "Business database unavailable") from None


def list_monitor_tasks(db: Session, email: str | None, status: str | None, limit: int, offset: int):
    email_filter = (email or "").strip().lower()
    status_filter = (status or "").strip().lower()

    rows_stmt = (
        select(
            Job.id, Job.owner_user_id,
            User.email.label("owner_email"), User.username.label("owner_username"),
            Job.job_type, Job.status, Job.priority,
            func.left(Job.params["job_name"].as_string(), 300).label("job_name"),
            func.left(Job.params["name"].as_string(), 300).label("legacy_name"),
            Job.summary["task_counts"].label("task_counts"),
            Job.is_deleted, Job.deleted_at, Job.created_at, Job.updated_at,
            Job.started_at, Job.finished_at,
        )
        .join(User, User.id == Job.owner_user_id)
    )
    count_stmt = select(func.count()).select_from(Job).join(User, User.id == Job.owner_user_id)

    if email_filter:
        like_value = f"%{email_filter}%"
        rows_stmt = rows_stmt.where(User.email.ilike(like_value))
        count_stmt = count_stmt.where(User.email.ilike(like_value))

    if status_filter == "deleted":
        rows_stmt = rows_stmt.where(Job.is_deleted.is_(True))
        count_stmt = count_stmt.where(Job.is_deleted.is_(True))
    elif status_filter and status_filter != "all":
        rows_stmt = rows_stmt.where(Job.status == status_filter)
        count_stmt = count_stmt.where(Job.status == status_filter)

    rows = db.execute(
        rows_stmt
        .order_by(Job.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).mappings().all()

    memberships = db.execute(select(WorkflowStep.job_id, WorkflowStep.workflow_id).where(
        WorkflowStep.job_id.in_([row["id"] for row in rows])).distinct()).all() if rows else []
    workflow_ids = {}
    for job_id, workflow_id in memberships:
        workflow_ids[job_id] = workflow_id if job_id not in workflow_ids else None
    # Fetch only the fields displayed in the task table. Full job parameters and
    # result summaries can contain large scientific data, unrelated to monitoring.
    items = []
    for row in rows:
        data = dict(row)
        legacy_name = data.pop("legacy_name")
        data["job_name"] = (data["job_name"] or legacy_name or "").strip() or None
        data["task_counts"] = data["task_counts"] or {}
        data["workflow_id"] = workflow_ids.get(data["id"])
        items.append(schemas.AdminMonitorJobOut(**data))

    stats = schemas.AdminMonitorStatsOut(
        current_jobs=db.scalar(
            select(func.count()).select_from(Job).where(Job.status.in_(ACTIVE_JOB_STATUSES), Job.is_deleted.is_(False))
        ) or 0,
        total_jobs=db.scalar(select(func.count()).select_from(Job)) or 0,
        total_users=db.scalar(select(func.count()).select_from(User)) or 0,
    )

    total_matched = db.scalar(count_stmt) or 0
    return schemas.AdminMonitorResponseOut(
        stats=stats,
        total_matched=total_matched,
        items=items,
    )


_EXCEPTION_LINE = re.compile(
    r"^(?:(?:[A-Za-z_]\w*\.)*(?:\w*(?:Error|Exception|Failure)|TimeoutExpired|SystemExit|KeyboardInterrupt)"
    r"|[A-Z][A-Z0-9]+(?:_[A-Z0-9]+)+|ERROR|FATAL):"
)
_COMMAND_EXIT = re.compile(r"Command failed \((-?\d{1,10})\)|returned non-zero exit status (-?\d{1,10})\b", re.I)


def monitor_error_prompt(message: str | None) -> str | None:
    """Extract the recorded exception prompt, not a command, traceback or output dump."""
    from backend.agent.diagnostics import redact

    lines = [line.strip() for line in (message or "").splitlines() if line.strip()]
    if not lines:
        return None
    exceptions = [line for line in lines if _EXCEPTION_LINE.match(line)
                  and not line.startswith(("INPUT_", "OUTPUT_", "COMMAND_", "PAYLOAD_"))]
    prompt = exceptions[-1] if exceptions else lines[0]
    if prompt.lower().startswith(("traceback ", "stdout:", "stderr:", "command:",
                                  "python ", "python3 ", "conda ", "bash ", "sh ", "/", "$", "{", "[")):
        return None
    if re.match(r"File [\"'].*?, line \d+", prompt):
        return None
    # A wrapped subprocess exception may include the full invocation and inputs.
    failure = _COMMAND_EXIT.search(prompt)
    if failure:
        if failure.group(1) is not None:
            prompt = prompt[:failure.end()]
        else:
            prompt = f"{prompt.split(':', 1)[0]}: Command {failure.group(0)}"
    else:
        timeout = re.search(r"\bCommand\b.*?\b(timed out after .+? seconds)\b", prompt, re.I)
        if timeout:
            prompt = f"{prompt.split(':', 1)[0]}: Command {timeout.group(1)}"
    prompt = re.split(r"\s+--[\w-]+(?:[=\s]|$)", prompt, maxsplit=1)[0]
    prompt = re.sub(r"(?i)\b(payload|input[_ ](?:data|parameters)|arguments|sequence|smiles)\s*[:=].*",
                    r"\1: [data omitted]", prompt)
    prompt = re.sub(r"\{.*$", "[data omitted]", prompt)
    prompt = re.sub(r"(?i)(authorization\s*[:=]\s*basic\s+)\S+", r"\1[REDACTED]", prompt)
    prompt = re.sub(r"(?i)((?:api[_-]?key|password|secret|token)[\"']?\s*[:=]\s*)([\"']).*?\2",
                    r"\1[REDACTED]", prompt)
    prompt = redact(prompt)
    prompt = re.sub(r"\[path\]/[\w.@+-]+", "[path]", prompt)
    prompt = re.sub(r"[A-Za-z]:\\[^\s'\";]+", "[path]", prompt)
    prompt = re.sub(r"\b[A-Za-z0-9_-]{64,}\b", "[value omitted]", prompt)
    return prompt[:1200].strip() or None


def monitor_error_kind(prompt: str | None) -> str | None:
    if not prompt:
        return None
    message = prompt.lower()
    if "out of memory" in message or "oomkilled" in message:
        return "out_of_memory"
    if any(marker in message for marker in (
        "no cuda gpus", "cuda is not accessible", "gpu unavailable", "failed to initialize nvml", "cuda_error_no_device",
    )):
        return "gpu_unavailable"
    if any(marker in message for marker in ("timed out", "timeout", "time limit exceeded")):
        return "timeout"
    if any(marker in message for marker in ("filenotfounderror", "no such file or directory")):
        return "file_missing"
    if "queue dispatch failed" in message:
        return "queue_dispatch_failed"
    return None


@router.get("/tasks/{job_id}/failures", response_model=list[schemas.AdminMonitorTaskFailureOut])
def get_monitor_task_failures(
    job_id: UUID,
    _: UUID = Depends(require_monitor_actor),
    db: Session = Depends(get_db),
):
    try:
        if db.scalar(select(Job.id).where(Job.id == job_id)) is None:
            raise HTTPException(404, "Job not found")
        rows = db.execute(select(
            JobTask.id, JobTask.task_code, JobTask.runtime_task,
            JobTask.finished_at, JobTask.updated_at, JobTask.error_message,
            JobTask.output_payload["error_info"]["message"].as_string().label("structured_message"),
        ).where(JobTask.job_id == job_id, JobTask.status == "failed").order_by(
            JobTask.created_at, JobTask.id,
        )).mappings().all()
        failures = []
        for row in rows:
            message = (row["error_message"] or "").strip() or row["structured_message"]
            prompt = monitor_error_prompt(row["error_message"]) or monitor_error_prompt(row["structured_message"])
            exit_match = _COMMAND_EXIT.search(message or "")
            failures.append(schemas.AdminMonitorTaskFailureOut(
                task_id=row["id"], task_code=row["task_code"], runtime_task=row["runtime_task"],
                failed_at=row["finished_at"] or row["updated_at"], error_message=prompt,
                error_recorded=bool(message and message.strip()), error_kind=monitor_error_kind(prompt),
                exit_code=int(exit_match.group(1) or exit_match.group(2)) if exit_match else None,
            ))
        return failures
    except SQLAlchemyError:
        raise HTTPException(503, "Business database unavailable") from None


_FAILURE_LOG_NAMES = ("execution.log", "surface_builder.log", "feature_builder.log")
_FAILURE_LOG_TAIL_BYTES = 32 * 1024
_LOG_ERROR_MARKER = re.compile(
    r"\b(?:error|fatal|fail(?:ed|ure)|timed out|timeout|segmentation fault|out of memory|"
    r"abort(?:ed)?|interrupted|killed|terminated|paus(?:e[ds]?|ing)|suspend(?:ed|ing)?|"
    r"wait(?:ing)? for input|press (?:any key|enter|return)|"
    r"[A-Za-z_][\w.]*(?:Error|Exception))\b|错误|失败|超时|暂停|中断|等待输入", re.I,
)


def read_failure_log_tail(data_root: Path, relative: Path) -> tuple[str, bool] | None:
    """Open only a known regular file beneath the data root, without following links."""
    if relative.is_absolute() or ".." in relative.parts:
        return None
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        with ExitStack() as stack:
            parent = os.open(data_root, directory_flags)
            stack.callback(os.close, parent)
            for part in relative.parts[:-1]:
                parent = os.open(part, directory_flags, dir_fd=parent)
                stack.callback(os.close, parent)
            descriptor = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
            stack.callback(os.close, descriptor)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return None
            offset = max(0, info.st_size - _FAILURE_LOG_TAIL_BYTES)
            os.lseek(descriptor, offset, os.SEEK_SET)
            content = os.read(descriptor, _FAILURE_LOG_TAIL_BYTES)
            if offset:
                content = content.partition(b"\n")[2]
            return content.decode("utf-8", "replace"), bool(offset)
    except (OSError, ValueError):
        return None


def failure_log_lines(content: str) -> list[str]:
    errors = []
    for line in reversed(content.splitlines()):
        # Ignore ordinary output; retain only bounded, redacted error prompts.
        if not _LOG_ERROR_MARKER.search(line):
            continue
        line = line.strip()
        if re.match(r"^(?:raise\b|return\b|assert\b|[\w.]+\s*=|[\w.]+\(|"
                    r"(?:input|output|payload|parameters|command)\s*:)", line, re.I):
            continue
        line = re.sub(r"^\[(ERROR|FATAL|WARNING)\]\s*", r"\1: ", line, flags=re.I)
        prompt = monitor_error_prompt(line)
        if prompt and prompt[:600] not in errors:
            errors.append(prompt[:600])
            if len(errors) == 8:
                break
    return list(reversed(errors))


def monitor_failure_logs(job_id: UUID, output_dir: str | None, error_message: str | None):
    if not output_dir:
        return []
    data_root = settings.data_root
    job_dir = Path("jobs") / str(job_id)
    try:
        task_dir = Path(output_dir).relative_to(data_root / job_dir)
    except ValueError:
        return []
    if ".." in task_dir.parts:
        return []
    # The stored wrapper error names the failed round. Do not enumerate the job tree.
    match = re.search(r"\bround (\d{1,10}) failed\b", error_message or "")
    directories = [Path("rounds") / f"{int(match.group(1)):04d}"] if match else []
    directories.append(Path())
    logs = []
    for directory in directories:
        for name in _FAILURE_LOG_NAMES:
            source = directory / name
            tail = read_failure_log_tail(data_root, job_dir / task_dir / source)
            if tail is not None:
                content, truncated = tail
                logs.append(schemas.AdminMonitorFailureLogOut(
                    source=source.as_posix(), error_lines=failure_log_lines(content), tail_truncated=truncated,
                ))
    return logs


@router.get("/tasks/{job_id}/failures/{task_id}/logs", response_model=list[schemas.AdminMonitorFailureLogOut])
def get_monitor_failure_logs(
    job_id: UUID,
    task_id: UUID,
    _: UUID = Depends(require_monitor_actor),
    db: Session = Depends(get_db),
):
    try:
        row = db.execute(select(
            JobTask.input_payload["output_dir"].as_string().label("output_dir"), JobTask.error_message,
        ).where(JobTask.job_id == job_id, JobTask.id == task_id, JobTask.status == "failed")).mappings().first()
    except SQLAlchemyError:
        raise HTTPException(503, "Business database unavailable") from None
    if row is None:
        raise HTTPException(404, "Failed task not found")
    return monitor_failure_logs(job_id, row["output_dir"], row["error_message"])


# Cancellation retains the business service and audit path, with the monitor's
# independent administrator UUID as the actor.

def rpc(action, **data):
    try:
        return admin_rpc(action, **data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, EOFError) as exc:
        raise HTTPException(503, 'Monitoring service unavailable') from exc


class MonitorOperation(BaseModel):
    id: UUID
    operation: Literal['cancel_job', 'cancel_workflow']
    target: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=300)
    confirmed: Literal[True]


@router.post('/operations')
def perform_operation(payload: MonitorOperation, actor: UUID = Depends(require_monitor_actor), db: Session = Depends(get_db)):
    from backend.services.jobs import cancel_authorized_job
    from backend.services.workflows import cancel_workflow, WorkflowError
    from backend.worker import process_cancellations
    from backend.routers.jobs import _publish_job_event_safely
    data = payload.model_dump(mode='json'); data['actor'] = str(actor)
    try:
        target = UUID(payload.target)
    except ValueError as exc:
        raise HTTPException(422, 'Invalid target') from exc
    result = rpc('begin', **data)
    if not result['created']:
        return result['operation']
    state, message = 'rejected', 'Cancellation failed'
    try:
        if payload.operation == 'cancel_job':
            job = db.get(Job, target)
            if job is None or job.is_deleted:
                raise HTTPException(404, 'Job not found')
            canceled = cancel_authorized_job(db, job)
            db.commit()
            process_cancellations(canceled)
            _publish_job_event_safely(db, target, event='job.updated')
        else:
            run = db.get(WorkflowRun, target)
            if run is None:
                raise HTTPException(404, 'Workflow not found')
            cancel_workflow(db, workflow_id=target, owner_user_id=run.owner_user_id)
            db.commit()
        state, message = 'succeeded', 'Cancellation requested; task status confirms actual stop'
    except WorkflowError as exc:
        db.rollback(); message = exc.message
        raise HTTPException(exc.http_status, exc.message) from exc
    except HTTPException as exc:
        db.rollback(); message = str(exc.detail)
        raise
    except Exception:
        db.rollback(); state, message = 'uncertain', 'Cancellation outcome not confirmed'
        raise
    finally:
        try:
            admin_rpc('finish', id=str(payload.id), actor=str(actor), state=state, message=message)
        except (OSError, ValueError, EOFError):
            pass  # Existing audit entry remains pending/uncertain, not falsely successful.
    return {**result['operation'], 'state': state, 'message': message}


telemetry_router = APIRouter(prefix='/telemetry', tags=['telemetry'])


class PageView(BaseModel):
    page: str = Field(max_length=80)
    visitor: UUID


@telemetry_router.get('/enabled')
def telemetry_enabled():
    from genova_runtime.monitoring import ENABLED
    return {'enabled': ENABLED}


@telemetry_router.post('/page-view', status_code=204)
def page_view(payload: PageView):
    record_page(payload.page if payload.page in PAGES else 'other', payload.visitor)
