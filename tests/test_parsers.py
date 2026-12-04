from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from memferry.parsers import ExportError, detect_source, load_export
from memferry.parsers._io import ExportReader, html_to_text, parse_time
from tests import fixtures as fx

# --- ChatGPT ------------------------------------------------------------------------


def _texts(export) -> list[list[tuple[str, str]]]:  # type: ignore[no-untyped-def]
    return [[(m.role, m.text) for m in c.messages] for c in export.conversations]


def test_chatgpt_zip_detected_and_parsed(chatgpt_zip: Path) -> None:
    ex = load_export(chatgpt_zip)
    assert ex.source == "chatgpt"
    assert len(ex.conversations) == len(fx.STORY_EN) + len(fx.STORY_TR)
    first = ex.conversations[0]
    assert first.title == "Editor"
    assert first.messages[0].role == "user"
    assert first.created_at is not None and first.created_at.year == 2025


def test_chatgpt_follows_current_node_branch(tmp_path: Path) -> None:
    path = fx.write_chatgpt_zip(tmp_path / "x.zip", [fx.cg_branched(current="a3")])
    msgs = _texts(load_export(path))[0]
    assert msgs == [
        ("user", "NEW prompt about dogs"),
        ("assistant", "NEW answer"),
        ("user", "follow-up"),
        ("assistant", "final answer"),
    ]
    assert all("OLD" not in t for _, t in msgs)  # the abandoned branch is gone
    assert all(r != "system" for r, _ in msgs)


def test_chatgpt_current_node_pointing_mid_branch(tmp_path: Path) -> None:
    path = fx.write_chatgpt_zip(tmp_path / "x.zip", [fx.cg_branched(current="u1")])
    assert _texts(load_export(path))[0] == [("user", "OLD prompt about cats")]


def test_chatgpt_missing_current_node_uses_latest_leaf(tmp_path: Path) -> None:
    conv = fx.cg_branched()
    del conv["current_node"]
    path = fx.write_chatgpt_zip(tmp_path / "x.zip", [conv])
    assert _texts(load_export(path))[0][-1] == ("assistant", "final answer")


def test_chatgpt_parent_cycle_does_not_hang(tmp_path: Path) -> None:
    conv = fx.cg_linear("loop", "Loop", [("user", "hi there"), ("assistant", "hello")])
    nodes = list(conv["mapping"])
    conv["mapping"]["root"]["parent"] = nodes[-1]  # corrupt: cycle
    path = fx.write_chatgpt_zip(tmp_path / "x.zip", [conv])
    ex = load_export(path)
    assert [m.text for m in ex.conversations[0].messages] == ["hi there", "hello"]


def test_chatgpt_split_conversation_files(tmp_path: Path) -> None:
    convs = fx.story(fx.STORY_EN)
    ex = load_export(fx.write_chatgpt_zip(tmp_path / "x.zip", convs, split=True))
    assert len(ex.conversations) == len(convs)


def test_chatgpt_skips_non_prose_content(tmp_path: Path) -> None:
    m = {
        "root": fx.cg_node("root", None, ["u"], None),
        "u": fx.cg_node("u", "root", ["code"], "user", "plot this", fx.T0),
        "code": fx.cg_node(
            "code",
            "u",
            ["tool"],
            "assistant",
            "print(1)",
            fx.T0 + 1,
            content_type="code",
            recipient="python",
        ),
        "tool": fx.cg_node(
            "tool", "code", ["think"], "tool", "1", fx.T0 + 2, content_type="execution_output"
        ),
        "think": fx.cg_node(
            "think", "tool", ["hidden"], "assistant", "hmm", fx.T0 + 3, content_type="thoughts"
        ),
        "hidden": fx.cg_node(
            "hidden",
            "think",
            ["a"],
            "user",
            "secret system bit",
            fx.T0 + 4,
            metadata={"is_visually_hidden_from_conversation": True},
        ),
        "a": fx.cg_node("a", "hidden", [], "assistant", "Here is the plot.", fx.T0 + 5),
    }
    conv = {"id": "c", "title": "t", "create_time": fx.T0, "current_node": "a", "mapping": m}
    ex = load_export(fx.write_chatgpt_zip(tmp_path / "x.zip", [conv]))
    assert _texts(ex)[0] == [("user", "plot this"), ("assistant", "Here is the plot.")]


