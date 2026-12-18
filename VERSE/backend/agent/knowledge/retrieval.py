"""Current document directories and exact source selection for Agent tools."""
from __future__ import annotations

from backend.agent.knowledge.help_catalog import is_current_help_revision, load_catalog
from backend.agent.knowledge.schemas import ChunkRecord, KnowledgeEntry

MAX_RETRIEVED_CONTEXT_CHARS = 12000


def current_chunks(chunks: list[ChunkRecord]) -> list[ChunkRecord]:
    latest = {}
    eligible = [chunk for chunk in chunks if is_current_help_revision(chunk.source_id, chunk.content_hash)]
    for chunk in eligible:
        revision = (chunk.updated_at, chunk.revision_id)
        latest[chunk.source_id] = max(latest.get(chunk.source_id, revision), revision)
    return [chunk for chunk in eligible
            if (chunk.updated_at, chunk.revision_id) == latest[chunk.source_id]]


def document_directory(chunks: list[ChunkRecord], language: str) -> list[KnowledgeEntry]:
    help_entries = {f"help-{entry['id']}-{lang}": (entry, lang, text)
                    for entry in load_catalog()['entries']
                    for lang, text in entry['translations'].items()}
    preferred = 'zh-CN' if language == 'zh' else 'en-US'
    by_source: dict[str, list[ChunkRecord]] = {}
    for chunk in chunks:
        by_source.setdefault(chunk.source_id, []).append(chunk)
    entries = []
    for source_id, parts in sorted(by_source.items()):
        chunk = parts[0]
        help_entry = help_entries.get(source_id)
        if help_entry:
            entry, lang, text = help_entry
            if lang != preferred and f"help-{entry['id']}-{preferred}" in by_source:
                continue
            title, summary, fields = text['title'], text['summary'], entry['keys']
        else:
            title = chunk.heading_path[0] if chunk.heading_path else chunk.section
            # The first chunk of a long section can contain just the heading.
            summary = next((line.strip() for part in parts for line in part.content.splitlines()
                            if line.strip() and not line.lstrip().startswith('#')), '')[:200]
            fields = []
        entries.append(KnowledgeEntry(source_id=source_id, model=chunk.model,
            title=title, summary=summary, fields=fields))
    return entries
