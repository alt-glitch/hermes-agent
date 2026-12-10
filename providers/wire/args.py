"""Tool-call argument text: is it a finished JSON value, and its canonical wire form.

A streamed call's arguments are whatever bytes arrived. Only a finished value may run. Closing a
cut prefix yields valid JSON that silently lacks every key and digit not yet streamed
(``"timeout": 3`` of ``300``), and a string-blind rewrite changes file content (``"x = [1, 2, ]"``
losing its comma). So ``assemble`` returns ``Complete`` or ``Truncated``, and the only repairs it
makes leave every key, string and number exactly as streamed: commas before a closer outside
strings, raw control characters inside strings escaped, a missing closer added where the text
already ends on a finished value (some local servers drop the last brace), a closer the model
skipped inserted before the one it wrote instead, stray closers past the end. A text that ends
inside a string, a number, a key or after a comma is cut, and a cut call is retried, never run.

``canonical`` re-serializes valid argument JSON compactly for replay, keeping each number's token
as written: ``1e400`` stays ``1e400`` instead of becoming the invalid ``Infinity``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

_CLOSER = {"{": "}", "[": "]"}
_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t", "\b": "\\b", "\f": "\\f"}


@dataclass(frozen=True, slots=True)
class Complete:
    text: str
    repaired: bool


@dataclass(frozen=True, slots=True)
class Truncated:
    prefix: str


def assemble(text: str, *, provider_finished: bool) -> Complete | Truncated:
    """``Complete`` when ``text`` is valid JSON, or (only when the provider reported the call
    finished) when a value-preserving repair makes it valid; else ``Truncated``."""
    if _loads_ok(text):
        return Complete(text, repaired=False)
    fixed = repair(text) if provider_finished else None
    return Complete(fixed, repaired=True) if fixed is not None else Truncated(text)


def repair(text: str) -> str | None:
    """Valid JSON with every key, string and number of ``text`` unchanged, or None."""
    out: list[str] = []
    stack: list[str] = []
    last = ""  # last structural event: "{", "[", ",", ":", "key", "value", "scalar"
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            end = _string_end(text, i)
            if end is None:
                return None
            out.append(_escape_controls(text[i:end]))
            last = "key" if stack and stack[-1] == "{" and last in ("{", ",") else "value"
            i = end
            continue
        if ch in " \t\r\n":
            out.append(ch)
        elif ch in _CLOSER:
            if not stack and out and last in ("value", "scalar"):
                return None
            stack.append(ch)
            out.append(ch)
            last = ch
        elif ch in "}]":
            if not stack:
                if last not in ("value", "scalar") or text[i:].strip(" \t\r\n}]"):
                    return None
                break  # stray closers past the finished value
            if ch not in (_CLOSER[o] for o in stack):
                return None
            if last == ",":
                _drop_last(out, ",")
            while _CLOSER[stack[-1]] != ch:
                out.append(_CLOSER[stack.pop()])
            stack.pop()
            out.append(ch)
            last = "value"
        elif ch in ",:":
            out.append(ch)
            last = ch
        else:
            j = i
            while j < n and text[j] not in ' \t\r\n,:[]{}"':
                j += 1
            out.append(text[i:j])
            last = "scalar" if j == n else "value"
            i = j
            continue
        i += 1
    if stack and last != "value":
        return None
    fixed = "".join(out) + "".join(_CLOSER[o] for o in reversed(stack))
    return fixed if _loads_ok(fixed) else None


def canonical(text: str, *, sort_keys: bool = True, strict: bool = True) -> str:
    """Compact JSON for ``text`` with number tokens kept verbatim; raises ``ValueError`` on
    invalid JSON. ``strict=False`` accepts raw control characters inside strings."""
    value = json.loads(text, strict=strict, parse_int=_Number, parse_float=_Number, parse_constant=_Number)
    return _dump(value, sort_keys)


class _Number(str):
    """A number token as written."""


def _dump(value: Any, sort_keys: bool) -> str:
    if isinstance(value, _Number):
        return str(value)
    if isinstance(value, dict):
        keys = sorted(value) if sort_keys else value
        return "{" + ",".join(f"{json.dumps(k)}:{_dump(value[k], sort_keys)}" for k in keys) + "}"
    if isinstance(value, list):
        return "[" + ",".join(_dump(v, sort_keys) for v in value) + "]"
    return json.dumps(value)


def _loads_ok(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, TypeError):
        return False
    return True


def _string_end(text: str, start: int) -> int | None:
    """Index just past the string literal opening at ``start``, or None when it never closes."""
    i, n = start + 1, len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
        elif text[i] == '"':
            return i + 1
        else:
            i += 1
    return None


def _escape_controls(literal: str) -> str:
    if all(c >= " " for c in literal):
        return literal
    return "".join(_ESCAPES.get(c, f"\\u{ord(c):04x}") if c < " " else c for c in literal)


def _drop_last(out: list[str], token: str) -> None:
    for k in range(len(out) - 1, -1, -1):
        if out[k] == token:
            del out[k]
            return
