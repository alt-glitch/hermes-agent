"""Properties of the kernel's vocabulary of types (`hermes.core.ids`, `units`, `secret`, `json`, `layout`).

TY-1 (brands): a brand is made only from a valid value; every id shape `main` ever minted is valid, and an
id never holds a path separator, whitespace or a control character (an id becomes a file name and a log field).
TY-2 (units): seconds and milliseconds never pass for each other: a millisecond epoch offered as seconds is refused,
and the conversions round-trip.
TY-3 (SECRET-ROUTING, the credential-leak class; one leak was found by a live check): a `Secret` never shows its
value in `repr`, `str`, an f-string with any spec, %-formatting, a log record written by a real handler, an
exception's text or traceback, or a pickle (pickling refuses).
TY-4 (home paths): `home_path` never names a path outside its home.
TY-5 (JSON): text `parse_json` accepts is JSON (no NaN), and every JSON value survives a round trip.
"""

from __future__ import annotations

import copy
import io
import json
import logging
import math
import os
import pickle
import traceback
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from hermes.core import ids, layout, units
from hermes.core.json import NotJson, parse_json, parse_object, to_json
from hermes.core.secret import MASK, Secret

# --- TY-1 --------------------------------------------------------------------------------------------

MAIN_SHAPES = [
    "20261211_101500_a1b2c3", "20261211_101500_a1b2c3d4", "local-" + "ab" * 32, "cron_job-1_20261211_101500",
    "cron_0123456789ab_20261211_101500", "bg_101500_a1b2c3", "bg_a1b2c3", "room_" + "0" * 32, "api_1765400000_a1b2c3d4",
    "api-0123456789abcdef", "run_" + "f" * 32, "0f8fad5b-d9cb-469f-a165-70867728950e",
]


@pytest.mark.parametrize("shape", MAIN_SHAPES)
def test_every_session_id_main_minted_parses(shape: str) -> None:
    assert ids.session_id(shape) == shape


BAD_CHARS = st.sampled_from([" ", "\t", "\n", "/", "\\", "\x00", "\x1b", "\x7f", "\u2028", "\u00a0"])


@given(st.text(max_size=40), BAD_CHARS, st.text(max_size=40))
@example("", "/", "..")
def test_an_id_with_a_separator_or_control_character_is_refused(left: str, bad: str, right: str) -> None:
    for parse in (ids.session_id, ids.message_uid, ids.turn_id, ids.job_id, ids.task_id):
        with pytest.raises(ids.InvalidId):
            parse(left + bad + right)


@given(st.one_of(st.just(""), st.text(min_size=ids.MAX_ID_CHARS + 1, alphabet="abc"), st.integers(), st.none()))
def test_empty_overlong_or_non_text_is_refused(value: object) -> None:
    for parse in (ids.session_id, ids.tool_call_id, ids.model_id, ids.job_id, ids.task_id):
        with pytest.raises(ids.InvalidId):
            parse(value)


@given(st.text(min_size=1, max_size=200))
def test_a_parsed_id_is_its_input_and_never_a_path(text: str) -> None:
    try:
        parsed = ids.session_id(text)
    except ids.InvalidId:
        return
    assert parsed == text
    assert os.sep not in parsed and "/" not in parsed and not parsed.startswith((".", "-"))
    assert Path("/base", parsed).parent == Path("/base")


def test_minted_ids_parse() -> None:
    assert ids.session_id(ids.new_session_id()) and ids.session_id(ids.new_local_session_id())
    assert len(ids.new_session_id(hex_digits=8).rsplit("_", 1)[1]) == 8
    assert ids.task_id(ids.new_task_id()).startswith("t_") and len(ids.job_id(ids.new_job_id())) == 12


@given(st.one_of(st.integers(max_value=0), st.booleans(), st.floats(), st.text()))
def test_message_ids_are_positive_integers(value: object) -> None:
    with pytest.raises(ids.InvalidId):
        ids.message_id(value)


# --- TY-2 --------------------------------------------------------------------------------------------

@given(st.floats(min_value=1e11, max_value=4.2e12))
@example(1765400000000.0)
def test_a_millisecond_epoch_is_not_seconds(value: float) -> None:
    with pytest.raises(units.UnitError):
        units.epoch_seconds(value)
    assert units.epoch_millis(value) == round(value)


@given(st.one_of(st.just(math.nan), st.just(math.inf), st.just(-math.inf), st.booleans(), st.text()))
def test_non_finite_or_non_numeric_durations_are_refused(value: object) -> None:
    for make in (units.seconds, units.millis):
        with pytest.raises(units.UnitError):
            make(value)


