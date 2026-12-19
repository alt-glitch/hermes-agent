"""Properties of one-time codes in ``hermes.core.redact`` (harness invariant 49).

A verification code the browser vault entered is masked only where it stands as a whole run (no letter or digit
touching it), only in output of the page it was entered on, and only until it expires. Six digits are also PR
numbers, order ids and counts: ``#1482913`` and ``4829130`` stay as they are while ``482913`` is current, and
nothing is masked once the code expired or on another page. The rest of the text is never touched, the result is
stable under a second pass, and a stream in any chunking redacts as the whole text does.
"""

import itertools
import re
import string

from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.core.redact import Mode, OneTimeCode, OneTimeCodes, Redactor

ORIGIN = "https://login.example"
MASK = "«redacted-secret»"
NOW, EXPIRES = 1_000.0, 1_600.0

codes = st.text(string.digits, min_size=4, max_size=8)
# Pieces of the text around the code: digits and letters glue onto it, the rest separate it.
pieces = st.lists(st.one_of(codes, st.text(string.digits, min_size=1, max_size=3),
                            st.sampled_from(["#", " ", "\n", "-", "=", "&", '"', "_", ".", "PR ", "order ", "a", "Z",
                                             "%22", "code: "])), max_size=12)


def _whole(text: str, code: str) -> list[tuple[int, int]]:
    """Where *code* stands with no letter or digit on either side (the model's own reading of the rule)."""
    found, i = [], text.find(code)
    while i >= 0:
        before, after = text[i - 1:i], text[i + len(code):i + len(code) + 1]
        if not (before.isalnum() or after.isalnum()):
            found.append((i, i + len(code)))
        i = text.find(code, i + 1)
    return found


def _expected(text: str, code: str) -> str:
    out, last = [], 0
    for start, end in _whole(text, code):
        if start < last:  # overlapping runs of a repeated digit: the first wins, as the engine's merge does
            continue
        out += [text[last:start], MASK]
        last = end
    return "".join(out) + text[last:]


def _redactor(code: str, *, origin: str | None = ORIGIN, now: float = NOW) -> Redactor:
    return Redactor(codes=OneTimeCodes([OneTimeCode(code, ORIGIN, EXPIRES)], origin=origin, now=now))


def _no_overlaps(text: str, code: str) -> bool:
    spans = _whole(text, code)
    return all(a[1] <= b[0] for a, b in itertools.pairwise(spans))


@settings(max_examples=1500)
@given(codes, pieces, st.data())
def test_a_current_code_is_masked_as_a_whole_run_only(code: str, parts: list[str], data: st.DataObject) -> None:
    text = "".join(parts[: data.draw(st.integers(0, len(parts)))]) + code + "".join(parts)
    if "%" in text or not _no_overlaps(text, code):  # decoded spellings: the next property
        return
    if str(Redactor().redact(text, Mode(force=True))) != text:
        return  # the text is a secret without the code (32 digits, a dot, 16 more is a Zhipu key, as in main)
    redactor = _redactor(code)
    out = str(redactor.redact(text, Mode(force=True)))
    assert out == _expected(text, code)
    assert str(redactor.redact(out, Mode(force=True))) == out


@settings(max_examples=500)
@given(codes, st.sampled_from(["#{}", "PR #{}", "issue #1{}", "order {}0", "v{}", "{}a", "x{}y"]))
def test_digits_that_only_contain_the_code_are_left_alone(code: str, shape: str) -> None:
    text = shape.format(code)
    expected = text if any(ch.isalnum() for ch in (shape.split("{}")[0][-1:] + shape.split("{}")[1][:1])) \
        else text.replace(code, MASK)
    assert str(_redactor(code).redact(text, Mode(force=True))) == expected


@settings(max_examples=500)
@given(codes, st.sampled_from(["{}", "code={}", "Your code is {}.", '"{}"', "%22{}%22"]))
def test_outside_its_page_or_after_it_expires_nothing_is_masked(code: str, shape: str) -> None:
    text = shape.format(code)
    assert str(_redactor(code, origin="https://github.com").redact(text, Mode(force=True))) == text
    assert str(_redactor(code, now=EXPIRES).redact(text, Mode(force=True))) == text
    assert code not in str(_redactor(code, now=EXPIRES - 1).redact(text, Mode(force=True)))
    assert code not in str(_redactor(code, origin=None).redact(text, Mode(force=True)))  # page unknown: masked


@settings(max_examples=300)
@given(codes, pieces, st.lists(st.integers(1, 7), min_size=1, max_size=20))
def test_a_stream_in_any_chunking_redacts_as_the_whole(code: str, parts: list[str], cuts: list[int]) -> None:
    text = "".join(parts) + "\n" + code + "\n" + "".join(parts) + "\n"
    redactor = _redactor(code)
    stream, out, i = redactor.stream(Mode(force=True)), [], 0
    for size in cuts * (len(text) // max(1, sum(cuts)) + 1):
        out.append(stream.feed(text[i:i + size]))
        i += size
        if i >= len(text):
            break
    out.append(stream.feed(text[i:]))
    out.append(stream.flush())
    assert "".join(out) == str(redactor.redact(text, Mode(force=True)))


def test_a_number_equal_to_a_current_code_is_masked_in_structured_output() -> None:
    walked = _redactor("482913").walk({"code": 482913, "pr": 4829130, "items": [482913, 1482913]})
    assert walked == {"code": "***", "pr": 4829130, "items": ["***", 1482913]}
    assert re.search("482913", str(_redactor("482913", now=EXPIRES).walk({"code": 482913})))
