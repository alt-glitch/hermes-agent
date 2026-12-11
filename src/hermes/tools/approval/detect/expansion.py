"""Word expansions that need no parser: ANSI-C `$'..'` decoding and brace expansion."""

from __future__ import annotations

import re
from itertools import pairwise

from hermes.tools.approval.detect.patterns import lazy

OPEN, COMMA, CLOSE = "\ue001", "\ue002", "\ue003"  # private-use marks for unquoted `{` `,` `}`
_MAX_BRACE = 64
_MAX_BRACE_WORD = 1024
_ANSI_RE = lazy(r"\\(?:x([0-9A-Fa-f]{1,2})|([0-7]{1,3})|u([0-9A-Fa-f]{1,4})|U([0-9A-Fa-f]{1,8})|c(.)|(.))",
                      re.DOTALL)
_ANSI_NAMED = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t",
               "v": "\v", "\\": "\\", "'": "'", '"': '"', "?": "?"}
_SEQ_RE = lazy(r"(-?\d+)\.\.(-?\d+)(?:\.\.(-?\d+))?|([A-Za-z])\.\.([A-Za-z])")


def ansi_c(body: str) -> str:
    def one(m: re.Match[str]) -> str:
        hx, octal, u4, u8, ctl, named = m.groups()
        if hx or u4 or u8:
            code = int(hx or u4 or u8, 16)
            return chr(code) if code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF else m.group(0)
        if octal:
            return chr(int(octal, 8) & 0xFF)
        if ctl:
            return chr(ord(ctl) & 0x1F)
        return _ANSI_NAMED.get(named, m.group(0))

    return _ANSI_RE.sub(one, body).split("\0", 1)[0]


def expand_braces(text: str) -> list[str] | None:
    """Bash brace expansion over the marked text (unquoted `{` `,` `}` only); None past the caps."""
    calls = [0]
    results = _brace(text, calls) if len(text) <= _MAX_BRACE_WORD else []
    if not results or len(results) > _MAX_BRACE or calls[0] > 2 * _MAX_BRACE:
        return None
    return results


def _group(text: str) -> tuple[int, int, list[str]] | None:
    """The leftmost brace group that expands: (open, close, alternatives)."""
    stack: list[tuple[int, list[int]]] = []
    best: tuple[int, int, list[str]] | None = None
    for j, ch in enumerate(text):
        if ch == OPEN:
            stack.append((j, []))
        elif ch == COMMA and stack:
            stack[-1][1].append(j)
        elif ch == CLOSE and stack:
            start, commas = stack.pop()
            if best is not None and best[0] < start:
                continue
            if commas:
                bounds = [start, *commas, j]
                best = (start, j, [text[a + 1:b] for a, b in pairwise(bounds)])
            elif (seq := _sequence(text[start + 1:j])) is not None:
                best = (start, j, seq)
    return best


def _brace(text: str, calls: list[int]) -> list[str]:
    calls[0] += 1
    found = _group(text) if calls[0] <= 2 * _MAX_BRACE else None
    if found is None:
        return [text]
    start, end, alts = found
    out: list[str] = []
    for alt in alts:
        out.extend(_brace(text[:start] + alt + text[end + 1:], calls))
        if len(out) > _MAX_BRACE:
            break
    return out


def _sequence(body: str) -> list[str] | None:
    m = _SEQ_RE.fullmatch(body)
    if m is None:
        return None
    if m.group(4):
        a, b = ord(m.group(4)), ord(m.group(5))
        step = 1 if b >= a else -1
        return [chr(c) for c in range(a, b + step, step)][:_MAX_BRACE + 1]
    a, b = int(m.group(1)), int(m.group(2))
    step = abs(int(m.group(3) or 1)) or 1
    step = step if b >= a else -step
    if abs(b - a) // abs(step) > _MAX_BRACE:
        return [str(a)] * (_MAX_BRACE + 1)
    return [str(v) for v in range(a, b + (1 if step > 0 else -1), step)]
