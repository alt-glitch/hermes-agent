"""GD-02 (per-platform markup conversion) for Google Chat: the conversion of the model's Markdown to
Chat's markup never changes code, never leaves an internal token in the message, and never makes a
message longer (the gateway cuts Markdown to 4,000 characters measured after rendering, so a part that
fit stays within Chat's limit).

`main`'s converter set code aside behind NUL-delimited tokens and restored them in creation order, so
inline code inside a heading, bold text or a link reached the user as `\\x00GC0\\x00` (the examples).
Generated text mixes the constructs the converter rewrites (headings, `**`, `***`, links, fences,
inline code, invisible code points, runs of spaces) with arbitrary characters.
"""
from __future__ import annotations

import re

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.google_chat._format import render

PIECES = st.sampled_from(["# ", "## ", "**", "***", "*", "_", "[", "](", ")", "`", "```", "```py\n", "\n", "  ",
                          "​", "️", "x", "ab", "<", "|", "http://e.io", " ", "", "\x00GC0\x00"])
WORDS = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=6)
TEXT = st.lists(st.one_of(PIECES, WORDS), max_size=40).map("".join)
CODE = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="`\n"), min_size=1,
               max_size=12).filter(lambda s: s.strip(" ") == s)
INVISIBLE = re.compile("[​‌‍‎‏⁠﻿︀-️\U000e0100-\U000e01ef]")


@settings(max_examples=3000, deadline=None)
@example("# use `x` here")
@example("**run `ls` first**")
@example("[`x`](http://e.io)")
@given(TEXT)
def test_rendering_never_grows_or_leaks_a_token(text: str) -> None:
    out = render(text)
    assert len(out) <= len(text)
    assert "\x00" not in out or "\x00" in text
    assert not set(out) - set(text) - set("*_<|>")


@settings(max_examples=2000, deadline=None)
@example("# use ", "x", " here")
@example("**a ", "b", " c**")
@given(TEXT.filter(lambda t: "`" not in t), CODE, TEXT.filter(lambda t: "`" not in t))
def test_inline_code_reaches_the_user_unchanged(before: str, code: str, after: str) -> None:
    if INVISIBLE.search(code):
        return
    assert f"`{code}`" in render(f"{before}`{code}`{after}")


@settings(max_examples=2000, deadline=None)
@given(TEXT.filter(lambda t: "`" not in t), st.lists(st.one_of(PIECES, WORDS), max_size=20).map("".join)
       .filter(lambda t: "```" not in t), TEXT.filter(lambda t: "`" not in t))
def test_a_fenced_block_reaches_the_user_unchanged(before: str, body: str, after: str) -> None:
    block = f"```py\n{body}\n```"
    assert block in render(f"{before}\n{block}\n{after}")
