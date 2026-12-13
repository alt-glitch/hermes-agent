"""Properties of ``hermes.core.text``.

UNS-3: a sanitizer leaves no ESC or C1 byte, only deletes, and a second pass changes nothing.
GD-01: ``split_message`` keeps every chunk within the limit (also counted in UTF-16 units), closes
and reopens a fence it cuts with the same fence and info string, keeps fenced code byte for byte,
and gives back the input when its own additions (indicators, fence close/reopen, repeated table
header) and the whitespace at prose cuts are taken away; links and table rows that fit are never cut.
"""

import re
from functools import cache

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.text import (
    sanitize_display_text,
    split_message,
    strip_ansi,
    strip_tool_metadata_text,
    strip_unicode_tags,
)


def utf16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


# --- UNS-3 ---------------------------------------------------------------------------------------

ANSI_PIECES = ["\x1b", "\x9b", "\x9d", "\x9c", "\x90", "\x85", "[", "]", "\x07", "\\", "0", "3", "1", ";",
               "m", "P", "X", "(", " ", "r", "e", "d", "\n", "\r", "\x00", "\x7f", "\t", "\x1b[31m",
               "\x1b]0;t\x07", "\x1bP+q\x1b\\", "\U0001F3F4", "\U000E0067", "\U000E007F", "\U000E0001",
               "\u202e", "\u2066", "\u200d"]
ansi_text = st.lists(st.sampled_from(ANSI_PIECES), max_size=40).map("".join) | st.text(max_size=40)
SANITIZERS = (strip_ansi, sanitize_display_text, strip_unicode_tags, strip_tool_metadata_text)


def is_subsequence(small: str, big: str) -> bool:
    it = iter(big)
    return all(ch in it for ch in small)


@settings(max_examples=2000)
@given(ansi_text)
@example("\x1b\x1b[31mred")
@example("\x1b\x9b31m")
def test_strip_ansi_leaves_no_escape_or_c1(s):
    out = strip_ansi(s)
    assert not re.search(r"[\x1b\x80-\x9f]", out), (s, out)
    assert is_subsequence(out, s)


@settings(max_examples=2000)
@given(ansi_text)
@example("\x1b\x1b[31mred")
@example("\x1b\x9b31m")
def test_sanitizers_are_idempotent(s):
    for f in SANITIZERS:
        once = f(s)
        assert f(once) == once, (f.__name__, s, once)


@given(ansi_text)
def test_display_text_keeps_only_tab_and_newline_controls(s):
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", sanitize_display_text(s))


# --- GD-01 ---------------------------------------------------------------------------------------

TOKENS = ["a", "bb", "ccc", "dddd eeee", "`x`", " [a b](u)", "| a | b |", "\n|---|---|", "\U0001F600", "    ind",
          "\n", "\n", "\n", " ", "  ", "\t", "\n\n", "\n```py\n", "\n```\n", "\n````md\n", "\n````\n",
          "\n~~~\n", "**b**", "\\", "_", "\r\n", "\n  ```sh\n", "\n    code\n", "\n````````py\n", "\n````````\n"]
