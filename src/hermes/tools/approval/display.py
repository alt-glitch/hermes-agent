"""What a person is shown when asked to approve: everything that will run, nothing hidden.

A command can carry code points that render as nothing (zero-width and format characters,
variation selectors, private-use and unassigned code points) or that move text out of sight
(bare carriage returns, line separators, long space runs, runs of blank lines). `visible`
spells each of those out, so the copy a person approves shows what the shell will read. Clean
text comes back unchanged. The command that runs and the keys saved for it never see this copy.
"""
from __future__ import annotations

import itertools
import re
import unicodedata

# Letters and marks that draw as blank space: combining grapheme joiner, Hangul fillers, Khmer
# and Mongolian selectors, Braille blank, and both variation-selector blocks.
_BLANK_GLYPHS = frozenset(
    "\u034f\u115f\u1160\u17b4\u17b5\u180b\u180c\u180d\u180f\u2800\u3164\uffa0"
    + "".join(map(chr, range(0xFE00, 0xFE10))) + "".join(map(chr, range(0xE0100, 0xE01F0))))
# Text a person reads but no shell runs keeps joiners and selectors (emoji and scripts need them);
# only what can reorder or hide it is spelled out there.
_BIDI = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_SPACE = "[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]"
_OUTSIDE_ASCII = re.compile(r"[^\x20-\x7e\t\n]+")
_BLANK_LINES = re.compile(rf"\n(?:{_SPACE}*\n){{3,}}")
# Padding that pushes the rest of a line past the edge: 21+ after text, 65+ at a line's start.
_PADDING = re.compile(rf"(?<=\S){_SPACE}{{21,}}|(?m:^){_SPACE}{{65,}}")


def _hidden(char: str, prose: bool) -> bool:
    category = unicodedata.category(char)
    if prose:
        return category == "Cc" or category in ("Zl", "Zp") or char in _BIDI
    return category[0] == "C" or category in ("Zl", "Zp") or char in _BLANK_GLYPHS


def _spell(run: str, prose: bool) -> str:
    out = []
    for char, group in itertools.groupby(run):
        count = len(list(group))
        if not _hidden(char, prose):
            out.append(char * count)
            continue
        escaped = char.encode("unicode_escape").decode("ascii")
        out.append(f"⟨{escaped} \u00d7{count}⟩" if count >= 4 else escaped * count)
    return "".join(out)


def visible(text: str | None, *, prose: bool = False) -> str:
    """*text* with invisible code points escaped and hiding whitespace collapsed to a marker.
    *prose* is the lighter reading for questions shown to a person and never run."""
    if not text:
        return ""
    out = _OUTSIDE_ASCII.sub(lambda m: _spell(m.group(), prose), text)
    out = _BLANK_LINES.sub(lambda m: f"\n⟨+{m.group().count(chr(10)) - 1} blank lines⟩\n", out)
    return _PADDING.sub(lambda m: f" ⟨+{len(m.group())} whitespace chars⟩ ", out)