@given(st.integers(min_value=-10**12, max_value=10**12))
def test_unit_conversions_round_trip(ms: int) -> None:
    assert units.to_millis(units.to_seconds(units.millis(ms))) == ms
    if ms >= 0:
            assert units.epoch_to_millis(units.epoch_to_seconds(units.epoch_millis(ms))) == ms


# --- TY-3 --------------------------------------------------------------------------------------------

KEYS = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_", min_size=12, max_size=64)


def _logged(secret: Secret) -> str:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log = logging.getLogger("hermes.test.secret")
    log.addHandler(handler)
    log.propagate = False
    try:
        log.warning("key %s and %r", secret, secret)
        log.warning("in a dict %s", {"api_key": secret})
        try:
            raise RuntimeError(f"auth failed for {secret}", secret)
        except RuntimeError:
            log.exception("request failed")
    finally:
        log.removeHandler(handler)
    return stream.getvalue()


@given(KEYS, st.sampled_from(["", "s", "r", ">40", "^20", "x<30"]))
@example("sk-or-v1-0123456789abcdef", ">40")
def test_a_secret_never_shows_its_value(key: str, spec: str) -> None:
    secret = Secret(key)
    percent = "%s %r" % (secret, secret)  # noqa: UP031 (the logging idiom is the case under test)
    shown = [repr(secret), str(secret), f"{secret}", percent, _logged(secret),
             repr([secret]), repr({"k": secret}), repr(copy.deepcopy(secret))]
    if spec in ("s", "r"):
        shown.append(f"{secret!s}" if spec == "s" else f"{secret!r}")
    elif spec:
        shown.append(format(secret, spec))
    error = ValueError(f"bad key {secret}", secret)
    shown += [str(error), repr(error), "".join(traceback.format_exception(error))]
    for text in shown:
        assert key not in text
    assert MASK in str(secret)
    with pytest.raises((TypeError, pickle.PicklingError)):
        pickle.dumps(secret)
    with pytest.raises((TypeError, pickle.PicklingError)):
        pickle.dumps(error)  # an exception carrying a secret never reaches a queue or a file
    with pytest.raises(TypeError):
        json.dumps({"api_key": secret})
    with pytest.raises(TypeError):
        vars(secret)
    assert secret.reveal() == key and secret == Secret(key) and secret != Secret(key + "x")


def test_a_secret_is_unhashable_and_immutable() -> None:
    secret = Secret("sk-test-123456789")
    with pytest.raises(TypeError):
        hash(secret)
    with pytest.raises(AttributeError):
        secret._value = "other"  # type: ignore[misc]
    assert not Secret("") and Secret("x")


# --- TY-4 --------------------------------------------------------------------------------------------

PARTS = st.lists(st.text(alphabet=st.sampled_from(["a", "b", ".", "/", "\\", ":", "\x00", "~"]), max_size=6),
                 max_size=4)


@given(PARTS)
@example([".."])
@example(["a/../.."])
@example(["/etc"])
@example(["c:"])
def test_a_home_path_stays_inside_its_home(parts: list[str]) -> None:
    home = Path("/srv/hermes-home")
    try:
        made = layout.home_path(home, *parts)
    except layout.OutsideHome:
        return
    resolved = Path(os.path.normpath(made))
    assert resolved.is_relative_to(home)
    assert ".." not in made.parts


def test_the_named_paths_are_the_users_layout() -> None:
    home = Path("/h")
    assert layout.state_db(home) == Path("/h/state.db")
    assert layout.config_backups(home) == Path("/h/backups/config")
    assert layout.kanban_board_db(home, "work") == Path("/h/kanban/boards/work/kanban.db")
    with pytest.raises(layout.OutsideHome):
        layout.kanban_board_db(home, "../x")


# --- TY-5 --------------------------------------------------------------------------------------------

JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False) | st.text(),
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(st.text(max_size=6), inner, max_size=4),
    max_leaves=20)


@given(JSON)
def test_json_round_trips(value: object) -> None:
    assert parse_json(json.dumps(value)) == value
    assert to_json(value) == value


@pytest.mark.parametrize("text", ["NaN", "[Infinity]", '{"a": -Infinity}', "{", "[1,]"])
def test_text_that_is_not_json_is_refused(text: str) -> None:
    with pytest.raises(NotJson):
        parse_json(text)


def test_an_object_is_an_object() -> None:
    assert parse_object('{"a": 1}') == {"a": 1}
    with pytest.raises(NotJson):
        parse_object("[1]")
