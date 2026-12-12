"""JSON values to frozen wire types and back.

A decoder is compiled once per type from its annotations and cached, so a frame is parsed in one
walk with no per-call introspection. The type language is deliberately small, because the same
walk also renders TypeScript (`typescript`): `str`, `int`, `float`, `bool`, `None`, `Literal`, `Enum`
(string values), `NewType` over a scalar, `tuple[T, ...]`, `Mapping[str, T]`, frozen dataclasses,
PEP 695 aliases, `Json` (any JSON value), and unions. A union of dataclasses is tagged by each
variant's `kind` literal; any other union tries its members in order.

Decoding is strict: an unknown key, a missing required field or a wrong scalar type is a
`WireError` naming the path, so a client and a handler cannot drift apart silently.
"""

import dataclasses
import enum
import json
import math
import types
import typing
from collections.abc import Callable, Mapping
from functools import cache
from typing import Any, Literal, TypeAliasType

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None

type Location = tuple[str | int, ...]
Decoder = Callable[[object, Location], Any]


def _path(location: Location) -> str:
    """Render a path only on failure. A map key may itself contain dots or brackets."""
    parts = ["$"]
    for key in location:
        if isinstance(key, int):
            parts.append(f"[{key}]")
        elif key.isidentifier():
            parts.append(f".{key}")
        else:
            parts.append(f"[{json.dumps(key)}]")
    return "".join(parts)


class WireError(ValueError):
    """A value does not have the shape its type declares."""

    def __init__(self, path: Location, problem: str) -> None:
        self.path = _path(path)
        super().__init__(f"{self.path}: {problem}")
        self.problem = problem


def decode[T](tp: type[T], value: object) -> T:
    return decoder(tp)(value, ())