def test_chatgpt_multimodal_parts_and_nulls(tmp_path: Path) -> None:
    m = {
        "root": fx.cg_node("root", None, ["u"], None),
        "u": fx.cg_node("u", "root", [], "user", "", fx.T0, content_type="multimodal_text"),
    }
    m["u"]["message"]["content"]["parts"] = [{"asset_pointer": "file-x"}, None, "What is this?"]
    conv = {"id": "c", "title": None, "create_time": None, "current_node": "u", "mapping": m}
    ex = load_export(fx.write_chatgpt_zip(tmp_path / "x.zip", [conv]))
    assert ex.conversations[0].messages[0].text == "What is this?"
    assert ex.conversations[0].title is None


def test_chatgpt_custom_instructions_become_native_memories(tmp_path: Path) -> None:
    wrapped = (
        "The user provided the following information about themselves. ...\n"
        "User profile:\n```I am a data engineer in Izmir.```"
    )
    m = {
        "root": fx.cg_node("root", None, ["ctx"], None),
        "ctx": fx.cg_node(
            "ctx",
            "root",
            ["u"],
            "user",
            t=fx.T0,
            content_type="user_editable_context",
            context={"user_profile": wrapped, "user_instructions": "Be brief."},
        ),
        "u": fx.cg_node("u", "ctx", [], "user", "hello", fx.T0 + 1),
    }
    conv = {"id": "c", "title": "t", "create_time": fx.T0, "current_node": "u", "mapping": m}
    # Same instructions in two conversations must not be duplicated.
    conv2 = json.loads(json.dumps(conv).replace('"c"', '"c2"'))
    ex = load_export(fx.write_chatgpt_zip(tmp_path / "x.zip", [conv, conv2]))
    texts = sorted(n.text for n in ex.native_memories)
    assert texts == ["Be brief.", "I am a data engineer in Izmir."]
    assert _texts(ex)[0] == [("user", "hello")]


def test_chatgpt_bad_entries_become_warnings(tmp_path: Path) -> None:
    good = fx.cg_linear("ok", "ok", [("user", "fine message")])
    bad = {
        "id": "bad",
        "mapping": {
            "x": {"id": "x", "parent": None, "children": [], "message": {"author": "not-a-dict"}}
        },
    }
    path = fx.write_chatgpt_zip(tmp_path / "x.zip", [good, "junk", bad])
    ex = load_export(path)
    assert len(ex.conversations) == 1
    assert any("not an object" in w for w in ex.warnings)


def test_chatgpt_unicode_turkish(tmp_path: Path) -> None:
    convs = fx.story(fx.STORY_TR)
    ex = load_export(fx.write_chatgpt_zip(tmp_path / "x.zip", convs))
    assert ex.conversations[0].title == "Tanışma"
    assert "İzmir'de" in ex.conversations[0].messages[0].text


# --- Claude -------------------------------------------------------------------------


def test_claude_dir(claude_dir: Path) -> None:
    ex = load_export(claude_dir)
    assert ex.source == "claude"
    conv = ex.conversations[0]
    assert [(m.role, m.text) for m in conv.messages] == [
        ("user", "I work as a teaching assistant at Example University."),
        ("assistant", "Nice to meet you."),  # thinking and token_budget blocks dropped
    ]
    labels = sorted(n.label or "" for n in ex.native_memories)
    assert labels == [
        "Claude memory",
        "Claude project instructions: Lighthouse",
        "Claude project memory: Lighthouse",
        "Claude project: Lighthouse",
    ]
    instr = next(n for n in ex.native_memories if "instructions" in (n.label or ""))
    assert instr.kind == "project"  # project-scoped, not a global preference


def test_claude_per_file_projects_and_missing_memories(tmp_path: Path) -> None:
    convs = [fx.cl_conversation("c", "n", [fx.cl_message("m", "human", "hello there")])]
    projects = [
        {"uuid": "p1", "name": "Alpha", "description": ""},
        {"uuid": "p2", "name": "Starter", "is_starter_project": True},
    ]
    root = fx.write_claude_dir(tmp_path / "c", convs, projects=projects, per_file_projects=True)
    ex = load_export(root)
    assert [n.text for n in ex.native_memories] == ["Project 'Alpha'"]


def test_claude_text_field_fallback_and_empty_messages(tmp_path: Path) -> None:
    msgs = [
        fx.cl_message("a", "human", "plain text only", blocks=[]),
        fx.cl_message("b", "assistant", "", blocks=[]),
        {"uuid": "c", "sender": "system", "text": "ignored"},
    ]
    root = fx.write_claude_dir(
        tmp_path / "c", [fx.cl_conversation("x", "", msgs), fx.cl_conversation("empty", "e", [])]
    )
    ex = load_export(root)
    assert len(ex.conversations) == 1
    assert ex.conversations[0].title is None
    assert [m.text for m in ex.conversations[0].messages] == ["plain text only"]


