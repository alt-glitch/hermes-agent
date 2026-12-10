"""A boxed table and wrapped lines laid out as the `rich` library lays them out, for output that must
match what users already see byte for byte (no colour: the plain layout only).

A table has a centred title, a heavy-ruled header and light-ruled rows; cells pad one space each side.
When the natural widths overflow the console, the widest columns give way first, then every column
evenly, and cells wrap at word boundaries (a word wider than its cell is cut with `…`).
"""

from __future__ import annotations

import itertools
import os
import re
import unicodedata
from collections.abc import Mapping, Sequence

_WORD = re.compile(r"\s*\S+\s*")


def cell_len(text: str) -> int:
    """Terminal cells *text* takes: wide East Asian characters take two, combining marks none."""
    return sum(0 if unicodedata.combining(c) else 2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def console_width(environ: Mapping[str, str]) -> int:
    """`COLUMNS` when it is a number, else the size of the first standard stream that is a terminal, else 80."""
    columns = environ.get("COLUMNS", "")
    if columns.isdigit():
        return int(columns) or 80
    for fd in (0, 1, 2):
        try:
            return os.get_terminal_size(fd).columns or 80
        except (OSError, ValueError):
            continue
    return 80


def _fit(text: str, width: int, ellipsis: bool) -> str:
    """*text* cut to at most *width* cells (ending in `…` when *ellipsis*)."""
    if cell_len(text) <= width:
        return text
    budget, out = width - 1 if ellipsis else width, []
    for c in text:
        if cell_len("".join(out) + c) > budget:
            break
        out.append(c)
    cut = "".join(out)
    cut += " " * (budget - cell_len(cut))
    return cut + "…" if ellipsis else cut


def _break_offsets(line: str, width: int) -> list[int]:
    """Where to break *line* so each piece fits *width*; a word wider than a line stays whole."""
    offsets, used = [], 0
    for match in _WORD.finditer(line):
        start, word = match.start(), match.group(0)
        need = cell_len(word.rstrip())
        if width - used >= need:
            used += cell_len(word)
        elif need > width or (used and start):
            if start:
                offsets.append(start)
            used = cell_len(word)
    return offsets


def _crop_trailing(piece: str, width: int) -> str:
    """Drop only as much trailing whitespace as runs past *width* characters."""
    excess = len(piece) - width
    trailing = len(piece) - len(piece.rstrip())
    return piece[:len(piece) - min(trailing, excess)] if excess > 0 and trailing else piece


def wrap(text: str, width: int) -> list[str]:
    """*text* split into lines of at most *width* cells, breaking between words. Whitespace a
    break leaves at a line's end stays when it fits."""
    lines = []
    for line in text.split("\n"):
        line = line.expandtabs(8)
        cuts = [0, *_break_offsets(line, width), len(line)]
        for a, b in itertools.pairwise(cuts):
            lines.append(_fit(_crop_trailing(line[a:b], width), width, ellipsis=False))
    return lines


def _measure(cells: Sequence[str]) -> tuple[int, int]:
    """(narrowest, widest) a column of *cells* can be, padding included."""
    widest = max((cell_len(line) for c in cells for line in c.splitlines()), default=0)
    words = [w for c in cells for w in c.split()]
    narrowest = max((cell_len(w) for w in words), default=widest)
    return narrowest + 2, widest + 2


def _reduce(excess: int, ratios: list[int], caps: list[int], values: list[int]) -> list[int]:
    ratios = [r if cap else 0 for r, cap in zip(ratios, caps, strict=True)]
    total, remaining, out = sum(ratios), excess, []
    for ratio, cap, value in zip(ratios, caps, values, strict=True):
        if ratio and total > 0:
            taken = min(cap, round(ratio * remaining / total))
            out.append(value - taken)
            remaining -= taken
            total -= ratio
        else:
            out.append(value)
    return out


def _collapse(widths: list[int], limit: int) -> list[int]:
    """Shrink the widest columns toward the next widest until the row fits *limit*."""
    excess = sum(widths) - limit
    while sum(widths) and excess > 0:
        top = max(widths)
        second = max((w for w in widths if w != top), default=0)
        if top == second:
            break
        ratios = [1 if w == top else 0 for w in widths]
        widths = _reduce(excess, ratios, [min(excess, top - second)] * len(widths), widths)
        excess = sum(widths) - limit
    if sum(widths) > limit:
        widths = _reduce(sum(widths) - limit, [1] * len(widths), widths, widths)
    return widths


def _cell_lines(text: str, width: int) -> list[str]:
    inner = width - 2
    if inner < 1:
        return [" " * width]
    lines = []
    for line in text.split("\n"):
        line = line.expandtabs(8)
        cuts = [0, *_break_offsets(line, inner), len(line)]
        for a, b in itertools.pairwise(cuts):
            piece = _fit(_crop_trailing(line[a:b], inner), inner, ellipsis=True)
            lines.append(" " + piece + " " * (inner - cell_len(piece)) + " ")
    return lines


def table(title: str, headers: Sequence[str], rows: Sequence[Sequence[str]], width: int) -> list[str]:
    """The table's lines, title first."""
    columns = list(zip(headers, *rows, strict=True)) if rows else [(h,) for h in headers]
    limit = width - (len(headers) + 1)
    widths = [min(_measure(col)[1], max(limit, 0)) or 1 for col in columns]  # no column measures past the room
    if sum(widths) > limit:
        widths = _collapse(widths, limit)
    total = sum(widths) + len(headers) + 1

    def rule(left: str, fill: str, mid: str, right: str) -> str:
        return left + mid.join(fill * w for w in widths) + right

    def body(cells: Sequence[str], edge: str) -> list[str]:
        rendered = [_cell_lines(c, w) for c, w in zip(cells, widths, strict=True)]
        height = max(len(r) for r in rendered)
        rendered = [r + [" " * w] * (height - len(r)) for r, w in zip(rendered, widths, strict=True)]
        return [edge + edge.join(parts) + edge for parts in zip(*rendered, strict=True)]

    out = []
    for line in wrap(title, total):
        line = line.rstrip()
        left = (total - cell_len(line)) // 2
        out.append(" " * left + line + " " * (total - left - cell_len(line)))
    out += [rule("┏", "━", "┳", "┓"), *body(headers, "┃"), rule("┡", "━", "╇", "┩")]
    for row in rows:
        out += body(row, "│")
    out.append(rule("└", "─", "┴", "┘"))
    return out
