"""Model Markdown as the HTML `main` put in a Matrix message's `formatted_body`.

`main` ran Python-Markdown 3.11 (`fenced_code`, `tables`, `nl2br`, `sane_lists`, raw HTML blocks
off) and then an allowlist sanitizer. This is a fresh converter with the same reading of the text:
blank lines split blocks; a block is, by the first rule that takes it, a list continuation, an
indented code block, a pipe table, a `#` heading (anywhere in the block), a setext heading, a
rule, an ordered or bulleted list (no mixing), a quote, a `[id]: url` link target, or a paragraph.
Inside a block the inline rules run in `main`'s order (code spans, backslash escapes, reference and
inline links, autolinks, raw HTML, entities, emphasis, line breaks); a span a rule finished is set
aside behind a key, so no later rule reads into it. The tree is written as HTML; the caller
sanitizes it. `tests/differential/test_platform_matrix_vs_main.py` holds it to `main`'s output.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, field

from hermes.gateway.platforms.matrix._emphasis import emphasis

TAB = 4
_KEY = re.compile("\x02(\\d+)\x03")
_FENCE = re.compile(
    r"(?P<fence>^(?:~{3,}|`{3,}))[ ]*(?:\{(?P<attrs>[^\n]*)\}|(?:\.?(?P<lang>[\w#.+-]*)[ ]*)?"
    r"(?:hl_lines=(?P<q>\"|')(?:.*?)(?P=q)[ ]*)?)\n(?P<code>.*?)(?<=\n)(?P=fence)[ ]*$", re.M | re.S)
_HEADING = re.compile(r"(?:^|\n)(?P<level>#{1,6})(?P<text>(?:\\.|[^\\])*?)#*(?:\n|$)")
_SETEXT = re.compile(r"^.*?\n(?:=+|-+)[ ]*(\n|$)", re.M)
_RULE = re.compile(r"^[ ]{0,3}(?=(?P<run>(-+[ ]{0,2}){3,}|(_+[ ]{0,2}){3,}|(\*+[ ]{0,2}){3,}))(?P=run)[ ]*$", re.M)
_REFERENCE = re.compile(
    r"^[ ]{0,3}\[([^\[\]]*)\]:[ ]*(?:\n[ ]*)?([^\s]+)[ ]*(?:\n[ ]*)?(([\"'])(.*)\4[ ]*|\((.*)\)[ ]*)?$", re.M)
_QUOTE = re.compile(r"(^|\n)[ ]{0,3}>[ ]?(.*)")
_INDENT = re.compile(rf"^(([ ]{{{TAB}}})+)")
_OL_START = re.compile(rf"^[ ]{{0,{TAB - 1}}}\d+\.[ ]+(.*)")
_UL_START = re.compile(rf"^[ ]{{0,{TAB - 1}}}[*+-][ ]+(.*)")
_OL_ITEM = re.compile(rf"^[ ]{{0,{TAB - 1}}}((\d+\.))[ ]+(.*)")
_UL_ITEM = re.compile(rf"^[ ]{{0,{TAB - 1}}}(([*+-]))[ ]+(.*)")
_NESTED_ITEM = re.compile(rf"^[ ]{{{TAB},{TAB * 2 - 1}}}((\d+\.)|[*+-])[ ]+.*")
_TABLE_END_PIPE = re.compile(r"(?<!\\)(?:\\\\)*\|$")
_CELL_TOKENS = re.compile(r"(?:(\\\\)|(\\`+)|(`+)|(\\\|)|(\|))")
_BLOCK_TAGS = frozenset({"address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
                         "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
                         "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section", "table", "ul",
                         "canvas", "colgroup", "dd", "body", "dt", "group", "html", "iframe", "li", "legend",
                         "math", "map", "noscript", "output", "object", "option", "progress", "script", "style",
                         "summary", "tbody", "td", "textarea", "tfoot", "th", "thead", "tr", "video"})


class _Atomic(str):
    """Text no inline rule may read (code)."""

    __slots__ = ()


@dataclass(slots=True)
class _Doc:
    """One conversion: the spans set aside (raw HTML, finished inline nodes) and the block state."""

    raw: list[str] = field(default_factory=list)
    nodes: list[ET.Element | str] = field(default_factory=list)
    state: list[str] = field(default_factory=list)
    references: dict[str, str] = field(default_factory=dict)

    def keep_raw(self, fragment: str) -> str:
        self.raw.append(fragment)
        return f"\x02R{len(self.raw) - 1}\x03"

    def keep(self, node: ET.Element | str) -> str:
        self.nodes.append(node)
        return f"\x02{len(self.nodes) - 1}\x03"


def to_html(text: str) -> str:
    """The HTML Python-Markdown made of *text* with `main`'s extensions (before sanitizing)."""
    if not text.strip():
        return ""
    doc = _Doc()
    source = text.replace("\x02", "").replace("\x03", "")
    source = source.replace("\r\n", "\n").replace("\r", "\n") + "\n\n"
    source = re.sub(r"(?<=\n) +\n", "\n", source.expandtabs(TAB))
    source = _fences(source, doc)
    root = ET.Element("div")
    _parse(root, source.split("\n\n"), doc)
    _inline_tree(root, doc)
    for pre in root.iter("pre"):
        if len(pre) and pre[0].tag == "code" and not len(pre[0]) and pre[0].text is not None:
            pre[0].text = _Atomic(pre[0].text.rstrip() + "\n")
    body = "".join(_serialize(child, doc) for child in root)
    if root.text:
        body = _escape(root.text) + body
    return _restore_raw(body.strip(), doc).strip()