def test_claude_zip(tmp_path: Path, claude_dir: Path) -> None:
    zpath = tmp_path / "claude.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        for f in claude_dir.rglob("*"):
            if f.is_file():
                z.write(f, f"data-2025/{f.relative_to(claude_dir).as_posix()}")
    assert load_export(zpath).source == "claude"


# --- Gemini -------------------------------------------------------------------------


def test_gemini_variants_grouped_by_conversation(takeout_dir: Path) -> None:
    ex = load_export(takeout_dir)
    assert ex.source == "gemini"
    by_id = {c.id: c for c in ex.conversations}
    assert set(by_id) == {"gemini-aaa111", "gemini-bbb222", "gemini-ccc333"}
    a = by_id["gemini-aaa111"]
    assert [m.role for m in a.messages] == ["user", "assistant", "user", "assistant"]
    assert a.title == "My name is Deniz and I live in Izmir."
    assert by_id["gemini-bbb222"].messages[0].text == "I prefer short answers."
    assert by_id["gemini-bbb222"].messages[1].text == "Noted."
    assert by_id["gemini-ccc333"].messages[0].text == "Remember that I am allergic to peanuts."


def test_gemini_localized_filename_and_day_grouping(tmp_path: Path) -> None:
    entries = [
        fx.gm_prompted(None, "2025-05-01T08:00:00Z", "Merhaba, nasılsın?", "<b>İyiyim</b>"),
        fx.gm_prompted(None, "2025-05-01T09:00:00Z", "Bugün hava nasıl?", "Güneşli"),
    ]
    root = fx.write_takeout(
        tmp_path, entries, filename="Etkinliklerim.json", folder="Gemini Uygulamaları"
    )
    ex = load_export(root)
    assert len(ex.conversations) == 1
    assert ex.conversations[0].id == "gemini-day-2025-05-01"
    assert any("grouped by day" in w for w in ex.warnings)
    assert ex.conversations[0].messages[1].text == "İyiyim"


def test_gemini_unreadable_entries_warn(tmp_path: Path) -> None:
    entries = [
        {
            "header": "Gemini Apps",
            "title": "Used Gemini Apps",
            "time": "2025-01-01T00:00:00Z",
            "products": ["Gemini Apps"],
        },
        fx.gm_details("z", "2025-01-01T00:00:00Z", "hello", "hi"),
    ]
    ex = load_export(fx.write_takeout(tmp_path, entries))
    assert len(ex.conversations) == 1
    assert any("no readable" in w for w in ex.warnings)


# --- Microsoft Copilot ----------------------------------------------------------------


def test_copilot_activity_csv_quoted_multiline_and_zip(tmp_path: Path) -> None:
    rows = [
        {
            "Conversation": "Synthetic, planning",
            "Time": "2026-02-17T14:36:11Z",
            "Author": "user",
            "Message": "First line\nSecond line, with a comma",
        },
        {
            "Conversation": "Synthetic, planning",
            "Time": "2026-02-17T14:37:11Z",
            "Author": "AI",
            "Message": "A synthetic answer",
        },
    ]
    root = fx.write_copilot_dir(tmp_path / "copilot", activity_rows=rows)
    archive = tmp_path / "copilot.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for path in root.rglob("*.csv"):
            z.write(path, path.name)

    ex = load_export(archive)
    assert ex.source == "copilot"
    assert len(ex.conversations) == 1
    conv = ex.conversations[0]
    assert conv.title == "Synthetic, planning"
    assert [(m.role, m.text) for m in conv.messages] == [
        ("user", "First line\nSecond line, with a comma"),
        ("assistant", "A synthetic answer"),
    ]
    assert conv.created_at is not None and conv.created_at.year == 2026
    assert conv.updated_at == conv.messages[1].created_at
    assert ex.warnings == []


