"""Check the decision to discard a reply against the original pure repetition guard."""

import runpy

import pytest
from hypothesis import given
from hypothesis import strategies as st
from main_tree import CHECKOUT, requires_main

from hermes.agent.repetition import runaway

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
