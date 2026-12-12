"""GD-02 (per-platform markup conversion) and GD-01 at the platform's limit, over the WhatsApp renderer
(`platforms/whatsapp/_format.render`) and the gateway's cut (`_egress.Lane.cut`) with the WhatsApp caps.

Invariants: whatever the model writes, every code span and fenced block the renderer sets aside comes
back byte for byte, exactly as often as the source has it (no code is lost, duplicated or swapped
for other text); nothing of the renderer's own leaks into the text (no private-use token, no NUL that
was not written); rendering never lengthens the text, in characters or UTF-16 units; and every part
the gateway cuts fits WhatsApp's budget (4096 UTF-16 units less the self-chat reply prefix) once
rendered.

Baseline counterexamples (`notes/bugclasses/gateway-delivery.md` GD-02, the placeholder pattern):
`main`'s `format_message("a `b` \\x00CODE0\\x00")` gives "a `b` `b`" (a literal placeholder is swapped
for code), and `format_message("`~~```w```` x")` shows `\\x00FENCE0\\x00` to the user (an inline span
caught a fence's placeholder). Both are `@example`s.
"""
# ruff: noqa: RUF001 -- the inputs hold the look-alike spaces models write

import re
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.text import utf16_len
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.whatsapp import WhatsAppAdapter
from hermes.gateway.platforms.whatsapp.bridge import Bridge, Layout
from hermes.gateway.platforms.whatsapp.inbound import Gate, Where
from hermes.gateway.platforms.whatsapp.markup import render
from hermes.gateway.platforms.whatsapp.settings import DEFAULT_PREFIX

TOKENS = st.sampled_from(["word", " ", "\n", "**", "__", "*", "_", "~~", "~", "`", "```", "```py\n", "\n```\n",
                          "# ", "### ", "[", "]", "(", ")", "[a](b)", "😀", " ", "​", "　", "- ",
                          "\x00CODE0\x00", "\x00FENCE0\x00", "", "0", "x2", "\\"])
SOUPS = st.lists(TOKENS, max_size=60).map("".join)
_FENCED = re.compile(r"```[\s\S]*?```")
_INLINE = re.compile(r"`[^`\n]+`")


def _code(text: str) -> list[str]:
    """Read protected spans in order, with fenced code taking precedence over inline code."""
    spans: list[str] = []
    start = 0
    for block in _FENCED.finditer(text):
        spans.extend(_INLINE.findall(text, start, block.start()))
        spans.append(block[0])
        start = block.end()
    spans.extend(_INLINE.findall(text, start))
    return spans


def _sanitized(text: str) -> str:
    text = re.sub("[​⁠⁣﻿]", "", text)
    return re.sub("[  ᠎ -   　]", " ", text)


@settings(max_examples=3000, deadline=None)
@given(SOUPS)
@example("`word```````[a](b)`")
@example("a `b` \x00CODE0\x00")
@example("`~~```w```` x")
@example(" `c` 0")
@example("`[```py\n```[a](b)")
@example("`x`[```b```](url)")
@example("**```*```**`")  # bold markup touches a fence, with a stray backtick after it
def test_code_comes_back_whole_and_nothing_leaks(source: str) -> None:
    rendered = render(source)
    clean = _sanitized(source)
    # Compare protected spans, including repeated ones. A substring spanning a
    # closing fence and a stray backtick is not an additional inline code span.
    assert _code(rendered) == _code(clean), (clean, rendered)
    assert rendered.count("\x00") == clean.count("\x00"), rendered
    private = {char for char in rendered if "" <= char <= ""}
    assert private <= set(clean), rendered
    assert len(rendered) <= len(clean) and utf16_len(rendered) <= utf16_len(clean)


def test_link_conversion_does_not_join_backticks_across_the_opening_bracket() -> None:
    assert render("`x`[```b```](url)") == "`x` ```b``` (url)"


def test_a_fence_cannot_steal_the_next_code_spans_opening_tick() -> None:
    source = "`**raw**```code````[a](b)` and [c](d)"
    assert render(source) == "`**raw**```code````[a](b)` and c (d)"


def _adapter(tmp: Path) -> WhatsAppAdapter:
    layout = Layout(script=tmp / "bridge.js", session=tmp, port=9, mode="self-chat", node=None, npm=None, env={})
    return WhatsAppAdapter(Bridge(layout), Gate(), Where(tmp), prefix=DEFAULT_PREFIX, receipts=False, settle=None)


@settings(max_examples=150, deadline=None)
@given(st.lists(TOKENS, min_size=300, max_size=2500).map("".join))
def test_every_cut_part_fits_once_rendered(source: str) -> None:
    adapter = _adapter(Path("/nonexistent-session"))
    assert adapter.caps.max_len == 4096 - utf16_len(DEFAULT_PREFIX)
    for part in Lane(adapter).cut(source):
        assert utf16_len(render(part)) <= adapter.caps.max_len
