"""One truth table for scalars (UNS-4 booleans, KB-6 integer caps, CRON-3 duration bounds)."""

from __future__ import annotations

import math

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from hermes_core import scalars

words = st.sampled_from(sorted(scalars.TRUE_WORDS | scalars.FALSE_WORDS))
spelled_words = st.tuples(words, st.sampled_from(["", " ", "\t"]), st.sampled_from([str.lower, str.upper, str.title])
                          ).map(lambda t: t[1] + t[2](t[0]) + t[1])
anything = st.one_of(st.none(), st.booleans(), st.integers(), st.floats(), st.text(max_size=12), spelled_words,
                     st.lists(st.integers(), max_size=2), st.dictionaries(st.text(max_size=2), st.integers(), max_size=1))


@settings(max_examples=500)
@given(anything)
@example(0)            # xai storage: `enabled: 0` left storage on
@example("disabled")   # connectors: "disabled" read as True
@example(2)            # bot_loop_guard: 2 read as False
@example(float("nan"))
def test_a_boolean_means_one_thing_whatever_the_default(value: object) -> None:
    on_true, on_false = scalars.parse_bool(value, True), scalars.parse_bool(value, False)
    assert isinstance(on_true, bool) and isinstance(on_false, bool)
    known = (isinstance(value, (bool, int)) or (isinstance(value, float) and not math.isnan(value))
             or (isinstance(value, str) and value.strip().lower() in scalars.TRUE_WORDS | scalars.FALSE_WORDS))
    if known:
        assert on_true == on_false  # a recognised value never depends on the default
    else:
        assert (on_true, on_false) == (True, False)  # an unrecognised one always does
    if isinstance(value, str) and known:
        assert on_true == (value.strip().lower() in scalars.TRUE_WORDS)
    if isinstance(value, (bool, int, float)) and known:
        assert on_true == bool(value)


@settings(max_examples=500)
@given(anything, st.integers(-5, 5), st.one_of(st.none(), st.integers(-10, 0)), st.one_of(st.none(), st.integers(0, 10)))
@example("2", 0, None, None)   # kanban max_spawn: "2" made every tick raise TypeError
@example(True, 3, None, None)  # _cap_int accepted True as 1
def test_an_integer_setting_is_an_int_in_range_or_the_default(value: object, default: int,
                                                              lo: int | None, hi: int | None) -> None:
    result = scalars.parse_int(value, default, lo=lo, hi=hi)
    assert type(result) is int
    in_range = (lo is None or result >= lo) and (hi is None or result <= hi)
    assert in_range or result == default
    if isinstance(value, bool):
        assert result == default
    if type(value) is int and in_range and result != default:
        assert result == value
    if type(value) is int:
        assert scalars.parse_int(f" {value} ", default, lo=lo, hi=hi) == result  # text and number agree


units = st.sampled_from([("s", 1), ("m", 60), ("min", 60), ("h", 3600), ("hours", 3600), ("d", 86400), ("w", 604800)])


@settings(max_examples=300)
@given(st.lists(st.tuples(st.integers(0, 10_000), units), min_size=1, max_size=3), st.sampled_from(["", " ", ", "]))
def test_a_duration_is_the_sum_of_its_parts(parts: list, joiner: str) -> None:
    text = joiner.join(f"{amount}{unit}" for amount, (unit, _) in parts)
    total = sum(amount * factor for amount, (_, factor) in parts)
    if 0 < total <= scalars.MAX_DURATION_SECONDS:
        assert scalars.parse_duration(text) == total
    else:
        with pytest.raises(ValueError):
            scalars.parse_duration(text)


@settings(max_examples=300)
@given(st.one_of(st.text(max_size=12), st.integers(), st.floats(), st.none(), st.booleans()))
@example("999999999d")  # cron: OverflowError, not ValueError
@example("0m")          # cron: accepted, then fired on every tick
def test_a_duration_is_positive_and_bounded_or_refused(text: object) -> None:
    try:
        seconds = scalars.parse_duration(text)
    except ValueError:
        return
    assert 0 < seconds <= scalars.MAX_DURATION_SECONDS
