"""Gemini parser for Google Takeout "My Activity > Gemini Apps" (JSON format).

This is the least stable source. Takeout is an activity log, not a conversation
archive: each entry is one prompt/response exchange, and Google has shipped several
shapes. memferry accepts all variants seen in the wild and flags what it can't read:

* ``details: [{name: "Request"|"Response", value}]``
* ``userInteractions: [{userInteraction: {request, response}}]`` where request/response
  are JSON-encoded strings with nested arrays
* ``title: "Prompted <text>"`` with the answer in ``safeHtmlItem: [{html}]``
  (or ``subtitles: [{name}]``)

Entries are grouped into conversations by the id in ``titleUrl``
(``https://gemini.google.com/app/<id>`` or ``/app/c/<id>``) and sorted by ``time``.
Entries without an id are grouped per calendar day (heuristic, flagged in warnings).
The file name and folder are localized by Google (e.g. ``MeineAktivitäten.json``), so
files are recognized by content, not by name. Gemini's saved memories are not exported.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any

from memferry.models import Conversation, Message, ParsedExport
from memferry.parsers._io import ExportReader, html_to_text, parse_time

_CONV_ID = re.compile(r"gemini\.google\.com/app/(?:c/)?([A-Za-z0-9_-]+)")
# English prefix observed in exports; other languages are unknown, so we also accept
# titles without a prefix when the entry clearly carries a response.
_PROMPT_PREFIXES = ("Prompted ", "Asked ")
_NON_PROMPT_TITLES = {"Used Gemini Apps", "Gemini Apps", "Used Gemini"}


def _is_gemini_entry(e: Any) -> bool:
    if not isinstance(e, dict):
        return False
    header = str(e.get("header") or "")
    products = e.get("products") or []
    url = str(e.get("titleUrl") or "")
    return (
        "gemini" in header.lower()
        or "bard" in header.lower()
        or any("gemini" in str(p).lower() for p in products)
        or "gemini.google.com" in url
    )


def looks_like(data: Any) -> bool:
    return isinstance(data, list) and any(_is_gemini_entry(e) for e in data[:50])


def parse(reader: ExportReader) -> ParsedExport:
    result = ParsedExport(source="gemini", path=str(reader.path))
    entries: list[dict[str, Any]] = []
    for name in reader.json_names():
        try:
            data = reader.read_json(name)
        except Exception as e:
            result.warnings.append(str(e))
            continue
        if looks_like(data):
            entries.extend(e for e in data if _is_gemini_entry(e))
    if not entries:
        result.warnings.append(
            "No Gemini activity found. In Takeout, select My Activity > Gemini Apps and set "
            "the format to JSON (the default is HTML)."
        )
        return result

    groups: dict[str, list[tuple[Any, list[Message]]]] = defaultdict(list)
    unreadable = 0
    day_grouped = 0
    for entry in entries:
        msgs = _entry_messages(entry)
        if not msgs:
            unreadable += 1
            continue
        match = _CONV_ID.search(str(entry.get("titleUrl") or ""))
        when = parse_time(entry.get("time"))
        if match:
            key = match.group(1)
        else:
            day_grouped += 1
            key = f"day-{when.date().isoformat() if when else 'unknown'}"
        for m in msgs:
            m.created_at = when
        groups[key].append((when, msgs))

    if unreadable:
        result.warnings.append(f"{unreadable} Gemini entries had no readable prompt/response")
    if day_grouped:
        result.warnings.append(
            f"{day_grouped} Gemini entries had no conversation id; grouped by day (heuristic)"
        )

    for key, items in groups.items():
        items.sort(key=lambda t: (t[0] is None, t[0]))
        messages = [m for _, ms in items for m in ms]
        dates = [t for t, _ in items if t is not None]
        first_user = next((m.text for m in messages if m.role == "user"), "")
        result.conversations.append(
            Conversation(
                id=f"gemini-{key}",
                source="gemini",
                title=(first_user[:80] or None),
                created_at=min(dates) if dates else None,
                updated_at=max(dates) if dates else None,
                messages=messages,
            )
        )
    result.conversations.sort(key=lambda c: (c.created_at is None, c.created_at))
    return result


def _strings(node: Any) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        return [s for x in node for s in _strings(x)]
    if isinstance(node, dict):
        return [s for x in node.values() for s in _strings(x)]
    return []


def _decode_blob(blob: Any) -> str:
    """userInteraction request/response: JSON strings of nested arrays. Take the longest
    human-looking string (heuristic: real exports bury the text among ids and enums)."""
    if not isinstance(blob, str) or not blob.strip():
        return ""
    try:
        candidates = _strings(json.loads(blob))
    except json.JSONDecodeError:
        return blob.strip()
    texts = [s.strip() for s in candidates if " " in s.strip() or len(s.strip()) > 40]
    return max(texts, key=len) if texts else ""


def _entry_messages(e: dict[str, Any]) -> list[Message]:
    user, answer = "", ""
    details = e.get("details")
    if isinstance(details, list):
        for d in details:
            if not isinstance(d, dict):
                continue
            name = str(d.get("name") or "").lower()
            value = d.get("value")
            if not isinstance(value, str):
                continue
            if name in ("request", "prompt"):
                user = value
            elif name in ("response", "answer"):
                answer = value
    interactions = e.get("userInteractions")
    if not user and isinstance(interactions, list):
        for item in interactions:
            ui = item.get("userInteraction") if isinstance(item, dict) else None
            if isinstance(ui, dict):
                user = user or _decode_blob(ui.get("request"))
                answer = answer or _decode_blob(ui.get("response"))
    title = str(e.get("title") or "").strip()
    if not user and title and title not in _NON_PROMPT_TITLES:
        for prefix in _PROMPT_PREFIXES:
            if title.startswith(prefix):
                user = title[len(prefix) :]
                break
        else:
            if e.get("safeHtmlItem") or e.get("subtitles"):
                user = title
    if not answer:
        html_items = e.get("safeHtmlItem")
        if isinstance(html_items, list):
            answer = "\n\n".join(
                html_to_text(h["html"])
                for h in html_items
                if isinstance(h, dict) and isinstance(h.get("html"), str)
            )
    if not answer:
        subs = e.get("subtitles")
        if isinstance(subs, list):
            answer = "\n".join(
                s["name"] for s in subs if isinstance(s, dict) and isinstance(s.get("name"), str)
            )
    msgs: list[Message] = []
    if user.strip():
        msgs.append(Message(role="user", text=user.strip()))
    if answer.strip():
        msgs.append(Message(role="assistant", text=answer.strip()))
    return msgs
