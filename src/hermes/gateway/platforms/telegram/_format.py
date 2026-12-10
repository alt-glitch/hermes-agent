"""Model Markdown as Telegram HTML (`parse_mode=HTML`), and back to plain text.

One left-to-right pass over lines: fenced blocks become `<pre><code>` (language kept), `>` lines a
`<blockquote>`, `#` headings bold; inside a line, code spans, links, bold, italic and strikethrough
are matched as pairs on that line only, so an unclosed marker stays literal text. Every piece of
text is escaped (`&`, `<`, `>`), so the output is always valid for Telegram's parser: only the tags
it accepts, each closed, never interleaved (GD-02). `main` rendered MarkdownV2 with a regex
pipeline and placeholders; HTML needs no escaping of punctuation and shows the same formatting.
"""
from __future__ import annotations

import html
import re

_FENCE = re.compile(r"^(\s*)(`{3,}|~{3,})\s*([\w+#.-]*)\s*$")
_INLINE = re.compile(
    r"(?P<code>`+)(?P<code_body>.+?)(?P=code)"
    r"|\[(?P<link_text>[^\]\n]+)\]\((?P<link_url>[^)\s]+)\)"
    r"|(?P<bold>\*\*|__)(?P<bold_body>\S(?:.*?\S)?)(?P=bold)"
    r"|(?<![\w*])(?P<italic>[*_])(?P<italic_body>\S(?:.*?\S)?)(?P=italic)(?![\w*])"
    r"|~~(?P<strike_body>\S(?:.*?\S)?)~~"
)
_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
_SAFE_URL = re.compile(r"^(https?|tg|mailto):", re.IGNORECASE)


def _inline(text: str) -> str:
    out: list[str] = []
    position = 0
    for match in _INLINE.finditer(text):
        out.append(html.escape(text[position:match.start()], quote=False))
        position = match.end()
        if match["code"]:
            out.append(f"<code>{html.escape(match['code_body'], quote=False)}</code>")
        elif match["link_text"] is not None:
            url = match["link_url"]
            label = _inline(match["link_text"])
            out.append(f'<a href="{html.escape(url)}">{label}</a>' if _SAFE_URL.match(url) else
                       html.escape(match.group(0), quote=False))
        elif match["bold"]:
            out.append(f"<b>{_inline(match['bold_body'])}</b>")
        elif match["italic"]:
            out.append(f"<i>{_inline(match['italic_body'])}</i>")
        else:
            out.append(f"<s>{_inline(match['strike_body'])}</s>")
    out.append(html.escape(text[position:], quote=False))
    return "".join(out)


def to_html(markdown: str) -> str:
    lines = markdown.split("\n")
    out: list[str] = []
    quote: list[str] = []
    fence: tuple[str, str, list[str]] | None = None   # (marker, language, lines)

    def flush_quote() -> None:
        if quote:
            out.append("<blockquote>" + "\n".join(quote) + "</blockquote>")
            quote.clear()

    for line in lines:
        if fence is not None:
            marker, language, body = fence
            stripped = line.strip()
            if stripped.startswith(marker[0] * len(marker)) and set(stripped) == {marker[0]}:
                code = html.escape("\n".join(body), quote=False)
                attribute = f' class="language-{html.escape(language)}"' if language else ""
                out.append(f"<pre><code{attribute}>{code}</code></pre>")
                fence = None
            else:
                body.append(line)
            continue
        opened = _FENCE.match(line)
        if opened:
            flush_quote()
            fence = (opened[2], opened[3], [])
            continue
        if line.startswith(">"):
            quote.append(_inline(line[1:].removeprefix(" ")))
            continue
        flush_quote()
        heading = _HEADING.match(line)
        out.append(f"<b>{_inline(heading[1])}</b>" if heading else _inline(line))
    flush_quote()
    if fence is not None:  # an unclosed fence: still code, as Telegram users expect
        marker, language, body = fence
        attribute = f' class="language-{html.escape(language)}"' if language else ""
        out.append(f"<pre><code{attribute}>{html.escape(chr(10).join(body), quote=False)}</code></pre>")
    return "\n".join(out)


def to_plain(markdown: str) -> str:
    """The text without markup: the fallback when Telegram refuses the formatted message."""
    return html.unescape(re.sub(r"<[^>]+>", "", to_html(markdown)))
