"""Does a URL carry a credential? URL tools refuse such a URL before anything is fetched, since the
request itself would hand the secret to whoever serves (or logs) that URL.

One rule for every URL tool: a vendor token shape (the redaction vocabulary) anywhere in the URL, raw
or percent-decoded. The one excuse is a generic `sk-` match lying in the path that reads as a word
slug (`/news/sk-hynix-earnings-2026`), unless another token overlaps it or it carries one of the
profile's own secret values.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from functools import cache
from urllib.parse import unquote

from hermes.core.redact import VENDOR_PATTERNS, Redactor, RedactPolicy, is_secret_field_name, key_has_secret_keyword

_HEAD = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://([^/?#]*)[^?#]*")
_WORD_CHUNK = re.compile(r"[a-z]{2,20}|[0-9]{2,4}")
_EXTENSION = re.compile(r"[a-z0-9]{1,5}")
_SEPARATORS = re.compile(r"[-_.]")
_HELD_MIN, _HELD_WINDOW = 8, 12


@cache
def _matchers() -> tuple[re.Pattern[str], re.Pattern[str]]:
    edge = r"(?<![A-Za-z0-9_-])"
    every = re.compile("|".join(f"{edge}(?:{p})" for p in VENDOR_PATTERNS))
    strict = re.compile("(?=(" + "|".join(f"{edge}(?:{p})" for p in VENDOR_PATTERNS[1:]) + "))")
    return every, strict


def _reads_as_words(token: str) -> bool:
    chunks = [c for c in _SEPARATORS.split(token[3:]) if c]
    return (len(chunks) >= 2 and any(len(c) >= 3 and c.isalpha() for c in chunks)
            and all(_WORD_CHUNK.fullmatch(c) for c in chunks))


def _slug(token: str, after: str) -> bool:
    base, dot, ext = token.rpartition(".")
    if not dot:
        return _reads_as_words(token)
    return ("." not in base and after in ("", "/", "?", "#") and _EXTENSION.fullmatch(ext) is not None
            and _reads_as_words(base))


def _fold(text: str) -> str:
    return _SEPARATORS.sub("", text).casefold()


def _holds(token: str, held: tuple[str, ...]) -> bool:
    text = _fold(token)
    for value in (_fold(v) for v in held):
        if len(value) < _HELD_MIN:
            continue
        if len(value) < _HELD_WINDOW:
            if value in text:
                return True
        elif any(text[i:i + _HELD_WINDOW] in value for i in range(len(text) - _HELD_WINDOW + 1)):
            return True
    return False


def _form_carries(url: str, held: tuple[str, ...]) -> bool:
    every, strict = _matchers()
    matches = list(every.finditer(url))
    if not matches:
        return False
    head = _HEAD.match(url)
    if head is None:
        return True
    lo, hi = head.end(1), head.end()
    spans = [(m.start(1), m.start(1) + len(m.group(1))) for m in strict.finditer(url)]

    def excused(m: re.Match[str]) -> bool:
        token, start, end = m.group(0), m.start(), m.end()
        if not (lo <= start and end <= hi and token.startswith("sk-") and _slug(token, url[end:end + 1])):
            return False
        return not any(s < end and e > start for s, e in spans) and not _holds(token, held)

    return not all(excused(m) for m in matches)


def url_carries_secret(url: str, held: Iterable[str] = ()) -> bool:
    """True when *url* (raw or percent-decoded) embeds an API key or token."""
    values = tuple(held)
    return any(_form_carries(form, values) for form in (url, unquote(url)))


def held_secrets(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The profile's own credential values (variables named like a key, token or password; 8+ chars):
    what an output must never show, even as a fragment a cut left behind (TS11)."""
    return tuple(sorted({v.strip() for k, v in environ.items()
                         if (is_secret_field_name(k) or key_has_secret_keyword(k)) and len(v.strip()) >= _HELD_MIN},
                        key=len, reverse=True))


def exact_redactor(environ: Mapping[str, str]) -> Redactor:
    """Masks only the profile's own secret values (a page's example tokens stay readable)."""
    return Redactor(RedactPolicy(enabled=False), exact_secrets=held_secrets(environ))
