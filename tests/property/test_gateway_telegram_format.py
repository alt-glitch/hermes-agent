"""GD-02 (per-platform markup conversion and escaping) and GD-01 at the platform's limit, over the
Telegram adapter's renderer (`platforms/telegram/_format.to_html`) and the gateway's cut
(`_egress.Lane.cut`) with Telegram's caps.

Invariants: whatever the model writes, the HTML is valid for Telegram's parser: only the tags it
accepts, each closed in order, attributes only `href` on `a`, `class` on `code` and `expandable` on
`blockquote`, no raw `<`, `>` or `&` in text; no letter or digit is invented, repeated or moved, and
none is lost except where `main` showed it gone too (a link's target, a fence's language word; tables,
which `main` regroups per row, are left out of the soups); every part the gateway cuts fits 4096
UTF-16 code units once rendered.

Baseline counterexample (`notes/bugclasses/gateway-delivery.md` GD-02): `main`'s
`to_markdown_v2("\\n> word\\n- item\\x00PH0\\x00")` duplicates content through a placeholder collision;
the `@example` feeds that input.
"""
from __future__ import annotations

import re
from html.parser import HTMLParser

from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from hermes.core.secret import Secret
from hermes.core.text import utf16_len
from hermes.gateway._egress import Lane
from hermes.gateway.platforms.telegram import TelegramAdapter
from hermes.gateway.platforms.telegram._bot import Bot
from hermes.gateway.platforms.telegram._format import to_html, to_plain

ALLOWED = {"b": set(), "i": set(), "s": set(), "code": {"class"}, "pre": set(), "a": {"href"},
           "blockquote": {"expandable"}, "tg-spoiler": set()}
TOKENS = st.sampled_from(["word", " ", "\n", "**", "__", "*", "_", "~~", "`", "```", "```py\n", "\n```\n", "> ",
                          "# ", "<", ">", "&", "&amp;", "😀", "\x00PH0\x00", "- ", "1. ", "|", "\\", "[", "]", "(",
                          ")", "x2"])
SOUPS = st.lists(TOKENS, max_size=60).map("".join)
TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$")


class Checker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: list[str] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ALLOWED or any(name not in ALLOWED[tag] for name, _ in attrs):
            self.errors.append(f"tag {tag} {attrs}")
        self.stack.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if not self.stack or self.stack.pop() != tag:
            self.errors.append(f"unbalanced {tag}")

    def handle_entityref(self, name: str) -> None:
        if name not in ("amp", "lt", "gt", "quot"):
            self.errors.append(f"entity {name}")

    def handle_data(self, data: str) -> None:
        if "<" in data or ">" in data:
            self.errors.append(f"raw angle bracket in {data!r}")


def _alnum(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "", text)


def _shown_at_least(source: str) -> str:
    """The source without what `main` showed gone: link targets (`[a](b)` shows `a`) and the word
    after a ``` (a fence's language, when the fence closes)."""
    return re.sub(r"```[^\s`]*", "", re.sub(r"\]\([^()]*(?:\([^()]*\)[^()]*)*\)", "]", source))


def _within(inner: str, outer: str) -> bool:
    """`inner` is `outer` with some characters left out, the rest in order."""
    rest = iter(outer)
    return all(char in rest for char in inner)


@settings(max_examples=1500, deadline=None)
@given(SOUPS)
@example("\n> word\n- item\x00PH0\x00")
def test_html_is_valid_and_keeps_the_text(source: str) -> None:
    rendered = to_html(source)
    checker = Checker()
    checker.feed(rendered)
    checker.close()
    assert not checker.errors and not checker.stack, (rendered, checker.errors, checker.stack)
    assert re.search(r"&(?!(amp|lt|gt|quot);)", rendered) is None, rendered
    assume(not any(TABLE_RULE.match(line) for line in source.split("\n")))
    shown = _alnum(to_plain(source))
    assert _within(shown, _alnum(source)), (shown, source)
    assert _within(_alnum(_shown_at_least(source)), shown), (shown, source)


@settings(max_examples=200, deadline=None)
@given(st.lists(TOKENS, min_size=200, max_size=1500).map("".join))
def test_every_cut_part_fits_once_rendered(source: str) -> None:
    lane = Lane(TelegramAdapter(Bot(Secret("0:x"), "http://127.0.0.1:9")))
    for part in lane.cut(source):
        assert utf16_len(to_html(part)) <= 4096
