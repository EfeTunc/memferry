from __future__ import annotations

import pytest

from memferry.redact import Redactor

# All values are invented or published test numbers.
REDACTED = [
    ("write to jane.roe@example.org today", "EMAIL"),
    ("call +90 532 000 00 00", "PHONE"),
    ("call (212) 555-0123", "PHONE"),
    ("arayın 0532 000 00 00", "PHONE"),
    ("card 4111 1111 1111 1111", "CARD"),
    ("card 5555-5555-5555-4444", "CARD"),
    ("IBAN TR33 0006 1005 1978 6457 8413 26", "IBAN"),
    ("iban GB82WEST12345698765432", "IBAN"),
    ("key sk-ant-api03-ABCDEFGHIJKLMNOPQRSTUVWXYZ012345", "API_KEY"),
    ("key sk-proj-ABCDEFGHIJKLMNOPQRSTUVWXYZ", "API_KEY"),
    ("aws AKIAIOSFODNN7EXAMPLE", "API_KEY"),
    ("gh ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef1234", "API_KEY"),
    ("hook https://hooks.slack.com/services/T00000000/B00000000/" + "X" * 24, "API_KEY"),
    ("oauth ya29.a0FAKEFAKEFAKEFAKEFAKEFAKE_fake-token", "API_KEY"),
    ("bot MTAwMDAwMDAwMDAwMDAwMDAw.GAbCdE.abcdefghijklmnopqrstuvwxyz0", "API_KEY"),
    ("DefaultEndpointsProtocol=https;AccountKey=" + "A" * 44 + "==;", "API_KEY"),
    ("twilio SK" + "0123456789abcdef" * 2, "API_KEY"),
    ("token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMe", "JWT"),
    ("password=hunter2xyz", "SECRET"),
    ("şifre: gizli12345", "SECRET"),
    ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456", "BEARER"),
    ("TC kimlik 10000000146", "NATIONAL_ID"),
    ("ssn 123-45-6789", "SSN"),
    ("server at 192.168.1.20", "IP"),
    ("I live at 221B Baker Street, London", "ADDRESS"),
    ("Adres: Atatürk Mahallesi Cumhuriyet Caddesi No: 12 D: 3", "ADDRESS"),
    ("-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----", "PRIVATE_KEY"),
]

KEPT = [
    "card 1234 5678 9012 3456",  # fails Luhn
    "TC 12345678901",  # fails checksum
    "IBAN TR00 0000 0000 0000 0000 0000 00",  # fails mod-97
    "In 2024 I moved; Python 3.11.4; meeting 2024-05-01",
    "Kubernetes 1.29 cluster with 3 nodes on port 8080, PR 12345",
    "Benim adım Deniz, İzmir'de yaşıyorum.",
    "release 1.2.3.4.5 of the tool",
    "see https://hooks.slack.com/services for webhook docs",  # no path ids
    "the ya29 release notes",  # no dot-suffixed token
    "AccountKey is the name of the field",  # no value
    "SK0123 is a part number, SKU SK-9981",  # too short for a Twilio key
    "talked to Mia.Jones.Smith about it",  # dots alone are not a Discord token
]


@pytest.mark.parametrize(("text", "label"), REDACTED)
def test_redacts(text: str, label: str) -> None:
    r = Redactor()
    out = r(text)
    assert f"[{label}]" in out, out
    assert r.counts[label] >= 1


@pytest.mark.parametrize("text", KEPT)
def test_keeps_lookalikes(text: str) -> None:
    r = Redactor()
    assert r(text) == text
    assert r.total == 0


def test_disabled_is_identity() -> None:
    r = Redactor(enabled=False)
    text = "jane.roe@example.org 4111 1111 1111 1111"
    assert r(text) == text
    assert r.total == 0


def test_counts_accumulate_and_never_store_values() -> None:
    r = Redactor()
    r("a@example.org b@example.org")
    r("c@example.org")
    assert r.counts["EMAIL"] == 3
    assert "example" not in repr(r.counts)


def test_empty_text() -> None:
    assert Redactor()("") == ""
