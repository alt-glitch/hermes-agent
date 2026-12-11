"""GD-02 (per-platform markup conversion and escaping) and GD-01 at Slack's limit, over the Slack
adapter's renderer (`platforms/slack/_format.to_mrkdwn`) and the gateway's cut (`_egress.Lane.cut`)
with Slack's caps.

Invariants: whatever the model writes, the mrkdwn is valid for Slack: outside code, a `<` only
opens a Slack token (`<@U…>`, `<#C…>`, `<!…>`, `<http…|label>`, `<mailto:…>`) and an `&` only an
entity Slack knows; no `<!here>`, `<!channel>` or `<!everyone>` survives to ping a channel; a fenced
code block's body is shown unchanged; no letter or digit is invented, repeated or lost except a
fence's language word and a link's target, which moves in front of its label. Every part the
gateway cuts is at most 39 000 characters once rendered, and keeps its code fences paired.

Baseline counterexample (`main`'s `format_message`, GD-02): ``"`a` \\x00SL0\\x00"`` renders as
``"`a` `a`"``: the reply's own text collides with `main`'s placeholder and the code span is pasted
twice. The `@example` feeds that input.
"""
from __future__ import annotations

import re

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.gateway._egress import Lane
from hermes.gateway.platforms.slack import MAX_LEN, SlackAdapter
from hermes.gateway.platforms.slack._api import Api
from hermes.gateway.platforms.slack._format import to_mrkdwn
from hermes.gateway.platforms.slack._options import Options

TOKENS = st.sampled_from(["word", "x2", " ", "\n", "**", "*", "_", "__", "~~", "`", "```", "```py\n", "\n```\n",
                          "> ", ">> ", "# ", "## ", "<", ">", "&", "&amp;", "&lt;", "<@U1>", "<#C1|gen>",
                          "<!here>", "<!Channel|@channel>", "<https://a.b|site>", "[lbl](https://t.u/v)", "|",
                          "---", "\\", "😀", "日本", "\x00SL0\x00", "\t", "\r\n", "1. ", "- "])
SOUPS = st.lists(TOKENS, max_size=60).map("".join)
# A token the model wrote passes through as written (with whatever it encloses, as on `main`).
SLACK_TOKEN = re.compile(r"<(?:[@#!]|(?:https?|mailto|tel):)[^>\n]+>")


def _outside_code(text: str) -> str:
    return re.sub(r"`[^`]+`", "", re.sub(r"```(?:[^\n]*\n)?[\s\S]*?```", "", text))


def _letters(text: str) -> str:
    """Letters and digits a reader sees: entities and link targets aside."""
    text = re.sub(r"(<|&lt;)(?:[@#!]|https?:|mailto:|tel:)[^<>|\s&]*\|", "<", text)   # `<target|label>`: the label
    text = re.sub(r"&(amp|lt|gt);", " ", text)
    text = re.sub(r"\]\([^()]*(?:\([^()]*\)[^()]*)*\)", "]", text)   # `[label](target)`
    return re.sub(r"[^\w]|_", "", text)


def _fence_words(text: str) -> str:
    return re.sub(r"```[^\s`]+", "```", text)


def _within(inner: str, outer: str) -> bool:
    rest = iter(outer)
    return all(char in rest for char in inner)


@settings(max_examples=1500, deadline=None)
@given(SOUPS)
@example("`a` \x00SL0\x00")
@example("**hi** and \x00SL0\x00")
def test_mrkdwn_is_valid_and_keeps_the_text(source: str) -> None:
    rendered = to_mrkdwn(source)
    plain = SLACK_TOKEN.sub("", _outside_code(rendered))
    assert "<" not in plain, rendered
    assert re.search(r"&(?!(amp|lt|gt);)", plain) is None, rendered
    assert re.search(r"<!(everyone|channel|here)", rendered, re.IGNORECASE) is None, rendered
    shown = _letters(rendered)
    assert _within(shown, _letters(source)), (source, rendered)
    assert _within(_letters(_fence_words(source)), shown), (source, rendered)


@settings(max_examples=300, deadline=None)
@given(st.lists(st.text(st.characters(blacklist_characters="`\r"), max_size=80), max_size=4),
       st.lists(st.sampled_from(["**b**", "*i*", "<", "&", "text", "\n", "# h\n"]), max_size=10).map("".join))
def test_code_blocks_are_shown_unchanged(bodies: list[str], prose: str) -> None:
    source = prose + "".join(f"\n```\n{body}\n```\n{prose}" for body in bodies)
    rendered = to_mrkdwn(source)
    for body in bodies:
        assert f"```\n{body}\n```" in rendered, (body, rendered)


LONG = st.lists(st.sampled_from(["&" * 700, "<" * 400, "word " * 300, "\n```\n" + "code & <x>\n" * 300 + "```\n",
                                 "**bold** ", "\n", "x" * 5000,
                                 "| a | b |\n|---|---|\n| 1 | 2 |\n"]), min_size=20, max_size=120).map("".join)


@settings(max_examples=60, deadline=None)
@given(LONG)
def test_every_cut_part_fits_once_rendered(source: str) -> None:
    lane = Lane(SlackAdapter(Api("http://127.0.0.1:9"), [Secret("xoxb-x")], Secret("xapp-x"), Options()))
    for part in lane.cut(source):
        rendered = to_mrkdwn(part)
        assert len(rendered) <= MAX_LEN
        assert len(re.findall(r"^```", rendered, re.MULTILINE)) % 2 == 0, part[:200]
