"""ChatGPT export parser.

Format (unofficial, verified against community documentation, Dec 2026):

* ``conversations.json``: a JSON array of conversations. Newer exports may instead ship
  numbered files such as ``conversations-000.json`` (reported since ~April 2026,
  unconfirmed by OpenAI). Both are read.
* Each conversation has ``id`` (or ``conversation_id``), ``title``, ``create_time`` and
  ``update_time`` (Unix epoch floats), ``current_node`` and ``mapping``.
* ``mapping`` is a tree (sometimes a DAG with orphans): node id -> ``{id, parent,
  children, message}``. Editing a message creates a sibling branch. We follow the branch
  that ends at ``current_node`` (what the user last saw); if that is missing we fall back
  to the most recent leaf.
* ``message.content.content_type`` is usually ``text`` or ``multimodal_text`` with a
  ``parts`` list (strings, dicts for images, sometimes nulls). ``user_editable_context``
  carries the user's custom instructions. Other types (``code``, ``thoughts``,
  ``reasoning_recap``, ``tether_*``, ``execution_output`` ...) are skipped.
* Saved ChatGPT memories are NOT part of the export (as of 2026).
"""

from __future__ import annotations

from typing import Any

from memferry.models import Conversation, Message, NativeMemory, ParsedExport, Role
from memferry.parsers._io import ExportError, ExportReader, parse_time

CONVERSATION_FILES = r"conversations(-\d+)?\.json"
_TEXT_TYPES = {"text", "multimodal_text"}
_ROLES: dict[str, Role] = {
    "user": "user",
    "assistant": "assistant",
    "system": "system",
    "tool": "tool",
}


def looks_like(data: Any) -> bool:
    return isinstance(data, list) and any(
        isinstance(c, dict) and isinstance(c.get("mapping"), dict) for c in data[:20]
    )


def parse(reader: ExportReader) -> ParsedExport:
    result = ParsedExport(source="chatgpt", path=str(reader.path))
    files = reader.find(CONVERSATION_FILES)
    if not files:
        raise ExportError("no conversations.json found in ChatGPT export")
    seen_instructions: set[str] = set()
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
                conv, natives = _parse_conversation(raw)
            except Exception as e:  # defensive: one bad conversation must not kill the run
                result.warnings.append(
                    f"{name}[{i}]: could not parse ({e.__class__.__name__}: {e})"
                )
                continue
            for nm in natives:
                if nm.text not in seen_instructions:
                    seen_instructions.add(nm.text)
                    result.native_memories.append(nm)
            if conv.messages:
                result.conversations.append(conv)
    return result


def _active_path(mapping: dict[str, Any], current: Any) -> list[dict[str, Any]]:
    """Nodes from root to the active leaf."""
    start = current if isinstance(current, str) and current in mapping else None
    if start is None:
        leaves = [k for k, n in mapping.items() if isinstance(n, dict) and not n.get("children")]

        def leaf_time(k: str) -> float:
            msg = (mapping[k] or {}).get("message") or {}
            t = msg.get("create_time")
            return float(t) if isinstance(t, (int, float)) else 0.0

        start = max(leaves, key=leaf_time) if leaves else None
    path: list[dict[str, Any]] = []
    seen: set[str] = set()
    node_id = start
    while isinstance(node_id, str) and node_id in mapping and node_id not in seen:
        seen.add(node_id)
        node = mapping[node_id]
        if not isinstance(node, dict):
            break
        path.append(node)
        node_id = node.get("parent")
    path.reverse()
    return path


def _content_text(content: dict[str, Any]) -> str:
    parts = content.get("parts")
    if isinstance(parts, list):
        texts = [p for p in parts if isinstance(p, str)]
        # Some multimodal parts are dicts carrying text (e.g. {"text": ...}).
        texts += [
            p["text"] for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
        return "\n".join(t for t in texts if t.strip()).strip()
    text = content.get("text")
    return text.strip() if isinstance(text, str) else ""


def _parse_conversation(raw: dict[str, Any]) -> tuple[Conversation, list[NativeMemory]]:
    conv_id = str(raw.get("id") or raw.get("conversation_id") or "")
    mapping = raw.get("mapping") or {}
    if not isinstance(mapping, dict):
        mapping = {}
    conv = Conversation(
        id=conv_id or f"chatgpt-{id(raw)}",
        source="chatgpt",
        title=raw.get("title") if isinstance(raw.get("title"), str) else None,
        created_at=parse_time(raw.get("create_time")),
        updated_at=parse_time(raw.get("update_time")),
    )
    natives: list[NativeMemory] = []
    for node in _active_path(mapping, raw.get("current_node")):
        msg = node.get("message")
        if not isinstance(msg, dict):
            continue
        raw_content = msg.get("content")
        content: dict[str, Any] = raw_content if isinstance(raw_content, dict) else {}
        ctype = content.get("content_type")
        if ctype == "user_editable_context":
            natives.extend(_custom_instructions(content, conv))
            continue
        role = _ROLES.get(((msg.get("author") or {}).get("role")) or "")
        if role is None or role in ("system", "tool"):
            continue
        meta = msg.get("metadata") or {}
        if isinstance(meta, dict) and meta.get("is_visually_hidden_from_conversation"):
            continue
        if msg.get("recipient") not in (None, "all"):
            continue  # tool call addressed to a plugin/browser, not prose
        if ctype not in _TEXT_TYPES:
            continue
        text = _content_text(content)
        if text:
            conv.messages.append(
                Message(
                    id=str(msg.get("id") or node.get("id") or ""),
                    role=role,
                    text=text,
                    created_at=parse_time(msg.get("create_time")) or conv.created_at,
                )
            )
    return conv, natives


def _custom_instructions(content: dict[str, Any], conv: Conversation) -> list[NativeMemory]:
    out: list[NativeMemory] = []
    for key, kind, label in (
        ("user_profile", "context", "ChatGPT custom instructions: about me"),
        ("user_instructions", "instruction", "ChatGPT custom instructions: how to respond"),
    ):
        value = content.get(key)
        if isinstance(value, str) and value.strip():
            out.append(
                NativeMemory(
                    source="chatgpt",
                    kind=kind,  # type: ignore[arg-type]
                    text=_strip_wrapper(value),
                    ref=conv.id,
                    label=label,
                    created_at=conv.created_at,
                )
            )
    return out


def _strip_wrapper(value: str) -> str:
    """ChatGPT wraps custom instructions in a system preamble with a fenced block.

    Keep only what the user wrote: the content of the last ``` fence, if there is one.
    """
    if "```" in value:
        chunks = value.split("```")
        if len(chunks) >= 3:
            inner = chunks[-2].strip()
            if inner:
                return inner
    return value.strip()
