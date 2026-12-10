"""Model Markdown as plain text, for platforms that show markup as literal characters (SMS,
iMessage, LINE, IRC): emphasis marks, code fences and backticks, heading marks and link syntax
are removed, the words kept, and runs of blank lines squeezed to one.

The rules, in order, are the ones `main`'s plain-text platforms applied (`strip_markdown`): `**x**`
then `*x*`; `__x__` and `_x_` only at word edges (so `snake_case` stays); a fence's opening or
closing line (the code inside is kept as it is); `` `x` ``; a line's `#` heading marks; then
`[label](target)` becomes the label (or, with *keep_link_targets*, the label and on the next line an
`http(s)` target, which platforms that detect links can open again).
"""
from __future__ import annotations

import re

_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\*\*(.+?)\*\*", re.DOTALL), r"\1"),
    (re.compile(r"\*(.+?)\*", re.DOTALL), r"\1"),
    (re.compile(r"\b__(?![\s_])(.+?)(?<![\s_])__\b", re.DOTALL), r"\1"),
    (re.compile(r"\b_(?![\s_])(.+?)(?<![\s_])_\b", re.DOTALL), r"\1"),
    (re.compile(r"```[a-zA-Z0-9_+-]*\n?"), ""),
    (re.compile(r"`(.+?)`"), r"\1"),
    (re.compile(r"^#{1,6}\s+", re.MULTILINE), ""),
)
_LINK = re.compile(r"\[([^\]]+)\]\(([^\)]+)\)")
_WEB = re.compile(r"https?://", re.IGNORECASE)
_BLANKS = re.compile(r"\n{3,}")


def _label_and_target(link: re.Match[str]) -> str:
    label, target = link.group(1).strip(), link.group(2).strip()
    if not _WEB.match(target):
        return link.group(1)
    return target if label == target else f"{label}\n{target}"


def strip_markdown(text: str, *, keep_link_targets: bool = False) -> str:
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    text = _LINK.sub(_label_and_target if keep_link_targets else r"\1", text)
    return _BLANKS.sub("\n\n", text).strip()
