from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tests import fixtures as fx


@pytest.fixture(autouse=True)
def _isolated_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never touch the user's real cache directory."""
    monkeypatch.setenv("MEMFERRY_CACHE", str(tmp_path / "cache"))


@pytest.fixture
def chatgpt_zip(tmp_path: Path) -> Path:
    convs = fx.story(fx.STORY_EN) + fx.story(fx.STORY_TR, prefix="tr", start_day=10)
    return fx.write_chatgpt_zip(tmp_path / "chatgpt.zip", convs)


@pytest.fixture
def claude_dir(tmp_path: Path) -> Path:
    convs = [
        fx.cl_conversation(
            "cl-1",
            "Teaching",
            [
                fx.cl_message(
                    "m1", "human", "I work as a teaching assistant at Example University."
                ),
                fx.cl_message(
                    "m2",
                    "assistant",
                    "",
                    blocks=[
                        {"type": "thinking", "thinking": "internal"},
                        {"type": "text", "text": "Nice to meet you."},
                        {"type": "token_budget"},
                    ],
                ),
            ],
        ),
    ]
    memories = [
        {
            "conversations_memory": "**Work context**\nThe user is a data engineer building "
            "Lighthouse.\n\n**Personal context**\nLives in Izmir.",
            "project_memories": {"proj-1": "Purpose: ship Lighthouse v1."},
            "account_uuid": "acct-synthetic",
        }
    ]
    projects = [
        {
            "uuid": "proj-1",
            "name": "Lighthouse",
            "description": "Batch operator",
            "prompt_template": "Answer as a senior SRE.",
            "docs": [],
        }
    ]
    return fx.write_claude_dir(tmp_path / "claude", convs, memories, projects)


@pytest.fixture
def takeout_dir(tmp_path: Path) -> Path:
    entries = [
        fx.gm_details(
            "aaa111", "2025-04-02T09:00:00Z", "My name is Deniz and I live in Izmir.", "Hi Deniz!"
        ),
        fx.gm_details("aaa111", "2025-04-02T09:05:00Z", "What's the weather there?", "Sunny."),
        fx.gm_prompted(
            "bbb222", "2025-04-03T09:00:00Z", "I prefer short answers.", "<p>Noted.</p>"
        ),
        fx.gm_interaction(
            "ccc333",
            "2025-04-04T09:00:00Z",
            "Remember that I am allergic to peanuts.",
            "I will keep that in mind.",
        ),
    ]
    return fx.write_takeout(tmp_path, entries)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
