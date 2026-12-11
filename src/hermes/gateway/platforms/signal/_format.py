"""The model's Markdown as Signal shows it: plain text plus style ranges.

Signal has no markup language. A message is its text and a list of body ranges
`start:length:STYLE` (BOLD, ITALIC, STRIKETHROUGH, MONOSPACE) counted in UTF-16 code units, which
signal-cli takes as `textStyle`/`textStyles`. The conversion keeps what `main` showed:

- three or more line breaks become two; the text is trimmed;
- outside code fences, `-`/`*`/`+` list markers become `•` and a GFM pipe table is re-aligned for a
  phone (40 cells; wider tables as `Header: value` blocks) and fenced, so it shows monospaced;
- a fenced block loses its fence lines and is MONOSPACE; a `#` heading loses its hashes and is BOLD;
- inline, outside code: `` `code` `` (first, so code is verbatim), `**`/`__` bold, `~~` strike, `*`/`_`
  italic (not `snake_case`, not `a * b`); the first match wins and spans never nest.

Each stage deletes markers; style ranges found earlier are carried through the deletions of later
stages, so a range always covers the characters it was found on.
"""
from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Callable

from hermes.core.text import utf16_len

type Span = tuple[int, int, str]   # [start, end) in code points, style

TABLE_WIDTH = 40
_FENCED = re.compile(r"(`{3,})[a-zA-Z0-9_+-]*\n?(.*?)\1(?!`)", re.DOTALL)
_FENCE_PART = re.compile(r"((`{3,}).*?\2(?!`))", re.DOTALL)
_HEADING = re.compile(r"^#{1,6}\s+", re.MULTILINE)
_BULLET = re.compile(r"(?m)^([ \t]{0,3})[-*+]\s+")
_INLINE = (
    (re.compile(r"`(.+?)`"), "MONOSPACE"),
    (re.compile(r"\*\*(.+?)\*\*", re.DOTALL), "BOLD"),
    (re.compile(r"__(.+?)__", re.DOTALL), "BOLD"),
    (re.compile(r"~~(.+?)~~", re.DOTALL), "STRIKETHROUGH"),
    (re.compile(r"(?<!\*)\*(?!\*| )(.+?)(?<!\*)\*(?!\*)"), "ITALIC"),
    (re.compile(r"(?<!\w)_(?!_)(.+?)(?<!_)_(?!\w)"), "ITALIC"),
)


def to_signal(markdown: str) -> tuple[str, list[str]]:
    """Plain text and its `start:length:STYLE` ranges (UTF-16 units), in Signal's terms."""
    text = _outside_fences(re.sub(r"\n{3,}", "\n\n", markdown).strip(), _prose)
    text, code = _unfence(text)
    text, spans, code = _headings(text, code)
    text, spans = _inline(text, spans, code)
    starts = [0, *itertools.accumulate(utf16_len(char) for char in text)]
    return text, [f"{starts[s]}:{starts[e] - starts[s]}:{style}" for s, e, style in spans]


def plain(markdown: str) -> str:
    return to_signal(markdown)[0]


def _outside_fences(text: str, change: Callable[[str], str]) -> str:
    """*change* applied to every stretch of *text* outside a closed code fence."""
    out, last = [], 0
    for match in _FENCE_PART.finditer(text):
        out += [change(text[last:match.start()]), match.group(1)]
        last = match.end()
    return "".join([*out, change(text[last:])])


def _prose(text: str) -> str:
    return _fence_tables(_BULLET.sub(r"\1• ", text))


# --- stages ---------------------------------------------------------------------------------------


def _deleted_before(position: int, deletions: list[tuple[int, int]]) -> int:
    return sum(min(end, position) - start for start, end in deletions if start < position)


def _carry(spans: list[Span], deletions: list[tuple[int, int]]) -> list[Span]:
    """*spans* after *deletions* (sorted [start, end) ranges) are cut out; emptied spans go."""
    carried = []
    for start, end, style in spans:
        new_start, new_end = start - _deleted_before(start, deletions), end - _deleted_before(end, deletions)
        if new_end > new_start:
            carried.append((new_start, new_end, style))
    return carried


