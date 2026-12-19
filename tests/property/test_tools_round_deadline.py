"""A parallel round's deadline leaves out the time a person spent answering, and only that (harness 36; `main`
3305cfd2bb, #79719: `excluded_seconds` is the conversation's human wait now minus its value when the batch started).

- With nobody asked, the deadline is `limit` seconds after the start, to the second.
- Each second a person is waited on after the start moves it out by one second; waiting done before the start
  moves nothing (the deadline reads the total at its start and counts the difference).
- More waiting never brings the deadline closer, and time passing never moves it out.
"""

from hypothesis import given
from hypothesis import strategies as st

from hermes.core.units import Seconds
from hermes.tools.registry.deadline import Deadline

times = st.floats(min_value=0, max_value=1e6, allow_nan=False)
limits = st.floats(min_value=0.001, max_value=1e5, allow_nan=False).map(Seconds)
spans = st.floats(min_value=0, max_value=1e5, allow_nan=False)


@given(times, limits, spans, spans)
def test_with_nobody_asked_the_deadline_is_limit_after_the_start(start: float, limit: Seconds, before: float,
                                                                 elapsed: float) -> None:
    due = Deadline(start, limit, before)
    assert abs(due.left(start + elapsed, before) - (limit - elapsed)) <= 1e-6 * max(1.0, start + elapsed)


@given(times, limits, spans, spans, spans)
def test_only_waiting_after_the_start_moves_it_out(start: float, limit: Seconds, before: float, during: float,
                                                   elapsed: float) -> None:
    due = Deadline(start, limit, before)
    now = start + elapsed
    moved = due.left(now, before + during) - due.left(now, before)
    assert abs(moved - during) <= 1e-6 * max(1.0, now, before + during)


@given(times, limits, spans, spans, spans, spans)
def test_waiting_never_brings_it_closer_and_time_never_pushes_it_out(start: float, limit: Seconds, before: float,
                                                                     waited: float, more: float, later: float) -> None:
    due = Deadline(start, limit, before)
    now = start + later
    assert due.left(now, before + waited + more) >= due.left(now, before + waited)
    assert due.left(now + more, before + waited) <= due.left(now, before + waited)
    # A total read before the start (a smaller one than the baseline) is no waiting inside it.
    assert due.left(now, max(0.0, before - more)) == due.left(now, before)
