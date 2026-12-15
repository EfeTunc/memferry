from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from memferry.extract import build, heuristic_memories, native_memories, prepare
from memferry.extract.heuristic import classify, explicit_statements, topics
from memferry.models import Conversation, Message
from memferry.parsers import load_export
from memferry.redact import Redactor
from memferry.textutil import content_words, detect_language


def conv(i: int, *texts: str, title: str = "t") -> Conversation:
    return Conversation(
        id=f"c{i}",
        source="chatgpt",
        title=title,
        created_at=datetime(2025, 1, 1 + i, tzinfo=timezone.utc),
        messages=[Message(role="user", text=t) for t in texts],
    )


def contents(convs: list[Conversation]) -> list[str]:
    return [m.content for m in explicit_statements(convs)]


@pytest.mark.parametrize(
    ("text", "expected", "type_"),
    [
        ("Remember that I use Neovim on macOS.", "I use Neovim on macOS", "fact"),
        (
            "Please keep in mind that I prefer tea over coffee.",
            "I prefer tea over coffee",
            "preference",
        ),
        ("My name is Deniz Kaya.", "User's name is Deniz Kaya.", "identity"),
        ("Ich heiße Jörg Müller.", "User's name is Jörg Müller.", "identity"),
        ("Ich wohne in Köln.", "Lives in Köln.", "identity"),
        ("Ich arbeite als Ärztin.", "Works as Ärztin.", "identity"),
        ("Merk dir: Ich nutze Vim.", "Ich nutze Vim", "fact"),
        ("Ab jetzt antworte bitte kurz.", "Ab jetzt antworte bitte kurz.", "instruction"),
        ("Call me Den.", "Prefers to be called Den.", "identity"),
        ("I work as a nurse in Izmir.", "Works as a nurse in Izmir.", "identity"),
        ("I work at Globex.", "Works at Globex.", "identity"),
        ("I live in Ankara.", "Lives in Ankara.", "identity"),
        ("I prefer metric units.", "Prefers metric units.", "preference"),
        ("My wife is named Elif.", "User's wife is Elif.", "relationship"),
        ("My dog, Pamuk, is sick.", "User's dog is Pamuk.", "relationship"),
        ("I'm working on Lighthouse.", "Working on Lighthouse.", "project"),
        (
            "From now on, always answer in Turkish.",
            "From now on, always answer in Turkish.",
            "instruction",
        ),
        ("Always respond with code first.", "Always respond with code first.", "instruction"),
        # Turkish
        ("Benim adım Deniz.", "User's name is Deniz.", "identity"),
        ("İzmir'de yaşıyorum.", "Lives in İzmir.", "identity"),
        ("Veri mühendisi olarak çalışıyorum.", "Works as Veri mühendisi.", "identity"),
        ("Hatırla: kahveyi şekersiz içerim.", "Kahveyi şekersiz içerim", "fact"),
        (
            "Eşim Elif hafta sonu geliyor, bunu unutma.",
            "Eşim Elif hafta sonu geliyor",
            "relationship",
        ),
        ("Bundan sonra cevapları Türkçe yaz.", "Bundan sonra cevapları Türkçe yaz.", "instruction"),
        ("Kısa cevapları tercih ederim.", "Prefers Kısa cevapları.", "preference"),
    ],
)
def test_explicit_patterns(text: str, expected: str, type_: str) -> None:
    mems = explicit_statements([conv(0, text)])
    assert [(m.content, m.type) for m in mems][:1] == [(expected, type_)]
    assert mems[0].ext["method"] == "explicit"


@pytest.mark.parametrize(
    "text",
    [
        "I'm a bit tired today.",
        "What is my name in Python's os module?",
        "my name is lowercase noun",  # names must be capitalized
        "How do I remember things better?",
        "I am a",
        "Weißt du, wie ich heiße?",
        "Ich heiße dich willkommen.",
        "Ich wohne in Berlin?",
        "Ab jetzt ist es dunkel.",
        "Ich arbeite als ob es kein Morgen gäbe.",
    ],
)
def test_explicit_patterns_ignore(text: str) -> None:
    assert contents([conv(0, text)]) == []


