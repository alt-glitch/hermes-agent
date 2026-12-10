"""``hermes_core.text`` against the frozen baseline (``utils/text.py``, ``chunk_markdown_message``).

Sanitizers give the old output, except that ``strip_ansi`` also drops the ESC bytes the old regex
left behind (UNS-3): ``new(s) == old(s).replace("\\x1b", "")``. ``sanitize_display_text`` equals the
old one run on that fixed output: a lone ESC between CR and LF no longer turns one line break into
two.

``split_message`` gives the old chunks for Markdown without fences. Every other difference must fall
in one of these classes, each an intended change (GD-01):

- ``old_over_limit``: an old chunk is longer than the limit (the headroom floor at small limits).
- ``old_loses_text``: the old chunks do not rebuild the input: code after an in-fence cut lost its
  indentation and blank lines (``lstrip``), or a reopened fence lost its info string or marker length.
- ``old_empty_block``: an old chunk reopens a fence only to close it at once (its inline-code guard
  counted the closing fence's backticks and cut just before it).
- ``fence_model``: the old toggles on every line starting with ```, so ```` ```py ```` closes a block,
  a four-backtick fence closes at three and ``~~~`` is no fence; the new reads fences as CommonMark.
- ``old_guards_in_fences``: the old inline-code and link guards count backticks and brackets inside
  fenced code and fence markers, so its cut moves for reasons that are not in the prose; the new
  guards look at prose only.
- ``new_moves_fence_whole``: the new cut stops before a fence that opens past the first quarter of
  the window, so the block starts the next chunk; the old did so only when its backtick count was odd.
- ``new_takes_closing_line``: when the window ends right at a fence's closing line, the new chunk
  takes that line and keeps the block whole; the old cut before it (and then moved the block or
  sent the closing line alone in a reopened fence).
- ``long_table_header``: a row of a table whose header is too long to repeat stays whole in the new
  (the table is still known to continue); the old forgot the table and cut the row.
- ``separator_rows``: a separator-shaped data row makes the header to repeat ambiguous.
"""

import itertools
import json
import random
import re

from baseline import requires_baseline, run_baseline

from hermes_core.text import (
    sanitize_display_text,
    split_message,
    strip_ansi,
    strip_tool_metadata_text,
    strip_unicode_tags,
    strip_unicode_tags_deep,
    utf16_len,
)
from tests.property.test_core_text import (
    ANSI_PIECES,
    FENCE_OPEN,
    SEPARATOR,
    TOKENS,
    bodies_of,
    fence_after,
    reassemble,
    tables,
)

BASELINE = r"""
import json, sys
from gateway.platforms.base import utf16_len
from gateway.platforms.base_chunking import chunk_markdown_message
from utils.text import (sanitize_display_text, strip_ansi, strip_tool_metadata_text, strip_unicode_tags,
                        strip_unicode_tags_deep)
p = json.load(sys.stdin)
print(json.dumps({
    "split": [chunk_markdown_message(c["text"], c["limit"], utf16_len if c["utf"] else None) for c in p["split"]],
    "text": [[strip_ansi(s), sanitize_display_text(strip_ansi(s).replace("\x1b", "")), strip_unicode_tags(s),
              strip_tool_metadata_text(s)] for s in p["text"]],
    "deep": strip_unicode_tags_deep(p["deep"]),
}))
"""

WORDS = ["a", "bb", "ccc", "dddd", "eeee", "**b**", "\U0001F600", "_c_", "\\"]
INLINE = ["`x`", "[a b](u)"]
CODE = ["x = 1", "return process(event)", "if a:", "s = 'a b c'", "", "# note", "f(a, b, c)"]


def document(rng: random.Random, words: list[str], code: list[str]) -> str:
    """Prose paragraphs, pipe tables and ``` fences with bare closers (old and CommonMark agree)."""
    def line(n: int) -> str:
        return " ".join(rng.choice(words) for _ in range(rng.randint(1, n)))

    def block() -> str:
        kind = rng.choice(["para", "para", "table", "fence", "fence"])
        if kind == "para":
            return "\n".join(line(25) for _ in range(rng.randint(1, 6)))
        if kind == "table":
            rows = [f"| {line(4)} | {line(8)} |" for _ in range(rng.randint(1, 12))]
            return "\n".join(["| h1 | h2 |", "|---|---|", *rows])
        lang = rng.choice(["py", "", "sh", "python title=x"])
        body = [" " * rng.choice([0, 0, 2, 4, 8, 12]) + rng.choice(code) for _ in range(rng.randint(0, 40))]
        return "\n".join([f"```{lang}", *body, "```"])

    return rng.choice(["\n", "\n\n"]).join(block() for _ in range(rng.randint(1, 12))) + rng.choice(["", "\n"])


