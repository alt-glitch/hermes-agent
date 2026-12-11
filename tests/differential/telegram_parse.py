"""What a Telegram user sees for a text sent with `parse_mode=MarkdownV2` or `parse_mode=HTML`.

The Bot API parses the text with TDLib (`td/telegram/MessageEntity.cpp`: `parse_markdown_v2`,
`parse_html`, then `fix_formatted_text`) into a plain string and a list of entities. Two sends look
the same to the user exactly when they come out as the same string and the same entities, so the
differential test compares these. The functions here follow TDLib's rules step by step (a copy of
the source read for this is kept under `_refs/tmp/gateway/tgfmt/dl/`), on Python strings with
offsets and lengths in UTF-16 code units as the Bot API reports them.

A text Telegram refuses (an unescaped reserved character, an unclosed entity, an unknown tag) is a
`Rejected`, with TDLib's reason. Entities Telegram finds on its own (bare URLs, mentions, hashtags)
are left out: they depend only on the plain text and the entities here, so equal inputs get equal
ones.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass
from typing import Final

BOLD, ITALIC, UNDERLINE, STRIKE, SPOILER = "bold", "italic", "underline", "strikethrough", "spoiler"
CODE, PRE, TEXT_LINK = "code", "pre", "text_link"
QUOTE, EXPANDABLE = "blockquote", "expandable_blockquote"
SPLITTABLE: Final = (BOLD, ITALIC, UNDERLINE, STRIKE, SPOILER)
PRE_KINDS: Final = (CODE, PRE)
QUOTES: Final = (QUOTE, EXPANDABLE)
# TDLib's `get_type_priority`: the tie-break of its entity order at one offset and length.
_PRIORITY: Final = {QUOTE: 0, EXPANDABLE: 0, PRE: 10, CODE: 20, TEXT_LINK: 49, BOLD: 90, ITALIC: 91,
                    UNDERLINE: 92, STRIKE: 93, SPOILER: 94}
_SPACE: Final = " \t\r\n\0\v\f"


@dataclass(frozen=True, order=True)
class Entity:
    offset: int
    length: int
    kind: str
    extra: str = ""   # the URL of a text_link, the language of a pre

    def end(self) -> int:
        return self.offset + self.length


@dataclass(frozen=True)
class Rendered:
    text: str
    entities: tuple[Entity, ...]


@dataclass(frozen=True)
class Rejected:
    reason: str


def _units(char: str) -> int:
    return 2 if ord(char) > 0xFFFF else 1


def _key(entity: Entity) -> tuple[int, int, int]:
    return entity.offset, -entity.length, _PRIORITY[entity.kind]


def checked_link(url: str) -> str:
    """TDLib's `LinkManager::get_checked_link` for the links a bot sends: the normalized URL, or ""
    when Telegram would drop the link and keep only its text."""
    lowered = url.lower()
    if lowered.startswith("tg:"):
        rest = url[3:].removeprefix("//")
        host = re.split(r"[/?#]", rest)[0]
        query = rest[len(host):]
        query = query if query.startswith("/") else "/" + query
        if not host or not re.fullmatch(r"[A-Za-z0-9_-]+", host):
            return ""
        return f"tg://{host.lower()}{query[1:] if query.startswith('/?') else query}"
    scheme = re.match(r"([^:/?#@\[\]]*)://", url)
    protocol = "http"
    if scheme:
        if scheme[1].lower() not in ("http", "https"):
            return ""
        protocol, url = scheme[1].lower(), url[scheme.end():]
    authority = re.split(r"[/?#]", url)[0]
    query = url[len(authority):].rstrip(_SPACE) or "/"
    port = re.search(r":([^:\]@]*)$", authority)
    if port:
        digits = port[1].lstrip("0") or "0"
        if not digits.isdigit() or not 0 < int(digits) <= 65535:
            return ""
        authority = authority[:port.start()]
    userinfo, _, host = authority.rpartition("@")
    allowed = re.compile(r"(?:[A-Za-z0-9.\-_!$,~*'();&+=:]|%[0-9A-Fa-f]{2}|[^\x00-\x7f])*")
    if not host or host == "." or "." not in host or ":" in host or not allowed.fullmatch(host):
        return ""
    if not allowed.fullmatch(userinfo):
        return ""
    query = re.sub(r"[\x00-\x20]", lambda m: f"%{ord(m[0]):02X}", query)
    return f"{protocol}://{userinfo + '@' if userinfo else ''}{host.lower()}{port[0] if port else ''}" + (
        query if query.startswith("/") else "/" + query)


class _MarkdownV2:
    """`parse_markdown_v2`, one character at a time, keeping TDLib's state names."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.out: list[str] = []
        self.utf16 = 0
        self.entities: list[Entity] = []
        self.nested: list[tuple[str, str, int, int, int]] = []  # kind, argument, utf16, index, out position
        self.have_quote = False
        self.can_quote = True

    def at(self, index: int) -> str:
        return self.text[index] if index < len(self.text) else "\0"

    def emit(self, char: str) -> None:
        self.out.append(char)
        self.utf16 += _units(char)

    def run(self) -> Rendered | Rejected:
        i = 0
        while i < len(self.text):
            step = self.step(i)
            if isinstance(step, Rejected):
                return step
            i = step + 1
        return self.finish()

    def step(self, i: int) -> int | Rejected:
        c = self.text[i]
        if c == "\\" and 0 < ord(self.at(i + 1)) <= 126:
            self.emit(self.text[i + 1])
            if self.text[i + 1] != "\r":
                self.can_quote = self.text[i + 1] == "\n"
            return i + 1
        reserved = "`" if self.nested and self.nested[-1][0] in (CODE, PRE) else "_*[]()~`>#+-=|{}.!\n"
        if c not in reserved:
            self.emit(c)
            if c != "\r":
                self.can_quote = False
            return i
        if self.ends_entity(i, c):
            return self.close(i, c)
        return self.open(i, c)

    def ends_entity(self, i: int, c: str) -> bool:
        if not self.nested:
            return False
        if self.have_quote and c == "\n" and (i + 1 == len(self.text) or self.text[i + 1] != ">"):
            return True
        kind = self.nested[-1][0]
        nxt = self.at(i + 1)
        return {BOLD: c == "*", ITALIC: c == "_" and nxt != "_", CODE: c == "`",
                PRE: c == "`" and nxt == "`" and self.at(i + 2) == "`", TEXT_LINK: c == "]",
                UNDERLINE: c == "_" and nxt == "_", STRIKE: c == "~", SPOILER: c == "|" and nxt == "|",
                QUOTE: False}.get(kind, False)

    def open(self, i: int, c: str) -> int | Rejected:
        start, argument, kind = i, "", ""
        nxt = self.at(i + 1)
        if c == "_":
            kind, i = (UNDERLINE, i + 1) if nxt == "_" else (ITALIC, i)
        elif c in "*~[":
            kind = {"*": BOLD, "~": STRIKE, "[": TEXT_LINK}[c]
        elif c == "|" and nxt == "|":
            kind, i = SPOILER, i + 1
        elif c == "`" and nxt == "`" and self.at(i + 2) == "`":
            kind, argument, i = PRE, *self.pre_language(i + 3)
        elif c == "`":
            kind = CODE
        elif c == "\n":
            self.emit("\n")
            self.can_quote = True
            return i
        elif c == ">" and self.can_quote:
            if self.have_quote:
                return i
            kind, self.have_quote = QUOTE, True
        else:
            return Rejected(f"Character '{c}' is reserved and must be escaped with the preceding '\\'")
        self.nested.append((kind, argument, self.utf16, start, len(self.out)))
        return i

    def pre_language(self, i: int) -> tuple[str, int]:
        end = i
        while end < len(self.text) and self.text[end] not in _SPACE and self.text[end] != "`":
            end += 1
        argument = ""
        if i != end and end < len(self.text) and self.text[end] != "`":
            argument, i = self.text[i:end], end
        if self.at(i) in "\r\n":
            i += 2 if self.at(i + 1) in "\r\n" and self.text[i] != self.at(i + 1) else 1
        return argument, i - 1

    def close(self, i: int, c: str) -> int | Rejected:
        kind, argument, offset, start, begin = self.nested[-1]
        if c == "\n" and kind != QUOTE:
            if kind != SPOILER or start != i - 2:
                return Rejected(f"Can't find end of {kind} entity at byte offset {start}")
            self.nested.pop()
            kind, argument, offset, start, begin = self.nested[-1]
            if kind != QUOTE:
                return Rejected(f"Can't find end of {kind} entity at byte offset {start}")
            kind = EXPANDABLE
        skip = self.utf16 == offset
        if kind in (UNDERLINE, SPOILER):
            i += 1
        elif kind == PRE:
            i += 2
        elif kind == TEXT_LINK:
            url, i = self.link_target(i, begin)
            if url is None:
                return Rejected(f"Can't find end of a URL at byte offset {i}")
            argument = checked_link(url)
            skip = skip or not argument
        elif kind in QUOTES:
            self.have_quote, self.can_quote, skip = False, True, False
            self.emit(self.text[i])
        if not skip:
            self.entities.append(Entity(offset, self.utf16 - offset, kind, argument))
        self.nested.pop()
        return i

    def link_target(self, i: int, begin: int) -> tuple[str | None, int]:
        if self.at(i + 1) != "(":
            return "".join(self.out[begin:]), i
        i += 2
        url: list[str] = []
        while i < len(self.text) and self.text[i] != ")":
            if self.text[i] == "\\" and 0 < ord(self.at(i + 1)) <= 126:
                url.append(self.text[i + 1])
                i += 2
                continue
            url.append(self.text[i])
            i += 1
        return ("".join(url) if i < len(self.text) else None), i

    def finish(self) -> Rendered | Rejected:
        if self.have_quote:
            kind = QUOTE
            if self.nested[-1][0] == SPOILER and self.nested[-1][3] == len(self.text) - 2:
                self.nested.pop()
                kind = EXPANDABLE
            if self.nested[-1][0] == QUOTE:
                offset = self.nested.pop()[2]
                if self.utf16 != offset:
                    self.entities.append(Entity(offset, self.utf16 - offset, kind))
        if self.nested:
            kind, _, _, start, _ = self.nested[-1]
            return Rejected(f"Can't find end of {kind} entity at byte offset {start}")
        return Rendered("".join(self.out), tuple(sorted(self.entities, key=_key)))


