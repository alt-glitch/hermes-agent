"""Check the decision to discard a reply against the original pure repetition guard."""

import runpy

import pytest
from hypothesis import given
from hypothesis import strategies as st
from main_tree import CHECKOUT, requires_main

from hermes.model.repetition import runaway

pytestmark = requires_main


@pytest.fixture(scope="module")
def guard():
    assert CHECKOUT
    return runpy.run_path(str(CHECKOUT / "agent" / "repetition_guard.py"))


@given(unit=st.text(alphabet="ACGT   \n", min_size=1, max_size=240),
       copies=st.integers(3, 20), leading=st.integers(0, 500))
def test_repeated_blocks_and_distinct_batch_rows(guard, unit: str, copies: int, leading: int) -> None:
    preface = "".join(map(str, range(300)))[:leading]
    for body in (unit * copies, "\n".join(f"{unit} {n}" for n in range(copies))):
        text = preface + body
        assert runaway(text) == guard["is_runaway_repetition"](text)


@pytest.mark.parametrize("width", [1, 7, 113, 4096, 64001])
def test_late_loop_and_distinct_rows_trip_on_the_same_delta(guard, width: int) -> None:
    from hermes.model.repetition import StreamWatch

    original, current = guard["RunawayStreamWatch"](), StreamWatch()
    rows = "".join(f"Record {i} from the report has a shared prefix and a distinct id.\n" for i in range(1300))
    stream = rows + "Back to the start. " * 9000
    for offset in range(0, len(stream), width):
        chunk = stream[offset:offset + width]
        expected = original.feed(chunk)
        assert current.feed(chunk) == expected
        if expected:
            assert offset + width >= len(rows)
            break
    else:
        pytest.fail("the repeated tail went undetected")
