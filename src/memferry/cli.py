"""memferry command line: inspect, extract, render, merge."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from memferry import __version__
from memferry.extract import build, heuristic_memories, native_memories, prepare
from memferry.extract import llm as llm_mod
from memferry.extract.heuristic import topics
from memferry.extract.providers import PROVIDERS, ProviderError, get_provider
from memferry.merge import merge_stores
from memferry.models import Conversation, ParsedExport, Source
from memferry.parsers import ExportError, load_export
from memferry.redact import Redactor
from memferry.render import TARGETS, Target, render
from memferry.schema import FormatError, Memory, load_store, save_store

app = typer.Typer(
    name="memferry",
    help="Carry your AI memory between assistants. Nothing leaves your machine unless you "
    "pass --llm with a cloud provider.",
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode="rich",
)
err = Console(stderr=True)
out = Console(soft_wrap=True, highlight=False)


def _version(value: bool) -> None:
    if value:
        out.print(f"memferry {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    version: bool | None = typer.Option(
        None, "--version", callback=_version, is_eager=True, help="Show the version and exit."
    ),
) -> None:
    """Carry your AI memory between assistants."""


def _fail(message: str) -> typer.Exit:
    err.print(f"[bold red]error:[/] {message}")
    return typer.Exit(code=1)


def _load(paths: list[Path], source: Source | None) -> list[ParsedExport]:
    exports = []
    for p in paths:
        try:
            ex = load_export(p, source)
        except ExportError as e:
            raise _fail(str(e)) from e
        for w in ex.warnings:
            err.print(f"[yellow]warning[/] ({ex.source}): {w}")
        exports.append(ex)
    return exports


def _fmt_date(d: datetime | None) -> str:
    return d.date().isoformat() if d else "-"


SourceOpt = typer.Option(
    None, "--source", "-s", help="Force the source: chatgpt, claude or gemini (default: detect)."
)


@app.command()
def inspect(
    exports: list[Path] = typer.Argument(..., help="Export .zip files or unzipped folders."),
    source: str | None = SourceOpt,
    top: int = typer.Option(10, help="How many topics to show."),
) -> None:
    """Show what is in an export: conversations, date range, top topics."""
    src = _check_source(source)
    parsed = _load(exports, src)
    table = Table(title="Exports", show_lines=False)
    for col in ("source", "conversations", "messages", "yours", "from", "to", "native memories"):
        table.add_column(col, justify="right" if col not in ("source",) else "left")
    redactor = Redactor()
    for ex in parsed:
        first, last = ex.date_range()
        users = sum(len(c.user_messages) for c in ex.conversations)
        table.add_row(
            ex.source,
            str(len(ex.conversations)),
            str(ex.message_count),
            str(users),
            _fmt_date(first),
            _fmt_date(last),
            str(len(ex.native_memories)),
        )
    out.print(table)
    convs, _ = prepare(parsed, redactor)
    found = topics(convs, limit=top)
    if found:
        t = Table(title="Top topics (from your own messages)")
        t.add_column("topic")
        t.add_column("conversations", justify="right")
        for tp in found:
            t.add_row(", ".join(tp.terms), str(len(tp.conversations)))
        out.print(t)
    else:
        out.print("[dim]Not enough conversations to find recurring topics.[/]")


def _check_source(source: str | None) -> Source | None:
    if source is None:
        return None
    if source not in ("chatgpt", "claude", "gemini"):
        raise _fail(f"--source must be chatgpt, claude or gemini, not {source!r}")
    return source  # type: ignore[return-value]


@app.command()
def extract(
    exports: list[Path] = typer.Argument(..., help="One or more exports (.zip or folder)."),
    output: Path = typer.Option(
        Path("memory.json"),
        "--output",
        "-o",
        help="Where to write memory.json (memory.md goes next to it).",
    ),
    use_llm: bool = typer.Option(
        False, "--llm/--no-llm", help="Use a language model, or heuristics only (offline)."
    ),
    provider: str = typer.Option(
        "ollama", "--provider", "-p", help=f"LLM provider: {', '.join(PROVIDERS)}."
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        help="Model name (default depends on the provider).",
    ),
    redact: bool = typer.Option(
        True, "--redact/--no-redact", help="Strip emails, phones, cards, IBANs, keys and addresses."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before paid API calls."),
    since: datetime | None = typer.Option(
        None, formats=["%Y-%m-%d"], help="Only use conversations from this date on."
    ),
    source: str | None = SourceOpt,
    cache: bool = typer.Option(True, "--cache/--no-cache", help="Reuse earlier LLM answers."),
    owner_id: str | None = typer.Option(
        None, help="Stable owner id to write into the PAM file (default: random UUID)."
    ),
) -> None:
    """Extract a portable memory file from one or more exports."""
    src = _check_source(source)
    parsed = _load(exports, src)
    redactor = Redactor(enabled=redact)
    since_utc = since.replace(tzinfo=timezone.utc) if since else None
    convs, natives = prepare(parsed, redactor, since_utc)
    err.print(
        f"Read {len(convs)} conversations and {len(natives)} native memories "
        f"from {', '.join(sorted({e.source for e in parsed}))}."
    )
    if not redact:
        err.print("[yellow]Redaction is OFF: personal data will be kept as written.[/]")

    memories = native_memories(natives)
    if use_llm:
        memories += _run_llm(convs, provider, model, redact, yes, cache)
    else:
        memories += heuristic_memories(convs)

    store = build(memories, convs, redactor, owner_id)
    written = save_store(store, output)
    if redactor.total:
        summary = ", ".join(f"{k.lower()} x{v}" for k, v in redactor.counts.most_common())
        err.print(f"Redacted {redactor.total} items ({summary}).")
    err.print(
        f"[green]Wrote {len(store.memories)} memories[/] to "
        + " and ".join(str(p) for p in written)
    )
    err.print(f"Next: [bold]memferry render {output} --to claude[/]")


def _run_llm(
    convs: list[Conversation],
    provider_name: str,
    model: str | None,
    redacted: bool,
    yes: bool,
    use_cache: bool,
) -> list[Memory]:
    try:
        provider = get_provider(provider_name, model)
    except ProviderError as e:
        raise _fail(str(e)) from e
    cache = llm_mod.Cache(enabled=use_cache)
    plan = llm_mod.plan(convs, provider, cache)
    t = Table(title=f"LLM plan: {provider.name} / {provider.model}")
    t.add_column("")
    t.add_column("", justify="right")
    t.add_row("chunks", str(len(plan.chunks)))
    t.add_row("already cached", str(plan.cached_calls))
    t.add_row("new map calls", str(plan.new_calls))
    t.add_row("estimated reduce calls", str(plan.reduce_calls))
    t.add_row("estimated input tokens", f"{plan.input_tokens:,}")
    t.add_row("estimated output tokens", f"{plan.output_tokens:,}")
    cost = plan.cost(provider)
    shown = "unknown" if cost is None else f"~${cost:.2f}"
    t.add_row("estimated cost (USD)", "free (local)" if provider.local else shown)
    err.print(t)
    if not provider.local and plan.new_calls:
        err.print(
            f"[bold yellow]Your conversations{' (redacted)' if redacted else ''} will be "
            f"sent to {provider.name}.[/] Estimates are rough (about ±50%)."
        )
        if cost is None:
            err.print(
                f"[yellow]memferry has no price for {provider.model}; check your "
                "provider's pricing page.[/]"
            )
        if not yes and not typer.confirm("Continue?", default=False, err=True):
            raise typer.Exit(code=1)

    def warn(msg: str) -> None:
        err.print(f"[yellow]warning:[/] {msg}")

    with err.status("Extracting...") as status:
        try:
            return llm_mod.run(
                convs,
                provider,
                cache,
                progress=lambda m: status.update(f"Extracting: {m}"),
                warn=warn,
            )
        except ProviderError as e:
            raise _fail(str(e)) from e


@app.command("render")
def render_cmd(
    memory: Path = typer.Argument(..., help="A memory.json written by memferry (or any PAM file)."),
    to: str = typer.Option(..., "--to", "-t", help=f"Target: {', '.join(TARGETS)}."),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write to a file instead of stdout."
    ),
    max_chars: int | None = typer.Option(None, help="Override the target's size limit."),
) -> None:
    """Produce paste-ready text for an assistant."""
    if to not in TARGETS:
        raise _fail(f"--to must be one of {', '.join(TARGETS)}")
    try:
        store = load_store(memory)
    except FormatError as e:
        raise _fail(str(e)) from e
    result = render(store, to, max_chars)
    target: Target = result.target
    if output:
        output.write_text(result.text + "\n", encoding="utf-8")
        err.print(f"[green]Wrote[/] {output}")
    else:
        for head, body in result.blocks:
            err.rule(head)
            out.print(body, markup=False)
        err.rule()
    if result.dropped:
        err.print(
            f"[yellow]Truncated:[/] {result.dropped} lower-priority memories did not fit "
            f"the {target} limit ({result.kept} kept). See memory.md for everything."
        )
    for note in result.notes:
        err.print(f"[dim]{note}[/]")


@app.command()
def validate(file: Path) -> None:
    """Check a Portable AI Memory v1.0 JSON file offline."""
    from memferry.validation import validation_errors

    try:
        data = json.loads(file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        typer.echo(f"Cannot read JSON: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    try:
        errors = validation_errors(data)
    except ModuleNotFoundError as exc:
        if exc.name != "jsonschema":
            raise
        raise _fail("Install with pip install 'memferry\\[validate]'.") from exc
    if errors:
        for error in errors:
            typer.echo(error, err=True)
        raise typer.Exit(code=1)
    typer.echo("Valid Portable AI Memory v1.0")


@app.command()
def merge(
    files: list[Path] = typer.Argument(..., help="Two or more memory.json files."),
    output: Path = typer.Option(Path("merged.json"), "--output", "-o", help="Output file."),
) -> None:
    """Deduplicate and merge memories from several assistants."""
    if len(files) < 2:
        raise _fail("give at least two files to merge")
    try:
        stores = [load_store(f) for f in files]
    except FormatError as e:
        raise _fail(str(e)) from e
    before = sum(len(s.memories) for s in stores)
    merged = merge_stores(stores)
    written = save_store(merged, output)
    err.print(
        f"[green]Merged[/] {before} memories into {len(merged.memories)} "
        f"({before - len(merged.memories)} duplicates folded). Wrote "
        + " and ".join(str(p) for p in written)
    )


if __name__ == "__main__":
    app()
