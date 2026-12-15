"""A request body checked against a few typed fields, answered as main's routes answered a body that failed
(FastAPI with pydantic models): 422 with `detail` a list of problems, each `{type, loc, msg, input[, ctx]}`, and
`loc` starting at `"body"`. Only what the connector's two bodies need: strings and lists with length bounds,
objects, and one optional field."""

import json
from dataclasses import dataclass
from typing import Any

from hermes_plugin.http import HttpError

_MISSING = object()
_TYPES = {str: ("string_type", "Input should be a valid string"), list: ("list_type", "Input should be a valid list"),
          dict: ("dict_type", "Input should be a valid dictionary")}


@dataclass(frozen=True, slots=True)
class Field:
    name: str
    kind: type
    min_length: int | None = None
    max_length: int | None = None
    items: type | None = None
    default: Any = _MISSING


def validated(raw: bytes, fields: tuple[Field, ...]) -> dict[str, Any]:
    """The body's fields, or `HttpError(422)` listing every problem in pydantic's words."""
    if not raw:
        raise HttpError(422, [{"type": "missing", "loc": ["body"], "msg": "Field required", "input": None}])
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as error:
        position = getattr(error, "pos", 0)
        reason = getattr(error, "msg", "Invalid JSON")
        raise HttpError(422, [{"type": "json_invalid", "loc": ["body", position], "msg": "JSON decode error",
                               "input": {}, "ctx": {"error": reason}}]) from None
    if not isinstance(body, dict):
        raise HttpError(422, [{"type": "model_attributes_type", "loc": ["body"],
                               "msg": "Input should be a valid dictionary or object to extract fields from",
                               "input": body}])
    problems: list[dict[str, Any]] = []
    out: dict[str, Any] = {}
    for field in fields:
        value = body.get(field.name, _MISSING)
        if value is _MISSING or (value is None and field.default is None):
            if field.default is _MISSING:
                problems.append({"type": "missing", "loc": ["body", field.name], "msg": "Field required",
                                 "input": body})
            out[field.name] = None if field.default is _MISSING else field.default
            continue
        problems += _check(field, value, ["body", field.name])
        out[field.name] = value
    if problems:
        raise HttpError(422, problems)
    return out


def _check(field: Field, value: Any, loc: list[Any]) -> list[dict[str, Any]]:
    if not isinstance(value, field.kind) or isinstance(value, bool):
        kind, msg = _TYPES[field.kind]
        return [{"type": kind, "loc": loc, "msg": msg, "input": value}]
    problems = []
    if field.kind is list and field.items is not None:
        for index, item in enumerate(value):
            if not isinstance(item, field.items) or isinstance(item, bool):
                kind, msg = _TYPES[field.items]
                problems.append({"type": kind, "loc": [*loc, index], "msg": msg, "input": item})
    if problems:  # a list's length is checked after its items validate
        return problems
    size = len(value)
    if field.min_length is not None and size < field.min_length:
        problems.append(_length(field, value, loc, "short", field.min_length))
    elif field.max_length is not None and size > field.max_length:
        problems.append(_length(field, value, loc, "long", field.max_length))
    return problems


def _length(field: Field, value: Any, loc: list[Any], way: str, bound: int) -> dict[str, Any]:
    least = "at least" if way == "short" else "at most"
    key = "min_length" if way == "short" else "max_length"
    if field.kind is str:
        unit = "character" if bound == 1 else "characters"
        return {"type": f"string_too_{way}", "loc": loc, "msg": f"String should have {least} {bound} {unit}",
                "input": value, "ctx": {key: bound}}
    unit = "item" if bound == 1 else "items"
    return {"type": f"too_{way}", "loc": loc,
            "msg": f"List should have {least} {bound} {unit} after validation, not {len(value)}", "input": value,
            "ctx": {"field_type": "List", key: bound, "actual_length": len(value)}}
