# memferry memory format

**Profile version 1 · built on Portable AI Memory (PAM) v1.0**

This document specifies the files memferry writes, so other tools can read and write them
too. memferry does not define a new interchange format. Its output is a valid
[Portable AI Memory v1.0](https://portable-ai-memory.org/spec/v1.0) store, and memferry adds
a small, optional **profile**: a set of conventions plus extra keys under
`metadata.memferry`, which PAM permits.

The key words MUST, SHOULD and MAY are used as in RFC 2119.

## 1. Files

| File | Purpose |
|---|---|
| `memory.json` | Machine-readable store. MUST validate against the PAM v1.0 JSON schema. |
| `memory.md` | Human-readable rendering of the same memories, written next to it. It is informational: tools MUST NOT read memories back from it. |

Both files are UTF-8. `memory.json` is pretty-printed, but consumers MUST NOT depend on
formatting.

## 2. Store (top level)

memferry writes the following PAM fields:

| Field | Value |
|---|---|
| `schema` | `"portable-ai-memory"` |
| `schema_version` | `"1.0"` |
| `spec_uri` | `"https://portable-ai-memory.org/spec/v1.0"` |
| `export_id` | random UUID v4, new on every write |
| `exported_by` | `"memferry/<version>"` |
| `export_date` | ISO 8601 UTC timestamp |
| `owner.id` | random UUID v4, or the value of `--owner-id`. `merge` keeps the first input's owner. |
| `memories` | see §3 |
| `conversations_index` | only the conversations that back at least one memory (see §5) |
| `integrity` | `canonicalization: "RFC8785"`, `checksum`, `total_memories` (the PAM integrity block) |

Readers MUST accept any other PAM top-level fields and SHOULD preserve them when
rewriting. memferry itself preserves them.

## 3. Memory objects

Each memory is a PAM `MemoryObject`. memferry fills the fields as follows:

| Field | memferry usage |
|---|---|
| `id` | `"mem-"` plus the first 16 hex digits of the content hash. Ids are stable for identical content. |
| `type` | one of the PAM types; see §4 for the section mapping |
| `status` | `"active"` (other PAM statuses are read and respected) |
| `content` | one sentence in natural language with whitespace collapsed. Template-based items are in English; statements copied from the user keep the user's language. |
| `content_hash` | PAM §6: `sha256:` + hex(SHA-256(NFC(lowercase(trim(collapse_spaces(content)))))) |
| `tags` | lowercase, `^[a-z0-9][a-z0-9_-]*$`; e.g. `explicit`, `native`, `llm`, `topic`, `entity` |
| `confidence.initial/current` | 0–1; see §6 |
| `confidence.decay_model` | `"none"` |
| `temporal.created_at` | date of the earliest source conversation, or the time of writing if no date is known |
| `temporal.updated_at` | date of the latest source conversation |
| `provenance.platform` | platform of the most recent source: `chatgpt`, `claude` or `gemini` |
| `provenance.conversation_ref` | id of that conversation in the original export |
| `provenance.extraction_method` | `api_export` (native), `explicit_user_input` (explicit), `llm_inference` (llm), `null` (heuristic) |
| `provenance.extractor` | `"memferry/<version>"` |
| `metadata.language` | optional BCP 47 tag; memferry guesses `en`, `tr` or `de` |
| `metadata.memferry` | the profile block (§3.1) |

### 3.1 `metadata.memferry`

```json
{
  "profile_version": "1",
  "section": "identity",
  "method": "explicit",
  "mentions": 3,
  "sources": [
    {
      "platform": "chatgpt",
      "conversation_ref": "6721f0c2-…",
      "title": "Kubernetes alerts",
      "date": "2025-01-02T09:14:00Z"
    }
  ],
  "terms": ["lighthouse"]
}
```

| Key | Type | Meaning |
|---|---|---|
| `profile_version` | string | `"1"` for this document |
| `section` | string | one of `identity`, `preferences`, `projects`, `people`, `facts`, derived from `type` (§4) |
| `method` | string | `native`: the assistant had already stored it (e.g. Claude `memories.json`, project descriptions, ChatGPT custom instructions). `explicit`: the user stated it directly ("remember that…", "my name is…"). `llm`: inferred by a language model. `heuristic`: inferred statistically (recurring topics and entities). |
| `mentions` | integer ≥ 1 | how many times the memory was found, summed across merges |
| `sources` | array | every conversation that supports the memory, oldest first. `title` is redacted like the content. `date` may be `null`. |
| `terms` | array of strings | optional, heuristic entities only: the normalized words of the entity |

Readers MUST ignore keys they don't know. Writers MUST NOT put personal data in the
profile block that isn't already in `content` or `sources[].title`.

## 4. Sections

The five sections are a presentation layer on top of PAM types:

| Section | PAM types | Meaning |
|---|---|---|
| `identity` | `identity`, `skill`, `environment` | who the user is: name, work, location, skills, tools |
| `preferences` | `preference`, `instruction` | how the user wants an assistant to behave |
| `projects` | `project`, `goal` | ongoing work and what it is about |
| `people` | `relationship` | people (and pets) in the user's life |
| `facts` | `fact`, `context`, `custom` | everything else that stays true |

Project-scoped instructions (for example, a Claude project's prompt) are stored as
`project` memories, not as `instruction` memories, because they do not apply everywhere.

## 5. Conversation index

`conversations_index` uses PAM's `ConversationIndexEntry`. memferry writes `id`,
`platform`, `title` (redacted), `message_count`, `temporal.created_at`,
`temporal.updated_at` and `derived_memories`. It lists only conversations that are cited by
at least one memory, and it never includes message text. `derived_memories` is rebuilt
from `metadata.memferry.sources` on every write, including after merges.

## 6. Confidence

| Method | Typical value |
|---|---|
| native | 0.95 |
| explicit | 0.70–0.90, depending on the pattern |
| llm | the model's own score; anything below 0.6 is dropped |
| heuristic | 0.30–0.70, growing with the number of conversations |

When two memories merge, `current` becomes `min(0.99, max(a, b) + 0.05)` and
`last_reinforced` becomes the later `updated_at`.

## 7. Merging and deduplication

1. **Exact:** equal `content_hash` values are the same memory.
2. **Near-duplicate:** within the same section, if the Jaccard overlap of the two
   memories' word sets (case-folded, numbers kept, stop words removed) is ≥ 0.8, they are
   the same memory.

The surviving copy is chosen by method strength (`native > explicit > llm > heuristic`),
then confidence, then length. Sources are united, `mentions` are summed,
`temporal.created_at` becomes the earliest and `updated_at` the latest.

## 8. Privacy requirements

Writers following this profile:

- MUST redact by default before writing `content` and `sources[].title`, at least for
  email addresses, phone numbers, payment card numbers, IBANs, API keys/tokens, national
  ID numbers and street addresses. Redacted spans are replaced with `[LABEL]`
  (e.g. `[EMAIL]`).
- MUST NOT store raw message text other than the memory itself.
- MUST NOT store account identifiers from the export (e.g. Claude `users.json`).

## 9. Compatibility and versioning

- Any PAM 1.x reader can read these files. Readers that don't know the profile simply see
  standard PAM memories.
- memferry reads any PAM 1.x file. Memories without `metadata.memferry` are placed in a
  section by their `type` and treated as having one mention.
- Changes to the profile that only add keys keep `profile_version` at `"1"`. A change that
  alters the meaning of an existing key increments it.

## 10. Example

```json
{
  "schema": "portable-ai-memory",
  "schema_version": "1.0",
  "spec_uri": "https://portable-ai-memory.org/spec/v1.0",
  "export_id": "3d0e5a0c-2a4b-4f63-9a0e-8f3b1d2c4e5f",
  "exported_by": "memferry/0.1.0",
  "export_date": "2026-12-04T12:00:00Z",
  "owner": { "id": "9b1f0b9e-5c7d-4a59-8f53-2f0e0f7f1a11", "did": null,
             "created_at": "2026-12-04T12:00:00Z" },
  "memories": [
    {
      "id": "mem-3f9c1a7e2b4d6c80",
      "type": "preference",
      "custom_type": null,
      "status": "active",
      "content": "Prefers short bullet-point answers.",
      "content_hash": "sha256:…",
      "summary": null,
      "tags": ["explicit", "preference"],
      "confidence": { "initial": 0.75, "current": 0.8, "decay_model": "none",
                      "last_reinforced": "2025-04-03T09:00:00Z" },
      "temporal": { "created_at": "2025-01-05T00:00:00Z",
                    "updated_at": "2025-04-03T09:00:00Z",
                    "valid_from": "2025-01-05T00:00:00Z",
                    "valid_until": null, "superseded_by": null },
      "provenance": { "platform": "gemini", "platform_user_id": null,
                      "conversation_ref": "gemini-bbb222", "message_ref": null,
                      "extraction_method": "explicit_user_input",
                      "extracted_at": "2026-12-04T12:00:00Z",
                      "extractor": "memferry/0.1.0" },
      "metadata": {
        "language": "en",
        "memferry": {
          "profile_version": "1", "section": "preferences", "method": "explicit",
          "mentions": 2,
          "sources": [
            { "platform": "chatgpt", "conversation_ref": "c4",
              "title": "Style", "date": "2025-01-05T00:00:00Z" },
            { "platform": "gemini", "conversation_ref": "gemini-bbb222",
              "title": "I prefer short answers.", "date": "2025-04-03T09:00:00Z" }
          ]
        }
      }
    }
  ],
  "conversations_index": [
    { "id": "c4", "platform": "chatgpt", "title": "Style", "message_count": 2,
      "temporal": { "created_at": "2025-01-05T00:00:00Z" },
      "derived_memories": ["mem-3f9c1a7e2b4d6c80"] }
  ],
  "integrity": { "canonicalization": "RFC8785", "checksum": "sha256:…",
                 "total_memories": 1 }
}
```

## 11. Source formats (informative)

The export formats memferry reads are not documented by their vendors. What memferry
expects, and where it is unsure, is described in the module docstrings:
[`parsers/chatgpt.py`](../src/memferry/parsers/chatgpt.py),
[`parsers/claude.py`](../src/memferry/parsers/claude.py) and
[`parsers/gemini.py`](../src/memferry/parsers/gemini.py).
