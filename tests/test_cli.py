from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from memferry import __version__
from memferry.cli import app
from memferry.extract import providers
from tests.stub_provider import StubProvider


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


def run(runner: CliRunner, *args: str, input: str | None = None):  # type: ignore[no-untyped-def]
    return runner.invoke(app, [str(a) for a in args], input=input, catch_exceptions=False)


def test_version(runner: CliRunner) -> None:
    r = run(runner, "--version")
    assert r.exit_code == 0 and __version__ in r.output


def test_help_mentions_privacy(runner: CliRunner) -> None:
    r = run(runner, "--help")
    assert r.exit_code == 0 and "Nothing leaves your machine" in r.output


def test_inspect(runner: CliRunner, chatgpt_zip: Path, claude_dir: Path, takeout_dir: Path) -> None:
    r = run(runner, "inspect", chatgpt_zip, claude_dir, takeout_dir)
    assert r.exit_code == 0, r.output
    for word in ("chatgpt", "claude", "gemini", "lighthouse"):
        assert word in r.output.lower()


def test_inspect_bad_source_flag(runner: CliRunner, chatgpt_zip: Path) -> None:
    r = run(runner, "inspect", chatgpt_zip, "--source", "bard")
    assert r.exit_code == 1


def test_extract_render_merge(
    runner: CliRunner, tmp_path: Path, chatgpt_zip: Path, claude_dir: Path, takeout_dir: Path
) -> None:
    a, b, c = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    for src, out in ((chatgpt_zip, a), (claude_dir, b), (takeout_dir, c)):
        r = run(runner, "extract", src, "-o", out)
        assert r.exit_code == 0, r.output
        assert out.exists() and out.with_suffix(".md").exists()
    assert "Redacted 2 items" in run(runner, "extract", chatgpt_zip, "-o", a).output
    blob = a.read_text(encoding="utf-8")
    assert "jane.roe@example.org" not in blob and "4111" not in blob

    merged = tmp_path / "merged.json"
    r = run(runner, "merge", a, b, c, "-o", merged)
    assert r.exit_code == 0, r.output
    data = json.loads(merged.read_text(encoding="utf-8"))
    assert data["schema"] == "portable-ai-memory"
    platforms = {
        s["platform"] for m in data["memories"] for s in m["metadata"]["memferry"]["sources"]
    }
    assert platforms == {"chatgpt", "claude", "gemini"}

    for target in ("claude", "chatgpt", "gemini", "markdown"):
        r = run(runner, "render", merged, "--to", target)
        assert r.exit_code == 0, r.output
        assert "Deniz" in r.output
    out_file = tmp_path / "claude.txt"
    r = run(runner, "render", merged, "--to", "claude", "--max-chars", "250", "-o", out_file)
    assert r.exit_code == 0
    assert len(out_file.read_text(encoding="utf-8")) <= 251
    assert "Truncated" in r.output


def test_extract_no_redact_warns(runner: CliRunner, tmp_path: Path, chatgpt_zip: Path) -> None:
    out = tmp_path / "m.json"
    r = run(runner, "extract", chatgpt_zip, "-o", out, "--no-redact")
    assert r.exit_code == 0 and "Redaction is OFF" in r.output


def test_extract_since(runner: CliRunner, tmp_path: Path, chatgpt_zip: Path) -> None:
    r = run(runner, "extract", chatgpt_zip, "-o", tmp_path / "m.json", "--since", "2025-01-12")
    assert r.exit_code == 0 and "Read 3 conversations" in r.output


def test_extract_unknown_input(runner: CliRunner, tmp_path: Path) -> None:
    (tmp_path / "x.json").write_text("{}")
    r = run(runner, "extract", tmp_path / "x.json")
    assert r.exit_code == 1 and "Could not tell" in r.output


def test_render_rejects_bad_target_and_file(runner: CliRunner, tmp_path: Path) -> None:
    (tmp_path / "m.json").write_text('{"schema": "other"}')
    assert run(runner, "render", tmp_path / "m.json", "--to", "copilot").exit_code == 1
    r = run(runner, "render", tmp_path / "m.json", "--to", "claude")
    assert r.exit_code == 1 and "not a Portable AI Memory" in r.output


def test_merge_needs_two(runner: CliRunner, tmp_path: Path) -> None:
    assert run(runner, "merge", tmp_path / "a.json").exit_code == 1


