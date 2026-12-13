"""Text that crosses a trust boundary: terminal-control sanitizers and the message splitter.

Sanitizers. ``strip_ansi`` removes ECMA-48 escape sequences (CSI, OSC with BEL or ST, DCS/SOS/PM/APC,
nF, Fp/Fe/Fs and 8-bit C1) from subprocess output before it reaches the model, which otherwise copies
them into file writes. It is one left-to-right tokenizer whose last alternative takes any ESC or C1
byte that starts no sequence, so its output never holds ESC (0x1b) or C1 (0x80-0x9f) and a second
pass changes nothing. ``sanitize_display_text`` also drops bare C0 controls before stored text is
echoed to a terminal. ``strip_unicode_tags`` removes invisible plane-14 TAG characters (an
"ASCII smuggling" injection channel) except inside emoji tag sequences (TR51 flags).
``strip_tool_metadata_text`` also removes bidi override/isolate controls ("Trojan Source").

Splitter. ``split_message`` cuts Markdown into chunks no longer than a platform limit, measured with
the platform's length function (``utf16_len`` for Telegram). Prose splits at the last newline in
the window when it lies in the window's second half, else at the last space, and never inside an
inline code span, a link or a pipe-table row that fits a fresh chunk; the whitespace at a prose cut
is dropped. A fenced block (CommonMark: three or more backticks or tildes, closed by a run of the
same character at least as long) that a cut falls in is closed in this chunk and reopened with
the same fence and info string in the next; inside a fence the cut is at a line end, the code keeps
every byte, and only the newline at the cut is replaced by the close/reopen pair. A cut inside a
pipe table repeats the header in the next chunk. Multi-chunk output uses `` (i/n)``
when requested and the limit leaves room for numbering.
"""

import re
from collections.abc import Callable
from typing import Any

__all__ = [
    "sanitize_display_text",
    "split_message",
    "strip_ansi",
    "strip_tool_metadata_text",
    "strip_unicode_tags",
    "strip_unicode_tags_deep",
    "utf16_len",
]

_ANSI_TOKEN_RE = re.compile(
    r"\x1b(?:"
    r"\[[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]"  # CSI
    r"|\][\s\S]*?(?:\x07|\x1b\\)"  # OSC, BEL or ST terminated
    r"|[PX^_][\s\S]*?\x1b\\"  # DCS / SOS / PM / APC strings
    r"|[\x20-\x2f]+[\x30-\x7e]"  # nF
    r"|[\x30-\x7e]"  # Fp / Fe / Fs
    r")"
    r"|\x9b[\x30-\x3f]*[\x20-\x2f]*[\x40-\x7e]"  # 8-bit CSI
    r"|\x9d[\s\S]*?(?:\x07|\x9c)"  # 8-bit OSC
    r"|[\x1b\x80-\x9f]"  # an ESC or C1 byte that starts no sequence above
)
_HAS_ESCAPE = re.compile(r"[\x1b\x80-\x9f]")
_HAS_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# C0 controls but tab, newline and CR, plus DEL: harmless to the model, harmful echoed to a terminal.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_HAS_UNICODE_TAG = re.compile(r"[\U000E0000-\U000E007F]")
_UNICODE_TAG_SUB_RE = re.compile(
    r"(\U0001F3F4[\U000E0020-\U000E007E]+\U000E007F)"  # emoji tag sequence: kept
    r"|[\U000E0000-\U000E007F]"
)
# ZWJ/ZWNJ stay: emoji sequences and several scripts need them.
_BIDI_CONTROL_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069]")


def strip_ansi(text: str) -> str:
    """``text`` without terminal escape sequences or ESC/C1 bytes; clean text is returned as is."""
    if not text or not _HAS_ESCAPE.search(text):
        return text
    return _ANSI_TOKEN_RE.sub("", text)


def sanitize_display_text(text: str) -> str:
    """Stored or untrusted text made safe to echo to a terminal: escape sequences and bare control
    characters removed, newlines and tabs kept, CR turned into a newline so ``\\r`` overwrites cannot
    hide content. Rich's ``Text()`` does not neutralize raw escape bytes, so a replayed message could
    otherwise clear the screen, retitle the window or restyle the UI."""
    if not text or not _HAS_CONTROL.search(text):
        return text
    text = strip_ansi(text)
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    return _CONTROL_CHARS_RE.sub("", text)


