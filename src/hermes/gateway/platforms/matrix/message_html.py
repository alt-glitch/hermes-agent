"""The content of a Matrix text message as `main` built it: `body`, mentions and `formatted_body`.

`body` is the model's Markdown with images reduced to their address (the file itself goes out
separately). `m.mentions` lists every `@user:server` outside code and links (and `@room` only
where the profile allows waking a room). `formatted_body` is the Markdown as HTML (Python-Markdown, as `main`)
after three steps `main` took: mentions become `matrix.to` links, `$tex$` becomes Element's
`data-mx-maths` markup, and script, style, event handlers and script URLs are cut before the
conversion; the HTML then passes an allowlist of tags and attributes. It is left out when it says
nothing the body does not, or when the content would pass the 45,000-byte budget an event keeps
below the homeserver's 64 KiB cap.
"""

import html
import json
import re
from html.parser import HTMLParser
from typing import Any

CONTENT_BUDGET = 45_000
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
_MENTION = re.compile(r"(?<![\w/])(@[0-9A-Za-z._=/-]+:[0-9A-Za-z.-]+(?::\d+)?)")
_ROOM = re.compile(r"(?<![\w/])@room(?![\w:.-])")
# Spans where an `@user:server` stays literal, set aside in this order (a fence first, so a backtick
# inside it cannot start an inline span).
_LITERALS = (re.compile(r"```[\s\S]*?```"), re.compile(r"`[^`\n]+`"), re.compile(r"\[[^\]]+\]\([^)]+\)"))
_SCRIPT = re.compile(r"(?is)<\s*(script|style)\b[^>]*>.*?<\s*/\s*\1\s*>")
_HANDLER = re.compile(r"""(?is)\s+on[a-z0-9_-]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""")
_SCRIPT_URL = re.compile(
    r"""(?is)\s+(href|src)\s*=\s*("[^"]*(?:javascript|data|vbscript):[^"]*"|'[^']*(?:javascript|data|vbscript):[^']*'"""
    r"""|[^\s>]*(?:javascript|data|vbscript):[^\s>]*)""")
_TEX_DISPLAY = re.compile(r"\$\$([^\n$]+?)\$\$")
_TEX_INLINE = re.compile(r"(?<![\\$\w])\$([^\n$]+?)\$(?!\w)")
# A token, also with its head cut off: a code span whose closing run is longer than its opening
# one starts that many characters late (Python-Markdown's rule), and `main` then showed the rest
# of the token as text (`` `$x$`` `` read `ERMESTEXINLINE0HERMESTEXEND`, GD-02).
_TEX_TOKEN = re.compile(r"(?:H?E?R?M?E?S?TEX|E?X)?(?:DISPLAY|INLINE)(\d+)HERMESTEXEND")
_ALLOWED = frozenset({"a", "b", "blockquote", "br", "code", "del", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr",
                      "i", "li", "ol", "p", "pre", "s", "strike", "strong", "table", "tbody", "td", "th", "thead",
                      "tr", "ul"})
_VOID = frozenset({"br", "hr"})
_LANGUAGE = re.compile(r"language-[A-Za-z0-9_+.-]{1,64}")
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*):")


def body_of(text: str) -> str:
    """The plain `body`: images as their address."""
    return _IMAGE.sub(r"\2", text)


def content(text: str, *, room_mentions: bool = False, msgtype: str = "m.text") -> dict[str, Any]:
    """The `m.room.message` content for the model's *text*."""
    body = body_of(text)
    out: dict[str, Any] = {"msgtype": msgtype, "body": body}
    literal = _hide_literals(body)[0]
    users = list(dict.fromkeys(m.group(1) for m in _MENTION.finditer(literal)))
    if users:
        out["m.mentions"] = {"user_ids": users}
    if room_mentions and _ROOM.search(literal):
        out.setdefault("m.mentions", {})["room"] = True
    formatted = formatted_body(body)
    if formatted and formatted != body:
        out["format"] = "org.matrix.custom.html"
        out["formatted_body"] = formatted
        if size(out) > CONTENT_BUDGET:   # escape-heavy text can outgrow the event as HTML
            del out["format"], out["formatted_body"]
    return out


def size(content: dict[str, Any]) -> int:
    """Bytes of *content* as the homeserver counts them (canonical JSON, UTF-8)."""
    return len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode())


def formatted_body(body: str) -> str:
    """The sanitized HTML of *body*, mention links and maths included."""
    text = _link_mentions(body)
    text = _SCRIPT_URL.sub("", _HANDLER.sub("", _SCRIPT.sub("", text)))
    text, maths = _tex_tokens(text)
    converted = to_html(text)
    if converted.count("<p>") == 1:
        converted = converted.replace("<p>", "").replace("</p>", "")
    return sanitize(converted, maths)


def to_html(text: str) -> str:
    """*text* as Python-Markdown makes it HTML with `main`'s extensions and raw HTML blocks off (before
    sanitizing). Imported here: only a Matrix message with text pays for it."""
    import markdown

    converter = markdown.Markdown(extensions=["fenced_code", "tables", "nl2br", "sane_lists"])
    if "html_block" in converter.preprocessors:
        converter.preprocessors.deregister("html_block")
    return converter.convert(text)


