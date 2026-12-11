"""GD-01 (Markdown-aware splitting) and GD-02 (markup conversion) for Mattermost: the adapter's
renderer (`mattermost.render`: an image link becomes its bare URL, the rest is standard Markdown
Mattermost renders itself) with the gateway's cut (`_egress.Lane.cut`) at 4,000 characters.

Invariants: rendering only removes characters (it never grows a part past the limit), never touches
a character outside an image link, and every cut part fits 4,000 characters once rendered.
`main` cut its posts at 4,000 with the shared splitter whose counterexample is in GD-01
(`notes/bugclasses/gateway-delivery.md`: a code block's indentation stripped in continuations);
the `@example` feeds that input.
"""

import re

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.config import PlatformSettings
from hermes.gateway.delivery.writes import Lane
from hermes.gateway.platforms.mattermost import MattermostAdapter, render

TOKENS = st.sampled_from(["word", " ", "\n", "**", "`", "```py\n", "\n```\n", "![a](http://x/y.png)", "![](u)", "[",
                          "]", "(", ")", "!", "|", "😀", "    return x\n"])
CODE = "def handle(event):\n" + "".join(f"    if event.kind == {i}:\n        return process(event)\n"
                                         for i in range(200))
LONG = f"Here:\n```python\n{CODE}```\n"


@settings(max_examples=1500, deadline=None)
@given(st.lists(TOKENS, max_size=80).map("".join))
def test_rendering_only_reduces_image_links(source: str) -> None:
    shown = render(source)
    assert len(shown) <= len(source)
    assert shown == re.sub(r"!\[[^\]]*\]\(([^)]+)\)", r"\1", source)   # everything else survives, in place


@settings(max_examples=150, deadline=None)
@given(st.lists(TOKENS, min_size=400, max_size=3000).map("".join))
@example(LONG)
def test_every_cut_part_fits(source: str) -> None:
    adapter = MattermostAdapter("http://127.0.0.1:9", Secret("token"), proxy=None,
                                settings=PlatformSettings(name="mattermost"))
    parts = Lane(adapter).cut(source)
    assert all(len(render(part)) <= 4000 for part in parts)
    if source == LONG:
        assert all("        return process(event)" in part for part in parts[1:-1])
