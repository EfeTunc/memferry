# Contributing to memferry

Thanks for helping people own their AI memory. Contributions of any size are welcome:
bug reports, new parsers, redaction patterns, translations, docs.

By taking part you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## The one rule: no real data

**Never commit, attach or paste a real export or real personal data**, not in issues,
pull requests, tests or screenshots. That includes your own data, and it includes
redacted data.

When you need an example, build a *synthetic* one. The helpers in
[`tests/fixtures.py`](tests/fixtures.py) generate ChatGPT, Claude and Gemini exports in
code. To show us an unfamiliar export shape, write the smallest JSON with the same
*structure* and made-up values. Invented names, `example.org` emails and published test
card numbers are fine.

The repository's `.gitignore` excludes `*.zip`, `exports/`, root-level `*.json` and
`.env`. Please don't weaken it.

## Development setup

memferry uses [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/EfeTunc/memferry && cd memferry
```

```bash
uv sync
```

```bash
uv run memferry --help
```

Before you push, run the same checks CI runs:

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

CI runs the tests on Python 3.10–3.13 on Linux, and on 3.12 on macOS and Windows.

## Project layout

```text
src/memferry/
  parsers/      one module per source; each returns models.ParsedExport
  models.py     Conversation / Message / NativeMemory (source-independent)
  redact.py     redaction rules
  extract/      heuristic.py (offline), llm.py (map-reduce), providers.py (network)
  schema.py     PAM store, memferry profile, memory.md writer
  merge.py      dedupe and merge
  render.py     paste-ready output per target
  cli.py        Typer commands
tests/          pytest; fixtures.py builds synthetic exports
docs/FORMAT.md  the file format
```

## Common contributions

### A new source (Perplexity, Copilot, Grok, …)

1. Add `src/memferry/parsers/<source>.py` with `looks_like(data) -> bool` and
   `parse(reader) -> ParsedExport`. Copy the style of `claude.py`.
2. Document the format you expect in the module docstring, including what you are *unsure*
   about and which version or date you checked.
3. Be defensive. One bad conversation should add a warning, not crash the run.
4. Register the parser in `parsers/__init__.py` and add the source to the `Source`
   literal in `models.py`.
5. Add a builder to `tests/fixtures.py` and tests for: the normal case, an empty export
   and a malformed entry.
6. Add a row to the "Getting your export" table in the README.

### A redaction pattern

Add a `Rule` to `RULES` in `src/memferry/redact.py`. Every new rule needs tests in
`tests/test_redact.py` covering both sides: values it must catch, and look-alikes it must
leave alone (dates, versions, order numbers…). Use a validator (checksum, length, prefix)
whenever the format has one.

### A language for heuristic extraction

Patterns live in `PATTERNS` in `src/memferry/extract/heuristic.py`, and stop words in
`src/memferry/textutil.py`. Add both, plus cases in `tests/test_extract.py`. Turkish
is the reference example.

### LLM providers

Providers implement `Provider.complete(system, user, schema) -> str` in
`extract/providers.py`. Network code belongs only there. Import the SDK inside
`complete` so it stays an optional extra, and add a price entry if the provider publishes
prices.

## Pull requests

- Keep PRs small and focused. Write commit messages in the imperative ("Add Copilot
  parser").
- Add or update tests. Coverage is above 90%, so please keep it there.
- Update `CHANGELOG.md` under **Unreleased**.
- If you change the file format, update `docs/FORMAT.md` and explain why in the PR.
- If your change makes a new network call, writes a new file or touches redaction, say
  so in the PR description.

## Releasing (maintainers)

1. Update the version in `pyproject.toml` and `src/memferry/__init__.py`, and move the
   **Unreleased** entries in the changelog under the new version.
2. `uv build`, then check that `dist/` contains only the package.
3. Push a `vX.Y.Z` tag. The `Release` workflow checks that the tag matches the version,
   runs the tests, builds and publishes to PyPI with trusted publishing (no token).
