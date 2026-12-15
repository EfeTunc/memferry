"""Turn a memory store into paste-ready text for a target assistant.

Limits: ChatGPT's two custom-instruction fields are 1,500 characters each. Claude and
Gemini do not publish a limit for their memory import / saved-info boxes; the defaults
below are conservative guesses (flagged as unverified) and can be overridden with
``--max-chars``. When items do not fit, the lowest-priority ones are dropped and the
caller is told how many.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from memferry.schema import SECTION_TITLES, SECTIONS, Memory, MemoryStore, Section, to_markdown

Target = Literal["claude", "chatgpt", "gemini", "agents-md", "markdown"]
TARGETS: tuple[Target, ...] = ("claude", "chatgpt", "gemini", "agents-md", "markdown")


@dataclass(frozen=True)
class Limit:
    chars: int | None
    verified: bool
    where: str


LIMITS: dict[Target, Limit] = {
    "chatgpt": Limit(1500, True, "Settings > Personalization > Custom instructions (each field)"),
    "claude": Limit(8000, False, "Claude settings, memory import (exact menu path may differ)"),
    "gemini": Limit(4000, False, "Gemini settings, Saved info (exact menu path may differ)"),
    "agents-md": Limit(3000, False, "the user section of AGENTS.md or CLAUDE.md after review"),
    "markdown": Limit(None, True, "any assistant that accepts a file or long paste"),
}

# Instructions first: they change every answer. Then who the user is, what they work on.
_ORDER: tuple[Section, ...] = ("preferences", "identity", "projects", "people", "facts")


@dataclass
class Rendered:
    target: Target
    blocks: list[tuple[str, str]]  # (heading shown to the user, paste-ready text)
    kept: int = 0
    dropped: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        if len(self.blocks) == 1:
            return self.blocks[0][1]
        return "\n\n".join(f"===== {head} =====\n{body}" for head, body in self.blocks)


def _ranked(memories: list[Memory], sections: tuple[Section, ...]) -> list[Memory]:
    active = [m for m in memories if m.status == "active" and m.section in sections]
    rank = {s: i for i, s in enumerate(_ORDER)}
    # Strong items from every section before weak ones from any section.
    return sorted(active, key=lambda m: (m.score < 0.8, rank[m.section], -m.score))


def _fill(
    memories: list[Memory],
    sections: tuple[Section, ...],
    limit: int | None,
    header: str,
    bullet: str = "- ",
    grouped: bool = True,
) -> tuple[str, int, int]:
    """Greedy packing; returns (text, kept, dropped)."""
    chosen: dict[Section, list[str]] = {s: [] for s in sections}
    kept = dropped = 0

    def compose(extra: tuple[Section, str] | None = None) -> str:
        parts = [header] if header else []
        for s in _ORDER:
            if s not in sections:
                continue
            lines = list(chosen[s])
            if extra and extra[0] == s:
                lines.append(extra[1])
            if not lines:
                continue
            if grouped:
                parts.append(f"{SECTION_TITLES[s]}:")
            parts.extend(f"{bullet}{line}" for line in lines)
            if grouped:
                parts.append("")
        return "\n".join(parts).strip()

    for m in _ranked(memories, sections):
        line = m.content.rstrip()
        if limit is None or len(compose((m.section, line))) <= limit:
            chosen[m.section].append(line)
            kept += 1
        else:
            dropped += 1
    return compose(), kept, dropped


def render(store: MemoryStore, target: Target, max_chars: int | None = None) -> Rendered:
    limit_info = LIMITS[target]
    limit = max_chars if max_chars is not None else limit_info.chars
    mems = store.memories
    if target == "markdown":
        return Rendered(target, [("memory.md", to_markdown(store))], kept=len(mems), dropped=0)

    out = Rendered(target, [])
    if target == "chatgpt":
        about, k1, d1 = _fill(mems, ("identity", "projects", "people", "facts"), limit, "")
        how, k2, d2 = _fill(mems, ("preferences",), limit, "", grouped=False)
        out.blocks = [
            ("What would you like ChatGPT to know about you?", about),
            ("How would you like ChatGPT to respond?", how),
        ]
        out.kept, out.dropped = k1 + k2, d1 + d2
    elif target == "agents-md":
        # The identity section also contains personal details such as the user's name.
        allowed = [
            m for m in mems if m.type in ("preference", "instruction", "skill", "environment")
        ]
        text, out.kept, out.dropped = _fill(
            allowed, ("preferences", "identity"), limit, "## About the user", grouped=False
        )
        out.blocks = [("Coding assistant instructions", text if out.kept else "")]
        out.notes.append(
            "Review the text for personal information before sharing or committing it."
        )
    elif target == "claude":
        header = (
            "Here is what my previous AI assistants learned about me. Please remember "
            "it and use it in future conversations.\n"
        )
        text, out.kept, out.dropped = _fill(mems, SECTIONS, limit, header)
        out.blocks = [("Paste into Claude's memory import", text)]
    else:  # gemini: Saved info takes short standalone lines
        text, out.kept, out.dropped = _fill(mems, SECTIONS, limit, "", bullet="", grouped=False)
        out.blocks = [("Add to Gemini Saved info (one line per entry)", text)]

    if target == "agents-md" and max_chars is None:
        out.notes.append(
            f"Default budget: {limit_info.chars} characters. Override with --max-chars."
        )
    elif not limit_info.verified and max_chars is None:
        out.notes.append(
            f"{target} does not publish a size limit for this box; memferry assumed "
            f"{limit_info.chars} characters. Use --max-chars to change it."
        )
    out.notes.append(f"Where to paste: {limit_info.where}.")
    return out
