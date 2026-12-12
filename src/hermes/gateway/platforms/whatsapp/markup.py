"""Model Markdown as WhatsApp shows it: `*bold*`, `_italic_`, `~strike~`, code as written.

The rules are `main`'s (`gateway/platforms/whatsapp_common.py` `format_message`), applied in its
order so a reply reads the same: zero-width characters WhatsApp shows as junk are dropped and odd
spaces become plain ones; fenced blocks, then inline code spans, are set aside untouched; then
`*x*` becomes `_x_` (before bold, so `**x**` is not read as two italics), `**x**` and `__x__`
become `*x*`, `~~x~~` becomes `~x~`, a `#` heading becomes a bold line, and `[text](url)` becomes
`text (url)`; the code comes back last.

Set-aside code is held by a token built from a character the text does not contain, so text that
happens to look like a token can never be swapped for code, and a token caught inside an inline span
is put back too (`main`'s fixed `\\x00FENCE0\\x00` tokens did both wrong: GD-02). Every rule keeps
or shortens the text, so a part that fits before rendering fits after it, in characters and in UTF-16
units.
"""

import re

_DROPPED = dict.fromkeys((0x200B, 0x2060, 0x2063, 0xFEFF))
_SPACES = dict.fromkeys((0x00A0, 0x1680, 0x180E, 0x202F, 0x205F, 0x3000), " ") | {
    code: " " for code in range(0x2000, 0x200B)}
_FENCED = re.compile(r"```[\s\S]*?```")
_INLINE = re.compile(r"`[^`\n]+`")
_ITALIC = re.compile(r"(?<![*])[*](?![\s*])([^*\n]*?\S[^*\n]*?)[*](?![*])")
_STARS = re.compile(r"[*]{2}(.+?)[*]{2}")
_UNDERS = re.compile(r"__(.+?)__")
_TILDES = re.compile(r"~~(.+?)~~")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _sentinel(text: str) -> str:
    """A private-use character absent from *text* (the text is far shorter than the range)."""
    return next(chr(code) for code in range(0xE000, 0xF900) if chr(code) not in text)


def _heading(match: re.Match[str]) -> str:
    inner = match.group(1).strip()
    while len(inner) > 1 and inner[0] == "*" and inner[-1] == "*":   # `# **Title**` is not starred twice
        inner = inner[1:-1].strip()
    return f"*{inner}*"


def render(text: str) -> str:
    if not text:
        return text
    text = text.translate(_DROPPED).translate(_SPACES)
    mark = _sentinel(text)
    kept: list[str] = []

    def save(code: str) -> str:
        kept.append(code)
        return f"{mark}{len(kept) - 1}{mark}"

    text = _FENCED.sub(lambda m: save(m[0]), text)
    if kept:
        # A backtick before a fence can pair with the opener of a real span
        # after it. Protect local code first, leaving the delimiters in place
        # for WhatsApp's original handling of spans that straddle a fence.
        local = re.compile(rf"`([^`\n{mark}]+)`")
        text = local.sub(lambda m: f"`{save(m[1])}`", text)
    text = _INLINE.sub(lambda m: save(m[0]), text)
    text = _ITALIC.sub(r"_\1_", text)
    text = _UNDERS.sub(r"*\1*", _STARS.sub(r"*\1*", text))
    text = _TILDES.sub(r"~\1~", text)

    def link(match: re.Match[str]) -> str:
        # Removing "[" between two backtick runs can turn inline code into
        # a longer fence. A saved code span also starts and ends with a tick.
        previous = match.string[match.start() - 1] if match.start() else ""
        boundary = ("`", mark)
        gap = " " if previous in boundary and match[1].startswith(boundary) else ""
        return f"{gap}{match[1]} ({match[2]})"

    text = _LINK.sub(link, _HEADING.sub(_heading, text))
    token = re.compile(f"{mark}(\\d+){mark}")
    while mark in text:   # an inline span can hold a fence's token: put back what it holds too
        restored = token.sub(lambda match: kept[int(match.group(1))], text)
        if restored == text:
            break
        text = restored
    return text
