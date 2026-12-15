from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest

from memferry.merge import combine, merge_stores
from memferry.render import LIMITS, render
from memferry.schema import (
    FormatError,
    SourceRef,
    build_store,
    content_hash,
    load_store,
    make_memory,
    normalize_content,
    save_store,
    store_to_dict,
    to_markdown,
)

PAM_SCHEMA = json.loads(
    (Path(__file__).parent / "data" / "portable-ai-memory.schema.json").read_text(encoding="utf-8")
)


def src(platform: str = "chatgpt", ref: str = "c1", day: int = 1) -> SourceRef:
    return SourceRef(
        platform=platform,
        conversation_ref=ref,
        title=f"chat {ref}",
        date=datetime(2025, 1, day, tzinfo=timezone.utc),
    )


def mem(content: str, type_: str = "fact", conf: float = 0.8, **kw):  # type: ignore[no-untyped-def]
    return make_memory(
        type=type_,
        content=content,
        sources=kw.pop("sources", [src()]),  # type: ignore[arg-type]
        method=kw.pop("method", "explicit"),
        confidence=conf,
        **kw,
    )


def validate(store_dict: dict) -> None:  # type: ignore[type-arg]
    jsonschema.validate(store_dict, PAM_SCHEMA, format_checker=jsonschema.FormatChecker())


# --- schema -------------------------------------------------------------------------


def test_content_hash_matches_pam_normalization() -> None:
    assert normalize_content("  Hello   WORLD\n") == "hello world"
    assert content_hash("Hello world") == content_hash("  hello   WORLD ")
    # PAM spec, section 6: sha256 of the normalized UTF-8 text.
    assert (
        content_hash("x")
        == "sha256:2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"
    )


def test_store_is_valid_pam(tmp_path: Path) -> None:
    store = build_store(
        [
            mem("Prefers tea.", "preference", tags=["Drinks", "tea!", ""]),
            mem("Kahveyi şekersiz içer.", "fact"),
            mem("User's sister is Ece.", "relationship"),
        ]
    )
    d = store_to_dict(store)
    validate(d)
    assert d["schema"] == "portable-ai-memory" and d["schema_version"] == "1.0"
    assert d["integrity"]["total_memories"] == 3
    tags = d["memories"][0]["tags"]
    assert tags == ["drinks", "tea"]
    turkish = next(m for m in d["memories"] if m["content"].startswith("Kahve"))
    assert turkish["metadata"]["language"] == "tr"


def test_save_and_load_round_trip(tmp_path: Path) -> None:
    store = build_store([mem("Prefers tea.", "preference")])
    paths = save_store(store, tmp_path / "memory.json")
    assert [p.name for p in paths] == ["memory.json", "memory.md"]
    loaded = load_store(tmp_path / "memory.json")
    assert loaded.memories[0].content == "Prefers tea."
    assert loaded.memories[0].sources[0].conversation_ref == "c1"
    assert store_to_dict(loaded) == store_to_dict(store)
    md = (tmp_path / "memory.md").read_text(encoding="utf-8")
    assert "## Preferences" in md and "Prefers tea." in md and '"chat c1"' in md


def test_integrity_checksum_is_order_independent() -> None:
    a, b = mem("One fact."), mem("Two fact.")
    s1, s2 = build_store([a, b]), build_store([b, a])
    assert s1.integrity and s2.integrity
    assert s1.integrity.checksum == s2.integrity.checksum


def test_foreign_pam_fields_survive(tmp_path: Path) -> None:
    d = store_to_dict(build_store([mem("Prefers tea.")]))
    d["memories"][0]["access"] = {"visibility": "private", "exportable": True, "shared_with": []}
    d["memories"][0]["embedding_ref"] = None
    d["relations"] = []
    (tmp_path / "in.json").write_text(json.dumps(d))
    out = store_to_dict(load_store(tmp_path / "in.json"))
    assert out["memories"][0]["access"]["visibility"] == "private"
    assert "relations" in out
    validate(out)


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("{nope", "cannot read JSON"),
        ('{"schema": "something-else"}', "not a Portable AI Memory"),
        (
            '{"schema": "portable-ai-memory", "schema_version": "2.0", "owner": {"id": "x"}, '
            '"memories": []}',
            "unsupported",
        ),
        ('{"schema": "portable-ai-memory", "schema_version": "1.0", "memories": []}', "invalid"),
    ],
)
def test_load_rejects(tmp_path: Path, payload: str, message: str) -> None:
    (tmp_path / "bad.json").write_text(payload)
    with pytest.raises(FormatError, match=message):
        load_store(tmp_path / "bad.json")


def test_markdown_skips_inactive() -> None:
    m = mem("Old fact.")
    m.status = "superseded"
    assert "Old fact." not in to_markdown(build_store([m]))


# --- merge --------------------------------------------------------------------------


def test_combine_exact_duplicates_fold_sources() -> None:
    a = mem("Lives in Izmir.", "identity", sources=[src("chatgpt", "a", 1)])
    b = mem("lives in   IZMIR.", "identity", sources=[src("claude", "b", 5)], method="native")
    out = combine([a, b])
    assert len(out) == 1
    m = out[0]
    assert m.ext["method"] == "native"  # stronger evidence wins
    assert {s.platform for s in m.sources} == {"chatgpt", "claude"}
    assert m.mentions == 2
    assert m.confidence.current > 0.8
    assert m.temporal.created_at.day == 1 and m.temporal.updated_at
    assert m.temporal.updated_at.day == 5


