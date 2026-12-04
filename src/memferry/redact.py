"""Best-effort removal of personal and secret data.

Runs by default before anything is sent to an LLM and before anything is written out.
It is pattern based, so it will miss things and occasionally over-redact; it reduces risk,
it does not remove it. Validated patterns (Luhn for cards, mod-97 for IBAN, checksum for
Turkish ID numbers) keep false positives down.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

Validator = Callable[[str], bool]


def _luhn(value: str) -> bool:
    digits = [int(c) for c in value if c.isdigit()]
    if not 13 <= len(digits) <= 19 or len(set(digits)) == 1:  # 0000... passes Luhn
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _iban(value: str) -> bool:
    s = re.sub(r"\s+", "", value).upper()
    if not 15 <= len(s) <= 34:
        return False
    rearranged = s[4:] + s[:4]
    try:
        number = int("".join(str(int(c, 36)) for c in rearranged))
    except ValueError:
        return False
    return number % 97 == 1


def _tc_kimlik(value: str) -> bool:
    d = [int(c) for c in value]
    if len(d) != 11 or d[0] == 0:
        return False
    if ((sum(d[0:9:2]) * 7) - sum(d[1:8:2])) % 10 != d[9]:
        return False
    return sum(d[:10]) % 10 == d[10]


def _phone(value: str) -> bool:
    digits = sum(c.isdigit() for c in value)
    if not 9 <= digits <= 15:
        return False
    # Avoid dates (2024-05-01), version numbers, plain long integers.
    if re.fullmatch(r"\d{4}[-./]\d{1,2}[-./]\d{1,2}", value.strip()):
        return False
    return value.strip().startswith(("+", "(", "0")) or bool(re.search(r"[\s.-]", value))


@dataclass(frozen=True)
class Rule:
    label: str
    pattern: re.Pattern[str]
    validate: Validator | None = None


_STREET_EN = (
    r"Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|Place|Pl|"
    r"Terrace|Square|Sq|Parkway|Pkwy"
)
_STREET_TR = r"Mahallesi|Mah\.|Caddesi|Cad\.|Cd\.|Sokağı|Sokak|Sok\.|Sk\.|Bulvarı|Blv\."

# Order matters: secrets and structured numbers first, then the looser patterns.
RULES: tuple[Rule, ...] = (
    Rule(
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    ),
    Rule(
        "API_KEY",
        re.compile(
            r"\b(?:sk-ant-[A-Za-z0-9_-]{20,}|sk-(?:proj-)?[A-Za-z0-9_-]{20,}|"
            r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|"
            r"xox[abposr]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}|"
            r"AIza[0-9A-Za-z_-]{35}|hf_[A-Za-z0-9]{30,}|glpat-[A-Za-z0-9_-]{20,}|"
            r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{36})\b"
        ),
    ),
    Rule(
        "API_KEY",
        re.compile(
            r"https://hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{16,}"
            r"|\bya29\.[A-Za-z0-9_-]{20,}"
            r"|\b[MNO][A-Za-z0-9_-]{23,25}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,38}\b"
            r"|\bSK[0-9a-fA-F]{32}\b"
            r"|(?i:AccountKey)=[A-Za-z0-9+/]{40,}={0,2}"
        ),
    ),
    Rule("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    Rule(
        "SECRET",
        re.compile(
            r"(?i)(?<![\w-])(?:api[_-]?key|secret|token|password|passwd|pwd|şifre|parola)"
            r"(?:\"|')?\s*[:=]\s*(?:\"|')?[^\s\"',;]{6,}"
        ),
    ),
    Rule("BEARER", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}=*")),
    Rule("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    Rule(
        "IBAN",
        re.compile(r"\b[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?\b"),
        _iban,
    ),
    Rule("CARD", re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), _luhn),
    Rule("NATIONAL_ID", re.compile(r"\b[1-9]\d{10}\b"), _tc_kimlik),
    Rule("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    Rule(
        "PHONE",
        re.compile(
            r"(?<![\w/])(?:\+\d{1,3}[\s.-]?)?(?:\(\d{1,4}\)[\s.-]?)?\d{2,4}(?:[\s.-]?\d{2,4}){2,4}"
            r"(?![\w/])"
        ),
        _phone,
    ),
    Rule(
        "IP",
        re.compile(
            r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"
        ),
    ),
    Rule(
        "ADDRESS",
        re.compile(
            rf"\b\d{{1,5}}[A-Za-z]?\s+(?:[A-Z][\w.'-]*\s+){{1,4}}(?:{_STREET_EN})\b\.?"
            rf"|(?:[A-ZÇĞİÖŞÜ0-9][\w.çğıöşü-]*\s+){{1,3}}(?:{_STREET_TR})"
            rf"(?:\s*(?:No|Numara)\s*[:.]?\s*\d+[\w/]*)?(?:\s*(?:D|Daire)\s*[:.]?\s*\d+)?"
        ),
    ),
)


@dataclass
class Redactor:
    """Applies the rules; ``counts`` reports what was removed (never the values)."""

    enabled: bool = True
    extra: tuple[Rule, ...] = ()
    counts: Counter[str] = field(default_factory=Counter)

    def __call__(self, text: str) -> str:
        return self.redact(text)

    def redact(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        for rule in (*RULES, *self.extra):
            text = rule.pattern.sub(self._replacer(rule), text)
        return text

    def _replacer(self, rule: Rule) -> Callable[[re.Match[str]], str]:
        def repl(m: re.Match[str]) -> str:
            value = m.group(0)
            if rule.validate and not rule.validate(value):
                return value
            self.counts[rule.label] += 1
            return f"[{rule.label}]"

        return repl

    @property
    def total(self) -> int:
        return sum(self.counts.values())
