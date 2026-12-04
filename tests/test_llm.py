from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, ClassVar

import pytest

from memferry.extract import llm, prepare
from memferry.extract.providers import (
    AnthropicProvider,
    OllamaProvider,
    ProviderError,
    get_provider,
)
from memferry.models import Conversation, Message
from memferry.parsers import load_export
from memferry.redact import Redactor
from tests.stub_provider import StubProvider


def convs(n: int, text: str = "hello") -> list[Conversation]:
    return [
        Conversation(
            id=f"c{i}",
            source="chatgpt",
            title=f"T{i}",
            created_at=datetime(2025, 1, 1 + i, tzinfo=timezone.utc),
            messages=[
                Message(role="user", text=f"{text} {i}"),
                Message(role="assistant", text="ok " * 500),
            ],
        )
        for i in range(n)
    ]


@pytest.fixture
def cache(tmp_path: Path) -> llm.Cache:
    return llm.Cache(root=tmp_path / "c")


def test_chunks_pack_and_truncate() -> None:
    chunks = llm.make_chunks(convs(3))
    assert len(chunks) == 1
    text = chunks[0].text
    assert text.count("### Conversation") == 3
    assert "ASSISTANT: ok ok" in text and len(text) < 3 * (llm.ASSISTANT_MSG_CHARS + 200)


def test_long_conversation_splits_with_header() -> None:
    long = [
        Conversation(
            id="L",
            source="claude",
            messages=[Message(role="user", text="y" * 1500) for _ in range(60)],
        )
    ]
    chunks = llm.make_chunks(long)
    assert len(chunks) > 1
    assert all(c.text.startswith("### Conversation 1") for c in chunks)
    assert "(continued)" in chunks[1].text
    assert all(len(c.text) <= llm.CHUNK_CHARS + 200 for c in chunks)


def test_conversations_without_user_turns_are_skipped() -> None:
    c = Conversation(id="x", source="claude", messages=[Message(role="assistant", text="hi")])
    assert llm.make_chunks([c]) == []


def test_plan_and_cost(cache: llm.Cache) -> None:
    p = StubProvider()
    plan = llm.plan(convs(5), p, cache)
    assert plan.new_calls == 1 and plan.cached_calls == 0
    assert plan.input_tokens > 0 and plan.output_tokens > 0
    cost = plan.cost(p)
    assert cost is not None and cost > 0
    assert llm.plan([], p, cache).reduce_calls == 0


def test_run_map_reduce_and_validation(cache: llm.Cache) -> None:
    p = StubProvider()
    warnings: list[str] = []
    mems = llm.run(convs(4), p, cache, warn=warnings.append)
    # 4 valid facts -> one reduce call merges them; invalid items were dropped.
    assert [m.content for m in mems] == ["Consolidated."]
    m = mems[0]
    assert {s.conversation_ref for s in m.sources} == {"c0", "c1", "c2", "c3"}
    assert m.mentions == 4 and m.ext["method"] == "llm"
    assert len(p.sent) == 2


def test_run_without_reduce(cache: llm.Cache) -> None:
    mems = llm.run(convs(3), StubProvider(), cache, reduce=False)
    assert sorted(m.content for m in mems) == ["Fact number 1.", "Fact number 2.", "Fact number 3."]


def test_cache_avoids_repeat_calls(cache: llm.Cache) -> None:
    p = StubProvider()
    llm.run(convs(4), p, cache)
    calls = len(p.sent)
    p2 = StubProvider()
    llm.run(convs(4), p2, cache)
    assert calls == 2 and p2.sent == []
    assert llm.plan(convs(4), p2, cache).new_calls == 0
    # A different model is a different cache key.
    assert llm.plan(convs(4), StubProvider("stub-2"), cache).new_calls == 1


def test_disabled_cache(tmp_path: Path) -> None:
    c = llm.Cache(root=tmp_path / "c", enabled=False)
    llm.run(convs(1), StubProvider(), c)
    assert not (tmp_path / "c").exists()


def test_all_failures_raise(cache: llm.Cache) -> None:
    with pytest.raises(ProviderError, match="every LLM call failed"):
        llm.run(convs(2), StubProvider(fail=True), cache)


def test_nothing_unredacted_is_sent(chatgpt_zip: Path, cache: llm.Cache) -> None:
    conversations, _ = prepare([load_export(chatgpt_zip)], Redactor())
    p = StubProvider()
    llm.run(conversations, p, cache)
    sent = "\n".join(p.sent)
    assert "jane.roe@example.org" not in sent and "4111" not in sent
    assert "[EMAIL]" in sent and "[CARD]" in sent