md_text = st.lists(st.sampled_from(TOKENS), min_size=1, max_size=300).map("".join)
INDICATOR = re.compile(r" \((\d+)/(\d+)\)\Z")
FENCE_OPEN = re.compile(r"[ \t]*(`{3,}|~{3,})(.*)")
SEPARATOR = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$")
LINK = re.compile(r"\[a b\]\(u\)")
SETTINGS = settings(max_examples=600, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def fence_after(text: str, fence: tuple[str, str] | None) -> tuple[str, str] | None:
    """The CommonMark fence (marker, info) open after ``text``: an opener is three or more backticks
    (info without a backtick) or tildes; a closer is a run of the same character at least as long."""
    for line in text.split("\n"):
        if fence is None:
            m = FENCE_OPEN.match(line)
            if m and not (m[1][0] == "`" and "`" in m[2]):
                fence = (m[1], m[2].strip())
        else:
            run = line.strip()
            if len(run) >= len(fence[0]) and run == fence[0][0] * len(run):
                fence = None
    return fence


def bodies_of(chunks: list[str]) -> list[str]:
    if len(chunks) == 1:
        return chunks
    out = []
    for i, chunk in enumerate(chunks, 1):
        m = INDICATOR.search(chunk)
        assert m and m.groups() == (str(i), str(len(chunks))), chunk
        out.append(chunk[: m.start()])
    return out


def reassemble(text: str, chunks: list[str]) -> list[tuple[int, int, bool]] | None:
    """The input span of each chunk's own text and whether the chunk reopens a fence, if the chunks
    rebuild ``text`` exactly: a fence open
    at a chunk's end is closed there (same marker) and reopened first thing in the next chunk, and
    the code across that cut loses nothing but the one newline the pair stands for; a prose cut loses
    only whitespace; a continuation may start with the header of a table above it."""
    bodies = bodies_of(chunks)
    last = len(bodies) - 1

    @cache
    def go(i: int, pos: int, fence: tuple[str, str] | None) -> tuple[tuple[int, int, bool], ...] | None:
        b = bodies[i]
        if fence is not None:
            reopen = f"{fence[0]}{fence[1]}\n"
            if not b.startswith(reopen):
                return None
            starts = [b[len(reopen):]]
        else:
            starts = [b]
            two = b.split("\n", 2)
            if len(two) == 3 and SEPARATOR.match(two[1]) and "|" in two[0] and f"{two[0]}\n{two[1]}" in text[:pos]:
                starts.append(two[2])
        for core in starts:
            m = re.search(r"\n(`{3,}|~{3,})\Z", core)
            code = core[: m.start()] if m else ""
            open_fence = fence_after(code, fence) if m else None
            closed = m is not None and open_fence is not None and open_fence[0] == m[1]
            if i == last:
                # A fence open at the very end may be closed, standing for a final newline or nothing.
                if text[pos:] == core or (closed and text[pos:] in (code, code + "\n")):
                    return ((pos, len(text), fence is not None),)
                continue
            if fence_after(core, fence) is None and text.startswith(core, pos):
                nxt = pos + len(core)
                while nxt < len(text) and text[nxt].isspace():
                    nxt += 1
                rest = go(i + 1, nxt, None)
                if rest is not None:
                    return ((pos, pos + len(core), fence is not None), *rest)
            if closed and text.startswith(code, pos):
                for sep in ("\n", ""):
                    if text.startswith(sep, pos + len(code)):
                        rest = go(i + 1, pos + len(code) + len(sep), open_fence)
                        if rest is not None:
                            return ((pos, pos + len(code), fence is not None), *rest)
        return None

    spans = go(0, 0, None)
    return None if spans is None else list(spans)


def fenced_lines(text: str) -> set[int]:
    """Start offsets of lines that are inside a fence or are fence lines."""
    out, start, fence = set(), 0, None
    for line in text.split("\n"):
        after = fence_after(line, fence)
        if fence is not None or after is not None:
            out.add(start)
        start, fence = start + len(line) + 1, after
    return out


def tables(text: str) -> list[list[tuple[int, int]]]:
    """Line spans (header, separator, data rows) of every pipe table outside fences."""
    fenced = fenced_lines(text)
    lines, starts, pos = text.split("\n"), [], 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
    found = []
    for i in range(1, len(lines)):
        if SEPARATOR.match(lines[i]) and "|" in lines[i - 1].strip() and starts[i] not in fenced:
            j = i + 1
            while j < len(lines) and "|" in lines[j].strip() and starts[j] not in fenced:
                j += 1
            found.append([(starts[k], starts[k] + len(lines[k])) for k in range(i - 1, j)])
    return found


def line_start(text: str, i: int) -> int:
    return text.rfind("\n", 0, i) + 1


# Documents of whole blocks with lines of every length, so some cuts fall at spaces inside a line:
# a long row after short ones, a link near the end of a long line.
line = st.lists(st.sampled_from(["a", "bb", "ccc", "dddd eeee", " ", " ", "`x`", "\U0001F600", " [a b](u)"]),
                min_size=1, max_size=60).map("".join)
row = line.map(lambda s: f"| {s} |")
table = st.tuples(row, st.lists(row, min_size=1, max_size=10)).map(lambda t: "\n".join([t[0], "|---|---|", *t[1]]))
fence = st.lists(line, max_size=5).map(lambda lines: "\n".join(["```py", *lines, "```"]))
# A long fence holding shorter runs: bare ones (code inside it, a closer to a renderer that does not
# count), runs with an info string, indented ones, blank lines.
inner = st.one_of(line, st.just(""), st.integers(3, 7).map(lambda n: "`" * n),
                  st.sampled_from(["```py", "  ```sh", "~~~", "  ```", "    code"]))
nested = st.tuples(st.sampled_from("`~"), st.integers(4, 8), st.lists(inner, max_size=12)).map(
    lambda t: "\n".join([t[0] * t[1] + "py", *(x for x in t[2] if not x.startswith(t[0] * t[1])), t[0] * t[1]]))
blocks = st.lists(st.one_of(line, table, fence, nested), min_size=1, max_size=10).map("\n".join)


@SETTINGS
@given(md_text, st.integers(min_value=2, max_value=600), st.booleans())
@example("aaaacccccc```py\naaaccc", 21, False)
@example("a " * 2100, 16, False)  # more than 999 chunks: the indicator outgrows its usual room
@example("a" * 99 + "😀", 13, True)  # the only remaining unit cannot hold the final surrogate pair
def test_every_chunk_fits_the_limit(text, limit, utf):
    """Within the limit, with room left for MarkdownV2 to escape the indicator's two parentheses."""
    len_fn = utf16 if utf else len
    chunks = split_message(text, limit, len_fn=len_fn)
    for chunk in chunks:
        escaped = 2 if len(chunks) > 1 and INDICATOR.search(chunk) else 0
        assert len_fn(chunk) + escaped <= limit, (limit, chunk)


CODE = "\n".join(f"def handler_{i:03d}(event):\n    if event.kind == {i}:\n        return process(event)"
                 for i in range(60))


@SETTINGS
@given(md_text | blocks, st.integers(min_value=40, max_value=600), st.booleans())
@example("Here is the module:\n```python\n" + CODE + "\n```\n", 2000, False)
@example("```py\naaaaaaaaabb [a b](u) [a b](u)\naabbcccccc [a b](u) [a b](u)\naaaccccccdddd eeee [a b](u)\n```\naa",
         80, False)  # the window ends inside the closing line
@example("intro\n```py\n" + "\n".join(f"x{i} = 1" for i in range(40)) + "\n```\n" + "tail " * 10, 120, False)
# Found on the integrated tree (open): a fence nested in a longer fence is cut so that a chunk
# starts with a bare closing line.
@example("aadddd eeee\n````````py\n\n```py\n\n  ```sh\n\n  ```sh\n\n  ```sh\n\n```\n\n  ```sh\n\n    code\n", 80, False)
# A cut at the end of a fence's last code line: the next chunk reopened the fence only to close it (its own
# closer, or bare runs nested in it first); the closer now comes along, or the cut moves inside the line.
@example("````py\naaaaaaadddd eeeedddd eeeedddd eeeedddd eeee [a b](u) \n````\n```py\n```\n```py\n```", 80, False)
@example("````````py\naaaaaaaaaaaaaaaaaaaaabbbbdddd eeeedddd eeeedddd eeeedddd eeee`x``x` [a b](u) \n```\n```````\n"
         "````````\naaa", 112, False)
@example("aaaaaaaaa\n````````py\na \n\n```````\n````````", 40, False)
def test_chunks_rebuild_the_input(text, limit, utf):
    chunks = split_message(text, limit, len_fn=utf16 if utf else len)
    spans = reassemble(text, chunks)
    assert spans is not None, (limit, text, chunks)
    for start, _end, reopened in spans if limit >= 80 else []:  # a reopened fence is not closed at once
        assert not (reopened and re.match(r"(?:[ \t]*\r?\n)*[ \t]*(`{3,}|~{3,})[ \t]*\r?(\n|\Z)", text[start:])), (
            limit, text, chunks,
        )


def link_spans(text: str) -> list[tuple[int, int, int]]:
    """(start, end, width) of each link outside fences; width runs from the whitespace before it to
    the whitespace after it, the room a cut needs to step around it."""
    fenced, out = fenced_lines(text), []
    for m in LINK.finditer(text):
        if line_start(text, m.start()) in fenced:
            continue
        before = max(text.rfind(" ", 0, m.start()), text.rfind("\n", 0, m.start()))
        after = re.compile(r"\s|\Z").search(text, m.end())
        out.append((m.start(), m.end(), (after.start() if after else len(text)) - before))
    return out


@SETTINGS
@given(md_text | blocks, st.integers(min_value=80, max_value=600))
def test_links_and_table_rows_that_fit_stay_whole(text, limit):
    chunks = split_message(text, limit)
    spans = reassemble(text, chunks)
    assert spans is not None
    window = limit - 12 - limit // 4 - 5  # smallest window: indicator, repeated header, fence close
    whole = [(s, e) for s, e, width in link_spans(text) if 4 * width <= window]
    # A row longer than the window must be cut, and the table's layout is lost from there on.
    whole += [r for t in tables(text) if all(e - s < window for s, e in t) for r in t[2:]]
    for start, end in whole:
        assert any(a <= start and end <= b for a, b, _ in spans), (limit, text[start:end], chunks)
