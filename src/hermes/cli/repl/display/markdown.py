"""A streamed answer as the terminal shows it (`display.final_response_markdown: strip`): markdown
markers removed line by line, and each table held until it ends and printed with its columns
re-padded to their display width. Lists and quotes keep their markers; they carry structure.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_MIN_COL = 3
_DIVIDER_CELL = re.compile(r"^\s*:?-{3,}:?\s*$")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_STRIP: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, f), r) for p, r, f in (
    (r"^\s{0,3}(?:[-_]\s*){3,}$", "", re.M),          # rules; `*` only as exactly three (cron lines)
    (r"^\s{0,3}(?:\*\s*){3}\s*$", "", re.M),
    (r"^\s{0,3}#{1,6}\s+", "", re.M),
    (r"(```+|~~~+)", "", 0),
    (r"`([^`]*)`", r"\1", 0),
    (r"!\[([^\]]*)\]\([^\)]*\)", r"\1", 0),
    (r"\[([^\]]+)\]\([^\)]*\)", r"\1", 0),
    (r"\*\*\*([^*]+)\*\*\*", r"\1", 0),
    (r"(?<!\w)___([^_]+)___(?!\w)", r"\1", 0),
    (r"\*\*([^*]+)\*\*", r"\1", 0),
    (r"(?<!\w)__([^_]+)__(?!\w)", r"\1", 0),
    (r"\*([^\s*][^*]*?[^\s*])\*", r"\1", 0),
    (r"(?<!\w)_([^_]+)_(?!\w)", r"\1", 0),
    (r"~~([^~]+)~~", r"\1", 0),
    (r"\n{3,}", "\n\n", 0),
))


def strip(text: str) -> str:
    """Markdown markers removed from *text* (escape sequences too)."""
    plain = _ANSI.sub("", text)
    for pattern, replacement in _STRIP:
        plain = pattern.sub(replacement, plain)
    return plain.strip("\n")


def width(text: str) -> int:
    """Terminal cells *text* takes: wide East Asian characters two, combining marks none."""
    total = 0
    for ch in text:
        if unicodedata.combining(ch) or ch in "​‍️":
            continue
        total += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return total


def cells(row: str) -> list[str]:
    """A table row's cells: split on pipes that are neither escaped nor inside a code span."""
    separators: list[int] = []
    i, code = 0, ""
    while i < len(row):
        ch = row[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            run = len(row[i:]) - len(row[i:].lstrip("`"))
            ticks = row[i:i + run]
            code = "" if code == ticks else (ticks if not code and row.find(ticks, i + run) >= 0 else code)
            i += run
            continue
        if ch == "|" and not code:
            separators.append(i)
        i += 1
    start, end = 0, len(row)
    if separators and not row[:separators[0]].strip():
        start = separators[0] + 1
    if separators and not row[separators[-1] + 1:].strip():
        end = separators[-1]
    if start > end:
        return [""]
    out, begin = [], start
    for sep in separators:
        if start <= sep < end:
            out.append(row[begin:sep].strip())
            begin = sep + 1
    out.append(row[begin:end].strip())
    return out


def is_divider(row: str) -> bool:
    found = cells(row)
    return len(found) > 1 and all(_DIVIDER_CELL.match(c) for c in found)


def is_row(row: str) -> bool:
    """Could be a table row (a false positive only holds a line back until the block ends)."""
    stripped = row.strip()
    return bool(stripped) and (stripped.startswith("|") or stripped.count("|") >= 2)


def _wrap(text: str, room: int) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        while width(word) > room:
            head, word = word[:room], word[room:]
            if current:
                lines.append(current)
                current = ""
            lines.append(head)
        if current and width(current) + 1 + width(word) > room:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}" if current else word
    return [*lines, current] if current else lines or [""]


def _vertical(rows: list[list[str]], columns: int, room: int) -> list[str]:
    """A table too wide for the terminal, as `Header: value` blocks."""
    labels = [h or f"Column {i + 1}" for i, h in enumerate(rows[0] + [""] * (columns - len(rows[0])))]
    rule = "─" * max(20, min(40, room - 2))
    out: list[str] = []
    for n, row in enumerate(rows[1:]):
        if n:
            out.append(rule)
        for i, label in enumerate(labels):
            value = row[i] if i < len(row) else ""
            if not value:
                out.append(f"{label}:")
                continue
            first, *rest = _wrap(value, max(10, room - width(label) - 2))
            out.append(f"{label}: {first}")
            out += [f"  {line}" for line in rest]
    return out


def realign(lines: list[str], room: int) -> list[str]:
    """A held block of table rows re-padded to uniform column widths (or as `Header: value` blocks
    when it would not fit in *room* cells); a block without a divider is returned as it came."""
    if len(lines) < 2 or not any(is_divider(line) for line in lines):
        return lines
    rows = [cells(line) for line in lines if not is_divider(line)]
    columns = max(len(r) for r in rows)
    rows = [r + [""] * (columns - len(r)) for r in rows]
    widths = [max(_MIN_COL, *(width(r[c]) for r in rows)) for c in range(columns)]
    if sum(widths) + 3 * columns + 1 > max(room, 20):
        return _vertical(rows, columns, room)

    def line(row: list[str]) -> str:
        return "| " + " | ".join(c + " " * max(0, widths[k] - width(c)) for k, c in enumerate(row)) + " |"

    return [line(rows[0]), "|" + "|".join("-" * (w + 2) for w in widths) + "|", *map(line, rows[1:])]


@dataclass
class Stream:
    """Turns streamed text into printable lines: whole lines only, markers stripped, tables held."""

    room: int
    strip_markers: bool = True
    pending: str = ""
    table: list[str] = field(default_factory=list)

    def feed(self, text: str) -> list[str]:
        self.pending += text
        out: list[str] = []
        while "\n" in self.pending:
            line, self.pending = self.pending.split("\n", 1)
            out += self._line(line)
        return out

    def _line(self, line: str) -> list[str]:
        if is_row(line) or (self.table and is_divider(line)):
            self.table.append(line)
            return []
        return [*self._flush_table(), self._plain(line)]

    def _plain(self, line: str) -> str:
        return strip(line) if self.strip_markers else line

    def _flush_table(self) -> list[str]:
        block, self.table = self.table, []
        if not block:
            return []
        joined = "\n".join(block)
        return realign((strip(joined) if self.strip_markers else joined).split("\n"), self.room)

    def close(self) -> list[str]:
        """What is left at the end of the answer: a held table, then the unfinished line."""
        if self.pending and self.table and (is_row(self.pending) or is_divider(self.pending)):
            self.table.append(self.pending)
            self.pending = ""
        out = self._flush_table()
        if self.pending:
            out.append(self._plain(self.pending))
            self.pending = ""
        return out
