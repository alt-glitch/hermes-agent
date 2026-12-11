"""Model Markdown as Telegram HTML (`parse_mode=HTML`), shown the way `main`'s MarkdownV2 showed it.

`main` turned a reply into MarkdownV2. Telegram parses either parse mode into a plain text and a list
of entities, and that is all a user sees; this module writes the HTML that parses to what `main`'s
MarkdownV2 parsed to (`tests/differential/test_gateway_telegram_render_vs_main.py` compares the two
on a corpus of replies). HTML because nothing in it can make Telegram refuse the message: all text
is escaped, every tag closes where it opened, so the plain-text fallback is never needed (GD-02).

The rules, in the order they apply:
- outside code, LaTeX symbol macros become Unicode (`\\leq` is ≤) and a GFM table becomes, per row,
  a bold title and `• column: value` bullets;
- a ``` fence (after lead-in prose too, closed by a line of ```) is a `pre`, its info word the
  language; `~~~` and unclosed fences stay text;
- backtick runs of one width on one line are `code`; ``…`…`` and ```…``` stay text;
- `[label](target)` links when Telegram can open the target, else shows the label; labels as written;
- a bare URL is text; only a mark run at its end may close emphasis opened before it;
- `#` headings are bold;
- `*` and `**` runs pair as in CommonMark (`***x***` is both); `_` is never emphasis;
- `~~x~~` strikes and `||x||` is a spoiler, within one line;
- lines starting `> ` (to `>>>`, the space kept) are a quote; `**>` … `||` an expandable one.
Each rule stashes what it renders as an opaque fragment, so later rules never reach into it.
"""
# ruff: noqa: RUF001 -- the LaTeX table maps macros to the look-alike symbols users are shown
from __future__ import annotations

import html
import itertools
import re
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass, field

# A stash key is \x02<n>\x03; an expandable-quote opener is \x04. The input's \x00-\x08 are blanked
# first (Telegram shows them as spaces anyway), so no input can forge either.
_CONTROL = re.compile(r"[\x00-\x08]")
_KEY = re.compile(r"\x02(\d+)\x03")
_EXPANDABLE = "\x04"


def _text(raw: str) -> str:
    return html.escape(raw, quote=False)


class _Stash:
    """Rendered HTML fragments, each standing in the text as a key later rules treat as a word."""

    def __init__(self) -> None:
        self.fragments: list[str] = []

    def __call__(self, fragment: str) -> str:
        self.fragments.append(fragment)
        return f"\x02{len(self.fragments) - 1}\x03"

    def expand(self, text: str) -> str:
        done: list[str] = []
        for fragment in self.fragments:   # a fragment only holds keys stashed before it
            done.append(_KEY.sub(lambda key: done[int(key[1])], fragment))
        return _KEY.sub(lambda key: done[int(key[1])], text)


# --- LaTeX symbols -------------------------------------------------------------------------------