def test_cache_dir_respects_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MEMFERRY_CACHE", str(tmp_path / "x"))
    assert llm.cache_dir() == tmp_path / "x" / "llm"


# --- providers ----------------------------------------------------------------------


def test_get_provider() -> None:
    assert get_provider("ollama").model == "llama3.1"
    assert get_provider("anthropic", "claude-haiku-5-5").price is not None
    assert get_provider("openai").price is None
    assert OllamaProvider().price is not None and OllamaProvider().price.input_per_mtok == 0
    with pytest.raises(ProviderError, match="Unknown provider"):
        get_provider("nope")


class _Resp:
    def __init__(self, data: dict[str, Any], status: int = 200) -> None:
        self._data, self.status_code = data, status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import httpx

            raise httpx.HTTPStatusError("bad", request=None, response=None)  # type: ignore[arg-type]

    def json(self) -> dict[str, Any]:
        return self._data


def test_ollama_request(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    seen: dict[str, Any] = {}

    def fake_post(url: str, json: dict[str, Any], timeout: float) -> _Resp:
        seen.update(url=url, body=json)
        return _Resp({"message": {"content": '{"memories": []}'}})

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:9999")
    out = OllamaProvider("qwen3").complete("sys", "user", {"type": "object"})
    assert out == '{"memories": []}'
    assert seen["url"] == "http://127.0.0.1:9999/api/chat"
    assert seen["body"]["model"] == "qwen3" and seen["body"]["stream"] is False
    assert seen["body"]["format"] == {"type": "object"}


def test_ollama_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    def down(*a: Any, **k: Any) -> _Resp:
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "post", down)
    with pytest.raises(ProviderError, match="ollama serve"):
        OllamaProvider().complete("s", "u", {})
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _Resp({"weird": True}))
    with pytest.raises(ProviderError, match="Unexpected Ollama response"):
        OllamaProvider().complete("s", "u", {})


def test_anthropic_without_package(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def no_anthropic(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "anthropic":
            raise ImportError("no")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_anthropic)
    with pytest.raises(ProviderError, match="memferry\\[anthropic\\]"):
        AnthropicProvider().complete("s", "u", {})


def test_schemas_are_strict() -> None:
    # OpenAI strict mode and Anthropic structured outputs both need closed objects.
    for schema in (llm.MAP_SCHEMA, llm.REDUCE_SCHEMA):
        item = schema["properties"]["memories"]["items"]
        assert item["additionalProperties"] is False
        assert set(item["required"]) == set(item["properties"])
        json.dumps(schema)


def _fake_sdk(monkeypatch: pytest.MonkeyPatch, stop_reason: str = "end_turn") -> dict[str, Any]:
    """Install a stand-in ``anthropic`` module that records the request."""
    import sys
    import types

    seen: dict[str, Any] = {}
    mod = types.ModuleType("anthropic")

    class APIError(Exception):
        status_code = 500
        message = "boom"

    for name in (
        "AuthenticationError",
        "NotFoundError",
        "RateLimitError",
        "APIStatusError",
        "APIConnectionError",
    ):
        setattr(mod, name, type(name, (APIError,), {}))

    class _Block:
        type = "text"
        text = '{"memories": []}'

    class _Response:
        content: ClassVar[list[_Block]] = [_Block()]

    _Response.stop_reason = stop_reason  # type: ignore[attr-defined]

    class _Messages:
        def __init__(self, where: str) -> None:
            self.where = where

        def create(self, **kwargs: Any) -> _Response:
            seen.update(where=self.where, **kwargs)
            return _Response()

    class Anthropic:
        def __init__(self) -> None:
            self.messages = _Messages("messages")
            self.beta = types.SimpleNamespace(messages=_Messages("beta"))

    mod.Anthropic = Anthropic  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "anthropic", mod)
    return seen


def test_anthropic_request_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _fake_sdk(monkeypatch)
    out = AnthropicProvider().complete("sys", "user", {"type": "object"})
    assert out == '{"memories": []}'
    assert seen["where"] == "beta" and seen["model"] == "claude-opus-5-5"
    assert seen["fallbacks"] == "default"
    assert seen["betas"] == ["server-side-fallback-2026-07-01"]
    assert seen["output_config"]["format"] == {"type": "json_schema", "schema": {"type": "object"}}
    assert "temperature" not in seen and "thinking" not in seen

    seen = _fake_sdk(monkeypatch)
    AnthropicProvider("claude-haiku-5-5").complete("sys", "user", {})
    assert seen["where"] == "messages" and "fallbacks" not in seen


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_anthropic_bad_stop_reasons(monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    _fake_sdk(monkeypatch, stop_reason=reason)
    with pytest.raises(ProviderError):
        AnthropicProvider().complete("s", "u", {})
