"""Deduplicate and merge memories, within one store or across stores."""

from __future__ import annotations

import re
from collections.abc import Iterable

from memferry.schema import Memory, MemoryStore, SourceRef, build_store, content_hash
from memferry.textutil import STOPWORDS, fold

_METHOD_RANK = {"native": 4, "explicit": 3, "llm": 2, "heuristic": 1}
NEAR_DUPLICATE = 0.8


def _words(text: str) -> set[str]:
    """Words and numbers that carry meaning ("Python 3" and "Python 2" must differ)."""
    return {w for w in re.findall(r"\w+", fold(text)) if w not in STOPWORDS}


def _similar(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _absorb(keep: Memory, other: Memory) -> None:
    """Fold ``other`` into ``keep`` in place."""
    srcs = {(s.platform, s.conversation_ref, s.title): s for s in keep.sources}
    for s in other.sources:
        srcs.setdefault((s.platform, s.conversation_ref, s.title), s)
    ordered: list[SourceRef] = sorted(
        srcs.values(), key=lambda s: (s.date is None, s.date), reverse=False
    )
    ext = keep.ext
    ext["sources"] = [s.model_dump(mode="json") for s in ordered]
    ext["mentions"] = keep.mentions + other.mentions
    if _METHOD_RANK.get(other.ext.get("method", ""), 0) > _METHOD_RANK.get(
        ext.get("method", ""), 0
    ):
        ext["method"] = other.ext.get("method")
    best = max(keep.confidence.current, other.confidence.current)
    keep.confidence.current = round(min(0.99, best + 0.05), 2)
    keep.confidence.initial = max(keep.confidence.initial, other.confidence.initial)
    keep.tags = sorted(set(keep.tags) | set(other.tags))
    keep.temporal.created_at = min(keep.temporal.created_at, other.temporal.created_at)
    ups = [u for u in (keep.temporal.updated_at, other.temporal.updated_at) if u]
    if ups:
        keep.temporal.updated_at = max(ups)
        keep.confidence.last_reinforced = max(ups)


def _better(a: Memory, b: Memory) -> bool:
    """Should ``a`` be the surviving copy rather than ``b``?"""
    ra = _METHOD_RANK.get(a.ext.get("method", ""), 0)
    rb = _METHOD_RANK.get(b.ext.get("method", ""), 0)
    return (ra, a.confidence.current, len(a.content)) >= (rb, b.confidence.current, len(b.content))


def combine(memories: Iterable[Memory], threshold: float = NEAR_DUPLICATE) -> list[Memory]:
    """Exact (PAM content_hash) then near-duplicate (word overlap) merge, per section."""
    by_hash: dict[str, Memory] = {}
    for m in memories:
        m = m.model_copy(deep=True)
        m.content_hash = content_hash(m.content)
        existing = by_hash.get(m.content_hash)
        if existing is None:
            by_hash[m.content_hash] = m
        elif _better(m, existing):
            _absorb(m, existing)
            by_hash[m.content_hash] = m
        else:
            _absorb(existing, m)

    kept: list[tuple[Memory, set[str]]] = []
    for m in sorted(by_hash.values(), key=lambda m: -m.score):
        words = _words(m.content)
        for i, (k, kwords) in enumerate(kept):
            if k.section == m.section and _similar(words, kwords) >= threshold:
                if _better(m, k):
                    _absorb(m, k)
                    kept[i] = (m, words)
                else:
                    _absorb(k, m)
                break
        else:
            kept.append((m, words))
    return [m for m, _ in kept]


def merge_stores(stores: list[MemoryStore]) -> MemoryStore:
    """Merge several PAM stores. The first store's owner is kept."""
    if not stores:
        raise ValueError("nothing to merge")
    all_memories = [m for s in stores for m in s.memories]
    merged = build_store(combine(all_memories), owner_id=stores[0].owner.id)
    # Rebuild derived_memories from the surviving memories' sources: absorbed duplicates
    # change ids, so the input indexes cannot be trusted as-is.
    derived: dict[tuple[str, str], set[str]] = {}
    for m in merged.memories:
        for src in m.sources:
            if src.conversation_ref:
                derived.setdefault((src.platform, src.conversation_ref), set()).add(m.id)
    index: dict[tuple[str, str], dict[str, object]] = {}
    for s in stores:
        for entry in s.conversations_index:
            key = (str(entry.get("platform")), str(entry.get("id")))
            if key in derived and key not in index:
                index[key] = {**entry, "derived_memories": sorted(derived[key])}
    merged.conversations_index = list(index.values())
    return merged