def _hide_literals(text: str) -> tuple[str, list[str], str]:
    """*text* with its literal spans set aside behind keys, the spans, and the key mark (a
    private-use character the text does not hold, so no input can forge a key)."""
    present = set(text)
    mark = next(chr(c) for c in range(0xE000, 0xF900) if chr(c) not in present)
    kept: list[str] = []

    def keep(m: re.Match[str]) -> str:
        kept.append(m.group(0))
        return f"{mark}{len(kept) - 1}{mark}"

    for pattern in _LITERALS:
        text = pattern.sub(keep, text)
    return text, kept, mark


def _link_mentions(text: str) -> str:
    """Every `@user:server` outside code and links as a `matrix.to` Markdown link."""
    hidden, kept, mark = _hide_literals(text)
    linked = _MENTION.sub(lambda m: f"[{m.group(1)}](https://matrix.to/#/{m.group(1)})", hidden)
    # Latest first: a span set aside later can hold the key of an earlier one (a fence inside an
    # inline code span); `main` restored oldest first and showed that key as text (GD-02).
    for index in reversed(range(len(kept))):
        linked = linked.replace(f"{mark}{index}{mark}", kept[index])
    return linked


def _tex_tokens(text: str) -> tuple[str, list[tuple[str, str]]]:
    """`$$tex$$` and `$tex$` as letter tokens Markdown passes through untouched."""
    if "$" not in text:
        return text, []
    # Numbers a token in the text already uses stay free (a reply quoting a token, GD-02): those
    # slots hold ("", "") and their tokens stay text.
    taken = [int(m.group(1)) for m in _TEX_TOKEN.finditer(text)]
    maths: list[tuple[str, str]] = [("", "")] * (max(taken) + 1 if taken else 0)

    def token(kind: str, tag: str) -> Any:
        def put(m: re.Match[str]) -> str:
            if _TEX_TOKEN.search(m.group(1)):
                # `$a $$b$$ c$`: an inline pair around display maths would wrap its token, which
                # `main` then showed as text (GD-02); the dollars stay as written.
                return m.group(0)
            maths.append((tag, m.group(1).strip()))
            return f"HERMESTEX{kind}{len(maths) - 1}HERMESTEXEND"
        return put

    text = _TEX_DISPLAY.sub(token("DISPLAY", "div"), text)
    return _TEX_INLINE.sub(token("INLINE", "span"), text), maths


def sanitize(markup: str, maths: list[tuple[str, str]] | None = None) -> str:
    """Only Matrix's safe tags and attributes; maths tokens become `data-mx-maths` in text and
    their `$source$` in an attribute (markup there would break out of the quoted value)."""
    cleaner = _Allowlist(maths or [])
    try:
        cleaner.feed(markup)
        cleaner.close()
    except Exception:
        return html.escape(markup)
    return "".join(cleaner.parts)


class _Allowlist(HTMLParser):
    def __init__(self, maths: list[tuple[str, str]]) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.hidden = 0
        self.maths = maths

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in ("script", "style"):
            self.hidden += 1
        elif not self.hidden and tag in _ALLOWED:
            self.parts.append(f"<{tag}>" if tag in _VOID else f"<{tag}{self._attrs(tag, attrs)}>")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("script", "style") and self.hidden:
            self.hidden -= 1
        elif not self.hidden and tag in _ALLOWED and tag not in _VOID:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(_TEX_TOKEN.sub(self._maths, html.escape(data)))

    def handle_entityref(self, name: str) -> None:
        if not self.hidden:
            self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self.hidden:
            self.parts.append(f"&#{name};")

    def _maths(self, m: re.Match[str]) -> str:
        index = int(m.group(1))
        if index >= len(self.maths) or not self.maths[index][0]:
            return m.group(0)
        tag, tex = self.maths[index]
        escaped = html.escape(tex, quote=True)
        return f'<{tag} data-mx-maths="{escaped}">{escaped}</{tag}>'

    def _source(self, m: re.Match[str]) -> str:
        index = int(m.group(1))
        if index >= len(self.maths) or not self.maths[index][0]:
            return m.group(0)
        tag, tex = self.maths[index]
        return f"$${tex}$$" if tag == "div" else f"${tex}$"

    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        kept = []
        for key, value in attrs:
            name, raw = (key or "").lower(), _TEX_TOKEN.sub(self._source, value or "")
            if tag == "a" and name == "href":
                href = re.sub(r"[\x00-\x1f\x7f]+", "", raw).strip()
                scheme = _SCHEME.match(href)
                if href and (scheme is None or scheme.group(1).lower() in ("http", "https", "matrix", "mailto")):
                    kept.append(f' href="{html.escape(href, quote=True)}"')
            elif tag == "code" and name == "class" and _LANGUAGE.fullmatch(raw):
                kept.append(f' class="{html.escape(raw, quote=True)}"')
        return "".join(kept)
