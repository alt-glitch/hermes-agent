"""Model Markdown as Google Chat's own markup, the way `main` wrote it.

Chat renders `*bold*`, `_italic_`, `~strike~`, inline and fenced code, and `<url|label>` links; it has no
headings, no `**`, no `[label](url)`. Code is set aside first so nothing inside it changes; then headings
become bold lines, `***x***` bold italic, `**x**` bold and links Chat's angle form, each result set aside
in turn so a later rule never rewrites an earlier one's output. Invisible code points Chat's fonts draw as
boxes are removed and runs of spaces outside code become one.

`main` set text aside behind NUL-delimited tokens and put them back in the order it made them, so code
inside a heading, bold or link came out as the raw token (a heading `# use` with the code `x` became
`*use <NUL>GC0<NUL>*`). Here a token is put back with everything set aside inside it, and the token's
delimiter is a character the text does not hold, so no input can forge one.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from itertools import chain

_FENCE = re.compile(r"```(?:[^\n]*\n)?[\s\S]*?```")
_CODE = re.compile(r"`[^`]+`")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
_BOLD_ITALIC = re.compile(r"\*\*\*(.+?)\*\*\*")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_INVISIBLE = re.compile("[​‌‍‎‏⁠﻿︀-️\U000e0100-\U000e01ef]")
_SPACES = re.compile(r"  +")


def render(text: str) -> str:
    if not text:
        return text
    mark = next(chr(code) for code in chain(range(0xE000, 0xF900), range(0xF0000, 0xFFFFE)) if chr(code) not in text)
    kept: list[str] = []

    def keep(value: str) -> str:
        kept.append(value)
        return f"{mark}{len(kept) - 1}{mark}"

    def rule(pattern: re.Pattern[str], make: Callable[[re.Match[str]], str]) -> None:
        nonlocal text
        text = pattern.sub(lambda match: keep(make(match)), text)

    rule(_FENCE, lambda m: m[0])
    rule(_CODE, lambda m: m[0])
    rule(_HEADING, lambda m: f"*{m[1].strip()}*")
    rule(_BOLD_ITALIC, lambda m: f"*_{m[1]}_*")
    rule(_BOLD, lambda m: f"*{m[1]}*")
    rule(_LINK, lambda m: f"<{m[2]}|{m[1]}>")
    text = _SPACES.sub(" ", _INVISIBLE.sub("", text))
    token = re.compile(f"{mark}(\\d+){mark}")

    def restore(value: str) -> str:
        return token.sub(lambda match: restore(kept[int(match[1])]), value)

    return restore(text)