def split_cases() -> list[dict]:
    rng = random.Random(20261210)
    cases = []
    for i in range(1600):
        kind = ["prose", "fenced", "fenced_inline", "soup"][i % 4]
        if kind == "prose":
            text = "".join(rng.choice([t for t in TOKENS if "`" not in t and "~" not in t] + INLINE)
                           for _ in range(rng.randint(1, 600)))
        elif kind == "soup":
            text = "".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 400)))
        else:
            inline = kind == "fenced_inline"
            text = document(rng, WORDS + (INLINE if inline else []), CODE + (["print(`tick`)"] if inline else []))
        cases.append({"kind": kind, "text": text, "limit": rng.randint(30, 2000), "utf": rng.random() < 0.3})
    return cases


def text_cases() -> list[str]:
    rng = random.Random(7)
    return ["".join(rng.choice(ANSI_PIECES) for _ in range(rng.randint(0, 30))) for _ in range(3000)]


def toggles(text: str) -> list[bool]:
    state, out = False, []
    for line in text.split("\n"):
        state ^= line.strip().startswith("```")
        out.append(state)
    return out


def commonmark(text: str) -> list[bool]:
    fence, out = None, []
    for line in text.split("\n"):
        fence = fence_after(line, fence)
        out.append(fence is not None)
    return out


def guard_chars_with_fences(text: str) -> bool:
    """Fences plus backticks or brackets on other lines: the old guards count them all together."""
    fence, markers, others = None, False, False
    for line in text.split("\n"):
        after = fence_after(line, fence)
        marker = (fence is None) != (after is None)
        markers |= marker
        others |= not marker and ("`" in line or "[" in line)
        fence = after
    return markers and others


def header_block(text: str, table: list[tuple[int, int]]) -> str:
    return "\n".join(text[a:b] for a, b in table[:2])


EMPTY_BLOCK = re.compile(r"(?m)^(`{3,})[^\n`]*\n\1[ \t]*$")


def classify(case: dict, old: list[str], new: list[str]) -> str:
    text, limit = case["text"], case["limit"]
    len_fn = utf16_len if case["utf"] else len
    if old == new:
        return "same"
    if any(len_fn(chunk) > limit for chunk in old):
        return "old_over_limit"
    lines = text.split("\n")
    if any(SEPARATOR.match(a) and SEPARATOR.match(b) for a, b in itertools.pairwise(lines)):
        return "separator_rows"
    if any(len_fn(header_block(text, t)) > limit // 4 for t in tables(text)):
        return "long_table_header"
    if case["kind"] == "prose":
        return "UNEXPLAINED"
    if toggles(text) != commonmark(text):
        return "fence_model"
    if reassemble(text, old) is None:
        return "old_loses_text"
    if any(EMPTY_BLOCK.search(chunk) for chunk in bodies_of(old)):
        return "old_empty_block"
    old_bodies, new_bodies = bodies_of(old), bodies_of(new)
    first = next(i for i, (a, b) in enumerate(zip([*old_bodies, None], [*new_bodies, None])) if a != b)
    spans = reassemble(text, new)
    if spans is not None and first < len(spans):
        after = text[spans[first][1]:].lstrip().split("\n", 1)[0]
        if FENCE_OPEN.match(after) and fence_after(after, None) is not None:
            return "new_moves_fence_whole"
        if re.fullmatch(r"[ \t]*(`{3,}|~{3,})[ \t]*", text[: spans[first][1]].rsplit("\n", 1)[-1]):
            return "new_takes_closing_line"
    if guard_chars_with_fences(text):
        return "old_guards_in_fences"
    return "UNEXPLAINED"


@requires_baseline
def test_text_matches_the_baseline():
    splits, texts = split_cases(), text_cases()
    deep = {"k\U000E0041": ["v\U000E0042", {"n": "\U0001F3F4\U000E0067\U000E0062\U000E007F x\U000E0001"}], "z": 3}
    old = run_baseline(BASELINE, {"split": splits, "text": texts, "deep": deep})
    assert isinstance(old, dict)

    for s, (ansi, display, tags, metadata) in zip(texts, old["text"]):
        assert strip_ansi(s) == ansi.replace("\x1b", ""), s
        assert sanitize_display_text(s) == display, s
        assert strip_unicode_tags(s) == tags, s
        assert strip_tool_metadata_text(s) == metadata, s
    assert strip_unicode_tags_deep(deep) == old["deep"]

    verdicts: dict[str, int] = {}
    unexplained = []
    for case, old_chunks in zip(splits, old["split"]):
        new_chunks = split_message(case["text"], case["limit"], len_fn=utf16_len if case["utf"] else len)
        verdict = classify(case, old_chunks, new_chunks)
        key = f"{case['kind']}:{verdict}"
        verdicts[key] = verdicts.get(key, 0) + 1
        if verdict == "UNEXPLAINED":
            unexplained.append((case, old_chunks, new_chunks))
    print(json.dumps(dict(sorted(verdicts.items())), indent=1))
    assert not unexplained, unexplained[:3]
    assert verdicts.get("prose:same", 0) >= 350  # most prose splits exactly as before