def parse_markdown_v2(text: str) -> Rendered | Rejected:
    """TDLib's `parse_markdown_v2`: the text and entities before `fix_formatted_text`."""
    return _MarkdownV2(text).run()


_HTML_TAGS: Final = {"a": TEXT_LINK, "b": BOLD, "strong": BOLD, "i": ITALIC, "em": ITALIC, "s": STRIKE,
                     "strike": STRIKE, "del": STRIKE, "u": UNDERLINE, "ins": UNDERLINE, "tg-spoiler": SPOILER,
                     "span": SPOILER, "pre": PRE, "code": CODE, "blockquote": QUOTE, "tg-emoji": "",
                     "tg-time": ""}
_NAMED: Final = {"lt": "<", "gt": ">", "amp": "&", "quot": '"'}


def _html_entity(text: str, pos: int) -> tuple[str, int] | None:
    """`decode_html_entity`: the character and the position after the reference, or None when the
    `&` is a literal one."""
    numeric = re.match(r"&#([xX][0-9A-Fa-f]*|[0-9]*)", text[pos:])
    if numeric:
        body = numeric[1]
        value = int(body[1:] or "0", 16) if body[:1] in "xX" and body else int(body or "0")
        end = pos + numeric.end()
        if value == 0 or value >= 0x10FFFF or end - pos >= 10:
            return None
        char = chr(value)
    else:
        named = re.match(r"&([A-Za-z]*)", text[pos:])
        assert named is not None
        if named[1] not in _NAMED:
            return None
        char, end = _NAMED[named[1]], pos + named.end()
    return char, end + 1 if text[end:end + 1] == ";" else end


