"""GD-01 (Markdown-aware splitting) and GD-02 (per-platform markup conversion) for Discord: the
adapter's renderer (`platforms/discord/_format.render`) with the gateway's cut (`_egress.Lane.cut`)
at Discord's caps (2,000 characters).

Invariants: Discord renders Markdown itself, so the renderer only regroups pipe tables, and never
inside a fence: every fenced block of the source is in the rendered text unchanged, and a text
without a table outside fences is sent as written. Every part the gateway cuts fits 2,000
characters once rendered and opens no fence it does not close.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-01): `main` split Python at
Discord's limit and each continuation began `return process(event)` where the input had
`        return process(event)`; the `@example` feeds that input.
"""
from __future__ import annotations

import re
from pathlib import Path

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway._egress import Lane
from hermes.gateway.platforms.discord import DiscordAdapter
from hermes.gateway.platforms.discord._chats import Chats, Joined
from hermes.gateway.platforms.discord._format import render
from hermes.gateway.platforms.discord._policy import Policy
from hermes.gateway.platforms.discord._rest import Rest
from hermes.gateway.platforms.discord._socket import Socket

TOKENS = st.sampled_from(["word", " ", "\n", "**", "`", "```", "```py\n", "\n```\n", "> ", "# ", "- ", "|", "| a | b |",
                          "\n|---|---|\n", "| 1 | 2 |\n", "|:-:|", "\\|", "😀", "x2", "    return x\n", "\t"])
SOUPS = st.lists(TOKENS, max_size=80).map("".join)
PROSE = st.lists(st.sampled_from(["word", " ", "\n", "**", "`x`", "> ", "- ", "| a | b |\n|---|---|\n| 1 | 2 |\n",
                                  "😀", "x2", "    indented\n", "\t"]), max_size=60).map("".join)
CODE_LINES = st.lists(st.sampled_from(["    return process(event)", "x = 1", "", "| a | b |", "|---|---|", "😀",
                                       "\tif x:"]), max_size=40).map("\n".join)
FENCE = st.tuples(st.sampled_from(["", "py", "python"]), CODE_LINES).map(lambda f: f"```{f[0]}\n{f[1]}\n```")
DOCUMENTS = st.lists(st.one_of(PROSE, FENCE), min_size=1, max_size=40).map("\n".join)
RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*){1,}\|?\s*$")
CODE = "def handle(event):\n" + "".join(f"    if event.kind == {i}:\n        return process(event)\n"
                                         for i in range(120))
LONG = f"Here:\n```python\n{CODE}```\n"


def _fenced_blocks(text: str) -> list[str]:
    """The lines inside each closed fence, as `main`'s table pass sees fences (a line starting ```)."""
    blocks, current, inside = [], [], False
    for line in text.split("\n"):
        if line.lstrip().startswith("```"):
            if inside:
                blocks.append("\n".join(current))
            current, inside = [], not inside
        elif inside:
            current.append(line)
    return blocks


def _tables_outside_fences(text: str) -> bool:
    inside, lines = False, text.split("\n")
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            inside = not inside
        elif not inside and "|" in line and i + 1 < len(lines) and RULE.match(lines[i + 1]):
            return True
    return False


def _fences(text: str) -> int:
    return sum(1 for line in text.split("\n") if line.lstrip().startswith("```"))


def _adapter(tmp: Path) -> DiscordAdapter:
    rest = Rest(Secret("token"), "http://127.0.0.1:9")
    return DiscordAdapter(rest, Socket(Secret("token"), 0), Chats(rest), Joined(tmp / "threads.json"), Policy())


@settings(max_examples=1500, deadline=None)
@given(SOUPS)
@example("| a | b |\n|---|---|\n```|\n|---|---|\n```")   # `main` swallowed the fence into the table
def test_fences_are_never_touched_and_plain_text_is_sent_as_written(source: str) -> None:
    rendered = render(source)
    for block in _fenced_blocks(source):
        assert block in rendered, (source, rendered)
    if not _tables_outside_fences(source):
        assert rendered == source


@settings(max_examples=150, deadline=None)
@given(st.lists(TOKENS, min_size=300, max_size=2500).map("".join))
def test_every_cut_part_fits(source: str) -> None:
    for part in Lane(_adapter(Path("/nonexistent"))).cut(source):
        assert len(render(part)) <= 2000


@settings(max_examples=200, deadline=None)
@given(DOCUMENTS)
@example(LONG)
def test_every_cut_part_fits_and_closes_its_fences(source: str) -> None:
    parts = Lane(_adapter(Path("/nonexistent"))).cut(source)
    for part in parts:
        shown = render(part)
        assert len(shown) <= 2000, len(shown)
        assert _fences(shown) % 2 == 0, shown
    if source == LONG:
        assert all("        return process(event)" in part for part in parts[1:-1])
