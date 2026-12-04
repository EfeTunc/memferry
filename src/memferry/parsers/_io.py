"""Read export files from a .zip, a folder or a single JSON file without extracting to disk."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from collections.abc import Iterator, Sequence
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import Any, ClassVar

MAX_MEMBER_BYTES = 2 * 1024**3  # refuse single files bigger than 2 GiB (zip bomb guard)


class ExportError(Exception):
    """The input could not be read as an export."""


class CsvRows(list[dict[str, str]]):
    """CSV rows plus the original header, which remains available for empty files."""

    def __init__(self, fieldnames: Sequence[str] | None = None) -> None:
        super().__init__()
        self.fieldnames = list(fieldnames or [])


class ExportReader:
    """Uniform view over a zip archive, a directory or one file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        if not self.path.exists():
            raise ExportError(f"{self.path} does not exist")
        self._zip: zipfile.ZipFile | None = None
        self._files: dict[str, Path] = {}
        if self.path.is_dir():
            for p in sorted(self.path.rglob("*")):
                if p.is_file():
                    self._files[p.relative_to(self.path).as_posix()] = p
        elif zipfile.is_zipfile(self.path):
            self._zip = zipfile.ZipFile(self.path)
        else:
            self._files[self.path.name] = self.path

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()

    def __enter__(self) -> ExportReader:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def names(self) -> list[str]:
        if self._zip is not None:
            return [i.filename for i in self._zip.infolist() if not i.is_dir()]
        return list(self._files)

    def find(self, pattern: str) -> list[str]:
        """Names whose basename matches a regex (case-insensitive), sorted."""
        rx = re.compile(pattern, re.IGNORECASE)
        return sorted(n for n in self.names() if rx.fullmatch(PurePosixPath(n).name))

    def read_bytes(self, name: str) -> bytes:
        if self._zip is not None:
            info = self._zip.getinfo(name)
            if info.file_size > MAX_MEMBER_BYTES:
                raise ExportError(f"{name} is larger than {MAX_MEMBER_BYTES} bytes; refusing")
            return self._zip.read(info)
        return self._files[name].read_bytes()

    def read_json(self, name: str) -> Any:
        raw = self.read_bytes(name)
        try:
            return json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ExportError(f"{name} is not valid JSON: {e}") from e

    def read_csv(self, name: str) -> CsvRows:
        """Read a UTF-8 CSV with a header, preserving newlines inside quoted fields."""
        raw = self.read_bytes(name)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise ExportError(f"{name} is not valid UTF-8 CSV: {e}") from e
        try:
            reader = csv.DictReader(io.StringIO(text, newline=""))
            rows = CsvRows(reader.fieldnames)
            for raw_row in reader:
                rows.append({key: value or "" for key, value in raw_row.items() if key is not None})
            return rows
        except csv.Error as e:
            raise ExportError(f"{name} is not valid CSV: {e}") from e

    def json_names(self) -> Iterator[str]:
        for n in self.names():
            if n.lower().endswith(".json") and not PurePosixPath(n).name.startswith("._"):
                yield n


def parse_time(value: Any) -> datetime | None:
    """Accept Unix epoch seconds (int/float/str) or ISO 8601; return aware UTC datetime."""
    if value is None or value == "" or value == 0:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        if isinstance(value, str):
            s = value.strip()
            if re.fullmatch(r"\d+(\.\d+)?", s):
                return datetime.fromtimestamp(float(s), tz=timezone.utc)
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None
    return None


class _TextExtractor(HTMLParser):
    _BLOCK: ClassVar[set[str]] = {
        "p",
        "br",
        "div",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "pre",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()