def _html_tag(text: str, i: int) -> tuple[str, str, int] | Rejected:
    """A start tag at `text[i] == "<"`: its name, its argument (href, language, expandable) and the
    index of its `>`."""
    begin = i
    i += 1
    while i < len(text) and text[i] not in _SPACE and text[i] != ">":
        i += 1
    if i >= len(text):
        return Rejected(f"Unclosed start tag at byte offset {begin}")
    name, argument = text[begin + 1:i].lower(), ""
    if name not in _HTML_TAGS:
        return Rejected(f'Unsupported start tag "{name}" at byte offset {begin}')
    attribute = re.compile(r"""\s*(?:(?P<end>>)|(?P<name>[^\s=>/"']+)\s*(?:=\s*(?:"(?P<dq>[^"]*)"?|'(?P<sq>[^']*)'?"""
                           r"""|(?P<token>[A-Za-z0-9.-]*)(?=[\s>]))?)?)""")
    while True:
        match = attribute.match(text, i)
        if match is None or (match.end() >= len(text) and not match["end"]):
            return Rejected(f'Unclosed start tag "{name}" at byte offset {begin}')
        if match["end"]:
            break
        if not match["name"]:
            return Rejected(f'Empty attribute name in the tag "{name}" at byte offset {begin}')
        value = match["dq"] if match["dq"] is not None else match["sq"] if match["sq"] is not None else (
            (match["token"] or "").lower())
        value = re.sub(r"&[#A-Za-z][0-9A-Za-z]*;?", lambda m: (_html_entity(m[0], 0) or (m[0], 0))[0], value)
        key = (name, match["name"])
        if key == ("a", "href"):
            argument = value
        elif key == ("code", "class") and value.startswith("language-"):
            argument = value[9:]
        elif key == ("span", "class") and value.startswith("tg-"):
            argument = value[3:]
        elif key == ("blockquote", "expandable"):
            argument = "1"
        i = match.end()
    if name == "span" and argument != "spoiler":
        return Rejected(f'Tag "span" must have class "tg-spoiler" at byte offset {begin}')
    return name, argument, i