def _cut(text: str, deletions: list[tuple[int, int]]) -> str:
    kept, last = [], 0
    for start, end in deletions:
        kept.append(text[last:start])
        last = end
    return "".join([*kept, text[last:]])


def _unfence(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Fence lines (and the block's trailing line breaks) removed; each block's body as a range."""
    deletions: list[tuple[int, int]] = []
    bodies: list[tuple[int, int]] = []
    for match in _FENCED.finditer(text):
        body_start = match.start(2)
        kept_end = body_start + len(match.group(2).rstrip("\n"))
        deletions += [(match.start(), body_start), (kept_end, match.end())]
        bodies.append((body_start, kept_end))
    deletions = [(s, e) for s, e in deletions if e > s]
    moved = [(s - _deleted_before(s, deletions), e - _deleted_before(e, deletions)) for s, e in bodies]
    return _cut(text, deletions), moved


def _headings(text: str, code: list[tuple[int, int]]) -> tuple[str, list[Span], list[tuple[int, int]]]:
    """`# ` markers removed outside code; each heading's line BOLD."""
    deletions: list[tuple[int, int]] = []
    spans: list[Span] = [(s, e, "MONOSPACE") for s, e in code]
    line_end = 0
    for match in _HEADING.finditer(text):
        start, end = match.span()
        if start < line_end or any(cs <= start < ce for cs, ce in code):
            continue   # inside code, or on a line a heading marker before already took
        eol = text.find("\n", end)
        line_end = len(text) if eol == -1 else eol
        deletions.append((start, end))
        spans.append((end, line_end, "BOLD"))
    if not deletions:
        return text, spans, code
    moved = [(s - _deleted_before(s, deletions), e - _deleted_before(e, deletions)) for s, e in code]
    return _cut(text, deletions), _carry(spans, deletions), moved


def _inline(text: str, spans: list[Span], code: list[tuple[int, int]]) -> tuple[str, list[Span]]:
    taken = list(code)
    bounds = [0, *(b for block in sorted(code) for b in block), len(text)]
    gaps = [(bounds[i], bounds[i + 1]) for i in range(0, len(bounds), 2) if bounds[i] < bounds[i + 1]]
    found: list[tuple[int, int, int, int, str]] = []
    for pattern, style in _INLINE:
        for gap_start, gap_end in gaps:
            for match in pattern.finditer(text, gap_start, gap_end):
                start, end = match.span()
                if not any(start < te and end > ts for ts, te in taken):
                    found.append((start, end, *match.span(1), style))
                    taken.append((start, end))
    deletions = sorted((a, b) for start, end, inner_start, inner_end, _ in found
                       for a, b in ((start, inner_start), (inner_end, end)) if b > a)
    inner = [(s, e, style) for _, _, s, e, style in found]
    result = _cut(text, deletions)
    styled = sorted((s, e - s, style) for s, e, style in _carry(spans, deletions) + _carry(inner, deletions))
    return result, [(s, s + length, style) for s, length, style in styled if s >= 0 and s + length <= len(result)]


# --- tables ---------------------------------------------------------------------------------------

_RULE_CELL = re.compile(r"^\s*:?-{3,}:?\s*$")


def _fence_tables(text: str) -> str:
    """Each pipe table (a row, a rule row, then rows holding `|`) aligned and fenced."""
    if "|" not in text:
        return text
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and _is_rule(lines[i + 1]):
            end = i + 2
            while end < len(lines) and "|" in lines[end] and lines[end].strip():
                end += 1
            out += ["```", "\n".join(_table(lines[i:end])), "```"]
            i = end
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _table(lines: list[str]) -> list[str]:
    header = _cells(lines[0])
    body = [_cells(line) for line in lines[2:] if not _is_rule(line)]
    if not any(header) and not body:
        return lines
    rows = [header, *body]
    columns = max(len(row) for row in rows)
    rows = [row + [""] * (columns - len(row)) for row in rows]
    widths = [max(3, *(width(row[c]) for row in rows)) for c in range(columns)]
    if sum(widths) + 3 * columns + 1 > TABLE_WIDTH:
        return _vertical(rows)

    def row_text(cells: list[str]) -> str:
        return "| " + " | ".join(c + " " * max(0, widths[k] - width(c)) for k, c in enumerate(cells)) + " |"

    return [row_text(rows[0]), "|" + "|".join("-" * (w + 2) for w in widths) + "|", *map(row_text, rows[1:])]


def _vertical(rows: list[list[str]]) -> list[str]:
    """A table too wide for a phone as one `Header: value` block per row."""
    labels = [label or f"Column {k + 1}" for k, label in enumerate(rows[0])]
    out: list[str] = []
    for index, row in enumerate(rows[1:]):
        if index:
            out.append("─" * (TABLE_WIDTH - 2))
        for label, value in zip(labels, row, strict=False):
            if not value:
                out.append(f"{label}:")
                continue
            wrapped = _wrap(value, max(10, TABLE_WIDTH - width(label) - 2))
            out.append(f"{label}: {wrapped[0]}")
            if len(wrapped) > 1:
                out += [f"  {line}" for line in _wrap(" ".join(wrapped[1:]), TABLE_WIDTH - 2) if line.strip()]
    return out


def _wrap(text: str, limit: int) -> list[str]:
    """Words joined into lines of at most *limit* cells; a longer word is broken."""
    lines: list[str] = []
    line, used = "", 0
    for word in text.split():
        size = width(word)
        if line and used + 1 + size <= limit:
            line, used = f"{line} {word}", used + 1 + size
            continue
        if line:
            lines.append(line)
        pieces = _break(word, limit) if size > limit else [word]
        lines += pieces[:-1]
        line, used = pieces[-1], width(pieces[-1])
    return [*lines, line] if line else lines or [""]


def _break(word: str, limit: int) -> list[str]:
    pieces, piece, used = [], "", 0
    for char in word:
        size = width(char) or 1
        if used + size > limit and piece:
            pieces.append(piece)
            piece, used = "", 0
        piece, used = piece + char, used + size
    return [*pieces, piece] if piece else pieces


def _is_rule(line: str) -> bool:
    cells = _cells(line)
    return len(cells) > 1 and all(_RULE_CELL.match(cell) for cell in cells)


def _cells(row: str) -> list[str]:
    """A row's cells: split at pipes that are neither escaped nor inside a code span."""
    pipes: list[int] = []
    i = 0
    while i < len(row):
        char = row[i]
        if char == "\\":
            i += 2
            continue
        if char == "`":
            run = re.match(r"`+", row[i:])
            assert run is not None
            closer = re.compile(rf"(?<!`){run.group()}(?!`)").search(row, i + len(run.group()))
            i = closer.end() if closer else i + len(run.group())
            continue
        if char == "|":
            pipes.append(i)
        i += 1
    start, end = 0, len(row)
    if pipes and not row[: pipes[0]].strip():
        start = pipes[0] + 1
    if pipes and not row[pipes[-1] + 1:].strip():
        end = pipes[-1]
    if start > end:
        return [""]
    cells, left = [], start
    for pipe in pipes:
        if start <= pipe < end:
            cells.append(row[left:pipe].strip())
            left = pipe + 1
    return [*cells, row[left:end].strip()]


def width(text: str) -> int:
    """Terminal cells *text* takes (wide East Asian characters and emoji two, marks none); a control
    character makes the width unknown, counted as 0."""
    total = 0
    for char in text:
        code = ord(char)
        if code < 32 or 0x7F <= code < 0xA0:
            return 0
        if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Me", "Cf") or 0xFE00 <= code <= 0xFE0F:
            continue
        total += 2 if unicodedata.east_asian_width(char) in "WF" else 1
    return total
