"""Registry of reviewed task methodology, loaded by name through read_skill."""
from __future__ import annotations

import logging
from pathlib import Path

from backend.agent.skills.loader import load_all_skills
from backend.agent.skills.schemas import SkillIntent, SkillRecord, SkillStatus

logger = logging.getLogger("backend-skills")

# Each skill must declare its primary intent and may add only reviewed related intents.
_SKILL_INTENTS: dict[str, tuple[SkillIntent, ...]] = {
    "platform-help": ("help",),
    "context-preparation": ("preparation",),
    "metric-selection": ("metrics", "results"),
    "generation-planning": ("planning", "preparation"),
    "tarpass-analysis": ("results", "metrics"),
    "failure-triage": ("failure",),
}


class SkillRegistry:
    """Holds loaded skills and provides deterministic selection."""

    def __init__(self, records: list[SkillRecord], *, load_warnings: list[str] | None = None) -> None:
        self.load_warnings = list(load_warnings or [])
        self._by_name: dict[str, SkillRecord] = {}
        self._by_intent: dict[SkillIntent, list[SkillRecord]] = {}
        for record in records:
            meta = record.metadata
            allowed = _SKILL_INTENTS.get(meta.name)
            intents = set(meta.applies_to)
            if meta.name in self._by_name:
                self._warn(record, "Duplicate skill name")
                continue
            if (meta.status != "validated" or not allowed
                    or allowed[0] not in intents or not intents.issubset(allowed)):
                self._warn(record, f"Unregistered name, intent or status ({meta.applies_to}, {meta.status})")
                continue
            self._by_name[meta.name] = record
            for intent in intents:
                self._by_intent.setdefault(intent, []).append(record)

    def _warn(self, record: SkillRecord, reason: str) -> None:
        message = f"SKILL_UNAVAILABLE: {reason}: {record.metadata.name}"
        self.load_warnings.append(message)
        logger.warning("%s (%s)", message, record.source_path)

    @classmethod
    def from_directory(
        cls,
        skills_root: Path,
        *,
        allowed_statuses: tuple[SkillStatus, ...] = ("validated",),
    ) -> SkillRegistry:
        """Load skills from the skills root directory and build a registry."""
        warnings: list[str] = []
        records = load_all_skills(skills_root, allowed_statuses=allowed_statuses, warnings=warnings)
        return cls(records, load_warnings=warnings)

    @property
    def all_skills(self) -> list[SkillRecord]:
        return list(self._by_name.values())

    def get_by_name(self, name: str) -> SkillRecord | None:
        return self._by_name.get(name)

    def select(
        self,
        *,
        intents: list[SkillIntent] | None = None,
        max_skills: int | None = None,
    ) -> list[SkillRecord]:
        """Return all matches in request order. Legacy max_skills is ignored."""
        selected: dict[str, SkillRecord] = {}
        for intent in intents or []:
            for record in self._by_intent.get(intent, []):
                selected[record.metadata.name] = record
        return list(selected.values())