def strip_unicode_tags(text: str) -> str:
    """``text`` without Unicode TAG characters, except those inside emoji tag sequences."""
    if not text or not _HAS_UNICODE_TAG.search(text):
        return text
    return _UNICODE_TAG_SUB_RE.sub(lambda m: m.group(1) or "", text)


def strip_tool_metadata_text(text: str) -> str:
    """``strip_unicode_tags`` plus bidi override/isolate controls, for MCP tool metadata."""
    text = strip_unicode_tags(text)
    if not text or not _BIDI_CONTROL_RE.search(text):
        return text
    return _BIDI_CONTROL_RE.sub("", text)


def strip_unicode_tags_deep(value: Any) -> Any:
    """``strip_unicode_tags`` applied to every string (keys included) in nested dicts, lists and
    tuples: server-controlled JSON can hide TAG characters in strings a flat strip never sees."""
    if isinstance(value, str):
        return strip_unicode_tags(value)
    if isinstance(value, dict):
        return {strip_unicode_tags(k) if isinstance(k, str) else k: strip_unicode_tags_deep(v)
                for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(strip_unicode_tags_deep(v) for v in value)
    return value


def utf16_len(text: str) -> int:
    """UTF-16 code units in ``text``: what Telegram's limits count (an astral character is two)."""
    return len(text.encode("utf-16-le")) // 2


# --- message splitting -------------------------------------------------------------------------

_INDICATOR_RESERVE = 12  # " (XXX/XXX)" plus the two backslashes MarkdownV2 escaping adds
_CLOSE_RESERVE = 4  # len("\n```"): the window leaves room to close a fence it may cut
_FENCE_OPEN_RE = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)")
_TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$")

LenFn = Callable[[str], int]
_BLANK_LINES = re.compile(r"(?:[ \t]*\r?\n)+")


class _Fence:
    # Plain slotted classes, not dataclasses: importing this module for ``strip_ansi`` stays cheap.
    __slots__ = ("info", "marker")

    def __init__(self, marker: str, info: str) -> None:
        self.marker = marker  # the opening run: "```", "````", "~~~"
        self.info = info

    @property
    def reopen(self) -> str:
        return f"{self.marker}{self.info}\n"

    @property
    def close(self) -> str:
        return f"\n{self.marker}"


def _opener(line: str) -> _Fence | None:
    m = _FENCE_OPEN_RE.match(line)
    if m is None or (m[1][0] == "`" and "`" in m[2]):  # a backtick info string holds no backtick
        return None
    return _Fence(m[1], m[2].strip())


def _closes(line: str, fence: _Fence) -> bool:
    run = line.strip()
    return len(run) >= len(fence.marker) and run == fence.marker[0] * len(run)


def _bare_fence(line: str) -> bool:
    """A line that is only a fence run. Inside a longer fence it is code, but a chunk that reopens
    the fence and starts with it reads, to a renderer that does not count marker lengths (most chat
    clients), as an empty block closed at once, and the rest of the code falls out as prose."""
    run = line.strip()
    return len(run) >= 3 and run[0] in "`~" and run == run[0] * len(run)


def _step(line: str, fence: _Fence | None) -> _Fence | None:
    """The fence open after ``line``, given the one open before it."""
    if fence is None:
        return _opener(line)
    return None if _closes(line, fence) else fence


def _fence_after(text: str, fence: _Fence | None) -> _Fence | None:
    for line in text.split("\n"):
        fence = _step(line, fence)
    return fence


def _prose_view(text: str, fence: _Fence | None) -> str:
    """``text`` with fence lines and fenced code masked: inline-code and link guards see prose only."""
    out = []
    for line in text.split("\n"):
        after = _step(line, fence)
        out.append("x" * len(line) if after is not None or fence is not None else line)
        fence = after
    return "\n".join(out)


def _units_to_cp(text: str, budget: int, len_fn: LenFn) -> int:
    """Largest ``n`` with ``len_fn(text[:n]) <= budget``."""
    # Every code point costs at least one unit in characters, UTF-16 and UTF-8.
    # A platform never needs to encode the entire remaining document for each cut.
    hi = min(max(budget, 0), len(text))
    if len_fn is len or len_fn(text[:hi]) <= budget:
        return hi
    lo = 0
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if len_fn(text[:mid]) <= budget:
            lo = mid
        else:
            hi = mid - 1
    return lo


