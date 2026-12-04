"""Microsoft Copilot activity parser for Privacy Dashboard CSV exports.

The PAM importer mappings (``importer-mappings.md`` on the ``master`` branch, checked
Dec 2026) document two verified layouts:

* ``copilot-activity-history.csv``: ``Conversation, Time, Author, Message`` with ISO
  timestamps and authors ``user`` / ``AI``.
* ``copilot-chat-activity.csv`` and the Microsoft 365 variant:
  ``CreatedAt, MessageContent, Author, ChatName`` with timestamps such as
  ``2/17/2026 14:36:11 +00:00``.

The CSV has no conversation or message IDs. Rows are therefore grouped by the
conversation title within each file, starting a new conversation after a 30-minute gap.
That session boundary is a heuristic; exports that interleave long-running sessions may
need a different threshold. Windows prompt-only CSVs are intentionally ignored because
they contain only one side of the conversation.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from memferry.models import Conversation, Message, ParsedExport
from memferry.parsers._io import CsvRows, ExportError, ExportReader, parse_time

Layout = Literal["activity", "chat"]
_SESSION_GAP = timedelta(minutes=30)
_KNOWN_FILENAMES: dict[str, Layout] = {
    "copilot-activity-history.csv": "activity",
    "copilot-chat-activity.csv": "chat",
    "copilot-in-microsoft-365-apps-activity.csv": "chat",
}


def _key(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _layout(keys: Iterable[Any]) -> Layout | None:
    normalized = {_key(key) for key in keys}
    if {"conversation", "time", "author", "message"} <= normalized:
        return "activity"
    if {"createdat", "messagecontent", "author", "chatname"} <= normalized:
        return "chat"
    return None


def looks_like(data: Any) -> bool:
    """Accept a CsvRows table, a header sequence, a row mapping, or a list of rows."""
    if isinstance(data, CsvRows) and _layout(data.fieldnames):
        return True
    if isinstance(data, dict):
        return _layout(data.keys()) is not None
    if isinstance(data, (list, tuple)):
        if data and all(isinstance(item, str) for item in data):
            return _layout(data) is not None
        return any(isinstance(row, dict) and _layout(row) for row in data[:20])
    return False


def is_known_filename(name: str) -> bool:
    return name.rsplit("/", 1)[-1].lower() in _KNOWN_FILENAMES


def _filename_layout(name: str) -> Layout | None:
    return _KNOWN_FILENAMES.get(name.rsplit("/", 1)[-1].lower())


def _parse_time_value(value: str) -> datetime | None:
    text = value.strip()
    if not text:
        return None
    for fmt in ("%m/%d/%Y %H:%M:%S %z", "%m/%d/%Y %H:%M %z"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return parse_time(text)


@dataclass
class _Session:
    conversation: Conversation
    last_at: datetime | None


def parse(reader: ExportReader) -> ParsedExport:
    result = ParsedExport(source="copilot", path=str(reader.path))
    recognized_files = 0
    for name in reader.find(r".+\.csv"):
        try:
            rows = reader.read_csv(name)
        except ExportError as e:
            result.warnings.append(str(e))
            continue
        layout = _layout(rows.fieldnames) or _layout(rows[0] if rows else {})
        if layout is None and not rows.fieldnames:
            layout = _filename_layout(name)
        if layout is None:
            continue
        recognized_files += 1
        _parse_file(name, rows, result)

    if not recognized_files:
        raise ExportError(
            "no recognized Copilot CSV activity files found; expected "
            "copilot-activity-history.csv or copilot-chat-activity.csv"
        )
    result.conversations.sort(key=lambda c: (c.created_at is None, c.created_at))
    return result


def _parse_file(name: str, rows: CsvRows, result: ParsedExport) -> None:
    sessions: list[_Session] = []
    current: dict[str, _Session] = {}
    sequence: dict[str, int] = {}
    missing_titles = 0
    bad_timestamps = 0

    for raw_row in rows:
        row = {_key(key): value for key, value in raw_row.items()}
        title = row.get("conversation") or row.get("chatname") or ""
        raw_time = row.get("time") or row.get("createdat") or ""
        author = row.get("author") or ""
        text = (row.get("message") or row.get("messagecontent") or "").strip()
        if not text:
            continue
        when = _parse_time_value(raw_time)
        if raw_time.strip() and when is None:
            bad_timestamps += 1
        if not title:
            missing_titles += 1
        title_key = title.strip()

        session = current.get(title_key)
        if (
            session is not None
            and when is not None
            and session.last_at is not None
            and when - session.last_at > _SESSION_GAP
        ):
            session = None
        if session is None:
            index = sequence.get(title_key, 0)
            sequence[title_key] = index + 1
            digest = hashlib.sha256(f"{name}\0{title_key}\0{index}".encode()).hexdigest()[:16]
            session = _Session(
                conversation=Conversation(
                    id=f"copilot-{digest}",
                    source="copilot",
                    title=title_key or None,
                ),
                last_at=None,
            )
            current[title_key] = session
            sessions.append(session)

        role = "user" if author.strip().lower() in {"user", "human"} else "assistant"
        session.conversation.messages.append(
            Message(role=role, text=text, created_at=when)  # type: ignore[arg-type]
        )
        if when is not None:
            created = session.conversation.created_at
            updated = session.conversation.updated_at
            session.conversation.created_at = min(created, when) if created else when
            session.conversation.updated_at = max(updated, when) if updated else when
            if session.last_at is None or when > session.last_at:
                session.last_at = when

    result.conversations.extend(s.conversation for s in sessions)
    if missing_titles:
        result.warnings.append(
            f"{name}: {missing_titles} message rows had no conversation title; "
            "they were grouped as untitled sessions"
        )
    if bad_timestamps:
        result.warnings.append(
            f"{name}: {bad_timestamps} message rows had unrecognized timestamps; "
            "the messages were kept without those timestamps"
        )
