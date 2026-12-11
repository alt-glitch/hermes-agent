"""`*` and `_` runs as `<em>` and `<strong>`, paired the way Python-Markdown 3.11 pairs them.

A run of `*` opens when the next character is not a space (and the text goes on), and closes when
the previous one is not a space; `_` also needs a non-word character on its outer side, so
`snake_case_name` stays text. A run that can do both is ambiguous: it closes only an opener of its
own size (or when it is three or longer), else it opens. An opener of three gives `<em>` first,
so `***x***` is `<strong><em>x</em></strong>`; a shorter closer takes its size from the inside of
a longer opener. Pairs never cross: openers inside a finished pair are dropped.

Pairing runs in passes, as Python-Markdown's: a pass starts at a delimiter that can open and ends
when no opener is waiting. A pass that pairs nothing moves on past its last opener, re-reading a
run from its middle, where the character before is the delimiter itself.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass

_AMBIGUOUS, _END, _START = "ambiguous", "end", "start"


@dataclass(slots=True)
class _Open:
    start: int
    end: int             # the inner edge: its innermost `size` characters are [end - size, end)
    ambiguous: bool
    size: int


@dataclass(frozen=True, slots=True)
class _Pair:
    a: int               # opening delimiter characters [a, b)
    b: int
    c: int               # closing delimiter characters [c, d)
    d: int

    @property
    def strong(self) -> bool:
        return self.b - self.a == 2


def emphasis(text: str, at: int) -> tuple[ET.Element | None, int, int] | None:
    """The first emphasis at or after *at* as (element, start, end); (None, start, end) for a
    stretch that pairs nothing; None when there is no delimiter left."""
    pos = next((i for i in range(at, len(text)) if text[i] in "*_"), -1)
    if pos < 0:
        return None
    pairs, resume = _pass(text, pos)
    if not pairs:
        return None, pos, resume
    pairs.sort(key=lambda p: p.a)
    top = pairs[0]
    return _build(text, top, [p for p in pairs[1:] if top.b <= p.a and p.d <= top.c]), top.a, top.d


def _boundary(text: str, i: int) -> tuple[str, int] | None:
    """What the delimiter run starting at *i* can do, and where it ends."""
    char = text[i]
    j = i
    while j < len(text) and text[j] == char:
        j += 1
    before = text[i - 1] if i > 0 else None
    after = text[j] if j < len(text) else None
    after_ok = after is not None and not after.isspace() and after != char
    before_ok = before is not None and not before.isspace() and before != char
    if char == "_":
        outside_before = before is None or not _word(before)
        outside_after = after is None or not _word(after)
        if before_ok and outside_before and outside_after and after_ok:
            return _AMBIGUOUS, j
        if before_ok and outside_after:
            return _END, j
        return (_START, j) if outside_before and after_ok else None
    if before_ok and after_ok:
        return _AMBIGUOUS, j
    if before_ok:
        return _END, j
    return (_START, j) if after_ok else None


def _word(char: str) -> bool:
    return char.isalnum() or char == "_"


def _pass(text: str, pos: int) -> tuple[list[_Pair], int]:
    first = _boundary(text, pos)
    if first is None or first[0] == _END:
        end = pos
        while end < len(text) and text[end] == text[pos]:
            end += 1
        return [], end if first is None else first[1]
    stacks: dict[str, list[_Open]] = {"*": [], "_": []}
    pairs: list[_Pair] = []
    stacks[text[pos]].append(_Open(pos, first[1], first[0] == _AMBIGUOUS, first[1] - pos))
    at = first[1]
    while any(stacks.values()):
        found = _next(text, at, stacks)
        if found is None:
            break
        i, kind, j = found
        at = j
        if not _meet(text[i], i, kind, j - i, stacks, pairs):
            break
    if pairs:
        return pairs, pos
    waiting = sorted((o for stack in stacks.values() for o in stack), key=lambda o: o.start)
    return [], waiting[-1].end if waiting else pos + 1


def _next(text: str, at: int, stacks: dict[str, list[_Open]]) -> tuple[int, str, int] | None:
    for i in range(at, len(text)):
        if text[i] in stacks:
            found = _boundary(text, i)
            if found is not None and not (found[0] == _END and not stacks[text[i]]):
                return i, found[0], found[1]
    return None


def _meet(char: str, start: int, kind: str, current: int, stacks: dict[str, list[_Open]],
          pairs: list[_Pair]) -> bool:
    """One delimiter run met during a pass. False ends the pass."""
    stack = stacks[char]
    end = start + current
    is_start, is_end = kind != _END, kind != _START
    ambiguous = is_start and is_end
    last = stack[-1].size if stack else 0
    if stack and is_end and ((not ambiguous and current > last) or current == last or current >= 3):
        is_start, original = False, current
        while stack and current and last <= current:
            opener = stack.pop()
            size = min(opener.size, 1 if opener.size == 3 else 2)
            _pair(_Pair(opener.end - size, opener.end, start, start + size), stacks)
            pairs.append(_Pair(opener.end - size, opener.end, start, start + size))
            start += size
            current -= size
            if size < opener.size:
                stack.append(_Open(opener.start, opener.end - size, opener.ambiguous, opener.size - size))
            if not stack:
                is_end = False
                break
            last = stack[-1].size
        if original >= 3 and current and ambiguous:
            stack.append(_Open(end - current, end, False, current))
            is_end = False
        elif is_end:
            is_end = bool(current and stack and last > current)
    if stack and is_end and (last >= 3 or not ambiguous) and last > current:
        opener = stack.pop()
        while stack and opener.size != 3 and opener.ambiguous:
            opener = stack.pop()
            last = opener.size
        if opener.ambiguous and opener.size != 3:
            if any(other for name, other in stacks.items() if name != char):
                stack.clear()
                return True
            return False
        is_start = False
        inner = opener.end
        while current:
            size = min(current, 1 if current == 3 else 2)
            pair = _Pair(opener.start + last - size, inner, start, start + size)
            _pair(pair, stacks)
            pairs.append(pair)
            start += size
            current -= size
            last -= size
            inner -= size
        if last:
            stack.append(_Open(opener.start, inner, False, last))
    if is_start and current:
        stack.append(_Open(start, end, ambiguous, current))
    return True


def _pair(pair: _Pair, stacks: dict[str, list[_Open]]) -> None:
    """Openers inside a finished pair can no longer open anything."""
    for stack in stacks.values():
        while stack and pair.a <= stack[-1].start < pair.d:
            stack.pop()


def _build(text: str, pair: _Pair, inside: list[_Pair]) -> ET.Element:
    el = ET.Element("strong" if pair.strong else "em")
    el.text = ""
    at, last = pair.b, None
    rest = sorted(inside, key=lambda p: p.a)
    while rest:
        child, rest = rest[0], rest[1:]
        nested = [p for p in rest if child.b <= p.a and p.d <= child.c]
        rest = [p for p in rest if p not in nested]
        gap = text[at:child.a]
        if last is None:
            el.text += gap
        else:
            last.tail = (last.tail or "") + gap
        last = _build(text, child, nested)
        el.append(last)
        at = child.d
    gap = text[at:pair.c]
    if last is None:
        el.text += gap
    else:
        last.tail = (last.tail or "") + gap
    return el
