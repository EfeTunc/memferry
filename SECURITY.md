# Security and privacy policy

memferry handles some of the most personal data people have: everything they've ever
typed to an AI assistant. We treat privacy bugs as security bugs.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately through GitHub:
**Security → Report a vulnerability** on this repository
([private vulnerability reporting](https://docs.github.com/en/code-security/security-advisories/guidance-on-reporting-and-writing-information-about-vulnerabilities/privately-reporting-a-security-vulnerability)).

Include the version (`memferry --version`), your OS, and steps to reproduce with
**synthetic** data. Never send us a real export or real personal data, even redacted.

We aim to acknowledge a report within 5 days and to ship a fix or a mitigation for
confirmed issues within 30 days. With your permission, we'll credit you in the changelog.

## What counts

- Personal data reaching a file or an LLM when redaction is on (a missed pattern for a
  common format is a bug, not a feature request)
- Any network call memferry makes other than the LLM calls you explicitly asked for
- Data sent to a cloud provider without the confirmation prompt (when `--yes` was not given)
- Reading or writing files outside the paths you passed in
- Crashes or excessive memory use caused by a crafted export (for example, zip bombs)
- Secrets or personal data leaking into logs, error messages, the cache or the
  conversation index

## What doesn't count

- Redaction missing an unusual format. Please open a normal issue for that, using the
  redaction pattern template, with a synthetic example.
- Data you sent to a cloud provider after confirming the prompt. That provider's policy
  applies.
- Vulnerabilities in Ollama, the Anthropic SDK or the OpenAI SDK. Report those upstream.

## Supported versions

Only the latest release gets security fixes while memferry is in 0.x.

## Design notes for reviewers

- The only network code is in `src/memferry/extract/providers.py`, and it runs only from
  `extract --llm`.
- Redaction (`src/memferry/redact.py`) runs on every conversation before extraction and
  again on every memory before it's written.
- The LLM cache in `~/.cache/memferry/llm` holds model *responses*, which are already
  redacted. The directory is created with mode `0700`. Delete it at any time.