# The macros `main` showed as symbols (content users see, kept as `main` had it).
_SYMBOLS: dict[str, str] = {
    "to": "→", "rightarrow": "→", "leftarrow": "←", "gets": "←", "leftrightarrow": "↔", "Rightarrow": "⇒",
    "Leftarrow": "⇐", "Leftrightarrow": "⇔", "longrightarrow": "⟶", "longleftarrow": "⟵", "Longrightarrow": "⟹",
    "Longleftarrow": "⟸", "implies": "⟹", "iff": "⟺", "mapsto": "↦", "uparrow": "↑", "downarrow": "↓",
    "nearrow": "↗", "searrow": "↘", "leq": "≤", "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "equiv": "≡", "sim": "∼", "simeq": "≃", "cong": "≅", "propto": "∝", "ll": "≪", "gg": "≫",
    "perp": "⊥", "parallel": "∥", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "cdot": "·", "circ": "∘",
    "bullet": "•", "star": "⋆", "oplus": "⊕", "otimes": "⊗", "in": "∈", "notin": "∉", "ni": "∋", "subset": "⊂",
    "supset": "⊃", "subseteq": "⊆", "supseteq": "⊇", "cup": "∪", "cap": "∩", "forall": "∀", "exists": "∃",
    "nexists": "∄", "emptyset": "∅", "varnothing": "∅", "setminus": "∖", "land": "∧", "wedge": "∧", "lor": "∨",
    "vee": "∨", "neg": "¬", "lnot": "¬", "top": "⊤", "bot": "⊥", "infty": "∞", "partial": "∂", "nabla": "∇",
    "sum": "∑", "prod": "∏", "int": "∫", "oint": "∮", "sqrt": "√", "alpha": "α", "beta": "β", "gamma": "γ",
    "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ",
    "iota": "ι", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ",
    "sigma": "σ", "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Upsilon": "Υ",
    "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω", "ldots": "…", "cdots": "⋯", "dots": "…", "langle": "⟨", "rangle": "⟩",
    "lceil": "⌈", "rceil": "⌉", "lfloor": "⌊", "rfloor": "⌋", "angle": "∠", "hbar": "ℏ", "ell": "ℓ",
    "aleph": "ℵ", "dagger": "†", "checkmark": "✓", "degree": "°",
}
_MACRO = r"\\(?:" + "|".join(sorted(_SYMBOLS, key=len, reverse=True)) + r")(?![A-Za-z])"
# A run of macros, unless it is part of a path or word (`C:\in`, `a/\to`, `%APPDATA%\top`, `\alpha\data`).
_PROSE_MACROS = re.compile(r"(?<![\w:/\\.~%])(?:" + _MACRO + r")++(?![A-Za-z-]|\\(?!" + _MACRO + r")\w)")
_MATH_MACRO = re.compile(r"(?<!\\)" + _MACRO)
_INLINE_MATH = re.compile(r"(?<![\\$\w])\$([^$\n]{1,120}?)\$(?![\w$])")
# Link targets and bare URLs are addresses: `?q=\to` reaches the server as written.
_ADDRESS = re.compile(r"\]\([^()\n]*(?:\([^()\n]*\)[^()\n]*)*\)|\]\([^)\n]*\)|(?:https?|ftp)://[^\s<>]+|www\.[^\s<>]+",
                      re.IGNORECASE)


def _symbol(macro: re.Match[str]) -> str:
    return _SYMBOLS[macro[0][1:]]


def _math(span: re.Match[str]) -> str:
    """`$…$` holding a known macro: the macros become symbols, and the dollars go once nothing TeX
    is left. Two amounts (`$5 and $10`) and math with no known macro stay as written."""
    body = span[1]
    if body[:1].isdigit() and re.match(r"[ \t]?\d", span.string[span.end():]):
        return span[0]
    if not _MATH_MACRO.search(body):
        return span[0]
    converted = _MATH_MACRO.sub(_symbol, body)
    return converted.strip() if "\\" not in converted and "{" not in converted else f"${converted}$"


def _latex(prose: str) -> str:
    def symbols(part: str) -> str:
        part = _INLINE_MATH.sub(_math, part)
        return _PROSE_MACROS.sub(lambda run: re.sub(r"\\[A-Za-z]+", _symbol, run[0]), part)
    out, position = [], 0
    for address in _ADDRESS.finditer(prose):
        out += [symbols(prose[position:address.start()]), address[0]]
        position = address.end()
    return "".join(out) + symbols(prose[position:])


# Code for the LaTeX rule is what a Markdown reader takes for code: fences (behind quote or list
# markers, or after lead-in prose when a fence line closes them), indented blocks, backtick spans
# and <pre>/<code> elements.
_BLOCK_PREFIX = r"[ \t]*(?:>[ \t]*|[-+*][ \t]+|\d+[.)][ \t]+)*"
_FENCE_OPEN = re.compile(_BLOCK_PREFIX + r"(`{3,}(?![^`\n]*`)|~{3,})")
_FENCE_AFTER_PROSE = re.compile(r"(?:(?!```)[^\n])*(`{3,})[^`\s]*[ \t]*\r?$")
_FENCE_CLOSE = re.compile(_BLOCK_PREFIX + r"(`{3,}|~{3,})[ \t]*\r?$")
_LIST_ITEM = re.compile(r"[ \t]*(?:[-+*]|\d+[.)])[ \t]")
_INDENTED = re.compile(r" {4}| {0,3}\t")


@dataclass
class _Blocks:
    """The line scan's state: the open fence (mark, start), an open indented block's start."""

    fence: tuple[str, int] | None = None
    indented: int | None = None
    blank_before: bool = True
    in_list: bool = False
    regions: list[tuple[int, int]] = field(default_factory=list)