def test_two_facts_in_one_sentence() -> None:
    out = contents([conv(0, "My name is Deniz and I work as a nurse.")])
    assert out == ["User's name is Deniz.", "Works as a nurse."]


def test_long_pastes_are_ignored() -> None:
    assert contents([conv(0, "Remember that I like tea. " + "x" * 5000)]) == []


def test_assistant_text_is_not_evidence() -> None:
    c = Conversation(
        id="c",
        source="claude",
        messages=[
            Message(role="assistant", text="My name is Claude."),
        ],
    )
    assert explicit_statements([c]) == []


def test_classify() -> None:
    assert classify("my sister is visiting") == "relationship"
    assert classify("I love spicy food") == "preference"
    assert classify("the deadline is Friday") == "fact"


def test_topics_group_related_conversations() -> None:
    convs = (
        [conv(i, f"kubernetes helm deploy {i}") for i in range(4)]
        + [conv(10 + i, f"sourdough bread baking {i}") for i in range(4)]
        + [conv(20, "unrelated one-off question about taxes")]
    )
    found = topics(convs)
    labels = [set(t.terms) for t in found]
    assert any({"kubernetes", "helm"} & s for s in labels)
    assert any({"sourdough", "bread", "baking"} & s for s in labels)
    assert all(len(t.conversations) >= 3 for t in found)


def test_topics_empty() -> None:
    assert topics([]) == []


def test_full_heuristic_pipeline(chatgpt_zip: Path, claude_dir: Path) -> None:
    exports = [load_export(chatgpt_zip), load_export(claude_dir)]
    r = Redactor()
    convs, natives = prepare(exports, r)
    store = build(native_memories(natives) + heuristic_memories(convs), convs, r)
    texts = [m.content for m in store.memories]
    assert "I use Neovim with LazyVim on macOS" in texts
    assert "User's name is Deniz." in texts
    assert any(t.startswith("Frequently mentions Lighthouse") for t in texts)
    assert any("Kubernetes" in t for t in texts)
    # Secrets from the synthetic chat never reach the output.
    blob = store.model_dump_json()
    assert "jane.roe@example.org" not in blob and "4111" not in blob
    assert r.counts["EMAIL"] == 1 and r.counts["CARD"] == 1
    # Native Claude memory is split by heading into typed items.
    native = {m.content: m.type for m in store.memories if m.ext["method"] == "native"}
    assert native["The user is a data engineer building Lighthouse."] == "identity"
    assert native["Lives in Izmir."] == "identity"
    # Every memory points back to a source conversation that exists in the index.
    indexed = {(e["platform"], e["id"]) for e in store.conversations_index}
    for m in store.memories:
        for s in m.sources:
            if s.conversation_ref and s.platform == "chatgpt":
                assert (s.platform, s.conversation_ref) in indexed


def test_since_filter(chatgpt_zip: Path) -> None:
    ex = load_export(chatgpt_zip)
    convs, _ = prepare([ex], Redactor(), since=datetime(2025, 1, 12, tzinfo=timezone.utc))
    assert {c.title for c in convs} == {"Kural", "Aile", "İş"}


def test_no_redact_keeps_text(chatgpt_zip: Path) -> None:
    convs, _ = prepare([load_export(chatgpt_zip)], Redactor(enabled=False))
    assert any("jane.roe@example.org" in m.text for c in convs for m in c.messages)


def test_german_topic_words_and_language() -> None:
    assert content_words("Bitte merk dir die Docker Beispiele") == ["docker", "beispiele"]
    assert detect_language("Ich wohne in Köln und arbeite als Ärztin.") == "de"
    assert detect_language("Ich heiße Jörg.") == "de"
