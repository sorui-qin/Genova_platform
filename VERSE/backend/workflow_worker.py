import asyncio
from concurrent.futures import ThreadPoolExecutor
import logging
import time

from sqlalchemy import String, cast, select, or_, and_, case

from genova_runtime.monitoring import work, try_work, run_leased, heartbeat
from backend.utils import utcnow
from backend.config import settings
from backend.db import Base, SessionLocal, engine
from backend.models import WorkflowRun, AgentSession, AgentTurn, ResearchTask
from backend.services.agent_sessions import reconcile_session
from backend.services.agent_turns import claim_next_turn, run_turn
from backend.services.workflows import advance_locked_workflow, lock_workflow_for_tick


logger = logging.getLogger("workflow-worker")
_tick_failures = {}
_session_cursor = None


def defer_tick_retry(key, error):
    from sqlalchemy.exc import OperationalError, TimeoutError as SQLTimeoutError
    from backend.agent.errors import exception_details
    transient = isinstance(error, (OperationalError, SQLTimeoutError, ConnectionError, TimeoutError)) or exception_details(error)['error_code'] in {
        'AGENT_CONNECTION_ERROR', 'AGENT_CONNECTION_TIMEOUT', 'AGENT_PROVIDER_UNAVAILABLE', 'AGENT_RATE_LIMITED', 'SAFETY_CHECK_UNAVAILABLE'}
    attempts = _tick_failures.get(key, (0, 0))[0] + 1
    _tick_failures[key] = (attempts, time.monotonic() + 5 * 2 ** min(attempts - 1, 2))
    return transient and attempts < 3


def tick_ready(key):
    return time.monotonic() >= _tick_failures.get(key, (0, 0))[1]



