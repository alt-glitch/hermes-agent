"""GD-01 and GD-02 for Matrix messages (`platforms/matrix/_html.content`).

GD-02 invariant: whatever the model writes, the HTML a Matrix client shows holds only the reply's
own text: no key a converter set a span aside under (`\\x00`, `\\x02`/`\\x03`, a private-use mark)
ever reaches the user, and every tag is closed. Baseline counterexample, reproduced against
`main`: `` `x ```y``` z` `` is shown as `x \\x00MENTION_PROTECTED0\\x00 z`, because `main` set the
fence aside, then the code span around it, and put them back oldest first; and `cost $5 and $$a$$
then $` is shown as maths reading `5 and HERMESTEXDISPLAY0HERMESTEXEND then`, an inline pair having
wrapped the display formula's key; and `` `$x$`` `` as `ERMESTEXINLINE0HERMESTEXEND`, a code span
whose longer closing run starts it late having cut the key's head off (the `@example`s).

GD-01 invariant: a fenced code block arrives whole: its lines, escaped, inside one `<pre><code>`
with its language; and a message never outgrows the homeserver's event: when the body alone fits
the 45,000-byte content budget, so does the whole content (the HTML is dropped first). Every tag
the conversion makes is closed (raw HTML the model wrote is passed through the allowlist as it
was written, as `main` did).
"""

import html
import re
from html.parser import HTMLParser

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.gateway.platforms.matrix.message_html import CONTENT_BUDGET, content, size

TOKENS = ["word", " ", "\n", "\n\n", "**", "*", "_", "__", "`", "```", "```py\n", "\n```\n", "~~~", "> ", "# ", "- ",
          "1. ", "    ", "|", "| a | b |\n|---|---|\n", "[a](http://b)", "<b>", "</b>", "<script>", "&amp;", "&",
          "<", ">", "\\", "$", "$x$", "@alice:example.org", "@room", "😀", "日本", "\x00", "\x02", "\x03", "",
          "\x00MENTION_PROTECTED0\x00", "HERMESTEXINLINE0HERMESTEXEND", "\x02R0\x03", "\x020\x03"]
TEXT = st.lists(st.sampled_from(TOKENS), max_size=40).map("".join)
CODE_LINE = st.text(st.characters(blacklist_characters="`~$\r\n\x02\x03", blacklist_categories=("Cs",)), max_size=30)


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.open: list[str] = []
        self.text: list[str] = []
        self.ok = True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in ("br", "hr"):
            self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        self.ok = self.ok and bool(self.open) and self.open.pop() == tag

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def _shown(formatted: str) -> _Tags:
    tags = _Tags()
    tags.feed(formatted)
    tags.close()
    return tags


@settings(max_examples=400, deadline=None)
@given(text=TEXT)
@example(text="`x ```y``` z`")
@example(text="see `a ```b``` c` and @alice:example.org")
@example(text="cost $5 and $$a$$ then $")
@example(text="`$x$``")
@example(text="<$word$@room> ")
def test_no_span_key_reaches_the_user_and_every_tag_closes(text: str) -> None:
    formatted = content(text).get("formatted_body")
    if formatted is None:
        return
    shown = _shown(formatted)
    if "<" not in text:   # raw HTML the model wrote passes the allowlist as written, as on `main`
        assert shown.ok and not shown.open, formatted
    visible = "".join(shown.text)
    for key in ("\x02", "\x03", "MENTION_PROTECTED", "HERMESTEX"):
        assert visible.count(key) <= text.count(key), (key, formatted)
    marks = {c for c in visible if 0xE000 <= ord(c) < 0xF900}
    assert marks <= set(text), formatted
    assert visible.count("\x00") <= text.count("\x00"), formatted


def test_automatic_mail_links_keep_literal_dollars_and_escape_the_address() -> None:
    for address in ("$word$@room", '$$a"&b$$@example.org', "$x<y$@host"):
        text = f"<{address}> "
        sent = content(text)
        assert sent["body"] == text
        markup = sent["formatted_body"]
        assert "".join(_shown(markup).text) == address + " "
        assert f'<a href="mailto:{html.escape(address)}">' in markup
        assert "data-mx-maths" not in markup
    # A Markdown link label can still be maths even when its target is mail.
    assert '<span data-mx-maths="x">x</span>' in content("[$x$](mailto:a@b)")["formatted_body"]


def test_quoted_span_numbers_remain_literal_even_when_large_or_entity_encoded() -> None:
    for number in ("0", "9" * 100, "1" * 5000):
        literal = f"HERMESTEXINLINE{number}HERMESTEXEND"
        quoted = literal.replace("INLINE", "INL&#73;NE")
        for source in (literal, quoted):
            markup = content(f"{source} and $x$")["formatted_body"]
            assert "".join(_shown(markup).text) == literal + " and x"
            assert markup.count("data-mx-maths") == 1


@settings(max_examples=300, deadline=None)
@given(before=TEXT.filter(lambda t: "```" not in t and "~~~" not in t and "<" not in t),
       lines=st.lists(CODE_LINE, max_size=8),
       language=st.sampled_from(["", "py", "bash", "json"]))
@example(before="Run this:", lines=["ls -la | grep '.py'"], language="bash")
def test_a_fenced_block_arrives_whole(before: str, lines: list[str], language: str) -> None:
    code = "\n".join(lines)
    text = f"{before}\n\n```{language}\n{code}\n```\n\nafter"
    formatted = content(text).get("formatted_body") or ""
    opener = f'<pre><code class="language-{language}">' if language else "<pre><code>"
    blocks = re.findall(re.escape(opener) + r"(.*?)</code></pre>", formatted, re.S)
    # Tabs expanded and blank lines emptied, as `main` kept them; the fence is the last block (the text
    # before it may hold an indented code block of its own).
    kept = "\n".join("" if not line.strip(" ") else line for line in code.expandtabs(4).split("\n"))
    assert [html.unescape(b) for b in blocks[-1:]] == [kept + "\n"], formatted


@settings(max_examples=60, deadline=None)
@given(unit=st.sampled_from(["a", "&", "<", "日", "😀", "**x** ", "`<`", "| a |\n"]), count=st.integers(1, 16_000))
def test_a_message_never_outgrows_the_event(unit: str, count: int) -> None:
    text = (unit * count)[:15_000]
    built = content(text)
    if size({"msgtype": "m.text", "body": built["body"], **({"m.mentions": built["m.mentions"]}
                                                            if "m.mentions" in built else {})}) <= CONTENT_BUDGET:
        assert size(built) <= CONTENT_BUDGET
    if "formatted_body" in built:
        assert html.unescape(re.sub(r"<[^>]+>", "", built["formatted_body"])).strip()
