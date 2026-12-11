"""JSON as a type: `JsonValue` for any document, `JsonObject` for an object, and the functions that
turn text into them and narrow them.

Use these for data that really is opaque JSON (a payload passed through to a provider, a
plugin's settings, a stored blob). Data whose shape Hermes knows is parsed once at its boundary
into its own frozen type; it does not travel as a `JsonObject` with its keys read in ten places.
When code must look inside a `JsonValue`, it narrows with the `as_*` functions, which answer
`None` for the wrong shape instead of raising or guessing.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

type JsonScalar = None | bool | int | float | str
type JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]
type JsonArray = list[JsonValue]
type JsonObject = dict[str, JsonValue]
type JsonMapping = Mapping[str, JsonValue]
"""A read-only view of an object: accepts a `dict[str, str]` where `JsonObject` (invariant) does not."""


class NotJson(ValueError):
    """Text that is not the JSON it was offered as."""


def parse_json(text: str | bytes) -> JsonValue:
    """A JSON document; raises `NotJson` (NaN and Infinity, which are not JSON, included)."""
    try:
        return json.loads(text, parse_constant=_refuse_constant)
    except (ValueError, RecursionError) as error:
        raise NotJson(str(error)) from error


def parse_object(text: str | bytes) -> JsonObject:
    """A JSON object; raises `NotJson` for anything else, a valid array included."""
    value = parse_json(text)
    if not isinstance(value, dict):
        raise NotJson(f"expected a JSON object, got {type(value).__name__}")
    return value


def _refuse_constant(name: str) -> JsonValue:
    raise NotJson(f"{name} is not JSON")


def as_object(value: object) -> JsonObject | None:
    return value if isinstance(value, dict) and all(isinstance(k, str) for k in value) else None


def as_array(value: object) -> JsonArray | None:
    return value if isinstance(value, list) else None


def as_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def as_int(value: object) -> int | None:
    """An integer; a boolean (a subclass of `int` in Python) is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def as_float(value: object) -> float | None:
    """A number as float; a boolean is not a number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def as_bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def as_strings(value: object) -> tuple[str, ...] | None:
    """A list whose items are all strings."""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)) and all(isinstance(v, str) for v in value):
        return tuple(value)
    return None


def to_json(value: object) -> JsonValue:
    """*value* as plain JSON data (mappings to dicts, tuples to lists), or `NotJson` for anything
    that is not JSON-shaped (a set, an object, a NaN)."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise NotJson(f"{value!r} is not JSON")
        return value
    if isinstance(value, Mapping):
        out: JsonObject = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise NotJson(f"object key {key!r} is not text")
            out[key] = to_json(item)
        return out
    if isinstance(value, (list, tuple)):
        return [to_json(item) for item in value]
    raise NotJson(f"{type(value).__name__} is not JSON")