def test_copilot_chat_csv_us_timestamps_and_session_split(tmp_path: Path) -> None:
    rows = [
        {
            "ChatName": "Synthetic chat",
            "CreatedAt": "2/17/2026 09:00:00 +00:00",
            "Author": "user",
            "MessageContent": "Morning question",
        },
        {
            "ChatName": "Synthetic chat",
            "CreatedAt": "2/17/2026 09:01:00 +00:00",
            "Author": "Copilot",
            "MessageContent": "Morning answer",
        },
        {
            "ChatName": "Synthetic chat",
            "CreatedAt": "2/17/2026 10:00:00 +00:00",
            "Author": "user",
            "MessageContent": "Later question",
        },
    ]
    ex = load_export(fx.write_copilot_dir(tmp_path, chat_rows=rows))
    assert len(ex.conversations) == 2
    assert [len(c.messages) for c in ex.conversations] == [2, 1]
    first = ex.conversations[0]
    assert first.messages[0].created_at is not None
    assert first.messages[0].created_at.month == 2
    assert first.messages[0].created_at.day == 17
    assert first.messages[0].created_at.hour == 9
    assert first.messages[1].role == "assistant"
    assert ex.conversations[1].messages[0].text == "Later question"


def test_copilot_empty_header_only_csv(tmp_path: Path) -> None:
    ex = load_export(fx.write_copilot_dir(tmp_path, activity_rows=[]))
    assert ex.source == "copilot"
    assert ex.conversations == []
    assert ex.warnings == []


def test_copilot_bad_row_warns_and_valid_row_survives(tmp_path: Path) -> None:
    rows = [
        {
            "Conversation": "Synthetic",
            "Time": "not-a-time",
            "Author": "user",
            "Message": "Keep this message",
        },
        {
            "Conversation": "Synthetic",
            "Time": "2026-02-17T14:36:11Z",
            "Author": "AI",
            "Message": "",
        },
    ]
    ex = load_export(fx.write_copilot_dir(tmp_path, activity_rows=rows))
    assert len(ex.conversations) == 1
    assert [m.text for m in ex.conversations[0].messages] == ["Keep this message"]
    assert ex.conversations[0].created_at is None
    assert any("unrecognized timestamps" in w for w in ex.warnings)


# --- detection and malformed input --------------------------------------------------


def test_detect_empty_conversations_by_siblings(tmp_path: Path) -> None:
    root = fx.write_claude_dir(tmp_path / "c", [], memories=[])
    with ExportReader(root) as r:
        assert detect_source(r) == "claude"
    assert load_export(root).conversations == []


def test_missing_path() -> None:
    with pytest.raises(ExportError, match="does not exist"):
        load_export("/definitely/not/here.zip")


def test_malformed_json(tmp_path: Path) -> None:
    (tmp_path / "conversations.json").write_text("{not json")
    with pytest.raises(ExportError, match="not valid JSON"):
        load_export(tmp_path)


def test_empty_file(tmp_path: Path) -> None:
    (tmp_path / "conversations.json").write_text("")
    with pytest.raises(ExportError):
        load_export(tmp_path)


def test_unknown_export(tmp_path: Path) -> None:
    (tmp_path / "notes.json").write_text(json.dumps({"hello": "world"}))
    with pytest.raises(ExportError, match="Could not tell"):
        load_export(tmp_path)


def test_wrong_top_level_type_is_warning(tmp_path: Path) -> None:
    (tmp_path / "conversations.json").write_text(json.dumps({"oops": True}))
    ex = load_export(tmp_path, source="chatgpt")
    assert ex.conversations == []
    assert any("expected a JSON array" in w for w in ex.warnings)


def test_bom_is_tolerated(tmp_path: Path) -> None:
    conv = fx.cg_linear("c", "t", [("user", "with bom")])
    (tmp_path / "conversations.json").write_bytes(b"\xef\xbb\xbf" + json.dumps([conv]).encode())
    assert load_export(tmp_path).conversations[0].messages[0].text == "with bom"


# --- helpers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1735689600, "2025-01-01T00:00:00+00:00"),
        ("1735689600.5", "2025-01-01T00:00:00.500000+00:00"),
        ("2025-01-01T00:00:00Z", "2025-01-01T00:00:00+00:00"),
        ("2025-01-01T03:00:00+03:00", "2025-01-01T03:00:00+03:00"),
        ("2025-01-01T00:00:00", "2025-01-01T00:00:00+00:00"),
    ],
)
def test_parse_time(value: object, expected: str) -> None:
    result = parse_time(value)
    assert result is not None and result.isoformat() == expected


@pytest.mark.parametrize("value", [None, "", 0, "yesterday", [], 10**20])
def test_parse_time_rejects(value: object) -> None:
    assert parse_time(value) is None


def test_html_to_text() -> None:
    assert (
        html_to_text("<p>Hello&nbsp;<b>Deniz</b></p><ul><li>one</li><li>two</li></ul>")
        == "Hello\xa0Deniz\none\ntwo"
    )
