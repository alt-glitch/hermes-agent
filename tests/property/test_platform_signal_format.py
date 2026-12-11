"""GD-02 (markup conversion) and GD-01 (a part fits the platform's unit) for Signal's styles
(`platforms/signal/_format.to_signal`) and the gateway's cut (`_egress.Lane.cut`) with Signal's caps.

Invariants: whatever the model writes, every style range lies inside the text in UTF-16 units (what
Signal counts; an out-of-range body range makes signal-cli refuse the message); no letter or digit is
invented or repeated (outside re-aligned tables, which pad cells); a fenced block's body is shown
unchanged and is exactly one MONOSPACE range; every part the gateway cuts is at most 8,000 UTF-16
units once converted.

Baseline counterexample (`main`'s `markdown_to_signal`, GD-02): ``"#\\n## Title"`` becomes
``"## TitleTitle"``: a heading marker whose whitespace runs over the line break claims the next line,
and the next line's own heading match writes its text a second time. The `@example` feeds it.
Broken variant evidence: `_refs/tmp/platforms/broken/signal-GD-02.txt`.
"""
from __future__ import annotations

import re

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.text import utf16_len
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.http_client import Web
from hermes.gateway.platforms.signal import MAX_LEN, SignalAdapter
from hermes.gateway.platforms.signal.markup import to_signal
from hermes.gateway.platforms.signal.inbound import Policy

TOKENS = st.sampled_from(["word", "x2", " ", "\n", "**", "*", "_", "__", "~~", "`", "```", "```py\n", "\n```\n",
                          "# ", "## ", "#", "- ", "* ", "+ ", "1. ", "> ", "\\", "😀", "日本", "\t", "\n\n\n", "~"])
SOUPS = st.lists(TOKENS, max_size=60).map("".join)


def _ranges(styles: list[str]) -> list[tuple[int, int, str]]:
    return [(int(a), int(b), c) for a, b, c in (s.split(":") for s in styles)]


def _letters(text: str) -> str:
    return re.sub(r"[^\w]|_", "", text)


def _within(inner: str, outer: str) -> bool:
    rest = iter(outer)
    return all(char in rest for char in inner)


@settings(max_examples=1500, deadline=None)
@given(SOUPS)
@example("#\n## Title")
@example("```\ncode **x**\n```# x")
def test_ranges_fit_and_no_text_is_invented(source: str) -> None:
    text, styles = to_signal(source)
    size = utf16_len(text)
    for start, length, style in _ranges(styles):
        assert style in ("BOLD", "ITALIC", "STRIKETHROUGH", "MONOSPACE")
        assert start >= 0 and length > 0 and start + length <= size, (source, text, styles)
    assert _within(_letters(text), _letters(source)), (source, text)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.text(st.characters(blacklist_characters="`\r", blacklist_categories=("Cs",)), max_size=80),
                min_size=1, max_size=4),
       st.lists(st.sampled_from(["**b**", "*i*", "text", "\n", "# h\n", "- item\n", "😀"]), max_size=10).map("".join))
def test_code_blocks_are_shown_unchanged(bodies: list[str], prose: str) -> None:
    source = "".join(f"{prose}\n```\n{body}\n```\n" for body in bodies) + "end"
    text, styles = to_signal(source)
    units = [0]
    for char in text:
        units.append(units[-1] + utf16_len(char))
    mono = [text[units.index(a):units.index(a + b)] for a, b, kind in _ranges(styles) if kind == "MONOSPACE"]
    for body in bodies:
        kept = body.strip().rstrip("\n")
        if kept and "\n\n\n" not in body and body == body.strip():
            assert kept in mono, (body, text, styles)


LONG = st.lists(st.sampled_from(["word " * 300, "😀" * 900, "\n```\n" + "code 😀 **x**\n" * 300 + "```\n",
                                 "**bold** ", "\n", "x" * 5000, "日本" * 2000,
                                 "| a | b |\n|---|---|\n| 1 | 2 |\n"]), min_size=10, max_size=60).map("".join)


@settings(max_examples=40, deadline=None)
@given(LONG)
def test_every_cut_part_fits_in_utf16_units(source: str) -> None:
    lane = Lane(SignalAdapter(Web("http://127.0.0.1:9"), Policy("+15550000000", frozenset(), False), reactions=True))
    for part in lane.cut(source):
        text, styles = to_signal(part)
        assert utf16_len(text) <= MAX_LEN
        assert all(a + b <= utf16_len(text) for a, b, _ in _ranges(styles))
