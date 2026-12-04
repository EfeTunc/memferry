"""``--llm`` extraction: map-reduce over conversations through a provider.

map:    conversations are packed into chunks; each chunk asks the model for durable facts
        about the user, tagged with the conversation they came from.
reduce: candidates are de-duplicated locally, then each section is consolidated by the
        model (merging near-duplicates, dropping one-off trivia).

Every call is cached on disk by a hash of (provider, model, prompt version, prompts), so
re-running after an interruption only pays for what is missing. The plan is computed
before any call so the CLI can show a cost estimate and ask first.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from memferry.extract.providers import Provider, ProviderError
from memferry.merge import combine
from memferry.models import Conversation
from memferry.schema import SECTION_OF_TYPE, SECTIONS, Memory, MemoryType, make_memory, source_ref
from memferry.textutil import truncate

PROMPT_VERSION = "1"
CHUNK_CHARS = 40_000  # ~10k tokens of conversation per map call
USER_MSG_CHARS = 2_000  # per user message
ASSISTANT_MSG_CHARS = 300  # assistant turns are context only
REDUCE_BATCH = 150  # candidates per reduce call
CHARS_PER_TOKEN = 3.5  # conservative local estimate; no API call is made to count
_TYPES = sorted(SECTION_OF_TYPE)

MAP_SYSTEM = f"""You read a person's past chats with an AI assistant and extract durable \
memories about that person, so another assistant can know them.

Extract only things that will still be true and useful in future conversations:
- identity: who they are, profession, skills, tools and environment they use, where they live
- preference / instruction: how they want an assistant to respond (style, language, format)
- project / goal: ongoing work and what it is about
- relationship: people (and pets) in their life, with names when given
- fact: other stable facts about them

Rules:
- Only use what the USER said about themselves. Assistant turns are context, never evidence.
- Ignore one-off tasks, questions about general knowledge, and content they pasted.
- Write each memory as one short third-person sentence in English ("Works as a nurse in \
Izmir."). Keep names, product names and non-English terms as written.
- Placeholders like [EMAIL] mark redacted data; never guess what they hid.
- "conversation" is the number shown in the conversation header.
- confidence: 0.9+ stated explicitly, 0.6-0.8 clearly implied, below 0.6 do not output.
- Return an empty list if nothing qualifies. Allowed types: {", ".join(_TYPES)}."""

REDUCE_SYSTEM = """You consolidate memories about one person, extracted from many chats.

