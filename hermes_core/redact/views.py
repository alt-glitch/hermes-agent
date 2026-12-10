"""Decoded views of a text, with the map back to raw offsets.

A credential reaches the redactor percent-encoded (``%22ghp_…%22``), JSON-escaped (``\\"sk-…\\"``),
wrapped in ANSI colour codes, or split by control and zero-width characters. Shape rules match on a
view in which those spellings are decoded, and each match is masked over the raw span it came from.

- ``decoded``: escapes decoded to their character; noise (CSI sequences, controls other than
  ``\\t\\n\\r``, zero-width and bidi marks) becomes a separator.
- ``joined``: the same, with noise and line breaks removed, so a token split by them is one run.
"""

from __future__ import annotations

import bisect
from typing import NamedTuple

from hermes_core.redact.vocab import rx

_CSI = (r"(?:\x1b\[|\x9b)[\x30-\x3f]*+[\x20-\x2f]*+[\x40-\x7e]"
        r"|\x1b(?:[\x20-\x2f]++[\x30-\x7e]|[NO][^\x00-\x1f\x7f]|[78=>M])"
        r"|(?<!\\)\\++(?:x1[bB]|u001[bB]|033|e)\[[\x30-\x3f]*+[\x20-\x2f]*+[\x40-\x7e]")
_CONTROL = r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u2028-\u202f\u2060\ufeff]"
_ESCAPE = (r"%[0-9A-Fa-f]{2}|(?<!\\)\\++(?:[nrtbfv\"'/]|u[0-9A-Fa-f]{4}|x[0-9A-Fa-f]{2}|U[0-9A-Fa-f]{8})")
_SPECIAL = rf"{_CSI}|{_CONTROL}+|{_ESCAPE}"
_BREAKS = "\n\r\t"
_ESCAPE_CHAR = {"n": "\n", "r": "\n", "t": "\t", "b": "\n", "f": "\n", "v": "\n", '"': '"', "'": "'", "/": "/"}


def has_special(text: str) -> bool:
    return rx(_SPECIAL).search(text) is not None


def _decode(unit: str) -> str:
    """The character an escape spelling stands for; a control or noise character becomes ``\\n``."""
    if unit[0] == "%":
        ch = chr(int(unit[1:], 16))
    else:
        body = unit.lstrip("\\")
        if body[0] in _ESCAPE_CHAR:
            return _ESCAPE_CHAR[body[0]]
        value = int(body[1:], 16)
        ch = chr(value) if value <= 0x10FFFF else "\n"
    return "\n" if rx(_CONTROL).fullmatch(ch) or ch in "\x1b\x9b" else ch


class View(NamedTuple):
    """``text`` with ``starts[i]`` the view offset of segment ``i``, which covers raw
    ``[raw[i], raw[i] + width[i])``; a literal segment maps char for char (``width[i] < 0``)."""
    text: str
    starts: list[int]
    raw: list[int]
    width: list[int]

    def raw_start(self, v: int) -> int:
        i = bisect.bisect_right(self.starts, v) - 1
        return self.raw[i] + (v - self.starts[i] if self.width[i] < 0 else 0)

    def raw_end(self, v: int) -> int:
        """Raw end offset of the view char at ``v - 1``."""
        i = bisect.bisect_right(self.starts, v - 1) - 1
        return self.raw[i] + (v - self.starts[i] if self.width[i] < 0 else self.width[i])

    def span(self, start: int, end: int) -> tuple[int, int]:
        return self.raw_start(start), self.raw_end(end)


def build(text: str, *, joined: bool) -> View:
    out: list[str] = []
    starts: list[int] = []
    raw: list[int] = []
    width: list[int] = []
    pos = vlen = 0

    def literal(a: int, b: int) -> None:
        nonlocal vlen
        if b > a:
            starts.append(vlen), raw.append(a), width.append(-1), out.append(text[a:b])
            vlen += b - a

    for m in rx(rf"{_SPECIAL}|[\n\r\t]+" if joined else _SPECIAL).finditer(text):
        literal(pos, m.start())
        unit = m.group(0)
        ch = _decode(unit) if unit[0] in "%\\" and "[" not in unit else "\n"  # else CSI, controls, breaks
        if joined and ch in _BREAKS:
            ch = ""
        if ch:
            starts.append(vlen), raw.append(m.start()), width.append(m.end() - m.start()), out.append(ch)
            vlen += 1
        pos = m.end()
    literal(pos, len(text))
    if not starts:
        starts, raw, width = [0], [len(text)], [-1]
    return View("".join(out), starts, raw, width)


def has_break(text: str, start: int, end: int) -> bool:
    """A raw or escaped line break or tab inside ``text[start:end]``."""
    return rx(r"[\n\r\t]|\\++[nrt]|%0[9AaDd]").search(text, start, end) is not None


def strip_shadow(text: str) -> tuple[str, bytearray, list[int]]:
    """``(shadow, noise, orig_idx)``: ``text`` minus CSI sequences and control characters;
    ``noise[i]`` is 1 for each stripped char and ``orig_idx`` maps shadow offsets to raw offsets."""
    noise = bytearray(len(text))
    shadow: list[str] = []
    orig_idx: list[int] = []
    pos = 0
    for m in rx(rf"{_CSI}|[\x00-\x1f\x7f\u200b-\u200f\u2028-\u202f\u2060\ufeff]").finditer(text):
        shadow.append(text[pos:m.start()])
        orig_idx.extend(range(pos, m.start()))
        noise[m.start():m.end()] = b"\x01" * (m.end() - m.start())
        pos = m.end()
    shadow.append(text[pos:])
    orig_idx.extend(range(pos, len(text)))
    return "".join(shadow), noise, orig_idx
