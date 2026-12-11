"""Model Markdown as Slack mrkdwn, as `main` shows it to a Slack user.

Slack's mrkdwn is not Markdown: `*bold*`, `_italic_`, `~strike~`, `<url|label>` links, no headings
and no tables, and `&`, `<`, `>` must be escaped. The conversion runs as an ordered list of rules
over the text. A span a rule has finished (a code block, a link, a Slack token such as `<@U1>`) is
set aside behind a key so no later rule rewrites it, and put back at the end.

The keys are built from a private-use character the text does not contain, so no input can forge
one. `main` used a fixed `\\x00SL<n>\\x00` key, so a reply holding that literal text had another
span's content pasted into it (GD-02); otherwise the output is `main`'s, byte for byte
(`tests/differential/test_platform_slack_vs_main.py`).

Pipe tables, which Slack shows as raw pipes, become a fenced block with columns padded to their
display width (an East Asian wide character counts two).
"""
from __future__ import annotations

import itertools
import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field

_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$")
_BROADCAST = re.compile(r"<!(?:everyone|channel|here)(?:\|[^>\n]*)?>", re.IGNORECASE)
_ENTITY = re.compile(r"&(amp|lt|gt);")
_DECODED = {"amp": "&", "lt": "<", "gt": ">"}
_FENCE_LANGUAGE = re.compile(r"\A```[^\s`]+[ \t]*(\r?\n)")


def to_mrkdwn(text: str) -> str:
    """*text* (the model's Markdown) as the mrkdwn Slack renders."""
    if not text:
        return text
    stash = _Stash.over(_fence_tables(text))
    # A broadcast token pings everyone even when a bot posts it: its `<` is escaped before any
    # rule could keep it as a Slack token.
    body = _BROADCAST.sub(lambda m: "&lt;" + m.group(0)[1:], stash.text)
    for rule in _RULES:
        body = rule(body, stash)
    return stash.restore(body)


@dataclass(slots=True)
class _Stash:
    """Finished spans, each replaced in the text by `<mark><n><mark>`."""

    text: str
    mark: str
    spans: list[str] = field(default_factory=list)

    @classmethod
    def over(cls, text: str) -> _Stash:
        present = set(text)
        mark = next(chr(c) for c in itertools.chain(range(0xE000, 0xF900), range(0xF0000, 0xFFFFE))
                    if chr(c) not in present)
        return cls(text, mark)

    def keep(self, span: str) -> str:
        self.spans.append(span)
        return f"{self.mark}{len(self.spans) - 1}{self.mark}"

    def restore(self, text: str) -> str:
        # Later spans may enclose earlier keys (inline code around a fence), so the newest goes first.
        for index in range(len(self.spans) - 1, -1, -1):
            text = text.replace(f"{self.mark}{index}{self.mark}", self.spans[index])
        return text


type _Rule = Callable[[str, _Stash], str]


def _sub(pattern: str, make: Callable[[re.Match[str], _Stash], str], flags: int = 0) -> _Rule:
    compiled = re.compile(pattern, flags)
    return lambda text, stash: compiled.sub(lambda m: make(m, stash), text)


def _fence(m: re.Match[str], stash: _Stash) -> str:
    block = m.group(0)
    if m.start() == 0 or m.string[m.start() - 1] == "\n":   # Slack prints a fence's language word as text
        block = _FENCE_LANGUAGE.sub(r"```\1", block)
    return stash.keep(block)


def _link(m: re.Match[str], stash: _Stash) -> str:
    url = m.group(2).strip()
    if url.startswith("<") and url.endswith(">"):
        url = url[1:-1].strip()
    return stash.keep(f"<{url}|{m.group(1)}>")


def _heading(m: re.Match[str], stash: _Stash) -> str:
    return stash.keep("*" + re.sub(r"\*\*(.+?)\*\*", r"\1", m.group(1).strip()) + "*")


def _bold(m: re.Match[str], stash: _Stash) -> str:
    inner = m.group(1)
    # Slack does not close `*` right after punctuation and drops the rest of the message; a
    # zero-width space after the punctuation lets it close.
    gap = "​" if inner and not (inner[-1].isalnum() or inner[-1] == "_") else ""
    return stash.keep(f"*{inner}{gap}*")


def _escape(text: str, _stash: _Stash) -> str:
    # One pass decodes what is already escaped, so `&amp;lt;` is not decoded twice.
    text = _ENTITY.sub(lambda m: _DECODED[m.group(1)], text)
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_RULES: tuple[_Rule, ...] = (
    _sub(r"(```(?:[^\n]*\n)?[\s\S]*?```)", _fence),
    _sub(r"(`[^`]+`)", lambda m, s: s.keep(m.group(0))),
    _sub(r"(?<!!)\[([^\]]+)\]\(([^()]*(?:\([^()]*\)[^()]*)*)\)", _link),
    _sub(r"(<(?:[@#!]|(?:https?|mailto|tel):)[^>\n]+>)", lambda m, s: s.keep(m.group(1))),
    _sub(r"^(>+\s)", lambda m, s: s.keep(m.group(0)), re.MULTILINE),
    _escape,
    _sub(r"^#{1,6}\s+(.+)$", _heading, re.MULTILINE),
    _sub(r"\*\*\*(.+?)\*\*\*", lambda m, s: s.keep(f"*_{m.group(1)}_*")),
    _sub(r"\*\*(.+?)\*\*", _bold),
    # `*x*` is italic only when no space touches the stars inside ("a * b * c" is arithmetic).
    _sub(r"(?<!\*)\*(\S(?:[^*\n]*?\S)?)\*(?!\*)", lambda m, s: s.keep(f"_{m.group(1)}_")),
    _sub(r"~~(.+?)~~", lambda m, s: s.keep(f"~{m.group(1)}~")),
)


# --- tables --------------------------------------------------------------------------------------


def _fence_tables(text: str) -> str:
    """Each pipe table outside a code block as a fenced, column-aligned block."""
    if "|" not in text or "-" not in text:
        return text
    lines = text.split("\n")
    out: list[str] = []
    fenced = False
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("```"):
            fenced = not fenced
        elif not fenced and "|" in line and i + 1 < len(lines) and _TABLE_RULE.match(lines[i + 1]):
            end = i + 2
            while end < len(lines) and lines[end].strip() and "|" in lines[end]:
                end += 1
            out += ["```", *_aligned(lines[i:end]), "```"]
            i = end
            continue
        out.append(line)
        i += 1
    return "\n".join(out)


def _aligned(rows: list[str]) -> list[str]:
    cells = [_cells(row) for row in rows]
    columns = max(len(row) for row in cells)
    cells = [row + [""] * (columns - len(row)) for row in cells]
    cells[1] = ["---"] * columns   # the rule is redrawn to the column widths
    widths = [max(_width(row[c]) for row in cells) for c in range(columns)]
    return ["| " + " | ".join("-" * widths[c] if n == 1 else row[c] + " " * max(widths[c] - _width(row[c]), 0)
                               for c in range(columns)) + " |" for n, row in enumerate(cells)]


def _cells(row: str) -> list[str]:
    return [cell.strip() for cell in row.strip().removeprefix("|").removesuffix("|").split("|")]


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)