def _widest_closers(lines: list[str]) -> list[int]:
    """Per line, the widest ``` fence line after it (0 when none): a lead-in fence needs one."""
    widest, out = 0, [0] * len(lines)
    for i in range(len(lines) - 1, -1, -1):
        out[i] = widest
        close = _FENCE_CLOSE.match(lines[i])
        if close and close[1][0] == "`":
            widest = max(widest, len(close[1]))
    return out


def _block_regions(text: str) -> list[tuple[int, int]]:
    lines = text.split("\n")
    closers = _widest_closers(lines) if "```" in text else [0] * len(lines)
    state, start = _Blocks(), 0
    for i, line in enumerate(lines):
        end = start + len(line)
        if state.fence is not None:
            close = _FENCE_CLOSE.match(line)
            if close and close[1][0] == state.fence[0][0] and len(close[1]) >= len(state.fence[0]):
                state.regions.append((state.fence[1], end))
                state.fence, state.blank_before = None, False
            start = end + 1
            continue
        blank = not line.strip()
        if state.indented is not None and not blank and not _INDENTED.match(line):
            state.regions.append((state.indented, start - 1))
            state.indented = None
        opened = _FENCE_OPEN.match(line) or (
            (lead := _FENCE_AFTER_PROSE.match(line)) and closers[i] >= len(lead[1]) and lead) or None
        if state.indented is None and opened:
            state.fence = (opened[1], start + opened.start(1))
        elif state.indented is None and not blank and state.blank_before and not state.in_list \
                and _INDENTED.match(line):
            state.indented = start
        elif not blank and state.indented is None:
            state.in_list = bool(_LIST_ITEM.match(line)) or (state.in_list and line[:1] in " \t")
        if state.fence is None:
            state.blank_before = blank
        start = end + 1
    tail = state.fence[1] if state.fence else state.indented
    return state.regions + ([(tail, len(text))] if tail is not None else [])


_HTML_CODE = re.compile(r"<(pre|code)\b[^<>\n]*>.*?</\1[ \t]*>", re.IGNORECASE | re.DOTALL)


def _spans(text: str, low: int, high: int) -> list[tuple[int, int]]:
    """Backtick spans (closed by the next run of their width before a blank line) and <pre>/<code>
    elements in `text[low:high]`."""
    out: list[tuple[int, int]] = []
    marks = sorted([*re.finditer(r"`+", text[low:high]), *_HTML_CODE.finditer(text[low:high])],
                   key=lambda m: m.start())
    position, i = 0, 0
    while i < len(marks):
        mark, i = marks[i], i + 1
        if mark.start() < position:
            continue
        if mark[0][0] == "<":
            out.append((low + mark.start(), low + mark.end()))
            position = mark.end()
            continue
        same = next((j for j in range(i, len(marks)) if marks[j][0] == mark[0]), None)
        if same is None or re.search(r"\n[ \t]*\n", text[low + mark.end():low + marks[same].start()]):
            continue
        out.append((low + mark.start(), low + marks[same].end()))
        position, i = marks[same].end(), same + 1
    return out


def _code_regions(text: str) -> list[tuple[int, int]]:
    regions, position = [], 0
    for start, end in [*_block_regions(text), (len(text), len(text))]:
        regions += _spans(text, position, start)
        if end > start:
            regions.append((start, end))
        position = end
    return regions


def _outside_code(text: str, transform: Callable[[str], str]) -> str:
    out, position = [], 0
    for start, end in _code_regions(text):
        out += [transform(text[position:start]), text[start:end]]
        position = end
    return "".join(out) + transform(text[position:])


# --- tables --------------------------------------------------------------------------------------

_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$")


def _cells(row: str) -> list[str]:
    """A table row's cells: split at pipes that are neither escaped nor inside a code span."""
    pipes: list[int] = []
    i = 0
    while i < len(row):
        if row[i] == "\\":
            i += 2
            continue
        if row[i] == "`":
            tick = "`" * (len(row[i:]) - len(row[i:].lstrip("`")))
            close = row.find(tick, i + len(tick))
            i = close + len(tick) if close > 0 and " | " not in row[i:close] else i + len(tick)
            continue
        if row[i] == "|":
            pipes.append(i)
        i += 1
    start = pipes[0] + 1 if pipes and not row[:pipes[0]].strip() else 0
    end = pipes[-1] if pipes and not row[pipes[-1] + 1:].strip() else len(row)
    if start > end:
        return [""]
    edges = [start - 1, *(p for p in pipes if start <= p < end), end]
    return [row[a + 1:b].strip() for a, b in itertools.pairwise(edges)]


