# Starter issues

These were opened as issues #1–#10 on 2026-12-04; this file keeps the original drafts.

These are drafts of starter issues, ready to copy into GitHub. Each one is scoped so a
newcomer can finish it in an afternoon or two, points at the files to touch, and says
what "done" looks like. Suggested labels are listed under each title.

Every issue implicitly includes the project's one rule: **synthetic test data only**.

---

## 1. Add a Perplexity export parser

**Labels:** `good first issue`, `parser`, `help wanted`

Perplexity lets users download their threads. memferry should read them like the other
sources.

**Tasks**
- Request an export and document its structure in the docstring of a new
  `src/memferry/parsers/perplexity.py`: which files it contains, the keys, how timestamps
  are written, and what you are unsure about. Describe structure only, never real content.
- Implement `looks_like(data)` and `parse(reader)` following `parsers/claude.py`.
- Register the parser in `parsers/__init__.py` and add `"perplexity"` to `Source` in
  `models.py`.
- Add a fixture builder to `tests/fixtures.py`, plus tests for a normal export, an empty
  export and one malformed thread.
- Add a row to the README's "Getting your export" table.

**Done when** `memferry inspect perplexity-export.zip` shows the right thread count on a
synthetic export, and CI passes.

---

## 2. Add a Microsoft Copilot parser (Privacy Dashboard CSV)

**Labels:** `good first issue`, `parser`, `help wanted`

Copilot activity can be downloaded from the Microsoft Privacy Dashboard as CSV files.
The PAM importer notes
([portable-ai-memory/importer-mappings.md](https://github.com/portable-ai-memory/portable-ai-memory/blob/main/importer-mappings.md))
describe the columns and two timestamp formats.

**Tasks**
- Teach `ExportReader` (`parsers/_io.py`) to list `.csv` files (it already lists all files)
  and add a `read_csv` helper that uses the standard library `csv` module.
- Write `parsers/copilot.py`. Group rows into conversations, map roles, and parse both the
  ISO and `M/D/YYYY H:MM:SS +HH:MM` timestamp formats.
- Add tests that include a row with a comma and a newline inside a quoted field.

**Done when** a synthetic CSV export is detected automatically and parsed into
conversations.

---

## 3. Add a Grok (xAI) export parser

**Labels:** `good first issue`, `parser`

Same steps as #1, for Grok's data export. Check whether conversations branch. If they do,
follow the active branch, as `parsers/chatgpt.py` does.

---

## 4. Redaction: European phone numbers and UK postcodes

**Labels:** `good first issue`, `redaction`, `privacy`

`redact.py` handles international phone numbers with a leading `+`, plus Turkish and US
local formats. It misses common local formats such as German `030 12345678`
and UK `07700 900123`, and it doesn't recognize UK postcodes (`SW1A 1AA`).

**Tasks**
- Extend the `PHONE` rule or its `_phone` validator, and add a `POSTCODE` rule for UK
  postcodes.
- In `tests/test_redact.py`, add values that must be caught and **look-alikes that must
  be kept**: version numbers, order ids, dates, `ISO 9001`.
- Use fake numbers from the reserved ranges, such as Ofcom's 07700 900xxx drama range.

**Done when** the new cases pass and every existing "kept" case still passes.

---

## 5. Redaction: more secret formats

**Labels:** `good first issue`, `redaction`, `privacy`

Add these to the `API_KEY` rule (or as separate rules) in `src/memferry/redact.py`:
Slack webhook URLs (`https://hooks.slack.com/services/...`), Google OAuth access tokens
(`ya29.`), Discord bot tokens, Azure storage connection strings (`AccountKey=`) and
Twilio keys (`SK` + 32 hex digits).

**Done when** each format has one positive test and one look-alike test, using
obviously fake values.

---

## 6. Heuristic extraction in German (or Spanish)

**Labels:** `good first issue`, `i18n`

The `--no-llm` mode recognizes statements like "my name is…", "remember that…" and
"from now on…" in English and Turkish. Add a third language.

**Tasks**
- Add patterns to `PATTERNS` in `src/memferry/extract/heuristic.py`, for example
  `merk dir`, `ich heiße`, `ich wohne in`, `ab jetzt`, `ich arbeite als`.
- Add stop words to `src/memferry/textutil.py` so that topics aren't made of filler words.
- Extend `detect_language` if needed.
- Add parametrized cases to `tests/test_extract.py`, including sentences that must
  **not** match.

**Done when** the new cases pass and the English and Turkish tests are unchanged.

---

## 7. Gemini: recognize localized "Prompted" titles

**Labels:** `good first issue`, `parser`, `i18n`

In English Takeout exports, an entry's title starts with `Prompted `. Other languages
use other prefixes, which memferry doesn't know yet. Today it keeps the whole title as the
prompt (see `_PROMPT_PREFIXES` in `parsers/gemini.py`).

**Tasks**
- Collect the prefixes for a few languages: request a Takeout in another account language,
  or find them in Google's help pages. Add them to `_PROMPT_PREFIXES`.
- Add a test per language using `gm_prompted` in `tests/fixtures.py`, adjusted to take a
  prefix.

**Done when** prompts from those languages come out without the prefix.

---

## 8. New render target: `agents-md` for coding assistants

**Labels:** `good first issue`, `enhancement`

Coding assistants read project or user instruction files (`AGENTS.md`, `CLAUDE.md`,
`.cursorrules`). Add a `--to agents-md` target that writes a short "About the user"
section: preferences and identity (skills, environment) only, with no people or personal
facts.

**Tasks**
- Add the target to `Target`, `TARGETS` and `LIMITS` in `src/memferry/render.py`. Choose a
  modest default limit, such as 3,000 characters.
- Add tests showing that `relationship` memories are never included.
- Document the target in the README's paste limits table.

---

## 9. `memferry validate` command

**Labels:** `good first issue`, `enhancement`

Add a command that checks any file against the Portable AI Memory v1.0 JSON schema and
reports what's wrong, so other tools can test their output too.

**Tasks**
- Ship the schema as package data (it's in `tests/data/`; mind the Apache-2.0 NOTICE),
  and add `jsonschema` as an optional extra: `memferry[validate]`.
- Add `validate FILE` to `cli.py`. It exits 0 when the file is valid, and prints readable
  errors (JSON path plus message) when it isn't.
- Also check the memferry profile rules in `docs/FORMAT.md` §3.1 when
  `metadata.memferry` is present.

**Done when** files written by memferry validate, and a hand-broken file produces a clear
error.

---

## 10. Record the README demo

**Labels:** `good first issue`, `documentation`

The README has a placeholder for a demo. Record about 30 seconds of the quickstart
(`inspect`, then `extract`, then `render --to claude`) on a **synthetic** export:

```bash
uv run python -c "from tests import fixtures as fx; from pathlib import Path; fx.write_chatgpt_zip(Path('demo.zip'), fx.story(fx.STORY_EN) + fx.story(fx.STORY_TR, prefix='tr', start_day=10))"
```

Use [asciinema](https://asciinema.org) and convert the recording to a GIF with
[agg](https://github.com/asciinema/agg). Save it as `docs/demo.gif` and replace the
placeholder line in `README.md`.

**Done when** the GIF is under 2 MB, readable at GitHub's README width, and shows no real
data.