def _open_link_bracket(text: str) -> int:
    """Index of the ``[`` of a Markdown link still open at the end of ``text``, else -1. Escaped
    brackets are text (platform formatters escape literal ``[]()`` in prose)."""
    i, open_at, in_dest = 0, -1, False
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if in_dest:
            if ch == ")":
                in_dest, open_at = False, -1
        elif ch == "[":
            if open_at < 0:
                open_at = i
        elif ch == "]":
            if open_at >= 0 and text.startswith("(", i + 1):
                in_dest = True
                i += 1
            else:
                open_at = -1
        i += 1
    return open_at


def _settle_inline(view: str, cut: int, cp: int) -> int:
    """Move ``cut`` back out of an open inline code span or link, to a fixed point; a move that
    would leave less than a quarter of the window is not taken."""
    while True:
        candidate, moved = view[:cut], False
        if (candidate.count("`") - candidate.count("\\`")) % 2 == 1:
            tick = candidate.rfind("`")
            while tick > 0 and candidate[tick - 1] == "\\":
                tick = candidate.rfind("`", 0, tick)
            if tick > 0:
                safe = max(candidate.rfind(" ", 0, tick), candidate.rfind("\n", 0, tick))
                if safe > cp // 4:
                    cut, moved = safe, True
        bracket = _open_link_bracket(candidate)
        if bracket > 0:
            safe = max(candidate.rfind(" ", 0, bracket), candidate.rfind("\n", 0, bracket))
            if safe > cp // 4:
                cut, moved = safe, True
        if not moved:
            return cut


def _is_table_row(line: str) -> bool:
    return "|" in line.strip()


def _table_header_above(lines: list[str], i: int) -> int:
    while i >= 1 and _is_table_row(lines[i]):
        if _TABLE_SEPARATOR_RE.match(lines[i]) and _is_table_row(lines[i - 1]):
            return i - 1
        i -= 1
    return -1


def _inside_table(head: str, tail: str) -> bool:
    return _is_table_row(head.rstrip("\n").rsplit("\n", 1)[-1]) and _is_table_row(tail.lstrip().split("\n", 1)[0])


def _table_row_start(text: str, cut: int) -> int:
    """The newline before the table row a mid-line ``cut`` falls in, else ``cut``."""
    newline = text.rfind("\n", 0, cut)
    if newline < 1 or text[cut : cut + 1] in ("\n", ""):
        return cut
    end = text.find("\n", cut)
    lines = text[: end if end >= 0 else len(text)].split("\n")
    return newline if _table_header_above(lines, len(lines) - 1) >= 0 else cut


def _table_rollback(text: str, cut: int, fits: Callable[[str], bool]) -> int:
    """The start of the table ``text[:cut]`` ends inside when the whole table fits a fresh chunk."""
    if not _inside_table(text[:cut], text[cut:]):
        return cut
    head = text[:cut].split("\n")
    lines = [*head, text[cut:].lstrip().split("\n", 1)[0]]
    header = _table_header_above(lines, len(lines) - 1)
    if header <= 0:
        return cut
    start = len("\n".join(lines[:header])) + 1
    if header >= len(head) - 2:  # a header and separator with no rows never end a chunk
        return start
    end = start
    for line in text[start:].split("\n"):
        if not _is_table_row(line):
            break
        end += len(line) + 1
    return start if fits(text[start:end].rstrip("\n")) else cut


def _table_header(body: str, rest: str, carried: str | None) -> str | None:
    """The header to repeat above ``rest`` when ``body`` ended inside a table: the one found in
    ``body``, else the one this chunk already repeated."""
    if not _inside_table(body, rest):
        return None
    lines = body.rstrip("\n").split("\n")
    header = _table_header_above(lines, len(lines) - 1)
    return carried if header < 0 else f"{lines[header]}\n{lines[header + 1]}"


def _line_after(text: str, newline: int) -> str:
    end = text.find("\n", newline + 1)
    return text[newline + 1 : end if end >= 0 else len(text)]


def _first_line_after(text: str, newline: int) -> str:
    """The first line after ``newline`` that is not blank (what a chunk starting there shows first)."""
    line = _line_after(text, newline)
    while not line.strip() and newline + 1 + len(line) < len(text):
        newline += 1 + len(line)
        line = _line_after(text, newline)
    return line