def _table(rows: list[str]) -> str:
    """Each row as `**title**` and `• column: value` lines; the title is the row-label column when
    the rows have one cell more than the header, else the row's first non-empty cell."""
    header = _cells(rows[0]) if len(rows) >= 3 else []
    if len(header) < 2:
        return "\n".join(rows)
    labelled = len(_cells(rows[2])) == len(header) + 1
    groups = []
    for number, row in enumerate(rows[2:], start=1):
        cells = _cells(row)
        if labelled:
            title, values = cells[0] or f"Row {number}", cells[1:]
        else:
            title, values = next((cell for cell in cells if cell), f"Row {number}"), cells
        values = (values + [""] * len(header))[:len(header)]
        bullets = [f"• {name}: {value}" for name, value in zip(header, values, strict=True)
                   if labelled or value != title]
        groups.append("\n".join([f"**{title}**", *bullets]))
    return "\n\n".join(groups)


def _tables(text: str) -> str:
    if "|" not in text or "-" not in text:
        return text
    lines, out, fenced, i = text.split("\n"), [], False, 0
    while i < len(lines):
        fence_line = lines[i].lstrip().startswith("```")
        fenced ^= fence_line
        if not fenced and not fence_line and "|" in lines[i] and i + 1 < len(lines) \
                and _TABLE_RULE.match(lines[i + 1]):
            end = i + 2
            while end < len(lines) and "|" in lines[end].strip():
                end += 1
            out.append(_table(lines[i:end]))
            i = end
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


# --- code ----------------------------------------------------------------------------------------

# The opening ``` is the line's first run and ends it (lead-in prose may precede it); the closing
# one sits alone on its line, any indent. The closing indent is still code, as Telegram read it.
_FENCE = re.compile(r"^((?:(?!```)[^\n])*)```([^`\n]*)\n(.*?)^([ \t]*)```[ \t]*\r?$", re.MULTILINE | re.DOTALL)


def _pre(info: str, code: str) -> str:
    """Telegram takes the info string's first word as the language; the rest of that line, after
    one line break, is code, its backslash escapes read as MarkdownV2 read them (`main` escaped
    only the body)."""
    word = re.split(r"[ \t\r\n\v\f]", info, maxsplit=1)[0]
    rest = info[len(word):] + "\n"
    rest = rest[2:] if rest[:2] in ("\r\n", "\n\r") else rest[1:] if rest[:1] in "\r\n" else rest
    body = _text(re.sub(r"\\([\x01-\x7e])", r"\1", rest) + code)
    return f'<pre><code class="language-{html.escape(word)}">{body}</code></pre>' if word else f"<pre>{body}</pre>"


def _fences(text: str, stash: _Stash) -> str:
    return _FENCE.sub(lambda m: m[1] + stash(_pre(m[2], m[3] + m[4])), text)


def _code_spans(text: str, stash: _Stash) -> str:
    """A backtick run opens a span the next run of its width on the same line closes. A span of
    three or more ticks, or of two holding a tick, is literal ticks around text still scanned."""
    runs = list(re.finditer(r"`+", text))
    following: list[int | None] = [None] * len(runs)
    last: dict[int, int] = {}
    for k in range(len(runs) - 1, -1, -1):
        width = len(runs[k][0])
        following[k], last[width] = last.get(width), k
    literal: set[int] = set()
    out, position, i = [], 0, 0
    while i < len(runs):
        close = following[i]
        if i in literal or close is None or re.search(r"[\r\n]", text[runs[i].end():runs[close].start()]):
            i += 1
            continue
        content = text[runs[i].end():runs[close].start()]
        if len(runs[i][0]) > 2 or (len(runs[i][0]) == 2 and "`" in content):
            literal.add(close)
            i += 1
            continue
        out += [text[position:runs[i].start()], stash(f"<code>{_text(content)}</code>")]
        position, i = runs[close].end(), close + 1
    return "".join(out) + text[position:]


# --- links and URLs ------------------------------------------------------------------------------

_LINK = re.compile(r"\[([^\]]+)\]\(([^()]*(?:\([^()]*\)[^()]*)*)\)")
# A target Telegram opens: a scheme URL or a bare domain. `[Title](Title)` shows its label only.
_OPENABLE = re.compile(r"(?i)[a-z][a-z0-9+.-]*:[^\s@]\S*|[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:[/?#:]\S*)?")