def process_batch(limit: int = 20) -> int:
    """Reconcile eligible rows and return how many were selected, even if still waiting."""
    global _session_cursor
    with SessionLocal() as db:
        workflow_ids = list(
            db.scalars(
                select(WorkflowRun.id)
                .where(WorkflowRun.status.in_(["approved", "running", "cancel_requested"]),
                    WorkflowRun.refinement_state.is_distinct_from("reconciliation_failed"),
                    or_(WorkflowRun.status == 'cancel_requested', WorkflowRun.research_task_id.is_(None),
                        WorkflowRun.research_task_id.in_(select(ResearchTask.id).where(
                            ResearchTask.state.in_(['allowed', 'unassessed']),
                            ResearchTask.assessment['needs_action_clearance'].as_boolean().is_distinct_from(True)))))
                .order_by(WorkflowRun.updated_at.asc())
                .limit(limit)
            ).all()
        )

    for workflow_id in workflow_ids:
        if not tick_ready(("workflow", workflow_id)):
            continue
        try:
            with SessionLocal() as db:
                from backend.agent.research_safety import assess_existing, pending_active
                import asyncio
                current = db.get(WorkflowRun, workflow_id)
                task = db.get(ResearchTask, current.research_task_id) if current and current.research_task_id else None
                if current and current.status != "cancel_requested" and task and pending_active(db, task):
                    continue
                if current and current.status != "cancel_requested" and (task is None or (task.state == "unassessed" and not pending_active(db, task))):
                    asyncio.run(assess_existing(db, current.owner_user_id, workflow=current))
                    db.commit()
                db.rollback()
                with db.begin():
                    run = lock_workflow_for_tick(db, workflow_id)
                    if run is None or run.status not in {"approved", "running", "cancel_requested"}:
                        continue
                    advance_locked_workflow(db, run)
            _tick_failures.pop(('workflow', workflow_id), None)
        except Exception as error:
            from backend.services.workflows import WorkflowError
            if isinstance(error, WorkflowError) and error.code in {'SAFETY_ASSESSMENT_REQUIRED', 'RESEARCH_TASK_BLOCKED', 'RESEARCH_TASK_READ_ONLY'}:
                with SessionLocal() as db, db.begin():
                    for session in db.scalars(select(AgentSession).where(AgentSession.active_workflow_id == workflow_id)):
                        session.last_error, session.phase = 'SAFETY_ASSESSMENT_REQUIRED', 'waiting_input'
                _tick_failures.pop(('workflow', workflow_id), None)
                continue
            logger.exception("Workflow tick failed. workflow_id=%s", workflow_id)
            if not defer_tick_retry(('workflow', workflow_id), error):
                with SessionLocal() as db, db.begin():
                    run = db.get(WorkflowRun, workflow_id)
                    if run:
                        run.refinement_state = 'reconciliation_failed'
                    for session in db.scalars(select(AgentSession).where(AgentSession.active_workflow_id == workflow_id)):
                        session.last_error, session.phase = 'SESSION_RECONCILIATION_FAILED', 'failed'
                _tick_failures.pop(('workflow', workflow_id), None)

    with SessionLocal() as db:
        expired = AgentSession.id.in_(select(AgentTurn.session_id).where(AgentTurn.status == "running", AgentTurn.lease_until < utcnow()))
        active = or_(AgentSession.phase.in_(["preparing", "executing", "analyzing", "cancel_requested"]), expired)
        ready = and_(AgentSession.phase == 'ready_for_planning', AgentSession.research_task_id.in_(
            select(ResearchTask.id).where(ResearchTask.state == 'allowed', ResearchTask.pending_turn_id.is_(None))),
            AgentSession.assets['protein_context_id'].as_string().is_not(None))
        answered = and_(AgentSession.phase == 'waiting_input', AgentSession.research_task_id.in_(
            select(ResearchTask.id).where(ResearchTask.state == 'allowed',
                ResearchTask.task_plan['state'].as_string() == 'waiting_input',
                ResearchTask.task_plan['run']['answer_turn_id'].as_string().in_(select(cast(AgentTurn.id, String)).where(
                    AgentTurn.status == 'completed', AgentTurn.response['error_code'].as_string().is_(None))))))
        # Only the latest turn of the current task can be continued.
        latest = select(AgentTurn.id).where(AgentTurn.session_id == AgentSession.id,
            AgentTurn.research_task_id == AgentSession.research_task_id,
            AgentTurn.audit['trigger'].as_string().is_distinct_from('task_plan')).order_by(
                AgentTurn.created_at.desc(), AgentTurn.id.desc()).limit(1).correlate(AgentSession).scalar_subquery()
        continuation_state = or_(
            AgentTurn.response['investigation_status'].as_string() == 'paused',
            and_(or_(AgentTurn.status == 'interrupted',
                     and_(AgentTurn.status == 'failed', AgentTurn.response['retryable'].as_boolean().is_(True))),
                or_(AgentTurn.audit['source_read_state'].as_string().not_in(['{}', 'null']),
                    AgentTurn.audit['diagnostic_state'].as_string().not_in(['{}', 'null']))))
        continuation_flags = and_(
            AgentTurn.audit['reading_resumed_by'].as_string().is_(None),
            AgentTurn.audit['reading_stopped'].as_boolean().is_distinct_from(True),
            or_(AgentTurn.audit['reading_stalled'].as_integer().is_(None), AgentTurn.audit['reading_stalled'].as_integer() < 2))
        # CASE avoids repeatedly decompressing historical audit JSON unless the turn can resume.
        reading = and_(AgentSession.phase.not_in(['paused', 'cancel_requested', 'canceled', 'archived']),
            latest.in_(select(AgentTurn.id).where(case((continuation_state, continuation_flags), else_=False))))
        eligible = select(AgentSession.id).where(or_(AgentSession.phase == 'cancel_requested',
            and_(or_(ready, active, reading, answered),
                AgentSession.last_error.is_distinct_from('SESSION_RECONCILIATION_FAILED'),
                AgentSession.last_error.is_distinct_from('SAFETY_ASSESSMENT_REQUIRED')))).order_by(AgentSession.id)
        # Rotate independently of business timestamps; waiting rows must not be written just to rotate them.
        ids = list(db.scalars((eligible.where(AgentSession.id > _session_cursor) if _session_cursor else eligible).limit(limit)))
        if _session_cursor and len(ids) < limit:
            ids.extend(db.scalars(eligible.where(AgentSession.id <= _session_cursor).limit(limit - len(ids))))
        if ids:
            _session_cursor = ids[-1]
    for session_id in ids:
        if not tick_ready(("session", session_id)):
            continue
        try:
            with SessionLocal() as db, db.begin():
                session = db.scalar(select(AgentSession).where(AgentSession.id == session_id).with_for_update(skip_locked=True))
                if session:
                    reconcile_session(db, session)
            _tick_failures.pop(('session', session_id), None)
        except Exception as error:
            logger.exception("Agent session reconciliation failed. session_id=%s", session_id)
            if defer_tick_retry(('session', session_id), error):
                continue
            # Move a failing session to the back of the queue so it cannot hold every slot.
            try:
                with SessionLocal() as db, db.begin():
                    session = db.scalar(select(AgentSession).where(AgentSession.id == session_id).with_for_update(skip_locked=True))
                    if session:
                        session.updated_at = utcnow()
                        session.last_error = 'SESSION_RECONCILIATION_FAILED'
                        session.phase = 'failed'
                _tick_failures.pop(('session', session_id), None)
            except Exception:
                logger.exception("Agent session rotation failed. session_id=%s", session_id)
    return len(workflow_ids) + len(ids)


def main() -> None:
    from backend.agent.runner import Budget
    from dataclasses import asdict
    import logging
    logging.getLogger("backend-agent").warning("Agent effective budget: %s", asdict(Budget()))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    if settings.auto_create_tables:
        with work():
            Base.metadata.create_all(bind=engine)
    logger.info("Workflow worker online. poll_seconds=%s idle_poll_seconds=%s",
                settings.workflow_poll_seconds, settings.workflow_idle_poll_seconds)
    # ponytail: two concurrent model turns per worker; increase only after measuring queue delay.
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agent-turn")
    futures = set()
    failures = 0
    while True:
        try:
            for future in list(futures):
                if future.done():
                    futures.remove(future)
                    try:
                        future.result()
                    except Exception:
                        logger.exception("Agent turn runner stopped; its lease will expire")
            heartbeat('busy' if futures else 'idle')
            with work():
                while len(futures) < 2:
                    lease = try_work()
                    if lease is None:
                        break
                    try:
                        claim = claim_next_turn()
                        if claim is None:
                            lease.close()
                            break
                        futures.add(executor.submit(run_leased, lease, lambda args=claim: asyncio.run(run_turn(*args))))
                    except BaseException:
                        lease.close()
                        raise
                selected = process_batch()
            failures = 0
        except Exception:
            logger.exception("Workflow batch failed")
            selected = 0
            failures += 1
        delay = settings.workflow_poll_seconds
        if failures:
            delay *= 2 ** min(failures, 6)
        elif not selected and not futures:
            delay = max(delay, settings.workflow_idle_poll_seconds)
        time.sleep(min(60, delay))


if __name__ == "__main__":
    main()