def parse_html(text: str) -> Rendered | Rejected:
    """TDLib's `parse_html`: the text and entities before `fix_formatted_text`."""
    out: list[str] = []
    utf16, i = 0, 0
    entities: list[Entity] = []
    nested: list[tuple[str, str, int, int]] = []   # tag, argument, utf16 offset, out position
    while i < len(text):
        c = text[i]
        if c == "&" and (decoded := _html_entity(text, i)) is not None:
            out.append(decoded[0])
            utf16 += _units(decoded[0])
            i = decoded[1]
            continue
        if c != "<":
            out.append(c)
            utf16 += _units(c)
            i += 1
            continue
        if text[i + 1:i + 2] != "/":
            tag = _html_tag(text, i)
            if isinstance(tag, Rejected):
                return tag
            nested.append((tag[0], tag[1], utf16, len(out)))
            i = tag[2] + 1
            continue
        closing = re.match(r"</([^\s>]*)\s*(>)?", text[i:])
        assert closing is not None
        if not nested:
            return Rejected(f"Unexpected end tag at byte offset {i}")
        if not closing[2]:
            return Rejected(f"Unclosed end tag at byte offset {i}")
        name, argument, offset, begin = nested.pop()
        if closing[1] and closing[1].lower() != name:
            return Rejected(f'Unmatched end tag at byte offset {i}, expected "</{name}>", found "</{closing[1]}>"')
        if utf16 > offset:
            _html_entity_for(entities, name, argument, Entity(offset, utf16 - offset, ""), "".join(out[begin:]))
        i += closing.end()
    if nested:
        return Rejected(f'Can\'t find end tag corresponding to start tag "{nested[-1][0]}"')
    entities = [Entity(e.offset, e.length, e.kind, "") if e.kind == CODE else e for e in entities]
    return Rendered("".join(out), tuple(sorted(entities, key=_key)))


def _html_entity_for(entities: list[Entity], name: str, argument: str, span: Entity, inner: str) -> None:
    """The entity a closed tag adds; `<pre><code class="language-x">` makes one pre with a language."""
    last = entities[-1] if entities else None
    same = last is not None and (last.offset, last.length) == (span.offset, span.length)
    kind = _HTML_TAGS[name]
    if name == "a":
        url = checked_link(argument or inner)
        if url:
            entities.append(Entity(span.offset, span.length, TEXT_LINK, url))
    elif name == "pre" and same and last is not None and last.kind == CODE and last.extra:
        entities[-1] = Entity(span.offset, span.length, PRE, last.extra)
    elif name == "code" and same and last is not None and last.kind == PRE and argument:
        entities[-1] = Entity(span.offset, span.length, PRE, argument)
    elif name == "blockquote":
        entities.append(Entity(span.offset, span.length, EXPANDABLE if argument else QUOTE))
    elif kind:
        entities.append(Entity(span.offset, span.length, kind, argument if name == "code" else ""))


def _remove_intersecting(entities: list[Entity]) -> list[Entity]:
    kept: list[Entity] = []
    end = 0
    for entity in entities:
        if entity.offset >= end:
            kept.append(entity)
            end = entity.end()
    return kept


def _outside_quotes(entities: list[Entity], quotes: list[Entity]) -> list[Entity]:
    """`remove_entities_intersecting_blockquote`: an entity may sit inside a quote, never across one."""
    return [e for e in entities if not any(
        q.offset < e.end() and e.offset < q.end() and (q.end() < e.end() or e.offset < q.offset) for q in quotes)]


