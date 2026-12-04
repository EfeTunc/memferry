"""Turn parsed exports into a portable memory store."""

from __future__ import annotations

from datetime import datetime

from memferry.extract import heuristic
from memferry.merge import combine
from memferry.models import Conversation, NativeMemory, ParsedExport
from memferry.redact import Redactor
from memferry.schema import Memory, MemoryStore, SourceRef, build_store

__all__ = ["build", "heuristic_memories", "native_memories", "prepare"]


def prepare(
    exports: list[ParsedExport], redactor: Redactor, since: datetime | None = None
) -> tuple[list[Conversation], list[NativeMemory]]:
    """Redacted copies of all conversations (oldest first) and native memories."""
    conversations: list[Conversation] = []
    natives: list[NativeMemory] = []
    for ex in exports:
        for conv in ex.conversations:
            if since and conv.date and conv.date < since:
                continue
            c = conv.model_copy(deep=True)
            c.title = redactor(c.title) if c.title else c.title
            for m in c.messages:
                m.text = redactor(m.text)
            conversations.append(c)
        for nm in ex.native_memories:
            n = nm.model_copy()
            n.text = redactor(n.text)
            n.label = redactor(n.label) if n.label else n.label
            natives.append(n)
    conversations.sort(key=lambda c: (c.date is None, c.date))
    return conversations, natives


def native_memories(natives: list[NativeMemory]) -> list[Memory]:
    return heuristic.native_to_memories(natives)


def heuristic_memories(conversations: list[Conversation]) -> list[Memory]:
    explicit = heuristic.explicit_statements(conversations)
    entities = heuristic.recurring_entities(conversations)
    entity_terms = {t for m in entities for t in m.ext.get("terms", [])}
    topics = heuristic.topic_memories(conversations, skip_terms=entity_terms)
    return explicit + entities + topics


def _scrub(memories: list[Memory], redactor: Redactor) -> list[Memory]:
    """Last line of defence: nothing unredacted is written, even if a model echoed it."""
    out = []
    for m in memories:
        clean = redactor(m.content)
        if clean != m.content:
            m = m.model_copy(deep=True)
            m.content = clean
        ext = m.ext
        if "sources" in ext:
            srcs = [SourceRef.model_validate(s) for s in ext["sources"]]
            for s in srcs:
                if s.title:
                    s.title = redactor(s.title)
            ext["sources"] = [s.model_dump(mode="json") for s in srcs]
        out.append(m)
    return out


def build(
    memories: list[Memory],
    conversations: list[Conversation],
    redactor: Redactor,
    owner_id: str | None = None,
) -> MemoryStore:
    return build_store(_scrub(combine(memories), redactor), conversations, owner_id)