def _fence_cut(rest: str, fence_in: _Fence | None, cp: int) -> int:
    """Where to cut a window that ends inside a fence: before the fence when it opened late in the
    window, else at the last line end inside it, else after the last space, else at the window."""
    opened, body = -1, 0  # line start of the opener, start of the code (0: carried in)
    start, fence = 0, fence_in
    for line in rest[:cp].split("\n"):
        after = _step(line, fence)
        if fence is None and after is not None:
            opened, body = start, start + len(line) + 1
        start, fence = start + len(line) + 1, after
    if opened > 0 and opened - 1 > cp // 4:
        return opened - 1
    newline = rest.rfind("\n", body, cp)
    # A bare fence line never opens a chunk: its own fence's closer, or a shorter run nested in it.
    while newline >= body and fence is not None and _bare_fence(_first_line_after(rest, newline)):
        newline = rest.rfind("\n", body, newline)
    if newline >= 1:
        return newline
    space = rest.rfind(" ", body, cp)
    cut = space + 1 if space >= 0 else cp
    if cut <= body and opened > 0:  # never leave an empty block behind
        return opened - 1
    return max(cut, 1)


def _prose_cut(rest: str, table: str | None, fence_in: _Fence | None, cp: int, fits: Callable[[str], bool]) -> int:
    region = rest[:cp]
    cut = region.rfind("\n")
    if cut < cp // 2:
        cut = region.rfind(" ")
    if cut < 1:
        cut = cp
    cut = _settle_inline(_prose_view(region, fence_in), cut, cp)
    if _fence_after(rest[:cut], fence_in) is None:
        if table:  # a table continued from the previous chunk: its header sits above ``rest``
            row = _table_row_start(f"{table}\n{rest}", len(table) + 1 + cut) - len(table) - 1
            cut = row if row >= 1 else cut
        else:
            cut = _table_row_start(rest, cut)
        cut = _table_rollback(rest, cut, fits)
    fence = _fence_after(rest[:cut], fence_in)
    if fence is not None and rest[cut : cut + 1] == "\n" and _closes(line := _line_after(rest, cut), fence):
        # The closing line comes along when it fits; else cut inside the fence as if it ended here.
        end = cut + 1 + len(line)
        return end if end <= cp else _fence_cut(rest, fence_in, cut)
    return cut


class _State:
    """What a chunk continues from the one before it: a fence reopened at its top, or the table
    its text starts inside (header and separator) and whether that header is repeated."""

    __slots__ = ("fence", "repeat", "table")

    def __init__(self, fence: _Fence | None = None, table: str | None = None, repeat: bool = False) -> None:
        self.fence, self.table, self.repeat = fence, table, repeat

    @property
    def prefix(self) -> str:
        if self.fence:
            return self.fence.reopen
        return f"{self.table}\n" if self.table and self.repeat else ""


def _cut(rest: str, state: _State, budget: int, limit: int, len_fn: LenFn) -> tuple[str, int, _State]:
    """The next chunk, where the rest of the text resumes, and what the chunk after continues."""
    fence_in, prefix = state.fence, state.prefix
    window = budget - len_fn(prefix) - _CLOSE_RESERVE
    while window >= 1:
        cp = _units_to_cp(rest, window, len_fn)
        if cp < 1:
            break
        if _fence_after(rest[:cp], fence_in) is not None:
            cut = _fence_cut(rest, fence_in, cp)
        else:
            cut = _prose_cut(rest, state.table, fence_in, cp, lambda t: len_fn(t) <= budget)
        longer = _with_closer(rest, cut, fence_in)
        if longer != cut:
            if len_fn(prefix + rest[:longer] + _close_after(rest[:longer], fence_in)) <= budget:
                cut = longer
            elif _cuttable(rest, _code_start(rest, fence_in, cut), cut):
                window = len_fn(rest[: cut - 1])   # the run does not fit: cut before the code line's end instead
                continue
        body = rest[:cut]
        fence = _fence_after(body, fence_in)
        chunk = prefix + body + (fence.close if fence else "")
        over = len_fn(chunk) - budget
        if over <= 0:
            if fence is not None:
                room = len_fn(fence.reopen) + max(len_fn(fence.close), _CLOSE_RESERVE) + 1 <= budget
                return chunk, cut + (rest[cut : cut + 1] == "\n"), _State(fence if room else None)
            resume = len(rest) - len(rest[cut:].lstrip())
            table = _table_header(body, rest[resume:], state.table)
            repeat = table is not None and len_fn(table) <= limit // 4 and len_fn(table) + 1 + _CLOSE_RESERVE < budget
            return chunk, resume, _State(None, table, repeat)
        window -= over
    # No room for the prefix and a fence close: cut plainly (a lone code point wider than the budget
    # goes out alone; overshooting beats a hang).
    cut = max(1, _units_to_cp(rest, budget - len_fn(prefix), len_fn))
    return prefix + rest[:cut], cut, _State()


