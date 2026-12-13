"""The background process as a value (`hermes.core.background`): a finished state written as `main`'s receipt
fields (`exit_code`, `completion_reason`, `termination_source` in `logs/process-results/<id>.json`) and read back
says the same three words, so a result saved by this build or by `main` reads the same after a restart; an exit
status the backend reports means a signal exactly when it is negative; ids are `main`'s `proc_<12 hex>` only."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from hermes.core.background import (
    Exited,
    Lost,
    Signalled,
    completion_reason,
    ended,
    exit_code,
    from_receipt,
    new_proc_id,
    proc_id,
    termination_source,
)

WHEN = st.floats(0, 4e9, allow_nan=False)
STATES = st.one_of(
    st.builds(lambda c, at: Exited(code=c, at=at), st.integers(0, 255), WHEN),
    st.builds(lambda s, c, by, at: Signalled(signal=s, code=c, stopped_by=by, at=at), st.integers(1, 31),
              st.integers(-31, 160), st.sampled_from([None, "model", "user", "session_close", "shutdown"]), WHEN),
    st.builds(lambda cause, at: Lost(cause=cause, at=at), st.sampled_from(["backend_gone", "owner_died"]), WHEN),
)


def _words(state) -> tuple[int, str, str]:
    return exit_code(state), completion_reason(state), termination_source(state)


@given(STATES)
def test_a_receipt_read_back_says_what_was_written(state) -> None:
    words = _words(state)
    again = from_receipt(*words, state.at)
    assert _words(again) == words or (words[1] == "exited" and words[0] < 0)   # a signal nobody sent reads as one
    assert again.at == state.at


@given(st.integers(-64, 300), WHEN)
def test_a_negative_status_is_a_signal_and_any_other_an_exit(code: int, at: float) -> None:
    state = ended(code, at)
    assert isinstance(state, Signalled if code < 0 else Exited) and exit_code(state) == code
    assert completion_reason(state) == "exited" and termination_source(state) == ""


def test_main_s_other_words_read_as_this_builds() -> None:
    assert from_receipt(137, "killed", "env_closed", 1.0) == Signalled(signal=9, code=137, stopped_by="session_close",
                                                                        at=1.0)
    assert from_receipt(-15, "killed", "something new", 1.0).stopped_by == "model"
    assert from_receipt(0, "killed", "process.stop", 1.0).signal == 15            # no signal in the status: TERM
    assert from_receipt(-1, "lost", "", 2.0) == Lost(cause="backend_gone", at=2.0)
    assert from_receipt(-9, "exited", "", 2.0) == Signalled(signal=9, code=-9, stopped_by=None, at=2.0)


def test_ids_are_mains_form_only() -> None:
    minted = new_proc_id()
    assert proc_id(minted) == minted and len(minted) == 17
    for bad in ("proc_", "proc_ABCDEF012345", "proc_0123456789abc", "x_0123456789ab", " proc_0123456789ab"):
        with pytest.raises(ValueError):
            proc_id(bad)