def _quote_line(text: str, start: int) -> bool:
    return text.startswith((_EXPANDABLE + ">", ">"), start)


def _crosses_quote_edge(text: str, start: int, end: int) -> bool:
    """A newline in `text[start:end]` that ends or starts a quote line: Telegram ends a quote there,
    so a span across it would swallow the next line's `>` or be cut."""
    newline = text.find("\n", start, end)
    line_start = text.rfind("\n", 0, start) + 1
    while newline >= 0:
        if _quote_line(text, line_start) or _quote_line(text, newline + 1):
            return True
        line_start = newline + 1
        newline = text.find("\n", line_start, end)
    return False


def _links(text: str, stash: _Stash) -> str:
    def link(m: re.Match[str]) -> str:
        if _crosses_quote_edge(text, m.start(), m.end()):
            return m[0]
        if not _OPENABLE.fullmatch(m[2].strip()):
            return stash(_text(m[1]))
        return stash(f'<a href="{html.escape(m[2])}">{_text(m[1])}</a>')
    return _LINK.sub(link, text)


_URL = re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s<>\x02\x03]+")
_URL_TAIL = ".,;:!?'\""
_PROSE_AFTER = frozenset(".,;:!?'\")]}")


def _trim_url(url: str) -> int:
    """The URL's length without trailing prose punctuation; a `)` stays while it closes a `(`."""
    end, unclosed = len(url), url.count(")") - url.count("(")
    while end:
        char = url[end - 1]
        if char == ")" and unclosed > 0:
            unclosed -= 1
        elif char == "(" or char not in _URL_TAIL:
            break
        end -= 1
    return end


def _escaped(text: str, position: int) -> bool:
    """`text[position]` follows an odd run of backslashes."""
    start = position
    while start and text[start - 1] == "\\":
        start -= 1
    return (position - start) % 2 == 1


# --- headings and emphasis -----------------------------------------------------------------------

_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)


def _headings(text: str, stash: _Stash) -> str:
    """A heading is bold as a whole; `**` inside it is dropped and other marks shown as written."""
    def bold(m: re.Match[str]) -> str:
        return stash(f"<b>{_text(re.sub(r'\*\*(.+?)\*\*', r'\1', m[1].strip()))}</b>")
    return _HEADING.sub(bold, text)


@dataclass
class _Run:
    """A run of `*` that may open or close emphasis: `left` stars are still unpaired; `opens` and
    `closes` hold `b` or `i` for each pairing it starts or ends."""

    start: int
    end: int
    can_open: bool
    can_close: bool
    left: int
    opens: list[str] = field(default_factory=list)
    closes: list[str] = field(default_factory=list)


def _star_runs(text: str) -> list[_Run]:
    runs = []
    for match in re.finditer(r"\*+", text):
        start, end = match.start(), match.end()
        if _escaped(text, start):
            start += 1   # `\*args`: the escaped star is text
            if start == end:
                continue
        before, after = text[start - 1:start], text[end:end + 1]
        runs.append(_Run(start, end, bool(after) and not after.isspace(), bool(before) and not before.isspace(),
                         end - start))
    return runs


class _Edges:
    """Where `text` breaks lines, paragraphs and quotes, so a pairing checks its span by bisection."""

    def __init__(self, text: str) -> None:
        self.newlines = [m.start() for m in re.finditer("\n", text)]
        self.blanks = [n for n in self.newlines if text.startswith("\n", n + 1)]
        starts = [0, *(n + 1 for n in self.newlines)]
        self.quote_edges = [n for k, n in enumerate(self.newlines)
                            if _quote_line(text, starts[k]) or _quote_line(text, n + 1)]

    @staticmethod
    def _within(points: list[int], start: int, end: int, width: int = 1) -> bool:
        k = bisect_left(points, start)
        return k < len(points) and points[k] + width <= end

    def allow(self, opener: _Run, closer: _Run) -> bool:
        """Bold stays within a paragraph and on one side of a quote edge; italic within a line."""
        if opener.left >= 2 and closer.left >= 2:
            return not (self._within(self.blanks, opener.end, closer.start, 2)
                        or self._within(self.quote_edges, opener.end, closer.start))
        return not self._within(self.newlines, opener.end, closer.start)