def test_combine_near_duplicates_same_section_only() -> None:
    a = mem("Uses Neovim with LazyVim on macOS daily.", "environment")
    b = mem("Uses Neovim with LazyVim on macOS.", "skill")  # same section: identity
    c = mem("Uses Neovim with LazyVim on macOS.", "preference")  # other section
    out = combine([a, b, c])
    assert len(out) == 2


def test_combine_keeps_numbers_apart() -> None:
    out = combine([mem("Uses Python 3 at work."), mem("Uses Python 2 at work.")])
    assert len(out) == 2


def test_merge_stores_rebuilds_index(tmp_path: Path) -> None:
    from memferry.models import Conversation, Message

    c1 = Conversation(
        id="a",
        source="chatgpt",
        title="A",
        created_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
        messages=[Message(role="user", text="hi")],
    )
    c2 = Conversation(
        id="b",
        source="claude",
        title="B",
        created_at=datetime(2025, 2, 1, tzinfo=timezone.utc),
        messages=[Message(role="user", text="hi")],
    )
    s1 = build_store([mem("Lives in Izmir.", "identity", sources=[src("chatgpt", "a")])], [c1])
    s2 = build_store(
        [
            mem("Lives in Izmir.", "identity", sources=[src("claude", "b")]),
            mem("Has a cat.", sources=[src("claude", "b")]),
        ],
        [c2],
        owner_id="owner-2",
    )
    merged = merge_stores([s1, s2])
    assert merged.owner.id == s1.owner.id
    assert len(merged.memories) == 2
    ids = {m.id for m in merged.memories}
    for entry in merged.conversations_index:
        assert set(entry["derived_memories"]) <= ids
    validate(store_to_dict(merged))


def test_merge_requires_input() -> None:
    with pytest.raises(ValueError):
        merge_stores([])


# --- render -------------------------------------------------------------------------


def big_store():  # type: ignore[no-untyped-def]
    mems = [
        mem("Always answer in Turkish.", "instruction", conf=0.95),
        mem("User's name is Deniz.", "identity", conf=0.95),
        mem("Working on Lighthouse.", "project", conf=0.7),
        mem("User's wife is Elif.", "relationship", conf=0.75),
    ]
    mems += [mem(f"Low priority trivia number {i} " + "x" * 80, conf=0.4) for i in range(60)]
    return build_store(mems)


def test_agents_md_only_includes_coding_context() -> None:
    store = build_store(
        [
            mem("Prefer short replies.", "preference"),
            mem("Run tests.", "instruction"),
            mem("Knows Go.", "skill"),
            mem("Uses Linux.", "environment"),
            mem("A friend is Alex.", "relationship", conf=1.0),
            mem("Name is Robin.", "identity"),
            mem("Lives in London.", "fact"),
            mem("Working on Atlas.", "project"),
        ]
    )
    result = render(store, "agents-md")
    assert result.text.splitlines()[0] == "## About the user"
    assert set(result.text.splitlines()[1:]) == {
        "- Prefer short replies.",
        "- Run tests.",
        "- Knows Go.",
        "- Uses Linux.",
    }
    assert (result.kept, result.dropped) == (4, 0)


def test_agents_md_budget_includes_heading() -> None:
    store = build_store([mem("x" * 3000, "preference")])
    result = render(store, "agents-md")
    assert result.text == ""
    assert result.dropped == 1
    assert render(store, "agents-md", max_chars=3100).kept == 1
    assert render(big_store(), "agents-md", max_chars=5).text == ""


def test_render_chatgpt_respects_field_limits() -> None:
    r = render(big_store(), "chatgpt")
    assert r.blocks[0][0].startswith("What would you like")
    about, how = r.blocks[0][1], r.blocks[1][1]
    assert len(about) <= 1500 and len(how) <= 1500
    assert "Always answer in Turkish." in how and "Always answer" not in about
    assert "User's name is Deniz." in about
    assert r.dropped > 0 and r.kept + r.dropped == 64


def test_render_keeps_high_priority_first() -> None:
    r = render(big_store(), "claude", max_chars=400)
    text = r.text
    assert len(text) <= 400
    for must in ("Always answer in Turkish.", "User's name is Deniz."):
        assert must in text
    assert text.index("Preferences:") < text.index("Identity:")
    # Low-confidence trivia only gets in after every stronger item fitted.
    assert "trivia" in text
    assert "Working on Lighthouse." in text and "User's wife is Elif." in text
    assert r.dropped > 0


def test_render_unverified_limit_is_flagged() -> None:
    r = render(big_store(), "gemini")
    assert not LIMITS["gemini"].verified
    assert any("does not publish a size limit" in n for n in r.notes)
    assert "Identity:" not in r.text  # gemini: plain lines
    r2 = render(big_store(), "gemini", max_chars=100000)
    assert not any("does not publish" in n for n in r2.notes)
    assert r2.dropped == 0


def test_render_markdown_is_everything() -> None:
    r = render(big_store(), "markdown")
    assert r.dropped == 0 and "trivia number 59" in r.text


def test_render_empty_store() -> None:
    r = render(build_store([]), "claude")
    assert r.kept == 0 and r.dropped == 0