def _code_start(rest: str, fence_in: _Fence | None, cut: int) -> int:
    """Where the code of the fence open at *cut* starts in *rest*: 0 when it was carried in, else after its opener."""
    start, fence, body = 0, fence_in, 0
    for line in rest[:cut].split("\n"):
        after = _step(line, fence)
        if fence is None and after is not None:
            body = start + len(line) + 1
        start, fence = start + len(line) + 1, after
    return body


def _cuttable(rest: str, code: int, cut: int) -> bool:
    """Whether the code between *code* and *cut* can be cut earlier at a line end or a space and still leave code
    in this chunk (else a cut there would send an empty block)."""
    inner = max(rest.rfind("\n", code, cut - 1), rest.rfind(" ", code, cut - 1))
    return inner > code and bool(rest[code:inner].strip())


def _close_after(body: str, fence_in: _Fence | None) -> str:
    fence = _fence_after(body, fence_in)
    return fence.close if fence else ""


def _with_closer(rest: str, cut: int, fence_in: _Fence | None) -> int:
    """*cut*, moved past what a chunk must not start with when it reopens a fence: blank lines, bare fence runs
    nested in the fence (code, but read as a fence by most chat clients) and the fence's own closing line (it
    costs what the close added at the cut would; left for the next chunk, that chunk reopens the fence only to
    close it, an empty block). It stops before the first line of other code, or after the closing line."""
    fence = _fence_after(rest[:cut], fence_in)
    blanks = _BLANK_LINES.match(rest, cut) if fence is not None else None
    if fence is None or blanks is None:
        return cut   # no fence open, or the cut is inside a line: the next chunk starts with that line's rest
    at, bare = blanks.end(), False
    while at < len(rest):
        stop = rest.find("\n", at)
        line = rest[at : stop if stop >= 0 else len(rest)]
        if _closes(line, fence):
            return at + len(line)
        if line.strip() and not _bare_fence(line):
            return at - 1 if bare else cut
        bare = bare or bool(line.strip())
        if stop < 0:
            break
        at = stop + 1
    return len(rest) if bare else cut


def _split(text: str, budget: int, limit: int, len_fn: LenFn) -> list[str]:
    chunks: list[str] = []
    rest, state = text, _State()
    while rest:
        prefix, fence = state.prefix, state.fence
        if len(prefix) + len(rest) <= budget and len_fn(prefix + rest) <= budget:
            tail = _fence_after(rest, fence)
            last = prefix + rest + (tail.close if fence and tail else "")
            if len_fn(last) <= budget:
                chunks.append(last)
                break
        chunk, resume, state = _cut(rest, state, budget, limit, len_fn)
        chunks.append(chunk)
        rest = rest[resume:]
    return chunks


def split_message(text: str, limit: int, *, len_fn: LenFn = len, indicators: bool = True) -> list[str]:
    """Split at the platform limit. Callers that number after rendering can ask for bare parts.

    Number only when every part fits with its escaped suffix. A code point wider than the
    platform limit itself still goes out alone so that splitting always makes progress.
    """
    if len_fn(text) <= limit:
        return [text]
    reserve = _INDICATOR_RESERVE
    while indicators and reserve < limit:
        chunks = _split(text, limit - reserve, limit, len_fn)
        n = len(chunks)
        required = len_fn(f" ({n}/{n})") + 2
        if required > reserve:
            reserve = required
            continue
        # Even a single character can exceed the space left beside its indicator.
        numbered = [f"{chunk} ({i}/{n})" for i, chunk in enumerate(chunks, 1)]
        if all(len_fn(chunk) + 2 <= limit for chunk in numbered):
            return numbered
        break
    return _split(text, limit, limit, len_fn)
