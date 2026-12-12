"""AC15: a truncated, dropped or repaired streamed tool call never executes with altered arguments.

The chat-completions accumulator folds generated streams of one tool call: the JSON arguments cut
into random chunks, or cut short at any offset, with any finish reason. A complete call comes out
with arguments whose value is exactly the model's and whose text is valid JSON (it is replayed on
every later request). A cut call is either reported as truncated (never dispatched) or carries text
that does not parse, which dispatch refuses before any handler runs: nothing repairs it into
different values.
"""

import json

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.model import Finish, canonical_arguments
from hermes.model.types import TruncatedCall
from hermes.model.wire.chat import Accumulator

TRICKY = st.text(alphabet=st.sampled_from(list('ab }]{[",\\:\n\N{LINE SEPARATOR}é')), max_size=12)
SCALARS = st.one_of(TRICKY, st.integers(), st.floats(allow_nan=False, allow_infinity=False), st.booleans(), st.none())
VALUES = st.recursive(SCALARS, lambda inner: st.lists(inner, max_size=3) | st.dictionaries(TRICKY, inner, max_size=3),
                      max_leaves=8)
ARGS = st.dictionaries(TRICKY, VALUES, max_size=4)
FINISH = st.sampled_from([None, "tool_calls", "stop", "length"])


def chunks_of(text: str, cuts: list[int]) -> list[str]:
    points = sorted({min(c, len(text)) for c in cuts})
    return [text[a:b] for a, b in zip([0, *points], [*points, len(text)], strict=True) if text[a:b]]


def stream(pieces: list[str], finish: str | None):
    acc = Accumulator()
    acc.feed({"choices": [{"index": 0, "delta": {"tool_calls": [
        {"index": 0, "id": "c1", "type": "function", "function": {"name": "write_file", "arguments": ""}}]}}]})
    for piece in pieces:
        acc.feed({"choices": [{"index": 0, "delta": {"tool_calls": [{"index": 0, "function": {"arguments": piece}}]}}]})
    acc.feed({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
    return acc.finish_turn()


def strict_loads(text: str):
    def refuse(constant: str):
        raise ValueError(f"{constant} is not JSON")
    return json.loads(text, parse_constant=refuse)


@given(args=ARGS, cuts=st.lists(st.integers(0, 400), max_size=6), finish=st.sampled_from(["tool_calls", "stop"]))
def test_a_complete_call_keeps_its_exact_value_in_any_chunking(args, cuts, finish) -> None:
    text = json.dumps(args, ensure_ascii=False)
    turn = stream(chunks_of(text, cuts), finish)
    assert turn.truncated == () and len(turn.tool_calls) == 1
    assert strict_loads(turn.tool_calls[0].arguments) == args


@given(args=ARGS, cut=st.integers(0, 400), finish=FINISH)
@example(args={"path": "a.py", "content": "x = [1, 2, ]"}, cut=38, finish="tool_calls")
def test_a_cut_call_is_never_dispatched_with_other_values(args, cut, finish) -> None:
    text = json.dumps(args, ensure_ascii=False)
    prefix = text[:min(cut, len(text) - 1)]
    turn = stream(chunks_of(prefix, [cut // 2]), finish)
    if turn.finish is Finish.LENGTH:
        assert turn.tool_calls == () and turn.truncated == (TruncatedCall("c1", "write_file"),)
        return
    (call,) = turn.tool_calls
    if not prefix:
        assert call.arguments == "{}"  # no arguments at all: a no-argument call, as models send them
        return
    assert call.arguments == prefix  # passed through untouched: dispatch's parse refuses it
    try:
        value = strict_loads(prefix) if prefix.strip() else {}
    except ValueError:
        return
    assert value == args  # only reachable when nothing was cut


@example(text='{"x": 1e400}')
@example(text='{"x": NaN}')
@given(text=st.sampled_from(['{"x": 1e400}', '{"x": -Infinity}', '{"a": 1.5e308, "b": [1e999]}']))
def test_canonical_form_is_valid_json_or_absent(text) -> None:
    canonical = canonical_arguments(text)
    assert canonical is None or strict_loads(canonical) is not None


@given(whitespace=st.text(alphabet=" \r\n\t", max_size=24))
def test_no_arguments_before_eof_is_not_permission_to_run_an_empty_call(whitespace: str) -> None:
    interrupted = stream([whitespace], None)
    assert interrupted.partial and not interrupted.tool_calls
    confirmed = stream([whitespace], "tool_calls")
    assert len(confirmed.tool_calls) == 1 and confirmed.tool_calls[0].arguments == "{}"


@given(cuts=st.lists(st.integers(0, 400), max_size=6))
def test_a_loop_can_leave_valid_json_but_no_confirmation(cuts: list[int]) -> None:
    raw = json.dumps({"content": "again and again " * 100})
    pieces = chunks_of(raw, cuts)
    interrupted = stream(pieces, None)
    assert interrupted.partial and not interrupted.tool_calls
    confirmed = stream(pieces, "tool_calls")
    assert len(confirmed.tool_calls) == 1 and confirmed.tool_calls[0].arguments == raw
    assert stream(['{"ok": true}'], None).tool_calls[0].arguments == '{"ok": true}'
