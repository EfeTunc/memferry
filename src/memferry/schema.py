"""The portable memory format.

memferry writes Portable AI Memory (PAM) v1.0 stores
(https://portable-ai-memory.org/spec/v1.0). Anything PAM has no field for lives under
``memory.metadata.memferry`` (PAM allows extra keys in ``metadata``), so every file
memferry writes is a valid PAM file and every PAM file can be read back.

The human-facing grouping is five sections, mapped onto PAM memory types:

=============  ==============================================
section        PAM types
=============  ==============================================
identity       identity, skill, environment
preferences    preference, instruction
projects       project, goal
people         relationship
facts          fact, context, custom
=============  ==============================================

See docs/FORMAT.md for the full profile.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import rfc8785
from pydantic import BaseModel, ConfigDict, Field

from memferry import __version__
from memferry.models import Conversation
from memferry.textutil import detect_language, truncate

PAM_SCHEMA = "portable-ai-memory"
PAM_VERSION = "1.0"
PAM_SPEC_URI = "https://portable-ai-memory.org/spec/v1.0"
PROFILE_VERSION = "1"  # version of memferry's metadata profile on top of PAM
EXTRACTOR = f"memferry/{__version__}"

MemoryType = Literal[
    "fact",
    "preference",
    "skill",
    "context",
    "relationship",
    "goal",
    "instruction",
    "identity",
    "environment",
    "project",
    "custom",
]
Section = Literal["identity", "preferences", "projects", "people", "facts"]
SECTIONS: tuple[Section, ...] = ("identity", "preferences", "projects", "people", "facts")
SECTION_TITLES: dict[Section, str] = {
    "identity": "Identity",
    "preferences": "Preferences",
    "projects": "Ongoing projects",
    "people": "People",
    "facts": "Facts",
}
SECTION_OF_TYPE: dict[str, Section] = {
    "identity": "identity",
    "skill": "identity",
    "environment": "identity",
    "preference": "preferences",
    "instruction": "preferences",
    "project": "projects",
    "goal": "projects",
    "relationship": "people",
    "fact": "facts",
    "context": "facts",
    "custom": "facts",
}
ExtractionMethod = Literal[
    "llm_inference", "explicit_user_input", "api_export", "browser_extraction", "manual"
]
Method = Literal["native", "explicit", "heuristic", "llm"]


class _Open(BaseModel):
    """Keeps unknown fields so foreign PAM files round-trip losslessly."""

    model_config = ConfigDict(extra="allow")


class Confidence(_Open):
    initial: float = 0.5
    current: float = 0.5
    decay_model: Literal["time_linear", "time_exponential", "none"] | None = "none"
    last_reinforced: datetime | None = None


class Temporal(_Open):
    created_at: datetime
    updated_at: datetime | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    superseded_by: str | None = None


class Provenance(_Open):
    platform: str
    platform_user_id: str | None = None
    conversation_ref: str | None = None
    message_ref: str | None = None
    extraction_method: ExtractionMethod | None = None
    extracted_at: datetime | None = None
    extractor: str | None = EXTRACTOR


class SourceRef(BaseModel):
    """One piece of evidence for a memory (memferry extension)."""

    platform: str
    conversation_ref: str | None = None
    title: str | None = None
    date: datetime | None = None


class Memory(_Open):
    id: str
    type: MemoryType
    custom_type: str | None = None
    status: Literal["active", "superseded", "deprecated", "retracted", "archived"] = "active"
    content: str = Field(min_length=1)
    content_hash: str
    summary: str | None = None
    tags: list[str] = Field(default_factory=list)
    confidence: Confidence = Field(default_factory=Confidence)
    temporal: Temporal
    provenance: Provenance
    metadata: dict[str, Any] = Field(default_factory=dict)

    # --- memferry extension helpers -------------------------------------------------
    @property
    def ext(self) -> dict[str, Any]:
        value = self.metadata.setdefault("memferry", {})
        assert isinstance(value, dict)
        return value

    @property
    def section(self) -> Section:
        return SECTION_OF_TYPE.get(self.type, "facts")

    @property
    def sources(self) -> list[SourceRef]:
        return [SourceRef.model_validate(s) for s in self.ext.get("sources", [])]

    @property
    def mentions(self) -> int:
        return int(self.ext.get("mentions", max(1, len(self.ext.get("sources", [])))))

    @property
    def score(self) -> float:
        """Priority for rendering: confidence first, then how often it came up."""
        return self.confidence.current + min(self.mentions, 20) / 100


class Owner(_Open):
    id: str
    did: str | None = None
    created_at: datetime | None = None


class Integrity(_Open):
    canonicalization: Literal["RFC8785"] = "RFC8785"
    checksum: str
    total_memories: int


class MemoryStore(_Open):
    schema_: Literal["portable-ai-memory"] = Field(default="portable-ai-memory", alias="schema")
    schema_version: str = PAM_VERSION
    spec_uri: str | None = PAM_SPEC_URI
    export_id: str | None = None
    exported_by: str | None = EXTRACTOR
    export_date: datetime | None = None
    owner: Owner
    memories: list[Memory] = Field(default_factory=list)
    conversations_index: list[dict[str, Any]] = Field(default_factory=list)
    integrity: Integrity | None = None

    model_config = ConfigDict(extra="allow", populate_by_name=True)


# --- hashing -------------------------------------------------------------------------


def normalize_content(content: str) -> str:
    """PAM spec section 6.1 normalization."""
    text = content.strip().lower()
    text = unicodedata.normalize("NFC", text)
    return " ".join(text.split())


def content_hash(content: str) -> str:
    digest = hashlib.sha256(normalize_content(content).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _tag(value: str) -> str | None:
    t = re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-_")
    return t or None


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


# --- construction --------------------------------------------------------------------


def make_memory(
    *,
    type: MemoryType,
    content: str,
    sources: list[SourceRef],
    method: Method,
    confidence: float,
    mentions: int | None = None,
    tags: list[str] | None = None,
    summary: str | None = None,
) -> Memory:
    """Build a PAM memory with memferry provenance metadata."""
    content = " ".join(content.split())
    h = content_hash(content)
    dated = sorted(s.date for s in sources if s.date)
    created = dated[0] if dated else now()
    updated = dated[-1] if dated else None
    newest = max(sources, key=lambda s: (s.date is not None, s.date)) if sources else None
    extraction: ExtractionMethod | None = {
        "native": "api_export",
        "explicit": "explicit_user_input",
        "llm": "llm_inference",
        "heuristic": None,
    }[method]
    clean_tags = sorted({t for raw in (tags or []) if (t := _tag(raw))})
    meta: dict[str, Any] = {
        "memferry": {
            "profile_version": PROFILE_VERSION,
            "section": SECTION_OF_TYPE[type],
            "method": method,
            "mentions": mentions if mentions is not None else max(1, len(sources)),
            "sources": [s.model_dump(mode="json") for s in sources],
        }
    }
    lang = detect_language(content)
    if lang:
        meta["language"] = lang
    conf = round(max(0.0, min(1.0, confidence)), 2)
    return Memory(
        id=f"mem-{h[7:23]}",
        type=type,
        content=content,
        content_hash=h,
        summary=summary,
        tags=clean_tags,
        confidence=Confidence(
            initial=conf, current=conf, decay_model="none", last_reinforced=updated or created
        ),
        temporal=Temporal(created_at=created, updated_at=updated, valid_from=created),
        provenance=Provenance(
            platform=newest.platform if newest else "memferry",
            conversation_ref=newest.conversation_ref if newest else None,
            extraction_method=extraction,
            extracted_at=now(),
        ),
        metadata=meta,
    )


def source_ref(conv: Conversation) -> SourceRef:
    return SourceRef(
        platform=conv.source, conversation_ref=conv.id, title=conv.title, date=conv.date
    )


def build_store(
    memories: list[Memory],
    conversations: list[Conversation] | None = None,
    owner_id: str | None = None,
) -> MemoryStore:
    store = MemoryStore(
        export_id=str(uuid.uuid4()),
        export_date=now(),
        owner=Owner(id=owner_id or str(uuid.uuid4()), created_at=now()),
        memories=memories,
    )
    if conversations:
        store.conversations_index = conversation_index(memories, conversations)
    return finalize(store)


def conversation_index(
    memories: list[Memory], conversations: list[Conversation]
) -> list[dict[str, Any]]:
    """PAM conversations_index for conversations that back at least one memory."""
    derived: dict[tuple[str, str], list[str]] = {}
    for m in memories:
        for s in m.sources:
            if s.conversation_ref:
                derived.setdefault((s.platform, s.conversation_ref), []).append(m.id)
    out = []
    for c in conversations:
        key = (c.source, c.id)
        if key not in derived or c.date is None:
            continue
        temporal: dict[str, Any] = {"created_at": c.date.isoformat()}
        if c.updated_at:
            temporal["updated_at"] = c.updated_at.isoformat()
        out.append(
            {
                "id": c.id,
                "platform": c.source,
                "title": c.title,
                "message_count": len(c.messages),
                "temporal": temporal,
                "derived_memories": sorted(set(derived[key])),
            }
        )
    return out


def finalize(store: MemoryStore) -> MemoryStore:
    """Recompute the PAM integrity block (RFC 8785 canonical JSON of memories, by id)."""
    dumped = [m.model_dump(mode="json", by_alias=True) for m in store.memories]
    ordered: list[dict[str, Any]] = sorted(dumped, key=lambda m: str(m["id"]))
    canonical = rfc8785.dumps(ordered)
    store.integrity = Integrity(
        checksum="sha256:" + hashlib.sha256(canonical).hexdigest(),
        total_memories=len(store.memories),
    )
    return store


# --- IO ------------------------------------------------------------------------------


class FormatError(Exception):
    pass


def store_to_dict(store: MemoryStore) -> dict[str, Any]:
    return store.model_dump(mode="json", by_alias=True)


def save_store(store: MemoryStore, path: str | Path, *, markdown: bool = True) -> list[Path]:
    """Write ``memory.json`` and, next to it, the human-readable ``memory.md``."""
    path = Path(path)
    finalize(store)
    path.write_text(
        json.dumps(store_to_dict(store), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    written = [path]
    if markdown:
        md = path.with_suffix(".md")
        md.write_text(to_markdown(store), encoding="utf-8")
        written.append(md)
    return written


def load_store(path: str | Path) -> MemoryStore:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FormatError(f"{path}: cannot read JSON ({e})") from e
    if not isinstance(data, dict) or data.get("schema") != PAM_SCHEMA:
        raise FormatError(f"{path}: not a Portable AI Memory file (schema != {PAM_SCHEMA!r})")
    major = str(data.get("schema_version", "")).split(".")[0]
    if major != PAM_VERSION.split(".")[0]:
        raise FormatError(f"{path}: unsupported PAM schema_version {data.get('schema_version')}")
    try:
        return MemoryStore.model_validate(data)
    except Exception as e:
        raise FormatError(f"{path}: invalid memory file: {e}") from e


def to_markdown(store: MemoryStore) -> str:
    lines = [
        "# Portable AI memory",
        "",
        f"_Generated by {store.exported_by or 'memferry'} on "
        f"{(store.export_date or now()).date().isoformat()} · "
        f"{len(store.memories)} memories · format: Portable AI Memory {store.schema_version}_",
        "",
    ]
    by_section: dict[Section, list[Memory]] = {s: [] for s in SECTIONS}
    for m in store.memories:
        if m.status == "active":
            by_section[m.section].append(m)
    for section in SECTIONS:
        items = sorted(by_section[section], key=lambda m: -m.score)
        if not items:
            continue
        lines += [f"## {SECTION_TITLES[section]}", ""]
        for m in items:
            lines.append(f"- {m.content}")
            lines.append(f"  <sub>{_evidence(m)}</sub>")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _evidence(m: Memory) -> str:
    srcs = m.sources
    parts = [f"{m.ext.get('method', 'unknown')}", f"confidence {m.confidence.current:.2f}"]
    if srcs:
        s = max(srcs, key=lambda s: (s.date is not None, s.date))
        where = s.platform
        if s.title:
            where += f' · "{truncate(s.title, 60)}"'
        if s.date:
            where += f" · {s.date.date().isoformat()}"
        parts.append(where)
        if len(srcs) > 1:
            parts.append(f"+{len(srcs) - 1} more source(s)")
    return " — ".join(parts)
