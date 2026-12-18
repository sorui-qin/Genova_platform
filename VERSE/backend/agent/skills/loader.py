"""Deterministic Skill loader.

Reads SKILL.md files from a fixed directory under backend/agent/skills/.
Parses YAML frontmatter, validates with strict Pydantic schema, and
returns SkillRecords.

Safety:
  - Paths are resolved and must stay under the skills root directory.
  - No recursive scanning — only named subdirectories are checked.
  - No code execution — SKILL.md files are plain text.
  - Invalid files are logged and skipped (never crash the app).
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Sequence

from backend.agent.skills.schemas import SkillMetadata, SkillRecord, SkillStatus

logger = logging.getLogger("backend-skills")

_FRONTMATTER_RE = re.compile(r"^---[ \t]*\r?\n(.*?)\n---[ \t]*\r?\n(.*)", re.DOTALL)


def _parse_scalar(value: str) -> str | None:
    """Read a single string, with no YAML directives, collections or references."""
    if value.startswith('"'):
        try:
            return json.loads(value)
        except ValueError:
            return None
    if value.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", value):
            return None
        return value[1:-1].replace("''", "'")
    if not value or value.startswith(("&", "*", "!", "|", ">")):
        return None
    if re.search(r"[{}\[\]]|(?:^|\s)[&*!]\S|:(?:\s|$)|^[-?](?:\s|$)", value):
        return None
    # Apostrophes inside words and possessives are ordinary punctuation.
    unquoted = re.sub(r'''(?<!\w)'[^']*'|"[^"]*"''', "", value)
    if '"' in unquoted or re.search(r"(?<!\w)'", unquoted):
        return None
    return value


def _parse_frontmatter(text: str) -> tuple[dict[str, str | list[str]], str] | None:
    """Parse the supported flat frontmatter subset; reject ambiguous syntax.

    No YAML tags, aliases, nested objects, duplicate keys, or ignored lines.
    """
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None
    metadata: dict[str, str | list[str]] = {}
    items: list[str] | None = None
    indent = 0
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            width = len(line) - len(line.lstrip(" "))
            if items is None or line[width] != "-":
                return None
            value = _parse_scalar(stripped[2:].strip())
            if value is None or (items and width != indent):
                return None
            indent = width
            items.append(value)
            continue

        pair = re.fullmatch(r"([A-Za-z_][\w-]*):[ \t]*(.*)", line)
        if not pair or pair[1] in metadata or items == []:
            return None
        key, raw = pair[1], pair[2].strip()
        if not raw:
            items = []
            metadata[key] = items
            continue
        items = None
        value = _parse_scalar(raw)
        if value is None:
            return None
        metadata[key] = value
    if items == []:
        return None
    return metadata, match.group(2).strip()


def _validate_path(file_path: Path, root: Path) -> bool:
    """Ensure file_path is under root after resolution."""
    try:
        resolved = file_path.resolve()
        root_resolved = root.resolve()
        return resolved.is_relative_to(root_resolved)
    except (OSError, ValueError, RuntimeError):
        return False


def load_skill(file_path: Path, root: Path) -> SkillRecord | None:
    """Load a single SKILL.md file.

    Returns SkillRecord on success, None on any validation/parsing failure.
    """
    if file_path.name != "SKILL.md" or not _validate_path(file_path, root):
        logger.warning("Skill path rejected (not SKILL.md or outside root): %s", file_path)
        return None

    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        logger.warning("Cannot read skill file %s: %s", file_path, exc)
        return None

    parsed = _parse_frontmatter(text)
    if parsed is None:
        logger.warning("No valid frontmatter in %s", file_path)
        return None

    raw_meta, body = parsed

    # applies_to may be a YAML list or a single string
    applies_to = raw_meta.get("applies_to")
    if isinstance(applies_to, str):
        raw_meta["applies_to"] = [applies_to]

    try:
        metadata = SkillMetadata.model_validate(raw_meta)
    except Exception as exc:
        logger.warning("Invalid metadata in %s: %s", file_path, exc)
        return None

    if not body:
        logger.warning("Empty skill body in %s", file_path)
        return None

    canonical = json.dumps(
        {"metadata": metadata.model_dump(mode="json"), "content": body},
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    )
    return SkillRecord(
        metadata=metadata,
        content=body,
        content_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        source_path=str(file_path),
    )


def load_all_skills(
    skills_root: Path,
    *,
    allowed_statuses: Sequence[SkillStatus] = ("validated",),
    warnings: list[str] | None = None,
) -> list[SkillRecord]:
    """Load all valid skills from the skills root directory.

    Only loads SKILL.md files from immediate subdirectories of skills_root.
    Only loads skills whose status is in allowed_statuses.
    Pass a warnings list to collect failures and status exclusions.
    """
    if warnings is None:
        warnings = []
    try:
        skills_root = skills_root.resolve()
        subdirectories = sorted(skills_root.iterdir())
    except (OSError, ValueError, RuntimeError) as exc:
        logger.warning("SKILL_UNAVAILABLE: Cannot enumerate skills root %s: %s", skills_root, exc)
        warnings.append("SKILL_UNAVAILABLE: Cannot enumerate skills root")
        return []

    records: list[SkillRecord] = []
    for sub in subdirectories:
        skill_file = sub / "SKILL.md"
        # Ignore auxiliary directories (for example tests) that do not provide a skill.
        # They are not registry candidates and should not generate production warnings.
        try:
            if not sub.is_dir() or not (skill_file.exists() or skill_file.is_symlink()):
                continue
        except OSError as exc:
            logger.warning("Cannot inspect %s: %s", sub, exc)
            warnings.append(f"SKILL_UNAVAILABLE: Cannot inspect {sub.name}")
            continue
        record = load_skill(skill_file, skills_root)
        if record is None:
            warnings.append(f"SKILL_UNAVAILABLE: Failed to load {sub.name}/SKILL.md")
            continue
        if record.metadata.status not in allowed_statuses:
            warning = f"SKILL_UNAVAILABLE: Skipping {record.metadata.name} (status={record.metadata.status})"
            warnings.append(warning)
            logger.warning("%s", warning)
            continue
        records.append(record)

    return records
