"""Claude (claude.ai) export parser.

Format (unofficial, verified against community documentation and PAM importer notes,
Dec 2026). The zip usually contains:

* ``conversations.json``: array of ``{uuid, name, summary?, created_at, updated_at,
  chat_messages: [...]}``. Messages carry ``sender`` (``human`` | ``assistant``), ``text``
  and ``content`` blocks (``text``, ``thinking``, ``tool_use``, ``tool_result``,
  ``token_budget``). Conversations are linear.
* ``memories.json``: a one-element array ``[{conversations_memory, project_memories,
  account_uuid}]``. Reported as present in some exports and absent in others.
* ``projects.json`` (array) or ``projects/<uuid>.json`` (one per project): ``uuid``,
  ``name``, ``description``, ``prompt_template``, ``docs``.
* ``users.json``: account details. memferry ignores it on purpose (pure PII).
"""

from __future__ import annotations

from typing import Any

from memferry.models import Conversation, Message, NativeMemory, ParsedExport
from memferry.parsers._io import ExportError, ExportReader, parse_time


def looks_like(data: Any) -> bool:
    return isinstance(data, list) and any(
        isinstance(c, dict) and isinstance(c.get("chat_messages"), list) for c in data[:20]
    )


def parse(reader: ExportReader) -> ParsedExport:
    result = ParsedExport(source="claude", path=str(reader.path))
    files = reader.find(r"conversations(-\d+)?\.json")
    if not files:
        raise ExportError("no conversations.json found in Claude export")
    for name in files:
        data = reader.read_json(name)
        if not isinstance(data, list):
            result.warnings.append(f"{name}: expected a JSON array, got {type(data).__name__}")
            continue
        for i, raw in enumerate(data):
            if not isinstance(raw, dict):
                result.warnings.append(f"{name}[{i}]: not an object, skipped")
                continue
            try:
                conv = _parse_conversation(raw)
            except Exception as e:  # defensive
                result.warnings.append(
                    f"{name}[{i}]: could not parse ({e.__class__.__name__}: {e})"
                )
                continue
            if conv.messages:
                result.conversations.append(conv)

    projects = _read_projects(reader, result)
    result.native_memories.extend(_project_memories(projects))
    result.native_memories.extend(_read_memories(reader, result, projects))
    return result


def _message_text(msg: dict[str, Any]) -> str:
    blocks = msg.get("content")
    if isinstance(blocks, list) and blocks:
        texts = [
            b["text"]
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
        joined = "\n".join(t for t in texts if t.strip()).strip()
        if joined:
            return joined
    text = msg.get("text")
    return text.strip() if isinstance(text, str) else ""


def _parse_conversation(raw: dict[str, Any]) -> Conversation:
    conv = Conversation(
        id=str(raw.get("uuid") or raw.get("id") or f"claude-{id(raw)}"),
        source="claude",
        title=raw.get("name") if isinstance(raw.get("name"), str) and raw.get("name") else None,
        created_at=parse_time(raw.get("created_at")),
        updated_at=parse_time(raw.get("updated_at")),
    )
    for msg in raw.get("chat_messages") or []:
        if not isinstance(msg, dict):
            continue
        sender = msg.get("sender") or msg.get("role")
        if sender in ("human", "user"):
            role = "user"
        elif sender == "assistant":
            role = "assistant"
        else:
            continue
        text = _message_text(msg)
        if text:
            conv.messages.append(
                Message(
                    id=str(msg.get("uuid") or ""),
                    role=role,  # type: ignore[arg-type]
                    text=text,
                    created_at=parse_time(msg.get("created_at")) or conv.created_at,
                )
            )
    return conv


def _read_projects(reader: ExportReader, result: ParsedExport) -> list[dict[str, Any]]:
    projects: list[dict[str, Any]] = []
    for name in reader.names():
        lower = name.lower()
        single = lower.rsplit("/", 1)[-1] == "projects.json"
        per_file = "/projects/" in f"/{lower}" and lower.endswith(".json")
        if not (single or per_file):
            continue
        try:
            data = reader.read_json(name)
        except ExportError as e:
            result.warnings.append(str(e))
            continue
        items = data if isinstance(data, list) else [data]
        projects.extend(p for p in items if isinstance(p, dict))
    return projects


def _project_memories(projects: list[dict[str, Any]]) -> list[NativeMemory]:
    out: list[NativeMemory] = []
    for p in projects:
        name = p.get("name") if isinstance(p.get("name"), str) else None
        if not name or p.get("is_starter_project"):
            continue
        raw_desc = p.get("description")
        desc = raw_desc if isinstance(raw_desc, str) else ""
        text = f"Project '{name}'" + (f": {desc.strip()}" if desc.strip() else "")
        out.append(
            NativeMemory(
                source="claude",
                kind="project",
                text=text,
                ref=str(p.get("uuid") or "") or None,
                label=f"Claude project: {name}",
                created_at=parse_time(p.get("created_at")),
            )
        )
        prompt = p.get("prompt_template")
        if isinstance(prompt, str) and prompt.strip():
            out.append(
                NativeMemory(
                    source="claude",
                    # Project instructions apply inside that project only, so they are kept
                    # as project context rather than as a global preference.
                    kind="project",
                    text=f"In the '{name}' project the user asked: {prompt.strip()}",
                    ref=str(p.get("uuid") or "") or None,
                    label=f"Claude project instructions: {name}",
                    created_at=parse_time(p.get("created_at")),
                )
            )
    return out


def _read_memories(
    reader: ExportReader, result: ParsedExport, projects: list[dict[str, Any]]
) -> list[NativeMemory]:
    names = {str(p.get("uuid")): str(p.get("name")) for p in projects if p.get("uuid")}
    out: list[NativeMemory] = []
    for fname in reader.names():
        lower = fname.lower()
        if not (
            lower.rsplit("/", 1)[-1] == "memories.json"
            or ("/memories/" in f"/{lower}" and lower.endswith(".json"))
        ):
            continue
        try:
            data = reader.read_json(fname)
        except ExportError as e:
            result.warnings.append(str(e))
            continue
        for item in data if isinstance(data, list) else [data]:
            if not isinstance(item, dict):
                continue
            general = item.get("conversations_memory")
            if isinstance(general, str) and general.strip():
                out.append(
                    NativeMemory(
                        source="claude",
                        kind="context",
                        text=general.strip(),
                        label="Claude memory",
                    )
                )
            per_project = item.get("project_memories")
            if isinstance(per_project, dict):
                for uuid, text in per_project.items():
                    if isinstance(text, str) and text.strip():
                        out.append(
                            NativeMemory(
                                source="claude",
                                kind="project",
                                text=text.strip(),
                                ref=uuid,
                                label=f"Claude project memory: {names.get(uuid, uuid)}",
                            )
                        )
    return out
