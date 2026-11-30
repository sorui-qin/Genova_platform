from pathlib import Path

from backend.config import settings
from genova_runtime.artifact_json import read_json


def task_artifact_candidates(task):
    if task.status != 'succeeded':
        return []
    payload, result = task.input_payload, task.output_payload
    if not payload.get('output_dir'):
        return []
    root = Path(payload['output_dir']).resolve()
    if not root.is_relative_to((settings.data_root / 'jobs').resolve()):
        return []
    protected = set()
    def protect(value):
        if isinstance(value, dict):
            for item in value.values():
                protect(item)
        elif isinstance(value, list):
            for item in value:
                protect(item)
        elif isinstance(value, str) and value.startswith('/'):
            protected.add(Path(value).resolve())
    protect(result)
    if result.get('cache_manifest'):
        protect(read_json(result['cache_manifest']))
    checkpoint = root / 'generation_rounds.json'
    completed_rounds = []
    if checkpoint.is_file():
        saved = read_json(checkpoint)
        protect(saved)
        completed_rounds = [root / 'rounds' / f"{record['round']:04d}" for record in saved['rounds']
                            if record['result'].get('result_count', 0) > 0
                            and Path(record['result']['output_csv']).is_file()
                            and (task.runtime_task != 'surfgen' or Path(record['result']['generated_sdf']).is_file())]
    candidates = []
    if task.task_code == 'protein_preparation' or task.task_code.startswith('context_compatibility_'):
        candidates = [p for p in root.rglob('*') if p.is_file() and p.suffix not in {'.log', '.out', '.err'}
                      and p.name != 'model_initialization.json']
    elif task.runtime_task == 'surfgen':
        candidates = list(root.glob('*/SDF/*.sdf')) + list(root.glob('*/*.ply')) + [root / 'results.json']
        for directory in completed_rounds:
            # The saved checkpoint reads the merged SDF, not individual inputs to that merge.
            candidates.extend(directory.glob('*/SDF/*.sdf'))
    elif task.runtime_task == 'ecloudgen':
        candidates = [p for pattern in ('inputs/**/*', 'round_*/**/*') for p in root.glob(pattern)
                      if p.is_file() and p.suffix not in {'.log', '.out', '.err'}]
        for directory in completed_rounds:
            candidates.extend(p for p in directory.glob('round_*/eclouds/*.npy') if p.is_file())
    elif task.runtime_task == 'tarpass':
        candidates = [p for p in root.glob('batch-*') if p.is_file() and p.suffix != '.log']
    # finalize_artifacts leaves originals available until backend validation commits.
    for value in result.values():
        if isinstance(value, str) and value.endswith('.json.gz'):
            candidates.append(Path(value.removesuffix('.gz')))
    return {path for path in candidates if path.is_file() and path.resolve().is_relative_to(root)
            and path.resolve() not in protected}


def cleanup_task_artifacts(task):
    candidates = task_artifact_candidates(task)
    if not candidates:
        return
    root = Path(task.input_payload['output_dir']).resolve()
    directories = set()
    for path in candidates:
        path.unlink(missing_ok=True)
        directories.update(parent for parent in path.parents if parent != root and parent.is_relative_to(root))
    for path in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        # A continuation may have created new files after result publication.
        if path.is_dir() and not any(path.iterdir()):
            try:
                path.rmdir()
            except OSError:
                if path.exists() and not any(path.iterdir()):
                    raise