def encode(value: object) -> Json:
    """A wire value as plain JSON data (dicts, lists, scalars)."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value.value if isinstance(value, enum.Enum) else value
    if isinstance(value, enum.Enum):
        return value.value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (tuple, list)):
        return [encode(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): encode(item) for key, item in value.items()}
    raise TypeError(f"not a wire value: {type(value).__name__}")


def unwrap(tp: Any) -> Any:
    """Follow PEP 695 aliases and `NewType`s down to the type that has a shape."""
    while True:
        if isinstance(tp, TypeAliasType) and tp is not Json:
            tp = tp.__value__
        elif hasattr(tp, "__supertype__"):
            tp = tp.__supertype__
        else:
            return tp


def union_members(tp: Any) -> tuple[Any, ...] | None:
    origin = typing.get_origin(tp)
    if origin is typing.Union or isinstance(tp, types.UnionType):
        return typing.get_args(tp)
    return None


def tag_of(cls: type) -> str | None:
    """The `kind` literal of a tagged-union variant, or None."""
    hints = field_types(cls)
    kind = hints.get("kind")
    if kind is not None and typing.get_origin(kind) is Literal and len(typing.get_args(kind)) == 1:
        return typing.get_args(kind)[0]
    return None


@cache
def field_types(cls: type) -> dict[str, object]:
    return typing.get_type_hints(cls)


def required(field: dataclasses.Field[Any]) -> bool:
    return field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING


@cache
def decoder(tp: Any) -> Decoder:
    if tp is Json:
        return _json
    shaped = unwrap(tp)
    if shaped is not tp:
        return decoder(shaped)
    if tp is Any:
        return _json
    scalar = _SCALARS.get(tp)
    if scalar is not None:
        return scalar
    if isinstance(tp, type) and issubclass(tp, enum.Enum):
        return _enum(tp)
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        return _dataclass(tp)
    members = union_members(tp)
    if members is not None:
        return _union(members)
    origin, args = typing.get_origin(tp), typing.get_args(tp)
    if origin is Literal:
        return _literal(args)
    if origin is tuple and len(args) == 2 and args[1] is Ellipsis:
        return _tuple(decoder(args[0]))
    if origin in (Mapping, dict) and args and args[0] is str:
        return _mapping(decoder(args[1]))
    raise TypeError(f"no wire shape for {tp!r}")


def _str(value: object, path: Location) -> str:
    if isinstance(value, str):
        return value
    raise WireError(path, f"expected a string, got {_name(value)}")


def _int(value: object, path: Location) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise WireError(path, f"expected an integer, got {_name(value)}")


def _float(value: object, path: Location) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            raise WireError(path, "number out of range") from None
        if not math.isfinite(number):
            raise WireError(path, "expected a finite number")
        return number
    raise WireError(path, f"expected a number, got {_name(value)}")


def _bool(value: object, path: Location) -> bool:
    if isinstance(value, bool):
        return value
    raise WireError(path, f"expected a boolean, got {_name(value)}")


def _none(value: object, path: Location) -> None:
    if value is not None:
        raise WireError(path, f"expected null, got {_name(value)}")


def _json(value: object, path: Location) -> Json:
    if isinstance(value, float):
        return _float(value, path)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, list):
        return [_json(item, (*path, index)) for index, item in enumerate(value)]
    if isinstance(value, dict):
        return {_str(key, path): _json(item, (*path, key)) for key, item in value.items()}
    raise WireError(path, f"not JSON: {_name(value)}")


_SCALARS: dict[Any, Decoder] = {str: _str, int: _int, float: _float, bool: _bool, type(None): _none, None: _none}


def _name(value: object) -> str:
    return {dict: "an object", list: "an array", str: "a string", bool: "a boolean", type(None): "null"}.get(
        type(value), type(value).__name__)


def _enum(cls: type[enum.Enum]) -> Decoder:
    values = {member.value: member for member in cls}

    def run(value: object, path: Location) -> enum.Enum:
        try:
            return values[value]
        except (KeyError, TypeError):
            raise WireError(path, f"expected one of {sorted(values)}, got {value!r}") from None

    return run


def _literal(options: tuple[object, ...]) -> Decoder:
    def run(value: object, path: Location) -> object:
        for option in options:
            if value == option and type(value) is type(option):
                return option
        raise WireError(path, f"expected one of {list(options)}, got {value!r}")

    return run


def _tuple(item: Decoder) -> Decoder:
    def run(value: object, path: Location) -> tuple[object, ...]:
        if not isinstance(value, list):
            raise WireError(path, f"expected an array, got {_name(value)}")
        return tuple(item(entry, (*path, index)) for index, entry in enumerate(value))

    return run


def _mapping(item: Decoder) -> Decoder:
    def run(value: object, path: Location) -> dict[str, object]:
        if not isinstance(value, dict):
            raise WireError(path, f"expected an object, got {_name(value)}")
        return {_str(key, path): item(entry, (*path, key)) for key, entry in value.items()}

    return run


def _dataclass(cls: Any) -> Decoder:
    hints = field_types(cls)
    fields = [(f.name, required(f)) for f in dataclasses.fields(cls) if f.init]
    names = {name for name, _ in fields}
    # Field decoders are looked up on first use: a dataclass may refer to itself through a union.
    decoders: dict[str, Decoder] = {}

    def run(value: object, path: Location) -> object:
        if not isinstance(value, dict):
            raise WireError(path, f"expected an object, got {_name(value)}")
        unknown = value.keys() - names
        if unknown:
            raise WireError(path, f"unknown field {min(unknown, key=str)!r}")
        kwargs: dict[str, object] = {}
        for name, needed in fields:
            if name not in value:
                if needed:
                    raise WireError((*path, name), "missing")
                continue
            run_field = decoders.get(name)
            if run_field is None:
                run_field = decoders[name] = decoder(hints[name])
            kwargs[name] = run_field(value[name], (*path, name))
        return cls(**kwargs)

    return run


def _union(members: tuple[Any, ...]) -> Decoder:
    nullable = type(None) in members
    rest = tuple(member for member in members if member is not type(None))
    shaped = [unwrap(member) for member in rest]
    if shaped and all(dataclasses.is_dataclass(m) and tag_of(m) is not None for m in shaped):
        return _tagged(nullable, {tag_of(m): m for m in shaped})
    inner = [decoder(member) for member in rest]

    def run(value: object, path: Location) -> object:
        if value is None and nullable:
            return None
        if len(inner) == 1:
            return inner[0](value, path)
        problems = []
        for attempt in inner:
            try:
                return attempt(value, path)
            except WireError as error:
                problems.append(error.problem)
        raise WireError(path, " or ".join(problems) if problems else "expected null")

    return run


def _tagged(nullable: bool, variants: dict[str | None, type]) -> Decoder:
    def run(value: object, path: Location) -> object:
        if value is None and nullable:
            return None
        if not isinstance(value, dict):
            raise WireError(path, f"expected an object, got {_name(value)}")
        kind = value.get("kind")
        cls = variants.get(kind) if isinstance(kind, str) else None
        if cls is None:
            raise WireError((*path, "kind"), f"expected one of {sorted(k for k in variants if k)}, got {kind!r}")
        return decoder(cls)(value, path)

    return run