def _refused(opener: _Run, closer: _Run) -> bool:
    """CommonMark's rule of three: `**2*3 = 6**` stays bold around a literal `*`."""
    widths = (opener.end - opener.start, closer.end - closer.start)
    return (opener.can_close or closer.can_open) and sum(widths) % 3 == 0 and any(w % 3 for w in widths)


def _choose(stack: list[_Run], closer: _Run, edges: _Edges) -> int | None:
    """The stack slot `closer` pairs with: the nearest opener the rule of three allows, except that
    a bare `**` reaches past single-star openers to a `**` one (`**rm -rf *.tmp**` is bold around a
    literal star, as chat means it)."""
    nearest = next((d for d in range(len(stack) - 1, -1, -1) if not _refused(stack[d], closer)), None)
    if nearest is None:
        return None
    choices = [nearest]
    if closer.end - closer.start == closer.left == 2 and stack[nearest].left < 2:
        deeper = next((d for d in range(nearest - 1, -1, -1) if stack[d].left >= 2), None)
        if deeper is not None and not _refused(stack[deeper], closer):
            choices.insert(0, deeper)
    return next((d for d in choices if edges.allow(stack[d], closer)), None)


class _Pairing:
    """Pairs `*` runs left to right; `stack` holds the runs that may still open."""

    def __init__(self, edges: _Edges) -> None:
        self.edges = edges
        self.stack: list[_Run] = []

    def feed(self, run: _Run) -> None:
        while run.can_close and run.left and self.stack:
            slot = _choose(self.stack, run, self.edges)
            if slot is None:
                break
            del self.stack[slot + 1:]   # openers inside the pair stay literal
            opener = self.stack[-1]
            use = 2 if opener.left >= 2 and run.left >= 2 else 1
            kind = "b" if use == 2 else "i"
            opener.opens.append(kind)
            run.closes.append(kind)
            opener.left -= use
            run.left -= use
            if not opener.left:
                self.stack.pop()
        if run.left and run.can_open:
            self.stack.append(run)

    def would_close(self, run: _Run) -> bool:
        return run.can_close and bool(self.stack) and _choose(self.stack, run, self.edges) is not None


def _styled(depth: dict[str, int], raw: str) -> str:
    inner = _text(raw)
    for kind in ("i", "b"):
        if depth[kind] and inner:
            inner = f"<{kind}>{inner}</{kind}>"
    return inner


def _emphasis(text: str, stash: _Stash) -> str:
    """Pairs `*` runs and stashes each emphasized stretch whole (marks inside it, `~~` or `||`,
    are its text); a style already open adds nothing when it opens again (`****x****` is bold)."""
    runs = _star_runs(text)
    pairing = _Pairing(_Edges(text))
    for run in runs:
        pairing.feed(run)
    out: list[str] = []
    group: list[str] | None = None
    depth = {"b": 0, "i": 0}
    position = 0

    def emit(raw: str) -> None:
        (out if group is None else group).append(raw if group is None else _styled(depth, raw))

    for run in runs:
        emit(text[position:run.start])
        closes, opens = _continued(run, depth)
        for kind in closes:
            depth[kind] -= 1
        if group is not None and not any(depth.values()):
            out.append(stash("".join(group)))
            group = None
        emit("*" * run.left)
        if opens and group is None:
            group = []
        for kind in opens:
            depth[kind] += 1
        position = run.end
    return "".join(out) + text[position:]


def _continued(run: _Run, depth: dict[str, int]) -> tuple[list[str], list[str]]:
    """The styles `run` ends and starts, less one that it ends last and starts first while no other
    span of it is open: that style goes on through the run, its leftover stars included."""
    closes, opens = list(run.closes), run.opens[::-1]
    for kind in ("b", "i"):
        if closes[-1:] == opens[:1] == [kind] and closes.count(kind) == depth[kind]:
            closes.remove(kind)
            opens.remove(kind)
    return closes, opens


# --- bare URLs -----------------------------------------------------------------------------------

_URL_RUN = re.compile(r"\n\n+|\n|\*+|~~|\|\|")


