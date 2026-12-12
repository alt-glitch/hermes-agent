"""T17 (closed wire contracts vs hand-assembled payload dicts): every row of the method table and
every event round-trips through the one codec, and the TypeScript package is exactly what the
table generates.

Values are generated from the Python types themselves, so a new row or field is covered without
touching this file. The baseline counterexample of T17 is a handler returning a dict the contract
did not declare, logged and shipped in production (`tui_gateway/contracts/registry.py:124`); here
a result that does not match its row cannot be encoded by a handler (see `test_rpc_server.py`)
and a field the client sends that the row does not declare is refused (`@example` below).
"""

import dataclasses
import enum
import json
import shutil
import subprocess
import typing
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, TypeAliasType

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.rpc import methods, typescript
from hermes.rpc.events import EventFrame
from hermes.rpc.transport.codec import Json, WireError, decode, encode, field_types, required, union_members

REPO = Path(__file__).resolve().parents[2]
JSON_LEAVES = st.none() | st.booleans() | st.integers(-(2**53), 2**53) | st.text(max_size=8)
JSON_VALUES = st.recursive(JSON_LEAVES, lambda inner: st.lists(inner, max_size=3)
                           | st.dictionaries(st.text(max_size=5), inner, max_size=3), max_leaves=6)


def strategy(tp: Any) -> st.SearchStrategy[Any]:
    if tp is Json or tp is Any:
        return JSON_VALUES
    if isinstance(tp, TypeAliasType):
        return st.deferred(lambda: strategy(tp.__value__))
    if hasattr(tp, "__supertype__"):
        return strategy(tp.__supertype__)
    simple: dict[Any, st.SearchStrategy[Any]] = {
        str: st.text(max_size=12), int: st.integers(-(2**53), 2**53), bool: st.booleans(), type(None): st.none(),
        float: st.floats(allow_nan=False, allow_infinity=False, width=64)}
    if tp in simple:
        return simple[tp]
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return st.sampled_from(list(tp))
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        hints = field_types(tp)
        fields = {f.name: st.deferred(lambda f=f: strategy(hints[f.name])) for f in dataclasses.fields(tp)
                  if f.name != "kind"}
        return st.builds(tp, **fields)
    members = union_members(tp)
    if members is not None:
        return st.one_of([strategy(member) for member in members])
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is Literal:
        return st.sampled_from(args)
    if origin is tuple:
        return st.lists(strategy(args[0]), max_size=3).map(tuple)
    if origin in (Mapping, dict):
        return st.dictionaries(st.text(max_size=6), strategy(args[1]), max_size=3)
    raise TypeError(tp)


TYPES = sorted({t for m in methods.METHODS for t in (m.params, m.result)} | {EventFrame}, key=lambda t: t.__name__)


@pytest.mark.parametrize("tp", TYPES, ids=lambda t: t.__name__)
@settings(max_examples=40, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(data=st.data())
def test_every_type_round_trips_through_json(tp: type, data: st.DataObject) -> None:
    value = data.draw(strategy(tp))
    wire = json.loads(json.dumps(encode(value)))
    assert decode(tp, wire) == value


@given(extra=st.text(min_size=1, max_size=8))
@example(extra="sesion")  # a misspelt field is refused, not ignored
def test_a_field_the_row_does_not_declare_is_refused(extra: str) -> None:
    params = {"session": "s1", "request": "r1", "text": "hi"}
    if extra in params or extra in {f.name for f in dataclasses.fields(methods.Send)}:
        return
    with pytest.raises(WireError, match="unknown field"):
        decode(methods.Send, {**params, extra: 1})


def test_a_missing_required_field_is_refused_with_its_path() -> None:
    with pytest.raises(WireError) as caught:
        decode(methods.Respond, {"session": "s", "prompt": "p", "answer": {"kind": "approval"}})
    assert caught.value.path == "$.answer.decision"


def test_names_are_unique_and_every_row_declares_object_types() -> None:
    names = [method.name for method in methods.METHODS]
    assert len(names) == len(set(names))
    for method in methods.METHODS:
        assert dataclasses.is_dataclass(method.params) and dataclasses.is_dataclass(method.result), method.name
        assert all(not required(f) for f in dataclasses.fields(method.params) if f.name == "kind")


def test_generated_typescript_is_current() -> None:
    assert typescript.main(["--check", "--root", str(REPO)]) == 0, "run `python -m hermes.rpc.typescript`"


TSC = Path("/home/dev/.cache/hermes-code-health/typescript-6.0.3/node_modules/typescript/bin/tsc")


@pytest.mark.skipif(not TSC.exists() or shutil.which("node") is None, reason="no TypeScript compiler here")
def test_generated_typescript_typechecks() -> None:
    proc = subprocess.run(["node", str(TSC), "--noEmit", "-p", str(REPO / "packages" / "wire")],
                          capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_the_wires_projections_say_what_their_owners_declare() -> None:
    """A value the wire cannot import (its owner's package is too costly to load before `hello`) is projected as a
    Literal; the projection holds exactly the owner's values, so it is one declaration in effect."""
    from typing import get_args

    from hermes.model.views import CredentialState
    from hermes.rpc.types import CredentialState as WireCredentialState

    assert set(get_args(WireCredentialState.__value__)) == {state.value for state in CredentialState}


@pytest.mark.parametrize("key", ["file.name", "files[0]", 'a"b', "", "line\nbreak"])
def test_optional_mappings_report_the_exact_key_and_array_index(key: str) -> None:
    @dataclasses.dataclass(frozen=True)
    class Record:
        items: Mapping[str, tuple[int, ...]] | None

    with pytest.raises(WireError) as caught:
        decode(Record, {"items": {key: [1, False]}})
    assert caught.value.path == f"$.items[{json.dumps(key)}][1]"


def test_a_mapping_only_accepts_string_keys() -> None:
    with pytest.raises(WireError):
        decode(dict[str, int], {1: 2})


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 10**500])
def test_non_finite_wire_numbers_are_refused(value: float) -> None:
    with pytest.raises(WireError):
        decode(float, value)