# --- blocks ------------------------------------------------------------------------------------------


def _fences(text: str, doc: _Doc) -> str:
    at = 0
    while (m := _FENCE.search(text, at)) is not None:
        if m.group("attrs") is not None:
            lang = next((w[1:] for w in m.group("attrs").split() if w.startswith(".")), None)
        else:
            lang = m.group("lang") or None
        code = m.group("code").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        attr = f' class="language-{html.escape(lang, quote=True)}"' if lang else ""
        key = doc.keep_raw(f"<pre><code{attr}>{code}</code></pre>")
        text = f"{text[:m.start()]}\n{key}\n{text[m.end():]}"
        at = m.start() + 1 + len(key)
    return text


def _parse(parent: ET.Element, blocks: list[str], doc: _Doc) -> None:
    while blocks:
        for rule in _RULES:
            if rule(parent, blocks, doc) is not False:
                break


def _last(parent: ET.Element) -> ET.Element | None:
    return parent[-1] if len(parent) else None


def _empty(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    block = blocks[0]
    if block and not block.startswith("\n"):
        return False
    blocks.pop(0)
    filler = "\n\n"
    if block:
        filler = "\n"
        if block[1:]:
            blocks.insert(0, block[1:])
    sibling = _last(parent)
    if sibling is not None and sibling.tag == "pre" and len(sibling) and sibling[0].tag == "code":
        sibling[0].text = _Atomic(f"{sibling[0].text}{filler}")
    return True


def _list_indent(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    block = blocks[0]
    is_list_parent = parent.tag == "li" or (len(parent) and parent[-1].tag in ("ul", "ol"))
    if not block.startswith(" " * TAB) or (doc.state and doc.state[-1] == "detabbed") or not is_list_parent:
        return False
    blocks.pop(0)
    m = _INDENT.match(block)
    indent = len(m.group(1)) // TAB if m else 0
    level = 1 if doc.state and doc.state[-1] == "list" else 0
    sibling = parent
    while indent > level:
        child = _last(sibling)
        if child is None or child.tag not in ("ul", "ol", "li"):
            break
        if child.tag in ("ul", "ol"):
            level += 1
        sibling = child
    block = "\n".join(line[TAB * level:] if line.startswith(" " * TAB * level) else line
                      for line in block.split("\n"))
    doc.state.append("detabbed")
    if parent.tag == "li":
        target = parent[-1] if len(parent) and parent[-1].tag in ("ul", "ol") else parent
        _parse(target, [block], doc)
    elif sibling.tag == "li":
        _parse(sibling, [block], doc)
    elif len(sibling) and sibling[-1].tag == "li":
        _paragraph_first(sibling[-1])
        _parse(sibling[-1], block.split("\n\n"), doc)
    else:
        _parse(ET.SubElement(sibling, "li"), [block], doc)
    doc.state.pop()
    return True


def _paragraph_first(item: ET.Element) -> None:
    """A list item about to hold a second block wraps its loose text in a paragraph."""
    if item.text:
        p = ET.Element("p")
        p.text = item.text
        item.text = ""
        item.insert(0, p)


def _detab(text: str) -> tuple[str, str]:
    lines = text.split("\n")
    kept: list[str] = []
    for line in lines:
        if line.startswith(" " * TAB):
            kept.append(line[TAB:])
        elif not line.strip():
            kept.append("")
        else:
            break
    return "\n".join(kept), "\n".join(lines[len(kept):])


def _code(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    if not blocks[0].startswith(" " * TAB):
        return False
    block, rest = _detab(blocks.pop(0))
    escaped = block.rstrip().replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    sibling = _last(parent)
    if sibling is not None and sibling.tag == "pre" and len(sibling) and sibling[0].tag == "code":
        sibling[0].text = _Atomic(f"{sibling[0].text}\n{escaped}\n")
    else:
        ET.SubElement(ET.SubElement(parent, "pre"), "code").text = _Atomic(f"{escaped}\n")
    if rest:
        blocks.insert(0, rest)
    return True


def _table(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    rows = [row.strip(" ") for row in blocks[0].split("\n")]
    if len(rows) < 2:
        return False
    border = rows[0].startswith("|") or _TABLE_END_PIPE.search(rows[0]) is not None
    header = _cells(rows[0], border)
    is_table = len(header) > 1
    if not is_table and len(header) == 1 and border:
        is_table = all(r.startswith("|") or _TABLE_END_PIPE.search(r) is not None for r in rows[1:2])
    separator = _cells(rows[1], border) if is_table else []
    if not is_table or len(separator) != len(header) or not set("".join(separator)) <= set("|:- "):
        return False
    lines = blocks.pop(0).split("\n")
    table = ET.SubElement(parent, "table")
    _row(ET.SubElement(table, "thead"), "th", lines[0].strip(" "), len(separator), border)
    body = ET.SubElement(table, "tbody")
    if len(lines) < 3:
        tr = ET.SubElement(body, "tr")
        for _ in separator:
            ET.SubElement(tr, "td")
    for line in lines[2:]:
        _row(body, "td", line.strip(" "), len(separator), border)
    return True


def _row(parent: ET.Element, tag: str, line: str, count: int, border: bool) -> None:
    tr = ET.SubElement(parent, "tr")
    cells = _cells(line, border)
    for i in range(count):
        ET.SubElement(tr, tag).text = cells[i].strip(" ") if i < len(cells) else ""


def _cells(row: str, border: bool) -> list[str]:
    """A table row split at its pipes, not at a pipe inside a code span."""
    if border:
        row = _TABLE_END_PIPE.sub("", row[1:] if row.startswith("|") else row)
    ticks: list[tuple[int, int, int]] = []   # (start, end, escaped)
    pipes: list[int] = []
    for m in _CELL_TOKENS.finditer(row):
        if m.group(2):
            ticks.append((m.start(2), m.end(2) - 1, 1))
        elif m.group(3):
            ticks.append((m.start(3), m.end(3) - 1, 0))
        elif m.group(5):
            pipes.append(m.start(5))
    runs = [end - start + 1 - escaped for start, end, escaped in ticks]   # backticks in each run
    spans: list[tuple[int, int]] = []
    at = 0
    while at < len(ticks):
        want = runs[at] - ticks[at][2]   # an escaped opening run opens one backtick fewer
        match = next((i for i in range(at + 1, len(ticks)) if runs[i] == want), None) if want else None
        if match is None:
            at += 1
            continue
        spans.append((ticks[at][0], ticks[match][1]))
        at = match + 1
    out, start = [], 0
    for pipe in pipes:
        if any(a <= pipe <= b for a, b in spans):
            continue
        out.append(row[start:pipe])
        start = pipe + 1
    out.append(row[start:])
    return out


def _heading(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    m = _HEADING.search(blocks[0])
    if m is None:
        return False
    block = blocks.pop(0)
    before, after = block[:m.start()], block[m.end():]
    if before:
        _parse(parent, [before], doc)
    ET.SubElement(parent, f"h{len(m.group('level'))}").text = m.group("text").strip()
    if after:
        if doc.state and doc.state[-1] == "looselist":
            after = "\n".join(line[TAB:] if line.startswith(" " * TAB) else line for line in after.split("\n"))
        blocks.insert(0, after)
    return True


def _setext(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    if not _SETEXT.match(blocks[0]):
        return False
    lines = blocks.pop(0).split("\n")
    ET.SubElement(parent, "h1" if lines[1].startswith("=") else "h2").text = lines[0].strip()
    if len(lines) > 2:
        blocks.insert(0, "\n".join(lines[2:]))
    return True


def _rule(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    m = _RULE.search(blocks[0])
    if m is None:
        return False
    block = blocks.pop(0)
    before = block[:m.start()].rstrip("\n")
    if before:
        _parse(parent, [before], doc)
    ET.SubElement(parent, "hr")
    after = block[m.end():].lstrip("\n")
    if after:
        blocks.insert(0, after)
    return True


def _list(tag: str, start: re.Pattern[str], item: re.Pattern[str]) -> Callable[[ET.Element, list[str], _Doc], bool]:
    def rule(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
        if not start.match(blocks[0]):
            return False
        items = _items(blocks.pop(0), item)
        sibling = _last(parent)
        if sibling is not None and sibling.tag == tag:
            target = sibling
            _paragraph_first(target[-1])
            tail_of = _last(target[-1])
            if tail_of is not None and tail_of.tail:
                ET.SubElement(target[-1], "p").text = tail_of.tail.lstrip()
                tail_of.tail = ""
            li = ET.SubElement(target, "li")
            doc.state.append("looselist")
            _parse(li, [items.pop(0)], doc)
            doc.state.pop()
        elif parent.tag in ("ol", "ul"):
            target = parent
        else:
            target = ET.SubElement(parent, tag)
        doc.state.append("list")
        for text in items:
            if text.startswith(" " * TAB) and len(target):
                _parse(target[-1], [text], doc)
            else:
                _parse(ET.SubElement(target, "li"), [text], doc)
        doc.state.pop()
        return True

    return rule


def _items(block: str, item: re.Pattern[str]) -> list[str]:
    items: list[str] = []
    for line in block.split("\n"):
        m = item.match(line)
        if m:
            items.append(m.group(3))
        elif _NESTED_ITEM.match(line) and items:
            if items[-1].startswith(" " * TAB):
                items[-1] = f"{items[-1]}\n{line}"
            else:
                items.append(line)
        elif items:
            items[-1] = f"{items[-1]}\n{line}"
    return items


def _quote(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    m = _QUOTE.search(blocks[0])
    if m is None:
        return False
    block = blocks.pop(0)
    before = block[:m.start()]
    _parse(parent, [before], doc)
    lines = []
    for line in block[m.start():].split("\n"):
        q = _QUOTE.match(line)
        lines.append("" if line.strip() == ">" else q.group(2) if q else line)
    sibling = _last(parent)
    quote = sibling if sibling is not None and sibling.tag == "blockquote" else ET.SubElement(parent, "blockquote")
    doc.state.append("blockquote")
    _parse(quote, "\n".join(lines).split("\n\n"), doc)
    doc.state.pop()
    return True


def _reference(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    """A `[id]: url` line defines a link target and leaves the text around it."""
    block = blocks[0]
    m = _REFERENCE.search(block)
    if m is None:
        return False
    blocks.pop(0)
    doc.references[m.group(1).strip().lower()] = m.group(2).lstrip("<").rstrip(">")
    if block[m.end():].strip():
        blocks.insert(0, block[m.end():].lstrip("\n"))
    if block[:m.start()].strip():
        blocks.insert(0, block[:m.start()].rstrip("\n"))
    return True


def _paragraph(parent: ET.Element, blocks: list[str], doc: _Doc) -> bool:
    block = blocks.pop(0)
    if not block.strip():
        return True
    if doc.state and doc.state[-1] == "list":
        sibling = _last(parent)
        if sibling is not None:
            sibling.tail = f"{sibling.tail}\n{block}" if sibling.tail else f"\n{block}"
        else:
            parent.text = f"{parent.text}\n{block}" if parent.text else block.lstrip()
    else:
        ET.SubElement(parent, "p").text = block.lstrip()
    return True


_RULES: tuple[Callable[[ET.Element, list[str], _Doc], bool], ...] = (
    _empty, _list_indent, _code, _table, _heading, _setext, _rule,
    _list("ol", _OL_START, _OL_ITEM), _list("ul", _UL_START, _UL_ITEM), _quote, _reference, _paragraph)


# --- inline ------------------------------------------------------------------------------------------

_ESCAPABLE = frozenset("\\`*_{}[]()>#+-.!|")   # `|` joins with the tables extension
_AUTOLINK = re.compile(r"<((?:[Ff]|[Hh][Tt])[Tt][Pp][Ss]?://[^<>]*)>")
_AUTOMAIL = re.compile(r"<([^<> !]+@[^@<> ]+)>")
_RAW = re.compile(
    r"(<(\/?+[a-zA-Z][^\s\"'<>@]*+(?:\s+[^\s\"'=<>]++(?:\s*+=\s*+(?:\"[^\"]*+\"|'[^']*+'|[^\s\"'=<>]++))?+)*+"
    r"\s*+/?|!--(?:(?!<!--|-->).)*--|[?](?:(?!<[?]|[?]>).)*[?]|!\[CDATA\[(?:(?!<!\[CDATA\[|\]\]>).)*\]\])>)", re.S)
_ENTITY = re.compile(r"(&(?:\#[0-9]+|\#x[0-9a-fA-F]+|[a-zA-Z0-9]+);)")
_LINK_TARGET = re.compile(r"""\(\s*(?:(<[^<>]*>)\s*(?:('[^']*'|"[^"]*")\s*)?\))?""", re.S)

type _Found = tuple[ET.Element | str | None, int, int] | None
type _Rule = Callable[[str, int, _Doc], _Found]


def _inline_tree(root: ET.Element, doc: _Doc) -> None:
    for el in list(root.iter()):
        if el.text and not isinstance(el.text, _Atomic) and el is not root:
            el.text = _inline(el.text, doc, 0)
        if el.tail and el is not root:
            el.tail = _inline(el.tail, doc, 0)
    if root.text:
        root.text = _inline(root.text, doc, 0)


def _inline(text: str, doc: _Doc, first: int) -> str:
    """*text* with every inline rule from *first* on applied, finished spans behind keys."""
    index, at = first, 0
    while index < len(_INLINE):
        found = _INLINE[index](text, at, doc)
        if found is None:
            index, at = index + 1, 0
            continue
        node, start, end = found
        if node is None:
            at = end
            continue
        if isinstance(node, ET.Element) and not isinstance(node.text, _Atomic):
            for el in [node, *node]:
                if el.text and not isinstance(el.text, _Atomic):
                    el.text = _inline(el.text, doc, index + 1)
                if el.tail and el is not node:
                    el.tail = _inline(el.tail, doc, index)
        key = doc.keep(node)
        text = text[:start] + key + text[end:]
        at = start + len(key)
    return text


def _code_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _backtick(text: str, at: int, doc: _Doc) -> _Found:
    for m in _BACKTICK.finditer(text, at):
        if m.group(1):
            return "\\" * (len(m.group(1)) // 2), m.start(), m.end()
        span = _code_span(m.start(), text)
        if span is not None:
            start, end, stop = span
            el = ET.Element("code")
            el.text = _Atomic(_code_escape(_unkey(text[start:end], doc).strip()))
            return el, m.start(), stop
    return None


def _code_span(begin: int, text: str) -> tuple[int, int, int] | None:
    """The code between the backtick run at *begin* and its closing run: (start, end, stop). With
    no closing run of the same length, the longest later run closes it, as in Python-Markdown."""
    start = begin
    while start < len(text) and text[start] == "`":
        start += 1
    opening = start - begin
    longest, longest_end, i = 0, 0, start
    while i < len(text):
        run = 0
        while i < len(text) and text[i] == "`":
            run += 1
            i += 1
        if not run:
            i += 1
            continue
        if run == opening:
            return start, i - run, i
        if run > longest:
            longest, longest_end = run, i
    return (begin + longest, longest_end - longest, longest_end) if longest else None


def _escape_rule(text: str, at: int, doc: _Doc) -> _Found:
    m = _BACKSLASH.search(text, at)
    if m is None:
        return None
    return (m.group(1) if m.group(1) in _ESCAPABLE else None), m.start(), m.end()


def _link(text: str, at: int, doc: _Doc) -> _Found:
    for m in _LINK_OPEN.finditer(text, at):
        label, index, closed = _bracketed(text, m.end())
        target = _target(text, index, doc) if closed else None
        if target is None:
            continue
        el = ET.Element("a", {"href": target[0]})
        el.text = label
        return el, m.start(), target[1]
    return None


def _reference_link(text: str, at: int, doc: _Doc, *, short: bool = False) -> _Found:
    """`[text][id]` (or `[text][]`), or with *short* a bare `[text]`, naming a defined target."""
    for m in _LINK_OPEN.finditer(text, at):
        label, index, closed = _bracketed(text, m.end())
        if not closed:
            continue
        if short:
            ident, end = label.lower(), index
        else:
            named = _REFERENCE_ID.match(text, index)
            if named is None:
                continue
            ident, end = named.group(1).lower() or label.lower(), named.end()
        ident = re.sub(r"\s+", " ", ident)
        if ident not in doc.references:
            return None, m.start(), end
        el = ET.Element("a", {"href": doc.references[ident]})
        el.text = label
        return el, m.start(), end
    return None


def _bracketed(text: str, index: int) -> tuple[str, int, bool]:
    depth = 1
    for pos in range(index, len(text)):
        depth += {"]": -1, "[": 1}.get(text[pos], 0)
        if depth == 0:
            return text[index:pos], pos + 1, True
    return text[index:], len(text), False


def _target(text: str, index: int, doc: _Doc) -> tuple[str, int] | None:
    """`(url)`, `(<url>)` or `(url "title")` at *index*: the href and where the link ends."""
    m = _LINK_TARGET.match(text, index)
    if m is None:
        return None
    if m.group(1):
        return _unkey(m.group(1)[1:-1], doc).strip(), m.end()
    depth, quote = 1, None
    for pos in range(m.end(), len(text)):
        c = text[pos]
        if c in "\"'" and quote is None:
            quote = c
        elif c == quote:
            quote = None
        elif quote is None and c in "()":
            depth += 1 if c == "(" else -1
            if depth == 0:
                inner = text[m.end():pos]
                titled = _TITLED.match(inner)
                return _unkey((titled.group(1) if titled else inner), doc).strip(), pos + 1
    return None


def _unkey(text: str, doc: _Doc) -> str:
    """*text* with the spans set aside put back as plain text (a link's address, a code span)."""
    def plain(m: re.Match[str]) -> str:
        node = doc.nodes[int(m.group(1))]
        return node if isinstance(node, str) else "".join(node.itertext())

    return _KEY.sub(plain, text)


def _autolink(text: str, at: int, doc: _Doc) -> _Found:
    m = _AUTOLINK.search(text, at)
    if m is None:
        return None
    el = ET.Element("a", {"href": _unkey(m.group(1), doc)})
    el.text = _Atomic(_code_escape(_unkey(m.group(1), doc)))
    return el, m.start(), m.end()


def _automail(text: str, at: int, doc: _Doc) -> _Found:
    m = _AUTOMAIL.search(text, at)
    if m is None:
        return None
    address = _unkey(m.group(1), doc).removeprefix("mailto:")
    el = ET.Element("a", {"href": "mailto:" + address})
    el.text = _Atomic(_code_escape(address))
    return el, m.start(), m.end()


def _hard_break(text: str, at: int, doc: _Doc) -> _Found:
    pos = text.find("  \n", at)
    return (ET.Element("br"), pos, pos + 3) if pos >= 0 else None


def _raw(text: str, at: int, doc: _Doc) -> _Found:
    m = _RAW.search(text, at)
    return (doc.keep_raw(_unkey(m.group(1), doc)), m.start(), m.end()) if m else None


def _entity(text: str, at: int, doc: _Doc) -> _Found:
    m = _ENTITY.search(text, at)
    return (doc.keep_raw(m.group(1)), m.start(), m.end()) if m else None


def _newline(text: str, at: int, doc: _Doc) -> _Found:
    pos = text.find("\n", at)
    return (ET.Element("br"), pos, pos + 1) if pos >= 0 else None


def _emphasis(text: str, at: int, doc: _Doc) -> _Found:
    return emphasis(text, at)


def _short_reference(text: str, at: int, doc: _Doc) -> _Found:
    return _reference_link(text, at, doc, short=True)


_INLINE: tuple[_Rule, ...] = (_backtick, _escape_rule, _reference_link, _link, _short_reference, _autolink,
                              _automail, _hard_break, _raw, _entity,
                              _emphasis, _newline)


# --- writing ----------------------------------------------------------------------------------------


def _escape(text: str) -> str:
    return _BARE_AMP.sub("&amp;", text).replace("<", "&lt;").replace(">", "&gt;")


def _text(text: str, doc: _Doc) -> str:
    out: list[str] = []
    at = 0
    for m in _KEY.finditer(text):
        out.append(_escape(text[at:m.start()]))
        node = doc.nodes[int(m.group(1))]
        if isinstance(node, str):
            out.append(node if _RAW_KEY.fullmatch(node) else _escape(node))
        else:
            out.append(_serialize(node, doc))
        at = m.end()
    out.append(_escape(text[at:]))
    return "".join(out)


def _serialize(el: ET.Element, doc: _Doc) -> str:
    tag = el.tag
    tail = _text(el.tail, doc) if el.tail else ""
    if tag in ("br", "hr"):
        return f"<{tag} />\n{tail}"
    attrs = "".join(f' {k}="{_escape(v).replace(chr(34), "&quot;")}"' for k, v in el.attrib.items())
    inner = (el.text if isinstance(el.text, _Atomic) else _text(el.text, doc)) if el.text else ""
    inner += "".join(_serialize(child, doc) for child in el)
    if tag in _SPACED:
        return f"\n<{tag}{attrs}>{inner}</{tag}>\n{tail}"
    return f"<{tag}{attrs}>{inner}</{tag}>{tail}"


def _restore_raw(body: str, doc: _Doc) -> str:
    """Raw HTML back in place; alone in a paragraph, an inline fragment keeps the paragraph."""
    def put(m: re.Match[str]) -> str:
        index = int(m.group(1) or m.group(2))
        if index >= len(doc.raw):
            return m.group(0)
        fragment = doc.raw[index]
        name = _TAG_NAME.match(fragment)
        block = name is not None and (name.group(1)[0] in "!?@%" or name.group(1).lower() in _BLOCK_TAGS)
        return fragment if m.group(1) is None or block else f"<p>{fragment}</p>"

    return _RAW_SLOT.sub(put, body)


_BACKTICK = re.compile(r"(?:(?<!\\)((?:\\{2})+)(?=`+)|(?<!\\)`)")
_BACKSLASH = re.compile(r"\\(.)", re.S)
_LINK_OPEN = re.compile(r"(?<!\!)\[")
_REFERENCE_ID = re.compile(r"\s?\[([^\]]*)\]", re.S)
_TITLED = re.compile(r"^(.*?)\s+([\"']).*\2\s*$", re.S)
_BARE_AMP = re.compile(r"&(?!(?:\#[0-9]+|\#x[0-9a-f]+|[0-9a-z]+);)", re.I)
_RAW_KEY = re.compile("\x02R\\d+\x03")
_RAW_SLOT = re.compile("<p>\x02R(\\d+)\x03</p>|\x02R(\\d+)\x03")
_TAG_NAME = re.compile(r"^</?([^ >]+)")
_SPACED = frozenset({"p", "pre", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "ul", "ol", "li",
                     "thead", "tbody", "tr"})
