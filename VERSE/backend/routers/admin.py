import json
import re
import secrets
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend import schemas
from backend.db import get_db
from backend.models import Job, User, WorkflowStep, WorkflowRun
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