# --- LLM confirmation flow ----------------------------------------------------------


@pytest.fixture
def stub(monkeypatch: pytest.MonkeyPatch) -> StubProvider:
    instance = StubProvider()
    monkeypatch.setitem(providers.PROVIDERS, "stub", lambda model=None: instance)  # type: ignore[arg-type]
    return instance


def test_llm_asks_before_paid_calls(
    runner: CliRunner, tmp_path: Path, chatgpt_zip: Path, stub: StubProvider
) -> None:
    out = tmp_path / "m.json"
    r = run(runner, "extract", chatgpt_zip, "--llm", "-p", "stub", "-o", out, input="n\n")
    assert r.exit_code == 1
    assert "will be sent to stub" in r.output and "estimated cost" in r.output
    assert stub.sent == [] and not out.exists()  # nothing left the machine


def test_llm_runs_after_yes(
    runner: CliRunner, tmp_path: Path, chatgpt_zip: Path, stub: StubProvider
) -> None:
    out = tmp_path / "m.json"
    r = run(runner, "extract", chatgpt_zip, "--llm", "-p", "stub", "-o", out, input="y\n")
    assert r.exit_code == 0, r.output
    assert stub.sent and out.exists()
    # Second run is fully cached: no prompt, no calls.
    stub.sent.clear()
    r = run(runner, "extract", chatgpt_zip, "--llm", "-p", "stub", "-o", out)
    assert r.exit_code == 0 and stub.sent == [] and "Continue?" not in r.output


def test_llm_yes_flag_and_failure(
    runner: CliRunner, tmp_path: Path, chatgpt_zip: Path, stub: StubProvider
) -> None:
    stub.fail = True
    r = run(
        runner,
        "extract",
        chatgpt_zip,
        "--llm",
        "-p",
        "stub",
        "-y",
        "--no-cache",
        "-o",
        tmp_path / "m.json",
    )
    assert r.exit_code == 1 and "every LLM call failed" in r.output
    assert not (tmp_path / "m.json").exists()


def test_llm_unknown_provider(runner: CliRunner, chatgpt_zip: Path) -> None:
    r = run(runner, "extract", chatgpt_zip, "--llm", "-p", "nope")
    assert r.exit_code == 1 and "Unknown provider" in r.output


def test_validate_store_and_missing_required_field(runner: CliRunner, tmp_path: Path) -> None:
    from memferry.schema import build_store, store_to_dict

    path = tmp_path / "store.json"
    data = store_to_dict(build_store([]))
    path.write_text(json.dumps(data), encoding="utf-8")
    assert run(runner, "validate", path).exit_code == 0

    del data["owner"]
    path.write_text(json.dumps(data), encoding="utf-8")
    result = run(runner, "validate", path)
    assert result.exit_code != 0
    assert "$" in result.output and "owner" in result.output


def test_validate_profile_rules(runner: CliRunner, tmp_path: Path) -> None:
    from memferry.schema import SourceRef, build_store, make_memory, store_to_dict

    memory = make_memory(
        type="skill",
        content="Uses Python.",
        method="explicit",
        confidence=0.8,
        sources=[SourceRef(platform="chatgpt")],
    )
    data = store_to_dict(build_store([memory]))
    path = tmp_path / "memory.json"
    metadata = data["memories"][0]["metadata"]
    profile = metadata["memferry"]
    profile["future_key"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    assert run(runner, "validate", path).exit_code == 0

    profile.update(section="people", mentions=0, method="unknown", terms=[7])
    del profile["profile_version"]
    path.write_text(json.dumps(data), encoding="utf-8")
    result = run(runner, "validate", path)
    assert result.exit_code == 1
    for key in ("section", "mentions", "method", "terms", "profile_version"):
        assert key in result.output
    assert "$.memories[0].metadata.memferry" in result.output
    assert "Uses Python" not in result.output

    del metadata["memferry"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert run(runner, "validate", path).exit_code == 0


def test_validate_malformed_json(runner: CliRunner, tmp_path: Path) -> None:
    path = tmp_path / "invalid.json"
    path.write_text("{", encoding="utf-8")
    result = run(runner, "validate", path)
    assert result.exit_code == 1
    assert "Cannot read JSON" in result.output
