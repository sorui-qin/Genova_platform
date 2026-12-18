import uuid
from sqlalchemy import select
from backend.models import CandidateSet
from backend.agent.session_schemas import SelectionSpec
from backend.services.jobs import resolve_job_artifact
from backend.services.workflows import WorkflowError
from genova_runtime.pdb2pqr_compat import file_sha256
from tarpass.filters import METRICS


def selection_artifacts(job, task):
    return {key: file_sha256(resolve_job_artifact(job, task.output_payload[key]))
            for key in ("original_sdf", "docked_sdf") if task.output_payload.get(key)}


def select_candidates(rows, spec):
    """Preview and approval must validate and apply exactly the same query."""
    from backend.services.results import apply_query
    keys = set(spec.summary_metrics) | {f.metric for f in spec.filters}
    if spec.sort_by and spec.sort_by != "molecule_id":
        keys.add(spec.sort_by)
    if keys - METRICS:
        raise WorkflowError("INVALID_METRIC", "Unknown selection metric", 422)
    matched = apply_query(rows, filters=[f.model_dump() for f in spec.filters], sort_by=spec.sort_by or "molecule_id", descending=spec.descending)
    selected = matched[:spec.top_k]
    ids = [r["molecule_id"] for r in selected]
    if len(ids) != len(set(ids)):
        raise WorkflowError("RESULT_INTEGRITY_ERROR", "Physical molecule IDs are not unique", 409)
    return len(matched), selected, ids, keys


def save_candidate_set(db, owner_user_id, proposal, job_id):
    from backend.services.results import load_tarpass_results, summarize_metric
    if str(job_id) != proposal.payload["postprocessing_job_id"]:
        raise WorkflowError("INPUT_CHANGED", "Selection source changed after preview", 409)
    old = db.scalar(select(CandidateSet).where(CandidateSet.proposal_id == proposal.id))
    if old:
        return old
    job, task, rows = load_tarpass_results(db, user_id=owner_user_id, job_id=job_id)
    artifact_hash = file_sha256(resolve_job_artifact(job, task.output_payload["results_json"]))
    artifacts = selection_artifacts(job, task)
    if artifact_hash != proposal.payload.get("artifact_hash") or artifacts != proposal.payload.get("artifacts", {}):
        raise WorkflowError("RESULT_INTEGRITY_ERROR", "Result artifact changed after preview", 409)
    spec = SelectionSpec.model_validate(proposal.payload["selection"])
    matched_count, selected, ids, keys = select_candidates(rows, spec)
    summary = {"name": (spec.name or '').strip() or f"Candidates {str(proposal.id)[:8]}",
        "total_count": len(rows), "succeeded_count": sum(r["status"] == "succeeded" for r in rows),
        "partial_count": sum(r["status"] == "partial" for r in rows), "matched_count": matched_count, "selected_count": len(selected),
        "artifacts": artifacts,
        "scope": "selected", "metric_summaries": {k: summarize_metric(selected, k) for k in sorted(keys)}}
    row = CandidateSet(owner_user_id=owner_user_id, session_id=proposal.session_id, proposal_id=proposal.id,
        postprocessing_job_id=job.id, artifact_hash=artifact_hash, selection_spec=spec.model_dump(mode="json"), molecule_ids=ids, summary=summary)
    db.add(row)
    db.flush()
    proposal.execution = {**proposal.execution, "candidate_set_id": str(row.id)}
    return row
