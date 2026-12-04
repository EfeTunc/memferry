"""Source detection and loading. One module per source, all returning ``ParsedExport``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path, PurePosixPath

from memferry.models import ParsedExport, Source
from memferry.parsers import chatgpt, claude, copilot, gemini
from memferry.parsers._io import ExportError, ExportReader

__all__ = ["ExportError", "detect_source", "load_export"]

_PARSERS: dict[str, Callable[[ExportReader], ParsedExport]] = {
    "chatgpt": chatgpt.parse,
    "claude": claude.parse,
    "gemini": gemini.parse,
    "copilot": copilot.parse,
}


def detect_source(reader: ExportReader) -> Source:
    """Work out which assistant an export came from, by content rather than file name."""
    conv_files = reader.find(r"conversations(-\d+)?\.json")
    basenames = {PurePosixPath(n).name.lower() for n in reader.names()}
    if conv_files:
        data = reader.read_json(conv_files[0])
        if chatgpt.looks_like(data):
            return "chatgpt"
        if claude.looks_like(data):
            return "claude"
        # Empty or unusual conversations file: fall back to sibling files.
        if basenames & {"memories.json", "projects.json", "users.json"}:
            return "claude"
        if basenames & {"chat.html", "user.json", "message_feedback.json"}:
            return "chatgpt"
    for name in reader.find(r".+\.csv"):
        try:
            rows = reader.read_csv(name)
        except ExportError:
            if copilot.is_known_filename(name):
                return "copilot"
            continue
        if copilot.looks_like(rows) or (not rows.fieldnames and copilot.is_known_filename(name)):
            return "copilot"
    for name in reader.json_names():
        try:
            if gemini.looks_like(reader.read_json(name)):
                return "gemini"
        except ExportError:
            continue
    raise ExportError(
        f"Could not tell which assistant {reader.path} came from. Expected a ChatGPT or "
        "Claude export (with conversations.json), Google Takeout Gemini activity in JSON "
        "format, or Copilot activity CSV files. Pass --source to force one."
    )


def load_export(path: str | Path, source: Source | None = None) -> ParsedExport:
    with ExportReader(path) as reader:
        src = source or detect_source(reader)
        return _PARSERS[src](reader)