def _split(splittable: list[Entity], others: list[Entity]) -> list[Entity]:
    """`split_entities`: each style becomes the maximal runs it covers, cut at every edge of a code,
    pre, link or quote entity, and dropped inside code and pre."""
    cuts = sorted({edge for other in others for edge in (other.offset, other.end())})
    hidden = [(o.offset, o.end()) for o in others if o.kind in PRE_KINDS]
    result: list[Entity] = []
    for kind in SPLITTABLE:
        runs: list[list[int]] = []
        for entity in sorted(e for e in splittable if e.kind == kind):
            if runs and entity.offset <= runs[-1][1]:
                runs[-1][1] = max(runs[-1][1], entity.end())
            else:
                runs.append([entity.offset, entity.end()])
        for start, end in runs:
            edges = [start, *(cut for cut in cuts if start < cut < end), end]
            for left, right in itertools.pairwise(edges):
                if not any(a <= left and right <= b for a, b in hidden):
                    result.append(Entity(left, right - left, kind))
    return result


def _fix_entities(entities: list[Entity]) -> list[Entity]:
    entities = sorted(entities, key=_key)
    splittable = [e for e in entities if e.kind in SPLITTABLE]
    quotes = _remove_intersecting([e for e in entities if e.kind in QUOTES])
    continuous = _outside_quotes(_remove_intersecting(
        [e for e in entities if e.kind not in SPLITTABLE and e.kind not in QUOTES]), quotes)
    others = sorted(continuous + quotes, key=_key)
    return sorted(_split(splittable, others) + others, key=_key)


_REMOVED: Final = re.compile("[\\r\\u2028-\\u202e\\u0333\\u033f\\u030a]")
_BLANKED: Final = re.compile("[\x00-\x09\x0b\x0c\x0e-\x1f]")


def _clean(text: str, entities: list[Entity]) -> tuple[str, list[Entity]]:
    """`clean_input_string_with_entities`: control characters become spaces; `\\r`, the bidi and
    line-separator marks and three combining marks are removed, and entities shrink over them."""
    text = _BLANKED.sub(" ", text)
    for match in reversed(list(_REMOVED.finditer(text))):
        at = sum(_units(ch) for ch in text[:match.start()])
        entities = [Entity(e.offset - (e.offset > at), e.length - (e.offset <= at < e.end()), e.kind, e.extra)
                    for e in entities]
        text = text[:match.start()] + text[match.end():]
    return text, entities


def fix_formatted_text(parsed: Rendered) -> Rendered | Rejected:
    """TDLib's `fix_formatted_text` as a bot's message goes through it: entities made consistent,
    the text cleaned and trimmed of spaces and newlines at both ends."""
    entities = [e for e in parsed.entities if e.length > 0 and not (e.kind == TEXT_LINK and not e.extra)]
    text, entities = _clean(parsed.text, _fix_entities(entities))
    entities = [e for e in entities if e.length > 0]
    stripped = text.rstrip(" \n")
    if not stripped:
        return Rejected("Text must be non-empty")
    entities = _fix_entities(entities)
    last = sum(_units(ch) for ch in stripped)
    entities = [Entity(e.offset, min(e.length, last - e.offset), e.kind, e.extra) for e in entities if e.offset < last]
    first = entities[0].offset if entities else len(stripped)
    lead = 0
    while lead < first and stripped[lead] in " \n":
        lead += 1
    shifted = [Entity(e.offset - lead, e.length, e.kind, e.extra) for e in entities]
    return Rendered(stripped[lead:], tuple(sorted(shifted, key=_key)))


def render(text: str, parse_mode: str | None) -> Rendered | Rejected:
    """What a user is shown for `sendMessage(text, parse_mode)`, or why Telegram refused it."""
    parsed = parse_markdown_v2(text) if parse_mode == "MarkdownV2" else parse_html(text) if parse_mode == "HTML" \
        else Rendered(text, ())
    return parsed if isinstance(parsed, Rejected) else fix_formatted_text(parsed)


def describe(shown: Rendered | Rejected) -> str:
    """A reviewable picture of a rendering: the text, then each entity with the text it covers."""
    if isinstance(shown, Rejected):
        return f"REJECTED: {shown.reason}"
    encoded = shown.text.encode("utf-16-le")
    lines = [repr(shown.text)]
    for e in shown.entities:
        covered = encoded[2 * e.offset:2 * e.end()].decode("utf-16-le", "replace")
        lines.append(f"  {e.kind}{'(' + e.extra + ')' if e.extra else ''} @{e.offset}+{e.length} {covered!r}")
    return "\n".join(lines)