- Merge items that say the same thing into one clear sentence; list every merged id.
- When items conflict, keep the most recent one (ids are ordered oldest to newest).
- Drop items that are trivial, one-off, or not about the person.
- Keep each memory one short third-person English sentence. Do not invent facts.
- Every output item must list at least one id from the input in merged_from."""

MAP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": _TYPES},
                    "content": {"type": "string"},
                    "conversation": {"type": "integer"},
                    "confidence": {"type": "number"},
                },
                "required": ["type", "content", "conversation", "confidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["memories"],
    "additionalProperties": False,
}

REDUCE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "memories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "enum": _TYPES},
                    "content": {"type": "string"},
                    "merged_from": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                },
                "required": ["type", "content", "merged_from", "confidence"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["memories"],
    "additionalProperties": False,
}


# --- cache --------------------------------------------------------------------------


def cache_dir() -> Path:
    base = os.environ.get("MEMFERRY_CACHE") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "memferry"
    )
    return Path(base) / "llm"


@dataclass
class Cache:
    root: Path = field(default_factory=cache_dir)
    enabled: bool = True

    def key(self, provider: Provider, system: str, user: str) -> str:
        h = hashlib.sha256()
        for part in (provider.name, provider.model, PROMPT_VERSION, system, user):
            h.update(part.encode("utf-8"))
            h.update(b"\x00")
        return h.hexdigest()

    def get(self, key: str) -> str | None:
        p = self.root / f"{key}.json"
        if not self.enabled or not p.exists():
            return None
        try:
            value = json.loads(p.read_text(encoding="utf-8")).get("response")
        except (OSError, json.JSONDecodeError):
            return None
        return value if isinstance(value, str) else None

    def put(self, key: str, response: str) -> None:
        if not self.enabled:
            return
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.root / f"{key}.json").write_text(json.dumps({"response": response}), encoding="utf-8")


# --- planning -----------------------------------------------------------------------


@dataclass
class Chunk:
    text: str
    conversations: dict[int, Conversation]


def _render(idx: int, conv: Conversation) -> list[str]:
    date = conv.date.date().isoformat() if conv.date else "unknown date"
    head = f"### Conversation {idx} | {conv.source} | {date} | {truncate(conv.title or '', 80)}"
    lines = [head]
    for m in conv.messages:
        if m.role == "user":
            lines.append("USER: " + truncate(m.text, USER_MSG_CHARS))
        elif m.role == "assistant":
            lines.append("ASSISTANT: " + truncate(m.text, ASSISTANT_MSG_CHARS))
    return lines


def make_chunks(conversations: list[Conversation]) -> list[Chunk]:
    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_convs: dict[int, Conversation] = {}
    size = 0
    for idx, conv in enumerate(conversations, start=1):
        if not conv.user_messages:
            continue
        for line in _render(idx, conv):
            if size + len(line) > CHUNK_CHARS and cur:
                chunks.append(Chunk("\n".join(cur), cur_convs))
                cur, cur_convs, size = [], {}, 0
                if not line.startswith("### "):  # conversation continues in a new chunk
                    cur.append(_render(idx, conv)[0] + " (continued)")
            cur.append(line)
            cur_convs[idx] = conv
            size += len(line) + 1
    if cur:
        chunks.append(Chunk("\n".join(cur), cur_convs))
    return chunks


@dataclass
class Plan:
    chunks: list[Chunk]
    cached_calls: int
    new_calls: int
    input_tokens: int
    output_tokens: int
    reduce_calls: int

    def cost(self, provider: Provider) -> float | None:
        price = provider.price
        if price is None:
            return None
        return (
            self.input_tokens * price.input_per_mtok + self.output_tokens * price.output_per_mtok
        ) / 1_000_000


def plan(conversations: list[Conversation], provider: Provider, cache: Cache) -> Plan:
    chunks = make_chunks(conversations)
    cached = new = in_tok = 0
    for ch in chunks:
        if cache.get(cache.key(provider, MAP_SYSTEM, ch.text)) is not None:
            cached += 1
        else:
            new += 1
            in_tok += int((len(MAP_SYSTEM) + len(ch.text)) / CHARS_PER_TOKEN)
    # Rough guesses: ~1.5k output tokens per map call; reduce reads and rewrites candidates.
    map_out = new * 1500
    est_candidates = max(1, len(chunks) * 15)
    reduce_calls = max(len(SECTIONS), -(-est_candidates // REDUCE_BATCH)) if chunks else 0
    reduce_in = int(est_candidates * 40 / CHARS_PER_TOKEN * 4) if new else 0
    reduce_out = int(est_candidates * 0.6 * 40 / CHARS_PER_TOKEN * 4) if new else 0
    return Plan(
        chunks, cached, new, in_tok + reduce_in, map_out + reduce_out, reduce_calls if new else 0
    )


# --- running ------------------------------------------------------------------------


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise
        value = json.loads(m.group(0))
    if not isinstance(value, dict):
        raise json.JSONDecodeError("expected an object", text, 0)
    return value


def _call(
    provider: Provider, cache: Cache, system: str, user: str, schema: dict[str, Any]
) -> dict[str, Any]:
    key = cache.key(provider, system, user)
    cached = cache.get(key)
    if cached is not None:
        return _parse_json(cached)
    text = provider.complete(system, user, schema)
    data = _parse_json(text)  # only cache answers that parse
    cache.put(key, text)
    return data


def _valid_type(value: Any) -> MemoryType | None:
    return value if value in SECTION_OF_TYPE else None


def run(
    conversations: list[Conversation],
    provider: Provider,
    cache: Cache,
    *,
    progress: Callable[[str], None] = lambda _msg: None,
    warn: Callable[[str], None] = lambda _msg: None,
    reduce: bool = True,
) -> list[Memory]:
    chunks = make_chunks(conversations)
    candidates: list[Memory] = []
    failures: list[str] = []
    for n, ch in enumerate(chunks, start=1):
        progress(f"map {n}/{len(chunks)}")
        try:
            data = _call(provider, cache, MAP_SYSTEM, ch.text, MAP_SCHEMA)
        except (ProviderError, json.JSONDecodeError) as e:
            failures.append(str(e))
            if len(failures) == n == 3 or len(failures) == len(chunks):
                # Nothing works (provider down, bad key, unknown model): stop, don't
                # quietly write an empty memory file.
                raise ProviderError(f"every LLM call failed so far; last error: {e}") from e
            warn(f"chunk {n} skipped: {e}")
            continue
        for item in data.get("memories", []):
            if not isinstance(item, dict):
                continue
            type_ = _valid_type(item.get("type"))
            content = str(item.get("content") or "").strip()
            conv = ch.conversations.get(item.get("conversation"))  # type: ignore[arg-type]
            conf = item.get("confidence")
            if not type_ or not content or conv is None or not isinstance(conf, (int, float)):
                continue
            if conf < 0.6:
                continue
            candidates.append(
                make_memory(
                    type=type_,
                    content=content,
                    sources=[source_ref(conv)],
                    method="llm",
                    confidence=float(conf),
                    tags=["llm"],
                )
            )
    merged = combine(candidates)
    if not reduce or not merged:
        return merged
    return _reduce(merged, provider, cache, progress, warn)


def _reduce(
    memories: list[Memory],
    provider: Provider,
    cache: Cache,
    progress: Callable[[str], None],
    warn: Callable[[str], None],
) -> list[Memory]:
    out: list[Memory] = []
    for section in SECTIONS:
        items = sorted(
            (m for m in memories if m.section == section),
            key=lambda m: m.temporal.updated_at or m.temporal.created_at,
        )
        for start in range(0, len(items), REDUCE_BATCH):
            batch = items[start : start + REDUCE_BATCH]
            if len(batch) < 3:
                out.extend(batch)
                continue
            progress(f"reduce {section} ({len(batch)} items)")
            by_id = {m.id: m for m in batch}
            listing = "\n".join(f"{m.id} [{m.type}] {m.content}" for m in batch)
            try:
                data = _call(provider, cache, REDUCE_SYSTEM, listing, REDUCE_SCHEMA)
            except (ProviderError, json.JSONDecodeError) as e:
                warn(f"reduce of {section} skipped, keeping unconsolidated items: {e}")
                out.extend(batch)
                continue
            for item in data.get("memories", []):
                if not isinstance(item, dict):
                    continue
                parents = [by_id[i] for i in item.get("merged_from", []) if i in by_id]
                type_ = _valid_type(item.get("type"))
                content = str(item.get("content") or "").strip()
                if not parents or not type_ or not content:
                    continue
                sources = [s for p in parents for s in p.sources]
                conf = item.get("confidence")
                conf_f = (
                    float(conf)
                    if isinstance(conf, (int, float))
                    else max(p.confidence.current for p in parents)
                )
                out.append(
                    make_memory(
                        type=type_,
                        content=content,
                        sources=sources,
                        mentions=sum(p.mentions for p in parents),
                        method="llm",
                        confidence=conf_f,
                        tags=["llm"],
                    )
                )
    return combine(out)
