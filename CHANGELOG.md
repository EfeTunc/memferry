# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Microsoft Copilot Privacy Dashboard CSV parser for the activity-history and chat-activity
  layouts, including both documented timestamp formats and quoted multiline messages.

## [0.1.0] - 2026-12-04

First public release.

### Added

- Parsers for the ChatGPT export (including branched conversations and split
  `conversations-NNN.json` files), the Claude export (conversations, `memories.json`,
  projects) and Google Takeout Gemini activity (three known JSON variants). Exports can be
  read from a `.zip`, a folder or a single file, and the source is detected automatically.
- Portable output: `memory.json` is a valid Portable AI Memory v1.0 store, with a
  memferry profile under `metadata.memferry`, plus a readable `memory.md`.
- `--no-llm` extraction: explicit statements in English and Turkish, recurring entities,
  TF-IDF topic groups, and the assistants' own stored memories.
- `--llm` extraction: map-reduce through Anthropic, OpenAI or a local Ollama model, with an
  on-disk cache, a cost estimate and confirmation before paid calls.
- Redaction on by default: emails, phone numbers, payment cards (Luhn-checked), IBANs
  (mod-97-checked), API keys and tokens, JWTs, Turkish national ID numbers, US SSNs, IP
  addresses and street addresses (English and Turkish).
- `render` targets `claude`, `chatgpt`, `gemini` and `markdown`, with priority-based
  truncation and a warning when something doesn't fit.
- `merge` to deduplicate memories across assistants.
- CLI: `inspect`, `extract`, `render`, `merge`.

[Unreleased]: https://github.com/EfeTunc/memferry/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/EfeTunc/memferry/releases/tag/v0.1.0
