"""ARGS-SHAPE: a command path's typed arguments (`hermes.cli.spec.Args`) say what argparse gives.

A path whose row declares an `Args` class hands its handler `Context[ThatClass]`; the class is the one
declaration (help comes from the same `A(...)`). So for every such path: each field is argparse's `dest`
for its argument, and each field's type admits every value argparse can store there: `store_true` a
bool, `type=int` an int, `nargs='*'|'+'` or `append` a list, an optional argument with no default (or a
`nargs='?'` positional without one) also None. Then, on argv drawn from each path's declarations, the
value `parse` builds holds values of those types.
"""

import types
import typing
from typing import Annotated, get_args, get_origin

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from hermes.cli import parser, table
from hermes.cli.spec import Arg, Args, CommandSpec, Sub, Type, dest_of


def shaped() -> list[CommandSpec]:
    found = []
    for row in table.COMMANDS:
        found += [spec for spec in parser.module_nodes(row.module).values() if spec.shape is not None]
    return found


SHAPED = shaped()


def _admits(kind: object, value: object) -> bool:
    """Whether *value* is a value of the type expression *kind* (the subset argument types use)."""
    if kind is None or kind is type(None):
        return value is None
    origin = get_origin(kind)
    if origin is Annotated:
        return _admits(get_args(kind)[0], value)
    if origin is typing.Literal:
        return any(type(value) is type(choice) and value == choice for choice in get_args(kind))
    if origin in (types.UnionType, typing.Union):
        return any(_admits(k, value) for k in get_args(kind))
    if origin is list:
        (item,) = get_args(kind)
        return isinstance(value, list) and all(_admits(item, v) for v in value)
    if kind is bool:
        return isinstance(value, bool)
    if kind is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind is float:
        return isinstance(value, float)
    return isinstance(kind, type) and isinstance(value, kind)


def _annotations(shape: type[Args]) -> dict[str, object]:
    from annotationlib import get_annotations

    return {name: get_args(kind)[0] for name, kind in get_annotations(shape).items()}


def _needs(declared: Arg | Sub) -> list[object]:
    """Values argparse can store for *declared* that its field must admit."""
    if isinstance(declared, Sub):
        return [None, "x"]
    o = declared.options
    action, nargs, given = o.get("action"), o.get("nargs"), o.get("type")
    positional = not declared.flags[0].startswith("-")
    if action in ("store_true", "store_false"):
        return [True, False]
    if action == "count":
        return [0, 3] if "default" in o else [None, 3]
    sample: object = 7 if given is int or (isinstance(given, Type) and given.name in ("int", "positive_int")) else (
        1.5 if given is float else "v")
    if nargs in ("*", "+", "...") or action == "append":
        values: list[object] = [[sample]]
        if nargs == "*" and positional:
            values.append([])
        if not positional and o.get("default") is None and not o.get("required"):
            values.append(None)   # a positional list is [] or filled; an option left out is its default
        return values
    values = [sample]
    optional = not positional or nargs == "?"
    if optional and not o.get("required") and o.get("default") is None:
        values.append(None)
    if "choices" in o:
        values = [c for c in typing.cast(list, o["choices"])] + [v for v in values if v is None]
    return values


@pytest.mark.parametrize("spec", SHAPED, ids=[" ".join(s.path) for s in SHAPED])
def test_each_field_is_argparse_dest_and_admits_what_argparse_stores(spec: CommandSpec) -> None:
    assert spec.shape is not None
    kinds = _annotations(spec.shape)
    dests = [dest_of(a) for a in spec.arguments]
    # One field per dest, in order; flags sharing a dest (`--restart`, `--no-restart`) are one field's, adjacent.
    assert list(kinds) == list(dict.fromkeys(dests))
    assert all(dests.index(d) == i or dests[i - 1] == d for i, d in enumerate(dests))
    for declared in spec.arguments:
        name = dest_of(declared)
        assert name is not None
        for value in _needs(declared):
            assert _admits(kinds[name], value), f"{' '.join(spec.path)}: {name}: {kinds[name]} does not admit {value!r}"


def _argv(spec: CommandSpec, data: st.DataObject) -> list[str]:
    draw = data.draw
    argv = list(spec.path)
    # Each group contributes one argument, or none when argparse marks the group optional.
    selected: dict[int, Arg | None] = {}
    for group, required in enumerate(spec.groups, 1):
        choices: list[Arg | None] = [arg for arg in spec.arguments if isinstance(arg, Arg) and arg.mutex == group]
        if not required:
            choices.append(None)
        selected[group] = draw(st.sampled_from(choices))
    for declared in spec.arguments:
        if isinstance(declared, Sub):
            continue
        o = declared.options
        positional = not declared.flags[0].startswith("-")
        plain = st.from_regex(r"[a-z][a-z0-9]{0,6}", fullmatch=True)
        word = st.sampled_from([str(c) for c in typing.cast(list, o["choices"])]) if "choices" in o else (
            st.integers(0, 999).map(str) if o.get("type") in (int, float) else plain)
        if positional:
            if o.get("nargs") in ("?", "*") and draw(st.booleans()):
                continue
            argv.append(draw(word))
        elif (selected[declared.mutex] is declared if declared.mutex else o.get("required") or draw(st.booleans())):
            flag = declared.flags[-1]
            if o.get("action") in ("store_true", "store_false", "count"):
                argv.append(flag)
            else:
                argv += [flag, draw(word)]
    return argv


@pytest.mark.skipif(not SHAPED, reason="no command path declares typed arguments yet")
@settings(max_examples=150, deadline=None)
@given(st.data())
def test_the_value_built_from_argparse_holds_its_declared_types(data: st.DataObject) -> None:
    spec = data.draw(st.sampled_from(SHAPED))
    argv = _argv(spec, data)
    namespace, path = parser.parse(argv, lambda: {"home": "~/.hermes", "home_path": "/h"})
    assert path == spec.path
    assert spec.shape is not None
    value = spec.shape.parse(namespace)
    for name, kind in _annotations(spec.shape).items():
        assert _admits(kind, getattr(value, name)), f"{argv}: {name}={getattr(value, name)!r} is not {kind}"
