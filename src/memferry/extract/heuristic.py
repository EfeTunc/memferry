"""``--no-llm`` extraction: explicit statements, recurring projects, entities and topics.

Only the user's own messages are used as evidence. Everything here is deterministic and
runs offline. It is deliberately conservative: it would rather miss a fact than invent one.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass

from memferry.models import Conversation, NativeMemory
from memferry.schema import Memory, MemoryType, SourceRef, make_memory, source_ref
from memferry.textutil import STOPWORDS, content_words, fold, sentences, truncate

# Names must be capitalized even though the surrounding patterns are case-insensitive.
_NAME = r"(?P<x>(?-i:[A-ZÇĞİÖŞÜ][\w'’-]+(?:\s+[A-ZÇĞİÖŞÜ][\w'’-]+)?))"
_PHRASE = r"(?P<x>[^.!?\n]{3,80}?)"
_END = r"(?=[.!?,;\n]|\s+(?:and|but|so|because|ve|ama|çünkü)\s|$)"
_REL_EN = (
    r"wife|husband|partner|girlfriend|boyfriend|fiancée?|son|daughter|kid|child|mother|mom|"
    r"mum|father|dad|brother|sister|boss|manager|friend|colleague|coworker|co-?founder|"
    r"teammate|advisor|supervisor|cat|dog"
)
_REL_TR = (
    r"eşim|karım|kocam|sevgilim|annem|babam|oğlum|kızım|kardeşim|ablam|abim|patronum|"
    r"müdürüm|yöneticim|arkadaşım|iş arkadaşım|ortağım|hocam|danışmanım|kedim|köpeğim"
)
# "I'm a bit tired", "I'm a big fan of ..." are not job titles.
_NOT_ROLES = {"bit", "little", "lot", "big", "huge", "fan", "total", "complete", "real"}


@dataclass(frozen=True)
class Pattern:
    rx: re.Pattern[str]
    type: MemoryType | None  # None: classify the captured text
    confidence: float
    template: Callable[[str, re.Match[str]], str]


def _same(sentence: str, _m: re.Match[str]) -> str:
    return sentence


def _cap(m: re.Match[str]) -> str:
    return m.group("x").strip(" ,.;:'\"")


def _p(
    rx: str,
    type: MemoryType | None,
    conf: float,
    template: Callable[[str, re.Match[str]], str] = _same,
) -> Pattern:
    return Pattern(re.compile(rx, re.IGNORECASE | re.UNICODE), type, conf, template)


PATTERNS: tuple[Pattern, ...] = (
    # --- explicit "remember" requests (EN / TR) ----------------------------------------
    _p(
        r"^(?:please\s+)?(?:remember|note|keep in mind|don'?t forget|for (?:future|later) "
        r"reference)(?:\s+that)?[:,]?\s+(?P<x>.{8,300})",
        None,
        0.9,
        lambda s, m: _cap(m),
    ),
    _p(
        r"^(?:lütfen\s+)?(?:şunu\s+)?(?:hatırla|unutma|aklında tut|not al)(?:\s+ki)?[:,]?\s+"
        r"(?P<x>.{8,300})",
        None,
        0.9,
        lambda s, m: _cap(m),
    ),
    _p(
        r"(?P<x>.{8,300}?)[,.]?\s+(?:bunu\s+)?(?:unutma|aklında tut|hatırla)[.!]?$",
        None,
        0.85,
        lambda s, m: _cap(m),
    ),
    # --- German: explicit statements only, avoiding questions and quoted examples -------
    _p(
        r"^(?:bitte\s+)?merke? dir(?:,? dass|[:,])?\s+(?P<x>[^?]{8,300})$",
        None,
        0.9,
        lambda s, m: _cap(m),
    ),
    _p(
        r"^ich (?:heiße|heisse) "
        r"(?P<x>(?-i:[A-ZÄÖÜ][\w'’-]+(?:\s+[A-ZÄÖÜ][\w'’-]+)?))[.!]?$",
        "identity",
        0.9,
        lambda s, m: f"User's name is {_cap(m)}.",
    ),
    _p(
        r"^ich wohne in (?P<x>(?-i:[A-ZÄÖÜ][\w-]*(?: [A-ZÄÖÜ][\w-]*)*))[.!]?$",
        "identity",
        0.85,
        lambda s, m: f"Lives in {_cap(m)}.",
    ),
    _p(
        r"^ich arbeite als (?P<x>(?-i:[A-ZÄÖÜ][\w-]+(?: [A-ZÄÖÜ][\w-]+)*))[.!]?$",
        "identity",
        0.8,
        lambda s, m: f"Works as {_cap(m)}.",
    ),
    _p(
        r"^ab jetzt[:,]?\s+(?:bitte\s+)?(?:antworte|schreibe?|nutze|erkläre)\b[^?]{3,250}$",
        "instruction",
        0.85,
    ),
    # --- standing instructions ---------------------------------------------------------
    _p(
        r"\b(?:from now on|going forward|in (?:all )?future (?:answers|replies|chats))\b.{5,250}",
        "instruction",
        0.85,
    ),
    _p(
        r"^(?:please\s+)?(?:always|never)\s+(?:respond|reply|answer|write|use|give|talk|speak|"
        r"keep|avoid|include|format|explain|address)\b.{3,250}",
        "instruction",
        0.8,
    ),
    _p(
        r"\b(?:bundan sonra|bundan böyle|her zaman|asla)\b.{3,250}"
        r"(?:yaz|cevap ver|yanıtla|kullan|konuş|açıkla|anlat|kısa tut|ekle)\w*",
        "instruction",
        0.8,
    ),
    # --- identity ---------------------------------------------------------------------
    _p(rf"\bmy name is {_NAME}", "identity", 0.9, lambda s, m: f"User's name is {_cap(m)}."),
    _p(rf"\bcall me {_NAME}", "identity", 0.85, lambda s, m: f"Prefers to be called {_cap(m)}."),
    _p(
        rf"\b(?:benim adım|adım|ismim)\s+{_NAME}",
        "identity",
        0.9,
        lambda s, m: f"User's name is {_cap(m)}.",
    ),
    _p(
        rf"\bbana {_NAME} (?:de|diye hitap et)",
        "identity",
        0.85,
        lambda s, m: f"Prefers to be called {_cap(m)}.",
    ),
    _p(
        rf"\bI(?:'m| am) (?:a|an) {_PHRASE}{_END}",
        "identity",
        0.7,
        lambda s, m: f"User is a {_cap(m)}.",
    ),
    _p(
        rf"\bI work (?:as (?:a|an)\s+){_PHRASE}{_END}",
        "identity",
        0.8,
        lambda s, m: f"Works as a {_cap(m)}.",
    ),
    _p(rf"\bI work (?:at|for) {_NAME}", "identity", 0.8, lambda s, m: f"Works at {_cap(m)}."),
    _p(
        rf"\bI (?:live in|am based in|'m based in) {_NAME}",
        "identity",
        0.8,
        lambda s, m: f"Lives in {_cap(m)}.",
    ),
    _p(rf"\bI(?:'m| am) from {_NAME}", "identity", 0.75, lambda s, m: f"Is from {_cap(m)}."),
    _p(
        r"(?P<x>[^.!?\n]{3,60}?) olarak çalışıyorum",
        "identity",
        0.8,
        lambda s, m: f"Works as {_cap(m)}.",
    ),
    _p(
        rf"{_NAME}['’]?(?:da|de|ta|te) yaşıyorum",
        "identity",
        0.8,
        lambda s, m: f"Lives in {_cap(m)}.",
    ),
    _p(
        r"\bI(?:'m| am) (?:studying|a student (?:of|in)) (?P<x>[^.!?\n]{3,60}?)" + _END,
        "identity",
        0.75,
        lambda s, m: f"Studies {_cap(m)}.",
    ),
    # --- preferences ------------------------------------------------------------------
    _p(
        r"\bI (?:prefer|'d rather|would rather|like it when you|like it if you) "
        r"(?P<x>[^.!?\n]{3,150})",
        "preference",
        0.75,
        lambda s, m: f"Prefers {_cap(m)}.",
    ),
    _p(
        r"(?P<x>[^.!?\n]{3,100}?) tercih ederim",
        "preference",
        0.75,
        lambda s, m: f"Prefers {_cap(m)}.",
    ),
    # --- people -----------------------------------------------------------------------
    _p(
        rf"\bmy (?P<rel>{_REL_EN})(?:'s name)?(?:\s+is|,)?(?:\s+(?:named|called))?\s+{_NAME}",
        "relationship",
        0.75,
        lambda s, m: f"User's {m.group('rel').lower()} is {_cap(m)}.",
    ),
    _p(
        rf"\b(?P<rel>{_REL_TR})(?:in adı| adı)?\s+{_NAME}",
        "relationship",
        0.75,
        lambda s, m: f"User's {m.group('rel').lower()} ({_rel_en(m.group('rel'))}) is {_cap(m)}.",
    ),
    # --- projects ---------------------------------------------------------------------
    _p(
        r"\bI(?:'m| am) (?:working on|building|developing|writing) (?P<x>[^.!?\n]{4,100}?)" + _END,
        "project",
        0.7,
        lambda s, m: f"Working on {_cap(m)}.",
    ),
    _p(
        r"\bmy (?:side )?project(?:,| is| called|:)\s+(?P<x>[^.!?\n]{3,100}?)" + _END,
        "project",
        0.75,
        lambda s, m: f"Working on project {_cap(m)}.",
    ),
    _p(
        r"(?P<x>[^.!?\n]{3,60}?) (?:projesi|projem) üzerinde çalışıyorum",
        "project",
        0.75,
        lambda s, m: f"Working on project {_cap(m)}.",
    ),
)

_REL_MAP = {
    "eşim": "spouse",
    "karım": "wife",
    "kocam": "husband",
    "sevgilim": "partner",
    "annem": "mother",
    "babam": "father",
    "oğlum": "son",
    "kızım": "daughter",
    "kardeşim": "sibling",
    "ablam": "older sister",
    "abim": "older brother",
    "patronum": "boss",
    "müdürüm": "manager",
    "yöneticim": "manager",
    "arkadaşım": "friend",
    "iş arkadaşım": "colleague",
    "ortağım": "business partner",
    "hocam": "teacher",
    "danışmanım": "advisor",
    "kedim": "cat",
    "köpeğim": "dog",
}


def _rel_en(rel: str) -> str:
    return _REL_MAP.get(fold(rel), "relation")


_CLASSIFY: tuple[tuple[MemoryType, re.Pattern[str]], ...] = (
    ("relationship", re.compile(rf"\bmy (?:{_REL_EN})\b|\b(?:{_REL_TR})\b", re.I)),
    (
        "preference",
        re.compile(
            r"\b(?:prefer|like|love|hate|dislike|don'?t like|always|never|tercih|sever|sevmem|"
            r"sevmiyorum|istemiyorum|isterim)\b",
            re.I,
        ),
    ),
    ("instruction", re.compile(r"\b(?:respond|reply|answer|cevap|yanıt|yaz(?:ar)?mısın)\b", re.I)),
    (
        "identity",
        re.compile(
            r"\b(?:I am|I'm|my name|I work|I live|benim adım|yaşıyorum|"
            r"çalışıyorum)\b",
            re.I,
        ),
    ),
    ("project", re.compile(r"\b(?:project|building|working on|proje|startup|app|repo)\b", re.I)),
)


def classify(text: str) -> MemoryType:
    for type_, rx in _CLASSIFY:
        if rx.search(text):
            return type_
    return "fact"


def _valid(pat: Pattern, type_: MemoryType, captured: str) -> bool:
    captured = captured.strip()
    if len(captured) < 2:
        return False
    if pat.type is None:  # free-form "remember ..." statement: keep as written
        return True
    first = fold(captured.split()[0]) if captured.split() else ""
    if type_ == "identity" and first in _NOT_ROLES:
        return False
    return not (type_ in ("identity", "relationship") and first in STOPWORDS)


def explicit_statements(conversations: list[Conversation]) -> list[Memory]:
    out: list[Memory] = []
    for conv in conversations:
        ref = source_ref(conv)
        for msg in conv.user_messages:
            # Long pastes (code, documents) are not statements about the user.
            if len(msg.text) > 4000:
                continue
            for sentence in sentences(msg.text):
                if len(sentence) > 400:
                    continue
                for pat in PATTERNS:
                    m = pat.rx.search(sentence)
                    if not m:
                        continue
                    captured = m.groupdict().get("x") or sentence
                    type_ = pat.type or classify(captured)
                    if not _valid(pat, type_, captured):
                        continue
                    content = pat.template(sentence, m).strip()
                    if pat.type is None:
                        content = content[:1].upper() + content[1:]
                    out.append(
                        make_memory(
                            type=type_,
                            content=truncate(content, 300),
                            sources=[ref],
                            method="explicit",
                            confidence=pat.confidence,
                            tags=["explicit", type_],
                        )
                    )
                    if pat.type is None:
                        break  # a free-form statement already covers the whole sentence
    return out


# --- statistical: recurring entities and topics ---------------------------------------

_ENTITY = re.compile(
    r"(?<![\w'’])(?:[A-ZÇĞİÖŞÜ][a-zçğıöşü]+(?:[A-Z][\w]+)+|[A-Za-z]+[-_][A-Za-z0-9][\w-]{2,}|"
    r"[A-ZÇĞİÖŞÜ][a-zçğıöşü0-9]{2,}(?:\s[A-ZÇĞİÖŞÜ][a-zçğıöşü0-9]{2,})?)(?![\w'’])"
)


def _entities_in(text: str) -> set[str]:
    found: set[str] = set()
    for sentence in sentences(text):
        for m in _ENTITY.finditer(sentence):
            if m.start() == 0:  # sentence-initial capitals are not evidence of a name
                continue
            word = m.group(0)
            if fold(word) in STOPWORDS or fold(word.split()[0]) in STOPWORDS:
                continue
            found.add(word)
    return found


def _span(dates: list[SourceRef]) -> str:
    ds = sorted(s.date for s in dates if s.date)
    if not ds:
        return ""
    a, b = ds[0].strftime("%Y-%m"), ds[-1].strftime("%Y-%m")
    return f", {a}" if a == b else f", {a} to {b}"


def recurring_entities(
    conversations: list[Conversation], limit: int = 20, min_conversations: int = 3
) -> list[Memory]:
    seen_in: dict[str, list[SourceRef]] = defaultdict(list)
    display: dict[str, Counter[str]] = defaultdict(Counter)
    for conv in conversations:
        text = "\n".join(m.text for m in conv.user_messages if len(m.text) < 4000)
        for ent in _entities_in(text):
            key = fold(ent)
            display[key][ent] += 1
            seen_in[key].append(source_ref(conv))
    ranked = sorted(
        ((k, v) for k, v in seen_in.items() if len(v) >= min_conversations),
        key=lambda kv: -len(kv[1]),
    )[:limit]
    out = []
    for key, refs in ranked:
        name = display[key].most_common(1)[0][0]
        conf = min(0.7, 0.3 + 0.05 * len(refs))
        out.append(
            make_memory(
                type="context",
                content=f"Frequently mentions {name} ({len(refs)} conversations{_span(refs)}).",
                sources=refs[-10:],
                mentions=len(refs),
                method="heuristic",
                confidence=conf,
                tags=["entity"],
            )
        )
        out[-1].ext["terms"] = [fold(w) for w in name.split()]
    return out


@dataclass
class Topic:
    terms: list[str]
    conversations: list[Conversation]


def topics(conversations: list[Conversation], limit: int = 12) -> list[Topic]:
    """TF-IDF keywords per conversation, grouped greedily by shared membership."""
    docs: list[Counter[str]] = []
    for conv in conversations:
        text = (
            (conv.title or "")
            + "\n"
            + "\n".join(m.text for m in conv.user_messages if len(m.text) < 4000)
        )
        docs.append(Counter(content_words(text)))
    n = len(docs)
    if n == 0:
        return []
    df: Counter[str] = Counter()
    for d in docs:
        df.update(d.keys())
    members: dict[str, set[int]] = defaultdict(set)
    for i, d in enumerate(docs):
        scored = sorted(
            ((tf * math.log(n / df[t]), t) for t, tf in d.items() if df[t] >= 2 and df[t] < n),
            reverse=True,
        )[:3]
        for _, t in scored:
            members[t].add(i)
    min_size = max(3, n // 100)
    candidates = sorted(
        ((t, s) for t, s in members.items() if len(s) >= min_size), key=lambda ts: -len(ts[1])
    )
    groups: list[tuple[list[str], set[int]]] = []
    for term, ids in candidates:
        for terms, gids in groups:
            if len(ids & gids) / len(ids | gids) >= 0.5:
                if len(terms) < 3:
                    terms.append(term)
                gids |= ids
                break
        else:
            groups.append(([term], set(ids)))
    groups.sort(key=lambda g: -len(g[1]))
    return [Topic(terms, [conversations[i] for i in sorted(ids)]) for terms, ids in groups[:limit]]


def topic_memories(
    conversations: list[Conversation], limit: int = 12, skip_terms: set[str] | None = None
) -> list[Memory]:
    """Topic memories; ``skip_terms`` (e.g. names already reported as entities) are left out."""
    out = []
    skip = skip_terms or set()
    for topic in topics(conversations, limit):
        terms = [t for t in topic.terms if t not in skip]
        if not terms:
            continue
        refs = [source_ref(c) for c in topic.conversations]
        label = ", ".join(terms)
        out.append(
            make_memory(
                type="context",
                content=f"Recurring topic: {label} ({len(refs)} conversations{_span(refs)}).",
                sources=refs[-10:],
                mentions=len(refs),
                method="heuristic",
                confidence=min(0.7, 0.3 + 0.03 * len(refs)),
                tags=["topic"],
            )
        )
    return out


# --- native memories ----------------------------------------------------------------

_CLAUDE_HEADINGS: dict[str, MemoryType] = {
    "work context": "identity",
    "personal context": "identity",
    "top of mind": "project",
    "brief history": "fact",
    "recent months": "fact",
    "earlier context": "fact",
    "long-term background": "fact",
    "preferences": "preference",
}
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_HEADING = re.compile(r"^\s*(?:#+\s*|\*\*)(?P<h>[^*#]+?)(?:\*\*)?\s*:?\s*$")


def native_to_memories(natives: list[NativeMemory]) -> list[Memory]:
    """Memories the assistant already kept. Long blocks are split into items."""
    out: list[Memory] = []
    default_type: dict[str, MemoryType] = {
        "instruction": "instruction",
        "context": "fact",
        "project": "project",
    }
    for nm in natives:
        ref = SourceRef(
            platform=nm.source, conversation_ref=nm.ref, title=nm.label, date=nm.created_at
        )
        type_: MemoryType = default_type[nm.kind]
        if nm.kind == "context" and "\n" in nm.text:
            for line in nm.text.splitlines():
                h = _HEADING.match(line)
                if h:
                    type_ = _CLAUDE_HEADINGS.get(fold(h.group("h").strip()), "fact")
                    continue
                item = _BULLET.sub("", line).strip()
                if len(item) >= 10:
                    for para in _split_long(item):
                        out.append(
                            make_memory(
                                type=type_,
                                content=para,
                                sources=[ref],
                                method="native",
                                confidence=0.95,
                                tags=["native", nm.source],
                            )
                        )
        else:
            out.append(
                make_memory(
                    type=type_,
                    content=nm.text,
                    sources=[ref],
                    method="native",
                    confidence=0.95,
                    tags=["native", nm.source],
                )
            )
    return out


def _split_long(text: str, limit: int = 400) -> list[str]:
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for s in sentences(text):
        if cur and len(cur) + len(s) + 1 > limit:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out
