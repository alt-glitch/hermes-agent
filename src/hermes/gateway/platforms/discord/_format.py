"""What Discord is sent as text, and the names Hermes gives the threads it opens.

Discord renders the model's Markdown itself (bold, italics, code, fences, quotes, lists, links),
except pipe tables: `render` rewrites each GFM table outside a fence as one group per row, a
`**title**` line and a `• column: value` line per cell, as `main` did. Nothing else changes, so a
fence is never broken and the text only grows by the bullets.
"""
from __future__ import annotations

import bisect
import re

_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$")
_CONTRACTION_TAIL = re.compile(r"(?:[stdm]|ll|re|ve)(?![A-Za-z])", re.IGNORECASE)
_MENTION_TOKEN = re.compile(r"<@[!&]?\d+>")
_CHANNEL_TOKEN = re.compile(r"<#\d+>")
THREAD_NAME = "Hermes"          # platform.discord.thread.default_name
FORUM_TITLE = "New Post"        # platform.discord.forum.default_title


def render(text: str) -> str:
    """Model Markdown as Discord shows it: tables become bullet groups, the rest is unchanged."""
    if "|" not in text or "-" not in text:
        return text
    lines = text.split("\n")
    out: list[str] = []
    fenced = False
    i = 0
    while i < len(lines):
        fence_line = lines[i].lstrip().startswith("```")
        fenced ^= fence_line
        if not (fenced or fence_line) and "|" in lines[i] and i + 1 < len(lines) and _RULE.match(lines[i + 1]):
            end = i + 2
            while end < len(lines) and "|" in lines[end].strip() and not lines[end].lstrip().startswith("```"):
                end += 1   # a fence line ends the table (`main` took it as a row and lost the fence)
            out.append(_table(lines[i:end]))
            i = end
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _table(rows: list[str]) -> str:
    """One group per body row: the row-label column (when rows have one cell more than the header)
    or the row's first non-empty cell is its title; cells repeating the title are left out."""
    header = cells(rows[0]) if len(rows) >= 3 else []
    if len(header) < 2:
        return "\n".join(rows)
    labelled = len(cells(rows[2])) == len(header) + 1
    groups = []
    for number, row in enumerate(rows[2:], start=1):
        values = cells(row)
        if labelled:
            title, values = values[0] if values and values[0] else f"Row {number}", values[1:]
        else:
            title = next((value for value in values if value), f"Row {number}")
        values = (values + [""] * len(header))[: len(header)]
        bullets = [f"• {name}: {value}" for name, value in zip(header, values, strict=True)
                   if labelled or value != title]
        groups.append("\n".join([f"**{title}**", *bullets]))
    return "\n\n".join(groups)


def cells(row: str) -> list[str]:
    """A table row's cells: split at pipes that are not escaped and not inside inline code. A
    backtick pair that spans a spaced pipe (` | `) is code only when it reads as code (not an
    apostrophe, not a run detached from its text)."""
    closers = _closers(row)
    edges = [match.start() + 1 for match in re.finditer(r" \| ", row)]
    pipes: list[int] = []
    i = 0
    while i < len(row):
        if row[i] == "\\":
            start = i
            while i < len(row) and row[i] == "\\":
                i += 1
            if (i - start) % 2 and i < len(row):
                i += 1
            continue
        if row[i] == "`":
            end = i + 1
            while end < len(row) and row[end] == "`":
                end += 1
            close = closers.get(i)
            if close is not None:
                edge = bisect.bisect_left(edges, end)
                inside = edge == len(edges) or edges[edge] >= close - (end - i)
                if inside or not _detached(row, i, end, close):
                    i = close
                    continue
            i = end
            continue
        if row[i] == "|":
            pipes.append(i)
        i += 1
    start, stop = 0, len(row)
    if pipes and not row[: pipes[0]].strip():
        start = pipes[0] + 1
    if pipes and not row[pipes[-1] + 1:].strip():
        stop = pipes[-1]
    if start > stop:
        return [""]
    found, begin = [], start
    for pipe in pipes:
        if start <= pipe < stop:
            found.append(row[begin:pipe].strip())
            begin = pipe + 1
    found.append(row[begin:stop].strip())
    return found


def _closers(row: str) -> dict[int, int]:
    """For each backtick run, the end of the next run of the same width (its closer); a run after
    an escaped first backtick also gets a closer for the run one narrower."""
    later: dict[int, int] = {}
    closers: dict[int, int] = {}
    scan = len(row) - 1
    while scan >= 0:
        if row[scan] != "`":
            scan -= 1
            continue
        end = scan + 1
        while scan >= 0 and row[scan] == "`":
            scan -= 1
        start = scan + 1
        width = end - start
        if width > 1 and width - 1 in later:
            closers[start + 1] = later[width - 1]
        if width in later:
            closers[start] = later[width]
        later[width] = end
    return closers


def _detached(row: str, opener: int, opener_end: int, close: int) -> bool:
    """A backtick pair across a spaced pipe that is not code: an apostrophe (``don`t``), an opener
    ending the word before it, a closer starting the word after it, or both runs alone in cells."""
    closer = close - (opener_end - opener)
    apostrophe = (opener_end - opener == 1 and opener > 0 and row[opener - 1].isascii()
                  and row[opener - 1].isalpha() and _CONTRACTION_TAIL.match(row, opener_end) is not None)
    return (apostrophe
            or (_space(row, opener_end) and not _space(row, opener - 1) and row[opener - 1] != "|")
            or (_space(row, closer - 1) and not _space(row, close))
            or (_alone(row, opener, opener_end) and _alone(row, closer, close)))


def _space(row: str, at: int) -> bool:
    return at < 0 or at >= len(row) or row[at].isspace()


def _alone(row: str, start: int, end: int) -> bool:
    left, right = start, end
    while left > 0 and row[left - 1].isspace():
        left -= 1
    while right < len(row) and row[right].isspace():
        right += 1
    return ((left == 0 or (row[left - 1] == "|" and left < start))
            and (right == len(row) or (row[right] == "|" and right > end)))


def strip_mention(text: str, bot_id: str) -> str:
    """The text with every mention of the bot (`<@id>`, `<@!id>`) removed, trimmed."""
    return text.replace(f"<@{bot_id}>", "").strip().replace(f"<@!{bot_id}>", "").strip()


def thread_name(text: str) -> str:
    """An auto-thread's name: the message without mention tokens, spaces collapsed, at most 80
    characters (77 and `...` when longer), `Hermes` when nothing is left."""
    text = _CHANNEL_TOKEN.sub("", _MENTION_TOKEN.sub("", text.strip()))
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return THREAD_NAME
    return text[:77] + "..." if len(text) > 80 else text


def forum_title(text: str) -> str:
    """A forum post's title: the first line without heading marks, at most 100 characters."""
    first = text.strip().split("\n", 1)[0].strip().lstrip("#").strip()
    return (first or FORUM_TITLE)[:100]
