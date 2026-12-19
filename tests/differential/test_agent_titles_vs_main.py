"""A title model's reply judged as `main` judges it, on generated replies to generated openers.

The `title_generation` side call names a session from the user's first message; its reply decides the title
the session list shows. `main`'s fixes shaped how a reply is read: JSON first, then a loose `"title"` scan, then
the first prose line without `Title:` or a `<think>` block (#83903, #91927); a payload the token cap cut off
is no title (#83903); a JSON title a reasoning model left in its reasoning counts (#82291); an answer instead
of a name is rejected on its words or, in CJK, its length and sentence punctuation (5df2ed7c7b, f9120772ba,
b6abc6fdbd, 3ca9de14d3); the prompt's own examples are rejected; and UTF-8 the model returned through a
single-byte code page, whole (d9563b9213) or byte-spelled among intact words (485b8eecd2, #149025), is restored
to the characters the user typed, never to ones they did not (b503831e58), or the reply is refused.
Each case's title (or none) must be `main`'s.
"""

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.agent.titles import judge

pytestmark = requires_baseline

_MAIN = """
import json, sys
from types import SimpleNamespace
from agent import title_generator as t
out = []
for case in json.load(sys.stdin):
    message = SimpleNamespace(content=case["content"], reasoning_content=case["reasoning"], reasoning=None)
    source = t.build_title_input(case["source"])
    raw = t._extract_title_text(message.content or "") or t._title_from_reasoning(message)
    title = t._clean_title(raw, source)
    if title is not None and (t._is_answer_shaped(" ".join(raw.split())) or t._is_prompt_example_echo(title)):
        title = None
    out.append(title)
print(json.dumps(out))
"""

# Titles as a user of each script would get them, and the opener they were asked for.
_TITLES = (("Salutation amicale à Hugo", "Dis bonjour à Hugo de ma part"),
           # Turkish, its dotless i (U+0131) spelled as an escape
           ("Arkadaş\u0131mla buluşma plan\u0131", "Arkadaş\u0131mla buluşma plan\u0131 yapal\u0131m"),
           ("Ăştia sunt prietenii mei", "Ăştia sunt prietenii mei, ajută-mă"),
           ("Sửa lỗi đăng nhập", "Sửa lỗi đăng nhập trên điện thoại"),
           ("Größe der Datei prüfen", "Bitte die Größe der Datei prüfen"),
           ("修复登录按钮", "帮我修复登录按钮的问题"),
           ("Fix login on mobile", "the login button is broken on mobile"),
           ("Πρόγραμμα ταξιδιού", "Φτιάξε πρόγραμμα ταξιδιού"))
_CODEPAGES = ("cp1252", "cp1250", "latin-1", "cp1253", "cp1254")


def _damaged(title: str, codepage: str) -> str:
    """The title's UTF-8 bytes read back through a single-byte code page (bytes it lacks stay as they were)."""
    return "".join(ch.encode().decode(codepage, errors="ignore") or ch if ord(ch) > 0x7F else ch for ch in title)


def _spelled(title: str, codepages: list[str]) -> str:
    """Some non-ASCII characters spelled byte by byte, each byte in a code page of its own, the rest intact."""
    out = []
    for n, ch in enumerate(title):
        raw = ch.encode()
        if ord(ch) > 0x7F and n % 2 == 0:
            glyphs = [bytes([b]).decode(codepages[k % len(codepages)], errors="ignore") for k, b in enumerate(raw)]
            out.append("".join(glyphs) if all(glyphs) else ch)
        else:
            out.append(ch)
    return "".join(out)


@st.composite
def _case(draw: st.DrawFn) -> dict[str, str]:
    title, opener = draw(st.sampled_from(_TITLES))
    form = draw(st.sampled_from(("clean", "whole", "spelled", "foreign")))
    if form == "whole":
        title = _damaged(title, draw(st.sampled_from(_CODEPAGES)))
    elif form == "spelled":
        title = _spelled(title, draw(st.lists(st.sampled_from(_CODEPAGES), min_size=1, max_size=3)))
    elif form == "foreign":   # the opener shares none of the title's characters
        opener = draw(st.sampled_from([o for _, o in _TITLES]))
    if draw(st.booleans()):
        title = draw(st.sampled_from((title, "Fix login button on mobile", "(Code changes)", "Friendly greeting",
                                      "I don't have any context on that, but here is what you could try first",
                                      "这是一个很长的回答\uff0c因为模型没有给出标题而是直接回答了用户的问题。我们来看看吧",
                                      "这是一个很长的标题没有任何标点符号但是它的字数超过了允许的范围很多很多很多字",
                                      "a" * 90, "")))
    wrap = draw(st.sampled_from(('{"title": "%s"}', '```json\n{"title": "%s"}\n```', "Title: %s", '"%s"',
                                 "<think>let me think</think>\n%s", '{"title": "%s', "%s.", "prose\n%s",
                                 "<thinking>planning</thinking>\n%s", "<reasoning>x</reasoning>%s",
                                 "<THINK>shout</THINK>\n%s", "<think>never closed\n%s",
                                 '{"other": 1, "title": "%s"}', "")))
    content = wrap.replace("%s", title.replace('"', '\\"'))
    reasoning = draw(st.sampled_from(("", '{"title": "%s"}'.replace("%s", title), "thinking about it")))
    return {"content": content, "reasoning": reasoning, "source": opener}


@given(cases=st.lists(_case(), min_size=60, max_size=60))
@settings(max_examples=5, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
def test_a_reply_becomes_mains_title(cases):
    theirs = run_baseline(_MAIN, cases)
    ours = [(judge(c["content"], c["reasoning"], source=c["source"]) or (None,))[0] for c in cases]
    assert list(zip(cases, ours, strict=True)) == list(zip(cases, theirs, strict=True))
