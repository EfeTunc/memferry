# memferry

**Take what ChatGPT, Claude and Gemini know about you, and bring it to any other assistant. Local-first and open source.**

[![CI](https://github.com/EfeTunc/memferry/actions/workflows/ci.yml/badge.svg)](https://github.com/EfeTunc/memferry/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/memferry)](https://pypi.org/project/memferry/)
[![Python](https://img.shields.io/pypi/pyversions/memferry)](https://pypi.org/project/memferry/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/EfeTunc/memferry/blob/main/LICENSE)

<!-- DEMO: replace with an asciinema recording or GIF of the quickstart below.
     Record with: asciinema rec demo.cast && agg demo.cast docs/demo.gif -->
> 🎬 _Demo recording coming soon._

memferry reads the official data exports from ChatGPT, Claude and Gemini. It works out
who you are, how you like answers, what you're working on and who you mention, and writes
the result to an open, portable file. From that file it produces text you can paste
straight into another assistant's memory or custom-instruction settings.

- **Works offline by default.** Heuristic extraction runs on your own machine. You can
  also use an LLM, including a fully local one through Ollama.
- **Redacts by default.** Emails, phone numbers, card numbers, IBANs, API keys, ID numbers
  and street addresses are stripped before anything is sent to a model or written to a
  file.
- **Shows its sources.** Every memory records the conversation and date it came from.
- **Uses an open format.** The output is
  [Portable AI Memory (PAM) v1.0](https://portable-ai-memory.org/spec/v1.0), so other
  tools can read it. See [docs/FORMAT.md](https://github.com/EfeTunc/memferry/blob/main/docs/FORMAT.md).

## 30-second quickstart

```bash
pipx install memferry
```

```bash
memferry inspect ~/Downloads/chatgpt-export.zip
```

```bash
memferry extract ~/Downloads/chatgpt-export.zip -o memory.json
```

```bash
memferry render memory.json --to claude
```

`extract` writes `memory.json` (machine-readable) and `memory.md` (for you to read and
edit). `render` prints text ready to paste. Swap `--to claude` for `chatgpt`, `gemini`
or `markdown`.

Have exports from more than one assistant? Extract each one, then merge them:

```bash
memferry merge chatgpt.json claude.json gemini.json -o memory.json
```

## Better results with a language model

Heuristics catch explicit statements ("remember that…", "my name is…", "from now on…"),
along with recurring projects and topics. A language model also catches what you implied
but never said outright.

Fully local, nothing leaves your machine ([install Ollama](https://ollama.com) first):

```bash
memferry extract export.zip --llm --provider ollama --model llama3.1
```

With a cloud model, memferry first shows the number of calls, the estimated tokens and an
estimated cost, then asks before it sends anything:

```bash
pipx inject memferry anthropic
```

```bash
memferry extract export.zip --llm --provider anthropic --model claude-haiku-5-5
```

| Provider | Install | Credentials | Default model |
|---|---|---|---|
| `ollama` | nothing extra | none (local) | `llama3.1` |
| `anthropic` | `pipx inject memferry anthropic` | `ant auth login` or `ANTHROPIC_API_KEY` | `claude-opus-5-5` |
| `openai` | `pipx inject memferry openai` | `OPENAI_API_KEY` | `gpt-5-mini` |

LLM answers are cached in `~/.cache/memferry` (or `$MEMFERRY_CACHE`), so a re-run only pays
for what changed. Add `--no-cache` to turn caching off.

## Getting your export

| Assistant | Where | What you get |
|---|---|---|
| **ChatGPT** | Settings → Data controls → Export data. A download link arrives by email. | A `.zip` with `conversations.json` |
| **Claude** | Settings → Privacy → Export data. A download link arrives by email. | A `.zip` with `conversations.json`, and in some exports also `memories.json` and `projects.json` |
| **Gemini** | [Google Takeout](https://takeout.google.com): click *Deselect all*, then select **My Activity**. Under *All activity data included*, keep only **Gemini Apps**. Under *Multiple formats*, choose **JSON**. | A `.zip` with `Takeout/My Activity/Gemini Apps/MyActivity.json` |

You can point memferry at the `.zip` file or at the unzipped folder; it works out which
assistant the export came from.

Known gaps in what the assistants export (as of late 2026):

- **ChatGPT** does not include your saved memories in the export. memferry does pick up
  your custom instructions if they appear in your conversations.
- **Claude** includes `memories.json` in some exports and not in others.
- **Gemini** exports an activity log, not full conversations. Some responses are truncated.
  If Gemini Apps Activity was turned off, the export is empty.

## Privacy

**Nothing leaves your machine unless you pass `--llm` with a cloud provider.**

- memferry has no telemetry and no update checks. The only network calls it makes are the
  LLM requests you explicitly ask for, after you've seen the cost estimate and confirmed.
- Redaction is on by default. It runs on everything before it's sent to a model and again
  on everything before it's written to a file. Turn it off with `--no-redact`.
- Redaction is pattern-based. It lowers the risk but doesn't remove it, so read
  `memory.md` before you paste it anywhere.
- Your exports are only read, never modified or uploaded.
- With `--provider ollama`, model calls go to your local Ollama server
  (`$OLLAMA_HOST`, default `localhost:11434`).
- Keep your exports out of git. This repository's `.gitignore` excludes `*.zip`,
  `exports/` and JSON files in the root.

See [SECURITY.md](https://github.com/EfeTunc/memferry/blob/main/SECURITY.md) for how to report a privacy or security problem.

## Command reference

```text
memferry inspect <export>...              stats: conversations, date range, top topics
memferry extract <export>... -o FILE      write FILE (.json) and FILE (.md)
    --llm / --no-llm                      model-based or heuristic extraction (default: heuristic)
    --provider ollama|anthropic|openai    LLM provider (default: ollama)
    --model NAME                          model name for the provider
    --since YYYY-MM-DD                    only use conversations from this date on
    --redact / --no-redact                strip personal data (default: on)
    --yes                                 don't ask before paid API calls
    --source chatgpt|claude|gemini        skip auto-detection
memferry render FILE --to claude|chatgpt|gemini|markdown [-o OUT] [--max-chars N]
memferry validate FILE                    check PAM v1.0 offline (pip install 'memferry[validate]')
memferry merge A.json B.json ... -o FILE  deduplicate and merge
```

Install the optional validator with `pip install 'memferry[validate]'`. Run
`memferry validate memory.json` to check the file against the bundled PAM
schema. It also checks [profile fields](docs/FORMAT.md#31-metadatamemferry)
when present. Invalid files produce JSON paths on stderr and exit code 1.
The command runs offline and leaves the file unchanged.

### Paste limits

| Target | Limit used | Where to paste |
|---|---|---|
| `chatgpt` | 1,500 characters per field (two fields) | Settings → Personalization → Custom instructions |
| `claude` | 8,000 characters (*unverified*) | Claude's memory import in settings |
| `gemini` | 4,000 characters (*unverified*) | Gemini's Saved info, one line per entry |
| `markdown` | none | anywhere that accepts a file or long text |

When the memories don't fit, memferry keeps the most important ones first. Confident
memories (0.8 or higher) from every section come before less certain ones. Within each
group the order is preferences, identity, projects, people, then facts. memferry tells you
how many memories were left out. Use `--max-chars` to change a limit.

## The format

`memory.json` is a valid **Portable AI Memory v1.0** file. memferry stores the data that
PAM has no field for (section, extraction method, every source conversation) under
`metadata.memferry`, which PAM explicitly allows. Any PAM-aware tool can read memferry
output, and memferry can read any PAM file. The full profile is in
[docs/FORMAT.md](https://github.com/EfeTunc/memferry/blob/main/docs/FORMAT.md).

## Contributing

Bug reports with a small *synthetic* example are the most helpful thing you can send.
Never attach your real export. New parsers (Perplexity, Copilot, Grok…), more redaction
patterns and more languages are very welcome. Start with [CONTRIBUTING.md](https://github.com/EfeTunc/memferry/blob/main/CONTRIBUTING.md)
and the issues labelled
[good first issue](https://github.com/EfeTunc/memferry/labels/good%20first%20issue).

## Related projects

- [Portable AI Memory](https://portable-ai-memory.org): the interchange format memferry writes.
- [memorypass](https://github.com/nestdaddy-ai/memorypass): imports exports into a local
  archive and serves it to assistants over MCP. memferry and memorypass complement each
  other: memorypass keeps a searchable archive, while memferry produces a distilled memory
  you can paste into an assistant.

## License

[MIT](https://github.com/EfeTunc/memferry/blob/main/LICENSE). The PAM JSON schema under `src/memferry/data/` is Apache-2.0 (see the NOTICE file
there).
