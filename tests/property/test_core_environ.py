"""ENV-READ (`hermes.core.environ`): one reader for every environment variable, typed by its key.

An unset, blank or unparsable value reads as None, the same for every caller ("set" means "parses"); a value
that parses reads as the parser's type; nothing reads the process environment, only the mapping handed in.
"""

import math
from pathlib import Path

from hypothesis import example, given
from hypothesis import strategies as st

from hermes.core import environ as E
from hermes.core.secret import Secret

blank = st.text(" \t\n", max_size=3)


@given(st.one_of(st.none(), blank))
def test_unset_or_blank_is_none_and_not_set(raw: str | None) -> None:
    env = {} if raw is None else {"X": raw}
    for parse in (E.as_text, E.as_flag, E.as_int, E.as_seconds, E.as_path, E.as_number):
        var = E.EnvVar("X", parse)
        assert E.read(env, var) is None and not E.is_set(env, var)


@given(st.integers(-10**12, 10**12), blank, blank)
def test_integers_read_with_their_sign_and_nothing_else_does(n: int, left: str, right: str) -> None:
    var = E.EnvVar("N", E.as_int)
    assert E.read({"N": f"{left}{n}{right}"}, var) == n
    assert E.read({"N": f"{n}.5"}, var) is None
    assert E.read({"N": "١٢"}, var) is None  # Arabic-Indic digits are decimal to Python, not to a shell


@given(st.sampled_from(["1", "true", "YES", "on", " y "]), st.sampled_from(["0", "false", "No", "off"]))
def test_flags_read_the_shared_words_and_any_other_word_is_unset(yes: str, no: str) -> None:
    var = E.EnvVar("F", E.as_flag)
    assert E.read({"F": yes}, var) is True and E.read({"F": no}, var) is False
    assert E.read({"F": "maybe"}, var) is None and not E.is_set({"F": "maybe"}, var)


@given(st.floats(allow_nan=True, allow_infinity=True))
@example(math.inf)
def test_numbers_are_finite_or_unset(x: float) -> None:
    got = E.read({"V": repr(x)}, E.EnvVar("V", E.as_number))
    assert got == x if math.isfinite(x) else got is None


def test_durations_paths_and_secrets_parse_once_into_their_types() -> None:
    assert E.read({"T": "1h30m"}, E.EnvVar("T", E.as_seconds)) == 5400.0
    assert E.read({"T": "soon"}, E.EnvVar("T", E.as_seconds)) is None  # a ValueError is "unset"
    assert E.read({"HERMES_HOME": " ~/h "}, E.HERMES_HOME) == Path("~/h")  # as written: expansion is the caller's
    key = E.read({"K": "sk-abc\n"}, E.EnvVar("K", E.as_secret))
    assert isinstance(key, Secret) and key.reveal() == "sk-abc" and "sk-abc" not in repr(key)
    assert repr(E.HOME) == "EnvVar('HOME')" and E.read({"TZ": " UTC "}, E.TZ) == "UTC"
