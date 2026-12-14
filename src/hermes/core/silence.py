"""An agent's reply that means "nothing to say": the whole reply is a silence marker (`[SILENT]`, `NO_REPLY`,
their translated forms), or a real reply closes with one on its own line (`main`'s `gateway/response_filters.py`,
fixes 483d2f139d, 7c2020a87c, c1a4df060e). A delivery door (a chat, a peer's DM) delivers nothing for the
first and drops the closing marker from the second; the turn itself stays in the transcript as written.

Prose that only mentions a marker is a reply, and an empty reply is not silence (that is the empty-reply
failure). A marker is recognised however it was rendered: any case, inner whitespace, zero-width or other
format characters, whitespace inside the brackets, stray punctuation at the edges.
"""

import re
import unicodedata

MARKERS = frozenset({
    "[SILENT]", "SILENT", "NO_REPLY", "NO REPLY",
    # A lane that does not think in English translates the token instead of dropping it (zh-Hans is the one
    # other locale `main` documents); `[审核]` is a label a cron lane drifted to as its whole reply.
    "[静默]", "静默", "[沉默]", "沉默", "[审核]", "审核",
})
_LENGTH_CAP = 64
"""Longer than any marker could be, even with stray punctuation."""


def _canonical(text: str) -> str:
    """Upper case, runs of whitespace as one space, format characters (category Cf: zero-width, BOM, bidi
    marks) dropped, whitespace hugging the inside of square brackets dropped (`[ SILENT ]`)."""
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = " ".join(text.strip().upper().split())
    return re.sub(r"\s+\]", "]", re.sub(r"\[\s+", "[", text))


def _edge_punctuation(ch: str) -> bool:
    return ch not in "[]" and unicodedata.category(ch).startswith("P")


def _without_edge_punctuation(text: str) -> str:
    """`*NO_REPLY*` and `.NO_REPLY` read as the marker; a bracket stays, so `[SILENT` is not one."""
    start, end = 0, len(text)
    while start < end and _edge_punctuation(text[start]):
        start += 1
    while end > start and _edge_punctuation(text[end - 1]):
        end -= 1
    return text[start:end].strip()


def is_silence(reply: str) -> bool:
    """The whole reply is a silence marker."""
    stripped = reply.strip()
    if not 0 < len(stripped) <= _LENGTH_CAP:
        return False
    forms = {stripped, _without_edge_punctuation(stripped)}
    return any(_canonical(form) in MARKERS for form in forms)


def without_closing_marker(reply: str) -> str:
    """*reply* without a silence marker that closes it on its own last line (`"Done.\\n\\nNO_REPLY"` ->
    `"Done."`); a bare marker, and a marker inside a line, are left as they are."""
    head, _, tail = reply.rstrip().rpartition("\n")
    head = head.rstrip()
    return head if head.strip() and is_silence(tail) else reply


def delivered(reply: str) -> str:
    """What a delivery door hands on: nothing for a silence, else the reply without a closing marker."""
    return "" if is_silence(reply) else without_closing_marker(reply)
