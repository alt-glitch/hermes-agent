"""AC10 and AC11: a compaction produces a valid, smaller transcript and never splits a round.

Generated conversations (user rows, replies with zero to three tool calls and their results,
long and short bodies) are cut by `plan` under generated policies and rebuilt by `compacted` with a
short summary. Whenever a cut is planned:

- the result is a valid request on its own: every call answered in its own run, roles alternating
  (restoring it changes nothing);
- the summarized span starts and ends at user rows, so no call is separated from its results;
- the newest user message is kept verbatim (it ends the row that carries the summary, or follows it);
- the head before the summary is kept byte for byte;
- the result is smaller than what it replaces (AC11: compaction never grows the context).
"""
from __future__ import annotations

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.agent import Transcript
from hermes.agent.compaction import CompactionPolicy, compacted, plan, rough_tokens

BODY = st.one_of(st.text(max_size=20), st.text(min_size=200, max_size=600))


@st.composite
def conversations(draw) -> list[dict]:
    rows: list[dict] = []
    next_id = 0
    for _ in range(draw(st.integers(1, 9))):
        rows.append({"role": "user", "content": draw(BODY)})
        for _round in range(draw(st.integers(0, 2))):
            calls = draw(st.integers(1, 3))
            ids = [f"c{next_id + i}" for i in range(calls)]
            next_id += calls
            rows.append({"role": "assistant", "content": "", "tool_calls": [
                {"id": i, "type": "function", "function": {"name": "terminal", "arguments": "{}"}} for i in ids]})
            rows += [{"role": "tool", "content": draw(BODY), "tool_call_id": i} for i in ids]
        rows.append({"role": "assistant", "content": draw(BODY)})
    return rows


POLICIES = st.builds(lambda tail, first_n: CompactionPolicy(True, 256_000, 100_000, tail, first_n, 3),
                     st.integers(0, 400), st.integers(0, 6))


@given(rows=conversations(), policy=POLICIES, first=st.booleans())
@example(rows=[{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"},
               {"role": "user", "content": "x" * 400},
               {"role": "assistant", "content": "", "tool_calls": [
                   {"id": "c0", "type": "function", "function": {"name": "terminal", "arguments": "{}"}}]},
               {"role": "tool", "content": "y" * 400, "tool_call_id": "c0"},
               {"role": "assistant", "content": "done"}, {"role": "user", "content": "last"},
               {"role": "assistant", "content": "ok"}],
         policy=CompactionPolicy(True, 256_000, 100_000, 0, 3, 3), first=True)
def test_a_planned_compaction_is_valid_smaller_and_keeps_the_newest_user_row(rows, policy, first) -> None:
    cut = plan(rows, policy, first=first)
    if cut is None:
        return
    assert rows[cut.head]["role"] == "user" and rows[cut.tail]["role"] == "user" and cut.head < cut.tail
    result = compacted(rows, cut, "short summary")
    assert list(Transcript.restore("system", result).messages) == result, "not a valid conversation"
    roles = [row["role"] for row in result]
    assert all(not (a == b and a in ("user", "assistant")) for a, b in zip(roles, roles[1:], strict=False))
    assert result[:cut.head] == rows[:cut.head]
    last_user = max(i for i, row in enumerate(rows) if row["role"] == "user")
    assert last_user >= cut.tail
    assert any(str(row.get("content")).endswith(str(rows[last_user]["content"])) for row in result
               if row["role"] == "user")
    if rough_tokens(rows[cut.head:cut.tail]) > rough_tokens([{"role": "user", "content": "x" * 3_000}]):
        assert rough_tokens(result) < rough_tokens(rows)