class _UrlScan:
    """Reads the prose between bare URLs for the emphasis open where each URL starts, as `main`'s
    URL scan did: `*` runs pair by the renderer's rules, a blank line ends every opener, a line
    break ends `~~`, `||` and the `*` openers without exactly two stars left."""

    def __init__(self, text: str) -> None:
        self.text = text
        self.runs = {run.end: run for run in _star_runs(text)}
        self.pairing = _Pairing(_Edges(text))
        self.open = {"~~": False, "||": False}

    def prose(self, start: int, end: int) -> None:
        for mark in _URL_RUN.finditer(self.text, start, end):
            token = mark[0]
            if token.startswith("\n"):
                kept = [] if len(token) > 1 else [run for run in self.pairing.stack if run.left == 2]
                self.pairing.stack[:] = kept
                self.open = dict.fromkeys(self.open, False)
            elif token[0] == "*":
                if (run := self.runs.get(mark.end())) is not None:
                    self.pairing.feed(run)
            elif not _escaped(self.text, mark.start()):
                self.open[token] = not self.open[token]

    def closes(self, start: int, end: int) -> bool:
        mark = self.text[start:end]
        if set(mark) == {"*"}:
            run = self.runs.get(end)
            return run is not None and self.pairing.would_close(run)
        return self.open.get(mark, False)

    def url_end(self, url: re.Match[str]) -> int:
        """Where a bare URL ends: at the first mark run with prose after it that closes emphasis
        opened before the URL (`**https://x/a**,`), else at its trimmed end; other marks are URL text."""
        for run in re.finditer(r"[*~|]+", url[0]):
            after = url[0][run.end():run.end() + 1]
            if after and after not in _PROSE_AFTER and after.isascii():
                continue
            start = run.start() + _escaped(url[0], run.start())
            if start < run.end() and self.closes(url.start() + start, url.start() + run.end()):
                return url.start() + _trim_url(url[0][:start])
        return url.start() + _trim_url(url[0])


def _bare_urls(text: str, stash: _Stash) -> str:
    """A bare URL is stashed as text, so a `*`, `~~` or `||` inside it is shown as written."""
    out, position = [], 0
    scan = _UrlScan(text)
    for url in _URL.finditer(text):
        scan.prose(position, url.start())
        stop = scan.url_end(url)
        out += [text[position:url.start()], stash(_text(text[url.start():stop]))]
        position = stop
    return "".join(out) + text[position:]


# --- strike, spoiler, quotes ---------------------------------------------------------------------

_STRIKE = re.compile(r"~~(.+?)~~")
_SPOILER = re.compile(r"\|\|(.+?)\|\|")
_QUOTE = re.compile(r"^\x04?>{1,3} .+$(?:\n>{1,3} .+$)*(\n?)", re.MULTILINE)


def _quotes(text: str, stash: _Stash) -> str:
    """Telegram shows a quote line without its `>` marks but with the space after them, and the
    quote takes in the line break that ends it."""
    def quote(m: re.Match[str]) -> str:
        body = m[0].removesuffix("\n").split("\n")
        lines = [line.split(" ", 1)[1] for line in body]
        expandable = body[0].startswith(_EXPANDABLE) and lines[-1].endswith("||")
        if expandable:
            lines[-1] = lines[-1][:-2]
        tag = "<blockquote expandable>" if expandable else "<blockquote>"
        return stash(tag + "\n".join(" " + _text(line) for line in lines) + m[1] + "</blockquote>")
    return _QUOTE.sub(quote, text)


def to_html(markdown: str) -> str:
    if not markdown:
        return markdown
    text = _CONTROL.sub(" ", markdown)
    if "\\" in text:
        text = _outside_code(text, _latex)
    text = _tables(text)
    stash = _Stash()
    for rule in (_fences, _code_spans, _links, _bare_urls, _headings):
        text = rule(text, stash)
    # `**` before a quote marker opens an expandable quote, never bold.
    text = re.sub(r"(?m)^\*\*(?=>{1,3} )", _EXPANDABLE, text)
    text = _emphasis(text, stash)
    text = _STRIKE.sub(lambda m: stash(f"<s>{_text(m[1])}</s>"), text)
    text = _SPOILER.sub(lambda m: stash(f"<tg-spoiler>{_text(m[1])}</tg-spoiler>"), text)
    text = _quotes(text, stash).replace(_EXPANDABLE, "**")
    return stash.expand(_text(text))


def to_plain(markdown: str) -> str:
    """The text without markup: the fallback when Telegram refuses the formatted message."""
    return html.unescape(re.sub(r"<[^>]+>", "", to_html(markdown)))
