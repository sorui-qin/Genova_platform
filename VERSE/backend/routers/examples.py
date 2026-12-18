"""Public, immutable snapshots. No task, user or dataset access is needed to browse."""
import gzip
import hashlib
import json
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import uuid5

from fastapi import APIRouter, HTTPException, Query, Response

from backend.builtin_datasets import BUILTIN_DIR, BUILTIN_OWNER_ID
from backend.routers.postprocessing import ResultQuery
from backend.services.result_exports import export_rows
from tarpass.filters import METRICS, METRIC_INFO, failed_filters, metric_value, validate_filters
from tarpass.selection import cluster_rows

router = APIRouter(prefix="/examples/2vt4", tags=["examples"])
Run = Literal["delete-1", "delete-2", "ecloudgen"]
Pose = Literal["original", "docked"]


@lru_cache(maxsize=1)
def snapshot():
    path = Path(__file__).resolve().parents[1] / "examples" / "2vt4.json.gz"
    with gzip.open(path, "rt") as stream:
        return json.load(stream)


@router.get("")
def manifest():
    data = snapshot()
    files = {}
    for name, digest in data["manifest"]["inputs"].items():
        path = BUILTIN_DIR / name
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            dataset = uuid5(BUILTIN_OWNER_ID, name)
            files[path.suffix[1:]] = {"dataset_id": str(dataset), "file_id": str(uuid5(dataset, name)), "sha256": digest}
    return {**data["manifest"], "files": files, "epso": data["epso"],
            "runs": {key: value["summary"] for key, value in data["runs"].items()}}


@router.get("/{run}/postprocessing/options")
def options(run: Run):
    data = snapshot()["runs"][run]
    return {"metrics": sorted(METRICS), "metric_info": METRIC_INFO,
            "reference_available": bool(data["reference"])}


def select_rows(run, query):
    if query.candidate_set_id is not None or query.sort_by not in METRICS | {"molecule_id"}:
        raise HTTPException(422, "Invalid example selection")
    try:
        validate_filters(query.filters)
        rows = [deepcopy(row) for row in snapshot()["runs"][run]["rows"]
                if (query.include_prefiltered or row["status"] != "prefiltered")
                and (query.include_failed or row["status"] not in ("invalid", "failed"))
                and not failed_filters(row, query.filters)]
        rows.sort(key=lambda row: row["molecule_id"], reverse=query.sort_by == "molecule_id" and query.descending)
        if query.sort_by != "molecule_id":
            def key(row):
                value = metric_value(row, query.sort_by)
                return (value is None, -value if query.descending and value is not None else value)
            rows.sort(key=key)
        if query.clustering:
            return cluster_rows(rows, query.clustering.model_dump(), query.sort_by)
        return rows, None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/{run}/postprocessing/results")
def results(run: Run, query: ResultQuery):
    rows, summary = select_rows(run, query)
    return {"rows": rows[query.offset:query.offset + query.limit], "total": len(rows),
            "clustering": summary, "edit_context": snapshot()["runs"][run].get("edit_context")}


def selected_blocks(run, rows, pose):
    records = snapshot()["runs"][run]["records"][pose]
    blocks = {record["molecule_id"]: record["sdf"] for record in records}
    return [blocks[row["molecule_id"]] for row in rows if row["molecule_id"] in blocks]


@router.post("/{run}/postprocessing/export-counts")
def counts(run: Run, query: ResultQuery):
    rows, _ = select_rows(run, query)
    return {"csv": len(rows), **{p: len(selected_blocks(run, rows, p)) for p in ("original", "docked")}}


@router.post("/{run}/postprocessing/export")
def export(run: Run, query: ResultQuery):
    rows, _ = select_rows(run, query)
    if query.format == "csv":
        return export_rows(None, None, rows, pose=query.pose, clustering=query.clustering)
    blocks = selected_blocks(run, rows, query.pose)
    return Response("".join(blocks), media_type="chemical/x-mdl-sdfile", headers={
        "Content-Disposition": f'attachment; filename="2vt4-{run}-{query.pose}.sdf"',
        "X-Exported-Count": str(len(blocks)), "X-Skipped-Count": str(len(rows) - len(blocks))})


@router.get("/{run}/structures")
def structures(run: Run, pose: Pose, molecule_id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500)):
    data = snapshot()
    records = data["runs"][run]["records"][pose]
    indices = [{"source_index": i} for i, record in enumerate(records) if record["molecule_id"] == molecule_id]
    return {"total": len(indices), "records": indices[offset:offset + limit], "version": data["manifest"]["version"]}


@router.get("/{run}/structures/context")
def context(run: Run):
    files = {"protein": {"format": "pdb", "key": "protein", "job_id": run}}
    if snapshot()["runs"][run]["reference"]:
        files["reference"] = {"format": "sdf", "key": "reference", "job_id": run}
    return files


@router.get("/{run}/artifact")
def artifact(run: Run, key: Literal["protein", "reference"]):
    data = snapshot()
    return Response(data["protein"] if key == "protein" else data["runs"][run]["reference"], media_type="text/plain")


@router.get("/{run}/structures/{index}")
def structure(run: Run, index: int, pose: Pose):
    records = snapshot()["runs"][run]["records"][pose]
    if not 0 <= index < len(records):
        raise HTTPException(404, "Example pose not found")
    return Response(records[index]["sdf"], media_type="chemical/x-mdl-sdfile")


@router.get("/{run}/postprocessing/interactions-2d")
def diagram(run: Run, molecule_id: str, pose: Pose):
    value = snapshot()["runs"][run]["diagrams"].get(f"{pose}-{molecule_id}")
    if value is None:
        raise HTTPException(404, "Example diagram not found")
    return {"status": "succeeded", "diagram": value}


@router.get("/{run}/seed")
def seed(run: Run, molecule_id: str, pose: Literal["original", "docked", "smiles"], index: int | None = None):
    from rdkit import Chem
    data = snapshot()["runs"][run]
    if pose == "smiles":
        row = next((r for r in data["rows"] if r["molecule_id"] == molecule_id), None)
        if row:
            mol = Chem.MolFromSmiles(row["smiles"])
            mol.SetProp("_Name", molecule_id)
            return Response(Chem.MolToMolBlock(mol) + "$$$$\n", media_type="chemical/x-mdl-sdfile")
    else:
        records = data["records"][pose]
        if index is not None and 0 <= index < len(records) and records[index]["molecule_id"] == molecule_id:
            return structure(run, index, pose)
    raise HTTPException(404, "Example seed not found")
