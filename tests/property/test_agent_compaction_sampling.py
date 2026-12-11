"""AC10 (compression produces a lossy transcript), on the summarizer's side: what the summarizer reads
of the compacted rows is bounded, and the bound never costs the oldest or the newest of them.

The rows reach the summarizer as one record each; over 160,000 characters only evenly spaced runs of
records are sent, each gap named by a marker. The cap applies to the records joined as one text with
their gap markers, a text no request carries whole (each record travels as its own message), so the
property is stated on `_sample.sample` and `_sample.bound` directly: no request-level observation
can see the joined length. The joined text is rebuilt here, independently of the sampler's own
bookkeeping, from the runs it returns.

- Every run is whole records in order (a record is sent as it is, or cut in its middle when it alone
  is longer than a run's share); runs never overlap or touch.
- The first record and the newest are always sent; under the cap everything is sent unchanged.
- Rebuilt with its gap markers, the text is never longer than the cap.
- A previous summary over the cap keeps its head and its tail, and the cap.
"""
from __future__ import annotations

import random

from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes.agent.compaction.summary_input import bound, sample

GAP = "\n\n...[records {first:,}-{last:,}: {elided:,} chars elided — recover via session_search]...\n\n"


def joined(records: list[str], runs: list[tuple[int, list[str]]]) -> str:
    parts, cursor = [], 0
    for start, shown in runs:
        if start > cursor:
            seps = start - cursor + (1 if cursor else 0)
            elided = sum(len(r) for r in records[cursor:start]) + 2 * seps
            parts.append(GAP.format(first=cursor + 1, last=start, elided=elided))
        parts.append("\n\n".join(shown))
        cursor = start + len(shown)
    return "".join(parts)


def record(n: int, size: int) -> str:
    return (f"[TOOL RESULT call_{n}]: " + "word " * size)[: max(size, 1)]


RECORDS = st.lists(st.one_of(st.integers(1, 400), st.integers(1, 40_000)), min_size=1, max_size=300).map(
    lambda sizes: [record(n, size) for n, size in enumerate(sizes)])


WIDENED = [41, 388, 293, 22, 356, 194, 360, 115, 112, 260, 236, 310, 199, 331, 214, 308, 366, 51, 343, 121, 194, 66,
           143, 133, 239, 206, 168, 72, 238]


@settings(max_examples=300, deadline=None)
@given(records=RECORDS, cap=st.one_of(st.sampled_from([2_000, 9_999, 50_000, 160_000]), st.integers(1_000, 4_000)))
# Found (by a search of small caps) against a widening pass that trusts its own estimate, without the
# exact re-check: a gap's first index gains a digit and the text ends one character past the cap.
@example(records=[record(n, size) for n, size in enumerate(WIDENED)], cap=1_756)
def test_sampled_input_is_capped_and_keeps_both_ends(records: list[str], cap: int) -> None:
    runs = sample(records, cap)
    total = sum(map(len, records)) + 2 * (len(records) - 1)
    if total <= cap:
        assert runs == [(0, records)]
        return
    assert runs[0][0] == 0, "the oldest record is not sent"
    assert runs[-1][0] + len(runs[-1][1]) == len(records), "the newest record is not sent"
    cursor = -1
    for start, shown in runs:
        assert start > cursor, "runs overlap or touch"
        for offset, text in enumerate(shown):
            original = records[start + offset]
            head, cut, tail = text.partition("⟪HERMES-CONTEXT-COMPRESSION: ")
            assert text == original or (len(text) < len(original) and original.startswith(head)
                                        and (not cut or original.endswith(tail.split("⟫", 1)[1])))
        cursor = start + len(shown)
    assert len(joined(records, runs)) <= cap


TEXT = st.builds(lambda n, seed: "".join(random.Random(seed).choices("ab \n", k=n)), st.integers(1, 6_000),
                 st.integers(0, 2**16))


@settings(max_examples=200, deadline=None)
@given(text=TEXT, cap=st.integers(400, 4_000))
def test_previous_summary_keeps_head_and_tail_within_cap(text: str, cap: int) -> None:
    bounded = bound(text, cap)
    if len(text) <= cap:
        assert bounded == text
        return
    assert len(bounded) <= cap
    head, _, tail = bounded.partition("\n\n...[summary input truncated: omitted ")
    assert text.startswith(head) and tail, "the head is not the text's own"
    kept = tail.split("chars from the middle to keep compression prompt bounded]...\n\n", 1)[1]
    assert text.endswith(kept), "the tail is not the text's own"
