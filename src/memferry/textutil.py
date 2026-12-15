"""Small, dependency-free text helpers that handle Turkish, German and English."""

from __future__ import annotations

import re
import unicodedata

_WORD = re.compile(r"[^\W\d_][\w'’-]*", re.UNICODE)
_APOSTROPHE_SUFFIX = re.compile(r"['’][^\W\d_]+$", re.UNICODE)


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


STOPWORDS_EN = _words(
    """
    a about above after again against all also am an and any are as at be because been
    before being below between both but by can could did do does doing done down during
    each else even every few for from further get got had has have having he her here
    hers him his how i if in into is it its itself just like make me more most much my
    myself need no nor not now of off on once only or other our ours out over own please
    really same say see she should so some such than thank thanks that the their them
    then there these they this those through to too under until up use used using very
    want was way we well were what when where which while who whom why will with without
    would yes yet you your yours yourself ok okay hi hello one two new let lets i'm i've
    i'd it's don't can't doesn't what's that's there's made know think thing things
    something anything getting give go going write help tell show explain create code
    file example question answer answers time day keep work works working best better
    good great sure try trying tried look looks find found change changes add added
    remove fix fixed issue problem error errors list short long first last next wanted
    needs
    """
)

STOPWORDS_TR = _words(
    """
    acaba ama ancak artık aslında az bana bazı belki ben benden beni benim bir biraz
    biri birkaç birşey biz bize bizi bu buna bunda bundan bunu bunun burada çok çünkü da
    daha de defa diye eğer en gibi hem hep hepsi her hiç için ile ise işte kadar ki kim
    kimse mi mı mu mü nasıl ne neden nerede nereye niçin niye o olan olarak oldu olduğu
    olsun on ona ondan onlar onu onun orada öyle sadece sana sen senin siz şey şu şuna
    şunu tüm ve veya ya yani yap yapmak yaz yardım lütfen merhaba teşekkür teşekkürler
    tamam evet hayır var yok değil gerek olur olabilir nedir mısın misin musun müsün
    şimdi sonra önce göre kendi yapabilir yapar yapalım bakar bakabilir istiyorum lazım
    hata sorun
    """
)

STOPWORDS_DE = _words(
    """
    ab aber als am an antworte arbeite auch auf aus bei bin bitte das dass dein deine dem
    den der des die dir du ein eine einem einen es für habe heißt heiße heisse ich im in
    ist jetzt kann kein keine man mein meine merk merke mich mir mit nach nicht noch nur
    oder sich sie sind so über und von vor was wenn werde wie wir wohne zu zum zur
    """
)

# Keep the original name filter separate: German articles such as "den"
# can also be names in an English introduction.
STOPWORDS = STOPWORDS_EN | STOPWORDS_TR
_TOPIC_STOPWORDS = STOPWORDS | STOPWORDS_DE

_TR_CHARS = set("çğıöşüÇĞİÖŞÜ")


def fold(text: str) -> str:
    """Lowercase that does the right thing for Turkish dotted capital İ."""
    return unicodedata.normalize("NFC", text.replace("İ", "i")).lower()


def tokens(text: str) -> list[str]:
    """Folded word tokens with Turkish apostrophe suffixes removed (Kubernetes'i -> kubernetes)."""
    out = []
    for m in _WORD.finditer(text):
        w = _APOSTROPHE_SUFFIX.sub("", m.group(0)).strip("-'’")
        if len(w) > 1:
            out.append(fold(w))
    return out


def content_words(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in _TOPIC_STOPWORDS and len(t) > 2]


def detect_language(text: str) -> str | None:
    """Very rough en/tr/de guess, used only for the optional PAM ``metadata.language``."""
    if not text.strip():
        return None
    toks = tokens(text)
    if not toks:
        return None
    tr_words = sum(1 for t in toks if t in STOPWORDS_TR)
    tr_score = tr_words + 2 * sum(c in _TR_CHARS for c in text)
    en_score = sum(1 for t in toks if t in STOPWORDS_EN)
    # ö and ü are shared with Turkish. Require German word evidence before
    # discounting these characters and leave ambiguous English phrases alone.
    de_score = sum(1 for t in toks if t in STOPWORDS_DE)
    if de_score >= 2 and de_score > max(en_score, tr_words):
        return "de"
    if tr_score > en_score:
        return "tr"
    if en_score > 0:
        return "en"
    return None


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def truncate(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
